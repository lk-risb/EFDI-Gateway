"""How much data the gateway moves and writes, kept per hour so the need from the ISP and from storage can be read off a timeframe.

Three sources are sampled once a minute and the differences are added into the current UTC hour:
  payload  the cumulative counters of the protocol processes (data_stats): what EFDI received and published, without TLS/TCP/VPN overhead
  network  the host's network cards (/proc/net/dev), loopback and container-internal interfaces left out: closest to what the ISP carries
  disk     sectors written to the physical disks (/proc/diskstats)
  feeds    per feed (one data_stats key) messages and bytes per hour, judged against that feed's own usual rate: LOW, HIGH or SILENT show up
Counters that go down (a process restarted, a card reset) count from zero again; the first sample after a start only sets the baseline.
"""

import asyncio
import re
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from .data_stats import _read_snapshots
from .db import SessionLocal
from .deps import require_role
from .models import DataVolumeHour, FeedHour

router = APIRouter(prefix="/api/data-volume", tags=["data-volume"])

SAMPLE_S = 60
_SKIP_NIC = ("lo", "veth", "docker", "br-", "virbr", "tap")
_DISK = re.compile(r"^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")


class Deltas:
    """Turns cumulative per-key counters into increments. First sight of a key is a baseline; a drop means a restart."""

    def __init__(self):
        self._last: dict[str, int] = {}

    def add(self, values: dict[str, int]) -> int:
        total = 0
        for key, now in values.items():
            before = self._last.get(key)
            if before is not None:
                total += now - before if now >= before else now
            self._last[key] = now
        return total


def read_nics(text: str) -> dict[str, tuple[int, int]]:
    out = {}
    for line in text.splitlines()[2:]:
        name, _, rest = line.partition(":")
        fields = rest.split()
        if len(fields) >= 9 and not name.strip().startswith(_SKIP_NIC):
            out[name.strip()] = (int(fields[0]), int(fields[8]))
    return out


def read_disks(text: str) -> dict[str, int]:
    out = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 10 and _DISK.match(f[2]):
            out[f[2]] = int(f[9]) * 512
    return out


class Sampler:
    def __init__(self):
        self.payload_in, self.payload_out = Deltas(), Deltas()
        self.rx, self.tx, self.disk = Deltas(), Deltas(), Deltas()

    def sample(self, snapshots: dict, nics: dict, disks: dict) -> dict[str, int]:
        egress = {k: v for k, v in snapshots.items() if k.startswith("egress-")}
        ingress = {k: v for k, v in snapshots.items() if k not in egress}
        # A restarted process writes a new "since": count its file as a new key so its counter is a fresh baseline.
        return {
            "payload_in": self.payload_in.add({"{}@{}".format(k, v.get("since")): int(v.get("bytes_in", 0)) for k, v in ingress.items()}),
            "payload_out": self.payload_out.add({"{}@{}".format(k, v.get("since")): int(v.get("bytes_out", 0)) for k, v in egress.items()}),
            "nic_rx": self.rx.add({k: v[0] for k, v in nics.items()}),
            "nic_tx": self.tx.add({k: v[1] for k, v in nics.items()}),
            "disk_written": self.disk.add(disks),
        }


class FeedSampler:
    """Per-feed message and byte increments from the data_stats snapshots; a restarted feed (new "since") starts a new baseline."""

    def __init__(self):
        self._frames: dict[str, Deltas] = {}
        self._bytes: dict[str, Deltas] = {}

    def sample(self, snapshots: dict) -> dict[str, tuple[int, int]]:
        out = {}
        for feed, v in snapshots.items():
            key = "{}@{}".format(feed, v.get("since"))
            frames = self._frames.setdefault(feed, Deltas()).add({key: int(v.get("frames_in", 0)) + int(v.get("frames_out", 0))})
            size = self._bytes.setdefault(feed, Deltas()).add({key: int(v.get("bytes_in", 0)) + int(v.get("bytes_out", 0))})
            if frames or size:
                out[feed] = (frames, size)
        return out


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


async def _store(hour: datetime, delta: dict[str, int]) -> None:
    if not any(delta.values()):
        return
    async with SessionLocal() as db:
        row = await db.get(DataVolumeHour, hour)
        if row is None:
            row = DataVolumeHour(hour_start=hour, payload_in=0, payload_out=0, nic_rx=0, nic_tx=0, disk_written=0)
            db.add(row)
        for field, value in delta.items():
            setattr(row, field, (getattr(row, field) or 0) + value)
        await db.commit()


async def _store_feeds(hour: datetime, deltas: dict[str, tuple[int, int]]) -> None:
    if not deltas:
        return
    async with SessionLocal() as db:
        for feed, (frames, size) in deltas.items():
            row = await db.get(FeedHour, (feed[:128], hour))
            if row is None:
                row = FeedHour(feed=feed[:128], hour_start=hour, frames=0, bytes=0)
                db.add(row)
            row.frames = (row.frames or 0) + frames
            row.bytes = (row.bytes or 0) + size
        await db.commit()


async def run_sampler() -> None:
    sampler, feeds = Sampler(), FeedSampler()
    while True:
        try:
            snapshots = _read_snapshots()
            hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
            await _store(hour, sampler.sample(snapshots, read_nics(_read("/proc/net/dev")), read_disks(_read("/proc/diskstats"))))
            await _store_feeds(hour, feeds.sample(snapshots))
        except Exception as exc:  # noqa: BLE001 — a failed sample must not stop the next one
            print("data-volume: sample failed: {}".format(type(exc).__name__), flush=True)
        await asyncio.sleep(SAMPLE_S)


