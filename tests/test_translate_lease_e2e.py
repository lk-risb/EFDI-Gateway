"""Two gateways, one source: only one re-keys it, the other takes over when the first goes (feed_lease.Leases, ACL rule pod-lease).

Real gateway zenohd routers (rendered by api/router_config.py: strict mode, receive-only Upstream limit `out=**`) dial one plain TLS router that stands in
for the swarm; each gateway runs the real translated-ingest bridge for the same edge root, which publishes on the swarm router. Opt-in (EFDI_E2E=1,
docker, openssl, the router image), about 40 s.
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

SWARM = 17760      # EFDI-RouterIN tests use 17560-17562: both suites can run at the same time
GWS = {"gateway3": (17761, 17762), "gateway4": (17763, 17764)}      # name: (tls, local tcp)
EDGE = "xx/unit/e1-edge"
SETTLE = "2"


def _client(endpoint):
    c = zenoh.Config()
    c.insert_json5("mode", '"client"')
    c.insert_json5("connect/endpoints", json.dumps([endpoint]))
    c.insert_json5("scouting/multicast/enabled", "false")
    return zenoh.open(c)


@pytest.fixture(scope="module")
def rig():
    d = pathlib.Path(tempfile.mkdtemp(prefix="lease-e2e-"))
    ca(d, "ca1")
    for cn in ("swarm-x", *GWS):
        leaf(d, "ca1", cn, cn)
    names, procs = [], {}
    swarm_cfg = {"mode": "router", "listen": {"endpoints": [f"tls/127.0.0.1:{SWARM}", f"tcp/127.0.0.1:{SWARM + 30}"]},
                 "scouting": {"multicast": {"enabled": False}},
                 "transport": {"link": {"tls": {"root_ca_certificate": "/c/ca1.pem", "listen_certificate": "/c/swarm-x.pem", "listen_private_key": "/c/swarm-x-key.pem",
                                                "enable_mtls": True, "verify_name_on_connect": False}}}}
    (d / "swarm.json5").write_text(json.dumps(swarm_cfg))
    user = ["--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE]
    name = f"lease-swarm-{os.getpid()}"
    run_container(name, ["-v", f"{d}:/c:ro", *user, "-c", "/c/swarm.json5"])
    names.append(name)
    assert wait_port(SWARM)
    router_config.TEMPLATE_PATH = str(ROOT / "examples/zenoh-router.json5.tmpl")
    for gw, (tls_port, local_port) in GWS.items():
        tls = d / f"tls-{gw}"
        tls.mkdir()
        shutil.copy(d / f"{gw}.pem", tls / "pod-cert.pem")
        shutil.copy(d / f"{gw}-key.pem", tls / "pod-key.pem")
        shutil.copy(d / "ca1.pem", tls / "ca-roots.pem")
        fields = router_config.ConfigFields(mtls_port=tls_port, local_tcp_port=local_port, fabric_endpoint="", fabric_endpoints=[f"tls/127.0.0.1:{SWARM}"],
                                     fabric_tls_profile="efdi", partner_namespace=gw, inbound_namespace="xx/in", namespace_prefix="xx/org/unit",
                                     publish_prefix="xx/org/unit", verify_name_on_connect=False, plugins_loading_enabled=False,
                                     trusted_peers=["swarm-x"], upstream_limits=["swarm-x: out=**; confirm-tracks"])
        (d / f"{gw}.json5").write_text(router_config.render(fields))
        name = f"lease-{gw}-{os.getpid()}"
        run_container(name, ["-v", f"{d}/{gw}.json5:/etc/zenoh/config.json5:ro", "-v", f"{tls}:/etc/zenoh/tls:ro", *user, "-c", "/etc/zenoh/config.json5"])
        names.append(name)
        assert wait_port(local_port), f"{gw} router did not start"
    time.sleep(2)

    def start(gw):
        state = d / f"state-{gw}"
        state.mkdir(exist_ok=True)
        env = dict(os.environ, EFDI_LEASE_MEMBERS=",".join(GWS), POD_STATE_DIR=str(state), PARTNER_NAMESPACE=gw, DATA_NAMESPACE_PREFIX="xx/org/unit", TRANSLATED_ROOTS=EDGE,
                   ZENOH_LOCAL_ENDPOINT=f"tcp/127.0.0.1:{GWS[gw][1]}", C2_FEED_SETTLE_S=SETTLE, PYTHONUNBUFFERED="1",
                   PYTHONPATH=":".join([str(ROOT / "transformer"), str(ROOT / "transformer" / "control")] + [str(ROOT / "compose" / p) for p in ("", "control", "bridges/vendors/random")]))
        procs[gw] = subprocess.Popen([sys.executable, str(ROOT / "compose/bridges/vendors/random/translated_ingest_bridge.py")], env=env,
                                     stdout=open(d / f"{gw}.out", "w"), stderr=subprocess.STDOUT, cwd=str(ROOT / "compose"))

    yield dict(d=d, start=start, procs=procs)
    for p in procs.values():
        p.kill()
    for name in names:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_one_gateway_translates_and_the_other_takes_over(rig):
    for gw in GWS:
        rig["start"](gw)
    seen = {gw: [] for gw in GWS}
    sessions = {gw: _client(f"tcp/127.0.0.1:{local}") for gw, (_, local) in GWS.items()}
    subs = [sessions[gw].declare_subscriber(f"xx/org/unit/{gw}/**", lambda s, gw=gw: seen[gw].append(time.time())) for gw in GWS]
    source = _client(f"tcp/127.0.0.1:{SWARM + 30}")
    key = f"{EDGE}/air/radar/unknown/aircraft/unknown/1/tracks/v1"

    def send(seconds):
        end = time.time() + seconds
        while time.time() < end:
            source.put(key, json.dumps({"uid": "E2E-1", "lat": 54.7, "lon": 25.3}).encode())
            time.sleep(0.1)

    send(float(SETTLE) + 4)                         # listen-first, then exactly one holder
    for got in seen.values():
        got.clear()
    send(4)
    counts = {gw: len(got) for gw, got in seen.items()}
    holders = [gw for gw, n in counts.items() if n]
    assert len(holders) == 1, (counts, (rig["d"] / "gateway3.out").read_text(), (rig["d"] / "gateway4.out").read_text())
    holder = holders[0]
    other = next(gw for gw in GWS if gw != holder)
    assert counts[holder] >= 30

    rig["procs"][holder].send_signal(signal.SIGKILL)   # its session (and token) is gone; the other must take over
    killed = time.time()
    for got in seen.values():
        got.clear()
    send(float(SETTLE) + 12)
    assert seen[other], "the standby gateway never took over: " + (rig["d"] / f"{other}.out").read_text()
    takeover = seen[other][0] - killed
    assert takeover < float(SETTLE) + 12
    for got in seen.values():
        got.clear()
    send(3)
    assert len(seen[other]) >= 20 and not seen[holder], {gw: len(g) for gw, g in seen.items()}
    print("takeover after {:.1f} s".format(takeover))
    for sub in subs:
        sub.undeclare()
    for s in (*sessions.values(), source):
        s.close()
