"""The rehearsal fleet: simulated routers behave like real ones, including the faulty ones, and drive the whole canary rollout to its end."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import fleet_inventory as inv  # noqa: E402
from api import fleet_intent as fi  # noqa: E402
from api import fleet_mock as fm  # noqa: E402

T0 = 1_000_000.0


def world(n=12):
    return {fm.NAMES[k - 1]: fm.MockRouter(k, T0) for k in range(1, n + 1)}


def views_of(routers, now, declared=None):
    return {name: inv.router_view(name, r.status(now), now if r.status(now) else None, declared, now) for name, r in routers.items()}


def run(routers, intent, steps=12, step_s=10):
    """The loop the gateway runs: routers pull, time passes, the gateway judges. Returns the intent after the last step."""
    now = T0
    for _ in range(steps):
        views = views_of(routers, now)
        state, note = fi.evaluate(intent, views)
        intent = {**intent, "state": state, "note": note}
        for r in routers.values():
            r.pull(intent, views, now)
        now += step_s
    return intent, views_of(routers, now), now


def test_the_commands_are_answered_like_the_real_router():
    r = fm.MockRouter(2, T0)
    assert r.command("status", {}, T0)["version"] == "v1.0.0"
    assert r.command("restart", {"service": "presence"}, T0)["ok"] and r.command("config", {"set": {"A": 1}}, T0)["applied"] == {"A": 1}
    before = r.status(T0)["pod_uptime_s"]
    r.command("restart_pod", {}, T0)
    assert r.status(T0 + 20)["pod_uptime_s"] < before and r.status(T0 + 20)["uptime_s"] > 1000        # the container restarted, the device did not
    assert r.command("update", {"to": "v2.0.0"}, T0)["started"] and r.status(T0 + 1)["last_update"]["state"] == "running"
    assert r.status(T0 + 20)["version"] == "v2.0.0" and r.status(T0 + 20)["last_update"]["rc"] == 0


def test_the_faulty_routers_are_faulty_in_the_expected_way():
    routers = world()
    assert routers[fm.NAMES[fm.OFFLINE - 1]].command("status", {}, T0) is None
    bad = routers[fm.NAMES[fm.FAILS_UPDATES - 1]]
    bad.command("update", {"to": "v2.0.0"}, T0)
    assert bad.status(T0 + 30)["version"] == "v1.0.0" and bad.status(T0 + 30)["last_update"]["rc"] == 2
    assert inv.router_view("x", routers[fm.NAMES[fm.SKEWED - 1]].status(T0), T0, None, T0)["state"] == "clock-skew"


def test_a_healthy_rollout_goes_canary_then_everyone_who_answers():
    routers = world()
    for k in (fm.FAILS_UPDATES, fm.OFFLINE):
        del routers[fm.NAMES[k - 1]]                                        # leave out the faulty ones here
    canary = fm.NAMES[0]
    intent = {"version": 1, "settings": {"EDGE_BUFFER_SAMPLES": "500"}, "release": "v2.0.0", "canaries": [canary], "state": "rolling", "note": ""}
    final, views, _ = run(routers, intent, steps=14)
    assert final["state"] in ("open", "complete") and all(v["version"] == "v2.0.0" for k, v in views.items() if "MOCK-09" not in k)
    assert all(r.settings.get("EDGE_BUFFER_SAMPLES") == "500" for r in routers.values())          # settings went to everyone at once


def test_the_canaries_go_first_and_a_failing_router_halts_the_rest():
    routers = world()
    bad = fm.NAMES[fm.FAILS_UPDATES - 1]
    intent = {"version": 1, "settings": {}, "release": "v2.0.0", "canaries": [bad], "state": "rolling", "note": ""}       # the canary is the router that fails
    final, views, _ = run(routers, intent, steps=10)
    assert final["state"] == "halted" and bad in final["note"]
    assert sum(1 for v in views.values() if v["version"] == "v2.0.0") == 0                    # nobody else moved
