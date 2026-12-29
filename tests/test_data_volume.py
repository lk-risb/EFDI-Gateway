"""Data volume sampling: counter deltas, host counter parsing, the hourly summary."""

import os
import pathlib
import sys
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
from api import data_volume as dv  # noqa: E402
from api.models import DataVolumeHour  # noqa: E402

NET = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 999 1 0 0 0 0 0 0 999 1 0 0 0 0 0 0
  eth0: 1000 5 0 0 0 0 0 0 400 3 0 0 0 0 0 0
   wt0: 50 1 0 0 0 0 0 0 20 1 0 0 0 0 0 0
veth12: 7 1 0 0 0 0 0 0 7 1 0 0 0 0 0 0
docker0: 5 1 0 0 0 0 0 0 5 1 0 0 0 0 0 0
"""
DISK = """   8       0 sda 1 0 1 0 1 0 2000 0 0 0 0 0 0 0 0 0 0
   8       1 sda1 1 0 1 0 1 0 9999 0 0 0 0 0 0 0 0 0 0
 259       0 nvme0n1 1 0 1 0 1 0 10 0 0 0 0 0 0 0 0 0 0
   7       0 loop0 1 0 1 0 1 0 5 0 0 0 0 0 0 0 0 0 0
"""


def test_cards_and_disks_leave_out_virtual_ones_and_partitions():
    assert dv.read_nics(NET) == {"eth0": (1000, 400), "wt0": (50, 20)}
    assert dv.read_disks(DISK) == {"sda": 2000 * 512, "nvme0n1": 10 * 512}


def test_deltas_baseline_then_increment_then_restart():
    d = dv.Deltas()
    assert d.add({"a": 100}) == 0          # baseline: earlier bytes are not ours to count
    assert d.add({"a": 160}) == 60
    assert d.add({"a": 20}) == 20          # counter dropped: restarted, counts from zero
    assert d.add({"a": 20, "b": 5}) == 0   # new key is a baseline


def test_sampler_splits_ingress_egress_and_ignores_a_restarted_process_baseline():
    s = dv.Sampler()
    snap = lambda i, o, since=1: {"asterix": {"bytes_in": i, "since": since}, "egress-tak": {"bytes_out": o, "since": since}}
    assert s.sample(snap(100, 50), dv.read_nics(NET), {})["payload_in"] == 0
    out = s.sample(snap(300, 80), dv.read_nics(NET), {})
    assert (out["payload_in"], out["payload_out"]) == (200, 30)
    restarted = s.sample(snap(40, 10, since=2), {}, {})
    assert (restarted["payload_in"], restarted["payload_out"]) == (0, 0)


def row(hour, **kw):
    return DataVolumeHour(hour_start=datetime(2026, 10, 30, hour, tzinfo=timezone.utc), **{"payload_in": 0, "payload_out": 0, "nic_rx": 0, "nic_tx": 0, "disk_written": 0, **kw})


def test_summary_averages_over_covered_time_and_finds_the_peak_hour():
    rows = [row(10, nic_rx=1_800_000_000, nic_tx=0, disk_written=2_000_000_000), row(11, nic_rx=900_000_000, nic_tx=900_000_000)]
    out = dv.summarize(rows, hourly=True)
    assert out["covered_hours"] == 2
    assert out["totals_gb"]["nic_rx"] == 2.7
    assert out["avg_per_day_gb"]["disk_written"] == 24.0     # 2 GB in 2 covered hours -> 24 GB per day
    assert out["peak_hour"]["at"].startswith("2026-10-30T10") or out["peak_hour"]["at"].startswith("2026-10-30T11")
    assert out["latest_hour"]["network_mb_per_min"] == 30.0     # 1.8 GB in a finished hour = 30 MB per minute
    half = dv.summarize(rows, hourly=True, now=datetime(2026, 10, 30, 11, 30, tzinfo=timezone.utc))
    assert half["latest_hour"]["network_mb_per_min"] == 60.0    # the same 1.8 GB in the 30 minutes that have passed of the current hour
    assert out["peak_hour"]["mbit_s"] == 4.0                  # 1.8 GB in an hour = 4 Mbit/s
    assert [p["at"] for p in out["series"]] == ["2026-10-30 10:00", "2026-10-30 11:00"]


def test_feed_sampler_counts_messages_per_feed_and_baselines_a_restart():
    s = dv.FeedSampler()
    snap = lambda n, since=1: {"dronuradaras": {"frames_in": n, "bytes_in": n * 10, "since": since}, "egress-tak": {"frames_out": n, "bytes_out": 5, "since": since}}
    assert s.sample(snap(10)) == {}                                   # baseline
    assert s.sample(snap(14)) == {"dronuradaras": (4, 40), "egress-tak": (4, 0)}
    assert s.sample(snap(3, since=2)) == {}                           # restarted: new baseline, nothing invented


def test_judge_feed_learns_first_then_calls_low_high_silent_idle():
    day = [100] * 30
    assert dv.judge_feed([100] * 5, 50, 30)[0] == "learning"
    assert dv.judge_feed(day, 80, 30) == ("ok", 100.0)
    assert dv.judge_feed(day[:-1] + [5], 80, 30)[0] == "low"           # last hour under a tenth of usual
    assert dv.judge_feed(day[:-1] + [900], 80, 30)[0] == "high"        # over five times usual
    assert dv.judge_feed(day[:-1] + [0], 0, 30)[0] == "silent"         # nothing last hour or yet this hour
    assert dv.judge_feed(day[:-1] + [0], 0, 5)[0] == "low"             # too early in the hour to call silence, but last hour was empty
    assert dv.judge_feed([0] * 30, 0, 30)[0] == "idle"                 # never busy: nothing is expected
    assert dv.judge_feed(day[:-1] + [0], 20, 30)[0] == "low"           # empty last hour, flowing again now


def test_feed_report_fills_missing_hours_with_zero_and_flags_a_silent_feed():
    from api.models import FeedHour
    now = datetime(2026, 11, 4, 12, 40, tzinfo=timezone.utc)
    first = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)
    rows = [FeedHour(feed="dronuradaras", hour_start=first + __import__("datetime").timedelta(hours=i), frames=60, bytes=1) for i in range(30)]
    report = dv.feed_report(rows, now)
    assert report[0]["feed"] == "dronuradaras" and report[0]["state"] == "silent"     # last row is 12 h ago; hours since are zero
    assert report[0]["usual_per_hour"] == 60 and report[0]["last_hour"] == 0


def test_c2_rate_uses_a_window_longer_than_the_counter_flush_so_it_is_not_zero_between_flushes():
    from api.downstream import window_rates
    history: list = []
    assert window_rates(history, 0.0, 0, 0) == (0.0, 0.0)                    # one read: no rate yet
    # the counters are written every 30 s, so reads 5 s apart see 0 change most of the time ...
    assert window_rates(history, 5.0, 0, 0) == (0.0, 0.0)
    assert window_rates(history, 10.0, 0, 0) == (0.0, 0.0)
    # ... but when the flush lands the rate is averaged over the window instead of spiking and then dropping to zero
    assert window_rates(history, 35.0, 3500, 700) == (100.0, 20.0)
    assert window_rates(history, 40.0, 3500, 700) == (87.5, 17.5)            # still inside the window: 3500 bytes over 40 s
    assert window_rates(history, 400.0, 3500, 700) == (0.0, 0.0)             # long silent: old reads have left the window
    assert window_rates(history, 410.0, 100, 10) == (0.0, 0.0)               # a restarted service (counter went down) starts again
