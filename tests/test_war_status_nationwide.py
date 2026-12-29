"""A nationwide alert expanded onto every region of a country must not turn that country 'at war'."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))
from bridges.vendors.dangausakis import alert_sources  # noqa: E402
from protocols.vendors.random.war_status import WarStatus  # noqa: E402


def _red(alert_id, **extra):
    return dict({"country": "LT", "level": "red", "stale": False, "alert_id": alert_id}, **extra)


def test_a_nationwide_red_alert_expanded_over_all_regions_is_not_war():
    boundaries = {"LT:%d" % i: {"name": "r%d" % i} for i in range(10)}
    alerts = alert_sources.expand_nationwide({"LT:all": _red("LT:all")}, boundaries, "LT")
    war = WarStatus()
    war.observe_alerts(alerts, 1000.0)
    assert "LT" not in war.countries(1001.0)


def test_red_alerts_that_each_a_source_raised_in_three_regions_still_count():
    war = WarStatus()
    war.observe_alerts({"a": _red("a"), "b": _red("b"), "c": _red("c")}, 1000.0)
    assert "LT" in war.countries(1001.0)
