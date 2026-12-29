"""The router's settings and its file: the `ConfigFields` model, how it is rendered into the router config, how a live config reads back
into it, the namespace prefixes and the paths. Other modules read the live config through read_text() or read_fields()."""

from __future__ import annotations

import os
import re
from pathlib import Path

import json5
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from .router_access import (
    EDGE_ROOT_RE, EDGE_RULE_SUFFIXES, EDGE_SUFFIX, behind, data_topic_root, edge_acl, split_gateway_peer, split_partner, split_upstream_limit, touches_tracks,
)

# Mounted read-write from ${POD_STATE_DIR}/zenoh — same file zenoh-router itself
# reads from (see compose/docker-compose.yml).
CONFIG_PATH = os.environ.get("ZENOH_CONFIG_PATH", "/zenoh-config/config.json5")
ROUTER_TLS_DIR = os.path.join(os.path.dirname(CONFIG_PATH), "tls")   # the router's certificates, next to its config
CRL_PATH = os.path.join(ROUTER_TLS_DIR, "crl.pem")                   # written by scripts/pki/efdi-crl-fetch (scripts/install-crl-fetch.sh)

# Read-only mount of the repo's own examples/zenoh-router.json5.tmpl, the single source of the config's structure. Rendering from it
# (instead of hand-editing the live JSON5) means a saved config can never drift from that structure: only the templated values change.
TEMPLATE_PATH = os.environ.get("ZENOH_TEMPLATE_PATH", "/zenoh-config-template/zenoh-router.json5.tmpl")


# Paths inside the zenoh-router container — fixed by the compose volume layout,
# never user-editable (see the examples/zenoh-router.json5.tmpl header).
# Zenoh 1.x applies one TLS identity to the whole router session.  Keep the
# credential choices server-side and named, rather than accepting paths from
# the WebUI.  A profile switch therefore changes the endpoint identity as one
# atomic configuration change; mixed-trust endpoints still require separate
# router processes.
TLS_PROFILES = {
    # This pod's own identity, the one to use in production. api/certs_bootstrap.py writes an uploaded or issued CA/cert/key to these
    # exact paths and then applies this profile name, so change neither without the other.
    "efdi": {
        "label": "EFDI",
        "publish_cert_dir": "efdi",
        "publish_root_ca": "efdi-ca-root.pem",
        "publish_client_cert": "{client_cn}-cert.pem",
        "publish_client_key": "{client_cn}-key.pem",
        "listen_certificate": "/etc/zenoh/tls/pod-cert.pem",
        "listen_private_key": "/etc/zenoh/tls/pod-key.pem",
        "connect_certificate": "/etc/zenoh/tls/pod-cert.pem",
        "connect_private_key": "/etc/zenoh/tls/pod-key.pem",
        "root_ca": "/etc/zenoh/tls/ca-roots.pem",
    },
    # No cert/key material at all, by design — the genuinely plaintext
    # option. Confirmed live against a real zenohd
    # (eclipse/zenoh:1.9.0): empty transport.link.tls paths + enable_mtls
    # false do not stop the router starting as long as every listen/connect
    # endpoint uses tcp:// rather than tls:// — Zenoh does not eagerly
    # validate an unused transport link's cert paths. render()
    # switches the mesh-facing listen endpoint's scheme to tcp:// for any
    # profile with plaintext=True; do not add cert fields to this entry, the
    # whole point is that the sandbox has none.
    "plaintext": {
        "label": "Plaintext (tests only)",
        "plaintext": True,
        "publish_cert_dir": None,
        "publish_root_ca": None,
        "publish_client_cert": None,
        "publish_client_key": None,
        "listen_certificate": "",
        "listen_private_key": "",
        "connect_certificate": "",
        "connect_private_key": "",
        "root_ca": "",
    },
}


# The name before 2026-12-28. An installed compose/.env (EFDI_LOCAL_FABRIC_PROFILE) and an open page of the old version still send it.
_OLD_PROFILE_NAMES = {"ltu-local": "plaintext"}


def tls_profile_name(name: str) -> str:
    """The key of TLS_PROFILES for a name from outside. Raises ValueError for an unknown one."""
    name = _OLD_PROFILE_NAMES.get(name, name)
    if name not in TLS_PROFILES:
        raise ValueError(f"unknown TLS profile: {name}")
    return name


