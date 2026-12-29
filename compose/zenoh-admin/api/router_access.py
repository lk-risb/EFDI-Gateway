"""Who may write what: the access rules for edge routers, partners, upstream routers and gateway peers, the one-line grammar of those
settings, what to warn about and what partners agreed to. It takes the settings and returns rules or text; it never reads the live config."""

from __future__ import annotations

import hashlib
import json
import re
import ssl
from pathlib import Path
from typing import TYPE_CHECKING

import json5
from fastapi import HTTPException
from protocols.vendors.random.edge_commands import T2_NAME

if TYPE_CHECKING:
    from .router_config import ConfigFields


def split_gateway_peer(line: str) -> tuple[str, str]:
    """``gateway3`` or ``gateway3: tls/198.51.100.100:7447`` -> (certificate name, dial endpoint or '')."""
    name, _, endpoint = line.partition(":")
    return name.strip(), endpoint.strip()


def split_partner(line: str) -> tuple[str, list[str]]:
    """``name`` or ``name: air/**, land/**`` -> (certificate name, read scope relative to the data root; empty = the whole root)."""
    name, _, scope = line.partition(":")
    prefixes = [part.strip() for part in scope.split(",") if part.strip()]
    for prefix in prefixes:
        if not re.fullmatch(r"[A-Za-z0-9_.*-]+(/[A-Za-z0-9_.*-]+)*", prefix) or ".." in prefix.split("/"):
            raise ValueError(f"scope {prefix!r} of partner {name.strip()}: a key prefix relative to the data root, no '..', no leading '/'")
    return name.strip(), prefixes


# Limits on one upstream router (Router settings page "Upstream limits"): `name: out=raw/**, ctl/**; in=air/x/**; confirm-tracks`.
# Prefixes are relative to the data root. A prefix that could cover the track views needs the word `confirm-tracks`: a limit there cuts the
# partner feed (the track views are what every C2 layer and partner reads), so it is never done by accident.
_UPSTREAM_SAFE_HEADS = {"raw", "ctl", "_meta", "_history", "_backfill"}

EDGE_DATA = ("raw", "air", "land", "sea", "space", "env")      # what an edge router sends below its root: what it heard, and the tracks it made of it


def split_upstream_limit(line: str) -> tuple[str, list[str], list[str], bool]:
    """``name: out=a/**, b/**; in=c/**; confirm-tracks`` -> (certificate name, out prefixes, in prefixes, tracks confirmed)."""
    name, _, rest = line.partition(":")
    out, inn, confirmed = [], [], False
    for part in (p.strip() for p in rest.split(";")):
        if not part:
            continue
        if part == "confirm-tracks":
            confirmed = True
            continue
        direction, _, value = part.partition("=")
        if direction.strip() not in ("out", "in"):
            raise ValueError(f"upstream limit of {name.strip()}: {part!r} is not out=..., in=... or confirm-tracks")
        prefixes = [p.strip() for p in value.split(",") if p.strip()]
        for prefix in prefixes:
            if not re.fullmatch(r"[A-Za-z0-9_.*-]+(/[A-Za-z0-9_.*-]+)*", prefix) or ".." in prefix.split("/"):
                raise ValueError(f"upstream limit of {name.strip()}: {prefix!r} must be a key prefix relative to the data root, no '..', no leading '/'")
        (out if direction.strip() == "out" else inn).extend(prefixes)
    return name.strip(), out, inn, confirmed


def touches_tracks(prefix: str) -> bool:
    """True when a prefix could match a track view: anything but a literal non-track head (raw, ctl, _meta, _history, _backfill)."""
    head = prefix.split("/", 1)[0]
    return head not in _UPSTREAM_SAFE_HEADS or "tracks" in prefix


EDGE_SUFFIX = "-edge"      # layer naming of certificate names: ...-gateway, ...-inter, ...-edge (case does not matter)
EDGE_RULE_SUFFIXES = ("-no-pod-data", "-pull", "-ctl", "-ctl-listen", "-mesh-up")      # the other rules of a generated edge; `-up` and an older hand-written rule name the root
EDGE_ROOT_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+")


def behind(root: str) -> str:
    """The T2 an edge router's root lies behind (`<prefix>/u1-inter/<name>` -> `u1-inter`), '' for a router that dials this gateway."""
    parts = root.strip().strip("/").split("/")
    return parts[-2] if len(parts) > 2 and re.fullmatch(T2_NAME, parts[-2]) else ""


