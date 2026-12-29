"""The fleet job engine: batches, the failure limit, tries again for routers that did not answer (only where that is safe), stop."""

import asyncio
import os

import pytest
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import fleet  # noqa: E402


def run(state, answers, stopped=lambda: False, statuses=None):
    """answers: {target: [answer, ...]} popped per attempt. statuses: {target: [status answer, ...]} for the checks after update/restart/reboot.
    Time is fake: a sleep moves the clock. Returns (status, order of sends, sleeps)."""
    sent, sleeps, saved, clock = [], [], [], [0.0]

    async def send(target, action, args):
        if action == "status" and state["action"] != "status":
            queue = statuses[target]
            return queue.pop(0) if len(queue) > 1 else queue[0]
        sent.append(target)
        queue = answers[target]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    async def save(s, status):
        saved.append(status)

    async def on_result(name, entry):
        pass

    async def sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    status = asyncio.run(fleet.run_state(state, send, save, on_result, stopped, sleep, lambda: clock[0]))
    return status, sent, sleeps, saved


def job(action="status", targets=("a", "b", "c", "d"), batch=2, limit=20, retries=2, args=None):
    return fleet.new_state(action, args or {}, list(targets), batch, limit, retries, 60)


OK = {"ok": True}


def test_every_router_is_reached_in_batches_and_the_job_ends_done():
    state = job()
    status, sent, _, saved = run(state, {t: [OK] for t in "abcd"})
    assert status == "done" and sent == ["a", "b", "c", "d"] and fleet.counts(state) == {"ok": 4}
    assert saved.count("running") >= 4 and saved[-1] == "done"


def test_the_rollout_stops_when_too_many_answered_routers_failed():
    state = job(targets="abcdef", batch=2, limit=40)
    status, sent, _, _ = run(state, {"a": [{"ok": False}], "b": [{"ok": False}], **{t: [OK] for t in "cdef"}})
    assert status == "halted" and sent == ["a", "b"]
    assert fleet.counts(state) == {"failed": 2, "skipped": 4} and state["note"].startswith("halted")


def test_a_refusal_counts_as_a_failure_but_no_answer_does_not():
    state = job(targets="abcd", batch=2, limit=10, action="exec")
    status, _, _, _ = run(state, {"a": [None], "b": [None], "c": [OK], "d": [OK]})
    assert status == "done" and fleet.counts(state) == {"offline": 2, "ok": 2}          # offline routers do not stop the rollout
    state = job(targets="abcd", batch=2, limit=10)
    assert run(state, {"a": [{"refused": "bad signature"}], "b": [OK], "c": [OK], "d": [OK]})[0] == "halted"


def test_offline_routers_are_tried_again_for_status_but_never_for_a_reboot():
    state = job(targets="ab", batch=2, retries=2)
    status, sent, sleeps, _ = run(state, {"a": [OK], "b": [None, None, OK]})
    assert status == "done" and sent == ["a", "b", "b", "b"] and sleeps == [60, 60] and fleet.counts(state) == {"ok": 2}
    assert state["targets"]["b"]["attempts"] == 3
    state = job(action="exec", targets="ab", batch=2, retries=2)
    status, sent, sleeps, _ = run(state, {"a": [OK], "b": [None]})
    assert sent == ["a", "b"] and sleeps == [] and fleet.counts(state) == {"ok": 1, "offline": 1}


def test_stop_leaves_the_untouched_routers_skipped():
    state = job(targets="abcd", batch=2)
    flag = {"stop": False}

    async def send(target, action, args):
        flag["stop"] = True                                  # a stop request arrives during the first batch
        return OK

    async def noop(*a):
        pass

    status = asyncio.run(fleet.run_state(state, send, noop, noop, lambda: flag["stop"]))
    assert status == "stopped" and fleet.counts(state) == {"ok": 2, "skipped": 2}


def test_a_router_that_raises_is_a_failure_not_the_end_of_the_job():
    state = job(targets="ab", batch=2, limit=100)

    async def send(target, action, args):
        if target == "a":
            raise RuntimeError("boom")
        return OK

    async def noop(*a):
        pass

    assert asyncio.run(fleet.run_state(state, send, noop, noop)) == "done"
    assert state["targets"]["a"]["state"] == "failed" and state["targets"]["b"]["state"] == "ok"


def test_changing_actions_need_the_target_count_repeated():
    assert "reboot" in fleet.NEEDS_CONFIRM and "update" in fleet.NEEDS_CONFIRM and "exec" in fleet.NEEDS_CONFIRM
    assert "status" not in fleet.NEEDS_CONFIRM and "logs" not in fleet.NEEDS_CONFIRM


STARTED = {"ok": True, "started": True}


def done(rc=0, version="v2"):
    return {"ok": True, "version": version, "last_update": {"state": "done", "rc": rc, "to": "v2"}}


def test_an_update_is_only_ok_once_status_shows_it_finished_with_the_right_version():
    state = job(action="update", targets="a", args={"to": "v2"})
    running = {"ok": True, "version": "v1", "last_update": {"state": "running"}}
    status, _, sleeps, _ = run(state, {"a": [STARTED]}, statuses={"a": [None, running, done()]})
    assert status == "done" and state["targets"]["a"]["state"] == "ok" and state["targets"]["a"]["verify"] == "version v2"
    assert sleeps == [fleet.VERIFY_EVERY_S] * 3            # asked again until it confirmed, restart gaps included


