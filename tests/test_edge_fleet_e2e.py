"""Fake edge fleet on this machine: a real gateway zenohd (real ACL from api/router_access.py, mTLS, strict mode), edge zenohd routers and the real
EFDI-Edge UDP bridge. Opt-in (EFDI_E2E=1; needs docker, openssl, a build of compose/zenoh-router and ../EFDI-Edge), about 1.5 minutes.

Found on 2026-11-08: the edge buffer's cache queryable and liveliness token (`<key>/@adv/...`) are verbatim chunks that `<root>/**` does not
match, so the gateway ACL silently blocked every recovery after a cut link until `<root>/**/@adv/**` was allowed.
"""
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
EDGE = ROOT.parent / "EFDI-Edge"
# The router image compose builds (compose/zenoh-router: patched zenohd 1.10.2, hybrid post-quantum key exchange), built once if missing.
IMAGE = os.environ.get("EFDI_ZENOH_ROUTER_TAG", "efdi-zenoh-router:1.10.2-pq-crl-acl-3")
zenoh = pytest.importorskip("zenoh")


def _ready() -> bool:
    if os.environ.get("EFDI_E2E") != "1" or not EDGE.is_dir() or not shutil.which("docker") or not shutil.which("openssl"):
        return False
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0:
        return True
    return subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(ROOT / "compose" / "zenoh-router")],
                          capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _ready(), reason="opt-in: EFDI_E2E=1, docker, openssl, a build of compose/zenoh-router and ../EFDI-Edge")

PY = sys.executable
GW_TLS, GW_LOCAL = 17480, 17481
UGW_TLS, UGW_LOCAL = 17482, 17483      # the upstream rig's own gateway: the module-scoped fleet still holds 17480/17481 when it runs
DATA = "XX/ORG/gateway1"
for k, v in dict(ZENOH_ADMIN_DB_USER="t", ZENOH_ADMIN_DB_PASSWORD="t", ZENOH_ADMIN_SECRET_KEY="t" * 40, PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(k, v)
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "control"))
from api import router_config  # noqa: E402


def sh(*cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


def ca(d, name):
    sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}-key.pem", "-out", f"{name}.pem", "-days", "2", "-subj", f"/CN={name}", "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=d)


def leaf(d, ca_name, cn, out):
    sh("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{out}-key.pem", "-out", f"{out}.csr", "-subj", f"/CN={cn}", cwd=d)
    pathlib.Path(d, f"{out}.ext").write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth,clientAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")   # OpenSSL 4 no longer adds the key identifiers the strict chain check needs
    sh("openssl", "x509", "-req", "-in", f"{out}.csr", "-CA", f"{ca_name}.pem", "-CAkey", f"{ca_name}-key.pem", "-CAcreateserial", "-out", f"{out}.pem", "-days", "2", "-extfile", f"{out}.ext", cwd=d)


def run_container(name, args):
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network", "host", *args], check=True, capture_output=True)


def wait_port(port, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.3)
    return False


