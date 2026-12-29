"""The relay's out leg: our track views go to partner routers.

One entry per target in $POD_STATE_DIR/integrations/release/out-targets.json (the Release Rules directory the console already mounts):

    {"targets": [{"name": "partners", "key": "from/xx/org/unit/partner-cot/v1", "format": "tak_cot", "ping": "from/xx/org/unit/linkcheck/v1",
                  "site": "efdi-lt", "min_s": 1}]}

Each target has its own Zenoh session, key, format and release name (out-<name>: the Release Rules card holds a source back from one partner and not
another). A format is a function in FORMATS that declares the subscriptions and sends through the target's queue; a new nation with a new format adds
a function there, not a new service. The old single RELAY_OUT / RELAY_OUT_PING / RELAY_OUT_SITE / RELAY_OUT_MIN_S variables still work and make
one target named partner (release name partner). No targets = no out leg: no session, no subscription, no thread.
"""

from __future__ import annotations

import json
import os
import queue
import re
import threading
import time

from namespace_prefix import topic_root
from protocols.vendors.random.output_gate import OutputGate
from protocols.vendors.tak import cot_json

LOCAL_ROOT = topic_root().strip("/")
TARGETS_FILE = "out-targets.json"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


def _drop():
    """Every put of this process is DROP, never BLOCK: a put that blocks inside a Zenoh callback while the router is blocked sending to this client stalls the
    whole session (read from the stacks on 2026-11-12: the in-leg callback, the ping, the out worker and the stats put all sat in `put`, the socket backlog stuck
    at 5 MB). A congested link now loses a sample instead of freezing the relay."""
    import zenoh
    return zenoh.CongestionControl.DROP


class EnvelopeSender:
    """Takes CoT XML and puts it on the out key as a tak_cot envelope; a live update of one uid goes out at most every `min_s`, a delete always.
    The put happens on a worker thread, never inside the Zenoh callback: a callback that blocks on a put while the router is blocked sending to this
    client deadlocks the session (seen 2026-11-12: the relay stopped reading its socket 5 s after start). A full queue drops the new event."""

    def __init__(self, session, key: str, site: str, min_s: float) -> None:
        self.session, self.key, self.site, self.min_s = session, key, site, min_s
        self.sequence, self.last, self.lock = 0, {}, threading.Lock()
        self.queue: queue.Queue = queue.Queue(maxsize=int(os.environ.get("RELAY_OUT_QUEUE", "5000") or 5000))
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self) -> None:
        while True:
            body = self.queue.get()
            try:
                self.session.put(self.key, body, congestion_control=_drop())
            except Exception as exc:                  # a failed put must not end the worker
                print("relay out: put failed: {}".format(exc), flush=True)
            finally:
                self.queue.task_done()

    def send(self, xml: str, synthetic: bool = False) -> None:
        now = time.time()
        with self.lock:
            self.sequence += 1
            seq = self.sequence
            if 'type="t-x-d-d"' not in xml[:400]:
                uid = xml.split('uid="', 1)[-1].split('"', 1)[0]
                if now - self.last.get(uid, 0) < self.min_s:
                    return
                self.last[uid] = now
                if len(self.last) > 50000:
                    self.last = {u: t for u, t in self.last.items() if now - t < 300}
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".{:03d}Z".format(int(now % 1 * 1000))
        body = cot_json.envelope(xml, self.site, seq, stamp, synthetic)
        if body is not None:
            try:
                self.queue.put_nowait(body)
            except queue.Full:
                pass


def out_handler(cot_type, stale_s: float, send, gate: OutputGate | None = None, drawings: set[str] | None = None):
    """One track sample -> CoT events -> `send`. `drawings` holds what one target has drawn as a drawing, over all its subscriptions: a trail comes in
    on another key than its marker. The drawing is the TAK layer's (layers/vendors/tak/tak_layer.py); a peer's own track is never sent back."""
    from layers.vendors.tak import tak_layer as tl
    gate = gate or out_gate("partner")

    def from_a_peer(track) -> bool:
        return bool(track.get("peer")) or str(track.get("_src", "")).startswith("peer-")

    drawings = set() if drawings is None else drawings      # a client removes a drawing only when the delete names that type

    def show(track, _key) -> None:
        kind, lifetime = tl.cot_type_for(track, cot_type, stale_s)
        for xml in tl.shape_cots(track, kind, stale_s=lifetime):
            if 'type="u-d-f"' in xml[:400]:
                drawings.add(tl._uid(track))
            send(xml, bool(track.get("simulated") or track.get("test_target")))

    def remove(track) -> None:
        uid = tl._uid(track)
        for gone in [uid] + [trail for trail in (uid + "-TRAIL",) if trail in drawings]:      # the trail goes with its marker
            send(tl._delete_point_cot(gone, link_type="u-d-f" if gone in drawings else "a-u-G"))
            drawings.discard(gone)

    return gate.handler(show, remove, from_a_peer)


