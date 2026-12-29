"""Edge routers behind a T2 (`<prefix>/<name of the T2>/<name>-edge`): known by their full root everywhere, listed for data and commands without a
certificate subject of their own, offered for approval from their presence tokens, and outside the gateway's own mesh and release rollout."""

import asyncio
import os
import pathlib
import sys

import json5
import pytest
from fastapi import HTTPException

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import deploy_credentials, fleet_intent, fleet_mesh, fleet_pending as fp, fleet_registry as fr, router_access, router_config  # noqa: E402
from api.topology import answered_behind, pending_edges  # noqa: E402

ONE, TWO, DIRECT = "xx/org/inter1/r-edge", "xx/org/u1-inter/r-edge", "xx/sp/r-edge"
FIELDS = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi", partner_namespace="gateway1",
              inbound_namespace="in/org", namespace_prefix="xx/org", publish_prefix="xx/org", verify_name_on_connect=False, plugins_loading_enabled=False,
              trusted_peers=["swarm1"])


def fields(*routers, **change):
    return router_config.ConfigFields(**{**FIELDS, "edge_routers": list(routers), **change})


@pytest.mark.parametrize("name", ["u1-inter", "u3-north-1-inter", "inter9"])
def test_an_edge_behind_a_t2(name):
    """The names themselves are in test_edge_commands.py."""
    assert router_access.behind(f"xx/org/{name}/r-edge") == name and fp.behind_roots([f"xx/org/{name}/r-edge/_meta/alive/cot"], "xx/org") == [f"xx/org/{name}/r-edge"]


@pytest.mark.parametrize("name", ["inter0", "U1-inter", "u1-inter-edge", "u1-inter-router1", "inter1-router1", "gateway4", "a--b-inter"])
def test_no_other_name_puts_an_edge_behind_a_t2(name):
    assert router_access.behind(f"xx/org/{name}/r-edge") == "" and fp.behind_roots([f"xx/org/{name}/r-edge/_meta/alive/cot"], "xx/org") == []


def test_identity_is_the_full_root_behind_a_t2_and_the_certificate_name_otherwise():
    assert router_access.behind(ONE) == "inter1" and router_access.behind(DIRECT) == "" and router_access.behind("inter1/r-edge") == "" and router_access.behind(TWO) == "u1-inter"
    assert router_access.identity(ONE) == ONE and router_access.identity(DIRECT) == "r-edge" and router_access.identity("R-Edge") == "r-edge"


def test_two_t2s_and_a_direct_router_may_share_a_name_two_direct_ones_may_not():
    assert fields(ONE, TWO, DIRECT).edge_routers == [ONE, TWO, DIRECT]
    for routers in ((DIRECT, "xx/other/r-edge"), (ONE, ONE)):
        with pytest.raises(ValueError):
            fields(*routers)


@pytest.fixture
def template(monkeypatch):
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))


@pytest.mark.parametrize("routers", [(ONE,), (ONE, TWO), (ONE, DIRECT, "xx/sp/b-edge")])
def test_the_listed_routers_are_read_back_from_the_rendered_config(template, routers):
    text = router_config.render(fields(*routers))
    assert sorted(router_config.extract(text).edge_routers) == sorted(routers)
    access = json5.loads(text)["access_control"]
    assert all(p["subjects"] and p["rules"] for p in access["policies"])
    used = {r for p in access["policies"] for r in p["rules"]}
    assert {r["id"] for r in access["rules"]} == used
    direct = [r for r in routers if r != ONE and r != TWO]
    assert [s for s in access["subjects"] if s["id"].startswith("edge-")] == [s for s in access["subjects"] if s.get("cert_common_names") in [[r.rsplit("/", 1)[-1]] for r in direct]]
    for rule in access["rules"]:
        if rule["id"].startswith("edge-mesh"):
            assert not [k for k in rule["key_exprs"] if "inter1/" in k or "u1-inter/" in k], rule


