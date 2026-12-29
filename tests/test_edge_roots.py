"""One list of edge routers (Config page "Edge routers"): the console writes it, the bridges follow it while they run."""
import json
import os
import pathlib
import socket
import subprocess
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))
from protocols.vendors.random import edge_roots  # noqa: E402


CAT34 = bytes([34, 0, 5, 1, 2])


class Subscriptions:
    def __init__(self):
        self.now = []

    def add(self, root):
        self.now.append(root)
        outer = self

        class One:
            def undeclare(self):
                outer.now.remove(root)
        return One()


@pytest.fixture
def file(tmp_path, monkeypatch):
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    (tmp_path / "zenoh").mkdir()
    return tmp_path / "zenoh" / "edge-roots"


def test_the_bridge_follows_the_list_without_a_restart(file):
    seen = Subscriptions()
    follower = edge_roots.Follower(seen.add, always=["xx/old/b-edge"])
    assert seen.now == ["xx/old/b-edge"]                                    # no list yet
    file.write_text("xx/org/a-edge\nxx/old/b-edge\n")
    follower.update()
    assert sorted(seen.now) == ["xx/old/b-edge", "xx/org/a-edge"]           # in both lists: taken once
    file.write_text("")
    follower.update()
    assert seen.now == ["xx/old/b-edge"]


def test_a_list_that_cannot_be_read_changes_nothing(file):
    seen = Subscriptions()
    file.write_text("xx/org/a-edge\n")
    follower = edge_roots.Follower(seen.add)
    file.unlink()
    follower.update()
    assert seen.now == ["xx/org/a-edge"]


def test_roots_that_translate_themselves_are_left_out(file):
    seen = Subscriptions()
    file.write_text("xx/org/a-edge\nxx/org/b-edge\n")
    edge_roots.Follower(seen.add, never=["xx/org/b-edge"])
    assert seen.now == ["xx/org/a-edge"]


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


TRACK = json.dumps({"uid": "aartos-1", "lat_deg": 54.5, "lon_deg": 25.2}).encode()
VIEW = "air/aartos/x/uav/unknown/aartos-1/tracks/v1"


@pytest.fixture
def rig(file, tmp_path):
    """A real Zenoh router and the real bridge scripts of gateway1 (prefix xx/org). start(script, **settings); send(key, payload) says on which keys something arrived."""
    zenoh = pytest.importorskip("zenoh")
    endpoint = f"tcp/127.0.0.1:{_free_port()}"
    config = zenoh.Config()
    for key, value in (("mode", "router"), ("listen/endpoints", [endpoint]), ("scouting/multicast/enabled", False)):
        config.insert_json5(key, json.dumps(value))
    env = {**{k: v for k, v in os.environ.items() if not k.startswith(("EDGE_", "TRANSLATED_", "NAMESPACE_", "DATA_NAMESPACE", "ASTERIX_", "RELAY_"))},
           "POD_STATE_DIR": str(tmp_path), "PARTNER_NAMESPACE": "gateway1", "DATA_NAMESPACE_PREFIX": "xx/org", "ZENOH_LOCAL_ENDPOINT": endpoint,
           "EDGE_ROOTS_CHECK_S": "0.2", "C2_FEED_SETTLE_S": "0",
           "PYTHONPATH": os.pathsep.join(str(ROOT / p) for p in
                                         ("transformer", "transformer/control", "compose/generated", "compose/generated/protocols", "compose", "compose/control"))}
    router, got, running = zenoh.open(config), [], []
    watch = router.declare_subscriber("**", lambda sample: got.append(str(sample.key_expr)))

    class Rig:
        address = endpoint

        def start(self, script, **settings):
            running.append(subprocess.Popen([sys.executable, str(ROOT / "compose/bridges/vendors" / script)], env={**env, **settings},
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

        def send(self, key, payload=TRACK):
            got.clear()
            router.put(key, payload, encoding=zenoh.Encoding.APPLICATION_JSON)
            time.sleep(0.4)
            return [k for k in got if "/_meta/" not in k and "/_lease/" not in k]

        def until(self, key, wanted, payload=TRACK):
            end = time.time() + 20
            while (seen := self.send(key, payload)) != wanted and time.time() < end:
                time.sleep(0.2)
            assert seen == wanted
    yield Rig()
    for process in running:
        process.terminate()
        process.wait(10)
    watch.undeclare()
    router.close()


def test_a_track_of_a_listed_edge_appears_once_under_the_gateway(file, rig):
    rig.start("random/translated_ingest_bridge.py")
    edge = "xx/org/a-edge/"
    file.write_text("xx/org/a-edge\n")
    rig.until(edge + VIEW, [edge + VIEW, "xx/org/gateway1/" + VIEW])
    assert rig.send(edge + "raw/aartos/a-edge-1", b"{}") == [edge + "raw/aartos/a-edge-1"]      # raw data is not taken
    file.write_text("")
    rig.until(edge + VIEW, [edge + VIEW])                                                        # taken off the list


def test_a_listed_edge_outside_our_prefix_is_not_a_peer_too(file, rig):
    rig.start("random/relay_bridge.py")
    rig.until("old/unit/b-edge/" + VIEW, ["old/unit/b-edge/" + VIEW, "xx/org/peer-old/" + VIEW])
    file.write_text("old/unit/b-edge\n")
    rig.until("old/unit/b-edge/" + VIEW, ["old/unit/b-edge/" + VIEW])
    assert len(rig.send("old/unit/c-edge/" + VIEW)) == 2                                         # another one there stays a peer


def test_radar_frames_of_a_listed_edge_are_read_and_our_own_are_not_read_back(file, rig):
    rig.start("asterix/asterix_bridge.py", ASTERIX_ZENOH_UPSTREAM_ENDPOINT=rig.address)
    file.write_text("xx/org/a-edge\n")
    rig.until("xx/org/a-edge/raw/asterix/cat34", ["xx/org/a-edge/raw/asterix/cat34", "xx/org/gateway1/raw/asterix/cat34"], CAT34)
    time.sleep(2.5)                                                                              # the memory for repeated frames is over
    own = "xx/org/gateway1/raw/asterix/cat34"
    assert rig.send(own, CAT34[:-1] + b"\x01") == [own]
