"""Live view of what moves on this gateway's local Zenoh router: rates, busiest feeds, how many distinct keys, and a payload inspector.

Fed by the same `**` subscription as the Topics page (`topics._observe` calls `record`), so it sees exactly what the local router carries and costs no
second subscription. Everything is in memory and bounded: 300 one-second buckets, 300 recent events, a capped set of keys seen in the last 24 hours.
Nothing is written to disk. Restart the admin container and it starts empty.

Privacy: payloads are kept and shown only for keys that carry published data. Raw ingress (`/raw/`), control (`/ctl/`), reports (`/_meta/`), history and
admin-space (`@`) keys are counted but their payload is never stored, because raw frames can still hold what the published tracks have lost (a radar
frame holds the radar's position, see radar_privacy.py). The inspector is for admins only.
"""

from __future__ import annotations

import re
import threading
import time
from collections import Counter, deque

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import latency, peers
from .db import SessionLocal, get_db
from .deps import require_role
from .models import FlowHour, TopicRegistration

router = APIRouter(prefix="/api/flow", tags=["flow"])

WINDOW_S = 300
EVENTS_MAX = 300
PAYLOAD_MAX = 4096
KEYS_MAX = 100_000
KEY_TTL_S = 24 * 3600
GROUP_SEGMENTS = 5          # <slot>/efdi/<domain>/<source>/<modality>: one "feed"
_NO_PAYLOAD = ("raw", "ctl", "_meta", "_history", "_backfill", "_lease")

_lock = threading.Lock()
_events: deque = deque(maxlen=EVENTS_MAX)
_buckets: deque = deque()                 # [second, events, bytes, Counter(group -> events), Counter(group -> bytes), Counter(edge -> events), Counter(edge -> bytes)]
_keys: dict[str, float] = {}              # key -> last seen
_first_seen: dict[str, float] = {}        # key -> first seen within the TTL
_seq = 0
_started = time.time()
_keys_capped = False
_last_prune = 0.0
_edge_roots: list[str] = []                 # namespaces of the edge routers this gateway lists (set from the Router settings page list)
_edge_last: dict[str, float] = {}
_hour_acc: dict[tuple[str, int], list] = {}      # (feed, hour start) -> [messages, bytes, peak bytes in one second]; flushed to flow_hours every minute
HOUR_FEEDS_MAX = 2000
KEY_TOP = 5                                      # topics shown per feed


def inspectable(key: str) -> bool:
    """True when the payload of this key may be stored and shown: published data only, never raw ingress, control, reports or admin space."""
    parts = key.split("/")
    return not any(p.startswith("@") or p in _NO_PAYLOAD for p in parts)


def set_edge_roots(roots: list[str]) -> None:
    """The edge routers to attribute traffic to: a key under `<namespace>/` came up from that edge (edge routers are send-only, so everything under their
    namespace on this router was sent by them). Longest first, so a namespace that is a prefix of another does not take its traffic."""
    global _edge_roots
    new = sorted({r.strip("/") for r in roots if r and r.strip("/")}, key=len, reverse=True)
    if new != _edge_roots:
        _edge_roots = new


def edge_of(key: str) -> str | None:
    for root in _edge_roots:
        if key.startswith(root + "/"):
            return root
    return None


def group_of(key: str) -> str:
    return "/".join(key.split("/")[:GROUP_SEGMENTS])


def fmt_of(payload: bytes, encoding: str = "") -> str:
    if payload[:4] == b"\x00\x00\x00\x01" or payload[:3] == b"\x00\x00\x01":
        return "video?"                    # an Annex B start code: H.264/H.265 NAL units (the two cannot be told apart from the start code alone)
    if payload[:2] == b"\xff\xd8":
        return "jpeg"
    if payload[4:8] == b"ftyp" or "video" in encoding.lower():
        return "video"
    head = payload[:1]
    if head in (b"{", b"["):
        return "json"
    if "json" in encoding:
        return "json"
    if payload and all(32 <= b < 127 or b in (9, 10, 13) for b in payload[:64]):
        return "text"
    return "binary"


def _payload_bytes(payload) -> bytes:
    for name in ("to_bytes",):
        fn = getattr(payload, name, None)
        if fn:
            return bytes(fn())
    return bytes(payload)


