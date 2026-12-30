"""Federation topology autodiscovery. Each pod's admin periodically publishes a
self-describing fact — its own namespace, cert CN, direct parent namespace, and
directly-registered children — on {prefix}/{own-ns}/@topology. Any node
subscribes with a single {prefix}/**/@topology wildcard and reconstructs the
whole tree client-side from the parent pointers. Every non-root fact carries a
bounded public delegation chain, so the root verifies descendants without
preloading every descendant certificate or trusting a child's plain claim.

The aggregator keeps the latest fact per namespace in memory with a last-seen
timestamp, so a pod that stops publishing (offline/partitioned) shows up as
stale rather than silently vanishing. Nothing here is persisted — topology is
live-derived state, rebuilt from the mesh within one publish interval of a
restart. Each fact also reports the router's currently observed transport
neighbors from Zenoh's local admin space. Those neighbors are informational
only: this module never scans IPs, opens a new router link, or treats a
topology fact as an authorization decision."""

import asyncio
import ipaddress
import json
import socket
import os
import re
import threading
import time
from pathlib import Path

import zenoh
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from . import fleet_inventory
from .control import _control
from .downstream import c2_nodes, edge_streams, handle_streams_sample, listen_to
from .db import SessionLocal
from .router_config import ConfigFields, read_fields
from .router_access import behind, identity
from .deps import require_role
from .federation_crypto import FederationVerifyError, sign_payload, verify_envelope
from .local_zenoh import config_fingerprint, open_local_session
from .models import ConfigRevision, FederatedChild, Revocation, TrustAuthority
from .pki import ensure_local_authority
from .trust_identity import router_identity
from .trust_store import TrustStoreError, export_trust_chain, verify_trust_chain
from .trust_types import ControlAction

router = APIRouter(prefix="/api/topology", tags=["topology"])

_OWN_NAMESPACE = os.environ.get("PARTNER_NAMESPACE", "")
_PARENT_NAMESPACE = os.environ.get("EFDI_PARENT_NAMESPACE", "").strip("/")
_TRUST_BOOTSTRAP = Path(os.environ.get(
    "EFDI_TRUST_BOOTSTRAP_PATH", "/certs/efdi/trust/managed-bootstrap.json"
))
_PREFIX_FILE = os.environ.get("NAMESPACE_PREFIX_FILE", "/namespace-prefix")
_POLICY_KEY = Path(os.environ.get("EFDI_POLICY_SIGNER_KEY_PATH", "/certs/policy-signer-key.pem"))
_POLICY_CERT = Path(os.environ.get("EFDI_POLICY_SIGNER_CERT_PATH", "/certs/policy-signer-cert.pem"))

_PUBLISH_INTERVAL_S = 15
_STALE_AFTER_S = _PUBLISH_INTERVAL_S * 3
_MAX_FACT_BYTES = 256 * 1024
_MAX_NAMESPACE_LEN = 255
_MAX_NODES = 4096
_MAX_CHILDREN = 256

# namespace -> {"fact": {...}, "last_seen": monotonic_seconds}. Zenoh invokes
# the subscriber on its callback thread while FastAPI iterates the store in the
# endpoint, so both paths must hold the lock (a concurrent insertion can resize
# a dict while it is being iterated).
_TOPOLOGY: dict[str, dict] = {}
_TOPOLOGY_LOCK = threading.Lock()

_PEER_RE = re.compile(r"^@/[^/]+/router/transport/unicast/([^/]+)$")
_NAMESPACE_RE = re.compile(r"^[A-Za-z0-9._/-]{1,255}$")
_LOOPBACK_LOCATORS = ("tcp/127.", "tcp/[::1]", "tls/127.", "tls/[::1]")
_MAX_LOCAL_ROUTERS = 8


def _prefix() -> str:
    try:
        with open(_PREFIX_FILE) as f:
            v = f.read().strip()
        if v:
            return v
    except OSError:
        pass
    return os.environ.get("NAMESPACE_PREFIX", "EFDI")


def _parent_namespace() -> str | None:
    if _PARENT_NAMESPACE:
        return _PARENT_NAMESPACE
    try:
        bootstrap = json.loads(_TRUST_BOOTSTRAP.read_text(encoding="utf-8"))
        value = bootstrap.get("parent_namespace")
        if isinstance(value, str) and _NAMESPACE_RE.fullmatch(value):
            return value
    except (OSError, ValueError, TypeError):
        pass
    return None


def _own_topic() -> str:
    return f"{_prefix()}/{_OWN_NAMESPACE}/@topology"


_STREAMS_KEY = "**/_meta/streams"          # edge routers' unsigned UDP stream reports (downstream.py)


def _wildcard() -> str:
    return f"{_prefix()}/**/@topology"


def _router_zid(session: "zenoh.Session") -> str | None:
    try:
        zids = list(session.info.routers_zid())
        return str(zids[0]) if zids else None
    except Exception:
        return None


