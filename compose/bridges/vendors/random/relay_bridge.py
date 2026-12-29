#!/usr/bin/env python3
"""relay_bridge.py: what the fabric delivers under a peer's OWN keys -> this pod, apart from our own data. Every kind of data is let through.

A second-hop gateway reads nothing from a peer by itself: the peer publishes under its own key on a swarm router (the Polish test used
`pl/replay/warta/asterix-raw/v1`), the router link delivers it to this pod's router, and no decoder looks at that key. A Zenoh router never copies
data into another namespace on its own, so something has to subscribe and re-publish; the removed backbone_bridge did it (on its own second session)
and nothing did after it was removed on 2026-11-06. This is its replacement. It needs no second session: the router link already carries the data.
(There is no relay layer going OUT: our router already sends this pod's data root upstream over the normal link.)

  RELAY_KEYS     EMPTY = AUTOMATIC (the default, nothing to set): every key that is not ours is a peer, named by its first segment (`pl/...` -> `pl`,
                 at most RELAY_MAX_PEERS, default 64; a peer over the limit is logged and counted). Optional `name=key expression` entries narrow it.
  RELAY_ALIASES  `first-segment=name,...` gives a peer a readable name (a UUID prefix `0f1e...=partner-a`); the name is what the C2 systems show.

  The relay, not the decoders, decides where data goes; no decoder knows about peers. Everything of peer `name` lands under its own topic root
  `<prefix>/peer-<name>`, unchanged, in the place the ordinary service for that kind of data reads:
    ASTERIX frames        raw/asterix/cat<N>      (a decoder process per category, started when the first frame of it arrives)
    a protocol's own bytes  the route's input     (NFFI, FFI, CAP, SAPIENT, STANAG ...: each protocol module's `sniff(data, key, route)` says whether the
                                                   payload is its own, so a new protocol needs no change here; the translator route runs in this process,
                                                   started when the first payload of it arrives)
    CoT / NVG XML         raw/cot/<key>, raw/nvg/<key>  (kept for archive; the `cot` and `nvg` translator routes (their protocol modules' `sniff`) turn them into tagged
                                                   track views. The raw frame is NOT sent on to TAK or SitaWare: it carries no peer tag, so a peer's marker id
                                                   could replace one of ours and no release rule or fusion filter would see it.)
    a finished track       the same key below the peer's root, unchanged (a peer that runs our programs publishes `<domain>/<source>/.../<affiliation>/.../
                                                   tracks/v1`; translated again, a ship became a land marker without its speed; see finished_view, PeerViews)
    JSON                  raw/ingest/<key>        (the generic JSON, GeoJSON and camera-site translators)
    anything else         raw/other/<key>         (kept on the router for archive and replay, counted as undecoded, never dropped)
  A peer that sends something nobody can read yet is therefore visible: `<root>/_meta/relay/peers` carries, per peer, the samples, bytes and kinds,
  and what stayed undecoded (the console shows it). translated-ingest adopts the finished tracks of every `<prefix>/peer-*` root, tagged as the peer's.

Our own radars' input `<root>/raw/asterix/catN` is never written by this bridge: peer frames must not reach our radar-site file, our release rules
or our cross-source merge as if they were ours. The aim is separation (one path per peer), not hold-back: peer tracks go on to TAK and SitaWare.

Never relayed (checked on every sample): anything under our own country prefix in automatic mode (our edge routers), anything under this pod's own root, any peer root (`<prefix>/peer-*`), admin keys (@), a lease token (`_lease` anywhere), `raw`/`ctl`/`_meta`/
`_history`/`_backfill` as the FIRST segment of a peer key, the roots other services already take from the router (the Router settings page's Edge routers, EDGE_RAW_ROOTS,
TRANSLATED_ROOTS, EDGE_TRANSLATES_ROOTS, ASTERIX_ZENOH_UPSTREAM_ROOT: our own edge routers; relaying them again would double their data) plus anything in RELAY_SKIP, and
a payload over 1 MB. When the peer's data comes from a relay router on our side (VPN to VPN), its keys are simply what is listed here.
"""

