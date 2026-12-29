"""The WebUI list of TAK servers: add one row per server, the host control agent runs it.

Same split as the SitaWare targets (sitaware_targets.py): this module is the only writer of the list file in the
${POD_STATE_DIR}/zenoh bind mount, and admin_control.py (`_reconcile_endpoints`) turns every enabled row into its own
host processes (tak_bridge.py out, optionally in, and tak_alert_layer.py), so one dead server never stops the others.
Nothing here is secret; a server's client key is written by tak_package.store_package into its own folder and only its
path is kept in the list.

  EFDI_ENDPOINT_LIST_DIR   where the list file lives (default /zenoh-config, the host's ${POD_STATE_DIR}/zenoh)
"""

import ipaddress
import json
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .control import _control_async
from .db import get_db
from .deps import require_role, write_audit
from .tak_package import _PACKAGE_DIR, store_package

router = APIRouter(prefix="/api/tak-servers", tags=["endpoints"])

LIST = Path(os.environ.get("EFDI_ENDPOINT_LIST_DIR", "/zenoh-config")) / "tak-servers.json"   # admin_control.ENDPOINT_MANIFESTS reads the same
LOCK = threading.RLock()
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$|^[a-z0-9]$")
_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


def _check_name(v: str) -> str:
    v = v.strip().lower()
    if not _NAME_RE.fullmatch(v):
        raise ValueError("name must be lowercase letters, digits and inner hyphens (it names the process and the topic)")
    return v


def _check_host(v: str | None) -> str | None:
    if v is None or not v.strip():
        return None
    v = v.strip()
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        pass
    if not _HOSTNAME_RE.fullmatch(v):
        raise ValueError("give an IP address or a host name, without http:// or a port")
    return v


def _required_host(v: str) -> str:
    host = _check_host(v)
    if host is None:
        raise ValueError("an address is required")
    return host


class TakIn(BaseModel):
    name: str
    host: str
    host_fallback: str | None = None
    port: int = Field(8089, ge=1, le=65535)
    tls: bool = True
    server_name: str | None = None
    receive: bool = False        # also read CoT from this server into Zenoh (tak_bridge --direction in)
    alerts: bool = True          # also send the alert chat and zones (tak_alert_layer)
    enabled: bool = True

    _name = field_validator("name")(classmethod(lambda cls, v: _check_name(v)))
    _host = field_validator("host")(classmethod(lambda cls, v: _required_host(v)))
    _fallback = field_validator("host_fallback", "server_name")(classmethod(lambda cls, v: _check_host(v)))


class TakUpdate(BaseModel):
    host: str | None = None
    host_fallback: str | None = None
    port: int | None = Field(None, ge=1, le=65535)
    tls: bool | None = None
    server_name: str | None = None
    receive: bool | None = None
    alerts: bool | None = None
    enabled: bool | None = None

    _hosts = field_validator("host", "host_fallback", "server_name")(classmethod(lambda cls, v: _check_host(v)))


def read_rows() -> list[dict]:
    try:
        data = json.loads(LIST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("rows") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict) and r.get("name")] if isinstance(rows, list) else []


def write_rows(rows: list[dict]) -> None:
    LIST.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".tak-list.", dir=str(LIST.parent), text=True)
    try:
        os.fchmod(fd, 0o640)  # owner + group read: the container's group (10001) also holds the service user that runs the native services (scripts/service-perms.sh)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"rows": rows}, handle, sort_keys=True, indent=1)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, LIST)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


async def _control_or_none(path: str, method: str = "GET"):
    try:
        return await _control_async(path, method=method, timeout=30)
    except HTTPException:
        return None   # the list is saved either way; the next reconcile (60 s) or the status shows the rest


async def _run_changes() -> None:
    await _control_or_none("/v1/endpoints/tak/reconcile", "POST")


def _find(rows: list[dict], name: str) -> dict:
    row = next((r for r in rows if r["name"] == name), None)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No TAK server named '{name}'")
    return row


def _public(row: dict, statuses: dict | None = None) -> dict:
    out = {k: v for k, v in row.items() if k not in ("cert", "key", "ca")}
    out["has_certificate"] = bool(row.get("cert") and row.get("key") and row.get("ca"))
    out["status"] = (statuses or {}).get(row["name"])
    return out


@router.get("")
async def list_rows(_=Depends(require_role("readonly", "admin", "superadmin"))):
    statuses = await _control_or_none("/v1/endpoints/tak/status")
    return [_public(r, statuses) for r in read_rows()]


@router.post("")
async def create_row(row_in: TakIn, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    row = row_in.model_dump()
    with LOCK:
        rows = read_rows()
        if any(r["name"] == row["name"] for r in rows):
            raise HTTPException(status_code=409, detail=f"A TAK server named '{row['name']}' already exists")
        write_rows(rows + [row])
    await _run_changes()
    await write_audit(db, actor.id, "tak_endpoint_created", row["name"])
    return _public(row)


@router.put("/{name}")
async def update_row(name: str, row_in: TakUpdate, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    with LOCK:
        rows = read_rows()
        row = _find(rows, name)
        for key in row_in.model_fields_set:
            value = getattr(row_in, key)
            if value is not None or key in ("host_fallback", "server_name"):   # these two may be cleared
                row[key] = value
        write_rows(rows)
    await _run_changes()
    await write_audit(db, actor.id, "tak_endpoint_updated", name)
    return _public(row)


@router.delete("/{name}")
async def delete_row(name: str, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    with LOCK:
        rows = read_rows()
        rows.remove(_find(rows, name))
        write_rows(rows)
    await _run_changes()
    if _NAME_RE.fullmatch(name):
        shutil.rmtree(os.path.join(_PACKAGE_DIR, "servers", name), ignore_errors=True)
    await write_audit(db, actor.id, "tak_endpoint_deleted", name)
    return {"status": "deleted"}


@router.post("/{name}/certificate")
async def upload_certificate(
    name: str,
    ca_root: UploadFile | None = File(None),
    certificate: UploadFile | None = File(None),
    private_key: UploadFile | None = File(None),
    service_package: UploadFile | None = File(None),
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    """This server's own client certificate (the TAK `make add-service` files, or their zip). Without one the row uses the
    gateway's TAK package (Integration settings, TAK)."""
    _find(read_rows(), name)
    paths = await store_package(ca_root, certificate, private_key, service_package, subdir=f"servers/{name}")
    with LOCK:
        rows = read_rows()
        row = _find(rows, name)
        row.update(paths)
        write_rows(rows)
    await _run_changes()
    await write_audit(db, actor.id, "tak_endpoint_certificate", f"{name}: {','.join(sorted(paths))}")
    return _public(row)