def record(key: str, nbytes: int, encoding: str = "", payload=None, now: float | None = None, timestamp=None) -> None:
    """Count one sample. `payload` is a zero-argument function that returns the bytes (called only for an inspectable key).
    `timestamp` is the sample's Zenoh timestamp, when the publishing router stamped one (feeds the fabric latency stage)."""
    global _seq, _keys_capped
    now = time.time() if now is None else now
    second = int(now)
    group = group_of(key)
    if payload is not None and "/_meta/latency/" in key:
        try:
            latency.remote(key, payload(), now)         # another process's stage report: take it, do not count it as traffic
        except Exception:  # noqa: BLE001
            pass
        return
    if payload is not None and "/_meta/relay/peers" in key:
        try:
            peers.remote(payload(), now)                # the relay-bridge's per-peer report: take it, do not count it as traffic
        except Exception:  # noqa: BLE001
            pass
        return
    data = b""
    if payload is not None and inspectable(key):
        try:
            data = payload()[:PAYLOAD_MAX]
        except Exception:  # noqa: BLE001 - a payload that cannot be read is still counted
            data = b""
    latency.observe_sample(group, now, timestamp, data or None)
    with _lock:
        _seq += 1
        if not _buckets or _buckets[-1][0] != second:
            _buckets.append([second, 0, 0, Counter(), Counter(), Counter(), Counter(), Counter()])
            while _buckets and _buckets[0][0] < second - WINDOW_S:
                _buckets.popleft()
        bucket = _buckets[-1]
        bucket[1] += 1
        bucket[2] += nbytes
        bucket[3][group] += 1
        bucket[4][group] += nbytes
        if len(bucket[7]) < 500 or key in bucket[7]:
            bucket[7][key] += nbytes                    # per topic, bounded per second
        slot = (group, second - second % 3600)
        acc = _hour_acc.get(slot)
        if acc is None and len(_hour_acc) < HOUR_FEEDS_MAX:
            acc = _hour_acc[slot] = [0, 0, 0]
        if acc is not None:
            acc[0] += 1
            acc[1] += nbytes
            acc[2] = max(acc[2], bucket[4][group])
        edge = edge_of(key)
        if edge:
            bucket[5][edge] += 1
            bucket[6][edge] += nbytes
            _edge_last[edge] = now
        _events.append({"seq": _seq, "ts": now, "key": key, "bytes": nbytes, "fmt": fmt_of(data, encoding) if data else ("hidden" if not inspectable(key) else "unknown"),
                        "payload": data if data else None})
        if key not in _keys and len(_keys) >= KEYS_MAX:
            _prune_keys(now)
            if len(_keys) >= KEYS_MAX:
                _keys_capped = True
                return
        _first_seen.setdefault(key, now)
        _keys[key] = now


def _prune_keys(now: float) -> None:
    for key in [k for k, seen in _keys.items() if now - seen > KEY_TTL_S]:
        del _keys[key]
        _first_seen.pop(key, None)


