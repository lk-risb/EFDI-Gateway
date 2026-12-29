"""The names given to devices in the WebUI.

A device is a router, an edge router or a C2 system on the topology map. Its NetBird DNS name (what the device is called in the
mesh) is shown in small letters; this is the name we choose for it, shown above in large ones. It lives in the database so that
every administrator sees the same names, and every change is recorded in the audit log.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .deps import require_role, write_audit
from .models import DeviceLabel

router = APIRouter(prefix="/api/device-labels", tags=["device-labels"])

_MAX_KEY = 255
_MAX_LABEL = 48


class LabelBody(BaseModel):
    key: str
    label: str = ""     # empty removes the name again


def _clean_key(key: str) -> str:
    key = key.strip()
    if not key or len(key) > _MAX_KEY or any(ord(ch) < 32 for ch in key):
        raise HTTPException(status_code=400, detail="the device key is empty, too long or has control characters")
    return key


def _clean_label(label: str) -> str:
    label = " ".join(label.split())
    if len(label) > _MAX_LABEL or any(ord(ch) < 32 for ch in label):
        raise HTTPException(status_code=400, detail=f"a name is at most {_MAX_LABEL} characters")
    return label


@router.get("")
async def list_labels(db: AsyncSession = Depends(get_db), _=Depends(require_role("readonly", "admin", "superadmin"))):
    rows = (await db.execute(select(DeviceLabel))).scalars().all()
    return {"labels": {row.key: row.label for row in rows}}


@router.put("")
async def set_label(body: LabelBody, db: AsyncSession = Depends(get_db), actor=Depends(require_role("admin", "superadmin"))):
    key = _clean_key(body.key)
    label = _clean_label(body.label)
    row = await db.get(DeviceLabel, key)
    if not label:
        if row is not None:
            await db.delete(row)
            await write_audit(db, actor.id, "device_label", f"{key} name removed")
        return {"key": key, "label": ""}
    if row is None:
        db.add(DeviceLabel(key=key, label=label))
    else:
        row.label = label
    await write_audit(db, actor.id, "device_label", f"{key} named {label}")
    return {"key": key, "label": label}
