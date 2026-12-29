"""Edge routers waiting for approval, and listed ones that went quiet.

A router whose certificate chains to the EFDI CA but that is not on the Router settings page's Edge routers list is refused the fleet intent and the
deploy credential. The refusal now also notes it here (name, address, when, through which call), and the Edge routers page offers it for approval:
one click adds `<root>` to Edge routers through the normal config apply (validation, strict mode, the -edge suffix rule, rollback), and Gateway
Sync carries the list to the other gateways. Reject hides it. Admission stays a person's decision on purpose: the Zenoh access list matches exact
certificate names, so admitting any valid certificate by itself would admit a stolen or wrongly issued one.

A router revoked in the register (Edge routers page) or cut (Router settings page) leaves the Edge routers list by the same config apply. A listed router not
heard for `stale_edge_days` (fleet_settings, default 14) is reported to the Dashboard and to ntfy (`fleet-alerts.json` beside the router config)
and offered for removal; it is never removed by itself, because an edge that is away (a field unit, a cut link) is not a dead one.

Reconcile: the same round reports records that do not match (revoked but still listed or still a NetBird peer, a `*-edge`
NetBird peer nobody listed, an expired CRL) in fleet-alerts.json `reconcile`, sent by ntfy. Report only.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionLocal, get_db
from .deps import require_role, write_audit
from .models import FleetPending, FleetRegistry, FleetReport, FleetSetting
from .router_access import T2_NAME, behind, identity

router = APIRouter(prefix="/api/fleet/pending", tags=["fleet-pending"])
MAX_WAITING = 200
STALE_DAYS = 14
ALERTS_PATH = Path(os.environ.get("EFDI_FLEET_ALERTS_PATH", "/zenoh-config/fleet-alerts.json"))
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")


async def note_waiting(db: AsyncSession, name: str, address: str, via: str) -> None:
    """Remember an unlisted router that asked for something (called on the refusal path). Bounded: past MAX_WAITING new names are not added.
    Best effort: it never turns the refusal into an error."""
    name = name.strip()
    if behind(name):      # a full root is a key: kept as written
        if len(name) > 200 or not all(_NAME.fullmatch(part.lower()) for part in name.split("/")):
            return
    else:
        name = name.lower()
        if not _NAME.fullmatch(name):
            return
    now = datetime.now(timezone.utc)
    try:
        row = await db.get(FleetPending, name)
        if row is None:
            # one share of the list per T2, and one for the routers that ask here themselves: no T2 can crowd out another
            t2 = behind(name)
            share = FleetPending.name.like(f"%/{t2}/%") if t2 else FleetPending.name.not_like("%/%")
            if (await db.scalar(select(func.count()).select_from(FleetPending).where(share, FleetPending.state == "waiting"))) >= MAX_WAITING:
                return
            db.add(FleetPending(name=name, state="waiting", address=address[:64], via=via[:24], first_seen=now, last_seen=now))
        else:
            row.last_seen, row.address, row.via = now, address[:64], via[:24]
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        print(f"fleet pending: could not note {name}: {type(exc).__name__}", flush=True)


async def stale_days(db: AsyncSession) -> int:
    stored = await db.get(FleetSetting, "stale_edge_days")
    try:
        return max(1, int(stored.value)) if stored else STALE_DAYS
    except ValueError:
        return STALE_DAYS


def find_stale(listed: list[str], heard: dict[str, float | None], registered: dict[str, float | None], days: int, now: float) -> list[str]:
    """Listed roots not heard for `days`: last report older than that, or never heard and in the register for longer than that. Pure."""
    limit = now - days * 86400
    out = []
    for root in listed:
        last = heard.get(root)
        if last is not None:
            if last < limit:
                out.append(root)
        else:
            since = registered.get(identity(root))
            if since is not None and since < limit:
                out.append(root)
    return out


async def stale_edges(db: AsyncSession) -> list[str]:
    from . import router_config
    try:
        listed = list(router_config.read_fields().edge_routers)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return []
    heard = {r.target: (r.reported_at.timestamp() if r.reported_at else None) for r in (await db.execute(select(FleetReport))).scalars()}
    registered = {r.name: r.state_at.timestamp() for r in (await db.execute(select(FleetRegistry))).scalars() if r.state_at and r.state != "revoked"}
    return find_stale(listed, heard, registered, await stale_days(db), time.time())


CRL_PATH = Path(os.environ.get("EFDI_CRL_PATH", "/zenoh-config/tls/crl.pem"))


def behind_roots(keys: list[str], prefix: str) -> list[str]:
    """The routers behind a T2 named by presence tokens `<prefix>/<name of the T2>/<name>-edge/_meta/alive/<service>`; anything else is ignored."""
    token = re.compile(re.escape(prefix.strip("/")) + rf"/{T2_NAME}/[A-Za-z0-9._-]+-edge(?=/_meta/alive/)")
    return sorted({found.group(0) for found in map(token.match, keys) if found})


def _alive(*keys_wanted: str) -> list[str]:
    """The presence tokens under these keys, as the gateway's own router knows them. A subscriber with history, not a query: a router on the
    way forwards a subscription as wide as this one, a query only when its rules hold all of it."""
    from .local_zenoh import open_local_session
    keys: list[str] = []
    with open_local_session() as session:
        for wanted in keys_wanted:
            session.liveliness().declare_subscriber(wanted, lambda sample: keys.append(str(sample.key_expr)), history=True)
        time.sleep(3)
    return keys


def _alive_behind(prefix: str) -> list[str]:
    return _alive(*(f"{prefix.strip('/')}/{t2}/$*-edge/_meta/alive/**" for t2 in ("inter$*", "$*-inter")))


async def note_behind(db: AsyncSession) -> None:
    """Offer every router behind a T2 that is heard but not listed. Its presence is all the gateway knows of it until a person approves it."""
    from . import router_config
    from .fleet_registry import is_revoked
    prefix = router_config.prefix().strip("/")
    listed = {identity(root) for root in router_config.read_fields().edge_routers}
    for root in behind_roots(await asyncio.to_thread(_alive_behind, prefix), prefix):
        if identity(root) not in listed and not await is_revoked(db, identity(root)):
            await note_waiting(db, root, "", "presence")


def _host(name: str) -> str:
    return name.strip().lower().split(".", 1)[0]


def reconcile(listed: list[str], revoked: set[str], waiting: set[str], netbird: list[str], crl_next_update: float | None, now: float) -> list[str]:
    """What the Edge routers list, the register, NetBird and the CRL disagree on, one plain sentence each. Pure; routers compare by
    identity(), NetBird peers by their first DNS label."""
    listed_names = {root.rsplit("/", 1)[-1].lower() for root in listed}
    peers = {_host(n) for n in netbird if n}
    out = []
    for name in sorted(revoked & {identity(root) for root in listed}):
        out.append("{} is revoked but still on the Edge routers list".format(name))
    for name in sorted(revoked & peers):
        out.append("{} is revoked but still a NetBird peer: delete it in the NetBird dashboard".format(name))
    for name in sorted(n for n in peers if n.endswith("-edge") and n not in listed_names | revoked | waiting):
        out.append("NetBird peer {} looks like an edge router but is not on the Edge routers list".format(name))
    if crl_next_update is not None and crl_next_update < now:
        out.append("the CRL this gateway checks is out of date since {} (efdi-crl-fetch)".format(
            datetime.fromtimestamp(crl_next_update, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")))
    return out


def _crl_next_update() -> float | None:
    try:
        from cryptography import x509
        crl = x509.load_pem_x509_crl(CRL_PATH.read_bytes())
    except (OSError, ValueError, ImportError):
        return None
    nxt = crl.next_update_utc
    return nxt.timestamp() if nxt else None


async def reconcile_now(db: AsyncSession) -> list[str]:
    from . import router_config
    from .topology import _netbird_names
    try:
        listed = list(router_config.read_fields().edge_routers)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        listed = []
    revoked = {r.name.lower() for r in (await db.execute(select(FleetRegistry))).scalars() if r.state == "revoked"}
    waiting = {r.name.lower() for r in (await db.execute(select(FleetPending))).scalars()}
    netbird = list((await asyncio.to_thread(_netbird_names)).values())
    return reconcile(listed, revoked, waiting, netbird, _crl_next_update(), time.time())


async def removals_that_failed() -> list[str]:
    from . import edge_removal
    suspects = edge_removal.suspects()
    if not suspects:
        return []
    heard = await asyncio.to_thread(_alive, *(f"{root}/_meta/alive/**" for root in suspects))
    return edge_removal.problems({key.split("/_meta/", 1)[0] for key in heard})


def console_problems() -> list[str]:
    """What stops working without anybody seeing it on a page they have open: a half-applied gateway sync, an edge router that git lets in and that is not listed."""
    from . import edges_from_git, gateway_sync
    out = edges_from_git.problems()
    state = gateway_sync.read_state()
    if state.get("failed"):
        out.append("This gateway could not take over all shared settings: {}".format("; ".join(map(str, state.get("errors") or []))[:150]))
    return out


async def refresh_alerts() -> None:
    """Called every inventory round: the stale list and the reconcile findings for the Dashboard and for ntfy_alerts.py (which reads the file
    on the host)."""
    async with SessionLocal() as db:
        stale = await stale_edges(db)
        days = await stale_days(db)
        try:
            mismatches = await reconcile_now(db) + await removals_that_failed()
        except Exception as exc:  # noqa: BLE001 - a broken comparison must not stop the stale report
            mismatches = []
            print("fleet reconcile failed: {}".format(type(exc).__name__), flush=True)
        try:
            await note_behind(db)
        except Exception as exc:  # noqa: BLE001 - no router or no config: the other reports still go out
            print("fleet presence behind a T2 unavailable: {}".format(type(exc).__name__), flush=True)
    try:
        ALERTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = ALERTS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"stale_edges": stale, "days": days, "reconcile": mismatches, "problems": console_problems(), "at": int(time.time())}), encoding="utf-8")
        os.chmod(tmp, 0o640)
        os.replace(tmp, ALERTS_PATH)
    except OSError:
        pass


async def unlist(db: AsyncSession, name: str, actor) -> bool:
    """Take a router off the Edge routers list through the normal config apply. True when it was listed. `name` is an identity(): a bare
    name never takes a router behind a T2."""
    from . import config, router_config
    wanted = identity(name)
    fields = router_config.read_fields()
    keep = [r for r in fields.edge_routers if identity(r) != wanted]
    if len(keep) == len(fields.edge_routers):
        return False
    await config.put_config(router_config.ConfigFields(**{**fields.model_dump(), "edge_routers": keep}), db=db, actor=actor)
    return True


class ApproveIn(BaseModel):
    root: str = Field(..., min_length=3, max_length=200)


class SettingsIn(BaseModel):
    stale_edge_days: int = Field(..., ge=1, le=365)


@router.get("")
async def listing(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    from . import router_config
    from .deploy_credentials import allowed_router_names
    listed = allowed_router_names()
    rows = (await db.execute(select(FleetPending).where(FleetPending.state == "waiting").order_by(FleetPending.first_seen))).scalars().all()
    try:
        listed |= {identity(root) for root in router_config.read_fields().edge_routers if behind(root)}
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    waiting = [{"name": r.name, "behind": behind(r.name) or None, "address": r.address, "via": r.via,
                "first_seen": r.first_seen.isoformat() if r.first_seen else None,
                "last_seen": r.last_seen.isoformat() if r.last_seen else None} for r in rows if identity(r.name) not in listed]
    return {"waiting": waiting, "stale": await stale_edges(db), "stale_edge_days": await stale_days(db), "prefix": router_config.prefix().strip("/")}


@router.post("/{name:path}/approve")
async def approve(name: str, body: ApproveIn, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    from . import config, router_config
    from .fleet_registry import is_revoked
    name = name.strip() if behind(name) else name.strip().lower()
    root = body.root.strip().strip("/")
    if (root != name) if behind(name) else (identity(root) != name):
        raise HTTPException(status_code=400, detail=f"behind a T2 the root is the router's name itself; else the root's last segment is its certificate name ({name})")
    if await is_revoked(db, identity(name)):
        raise HTTPException(status_code=409, detail="this router has been revoked; revoked is final")
    fields = router_config.read_fields()
    if any(identity(r) == identity(name) for r in fields.edge_routers):
        raise HTTPException(status_code=409, detail="already on the Edge routers list")
    try:
        wanted = router_config.ConfigFields(**{**fields.model_dump(), "edge_routers": list(fields.edge_routers) + [root]})
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc.errors()[0].get("msg", "invalid"))[:300]) from exc
    result = await config.put_config(wanted, db=db, actor=actor)
    row = await db.get(FleetPending, name)
    if row is not None:
        await db.delete(row)
    await write_audit(db, actor.id, "fleet_router_approved", f"{name} as {root}")
    return {"approved": name, "root": root, "apply": {k: result.get(k) for k in ("status", "warnings")}}


@router.post("/{name:path}/reject")
async def reject(name: str, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    row = await db.get(FleetPending, name.strip() if behind(name) else name.strip().lower())
    if row is None:
        raise HTTPException(status_code=404, detail="no such waiting router")
    row.state = "rejected"
    await write_audit(db, actor.id, "fleet_router_rejected", row.name)
    return {"rejected": row.name}


@router.put("/settings")
async def put_settings(body: SettingsIn, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    stored = await db.get(FleetSetting, "stale_edge_days")
    if stored is None:
        db.add(FleetSetting(key="stale_edge_days", value=str(body.stale_edge_days)))
    else:
        stored.value = str(body.stale_edge_days)
    await write_audit(db, actor.id, "fleet_stale_days_set", str(body.stale_edge_days))
    return {"stale_edge_days": body.stale_edge_days}