def summary(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    second = int(now)
    with _lock:
        by_second = {b[0]: b for b in _buckets}
        ev60 = [by_second[s][1] if s in by_second else 0 for s in range(second - 59, second + 1)]
        by60 = [by_second[s][2] if s in by_second else 0 for s in range(second - 59, second + 1)]
        ev300 = [sum(by_second[s][1] for s in range(a, a + 5) if s in by_second) for a in range(second - 299, second + 1, 5)]
        by300 = [sum(by_second[s][2] for s in range(a, a + 5) if s in by_second) for a in range(second - 299, second + 1, 5)]
        groups_e, groups_b = Counter(), Counter()
        edges_e, edges_b = Counter(), Counter()
        for b in _buckets:
            groups_e.update(b[3])
            groups_b.update(b[4])
            edges_e.update(b[5])
            edges_b.update(b[6])
        edges = [{"edge": root, "events": edges_e[root], "bytes": edges_b[root], "last_seen": _edge_last.get(root),
                  "events_per_5s_300": [sum(by_second[x][5][root] for x in range(a, a + 5) if x in by_second) for a in range(second - 299, second + 1, 5)]}
                 for root in sorted(_edge_roots)]
        global _last_prune
        if now - _last_prune > 300:
            _last_prune = now
            _prune_keys(now)
        new_hour = sum(1 for k, t in _first_seen.items() if now - t < 3600 and k in _keys)
        return {
            "now": now, "since": _started, "events_per_s_60": ev60, "bytes_per_s_60": by60, "events_per_5s_300": ev300, "bytes_per_5s_300": by300,
            "events_5m": sum(ev300), "bytes_5m": sum(by300),
            "groups": [{"group": g, "events": n, "bytes": groups_b[g]} for g, n in groups_e.most_common(15)],
            "edges": edges,
            "distinct_keys_24h": len(_keys), "new_keys_last_hour": new_hour, "keys_capped": _keys_capped,
            "seq": _seq,
        }


def recent(after: int = 0, limit: int = 100) -> list[dict]:
    with _lock:
        rows = [e for e in _events if e["seq"] > after]
    rows = rows[-limit:]
    return [{k: e[k] for k in ("seq", "ts", "key", "bytes", "fmt")} | {"inspectable": e["payload"] is not None} for e in rows]


def one(seq: int) -> dict | None:
    with _lock:
        event = next((e for e in _events if e["seq"] == seq), None)
    if event is None:
        return None
    data = event["payload"]
    return {"seq": seq, "ts": event["ts"], "key": event["key"], "bytes": event["bytes"], "fmt": event["fmt"], "inspectable": data is not None,
            "text": None if data is None else data.decode("utf-8", "replace"), "hex": None if data is None else data.hex(), "truncated": data is not None and event["bytes"] > len(data)}


def history_series(rows: list, now: float, hours: int, limit_feeds: int = 40) -> dict:
    """Hourly messages per feed from the stored hourly rows (FeedHour): the long view the in-memory window cannot give. Missing hours are zero."""
    from datetime import datetime, timedelta, timezone
    current = datetime.fromtimestamp(now, timezone.utc).replace(minute=0, second=0, microsecond=0)
    starts = [current - timedelta(hours=i) for i in range(hours - 1, -1, -1)]
    index = {t: i for i, t in enumerate(starts)}
    series: dict[str, list[int]] = {}
    for r in rows:
        i = index.get(r.hour_start.replace(tzinfo=timezone.utc))
        if i is not None:
            series.setdefault(r.feed, [0] * hours)[i] += r.frames or 0
    top = sorted(series, key=lambda f: -sum(series[f]))[:limit_feeds]
    return {"hours": [t.isoformat() for t in starts], "feeds": {f: series[f] for f in sorted(top)}}


def live_keys(now: float | None = None) -> list[str]:
    """Every key this gateway's router carried in the last 24 h (what the Topics observer saw): the sample a dry run is judged against."""
    now = time.time() if now is None else now
    with _lock:
        return [k for k, seen in _keys.items() if now - seen <= KEY_TTL_S]


def key_matches(pattern: str, key: str) -> bool:
    """Zenoh's match of a key expression with one key: `*` is one segment, `**` any number, `$*` any part of a segment. No wildcard matches a
    segment that starts with `@`: that one must be written out."""
    p, k = pattern.split("/"), key.split("/")

    def segment(want: str, have: str) -> bool:
        if want == have:
            return True
        if have.startswith("@"):
            return False
        return want == "*" or ("$*" in want and re.fullmatch(".*".join(map(re.escape, want.split("$*"))), have) is not None)

    def go(i: int, j: int) -> bool:
        if i == len(p):
            return j == len(k)
        if p[i] == "**":
            return any(go(i + 1, n) for n in range(j, len(k) + 1) if not any(s.startswith("@") for s in k[j:n]))
        return j < len(k) and segment(p[i], k[j]) and go(i + 1, j + 1)

    return go(0, 0)


@router.get("/summary")
async def get_summary(_=Depends(require_role("admin", "superadmin"))):
    from .fleet_inventory import edge_targets
    set_edge_roots(edge_targets())
    return summary()


@router.get("/history")
async def get_history(hours: int = Query(24, ge=1, le=336), db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    from datetime import datetime, timedelta, timezone
    from .models import FeedHour
    now = time.time()
    since = datetime.fromtimestamp(now, timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours - 1)
    rows = list((await db.execute(select(FeedHour).where(FeedHour.hour_start >= since))).scalars())
    return history_series(rows, now, hours)


@router.get("/events")
async def get_events(after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=EVENTS_MAX), db: AsyncSession = Depends(get_db),
                     _=Depends(require_role("admin", "superadmin"))):
    patterns = [r.key_expr for r in (await db.execute(select(TopicRegistration))).scalars()]
    rows = recent(after, limit)
    for row in rows:
        row["registered"] = any(key_matches(p, row["key"]) for p in patterns)
    return {"events": rows, "registrations": len(patterns)}


@router.get("/events/{seq}")
async def get_event(seq: int, _=Depends(require_role("admin", "superadmin"))):
    event = one(seq)
    if event is None:
        raise HTTPException(status_code=404, detail="that event is no longer held (only the last 300 are kept)")
    return event


def bandwidth(window_s: int = 60, now: float | None = None) -> dict:
    """Per feed over the last `window_s` seconds: messages per second, kilobits per second on average and at the busiest second, and the busiest topics.
    Sizes are the payload bytes Zenoh carried for the sample (no TCP/TLS/Zenoh framing: add about 10-20 % for the wire)."""
    now = time.time() if now is None else now
    second = int(now)
    window_s = max(1, min(int(window_s), WINDOW_S))
    msgs, size, peak, keys = Counter(), Counter(), Counter(), {}
    total_peak = 0
    with _lock:
        for b in _buckets:
            if b[0] <= second - window_s:
                continue
            total_peak = max(total_peak, b[2])
            for group, n in b[3].items():
                msgs[group] += n
            for group, n in b[4].items():
                size[group] += n
                peak[group] = max(peak[group], n)
            for key, n in b[7].items():
                keys.setdefault(group_of(key), Counter())[key] += n
    feeds = [{"feed": g, "msgs_s": round(msgs[g] / window_s, 2), "kbit_s": round(size[g] * 8 / 1000 / window_s, 2), "peak_kbit_s": round(peak[g] * 8 / 1000, 2),
              "topics": [{"key": k, "kbit_s": round(n * 8 / 1000 / window_s, 2)} for k, n in keys.get(g, Counter()).most_common(KEY_TOP)]}
             for g in sorted(msgs, key=lambda g: -size[g])]
    return {"window_s": window_s, "feeds": feeds,
            "total": {"msgs_s": round(sum(msgs.values()) / window_s, 2), "kbit_s": round(sum(size.values()) * 8 / 1000 / window_s, 2), "peak_kbit_s": round(total_peak * 8 / 1000, 2)}}


async def flush_hours() -> int:
    """Add what was counted since the last call to the hourly rows (flow_hours); a feed's peak keeps its highest second of the hour. Returns rows written."""
    from datetime import datetime, timezone
    with _lock:
        pending = {k: v for k, v in _hour_acc.items()}
        _hour_acc.clear()
    if not pending:
        return 0
    async with SessionLocal() as db:
        for (feed, hour), (count, size, peak) in pending.items():
            start = datetime.fromtimestamp(hour, timezone.utc)
            row = await db.get(FlowHour, (feed[:128], start))
            if row is None:
                row = FlowHour(feed=feed[:128], hour_start=start, msgs=0, bytes=0, peak_bytes_s=0)
                db.add(row)
            row.msgs = (row.msgs or 0) + count
            row.bytes = (row.bytes or 0) + size
            row.peak_bytes_s = max(row.peak_bytes_s or 0, peak)
        await db.commit()
    return len(pending)


async def run_flush(every_s: int = 60) -> None:
    import asyncio
    while True:
        await asyncio.sleep(every_s)
        try:
            await flush_hours()
        except Exception as exc:  # noqa: BLE001 - a failed flush loses at most one minute of counts
            print("flow: hourly flush failed: {}".format(type(exc).__name__), flush=True)


def requirements(rows: list, hours: int, now: float | None = None) -> dict:
    """What the network has to carry, from the stored hourly rows: per feed the average, the busiest hour's average and the busiest second (kilobits per second),
    and the total with the sum of the busiest seconds as a worst case. Payload bytes only; add 10-20 % for framing."""
    per: dict[str, dict] = {}
    for r in rows:
        f = per.setdefault(r.feed, {"feed": r.feed, "msgs": 0, "bytes": 0, "hours": 0, "busiest_hour_bytes": 0, "peak_bytes_s": 0})
        f["msgs"] += r.msgs or 0
        f["bytes"] += r.bytes or 0
        f["hours"] += 1
        f["busiest_hour_bytes"] = max(f["busiest_hour_bytes"], r.bytes or 0)
        f["peak_bytes_s"] = max(f["peak_bytes_s"], r.peak_bytes_s or 0)
    span = max(1, hours) * 3600
    first = min((r.hour_start.timestamp() for r in rows if getattr(r, "hour_start", None) is not None), default=None)
    if first is not None:                      # young data: average over the time that was actually recorded, not the whole look-back
        span = min(span, max(3600.0, (time.time() if now is None else now) - first))
    feeds = [{"feed": f["feed"], "msgs_s": round(f["msgs"] / span, 3), "avg_kbit_s": round(f["bytes"] * 8 / 1000 / span, 3),
              "busiest_hour_kbit_s": round(f["busiest_hour_bytes"] * 8 / 1000 / 3600, 3), "peak_kbit_s": round(f["peak_bytes_s"] * 8 / 1000, 2),
              "gb_per_day": round(f["bytes"] / span * 86400 / 1e9, 4)}
             for f in sorted(per.values(), key=lambda f: -f["bytes"])]
    return {"hours": hours, "feeds": feeds,
            "total": {"avg_kbit_s": round(sum(f["avg_kbit_s"] for f in feeds), 2), "busiest_hour_kbit_s": round(sum(f["busiest_hour_kbit_s"] for f in feeds), 2),
                      "sum_of_peaks_kbit_s": round(sum(f["peak_kbit_s"] for f in feeds), 2), "gb_per_day": round(sum(f["gb_per_day"] for f in feeds), 3)}}


@router.get("/bandwidth")
async def get_bandwidth(window: int = Query(60, ge=1, le=WINDOW_S), _=Depends(require_role("admin", "superadmin"))):
    return bandwidth(window)


@router.get("/requirements")
async def get_requirements(hours: int = Query(24, ge=1, le=720), db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    from datetime import datetime, timedelta, timezone
    since = datetime.fromtimestamp(time.time(), timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours - 1)
    rows = list((await db.execute(select(FlowHour).where(FlowHour.hour_start >= since))).scalars())
    return requirements(rows, hours)