from __future__ import annotations

import json
import os
import queue
import re
import struct
import sys
import threading
import time

from namespace_prefix import prefix as namespace_prefix, topic_root

LOCAL_ROOT = topic_root().strip("/")
MAX_BYTES = 1_000_000
_NEVER_FIRST = {"raw", "ctl", "_meta", "_history", "_backfill"}
import relay_out  # noqa: E402  the out leg: our tracks to partner routers, one target per entry (relay_out.py)

OUT_TARGETS = relay_out.load_targets()
SKIP_ROOTS = tuple(sorted({r.strip().strip("/") for name in ("EDGE_RAW_ROOTS", "TRANSLATED_ROOTS", "EDGE_TRANSLATES_ROOTS", "ASTERIX_ZENOH_UPSTREAM_ROOT", "RELAY_SKIP")
                           for r in os.environ.get(name, "").split(",") if r.strip().strip("/")}
                          | relay_out.own_keys(OUT_TARGETS)))      # the out leg's own keys are never read back as a peer
PEER = "peer-"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


def split_asterix_datagram(datagram: bytes) -> list[tuple[int, bytes]]:
    """(category, complete frame) for each data block, or ValueError when the payload is not cleanly framed ASTERIX."""
    if not datagram:
        raise ValueError("empty payload")
    frames, offset = [], 0
    while offset < len(datagram):
        if len(datagram) - offset < 3:
            raise ValueError("trailing bytes shorter than an ASTERIX header")
        length = struct.unpack_from(">H", datagram, offset + 1)[0]
        if length < 3 or offset + length > len(datagram):
            raise ValueError("ASTERIX frame length does not fit the payload")
        frames.append((datagram[offset], datagram[offset:offset + length]))
        offset += length
    return frames


def parse_keys(value: str) -> list[tuple[str, str]]:
    """[(name, key expression)] from RELAY_KEYS; name is '' for an archive entry. Empty value = [] = automatic (see run)."""
    out, seen = [], set()
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError("RELAY_KEYS entry {!r}: write it as name=key; the name decides the peer root its decoders read".format(item))
        name, key = item.split("=", 1)
        key = key.strip().strip("/")
        name = name.strip().lower()
        if "@" in key or not key:
            raise ValueError("RELAY_KEYS entry {!r}: empty keys and admin keys (@) are not relayed".format(item))
        if not _NAME.fullmatch(name) or name in seen:
            raise ValueError("RELAY_KEYS entry {!r}: a peer name is lower-case letters, digits and '-', once".format(item))
        seen.add(name)
        out.append((name, key))
    return out


def parse_aliases(value: str) -> dict[str, str]:
    """{first key segment (lower case): peer name} from RELAY_ALIASES; an entry with an unusable name is left out."""
    out = {}
    for item in value.split(","):
        first, _, name = item.partition("=")
        first, name = first.strip().lower(), name.strip().lower()
        if re.fullmatch(r"[^\s/@*$?#]+", first) and _NAME.fullmatch(name):
            out[first] = name
    return out


ALIASES = parse_aliases(os.environ.get("RELAY_ALIASES", ""))


def peer_root(name: str, prefix: str | None = None) -> str:
    """The topic root of one peer, a sibling of this pod's own root: <prefix>/peer-<name>."""
    return "/".join(part for part in ((namespace_prefix() if prefix is None else prefix).strip("/"), PEER + name) if part)


_SNIFFERS: list | None = None


def sniffers() -> list:
    """[(route, sniff function)] for every translator route whose protocol module has `sniff`, found by scanning the routes (no protocol is named here)."""
    global _SNIFFERS
    if _SNIFFERS is None:
        import importlib
        from translator import engine
        found = []
        for route in engine.load_routes().values():
            try:
                module = importlib.import_module(route["protocol"])
            except Exception as exc:  # noqa: BLE001 - one protocol that cannot load must not stop the relay
                print("relay: protocol {} not loaded, its payloads go to raw/other: {}".format(route["protocol"], exc), flush=True)
                continue
            if hasattr(module, "sniff"):
                found.append((route, module.sniff))
        _SNIFFERS = found
    return _SNIFFERS


