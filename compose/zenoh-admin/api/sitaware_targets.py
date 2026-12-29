"""CRUD for the SitaWare HQ instances that poll EFDI's NVG 2.0.2 feed (bridges/vendors/sitaware/sitaware_bridge.py).

Each enabled row gets its own independent host process, reconciled by admin_control.py. This module is the only writer
of the two files that hand configuration off to it:

  EFDI_SITAWARE_EGRESS_MANIFEST_PATH    non-secret desired state
  EFDI_SITAWARE_EGRESS_SECRET_PATH      per-target username/password

Both live under the POD_STATE_DIR/zenoh bind mount, so admin_control.py (host-side) reads them without a database
connection of its own, see its _reconcile_endpoints().

Settings that don't vary per target (TLS cert/key, staleness threshold, max tracks, anonymous/insecure-http policy) stay
shared deployment .env settings (IntegrationSettings' "SitaWare HQ" group), inherited by every spawned process."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .control import _control
from .db import get_db
from .deps import require_role, write_audit
from .models import SitawareEgressTarget
from . import sitaware_egress_secrets

router = APIRouter(prefix="/api/sitaware-targets", tags=["sitaware-targets"])

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$|^[a-z0-9]$")
_EGRESS_MANIFEST_PATH = Path(os.environ.get(
    "EFDI_SITAWARE_EGRESS_MANIFEST_PATH", "/zenoh-config/sitaware-egress-targets.json"))


def _check_name(v: str) -> str:
    v = v.strip().lower()
    if not _NAME_RE.fullmatch(v):
        raise ValueError(
            "name must be lowercase letters, digits, and internal hyphens only "
            "(this becomes the process name)"
        )
    return v


def _check_port(v: int) -> int:
    if not (1 <= v <= 65535):
        raise ValueError("port must be between 1 and 65535")
    return v


def _check_path(v: str) -> str:
    v = v.strip()
    if not v.startswith("/") or "?" in v or "#" in v:
        raise ValueError("path must be an absolute path without query or fragment, e.g. /nvg")
    return v


# --------------------------------------------------------------------------
# Egress (SitaWare HQ -> polls -> EFDI's NVG feed)
# --------------------------------------------------------------------------

class SitawareEgressIn(BaseModel):
    name: str
    bind: str = "0.0.0.0"
    port: int
    path: str = "/nvg"
    username: str = ""
    password: str = ""
    enabled: bool = True

    _check_name = field_validator("name")(classmethod(lambda cls, v: _check_name(v)))
    _check_port = field_validator("port")(classmethod(lambda cls, v: _check_port(v)))
    _check_path = field_validator("path")(classmethod(lambda cls, v: _check_path(v)))


class SitawareEgressUpdate(BaseModel):
    bind: str | None = None
    port: int | None = None
    path: str | None = None
    username: str | None = None
    password: str | None = None
    enabled: bool | None = None

    _check_port = field_validator("port")(classmethod(lambda cls, v: _check_port(v) if v is not None else v))
    _check_path = field_validator("path")(classmethod(lambda cls, v: _check_path(v) if v is not None else v))


class SitawareEgressOut(BaseModel):
    id: str
    name: str
    bind: str
    port: int
    path: str
    enabled: bool
    created_by: str
    created_at: str
    has_credentials: bool
    running: bool | None = None

    class Config:
        from_attributes = True


def _write_egress_manifest(rows: list[SitawareEgressTarget]) -> None:
    _EGRESS_MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    manifest = [
        {
            "id": row.id, "name": row.name, "bind": row.bind,
            "port": row.port, "path": row.path, "enabled": row.enabled,
        }
        for row in rows
    ]
    tmp = _EGRESS_MANIFEST_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, separators=(",", ":")) + "\n", encoding="utf-8")
    os.replace(tmp, _EGRESS_MANIFEST_PATH)


async def _sync_egress_and_reconcile(db: AsyncSession) -> None:
    result = await db.execute(select(SitawareEgressTarget))
    _write_egress_manifest(list(result.scalars().all()))
    try:
        _control("/v1/sitaware-egress-targets/reconcile", method="POST")
    except HTTPException:
        pass


def _live_egress_statuses() -> dict:
    try:
        return _control("/v1/sitaware-egress-targets/status")
    except HTTPException:
        return {}


async def _egress_out(row: SitawareEgressTarget, statuses: dict) -> SitawareEgressOut:
    return SitawareEgressOut(
        id=row.id, name=row.name, bind=row.bind, port=row.port, path=row.path,
        enabled=row.enabled, created_by=row.created_by,
        created_at=row.created_at.isoformat(),
        has_credentials=sitaware_egress_secrets.get_target_secret(row.id) is not None,
        running=statuses.get(row.id, {}).get("running"),
    )


@router.get("/egress", response_model=list[SitawareEgressOut])
async def list_egress_targets(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_role("readonly", "admin", "superadmin")),
):
    result = await db.execute(select(SitawareEgressTarget).order_by(SitawareEgressTarget.created_at))
    statuses = _live_egress_statuses()
    return [await _egress_out(row, statuses) for row in result.scalars().all()]


@router.post("/egress", response_model=SitawareEgressOut)
async def create_egress_target(
    target_in: SitawareEgressIn,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    existing = await db.execute(select(SitawareEgressTarget).where(SitawareEgressTarget.name == target_in.name))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"An egress target named '{target_in.name}' already exists")

    row = SitawareEgressTarget(
        name=target_in.name, bind=target_in.bind, port=target_in.port, path=target_in.path,
        enabled=target_in.enabled, created_by=actor.id,
    )
    db.add(row)
    await db.flush()
    if target_in.username and target_in.password:
        sitaware_egress_secrets.set_target_secret(row.id, target_in.username, target_in.password)
    await db.commit()
    await db.refresh(row)

    await _sync_egress_and_reconcile(db)
    await write_audit(db, actor.id, "sitaware_egress_target_created", row.name)
    return await _egress_out(row, _live_egress_statuses())


@router.put("/egress/{target_id}", response_model=SitawareEgressOut)
async def update_egress_target(
    target_id: str,
    target_in: SitawareEgressUpdate,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    row = await db.get(SitawareEgressTarget, target_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SitaWare egress target not found")

    if target_in.bind is not None:
        row.bind = target_in.bind
    if target_in.port is not None:
        row.port = target_in.port
    if target_in.path is not None:
        row.path = target_in.path
    if target_in.enabled is not None:
        row.enabled = target_in.enabled
    if target_in.username and target_in.password:
        sitaware_egress_secrets.set_target_secret(row.id, target_in.username, target_in.password)

    await db.commit()
    await db.refresh(row)

    await _sync_egress_and_reconcile(db)
    await write_audit(db, actor.id, "sitaware_egress_target_updated", row.name)
    return await _egress_out(row, _live_egress_statuses())


@router.delete("/egress/{target_id}")
async def delete_egress_target(
    target_id: str,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    row = await db.get(SitawareEgressTarget, target_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SitaWare egress target not found")
    name = row.name
    await db.delete(row)
    await db.commit()
    sitaware_egress_secrets.remove_target_secret(target_id)

    await _sync_egress_and_reconcile(db)
    await write_audit(db, actor.id, "sitaware_egress_target_deleted", name)
    return {"status": "deleted"}
