"""Signed fleet intent that routers PULL, with a staged (canary first) release rollout.

The operator declares the intent once: settings every router should have, and optionally a release tag, with a list of canary routers. Each router fetches
it on its own jittered interval (POST /api/intent/fetch, a request signed with its certificate, answered with a document signed by this gateway) and
applies it with its own existing actuators (the config writer and update.sh); its next `status` says which intent version it applied. Nothing is pushed.
The router's report is the acknowledgement, and load decays when the gateway is
unreachable because each router just tries again later.

The release is staged by what a router is TOLD, not by an order of sends: while the canaries have not confirmed the release (reported version equals it and
their state is ok), only the canaries are offered it. A router that fails or ends on the wrong version halts the rollout (state `halted`) and is told to roll
back to its previous version; the rest are offered nothing until the operator saves a new intent. Settings are not staged: they go to every router at once.
After the canaries, the other routers are admitted in waves of `wave_pct` percent of them (sorted by name, at least one): a wave is offered the release only when every
router of the earlier waves reports it and is healthy, so a fault that only shows on other hardware stops at one wave. 100 means one wave (everybody at once).
The decisions are pure functions (`offered`, `evaluate`) so they are tested without a database.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionLocal, get_db
from .deploy_credentials import _ca_root, allowed_router_names, authorize_router
from .deps import rate_limit, require_role, write_audit
from .save_guard import unchanged_since_load, version_of
from .router_access import behind
from .edge_control import _KEY_RE, _TAG_RE, _TARGET_RE, _identity
from .models import FleetIntent, FleetSetting
from .signed_command import CommandError, sign

router = APIRouter(prefix="/api", tags=["fleet-intent"])


SILENT = ("silent", "no-report", "clock-behind")     # cut off, off, or booted without a clock (island mode is normal): such a router never blocks a wave; it takes the release when it is back
HEALTHY = ("ok", "behind")      # a canary on the release counts even if it is `behind` some other declared tag; failed, silent or skewed ones do not


def _leaf(name: str) -> str:
    return name.rsplit("/", 1)[-1].lower()


def _failure(view: dict | None, release: str) -> str:
    """Why this router's update to `release` failed ("" if it did not): a non-zero exit, or finished but on another version."""
    last = (view or {}).get("last_update") or {}
    if last.get("state") != "done" or last.get("to") != release:
        return ""
    if last.get("rc") not in (0, None):
        return f"exit {last['rc']}"
    return "" if (view or {}).get("version") == release else f"ended on {(view or {}).get('version')}"


MIN_CONFIRM_PCT = 50      # share of the routers admitted so far that must be on the release and healthy before the next wave opens


def confirmed(admitted: list[str], views: dict[str, dict], release: str | None) -> int:
    return sum(1 for t in admitted if views[t].get("version") == release and views[t].get("state") in HEALTHY)