def test_the_gateway_certificate_list_and_the_mesh_leave_t2_edges_out(monkeypatch):
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(ONE, "xx/sp/a-edge"))
    assert deploy_credentials.allowed_router_names() == {"a-edge"}
    mesh = fleet_mesh.build_mesh([ONE, "xx/sp/a-edge", "xx/sp/b-edge"], {}, "gateway1")
    assert [p["name"] for p in mesh["peers"]] == ["a-edge", "b-edge"] and mesh["keys"] == ["xx/sp/a-edge/**", "xx/sp/b-edge/**"]


def test_a_t2_edge_never_holds_up_or_takes_the_gateways_rollout():
    view = {"version": "v1", "state": "behind"}
    views = {DIRECT: {"version": "v2", "state": "ok"}, ONE: view}
    intent = {"release": "v2", "canaries": [], "wave_pct": 100, "min_confirm_pct": 50, "state": "open"}
    assert fleet_intent.evaluate(intent, views) == ("complete", "")
    assert fleet_intent.offered("r-edge", intent, {ONE: view}) == (None, False)


def _fake_fields(monkeypatch, *routers, revoked=False):
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(*routers))

    async def is_revoked(db, name):
        return revoked
    monkeypatch.setattr(fr, "is_revoked", is_revoked)


ACTOR = type("A", (), {"id": "u1"})()


@pytest.mark.parametrize("name,root,listed,code", [
    ("r-edge", ONE, (), 400),            # a direct row is not approved under a T2
    (ONE, TWO, (), 400),
    (ONE, ONE, (ONE,), 409),
])
def test_approval_takes_the_full_root(monkeypatch, name, root, listed, code):
    _fake_fields(monkeypatch, *listed)
    with pytest.raises(HTTPException) as err:
        asyncio.run(fp.approve(name, fp.ApproveIn(root=root), db=None, actor=ACTOR))
    assert err.value.status_code == code


def test_approving_one_t2_edge_is_not_blocked_by_its_namesake(monkeypatch):
    from api import config
    _fake_fields(monkeypatch, TWO, DIRECT)
    applied = []

    async def put_config(wanted, db, actor):
        applied.append(wanted.edge_routers)
        return {"status": "applied"}

    async def audit(*args):
        pass

    class Db:
        async def get(self, model, key):
            return None
    monkeypatch.setattr(config, "put_config", put_config)
    monkeypatch.setattr(fp, "write_audit", audit)
    asyncio.run(fp.approve(ONE, fp.ApproveIn(root=ONE), db=Db(), actor=ACTOR))
    assert applied == [[TWO, DIRECT, ONE]]


@pytest.mark.parametrize("gone,left", [(ONE, [TWO, DIRECT]), ("r-edge", [ONE, TWO])])
def test_unlisting_takes_exactly_that_router(monkeypatch, gone, left):
    from api import config
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(ONE, TWO, DIRECT))
    applied = []

    async def put_config(wanted, db, actor):
        applied.append(wanted.edge_routers)
    monkeypatch.setattr(config, "put_config", put_config)
    assert asyncio.run(fp.unlist(None, gone, ACTOR))
    assert applied == [left]


def test_cut_takes_exactly_that_router_and_its_register_entry(monkeypatch):
    from api import access_tools, config
    asked, applied = [], []
    monkeypatch.setattr(access_tools, "_live_fields", lambda: fields(ONE, TWO, DIRECT))

    async def put_config(wanted, db, actor):
        applied.append(wanted.edge_routers)
        return {}

    async def audit(*args):
        pass

    class Db:
        async def get(self, model, key):
            asked.append(key)

        def add(self, row):
            pass
    monkeypatch.setattr(config, "put_config", put_config)
    monkeypatch.setattr(access_tools, "write_audit", audit)
    for name in (ONE, "r-edge"):
        asyncio.run(access_tools.cut(access_tools.CutBody(kind="edge", name=name, reason="lost it", confirm=f"CUT {name}"), db=Db(), actor=ACTOR))
    assert applied == [[TWO, DIRECT], [ONE, TWO]] and asked == [ONE, "r-edge"]


