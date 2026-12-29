import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Boolean, DateTime, ForeignKey, Text, BigInteger, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator
from .db import Base


def _uuid():
    return str(uuid.uuid4())


class UTCDateTime(TypeDecorator):
    """Store UTC as DATETIME and restore timezone awareness on every read."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("datetime values must include a timezone")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


UUID_STRING = String(36, collation="C")
ASCII_REFERENCE = String(768, collation="C")
LONG_TEXT = Text()


class AdminUser(Base):
    __tablename__ = "admin_users"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # superadmin|admin|readonly
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # OIDC SSO linkage — null for local password accounts. auth_provider is
    # "local" or "oidc"; oidc_subject is the IdP's stable 'sub' claim.
    auth_provider: Mapped[str] = mapped_column(String(16), default="local", nullable=False)
    oidc_subject: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True, index=True)

    tokens: Mapped[list["RefreshToken"]] = relationship(back_populates="user")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("admin_users.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    session_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)   # the sign-in this row descends from
    replaced_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)          # renewed: a successor exists
    idp_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)                  # encrypted; single sign-on only

    user: Mapped["AdminUser"] = relationship(back_populates="tokens")


class BrandSettings(Base):
    __tablename__ = "brand_settings"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    org_name: Mapped[str] = mapped_column(String(64), nullable=False)
    accent_fill: Mapped[str] = mapped_column(String(7), nullable=False)
    accent_fill_hover: Mapped[str] = mapped_column(String(7), nullable=False)
    accent_text: Mapped[str] = mapped_column(String(7), nullable=False)
    accent_ring: Mapped[str] = mapped_column(String(7), nullable=False)
    logo_filename: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DeviceLabel(Base):
    """The name we give a device in the WebUI (for example "SitaWare"); its NetBird DNS name is shown smaller beneath it."""

    __tablename__ = "device_labels"

    key: Mapped[str] = mapped_column(ASCII_REFERENCE, primary_key=True)   # the router's namespace
    label: Mapped[str] = mapped_column(String(48), nullable=False)


class FleetJob(Base):
    """One command sent to many edge routers, in batches (api/fleet.py). `state` is the whole job as JSON: settings, and per target its result."""

    __tablename__ = "fleet_jobs"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")    # running | done | halted | stopped
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    state: Mapped[str] = mapped_column(LONG_TEXT, nullable=False)


class FleetReport(Base):
    """The last `status` answer of one edge router, collected by the gateway's inventory poll (api/fleet_inventory.py)."""

    __tablename__ = "fleet_reports"

    target: Mapped[str] = mapped_column(ASCII_REFERENCE, primary_key=True)          # the router's namespace
    report: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)            # JSON of the last good answer
    reported_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    tried_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class FleetIntent(Base):
    """The signed intent routers pull (api/fleet_intent.py): settings, a release with canaries, and the state of that release's rollout."""

    __tablename__ = "fleet_intent"

    id: Mapped[str] = mapped_column(ASCII_REFERENCE, primary_key=True)             # always "current"
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    settings: Mapped[str] = mapped_column(LONG_TEXT, nullable=False, default="{}")
    release: Mapped[str | None] = mapped_column(String(64), nullable=True)
    canaries: Mapped[str] = mapped_column(LONG_TEXT, nullable=False, default="[]")
    wave_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=10)           # share of the non-canary routers admitted per wave
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="none")       # none | rolling | open | complete | halted
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class FleetRegistry(Base):
    """The routers the fleet expects and where each is in its life (api/fleet_registry.py). `revoked` is final."""

    __tablename__ = "fleet_registry"

    name: Mapped[str] = mapped_column(ASCII_REFERENCE, primary_key=True)           # certificate name, lower case
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="issued")
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)    # activation deadline for a router not yet seen
    state_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class FleetSetting(Base):
    """Small fleet-wide settings; today only `declared_release`, the release tag every router is meant to be on."""

    __tablename__ = "fleet_settings"

    key: Mapped[str] = mapped_column(ASCII_REFERENCE, primary_key=True)
    value: Mapped[str] = mapped_column(String(200), nullable=False)