def _peer_protocols(payload: object) -> list[str]:
    """Extract bounded transport protocol names from an admin-space record."""
    if not isinstance(payload, dict):
        return []
    links = payload.get("links")
    if not isinstance(links, list):
        return []
    protocols: set[str] = set()
    for link in links:
        if not isinstance(link, dict):
            continue
        protocol = link.get("protocol")
        if not isinstance(protocol, str):
            locator = link.get("locator")
            protocol = locator.get("protocol") if isinstance(locator, dict) else None
        if isinstance(protocol, str) and re.fullmatch(r"[a-z0-9-]{1,16}", protocol.lower()):
            protocols.add(protocol.lower())
    return sorted(protocols)


def _remote_address(links: list) -> tuple[str, int] | None:
    """(ip, port) of the first non-loopback remote end of a session's links; used only to look up a display name locally."""
    for link in links[:128]:
        locator = link.get("dst") if isinstance(link, dict) else None
        if not isinstance(locator, str) or locator.startswith(_LOOPBACK_LOCATORS):
            continue
        match = re.fullmatch(r"[a-z0-9-]{1,16}/([0-9.]{7,15}):([0-9]{1,5})(?:[?#].*)?", locator)
        if match:
            try:
                return str(ipaddress.IPv4Address(match.group(1))), int(match.group(2))
            except ValueError:
                continue
    return None


_ENDPOINT_CACHE: dict = {}


def _resolve_endpoints(endpoints: list) -> set[tuple[str, int]]:
    """(ip, port) of this router's configured connect endpoints (``tls/host:port``), resolved with a 5 minute cache."""
    resolved: set[tuple[str, int]] = set()
    for endpoint in endpoints[:128]:
        match = re.fullmatch(r"[a-z0-9-]{1,16}/([A-Za-z0-9._-]{1,253}):([0-9]{1,5})(?:[?#].*)?", endpoint) if isinstance(endpoint, str) else None
        if not match:
            continue
        key = (match.group(1), int(match.group(2)))
        cached = _ENDPOINT_CACHE.get(key)
        if cached is None or time.monotonic() - cached[0] > 300:
            try:
                addresses = {item[4][0] for item in socket.getaddrinfo(key[0], key[1], socket.AF_INET, socket.SOCK_STREAM)}
            except OSError:
                addresses = set()
            cached = _ENDPOINT_CACHE[key] = (time.monotonic(), addresses)
        resolved.update((address, key[1]) for address in cached[1])
    return resolved


DEVICE_NAMES_PATH = Path(os.environ.get("EFDI_DEVICE_NAMES_PATH", "/zenoh-config/device-names.json"))
_PEER_NAMES: dict = {"at": 0.0, "names": {}, "self": None}
_LOCAL_HOSTS: dict[str, dict] = {}          # router zid -> {"host", "port"}; filled by this pod's own observation, never published


def _netbird_names() -> dict[str, str]:
    """NetBird IP -> name, from the host control agent, cached for a minute. Empty when the agent or NetBird does not answer."""
    if time.monotonic() - _PEER_NAMES["at"] > 60:
        try:
            reply = _control("/v1/netbird/peers")
            names = reply.get("peers") or {}
            own = reply.get("self") if isinstance(reply.get("self"), str) else None
        except Exception:
            names, own = {}, None
        _PEER_NAMES.update(at=time.monotonic(), self=own, names={k: v for k, v in names.items() if isinstance(k, str) and isinstance(v, str)})
    return _PEER_NAMES["names"]


