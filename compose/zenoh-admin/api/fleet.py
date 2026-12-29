"""Send one command to many edge routers, in batches, and keep the result of every router.

A job is a list of targets, one action, and the safety settings: how many routers at once (`batch_size`), when to stop the rollout (`max_fail_pct`: the
share of routers that answered with a failure or a refusal), and how often to try routers that gave no answer again (`retries`, every `retry_delay_s`).
A router that never answers is "offline", not "failed": at the edge that is normal (island mode). Only status, logs and config are tried again
automatically; for reboot, update, exec and restart a missing answer may mean the command ran, so it is left for a person to look at.

Actions whose real result is not in the first answer are verified before the rollout goes on (VERIFY): an update runs detached on the router and answers
"started", a restart is only done when the service is running again, a reboot (device) or restart_pod (container) only when the router's uptime shows it came back. The fleet asks
`status` every few seconds until the router confirms, fails or the time is up; a router that does not confirm counts as failed, so the failure limit
stops a bad rollout after the first batch, not after the last.

The engine (`run_state`) knows nothing about the database or Zenoh: it gets `send`, `save` and `on_result` functions, so it is tested with fakes.
The jobs themselves live in the table fleet_jobs and are started, listed, read and stopped through /api/fleet/jobs. Every result is audited.
A job that was running when the gateway restarted continues with the routers it had not reached; one that was being sent to at that moment is marked
"unknown" and is not sent again.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from protocols.vendors.random.edge_commands import ACTIONS, READ_ONLY, RETRY_SAFE, SINGLE_ROUTER_ONLY

from .db import SessionLocal, get_db
from .deps import require_role, write_audit
from .edge_control import _TARGET_RE, send_signed, validate_args
from .models import FleetJob, FleetSetting

router = APIRouter(prefix="/api/fleet", tags=["fleet"])
_superadmin = require_role("superadmin")

VERIFY = {"update": 900, "os_update": 1500, "reboot": 300, "restart_pod": 300, "restart": 90}      # action -> seconds to wait for the router to confirm through `status`
VERIFY_EVERY_S = 10
DISRUPTIVE = {"update", "os_update", "reboot", "restart_pod", "restart"}      # actions that take a router's function away for a while: at most one router per site at a time
NEEDS_CONFIRM = ACTIONS - READ_ONLY       # everything that changes a router
_TASKS: dict[str, asyncio.Task] = {}
_STOP: set[str] = set()


def new_state(action: str, args: dict, targets: list[str], batch_size: int, max_fail_pct: int, retries: int, retry_delay_s: int) -> dict:
    return {
        "action": action, "args": args, "batch_size": batch_size, "max_fail_pct": max_fail_pct, "retries": retries, "retry_delay_s": retry_delay_s,
        "created": time.time(), "note": "",
        "targets": {t: {"state": "pending", "attempts": 0, "answer": None} for t in targets},
    }


def plan_batches(names: list[str], size: int, sites: dict[str, str] | None = None) -> list[list[str]]:
    """Split `names` into batches of at most `size`; two routers of the same site never share a batch (the site disruption budget: a pair of routers at
    one position must not go down together). A router with no site is its own site. Order is kept as far as the rule allows."""
    sites = sites or {}
    rest, batches = list(names), []
    while rest:
        batch, used, left = [], set(), []
        for name in rest:
            site = sites.get(name)
            if len(batch) < size and (site is None or site not in used):
                batch.append(name)
                if site is not None:
                    used.add(site)
            else:
                left.append(name)
        batches.append(batch)
        rest = left
    return batches


def counts(state: dict) -> dict:
    out: dict[str, int] = {}
    for entry in state["targets"].values():
        out[entry["state"]] = out.get(entry["state"], 0) + 1
    return out


def _classify(answer: dict | None) -> str:
    if answer is None:
        return "offline"
    if "refused" in answer:
        return "refused"
    return "ok" if answer.get("ok") else "failed"


def check_status(action: str, args: dict, status: dict, waited_s: float) -> tuple[str, str]:
    """Judge one `status` answer after a command: ("ok" | "failed" | "wait", reason)."""
    if action == "update":
        last = status.get("last_update") or {}
        if last.get("state") != "done":
            return "wait", "update still running" if last.get("state") == "running" else "no update result yet"
        if last.get("rc") != 0:
            return "failed", f"update.sh exited with {last.get('rc')} (see the router's update log)"
        if "to" in args and status.get("version") != args["to"]:
            return "failed", f"update finished but the router reports version {status.get('version')}, not {args['to']}"
        return "ok", f"version {status.get('version')}"
    if action == "os_update":
        last = status.get("last_os_update") or {}
        if last.get("state") != "done":
            return "wait", "OS patching still running" if last.get("state") == "running" else "no OS patching result yet"
        if last.get("rc") != 0:
            return "failed", f"OS patching exited with {last.get('rc')} (see the router's update log)"
        os_facts = status.get("os") or {}
        return "ok", f"{os_facts.get('pending', '?')} packages still pending" + (", reboot needed" if os_facts.get("reboot_required") else "")
    if action == "restart":
        return ("ok", "service running") if args.get("service") in (status.get("running") or []) else ("wait", f"{args.get('service')} not running yet")
    if action in ("reboot", "restart_pod"):
        field = "uptime_s" if action == "reboot" else "pod_uptime_s"           # the device's uptime, or how long the container has been up
        uptime = status.get(field)
        if uptime is None:
            return "wait", f"router does not report {field}"
        return ("ok", f"up for {uptime} s") if uptime < waited_s + 5 else ("wait", f"{field} {uptime} s: not restarted yet")
    return "ok", ""


async def verify_loop(target: str, action: str, args: dict, send: "Send", sleep, clock) -> tuple[str, str]:
    """Ask `status` until the router confirms the result of `action` or the time for it is up."""
    started, limit, reason = clock(), VERIFY[action], "no status answer"
    while clock() - started < limit:
        await sleep(VERIFY_EVERY_S)
        try:
            status = await send(target, "status", {})
        except Exception as exc:  # noqa: BLE001 - a router that is restarting may not answer; keep asking until the time is up
            status, reason = None, f"{type(exc).__name__}"
        if status and status.get("ok"):
            verdict, reason = check_status(action, args, status, clock() - started)
            if verdict != "wait":
                return verdict, reason
        elif status is None:
            reason = "no status answer"
    return "failed", f"not confirmed within {limit} s: {reason}"


Send = Callable[[str, str, dict], Awaitable[dict | None]]
Save = Callable[[dict, str], Awaitable[None]]
OnResult = Callable[[str, dict], Awaitable[None]]


async def _round(state: dict, names: list[str], send: Send, save: Save, on_result: OnResult, stopped: Callable[[], bool], sleep, clock) -> None:
    """Send to `names` in batches. Stops early (leaving the rest as they were) when a stop was asked for or the failure limit is crossed."""
    size = state["batch_size"]
    for batch in plan_batches(names, size, state.get("sites") if state["action"] in DISRUPTIVE else None):
        if stopped():
            return
        for name in batch:
            state["targets"][name]["state"] = "sending"
        await save(state, "running")

        async def one(name: str) -> None:
            entry = state["targets"][name]
            entry["attempts"] += 1
            try:
                answer = await send(name, state["action"], state["args"])
            except Exception as exc:  # noqa: BLE001 - one router's problem must not end the rollout
                answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            entry["state"], entry["answer"] = _classify(answer), answer
            if entry["state"] == "ok" and state["action"] in VERIFY:
                entry["state"] = "verifying"
                await save(state, "running")
                entry["state"], entry["verify"] = await verify_loop(name, state["action"], state["args"], send, sleep, clock)
            await on_result(name, entry)

        await asyncio.gather(*(one(name) for name in batch))
        await save(state, "running")
        bad = sum(1 for e in state["targets"].values() if e["state"] in ("failed", "refused"))
        answered = sum(1 for e in state["targets"].values() if e["state"] in ("ok", "failed", "refused"))
        if answered and bad * 100 / answered > state["max_fail_pct"]:
            state["note"] = f"halted: {bad} of {answered} answered routers failed or refused (limit {state['max_fail_pct']} %)"
            for entry in state["targets"].values():
                if entry["state"] == "pending":
                    entry["state"] = "skipped"
            return


async def run_state(state: dict, send: Send, save: Save, on_result: OnResult, stopped: Callable[[], bool] = lambda: False,
                    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, clock: Callable[[], float] = time.monotonic) -> str:
    """Run (or continue) a job to its end and return the final status: done, halted or stopped."""
    names = [n for n, e in state["targets"].items() if e["state"] == "pending"]
    await _round(state, names, send, save, on_result, stopped, sleep, clock)
    for _ in range(state["retries"] if state["action"] in RETRY_SAFE else 0):
        offline = [n for n, e in state["targets"].items() if e["state"] == "offline"]
        if not offline or stopped() or state["note"].startswith("halted"):
            break
        await sleep(state["retry_delay_s"])
        await _round(state, offline, send, save, on_result, stopped, sleep, clock)
    if state["note"].startswith("halted"):
        status = "halted"
    elif stopped():
        status = "stopped"
        for entry in state["targets"].values():
            if entry["state"] == "pending":
                entry["state"] = "skipped"
    else:
        status = "done"
    await save(state, status)
    return status


async def _run_job(job_id: str, actor_id: str | None) -> None:
    """Load the job, run it against the real fleet, store the progress. Runs as a background task."""
    async def save(state: dict, status: str) -> None:
        async with SessionLocal() as db:
            row = await db.get(FleetJob, job_id)
            if row is not None:
                row.state, row.status = json.dumps(state), status
                await db.commit()

    async def on_result(name: str, entry: dict) -> None:
        answer = entry["answer"] or {}
        async with SessionLocal() as db:
            await write_audit(db, actor_id, "fleet_target_result", f"job={job_id} target={name} state={entry['state']} ok={answer.get('ok')} error={str(answer.get('error', answer.get('refused', '')))[:120]}")
            await db.commit()

    try:
        async with SessionLocal() as db:
            row = await db.get(FleetJob, job_id)
            state = json.loads(row.state)
        for entry in state["targets"].values():
            if entry["state"] in ("sending", "verifying"):   # the gateway went down mid-send or mid-check: do not send again blindly, look at status by hand
                entry["state"], entry["note"] = "unknown", "gateway restarted while " + entry["state"]
        await run_state(state, send_signed, save, on_result, stopped=lambda: job_id in _STOP)
    finally:
        _TASKS.pop(job_id, None)
        _STOP.discard(job_id)


def _start(job_id: str, actor_id: str | None) -> None:
    _TASKS[job_id] = asyncio.get_running_loop().create_task(_run_job(job_id, actor_id))


async def resume_jobs() -> None:
    """Called once at startup: jobs that were running continue with what they had not reached."""
    async with SessionLocal() as db:
        rows = (await db.execute(select(FleetJob).where(FleetJob.status == "running"))).scalars().all()
    for row in rows:
        _start(row.id, row.created_by)


_SITE_KEY = "site:"
_SITE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")


async def load_sites(db: AsyncSession) -> dict[str, str]:
    """router namespace -> site label, kept one row each in fleet_settings (key `site:<namespace>`); routers without a label are their own site."""
    rows = (await db.execute(select(FleetSetting).where(FleetSetting.key.like(_SITE_KEY + "%")))).scalars().all()
    return {row.key[len(_SITE_KEY):]: row.value for row in rows}


class SitesBody(BaseModel):
    sites: dict[str, str] = Field(default_factory=dict, max_length=500)


@router.get("/sites")
async def get_sites(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    return {"sites": await load_sites(db)}


@router.put("/sites")
async def put_sites(body: SitesBody, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    """Replace the whole map: which routers share a site. Fleet jobs that take a router down (update, reboot, restart_pod, restart) send to one router per site at a time."""
    for target, site in body.sites.items():
        if not _TARGET_RE.fullmatch(target) or ".." in target.split("/") or not _SITE_RE.fullmatch(site):
            raise HTTPException(status_code=400, detail=f"{target!r}: a namespace and a site label of letters, digits, '_', '.', '-' are expected")
    for row in (await db.execute(select(FleetSetting).where(FleetSetting.key.like(_SITE_KEY + "%")))).scalars().all():
        await db.delete(row)
    for target, site in body.sites.items():
        db.add(FleetSetting(key=_SITE_KEY + target, value=site))
    await write_audit(db, actor.id, "fleet_sites_set", f"routers={len(body.sites)} sites={len(set(body.sites.values()))}")
    await db.commit()
    return {"sites": body.sites}


class FleetBody(BaseModel):
    action: str
    args: dict = Field(default_factory=dict)
    targets: list[str] = Field(..., min_length=1, max_length=200)
    batch_size: int = Field(5, ge=1, le=20)
    max_fail_pct: int = Field(20, ge=0, le=100)
    retries: int = Field(3, ge=0, le=10)
    retry_delay_s: int = Field(60, ge=10, le=3600)
    confirm: int | None = Field(None, description="For any action that changes a router: the number of targets, repeated, so a typo cannot reach the wrong fleet")


def _summary(row: FleetJob) -> dict:
    state = json.loads(row.state)
    return {"id": row.id, "action": row.action, "status": row.status, "created_at": row.created_at, "counts": counts(state), "note": state.get("note", "")}


@router.post("/jobs")
async def create_job(body: FleetBody, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    targets = list(dict.fromkeys(body.targets))
    if len(targets) != len(body.targets):
        raise HTTPException(status_code=400, detail="a target is listed twice")
    for target in targets:
        if not _TARGET_RE.fullmatch(target) or ".." in target.split("/"):
            raise HTTPException(status_code=400, detail=f"{target!r} is not a valid namespace")
    try:
        if body.action in SINGLE_ROUTER_ONLY:
            raise ValueError(f"{body.action} is never a fleet job: send it to one router from the Edge routers page, Commands")
        validate_args(body.action, body.args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.action in NEEDS_CONFIRM and body.confirm != len(targets):
        raise HTTPException(status_code=400, detail=f"{body.action} changes routers: send confirm = {len(targets)} (the number of targets) to start it")
    state = new_state(body.action, body.args, targets, body.batch_size, body.max_fail_pct, body.retries, body.retry_delay_s)
    if body.action in DISRUPTIVE:
        state["sites"] = {t: site for t, site in (await load_sites(db)).items() if t in state["targets"]}
    row = FleetJob(created_by=actor.id, action=body.action, status="running", state=json.dumps(state))
    db.add(row)
    await write_audit(db, actor.id, "fleet_job_started", f"job={row.id} action={body.action} targets={len(targets)} batch={body.batch_size} max_fail_pct={body.max_fail_pct} args={json.dumps(body.args)[:200]}")
    await db.commit()
    _start(row.id, actor.id)
    return {"id": row.id, "targets": len(targets)}


@router.get("/jobs")
async def list_jobs(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    rows = (await db.execute(select(FleetJob).order_by(FleetJob.created_at.desc()).limit(50))).scalars().all()
    return {"jobs": [_summary(row) for row in rows]}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    row = await db.get(FleetJob, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no such job")
    return {**_summary(row), "state": json.loads(row.state)}


@router.post("/jobs/{job_id}/stop")
async def stop_job(job_id: str, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    row = await db.get(FleetJob, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no such job")
    if row.status != "running":
        return {"id": job_id, "status": row.status}
    _STOP.add(job_id)
    await write_audit(db, actor.id, "fleet_job_stop_requested", f"job={job_id}")
    return {"id": job_id, "status": "stopping"}
