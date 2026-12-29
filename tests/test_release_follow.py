"""The gateway follows the declared release: only inside the window, never twice at once, never again after a failure, never with a bad tag."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "control"))
import release_follow as rf  # noqa: E402


def at(hour, minute=0):
    return time.struct_time((2026, 11, 11, hour, minute, 0, 2, 315, 0))


def test_window_open_closed_wrapping_always_and_malformed():
    assert rf.in_window(at(3), "02:00-05:00") and not rf.in_window(at(5), "02:00-05:00") and not rf.in_window(at(1, 59), "02:00-05:00")
    assert rf.in_window(at(23), "22:00-04:00") and rf.in_window(at(3), "22:00-04:00") and not rf.in_window(at(12), "22:00-04:00")
    assert rf.in_window(at(12), "always") and not rf.in_window(at(3), "whenever") and not rf.in_window(at(3), "")


def test_decide_in_order():
    now = 10_000.0
    assert "no release" in rf.decide("", "v1", {}, now, True)
    assert rf.decide("v2", "v2", {}, now, True) == "already on it"
    assert rf.decide("v2", "v1", {"state": "running", "at": now - 60}, now, True) == "an update is running"
    assert rf.decide("v2", "v1", {"state": "running", "at": now - 99999}, now, True) == ""            # a stale marker does not block forever
    assert "not tried again" in rf.decide("v2", "v1", {"state": "done", "to": "v2", "rc": 1}, now, True)
    assert rf.decide("v3", "v1", {"state": "done", "to": "v2", "rc": 1}, now, True) == ""             # another tag is tried
    assert rf.decide("v2", "v1", {}, now, False) == "outside the maintenance window"
    assert rf.decide("v2", "v1", {}, now, True) == ""


def test_wanted_reads_only_a_sane_tag(tmp_path):
    (tmp_path / "zenoh").mkdir()
    path = tmp_path / "zenoh" / "release-wanted.json"
    for text, expect in (('{"release": "v0.2.0"}', "v0.2.0"), ('{"release": "--force"}', ""), ('{"release": "a b"}', ""), ('{"release": ""}', ""), ("garbage", "")):
        path.write_text(text)
        assert rf.wanted(tmp_path) == expect, text
    path.write_text(json.dumps({"release": 5}))
    assert rf.wanted(tmp_path) == ""


def test_an_operator_order_runs_one_at_a_time_and_now_still_needs_a_confirmed_release(tmp_path, monkeypatch):
    (tmp_path / "zenoh").mkdir()
    started = []
    starter = lambda root, state, tag, flags=None: started.append((tag, flags))     # noqa: E731
    monkeypatch.setattr(rf, "current_version", lambda root: "v1")
    assert rf.request(tmp_path, tmp_path, "now", 100.0, starter) == {"ok": False, "error": "no release declared or the canaries have not confirmed it"}
    (tmp_path / "zenoh" / "release-wanted.json").write_text('{"release": "v2"}')
    assert rf.request(tmp_path, tmp_path, "now", 100.0, starter) == {"ok": True, "started": "v2"}
    assert rf.request(tmp_path, tmp_path, "rollback", 100.0, starter) == {"ok": True, "started": "rollback"}
    assert rf.request(tmp_path, tmp_path, "os", 100.0, starter) == {"ok": True, "started": "os-patch"}
    assert started == [("v2", None), ("rollback", ["--rollback"]), ("os-patch", ["--os-only"])]
    (tmp_path / "last-gateway-update.json").write_text('{"state": "running", "at": 90}')
    assert rf.request(tmp_path, tmp_path, "rollback", 100.0, starter)["error"] == "an update is running"
    assert not rf.request(tmp_path, tmp_path, "format-disk", 99999.0, starter)["ok"]