def _device_names() -> dict[str, str]:
    """Address -> name: the list the operator's inventory gives this gateway, then NetBird. The list also knows LAN addresses, which NetBird does not.
    It only names what the map shows; who may connect is decided by certificates."""
    try:
        listed = json.loads(DEVICE_NAMES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        listed = {}
    listed = listed if isinstance(listed, dict) else {}
    return {**_netbird_names(), **{address: name for address, name in listed.items() if isinstance(name, str) and name}}


_LINK_PREV: dict[tuple, tuple[float, int, int]] = {}      # (remote ip, remote port) -> (time, bytes sent, bytes received) at the previous look


def link_rates(links: list[dict], now: float, prev: dict) -> dict[tuple, dict]:
    """Per link (keyed by the remote address): total bytes each way and bytes per second since the previous look; `prev` is updated.
    A counter that went down (the connection was replaced) restarts from zero; the first look has totals and no rate."""
    out: dict[tuple, dict] = {}
    seen = set()
    for link in links:
        key = (link["remote"][0], link["remote"][1])
        seen.add(key)
        sent, received = int(link.get("bytes_sent", 0)), int(link.get("bytes_received", 0))
        before = prev.get(key)
        rate_s = rate_r = None
        if before is not None and now - before[0] >= 1 and sent >= before[1] and received >= before[2]:
            rate_s, rate_r = (sent - before[1]) / (now - before[0]), (received - before[2]) / (now - before[0])
        if before is None or now - before[0] >= 1:
            prev[key] = (now, sent, received)
        out[key] = {"sent": sent, "received": received, "sent_per_s": None if rate_s is None else round(rate_s), "received_per_s": None if rate_r is None else round(rate_r)}
    for key in [k for k in prev if k not in seen]:
        del prev[key]
    return out


def _link_traffic() -> dict[tuple, dict]:
    """Byte counters of this host's Zenoh TCP links from the host control agent; empty when it cannot answer (then the UI shows no link figures)."""
    try:
        reply = _control("/v1/links")
        links = reply.get("links") if reply.get("available") else []
        return link_rates([l for l in links or [] if isinstance(l, dict) and isinstance(l.get("remote"), list) and len(l["remote"]) == 2], time.time(), _LINK_PREV)
    except Exception:
        return {}


def _remember_hosts(neighbors: list[dict], upstream: set[tuple[str, int]] = frozenset()) -> None:
    """Map each directly linked router to its name and drop the raw address, so IPs are not published mesh-wide.

    A router this pod dials (its address and port are one of the configured connect endpoints) is an upstream router; a router
    that dialled in is an edge router. Both facts stay local, like the name.
    """
    names = _device_names()
    traffic = _link_traffic()
    hosts: dict[str, dict] = {}
    for neighbor in neighbors:
        address = neighbor.pop("address", None)
        if not address or neighbor.get("whatami") != "router":
            continue
        info = {"layer": "upstream" if tuple(address) in upstream else "edge"}
        if tuple(address) in traffic:
            info["link"] = traffic[tuple(address)]            # local only, like the name: counters of this host's own socket
        if address[0] in names:
            info.update(host=names[address[0]], port=address[1])
        hosts[neighbor["router_zid"]] = info
    _LOCAL_HOSTS.clear()
    _LOCAL_HOSTS.update(hosts)


def _neighbors_from_router_record(payload: object) -> list[dict]:
    """Extract router peers from Zenoh 1.9's aggregate router record."""
    if not isinstance(payload, dict) or not isinstance(payload.get("sessions"), list):
        return []
    neighbors = []
    for item in payload["sessions"][:512]:
        if not isinstance(item, dict) or item.get("whatami") not in {"router", "peer"}:
            continue
        peer = item.get("peer")
        if not isinstance(peer, str) or not re.fullmatch(r"[0-9a-fA-F]{1,64}", peer):
            continue
        links = item.get("links")
        links = links if isinstance(links, list) else []
        protocols = set()
        for link in links[:128]:
            if not isinstance(link, dict):
                continue
            for locator in (link.get("src"), link.get("dst")):
                if not isinstance(locator, str):
                    continue
                protocol = locator.split("/", 1)[0].lower()
                if re.fullmatch(r"[a-z0-9-]{1,16}", protocol):
                    protocols.add(protocol)
        neighbors.append({
            "router_zid": peer,
            "address": _remote_address(links),
            "whatami": item.get("whatami"),
            "link_count": len(links),
            "protocols": sorted(protocols),
            "local": any(
                isinstance(link, dict) and any(
                    isinstance(locator, str) and locator.startswith(_LOOPBACK_LOCATORS)
                    for locator in (link.get("src"), link.get("dst"))
                )
                for link in links[:128]
            ),
        })
    return neighbors


def _observed_neighbors(session: "zenoh.Session") -> tuple[str | None, list[dict]]:
    """Read established router links from this router's admin space.

    This is a read-only query over the local session. Discovery metadata is
    intentionally limited to peer ZID, whatami, link count, and protocol; IP
    addresses and arbitrary admin-space payloads are not republished mesh-wide.
    """
    zid = _router_zid(session)
    if not zid:
        return None, []
    neighbors: dict[str, dict] = {}
    try:
        replies = list(session.get(
            f"@/{zid}/router/transport/unicast/**",
            target=zenoh.QueryTarget.ALL,
            timeout=5,
        ))
    except Exception:
        return zid, []
    for reply in replies:
        if not reply.ok:
            continue
        match = _PEER_RE.match(str(reply.ok.key_expr))
        if not match:
            continue
        peer_zid = match.group(1)
        if not re.fullmatch(r"[0-9a-fA-F]{1,64}", peer_zid):
            continue
        try:
            payload = json.loads(bytes(reply.ok.payload).decode())
        except (ValueError, UnicodeDecodeError):
            payload = {}
        whatami = payload.get("whatami", "unknown") if isinstance(payload, dict) else "unknown"
        if not isinstance(whatami, str) or len(whatami) > 16:
            whatami = "unknown"
        links = payload.get("links") if isinstance(payload, dict) else None
        link_count = len(links) if isinstance(links, list) else None
        current = neighbors.setdefault(peer_zid, {
            "router_zid": peer_zid,
            "whatami": whatami,
            "link_count": link_count,
            "protocols": [],
        })
        current["protocols"] = sorted(set(current["protocols"]) | set(_peer_protocols(payload)))

    # Zenoh 1.9 exposes established sessions in the aggregate router record;
    # older versions also exposed transport/unicast subkeys. Merge both so the
    # topology map reflects actual links across the supported runtime shape.
    try:
        aggregate_replies = list(session.get(
            f"@/{zid}/router",
            target=zenoh.QueryTarget.ALL,
            timeout=5,
        ))
    except Exception:
        aggregate_replies = []
    for reply in aggregate_replies:
        if not reply.ok:
            continue
        try:
            payload = json.loads(bytes(reply.ok.payload).decode())
        except (ValueError, UnicodeDecodeError):
            continue
        for neighbor in _neighbors_from_router_record(payload):
            current = neighbors.setdefault(neighbor["router_zid"], neighbor)
            current["protocols"] = sorted(
                set(current.get("protocols", [])) | set(neighbor["protocols"])
            )
            current["link_count"] = max(
                current.get("link_count") or 0,
                neighbor["link_count"],
            )
            current["local"] = bool(current.get("local")) or neighbor["local"]
            if neighbor.get("address") and not current.get("address"):
                current["address"] = neighbor["address"]
    return zid, sorted(neighbors.values(), key=lambda item: item["router_zid"])


def _local_router_records(session: "zenoh.Session", neighbors: list[dict]) -> list[dict]:
    """Links of every other router running next to this one (linked over loopback).

    An additional router on this host is
    not visible in this router's own record: it shows up only as one loopback neighbour. Its admin space is asked
    through this router so its upstream links can be drawn too. Read-only; a router that does not answer is listed
    without links.
    """
    records = []
    for neighbor in neighbors:
        if neighbor.get("whatami") != "router" or not neighbor.get("local"):
            continue
        peer_zid = neighbor["router_zid"]
        peer_links: dict[str, dict] = {}
        try:
            replies = list(session.get(f"@/{peer_zid}/router", target=zenoh.QueryTarget.ALL, timeout=3))
        except Exception:
            replies = []
        for reply in replies:
            if not reply.ok:
                continue
            try:
                payload = json.loads(bytes(reply.ok.payload).decode())
            except (ValueError, UnicodeDecodeError):
                continue
            for item in _neighbors_from_router_record(payload):
                peer_links.setdefault(item["router_zid"], item)
        records.append({"router_zid": peer_zid, "neighbors": sorted(peer_links.values(), key=lambda i: i["router_zid"])})
        if len(records) >= _MAX_LOCAL_ROUTERS:
            break
    return records


async def _own_fact(session: "zenoh.Session") -> dict:
    async with SessionLocal() as db:
        result = await db.execute(select(FederatedChild.namespace))
        children = sorted(result.scalars().all())[:_MAX_CHILDREN]
        # Without the router CA and policy-signer files (not provided on every pod) there is no trust chain to attach and nothing
        # to sign with. The pod must still show the routers it observes itself, so this is optional here; only the signed
        # publish to the rest of the mesh needs it.
        try:
            authority = await ensure_local_authority(db)
            trust_chain = await export_trust_chain(db, authority)
        except (HTTPException, TrustStoreError) as exc:
            trust_chain = None
            _note_once("no trust chain, not publishing to the mesh: {}".format(getattr(exc, "detail", exc)))
    loop = asyncio.get_running_loop()
    zid, neighbors = await loop.run_in_executor(None, _observed_neighbors, session)
    local_routers = await loop.run_in_executor(None, _local_router_records, session, neighbors)
    try:
        config_fields = read_fields().model_dump()
    except (OSError, ValueError, KeyError, TypeError):
        config_fields = None
    endpoints = await loop.run_in_executor(
        None, _resolve_endpoints,
        list((config_fields or {}).get("fabric_endpoints") or [(config_fields or {}).get("fabric_endpoint", "")])
        + list((config_fields or {}).get("swarm_endpoints") or []),
    )
    await loop.run_in_executor(None, _remember_hosts, neighbors, endpoints)
    for record in local_routers:
        for neighbor in record["neighbors"]:
            neighbor.pop("address", None)
    parent_namespace = _parent_namespace()
    return {
        "namespace": _OWN_NAMESPACE,
        "router_zid": zid,
        "parent_namespace": parent_namespace,
        "role": "pod" if parent_namespace else "hq",
        "children": children,
        "healthy": zid is not None,
        "neighbors": neighbors,
        "local_routers": local_routers,
        "config_fields": config_fields,
        "trust_chain": trust_chain,
        "version": int(time.time()),
        "ts": time.time(),
    }


_NOTED: set[str] = set()


def _note_once(message: str) -> None:
    if message not in _NOTED:
        _NOTED.add(message)
        print(f"[topology] {message}", flush=True)


def _record_own_fact(fact: dict) -> None:
    """Feed our own fact into the local store, so a single-node deployment (or the publishing node itself) always appears."""
    normalized = _normalize_fact(fact)
    if normalized is not None:
        with _TOPOLOGY_LOCK:
            _TOPOLOGY[_OWN_NAMESPACE] = {"fact": normalized, "last_seen": time.monotonic(), "verified": True}


def _open_session() -> "zenoh.Session":
    return open_local_session()


def _normalize_fact(fact: dict) -> dict | None:
    namespace = fact.get("namespace")
    if not isinstance(namespace, str) or not _NAMESPACE_RE.fullmatch(namespace):
        return None
    router_zid = fact.get("router_zid")
    if router_zid is not None and (
        not isinstance(router_zid, str) or not re.fullmatch(r"[0-9a-fA-F]{1,64}", router_zid)
    ):
        router_zid = None
    parent = fact.get("parent_namespace")
    if parent is not None and (not isinstance(parent, str) or not _NAMESPACE_RE.fullmatch(parent)):
        parent = None
    role = fact.get("role", "pod")
    if not isinstance(role, str) or len(role) > 32:
        role = "pod"
    children = fact.get("children", [])
    if not isinstance(children, list):
        children = []
    children = [
        child for child in children
        if isinstance(child, str) and _NAMESPACE_RE.fullmatch(child)
    ][: _MAX_CHILDREN]
    version = fact.get("version", 0)
    if not isinstance(version, int) or isinstance(version, bool):
        version = 0
    timestamp = fact.get("ts", 0.0)
    if not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool):
        timestamp = 0.0
    config_fields = fact.get("config_fields")
    try:
        parsed_fields = ConfigFields.model_validate(config_fields)
        config_fields = (
            parsed_fields.model_dump()
            if parsed_fields.partner_namespace == namespace
            else None
        )
    except (ValueError, TypeError):
        config_fields = None
    return {
        "namespace": namespace,
        "router_zid": router_zid,
        "parent_namespace": parent,
        "role": role,
        "children": children,
        "healthy": bool(fact.get("healthy", False)),
        "neighbors": _safe_neighbors(fact.get("neighbors")),
        "local_routers": _safe_local_routers(fact.get("local_routers")),
        "config_fields": config_fields,
        "version": version,
        "ts": float(timestamp),
    }


