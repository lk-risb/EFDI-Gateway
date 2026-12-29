"""Peer feeds the relay-bridge takes from the fabric: what each peer sends, by kind, and what stayed undecoded.

The relay publishes one small JSON report to `<root>/_meta/relay/peers` every 10 s (api/flow.py takes it from the observer, it is not counted as traffic).
`GET /api/peers` returns the latest report, so the console shows a new peer, a feed nobody can read yet and a peer refused over the limit.
"""

from __future__ import annotations

import json
import threading
import time

from fastapi import APIRouter, Depends

from .deps import require_role

router = APIRouter(prefix="/api/peers", tags=["peers"])

_lock = threading.Lock()
_report: dict = {}
_seen_at = 0.0
_MAX_PEERS = 512


def remote(payload: bytes, now: float | None = None) -> None:
    """Take the relay's report: {"ts", "max_peers", "refused": {name: n}, "peers": {name: {samples, bytes, kinds, undecoded, last_ts}}}."""
    global _report, _seen_at
    try:
        data = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return
    if not isinstance(data, dict) or not isinstance(data.get("peers"), dict):
        return
    peers = {}
    for name, entry in list(data["peers"].items())[:_MAX_PEERS]:
        if isinstance(entry, dict):
            peers[str(name)[:64]] = {
                "samples": int(entry.get("samples") or 0), "bytes": int(entry.get("bytes") or 0), "undecoded": int(entry.get("undecoded") or 0),
                "last_ts": float(entry.get("last_ts") or 0.0),
                "kinds": {str(k)[:32]: int(v) for k, v in list((entry.get("kinds") or {}).items())[:32] if isinstance(v, (int, float))},
            }
    refused = {str(k)[:64]: int(v) for k, v in list((data.get("refused") or {}).items())[:_MAX_PEERS] if isinstance(v, (int, float))}
    with _lock:
        _report = {"max_peers": int(data.get("max_peers") or 0), "refused": refused, "peers": peers}
        _seen_at = time.time() if now is None else now


def view(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with _lock:
        report = dict(_report)
        age = None if not _seen_at else round(now - _seen_at, 1)
    rows = [dict(row, name=name, seen_s_ago=round(now - row["last_ts"], 1) if row["last_ts"] else None) for name, row in report.get("peers", {}).items()]
    rows.sort(key=lambda r: (-r["undecoded"] / max(r["samples"], 1), r["name"]))
    return {"report_age_s": age, "max_peers": report.get("max_peers", 0), "refused": report.get("refused", {}), "peers": rows}


@router.get("")
async def get_peers(_=Depends(require_role("admin", "superadmin"))):
    return view()