_DOMAINS = {"air", "land", "sea", "space", "env"}
_SIDES = {"friendly", "hostile", "neutral", "unknown", "civ", "mil"}


def _finished(key: str) -> tuple[str, str]:
    """(view, the key from its domain segment on) of a finished track in our own key layout, or ('', '')."""
    from protocols.vendors.random import track_views
    if track_views.strip_version(key) == key:
        return "", ""
    parts = key.split("/")
    if any(p in _NEVER_FIRST or p == "trackfusion" for p in parts):
        return "", ""
    for i in reversed(range(len(parts))):                # the last one: a peer's own root may hold such a word too (`xx/land/air/...`)
        if parts[i] in _DOMAINS and (parts[i] == "env" or _SIDES.intersection(parts[i + 2:i + 5])):
            return track_views.view_of(key), "/".join(parts[i:])
    return "", ""


def finished_view(key: str) -> str:
    """Which view of a finished track (`<root>/<domain>/<source>/.../<affiliation>/.../tracks/v1`) a peer's key holds: json, sapient, proto or
    asterix; '' for any other key."""
    return _finished(key)[0]


class PeerViews:
    """A peer that runs our programs sends each track in several views. The JSON one is taken; the others only from a peer that sends no JSON (its
    border may let only SAPIENT through), or every track would be drawn twice. SAPIENT is published first, so a new peer's is held back WAIT_S."""

    WAIT_S, FORGET_S = 10.0, 300.0

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.first: dict[str, float] = {}
        self.json: dict[str, float] = {}

    def wanted(self, name: str, view: str) -> bool:
        now = self.clock()
        if view == "json":
            self.json[name] = now
        if view in ("", "json"):
            return True
        return now - self.first.setdefault(name, now) > self.WAIT_S and now - self.json.get(name, -self.FORGET_S - 1) > self.FORGET_S


def _input_topic(route: dict, own: str, key: str) -> str:
    topic = route["input"].format(root=own)
    if topic.endswith("/**"):
        return topic[:-2] + key
    if topic.endswith("/*"):
        return topic[:-1] + key.replace("/", "-")
    return topic


def route_payload(key: str, payload: bytes, name: str, root: str = LOCAL_ROOT, skip: tuple[str, ...] = SKIP_ROOTS, prefix: str | None = None) -> tuple[str, list[tuple[str, bytes]]]:
    """(kind, [(topic, bytes)]) for one peer sample; ('', []) when it must not be relayed. A payload is never refused for being unknown: it goes to
    raw/other. Nothing goes to <root>/raw/asterix/catN."""
    root = root.strip("/")
    key = key.strip("/")
    parts = key.split("/")
    pfx = (namespace_prefix() if prefix is None else prefix).strip("/")
    peer_roots = "{}/{}".format(pfx, PEER) if pfx else PEER
    if (not key or key == root or key.startswith(root + "/") or key.startswith(peer_roots) or "@" in key or parts[0] in _NEVER_FIRST or "_lease" in parts
            or any(not p or p in (".", "..") for p in parts) or len(payload) > MAX_BYTES
            or any(key == r or key.startswith(r + "/") for r in skip)):
        return "", []
    if "trackfusion" in parts:       # a peer's merge results: its notices would hide our tracks, its merged tracks are copies of what it also sends
        return "", []
    own = peer_root(name, pfx)
    view, layout = _finished(key)
    if view == "json":
        return "view", [("{}/{}".format(own, layout), payload)]
    try:
        frames = split_asterix_datagram(payload)
    except ValueError:
        frames = None
    if frames:
        return "asterix", [("{}/raw/asterix/cat{}".format(own, category), frame) for category, frame in frames]
    for route, sniff in sniffers():
        taken = sniff(payload, key, route)
        if taken is not None:
            return route["name"], [(_input_topic(route, own, key), taken)]
    from protocols.vendors.random import edge_raw
    xml = edge_raw.classify(payload)
    if xml:
        return xml, [("{}/raw/{}/{}".format(own, xml, key), payload)]
    if payload.lstrip()[:1] in (b"{", b"["):
        return "json", [("{}/raw/ingest/{}".format(own, key), payload)]
    return "other", [("{}/raw/other/{}".format(own, key), payload)]