def test_a_failed_or_wrong_update_fails_the_router_and_halts_the_rollout():
    state = job(action="update", targets="abcd", batch=2, args={"to": "v2"}, limit=40)
    bad = {"ok": True, "version": "v1", "last_update": {"state": "done", "rc": 1, "to": "v2"}}
    status, sent, _, _ = run(state, {t: [STARTED] for t in "abcd"}, statuses={"a": [bad], "b": [done(version="v1")], "c": [done()], "d": [done()]})
    assert status == "halted" and sent == ["a", "b"]                         # the second batch was never sent
    assert fleet.counts(state) == {"failed": 2, "skipped": 2}
    assert "exited with 1" in state["targets"]["a"]["verify"] and "not v2" in state["targets"]["b"]["verify"]


def test_a_router_that_never_confirms_fails_after_the_time_is_up():
    state = job(action="update", targets="a", args={"to": "v2"})
    status, _, sleeps, _ = run(state, {"a": [STARTED]}, statuses={"a": [None]})
    assert fleet.counts(state) == {"failed": 1} and sum(sleeps) >= fleet.VERIFY["update"] and "not confirmed within" in state["targets"]["a"]["verify"]


def test_restart_needs_the_service_running_and_reboot_needs_a_fresh_uptime():
    state = job(action="restart", targets="a", args={"service": "edge-udp-ingress"})
    run(state, {"a": [OK]}, statuses={"a": [{"ok": True, "running": []}, {"ok": True, "running": ["edge-udp-ingress"]}]})
    assert state["targets"]["a"]["state"] == "ok"
    state = job(action="reboot", targets="ab")
    run(state, {t: [OK] for t in "ab"}, statuses={"a": [{"ok": True, "uptime_s": 400000}, {"ok": True, "uptime_s": 12}], "b": [{"ok": True, "uptime_s": 400000}]})
    assert state["targets"]["a"]["state"] == "ok" and state["targets"]["b"]["state"] == "failed"     # b never came back with a new uptime


def test_actions_without_a_check_are_not_verified():
    for action in ("status", "logs", "config", "exec"):
        assert action not in fleet.VERIFY


def test_a_container_restart_is_judged_on_the_container_uptime_not_the_devices():
    state = job(action="restart_pod", targets="ab")
    run(state, {t: [OK] for t in "ab"}, statuses={
        "a": [{"ok": True, "uptime_s": 900000, "pod_uptime_s": 800000}, {"ok": True, "uptime_s": 900010, "pod_uptime_s": 6}],     # the device kept running, the container restarted
        "b": [{"ok": True, "uptime_s": 900000, "pod_uptime_s": 800000}]})                                                      # b never restarted
    assert state["targets"]["a"]["state"] == "ok" and state["targets"]["b"]["state"] == "failed"


def test_plan_batches_never_puts_two_routers_of_one_site_together():
    sites = {"a": "north", "b": "north", "c": "south", "d": "north", "e": "south"}
    batches = fleet.plan_batches(list("abcde"), 3, sites)
    assert batches == [["a", "c"], ["b", "e"], ["d"]]
    assert all(len({sites[n] for n in batch}) == len(batch) for batch in batches)
    assert sorted(n for b in batches for n in b) == list("abcde")                  # nobody is lost or doubled
    assert fleet.plan_batches(list("abcde"), 2, {}) == [["a", "b"], ["c", "d"], ["e"]]      # no sites known: as before
    assert fleet.plan_batches(list("ab"), 5, {"a": "x"}) == [["a", "b"]]            # a router without a site is its own site


def test_a_reboot_job_takes_one_router_per_site_at_a_time_but_a_status_job_does_not():
    state = job("reboot", targets="abcd", batch=4, args={})
    state["sites"] = {"a": "north", "b": "north", "c": "south", "d": "south"}
    seen = []
    orig = fleet.plan_batches
    fleet.plan_batches = lambda names, size, sites=None: (seen.append(sites), orig(names, size, sites))[1]
    try:
        run(state, {t: [OK] for t in "abcd"}, statuses={t: [{"ok": True, "uptime_s": 5}] for t in "abcd"})
        assert seen[0] == state["sites"]
        seen.clear()
        read_only = job("status", targets="abcd", batch=4)
        read_only["sites"] = state["sites"]
        run(read_only, {t: [OK] for t in "abcd"})
        assert seen[0] is None                                                      # reading status takes nobody down: no budget
    finally:
        fleet.plan_batches = orig


def test_os_update_takes_no_arguments_and_is_verified_through_status():
    from api import edge_control, fleet
    edge_control.validate_args("os_update", {})
    with pytest.raises(ValueError):
        edge_control.validate_args("os_update", {"to": "v1"})
    assert fleet.check_status("os_update", {}, {"last_os_update": {"state": "running"}}, 5)[0] == "wait"
    assert fleet.check_status("os_update", {}, {"last_os_update": {"state": "done", "rc": 100}}, 5)[0] == "failed"
    verdict, reason = fleet.check_status("os_update", {}, {"last_os_update": {"state": "done", "rc": 0}, "os": {"pending": 0, "reboot_required": True}}, 5)
    assert verdict == "ok" and "reboot needed" in reason
    assert "os_update" in fleet.DISRUPTIVE
