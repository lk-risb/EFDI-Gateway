"""Fleet intent: the canary gate decides what each router is told; a failure halts the rollout and sends only the failed router back."""

import asyncio
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import fleet_intent as fi  # noqa: E402
from api import fleet_inventory as inv  # noqa: E402

REL = "v2.0.0"
A, B, C = "XX/UNIT/A-EDGE", "XX/UNIT/B-EDGE", "XX/UNIT/C-EDGE"


def view(version="v1.0.0", state="ok", last=None):
    return {"version": version, "state": state, "last_update": last}


def intent(state="rolling", canaries=(A,), release=REL):
    return {"version": 3, "settings": {"EDGE_BUFFER_SAMPLES": "500"}, "release": release, "canaries": list(canaries), "state": state, "note": ""}


def test_only_the_canaries_are_told_the_release_until_they_confirm_it():
    views = {A: view(), B: view(), C: view()}
    assert fi.evaluate(intent(), views) == ("rolling", "waiting for the canaries to confirm v2.0.0")
    assert fi.offered("A-edge", intent("rolling"), views) == (REL, False)             # the canary (matched by certificate name, any case)
    assert fi.offered("B-EDGE", intent("rolling"), views) == (None, False)            # everyone else waits
    views[A] = view(REL, "ok", {"state": "done", "rc": 0, "to": REL})
    state, _ = fi.evaluate(intent(), views)
    assert state == "open" and fi.offered("B-edge", intent("open"), views) == (REL, False)
    assert fi.offered("A-edge", intent("open"), views) == (None, False)               # already on it
    views.update({B: view(REL), C: view(REL)})
    assert fi.evaluate(intent("open"), views)[0] == "complete"


def test_a_canary_on_the_release_opens_the_gate_even_if_it_is_behind_some_other_declared_tag():
    views = {A: view(REL, "behind", {"state": "done", "rc": 0, "to": REL}), B: view(), C: view()}
    assert fi.evaluate(intent(), views)[0] == "open"
    views[A] = view(REL, "silent", {"state": "done", "rc": 0, "to": REL})                 # a canary that stopped answering does not
    assert fi.evaluate(intent(), views)[0] == "rolling"


def test_no_canaries_means_everyone_is_offered_the_release():
    views = {A: view(), B: view()}
    assert fi.evaluate(intent(canaries=()), views)[0] == "open"
    assert fi.offered("B-edge", intent("open", canaries=()), views) == (REL, False)


def test_the_other_routers_are_admitted_in_waves_and_a_bad_wave_stops_the_next():
    names = [f"XX/UNIT/R{i:02d}-EDGE" for i in range(10)]
    views = {A: view(REL, "ok", {"state": "done", "rc": 0, "to": REL}), **{n: view() for n in names}}
    wave = lambda: {"canaries": [A], "release": REL, "wave_pct": 20, "min_confirm_pct": 0, "state": "open"}   # noqa: E731
    told = lambda: sorted(fi.waves(wave(), views)[0])    # noqa: E731
    assert told() == names[:2] and fi.offered("R00-edge", wave(), views) == (REL, False) and fi.offered("R05-edge", wave(), views) == (None, False)
    assert told() == names[:2] and fi.evaluate(wave(), views) == ("open", "wave 1 of 5")
    views[names[0]] = view(REL)
    assert told() == names[:2]                                           # one router of the wave is still behind: nobody new is admitted
    views[names[1]] = view(REL, "update-failed")
    assert told() == names[:2]                                           # a router that answers but is not healthy holds the wave
    views[names[1]] = view(REL)
    assert told() == names[:4] and fi.evaluate(wave(), views)[1] == "wave 2 of 5"
    views[names[2]] = view("v1.0.0", "ok", {"state": "done", "rc": 2, "to": REL})
    assert fi.evaluate(wave(), views)[0] == "halted"                     # the failure stops everything; waves 3 to 5 were never offered
    assert not any(fi.offered(n.rsplit("/", 1)[-1], {**wave(), "state": "halted"}, views)[0] for n in names)


