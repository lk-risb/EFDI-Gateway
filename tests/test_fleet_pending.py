"""Edge routers waiting for approval and listed routers gone quiet (api/fleet_pending.py)."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")

from fastapi import HTTPException  # noqa: E402

from api import fleet_pending as fp  # noqa: E402

DAY = 86400


def test_a_listed_router_is_stale_only_after_the_set_days_of_silence():
    now = 100 * DAY
    listed = ["xx/sp/a-edge", "xx/sp/b-edge", "xx/sp/c-edge", "xx/sp/d-edge"]
    heard = {"xx/sp/a-edge": now - 2 * DAY, "xx/sp/b-edge": now - 20 * DAY}
    registered = {"c-edge": now - 30 * DAY, "d-edge": now - 1 * DAY}      # c never heard for 30 days; d listed yesterday
    assert fp.find_stale(listed, heard, registered, 14, now) == ["xx/sp/b-edge", "xx/sp/c-edge"]
    assert fp.find_stale(listed, heard, registered, 60, now) == []
    assert fp.find_stale(["xx/sp/e-edge"], {}, {}, 14, now) == []          # never heard, not in the register: no date to judge, no alert


class Fields:
    def __init__(self, routers):
        self.edge_routers = routers

    def model_dump(self):
        return {"edge_routers": self.edge_routers}


def _patch(monkeypatch, routers, revoked=False):
    from api import fleet_registry, router_config
    monkeypatch.setattr(router_config, "read_fields", lambda: Fields(routers))

    async def is_revoked(db, name):
        return revoked
    monkeypatch.setattr(fleet_registry, "is_revoked", is_revoked)


def test_approval_needs_the_routers_own_name_and_never_a_revoked_or_listed_one(monkeypatch):
    actor = type("A", (), {"id": "u1"})()
    _patch(monkeypatch, ["xx/sp/a-edge"])
    for name, root, code in (("b-edge", "xx/sp/other-edge", 400),          # the root must end in the certificate name
                             ("a-edge", "xx/sp/a-edge", 409)):              # already listed
        with pytest.raises(HTTPException) as err:
            asyncio.run(fp.approve(name, fp.ApproveIn(root=root), db=None, actor=actor))
        assert err.value.status_code == code
    _patch(monkeypatch, [], revoked=True)
    with pytest.raises(HTTPException) as err:
        asyncio.run(fp.approve("b-edge", fp.ApproveIn(root="xx/sp/b-edge"), db=None, actor=actor))
    assert err.value.status_code == 409 and "revoked" in err.value.detail


def test_approval_goes_through_the_normal_config_apply(monkeypatch):
    from api import config, router_config
    actor = type("A", (), {"id": "u1"})()
    _patch(monkeypatch, [])
    seen = {}

    class Wanted:
        def __init__(self, **kw):
            seen["fields"] = kw

    async def put_config(fields, db, actor):
        seen["applied"] = True
        return {"status": "applied"}

    class Db:
        async def get(self, model, key):
            return None

    async def audit(db, user, action, detail=None):
        seen["audit"] = (action, detail)
    monkeypatch.setattr(router_config, "ConfigFields", Wanted)
    monkeypatch.setattr(config, "put_config", put_config)
    monkeypatch.setattr(fp, "write_audit", audit)
    out = asyncio.run(fp.approve("B-EDGE", fp.ApproveIn(root="xx/sp/b-edge"), db=Db(), actor=actor))
    assert seen["fields"]["edge_routers"] == ["xx/sp/b-edge"] and seen["applied"] and out["apply"]["status"] == "applied"
    assert seen["audit"] == ("fleet_router_approved", "b-edge as xx/sp/b-edge")


def test_noting_a_waiting_router_never_breaks_the_refusal():
    class Broken:
        async def get(self, *a):
            raise RuntimeError("db down")
    asyncio.run(fp.note_waiting(Broken(), "a-edge", "10.0.0.9", "intent"))       # no exception
    asyncio.run(fp.note_waiting(Broken(), "../etc", "x", "intent"))              # a bad name is ignored before the database


def test_reconcile_names_every_record_that_does_not_match_and_nothing_else():
    now = 1_800_000_000.0
    out = fp.reconcile(listed=["xx/sp/a-edge", "xx/sp/gone-edge"], revoked={"gone-edge", "cut-edge"}, waiting={"new-edge"},
                       netbird=["a-edge.example.org", "cut-edge.example.org", "new-edge.example.org", "stray-edge.example.org", "gateway4.example.org"],
                       crl_next_update=now - 3600, now=now)
    assert out == ["gone-edge is revoked but still on the Edge routers list",
                   "cut-edge is revoked but still a NetBird peer: delete it in the NetBird dashboard",
                   "NetBird peer stray-edge looks like an edge router but is not on the Edge routers list",
                   "the CRL this gateway checks is out of date since 2027-01-15 07:00 UTC (efdi-crl-fetch)"]
    assert fp.reconcile(["xx/sp/a-edge"], set(), set(), ["a-edge.example.org"], now + 60, now) == []      # all in step: silent
    assert fp.reconcile([], set(), set(), [], None, now) == []                                              # no CRL file: nothing to say


def test_a_half_applied_sync_is_reported(monkeypatch):
    from api import gateway_sync
    monkeypatch.setattr(gateway_sync, "read_state", lambda path=None: {})
    assert fp.console_problems() == []
    monkeypatch.setattr(gateway_sync, "read_state", lambda path=None: {"failed": {"version": 5}, "errors": ["config: rolled_back"]})
    assert "config: rolled_back" in fp.console_problems()[0]