class FleetPending(Base):
    """An edge router that contacted this gateway (intent or deploy-credential fetch) while not on its Edge routers list (api/fleet_pending.py)."""

    __tablename__ = "fleet_pending"

    name: Mapped[str] = mapped_column(ASCII_REFERENCE, primary_key=True)           # certificate name, lower case
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")   # waiting | rejected
    address: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    via: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    first_seen: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_seen: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AppLink(Base):
    """A tile on the Applications launcher page: a management tool (Proxmox, Argo CD, MinIO, ...) the operator opens from the WebUI."""

    __tablename__ = "app_links"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(48), nullable=False)
    url: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    group: Mapped[str] = mapped_column(String(32), nullable=False, default="Other")
    icon: Mapped[str] = mapped_column(String(24), nullable=False, default="Globe")


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    detail: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))


class FederatedChild(Base):
    __tablename__ = "federated_children"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    namespace: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("admin_users.id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    # One row per router enrolled with an invitation (pki.py). The last_status* columns are no longer written (parent-to-child
    # config push was removed); they stay because existing databases have them.
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_status_version: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_status_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_status_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    transport_cert_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    cert_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    max_delegation_depth: Mapped[int] = mapped_column(default=0, nullable=False)


class ConfigRevision(Base):
    __tablename__ = "config_revisions"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    target_namespace: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("admin_users.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class TopicRegistration(Base):
    __tablename__ = "topic_registrations"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    key_expr: Mapped[str] = mapped_column(
        String(512, collation="C"),
        unique=True,
        nullable=False,
        index=True,
    )
    encoding: Mapped[str] = mapped_column(String(128), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    registered_by: Mapped[str] = mapped_column(
        ForeignKey("admin_users.id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=lambda: datetime.now(timezone.utc),
    )


class PkiInvitation(Base):
    __tablename__ = "pki_invitations"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    child_name: Mapped[str] = mapped_column(String(64), nullable=False)
    namespace: Mapped[str] = mapped_column(String(255), nullable=False)
    max_delegation_depth: Mapped[int] = mapped_column(nullable=False, default=0)
    created_by: Mapped[str] = mapped_column(ForeignKey("admin_users.id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ca_csr_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    transport_csr_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy_csr_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ca_cert_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    transport_cert_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    policy_cert_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    chain_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    transport_chain_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    issued_serials: Mapped[str | None] = mapped_column(String(256), nullable=True)
    grant_envelope_json: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    link_username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    link_password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    authority_id: Mapped[str | None] = mapped_column(ForeignKey("trust_authorities.id"), nullable=True, index=True)


class TrustAuthority(Base):
    __tablename__ = "trust_authorities"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    identity_uri: Mapped[str] = mapped_column(ASCII_REFERENCE, unique=True, nullable=False, index=True)
    namespace_scope: Mapped[str] = mapped_column(String(1024), nullable=False)
    ca_fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    ca_cert_pem: Mapped[str] = mapped_column(LONG_TEXT, nullable=False)
    policy_signer_fingerprint: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    policy_signer_cert_pem: Mapped[str | None] = mapped_column(LONG_TEXT, nullable=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("trust_authorities.id"), nullable=True, index=True)
    max_delegation_depth: Mapped[int] = mapped_column(nullable=False, default=0)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    not_after: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class Delegation(Base):
    __tablename__ = "delegations"
    __table_args__ = (
        UniqueConstraint("issuer_authority_id", "sequence", name="uq_delegation_issuer_sequence"),
    )

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    grant_id: Mapped[str] = mapped_column(UUID_STRING, unique=True, nullable=False, index=True)
    issuer_authority_id: Mapped[str] = mapped_column(ForeignKey("trust_authorities.id"), nullable=False, index=True)
    subject_authority_id: Mapped[str] = mapped_column(ForeignKey("trust_authorities.id"), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    envelope_json: Mapped[str] = mapped_column(LONG_TEXT, nullable=False)
    grant_sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    not_before: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    not_after: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))


class IssuedIdentity(Base):
    __tablename__ = "issued_identities"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    authority_id: Mapped[str] = mapped_column(ForeignKey("trust_authorities.id"), nullable=False, index=True)
    identity_uri: Mapped[str] = mapped_column(ASCII_REFERENCE, nullable=False, index=True)
    profile: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    serial: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    cert_sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    certificate_pem: Mapped[str] = mapped_column(LONG_TEXT, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    issued_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    not_after: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    replaced_by_id: Mapped[str | None] = mapped_column(ForeignKey("issued_identities.id"), nullable=True)


class Revocation(Base):
    __tablename__ = "revocations"
    __table_args__ = (
        UniqueConstraint("target_type", "target_reference", name="uq_revocation_target"),
    )

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    target_reference: Mapped[str] = mapped_column(ASCII_REFERENCE, nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(512), nullable=False)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_by: Mapped[str | None] = mapped_column(ForeignKey("admin_users.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))


class LinkCredential(Base):
    __tablename__ = "link_credentials"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    authority_id: Mapped[str] = mapped_column(ForeignKey("trust_authorities.id"), nullable=False, index=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    rotated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class SitawareEgressTarget(Base):
    """One independent SitaWare HQ egress feed (HQ polls EFDI's NVG 2.0.2 feed
    via layers/vendors/sitaware/sitaware_layer.py).
    Each enabled row gets its own feed-server process on its own bind/port,
    reconciled by admin_control.py. Shared settings that don't vary per target
    (TLS cert/key, staleness threshold, max tracks, anonymous/insecure-http
    policy) stay in the deployment .env."""
    __tablename__ = "sitaware_egress_targets"

    id: Mapped[str] = mapped_column(UUID_STRING, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    bind: Mapped[str] = mapped_column(String(128), default="0.0.0.0", nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    path: Mapped[str] = mapped_column(String(256), default="/nvg", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("admin_users.id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(timezone.utc))


class DataVolumeHour(Base):
    """Bytes moved in one UTC hour: what EFDI published, what crossed the network cards, what was written to disk."""

    __tablename__ = "data_volume_hours"

    hour_start: Mapped[datetime] = mapped_column(UTCDateTime(), primary_key=True)
    payload_in: Mapped[int] = mapped_column(BigInteger, default=0)
    payload_out: Mapped[int] = mapped_column(BigInteger, default=0)
    nic_rx: Mapped[int] = mapped_column(BigInteger, default=0)
    nic_tx: Mapped[int] = mapped_column(BigInteger, default=0)
    disk_written: Mapped[int] = mapped_column(BigInteger, default=0)


class FlowHour(Base):
    """What the Live traffic observer saw on one feed (key up to five segments) in one UTC hour: messages, payload bytes and the busiest second.
    Basis of the network requirement figures; written once a minute from memory (api/flow.py)."""

    __tablename__ = "flow_hours"

    feed: Mapped[str] = mapped_column(String(128), primary_key=True)
    hour_start: Mapped[datetime] = mapped_column(UTCDateTime(), primary_key=True)
    msgs: Mapped[int] = mapped_column(BigInteger, default=0)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    peak_bytes_s: Mapped[int] = mapped_column(BigInteger, default=0)


class FeedHour(Base):
    """Messages and bytes one feed (a data_stats key) moved in one UTC hour: what each feed normally does, so a silent or loud one shows."""

    __tablename__ = "feed_hours"

    feed: Mapped[str] = mapped_column(String(128), primary_key=True)
    hour_start: Mapped[datetime] = mapped_column(UTCDateTime(), primary_key=True)
    frames: Mapped[int] = mapped_column(BigInteger, default=0)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)
