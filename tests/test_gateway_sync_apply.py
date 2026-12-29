"""What one gateway does with the settings, requests and orders of another one: each section is applied by itself, only a member's signed request is answered,
and only known actions run."""
import asyncio
import json
import types

import pytest
from fastapi import HTTPException, Response
from test_gateway_sync import BOSS, H1, MEMBERS, doc, gs, members_world  # noqa: F401 - the fixture

from api import control, deploy_credentials, edge_control, edge_removal, fleet_intent, release_rules, release_signers, router_access, router_apply, router_config, tak_servers


@pytest.fixture
def here(monkeypatch, tmp_path):
    """This gateway with every place a section is written to replaced by a record."""
    done = types.SimpleNamespace(rules=[], intents=[], wanted=[], rows=[], calls=[], configs=[], result={"status": "applied"}, signers=tmp_path / "allowed_signers")
    fields = types.SimpleNamespace(model_dump=lambda: {"edge_routers": ["old-edge"], "partners": ["old"], "share_keys": [], "mtls_port": 7447})

    async def load_intent(_db):
        return {"release": "v1", "state": "complete", "note": "all done", "version": 3}

    async def save_intent(_db, new):
        done.intents.append(new)

    async def control_call(path, **kwargs):
        done.calls.append((path, kwargs.get("body")))
        return {"ok": path}
    monkeypatch.setattr(release_rules, "_write", done.rules.append)
    monkeypatch.setattr(release_signers, "SIGNERS_PATH", done.signers)
    monkeypatch.setattr(release_signers, "clean_signers", lambda text: text.strip() + "\n")
    monkeypatch.setattr(release_signers, "write_wanted", lambda release, state: done.wanted.append((release, state)))
    monkeypatch.setattr(fleet_intent, "load_intent", load_intent)
    monkeypatch.setattr(fleet_intent, "save_intent", save_intent)
    monkeypatch.setattr(tak_servers, "read_rows", list)
    monkeypatch.setattr(tak_servers, "write_rows", done.rows.append)
    monkeypatch.setattr(gs, "merge_rows", lambda theirs, mine: theirs)
    monkeypatch.setattr(control, "_control_async", control_call)
    monkeypatch.setattr(router_config, "read_fields", lambda: fields)
    monkeypatch.setattr(router_config, "ConfigFields", lambda **values: values)
    monkeypatch.setattr(edge_removal, "with_removed", lambda wanted: {**wanted, "removed_edges": ["old-edge"]})
    monkeypatch.setattr(router_config, "render", lambda wanted: "text")
    monkeypatch.setattr(router_access, "refuse_if_required", lambda wanted: None)
    monkeypatch.setattr(router_apply, "requires_remote_link", lambda wanted: False)
    monkeypatch.setattr(router_apply, "apply_rendered_config", lambda text, wanted, **kwargs: done.configs.append(wanted) or done.result)
    done.apply = lambda theirs, mine=doc(): asyncio.run(gs.apply_doc(None, theirs, mine, {}))
    return done


def test_equal_settings_touch_nothing(here):
    assert here.apply(doc()) == []
    assert not (here.rules or here.intents or here.wanted or here.rows or here.calls or here.configs or here.signers.exists())


def test_the_signers_are_written_and_an_empty_list_removes_them(here):
    assert here.apply(doc(signers="maintainer ssh-ed25519 AAAA")) == []
    assert here.signers.read_text() == "maintainer ssh-ed25519 AAAA\n" and here.signers.stat().st_mode & 0o022 == 0
    assert here.apply(doc(signers=" "), doc(signers="maintainer ssh-ed25519 AAAA")) == [] and not here.signers.exists()


def test_a_new_release_starts_a_rollout_and_another_setting_does_not(here):
    base = doc()["intent"]
    assert here.apply(doc(intent={**base, "release": "v2"})) == []
    assert (here.intents[-1]["state"], here.intents[-1]["note"], here.wanted[-1]) == ("rolling", "", ("v2", "rolling"))
    here.apply(doc(intent={**base, "release": "v1", "wave_pct": 20}))
    assert (here.intents[-1]["state"], here.intents[-1]["wave_pct"], here.wanted[-1]) == ("complete", 20, ("v1", "complete"))
    here.apply(doc(intent={**base, "wave_pct": 20}))
    assert here.wanted[-1] == (None, "none")


