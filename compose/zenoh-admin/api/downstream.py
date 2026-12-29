"""What hangs off a router on the topology map: the C2 systems the gateway talks to (TAK Server, SitaWare) with their push/pull
traffic, and the UDP streams an edge router receives (cot / nvg / asterix / json). Both are display-only facts held on this pod:
the C2 side comes from the host control agent and the per-process counters in the stats directory, the edge side from a small
unsigned report the edge bridge publishes on `<root>/_meta/streams` (the edge has no router CA to sign with).
"""

from __future__ import annotations

import ipaddress
import json
import re
import time

from .control import _control
from .data_stats import _read_snapshots

_STREAMS: dict[str, dict] = {}            # edge router zid -> latest report, with the rate computed against the previous one
_STREAMS_MAX = 64                         # routers remembered, so a flood of forged reports cannot grow this
_REPORT_MAX_BYTES = 16384
_LABELS = {"asterix", "cot", "nvg", "json", "unknown"}
_ZID = re.compile(r"[0-9a-f]{2,32}")
_STALE_S = 120

_C2_RATE: dict[str, list[tuple[float, int, int]]] = {}      # c2 kind -> recent (time, bytes pushed, bytes pulled) reads
RATE_WINDOW_S = 150      # the services write their counters to disk every 30 s: a rate between two reads a few seconds apart would be 0 most of the time
_C2_PREFIX = {"tak": ("egress-c2-tak-push-", "c2-tak-pull-"), "sitaware": ("egress-c2-sitaware-push-", "c2-sitaware-nvg-pull-")}
_C2_TITLE = {"tak": "TAK Server", "sitaware": "SitaWare"}


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def handle_streams_sample(sample) -> None:
    """Zenoh callback for `**/_meta/streams`: validate the report and keep it, with a per-stream rate against the previous report."""
    payload = bytes(sample.payload)
    if len(payload) > _REPORT_MAX_BYTES:
        return
    try:
        report = json.loads(payload.decode())
    except (ValueError, UnicodeDecodeError):
        return
    zid = report.get("router_zid") if isinstance(report, dict) else None
    if not isinstance(zid, str) or not _ZID.fullmatch(zid) or not isinstance(report.get("streams"), list):
        return
    now = time.time()
    previous = _STREAMS.get(zid)
    streams = []
    for item in report["streams"][:32]:
        if not isinstance(item, dict) or item.get("label") not in _LABELS:
            continue
        try:
            source = str(ipaddress.ip_address(item.get("source")))
        except ValueError:
            continue
        entry = {"label": item["label"], "source": source, "datagrams": _count(item.get("datagrams")), "bytes": _count(item.get("bytes")), "bytes_per_s": 0.0}
        if previous and now > previous["at"]:
            before = next((old for old in previous["streams"] if (old["label"], old["source"]) == (entry["label"], source)), None)
            if before and entry["bytes"] >= before["bytes"]:
                entry["bytes_per_s"] = (entry["bytes"] - before["bytes"]) / (now - previous["at"])
        streams.append(entry)
    if zid not in _STREAMS and len(_STREAMS) >= _STREAMS_MAX:
        return
    port = report.get("port")
    _STREAMS[zid] = {"at": now, "port": port if isinstance(port, int) and 0 < port < 65536 else None, "streams": streams}


def listen_to(session, roots, known: set) -> None:
    """Subscribe each listed edge router's report by its own key; `known` holds the ones this session already asked for. An edge accepts only a
    subscription inside its own root, so the map's `**/_meta/streams` never reaches it and without this no report would come."""
    for root in sorted(set(roots) - known):
        session.declare_subscriber(f"{root}/_meta/streams", lambda sample: None)      # the map's wide subscription handles the sample
        known.add(root)


def edge_streams(zid: str | None) -> dict | None:
    """The latest stream report of the edge router with this Zenoh ID; `age_s` lets the page grey out a stream that went quiet."""
    report = _STREAMS.get(zid or "")
    if report is None:
        return None
    age = time.time() - report["at"]
    receiving = age < _STALE_S and any(item["bytes_per_s"] > 0 for item in report["streams"])
    return {"port": report["port"], "age_s": round(age, 1), "active": receiving, "reporting": age < _STALE_S,
            "streams": [dict(item, bytes_per_s=item["bytes_per_s"] if age < _STALE_S else 0.0) for item in report["streams"]]}


def _totals(snapshots: dict[str, dict], prefix: str, field: str) -> tuple[int, int]:
    frames = bytes_ = 0
    for key, data in snapshots.items():
        if key.startswith(prefix):
            frames += _count(data.get("frames_" + field))
            bytes_ += _count(data.get("bytes_" + field))
    return frames, bytes_


def _rate(current: int, old: int, elapsed: float) -> float:
    return max(0.0, (current - old) / elapsed) if elapsed > 0 else 0.0


def window_rates(history: list[tuple[float, int, int]], now: float, pushed: int, pulled: int, window_s: float = RATE_WINDOW_S) -> tuple[float, float]:
    """(push, pull) bytes per second against the oldest read still inside the window, and the history is updated in place (a counter that went down starts
    the window again). One read has no rate yet, so 0."""
    if history and (pushed < history[-1][1] or pulled < history[-1][2]):
        history.clear()                      # a service restarted: its counter began again
    history.append((now, pushed, pulled))
    while len(history) > 1 and now - history[0][0] > window_s:
        history.pop(0)
    old = history[0]
    elapsed = now - old[0]
    return _rate(pushed, old[1], elapsed), _rate(pulled, old[2], elapsed)


def c2_nodes() -> list[dict]:
    """One node per C2 system the control agent reports, with push (EFDI → C2) and pull (C2 → EFDI) counters and a rate since the last read."""
    try:
        targets = _control("/v1/c2").get("targets") or []
    except Exception:
        return []
    snapshots = _read_snapshots()
    now = time.time()
    nodes = []
    for target in targets:
        kind = target.get("kind")
        if kind not in _C2_TITLE:
            continue
        push_prefix, pull_prefix = _C2_PREFIX[kind]
        push_frames, push_bytes = _totals(snapshots, push_prefix, "out")
        pull_frames, pull_bytes = _totals(snapshots, pull_prefix, "in")
        push_rate, pull_rate = window_rates(_C2_RATE.setdefault(kind, []), now, push_bytes, pull_bytes)
        services = [item for item in target.get("services", []) if isinstance(item, dict)]
        running = any(item.get("running") for item in services)
        nodes.append({
            "namespace": f"c2:{kind}",
            "router_zid": None,
            "parent_namespace": None,
            "role": "c2",
            "children": [],
            "healthy": running,
            "online": running,
            "last_seen_seconds": 0,
            "neighbors": [],
            "config_fields": None,
            "reported": False,
            "layer": "c2",
            "host": target.get("host") or _C2_TITLE[kind],
            "config_status": None,
            "config_status_version": None,
            "config_status_at": None,
            "c2": {
                "kind": kind,
                "title": _C2_TITLE[kind],
                "services": [{"name": str(item.get("name")), "direction": item.get("direction"), "running": bool(item.get("running"))} for item in services],
                "push": {"frames": push_frames, "bytes": push_bytes, "bytes_per_s": push_rate},
                "pull": {"frames": pull_frames, "bytes": pull_bytes, "bytes_per_s": pull_rate},
            },
        })
    return nodes
