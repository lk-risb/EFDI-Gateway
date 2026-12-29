"""RawTap: a polled feed's bytes go out unchanged, once per change (plus a keepalive)."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))

from protocols.vendors.random import raw_tap  # noqa: E402


class _Session:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def put(self, key, body, **kw):
        if self.fail:
            raise RuntimeError("down")
        self.sent.append((key, body))


def test_bytes_unchanged_on_a_raw_key_once_per_change():
    s = _Session()
    tap = raw_tap.RawTap(s, "XX/ORG/", "dangausakis")
    body = b'{"a": 1,  "b":[2]}'
    assert tap.put("region-alerts", body)
    assert not tap.put("region-alerts", body)
    assert tap.put("region-alerts", body + b" ")
    assert s.sent[0] == ("XX/ORG/raw/dangausakis/region-alerts", body)
    assert len(s.sent) == 2


def test_keepalive_resends_a_quiet_feed(monkeypatch):
    s = _Session()
    tap = raw_tap.RawTap(s, "r", "x", keepalive_s=0)
    assert tap.put("f", b"1") and tap.put("f", b"1")


def test_name_is_made_safe_and_a_failed_put_never_raises():
    s = _Session()
    raw_tap.RawTap(s, "r", "x").put("a/b?c", b"1")
    assert s.sent[0][0] == "r/raw/x/a_b_c"
    assert raw_tap.RawTap(_Session(fail=True), "r", "x").put("f", b"1") is False
