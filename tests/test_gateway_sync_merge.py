"""Changes made on two gateways before they have talked must both survive: each side merges against the newest document both have held."""
import asyncio
import contextlib
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_gateway_sync import BOSS, doc, gs

NAMES = ("gw-a", "gw-b", "gw-c")


@pytest.fixture
def group(monkeypatch):
    """Three gateways that run the real sync_once; only the identity, the database and the wire are replaced."""
    members = gs.clean_members([{"name": n, "url": f"https://{n}.example"} for n in NAMES])
    world = {"me": "gw-a", "down": set(),
             "mine": {n: doc(members=members, users=[BOSS]) for n in NAMES}, "state": {n: {"members": members} for n in NAMES}}

    @contextlib.asynccontextmanager
    async def session():
        yield None

    async def local_doc(_db, _state):
        return copy.deepcopy(world["mine"][world["me"]])

    async def apply_doc(_db, theirs, _mine, _state):
        world["mine"][world["me"]] = copy.deepcopy(theirs)
        return []

    async def audit(*_):
        pass

    def ask(member, body, post):
        name = member["name"]
        if name in world["down"] or world["me"] in world["down"]:
            raise OSError("cut off")
        asker, world["me"] = world["me"], name
        try:
            return copy.deepcopy(gs.sync_answer(world["state"][name], copy.deepcopy(world["mine"][name]), name)[0])
        finally:
            world["me"] = asker

    monkeypatch.setattr(gs, "read_state", lambda path=None: world["state"][world["me"]])
    monkeypatch.setattr(gs, "write_state", lambda state, path=None: None)
    world["kept"] = {n: {} for n in NAMES}
    monkeypatch.setattr(gs, "read_kept", lambda: copy.deepcopy(world["kept"][world["me"]]), raising=False)
    monkeypatch.setattr(gs, "write_kept", lambda kept: world["kept"].__setitem__(world["me"], copy.deepcopy(kept)), raising=False)
    monkeypatch.setattr(gs, "my_name", lambda: world["me"])
    monkeypatch.setattr(gs, "SessionLocal", session)
    monkeypatch.setattr(gs, "local_doc", local_doc)
    monkeypatch.setattr(gs, "apply_doc", apply_doc)
    monkeypatch.setattr(gs, "write_audit", audit)
    monkeypatch.setattr(gs, "ask", ask)

    def rounds(count=4, order=NAMES):
        for _ in range(count):
            for name in order:
                world["me"] = name
                asyncio.run(gs.sync_once(now=1.0))
    world["rounds"] = rounds
    rounds()                                                    # everybody starts from one document
    return world


def same(world):
    documents = [world["mine"][n] for n in NAMES]
    assert documents[0] == documents[1] == documents[2]
    return documents[0]


def partners(world, name, *add, drop=()):
    config = world["mine"][name]["config"]
    config["partners"] = sorted((set(config["partners"]) | set(add)) - set(drop))


def overridden(world):
    return {n: world["state"][n]["overridden"] for n in NAMES if world["state"][n].get("overridden")}


RULE = {"source": "tak", "affiliation": "", "to": ["sitaware"]}


@pytest.mark.parametrize("order", [NAMES, NAMES[::-1]])
def test_two_different_changes_at_the_same_time_are_both_kept(group, order):
    partners(group, "gw-a", "from-a")
    group["mine"]["gw-b"]["release_rules"] = [RULE]
    group["rounds"](order=order)
    end = same(group)
    assert end["config"]["partners"] == ["from-a"] and end["release_rules"] == [RULE]
    assert overridden(group) == {}


@pytest.mark.parametrize("order", [NAMES, NAMES[::-1], ("gw-b", "gw-c", "gw-a")])
def test_three_gateways_changing_the_same_list_keep_all_three_entries(group, order):
    for name in NAMES:
        partners(group, name, "from-" + name)
    group["rounds"](6, order)
    assert same(group)["config"]["partners"] == ["from-gw-a", "from-gw-b", "from-gw-c"]
    assert overridden(group) == {}


@pytest.mark.parametrize("order", [NAMES, NAMES[::-1]])
def test_a_shared_key_reaches_every_gateway(group, order):
    """Without it a gateway's own router drops what goes to a partner: the second gateway would send nothing after the first is lost."""
    group["mine"]["gw-b"]["config"]["share_keys"] = ["from/xx/org/**"]
    partners(group, "gw-a", "from-a")
    group["rounds"](order=order)
    assert same(group)["config"] == {"edge_routers": ["XX/UNIT/A-EDGE"], "partners": ["from-a"], "share_keys": ["from/xx/org/**"]}