def identity(root: str) -> str:
    """What one edge router is known by (register, pending list, revocation). Behind a T2: its full root, because two T2s may both have a
    `radar1-edge`. Else its certificate name, the last segment. A bare name is its own identity."""
    root = root.strip().strip("/")
    return (root if behind(root) else root.rsplit("/", 1)[-1]).lower()


def data_topic_root(prefix: str, partner_namespace: str) -> str:
    return "/".join(part for part in (prefix.strip("/"), partner_namespace.strip("/")) if part)


ACL_MESSAGES = [
    "put", "delete", "declare_subscriber", "query", "declare_queryable", "reply",
    "liveliness_token", "liveliness_query", "declare_liveliness_subscriber",
]


def overlaps(a: str, b: str) -> bool:
    a, b = a.strip("/"), b.strip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def strict_warnings(fields: ConfigFields) -> list[str]:
    """Edge routers are listed but Trusted peers is empty: any valid certificate keeps the broad access to this pod's data (older behaviour), so
    a router whose name nobody listed is not shut out. This is a refusal (put_config / validate_config), with no switch."""
    if fields.edge_routers and not fields.trusted_peers:
        return ["Trusted peers is empty: every certificate that is not a listed edge router keeps full access to this pod's data, an edge router "
                "nobody listed included. Fill in Trusted peers (the upstream routers this pod dials) so that an unlisted certificate gets nothing."]
    return []


def _groups(hex_digest: str, size: int = 4) -> str:
    return " ".join(hex_digest[i:i + size] for i in range(0, len(hex_digest), size))


def partner_agreement(fields: ConfigFields) -> dict:
    """What this gateway has agreed with its partners, as one digest two people can read aloud to each other, plus the fingerprint of every CA the router
    trusts. The digest covers the derived names and access (data root, inbound namespace, per partner the read scope and its one write key, trusted
    peers); the other side derives the same text from the same lines and must read back the same 16 groups."""
    from . import router_config      # lazy: router_config imports this module
    root = data_topic_root(fields.publish_prefix, fields.partner_namespace)
    partners = []
    for line in fields.partners:
        name, scope = split_partner(line)
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        partners.append({"name": name, "read": [f"{root}/{p}" for p in scope] or [f"{root}/**"], "write": f"{fields.inbound_namespace}/{slug}/**"})
    body = {"data_root": root, "inbound": fields.inbound_namespace, "partners": sorted(partners, key=lambda x: x["name"]),
            "trusted_peers": sorted(fields.trusted_peers)}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    fingerprints = []
    try:
        pem = Path(router_config.ROUTER_TLS_DIR, "ca-roots.pem").read_text()
        for block in re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S):
            fingerprints.append(_groups(hashlib.sha256(ssl.PEM_cert_to_DER_cert(block)).hexdigest()))
    except (OSError, ValueError):
        pass
    return {**body, "digest": _groups(hashlib.sha256(canonical.encode()).hexdigest()), "ca_fingerprints": fingerprints}


def partner_ca_warnings(fields: ConfigFields) -> list[str]:
    """The router matches a certificate by its common name only (checked on a real zenohd, tests/test_partner_acceptance.py): with more than one CA
    in ca-roots.pem, any of those CAs can issue a certificate named like a listed partner and so BE that partner. Not a refusal: the answer is one
    router per partner CA (the swarm routers that face each country), not a flag here."""
    from . import router_config      # lazy: router_config imports this module
    if not fields.partners:
        return []
    try:
        count = Path(router_config.ROUTER_TLS_DIR, "ca-roots.pem").read_text().count("BEGIN CERTIFICATE")
    except OSError:
        return []
    if count > 1:
        return [f"{count} CA certificates are trusted by this router and it matches partners by certificate name only: any of those CAs can issue a "
                "certificate with a partner's name. Trust only CAs you would trust to name every partner, or give each partner CA its own router."]
    return []


