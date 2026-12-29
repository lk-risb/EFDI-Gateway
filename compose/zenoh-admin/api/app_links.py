"""The Applications launcher: tiles that open the management tools (Proxmox, Argo CD, MinIO, NetBird, ...).

Administrators add, change and remove tiles; everyone can read them. Every change is audited. The status endpoint asks each
address from this server (so it sees what the VPN sees): any HTTP answer, even a login page or 401, counts as up. Only http and
https addresses without credentials are accepted.
"""

from __future__ import annotations

import asyncio
import ssl
import urllib.error
import urllib.request
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .deps import require_role, write_audit
from .models import AppLink

router = APIRouter(prefix="/api/app-links", tags=["app-links"])

_MAX_LINKS = 60
LinkId = Annotated[int, Path(ge=1, le=2 ** 31 - 1)]          # the range of the database column
_PROBE_TIMEOUT_S = 3


class LinkBody(BaseModel):
    name: str
    url: str
    description: str = ""
    group: str = "Other"
    icon: str = "Globe"


def _text(value: str, field: str, limit: int, required: bool = False) -> str:
    value = " ".join(value.split())
    if (required and not value) or len(value) > limit or any(ord(ch) < 32 for ch in value):
        raise HTTPException(status_code=400, detail=f"{field} must be {'1' if required else '0'}-{limit} characters without control characters")
    return value


def _clean(body: LinkBody) -> dict:
    url = body.url.strip()
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or len(url) > 512:
        raise HTTPException(status_code=400, detail="the address must be an http or https URL without a user name or password")
    icon = body.icon.strip() or "Globe"
    if not icon.isalnum() or len(icon) > 24:
        raise HTTPException(status_code=400, detail="the icon must be a short plain name")
    return {
        "name": _text(body.name, "name", 48, required=True),
        "url": url,
        "description": _text(body.description, "description", 120),
        "group": _text(body.group, "group", 32) or "Other",
        "icon": icon,
    }


def _row(link: AppLink) -> dict:
    return {"id": link.id, "name": link.name, "url": link.url, "description": link.description, "group": link.group, "icon": link.icon}


@router.get("")
async def list_links(db: AsyncSession = Depends(get_db), _=Depends(require_role("readonly", "admin", "superadmin"))):
    rows = (await db.execute(select(AppLink).order_by(AppLink.group, AppLink.name))).scalars().all()
    return {"links": [_row(r) for r in rows]}


@router.post("", status_code=201)
async def add_link(body: LinkBody, db: AsyncSession = Depends(get_db), actor=Depends(require_role("admin", "superadmin"))):
    values = _clean(body)
    count = len((await db.execute(select(AppLink.id))).scalars().all())
    if count >= _MAX_LINKS:
        raise HTTPException(status_code=400, detail=f"at most {_MAX_LINKS} tiles")
    link = AppLink(**values)
    db.add(link)
    await db.flush()
    await write_audit(db, actor.id, "app_link", f"added {values['name']}")
    return _row(link)


@router.put("/{link_id}")
async def change_link(link_id: LinkId, body: LinkBody, db: AsyncSession = Depends(get_db), actor=Depends(require_role("admin", "superadmin"))):
    link = await db.get(AppLink, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail="no such tile")
    for key, value in _clean(body).items():
        setattr(link, key, value)
    await write_audit(db, actor.id, "app_link", f"changed {link.name}")
    return _row(link)


@router.delete("/{link_id}", status_code=204)
async def delete_link(link_id: LinkId, db: AsyncSession = Depends(get_db), actor=Depends(require_role("admin", "superadmin"))):
    link = await db.get(AppLink, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail="no such tile")
    name = link.name
    await db.delete(link)
    await write_audit(db, actor.id, "app_link", f"removed {name}")


def _probe(url: str) -> str:
    """'up' on any HTTP answer, 'down' when nothing answers in time. Certificates are not checked: internal tools use a private CA."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "efdi-webui-launcher"})
    try:
        urllib.request.urlopen(request, timeout=_PROBE_TIMEOUT_S, context=context).close()
        return "up"
    except urllib.error.HTTPError:
        return "up"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return "down"


@router.get("/status")
async def link_status(db: AsyncSession = Depends(get_db), _=Depends(require_role("readonly", "admin", "superadmin"))):
    rows = (await db.execute(select(AppLink))).scalars().all()
    loop = asyncio.get_running_loop()
    results = await asyncio.gather(*(loop.run_in_executor(None, _probe, r.url) for r in rows))
    return {"status": {r.id: s for r, s in zip(rows, results)}}