# Namespace/endpoint values get embedded directly inside JSON5 string literals
# in the rendered config — restrict the charset so a value can't break out of
# the string or inject extra JSON5 structure.
SAFE_NAMESPACE_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
SAFE_ENDPOINT_RE = re.compile(r"^[A-Za-z0-9._/:-]+$")

# Swarm routers (new EFDI root, guide 2.7): Zenoh reads TLS settings per connect endpoint after '#', so only this dial trusts the new
# root (fetched and fingerprint-checked by scripts/pki/request-cert.sh), presents the connect certificate from the node CA and checks
# the server name. The listener and every other dial keep ca-roots.pem / pod-cert.pem, so the new root never admits anyone inbound.
# Fixed server-side paths, never taken from the WebUI. shortcut: the string is matched exactly when the live config is read back, so a
# change to it makes every live config that has a swarm endpoint unreadable after an update; accept the old string in extract first.
SWARM_TLS = ("#root_ca_certificate_file=/etc/zenoh/tls/swarm/efdi-ca-root.pem;"
              "connect_certificate_file=/etc/zenoh/tls/swarm/connect-cert.pem;"
              "connect_private_key_file=/etc/zenoh/tls/swarm/connect-key.pem;verify_name_on_connect=true")

# Gateway peers (Router settings page "Gateway peers"): the other gateways of this prefix, linked to this one directly so they replicate without any rule on the
# swarm. A peer's dial endpoint carries this marker so the live config reads back which endpoint belongs to which peer; zenohd ignores the key and
# the link keeps the global TLS settings (pod certificate, ca-roots.pem). shortcut: matched exactly on read-back, like SWARM_TLS.
PEER_MARK = "#efdi_gateway_peer="


MAX_FABRIC_ENDPOINTS = 128   # one or two swarm routers per NATO member (32 at 2026) plus our own
MAX_PARTNERS = 128
MAX_TRUSTED_PEERS = 128      # the certificate names of those routers
MAX_EDGE_ROUTERS = 64


# Single source of truth for the org prefix — rw-mounted here, ro-mounted into
# every bridge (see namespace_prefix.py + docker-compose.yml). Writing it +
# restarting the data plane is how a WebUI prefix change goes live without
# recreating containers (their env is baked at create time).
PREFIX_FILE = os.environ.get("NAMESPACE_PREFIX_FILE", "/namespace-prefix")
_DEFAULT_PREFIX = "EFDI"
DATA_PREFIX_FILE = os.environ.get("DATA_NAMESPACE_PREFIX_FILE", "/data-topic-prefix")


def prefix() -> str:
    try:
        with open(PREFIX_FILE) as f:
            v = f.read().strip()
        if v:
            return v
    except OSError:
        pass
    return os.environ.get("NAMESPACE_PREFIX", _DEFAULT_PREFIX)


def data_prefix() -> str:
    try:
        with open(DATA_PREFIX_FILE) as f:
            return f.read().strip().strip("/")
    except OSError:
        pass
    if "DATA_NAMESPACE_PREFIX" in os.environ:
        return os.environ["DATA_NAMESPACE_PREFIX"].strip().strip("/")
    return prefix()


