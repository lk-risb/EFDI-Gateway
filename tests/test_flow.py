"""Live traffic view: rates, feeds, distinct keys, and a payload inspector that never keeps raw or control payloads."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

import pytest  # noqa: E402
from api import flow  # noqa: E402

SLOT = "f2121acad40b27c52728fa461b63a5d7"
TRACK = f"{SLOT}/efdi/air/096-231/radar/unknown/aircraft/unknown/010236/tracks/v1"


@pytest.fixture(autouse=True)
def clean():
    flow._events.clear(); flow._buckets.clear(); flow._keys.clear(); flow._first_seen.clear()
    flow._seq = 0; flow._keys_capped = False; flow._last_prune = 0.0
    yield


def test_payload_is_kept_for_published_keys_and_never_for_raw_control_or_admin_keys():
    assert flow.inspectable(TRACK)
    for key in (f"{SLOT}/raw/asterix/cat34", f"{SLOT}/ctl/cmd", f"{SLOT}/_meta/streams", "@/abc/router", f"{SLOT}/_history/x"):
        assert not flow.inspectable(key), key
    flow.record(f"{SLOT}/raw/asterix/cat34", 5, payload=lambda: b"SECRET", now=100.0)
    flow.record(TRACK, 7, payload=lambda: b'{"a":1}', now=100.0)
    rows = flow.recent()
    assert [r["inspectable"] for r in rows] == [False, True] and rows[0]["fmt"] == "hidden" and rows[1]["fmt"] == "json"
    assert flow.one(1)["text"] is None and flow.one(1)["hex"] is None                # the raw frame is counted, never shown
    assert flow.one(2)["text"] == '{"a":1}' and flow.one(2)["hex"] == b'{"a":1}'.hex()
    assert flow.one(99) is None


def test_rates_buckets_groups_and_distinct_keys():
    for i in range(3):
        flow.record(TRACK, 100, now=1000.0 + i)
    flow.record(f"{SLOT}/efdi/air/trackfusion/fused/unknown/aircraft/tracks/v1", 50, now=1002.5)
    s = flow.summary(now=1002.9)
    assert s["events_per_s_60"][-3:] == [1, 1, 2] and s["bytes_per_s_60"][-1] == 150 and len(s["events_per_s_60"]) == 60
    assert s["events_5m"] == 4 and len(s["events_per_5s_300"]) == 60
    top = s["groups"][0]
    assert top["group"] == f"{SLOT}/efdi/air/096-231/radar" and top["events"] == 3 and top["bytes"] == 300
    assert s["distinct_keys_24h"] == 2 and s["new_keys_last_hour"] == 2
    assert flow.summary(now=1002.9 + 400)["events_5m"] == 0                          # old seconds fall out of the window
    assert flow.summary(now=1002.9 + 80000)["distinct_keys_24h"] == 2               # seen within 24 h: still counted
    assert flow.summary(now=1002.9 + 90000)["distinct_keys_24h"] == 0               # unseen for 24 h: forgotten at the next prune


def test_the_event_ring_is_bounded_and_after_returns_only_newer():
    for i in range(flow.EVENTS_MAX + 20):
        flow.record(TRACK, 1, now=2000.0)
    rows = flow.recent(limit=flow.EVENTS_MAX)
    assert len(rows) == flow.EVENTS_MAX and rows[0]["seq"] == 21
    assert [r["seq"] for r in flow.recent(after=flow._seq - 2)] == [flow._seq - 1, flow._seq]
    assert flow.one(1) is None                                                       # fell off the ring


def test_payload_is_cut_and_marked_truncated():
    flow.record(TRACK, 10_000, payload=lambda: b"x" * 10_000, now=3000.0)
    event = flow.one(1)
    assert len(event["text"]) == flow.PAYLOAD_MAX and event["truncated"] is True


def test_key_matching_follows_zenoh_wildcards():
    assert flow.key_matches(f"{SLOT}/efdi/air/096-231/radar/unknown/aircraft/unknown/*/tracks/v1", TRACK)
    assert flow.key_matches(f"{SLOT}/**", TRACK) and flow.key_matches("**/tracks/v1", TRACK)
    assert not flow.key_matches(f"{SLOT}/efdi/air/*/tracks/v1", TRACK) and not flow.key_matches(f"{SLOT}/efdi", TRACK)
    assert flow.key_matches("a/**", "a") and not flow.key_matches("a/*", "a")
    # as Zenoh does it: no wildcard reaches a segment that starts with @ (an ACL that says a/** says nothing about a/@adv/x), $* is a part
    assert not flow.key_matches("a/**", "a/@adv/x") and not flow.key_matches("a/*/x", "a/@adv/x") and flow.key_matches("a/@adv/**", "a/@adv/x")
    assert flow.key_matches("p/peer-$*/x", "p/peer-pl/x") and not flow.key_matches("p/peer-$*/x", "p/gateway1/x")


def test_traffic_under_an_edge_namespace_is_attributed_to_that_edge_and_a_silent_edge_still_shows():
    flow.set_edge_roots(["XX/UNIT/A-EDGE", "XX/UNIT/A-EDGE-2", "XX/UNIT/B-EDGE"])
    flow.record("XX/UNIT/A-EDGE/udp/asterix", 100, now=5000.0)
    flow.record("XX/UNIT/A-EDGE-2/udp/asterix", 40, now=5001.0)      # a longer name that starts with another edge's name is not that edge
    flow.record(TRACK, 10, now=5001.0)                               # the gateway's own data belongs to no edge
    s = flow.summary(now=5001.5)
    by = {e["edge"]: e for e in s["edges"]}
    assert by["XX/UNIT/A-EDGE"]["events"] == 1 and by["XX/UNIT/A-EDGE"]["bytes"] == 100
    assert by["XX/UNIT/A-EDGE-2"]["events"] == 1 and by["XX/UNIT/A-EDGE-2"]["bytes"] == 40
    assert by["XX/UNIT/B-EDGE"]["events"] == 0 and by["XX/UNIT/B-EDGE"]["last_seen"] is None      # listed, nothing heard: that is the signal
    assert by["XX/UNIT/A-EDGE"]["last_seen"] == 5000.0 and len(by["XX/UNIT/A-EDGE"]["events_per_5s_300"]) == 60 and sum(by["XX/UNIT/A-EDGE"]["events_per_5s_300"]) == 1
    assert flow.edge_of("XX/UNIT/C-EDGE/x") is None
    flow.set_edge_roots([])
    flow._edge_last.clear()


def test_history_fills_missing_hours_with_zero_and_keeps_the_busiest_feeds():
    from datetime import datetime, timezone
    from api.models import FeedHour
    now = datetime(2026, 11, 4, 12, 30, tzinfo=timezone.utc).timestamp()
    at = lambda h: datetime(2026, 11, 4, h, tzinfo=timezone.utc)      # noqa: E731
    rows = [FeedHour(feed="dronuradaras", hour_start=at(10), frames=5, bytes=1), FeedHour(feed="dronuradaras", hour_start=at(12), frames=7, bytes=1),
            FeedHour(feed="neptun", hour_start=at(11), frames=100, bytes=1), FeedHour(feed="old", hour_start=datetime(2026, 11, 1, tzinfo=timezone.utc), frames=9, bytes=1)]
    out = flow.history_series(rows, now, hours=4)                       # 09:00 .. 12:00
    assert [h[11:13] for h in out["hours"]] == ["09", "10", "11", "12"]
    assert out["feeds"]["dronuradaras"] == [0, 5, 0, 7] and out["feeds"]["neptun"] == [0, 0, 100, 0]
    assert "old" not in out["feeds"]                                    # outside the window
    assert len(flow.history_series(rows, now, hours=4, limit_feeds=1)["feeds"]) == 1


def test_video_payloads_are_labelled_so_a_new_video_feed_is_noticed():
    assert flow.fmt_of(b"\x00\x00\x00\x01\x67abc") == "video?" and flow.fmt_of(b"\x00\x00\x01\x65abc") == "video?"
    assert flow.fmt_of(b"\xff\xd8\xff\xe0JFIF") == "jpeg"
    assert flow.fmt_of(b"\x00\x00\x00\x18ftypmp42") == "video" and flow.fmt_of(b"abc", "video/h264") == "video"
    assert flow.fmt_of(b'{"a":1}') == "json" and flow.fmt_of(b"\x01\x02\x03") == "binary"
