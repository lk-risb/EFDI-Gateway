"""Backups from the WebUI: list, make and restore the encrypted app-state archive (scripts/backup.sh, run by the host control agent).

The passphrase is typed by the operator for each run and is passed straight on to the control agent; it is never stored, logged or written to the
audit log (the audit entry names the action and the archive only). Restore stops the pod's services, this console included.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .control import _control_async
from .db import get_db
from .deps import require_role, write_audit

router = APIRouter(prefix="/api/backups", tags=["backups"])
_superadmin = require_role("superadmin")


class BackupIn(BaseModel):
    passphrase: str
    name: str | None = None


@router.get("")
async def list_backups(_=Depends(_superadmin)):
    try:
        return await _control_async("/v1/backups")
    except Exception:  # noqa: BLE001 - an old or stopped control agent must not break the page
        return {"dir": "", "archives": [], "last_restore": {}, "error": "the control agent does not answer"}


@router.post("")
async def make_backup(body: BackupIn, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    result = await _control_async("/v1/backups", method="POST", body={"action": "create", "passphrase": body.passphrase}, timeout=900)
    await write_audit(db, actor.id, "backup_created", f"archive={(result.get('archives') or [{}])[0].get('name')}")
    return result


@router.post("/restore")
async def restore_backup(body: BackupIn, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    if not body.name:
        raise HTTPException(status_code=400, detail="name the archive to restore")
    await write_audit(db, actor.id, "backup_restore_ordered", f"archive={body.name}")
    return await _control_async("/v1/backups", method="POST", body={"action": "restore", "name": body.name, "passphrase": body.passphrase})
