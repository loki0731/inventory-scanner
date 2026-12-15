from dataclasses import dataclass, field
from enum import StrEnum


class CollectionStatus(StrEnum):
    SUCCESS = "SUCCESS"
    EMPTY = "EMPTY"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    UNAVAILABLE = "UNAVAILABLE"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass
class SystemInfo:
    os_evidence: dict = field(default_factory=dict)
    platform: str = "unknown"
    os_vendor: str | None = None
    os_id_like: str | None = None
    os_name: str | None = None
    os_version: str | None = None
    build: str | None = None
    kernel: str | None = None
    architecture: str | None = None
    hostname: str | None = None
    fqdn: str | None = None
    ip_address: str | None = None
    domain: str | None = None
    cpu: str | None = None
    ram_bytes: int | None = None
    serial_number: str | None = None
    uptime_seconds: int | None = None
    network_interfaces: list[dict] = field(default_factory=list)


@dataclass
class SoftwareItem:
    name: str
    version: str
    version_upstream: str | None = None
    vendor: str | None = None
    source: str = "unknown"
    source_package: str | None = None
    package_source: str | None = None
    ecosystem: str = "system"
    architecture: str | None = None
    purl: str | None = None
    evidence: dict = field(default_factory=dict)
    raw_name: str | None = None
    raw_version: str | None = None


@dataclass
class RawInventory:
    portable_paths: list[str] = field(default_factory=list)
    system: SystemInfo = field(default_factory=SystemInfo)
    software: list[SoftwareItem] = field(default_factory=list)
    updates: list[dict] = field(default_factory=list)
    # Этап 6: сервисы
    services: list[dict] = field(default_factory=list)
    # Этап 7: Windows-специфика
    features: list[dict] = field(default_factory=list)
    capabilities: list[dict] = field(default_factory=list)
    drivers: list[dict] = field(default_factory=list)
    collector_errors: list[dict] = field(default_factory=list)
    coverage: dict[str, dict] = field(default_factory=dict)
