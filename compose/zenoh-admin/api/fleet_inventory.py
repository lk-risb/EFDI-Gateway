"""What each edge router reports, next to what it is meant to be: the declared-versus-reported view of the fleet.

The gateway asks every edge router on its list (the Router settings page's Edge routers) for its `status` every few minutes, at a jittered time so the whole fleet is
never asked at once, and keeps the last good answer. The operator declares one release tag (WebUI, Edge routers page); a router whose reported version differs is
`behind`. This is the "report is the acknowledgement" half of the fleet: a router that stops reporting becomes `silent`, one whose last update failed is
`update-failed`. Pure functions judge a report (`router_view`); the poll loop gets its `send` and `store` from outside so it is tested with fakes.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionLocal, get_db
from .deps import require_role, write_audit
from .edge_control import _TAG_RE, send_signed
from .models import FleetReport, FleetSetting

router = APIRouter(prefix="/api/fleet", tags=["fleet"])

POLL_EVERY_S = 300
SILENT_AFTER_S = 3 * POLL_EVERY_S + 60
_REFRESH = asyncio.Event()


def next_delay(base: float = POLL_EVERY_S, rng=random.random) -> float:
    """Base interval, plus or minus 20 %, so routers are not all asked together."""
    return base * (0.8 + 0.4 * rng())


CLOCK_SKEW_LIMIT_S = 120      # signed commands are refused at 300 s; warn well before


def router_view(target: str, report: dict | None, reported_at: float | None, declared: str | None, now: float) -> dict:
    """One row of the fleet table: what the router said, what was declared, and a verdict."""
    report = report or {}
    last = report.get("last_update") or {}
    age = None if reported_at is None else int(now - reported_at)
    if reported_at is None:
        state, why = "no-report", "never answered a status"
    elif age > SILENT_AFTER_S:
        state, why = "silent", f"no status for {age // 60} min"
    elif report.get("now") is not None and abs(report["now"] - reported_at) > CLOCK_SKEW_LIMIT_S:
        state, why = "clock-skew", f"its clock is {int(report['now'] - reported_at)} s off (signed commands are refused beyond 300 s)"
    elif (report.get("clock") or {}).get("ok") is False:
        state, why = "clock-behind", "its clock is behind the last time it remembered ({} s): a cold boot without a clock; certificates and signed commands fail until it is set".format(
            (report.get("clock") or {}).get("behind_s"))
    elif last.get("state") == "done" and last.get("rc") not in (0, None):
        state, why = "update-failed", f"last update to {last.get('to')} exited with {last.get('rc')}"
    elif last.get("state") == "running":
        state, why = "updating", f"update to {last.get('to')} is running"
    elif declared and report.get("version") != declared:
        state, why = "behind", f"on {report.get('version')}, declared {declared}"
    else:
        state, why = "ok", ""
    # Three separate answers on the one row: is anything watching (coverage), does it run what was declared (sync), does it work (health).
    # `state` stays the single verdict the table sorts and counts by; a router nobody hears from has sync and health "unknown", never "ok".
    coverage = "never" if state == "no-report" else "stale" if state == "silent" else "observed"
    sync = ("unknown" if coverage != "observed" else "failed" if state == "update-failed" else "updating" if state == "updating"
            else "behind" if declared and report.get("version") != declared else "in-sync")
    health = "unknown" if coverage != "observed" else state if state in ("clock-skew", "clock-behind") else "ok"
    return {"target": target, "state": state, "coverage": coverage, "sync": sync, "health": health, "why": why, "version": report.get("version"), "declared": declared, "age_s": age, "uptime_s": report.get("uptime_s"),
            "pod_uptime_s": report.get("pod_uptime_s"), "cert_not_after": report.get("cert_not_after"), "disk_free_mb": report.get("disk_free_mb"),
            "services": len(report.get("running") or []), "last_update": last or None, "deploy_history": report.get("deploy_history") or [], "intent_version": (report.get("intent") or {}).get("version"),
            "intent_at": (report.get("intent") or {}).get("at"),
            "traffic": report.get("traffic") if isinstance(report.get("traffic"), dict) else {},
            "intent_error": (report.get("intent") or {}).get("error")}


Send = Callable[[str, str, dict], Awaitable[dict | None]]
Store = Callable[[str, dict | None, float], Awaitable[None]]


async def poll_once(targets: list[str], send: Send, store: Store, clock: Callable[[], float] = time.time, concurrency: int = 5) -> None:
    """Ask every target for its status (a few at a time); keep each good answer, note each attempt."""
    gate = asyncio.Semaphore(concurrency)

    async def one(target: str) -> None:
        async with gate:
            try:
                answer = await send(target, "status", {})
            except Exception:  # noqa: BLE001 - one router must not stop the round
                answer = None
            await store(target, answer if answer and answer.get("ok") else None, clock())

    await asyncio.gather(*(one(t) for t in targets))


def edge_targets() -> list[str]:
    """Namespaces of the edge routers the gateway lists (read live from the router config); none if it cannot be read."""
    from . import fleet_mock, router_config
    if fleet_mock.enabled():
        return fleet_mock.names()
    try:
        return list(router_config.read_fields().edge_routers)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return []


def ask_targets(revoked: set[str]) -> list[str]:
    """A revoked router is not asked, also while it is still listed: every command of a gateway lets an edge send (edge_removal.py)."""
    from .router_access import identity
    return [target for target in edge_targets() if identity(target) not in revoked]


def ask_now() -> None:
    _REFRESH.set()


def wait_after_round() -> float:
    from . import edge_removal
    return 20 if edge_removal.ask_again_soon() else next_delay(POLL_EVERY_S)


async def _store(target: str, report: dict | None, at: float) -> None:
    async with SessionLocal() as db:
        row = await db.get(FleetReport, target)
        when = datetime.fromtimestamp(at, timezone.utc)
        if row is None:
            row = FleetReport(target=target)
            db.add(row)
        row.tried_at = when
        if report is not None:
            row.report, row.reported_at = json.dumps(report), when
        await db.commit()


async def poll_loop() -> None:
    """Runs for the life of the gateway: one round now and then, at a jittered time, or at once when a person asks for a refresh."""
    from . import edge_removal, fleet_mock
    from .edge_control import send_hold
    from .fleet_registry import revoked_names
    await asyncio.sleep(2 if fleet_mock.enabled() else random.uniform(5, 30))
    while True:
        try:
            from . import fleet_mock
            if fleet_mock.enabled():                           # the simulated routers pull the intent on every round
                from .fleet_intent import load_intent
                async with SessionLocal() as db:
                    fleet_mock.tick(await load_intent(db), await current_views(db))
            revoked = await revoked_names()

            async def ask(target: str, action: str, args: dict) -> dict | None:      # the list can have changed since the round began
                return await send_signed(target, action, args) if target in ask_targets(revoked) else None
            await asyncio.gather(poll_once(ask_targets(revoked), ask, _store), edge_removal.hold_round(revoked, send_hold))
            from .fleet_intent import advance
            from .fleet_registry import mark_enrolled, revoke_no_shows
            async with SessionLocal() as db:
                views = await current_views(db)
            await mark_enrolled([t for t, v in views.items() if v["state"] != "no-report"])
            await revoke_no_shows()
            await advance(views)
            from .fleet_pending import refresh_alerts
            await refresh_alerts()
        except Exception as exc:  # noqa: BLE001 - the loop must survive a bad round
            print(f"fleet inventory: round failed: {type(exc).__name__}", flush=True)
        try:
            await asyncio.wait_for(_REFRESH.wait(), timeout=next_delay(15) if fleet_mock.enabled() else wait_after_round())
        except asyncio.TimeoutError:
            pass
        _REFRESH.clear()


def start_inventory_poller() -> asyncio.Task:
    return asyncio.get_running_loop().create_task(poll_loop())


async def current_views(db: AsyncSession) -> dict[str, dict]:
    """The router rows keyed by namespace, as the Routers table shows them."""
    declared = await _declared(db)
    rows = {r.target: r for r in (await db.execute(select(FleetReport))).scalars().all()}
    now = time.time()
    out = {}
    for name in dict.fromkeys(edge_targets() + list(rows)):
        row = rows.get(name)
        out[name] = router_view(name, json.loads(row.report) if row and row.report else None, row.reported_at.timestamp() if row and row.reported_at else None, declared, now)
    return out


async def _declared(db: AsyncSession) -> str | None:
    """The release routers are meant to be on: the one being rolled out by the fleet intent if there is one, else the tag a superadmin declared by hand."""
    from .models import FleetIntent
    intent = await db.get(FleetIntent, "current")
    if intent is not None and intent.release:
        return intent.release
    row = await db.get(FleetSetting, "declared_release")
    return row.value if row else None


class DeclaredBody(BaseModel):
    release: str | None = None


@router.get("/routers")
async def routers(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    from . import fleet_mock
    return {"declared": await _declared(db), "poll_every_s": POLL_EVERY_S, "mock": fleet_mock.enabled(), "routers": list((await current_views(db)).values())}


@router.put("/declared")
async def set_declared(body: DeclaredBody, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    release = (body.release or "").strip()
    if release and (not _TAG_RE.fullmatch(release) or release.startswith("-")):
        raise HTTPException(status_code=400, detail="the release must be a tag such as v1.2.0")
    row = await db.get(FleetSetting, "declared_release")
    if not release:
        if row is not None:
            await db.delete(row)
    elif row is None:
        db.add(FleetSetting(key="declared_release", value=release))
    else:
        row.value = release
    await write_audit(db, actor.id, "fleet_declared_release", release or "(cleared)")
    return {"declared": release or None}


@router.post("/routers/refresh")
async def refresh(_=Depends(require_role("superadmin"))):
    _REFRESH.set()
    return {"requested": True}
