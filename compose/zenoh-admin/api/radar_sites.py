"""Which radars are shown on C2 maps.

A radar's own position, and the range/azimuth of its tracks from it, are withheld from everything the gateway publishes
(protocols/vendors/random/radar_privacy.py) unless the radar is listed here. The ASTERIX translators read the file this page
writes; they keep the radar positions themselves in a file this API never reads. Off is the default: a radar that is not listed
is hidden, and the choice is recorded in the audit log.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .deps import require_role, write_audit

router = APIRouter(prefix="/api/radar-sites", tags=["radar-sites"])

_DIR = Path(os.environ.get("EFDI_RADAR_DIR", "/integrations/radar"))
_FILE = "visibility.json"


class Visibility(BaseModel):
    show_on_c2: bool


def _read(section: str = "sensors") -> dict[str, bool]:
    try:
        sensors = json.loads((_DIR / _FILE).read_text(encoding="utf-8")).get(section, {})
    except (OSError, ValueError, AttributeError):
        return {}
    return {k: v is True for k, v in sensors.items()} if isinstance(sensors, dict) else {}


def _write(sensors: dict[str, bool], section: str = "sensors") -> None:
    other = "sources" if section == "sensors" else "sensors"          # the file holds both lists; writing one must keep the other
    handle, tmp = tempfile.mkstemp(dir=_DIR, prefix=".visibility-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump({section: sensors, other: _read(other)}, out)
        os.chmod(tmp, 0o644)
        os.replace(tmp, _DIR / _FILE)
    except OSError as exc:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise HTTPException(status_code=500, detail=f"cannot write {_DIR / _FILE}: {exc.strerror}") from exc


@router.get("")
async def list_radar_sites(_=Depends(require_role("readonly", "admin", "superadmin"))):
    rows = []
    for key, shown in sorted(_read().items()):
        sac, _sep, sic = key.partition("-")
        if sac.isdigit() and sic.isdigit():
            rows.append({"sac": int(sac), "sic": int(sic), "show_on_c2": shown})
    return {"sensors": rows}


@router.put("/{sac}/{sic}")
async def set_radar_site(
    sac: int,
    sic: int,
    body: Visibility,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    if not (0 <= sac <= 255 and 0 <= sic <= 255):
        raise HTTPException(status_code=400, detail="SAC and SIC are 0-255")
    if not _DIR.is_dir():
        raise HTTPException(status_code=500, detail=f"{_DIR} is missing: run scripts/install.sh or update.sh to create it")
    sensors = _read()
    sensors[f"{sac}-{sic}"] = body.show_on_c2
    _write(sensors)
    await write_audit(db, actor.id, "radar_site_visibility", f"SAC{sac}/SIC{sic} show_on_c2={body.show_on_c2}")
    return {"sac": sac, "sic": sic, "show_on_c2": body.show_on_c2}


@router.delete("/{sac}/{sic}")
async def forget_radar_site(
    sac: int,
    sic: int,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    sensors = _read()
    if sensors.pop(f"{sac}-{sic}", None) is None:
        raise HTTPException(status_code=404, detail="not listed")
    _write(sensors)
    await write_audit(db, actor.id, "radar_site_visibility", f"SAC{sac}/SIC{sic} removed (hidden on C2)")
    return {"sac": sac, "sic": sic, "show_on_c2": False}


_SOURCE = __import__("re").compile(r"^[A-Za-z0-9._:-]{1,80}$")


@router.get("/sources")
async def list_sources(_=Depends(require_role("readonly", "admin", "superadmin"))):
    """JSON sensors (not ASTERIX radars) that the operator chose to show on C2; every source not listed here has its own position hidden."""
    return {"sources": [{"source": k, "show_on_c2": v} for k, v in sorted(_read("sources").items())]}


@router.put("/sources/{source}")
async def set_source(
    source: str,
    body: Visibility,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    if not _SOURCE.fullmatch(source):
        raise HTTPException(status_code=400, detail="a source name is letters, digits and . _ : - (up to 80)")
    if not _DIR.is_dir():
        raise HTTPException(status_code=500, detail=f"{_DIR} is missing: run scripts/install.sh or update.sh to create it")
    sources = _read("sources")
    sources[source] = body.show_on_c2
    _write(sources, "sources")
    await write_audit(db, actor.id, "sensor_source_visibility", f"source {source} show_on_c2={body.show_on_c2}")
    return {"source": source, "show_on_c2": body.show_on_c2}
