"""An edge router that is taken off the Edge routers list is told to stop, and its data is refused here: also behind a T2, where no link of ours goes down."""

import asyncio
import os
import pathlib
import sys

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import edge_control, edge_removal, fleet_inventory, router_config  # noqa: E402
from test_behind_t2 import DIRECT, ONE, TWO, fields, template  # noqa: E402,F401


@pytest.fixture(autouse=True)
def forgotten():
    edge_removal._seen.clear()


def test_who_leaves_the_list_is_remembered_and_who_comes_back_is_not(monkeypatch):
    live = fields(ONE, DIRECT, removed_edges=[TWO])
    monkeypatch.setattr(router_config, "read_fields", lambda: live)
    assert edge_removal.with_removed(fields(DIRECT)).removed_edges == [TWO, ONE]
    assert edge_removal.with_removed(fields(ONE, TWO)).removed_edges == [DIRECT]
    assert edge_removal.with_removed(fields(ONE, DIRECT)).removed_edges == [TWO]          # what the console sends does not name them: they stay


def test_the_memory_has_a_limit_and_the_oldest_goes_first(monkeypatch):
    many = [f"xx/org/inter1/e{n}-edge" for n in range(router_config.MAX_EDGE_ROUTERS)]
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(ONE, removed_edges=many))
    assert edge_removal.with_removed(fields()).removed_edges == [*many[1:], ONE]


def test_a_first_install_without_a_config_has_nobody_to_remember(monkeypatch):
    def none():
        raise OSError("no config yet")
    monkeypatch.setattr(router_config, "read_fields", none)
    assert edge_removal.with_removed(fields(ONE)).removed_edges == []


@pytest.mark.parametrize("trusted", [["swarm1"], []])
def test_the_removed_are_read_back_from_the_running_config(template, trusted):  # noqa: F811
    text = router_config.render(fields(DIRECT, removed_edges=[ONE, "xx/sp/b-edge"], trusted_peers=trusted))
    found = router_config.extract(text)
    assert found.removed_edges == [ONE, "xx/sp/b-edge"] and found.edge_routers == [DIRECT]
    access = json5.loads(text)["access_control"]
    subjects = {s["id"] for s in access["subjects"]}
    assert all(set(p["subjects"]) <= subjects for p in access["policies"])
    assert {r["id"] for r in access["rules"]} == {r for p in access["policies"] for r in p["rules"]}


def rounds(monkeypatch, listed, removed, revoked, answers):
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(*listed, removed_edges=removed))
    sent = []

    async def send(target):
        sent.append(target)
        return answers.get(target)
    asyncio.run(edge_removal.hold_round(set(revoked), send))
    return sent


def test_every_round_holds_the_removed_and_the_revoked(monkeypatch):
    """Each round again: a gateway that has not taken the new list yet would open it."""
    ok = {"ok": True, "was_open": False}
    for _ in range(2):
        assert sorted(rounds(monkeypatch, [DIRECT], [ONE], ["r-edge"], {ONE: ok, DIRECT: ok})) == [ONE, DIRECT]
    assert edge_removal.problems({ONE}) == [] and edge_removal.suspects() == []


def test_a_revoked_router_is_not_asked_for_its_status(monkeypatch):
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(ONE, DIRECT))
    assert fleet_inventory.ask_targets({"r-edge"}) == [ONE]
    assert fleet_inventory.ask_targets({ONE}) == [DIRECT]


def test_what_did_not_stop_is_said(monkeypatch):
    rounds(monkeypatch, [], [ONE, TWO], [], {ONE: {"ok": False, "error": "unknown action: 'hold'"}})
    assert edge_removal.suspects()
    alive = edge_removal.problems({ONE})
    assert len(alive) == 1 and ONE in alive[0] and "inter1" in alive[0]                   # TWO is not heard: it is off or cut, nothing to do
    rounds(monkeypatch, [], [ONE], [], {ONE: {"ok": True, "was_open": True}})
    assert edge_removal.problems({ONE}) == []                                             # the first hold that lands finds it open: that is the removal
    rounds(monkeypatch, [], [ONE], [], {ONE: {"ok": True, "was_open": True}})
    assert "another gateway" in edge_removal.problems({ONE})[0]
    rounds(monkeypatch, [ONE], [], [], {})
    assert edge_removal.problems({ONE}) == []                                             # approved again


def test_the_hold_is_signed_like_a_command_but_no_person_can_send_it(monkeypatch):
    seen = {}
    monkeypatch.setattr(edge_control, "_identity", lambda: (b"key", b"chain"))
    monkeypatch.setattr(edge_control, "sign", lambda payload, key, chain: payload)
    monkeypatch.setattr(edge_control, "_send", lambda target, envelope, counter, wait: seen.update(envelope, wait=wait) or {"ok": True, "counter": counter})
    assert asyncio.run(edge_control.send_hold(ONE))["ok"]
    assert (seen["action"], seen["target"]) == ("hold", ONE) and seen["wait"] <= 5
    with pytest.raises(ValueError):
        asyncio.run(edge_control.send_signed(ONE, "hold", {}))