class ConfigFields(BaseModel):
    mtls_port: int
    local_tcp_port: int
    fabric_endpoint: str
    partner_namespace: str
    inbound_namespace: str
    namespace_prefix: str
    publish_prefix: str
    verify_name_on_connect: bool
    plugins_loading_enabled: bool
    # `fabric_endpoint` remains the compatibility/primary value used by older
    # clients. New clients may submit several explicitly configured links.
    fabric_endpoints: list[str] = Field(default_factory=list)
    # Swarm routers on the new EFDI root, dialled with SWARM_TLS. Never sent to the edge routers (fleet_intent uses fabric_endpoints).
    swarm_endpoints: list[str] = Field(default_factory=list)
    fabric_tls_profile: str = "efdi"
    # Additional QUIC listener alongside the mesh-facing TLS one, same mTLS
    # cert/key/CA (QUIC reuses the TLS 1.3 handshake — see render).
    # Off by default: this fabric's ACL was written and confirmed live
    # against TLS/TCP peers only, so a QUIC peer's link_protocols match is
    # unverified until checked against a running router (see the template's
    # "unverified" comment on the mtls-peer subject).
    enable_quic: bool = False
    quic_port: int = 7449
    # Official zenoh-plugin-mqtt inside the router: MQTT clients connect to mqtt_bind and their topics appear under
    # <data root>/raw/mqtt/ (what the mqtt translator reads). Dormant by default; the plugin library comes
    # from scripts/install-mqtt-plugin.sh. Loopback by default: open it to a network only together with TLS or a firewall.
    mqtt_enabled: bool = False
    mqtt_bind: str = "127.0.0.1:1883"
    # How long a silent link lives before the router closes it, and how many keep-alives are sent per lease. 0 = not set:
    # Zenoh's own default (10 s lease, keep_alive 4). Set it per link from its measured round trip and jitter: too short
    # and a long-latency or flapping link is cut and re-dialled, too long and a dead one stays open.
    link_lease_ms: int = 0
    link_keep_alive: int = 0

    @field_validator("link_lease_ms")
    @classmethod
    def _check_lease(cls, v: int) -> int:
        if v != 0 and not 1000 <= v <= 120000:
            raise ValueError("link_lease_ms must be 0 (Zenoh default) or between 1000 and 120000")
        return v

    @field_validator("link_keep_alive")
    @classmethod
    def _check_keep_alive(cls, v: int) -> int:
        if v != 0 and not 1 <= v <= 20:
            raise ValueError("link_keep_alive must be 0 (Zenoh default) or between 1 and 20")
        return v
    # Namespace roots of the edge routers that connect IN (for example XX/UNIT/SITE-A-EDGE; the last segment is the router's
    # certificate common name). Each one may use its own namespace and nothing of this pod's data (edge_acl).
    edge_routers: list[str] = Field(default_factory=list)
    removed_edges: list[str] = Field(default_factory=list, max_length=MAX_EDGE_ROUTERS)      # kept by edge_removal.with_removed(), never by a person
    # Certificate common names of the routers that keep full access to this pod's data (the upstream routers it dials,
    # and the like). Empty: every mTLS peer that is not an edge router keeps the broad access (older behaviour). Filled: only these
    # names do, and any other certificate, including an edge router nobody listed, is left with nothing.
    trusted_peers: list[str] = Field(default_factory=list)
    # Certificate common names of partners that may READ this pod's data (every view, raw included) and write only to the inbound
    # namespace; they can never put, delete or answer queries on the data root (edge_acl, `partner-*` rules).
    partners: list[str] = Field(default_factory=list)
    # What may not cross one trusted upstream router, by key prefix, in each direction (`edge_acl`, `upstream-*` rules). Empty: no limit.
    upstream_limits: list[str] = Field(default_factory=list)
    # Key prefixes OUTSIDE the data root that this pod publishes to a partner's router and that the partner may subscribe to (`pod-partner-share`):
    # the relay-bridge out leg (RELAY_OUT). Put, delete and declare_subscriber only, trusted upstreams and local clients. Empty: nothing is shared.
    share_keys: list[str] = Field(default_factory=list)
    # The other gateways of this prefix (`name[: endpoint]`): they mirror each other's roots and see each other's lease tokens over a direct link,
    # never through the swarm (`gateway-peers` rules in edge_acl). Per site, like Trusted peers: never synced between gateways.
    gateway_peers: list[str] = Field(default_factory=list)

    @field_validator("gateway_peers")
    @classmethod
    def _check_gateway_peers(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_TRUSTED_PEERS:
            raise ValueError(f"at most {MAX_TRUSTED_PEERS} gateway peers are allowed")
        names = set()
        for line in v:
            name, endpoint = split_gateway_peer(line)
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,255}", name):
                raise ValueError("a gateway peer starts with the other gateway's certificate common name (letters, digits, '.', '_', '-')")
            if name.lower().endswith(EDGE_SUFFIX):
                raise ValueError(f"{name} ends with {EDGE_SUFFIX}: an edge router is never a gateway peer")
            if endpoint and (not SAFE_ENDPOINT_RE.fullmatch(endpoint) or not endpoint.startswith(("tls/", "quic/"))):
                raise ValueError(f"gateway peer {name}: the endpoint is tls/<address>:<port> or quic/<address>:<port>")
            if name in names:
                raise ValueError("gateway peers must be unique")
            names.add(name)
        return v

    @model_validator(mode="after")
    def _check_gateway_peer_overlap(self):
        names = {split_gateway_peer(line)[0] for line in self.gateway_peers}
        others = (set(self.trusted_peers) | {split_partner(line)[0] for line in self.partners}
                  | {root.rsplit("/", 1)[-1] for root in self.edge_routers if not behind(root)})
        clash = sorted(names & others)
        if clash:
            raise ValueError(f"{clash[0]} is a gateway peer and also a trusted peer, partner or edge router: a certificate gets one role")
        return self

    @field_validator("share_keys")
    @classmethod
    def _check_share_keys(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_TRUSTED_PEERS:
            raise ValueError(f"at most {MAX_TRUSTED_PEERS} shared keys are allowed")
        for key in v:
            if not re.fullmatch(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*(/\*\*)?", key) or key.startswith(("@", "_")) or key.split("/")[0] in ("raw", "ctl", "_meta") or "_lease" in key.split("/"):
                raise ValueError(f"shared key {key!r}: use a plain prefix such as from/xx/org/unit/** (letters, digits, '.', '_', '-'; no '@', no wildcard at the start)")
        if len(set(v)) != len(v):
            raise ValueError("shared keys must be unique")
        return v

    @field_validator("upstream_limits")
    @classmethod
    def _check_upstream_limits(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_TRUSTED_PEERS:
            raise ValueError(f"at most {MAX_TRUSTED_PEERS} upstream limits are allowed")
        names = set()
        for line in v:
            name, out, inn, confirmed = split_upstream_limit(line)
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,255}", name):
                raise ValueError("an upstream limit starts with a certificate common name (letters, digits, '.', '_', '-')")
            if not out and not inn:
                raise ValueError(f"upstream limit of {name} has no out=... or in=... prefix")
            if name in names:
                raise ValueError("upstream limits must be unique per router")
            names.add(name)
            if any(touches_tracks(p) for p in out + inn) and not confirmed:
                raise ValueError(f"upstream limit of {name} could cut the track views (the partner feed): list only raw/, ctl/, _meta/, _history/, _backfill/ "
                                 "prefixes, or add '; confirm-tracks' if you mean it")
        return v

    @model_validator(mode="after")
    def _check_upstream_limits_trusted(self):
        for line in self.upstream_limits:
            name = split_upstream_limit(line)[0]
            if name not in self.trusted_peers:
                raise ValueError(f"upstream limit of {name}: it is not in Trusted peers (a router that is not trusted already gets nothing)")
        return self

    @field_validator("partner_namespace", "inbound_namespace", "namespace_prefix")
    @classmethod
    def _check_safe_namespace(cls, v: str) -> str:
        if not SAFE_NAMESPACE_RE.fullmatch(v):
            raise ValueError("only letters, digits, '.', '_', '/', '-' are allowed")
        return v

    @field_validator("publish_prefix")
    @classmethod
    def _check_publish_prefix(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9._/-]*", v):
            raise ValueError("only letters, digits, '.', '_', '/', '-' are allowed")
        return v.strip("/")

    @field_validator("fabric_endpoint")
    @classmethod
    def _check_safe_endpoint(cls, v: str) -> str:
        if v and not SAFE_ENDPOINT_RE.fullmatch(v):
            raise ValueError("only letters, digits, '.', '_', '/', ':', '-' are allowed")
        return v

    @field_validator("fabric_endpoints", "swarm_endpoints")
    @classmethod
    def check_safe_endpoints(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_FABRIC_ENDPOINTS:
            raise ValueError(f"at most {MAX_FABRIC_ENDPOINTS} fabric endpoints are allowed")
        if len(set(v)) != len(v):
            raise ValueError("fabric endpoints must be unique")
        for endpoint in v:
            if not endpoint or not SAFE_ENDPOINT_RE.fullmatch(endpoint):
                raise ValueError(
                    "fabric endpoints must contain only letters, digits, '.', '_', '/', ':', '-' "
                    "and must not be empty"
                )
        return v

    @field_validator("swarm_endpoints")
    @classmethod
    def _check_swarm_endpoints(cls, v: list[str]) -> list[str]:
        if any(not e.startswith("tls/") for e in v):      # the per-endpoint TLS keys were tested on tls/ only (QUIC not run)
            raise ValueError("swarm endpoints must be tls/<address>:<port>")
        return v

    @field_validator("removed_edges")
    @classmethod
    def _check_removed_edges(cls, v: list[str]) -> list[str]:
        if not all(EDGE_ROOT_RE.fullmatch(root) for root in v):
            raise ValueError("a removed edge router is a namespace root")
        return v

    @field_validator("edge_routers")
    @classmethod
    def _check_edge_routers(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_EDGE_ROUTERS:
            raise ValueError(f"at most {MAX_EDGE_ROUTERS} edge routers are allowed")
        names, roots = set(), set()
        for root in v:
            if not EDGE_ROOT_RE.fullmatch(root):
                raise ValueError("an edge router is a namespace root such as XX/UNIT/SITE-A-EDGE (letters, digits, '.', '_', '-', at least two segments)")
            name = root.rsplit("/", 1)[-1]
            if not name.lower().endswith(EDGE_SUFFIX):
                raise ValueError(f"an edge router's certificate name ends with {EDGE_SUFFIX} (layer naming: -gateway, -inter, -edge); {name} does not")
            if root.lower() in roots:
                raise ValueError(f"edge router {root} is listed twice")
            roots.add(root.lower())
            if behind(root):        # no certificate subject here: two T2s may both have a radar1-edge
                continue
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            if name in names or slug in names:
                raise ValueError("two edge routers share the same last segment (certificate common name)")
            names.update((name, slug))
        return v

    @field_validator("trusted_peers")
    @classmethod
    def _check_trusted_peers(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_TRUSTED_PEERS:
            raise ValueError(f"at most {MAX_TRUSTED_PEERS} trusted peers are allowed")
        for name in v:
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,255}", name):
                raise ValueError("a trusted peer is a certificate common name (letters, digits, '.', '_', '-')")
            if name.lower().endswith(EDGE_SUFFIX):
                raise ValueError(f"{name} ends with {EDGE_SUFFIX}: an edge router is never a trusted peer")
        if len(set(v)) != len(v):
            raise ValueError("trusted peers must be unique")
        return v

    @field_validator("partners")
    @classmethod
    def _check_partners(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_PARTNERS:
            raise ValueError(f"at most {MAX_PARTNERS} partners are allowed")
        slugs = set()
        for line in v:
            name, _scope = split_partner(line)
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,255}", name):
                raise ValueError("a partner is a certificate common name (letters, digits, '.', '_', '-')")
            if name.lower().endswith(EDGE_SUFFIX):
                raise ValueError(f"{name} ends with {EDGE_SUFFIX}: an edge router is never a partner")
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            if not slug or slug in slugs:
                raise ValueError("partners must be unique")
            slugs.add(slug)
        return v

    @model_validator(mode="after")
    def _check_partner_overlap(self):
        clash = sorted({split_partner(line)[0] for line in self.partners} & set(self.trusted_peers))
        if clash:
            raise ValueError(f"{clash[0]} is both a partner (read-only) and a trusted peer (full access): choose one")
        return self

    @field_validator("fabric_tls_profile")
    @classmethod
    def _check_tls_profile(cls, v: str) -> str:
        return tls_profile_name(v)

    @field_validator("mqtt_bind")
    @classmethod
    def _check_mqtt_bind(cls, v: str) -> str:
        if not re.fullmatch(r"(?:\d{1,3}(?:\.\d{1,3}){3}):\d{1,5}", v) or not 1 <= int(v.rsplit(":", 1)[1]) <= 65535:
            raise ValueError("MQTT bind must be <ipv4>:<port>, for example 127.0.0.1:1883")
        return v

    @field_validator("mtls_port", "local_tcp_port", "quic_port")
    @classmethod
    def _check_port(cls, v: int) -> int:
        if not (1 <= v <= 65535):
            raise ValueError("port must be between 1 and 65535")
        return v


def read_text() -> str:
    """The live config as it is on disk. Raises OSError; each caller decides what a missing file means."""
    return Path(CONFIG_PATH).read_text(encoding="utf-8")


def read_fields() -> ConfigFields:
    """What the live config says. Raises OSError, or ValueError/KeyError/TypeError/IndexError for a file that does not parse."""
    return extract(read_text())


def is_bootstrap(raw: str) -> bool:
    """True for the plaintext no-mTLS config install.sh always writes first.

    The bootstrap config has no connect/access_control/transport.link.tls
    sections — extract would raise on it. Detect this cheaply before
    attempting the full parse so GET /api/config can report a clean "not yet
    secured" state instead of a 500.
    """
    try:
        data = json5.loads(raw)
    except ValueError:
        return False
    return isinstance(data, dict) and "connect" not in data


def extract(raw: str) -> ConfigFields:
    data = json5.loads(raw)

    # Matched by BIND ADDRESS, not scheme: the mesh-facing endpoint (0.0.0.0)
    # is tls:// on every profile except the plaintext one, where
    # it's tcp:// too — scheme alone can no longer tell mesh-facing apart
    # from the always-tcp:// local-only loopback endpoint.
    mtls_port = None
    local_tcp_port = None
    enable_quic = False
    quic_port = 7449
    for ep in data["listen"]["endpoints"]:
        m = re.match(r"(?:tls|tcp)/0\.0\.0\.0:(\d+)$", ep)
        if m:
            mtls_port = int(m.group(1))
        m = re.match(r"tcp/127\.0\.0\.1:(\d+)$", ep)
        if m:
            local_tcp_port = int(m.group(1))
        m = re.match(r"quic/0\.0\.0\.0:(\d+)$", ep)
        if m:
            enable_quic = True
            quic_port = int(m.group(1))

    connect_endpoints = data["connect"]["endpoints"]
    if not isinstance(connect_endpoints, list):
        raise ValueError("connect.endpoints must be a list")
    swarm_endpoints = [e[:-len(SWARM_TLS)] for e in connect_endpoints if isinstance(e, str) and e.endswith(SWARM_TLS)]
    connect_endpoints = [e for e in connect_endpoints if not (isinstance(e, str) and e.endswith(SWARM_TLS))]
    peer_endpoints = {e.split(PEER_MARK, 1)[1]: e.split(PEER_MARK, 1)[0] for e in connect_endpoints if isinstance(e, str) and PEER_MARK in e}
    connect_endpoints = [e for e in connect_endpoints if not (isinstance(e, str) and PEER_MARK in e)]
    fabric_endpoint = connect_endpoints[0] if connect_endpoints else ""

    namespace_prefix = prefix()
    publish_prefix = data_prefix()
    mqtt = data["plugins"].get("mqtt")
    storage_key_expr = data["plugins"]["storage_manager"]["storages"]["efdi_live"]["key_expr"]
    if publish_prefix:
        storage_pattern = re.escape(publish_prefix) + r"/(.+)/\*\*$"
    else:
        storage_pattern = r"([^/]+)/\*\*$"
    m = re.match(storage_pattern, storage_key_expr)
    partner_namespace = m.group(1) if m else ""

    inbound_namespace = ""
    for rule in data["access_control"]["rules"]:
        if rule.get("id") == "pod-firstparty" and rule.get("key_exprs"):
            key = rule["key_exprs"][0]
            key = key[:-3] if key.endswith("/**") else key
            if publish_prefix and key.startswith(publish_prefix + "/"):
                partner_namespace = key[len(publish_prefix) + 1:]
            elif key:
                # Keep GET usable during a rolling upgrade where the state file,
                # storage expression, and ACL were rendered by different versions.
                partner_namespace = key.rsplit("/", 1)[-1]
        if rule.get("id") == "pod-inbound" and rule.get("key_exprs"):
            ke = rule["key_exprs"][0]
            inbound_namespace = ke[:-3] if ke.endswith("/**") else ke
            break

    # Edge routers: every allow rule named edge-* (the generated edge-<name>-own, or an older hand-written edge-<name>) is one root.
    edge_routers = []
    for rule in data["access_control"]["rules"]:
        rule_id = str(rule.get("id", ""))
        if (rule_id.startswith("edge-") and not rule_id.endswith(EDGE_RULE_SUFFIXES) and rule.get("permission") == "allow"):
            for key in rule.get("key_exprs") or []:
                root = key[:-3] if key.endswith("/**") else key
                if EDGE_ROOT_RE.fullmatch(root) and root not in edge_routers:
                    edge_routers.append(root)
    for rule in data["access_control"]["rules"]:      # routers behind a T2 have only their command key here
        if rule.get("id") == "pod-behind-no-command-write":
            edge_routers += [key.removesuffix("/ctl/cmd") for key in rule.get("key_exprs") or [] if key.endswith("/ctl/cmd")]
    removed_edges = [key.removesuffix("/ctl/cmd") for rule in data["access_control"]["rules"] if rule.get("id") == "pod-removed-ctl"
                     for key in rule.get("key_exprs") or []]

    trusted_peers = []
    for subject in data["access_control"].get("subjects", []):
        if subject.get("id") == "trusted-peers":
            trusted_peers = [str(name) for name in subject.get("cert_common_names") or []]

    partners = []
    rules_by_id = {str(rule.get("id")): rule for rule in data["access_control"].get("rules", [])}
    for subject in data["access_control"].get("subjects", []):
        if str(subject.get("id", "")).startswith("partner-"):
            read = rules_by_id.get(f"{subject['id']}-read-in", {}).get("key_exprs") or []
            guard = (rules_by_id.get(f"{subject['id']}-no-write", {}).get("key_exprs") or ["/**"])[0]
            root = guard[:-2] if guard.endswith("**") else guard      # "<data root>/"
            scope = [key[len(root):] for key in read if key.startswith(root) and key[len(root):] != "**"]
            for name in subject.get("cert_common_names") or []:
                line = str(name) + (": " + ", ".join(scope) if scope else "")
                if line not in partners:
                    partners.append(line)

    first_party = next((r["key_exprs"][0] for r in data["access_control"].get("rules", []) if r.get("id") == "pod-firstparty" and r.get("key_exprs")), "")
    root_prefix = (first_party[:-3] if first_party.endswith("/**") else first_party) + "/" if first_party else ""
    upstream_limits = []
    for subject in data["access_control"].get("subjects", []):
        if str(subject.get("id", "")).startswith("upstream-"):
            cut = lambda suffix: [k[len(root_prefix):] for k in rules_by_id.get(f"{subject['id']}-{suffix}", {}).get("key_exprs") or [] if k.startswith(root_prefix) and not k.endswith("/@adv/**")]  # the @adv twins are rendered, never typed
            out, inn = cut("no-out"), cut("no-in")
            parts = ([f"out={', '.join(out)}"] if out else []) + ([f"in={', '.join(inn)}"] if inn else [])
            if any(touches_tracks(p) for p in out + inn):
                parts.append("confirm-tracks")
            for name in subject.get("cert_common_names") or []:
                upstream_limits.append(f"{name}: " + "; ".join(parts))

    share_keys = [k for k in (rules_by_id.get("pod-partner-share", {}).get("key_exprs") or [])]
    peer_names = next(([str(n) for n in s.get("cert_common_names") or []] for s in data["access_control"].get("subjects", [])
                       if s.get("id") == "gateway-peers"), [])
    gateway_peers = [f"{n}: {peer_endpoints[n]}" if n in peer_endpoints else n for n in peer_names]

    verify_name_on_connect = bool(data["transport"]["link"]["tls"]["verify_name_on_connect"])
    plugins_loading_enabled = bool(data["plugins_loading"]["enabled"])

    tls = data["transport"]["link"]["tls"]
    tls_paths = (
        tls.get("connect_certificate"),
        tls.get("connect_private_key"),
        tls.get("root_ca_certificate"),
    )
    fabric_tls_profile = next(
        (
            name
            for name, profile in TLS_PROFILES.items()
            if tls_paths
            == (
                profile["connect_certificate"],
                profile["connect_private_key"],
                profile["root_ca"],
            )
            or tls_paths in profile.get("legacy_tls_paths", [])
        ),
        None,
    )
    if fabric_tls_profile is None:
        raise ValueError("transport.link.tls uses an unknown fabric TLS profile")

    return ConfigFields(
        mtls_port=mtls_port,
        local_tcp_port=local_tcp_port,
        fabric_endpoint=fabric_endpoint,
        partner_namespace=partner_namespace,
        inbound_namespace=inbound_namespace,
        namespace_prefix=namespace_prefix,
        publish_prefix=publish_prefix,
        verify_name_on_connect=verify_name_on_connect,
        plugins_loading_enabled=plugins_loading_enabled,
        fabric_endpoints=connect_endpoints,
        swarm_endpoints=swarm_endpoints,
        fabric_tls_profile=fabric_tls_profile,
        enable_quic=enable_quic,
        quic_port=quic_port,
        link_lease_ms=int((data["transport"].get("unicast") or {}).get("lease") or 0),
        link_keep_alive=int((data["transport"].get("unicast") or {}).get("keep_alive") or 0),
        mqtt_enabled=isinstance(mqtt, dict),
        mqtt_bind=str(mqtt.get("port", "127.0.0.1:1883")) if isinstance(mqtt, dict) else "127.0.0.1:1883",
        edge_routers=edge_routers,
        removed_edges=removed_edges,
        trusted_peers=trusted_peers,
        partners=partners,
        upstream_limits=upstream_limits,
        share_keys=share_keys,
        gateway_peers=gateway_peers,
    )


def _revocation_list_line(tls_profile: dict) -> str:
    """The router refuses revoked certificates once scripts/install-crl-fetch.sh has fetched the node CA and root CRLs (zenohd
    1.10.2-pq-crl). Only then: zenohd does not start on a missing revocation_list file. The router sees the same file as
    /etc/zenoh/tls/crl.pem; the plaintext sandbox profile has no TLS to check."""
    if tls_profile.get("plaintext") or not os.path.isfile(CRL_PATH) or os.path.getsize(CRL_PATH) == 0:
        return ""
    return 'revocation_list: "/etc/zenoh/tls/crl.pem",'


def render(fields: ConfigFields) -> str:
    if not os.path.isfile(TEMPLATE_PATH):
        raise HTTPException(status_code=500, detail=f"Template not found at {TEMPLATE_PATH}")
    with open(TEMPLATE_PATH, "r") as f:
        rendered = f.read()

    fabric_endpoints = fields.fabric_endpoints or ([fields.fabric_endpoint] if fields.fabric_endpoint else [])
    tls_profile = TLS_PROFILES[fields.fabric_tls_profile]
    # "plaintext" is the one profile with no cert material at all
    # (verified live against a real zenohd: empty transport.link.tls paths
    # are harmless as long as nothing actually connects via tls://) — its
    # mesh-facing listener binds tcp:// instead of tls://. Every other
    # profile keeps the mTLS scheme unchanged.
    mesh_scheme = "tcp" if tls_profile.get("plaintext") else "tls"
    listen_endpoints_list = [
        "{}/0.0.0.0:{}".format(mesh_scheme, fields.mtls_port),
        "tcp/127.0.0.1:{}".format(fields.local_tcp_port),
    ]
    # QUIC reuses the same transport.link.tls cert/key/CA as the mesh-facing
    # TLS listener (same TLS 1.3 handshake underneath) — nothing else to
    # configure for it. Meaningless on the plaintext sandbox profile (no cert
    # material to hand QUIC), so silently skipped there rather than emitting
    # a listener that can never actually negotiate.
    if fields.enable_quic and not tls_profile.get("plaintext"):
        listen_endpoints_list.append("quic/0.0.0.0:{}".format(fields.quic_port))
    listen_endpoints = json5.dumps(listen_endpoints_list)
    subs = {
        "ZENOH_LISTEN_ENDPOINTS": listen_endpoints,
        "ZENOH_LOCAL_TCP_PORT": str(fields.local_tcp_port),
        "ZENOH_CONNECT_ENDPOINTS": json5.dumps(fabric_endpoints + [e + SWARM_TLS for e in fields.swarm_endpoints]
                                               + [ep + PEER_MARK + name for name, ep in map(split_gateway_peer, fields.gateway_peers) if ep]),
        "PARTNER_NAMESPACE": fields.partner_namespace,
        "INBOUND_NAMESPACE": fields.inbound_namespace,
        "NAMESPACE_PREFIX": fields.namespace_prefix,
        "NAMESPACE_ROOT": fields.namespace_prefix.split("/")[0],
        "DATA_TOPIC_ROOT": data_topic_root(fields.publish_prefix, fields.partner_namespace),
        "ZENOH_VERIFY_NAME_ON_CONNECT": "true" if fields.verify_name_on_connect else "false",
        "ZENOH_PLUGINS_LOADING_ENABLED": "true" if fields.plugins_loading_enabled else "false",
        "TRANSPORT_UNICAST": (
            "unicast: {{ lease: {}, keep_alive: {} }},\n    ".format(fields.link_lease_ms or 10000, fields.link_keep_alive or 4)
            if fields.link_lease_ms or fields.link_keep_alive else ""),
        "MQTT_PLUGIN": (
            'mqtt: {{ port: "{}", scope: "{}/raw/mqtt" }},\n    '.format(
                fields.mqtt_bind, data_topic_root(fields.publish_prefix, fields.partner_namespace))
            if fields.mqtt_enabled else ""),
        "LISTEN_CERT_PEM": tls_profile["listen_certificate"],
        "LISTEN_KEY_PEM": tls_profile["listen_private_key"],
        "CONNECT_CERT_PEM": tls_profile["connect_certificate"],
        "CONNECT_KEY_PEM": tls_profile["connect_private_key"],
        "CA_ROOTS_PEM": tls_profile["root_ca"],
        "REVOCATION_LIST": _revocation_list_line(tls_profile),
    }
    subs.update(edge_acl(fields, subs["DATA_TOPIC_ROOT"]))
    for key, val in subs.items():
        rendered = rendered.replace("${%s}" % key, val)

    # Only check the keys we actually substitute: the template's header comment names ${POD_STATE_DIR}, which is never substituted here.
    for key in subs:
        if "${%s}" % key in rendered:
            raise HTTPException(status_code=500, detail=f"Template has unresolved placeholder: \\${{{key}}}")

    try:
        json5.loads(rendered)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=f"Rendered config is invalid JSON5: {exc}")

    return rendered