def destinations(key: str, payload: bytes, name: str, root: str = LOCAL_ROOT, skip: tuple[str, ...] = SKIP_ROOTS, prefix: str | None = None) -> list[tuple[str, bytes]]:
    """Where one peer sample goes (see route_payload), or [] when it must not be relayed."""
    return route_payload(key, payload, name, root, skip, prefix)[1]


MAX_PEERS = int(os.environ.get("RELAY_MAX_PEERS", "64") or 64)


def auto_name(key: str, prefix: str | None = None, aliases: dict[str, str] | None = None) -> str:
    """Automatic mode: the peer a key belongs to, made into a safe name. Under from/ every organisation publishes from/<country>/<org>/
    (2026-12-10: we under from/<our data root prefix>/, another organisation of our country under from/<country>/<org>/): the peer is "<country>-<org>", so the same
    org name in two countries stays two peers; an older from/<name>/ key (no two-letter country) names <name>. Outside from/ it is the
    first segment. A RouterIN gives each of our other forces <our prefix>/routerin<N>/<name>/, or
    <our prefix>/forces/<name>/ when it is connected to several nodes: the peer is <name>. '' = not a peer key: our own
    from/<prefix>/, and other keys inside our own country prefix (our edge routers' roots, what we share with a force: routerin<N>/share/)."""
    ours_path = (namespace_prefix() if prefix is None else prefix).strip("/")
    ours = ours_path.split("/", 1)[0]
    parts = key.strip("/").split("/")
    if parts[0] == "from" and len(parts) > 2:
        if "/".join(parts[1:]).startswith(ours_path + "/"):
            return ""                                                           # our own share (from/<our prefix>/...)
        country = parts[1]
        if re.fullmatch(r"[a-z]{2}", country) and len(parts) > 3:
            first = f"{country}-{parts[2]}"                                     # from/<country>/<org>/...
        elif country == ours:
            return ""                                                           # older keys of ours (from/<country>/partner-cot/...)
        else:
            first = country                                                     # older from/<name>/...
    elif parts[0] == ours:
        force = re.fullmatch(re.escape(ours_path) + r"/(?:routerin\d+|forces)/([^/]+)/.+", key.strip("/"))
        if not force or force[1] == "share" or force[1] in _NEVER_FIRST:
            return ""
        first = force[1]
    else:
        first = parts[0]
    alias = (ALIASES if aliases is None else aliases).get(first.lower())
    name = alias or re.sub(r"[^a-z0-9-]+", "-", first.lower()).strip("-")[:31]
    return name or ""


JSON_ROUTES = ("generic_json", "geojson", "camera_sites")      # translator routes that read raw/ingest/**; run for a peer once it sends JSON
STATS_KEY = "{}/_meta/relay/peers"