def start_sampler() -> asyncio.Task:
    return asyncio.create_task(run_sampler())


GB = 1e9


def summarize(rows: list[DataVolumeHour], hourly: bool, now: datetime | None = None) -> dict:
    fields = ("payload_in", "payload_out", "nic_rx", "nic_tx", "disk_written")
    totals = {f: sum(getattr(r, f) or 0 for r in rows) for f in fields}
    days: dict[str, dict] = {}
    for r in rows:
        key = r.hour_start.strftime("%Y-%m-%d %H:00" if hourly else "%Y-%m-%d")
        bucket = days.setdefault(key, dict.fromkeys(fields, 0))
        for f in fields:
            bucket[f] += getattr(r, f) or 0
    covered_days = max(len(rows) / 24, 1 / 24)
    peak = max(rows, key=lambda r: (r.nic_rx or 0) + (r.nic_tx or 0), default=None)
    last = rows[-1] if rows else None
    # The current hour is still filling: divide by the minutes that have passed in it, not by 60.
    now = now or datetime.now(timezone.utc)
    minutes = 60.0 if last is None or last.hour_start.replace(tzinfo=timezone.utc) < now.replace(minute=0, second=0, microsecond=0) else max(1.0, (now - last.hour_start).total_seconds() / 60)
    return {
        "latest_hour": None if last is None else {
            "at": last.hour_start.isoformat(),
            "network_mb_per_min": round(((last.nic_rx or 0) + (last.nic_tx or 0)) / 1e6 / minutes, 3),
            "payload_mb_per_min": round(((last.payload_in or 0) + (last.payload_out or 0)) / 1e6 / minutes, 3),
            "disk_mb_per_min": round((last.disk_written or 0) / 1e6 / minutes, 3),
        },
        "series": [{"at": k, **v} for k, v in sorted(days.items())],
        "totals_gb": {f: round(v / GB, 3) for f, v in totals.items()},
        "covered_hours": len(rows),
        "avg_per_day_gb": {f: round(v / GB / covered_days, 3) for f, v in totals.items()},
        "peak_hour": None if peak is None else {
            "at": peak.hour_start.isoformat(),
            "mbit_s": round(((peak.nic_rx or 0) + (peak.nic_tx or 0)) * 8 / 3600 / 1e6, 3),
            "rx_mbit_s": round((peak.nic_rx or 0) * 8 / 3600 / 1e6, 3),
            "tx_mbit_s": round((peak.nic_tx or 0) * 8 / 3600 / 1e6, 3),
        },
    }


LEARN_HOURS = 24      # a feed needs a day of history before it is judged
LOW_BELOW, HIGH_ABOVE = 0.1, 5.0
SILENT_AFTER_MIN = 15


def judge_feed(history: list[int], current: int, minutes_in: float) -> tuple[str, float]:
    """(state, usual messages per hour) for one feed. `history` is the messages of each complete hour from the feed's first hour on, zeros
    included, oldest first. The usual rate is the median of the earlier hours, so one burst or one quiet night does not move it.
    learning: under a day of history; idle: usually nothing; silent: usually busy but nothing this hour or the last; low/high: the last complete hour."""
    if len(history) < LEARN_HOURS:
        return "learning", 0.0
    usual = float(statistics.median(history[:-1]))
    if usual <= 0:
        return "idle", 0.0
    if current == 0 and history[-1] == 0 and minutes_in >= SILENT_AFTER_MIN:
        return "silent", usual
    if history[-1] < usual * LOW_BELOW:
        return "low", usual
    if history[-1] > usual * HIGH_ABOVE:
        return "high", usual
    return "ok", usual


def feed_report(rows: list[FeedHour], now: datetime) -> list[dict]:
    hour = now.replace(minute=0, second=0, microsecond=0)
    by_feed: dict[str, dict[datetime, int]] = {}
    for r in rows:
        by_feed.setdefault(r.feed, {})[r.hour_start.replace(tzinfo=timezone.utc)] = r.frames or 0
    out = []
    for feed, hours in sorted(by_feed.items()):
        first = min(hours)
        n = int((hour - first).total_seconds() // 3600)
        history = [hours.get(first + timedelta(hours=i), 0) for i in range(n)]       # complete hours only
        state, usual = judge_feed(history, hours.get(hour, 0), (now - hour).total_seconds() / 60)
        out.append({"feed": feed, "state": state, "usual_per_hour": round(usual), "last_hour": history[-1] if history else None,
                    "this_hour": hours.get(hour, 0), "hours_seen": len(history)})
    return out


@router.get("")
async def data_volume(days: int = Query(30, ge=1, le=800), _=Depends(require_role("admin", "superadmin", "readonly"))):
    since = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(days=days)
    async with SessionLocal() as db:
        rows = list((await db.execute(select(DataVolumeHour).where(DataVolumeHour.hour_start >= since).order_by(DataVolumeHour.hour_start))).scalars())
        feed_rows = list((await db.execute(select(FeedHour).where(FeedHour.hour_start >= datetime.now(timezone.utc) - timedelta(days=14)))).scalars())
    return {"days": days, **summarize(rows, hourly=days <= 2), "feeds": feed_report(feed_rows, datetime.now(timezone.utc))}