def out_gate(release: str) -> OutputGate:
    """One gate per target. A partner is not told what was merged into a track: the other source may be held back from it."""
    return OutputGate(release, "PARTNER", merged=False)


def targets_path() -> str:
    return os.path.join(os.environ.get("POD_STATE_DIR") or "/tmp", "integrations", "release", TARGETS_FILE)


def load_targets(path: str | None = None) -> list[dict]:
    """The configured out targets: the file, plus the legacy RELAY_OUT variables as one target named partner. A bad entry is skipped (printed), never fatal."""
    found: list[dict] = []
    try:
        with open(path or targets_path(), encoding="utf-8") as handle:
            raw = json.load(handle).get("targets", [])
    except (OSError, ValueError, AttributeError):
        raw = []
    legacy = os.environ.get("RELAY_OUT", "").strip().strip("/")
    if legacy:
        raw = list(raw) + [{"name": "partner", "key": legacy, "ping": os.environ.get("RELAY_OUT_PING", ""), "site": os.environ.get("RELAY_OUT_SITE", ""),
                            "min_s": os.environ.get("RELAY_OUT_MIN_S", ""), "release": "partner"}]
    seen: set[str] = set()
    for entry in raw:
        try:
            name = str(entry["name"]).strip().lower()
            key = str(entry["key"]).strip().strip("/")
            fmt = str(entry.get("format") or "tak_cot")
            if not _NAME.fullmatch(name) or not key or name in seen or fmt not in FORMATS:
                raise ValueError("name, key or format not usable")
            seen.add(name)
            found.append({"name": name, "key": key, "format": fmt, "ping": str(entry.get("ping") or "").strip().strip("/"),
                          "site": str(entry.get("site") or "efdi"), "min_s": float(entry.get("min_s") or 1),
                          "release": str(entry.get("release") or "out-" + name)})
        except (KeyError, ValueError, TypeError) as exc:
            print("relay out: target {!r} skipped: {}".format(entry.get("name") if isinstance(entry, dict) else entry, exc), flush=True)
    return found


def own_keys(targets: list[dict]) -> set[str]:
    """The keys the out leg writes: the in leg never reads them back as a peer. The keys themselves, not from/<country>: other organisations of our
    country publish there."""
    return {k for t in targets for k in (t["key"], t["ping"]) if k}


def start_tak_cot(session, target: dict, subscribe) -> list:
    """Format tak_cot: our track views drawn as CoT (the TAK layer's functions) in tak_cot envelopes (protocols/vendors/tak/cot_json.py, the encoder beside the
    decoder); target["ping"] gets a small linkcheck sample every 60 s. Returns the subscribers."""
    from layers.vendors.tak import tak_layer as tl
    # No feed lease here: a source is under one gateway's root only (Leases), and this reads our own root. One sender would leave out what the others hold.
    sender = EnvelopeSender(session, target["key"], target["site"], target["min_s"])
    gate, drawings = out_gate(target["release"]), set()
    subs = [subscribe(session, "{}/{}".format(LOCAL_ROOT, suffix), out_handler(kind, stale_s, sender.send, gate, drawings)) for suffix, (kind, stale_s) in tl._TOPIC_COT.items()]
    subs += gate.subscribe(session, LOCAL_ROOT, subscribe)
    print("relay out {}: {} track keys -> {}".format(target["name"], len(subs), target["key"]), flush=True)
    if target["ping"]:
        def ping() -> None:
            while True:
                now = time.time()
                body = {"kind": "linkcheck", "from": target["site"], "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".000Z"}
                try:
                    session.put(target["ping"], json.dumps(body).encode(), congestion_control=_drop())
                except Exception as exc:
                    print("relay out {}: ping failed: {}".format(target["name"], exc), flush=True)
                time.sleep(60)
        threading.Thread(target=ping, daemon=True).start()
    return subs


FORMATS = {"tak_cot": start_tak_cot}


def start_all(open_session, subscribe, targets: list[dict]) -> tuple[list, list]:
    """One session per target (a stall on one partner's link never touches another's or the in leg). Returns (subscribers, sessions)."""
    subs, sessions = [], []
    for target in targets:
        session = open_session()
        sessions.append(session)
        subs += FORMATS[target["format"]](session, target, subscribe)
    return subs, sessions
