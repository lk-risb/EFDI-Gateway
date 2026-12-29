#!/usr/bin/env python3
"""Adopt tracks that an edge router or an intermediate tier already translated, so the gateway does not translate them again.

An edge (or an -inter tier) that runs its own decoders publishes the finished views of each track under ITS namespace
(`<root>/<domain>/.../tracks/v1`, plus the `sapient/` and `proto/` views) and keeps the raw frame under `<root>/raw/...` for archive and replay. This
bridge listens on those namespaces on the local router and republishes each view, bytes unchanged, under this gateway's own root with the same relative
path, so fusion and the C2 layers treat it like any other track. Nothing is decoded here.

It listens to every router on the Router settings page's list "Edge routers" (protocols/vendors/random/edge_roots.py). An edge that translates ASTERIX itself is
also named in EDGE_TRANSLATES_ROOTS: asterix-bridge then leaves its raw frames alone.

  TRANSLATED_ROOTS   more roots, comma-separated, that are not on that list

A root `<prefix>/peer-<name>` is a peer feed of the relay-bridge: only its JSON view is adopted, tagged `_src: peer-<name>:...`, `peer: <name>`,
uid `peer-<name>-...` (see tag_peer), so the C2s show where it came from and it cannot collide with our own tracks.

Rules: only `.../tracks/v1` views are adopted; never `raw`, `ctl`, `_meta`, `_history`, `_backfill` or admin-space keys; a JSON view that carries a radar
site or polar field is refused (the edge withholds them, this is the second check); a sample over 1 MB is refused; the own root is never adopted
(no loops). Every adopted sample keeps its encoding.
"""

from __future__ import annotations

import json
import os
import re

from namespace_prefix import topic_root
from protocols.vendors.random import identity

LOCAL_ROOT = topic_root().strip("/")
ROOTS = [r.strip().strip("/") for r in os.environ.get("TRANSLATED_ROOTS", "").split(",") if r.strip().strip("/")]
MAX_BYTES = 1_000_000
_NEVER = {"raw", "ctl", "_meta", "_history", "_backfill", ".", ".."}


def rewrite(key: str, root: str, local_root: str = LOCAL_ROOT) -> str | None:
    """The key under this gateway's root for an edge view, or None when the key must not be adopted."""
    root, local_root = root.strip("/"), local_root.strip("/")
    if not root or root == local_root or not key.startswith(root + "/"):
        return None
    relative = key[len(root) + 1:]
    parts = relative.split("/")
    if len(parts) < 3 or parts[-2:] != ["tracks", "v1"]:
        return None
    if any(p in _NEVER or p.startswith("@") or not p for p in parts):
        return None
    return "{}/{}".format(local_root, relative)


_PEER_ROOT = re.compile(r"(?:^|/)peer-([a-z0-9][a-z0-9-]*)$")


def peer_name(root: str) -> str:
    """The peer of a relay-bridge peer root (`<prefix>/peer-<name>`), or '' for an ordinary edge/-inter root."""
    match = _PEER_ROOT.search(root.strip("/"))
    return match.group(1) if match else ""


PEER_HELD_IDS = ("icao24", "mmsi", "registration", "sat_id", "radar_id", "sensor_id")


def tag_peer(payload: bytes, name: str) -> bytes | None:
    """A peer's JSON track with its origin on it, so the C2s (and the release rules, which match on `_src`) can tell it from ours:
    `_src` becomes `peer-<name>:<original>`, `peer` is set, and the uid gets a `peer-<name>-` prefix so it can never collide with
    one of our own tracks. None when the payload is not a JSON object (a non-JSON view cannot be tagged, so it is not adopted)."""
    if payload[:1] != b"{":
        return None
    try:
        track = json.loads(payload.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(track, dict):
        return None
    identity.normalize(track)
    track["_src"] = "peer-{}:{}".format(name, track.get("_src", ""))
    track["peer"] = name
    track.pop("_kind", None)       # what measured it is for this gateway's own decoders to say (track_merge.py)
    own_id = track.get("uid") or next((track[key] for key in PEER_HELD_IDS if track.get(key)), None)
    if own_id:                     # an aircraft known only by its address has no uid: without one it got a new marker at every position
        track["uid"] = "peer-{}-{}".format(name, own_id)
    for key in PEER_HELD_IDS:      # these pick the C2 marker id and the fusion keeper: a peer's own copy must never take ours over
        if key in track:
            track["peer_" + key] = track.pop(key)
    return json.dumps(track, separators=(",", ":")).encode("utf-8")


def acceptable(payload: bytes, encoding: str = "") -> bool:
    """False for an oversized sample, and for a JSON view that carries a radar polar or site field."""
    if len(payload) > MAX_BYTES:
        return False
    if payload[:1] == b"{" or "json" in encoding.lower():
        from protocols.vendors.random.radar_privacy import TRACK_POLAR_FIELDS
        text = payload.decode("utf-8", "ignore")
        return not any('"{}"'.format(field) in text for field in TRACK_POLAR_FIELDS)
    return True


def run() -> None:
    import zenoh
    from protocols.vendors.random import edge_roots
    from protocols.vendors.random.gateway import open_session, subscribe, payload_bytes

    session = open_session()
    from protocols.vendors.random.feed_lease import WARM_S, Leases
    leases = Leases(session, LOCAL_ROOT, warm_s=WARM_S)
    adopted = refused = 0

    def on_sample(sample, root: str) -> None:
        nonlocal adopted, refused
        key = str(sample.key_expr)
        if not root:                    # a peer root the relay-bridge made: its first two segments are `<prefix>/peer-<name>`
            root = "/".join(key.split("/")[:len(LOCAL_ROOT.split("/"))])
        elif not leases.holding(root):  # another gateway of this prefix adopts this edge now (feed_lease.Leases); this one stays subscribed
            return
        destination = rewrite(key, root)
        if destination is None:
            return
        payload = payload_bytes(sample)
        encoding = str(sample.encoding)
        peer = peer_name(root)
        if peer:
            payload = tag_peer(payload, peer)
            if payload is None:         # a SAPIENT/protobuf view of a peer track: only the tagged JSON view goes on
                return
        if not acceptable(payload, encoding):
            refused += 1
            if refused == 1 or refused % 1000 == 0:
                print("translated ingest: refused {} sample(s), latest {}".format(refused, key), flush=True)
            return
        session.put(destination, payload, encoding=zenoh.Encoding.APPLICATION_JSON if peer else sample.encoding)
        adopted += 1
        if adopted == 1 or adopted % 5000 == 0:
            print("translated ingest: {} view(s) adopted, latest {} -> {}".format(adopted, key, destination), flush=True)

    edges = edge_roots.Follower(lambda root: subscribe(session, root + "/**/tracks/v1", lambda sample: on_sample(sample, root)), always=ROOTS)
    pfx = LOCAL_ROOT.rsplit("/", 1)[0] if "/" in LOCAL_ROOT else ""
    peers = subscribe(session, "{}peer-$*/**".format(pfx + "/" if pfx else ""), lambda sample: on_sample(sample, ""))
    print("translated ingest: {} + peer roots -> {}/".format(", ".join(edges.roots), LOCAL_ROOT), flush=True)
    try:
        edges.run()
    finally:
        edges.undeclare()
        peers.undeclare()
        session.close()


if __name__ == "__main__":
    run()
