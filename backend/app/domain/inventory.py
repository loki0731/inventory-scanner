from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.normalization.device import DeviceObservation


class CollectionStatus(StrEnum):
    SUCCESS = "SUCCESS"
    EMPTY = "EMPTY"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    UNAVAILABLE = "UNAVAILABLE"
    UNSUPPORTED = "UNSUPPORTED"


class UserAccount(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=256)
    account_type: Literal["local", "domain"] = "local"
    uid: int | None = Field(default=None, ge=0, le=2**32 - 1)
    gid: int | None = Field(default=None, ge=0, le=2**32 - 1)
    shell: str | None = Field(default=None, max_length=4096)
    sid: str | None = Field(default=None, max_length=184, pattern=r"^S-\d+(?:-\d+)+$")
    enabled: bool | None = None

    def identity(self) -> tuple[str, str]:
        return ("sid", self.sid) if self.sid else (self.account_type, self.name)

    def sort_key(self) -> tuple[str, str, str, str]:
        return self.name.casefold(), self.name, self.account_type, self.sid or ""


class UsersInventory(BaseModel):
    status: CollectionStatus
    items: list[UserAccount] = Field(default_factory=list)
    collected_at: datetime | None = None
    retained: bool = False


def upgrade_users_section(payload: dict) -> None:
    legacy = payload.pop("local_users", None)
    if legacy is not None and "users" not in payload:
        payload["users"] = {
            **legacy,
            "items": [{**item, "account_type": "local"} for item in legacy.get("items", [])],
        }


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
    storage_devices: list[dict] | None = None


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
    application_sources: tuple[str, ...] | None = None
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
    users: list[UserAccount] = field(default_factory=list)
    collector_errors: list[dict] = field(default_factory=list)
    coverage: dict[str, dict] = field(default_factory=dict)
    device: DeviceObservation | None = None