class Peers:
    """Per peer, lazily: the translator routes it needs (in this process) and the ASTERIX decoders (separate processes, because only the environment
    makes them the peer's, which keeps a peer radar's site out of our own site file). Nothing is started for a key until data of that kind arrives, so noise
    on the router costs nothing. `watch()` restarts a decoder process that died. The relay owns the whole path."""

    def __init__(self, session=None, compose_dir: str | None = None) -> None:
        self.session = session
        self.compose_dir = compose_dir or os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        self.children: dict[str, dict] = {}       # name -> {service: process}
        self.commands: dict[str, dict] = {}       # name -> {service: argv}
        self.runners: dict[str, dict] = {}        # name -> {route name: RouteRunner}
        self.stats: dict[str, dict] = {}
        self.refused: dict[str, int] = {}
        self.lock = threading.Lock()
        self._cat_routes: set[str] | None = None

    def _spawn(self, name: str, service: str, argv: list[str]):
        import subprocess
        state = os.path.join(os.environ.get("POD_STATE_DIR", "."), "peers", name)
        os.makedirs(state, exist_ok=True)
        env = dict(os.environ, PARTNER_NAMESPACE=PEER + name, POD_STATE_DIR=state)
        log = open(os.path.join(state, service + ".log"), "ab")
        return subprocess.Popen(argv, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=self.compose_dir)

    def admit(self, name: str) -> bool:
        """Count the peer in; False (logged once, counted) when there are already MAX_PEERS."""
        with self.lock:
            if name in self.stats:
                return True
            if len(self.stats) >= MAX_PEERS:
                if name not in self.refused:
                    print("relay: peer {} refused, {} peers already (RELAY_MAX_PEERS)".format(name, MAX_PEERS), flush=True)
                self.refused[name] = self.refused.get(name, 0) + 1
                return False
            self.stats[name] = {"samples": 0, "bytes": 0, "kinds": {}, "undecoded": 0, "last_ts": 0.0}
            print("relay: peer {} seen".format(name), flush=True)
            return True

    def note(self, name: str, kind: str, nbytes: int, undecoded: bool = False) -> None:
        with self.lock:
            entry = self.stats[name]
            entry["samples"] += 1
            entry["bytes"] += nbytes
            entry["kinds"][kind] = entry["kinds"].get(kind, 0) + 1
            entry["undecoded"] += 1 if undecoded else 0
            entry["last_ts"] = time.time()

    def has_cat(self, category: int) -> bool:
        if self._cat_routes is None:
            from translator import engine
            self._cat_routes = {n for n in engine.load_routes() if n.startswith("cat")}
        return "cat{}".format(category) in self._cat_routes

    def ensure_cat(self, name: str, category: int) -> bool:
        """The decoder process of one ASTERIX category of a peer; False when no decoder for that category exists."""
        if not self.has_cat(category):
            return False
        service = "{}{}-cat{}".format(PEER, name, category)
        with self.lock:
            if service in self.children.get(name, {}):
                return True
            argv = [sys.executable, os.path.join(self.compose_dir, "..", "transformer", "main.py"), "cat{}@zenoh".format(category)]
            self.commands.setdefault(name, {})[service] = argv
            self.children.setdefault(name, {})[service] = self._spawn(name, service, argv)
        print("relay: peer {} -> decoder {}".format(name, service), flush=True)
        return True

    def ensure_route(self, name: str, route_name: str) -> bool:
        """The translator route `route_name` for the peer's root, run in this process; False without a session (tests) or for an unknown route."""
        if self.session is None:
            return False
        with self.lock:
            if route_name in self.runners.get(name, {}):
                return True
            from translator import engine
            routes = engine.load_routes()
            if route_name not in routes:
                return False
            runner = engine.RouteRunner(self.session, "{}{}-{}".format(PEER, name, route_name), routes[route_name], peer_root(name), engine.zenoh_io())
            self.runners.setdefault(name, {})[route_name] = runner
        print("relay: peer {} -> route {}".format(name, route_name), flush=True)
        return True

    def watch(self) -> None:
        """Restart a decoder process that exited."""
        for name, procs in list(self.children.items()):
            for service, proc in list(procs.items()):
                if proc.poll() is not None:
                    print("relay: {} exited with {}; restarted".format(service, proc.returncode), flush=True)
                    procs[service] = self._spawn(name, service, self.commands[name][service])

    def snapshot(self) -> dict:
        with self.lock:
            return {"ts": time.time(), "max_peers": MAX_PEERS, "refused": dict(self.refused),
                    "peers": {name: dict(entry, kinds=dict(entry["kinds"])) for name, entry in self.stats.items()}}

    def stop(self) -> None:
        for runners in self.runners.values():
            for runner in runners.values():
                runner.close()
        for procs in self.children.values():
            for proc in procs.values():
                proc.terminate()


