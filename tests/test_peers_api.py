"""The console's view of the relay-bridge's per-peer report."""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))

from api import peers as api_peers  # noqa: E402


def test_the_console_takes_the_relays_peer_report_and_lists_undecoded_peers_first():
    report = {"ts": 1.0, "max_peers": 64, "refused": {"x": 3}, "peers": {
        "pl": {"samples": 10, "bytes": 100, "kinds": {"json": 10}, "undecoded": 0, "last_ts": 100.0},
        "ro": {"samples": 4, "bytes": 40, "kinds": {"other": 4}, "undecoded": 4, "last_ts": 99.0}}}
    api_peers.remote(json.dumps(report).encode(), now=101.0)
    api_peers.remote(b"not json")                                             # ignored, the last good report stays
    view = api_peers.view(now=102.0)
    assert [r["name"] for r in view["peers"]] == ["ro", "pl"] and view["refused"] == {"x": 3} and view["peers"][1]["seen_s_ago"] == 2.0