def test_a_silent_router_is_not_waited_for_but_a_wave_that_is_all_silent_is():
    names = [f"XX/UNIT/R{i:02d}-EDGE" for i in range(6)]
    views = {A: view(REL, "ok", {"state": "done", "rc": 0, "to": REL}), **{n: view() for n in names}}
    it = {"canaries": [A], "release": REL, "wave_pct": 33, "min_confirm_pct": 0, "state": "open"}     # waves of 2; 0 = the old rule: any answer will do
    views[names[0]], views[names[1]] = view(REL), view("v1.0.0", "silent")
    admitted, wave, total, silent = fi.waves(it, views)
    assert wave == 2 and sorted(admitted) == names[:4] and silent == [names[1]]      # the silent one did not hold wave 2
    assert fi.evaluate(it, views) == ("open", "wave 2 of 3, 1 silent, not waited for: R01-EDGE")
    assert fi.offered("R01-edge", it, views) == (REL, False)                           # it takes the release when it is back
    views[names[0]] = view("v1.0.0", "silent")
    assert fi.waves(it, views)[1] == 1                                                  # nobody in the wave answers: stop

def test_one_hundred_percent_is_one_wave_and_a_router_that_never_reported_waits():
    views = {A: view(REL, "ok", {"state": "done", "rc": 0, "to": REL}), B: view(), C: view()}
    full = {"canaries": [A], "release": REL, "wave_pct": 100, "state": "open"}
    assert fi.offered("B-edge", full, views) == (REL, False) and fi.offered("C-edge", full, views) == (REL, False)
    assert fi.offered("Z-edge", full, views) == (None, False)


def test_a_failed_canary_halts_the_rollout_and_only_it_is_sent_back():
    views = {A: view("v1.0.0", "update-failed", {"state": "done", "rc": 2, "to": REL}), B: view(), C: view()}
    state, note = fi.evaluate(intent(), views)
    assert state == "halted" and "A-EDGE" in note and "exit 2" in note
    assert fi.offered("A-edge", intent("halted"), views) == (None, True)              # roll back the one that failed
    assert fi.offered("B-edge", intent("halted"), views) == (None, False)             # the rest stay where they are
    wrong = {A: view("v1.0.0", "ok", {"state": "done", "rc": 0, "to": REL})}          # finished, but not on the release
    assert fi.evaluate(intent(), wrong)[0] == "halted"


def test_no_release_means_nothing_to_stage():
    assert fi.evaluate(intent(release=None), {A: view()}) == ("none", "")
    assert fi.offered("A-edge", intent("none", release=None), {A: view()}) == (None, False)


def test_a_router_whose_clock_is_far_off_is_flagged():
    report = {"ok": True, "version": "v1", "now": 1000.0 + 400, "running": []}
    row = inv.router_view("XX/UNIT/A-EDGE", report, 1000.0, None, 1060.0)
    assert row["state"] == "clock-skew" and "400 s" in row["why"]
    assert inv.router_view("XX/UNIT/A-EDGE", {**report, "now": 1030.0}, 1000.0, None, 1060.0)["state"] == "ok"


def test_settings_and_release_are_validated():
    ok = fi._clean(fi.IntentIn(settings={"EDGE_BUFFER_SAMPLES": 500}, release="v1.2.0", canaries=["XX/UNIT/A-EDGE"]))
    assert ok == {"settings": {"EDGE_BUFFER_SAMPLES": "500"}, "release": "v1.2.0", "canaries": ["XX/UNIT/A-EDGE"], "wave_pct": 10, "min_confirm_pct": 50}
    for bad in (fi.IntentIn(settings={"lower": "x"}), fi.IntentIn(release="--evil"), fi.IntentIn(canaries=["a b"]),  fi.IntentIn(settings={"K": "a\nb"})):
        with pytest.raises(Exception):
            fi._clean(bad)


