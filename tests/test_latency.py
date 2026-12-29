"""Latency stages, per-feed bandwidth and the network requirement figures."""

import json
import os
import pathlib
import sys
import types
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "compose"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import flow, latency  # noqa: E402
from protocols.vendors.random.latency_report import StageReporter, sample_age_s  # noqa: E402


def setup_function(_):
    with latency._lock:
        latency._stages.clear()
        latency._remote.clear()
    with flow._lock:
        flow._buckets.clear()
        flow._hour_acc.clear()


def test_stage_summary_gives_percentiles_in_milliseconds_and_the_doctrine_budget():
    for ms in range(1, 101):
        latency.record("fabric:A", ms / 1000.0, now=1000.0)
    row = next(r for r in latency.summary(now=1001.0)["stages"] if r["stage"] == "fabric:A")
    assert row["n"] == 100 and row["kind"] == "fabric"
    assert row["p50_ms"] == 51.0 and row["p95_ms"] == 95.0 and row["max_ms"] == 100.0 and row["min_ms"] == 1.0
    assert latency.summary(now=1001.0)["budget_ms"] == 2000.0
    assert latency.summary(now=1000.0 + latency.WINDOW_S + 1)["stages"] == []          # older than the window: gone


def test_source_age_is_the_decode_time_minus_the_radars_time_of_day_and_wraps_midnight():
    noon = 1793880000                                   # a UTC second of day 43200? use a computed one below
    decoded = (noon - noon % 86400) + 8 * 3600          # 08:00:00 UTC
    assert latency.source_age_s({"_ts": decoded, "tod_s": 7 * 3600 + 1800}) == 1800            # the plot is 30 minutes old
    just_after_midnight = (noon - noon % 86400) + 30    # 00:00:30 UTC, radar stamped 23:59:50 the day before
    assert latency.source_age_s({"_ts": just_after_midnight, "tod_s": 86390}) == 40
    assert latency.source_age_s({"_ts": decoded}) is None and latency.source_age_s({"_ts": decoded, "tod_s": 99999}) is None


def test_the_observer_records_fabric_decode_and_source_stages_from_one_sample():
    now = 1793880000.0
    stamp = types.SimpleNamespace(get_time=lambda: datetime.fromtimestamp(now - 0.25, timezone.utc))
    body = json.dumps({"_ts": now - 0.1, "tod_s": (now % 86400) - 3600}).encode()
    latency.observe_sample("XX/ORG/gateway1/air/096-231", now, stamp, body)
    stages = {r["stage"]: r for r in latency.summary(now=now)["stages"]}
    assert abs(stages["fabric:XX/ORG/gateway1/air/096-231"]["p50_ms"] - 250) < 1
    assert abs(stages["decode:XX/ORG/gateway1/air/096-231"]["p50_ms"] - 100) < 1
    assert abs(stages["source:XX/ORG/gateway1/air/096-231"]["p50_ms"] - 3599.9 * 1000) < 1       # an hour old, minus the 0.1 s since decode


def test_a_layers_report_arrives_as_a_stage_and_is_not_counted_as_traffic():
    report = StageReporter("tak_layer", root="XX/ORG/gateway1")
    for s in (0.01, 0.02, 0.03):
        report.observe("handle", s)
    payload = json.dumps(report.report()).encode()
    flow.record("XX/ORG/gateway1/_meta/latency/tak_layer", len(payload), "application/json", lambda: payload, now=1000.0)
    row = next(r for r in latency.summary(now=1001.0)["stages"] if r["stage"] == "layer:tak_layer/handle")
    assert row["n"] == 3 and row["p50_ms"] == 20.0
    assert flow.summary(now=1001.0)["events_5m"] == 0                    # a report is not data traffic


def test_sample_age_helper_returns_none_without_a_timestamp():
    assert sample_age_s(types.SimpleNamespace(timestamp=None)) is None
    stamp = types.SimpleNamespace(get_time=lambda: datetime.fromtimestamp(100.0, timezone.utc))
    assert sample_age_s(types.SimpleNamespace(timestamp=stamp), now=100.5) == 0.5


def test_bandwidth_per_feed_and_topic_in_kilobits():
    base = "XX/ORG/gateway1/air/a/b/c"
    for second in range(10):
        flow.record(base + "/x1/tracks/v1", 1000, now=2000.0 + second)
        flow.record(base + "/x2/tracks/v1", 250, now=2000.0 + second)
    flow.record(base + "/x1/tracks/v1", 5000, now=2009.5)                      # one busy second
    result = flow.bandwidth(window_s=10, now=2009.9)
    feed = result["feeds"][0]
    assert feed["feed"] == "XX/ORG/gateway1/air/a"
    assert feed["msgs_s"] == 2.1
    assert feed["kbit_s"] == round((10 * 1250 + 5000) * 8 / 1000 / 10, 2)
    assert feed["peak_kbit_s"] == round(6250 * 8 / 1000, 2)
    assert feed["topics"][0]["key"].endswith("/x1/tracks/v1")
    assert result["total"]["msgs_s"] == 2.1


def test_requirements_from_stored_hours_state_average_busiest_hour_and_peak():
    rows = [types.SimpleNamespace(feed="F", msgs=3600, bytes=3_600_000, peak_bytes_s=5000),
            types.SimpleNamespace(feed="F", msgs=7200, bytes=7_200_000, peak_bytes_s=9000)]
    result = flow.requirements(rows, hours=2)
    young = [types.SimpleNamespace(feed="F", msgs=100, bytes=1_000_000, peak_bytes_s=9000, hour_start=datetime.fromtimestamp(0, timezone.utc))]
    assert flow.requirements(young, hours=24, now=7200.0)["feeds"][0]["avg_kbit_s"] == round(1_000_000 * 8 / 1000 / 7200, 3)   # two recorded hours, not 24
    feed = result["feeds"][0]
    assert feed["avg_kbit_s"] == round(10_800_000 * 8 / 1000 / 7200, 3)
    assert feed["busiest_hour_kbit_s"] == round(7_200_000 * 8 / 1000 / 3600, 3)
    assert feed["peak_kbit_s"] == 72.0
    assert result["total"]["sum_of_peaks_kbit_s"] == 72.0


def test_the_hour_accumulator_keeps_count_bytes_and_the_busiest_second():
    flow.record("XX/ORG/gateway1/air/a/b/x", 100, now=3600.0 * 5 + 1)
    flow.record("XX/ORG/gateway1/air/a/b/y", 400, now=3600.0 * 5 + 1)
    flow.record("XX/ORG/gateway1/air/a/b/y", 50, now=3600.0 * 5 + 2)
    acc = flow._hour_acc[("XX/ORG/gateway1/air/a", 3600 * 5)]
    assert acc == [3, 550, 500]