def upstream_limit_effects(fields: ConfigFields, keys: list[str] | None = None) -> list[str]:
    """Dry run: Zenoh has no dry run for access control and logs no denial (only TRACE shows per-sample decisions), so each upstream limit is
    matched against the keys this gateway actually carried in the last 24 h. Says how many it would stop and whether track views are among
    them. It sees this router's own traffic only; a key never seen cannot be judged."""
    if not fields.upstream_limits:
        return []
    from . import flow
    seen = flow.live_keys() if keys is None else keys
    root = data_topic_root(fields.publish_prefix, fields.partner_namespace)
    notes = []
    for line in fields.upstream_limits:
        name, out, inn, _ = split_upstream_limit(line)
        for label, prefixes in (("send to", out), ("accept from", inn)):
            if not prefixes:
                continue
            cut = sorted(k for k in seen if any(flow.key_matches(f"{root}/{p}", k) for p in prefixes))
            tracks = [k for k in cut if k.split("/")[-2:] == ["tracks", "v1"] or k.endswith("/tracks/v1")]
            example = ", ".join(cut[:3]) + (" ..." if len(cut) > 3 else "")
            notes.append(f"{name}: this pod would stop trying to {label} it {len(cut)} of {len(seen)} keys seen in the last 24 h"
                         + (f" (e.g. {example})" if cut else "")
                         + (f". {len(tracks)} of them are track views: this cuts the partner feed." if tracks else ".")
                         + ("" if seen else " No traffic has been seen yet, so this says nothing."))
    return notes


def refuse_if_required(fields: ConfigFields) -> None:
    if strict_warnings(fields):
        raise HTTPException(status_code=422, detail=strict_warnings(fields)[0])