def test_the_gateway_signs_what_a_listed_router_asks_for_and_refuses_one_that_is_not(monkeypatch):
    from fastapi import HTTPException, Response
    from test_deploy_credentials import FakeDb, FakeRequest, _leaf, _make_ca, NOW
    from cryptography.hazmat.primitives import serialization
    from api.signed_command import sign, verify
    ca_key, ca_cert = _make_ca()
    root = ca_cert.public_bytes(serialization.Encoding.PEM)
    gw_key, gw_chain = _leaf(ca_key, ca_cert, "gateway1")
    key_pem, chain = _leaf(ca_key, ca_cert, "A-edge")
    monkeypatch.setattr("time.time", lambda: NOW)
    monkeypatch.setattr(fi, "_ca_root", lambda: root)
    monkeypatch.setattr(fi, "_identity", lambda: (gw_key, gw_chain))

    async def fake_load(db):
        return intent("rolling")

    async def fake_views(db):
        return {A: view()}
    monkeypatch.setattr(fi, "load_intent", fake_load)
    monkeypatch.setattr(inv, "current_views", fake_views)
    request = sign({"action": "intent", "target": "intent", "issued_at": NOW, "counter": int(NOW * 1000)}, key_pem, chain)
    db = FakeDb()
    monkeypatch.setattr(fi, "allowed_router_names", lambda: {"a-edge"})
    doc = asyncio.run(fi.fetch(FakeRequest(request), Response(), db))
    payload = verify(doc, root_pem=root, signers={"gateway1"}, target="A-edge", last_counter=0, now=NOW)       # what the router will check
    assert payload["release"] == REL and payload["settings"] == {"EDGE_BUFFER_SAMPLES": "500"} and payload["version"] == 3 and payload["rollback"] is False
    monkeypatch.setattr(fi, "allowed_router_names", lambda: set())                                                  # thrown out
    again = sign({"action": "intent", "target": "intent", "issued_at": NOW, "counter": int(NOW * 1000) + 1}, key_pem, chain)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(fi.fetch(FakeRequest(again), Response(), db))
    assert refused.value.status_code == 403 and db.audit[-1][0] == "fleet_intent_refused"
    assert json.dumps(doc)         # serialisable


def test_a_router_that_booted_without_a_clock_is_not_waited_for():
    assert "clock-behind" in fi.SILENT


def test_a_wave_needs_a_share_of_everything_admitted_so_far_to_have_confirmed():
    names = [f"XX/UNIT/R{i:02d}-EDGE" for i in range(6)]
    views = {A: view(REL, "ok", {"state": "done", "rc": 0, "to": REL}), **{n: view() for n in names}}
    it = lambda pct: {"canaries": [A], "release": REL, "wave_pct": 33, "min_confirm_pct": pct, "state": "open"}   # noqa: E731  waves of 2
    views[names[0]], views[names[1]] = view(REL), view("v1.0.0", "silent")
    assert fi.waves(it(0), views)[1] == 2                                   # old rule: the silent one is skipped, wave 2 opens
    assert fi.waves(it(50), views)[1] == 2                                  # 1 of 2 confirmed = 50 %: opens
    assert fi.waves(it(51), views)[1] == 1                                  # a router that has not reported counts against promotion
    state, note = fi.evaluate(it(51), views)
    assert state == "open" and "waiting: 1 of 2 confirmed, 51 % needed" in note
    assert fi.offered("R02-edge", it(51), views) == (None, False) and fi.offered("R00-edge", it(51), views)[0] is None   # R00 is on it already
    assert fi.offered("R01-edge", it(51), views) == (REL, False)            # the silent one still takes the release when it is back
    views[names[1]] = view(REL)
    assert fi.waves(it(100), views)[1] == 2                                 # everybody confirmed: opens even at 100 %
