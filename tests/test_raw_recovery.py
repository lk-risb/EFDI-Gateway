"""A raw-topic subscriber asks the edge's cache for what it missed (on by default, EFDI_RECOVER_RAW=0 turns it off); other topics are untouched."""

import json
import pathlib
import socket
import sys
import time

import pytest

zenoh = pytest.importorskip("zenoh")
import zenoh.ext  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/protocols/vendors/random", "compose/generated", "compose/generated/protocols"):
    sys.path.insert(0, str(ROOT / sub))

import gateway  # noqa: E402


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def fabric():
    port = _port()
    config = zenoh.Config()
    config.insert_json5("mode", '"router"')
    config.insert_json5("listen/endpoints", json.dumps([f"tcp/127.0.0.1:{port}"]))
    config.insert_json5("scouting/multicast/enabled", "false")
    router = zenoh.open(config)
    sessions = [router]

    def client():
        c = zenoh.Config()
        c.insert_json5("mode", '"client"')
        c.insert_json5("connect/endpoints", json.dumps([f"tcp/127.0.0.1:{port}"]))
        sessions.append(zenoh.open(c))
        return sessions[-1]

    yield client
    for session in reversed(sessions):
        session.close()


def _edge_publisher(session, key):
    return zenoh.ext.declare_advanced_publisher(
        session, key, cache=zenoh.ext.CacheConfig(max_samples=10),
        sample_miss_detection=zenoh.ext.MissDetectionConfig(heartbeat=2.0), publisher_detection=True)


def _listen(session, key):
    got = []
    gateway.subscribe(session, key, lambda s: got.append(bytes(s.payload)))
    time.sleep(1.5)
    return got


def test_a_raw_subscriber_recovers_cached_samples_by_default(fabric, monkeypatch):
    monkeypatch.delenv("EFDI_RECOVER_RAW", raising=False)
    publisher = _edge_publisher(fabric(), "EFDI/edge1/raw/asterix/cat48")
    for n in range(4):
        publisher.put(f"f{n}".encode())
    time.sleep(0.5)
    assert _listen(fabric(), "EFDI/edge1/raw/asterix/cat48") == [b"f0", b"f1", b"f2", b"f3"]


def test_it_can_be_switched_off_and_is_only_for_raw_topics(fabric, monkeypatch):
    monkeypatch.setenv("EFDI_RECOVER_RAW", "0")
    publisher = _edge_publisher(fabric(), "EFDI/edge1/raw/asterix/cat48")
    other = _edge_publisher(fabric(), "EFDI/edge1/land/x/tracks/v1")
    for n in range(3):
        publisher.put(f"f{n}".encode())
        other.put(f"t{n}".encode())
    time.sleep(0.5)
    assert _listen(fabric(), "EFDI/edge1/raw/asterix/cat48") == []         # switched off: nothing replayed
    monkeypatch.delenv("EFDI_RECOVER_RAW", raising=False)
    assert _listen(fabric(), "EFDI/edge1/land/x/tracks/v1") == []        # not a raw topic: the plain subscriber, nothing replayed