def test_only_the_changed_list_of_systems_is_written_and_started(here):
    assert here.apply(doc(endpoints={"tak": [{"name": "t"}]})) == []
    assert here.rows == [[{"name": "t"}]] and here.calls == [("/v1/endpoints/tak/reconcile", None)]


def test_the_edge_routers_of_the_group_replace_ours_and_a_refused_config_is_said(here):
    theirs = doc(config={"edge_routers": ["new-edge"], "partners": [], "share_keys": ["from/xx/org/**"]})
    assert here.apply(theirs) == [] and here.configs == [{"edge_routers": ["new-edge"], "partners": [], "share_keys": ["from/xx/org/**"], "mtls_port": 7447, "removed_edges": ["old-edge"]}]
    for status in ("rejected", "rolled_back", "failed"):
        here.result = {"status": status, "error": "router is down"}
        assert here.apply(theirs) == [f"config: {status} router is down"]


def test_one_section_that_fails_does_not_stop_the_others(here, monkeypatch):
    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(release_rules, "_write", full)
    monkeypatch.setattr(fleet_intent, "save_intent", full)
    errors = here.apply(doc(release_rules=[{"source": "x"}], signers="s", intent={**doc()["intent"], "release": "v2"}, config={"edge_routers": [], "partners": []}))
    assert errors == ["release_rules: disk full", "intent: disk full"] and here.signers.exists() and here.configs


def test_an_account_that_is_off_or_from_single_sign_on_is_not_ended_when_the_group_does_not_know_it():
    local = [{**BOSS, "is_active": True, "auth_provider": "local"},
             {"username": "sso", "password_hash": H1, "role": "admin", "is_active": True, "auth_provider": "oidc"},
             {"username": "off", "password_hash": H1, "role": "admin", "is_active": False, "auth_provider": "local"}]
    plan = gs.plan_users([BOSS], local)
    assert plan["deactivate"] == [] and plan["end_sessions"] == []


# The request of another gateway