def waves(intent: dict, views: dict[str, dict]) -> tuple[set[str], int, int, list[str]]:
    """(routers admitted so far, current wave, number of waves, silent routers among those admitted) among the routers that are not canaries.

    A wave opens the next one when every router in it that answers is on the release and healthy, at least one answers, and at least `min_confirm_pct`
    percent of ALL routers admitted so far have confirmed: a router that has not reported counts against promotion (silence is not evidence of health),
    but a silent router is still never waited for by name, so a few cut-off routers cannot freeze a large fleet. 0 gives the old rule (any answer will do).
    """
    release = intent.get("release")
    canaries = set(intent.get("canaries") or [])
    rest = sorted(t for t in views if t not in canaries)
    if not rest:
        return set(), 0, 0, []
    size = max(1, -(-len(rest) * max(1, min(100, int(intent.get("wave_pct") or 100))) // 100))
    total = -(-len(rest) // size)
    admitted, wave = size, 1
    while admitted < len(rest):
        live = [t for t in rest[:admitted] if views[t].get("state") not in SILENT]
        if not live or not all(views[t].get("version") == release and views[t].get("state") in HEALTHY for t in live):
            break
        if confirmed(rest[:admitted], views, release) * 100 < max(0, int(intent.get("min_confirm_pct", MIN_CONFIRM_PCT))) * admitted:
            break
        admitted, wave = admitted + size, wave + 1
    return set(rest[:admitted]), wave, total, [t for t in rest[:admitted] if views[t].get("state") in SILENT]


def _rollout(views: dict[str, dict]) -> dict[str, dict]:
    """The routers that pull this gateway's intent. One behind a T2 takes its releases from the T2: it is neither offered one nor waited for."""
    return {target: view for target, view in views.items() if not behind(target)}


def evaluate(intent: dict, views: dict[str, dict]) -> tuple[str, str]:
    """(state, note) of the release rollout. `views` are the router rows of fleet_inventory.router_view, keyed by namespace."""
    release, views = intent.get("release"), _rollout(views)
    if not release:
        return "none", ""
    for target, view in views.items():
        why = _failure(view, release)
        if why:
            return "halted", f"{target} failed the update to {release} ({why})"
    if views and all(v.get("version") == release for v in views.values()):
        return "complete", ""
    canaries = [c for c in intent.get("canaries") or [] if c in views]
    if canaries and not all(views[c].get("version") == release and views[c].get("state") in HEALTHY for c in canaries):
        return "rolling", "waiting for the canaries to confirm " + release
    admitted, wave, total, silent = waves(intent, views)
    note = f"wave {wave} of {total}" if total > 1 else ""
    need = max(0, int(intent.get("min_confirm_pct", MIN_CONFIRM_PCT)))
    done = confirmed(sorted(admitted), views, release)
    if total > 1 and wave < total and admitted and done * 100 < need * len(admitted):
        note += f", waiting: {done} of {len(admitted)} confirmed, {need} % needed"
    if silent:
        note += (", " if note else "") + f"{len(silent)} silent, not waited for: " + ", ".join(t.rsplit("/", 1)[-1] for t in silent[:3]) + (" ..." if len(silent) > 3 else "")
    return "open", note


def offered(name: str, intent: dict, views: dict[str, dict]) -> tuple[str | None, bool]:
    """(release to apply, roll back?) for the router whose certificate name is `name`."""
    release, views = intent.get("release"), _rollout(views)
    state = intent.get("state")
    target = next((t for t in views if _leaf(t) == name.lower()), None)
    view = views.get(target) if target else None
    if not release or state in (None, "none", "complete"):
        return None, False
    if state == "halted":
        return None, bool(_failure(view, release))                                    # the router that failed goes back; nobody else moves
    if view is not None and view.get("version") == release:
        return None, False
    if target in (intent.get("canaries") or []):
        return release, False
    if state == "rolling" or target is None or target not in waves(intent, views)[0]:
        return None, False                                           # waiting for the canaries or for the earlier waves; a router that has not reported has no place yet
    return release, False


class IntentIn(BaseModel):
    settings: dict[str, str | int] = Field(default_factory=dict)
    release: str | None = None
    canaries: list[str] = Field(default_factory=list)
    wave_pct: int = Field(default=10, ge=1, le=100)
    min_confirm_pct: int = Field(default=50, ge=0, le=100)      # share of the routers admitted so far that must have confirmed before the next wave opens (0 = any answer)


def _clean(body: IntentIn) -> dict:
    if len(body.settings) > 20:
        raise HTTPException(status_code=400, detail="at most 20 settings")
    for key, value in body.settings.items():
        if not _KEY_RE.fullmatch(key) or isinstance(value, bool) or len(str(value)) > 500 or any(c in str(value) for c in "\n\r\0"):
            raise HTTPException(status_code=400, detail=f"setting {key!r} is not a plain upper-case key with a one-line value")
    release = (body.release or "").strip() or None
    if release and (not _TAG_RE.fullmatch(release) or release.startswith("-")):
        raise HTTPException(status_code=400, detail="the release must be a tag such as v1.2.0")
    for target in body.canaries:
        if not _TARGET_RE.fullmatch(target):
            raise HTTPException(status_code=400, detail=f"canary {target!r} is not a namespace")
    return {"settings": {k: str(v) for k, v in body.settings.items()}, "release": release, "canaries": list(dict.fromkeys(body.canaries)), "wave_pct": body.wave_pct, "min_confirm_pct": body.min_confirm_pct}


async def load_intent(db: AsyncSession) -> dict:
    row = await db.get(FleetIntent, "current")
    if row is None:
        return {"version": 0, "settings": {}, "release": None, "canaries": [], "wave_pct": 10, "min_confirm_pct": MIN_CONFIRM_PCT, "state": "none", "note": ""}
    stored = await db.get(FleetSetting, "min_confirm_pct")      # kept in fleet_settings, not a column: an existing database needs no migration
    return {"min_confirm_pct": int(stored.value) if stored and stored.value.isdigit() else MIN_CONFIRM_PCT, "version": row.version, "settings": json.loads(row.settings), "release": row.release, "canaries": json.loads(row.canaries), "wave_pct": row.wave_pct, "state": row.state, "note": row.note}


async def save_intent(db: AsyncSession, intent: dict) -> None:
    row = await db.get(FleetIntent, "current")
    if row is None:
        row = FleetIntent(id="current")
        db.add(row)
    row.version, row.settings, row.release = intent["version"], json.dumps(intent["settings"]), intent["release"]
    row.canaries, row.wave_pct, row.state, row.note, row.updated_at = json.dumps(intent["canaries"]), intent["wave_pct"], intent["state"], intent.get("note", "")[:200], datetime.now(timezone.utc)
    stored = await db.get(FleetSetting, "min_confirm_pct")
    if stored is None:
        db.add(FleetSetting(key="min_confirm_pct", value=str(intent.get("min_confirm_pct", MIN_CONFIRM_PCT))))
    else:
        stored.value = str(intent.get("min_confirm_pct", MIN_CONFIRM_PCT))
    await db.commit()


async def advance(views: dict[str, dict]) -> None:
    """Called after each inventory round: move the rollout state on (rolling, open, complete) or halt it."""
    async with SessionLocal() as db:
        intent = await load_intent(db)
        if not intent["release"] or intent["state"] == "halted":
            return
        state, note = evaluate(intent, views)
        if (state, note) != (intent["state"], intent["note"]):
            intent["state"], intent["note"] = state, note
            await save_intent(db, intent)
            from .release_signers import write_wanted
            write_wanted(intent["release"], state)
            await write_audit(db, None, "fleet_rollout_" + state, f"release={intent['release']} {note}"[:300])


# What the form edits. `version` and the rollout's `state` and `note` move by themselves and do not make an open page old.
_FORM_KEYS = ("settings", "release", "canaries", "wave_pct", "min_confirm_pct")


def _form(intent: dict) -> dict:
    return {key: intent.get(key) for key in _FORM_KEYS}


async def _live_form(db: AsyncSession = Depends(get_db)) -> dict:
    return _form(await load_intent(db))


@router.get("/fleet/intent")
async def get_intent(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    intent = await load_intent(db)
    return {**intent, "loaded_version": version_of(_form(intent))}


@router.put("/fleet/intent", dependencies=[Depends(unchanged_since_load(_live_form))])
async def put_intent(body: IntentIn, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    current = await load_intent(db)
    new = _clean(body)
    new["version"] = current["version"] + 1
    new["state"], new["note"] = ("rolling" if new["release"] else "none"), ""
    await save_intent(db, new)
    from .release_signers import write_wanted
    write_wanted(new["release"], new["state"])
    await write_audit(db, actor.id, "fleet_intent_set", f"version={new['version']} release={new['release']} canaries={len(new['canaries'])} wave_pct={new['wave_pct']} min_confirm_pct={new['min_confirm_pct']} settings={sorted(new['settings'])}"[:300])
    return new


def _mesh_block() -> dict | None:
    """The edge mesh declaration (api/fleet_mesh.py) with two or more Edge routers listed; None otherwise or when the config is unreadable."""
    from . import fleet_mesh, router_config, topology
    try:
        fields = router_config.read_fields()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    from .gateway_sync import read_state
    routers = fields.fabric_endpoints or ([fields.fabric_endpoint] if fields.fabric_endpoint else [])
    return fleet_mesh.build_mesh(fields.edge_routers, topology._netbird_names(), fields.partner_namespace, read_state().get("members") or [], routers)


@router.post("/intent/fetch")
async def fetch(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Called by a router: authenticated by its signature (a router certificate, on this gateway's list), not by a WebUI login."""
    rate_limit(request, "intent")
    from .fleet_inventory import current_views
    response.headers["Cache-Control"] = "no-store"
    raw = await request.body()
    if len(raw) > 32 * 1024:
        raise HTTPException(status_code=413, detail="too large")
    try:
        name = authorize_router(json.loads(raw), _ca_root(), action="intent", target="intent")
    except (ValueError, CommandError) as exc:
        raise HTTPException(status_code=403, detail=str(exc) if isinstance(exc, CommandError) else "not a signed request") from exc
    from .edge_removal import removed_names
    from .fleet_registry import is_revoked
    if name.lower() in removed_names() or await is_revoked(db, name):      # it may have been off when it was removed: this is where it hears of it
        await write_audit(db, None, "fleet_intent_refused", f"router={name} reason=removed or revoked")
        now = time.time()
        return sign({"action": "intent", "target": name, "issued_at": now, "counter": int(now * 1000), "hold": True}, *_identity())
    if name.lower() not in allowed_router_names():
        from .fleet_pending import note_waiting
        await note_waiting(db, name, getattr(getattr(request, "client", None), "host", "") or "", "intent")       # offered for approval on the Edge routers page
        await write_audit(db, None, "fleet_intent_refused", f"router={name} reason=not on this gateway's list of routers")
        raise HTTPException(status_code=403, detail="this router is not on this gateway's list of routers")
    intent = await load_intent(db)
    release, rollback = offered(name, intent, await current_views(db))
    now = time.time()
    payload = {"action": "intent", "target": name, "issued_at": now, "counter": int(now * 1000), "version": intent["version"], "settings": intent["settings"],
               "release": release, "rollback": rollback}
    mesh = _mesh_block()
    if mesh:
        payload["mesh"] = mesh
    from .gateway_sync import read_state as _sync_state
    gateways = _sync_state().get("members") or []
    if gateways:                                # an edge belongs to no single gateway: it obeys and asks every member
        payload["gateways"] = [{"name": m["name"], "url": m["url"]} for m in gateways]
    from .release_signers import read_signers
    signers = read_signers()
    if signers.strip():
        payload["signers"] = signers
    key_pem, chain_pem = _identity()
    return sign(payload, key_pem, chain_pem)
