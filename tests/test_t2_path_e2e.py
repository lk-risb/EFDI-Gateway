"""The whole way of an edge router behind a T2, on real routers with the configurations each repository renders:

    edge -> T2 router (stand-in) -> RouterIN -> swarm A -> swarm B -> this gateway

and a second RouterIN for an ordinary force beside it. Opt-in (EFDI_E2E=1; needs docker, openssl, the router image and ../EFDI-RouterIN and
../EFDI-Site beside this checkout). Every "refused" is followed by an allowed message on the same path, so silence means refused."""

import importlib.util
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROUTERIN, SITE = ROOT.parent / "EFDI-RouterIN", ROOT.parent / "EFDI-Site" / "virtual" / "vm" / "swarm"
IMAGE = os.environ.get("EFDI_ZENOH_ROUTER_TAG", "efdi-zenoh-router:1.10.2-pq-crl-acl-3")
zenoh = pytest.importorskip("zenoh")


def _ready() -> bool:
    return (os.environ.get("EFDI_E2E") == "1" and ROUTERIN.is_dir() and SITE.is_dir() and bool(shutil.which("docker")) and bool(shutil.which("openssl"))
            and subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0)


pytestmark = pytest.mark.skipif(not _ready(), reason="opt-in: EFDI_E2E=1, docker, openssl, the router image, ../EFDI-RouterIN and ../EFDI-Site")

for key, value in dict(ZENOH_ADMIN_DB_USER="t", ZENOH_ADMIN_DB_PASSWORD="t", ZENOH_ADMIN_SECRET_KEY="t" * 40, PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))

EDGE, NEW, FORCE = "xx/org/u1-inter/radar1-edge", "xx/org/u1-inter/radar2-edge", "xx/org/forces/north"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _openssl(d, *args):
    subprocess.run(["openssl", *args], cwd=d, check=True, capture_output=True)


def _ca(d, name):
    _openssl(d, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}-key.pem", "-out", f"{name}.pem", "-days", "2", "-subj", f"/CN={name}",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign")


