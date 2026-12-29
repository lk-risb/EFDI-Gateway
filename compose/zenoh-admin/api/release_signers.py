"""Who may sign a release tag, and which release this gateway should be on: the two files that make updates automatic.

`allowed_signers` (SSH signature format, one line per key: `<name> namespaces="git" ssh-ed25519 AAAA...`) is entered once on the Edge routers page by a
superadmin (the line `tools/release.sh` prints). It is written next to the router config where the host's update.sh reads it, and goes out in
every signed fleet intent, so each edge writes its own copy: nothing to put on any machine by hand. The gateway is the trust root for it, exactly as
it is for the commands and the release it signs; a tag signed by anyone else is refused by `git verify-tag` on the machine.

`release-wanted.json` tells the host control agent which tag the gateway itself should move to: the release the operator picked in the fleet intent,
written once the canaries have confirmed it (state `open` or `complete`; never while `rolling` or `halted`). The control agent does the update.
"""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .deps import require_role, write_audit
from .save_guard import unchanged_since_load, version_of

router = APIRouter(prefix="/api/fleet/signers", tags=["fleet"])
SIGNERS_PATH = Path(os.environ.get("EFDI_ALLOWED_SIGNERS_PATH", "/zenoh-config/allowed_signers"))
WANTED_PATH = Path(os.environ.get("EFDI_RELEASE_WANTED_PATH", "/zenoh-config/release-wanted.json"))
_LINE = re.compile(r'^[A-Za-z0-9._@+-]{1,128} namespaces="git" (ssh-ed25519|sk-ssh-ed25519@openssh\.com|ecdsa-sha2-nistp(256|384|521)|ssh-rsa) [A-Za-z0-9+/=]{20,2048}( [^\n]{0,128})?$')


def clean_signers(text: str) -> str:
    """The allowed-signers text with blank and comment lines dropped; ValueError names the first bad line. At most 20 keys."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines or len(lines) > 20:
        raise ValueError("between 1 and 20 allowed-signer lines are needed")
    for number, line in enumerate(lines, 1):
        if not _LINE.fullmatch(line):
            raise ValueError(f'line {number} is not an allowed-signers line (expected: name namespaces="git" ssh-ed25519 AAAA...)')
    return "\n".join(lines) + "\n"


def _atomic(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent), text=True)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_signers(path: Path | None = None) -> str:
    try:
        return (path or SIGNERS_PATH).read_text(encoding="utf-8")
    except OSError:
        return ""


def write_wanted(release: str | None, state: str, path: Path | None = None) -> None:
    """Tell the control agent which release this gateway should be on ('' = none). Never raises: a missing mount must not break the rollout."""
    wanted = release if release and state in ("open", "complete") else ""
    try:
        _atomic(path or WANTED_PATH, json.dumps({"release": wanted, "state": state}), stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        pass


class SignersIn(BaseModel):
    signers: str


@router.get("")
async def get_signers(_=Depends(require_role("admin", "superadmin"))):
    text = read_signers()
    return {"configured": bool(text.strip()), "count": len([ln for ln in text.splitlines() if ln.strip()]), "signers": text,
            "loaded_version": version_of(text)}


@router.put("", dependencies=[Depends(unchanged_since_load(lambda: read_signers()))])
async def put_signers(body: SignersIn, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    from fastapi import HTTPException
    try:
        text = clean_signers(body.signers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _atomic(SIGNERS_PATH, text, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
    await write_audit(db, actor.id, "release_signers_set", f"keys={len(text.splitlines())}")
    return {"configured": True, "count": len(text.splitlines())}


@router.get("/gateway-update", include_in_schema=False)
async def gateway_update_status(_=Depends(require_role("admin", "superadmin"))):
    """What the host control agent will do about the declared release (wanted, current, maintenance window, last result). Never fails the page."""
    from .control import _control_async
    try:
        return await _control_async("/v1/release-follow")
    except Exception:  # noqa: BLE001 - an old or stopped control agent must not break the Gateways page
        return {"wanted": "", "current": "", "waiting": "the control agent does not answer", "window": "", "last": {}}


class GatewayUpdateIn(BaseModel):
    action: str


@router.post("/gateway-update", include_in_schema=False)
async def gateway_update(body: GatewayUpdateIn, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    """Order this gateway's own update from the WebUI: `now` (the declared release, outside the window), `rollback`, `os` (host OS patch only)."""
    from fastapi import HTTPException
    from .control import _control_async
    if body.action not in ("now", "rollback", "os"):
        raise HTTPException(status_code=400, detail="action must be now, rollback or os")
    result = await _control_async("/v1/release-follow", method="POST", body={"action": body.action})
    await write_audit(db, actor.id, "gateway_update_ordered", f"action={body.action} started={result.get('started')}")
    return result
