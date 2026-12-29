"""Latency along the data path, stage by stage, against the doctrine budget (target identification to command execution: about 2 s).

Every stage is a name and a ring of recent measurements in seconds. Stages measured here, in this process:

  fabric:<feed>    age of a sample when this gateway's router hands it to the observer: now minus the Zenoh timestamp the publishing router stamped on it.
                   It covers transport and queueing from that router to this one. It also contains the clock difference between the two machines, so
                   a constant offset (a router with a wrong clock) shows as a constant number; read the spread, not only the level.
  decode:<feed>    time between the decoder stamping a track (`_ts`) and the observer seeing it on the local router.
  source:<feed>    age of a radar plot at decode time: the decoder's `_ts` minus the radar's own time of day (`tod_s`, ASTERIX I048/140 and the like).
                   A large value means the data was old before it reached us (a buffered repeater, a wrong radar clock).
  edge-cmd:<edge>  round trip of a signed command to an edge router and its answer (the control path).

Other processes (the C2 layers) report their own stages as one small JSON message to `<root>/_meta/latency/<service>` every few seconds
(protocols/vendors/random/latency_report.py); the observer hands those to `remote()` and they appear here as `layer:<service>/<stage>`.

Everything is in memory and bounded (200 stages, 2000 samples each); nothing is stored. A restart starts empty.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends

from .deps import require_role

router = APIRouter(prefix="/api/latency", tags=["latency"])

BUDGET_S = 2.0                  # doctrine: target identification to command execution
WINDOW_S = 300
SAMPLES_MAX = 2000
STAGES_MAX = 200
REMOTE_TTL_S = 30

_lock = threading.Lock()
_stages: dict[str, deque] = {}                      # stage -> deque[(monotonic-free wall time, seconds)]
_remote: dict[str, tuple[float, dict]] = {}         # "service/stage" -> (received at, summary)


def kind_of(stage: str) -> str:
    return stage.split(":", 1)[0]


def record(stage: str, seconds: float, now: float | None = None) -> None:
    """Add one measurement, in seconds. A negative value (the other machine's clock is ahead of ours) is kept as it is, so the skew stays visible."""
    if seconds != seconds or seconds in (float("inf"), float("-inf")):
        return
    now = time.time() if now is None else now
    with _lock:
        ring = _stages.get(stage)
        if ring is None:
            if len(_stages) >= STAGES_MAX:
                return
            ring = _stages[stage] = deque(maxlen=SAMPLES_MAX)
        ring.append((now, seconds))


# Reports that are waits OUTSIDE our stages (how old an item is when SitaWare fetches it, SitaWare's own polling interval): shown, never judged against the budget.
_OUTSIDE = ("/feed-item-age-max", "/feed-item-age-median", "/fetch-interval")


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1)))))
    return sorted_values[index]


def _row(stage: str, values: list[float], last_at: float, now: float) -> dict:
    ordered = sorted(values)
    return {
        "stage": stage, "kind": kind_of(stage), "n": len(values),
        "p50_ms": round(_percentile(ordered, 0.50) * 1000, 1), "p95_ms": round(_percentile(ordered, 0.95) * 1000, 1),
        "p99_ms": round(_percentile(ordered, 0.99) * 1000, 1), "max_ms": round(ordered[-1] * 1000, 1) if ordered else 0.0,
        "min_ms": round(ordered[0] * 1000, 1) if ordered else 0.0, "seen_s_ago": round(max(0.0, now - last_at), 1),
    }


def summary(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    rows = []
    with _lock:
        for stage, ring in _stages.items():
            values = [v for t, v in ring if now - t <= WINDOW_S]
            if values:
                rows.append(_row(stage, values, ring[-1][0], now))
        for name, (at, data) in list(_remote.items()):
            if now - at > REMOTE_TTL_S:
                del _remote[name]
                continue
            rows.append({"stage": "layer:" + name, "kind": "outside" if name.endswith(_OUTSIDE) else "layer", "n": int(data.get("n", 0)), "p50_ms": data.get("p50_ms", 0.0), "p95_ms": data.get("p95_ms", 0.0),
                         "p99_ms": data.get("p99_ms", 0.0), "max_ms": data.get("max_ms", 0.0), "min_ms": data.get("min_ms", 0.0), "seen_s_ago": round(now - at, 1)})
    rows.sort(key=lambda r: (-r["p95_ms"], r["stage"]))
    return {"budget_ms": BUDGET_S * 1000, "window_s": WINDOW_S, "stages": rows}


def remote(key: str, payload: bytes, now: float | None = None) -> None:
    """Take a latency report another process published to `<root>/_meta/latency/<service>`: {"<stage>": {n, p50_ms, p95_ms, p99_ms, max_ms, min_ms}}."""
    now = time.time() if now is None else now
    service = key.rstrip("/").rsplit("/", 1)[-1][:64]
    try:
        report = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return
    if not isinstance(report, dict):
        return
    with _lock:
        for stage, data in list(report.items())[:50]:
            if not isinstance(data, dict):
                continue
            clean = {k: float(data[k]) for k in ("n", "p50_ms", "p95_ms", "p99_ms", "max_ms", "min_ms") if isinstance(data.get(k), (int, float))}
            if len(_remote) < STAGES_MAX:
                _remote["{}/{}".format(service, str(stage)[:64])] = (now, clean)


def source_age_s(track: dict) -> float | None:
    """How old a radar plot already was when it was decoded: `_ts` minus the radar's time of day (seconds since UTC midnight). None when either is missing.
    The result is folded into (-12 h, +12 h] so a plot sent just after midnight still reads correctly."""
    try:
        decoded = float(track["_ts"])
        tod = float(track["tod_s"])
    except (KeyError, TypeError, ValueError):
        return None
    if not 0 <= tod < 86400:
        return None
    age = (decoded % 86400) - tod
    if age > 43200:
        age -= 86400
    elif age <= -43200:
        age += 86400
    return age


def observe_sample(feed: str, now: float, timestamp, payload: bytes | None) -> None:
    """Called by the Live traffic observer for every sample it sees (never raises)."""
    try:
        if timestamp is not None:
            sent = timestamp.get_time().timestamp()
            record("fabric:" + feed, now - sent, now)
        if payload and payload[:1] == b"{" and (b'"_ts"' in payload):
            track = json.loads(payload.decode("utf-8", "ignore"))
            if isinstance(track, dict):
                if isinstance(track.get("_ts"), (int, float)):
                    record("decode:" + feed, now - float(track["_ts"]), now)
                age = source_age_s(track)
                if age is not None:
                    record("source:" + feed, age, now)
    except Exception:  # noqa: BLE001 - measuring must never disturb the observer
        pass


@router.get("")
async def get_latency(_=Depends(require_role("admin", "superadmin"))):
    return summary()
