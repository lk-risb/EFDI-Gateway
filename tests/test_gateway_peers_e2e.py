"""Gateway peers on real routers: two gateways replicate over their direct link alone, with no rule for them on the swarm.

Two gateway zenohd routers (rendered by api/router_config.py: strict mode, receive-only toward the swarm with `out=**`) list each other as Gateway peers
(gateway3 dials gateway4). Both dial a plain TLS router that stands in for the swarm and DENIES every lease token (`**/_lease/**`), so the lease can
only travel over the direct link, and mirroring can only travel there too (neither gateway sends its root up). Each gateway runs the real
translated-ingest bridge for one edge root published on the swarm stand-in. Opt-in (EFDI_E2E=1, docker, openssl, the router image), about 90 s.
"""
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
IMAGE = os.environ.get("EFDI_ZENOH_ROUTER_TAG", "efdi-zenoh-router:1.10.2-pq-crl-acl-3")
zenoh = pytest.importorskip("zenoh")
pytestmark = pytest.mark.skipif(
    os.environ.get("EFDI_E2E") != "1" or not shutil.which("docker") or not shutil.which("openssl")
    or subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0,
    reason="opt-in: EFDI_E2E=1, docker, openssl and the router image")

for k, v in dict(ZENOH_ADMIN_DB_USER="t", ZENOH_ADMIN_DB_PASSWORD="t", ZENOH_ADMIN_SECRET_KEY="t" * 40, PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(k, v)
for sub in ("compose/zenoh-admin", "compose", "compose/control"):
    sys.path.insert(0, str(ROOT / sub))
from api import router_config  # noqa: E402
from test_edge_fleet_e2e import ca, leaf, run_container, wait_port  # noqa: E402

SWARM = 17660
GWS = {"gateway3": (17661, 17662), "gateway4": (17663, 17664)}      # name: (tls, local tcp)
EDGE = "xx/sp/e1-edge"
SETTLE = "2"
NO_LEASE = {"enabled": True, "default_permission": "allow",
            "rules": [{"id": "no-lease", "messages": ["liveliness_token", "declare_liveliness_subscriber", "liveliness_query", "reply"],
                       "flows": ["ingress", "egress"], "permission": "deny", "key_exprs": ["**/_lease/**"]}],
            "subjects": [{"id": "all", "link_protocols": ["tls", "tcp"]}], "policies": [{"rules": ["no-lease"], "subjects": ["all"]}]}


def _client(endpoint):
    c = zenoh.Config()
    c.insert_json5("mode", '"client"')
    c.insert_json5("connect/endpoints", json.dumps([endpoint]))
    c.insert_json5("scouting/multicast/enabled", "false")
    return zenoh.open(c)


ZENOHD = ["--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE]


def gateway_router(d, gw, tls_port, local_port, endpoints=(f"tls/127.0.0.1:{SWARM}",), **settings):
    """One gateway's router, its access rules rendered as on a gateway. Returns the name of its container."""
    router_config.TEMPLATE_PATH = str(ROOT / "examples/zenoh-router.json5.tmpl")
    tls = d / f"tls-{gw}"
    tls.mkdir()
    shutil.copy(d / f"{gw}.pem", tls / "pod-cert.pem")
    shutil.copy(d / f"{gw}-key.pem", tls / "pod-key.pem")
    shutil.copy(d / "ca1.pem", tls / "ca-roots.pem")
    fields = router_config.ConfigFields(mtls_port=tls_port, local_tcp_port=local_port, fabric_endpoint="", fabric_endpoints=list(endpoints), fabric_tls_profile="efdi",
                                        partner_namespace=gw, inbound_namespace="xx/in", namespace_prefix="xx/org", publish_prefix="xx/org",
                                        verify_name_on_connect=False, plugins_loading_enabled=False, **settings)
    (d / f"{gw}.json5").write_text(router_config.render(fields))
    name = f"gwpeers-{gw}-{os.getpid()}"
    run_container(name, ["-v", f"{d}/{gw}.json5:/etc/zenoh/config.json5:ro", "-v", f"{tls}:/etc/zenoh/tls:ro", *ZENOHD, "-c", "/etc/zenoh/config.json5"])
    assert wait_port(local_port), f"{gw} router did not start"
    return name


@pytest.fixture(scope="module")
def rig():
    d = pathlib.Path(tempfile.mkdtemp(prefix="gwpeers-e2e-"))
    ca(d, "ca1")
    for cn in ("swarm-x", *GWS):
        leaf(d, "ca1", cn, cn)
    names, procs = [], {}
    swarm_cfg = {"mode": "router", "listen": {"endpoints": [f"tls/127.0.0.1:{SWARM}", f"tcp/127.0.0.1:{SWARM + 30}"]},
                 "scouting": {"multicast": {"enabled": False}}, "access_control": NO_LEASE,
                 "transport": {"link": {"tls": {"root_ca_certificate": "/c/ca1.pem", "listen_certificate": "/c/swarm-x.pem", "listen_private_key": "/c/swarm-x-key.pem",
                                                "enable_mtls": True, "verify_name_on_connect": False}}}}
    (d / "swarm.json5").write_text(json.dumps(swarm_cfg))
    name = f"gwpeers-swarm-{os.getpid()}"
    run_container(name, ["-v", f"{d}:/c:ro", *ZENOHD, "-c", "/c/swarm.json5"])
    names.append(name)
    assert wait_port(SWARM)
    peers = {"gateway3": [f"gateway4: tls/127.0.0.1:{GWS['gateway4'][0]}"], "gateway4": ["gateway3"]}      # one side dials
    routers = {}
    for gw in ("gateway4", "gateway3"):                 # the dialled one first
        names.append(gateway_router(d, gw, *GWS[gw], trusted_peers=["swarm-x"], upstream_limits=["swarm-x: out=**; confirm-tracks"], gateway_peers=peers[gw]))
        routers[gw] = names[-1]
    time.sleep(3)

    def start(gw):
        state = d / f"state-{gw}"
        state.mkdir(exist_ok=True)
        env = dict(os.environ, EFDI_LEASE_MEMBERS=",".join(GWS), POD_STATE_DIR=str(state), PARTNER_NAMESPACE=gw, DATA_NAMESPACE_PREFIX="xx/org", TRANSLATED_ROOTS=EDGE,
                   ZENOH_LOCAL_ENDPOINT=f"tcp/127.0.0.1:{GWS[gw][1]}", C2_FEED_SETTLE_S=SETTLE, PYTHONUNBUFFERED="1",
                   PYTHONPATH=":".join([str(ROOT / "transformer"), str(ROOT / "transformer" / "control")] + [str(ROOT / "compose" / p) for p in ("", "control", "bridges/vendors/random")]))
        env.pop("TRANSLATOR_CHECKS_MODULE", None)
        procs[gw] = subprocess.Popen([sys.executable, str(ROOT / "compose/bridges/vendors/random/translated_ingest_bridge.py")], env=env,
                                     stdout=open(d / f"{gw}.out", "a"), stderr=subprocess.STDOUT, cwd=str(ROOT / "compose"))

    yield dict(d=d, start=start, procs=procs, routers=routers)
    for p in procs.values():
        p.kill()
    for name in names:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _collect(session, key):
    got = []
    sub = session.declare_subscriber(key, lambda s: got.append(str(s.key_expr)))
    return got, sub


def test_a_track_of_one_gateway_reaches_the_other_over_the_direct_link(rig):
    g3, g4 = (_client(f"tcp/127.0.0.1:{GWS[gw][1]}") for gw in ("gateway3", "gateway4"))
    try:                                              # an open session keeps the interpreter from exiting: always close, also on a failure
        got, _sub = _collect(g3, "xx/org/gateway4/**")
        time.sleep(1.5)
        for _ in range(10):
            g4.put("xx/org/gateway4/air/x/unknown/aircraft/unknown/1/tracks/v1", b'{"uid": "M-1"}')
            time.sleep(0.1)
        time.sleep(1)
        assert len(got) >= 8, got                     # the swarm never carries it: both gateways are receive-only toward it
    finally:
        g3.close()
        g4.close()


def test_a_peer_cannot_write_into_the_other_root_nor_raw_or_commands(rig):
    g3, g4 = (_client(f"tcp/127.0.0.1:{GWS[gw][1]}") for gw in ("gateway3", "gateway4"))
    try:
        _denials(g3, g4)
    finally:
        g3.close()
        g4.close()


def _denials(g3, g4):
    own_root, raw, ctl = _collect(g4, "xx/org/gateway4/**"), _collect(g4, "xx/org/gateway3/raw/**"), _collect(g4, "xx/org/gateway3/ctl/**")
    control, _ = _collect(g4, "xx/org/gateway3/air/**")       # a key that does cross: proves the link is up during the test
    time.sleep(1.5)
    for _ in range(10):
        g3.put("xx/org/gateway4/air/x/unknown/aircraft/unknown/9/tracks/v1", b'{"uid": "FORGED"}')
        for key in ("xx/org/*/air/x/unknown/aircraft/unknown/9/tracks/v1", "xx/org/**"):      # a pattern that covers the other root
            g3.put(key, b'{"uid": "FORGED"}')
            g3.delete(key)
        g3.put("xx/org/gateway3/raw/asterix/cat48", b"\x30\x00\x03")
        g3.put("xx/org/gateway3/ctl/cmd", b"{}")
        g3.put("xx/org/gateway3/air/x/unknown/aircraft/unknown/2/tracks/v1", b'{"uid": "OK"}')
        time.sleep(0.1)
    time.sleep(1)
    assert control, "the peer link carried nothing, so the denials prove nothing"
    assert not own_root[0] and not raw[0] and not ctl[0], (own_root[0], raw[0], ctl[0])


def test_one_gateway_translates_over_the_direct_link_and_the_other_takes_over(rig):
    for gw in GWS:
        rig["start"](gw)
    sessions = {gw: _client(f"tcp/127.0.0.1:{local}") for gw, (_, local) in GWS.items()}
    source = _client(f"tcp/127.0.0.1:{SWARM + 30}")
    try:
        _translate_once(rig, sessions, source)
    finally:
        for s in (*sessions.values(), source):
            s.close()


def _translate_once(rig, sessions, source):
    seen = {gw: [] for gw in GWS}
    subs = [sessions[gw].declare_subscriber(f"xx/org/{gw}/**", lambda s, gw=gw: seen[gw].append(time.time())) for gw in GWS]
    key = f"{EDGE}/air/radar/unknown/aircraft/unknown/1/tracks/v1"

    def send(seconds):
        end = time.time() + seconds
        while time.time() < end:
            source.put(key, json.dumps({"uid": "E2E-1", "lat": 54.7, "lon": 25.3}).encode())
            time.sleep(0.1)

    def own(counts):
        # A gateway also mirrors the other's root (test above), so count only what each gateway's own bridge adopted: its own subscriber sees its
        # own root; the mirrored copy of the other root is a different key and is not in `seen[gw]`.
        return [gw for gw, n in counts.items() if n]

    send(float(SETTLE) + 4)
    for got in seen.values():
        got.clear()
    send(4)
    counts = {gw: len(got) for gw, got in seen.items()}
    holders = own(counts)
    logs = {gw: (rig["d"] / f"{gw}.out").read_text() for gw in GWS}
    assert len(holders) == 1, (counts, logs)        # the swarm denies every lease token: only the direct link can have told them apart
    holder = holders[0]
    other = next(gw for gw in GWS if gw != holder)

    rig["procs"][holder].send_signal(signal.SIGKILL)
    for got in seen.values():
        got.clear()
    send(float(SETTLE) + 12)
    assert seen[other], "the standby gateway never took over: " + (rig["d"] / f"{other}.out").read_text()
    for got in seen.values():
        got.clear()
    send(3)
    assert len(seen[other]) >= 20 and not seen[holder], {gw: len(g) for gw, g in seen.items()}

    # (d) the direct link goes away (the other gateway's router is paused): this gateway fails open and keeps translating
    rig["start"](holder)
    send(float(SETTLE) + 4)
    for got in seen.values():
        got.clear()
    send(4)
    now = own({gw: len(got) for gw, got in seen.items()})
    assert len(now) == 1, {gw: len(g) for gw, g in seen.items()}
    current = now[0]
    standby = next(gw for gw in GWS if gw != current)
    subprocess.run(["docker", "pause", rig["routers"][current]], check=True, capture_output=True)
    try:
        for got in seen.values():
            got.clear()
        send(float(SETTLE) + 18)                     # the paused router's link times out (lease 10 s), its token goes, the standby translates
        assert seen[standby], "with the peer gone the standby did not fail open: " + (rig["d"] / f"{standby}.out").read_text()
    finally:
        subprocess.run(["docker", "unpause", rig["routers"][current]], capture_output=True)
    for sub in subs:
        sub.undeclare()


T2 = "xx/org/u1-inter/r-edge"


@pytest.fixture(scope="module")
def one_path():
    """gateway5 has no link to the swarm: everything between them goes by way of gateway6. With both links Zenoh chooses, and a missing rule shows by chance only."""
    d, names = pathlib.Path(tempfile.mkdtemp(prefix="gwpath-e2e-")), []
    ca(d, "ca1")
    for cn in ("swarm-y", "gateway5", "gateway6"):
        leaf(d, "ca1", cn, cn)
    (d / "swarm.json5").write_text(json.dumps({
        "mode": "router", "listen": {"endpoints": [f"tls/127.0.0.1:{SWARM + 40}", f"tcp/127.0.0.1:{SWARM + 41}"]}, "scouting": {"multicast": {"enabled": False}},
        "transport": {"link": {"tls": {"root_ca_certificate": "/c/ca1.pem", "listen_certificate": "/c/swarm-y.pem", "listen_private_key": "/c/swarm-y-key.pem",
                                       "enable_mtls": True, "verify_name_on_connect": False}}}}))
    both = dict(trusted_peers=["swarm-y"], edge_routers=[T2, "xx/unit/a-edge"], share_keys=["from/xx/org/**"])
    try:
        names.append(f"gwpath-swarm-{os.getpid()}")
        run_container(names[-1], ["-v", f"{d}:/c:ro", *ZENOHD, "-c", "/c/swarm.json5"])
        assert wait_port(SWARM + 40)
        names.append(gateway_router(d, "gateway6", SWARM + 42, SWARM + 43, [f"tls/127.0.0.1:{SWARM + 40}"], gateway_peers=["gateway5"], **both))
        names.append(gateway_router(d, "gateway5", SWARM + 44, SWARM + 45, [], gateway_peers=[f"gateway6: tls/127.0.0.1:{SWARM + 42}"],
                                    removed_edges=["xx/org/u1-inter/gone-edge"], **both))
        time.sleep(3)
        yield {"swarm": SWARM + 41, "gateway6": SWARM + 43, "gateway5": SWARM + 45}
    finally:
        for name in names:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)


CROSSES = [("swarm", "gateway5", f"{T2}/raw/udp/ingress"), ("swarm", "gateway5", f"{T2}/ctl/status"), ("swarm", "gateway5", f"{T2}/air/x/tracks/v1"),
           ("swarm", "gateway5", "from/zz/air/x"), ("swarm", "gateway5", "zz/replay/x"), ("swarm", "gateway5", "xx/org/routerin1/lv/x"),
           ("gateway6", "gateway5", "xx/unit/a-edge/raw/udp/x"), ("gateway5", "gateway6", "xx/unit/a-edge/raw/udp/x"),
           ("gateway5", "swarm", "from/xx/org/tracks"), ("gateway5", "swarm", f"{T2}/ctl/cmd"),
           ("gateway6", "gateway5", "xx/org/gateway6/air/x/tracks/v1")]
STOPS = [("swarm", "gateway5", "xx/org/u1-inter/gone-edge/raw/udp/ingress"), ("gateway6", "gateway5", "xx/org/gateway6/raw/udp/x"),
         ("gateway6", "gateway5", "xx/org/gateway6/ctl/x"), ("gateway6", "gateway5", "xx/org/peer-lv/raw/asterix/cat48"),
         ("gateway6", "gateway5", "xx/org/gateway5/air/x/tracks/v1"), ("gateway5", "swarm", "xx/org/gateway5/raw/udp/x"),
         ("swarm", "gateway5", f"{T2}/ctl/cmd")]


def test_what_the_swarm_carries_also_goes_by_way_of_the_other_gateway(one_path):
    sessions = {who: _client(f"tcp/127.0.0.1:{port}") for who, port in one_path.items()}
    try:
        heard = {who: set() for who in sessions}
        for who, session in sessions.items():      # as the programs of a gateway ask, and a partner and the edge. With the sender: a session hears its own keys too
            for key in ("from/xx/org/**", f"{T2}/ctl/cmd", "xx/org/gateway5/**") if who == "swarm" else ("**",):
                session.declare_subscriber(key, lambda s, got=heard[who]: got.add((s.payload.to_string(), str(s.key_expr))))
        time.sleep(2)
        for _ in range(5):
            for source, _to, key in CROSSES + STOPS:
                sessions[source].put(key, source)
            time.sleep(0.2)
        time.sleep(1)
        assert [row for row in CROSSES if (row[0], row[2]) not in heard[row[1]]] == []
        assert [row for row in STOPS if (row[0], row[2]) in heard[row[1]]] == []
    finally:
        for session in sessions.values():
            session.close()