def _leaf(d, ca, cn):
    _openssl(d, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{cn}-key.pem", "-out", f"{cn}.csr", "-subj", f"/CN={cn}")
    (d / f"{cn}.ext").write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth,clientAuth\n"
                                 "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
    _openssl(d, "x509", "-req", "-in", f"{cn}.csr", "-CA", f"{ca}.pem", "-CAkey", f"{ca}-key.pem", "-CAcreateserial", "-out", f"{cn}.pem", "-days", "2",
             "-extfile", f"{cn}.ext")


def _client(endpoint, tls=None):
    c = zenoh.Config()
    c.insert_json5("mode", '"client"')
    c.insert_json5("connect/endpoints", json.dumps([endpoint]))
    c.insert_json5("scouting/multicast/enabled", "false")
    for key, value in (tls or {}).items():
        c.insert_json5(f"transport/link/tls/{key}", json.dumps(value))
    return zenoh.open(c)


class Net:
    def __init__(self, d):
        self.d, self.containers, self.sessions = d, [], []
        for ca, leaves in (("ours", ["swarm1-router1", "swarm2-router1", "routerin1-none0", "gateway1-router1"]), ("t2", ["u1-inter-router1"]),
                           ("north", ["north-router"])):
            _ca(d, ca)
            for cn in leaves:
                _leaf(d, ca, cn)
        self.ports = {name: _port() for name in ("swarm1", "swarm2", "rin", "rin-north", "t2", "gw", "gw-local")}

    def router(self, name, config, files):
        """One zenohd in docker; `files` maps the names it reads under /etc/zenoh/tls to files of this test."""
        tls = self.d / f"tls-{name}"
        tls.mkdir()
        for inside, source in files.items():
            shutil.copy(self.d / source, tls / inside)
        (self.d / f"{name}.json5").write_text(config)
        container = f"t2path-{name}-{os.getpid()}"
        self.containers.append(container)
        subprocess.run(["docker", "run", "-d", "--rm", "--name", container, "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}",
                        "-v", f"{self.d}/{name}.json5:/etc/zenoh/config.json5:ro", "-v", f"{tls}:/etc/zenoh/tls:ro",
                        "--entrypoint", "/usr/local/bin/zenohd", IMAGE, "-c", "/etc/zenoh/config.json5"], check=True, capture_output=True)

    def swarms(self):
        render = _load("swarm_render", SITE / "render.py")
        mesh = {"port": 7447, "prefix": "xx/org", "share": "from/xx/org", "legacy_swarm_names": [], "swarms": {n: {"backplane": "x", "netbird": "x"} for n in (1, 2)},
                "routerin": {1: ["routerin1-none0"]}, "routerout": {1: ["routerout1-none0"]}, "legacy_roots": ["OLD"], "gateways": {1: "gateway1-router1"}}
        for node, other in ((1, 2), (2, 1)):
            config = json.loads("\n".join(l for l in render.render(mesh, node).splitlines() if not l.startswith("//")))
            config["listen"]["endpoints"] = [f"tls/127.0.0.1:{self.ports[f'swarm{node}']}"]
            config["connect"]["endpoints"] = [f"tls/127.0.0.1:{self.ports['swarm2']}"] if node == 1 else []
            self.router(f"swarm{node}", json.dumps(config),
                        {"root.pem": "ours.pem", "cert.pem": f"swarm{node}-router1.pem", "key.pem": f"swarm{node}-router1-key.pem"})

    def routerin(self, name, peer):
        render = _load("rin_render", ROUTERIN / "tests" / "render.py")
        peer["nodes"][3]["our_address"] = "127.0.0.1/32"
        peer["zenoh"]["listen_port"] = self.ports[name]
        text = render.zenoh_config(peer, peer_interface="lo", uplink_interface="lo", router_direction="in", our_org="xx/org",
                                   efdi_upstream_cert_names=["swarm1-router1"], efdi_upstream_endpoints=[f"tls/127.0.0.1:{self.ports['swarm1']}"])
        self.router(name, text, {"cert.pem": "routerin1-none0.pem", "key.pem": "routerin1-none0-key.pem", "efdi-ca.pem": "ours.pem",
                                 "peer-ca.pem": "t2.pem" if name == "rin" else "north.pem"})
        return render

    def t2(self):
        """The T2's own router is another part's work: here it forwards everything, so what stops a key is what we render."""
        tls = {"root_ca_certificate": "/etc/zenoh/tls/ca.pem", "connect_certificate": "/etc/zenoh/tls/cert.pem",
               "connect_private_key": "/etc/zenoh/tls/key.pem", "enable_mtls": True, "verify_name_on_connect": False}
        config = {"mode": "router", "listen": {"endpoints": [f"tcp/127.0.0.1:{self.ports['t2']}"]},
                  "connect": {"endpoints": [f"tls/127.0.0.1:{self.ports['rin']}"]},
                  "scouting": {"multicast": {"enabled": False}, "gossip": {"enabled": False}}, "transport": {"link": {"tls": tls}}}
        self.router("t2", json.dumps(config), {"ca.pem": "ours.pem", "cert.pem": "u1-inter-router1.pem", "key.pem": "u1-inter-router1-key.pem"})

    def gateway(self):
        from api import router_config
        fields = router_config.ConfigFields(
            mtls_port=self.ports["gw"], local_tcp_port=self.ports["gw-local"], fabric_endpoint="", fabric_endpoints=[f"tls/127.0.0.1:{self.ports['swarm2']}"],
            fabric_tls_profile="efdi", partner_namespace="gateway1", inbound_namespace="in/org", namespace_prefix="xx/org", publish_prefix="xx/org",
            verify_name_on_connect=False, plugins_loading_enabled=False, edge_routers=[EDGE], trusted_peers=["swarm2-router1"])
        router_config.TEMPLATE_PATH = str(ROOT / "examples" / "zenoh-router.json5.tmpl")
        config = json5.loads(router_config.render(fields))
        tls = config["transport"]["link"]["tls"]
        files = {pathlib.Path(tls[key]).name: source for key, source in (
            ("listen_certificate", "gateway1-router1.pem"), ("listen_private_key", "gateway1-router1-key.pem"),
            ("connect_certificate", "gateway1-router1.pem"), ("connect_private_key", "gateway1-router1-key.pem"), ("root_ca_certificate", "ours.pem"))}
        for key in ("listen_certificate", "listen_private_key", "connect_certificate", "connect_private_key", "root_ca_certificate"):
            tls[key] = "/etc/zenoh/tls/" + pathlib.Path(tls[key]).name
        self.router("gateway", json.dumps(config), files)

    def open(self, endpoint, cert=None, ca="ours"):
        tls = None
        if cert:
            tls = {"root_ca_certificate": str(self.d / "ours.pem"), "connect_certificate": str(self.d / f"{cert}.pem"),
                   "connect_private_key": str(self.d / f"{cert}-key.pem"), "enable_mtls": True, "verify_name_on_connect": False}
        session = _client(endpoint, tls)
        self.sessions.append(session)
        return session

    def close(self):
        for s in self.sessions:
            s.close()
        if self.containers:
            subprocess.run(["docker", "rm", "-f", *self.containers], capture_output=True)


def _listen(session, key):
    got = []
    sub = session.declare_subscriber(key, lambda s: got.append(str(s.key_expr)))
    time.sleep(1.5)
    return got, sub


def _until(got, key, send, seconds=30):
    """Send until it arrives: routes settle one hop after another."""
    end = time.time() + seconds
    while key not in got and time.time() < end:
        send()
        time.sleep(0.5)
    assert key in got, f"{key} never arrived; got {got}"


@pytest.fixture(scope="module")
def net():
    peer = _load("rin_peer", ROUTERIN / "tests" / "render.py").peer
    t2 = peer("u1-inter", out=[], into=["xx/org/u1-inter/**"])
    t2["commands"], t2["zenoh"]["raw"], t2["zenoh"]["peer_cert_names"] = True, True, ["u1-inter-router1"]
    north = peer("north", out=[], into=[f"{FORCE}/**"])
    with tempfile.TemporaryDirectory() as tmp:
        n = Net(pathlib.Path(tmp))
        try:
            n.swarms()
            n.routerin("rin", t2)
            n.routerin("rin-north", north)
            n.gateway()
            n.t2()
            time.sleep(6)
            n.hq = n.open(f"tcp/127.0.0.1:{n.ports['gw-local']}")            # a program on the gateway
            n.edge = n.open(f"tcp/127.0.0.1:{n.ports['t2']}")                # the edge behind the T2
            n.force = n.open(f"tls/127.0.0.1:{n.ports['rin-north']}", "north-router")
            yield n
        finally:
            n.close()


def test_tracks_raw_frames_and_status_reach_the_gateway_and_nothing_else_does(net):
    got, sub = _listen(net.hq, "xx/org/**")
    shared, shared_sub = _listen(net.hq, "from/**")
    admin, admin_sub = _listen(net.hq, "@/test/**")
    good = [f"{EDGE}/air/x/adsb/civ/aircraft/1/tracks/v1", f"{EDGE}/raw/asterix/cat48", f"{EDGE}/ctl/status", f"{EDGE}/_meta/streams"]
    for key in good:
        _until(got, key, lambda: net.edge.put(key, b"x"))
    bad = [f"{EDGE}/ctl/cmd", f"{EDGE}/ctl/other", f"{EDGE}/_meta/other", f"{EDGE}/_history/a", f"{EDGE}/video/a", "xx/org/u2-inter/radar1-edge/air/a",
           "xx/org/gateway1/air/a", "xx/org/u1-inter/air/a", "xx/org/u1-inter/**", f"{EDGE}/ctl/*", "xx/org/u1-inter/*/ctl/cmd",
           f"{EDGE}/_backfill/a", "from/xx/org/a", "@/test/a"]
    for key in bad:
        net.edge.put(key, b"x")
    _until(got, f"{EDGE}/air/x/last", lambda: net.edge.put(f"{EDGE}/air/x/last", b"x"))
    time.sleep(1)
    sub.undeclare()
    assert set(got) == set(good) | {f"{EDGE}/air/x/last"}
    assert shared == [] and admin == []
    shared_sub.undeclare(), admin_sub.undeclare()


def test_an_ordinary_force_sends_data_and_no_control(net):
    got, sub = _listen(net.hq, "xx/org/forces/**")
    _until(got, f"{FORCE}/air/a", lambda: net.force.put(f"{FORCE}/air/a", b"x"))
    for key in (f"{FORCE}/ctl/cmd", f"{FORCE}/ctl/status", f"{FORCE}/_meta/alive/x", f"{FORCE}/e-edge/ctl/status"):
        net.force.put(key, b"x")
    _until(got, f"{FORCE}/air/last", lambda: net.force.put(f"{FORCE}/air/last", b"x"))
    time.sleep(1)
    sub.undeclare()
    assert set(got) == {f"{FORCE}/air/a", f"{FORCE}/air/last"}


def test_the_gateway_learns_of_edges_behind_the_t2(net, monkeypatch):
    from api import fleet_pending, local_zenoh
    tokens = [net.edge.liveliness().declare_token(f"{root}/_meta/alive/cot") for root in (EDGE, NEW)]
    hidden = net.force.liveliness().declare_token(f"{FORCE}/e-edge/_meta/alive/cot")
    monkeypatch.setattr(local_zenoh, "open_local_session", lambda: _client(f"tcp/127.0.0.1:{net.ports['gw-local']}"))
    time.sleep(2)
    heard = fleet_pending._alive_behind("xx/org")
    assert fleet_pending.behind_roots(heard, "xx/org") == [EDGE, NEW]
    assert not [k for k in heard if k.startswith(FORCE)]
    for t in tokens + [hidden]:
        t.undeclare()


def test_a_command_reaches_a_listed_edge_and_its_answer_comes_back(net):
    wide, wide_sub = _listen(net.edge, "**")
    command, command_sub = _listen(net.edge, f"{EDGE}/ctl/cmd")
    unlisted, unlisted_sub = _listen(net.edge, f"{NEW}/ctl/cmd")
    answers, answer_sub = _listen(net.hq, f"{EDGE}/ctl/status")
    _until(command, f"{EDGE}/ctl/cmd", lambda: net.hq.put(f"{EDGE}/ctl/cmd", b"status"))
    _until(answers, f"{EDGE}/ctl/status", lambda: net.edge.put(f"{EDGE}/ctl/status", b"ok"))
    for key in (f"{NEW}/ctl/cmd", "xx/org/gateway1/air/a", f"{FORCE}/e-edge/ctl/cmd"):
        net.hq.put(key, b"x")
    net.hq.put(f"{EDGE}/ctl/cmd", b"again")
    time.sleep(2)
    assert unlisted == [] and set(command) == {f"{EDGE}/ctl/cmd"}
    assert {k for k in wide if not k.startswith(EDGE)} == set(), wide       # nothing of the gateway's ever comes down
    for s in (wide_sub, command_sub, unlisted_sub, answer_sub):
        s.undeclare()


@pytest.mark.parametrize("hop,cert", [("swarm1", "routerin1-none0"), ("gw", "swarm2-router1")])
def test_a_command_written_from_below_is_refused_at_every_hop(net, hop, cert):
    """A broken or taken router one hop down: the next one still refuses its command."""
    attacker = net.open(f"tls/127.0.0.1:{net.ports[hop]}", cert)
    got, sub = _listen(net.hq, "xx/org/u1-inter/**")
    _until(got, f"{EDGE}/air/{hop}", lambda: attacker.put(f"{EDGE}/air/{hop}", b"x"))
    for key in (f"{EDGE}/ctl/cmd", f"{EDGE}/ctl/*"):
        attacker.put(key, b"forged")
    _until(got, f"{EDGE}/air/{hop}-last", lambda: attacker.put(f"{EDGE}/air/{hop}-last", b"x"))
    time.sleep(1)
    sub.undeclare()
    assert set(got) == {f"{EDGE}/air/{hop}", f"{EDGE}/air/{hop}-last"}


def test_no_command_in_the_swarm_goes_up_to_the_gateway_whatever_its_root(net):
    """A swarm link allows everything. The gateway names only its listed edges, so the swarm is what keeps any other command from it."""
    swarm = net.open(f"tls/127.0.0.1:{net.ports['swarm1']}", "swarm2-router1")
    got, sub = _listen(net.hq, "**")
    _until(got, "xx/org/radar9-edge/air/first", lambda: swarm.put("xx/org/radar9-edge/air/first", b"x"))
    for root in ("xx/org/radar9-edge", "OLD/SP/SP-edge", NEW, "xx/org/sp/x-edge"):
        swarm.put(f"{root}/ctl/cmd", b"forged")
    swarm.put("OLD/SP/SP-edge/ctl/status", b"x")
    _until(got, "xx/org/radar9-edge/air/last", lambda: swarm.put("xx/org/radar9-edge/air/last", b"x"))
    time.sleep(1)
    sub.undeclare()
    assert [k for k in got if "/ctl/" in k] == []