def test_stale_reconcile_and_map_cards_judge_each_root_by_itself():
    day = 86400
    assert fp.find_stale([ONE, TWO], {}, {ONE: 0.0}, 14, 100 * day) == [ONE]
    assert fp.reconcile([ONE, TWO], {ONE}, set(), [], None, 0) == [f"{ONE} is revoked but still on the Edge routers list"]
    assert fp.reconcile([ONE], {"r-edge"}, set(), [], None, 0) == []
    cards = pending_edges([ONE, TWO], [{"name": ONE, "state": "revoked", "note": ""}], set(), set())
    assert [c["namespace"] for c in cards] == [TWO]
    assert [c["namespace"] for c in pending_edges([ONE, TWO], [], {ONE}, set())] == [TWO]


def test_an_edge_that_answered_through_its_t2_stays_on_the_map():
    """It has no link of its own to this gateway: after its first answer its card was gone, although the gateway commands it."""
    def view(health="ok", coverage="observed"):
        return {"health": health, "coverage": coverage, "age_s": 7}
    views = {ONE: view(), TWO: view("unknown", "stale"), DIRECT: view()}
    cards = {c["namespace"]: c for c in answered_behind([ONE, TWO, DIRECT], views, set())}
    assert set(cards) == {ONE, TWO}                                       # a direct one is on the map through its own link
    assert (cards[ONE]["online"], cards[ONE]["healthy"], cards[ONE]["last_seen_seconds"], cards[ONE]["layer"]) == (True, True, 7, "edge")
    assert cards[ONE]["behind"] == ONE.rsplit("/", 2)[1] and "pending" not in cards[ONE]
    assert (cards[TWO]["online"], cards[TWO]["healthy"]) == (False, False)
    assert answered_behind([ONE], {ONE: view(coverage="never")}, set()) == []      # never answered: its pending card is there
    assert answered_behind([ONE], views, {ONE}) == [] and answered_behind([], views, set()) == []


def test_the_register_takes_a_full_root_and_first_contact_finds_it(monkeypatch):
    added, asked = [], []

    class Db:
        async def get(self, model, key):
            asked.append(key)

        def add(self, row):
            added.append(row.name)

        async def commit(self):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

    async def audit(*args):
        pass
    monkeypatch.setattr(fr, "write_audit", audit)
    asyncio.run(fr.add(fr.NewRouters(names=[ONE, "a-edge"]), actor=ACTOR, db=Db()))
    assert added == [ONE, "a-edge"]
    for bad in ("xx/sp/a-edge", "xx/org/inter1/../a-edge"):
        with pytest.raises(HTTPException):
            asyncio.run(fr.add(fr.NewRouters(names=[bad]), actor=ACTOR, db=Db()))
    asked.clear()
    monkeypatch.setattr(fr, "SessionLocal", Db)
    asyncio.run(fr.mark_enrolled([ONE, "xx/sp/a-edge"]))
    assert asked == [ONE, "a-edge"]


def test_a_route_name_may_hold_the_slashes_of_a_root():
    paths = {r.path for r in fp.router.routes} | {r.path for r in fr.router.routes}
    for path in ("/api/fleet/pending/{name:path}/approve", "/api/fleet/pending/{name:path}/reject", "/api/fleet/registry/{name:path}"):
        assert path in paths


# --- the pending list, fed by presence tokens --------------------------------------------------------------------------------------------

def test_only_a_well_formed_t2_edge_token_is_a_root():
    keys = [f"{ONE}/_meta/alive/cot", f"{ONE}/_meta/alive/presence", f"{TWO}/_meta/alive/x", "xx/org/inter1/x/_meta/alive/y",
            "xx/org/gateway2/a-edge/_meta/alive/y", "xx/org/inter1/a-edge/ctl/status", "zz/org/inter1/a-edge/_meta/alive/y"]
    assert fp.behind_roots(keys, "xx/org") == [ONE, TWO]


