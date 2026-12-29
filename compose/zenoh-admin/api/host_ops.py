"""Host operations from the WebUI: run the health check, download every service log, make a one-time certificate token.

The provisioner password for a token is typed by its holder for that one request and passed straight to the host control agent; it is never
stored, logged or audited, and neither is the token (the audit entry names the certificate name only).
"""
from __future__ import annotations

import os
import tarfile
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from .control import _control_async
from .db import get_db
from .deps import require_role, write_audit

router = APIRouter(prefix="/api/host", tags=["host"])
_superadmin = require_role("superadmin")
_LOG_DIR = Path(os.environ.get("EFDI_RUNTIME_LOG_DIR", "/runtime-logs")).resolve()
MAX_ARCHIVE_BYTES = 500 * 1024 * 1024


@router.get("/health-check")
async def health_status(_=Depends(require_role("admin", "superadmin"))):
    try:
        return await _control_async("/v1/health-check")
    except Exception:  # noqa: BLE001 - an old or stopped control agent must not break the page
        return {"last": {}, "output": "the control agent does not answer"}


@router.post("/health-check")
async def health_run(actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    result = await _control_async("/v1/health-check", method="POST", body={})
    await write_audit(db, actor.id, "health_check_started", "")
    return result


def build_log_archive(log_dir: Path, limit: int = MAX_ARCHIVE_BYTES) -> str:
    """A tar.gz of the service logs in a temporary file (plain files directly in the log directory only, no links); ValueError over the size limit."""
    files = [p for p in sorted(log_dir.iterdir()) if p.is_file() and not p.is_symlink() and p.suffix in (".log", ".json")]
    if sum(p.stat().st_size for p in files) > limit:
        raise ValueError("the logs are larger than the download limit; copy them from the host")
    fd, name = tempfile.mkstemp(prefix="efdi-logs-", suffix=".tar.gz")
    os.close(fd)
    with tarfile.open(name, "w:gz") as archive:
        for path in files:
            archive.add(path, arcname=f"efdi-logs/{path.name}", recursive=False)
    return name


@router.get("/logs-archive")
async def logs_archive(actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    try:
        name = build_log_archive(_LOG_DIR)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await write_audit(db, actor.id, "logs_downloaded", "")
    return FileResponse(name, media_type="application/gzip", filename=time.strftime("efdi-logs-%Y%m%d-%H%M.tar.gz"), background=BackgroundTask(os.unlink, name))


class TokenIn(BaseModel):
    name: str
    fingerprint: str
    password: str
    ca_url: str = ""
    provisioner: str = ""
    sans: str = ""


@router.post("/step-token")
async def step_token(body: TokenIn, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    result = await _control_async("/v1/step-token", method="POST", body=body.model_dump(), timeout=70)
    await write_audit(db, actor.id, "step_token_made", f"name={body.name}")
    return result
