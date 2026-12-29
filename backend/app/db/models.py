from __future__ import annotations
from datetime import datetime, timezone
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

def utcnow(): return datetime.now(timezone.utc)
class Base(DeclarativeBase): pass

class Credential(Base):
    __tablename__ = "credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    username: Mapped[str] = mapped_column(String(255))
    domain: Mapped[str | None] = mapped_column(String(255))
    project: Mapped[str | None] = mapped_column(
        String(100), ForeignKey("projects.name", onupdate="CASCADE", ondelete="SET NULL"), index=True
    )
    encrypted_secret: Mapped[str] = mapped_column(Text)
    port: Mapped[int | None] = mapped_column(Integer)
    # use_https: использовать HTTPS (5986) или HTTP (5985)
    use_https: Mapped[bool] = mapped_column(Boolean, default=False)
    # verify_tls: проверять сертификат при HTTPS (можно отключить для self-signed)
    verify_tls: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class Project(Base):
    __tablename__ = "projects"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    hostname: Mapped[str] = mapped_column(String(255), index=True)
    fqdn: Mapped[str | None] = mapped_column(String(255), index=True)
    ip_address: Mapped[str] = mapped_column(String(64), index=True)
    segment: Mapped[str] = mapped_column(String(100), default="default", server_default="default")
    address_history: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    portable_paths: Mapped[list[str]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    __table_args__ = (Index("ix_assets_segment_address", "segment", "ip_address"),)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    credential_id: Mapped[int | None] = mapped_column(ForeignKey("credentials.id", ondelete="SET NULL"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    pending_discovery: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    scan_interval: Mapped[int] = mapped_column(Integer, default=86400)
    schedule: Mapped[dict | None] = mapped_column(JSON)
    last_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    projects: Mapped[list[str]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    description: Mapped[str | None] = mapped_column(Text)
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scan_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scan_status: Mapped[str | None] = mapped_column(String(32))
    inventory_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    inventory_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    device_profile: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    credential = relationship("Credential")


class DeviceObservationRow(Base):
    __tablename__ = "device_observations"
    __table_args__ = (Index("ix_device_observation_latest", "asset_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    document: Mapped[dict] = mapped_column(JSONB)


ACTIVE_SCAN_PREDICATE = text("status IN ('QUEUED', 'RUNNING')")
QUEUED_SCAN_PREDICATE = text("status = 'QUEUED'")


class Scan(Base):
    __tablename__ = "scans"
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(16), default="individual", server_default="individual")
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    software_count: Mapped[int] = mapped_column(Integer, default=0)
    collectors_ok: Mapped[int] = mapped_column(Integer, default=0)
    collectors_failed: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(100))
    worker_claim: Mapped[str | None] = mapped_column(String(36))
    worker_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    profile: Mapped[str] = mapped_column(String(32), default="full_inventory", server_default="full_inventory")
    correlation_id: Mapped[str | None] = mapped_column(String(32))
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    stage_events: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    diagnostics: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index("ix_scans_asset_started", "asset_id", "started_at"),
        Index("ix_scans_scope_id", "scope", "id"),
        Index("ix_scans_asset_status", "asset_id", "status"),
        Index("uq_scans_active_asset", "asset_id", unique=True,
              postgresql_where=ACTIVE_SCAN_PREDICATE),
        Index("ix_scans_queue", "id", postgresql_where=QUEUED_SCAN_PREDICATE),
    )

class ScanTask(Base):
    __tablename__ = "scan_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    configuration: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScanTaskRun(Base):
    __tablename__ = "scan_task_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("scan_tasks.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    configuration: Mapped[dict] = mapped_column(JSON)
    correlation_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ScanTaskTarget(Base):
    __tablename__ = "scan_task_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("scan_task_runs.id", ondelete="CASCADE"), index=True)
    scan_id: Mapped[int | None] = mapped_column(ForeignKey("scans.id", ondelete="SET NULL"), unique=True)
    ip_address: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON)


class AutomationScript(Base):
    __tablename__ = "automation_scripts"
    __table_args__ = (UniqueConstraint("name", "platform", name="uq_automation_scripts_name_platform"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    interpreter: Mapped[str] = mapped_column(String(16), default="shell", server_default="shell")
    content: Mapped[str] = mapped_column(Text)
    timeout: Mapped[int] = mapped_column(Integer, default=60, server_default=text("60"))
    built_in: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ScriptRun(Base):
    __tablename__ = "script_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    script_id: Mapped[int | None] = mapped_column(ForeignKey("automation_scripts.id", ondelete="SET NULL"), index=True)
    script_name: Mapped[str] = mapped_column(String(160))
    script_content: Mapped[str] = mapped_column(Text)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    credential_id: Mapped[int | None] = mapped_column(ForeignKey("credentials.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(32), default="RUNNING", server_default="RUNNING", index=True)
    output: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Software(Base):
    __tablename__ = "software"
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(512))
    version: Mapped[str] = mapped_column(String(512))
    # Версия без epoch и дистрибутивных суффиксов — для CVE-матчинга
    version_upstream: Mapped[str | None] = mapped_column(String(512))
    vendor: Mapped[str | None] = mapped_column(String(512))
    source: Mapped[str] = mapped_column(String(128), default="unknown")
    # Source-пакет (к нему привязаны CVE в Debian/Ubuntu/RHEL)
    source_package: Mapped[str | None] = mapped_column(String(512))
    package_source: Mapped[str | None] = mapped_column(String(128))
    ecosystem: Mapped[str] = mapped_column(String(128), default="system")
    architecture: Mapped[str] = mapped_column(String(64), default="unknown")
    # Package URL — прямой матчинг с OSV.dev / GHSA / RedHat Security
    purl: Mapped[str | None] = mapped_column(String(1024), index=True)
    evidence: Mapped[dict | None] = mapped_column(JSON)
    observation: Mapped[dict | None] = mapped_column(JSON)
    observation_status: Mapped[str | None] = mapped_column(String(24))
    inventory_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    __table_args__ = (
        UniqueConstraint("asset_id", "name", "source", "ecosystem", "architecture", name="uq_asset_software_identity"),
        Index("ix_software_asset_name", "asset_id", "name"),
        Index("ix_software_lookup", "name", "version"),
        Index("ix_software_purl", "purl"),
        Index("ix_software_source_package", "source_package"),
    )

class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"), index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON)

class SnapshotDelivery(Base):
    __tablename__ = "snapshot_deliveries"
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("inventory_snapshots.id", ondelete="CASCADE"), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(160))


class InventoryEvent(Base):
    __tablename__ = "inventory_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(512))
    old_version: Mapped[str | None] = mapped_column(String(512))
    new_version: Mapped[str | None] = mapped_column(String(512))
    source: Mapped[str | None] = mapped_column(String(128))
    # Добавлено миграцией 0005_schema_v2
    source_package: Mapped[str | None] = mapped_column(String(512))
    old_version_upstream: Mapped[str | None] = mapped_column(String(512))
    new_version_upstream: Mapped[str | None] = mapped_column(String(512))
    purl: Mapped[str | None] = mapped_column(String(1024), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    action: Mapped[str] = mapped_column(String(128), index=True)
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(32), default="success")
    event_code: Mapped[str | None] = mapped_column(String(128), index=True)
    actor_type: Mapped[str | None] = mapped_column(String(16), index=True)
    actor_id: Mapped[int | None] = mapped_column(index=True)
    actor_name: Mapped[str | None] = mapped_column(String(128))
    resource_name: Mapped[str | None] = mapped_column(String(255))
    request_id: Mapped[str | None] = mapped_column(String(32), index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(32), index=True)
    source_ip: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict | None] = mapped_column(JSON)


class InventoryFeedState(Base):
    __tablename__ = "inventory_feed_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    scanner_instance_id: Mapped[str] = mapped_column(String(36))
    cursor: Mapped[int] = mapped_column(BigInteger)


class InventoryFeedEvent(Base):
    __tablename__ = "inventory_feed_events"
    cursor: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    asset_id: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSON)


class AccessRole(Base):
    __tablename__ = "access_roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    permissions: Mapped[list[str]] = mapped_column(JSON)


class UserAccount(Base):
    __tablename__ = "user_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    role_id: Mapped[int | None] = mapped_column(ForeignKey("access_roles.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AccountSession(Base):
    __tablename__ = "account_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AuthLimit(Base):
    __tablename__ = "auth_limits"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    bucket: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer)


class AdministratorSetup(Base):
    __tablename__ = "administrator_setup"
    __table_args__ = (CheckConstraint("id = 1", name="ck_administrator_setup_singleton"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecurityProductCatalog(Base):
    __tablename__ = "security_product_catalog"

    product_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    vendor: Mapped[str] = mapped_column(String(255), primary_key=True)


class DatabaseProductCatalog(Base):
    __tablename__ = "database_product_catalog"

    product_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    publisher: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)


class DiscoveryRun(Base):
    """Самостоятельный прогон host discovery (nmap -sn, без учётных данных).

    Отдельная сущность — чтобы не нагружать Scan/ScanTask (которые завязаны
    на Asset/Credential) историей чисто сетевых live/dead прогонов."""
    __tablename__ = "discovery_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str | None] = mapped_column(String(160))
    targets: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="RUNNING", server_default="RUNNING")
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    alive_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    false_positive_guard: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # [{"ip_address":, "alive":, "reason":, "rechecked":}, ...] — см. HostProbeResult
    results: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    error: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
