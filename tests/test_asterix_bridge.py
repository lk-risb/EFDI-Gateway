import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose"
sys.path.insert(0, str(COMPOSE))
sys.path.insert(0, str(COMPOSE / "control"))

spec = importlib.util.spec_from_file_location(
    "asterix_bridge",
    COMPOSE / "bridges" / "vendors" / "asterix" / "asterix_bridge.py",
)
bridge = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(bridge)


class _Sample:
    def __init__(self, key: str, payload: bytes) -> None:
        self.key_expr = key
        self.payload = payload


class _Session:
    def __init__(self) -> None:
        self.puts = []

    def put(self, key, payload, *, encoding) -> None:
        self.puts.append((key, payload, encoding))


def _frame(category: int, body: bytes = b"\x80") -> bytes:
    return bytes([category]) + (len(body) + 3).to_bytes(2, "big") + body


def test_category_from_key_accepts_all_numeric_asterix_categories():
    root = "partner/org"
    assert bridge.category_from_key(
        "partner/org/raw/asterix/cat0", root
    ) == 0
    assert bridge.category_from_key(
        "partner/org/raw/asterix/cat255", root
    ) == 255

    with pytest.raises(ValueError):
        bridge.category_from_key("partner/org/raw/asterix/cat256", root)
    with pytest.raises(ValueError):
        bridge.category_from_key("partner/org/raw/asterix/cat48/extra", root)
    with pytest.raises(ValueError):
        bridge.category_from_key("other/raw/asterix/cat48", root)


def test_validate_frame_rejects_mismatched_category_and_length():
    bridge.validate_frame(_frame(48), 48)

    with pytest.raises(ValueError, match="contains CAT-48"):
        bridge.validate_frame(_frame(48), 34)
    with pytest.raises(ValueError, match="does not match"):
        bridge.validate_frame(b"\x30\x00\x20payload", 48)


def test_relay_preserves_frame_and_maps_to_local_root():
    session = _Session()
    recent = bridge.RecentFrames(ttl_s=1.0)
    frame = _frame(48, b"\x01\x02")
    sample = _Sample("remote/raw/asterix/cat48", frame)

    destination = bridge.relay_sample(
        session,
        sample,
        upstream_root="remote",
        local_root="local",
        recent=recent,
    )

    assert destination == "local/raw/asterix/cat48"
    assert session.puts[0][0] == destination
    assert session.puts[0][1] == frame


def test_relay_suppresses_immediate_reflection():
    session = _Session()
    recent = bridge.RecentFrames(ttl_s=1.0)
    sample = _Sample("same/raw/asterix/cat34", _frame(34))

    assert bridge.relay_sample(
        session,
        sample,
        upstream_root="same",
        local_root="same",
        recent=recent,
    )
    assert bridge.relay_sample(
        session,
        sample,
        upstream_root="same",
        local_root="same",
        recent=recent,
    ) is None
    assert len(session.puts) == 1


def test_the_whole_relay_says_what_passed_and_what_it_refused(monkeypatch, capsys):
    """Run whole: a reflection is not counted, a wrong frame is refused with its reason, a frame of an edge that another gateway decodes is left alone."""
    from protocols.vendors.random import edge_roots, feed_lease
    own, held, handlers = _Session(), [], {}
    own.close = lambda: None
    monkeypatch.setattr(bridge, "open_session", lambda *_, **__: own)
    monkeypatch.setattr(bridge, "UPSTREAM_ENDPOINT", "tcp/router.example:7448")
    monkeypatch.setattr(bridge, "UPSTREAM_ROOTS", ["xx/edge"])
    monkeypatch.setattr(bridge, "LOCAL_ROOT", "yy/own")
    monkeypatch.setattr(bridge, "subscribe", lambda _session, key, handler: handlers.setdefault(key, handler))
    monkeypatch.setattr(feed_lease, "Leases", lambda *_, **__: types.SimpleNamespace(holding=lambda root: root in held))

    class Follower:
        def __init__(self, open_one, *, always, never):
            self.roots, self.undeclare = always, lambda: None
            for root in always:
                open_one(root)

        def run(self):
            handler = handlers["xx/edge/raw/asterix/*"]
            handler(_Sample("xx/edge/raw/asterix/cat34", _frame(34)))
            held.append("xx/edge")
            for name, frame in (("cat48", _frame(48)), ("cat48", _frame(48)), ("cat34", _frame(48)), ("cat999", b"x")):
                handler(_Sample("xx/edge/raw/asterix/" + name, frame))
            for number in range(999):
                handler(_Sample("xx/edge/raw/asterix/cat62", _frame(62, number.to_bytes(2, "big"))))
            raise KeyboardInterrupt
    monkeypatch.setattr(edge_roots, "Follower", Follower)
    default = bridge.relay_sample.__kwdefaults__["local_root"]             # fixed when the module loads
    bridge.run()
    assert [key for key, *_ in own.puts[:2]] == [default + "/raw/asterix/cat48", default + "/raw/asterix/cat62"] and len(own.puts) == 1000
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("ASTERIX upstream") or "stopped" in line]
    assert lines[0] == "ASTERIX upstream relay: 1 frame(s), latest " + default + "/raw/asterix/cat48"
    assert lines[1].startswith("ASTERIX upstream frame rejected on xx/edge/raw/asterix/cat34: ") and "contains CAT-48" in lines[1]
    assert lines[2].startswith("ASTERIX upstream frame rejected on xx/edge/raw/asterix/cat999: ")
    assert lines[3:] == ["ASTERIX upstream relay: 1000 frame(s), latest " + default + "/raw/asterix/cat62", "ASTERIX Zenoh ingress stopped: 1000 relayed, 2 rejected"]
