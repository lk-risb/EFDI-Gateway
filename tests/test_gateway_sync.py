"""Gateways as equals: a local edit becomes version + 1, the higher (version, origin) wins the same way everywhere, bad documents are refused."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")

from api import gateway_sync as gs  # noqa: E402

MEMBERS = [{"name": "gw-b", "url": "https://gw-b.example:1414/"}, {"name": "gw-a", "url": "https://gw-a.example"}]


def doc(**changes):
    base = {"members": gs.clean_members(MEMBERS), "config": {"edge_routers": ["XX/UNIT/A-EDGE"], "partners": [], "share_keys": []},
            "intent": {"version": 3, "settings": {}, "release": None, "canaries": [], "wave_pct": 10, "min_confirm_pct": 50},
            "release_rules": [], "signers": "", "endpoints": {"tak": []}}
    return {**base, **changes}


def test_members_are_validated_sorted_and_unique():
    assert gs.clean_members(MEMBERS + [{"name": "GW-A", "url": "https://gw-a.example"}]) == [
        {"name": "GW-A", "url": "https://gw-a.example"}, {"name": "gw-b", "url": "https://gw-b.example:1414"}]
    for bad in ([{"name": "gw a", "url": "https://x"}], [{"name": "gw", "url": "http://x"}], [{"name": "gw"}], "nope", [{"name": f"g{i}", "url": "https://x"} for i in range(17)]):
        with pytest.raises(ValueError):
            gs.clean_members(bad)


def test_a_local_edit_is_one_version_up_and_only_once():
    state = {}
    assert gs.note_local_change(state, doc(), "gw-a") and state["version"] == 1 and state["origin"] == "gw-a"
    assert not gs.note_local_change(state, doc(), "gw-a") and state["version"] == 1
    assert gs.note_local_change(state, doc(signers="x"), "gw-a") and state["version"] == 2


def test_the_higher_version_wins_and_a_tie_is_settled_the_same_way_on_both_sides():
    assert gs.newer((5, "gw-b"), (4, "gw-a")) and not gs.newer((4, "gw-b"), (5, "gw-a"))
    assert gs.newer((5, "gw-b"), (5, "gw-a")) and not gs.newer((5, "gw-a"), (5, "gw-b"))      # exactly one of the two gives way
    assert not gs.newer((5, "gw-a"), (5, "gw-a"))                                             # the same document: nothing to do


def test_only_a_well_formed_document_is_accepted():
    assert gs.check_doc(doc())["members"][0]["name"] == "gw-a"
    for bad in ({}, {**doc(), "extra": 1}, doc(config={"edge_routers": "x", "partners": []}), doc(config={"edge_routers": [], "partners": [], "trusted_peers": []}),
                doc(config={"edge_routers": [], "partners": [], "share_keys": "from/x/**"}), doc(config={"edge_routers": [], "share_keys": []}),
                doc(intent={"version": "3"}), doc(signers=5), doc(members=[{"name": "x", "url": "ftp://x"}]),
                doc(endpoints={}), doc(endpoints={"tak": "x"}), doc(endpoints={"tak": [1]})):
        with pytest.raises(ValueError):
            gs.check_doc(bad)


def test_differing_names_the_sections_that_would_be_lost():
    assert gs.differing(doc(), doc()) == []
    assert gs.differing(doc(), doc(signers="k", release_rules=[{"source": "x", "affiliation": "", "to": []}])) == ["release_rules", "signers"]


def test_state_file_round_trip_is_private(tmp_path):
    path = tmp_path / "s.json"
    gs.write_state({"version": 2, "members": MEMBERS}, path)
    assert gs.read_state(path)["version"] == 2 and oct(path.stat().st_mode & 0o777) == "0o640"      # group efdi: the native services read the member list
    assert gs.read_state(tmp_path / "none") == {}


def test_endpoint_rows_are_shared_without_their_own_certificate_files_and_checked_like_a_webui_entry():
    local = [{"name": "tak-a", "host": "10.0.0.5", "port": 8089, "cert": "/x/c.pem", "key": "/x/k.pem", "ca": "/x/ca.pem"}]
    assert gs.shared_rows(local) == [{"name": "tak-a", "host": "10.0.0.5", "port": 8089}]
    merged = gs.merge_rows([{"name": "tak-a", "host": "10.0.0.6"}, {"name": "tak-b", "host": "tak.example.org"}], local)
    assert merged[0]["host"] == "10.0.0.6" and merged[0]["key"] == "/x/k.pem"            # this gateway's key path stays
    assert "key" not in merged[1] and merged[1]["port"] == 8089                           # a new row: defaults, no certificate yet
    with pytest.raises(Exception):
        gs.merge_rows([{"name": "Bad Name", "host": "x"}], [])
    with pytest.raises(Exception):
        gs.merge_rows([{"name": "a", "host": "bad host!"}], [])


def test_the_lowest_lease_token_holds_each_target():
    keys = ["xx/org/unit/_lease/c2-feeder/abc/0100-gateway4", "xx/org/unit/_lease/c2-feeder/abc/0050-gateway3",
            "xx/org/unit/_lease/translate/edge1/0100-gateway4", "xx/org/unit/other/x", "xx/org/unit/_lease/bad"]
    assert gs.lease_holders(keys, "xx/org/unit") == {"c2-feeder": {"abc": "gateway3"}, "translate": {"edge1": "gateway4"}}


@pytest.fixture()
def members_world():
    from cryptography.hazmat.primitives import serialization
    from test_deploy_credentials import NOW, _leaf, _make_ca
    ca_key, ca_cert = _make_ca()
    root = ca_cert.public_bytes(serialization.Encoding.PEM)
    gs._LAST_COUNTER.clear()
    keys = {n: _leaf(ca_key, ca_cert, n) for n in ("gw-a", "gw-b", "outsider")}
    other_ca_key, other_ca = _make_ca("Another Root")
    keys["forged"] = _leaf(other_ca_key, other_ca, "gw-b")
    return root, keys, NOW


def test_only_a_member_gateway_may_ask_and_never_twice_with_the_same_request(members_world):
    from api.signed_command import CommandError, sign
    root, keys, now = members_world

    def req(signer, action="status", counter=1, target="gw-a"):
        return sign({"action": action, "target": target, "issued_at": now, "counter": counter}, *keys[signer])
    caller, payload = gs.authorize_member(req("gw-b"), MEMBERS, "gw-a", root, now=now)
    assert caller == "gw-b" and payload["action"] == "status"
    for bad, why in ((req("gw-b"), "already used"),                                 # replay of the same counter
                     (req("outsider", counter=5), "not a member"),                   # valid certificate, not listed
                     (req("forged", counter=6), "chain"),                            # a member's name from another CA
                     (req("gw-b", action="delete-everything", counter=7), "not a gateway request"),
                     (req("gw-b", counter=8, target="gw-c"), "another router"),
                     ({"chain": "junk"}, "not a signed request")):
        with pytest.raises(CommandError, match=why):
            gs.authorize_member(bad, MEMBERS, "gw-a", root, now=now)
    assert gs.authorize_member(req("gw-b", action="act", counter=9), MEMBERS, "gw-a", root, now=now)[1]["action"] == "act"
    with pytest.raises(CommandError, match="not a member"):                         # a gateway never takes its own request
        gs.authorize_member(req("gw-a", counter=10), MEMBERS, "gw-a", root, now=now)


def test_counters_never_repeat_within_one_millisecond():
    values = [gs._counter() for _ in range(1000)]
    assert values == sorted(set(values))


# ---- accounts and joining ---------------------------------------------------------------------------------------------------------------

H1, H2 = "$2b$12$" + "a" * 53, "$2b$12$" + "b" * 53
BOSS = {"username": "boss", "password_hash": H1, "role": "superadmin"}


def test_accounts_are_checked_sorted_and_must_keep_a_superadmin():
    reader = {"username": "ann", "password_hash": H2, "role": "readonly"}
    assert gs.clean_users([BOSS, reader]) == [reader, BOSS]
    for bad in ("x", [reader],                                                       # no superadmin: it would lock every console out
                [{**BOSS, "role": "root"}], [{**BOSS, "password_hash": "plain"}], [{**BOSS, "password_hash": H1 + "\n"}],
                [{**BOSS, "username": "a b"}], [{**BOSS, "is_active": True}], [{**BOSS, "role": ["superadmin"]}]):
        with pytest.raises(ValueError):
            gs.clean_users(bad)
    assert gs.check_doc(doc(users=[BOSS]))["users"] == [BOSS]
    left_out = gs.check_doc(doc(users=[reader]))                                     # a bad list never blocks the other sections
    assert "users" not in left_out and "superadmin" in left_out["refused"] and left_out["signers"] == ""
    with pytest.raises(ValueError):
        gs.check_doc({**doc(users=[BOSS]), "refused": "x"})                          # the note is never taken from a member


def test_a_document_from_older_code_has_no_accounts_and_never_touches_them(monkeypatch):
    old = gs.check_doc(doc())                                                           # no users section: accepted as it is
    assert "users" not in old and gs.differing(doc(users=[BOSS]), old) == []

    async def must_not_run(*_):
        raise AssertionError("accounts applied from a document that has none")
    monkeypatch.setattr(gs, "apply_users", must_not_run)
    import asyncio
    assert asyncio.run(gs.apply_doc(None, old, doc(users=[BOSS]), {})) == []


def test_the_account_plan_matches_by_name_deactivates_instead_of_deleting_and_leaves_single_sign_on_alone():
    local = [{"username": "boss", "password_hash": H1, "role": "superadmin", "is_active": True, "auth_provider": "local"},
             {"username": "ann", "password_hash": H1, "role": "readonly", "is_active": True, "auth_provider": "local"},
             {"username": "old", "password_hash": H1, "role": "admin", "is_active": True, "auth_provider": "local"},
             {"username": "off", "password_hash": H1, "role": "admin", "is_active": False, "auth_provider": "local"},
             {"username": "sso", "password_hash": H1, "role": "admin", "is_active": True, "auth_provider": "oidc"}]
    wanted = [BOSS, {"username": "ann", "password_hash": H2, "role": "admin"}, {"username": "off", "password_hash": H1, "role": "admin"},
              {"username": "new", "password_hash": H2, "role": "readonly"}, {"username": "sso", "password_hash": H2, "role": "superadmin"}]
    plan = gs.plan_users(wanted, local)
    assert [u["username"] for u in plan["add"]] == ["new"]
    assert [u["username"] for u in plan["update"]] == ["ann", "off"]                    # new password and role; reactivated
    assert plan["deactivate"] == ["old"] and sorted(plan["end_sessions"]) == ["ann", "old"]
    assert plan["skipped"] == ["sso"]                                                    # an SSO account of that name is never converted
    assert gs.plan_users([BOSS], local[:1]) == {"add": [], "update": [], "deactivate": [], "end_sessions": [], "skipped": []}


def test_a_joining_gateway_gives_nothing_and_counts_no_edits_of_its_own():
    state = {"joining": True}
    assert gs.sync_answer(state, doc(), "gw-z") == ({"version": 0, "origin": "", "joining": True, "doc": None}, False)
    assert "version" not in state
    body, changed = gs.sync_answer({}, doc(), "gw-z")
    assert changed and body["version"] == 1 and body["origin"] == "gw-z" and body["doc"] == doc()


@pytest.fixture
def sync_world(monkeypatch):
    """sync_once with its edges replaced: the state, the identity, the database and the member answers."""
    import contextlib
    world = {"state": {}, "applied": [], "audit": [], "answers": {}, "me": "gw-z", "mine": doc()}

    @contextlib.asynccontextmanager
    async def session():
        yield None

    async def local_doc(_db, _state):
        return world["mine"]

    async def apply_doc(_db, theirs, _mine, _state):
        world["applied"].append(theirs)
        world["mine"] = theirs
        return []

    async def audit(_db, _user, action, _detail=None):
        world["audit"].append(action)
    monkeypatch.setattr(gs, "read_state", lambda path=None: world["state"])
    monkeypatch.setattr(gs, "write_state", lambda state, path=None: None)
    monkeypatch.setattr(gs, "my_name", lambda: world["me"])
    monkeypatch.setattr(gs, "SessionLocal", session)
    monkeypatch.setattr(gs, "local_doc", local_doc)
    monkeypatch.setattr(gs, "apply_doc", apply_doc)
    monkeypatch.setattr(gs, "write_audit", audit)
    monkeypatch.setattr(gs, "ask", lambda member, body, post: world["answers"][member["name"]])
    return world


def test_a_fresh_gateway_that_joins_takes_the_group_document_even_when_its_name_would_win_a_tie(sync_world):
    import asyncio
    pair = gs.clean_members([{"name": "gw-a", "url": "https://gw-a.example"}, {"name": "gw-z", "url": "https://gw-z.example"}])
    group = doc(members=pair, signers="group signer", users=[BOSS])
    sync_world["mine"] = doc(members=pair, users=[{**BOSS, "username": "installer"}])
    sync_world["answers"]["gw-a"] = {"version": 1, "origin": "gw-a", "doc": group}
    sync_world["state"].update(members=pair)
    asyncio.run(gs.sync_once(now=1.0))
    assert sync_world["applied"] == [] and sync_world["state"]["origin"] == "gw-z"       # without join: the fresh gateway wins (1, gw-z) > (1, gw-a)

    sync_world.update(state={"members": pair, "joining": True}, mine=doc(members=pair, users=[{**BOSS, "username": "installer"}]))
    state = asyncio.run(gs.sync_once(now=2.0))
    assert sync_world["applied"] == [gs.check_doc(group)] and "joining" not in state
    assert (state["version"], state["origin"]) == (1, "gw-a") and sync_world["audit"] == ["gateway_sync_joined"]
    assert "overridden" not in state                                                     # the installer defaults are not kept as a lost edit


def test_a_member_that_is_joining_is_never_adopted(sync_world):
    import asyncio
    pair = gs.clean_members([{"name": "gw-a", "url": "https://gw-a.example"}, {"name": "gw-z", "url": "https://gw-z.example"}])
    sync_world.update(me="gw-a", mine=doc(members=pair), state={"members": pair, "version": 1, "origin": "gw-a", "digest": gs.digest(doc(members=pair))})
    sync_world["answers"]["gw-z"] = {"version": 9, "origin": "gw-z", "joining": True, "doc": doc(members=pair, signers="installer")}
    state = asyncio.run(gs.sync_once(now=1.0))
    assert sync_world["applied"] == [] and state["version"] == 1 and "joining" in state["last"]["gw-z"]["note"]


def test_the_first_member_list_must_say_join_or_start(monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from fastapi import HTTPException

    async def audit(*_):
        return None
    monkeypatch.setattr(gs, "STATE_PATH", tmp_path / "gateway-sync.json")
    monkeypatch.setattr(gs, "write_audit", audit)

    def put(**body):
        return asyncio.run(gs.put_members(gs.MembersIn(**body), actor=SimpleNamespace(id=None), db=None))
    with pytest.raises(HTTPException) as refused:
        put(members=MEMBERS)
    assert refused.value.status_code == 400 and gs.read_state() == {}
    assert put(members=MEMBERS, join=True)["joining"] is True
    assert put(members=MEMBERS)["joining"] is True                                       # a later edit of the list keeps joining
    assert put(members=[])["joining"] is False and "joining" not in gs.read_state()        # leaving the group ends it
    assert put(members=MEMBERS, join=False)["joining"] is False


def test_accounts_are_applied_to_a_real_database_by_name_and_never_deleted():
    if os.environ.get("EFDI_TEST_POSTGRES") != "1":
        pytest.skip("set EFDI_TEST_POSTGRES=1 with a disposable PostgreSQL instance")
    import asyncio
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from sqlalchemy import select
    from api.db import SessionLocal, engine
    from api.models import AdminUser, Base, RefreshToken
    tag = uuid4().hex[:8]
    later = datetime.now(timezone.utc) + timedelta(hours=1)

    async def run():
        await engine.dispose()                               # connections pooled by an earlier test belong to its closed event loop
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with SessionLocal() as db:                     # one transaction, rolled back: other tests' accounts are never changed
            users = {n: AdminUser(username=f"{n}-{tag}", password_hash=H1, role=r) for n, r in (("keep", "superadmin"), ("change", "readonly"), ("gone", "admin"))}
            users["sso"] = AdminUser(username=f"sso-{tag}", password_hash=H1, role="admin", auth_provider="oidc", oidc_subject=f"sub-{tag}")
            db.add_all(users.values())
            await db.flush()
            db.add_all(RefreshToken(user_id=users[n].id, token_hash=f"{n}-{tag}", expires_at=later) for n in ("keep", "change", "gone"))
            await db.flush()
            errors = await gs.apply_users(db, gs.clean_users([
                {"username": f"keep-{tag}", "password_hash": H1, "role": "superadmin"},
                {"username": f"change-{tag}", "password_hash": H2, "role": "admin"},
                {"username": f"new-{tag}", "password_hash": H2, "role": "readonly"},
                {"username": f"sso-{tag}", "password_hash": H2, "role": "superadmin"}]))
            await db.flush()
            rows = {u.username.rsplit("-", 1)[0]: (u.password_hash, u.role, u.is_active, u.auth_provider, u.created_by)
                    for u in (await db.execute(select(AdminUser).where(AdminUser.username.like(f"%-{tag}")))).scalars()}
            revoked = {t.token_hash.rsplit("-", 1)[0]: t.revoked
                       for t in (await db.execute(select(RefreshToken).where(RefreshToken.token_hash.like(f"%-{tag}")))).scalars()}
            listed = [u["username"] for u in await gs.local_users(db) if u["username"].endswith(tag)]
            await db.rollback()
        await engine.dispose()                               # pooled connections belong to this event loop: the next test runs its own
        return errors, rows, revoked, listed
    errors, rows, revoked, listed = asyncio.run(run())
    assert errors == [f"users: sso-{tag} is a single sign-on account here: left alone"]
    assert rows["keep"][:3] == (H1, "superadmin", True) and rows["change"][:3] == (H2, "admin", True)
    assert rows["gone"][2] is False                                                      # deactivated, the row is still there
    assert rows["new"] == (H2, "readonly", True, "local", "gateway-sync")
    assert rows["sso"][:4] == (H1, "admin", True, "oidc")
    assert revoked == {"keep": False, "change": True, "gone": True}                      # new password or deactivated: sessions end
    assert listed == [f"change-{tag}", f"keep-{tag}", f"new-{tag}"]


def test_a_join_waits_for_a_member_whose_document_carries_the_accounts(sync_world):
    import asyncio
    pair = gs.clean_members([{"name": "gw-a", "url": "https://gw-a.example"}, {"name": "gw-z", "url": "https://gw-z.example"}])
    sync_world.update(state={"members": pair, "joining": True}, mine=doc(members=pair, users=[{**BOSS, "username": "installer"}]))
    sync_world["answers"]["gw-a"] = {"version": 4, "origin": "gw-a", "doc": doc(members=pair)}                 # older code: no accounts
    state = asyncio.run(gs.sync_once(now=1.0))
    assert sync_world["applied"] == [] and state["joining"] is True and "older code" in state["last"]["gw-a"]["note"]
    sync_world["answers"]["gw-a"] = {"version": 4, "origin": "gw-a", "doc": doc(members=pair, users=[{**BOSS, "role": "admin"}])}
    state = asyncio.run(gs.sync_once(now=2.0))
    assert sync_world["applied"] == [] and state["joining"] is True and "superadmin" in state["last"]["gw-a"]["note"]


def test_a_failed_account_apply_stops_the_adoption_so_stale_accounts_never_win_later(monkeypatch):
    import asyncio
    calls = []

    class Db:
        async def commit(self):
            calls.append("commit")

        async def rollback(self):
            calls.append("rollback")

    async def broken(_db, _users):
        raise RuntimeError("database went away")
    monkeypatch.setattr(gs, "apply_users", broken)
    state = {"members": []}
    with pytest.raises(RuntimeError):
        asyncio.run(gs.apply_doc(Db(), doc(users=[BOSS], signers="new"), doc(users=[{**BOSS, "password_hash": H2}]), state))
    assert calls == ["rollback"] and state == {"members": []}                            # nothing else applied, retried next round


def test_settings_that_could_not_be_applied_are_tried_again_and_given_to_nobody(sync_world, monkeypatch):
    """A failed config apply was recorded as taken: a router the group had cut stayed admitted here for good, and went on to a third gateway."""
    import asyncio
    pair = gs.clean_members([{"name": "gw-a", "url": "https://gw-a.example"}, {"name": "gw-z", "url": "https://gw-z.example"}])
    old, wanted = doc(members=pair), doc(members=pair, config={"edge_routers": [], "partners": []})
    sync_world.update(mine=old, state={"members": pair, "version": 4, "origin": "gw-a", "digest": gs.digest(old)})
    sync_world["answers"]["gw-a"] = {"version": 5, "origin": "gw-a", "doc": wanted}
    tries, outcome = [], ["config: rolled_back"]

    async def apply_doc(_db, theirs, _mine, _state):
        tries.append(theirs)
        if not outcome:
            sync_world["mine"] = theirs
        return list(outcome)
    monkeypatch.setattr(gs, "apply_doc", apply_doc)
    state = asyncio.run(gs.sync_once(now=1000.0))
    assert (state["version"], state["origin"], state["errors"]) == (4, "gw-a", outcome) and sync_world["audit"] == ["gateway_sync_incomplete"]
    assert gs.sync_answer(state, sync_world["mine"], "gw-z")[0]["doc"] is None
    asyncio.run(gs.sync_once(now=1060.0))
    assert len(tries) == 1                                                                # an apply can restart services: not every round
    asyncio.run(gs.sync_once(now=1000.0 + gs.RETRY_S))
    asyncio.run(gs.sync_once(now=1000.0 + 2 * gs.RETRY_S))
    assert len(tries) == 2 and "overridden" not in state                                  # the second wait is twice as long
    sync_world["mine"] = doc(members=pair, signers="edited here while it waits")
    outcome.clear()
    state = asyncio.run(gs.sync_once(now=1000.0 + 3 * gs.RETRY_S))
    assert state["overridden"][0]["doc"]["signers"] == "edited here while it waits"       # replaced, but kept and in the audit log
    assert "gateway_sync_overridden" in sync_world["audit"]
    assert len(tries) == 3 and "failed" not in state and (state["version"], state["errors"]) == (5, [])
    assert gs.sync_answer(state, sync_world["mine"], "gw-z")[0]["doc"] == sync_world["mine"]


def test_a_name_left_alone_is_no_failure_and_an_older_document_does_not_end_one(sync_world, monkeypatch):
    import asyncio
    three = gs.clean_members([{"name": n, "url": f"https://{n}.example"} for n in ("gw-a", "gw-b", "gw-z")])
    base = doc(members=three)
    sync_world.update(mine=base, state={"members": three, "version": 3, "origin": "gw-a", "digest": gs.digest(base)})
    sync_world["answers"].update({"gw-a": {"version": 5, "origin": "gw-a", "doc": doc(members=three, signers="five")},
                                  "gw-b": {"version": 4, "origin": "gw-a", "doc": doc(members=three, signers="four")}})
    tries = []

    async def apply_doc(_db, theirs, _mine, _state):
        tries.append(theirs["signers"])
        return ["signers: broken"] if theirs["signers"] == "five" else ["users: sso is a single sign-on account here: left alone"]
    monkeypatch.setattr(gs, "apply_doc", apply_doc)
    state = asyncio.run(gs.sync_once(now=1000.0))
    assert tries == ["five"] and state["failed"]["version"] == 5
    del sync_world["answers"]["gw-a"]
    sync_world["state"] = {"members": three, "version": 3, "origin": "gw-a", "digest": gs.digest(base)}
    state = asyncio.run(gs.sync_once(now=1000.0))
    assert state["version"] == 4 and "failed" not in state and len(state["errors"]) == 1


def test_the_shared_document_carries_the_lists_of_the_live_config(monkeypatch):
    from api import fleet_intent, release_rules, release_signers, router_config, tak_servers

    async def intent(db):
        return dict(version=1, settings={}, release="", canaries=[], wave_pct=10, min_confirm_pct=50)

    async def users(db):
        return []
    monkeypatch.setattr(router_config, "read_fields", lambda: type("F", (), {"edge_routers": ["b/x-edge", "a/y-edge"], "partners": ["pa"], "share_keys": ["from/z/**", "from/b/**"]})())
    monkeypatch.setattr(fleet_intent, "load_intent", intent)
    monkeypatch.setattr(gs, "local_users", users)
    monkeypatch.setattr(release_rules, "_read", lambda: [])
    monkeypatch.setattr(release_signers, "read_signers", lambda: "")
    monkeypatch.setattr(tak_servers, "read_rows", list)
    doc = asyncio.run(gs.local_doc(None, {}))
    assert doc["config"] == {"edge_routers": ["a/y-edge", "b/x-edge"], "partners": ["pa"], "share_keys": ["from/b/**", "from/z/**"]}