def _handle_topology_sample(loop: asyncio.AbstractEventLoop, sample):
    """Schedule signature verification away from Zenoh's callback thread."""
    payload = bytes(sample.payload)
    if len(payload) > _MAX_FACT_BYTES:
        return
    try:
        envelope = json.loads(payload.decode())
    except (ValueError, UnicodeDecodeError):
        return
    # Attacker-reachable bytes can parse to a
    # non-dict top-level value that still succeeds json.loads.
    if not isinstance(envelope, dict):
        return
    prefix = _prefix().strip("/")
    key = str(sample.key_expr)
    expected_suffix = "/@topology"
    if not (key.startswith(prefix + "/") and key.endswith(expected_suffix)):
        return
    topic_namespace = key[len(prefix) + 1:-len(expected_suffix)]
    asyncio.run_coroutine_threadsafe(
        _verify_and_record_topology(topic_namespace, envelope), loop
    )


async def _verify_and_record_topology(topic_namespace: str, envelope: dict) -> None:
    async with SessionLocal() as db:
        if topic_namespace == _OWN_NAMESPACE:
            try:
                signer_pem = _POLICY_CERT.read_bytes()
            except OSError:
                return
        else:
            payload = envelope.get("payload")
            proof = payload.get("trust_chain") if isinstance(payload, dict) else None
            anchor_data = proof.get("anchor") if isinstance(proof, dict) else None
            anchor_identity = anchor_data.get("identity_uri") if isinstance(anchor_data, dict) else None
            if not isinstance(anchor_identity, str):
                return
            anchor = (await db.execute(select(TrustAuthority).where(
                TrustAuthority.identity_uri == anchor_identity,
                TrustAuthority.parent_id.is_(None),
            ))).scalar_one_or_none()
            if anchor is None:
                return
            revoked = set((await db.execute(select(Revocation.target_reference).where(
                Revocation.state == "active"
            ))).scalars().all())
            try:
                authority = verify_trust_chain(
                    proof,
                    anchor,
                    revoked_references=revoked,
                )
            except TrustStoreError:
                return
            expected_identity = router_identity(f"{_prefix().strip('/')}/{topic_namespace}")
            if (
                authority.identity_uri != expected_identity
                or authority.effective_grant is None
                or ControlAction.TOPOLOGY not in authority.effective_grant.control
            ):
                return
            signer_pem = authority.policy_signer_cert_pem.encode()
        try:
            fact = verify_envelope(envelope, signer_pem, purpose="topology")
        except FederationVerifyError:
            return
    normalized = _normalize_fact(fact)
    if normalized is None or topic_namespace != normalized["namespace"]:
        return
    ns = normalized["namespace"]
    with _TOPOLOGY_LOCK:
        now = time.monotonic()
        for old_ns, entry in list(_TOPOLOGY.items()):
            if now - entry["last_seen"] > _STALE_AFTER_S * 4:
                _TOPOLOGY.pop(old_ns, None)
        if ns not in _TOPOLOGY and len(_TOPOLOGY) >= _MAX_NODES:
            oldest = min(_TOPOLOGY, key=lambda name: _TOPOLOGY[name]["last_seen"])
            _TOPOLOGY.pop(oldest, None)
        _TOPOLOGY[ns] = {"fact": normalized, "last_seen": now, "verified": True}


