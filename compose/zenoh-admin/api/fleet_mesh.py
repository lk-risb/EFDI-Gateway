"""The edge-to-edge mesh as the gateway declares it: nothing to type per router.

With two or more Edge routers listed (automatic, no switch), every router that pulls its fleet intent also gets a `mesh` block:
the other listed edge routers (name, and the NetBird address when this gateway sees that peer), the keys they share (each listed edge's root) and
this gateway's certificate name as the upstream. The router turns it into its own router config (EFDI-Edge `scripts/mesh_config.py`, applied by
`edge_control.apply_mesh`) and leaves itself out. The same block goes to every router, so adding an edge to the Config list is all it takes; the
next pull of each router picks it up. The block carries names, addresses and keys only, no secret.
"""
from __future__ import annotations

import hashlib
import json
import os

from .router_access import behind

MESH_PORT = int(os.environ.get("EFDI_EDGE_MESH_PORT", "7447") or 7447)


def gateway_endpoints(members: list[dict]) -> list[str]:
    """The Zenoh endpoint of every member gateway, from its console URL's host (https://host[:port] -> tls/host:MESH_PORT)."""
    out = []
    for member in members:
        host = str(member.get("url", "")).split("://", 1)[-1].rsplit("@", 1)[-1]
        host = host[:host.index("]") + 1] if host.startswith("[") else host.split(":", 1)[0].split("/", 1)[0]
        if host and f"tls/{host}:{MESH_PORT}" not in out:
            out.append(f"tls/{host}:{MESH_PORT}")
    return out


def build_mesh(edge_roots: list[str], netbird_names: dict[str, str], gateway_cn: str, members: list[dict] | None = None,
               routers: list[str] | None = None) -> dict | None:
    """The mesh block, or None when there is nothing to mesh. `netbird_names` is NetBird IP -> peer name; an edge is matched by its certificate name
    (last path segment, lower case) against the peer's first DNS label. An edge with no known address is listed without an endpoint: it dials the
    others, they do not dial it."""
    edge_roots = [root for root in edge_roots if not behind(root)]      # a router behind a T2 is not in the gateway's mesh
    by_label = {}
    for address, name in netbird_names.items():
        by_label.setdefault(name.split(".", 1)[0].lower(), address)
    peers, keys = [], []
    for root in sorted(dict.fromkeys(edge_roots)):
        name = root.rsplit("/", 1)[-1]
        keys.append(f"{root}/**")
        address = by_label.get(name.lower())
        peers.append({"name": name, "endpoint": f"tls/{address}:{MESH_PORT}" if address else ""})
    members = members or []
    # The routers this gateway itself dials (the swarm): an edge dials them too, so its data and its commands have a path that does not go
    # through any gateway. It stays connected to the gateway(s) as well.
    routers = list(dict.fromkeys(r for r in (routers or []) if isinstance(r, str) and r.startswith(("tls/", "quic/"))))
    if not peers or (len(peers) < 2 and len(members) < 2 and not routers):
        return None
    upstream = sorted(({gateway_cn} if gateway_cn else set()) | {str(m["name"]) for m in members})
    dial = gateway_endpoints(members) + [r for r in routers if r not in gateway_endpoints(members)]
    return {"peers": peers, "keys": keys, "upstream": upstream, "gateways": dial}


def digest(mesh: dict | None) -> str:
    return hashlib.sha256(json.dumps(mesh, sort_keys=True).encode()).hexdigest()[:16] if mesh else ""
