"""Router register: a lifecycle where revoked is final, no-shows are found, and a revoked router is refused by name."""

import asyncio
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import fleet_registry as reg  # noqa: E402


def test_revoked_is_final_and_enrolled_does_not_go_back_to_a_hand_over():
    for new in reg.STATES:
        assert not reg.can_move("revoked", new)                    # absorbing: nothing brings it back
    assert reg.can_move("issued", "in_transit") and reg.can_move("delivered", "enrolled") and reg.can_move("enrolled", "suspected_lost")
    assert reg.can_move("enrolled", "revoked") and reg.can_move("suspected_lost", "revoked")
    assert not reg.can_move("enrolled", "issued") and not reg.can_move("enrolled", "delivered")
    assert not reg.can_move("issued", "bogus")


def test_only_routers_still_waiting_past_their_deadline_are_no_shows():
    rows = [{"name": "a-edge", "state": "issued", "deadline": 100.0}, {"name": "b-edge", "state": "delivered", "deadline": 100.0},
            {"name": "c-edge", "state": "enrolled", "deadline": 100.0}, {"name": "d-edge", "state": "issued", "deadline": 900.0},
            {"name": "e-edge", "state": "revoked", "deadline": 100.0}, {"name": "f-edge", "state": "issued", "deadline": None}]
    assert reg.overdue(rows, 500.0) == ["a-edge", "b-edge"]


def test_a_revoked_router_is_refused_by_name(monkeypatch):
    class Row:
        def __init__(self, state): self.state = state

    class Db:
        async def get(self, model, key): return {"gone-edge": Row("revoked"), "ok-edge": Row("enrolled")}.get(key)
    assert asyncio.run(reg.is_revoked(Db(), "Gone-EDGE")) and not asyncio.run(reg.is_revoked(Db(), "ok-edge")) and not asyncio.run(reg.is_revoked(Db(), "new-edge"))


def test_a_revoked_router_also_leaves_the_edge_routers_list(monkeypatch):
    import asyncio
    from datetime import datetime, timezone
    from api import fleet_pending, fleet_registry as fr
    from api.models import FleetRegistry
    row = FleetRegistry(name="a-edge", state="enrolled", note="", deadline=None, state_at=datetime.now(timezone.utc))
    unlisted = []

    class Db:
        commits = 0

        async def get(self, model, key):
            return row

        async def commit(self):
            Db.commits += 1

        async def rollback(self):
            pass

    async def audit(*a, **k):
        pass

    async def unlist(db, name, actor):
        unlisted.append(name)
        assert Db.commits == 1                     # the revoke is saved before the apply runs
        return True
    monkeypatch.setattr(fr, "write_audit", audit)
    monkeypatch.setattr(fleet_pending, "unlist", unlist)
    asyncio.run(fr.move("a-edge", fr.Move(state="revoked", note="lost"), actor=type("A", (), {"id": "u"})(), db=Db()))
    assert row.state == "revoked" and unlisted == ["a-edge"]

    async def failing(db, name, actor):
        raise RuntimeError("router apply failed")
    monkeypatch.setattr(fleet_pending, "unlist", failing)
    row.state = "enrolled"
    answer = asyncio.run(fr.move("a-edge", fr.Move(state="revoked", note="lost"), actor=type("A", (), {"id": "u"})(), db=Db()))
    assert row.state == "revoked" and "router apply failed" in answer["unlist_error"]      # a failed apply never undoes the revoke
