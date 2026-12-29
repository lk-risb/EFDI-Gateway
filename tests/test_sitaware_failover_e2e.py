"""SitaWare polls one address (HAProxy), two gateways stand behind it: it always gets the picture of the gateway that feeds, never an empty one.

The routers and the certificates of test_translate_lease_e2e.py, the real feed server on each gateway, and HAProxy with the lines of
docs/06-atak-and-sitaware-setup.md (read from there, so the docs are what is tested). Opt-in (EFDI_E2E=1, docker, openssl, the router image and an HAProxy image), about 150 s."""
import base64
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("zenoh")
from test_translate_lease_e2e import GWS, ROOT, SETTLE, _client, pytestmark, rig  # noqa: E402, F401

IMAGE = os.environ.get("EFDI_HAPROXY_TAG", "haproxy:3.2-alpine")
FEED = {"gateway3": 18083, "gateway4": 18084}
DOOR = 18088
GUIDE = (ROOT / "docs/06-atak-and-sitaware-setup.md").read_text()
HAPROXY = GUIDE.split("```haproxy\n", 1)[-1].split("```", 1)[0]
WARM = "20"
PICTURE = 3         # points: fast, slow, only-<gateway>
SLOW_S = 12         # a source that sends again more rarely than the settle time: a gateway that has just started has not heard it yet


def points(wait=5, names=False):
    login = "Basic " + base64.b64encode(b"u:p").decode()
    with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{DOOR}/nvg", headers={"Authorization": login}), timeout=wait) as answer:
        found = [e.attrib["uri"] for e in ET.fromstring(answer.read()) if e.tag.endswith("point")]
    return found if names else len(found)


@pytest.fixture
def feeds(rig):  # noqa: F811
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
        pytest.skip(f"no image {IMAGE}")
    procs, stop = {}, threading.Event()

    def start(gw, **more):
        state = rig["d"] / f"feed-{gw}"
        state.mkdir(exist_ok=True)
        env = dict(os.environ, POD_STATE_DIR=str(state), PARTNER_NAMESPACE=gw, DATA_NAMESPACE_PREFIX="xx/org/unit",
                   ZENOH_LOCAL_ENDPOINT=f"tcp/127.0.0.1:{GWS[gw][1]}", C2_FEED_SETTLE_S=SETTLE, C2_FEED_WARM_S=WARM, PYTHONUNBUFFERED="1", SITAWARE_FEED_ID="hq",
                   SITAWARE_HQ_NVG_BIND="127.0.0.1", SITAWARE_HQ_NVG_PORT=str(FEED[gw]), SITAWARE_HQ_NVG_USER="u", SITAWARE_HQ_NVG_PASS="p",
                   PYTHONPATH=":".join([str(ROOT / "transformer"), str(ROOT / "transformer" / "control")] + [str(ROOT / "compose" / p) for p in ("", "control", "generated", "generated/protocols")]),
                   **{"EFDI_LEASE_MEMBERS": ",".join(GWS), **more})
        procs[gw] = subprocess.Popen([sys.executable, str(ROOT / "compose/bridges/vendors/sitaware/sitaware_bridge.py"), "--direction", "out"], env=env,
                                     stdout=open(rig["d"] / f"feed-{gw}.out", "a"), stderr=subprocess.STDOUT, cwd=str(ROOT / "compose"))

    def sensors():
        sessions = {gw: _client(f"tcp/127.0.0.1:{GWS[gw][1]}") for gw in GWS}
        for turn in itertools.count():
            for gw, session in sessions.items():
                for name in (["fast"] if turn % (SLOW_S * 2) else ["fast", "slow", "only-" + gw]):
                    session.put(f"xx/org/unit/{gw}/air/radar/friendly/uav/unknown/{name}/tracks/v1",
                                json.dumps({"uid": name, "lat_deg": 54.7, "lon_deg": 25.3, "affiliation": "friendly", "_ts": time.time()}).encode())
            if stop.wait(0.5):
                break
        for session in sessions.values():
            session.close()
    folder = rig["d"] / "haproxy"
    folder.mkdir(exist_ok=True)
    config = HAPROXY.replace(":8088", f":{DOOR}", 1)
    for number, port in enumerate(FEED.values(), 1):
        config = config.replace(f"<GATEWAY_{number}>:8088", f"127.0.0.1:{port}")
    assert "<" not in config, config
    (folder / "haproxy.cfg").write_text("defaults\n    timeout connect 2s\n    timeout client 30s\n    timeout server 30s\n" + config)
    name = f"lease-haproxy-{os.getpid()}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network", "host", "-v", f"{folder}:/usr/local/etc/haproxy:ro", IMAGE], check=True, capture_output=True)
    sender = threading.Thread(target=sensors, daemon=True)
    sender.start()
    yield dict(start=start, procs=procs, log=lambda gw: (rig["d"] / f"feed-{gw}.out").read_text()[-3000:])
    stop.set()
    sender.join(5)
    for p in procs.values():
        p.kill()
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def poll(seconds):
    """(seconds since the start, points or the HTTP error) of each poll, four a second. SitaWare polls more slowly."""
    begin, seen = time.time(), []
    while time.time() - begin < seconds:
        try:
            got = points()
        except urllib.error.HTTPError as error:
            got = f"HTTP {error.code}"
        except OSError as error:
            got = type(error).__name__
        seen.append((round(time.time() - begin, 1), got))
        time.sleep(0.25)
    return seen