@pytest.fixture
def ask_us(members_world, monkeypatch):  # noqa: F811
    from api.signed_command import sign
    root, keys, now = members_world
    seen = types.SimpleNamespace(actions=[], audit=[], states=[], counter=100)

    async def body(raw):
        return raw

    async def audit(_db, _user, action, detail=None):
        seen.audit.append((action, detail))

    async def action(op):
        seen.actions.append(op)
        return {"started": op}

    async def status(_db):
        return {"name": "gw-a"}

    async def local_doc(_db, _state):
        return doc()
    monkeypatch.setattr(gs, "rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(gs, "read_state", lambda path=None: {"members": MEMBERS})
    monkeypatch.setattr(gs, "write_state", lambda state, path=None: seen.states.append(state))
    monkeypatch.setattr(gs, "my_name", lambda: "gw-a")
    monkeypatch.setattr(gs, "local_action", action)
    monkeypatch.setattr(gs, "local_status", status)
    monkeypatch.setattr(gs, "local_doc", local_doc)
    monkeypatch.setattr(gs, "write_audit", audit)
    monkeypatch.setattr(gs.time, "time", lambda: now)
    monkeypatch.setattr(deploy_credentials, "_ca_root", lambda: root)
    monkeypatch.setattr(edge_control, "_identity", lambda: keys["gw-a"])

    def ask(signer="gw-b", raw=None, **payload):
        seen.counter += 1
        if raw is None:
            raw = json.dumps(sign({"target": "gw-a", "issued_at": now, "counter": seen.counter, **payload}, *keys[signer])).encode()
        return asyncio.run(gs.fetch(types.SimpleNamespace(body=lambda: body(raw)), Response(), None))
    seen.ask = ask
    return seen


def answered(envelope) -> dict:
    payload = envelope["payload"]
    return payload if isinstance(payload, dict) else json.loads(payload)


def test_a_member_gets_the_status_the_settings_and_its_orders_done(ask_us):
    assert answered(ask_us.ask(action="status"))["status"] == {"name": "gw-a"} and ask_us.actions == [] and ask_us.states == []
    got = answered(ask_us.ask(action="sync"))
    assert got["doc"] == doc() and got["version"] == 1 and got["target"] == "gw-b" and ask_us.states[0]["version"] == 1
    assert answered(ask_us.ask(action="act", op="health", by="ann"))["result"] == {"started": "health"}
    assert ask_us.actions == ["health"] and ask_us.audit == [("gateway_fleet_action_received", "from=gw-b op=health by=ann")]


@pytest.mark.parametrize("change,code", [
    ({"action": "act", "op": "wipe"}, 400), ({"action": "act"}, 400), ({"signer": "outsider", "action": "act", "op": "health"}, 403),
    ({"signer": "forged", "action": "act", "op": "health"}, 403), ({"raw": b"[]"}, 403), ({"raw": b"no json"}, 403), ({"raw": b" " * (32 * 1024 + 1)}, 413),
])
def test_everybody_else_and_every_other_order_is_refused(ask_us, change, code):
    with pytest.raises(HTTPException) as refused:
        ask_us.ask(**change)
    assert refused.value.status_code == code and ask_us.actions == [] and ask_us.audit == []


# An order from the console

def test_an_order_goes_to_a_member_once_at_a_time_and_both_ends_are_named_in_the_log(ask_us, monkeypatch):
    actor, sent = types.SimpleNamespace(id=1, username="ann"), []

    def order(name, op="health"):
        return asyncio.run(gs.fleet_action(name, gs.FleetActionIn(op=op), actor, None))

    def refused(name, op="health"):
        with pytest.raises(HTTPException) as error:
            order(name, op)
        return error.value.status_code
    monkeypatch.setattr(gs, "ask", lambda member, body: sent.append((member["name"], body)) or {"result": "done"})
    assert order("GW-B") == {"target": "GW-B", "op": "health", "result": "done"} and sent == [("gw-b", {"action": "act", "op": "health", "by": "ann"})]
    assert order("gw-a")["result"] == {"started": "health"} and ask_us.actions == ["health"]
    assert (refused("gw-x"), refused("gw-b", "wipe")) == (404, 400)
    monkeypatch.setattr(gs, "_BUSY", {"gw-b"})
    assert refused("gw-b") == 409 and len(sent) == 1
    monkeypatch.setattr(gs, "_BUSY", set())

    def down(*_):
        raise OSError("no route")
    monkeypatch.setattr(gs, "ask", down)
    assert refused("gw-b") == 502 and gs._BUSY == set()
    assert [action for action, _ in ask_us.audit] == ["gateway_fleet_action", "gateway_fleet_action", "gateway_fleet_action_failed"]


def test_a_member_that_is_down_is_a_row_and_not_an_error(ask_us, monkeypatch):
    def down(*_):
        raise OSError("no route")
    monkeypatch.setattr(gs, "ask", down)
    rows = {row["name"]: row for row in asyncio.run(gs.fleet(None, None))["gateways"]}
    assert (rows["gw-a"]["self"], rows["gw-a"]["reachable"], rows["gw-b"]["self"], rows["gw-b"]["reachable"]) == (True, True, False, False)
    monkeypatch.setattr(gs, "ask", lambda member, body: {"status": {"name": "liar", "self": True}})
    row = [r for r in asyncio.run(gs.fleet(None, None))["gateways"] if r["name"] == "gw-b"][0]
    assert row["self"] is False and row["reachable"] is True


def test_the_two_kinds_of_order_reach_the_control_agent(here):
    assert asyncio.run(gs.local_action("rollback")) == {"ok": "/v1/release-follow"} and here.calls[-1][1] == {"action": "rollback"}
    assert asyncio.run(gs.local_action("health")) == {"ok": "/v1/health-check"}
    with pytest.raises(ValueError):
        asyncio.run(gs.local_action("wipe"))