class Fleet:
    def __init__(self, tmp, edge_names, extra_certs=("SP-X-edge", "intruder", "zenoh_up")):
        self.d = pathlib.Path(tmp)
        self.edges = {}
        d = self.d
        ca(d, "ca1")
        leaf(d, "ca1", "gateway1", "server")
        self.names = list(edge_names)
        for n in self.names + list(extra_certs):
            leaf(d, "ca1", n, n)
        tls = d / "tls"
        tls.mkdir()
        shutil.copy(d / "server.pem", tls / "pod-cert.pem")
        shutil.copy(d / "server-key.pem", tls / "pod-key.pem")
        shutil.copy(d / "ca1.pem", tls / "ca-roots.pem")
        fields = router_config.ConfigFields(mtls_port=GW_TLS, local_tcp_port=GW_LOCAL, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                                     partner_namespace="gateway1", inbound_namespace="XX/CMD", namespace_prefix="XX/ORG",
                                     publish_prefix="XX/ORG", verify_name_on_connect=False, plugins_loading_enabled=False,
                                     edge_routers=[f"XX/UNIT/{n}" for n in self.names], trusted_peers=["zenoh_up"])
        router_config.TEMPLATE_PATH = str(ROOT / "examples/zenoh-router.json5.tmpl")
        (d / "gw.json5").write_text(router_config.render(fields))
        self.gw_name = f"e2e-gw-{os.getpid()}"
        self.procs = []
        self.start_gateway()

    def start_gateway(self):
        run_container(self.gw_name, ["-v", f"{self.d}/gw.json5:/etc/zenoh/config.json5:ro", "-v", f"{self.d}/tls:/etc/zenoh/tls:ro", "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE,
                                     "-c", "/etc/zenoh/config.json5"])
        assert wait_port(GW_TLS) and wait_port(GW_LOCAL), "gateway router did not come up"
        time.sleep(1)

    def stop_gateway(self):
        subprocess.run(["docker", "stop", "-t", "1", self.gw_name], capture_output=True)

    def add_edge(self, name, idx, enroll=False, extra_env=None, via=None):
        """edge zenohd (router) dialling the gateway with its certificate + the real EFDI-Edge UDP bridge on a loopback UDP port."""
        local, udp = 17500 + idx, 50100 + idx
        cfg = {"mode": "router", "listen": {"endpoints": [f"tcp/127.0.0.1:{local}"]}, "connect": {"endpoints": [f"tcp/127.0.0.1:{via}" if via else f"tls/127.0.0.1:{GW_TLS}"]},
               "scouting": {"multicast": {"enabled": False}},
               "transport": {"link": {"tls": {"root_ca_certificate": "/c/ca1.pem", "connect_certificate": f"/c/{name}.pem", "connect_private_key": f"/c/{name}-key.pem",
                                              "enable_mtls": True, "verify_name_on_connect": False}}}}
        (self.d / f"{name}.json5").write_text(json.dumps(cfg))
        cname = f"e2e-{name}-{os.getpid()}"
        run_container(cname, ["-v", f"{self.d}/{name}.json5:/etc/zenoh/config.json5:ro", "-v", f"{self.d}:/c:ro", "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE, "-c", "/etc/zenoh/config.json5"])
        assert wait_port(local), f"edge router {name} did not start"
        state = self.d / f"state-{name}"
        state.mkdir(exist_ok=True)
        if not enroll:      # approved: it has taken a command of the gateway before
            (state / "edge-control.counter").write_text("1\n")
        env = dict(os.environ, POD_STATE_DIR=str(state), PARTNER_NAMESPACE=name, DATA_NAMESPACE_PREFIX="XX/UNIT", ZENOH_LOCAL_ENDPOINT=f"tcp/127.0.0.1:{local}",
                   UDP_INGRESS_ALLOW_SOURCE="127.0.0.1", PYTHONUNBUFFERED="1",
                   PYTHONPATH=":".join(str(EDGE / p) for p in ("transformer", "transformer/control", "compose", "compose/control", "compose/bridges")), **(extra_env or {}))
        log = open(self.d / f"{name}-bridge.out", "w")
        p = subprocess.Popen([PY, str(EDGE / "compose/bridges/edge_udp_ingress_bridge.py"), "--bind", "127.0.0.1", "--port", str(udp)], env=env, stdout=log, stderr=subprocess.STDOUT,
                             cwd=str(EDGE / "compose"))
        self.procs.append(p)
        self.edges[name] = dict(local=local, udp=udp, container=cname, proc=p, state=state, log=self.d / f"{name}-bridge.out")
        time.sleep(2)
        return self.edges[name]

    def client(self, cert):
        c = zenoh.Config()
        c.insert_json5("mode", '"client"')
        c.insert_json5("connect/endpoints", json.dumps([f"tls/127.0.0.1:{GW_TLS}"]))
        for key, value in (("root_ca_certificate", str(self.d / "ca1.pem")), ("connect_certificate", str(self.d / f"{cert}.pem")), ("connect_private_key", str(self.d / f"{cert}-key.pem"))):
            c.insert_json5(f"transport/link/tls/{key}", json.dumps(value))
        c.insert_json5("transport/link/tls/enable_mtls", "true")
        c.insert_json5("transport/link/tls/verify_name_on_connect", "false")
        return zenoh.open(c)

    def local_session(self):
        c = zenoh.Config()
        c.insert_json5("mode", '"client"')
        c.insert_json5("connect/endpoints", json.dumps([f"tcp/127.0.0.1:{GW_LOCAL}"]))
        return zenoh.open(c)

    def close(self):
        for p in self.procs:
            p.terminate()
        for e in self.edges.values():
            subprocess.run(["docker", "rm", "-f", e["container"]], capture_output=True)
        subprocess.run(["docker", "rm", "-f", self.gw_name], capture_output=True)


def udp_send(port, data, n=1):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(n):
        s.sendto(data, ("127.0.0.1", port))
    s.close()


def listen(session, key):
    got = []
    sub = session.declare_subscriber(key, lambda s: got.append((str(s.key_expr), s.payload.to_bytes())))
    return got, sub


COT = b'<event version="2.0" uid="E2E-1" type="a-f-G-U-C" time="2026-11-08T20:00:00Z" start="2026-11-08T20:00:00Z" stale="2026-11-08T20:10:00Z" how="m-g"><point lat="54.7" lon="25.3" hae="0" ce="10" le="10"/><detail/></event>'
NVG = b'<nvg version="1.5"><point uri="p1" label="x" x="25.3" y="54.7"/></nvg>'
JSON = b'{"id": 1, "lat": 54.7, "lon": 25.3}'
ASTERIX48 = b"\x30\x00\x0a\x80\x00\x01\x02\x03\x04\x05"


@pytest.fixture(scope="module")
def fleet():
    with tempfile.TemporaryDirectory() as tmp:
        fl = Fleet(tmp, ["SP-A-edge", "SP-B-edge", "SP-C-edge", "SP-D-edge"])
        fl.add_edge("SP-A-edge", 0)
        fl.add_edge("SP-B-edge", 1)
        fl.add_edge("SP-C-edge", 2, extra_env={"EDGE_BUFFER_SAMPLES": "3"})          # a cache far smaller than the cut below
        fl.add_edge("SP-D-edge", 3, enroll=True)
        try:
            yield fl
        finally:
            fl.close()


def test_datagrams_reach_the_gateway_and_an_edge_cannot_cross_lines(fleet):
    gw = fleet.local_session()
    got_a, _a = listen(gw, "XX/UNIT/SP-A-edge/**")     # per edge, like the real layers: a wider subscription is not announced to the edge
    got_b, _b = listen(gw, "XX/UNIT/SP-B-edge/**")
    gwdata, _g = listen(gw, f"{DATA}/**")
    time.sleep(1.5)
    for edge in ("SP-A-edge", "SP-B-edge"):
        for datagram in (COT, NVG, JSON, ASTERIX48):
            udp_send(fleet.edges[edge]["udp"], datagram)
    time.sleep(3)
    assert {"raw/udp/ingress", "raw/asterix/cat48"} <= {k.split("SP-A-edge/")[1] for k, _ in got_a}
    a = fleet.client("SP-A-edge")
    heard, _h = listen(a, "**")
    time.sleep(1)
    a.put("XX/UNIT/SP-B-edge/tracks/v1", b"via-mesh-for-B")                                      # edge mesh relay (2026-11-11): listed edges may carry each other's data
    a.put("XX/UNIT/SP-B-edge/ctl/cmd", b"forged-command-for-B")                                  # but never a command: that key is the gateway's alone
    a.put(f"{DATA}/air/spoof/tracks/v1", b"forged-gateway-track")
    for key in ("XX/UNIT/SP-B-edge/ctl/*", "XX/UNIT/SP-B-edge/**", "XX/UNIT/*/ctl/cmd"):           # one write on a pattern reaches every key it covers
        a.put(key, b"forged-command-for-B")
    for key in ("XX/ORG/*/air/spoof/tracks/v1", "XX/**", "**"):
        a.put(key, b"forged-gateway-track")
    gw.put(f"{DATA}/air/real/tracks/v1", b"gateway-secret-track")
    gw.put("XX/UNIT/SP-A-edge/tracks/v1", b"data-down-to-a")
    time.sleep(2)
    assert any(p == b"via-mesh-for-B" for _, p in got_b)
    assert not any(p == b"forged-command-for-B" for _, p in got_b)
    assert not any(p == b"forged-gateway-track" for _, p in gwdata)
    assert not any(p in (b"gateway-secret-track", b"data-down-to-a") for _, p in heard)        # send-only: nothing comes down
    for cert in ("SP-X-edge", "intruder"):                                                      # a valid CA is not enough: not on the list, no access
        c = fleet.client(cert)
        c.put(f"{DATA}/air/rogue/tracks/v1", b"rogue")
        c.close()
    time.sleep(1.5)
    assert not any(p == b"rogue" for _, p in gwdata)
    a.close()


def test_hostile_datagrams_flood_and_the_enrolment_gate(fleet):
    gw = fleet.local_session()
    got_a, _a = listen(gw, "XX/UNIT/SP-A-edge/**")
    got_d, _d = listen(gw, "XX/UNIT/SP-D-edge/**")
    time.sleep(1.5)
    edge = fleet.edges["SP-A-edge"]
    udp_send(edge["udp"], COT, 30000)
    udp_send(edge["udp"], b"\x00" * 65000)
    udp_send(edge["udp"], b"")
    udp_send(edge["udp"], os.urandom(1400), 50)
    udp_send(edge["udp"], b"<event><unclosed", 20)
    udp_send(edge["udp"], b"\x30\xff\xff" + os.urandom(100), 20)
    time.sleep(4)
    assert edge["proc"].poll() is None
    before = len(got_a)
    udp_send(edge["udp"], JSON)
    time.sleep(1.5)
    assert len(got_a) > before and "Traceback" not in edge["log"].read_text()
    d = fleet.edges["SP-D-edge"]
    udp_send(d["udp"], COT, 5)
    time.sleep(1.5)
    assert not [k for k, _ in got_d if "raw/udp/ingress" in k]                                  # not enrolled: nothing leaves
    (d["state"] / "edge-control.counter").write_text("1\n")
    time.sleep(1.5)
    udp_send(d["udp"], COT, 5)
    time.sleep(2)
    assert [k for k, _ in got_d if "raw/udp/ingress" in k]


def test_samples_sent_during_a_cut_link_are_recovered(fleet):
    from protocols.vendors.random.gateway import subscribe
    gw = fleet.local_session()
    recovered = []
    subscribe(gw, "XX/UNIT/SP-B-edge/raw/udp/ingress", lambda s: recovered.append(s.payload.to_bytes()))
    time.sleep(1.5)
    edge = fleet.edges["SP-B-edge"]
    fleet.stop_gateway()
    time.sleep(1)
    for i in range(20):
        udp_send(edge["udp"], b'{"cut-seq": %d}' % i)
        time.sleep(0.1)
    fleet.start_gateway()
    time.sleep(14)
    seqs = {int(m) for p in recovered for m in re.findall(rb'"cut-seq": (\d+)', p)}
    assert len(seqs) >= 15, sorted(seqs)


def test_the_map_hears_an_edges_stream_report(fleet):
    """The gateway's own subscription for a listed edge (api/downstream.listen_to) is what lets the report through: a wide pattern alone is no declaration the edge accepts."""
    from api import downstream
    gw = fleet.local_session()
    heard = []
    wide = gw.declare_subscriber("**/_meta/streams", lambda sample: heard.append(str(sample.key_expr)))
    downstream.listen_to(gw, ["XX/UNIT/SP-C-edge"], set())
    edge, deadline = fleet.edges["SP-C-edge"], time.time() + 40
    while time.time() < deadline and "XX/UNIT/SP-C-edge/_meta/streams" not in heard:
        udp_send(edge["udp"], b'{"map": 1}')
        time.sleep(1)
    assert "XX/UNIT/SP-C-edge/_meta/streams" in heard, heard


def _missed_total(stats_dir):
    folder = pathlib.Path(stats_dir) / "missed"
    return sum(json.loads(f.read_text())["samples_missed"] for f in folder.glob("*.json")) if folder.is_dir() else 0


def test_a_cut_longer_than_the_cache_is_counted_as_missed(fleet, tmp_path, monkeypatch):
    """The edge keeps only the last 3 samples; 20 go out while the link is cut. The gateway must count what it could not get back."""
    from protocols.vendors.random import data_stats, gateway
    monkeypatch.setattr(data_stats, "_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(data_stats, "_missed", {})
    gw = fleet.local_session()
    got = []
    gateway.subscribe(gw, "XX/UNIT/SP-C-edge/raw/udp/ingress", lambda s: got.append(s.payload.to_bytes()))
    time.sleep(1.5)
    edge = fleet.edges["SP-C-edge"]
    udp_send(edge["udp"], b'{"cut-seq": 100}')           # one before the cut: a subscriber can only tell it lost samples from a source whose numbering it has seen
    time.sleep(1)
    fleet.stop_gateway()
    time.sleep(1)
    for i in range(20):
        udp_send(edge["udp"], b'{"cut-seq": %d}' % i)
        time.sleep(0.1)
    fleet.start_gateway()
    time.sleep(14)
    seqs = {int(m) for p in got for m in re.findall(rb'"cut-seq": (\d+)', p)} - {100}
    lost = 20 - len(seqs)
    assert lost > 0, "the cache was larger than expected"
    assert _missed_total(tmp_path) == lost, (sorted(seqs), _missed_total(tmp_path))


def test_a_fully_recovered_cut_counts_nothing_missed(fleet, tmp_path, monkeypatch):
    from protocols.vendors.random import data_stats, gateway
    monkeypatch.setattr(data_stats, "_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(data_stats, "_missed", {})
    gw = fleet.local_session()
    got = []
    gateway.subscribe(gw, "XX/UNIT/SP-B-edge/raw/udp/ingress", lambda s: got.append(s.payload.to_bytes()))
    time.sleep(1.5)
    edge = fleet.edges["SP-B-edge"]
    fleet.stop_gateway()
    time.sleep(1)
    for i in range(20):
        udp_send(edge["udp"], b'{"ok-seq": %d}' % i)
        time.sleep(0.1)
    fleet.start_gateway()
    time.sleep(14)
    seqs = {int(m) for p in got for m in re.findall(rb'"ok-seq": (\d+)', p)}
    assert len(seqs) >= 15 and _missed_total(tmp_path) == 20 - len(seqs)


import contextlib


@contextlib.contextmanager
def upstream_rig(d, limits, mutate=None):
    """A real gateway zenohd that DIALS OUT to a second zenohd standing in for an upstream router (cert name zenoh_up).
    Yields (gateway session, upstream session, keys the gateway heard, keys the upstream heard). `mutate(cfg)` edits the parsed gateway config."""
    import json5
    up_tls, up_tcp = 17490, 17491
    ca(d, "ca1"), leaf(d, "ca1", "gateway1", "server"), leaf(d, "ca1", "zenoh_up", "up")
    (d / "tls").mkdir()
    for src, dst in (("server.pem", "pod-cert.pem"), ("server-key.pem", "pod-key.pem"), ("ca1.pem", "ca-roots.pem")):
        shutil.copy(d / src, d / "tls" / dst)
    (d / "up.json5").write_text(json.dumps({
        "mode": "router", "listen": {"endpoints": [f"tls/127.0.0.1:{up_tls}", f"tcp/127.0.0.1:{up_tcp}"]}, "scouting": {"multicast": {"enabled": False}},
        "transport": {"link": {"tls": {"root_ca_certificate": "/c/ca1.pem", "listen_certificate": "/c/up.pem", "listen_private_key": "/c/up-key.pem",
                                       "enable_mtls": True, "verify_name_on_connect": False}}}}))
    fields = router_config.ConfigFields(mtls_port=UGW_TLS, local_tcp_port=UGW_LOCAL, fabric_endpoint="", fabric_endpoints=[f"tls/127.0.0.1:{up_tls}"],
                                 fabric_tls_profile="efdi", partner_namespace="gateway1", inbound_namespace="XX/CMD", namespace_prefix="XX/ORG",
                                 publish_prefix="XX/ORG", verify_name_on_connect=True, plugins_loading_enabled=False, trusted_peers=["zenoh_up"],
                                 upstream_limits=limits)
    router_config.TEMPLATE_PATH = str(ROOT / "examples/zenoh-router.json5.tmpl")
    rendered = router_config.render(fields)
    if mutate:
        cfg = json5.loads(rendered)
        mutate(cfg)
        rendered = json.dumps(cfg)
    (d / "gw.json5").write_text(rendered)
    names = [f"e2e-up-{os.getpid()}", f"e2e-ugw-{os.getpid()}"]
    sessions = []
    try:
        run_container(names[0], ["-v", f"{d}/up.json5:/etc/zenoh/config.json5:ro", "-v", f"{d}:/c:ro", "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE, "-c", "/etc/zenoh/config.json5"])
        assert wait_port(up_tcp)
        run_container(names[1], ["-e", "RUST_LOG=" + os.environ.get("EFDI_E2E_RUST_LOG", "info"), "-v", f"{d}/gw.json5:/etc/zenoh/config.json5:ro",
                                 "-v", f"{d}/tls:/etc/zenoh/tls:ro", "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE, "-c", "/etc/zenoh/config.json5"])
        assert wait_port(UGW_LOCAL)
        time.sleep(3)

        def session(port):
            c = zenoh.Config()
            c.insert_json5("mode", '"client"')
            c.insert_json5("connect/endpoints", json.dumps([f"tcp/127.0.0.1:{port}"]))
            sessions.append(zenoh.open(c))
            return sessions[-1]

        gateway, upstream = session(UGW_LOCAL), session(up_tcp)
        up_heard, gw_heard = [], []
        subs = [upstream.declare_subscriber(f"{DATA}/**", lambda s: up_heard.append(str(s.key_expr))),
                gateway.declare_subscriber(f"{DATA}/**", lambda s: gw_heard.append(str(s.key_expr)))]
        time.sleep(2)
        yield gateway, upstream, gw_heard, up_heard
        del subs
    finally:
        if os.environ.get("EFDI_E2E_LOG"):
            logs = subprocess.run(["docker", "logs", names[1]], capture_output=True, text=True)
            pathlib.Path(os.environ["EFDI_E2E_LOG"]).write_text(logs.stdout + logs.stderr)
        for name in names:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        for sess in sessions:
            sess.close()


def test_upstream_limits_hold_on_a_link_the_gateway_dialled_out(tmp_path):
    """The deny of `upstream_limits` is matched on the certificate name of a router the gateway itself connects to (not only one that
    connects in) and leaves the other track views alone. Checked 2026-11-09 with name checking on and off. Since 2026-12-09 nothing an
    upstream sends into this pod's own data root is accepted at all (`pod-upstream-no-own-write`), so an `in=` limit there is covered."""
    with upstream_rig(tmp_path, ["zenoh_up: out=raw/**; in=ctl/**"]) as (gateway, upstream, gw_heard, up_heard):
        for key in ("raw/x", "air/t1/tracks/v1", "ctl/z"):
            gateway.put(f"{DATA}/{key}", b"out")
        for key in ("raw/y", "air/u1/tracks/v1", "ctl/w"):
            upstream.put(f"{DATA}/{key}", b"in")
        time.sleep(2)
        # a session hears its own puts locally: read each side's keys that the OTHER side sent
        assert {k.removeprefix(DATA + "/") for k in up_heard} >= {"air/t1/tracks/v1", "ctl/z"}
        assert f"{DATA}/raw/x" not in up_heard
        assert not {k.removeprefix(DATA + "/") for k in gw_heard} & {"air/u1/tracks/v1", "raw/y", "ctl/w"}


def test_a_write_on_a_pattern_does_not_get_past_the_deny_rules(tmp_path):
    """One put or delete on `XX/**` reaches every subscriber below it. The stock router checks only whether the denied keys contain the written
    one, which a wider pattern never satisfies, so it let an upstream delete all our tracks (zenohd-acl-deny-overlap-1.10.2.patch, 2026-12-22)."""
    with upstream_rig(tmp_path, []) as (gateway, upstream, _gw_heard, _up_heard):
        ours, foreign = [], []
        subs = [gateway.declare_subscriber(f"{DATA}/**", lambda s: ours.append((str(s.kind), str(s.key_expr)))),
                gateway.declare_subscriber("yy/**", lambda s: foreign.append((str(s.kind), str(s.key_expr))))]
        time.sleep(1.5)
        for key in ("XX/ORG/*/air/u1/tracks/v1", "XX/ORG/gateway1/**", "XX/**", "*/ORG/**", "**"):
            upstream.put(key, b"in")
            upstream.delete(key)
        upstream.put("yy/other/air/u1/tracks/v1", b"in")      # the link carries what is not ours, a pattern too
        upstream.delete("yy/other/**")
        time.sleep(2)
        del subs
        assert ours == []
        assert len(foreign) == 2, foreign


def test_a_receive_only_gateway_sends_nothing_up(tmp_path):
    """The swarm uplink setting (2026-12-09): the gateway only receives. `out=**; confirm-tracks` stops every key under the data
    root toward that upstream, track views included."""
    with upstream_rig(tmp_path, ["zenoh_up: out=**; confirm-tracks"]) as (gateway, upstream, gw_heard, up_heard):
        partner_heard = []
        sub = gateway.declare_subscriber("pl/**", lambda s: partner_heard.append(str(s.key_expr)))
        time.sleep(1)
        for key in ("raw/x", "air/t1/tracks/v1", "ctl/z"):
            gateway.put(f"{DATA}/{key}", b"out")
        upstream.put("pl/replay/tracks/v1", b"in")      # what the swarm carries from others still reaches the gateway
        time.sleep(2)
        assert not [k for k in up_heard if k.startswith(DATA + "/")]
        assert "pl/replay/tracks/v1" in partner_heard
        del sub


def test_downsampling_caps_a_feed_on_a_link_the_gateway_dialled_out(tmp_path):
    """Zenoh's own `downsampling` caps the rate of chosen keys toward the upstream router without blocking them (load control when the load is
    not known yet). Other keys, and the same key on the local link, are not slowed. Checked 2026-11-10 on zenohd 1.9.0."""
    def add(cfg):
        cfg["downsampling"] = [{"id": "up-raw", "flows": ["egress"], "link_protocols": ["tls"], "messages": ["put"],
                                "rules": [{"key_expr": f"{DATA}/raw/**", "freq": 5.0}]}]
    with upstream_rig(tmp_path, [], add) as (gateway, upstream, gw_heard, up_heard):
        for _ in range(100):
            gateway.put(f"{DATA}/raw/x", b"r")
            gateway.put(f"{DATA}/air/t1/tracks/v1", b"t")
            time.sleep(0.02)
        time.sleep(2)
        raw, tracks = up_heard.count(f"{DATA}/raw/x"), up_heard.count(f"{DATA}/air/t1/tracks/v1")
        local_raw = gw_heard.count(f"{DATA}/raw/x")
        print("downsampling result:", dict(raw=raw, tracks=tracks, local_raw=local_raw))
        assert tracks == 100 and local_raw == 100
        assert 0 < raw <= 25, raw