async def _publish_loop(session: "zenoh.Session"):
    """Publish and reload the local subscription when router config changes."""
    current_fingerprint = config_fingerprint()
    listening: set[str] = set()
    try:
        while True:
            try:
                new_fingerprint = config_fingerprint()
                if new_fingerprint != current_fingerprint:
                    replacement = _open_session()
                    loop = asyncio.get_running_loop()
                    replacement.declare_subscriber(
                        _wildcard(), lambda sample, current_loop=loop: _handle_topology_sample(current_loop, sample)
                    )
                    replacement.declare_subscriber(_STREAMS_KEY, handle_streams_sample)
                    old_session = session
                    session, listening = replacement, set()
                    current_fingerprint = new_fingerprint
                    old_session.close()
                    print(f"[topology] reloaded local session on {_wildcard()}", flush=True)

                listen_to(session, fleet_inventory.edge_targets(), listening)
                fact = await _own_fact(session)
                _record_own_fact(fact)
                await asyncio.get_running_loop().run_in_executor(None, c2_nodes)      # a rate needs an earlier look, also with no browser open
                if fact.get("trust_chain") is not None:
                    signature = sign_payload(fact, _POLICY_KEY.read_bytes(), purpose="topology")
                    payload = json.dumps(
                        {"payload": fact, "signature": signature}, separators=(",", ":")
                    ).encode()
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(None, session.put, _own_topic(), payload)
            except Exception as exc:  # never let a transient error kill the loop
                print(f"[topology] publish failed: {exc}", flush=True)
            await asyncio.sleep(_PUBLISH_INTERVAL_S)
    finally:
        session.close()