def test_the_gateway_asks_for_both_kinds_of_names(monkeypatch):
    monkeypatch.setattr(fp, "_alive", lambda *wanted: list(wanted))
    assert fp._alive_behind("/xx/org/") == ["xx/org/inter$*/$*-edge/_meta/alive/**", "xx/org/$*-inter/$*-edge/_meta/alive/**"]


def test_a_new_one_waits_with_the_t2_it_is_behind(monkeypatch):
    _fake_fields(monkeypatch, TWO)
    monkeypatch.setattr(router_config, "prefix", lambda: "xx/org")
    monkeypatch.setattr(fp, "_alive_behind", lambda prefix: [f"{ONE}/_meta/alive/cot", f"{TWO}/_meta/alive/cot"])
    noted = []

    async def note(db, name, address, via):
        noted.append((name, via))
    monkeypatch.setattr(fp, "note_waiting", note)
    asyncio.run(fp.note_behind(None))
    assert noted == [(ONE, "presence")]


def test_the_list_says_which_t2(monkeypatch):
    from datetime import datetime, timezone
    from api.models import FleetPending
    now = datetime.now(timezone.utc)
    rows = [FleetPending(name=n, state="waiting", address="", via="presence", first_seen=now, last_seen=now) for n in (ONE, TWO, "a-edge")]

    class Result:
        def __init__(self, items):
            self.items = items

        def scalars(self):
            return self

        def all(self):
            return self.items

        def __iter__(self):
            return iter(self.items)

    class Db:
        answers = [rows]

        async def execute(self, query):
            return Result(self.answers.pop(0) if self.answers else [])

        async def get(self, model, key):
            return None
    _fake_fields(monkeypatch, TWO)
    monkeypatch.setattr(router_config, "prefix", lambda: "xx/org")
    out = asyncio.run(fp.listing(db=Db()))
    assert [(w["name"], w["behind"]) for w in out["waiting"]] == [(ONE, "inter1"), ("a-edge", None)]


def test_a_full_root_is_noted_as_it_is_written():
    seen = []

    class Db:
        async def get(self, model, key):
            return None

        async def scalar(self, query):
            return 0

        def add(self, row):
            seen.append(row.name)

        async def commit(self):
            pass
    for name in ("xx/ORG/inter1/r-edge", "A-Edge", "xx/sp/a-edge", "../a-edge"):
        asyncio.run(fp.note_waiting(Db(), name, "", "presence"))
    assert seen == ["xx/ORG/inter1/r-edge", "a-edge"]


# --- the waiting list is shared out by T2 ------------------------------------------------------------------------------------------------

def test_one_t2_fills_its_own_share_of_the_waiting_list_and_nothing_else():
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session

    from api.models import FleetPending
    engine = create_engine("sqlite://")
    event.listen(engine, "connect", lambda conn, _: conn.create_collation("C", lambda a, b: (a > b) - (a < b)))     # Postgres' name column
    FleetPending.__table__.create(engine)

    class Db:
        def __init__(self, session):
            self.s = session

        async def get(self, model, key):
            return self.s.get(model, key)

        async def scalar(self, query):
            return self.s.scalar(query)

        def add(self, row):
            self.s.add(row)

        async def commit(self):
            self.s.commit()
    with Session(engine) as session:
        db = Db(session)

        def note(name):
            asyncio.run(fp.note_waiting(db, name, "", "presence"))
            return session.get(FleetPending, name) is not None
        assert all(note(f"xx/org/inter1/n{i}-edge") for i in range(fp.MAX_WAITING))
        assert not note("xx/org/inter1/more-edge")
        assert note(TWO) and note("a-edge")
        session.get(FleetPending, "xx/org/inter1/n0-edge").state = "rejected"      # a person's answer frees the place
        session.commit()
        assert note("xx/org/inter1/more-edge")


# --- cut is final, also for a router the register never knew ------------------------------------------------------------------------------