def test_a_document_of_an_older_version_takes_no_shared_key_away(group):
    """An older gateway does not know the setting: its document has none, and that is not a removal."""
    group["mine"]["gw-b"]["config"]["share_keys"] = ["from/xx/org/**"]
    group["rounds"]()
    del group["mine"]["gw-a"]["config"]["share_keys"]            # gw-a runs the older version and is edited there
    partners(group, "gw-a", "from-a")
    group["rounds"](1, ("gw-a", "gw-b", "gw-c"))
    for name in ("gw-b", "gw-c"):
        assert group["mine"][name]["config"]["share_keys"] == ["from/xx/org/**"] and group["mine"][name]["config"]["partners"] == ["from-a"]


@pytest.mark.parametrize("first,holder", [("gw-a", "gw-b"), ("gw-b", "gw-a"), ("gw-c", "gw-b"), ("gw-b", "gw-b")])
def test_an_update_one_gateway_at_a_time_keeps_the_only_shared_key(group, first, holder):
    """Before the update each gateway has its own list and no document tells it. The first one updated has an empty list and a newer document: that empties nobody."""
    for name in NAMES:                                                        # as the older version leaves them: one document, without the setting
        group["mine"][name]["config"].pop("share_keys", None)
        group["state"][name]["digest"] = gs.digest(group["mine"][name])
    rest = [name for name in NAMES if name != first]
    for updated in ([first], rest[:1], rest[1:]):
        for name in updated:
            group["mine"][name]["config"]["share_keys"] = ["from/xx/org/**"] if name == holder else []
        done = [name for name in NAMES if "share_keys" in group["mine"][name]["config"]]
        group["down"] = {name for name in NAMES if name not in done}       # an older gateway refuses the new document
        group["rounds"](order=done)
    assert same(group)["config"]["share_keys"] == ["from/xx/org/**"]


@pytest.mark.parametrize("order", [NAMES, NAMES[::-1]])
def test_what_was_removed_stays_removed(group, order):
    partners(group, "gw-a", "old")
    group["rounds"](order=order)
    partners(group, "gw-b", drop=("old",))
    partners(group, "gw-a", "new")                               # at the same time, gw-a still has "old"
    group["rounds"](order=order)
    assert same(group)["config"]["partners"] == ["new"]


def test_a_removal_reaches_a_gateway_that_got_the_entry_through_a_third_one(group):
    partners(group, "gw-b", "x")
    group["rounds"](1, ("gw-a",))                                # gw-a takes it from gw-b
    partners(group, "gw-a", "y")
    group["down"] = {"gw-b"}
    group["rounds"](2, ("gw-a", "gw-c"))                         # gw-c has x from gw-a only
    partners(group, "gw-b", drop=("x",))
    group["down"] = set()
    group["rounds"](6, ("gw-c", "gw-a", "gw-b"))
    assert same(group)["config"]["partners"] == ["y"]


def test_a_gateway_cut_off_keeps_its_change_beside_the_many_made_meanwhile(group):
    group["down"] = {"gw-c"}
    partners(group, "gw-c", "from-c")
    for number in range(5):
        partners(group, "gw-a", f"n{number}")
        group["rounds"](2)
    group["down"] = set()
    group["rounds"]()
    assert same(group)["config"]["partners"] == ["from-c", "n0", "n1", "n2", "n3", "n4"]


def test_the_same_entry_changed_on_two_gateways_ends_the_same_everywhere_and_the_loser_is_told(group):
    group["mine"]["gw-a"]["release_rules"] = [RULE]
    group["mine"]["gw-b"]["release_rules"] = [{**RULE, "to": ["nffi"]}]
    group["rounds"]()
    assert same(group)["release_rules"] == [{**RULE, "to": ["nffi"]}]            # equal version: the higher name wins
    assert [o["sections"] for o in overridden(group)["gw-a"]] == [["release_rules"]]