def start_topology(loop: asyncio.AbstractEventLoop) -> "tuple[zenoh.Session, asyncio.Task] | tuple[None, None]":
    """Open the shared session, subscribe to the mesh-wide topology wildcard,
    and start the periodic self-publish. Returns (session, task) for shutdown,
    or (None, None) if this pod has no namespace configured or Zenoh is not
    reachable yet — this runs unguarded inside FastAPI's lifespan startup,
    so a transient connect failure here must degrade gracefully rather than
    take the whole admin API process down with it."""
    if not _OWN_NAMESPACE:
        print("[topology] PARTNER_NAMESPACE unset — topology publisher/subscriber not started", flush=True)
        return None, None
    try:
        session = _open_session()
    except Exception as exc:
        print(f"[topology] Zenoh connect failed, topology publisher/subscriber not started: {exc}", flush=True)
        return None, None
    session.declare_subscriber(_wildcard(), lambda sample: _handle_topology_sample(loop, sample))
    session.declare_subscriber(_STREAMS_KEY, handle_streams_sample)
    task = loop.create_task(_publish_loop(session))
    print(f"[topology] publishing on {_own_topic()}, subscribed on {_wildcard()}", flush=True)
    return session, task


def _layer(node: dict, info: dict | None) -> str:
    """Column of the map, left to right: edge routers, the gateway (reported pods) and the routers it dials."""
    if node.get("reported", True) and node.get("role") == "hq":
        return "gateway"
    if node.get("local_to"):
        return "upstream"                       # an extra router on the gateway's own host
    if info and info.get("layer"):
        return info["layer"]
    return "edge" if node.get("reported", True) else "upstream"


def _snapshot_nodes() -> list[dict]:
    now = time.monotonic()
    with _TOPOLOGY_LOCK:
        entries = [
            (namespace, entry["fact"].copy(), now - entry["last_seen"], bool(entry.get("verified")))
            for namespace, entry in _TOPOLOGY.items()
        ]

    nodes = []
    for namespace, fact, age, verified in entries:
        nodes.append({
            "namespace": namespace,
            "router_zid": fact.get("router_zid"),
            "parent_namespace": fact.get("parent_namespace"),
            "role": fact.get("role", "pod"),
            "reported": True,
            "verified": verified,
            "children": fact.get("children", []),
            "healthy": bool(fact.get("healthy", False)),
            "online": age < _STALE_AFTER_S,
            "last_seen_seconds": round(age, 1),
            "neighbors": _safe_neighbors(fact.get("neighbors")),
            "local_routers": _safe_local_routers(fact.get("local_routers")),
            "config_fields": fact.get("config_fields"),
            "config_status": None,
            "config_status_version": None,
            "config_status_at": None,
        })
    nodes.sort(key=lambda node: node["namespace"])
    return nodes


def _safe_neighbors(value: object) -> list[dict]:
    """Keep only bounded, display-safe neighbor metadata from a fact."""
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:128]:
        if not isinstance(item, dict):
            continue
        zid = item.get("router_zid")
        if not isinstance(zid, str) or not re.fullmatch(r"[0-9a-fA-F]{1,64}", zid):
            continue
        whatami = item.get("whatami", "unknown")
        if not isinstance(whatami, str) or len(whatami) > 16:
            whatami = "unknown"
        link_count = item.get("link_count")
        if not isinstance(link_count, int) or not 0 <= link_count <= 128:
            link_count = None
        protocols = item.get("protocols")
        if not isinstance(protocols, list):
            protocols = []
        protocols = sorted({
            protocol.lower() for protocol in protocols[:8]
            if isinstance(protocol, str) and re.fullmatch(r"[a-z0-9-]{1,16}", protocol.lower())
        })
        result.append({
            "router_zid": zid,
            "whatami": whatami,
            "link_count": link_count,
            "protocols": protocols,
        })
    return result


