"""A page loaded before somebody else's change must not write the old values back: it sends the version it was filled from, the save refuses an old one.

Route dependencies only, so calls from inside the console (cut, approve, unlist) are not asked. gateway_sync.guard_writes keeps one write at a time,
so nothing changes between this check and the write."""
from __future__ import annotations

import hashlib
import json

from fastapi import Depends, Header, HTTPException

from .deps import require_role


def version_of(settings) -> str:
    text = settings if isinstance(settings, str) else json.dumps(settings, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def unchanged_since_load(current):
    """`current` is a dependency that returns the live settings."""
    async def check(_=Depends(require_role("superadmin")), live=Depends(current), x_loaded_version: str = Header("")) -> None:
        if x_loaded_version != version_of(live):
            raise HTTPException(status_code=409, detail="Someone changed these settings after this page loaded them. Nothing was saved. "
                                                        "Reload, then make your change again.")
    return check
