"""Vulnerability report: the Trivy findings the host control agent keeps for the images and dependencies this pod runs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from .control import _control_async
from .db import get_db
from .deps import require_role, write_audit

router = APIRouter(prefix="/api/vulns", tags=["vulns"])


@router.get("")
async def get_vulns(_=Depends(require_role("readonly", "admin", "superadmin"))):
    try:
        return await _control_async("/v1/vulns")
    except HTTPException as exc:
        # The dashboard panel must not fail with the rest of the page when the control agent is old or down.
        return {"available": False, "running": False, "scanned_at": None, "trivy": None, "error": str(exc.detail), "targets": [], "findings": []}


@router.post("/scan", status_code=202)
async def start_scan(actor=Depends(require_role("admin", "superadmin")), db: AsyncSession = Depends(get_db)):
    result = await _control_async("/v1/vulns/scan", method="POST", body={})
    await write_audit(db, actor.id, "vuln_scan_started")
    return result