def edge_acl(fields: ConfigFields, data_root: str) -> dict[str, str]:
    """ACL pieces for the edge routers that connect in, and for the trusted peers.

    An edge router only sends data up. Per edge router (identified by its certificate common name, the last segment of its
    namespace root) the gateway allows: its puts, deletes, liveliness tokens, queryables and replies on its own namespace; the
    gateway's subscriptions and queries toward it; and one command key going down (`<root>/ctl/cmd`, which the edge listens on).
    A deny on this pod's data root, the inbound namespace and the router admin space is added on top: Zenoh lets a deny win over
    any allow (checked against a throwaway router), so the generic mTLS rules cannot reopen what is denied here.

    With trusted peers listed, the broad pod rules apply to those certificate names only; any other certificate, an edge router
    nobody listed included, gets nothing. Empty: every mTLS peer keeps the broad rules (older behaviour).

    `@adv` chunks are verbatim in Zenoh: `<root>/**` does not match the advanced publisher's cache queryable and liveliness token
    (`<key>/@adv/...`), so `<root>/**/@adv/**` is allowed too or the edge buffer (`EDGE_BUFFER_SAMPLES`) could never be recovered.

    A router behind a T2 (`behind()`) never dials this gateway: no certificate subject and no part in the mesh. Its data comes in from the
    swarm like any upstream's, and only its command key is named here.
    """
    rules, subjects, policies = [], [], []
    for root in fields.edge_routers:
        if overlaps(root, data_root):
            raise ValueError(f"edge router {root} lies inside or around this pod's data root {data_root}: a deny there would cut it off")
    direct = [root for root in fields.edge_routers if not behind(root)]
    remote = [root for root in fields.edge_routers if behind(root)]
    for root in direct:
        name = root.rsplit("/", 1)[-1]
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        # The inbound namespace is left out of the deny when the edge namespace sits inside it (then the edge's own rules are what count).
        inbound = fields.inbound_namespace if fields.inbound_namespace and not overlaps(root, fields.inbound_namespace) else ""
        denied = [key for key in (f"{data_root}/**", f"{inbound}/**" if inbound else "", "@/**") if key]
        stem = f"edge-{slug}"
        rules += [
            {"id": f"{stem}-up", "messages": ["put", "delete", "liveliness_token", "declare_queryable", "reply"], "flows": ["ingress"],
             "permission": "allow", "key_exprs": [f"{root}/**", f"{root}/**/@adv/**"]},
            {"id": f"{stem}-pull", "messages": ["declare_subscriber", "query", "declare_liveliness_subscriber", "liveliness_query"],
             "flows": ["egress"], "permission": "allow", "key_exprs": [f"{root}/**", f"{root}/**/@adv/**"]},
            {"id": f"{stem}-ctl", "messages": ["put"], "flows": ["egress"], "permission": "allow", "key_exprs": [f"{root}/ctl/cmd"]},
            {"id": f"{stem}-ctl-listen", "messages": ["declare_subscriber"], "flows": ["ingress"], "permission": "allow",
             "key_exprs": [f"{root}/ctl/cmd"]},
            {"id": f"{stem}-no-pod-data", "messages": ACL_MESSAGES, "flows": ["egress", "ingress"], "permission": "deny",
             "key_exprs": denied},
        ]
        subjects.append({"id": stem, "cert_common_names": [name], "link_protocols": ["tls", "quic"]})
        policies.append({"rules": [f"{stem}-up", f"{stem}-pull", f"{stem}-ctl", f"{stem}-ctl-listen", f"{stem}-no-pod-data"],
                         "subjects": [stem]})
    if direct:
        # No edge certificate may write a command key, its own or another edge's: `ctl/cmd` is the gateway's alone. The mesh rule below allows
        # `<root>/**`, which contains it, and a deny wins (found by tests/test_edge_fleet_e2e.py: edge A's put reached edge B's key;
        # the edge would have refused the unsigned command, but the router must not carry it).
        rules.append({"id": "edge-no-command-write", "messages": ["put", "delete"], "flows": ["ingress"], "permission": "deny",
                      "key_exprs": [f"{root}/ctl/cmd" for root in fields.edge_routers]})
        policies.append({"rules": ["edge-no-command-write"], "subjects": [s["id"] for s in subjects]})
    if len(direct) > 1:   # automatic, no switch: edges on one list are trusted equally
        # Failover through a peer: the edges are in a mesh, so when edge A's own link is down its data arrives on edge B's link. Every listed edge
        # certificate may therefore carry every listed edge root up, and receive the gateway's subscriptions for them. Zenoh sends a sample over one
        # path (the shortest), so with both links up nothing arrives twice. Commands (`ctl/cmd`) go out over any listed edge's link (`edge-mesh-ctl`, signed, the edge checks the signature) but no edge may write one.
        roots = [key for root in direct for key in (f"{root}/**", f"{root}/**/@adv/**")]
        rules += [
            {"id": "edge-mesh-up", "messages": ["put", "delete", "liveliness_token", "declare_queryable", "reply"], "flows": ["ingress"],
             "permission": "allow", "key_exprs": roots},
            {"id": "edge-mesh-pull", "messages": ["declare_subscriber", "query", "declare_liveliness_subscriber", "liveliness_query"],
             "flows": ["egress"], "permission": "allow", "key_exprs": roots},
        ]
        # A command for an edge that is not reachable directly follows the mesh: the gateway may send every listed edge's `ctl/cmd` out over any listed
        # edge's link, and that edge's router passes it on. Safe because every command is signed with the pod identity and the receiving edge checks
        # the signature, not the path it came on. Egress only: no edge may WRITE a command key (`edge-no-command-write`).
        # The gateway also has to LEARN that a router behind an edge listens for it: that edge's router declares the neighbour's `ctl/cmd` subscription
        # upward, so the gateway accepts the declaration (ingress, subscriber only) from any listed edge's link (found by tests/test_edge_remote_control_e2e.py:
        # without it a command for an edge with no link of its own to the gateway never left the gateway).
        rules.append({"id": "edge-mesh-ctl", "messages": ["put"], "flows": ["egress"], "permission": "allow",
                      "key_exprs": [f"{root}/ctl/cmd" for root in direct]})
        rules.append({"id": "edge-mesh-ctl-listen", "messages": ["declare_subscriber"], "flows": ["ingress"], "permission": "allow",
                      "key_exprs": [f"{root}/ctl/cmd" for root in direct]})
        policies.append({"rules": ["edge-mesh-up", "edge-mesh-pull", "edge-mesh-ctl", "edge-mesh-ctl-listen"], "subjects": [s["id"] for s in subjects]})
    if fields.removed_edges:
        # Taken off the list (edge_removal.py): its data, raw and translated, stops here, the order to stop goes out, its answer and presence still come in.
        # `router_config.extract` reads the roots back from pod-removed-ctl.
        commands = [f"{root}/ctl/cmd" for root in fields.removed_edges]
        rules += [
            {"id": "pod-removed-no-data", "messages": ["put", "delete", "reply"], "flows": ["ingress"], "permission": "deny",
             "key_exprs": [key for root in fields.removed_edges for head in EDGE_DATA for key in (f"{root}/{head}/**", f"{root}/{head}/**/@adv/**")]},
            {"id": "pod-removed-ctl", "messages": ["put"], "flows": ["egress"], "permission": "allow", "key_exprs": commands},
            {"id": "pod-removed-ctl-listen", "messages": ["declare_subscriber"], "flows": ["ingress"], "permission": "allow", "key_exprs": commands},
            {"id": "pod-removed-no-command-write", "messages": ["put", "delete"], "flows": ["ingress"], "permission": "deny", "key_exprs": commands},
        ]
        policies.append({"rules": ["pod-removed-no-data", "pod-removed-ctl", "pod-removed-ctl-listen", "pod-removed-no-command-write"],
                         "subjects": ["trusted-peers" if fields.trusted_peers else "mtls-peer"]})
    # Partners: read every view of this pod's data, write only to the inbound namespace. A deny wins over any allow, so the broad mTLS rules
    # (which an empty Trusted peers list gives every certificate) cannot hand back a put, delete or query answer on the data root.
    if fields.partners and overlaps(fields.inbound_namespace, data_root):
        raise ValueError(f"the inbound namespace {fields.inbound_namespace} lies inside or around this pod's data root {data_root}: a read-only partner could not write to it")
    for line in fields.partners:
        name, scope = split_partner(line)
        if scope and not fields.trusted_peers:
            raise ValueError(f"partner {name} has a read scope, which only holds in strict mode (fill in Trusted peers): without it the broad rules still let every certificate read the whole data root")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        stem = "partner-" + slug
        read_keys = [f"{data_root}/{prefix}" for prefix in scope] or [f"{data_root}/**"]
        own = f"{fields.inbound_namespace}/{slug}"            # the one place this partner may write: derived from its name
        rules += [
            {"id": f"{stem}-read-in", "messages": ["declare_subscriber", "query", "declare_liveliness_subscriber", "liveliness_query"],
             "flows": ["ingress"], "permission": "allow", "key_exprs": read_keys},
            {"id": f"{stem}-read-out", "messages": ["put", "delete", "reply", "liveliness_token"], "flows": ["egress"],
             "permission": "allow", "key_exprs": read_keys},
            {"id": f"{stem}-inbound", "messages": ["put", "delete", "declare_subscriber", "query", "declare_queryable", "reply", "liveliness_token",
                                                     "declare_liveliness_subscriber", "liveliness_query"],
             "flows": ["egress", "ingress"], "permission": "allow", "key_exprs": [f"{own}/**"]},
            {"id": f"{stem}-no-write", "messages": ["put", "delete", "declare_queryable", "reply", "liveliness_token"], "flows": ["ingress"],
             "permission": "deny", "key_exprs": [f"{data_root}/**"]},
            {"id": f"{stem}-no-admin", "messages": ACL_MESSAGES, "flows": ["egress", "ingress"], "permission": "deny", "key_exprs": ["@/**"]},
        ]
        subjects.append({"id": stem, "cert_common_names": [name], "link_protocols": ["tls", "quic"]})
        policies.append({"rules": ["pod-federation-config", f"{stem}-read-in", f"{stem}-read-out", f"{stem}-inbound", f"{stem}-no-write", f"{stem}-no-admin"],
                         "subjects": [stem]})
    for line in fields.upstream_limits:
        name, out, inn, _confirmed = split_upstream_limit(line)
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        stem = "upstream-" + slug
        ids = []
        for suffix, flow, prefixes in (("no-out", "egress", out), ("no-in", "ingress", inn)):
            if prefixes:
                rules.append({"id": f"{stem}-{suffix}", "messages": ["put", "delete", "reply", "liveliness_token"], "flows": [flow],
                              "permission": "deny", "key_exprs": [k for p in prefixes for k in (f"{data_root}/{p}", f"{data_root}/{p}/@adv/**")]})  # `**` never matches the verbatim @adv chunk: deny the recovery cache too
                ids.append(f"{stem}-{suffix}")
        subjects.append({"id": stem, "cert_common_names": [name], "link_protocols": ["tls", "quic"]})
        policies.append({"rules": ids, "subjects": [stem]})
    # Sharing with a partner: only the keys listed; the partner's subscription must be allowed in (a Zenoh router sends data only toward a router that
    # declared interest), our data and theirs go as put/delete. Never the data root, `@/**` or the control keys (the field validator and this check).
    for key in fields.share_keys:
        if overlaps(key.removesuffix("/**"), data_root) or overlaps(key.removesuffix("/**"), fields.inbound_namespace):
            raise ValueError(f"shared key {key} lies inside or around the data root or the inbound namespace: share a key outside them")
    if fields.share_keys:
        rules.append({"id": "pod-partner-share", "messages": ["put", "delete", "declare_subscriber"], "flows": ["ingress", "egress"],
                      "permission": "allow", "key_exprs": list(fields.share_keys)})
        policies.append({"rules": ["pod-partner-share"], "subjects": ["local-tcp"]})
    if fields.gateway_peers:
        # The other gateways of this prefix, linked directly (no swarm rule needed): each mirrors the other's root and sees its lease tokens
        # (`<prefix>/_lease/**`, feed_lease.py). Zenoh sends a sample over ONE path, and that can be this link even when both gateways dial the swarm, so
        # it carries all that the swarm may bring: an edge's raw frames and status, a partner's keys, our shared keys, a command (signed, the edge checks
        # it). A key that is refused here is lost, not sent another way. Never into this gateway's own root (a deny wins), never the raw frames and
        # controls of a gateway or what its relay made (`peer-<name>`): each gateway keeps its own. Never history, backfill or `@/**`.
        prefix = data_root.rsplit("/", 1)[0] if "/" in data_root else data_root
        names = [split_gateway_peer(line)[0] for line in fields.gateway_peers]
        kept = [data_root, *(f"{prefix}/{name}" for name in names), f"{prefix}/peer-$*"]
        private = [f"{root}/{head}/**" for root in kept for head in ("raw", "ctl")] + ["**/_history/**", "**/_backfill/**"]
        rules += [
            {"id": "gateway-peers-data", "messages": list(ACL_MESSAGES), "flows": ["ingress", "egress"], "permission": "allow",
             "key_exprs": ["**", "**/@adv/**"]},
            {"id": "gateway-peers-no-own-write", "messages": ["put", "delete", "liveliness_token", "declare_queryable", "reply"], "flows": ["ingress"],
             "permission": "deny", "key_exprs": [f"{data_root}/**", f"{data_root}/**/@adv/**"]},
            {"id": "gateway-peers-no-private", "messages": ["put", "delete", "reply", "liveliness_token", "declare_queryable"], "flows": ["ingress", "egress"],
             "permission": "deny", "key_exprs": private + [k + "/@adv/**" for k in private]},
            {"id": "gateway-peers-no-admin", "messages": list(ACL_MESSAGES), "flows": ["ingress", "egress"], "permission": "deny", "key_exprs": ["@/**"]},
        ]
        subjects.append({"id": "gateway-peers", "cert_common_names": names, "link_protocols": ["tls", "quic"]})
        policies.append({"rules": ["gateway-peers-data", "gateway-peers-no-own-write", "gateway-peers-no-private", "gateway-peers-no-admin"]
                         + (["pod-removed-no-data"] if fields.removed_edges else []),
                         "subjects": ["gateway-peers"]})
    trusted = ""
    if fields.trusted_peers:
        # Second hop: a trusted upstream router carries what partners publish on the fabric under THEIR keys (pl/..., <uuid>/...), not under this
        # pod's data root. Strict mode used to leave an upstream router only the data root, so that data never reached the gateway. Read only:
        # subscriptions go out, samples and liveliness come in; nothing is published back outside the data root, and the admin space `@/**` is not
        # matched by `**`. Upstream limits (deny) still win over this allow.
        rules.append({"id": "pod-upstream-read", "messages": ["put", "delete", "reply", "liveliness_token"], "flows": ["ingress"],
                      "permission": "allow", "key_exprs": ["**", "**/@adv/**"]})
        rules.append({"id": "pod-upstream-read-out", "messages": ["declare_subscriber", "query", "declare_liveliness_subscriber", "liveliness_query"],
                      "flows": ["egress"], "permission": "allow", "key_exprs": ["**", "**/@adv/**"]})
        # Advanced-publisher recovery across the upstream: `**` does not match the verbatim `@adv` chunk. adv-own serves our publishers'
        # caches toward upstream subscribers, adv-in lets upstream publishers' cache queryables in (each rule one direction, both needed).
        rules.append({"id": "pod-upstream-adv-own", "messages": list(ACL_MESSAGES), "flows": ["ingress", "egress"], "permission": "allow",
                      "key_exprs": [f"{data_root}/**/@adv/**"]})
        rules.append({"id": "pod-upstream-adv-in", "messages": ["declare_queryable"], "flows": ["ingress"], "permission": "allow",
                      "key_exprs": ["**/@adv/**"]})
        # Nothing an upstream carries may write into this pod's own data root: pod-firstparty and pod-upstream-read would otherwise let anyone
        # on the swarm put forged tracks there. A deny wins over both allows. Shortcut: also cuts a second gateway that shares this data root
        # through the swarm (not built); revisit if that is built.
        rules.append({"id": "pod-upstream-no-own-write", "messages": ["put", "delete", "liveliness_token", "declare_queryable", "reply"],
                      "flows": ["ingress"], "permission": "deny", "key_exprs": [f"{data_root}/**", f"{data_root}/**/@adv/**"]})
        # Gateways of one prefix agree who feeds a C2 and who translates a source through liveliness tokens under `<prefix>/_lease/**`
        # (feed_lease.py): outside every gateway's own root, so pod-upstream-no-own-write and the Upstream limits (both on the data root) never
        # deny them. Liveliness only: no data can be put there.
        lease_root = data_root.rsplit("/", 1)[0] if "/" in data_root else data_root
        rules.append({"id": "pod-lease", "messages": ["liveliness_token", "declare_liveliness_subscriber", "liveliness_query", "reply"],
                      "flows": ["ingress", "egress"], "permission": "allow", "key_exprs": [f"{lease_root}/_lease/**"]})
        upstream_rules = (["pod-upstream-read", "pod-upstream-read-out", "pod-upstream-adv-own", "pod-upstream-adv-in", "pod-upstream-no-own-write", "pod-lease"]
                          + (["pod-partner-share"] if fields.share_keys else []))
        if fields.edge_routers:
            # Edge routers also dial the routers this gateway dials, so a command must be able to leave toward them when the direct link to an
            # edge is down. Only the one command key of each listed edge; the edge checks the signature, not the link it came on.
            # The router only forwards a command to somebody who asked for it, so the listener's declaration must be let in too.
            keys = [f"{root}/ctl/cmd" for root in fields.edge_routers]
            rules.append({"id": "pod-edge-ctl-upstream", "messages": ["put"], "flows": ["egress"], "permission": "allow", "key_exprs": keys})
            rules.append({"id": "pod-edge-ctl-upstream-listen", "messages": ["declare_subscriber"], "flows": ["ingress"], "permission": "allow",
                          "key_exprs": keys})
            upstream_rules += ["pod-edge-ctl-upstream", "pod-edge-ctl-upstream-listen"]
        if remote:
            # Commands for an edge behind a T2 are written here and go down, never up. `router_config.extract` reads these roots back from
            # this rule: they have no allow rule of their own.
            rules.append({"id": "pod-behind-no-command-write", "messages": ["put", "delete"], "flows": ["ingress"], "permission": "deny",
                          "key_exprs": [key for root in remote for key in (f"{root}/ctl/cmd", f"{root}/ctl/cmd/@adv/**")]})
            upstream_rules.append("pod-behind-no-command-write")
        policies.append({"rules": upstream_rules, "subjects": ["trusted-peers"]})
        trusted = json5.dumps({"id": "trusted-peers", "cert_common_names": list(fields.trusted_peers),
                               "link_protocols": ["tls", "quic"]}) + ",\n      "
    return {
        "EDGE_ACL_RULES": "".join(json5.dumps(item) + ",\n      " for item in rules),
        "EDGE_ACL_SUBJECTS": "".join(json5.dumps(item) + ",\n      " for item in subjects),
        "EDGE_ACL_POLICIES": "".join(json5.dumps(item) + ",\n      " for item in policies),
        "TRUSTED_ACL_SUBJECTS": trusted,
        "MTLS_BROAD_SUBJECT": '"trusted-peers"' if fields.trusted_peers else '"mtls-peer"',
    }