def run() -> None:
    import zenoh
    from protocols.vendors.random.gateway import open_session, subscribe, payload_bytes

    import faulthandler
    import signal
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    faulthandler.register(signal.SIGUSR1, all_threads=True)      # `kill -USR1 <pid>` writes every thread's stack to the log: how a wedge is read (seen 2026-11-12)
    entries = parse_keys(os.environ.get("RELAY_KEYS", ""))
    auto = not entries
    if auto:
        entries = [("", "**")]
    session = open_session()
    peers = Peers(session)
    from protocols.vendors.random import edge_roots
    from protocols.vendors.random.feed_lease import WARM_S, Leases
    leases = Leases(session, LOCAL_ROOT, warm_s=WARM_S)
    views = PeerViews()
    relayed = 0

    def on_sample(sample, name: str) -> None:
        """Zenoh callback: only copies the sample onto a queue. Everything that touches the session (declaring decoders, puts) happens on the worker
        thread; work inside the callback blocked the session's receive thread (seen 2026-11-12: socket unread, 6 MB queued). A full queue drops the sample."""
        try:
            inbox.put_nowait((str(sample.key_expr), payload_bytes(sample), name))
        except queue.Full:
            pass

    def handle(key: str, data: bytes, name: str) -> None:
        nonlocal relayed
        feed = name or auto_name(key)
        if not feed or not leases.holding(feed):      # another gateway of this prefix relays this peer now (feed_lease.Leases); this one stays subscribed
            return
        if not views.wanted(feed, finished_view(key)):
            return
        kind, out = route_payload(key, data, feed, skip=(*SKIP_ROOTS, *edge_roots.latest()))
        if not out or not peers.admit(feed):
            return
        undecoded = kind == "other"      # kept on the router; CoT and NVG have decoders (protocols/vendors/tak/cot.py, protocols/vendors/sitaware/nvg.py)
        if kind == "asterix":
            for destination, frame in out:
                category = int(destination.rsplit("cat", 1)[1])
                if not peers.ensure_cat(feed, category):
                    undecoded = True
        elif kind == "json":
            for route_name in JSON_ROUTES:
                peers.ensure_route(feed, route_name)
        elif kind not in ("other", "view"):
            peers.ensure_route(feed, kind)
        peers.note(feed, kind, len(data), undecoded)
        for destination, payload in out:
            session.put(destination, payload, encoding=zenoh.Encoding.APPLICATION_OCTET_STREAM, congestion_control=zenoh.CongestionControl.DROP)
            relayed += 1
            if relayed == 1 or relayed % 10_000 == 0:
                print("relay: {} payload(s) relayed, latest {} <- {}".format(relayed, destination, key), flush=True)

    inbox: queue.Queue = queue.Queue(maxsize=int(os.environ.get("RELAY_IN_QUEUE", "20000") or 20000))

    def in_worker() -> None:
        while True:
            key, data, name = inbox.get()
            try:
                handle(key, data, name)
            except Exception as exc:                  # one bad sample must not end the worker
                print("relay: sample {} failed: {}".format(key, exc), flush=True)

    threading.Thread(target=in_worker, daemon=True).start()

    # the out leg has its own session: its subscriptions and puts never share a routing table or socket with the in leg (the shared one wedged 2026-11-12)
    subscribers, out_sessions = relay_out.start_all(open_session, subscribe, OUT_TARGETS)
    subscribers += [subscribe(session, key, lambda sample, name=name: on_sample(sample, name)) for name, key in entries]
    for name, key in entries:
        if name:
            peers.admit(name)
        print("relay: {} -> {}".format(key, "<prefix>/peer-{}/ (by kind: raw/asterix/catN, a protocol's own input, raw/cot, raw/nvg, raw/ingest, raw/other)".format(name or "<first key segment>")), flush=True)
    stats_key = STATS_KEY.format(LOCAL_ROOT)
    try:
        tick = 0
        while True:
            time.sleep(10)
            session.put(stats_key, json.dumps(peers.snapshot(), separators=(",", ":")).encode("utf-8"), encoding=zenoh.Encoding.APPLICATION_JSON, congestion_control=zenoh.CongestionControl.DROP)
            tick += 1
            if tick % 6 == 0:
                peers.watch()
    finally:
        for subscriber in subscribers:
            subscriber.undeclare()
        peers.stop()
        for out_session in out_sessions:
            out_session.close()
        session.close()


if __name__ == "__main__":
    run()