def _safe_local_routers(value: object) -> list[dict]:
    """Bounded, display-safe records of the extra routers running beside a node's own router."""
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:_MAX_LOCAL_ROUTERS]:
        if not isinstance(item, dict):
            continue
        zid = item.get("router_zid")
        if not isinstance(zid, str) or not re.fullmatch(r"[0-9a-fA-F]{1,64}", zid):
            continue
        result.append({"router_zid": zid, "neighbors": _safe_neighbors(item.get("neighbors"))})
    return result


def _transport_edges(nodes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Return transport edges and synthetic nodes for observed unknown peers."""
    by_zid = {
        node["router_zid"]: node["namespace"]
        for node in nodes
        if isinstance(node.get("router_zid"), str)
    }
    existing = {node["namespace"] for node in nodes}
    for node in list(nodes):
        for local in node.get("local_routers", []):
            if local["router_zid"] in by_zid:
                continue
            synthetic = f"router:{local['router_zid'][:16]}"
            if synthetic in existing:
                continue
            nodes.append({
                "namespace": synthetic,
                "router_zid": local["router_zid"],
                "parent_namespace": None,
                "role": "peer",
                "children": [],
                "healthy": True,
                "online": True,
                "last_seen_seconds": 0,
                "neighbors": local["neighbors"],
                "local_to": node["namespace"],
                "config_fields": None,
                "reported": False,
                "config_status": None,
                "config_status_version": None,
                "config_status_at": None,
            })
            existing.add(synthetic)
            by_zid[local["router_zid"]] = synthetic
    for node in list(nodes):
        for neighbor in node.get("neighbors", []):
            peer_zid = neighbor["router_zid"]
            if peer_zid in by_zid:
                continue
            synthetic = f"router:{peer_zid[:16]}"
            if synthetic not in existing:
                nodes.append({
                    "namespace": synthetic,
                    "router_zid": peer_zid,
                    "parent_namespace": None,
                    "role": "peer",
                    "children": [],
                    "healthy": True,
                    "online": True,
                    "last_seen_seconds": 0,
                    "neighbors": [],
                    "config_fields": None,
                    "reported": False,
                    "config_status": None,
                    "config_status_version": None,
                    "config_status_at": None,
                })
                existing.add(synthetic)
                by_zid[peer_zid] = synthetic

    edge_by_pair: dict[tuple[str, str], dict] = {}
    for node in nodes:
        source = node["namespace"]
        for neighbor in node.get("neighbors", []):
            target = by_zid.get(neighbor["router_zid"])
            if not target or target == source:
                continue
            pair = tuple(sorted((source, target)))
            edge = edge_by_pair.setdefault(pair, {
                "source": pair[0],
                "target": pair[1],
                "protocols": [],
                "observers": [],
            })
            edge["protocols"] = sorted(set(edge["protocols"]) | set(neighbor["protocols"]))
            if source not in edge["observers"]:
                edge["observers"].append(source)
    return nodes, sorted(edge_by_pair.values(), key=lambda edge: (edge["source"], edge["target"]))


def pending_edges(listed: list[str], registry: list[dict], answered: set[str], seen: set[str]) -> list[dict]:
    """Edge routers this gateway expects but has not heard yet, as map cards: the names on the Router settings page (Edge routers) and the fleet
    registry rows still waiting for a first contact (issued / in_transit / delivered). A router that answered a status poll or is already
    on the map is not pending; a revoked one is not shown. Matching is by identity() (certificate name, or the full root behind a T2)."""
    last = identity
    seen_short = {last(name) for name in seen}
    answered_short = {last(name) for name in answered}
    revoked = {last(row["name"]) for row in registry if row["state"] == "revoked"}
    waiting = {last(row["name"]): row for row in registry if row["state"] in ("issued", "in_transit", "delivered")}
    cards: dict[str, dict] = {}
    for name in listed:
        key = last(name)
        if key in seen_short or key in answered_short or key in revoked:
            continue
        row = waiting.get(key)
        cards[key] = {"namespace": name, "pending": row["state"] if row else "listed", "note": row["note"] if row else ""}
    for key, row in waiting.items():
        if key in seen_short or key in answered_short or key in cards:
            continue
        cards[key] = {"namespace": row["name"], "pending": row["state"], "note": row["note"]}
    return [_edge_card(card["namespace"], pending=card["pending"], pending_note=card["note"]) for card in sorted(cards.values(), key=lambda c: c["namespace"])]


def answered_behind(listed: list[str], views: dict[str, dict], seen: set[str]) -> list[dict]:
    """Cards of the listed edge routers behind a T2 that answered a status poll: they have no link to this gateway, so nothing else puts them on the
    map. Online until the inventory calls them silent (fleet_inventory.SILENT_AFTER_S)."""
    cards = []
    for root in listed:
        view = views.get(root)
        if not behind(root) or root in seen or not view or view["coverage"] == "never":
            continue
        cards.append(_edge_card(root, behind=behind(root), online=view["coverage"] == "observed", healthy=view["health"] == "ok", last_seen_seconds=view["age_s"]))
    return cards


def _edge_card(root: str, **known) -> dict:
    """An edge router that this gateway has no link to."""
    return {
        "namespace": root, "router_zid": None, "parent_namespace": None, "role": "pod", "reported": False, "verified": False,
        "children": [], "healthy": False, "online": False, "last_seen_seconds": 0, "neighbors": [], "local_routers": [],
        "config_fields": None, "config_status": None, "config_status_version": None, "config_status_at": None, "layer": "edge", **known,
    }


async def _linkless_nodes(nodes: list[dict]) -> list[dict]:
    from .models import FleetRegistry, FleetReport
    async with SessionLocal() as db:
        registry = [{"name": r.name, "state": r.state, "note": r.note} for r in (await db.execute(select(FleetRegistry))).scalars().all()]
        answered = {r.target for r in (await db.execute(select(FleetReport))).scalars().all() if r.reported_at is not None}
        views = await fleet_inventory.current_views(db)
    listed, seen = fleet_inventory.edge_targets(), {node["namespace"] for node in nodes}
    return pending_edges(listed, registry, answered, seen) + answered_behind(listed, views, seen)


@router.get("")
async def get_topology(_=Depends(require_role("readonly", "admin", "superadmin"))):
    """All known topology facts, newest-seen state, with a staleness flag so the
    UI can grey out nodes that stopped publishing."""
    nodes = _snapshot_nodes()
    nodes, transport_edges = _transport_edges(nodes)
    shared = {}
    for info in _LOCAL_HOSTS.values():
        if info.get("host"):
            shared[info["host"]] = shared.get(info["host"], 0) + 1
    _netbird_names()
    for node in nodes:
        info = _LOCAL_HOSTS.get(node.get("router_zid") or "")
        if node.get("role") == "hq" and node.get("reported", True) and _PEER_NAMES["self"]:
            node["host"] = _PEER_NAMES["self"]          # the gateway's own NetBird name
        elif info and info.get("host"):
            node["host"] = info["host"]
            node["host_port"] = info["port"] if shared[info["host"]] > 1 else None      # shown only when one host runs several routers
        node["layer"] = _layer(node, info)
        if info and info.get("link") and node["layer"] in {"edge", "upstream"}:
            node["link"] = info["link"]
        if node["layer"] == "edge":
            node["streams"] = edge_streams(node.get("router_zid"))
    # Port of a link this pod dialled (upstream routers), from the local address cache only: it is not published, and a
    # router that dialled in comes from an ephemeral port, so edge links carry no port.
    layer_of = {node["namespace"]: node["layer"] for node in nodes}
    host_of = {node["namespace"]: _LOCAL_HOSTS.get(node.get("router_zid") or "") for node in nodes}
    for edge in transport_edges:
        for end in (edge["source"], edge["target"]):
            info = host_of.get(end)
            if info and info.get("port") and layer_of.get(end) in {"upstream"}:
                edge["ports"] = [info["port"]]
    gateway = next((node["namespace"] for node in nodes if node["layer"] == "gateway"), None)
    try:
        nodes.extend(await _linkless_nodes(nodes))        # edge routers without a link here: not heard yet, or behind a T2
    except Exception as error:                          # the map must load without them
        print(f"[topology] pending edge routers unavailable: {error}", flush=True)
    for c2 in await asyncio.get_running_loop().run_in_executor(None, c2_nodes):
        c2["hostname"] = _device_names().get(c2.get("host") or "")      # name of the C2 machine when its address is known
        nodes.append(c2)
        if gateway:
            transport_edges.append({"source": gateway, "target": c2["namespace"], "protocols": ["push", "pull"], "observers": [gateway]})
    async with SessionLocal() as db:
        revision_result = await db.execute(
            select(ConfigRevision).order_by(ConfigRevision.created_at.desc()).limit(_MAX_NODES)
        )
        revisions = {}
        for revision in revision_result.scalars().all():
            revisions.setdefault(revision.target_namespace, revision)
    for node in nodes:
        revision = revisions.get(node["namespace"])
        if revision is not None:
            node["config_status"] = revision.state
            node["config_status_version"] = revision.version
            node["config_status_at"] = (
                revision.completed_at or revision.created_at
            ).isoformat()
    return {
        "nodes": nodes,
        "transport_edges": transport_edges,
        "generated_at": time.time(),
        "publish_interval_s": _PUBLISH_INTERVAL_S,
        "stale_after_s": _STALE_AFTER_S,
    }
