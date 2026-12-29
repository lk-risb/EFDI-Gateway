"""Samples a subscription knows it lost: recorded under <stats>/missed, read by the admin API, shown as a metric."""

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "compose" / "control"))
for k, v in (("ZENOH_ADMIN_DB_USER", "test"), ("ZENOH_ADMIN_DB_PASSWORD", "test"), ("ZENOH_ADMIN_SECRET_KEY", "test-secret"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(k, v)


def _stats(tmp_path, monkeypatch):
    monkeypatch.setenv("EFDI_STATS_DIR", str(tmp_path))
    from protocols.vendors.random import data_stats
    monkeypatch.setattr(data_stats, "_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(data_stats, "_missed", {})
    return data_stats


def test_record_missed_accumulates_in_a_subfolder_the_feed_readers_never_see(tmp_path, monkeypatch):
    ds = _stats(tmp_path, monkeypatch)
    ds.record_missed("LTU_SP_edge1_raw", 3)
    ds.record_missed("LTU_SP_edge1_raw", 4)
    snap = json.loads((tmp_path / "missed" / "LTU_SP_edge1_raw.json").read_text())
    assert snap["samples_missed"] == 7 and snap["events"] == 2
    assert list(tmp_path.glob("*.json")) == []          # not a feed: a loss counter must never look like a silent feed


def test_admin_reads_missed_and_the_metric_is_rendered(tmp_path, monkeypatch):
    ds = _stats(tmp_path, monkeypatch)
    ds.record_missed("LTU_SP_edge1_raw", 5)
    from api import data_stats as admin, metrics
    monkeypatch.setattr(admin, "_STATS_DIR", tmp_path)
    missed = admin._read_missed()
    assert missed["LTU_SP_edge1_raw"]["samples_missed"] == 5
    assert admin._read_snapshots() == {}
    text = metrics.render({}, {}, {}, None, missed)
    assert 'efdi_samples_missed_total{source="LTU_SP_edge1_raw"} 5' in text
    assert "samples_missed" not in metrics.render({}, {}, {}, None)


def test_miss_key_is_a_safe_file_name():
    from protocols.vendors.random import gateway
    key = gateway._miss_key("XX/UNIT/edge-1/raw/**")
    assert "/" not in key and "*" not in key and len(gateway._miss_key("a/" * 200)) <= 120


def test_a_zenoh_without_the_listener_only_loses_the_counter(capsys):
    from protocols.vendors.random import gateway

    class NoListener:
        def sample_miss_listener(self, cb):
            raise RuntimeError("not in this build")

    gateway._count_misses(NoListener(), "a/b")
    assert "not available" in capsys.readouterr().out
