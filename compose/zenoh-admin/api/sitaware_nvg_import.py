"""SitaWare NVG 2.0 export URLs that EFDI reads (several SitaWares).

A SitaWare publishes chosen layers as an NVG 2.0 export at a long unguessable URL; that id is the only protection of
the feed, so the whole URL is a password. It is kept only in a mode-0600 JSON file (like link_secrets.py and the
SitaWare target credentials) and is never returned by this API, written to the database, logged or put in the audit
trail: rows show the host and the name. The bridge (bridges/vendors/sitaware/sitaware_nvg_bridge.py, service
`sitaware-nvg-bridge`) re-reads the file every cycle and writes a `.status.json` neighbour that the list below merges in.

  EFDI_SITAWARE_NVG_IMPORT_PATH   the config file (the same ${POD_STATE_DIR}/zenoh bind mount admin_control.py uses)
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .control import _control_async
from .db import get_db
from .deps import require_role, write_audit

router = APIRouter(prefix="/api/sitaware-nvg-import", tags=["sitaware-nvg-import"])

_PATH = Path(os.environ.get("EFDI_SITAWARE_NVG_IMPORT_PATH", "/zenoh-config/sitaware-nvg-import.json"))
_STATUS_PATH = _PATH.with_name(_PATH.name + ".status.json")
_LOCK = threading.RLock()
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$|^[a-z0-9]$")
_SERVICE = "sitaware-nvg-bridge"


def _allow_http() -> bool:
    return os.environ.get("SITAWARE_NVG_ALLOW_INSECURE_HTTP", "") == "1"


def _check_name(v: str) -> str:
    v = v.strip().lower()
    if not _NAME_RE.fullmatch(v):
        raise ValueError("name must be lowercase letters, digits and internal hyphens only (it becomes part of the topic)")
    return v


def _check_url(v: str) -> str:
    v = v.strip()
    if len(v) > 1024 or re.search(r"\s", v):
        raise ValueError("the URL must be one line of at most 1024 characters")
    if not (v.startswith("https://") or (_allow_http() and v.startswith("http://"))):
        raise ValueError("the URL must start with https://")
    if not urlsplit(v).hostname:
        raise ValueError("the URL has no host")
    return v


def _check_ca_file(v: str | None) -> str | None:
    if v is None or not v.strip():
        return None
    v = v.strip()
    if not v.startswith("/") or "\0" in v or len(v) > 512:
        raise ValueError("the CA file must be an absolute path on this host")
    return v


class NvgTargetIn(BaseModel):
    name: str
    url: str
    enabled: bool = True
    tls_verify: bool = True
    ca_file: str | None = None
    shapes: bool = False                 # also import the export's areas and lines, not just its points

    _name = field_validator("name")(classmethod(lambda cls, v: _check_name(v)))
    _url = field_validator("url")(classmethod(lambda cls, v: _check_url(v)))
    _ca = field_validator("ca_file")(classmethod(lambda cls, v: _check_ca_file(v)))


class NvgTargetUpdate(BaseModel):
    url: str | None = None
    enabled: bool | None = None
    tls_verify: bool | None = None
    ca_file: str | None = None
    shapes: bool | None = None

    _url = field_validator("url")(classmethod(lambda cls, v: _check_url(v) if v is not None else v))
    _ca = field_validator("ca_file")(classmethod(lambda cls, v: _check_ca_file(v)))


class NvgTargetOut(BaseModel):
    id: str
    name: str
    host: str
    enabled: bool
    tls_verify: bool
    ca_file: str | None
    shapes: bool = False
    status: dict | None = None


def _read() -> list[dict]:
    try:
        data = json.loads(_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    targets = data.get("targets") if isinstance(data, dict) else None
    return [t for t in targets if isinstance(t, dict)] if isinstance(targets, list) else []


def _write(targets: list[dict]) -> None:
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".sitaware-nvg-import.", dir=str(_PATH.parent), text=True)
    try:
        os.fchmod(fd, 0o640)  # owner + group read: the container's group (10001) also holds the service user that runs the native services (scripts/service-perms.sh)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"targets": targets}, handle, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, _PATH)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _statuses() -> dict:
    try:
        data = json.loads(_STATUS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _out(item: dict, statuses: dict) -> NvgTargetOut:
    return NvgTargetOut(
        id=item["id"], name=item["name"], host=urlsplit(item["url"]).hostname or "?",
        enabled=bool(item.get("enabled", True)), tls_verify=item.get("tls_verify", True) is not False,
        ca_file=item.get("ca_file") or None, shapes=item.get("shapes") is True, status=statuses.get(item["id"]),
    )


async def _ensure_bridge_running() -> None:
    """Start the one bridge process if a target is enabled; it already running is not an error."""
    try:
        await _control_async(f"/v1/services/{_SERVICE}/start", method="POST", timeout=30)
    except HTTPException:
        pass  # the target is saved either way; Runtime Control shows the service state


@router.get("", response_model=list[NvgTargetOut])
async def list_targets(_=Depends(require_role("readonly", "admin", "superadmin"))):
    statuses = _statuses()
    with _LOCK:
        return [_out(item, statuses) for item in _read()]


@router.post("", response_model=NvgTargetOut)
async def create_target(
    target_in: NvgTargetIn,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    with _LOCK:
        targets = _read()
        if any(t.get("name") == target_in.name for t in targets):
            raise HTTPException(status_code=409, detail=f"An NVG import named '{target_in.name}' already exists")
        item = {
            "id": uuid.uuid4().hex, "name": target_in.name, "url": target_in.url,
            "enabled": target_in.enabled, "tls_verify": target_in.tls_verify, "ca_file": target_in.ca_file,
            "shapes": target_in.shapes,
        }
        _write(targets + [item])
    if item["enabled"]:
        await _ensure_bridge_running()
    await write_audit(db, actor.id, "sitaware_nvg_import_created", item["name"])
    return _out(item, {})


@router.put("/{target_id}", response_model=NvgTargetOut)
async def update_target(
    target_id: str,
    target_in: NvgTargetUpdate,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    with _LOCK:
        targets = _read()
        item = next((t for t in targets if t.get("id") == target_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail="NVG import target not found")
        fields_set = target_in.model_fields_set
        if target_in.url is not None:
            item["url"] = target_in.url
        if target_in.enabled is not None:
            item["enabled"] = target_in.enabled
        if target_in.tls_verify is not None:
            item["tls_verify"] = target_in.tls_verify
        if "ca_file" in fields_set:
            item["ca_file"] = target_in.ca_file
        if target_in.shapes is not None:
            item["shapes"] = target_in.shapes
        _write(targets)
    if item.get("enabled", True):
        await _ensure_bridge_running()
    await write_audit(db, actor.id, "sitaware_nvg_import_updated", item["name"])
    return _out(item, _statuses())


@router.delete("/{target_id}")
async def delete_target(
    target_id: str,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    with _LOCK:
        targets = _read()
        item = next((t for t in targets if t.get("id") == target_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail="NVG import target not found")
        _write([t for t in targets if t.get("id") != target_id])
    await write_audit(db, actor.id, "sitaware_nvg_import_deleted", item["name"])
    return {"status": "deleted"}