def test_a_removed_account_is_not_brought_back_by_a_change_to_it(group):
    second = {**BOSS, "username": "second"}
    group["mine"]["gw-a"]["users"] = [BOSS, second]
    group["rounds"]()
    group["mine"]["gw-a"]["users"] = [BOSS]
    group["mine"]["gw-b"]["users"] = [BOSS, {**second, "role": "admin"}]        # gw-b would win a plain conflict
    group["rounds"]()
    assert same(group)["users"] == [BOSS]


def test_a_change_everyone_took_is_not_reported_as_replaced(group):
    partners(group, "gw-a", "first")
    group["rounds"]()
    partners(group, "gw-b", "second")
    group["rounds"]()
    assert same(group)["config"]["partners"] == ["first", "second"] and overridden(group) == {}


def test_two_changes_of_the_fleet_intent_merge_and_move_its_version_on(group):
    group["mine"]["gw-a"]["intent"]["wave_pct"] = 25
    group["mine"]["gw-b"]["intent"]["settings"] = {"k": "v"}
    group["rounds"]()
    intent = same(group)["intent"]
    assert intent["wave_pct"] == 25 and intent["settings"] == {"k": "v"} and intent["version"] > 3


def test_no_password_hash_is_kept_in_the_state_file(group):
    group["mine"]["gw-a"]["users"] = [BOSS, {**BOSS, "username": "second"}]
    group["rounds"]()
    assert BOSS["password_hash"] not in str(group["state"])


def test_a_member_on_older_code_without_history_is_taken_as_before(group, monkeypatch):
    answer = {"version": 9, "origin": "gw-b", "doc": {**group["mine"]["gw-b"], "signers": "older"}}
    monkeypatch.setattr(gs, "ask", lambda member, body, post: answer)
    group["rounds"](1, ("gw-a",))
    assert group["mine"]["gw-a"]["signers"] == "older"


def test_a_member_that_asks_while_a_document_is_being_applied_gets_nothing_half_done(group, monkeypatch):
    """Applying takes a while (the router restarts). The half-applied settings are not this gateway's own change."""
    answers, apply = [], gs.apply_doc

    async def slow_apply(db, theirs, mine, state):
        name = group["me"]
        half = {**group["mine"][name], "config": theirs["config"]}        # one part is in, the rest not yet
        answers.append(gs.sync_answer(dict(group["state"][name]), half, name))
        return await apply(db, theirs, mine, state)
    monkeypatch.setattr(gs, "apply_doc", slow_apply)
    partners(group, "gw-b", "p")
    group["mine"]["gw-b"]["release_rules"] = [RULE]
    group["rounds"]()
    assert answers and all(body["joining"] and body["doc"] is None and not changed for body, changed in answers)
    assert same(group)["release_rules"] == [RULE]


@pytest.mark.parametrize("order", [NAMES, NAMES[::-1]])
def test_a_release_declared_or_cleared_beside_another_change_is_kept(group, order):
    group["mine"]["gw-a"]["intent"]["release"] = "v1.2.0"                 # it was none
    partners(group, "gw-b", "p")
    group["rounds"](order=order)
    assert same(group)["intent"]["release"] == "v1.2.0" and overridden(group) == {}
    group["mine"]["gw-b"]["intent"]["release"] = None                     # cleared again
    partners(group, "gw-a", "q")
    group["rounds"](order=order)
    assert same(group)["intent"]["release"] is None and same(group)["config"]["partners"] == ["p", "q"]


# ---- what one gateway cannot hold must not be taken for removed there ------------------------------------------------------------------

def _cannot_hold(group, monkeypatch, name, change):
    """`name` applies a document only as far as `change` lets it, as with a single sign-on account or a C2 target it does not have."""
    apply = gs.apply_doc

    async def partly(db, theirs, mine, state):
        await apply(db, theirs, mine, state)
        if group["me"] == name:
            change(group["mine"][name])
        return []
    monkeypatch.setattr(gs, "apply_doc", partly)


SECOND = {**BOSS, "username": "second"}
WIDE = {**RULE, "to": ["sitaware", "out-x"]}


def _without_second(document):
    document["users"] = [u for u in document["users"] if u["username"] != "second"]


def _narrow(document):
    document["release_rules"] = [{**r, "to": [t for t in r["to"] if t != "out-x"]} for r in document["release_rules"]]


