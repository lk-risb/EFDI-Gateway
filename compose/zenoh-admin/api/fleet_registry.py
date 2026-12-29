"""The register of routers the fleet expects, with a lifecycle, and revocation that cannot be undone.

A router is entered when its certificate is issued (state `issued`) with an activation deadline. It moves on as people hand it over (`in_transit`, `delivered`)
and becomes `enrolled` by itself the first time the gateway hears its status. One that is lost goes to `suspected_lost`; one that is thrown out, or never
turned up before its deadline (checked every inventory round), goes to `revoked`. Revocation is absorbing: nothing leaves it, so a late-arriving or replayed
message cannot bring a revoked router back. The gateway is where revocation bites: a revoked router is refused the deploy
credential and fleet intent even if it is still on the Config list. Removing it from that list (the Zenoh ACL) and its certificate stays a separate, explicit step.
If reinstatement is ever added it must not be ordered by clocks (two gateways, or a revoke and a reinstate made while cut off, would race): a reinstate is an
append-only row that names the revoke events it cancels, and a router is revoked while any revoke is not named by one (set membership, no time).
The routers do not check each other, so there is no list for them to poll; the gateway answers for them.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionLocal, get_db
from .deps import require_role, write_audit
from .models import FleetRegistry
from .router_access import behind, identity

router = APIRouter(prefix="/api/fleet/registry", tags=["fleet-registry"])

STATES = ("issued", "in_transit", "delivered", "enrolled", "suspected_lost", "revoked")
PENDING = ("issued", "in_transit", "delivered")           # not yet seen on the network
_SUFFIXES = ("-edge", "-inter")


def can_move(old: str, new: str) -> bool:
    """Revoked is absorbing; an enrolled router does not go back to a hand-over state; everything else may move."""
    if new not in STATES or old == "revoked":
        return False
    if old == "enrolled" and new in PENDING:
        return False
    return True


def overdue(rows: list[dict], now: float) -> list[str]:
    """Names still waiting to be seen whose activation deadline has passed."""
    return [r["name"] for r in rows if r["state"] in PENDING and r["deadline"] is not None and r["deadline"] < now]


def _out(row: FleetRegistry) -> dict:
    return {"name": row.name, "state": row.state, "note": row.note, "deadline": row.deadline.isoformat() if row.deadline else None,
            "state_at": row.state_at.isoformat() if row.state_at else None}


async def revoked_names() -> set[str]:
    async with SessionLocal() as db:
        return {name.lower() for name in (await db.execute(select(FleetRegistry.name).where(FleetRegistry.state == "revoked"))).scalars()}


async def is_revoked(db: AsyncSession, name: str) -> bool:
    row = await db.get(FleetRegistry, name.lower())
    return row is not None and row.state == "revoked"


async def mark_enrolled(names: list[str]) -> None:
    """Called from the inventory round for every router that just answered: the first answer is the enrolment."""
    async with SessionLocal() as db:
        for name in names:
            row = await db.get(FleetRegistry, identity(name))
            if row is not None and row.state in PENDING:
                row.state, row.state_at, row.note = "enrolled", datetime.now(timezone.utc), "first status received"
                await write_audit(db, None, "fleet_router_enrolled", row.name)
        await db.commit()


async def revoke_no_shows() -> None:
    async with SessionLocal() as db:
        rows = (await db.execute(select(FleetRegistry))).scalars().all()
        late = set(overdue([{"name": r.name, "state": r.state, "deadline": r.deadline.timestamp() if r.deadline else None} for r in rows], time.time()))
        for row in rows:
            if row.name in late:
                row.state, row.state_at, row.note = "revoked", datetime.now(timezone.utc), "never enrolled before its activation deadline"
                await write_audit(db, None, "fleet_router_revoked", f"{row.name} no-show")
        await db.commit()


class NewRouters(BaseModel):
    names: list[str] = Field(..., min_length=1, max_length=200)
    activation_days: int = Field(14, ge=1, le=365)


class Move(BaseModel):
    state: str
    note: str = Field("", max_length=200)


@router.get("")
async def listing(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    rows = (await db.execute(select(FleetRegistry).order_by(FleetRegistry.name))).scalars().all()
    return {"routers": [_out(r) for r in rows], "states": STATES}


@router.post("")
async def add(body: NewRouters, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    names = list(dict.fromkeys(n.strip().lower() for n in body.names if n.strip()))
    for name in names:
        parts = name.split("/") if behind(name) else [name]      # behind a T2 the register holds the full root
        if not name.endswith(_SUFFIXES) or len(name) > 200 or not all(p not in ("", ".", "..") and all(c.isalnum() or c in "._-" for c in p) for p in parts):
            raise HTTPException(status_code=400, detail=f"{name!r}: a router's certificate name ends in -edge or -inter (letters, digits . _ - only)")
    deadline = datetime.now(timezone.utc) + timedelta(days=body.activation_days)
    added = []
    for name in names:
        if await db.get(FleetRegistry, name) is None:
            db.add(FleetRegistry(name=name, state="issued", note="", deadline=deadline, state_at=datetime.now(timezone.utc)))
            added.append(name)
    await write_audit(db, actor.id, "fleet_registry_added", f"{len(added)} routers, deadline {body.activation_days} days: {', '.join(added)[:200]}")
    return {"added": added}


@router.put("/{name:path}")
async def move(name: str, body: Move, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    row = await db.get(FleetRegistry, name.lower())
    if row is None:
        raise HTTPException(status_code=404, detail="no such router in the register")
    if not can_move(row.state, body.state):
        raise HTTPException(status_code=409, detail=f"{row.state} -> {body.state} is not allowed" + (" (revoked is final)" if row.state == "revoked" else ""))
    row.state, row.note, row.state_at = body.state, body.note, datetime.now(timezone.utc)
    await write_audit(db, actor.id, "fleet_router_" + body.state, f"{row.name} {body.note}"[:300])
    if body.state == "revoked":
        from .fleet_pending import unlist
        await db.commit()                      # the revoke stands even when the apply below fails: it is what refuses the router everywhere else
        try:
            await unlist(db, row.name, actor)  # a revoked router also leaves the Edge routers list (the access list), through the normal apply
        except Exception as exc:  # noqa: BLE001 - reported to the operator, the revoke is already saved
            await db.rollback()
            reason = getattr(exc, "detail", None) or str(exc)
            await write_audit(db, actor.id, "fleet_router_unlist_failed", f"{row.name}: {reason}"[:300])
            await db.commit()
            return {**_out(row), "unlist_error": str(reason)[:300]}
    return _out(row)