@pytest.mark.parametrize("name,key", [(ONE, ONE), ("r-edge", "r-edge")])
def test_a_cut_router_stays_revoked_in_the_register(monkeypatch, name, key):
    from api import access_tools, config
    rows = {}
    monkeypatch.setattr(access_tools, "_live_fields", lambda: fields(ONE, DIRECT))

    async def put_config(wanted, db, actor):
        return {}

    async def audit(*args):
        pass

    class Db:
        async def get(self, model, key):
            return rows.get(key)

        def add(self, row):
            rows[row.name] = row
    monkeypatch.setattr(config, "put_config", put_config)
    monkeypatch.setattr(access_tools, "write_audit", audit)
    out = asyncio.run(access_tools.cut(access_tools.CutBody(kind="edge", name=name, reason="lost it", confirm=f"CUT {name}"), db=Db(), actor=ACTOR))
    assert out["register_revoked"] and rows[key].state == "revoked"
    assert asyncio.run(fr.is_revoked(Db(), key))


# --- video of an unapproved router behind a T2 stays off the wall ------------------------------------------------------------------------

def test_video_from_behind_a_t2_needs_an_approved_router(monkeypatch):
    sys.path.insert(0, str(ROOT / "compose"))
    sys.path.insert(0, str(ROOT / "compose" / "control"))
    sys.path.insert(0, str(ROOT / "compose" / "bridges" / "vendors" / "random"))
    import video_autodetect_bridge as video

    from protocols.vendors.random import edge_roots
    monkeypatch.setattr(edge_roots, "latest", lambda: {ONE, "xx/sp/a-edge"})
    assert not video.skipped(f"{ONE}/air/x/video")
    assert not video.skipped("xx/sp/a-edge/air/x/video") and not video.skipped("xx/org/gateway1/air/cam/video")
    for key in (f"{TWO}/air/x/video", f"{TWO}/raw/udp/ingress", "xx/org/inter1/other-edge/cam"):
        assert video.skipped(key), key


# --- a member gateway on older code -------------------------------------------------------------------------------------------------------

def test_a_t2_edge_is_not_listed_while_a_member_does_not_know_them(monkeypatch):
    from api import config, gateway_sync
    members = [{"name": "gateway1", "url": "https://a"}, {"name": "gateway2", "url": "https://b"}]
    state = {"members": members, "last": {"gateway2": {"ok": True}}}
    monkeypatch.setattr(gateway_sync, "read_state", lambda: state)
    monkeypatch.setattr(gateway_sync, "my_name", lambda: "gateway1")
    monkeypatch.setattr(router_config, "read_fields", lambda: fields(TWO))

    class Reached(Exception):
        pass

    def reached(*args, **kwargs):
        raise Reached()
    monkeypatch.setattr(config, "refuse_if_required", lambda wanted: None)
    monkeypatch.setattr(router_config, "render", reached)        # the step after every check

    def put(*routers):
        asyncio.run(config.put_config(fields(*routers), db=None, actor=ACTOR))
    with pytest.raises(HTTPException) as err:
        put(TWO, ONE)
    assert err.value.status_code == 409 and "gateway2" in err.value.detail
    with pytest.raises(Reached):
        put(TWO, DIRECT)                                         # nothing new behind a T2
    state["knows_behind"] = {"gateway2": True}                   # what v0.2.0 left here: it knows inter<N> only
    with pytest.raises(HTTPException):
        put(TWO, ONE)
    state["knows_t2_names"] = {"gateway2": True}
    with pytest.raises(Reached):
        put(TWO, ONE)


def test_a_member_says_that_it_knows_them_and_it_is_kept(monkeypatch):
    from api import gateway_sync
    monkeypatch.setattr(gateway_sync, "note_local_change", lambda *a: False)
    assert gateway_sync.sync_answer({"version": 1, "origin": "gateway1"}, {}, "gateway1")[0]["t2_names"] is True
    state = {}
    gateway_sync.note_member(state, "gateway2", {"behind_t2": True, "t2_names": True})
    assert state["knows_t2_names"] == {"gateway2": True}
    gateway_sync.note_member(state, "gateway2", {"behind_t2": True})              # gone back to older code
    assert state["knows_t2_names"] == {"gateway2": False}