def test_a_change_of_the_list_asks_soon_and_asks_again_while_the_router_restarts(monkeypatch):
    assert fleet_inventory.wait_after_round() >= 200
    rounds(monkeypatch, [], [ONE], [], {})
    waits = []
    for _ in range(8):
        waits.append(fleet_inventory.wait_after_round())
        rounds(monkeypatch, [], [ONE], [], {})
    assert waits[0] <= 30 and waits[-1] >= 200                                            # one that is off does not keep the round short


def test_no_command_of_a_person_goes_to_a_removed_router(monkeypatch):
    """Any command would let it send again."""
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(DIRECT, removed_edges=[ONE]))
    monkeypatch.setattr(edge_control, "_send", lambda *a: pytest.fail("sent"))
    with pytest.raises(ValueError, match="removed"):
        asyncio.run(edge_control.send_signed(ONE, "status", {}))


def test_what_is_shown_and_checked_is_what_is_saved(monkeypatch):
    from api import config
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(DIRECT, ONE))
    monkeypatch.setattr(config, "refuse_if_required", lambda _: None)
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples/zenoh-router.json5.tmpl"))
    checked = []
    monkeypatch.setattr(config, "validate_rendered_config", lambda text: checked.append(text) or (True, ""))
    shown = asyncio.run(config.render_config(fields(DIRECT), _=None))["rendered"]
    asyncio.run(config.validate_config(fields(DIRECT), _=None))
    assert "pod-removed-ctl" in shown and checked == [shown]


def test_a_router_that_moved_to_another_root_is_approved_there(monkeypatch):
    """The intent asks by certificate name, which is the same in both places."""
    monkeypatch.setattr(router_config, "read_fields", lambda: fields("yy/org/r-edge", removed_edges=[DIRECT, "xx/sp/b-edge", ONE]))
    assert edge_removal.removed_names() == {"b-edge", ONE}


def test_a_raw_config_cannot_forget_whom_it_removes(monkeypatch, template):  # noqa: F811
    from api import config
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(DIRECT, ONE, removed_edges=[TWO]))
    monkeypatch.setattr(config, "create_revision", lambda *a, **k: pytest.fail("applied"))
    for text, gone in ((router_config.render(fields(DIRECT, removed_edges=[TWO])), ONE), (router_config.render(fields(DIRECT, ONE)), TWO)):
        with pytest.raises(config.HTTPException) as refused:
            asyncio.run(config.put_rendered_config(config.RenderedConfigRequest(rendered=text), db=None, actor=None))
        assert refused.value.status_code == 409 and gone in refused.value.detail


@pytest.mark.parametrize("root,revoked", [(ONE, False), (DIRECT, True)])
def test_a_command_to_a_removed_or_revoked_router_is_refused_with_the_reason(monkeypatch, root, revoked):
    from api import fleet_registry

    async def is_revoked(_db, _name):
        return revoked

    async def audit(*_a, **_k):
        return None
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(DIRECT, removed_edges=[ONE]))
    monkeypatch.setattr(fleet_registry, "is_revoked", is_revoked)
    monkeypatch.setattr(edge_control, "write_audit", audit)
    monkeypatch.setattr(edge_control, "_send", lambda *a: pytest.fail("sent"))
    with pytest.raises(edge_control.HTTPException) as refused:
        asyncio.run(edge_control.send_command(edge_control.EdgeCommand(target=root, action="status", args={}), actor=None, db=None))
    assert refused.value.status_code == 409 and root in refused.value.detail


def test_a_router_approved_again_during_the_round_is_not_held(monkeypatch):
    now = {"removed": [ONE, TWO]}
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(removed_edges=now["removed"]))
    sent = []

    async def send(root):
        sent.append(root)
        now["removed"] = []
        return {"ok": True}
    asyncio.run(edge_removal.hold_round(set(), send))
    assert sent == [ONE]


def test_a_direct_router_that_did_not_stop_is_said_too(monkeypatch):
    from api import fleet_pending
    asked = []
    monkeypatch.setattr(fleet_pending, "_alive", lambda *keys: asked.extend(keys) or [f"{DIRECT}/_meta/alive/cot"])

    async def silent(_root):
        return None
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(removed_edges=[DIRECT, ONE]))
    asyncio.run(edge_removal.hold_round(set(), silent))
    said = asyncio.run(fleet_pending.removals_that_failed())
    assert len(said) == 1 and DIRECT in said[0]
    assert sorted(asked) == sorted(f"{root}/_meta/alive/**" for root in (DIRECT, ONE))
