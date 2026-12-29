"""The declared-versus-reported fleet view: what a router said, what was declared, and the verdict; the poll keeps good answers and survives bad routers."""

import asyncio
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import fleet_inventory as inv  # noqa: E402

NOW = 1_000_000.0
GOOD = {"ok": True, "version": "v1.2.0", "uptime_s": 500, "running": ["a", "b"], "last_update": {"state": "done", "rc": 0, "to": "v1.2.0"}}


def view(report, age=60, declared="v1.2.0"):
    return inv.router_view("XX/UNIT/R1-EDGE", report, None if age is None else NOW - age, declared, NOW)


def test_verdicts():
    assert view(GOOD)["state"] == "ok" and view(GOOD)["services"] == 2
    assert view(None, age=None)["state"] == "no-report"
    assert view(GOOD, age=inv.SILENT_AFTER_S + 5)["state"] == "silent"
    assert view({**GOOD, "version": "v1.1.0"})["state"] == "behind" and "declared v1.2.0" in view({**GOOD, "version": "v1.1.0"})["why"]
    assert view({**GOOD, "version": "v1.1.0"}, declared=None)["state"] == "ok"                  # nothing declared: nothing to be behind
    failed = {**GOOD, "last_update": {"state": "done", "rc": 2, "to": "v1.3.0"}}
    assert view(failed)["state"] == "update-failed" and "exited with 2" in view(failed)["why"]
    assert view({**GOOD, "last_update": {"state": "running", "to": "v1.3.0"}})["state"] == "updating"


def test_the_poll_keeps_good_answers_and_notes_every_attempt_even_when_a_router_raises():
    stored = {}

    async def send(target, action, args):
        assert action == "status"
        if target == "bad":
            raise RuntimeError("boom")
        return None if target == "quiet" else GOOD

    async def store(target, report, at):
        stored[target] = (report, at)

    asyncio.run(inv.poll_once(["good", "quiet", "bad"], send, store, clock=lambda: NOW, concurrency=2))
    assert stored["good"] == (GOOD, NOW) and stored["quiet"] == (None, NOW) and stored["bad"] == (None, NOW)


def test_the_delay_is_jittered_around_the_interval():
    assert inv.next_delay(300, rng=lambda: 0.0) == pytest.approx(240) and inv.next_delay(300, rng=lambda: 1.0) == pytest.approx(360)


def test_coverage_sync_and_health_are_three_answers_and_a_router_nobody_hears_is_never_ok():
    ok = view(GOOD)
    assert (ok["coverage"], ok["sync"], ok["health"]) == ("observed", "in-sync", "ok")
    never = view(None, age=None)
    assert (never["coverage"], never["sync"], never["health"]) == ("never", "unknown", "unknown")
    stale = view(GOOD, age=inv.SILENT_AFTER_S + 5)
    assert (stale["coverage"], stale["sync"], stale["health"]) == ("stale", "unknown", "unknown")
    behind = view({**GOOD, "version": "v1.1.0"})
    assert (behind["coverage"], behind["sync"], behind["health"]) == ("observed", "behind", "ok")
    assert view({**GOOD, "last_update": {"state": "done", "rc": 2, "to": "v1.3.0"}})["sync"] == "failed"


def test_a_clock_behind_what_the_router_remembered_is_its_own_verdict():
    cold = view({**GOOD, "clock": {"ok": False, "behind_s": 1_700_000_000, "last_known": 1_788_000_000}})
    assert cold["state"] == "clock-behind" and cold["health"] == "clock-behind" and "behind" in cold["why"]
    assert view({**GOOD, "clock": {"ok": True, "behind_s": 0, "last_known": 1}})["state"] == "ok"
    assert view({**GOOD, "clock": None})["state"] == "ok"                      # an older router sends no clock field: not a fault


def test_row_carries_when_its_intent_was_applied():
    assert view({**GOOD, "intent": {"version": 4, "at": 123, "error": None}})["intent_at"] == 123
    assert view(GOOD)["intent_at"] is None


def test_row_carries_the_routers_own_traffic_counters_and_ignores_a_malformed_value():
    counters = {"edge-udp-ingress-asterix": {"frames_in": 5, "frames_out": 4}}
    assert view({**GOOD, "traffic": counters})["traffic"] == counters
    assert view(GOOD)["traffic"] == {} and view({**GOOD, "traffic": "x"})["traffic"] == {}