def settled(feeds, seconds=60):
    """Until gateway3, the lowest name, feeds the whole picture. When both start at once, either may be the first."""
    end = time.time() + seconds
    while time.time() < end:
        seen = poll(2)
        if {g for _, g in seen} == {PICTURE} and "only-gateway3" in str(points(names=True)).lower():
            return
    raise AssertionError((seen, {gw: feeds["log"](gw) for gw in feeds["procs"]}))


def unanswered(seen):
    return [x for x in seen if not isinstance(x[1], int)]


def router(gw, what):
    subprocess.run(["docker", what, f"lease-{gw}-{os.getpid()}"], check=True, capture_output=True)


def test_sitaware_keeps_its_picture_through_a_lost_gateway_and_its_return(feeds):
    for gw in GWS:
        feeds["start"](gw)
    settled(feeds)

    feeds["procs"]["gateway3"].send_signal(signal.SIGKILL)         # the lowest name holds the lease
    lost = poll(float(SETTLE) + 10)
    assert {g for _, g in lost if isinstance(g, int)} == {PICTURE}, ("less than the whole picture clears the map", lost, feeds["log"]("gateway4"))
    assert lost[-1][1] == PICTURE
    print(f"program killed; polls without an answer: {unanswered(lost)}")

    feeds["start"]("gateway3")                                      # it takes the lease again, but only with the whole picture
    again = poll(float(WARM) + 10)
    assert {g for _, g in again if isinstance(g, int)} == {PICTURE}, ("less than the whole picture clears the map", again, feeds["log"]("gateway3"))
    assert not unanswered(again)[2:], again
    assert "standing by, 0100-gateway3 holds it" in feeds["log"]("gateway4")
    assert "only-gateway3" in str(points(names=True)).lower()
    print(f"first gateway back; polls without an answer: {unanswered(again)}")


def test_a_gateway_that_falls_silent_is_replaced_when_its_lease_ends(feeds):
    """No closed connection tells anyone, as after a power cut or a cut line."""
    for gw in GWS:
        feeds["start"](gw)
    settled(feeds)
    router("gateway3", "pause")
    feeds["procs"]["gateway3"].send_signal(signal.SIGSTOP)
    try:
        lost = poll(40)
    finally:
        feeds["procs"]["gateway3"].send_signal(signal.SIGCONT)
        router("gateway3", "unpause")
    assert {g for _, g in lost if isinstance(g, int)} == {PICTURE}, ("less than the whole picture clears the map", lost, feeds["log"]("gateway4"))
    assert lost[-1][1] == PICTURE, lost
    print(f"gateway silent; without an answer from {unanswered(lost)[:1]} to {unanswered(lost)[-1:]}")


def test_two_gateways_that_both_feed_do_not_change_places_at_every_poll(feeds):
    """Without a member list, or with a cut between the sites, both answer: SitaWare must still see one of them only."""
    for gw in GWS:
        feeds["start"](gw, EFDI_LEASE_MEMBERS=gw)
    settled(feeds)
    seen = {str(sorted(points(names=True))) for _ in range(20)}
    assert len(seen) == 1 and "only-gateway3" in str(seen).lower(), seen