@pytest.mark.parametrize("change,part,value", [(_without_second, "users", [BOSS, SECOND]), (_narrow, "release_rules", [WIDE])])
@pytest.mark.parametrize("editor", ["gw-a", "gw-b"])          # who makes the later, unrelated change: the one that cannot hold it, or another
def test_what_a_gateway_cannot_hold_stays_for_the_others(group, monkeypatch, change, part, value, editor):
    _cannot_hold(group, monkeypatch, "gw-a", change)
    group["mine"]["gw-b"][part] = copy.deepcopy(value)
    group["rounds"]()
    partners(group, editor, "later")
    group["rounds"]()
    for name in ("gw-b", "gw-c"):
        assert group["mine"][name][part] == value and group["mine"][name]["config"]["partners"] == ["later"]
    assert overridden(group) == {}
    versions = {group["state"][n]["version"] for n in NAMES}
    group["rounds"]()
    assert {group["state"][n]["version"] for n in NAMES} == versions            # and it settles


def test_a_real_change_of_what_a_gateway_could_not_hold_is_still_shared(group, monkeypatch):
    _cannot_hold(group, monkeypatch, "gw-a", _narrow)
    group["mine"]["gw-b"]["release_rules"] = [WIDE]
    group["rounds"]()
    group["mine"]["gw-a"]["release_rules"] = [{**RULE, "to": ["nffi"]}]
    group["rounds"]()
    assert all(group["mine"][n]["release_rules"] == [{**RULE, "to": ["nffi"]}] for n in NAMES)


# ---- a save here while a member's document is taken ---------------------------------------------------------------------------------------

def _request(method, path):
    async def body():
        return b""
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path), body=body)


def _save(world, name, entry, path="/api/config", method="PUT"):
    """A save through the console's guard: the status it answers."""
    async def write(_request):
        partners(world, name, entry)
        return SimpleNamespace(status_code=200)
    return asyncio.run(gs.guard_writes(_request(method, path), write)).status_code


@pytest.mark.parametrize("when", ["while the member is asked", "while it is applied"])
def test_a_save_made_during_an_adoption_is_never_written_over(group, monkeypatch, when):
    partners(group, "gw-b", "from-b")
    saved, ask, apply = [], gs.ask, gs.apply_doc

    def save_now():
        if group["me"] == "gw-a" and not saved:
            saved.append(_save(group, "gw-a", "late"))

    def asking(member, body, post):
        answer = ask(member, body, post)
        if when == "while the member is asked" and member["name"] == "gw-b":
            save_now()
        return answer

    async def applying(db, theirs, mine, state):
        if when == "while it is applied" and group["me"] == "gw-a" and not saved:
            saved.append((await gs.guard_writes(_request("PUT", "/api/config"), None)).status_code)
        return await apply(db, theirs, mine, state)

    monkeypatch.setattr(gs, "ask", asking)
    monkeypatch.setattr(gs, "apply_doc", applying)
    group["rounds"](6)
    wanted = ["from-b", "late"] if saved == [200] else ["from-b"]        # refused: the user is told, nothing is half done
    assert saved == ([200] if when == "while the member is asked" else [409])
    assert same(group)["config"]["partners"] == wanted


@pytest.mark.parametrize("method,path", [("GET", "/api/config"), ("POST", "/api/config/validate"), ("POST", "/api/gateway-sync/fetch"),
                                         ("POST", "/auth/login")])
def test_reads_and_calls_of_members_are_not_held_up_by_an_adoption(monkeypatch, method, path):
    monkeypatch.setattr(gs, "_APPLYING", ["gw-b"])

    async def passed(_request):
        return SimpleNamespace(status_code=200)
    assert asyncio.run(gs.guard_writes(_request(method, path), passed)).status_code == 200


@pytest.mark.parametrize("path", ["/api/config", "/api/config/rendered", "/api/config/cut", "/api/release-rules", "/api/fleet/signers",
                                  "/api/fleet/intent", "/api/fleet/pending/x/approve", "/api/tak-servers/a", "/api/admin-users",
                                  "/api/gateway-sync/members"])
def test_every_route_that_writes_shared_settings_waits(monkeypatch, path):
    monkeypatch.setattr(gs, "_APPLYING", ["gw-b"])
    assert asyncio.run(gs.guard_writes(_request("PUT", path), None)).status_code == 409


def test_the_console_uses_the_guard():
    main = (Path(__file__).parents[1] / "compose/zenoh-admin/api/main.py").read_text(encoding="utf-8")
    assert 'app.middleware("http")(guard_writes)' in main
