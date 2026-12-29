from datetime import datetime
from enum import Enum
from typing import Annotated, Generic, Literal, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress, StringConstraints, field_validator, model_validator


class Platform(str, Enum):
    linux = "linux"
    windows = "windows"
    network = "network"


class CredentialType(str, Enum):
    ssh_password = "ssh_password"
    ssh_private_key = "ssh_private_key"
    winrm_password = "winrm_password"


class ScanStatus(str, Enum):
    queued = "QUEUED"
    running = "RUNNING"
    success = "SUCCESS"
    partial = "PARTIAL_SUCCESS"
    auth = "AUTH_FAILED"
    unreachable = "UNREACHABLE"
    timeout = "TIMEOUT"
    failed = "FAILED"
    cancelled = "CANCELLED"


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ProjectCreate(BaseModel):
    name: Label


class WeeklySchedule(BaseModel):
    weekday: int = Field(ge=0, le=6)
    time: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    timezone: str = Field(default="UTC", max_length=100)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Use an IANA time zone such as Europe/Moscow") from exc
        return value


class InventoryTargetOptions(BaseModel):
    segment: Label = "default"
    portable_paths: list[Annotated[str, Field(min_length=4, max_length=512, pattern=r"^[a-zA-Z]:[\\/][^<>|?*\x00-\x1f]+$")]] = Field(
        default_factory=list, max_length=12,
    )


class BulkScanCreate(InventoryTargetOptions):
    targets: str = Field(min_length=1, max_length=65536)
    platform: Platform
    credential_id: int = Field(gt=0)
    projects: list[Label] = Field(default_factory=list, max_length=50)
    tags: list[Label] = Field(default_factory=list, max_length=50)


class AssetBase(InventoryTargetOptions):
    hostname: str = Field(min_length=1, max_length=255)
    fqdn: str | None = Field(None, max_length=255)
    ip_address: IPvAnyAddress
    platform: Platform
    credential_id: int | None = None
    enabled: bool = True
    scan_interval: int = Field(86400, ge=60)
    description: str | None = None
    schedule: WeeklySchedule | None = None
    projects: list[Label] = Field(default_factory=list, max_length=50)
    tags: list[Label] = Field(default_factory=list, max_length=50)


class InventoryManagedFields(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def reject_device_fields(cls, values):
        if isinstance(values, dict) and {"device", "device_profile", "device_type"} & values.keys():
            raise ValueError("Only Inventory can set device profiles")
        return values


class AssetCreate(InventoryManagedFields, AssetBase):
    pass


class AssetUpdate(InventoryManagedFields, InventoryTargetOptions):
    hostname: str | None = Field(None, min_length=1, max_length=255)
    fqdn: str | None = Field(None, max_length=255)
    ip_address: IPvAnyAddress | None = None
    platform: Platform | None = None
    credential_id: int | None = None
    enabled: bool | None = None
    scan_interval: int | None = Field(None, ge=60)
    description: str | None = None
    schedule: WeeklySchedule | None = None
    projects: list[Label] = Field(default_factory=list, max_length=50)
    tags: list[Label] = Field(default_factory=list, max_length=50)


class AssetSoftwareLabel(BaseModel):
    id: int
    name: str
    color: str
    stale: bool


class AssetOut(AssetBase):
    platform: Platform | Literal["imported"]
    device_profile: dict[str, str] | None = None
    inventory_updated_at: datetime | None = None
    software_labels: list[AssetSoftwareLabel] = Field(default_factory=list)
    address_history: list[dict] = Field(default_factory=list)
    id: int
    ip_address: str
    last_scan_at: datetime | None
    last_scan_attempt_at: datetime | None
    last_scan_status: str | None
    inventory_fingerprint: str | None

    model_config = ConfigDict(from_attributes=True)


class AutomationScriptCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: str | None = Field(None, max_length=1000)
    platform: Platform
    interpreter: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)] = "shell"
    content: str = Field(min_length=1, max_length=65536)
    timeout: int = Field(60, ge=5, le=900)


class AutomationScriptUpdate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] | None = None
    description: str | None = Field(None, max_length=1000)
    interpreter: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)] | None = None
    content: str | None = Field(None, min_length=1, max_length=65536)
    timeout: int | None = Field(None, ge=5, le=900)


class AutomationScriptOut(BaseModel):
    id: int
    name: str
    description: str | None
    platform: str
    interpreter: str
    content: str
    timeout: int
    built_in: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ScriptRunCreate(BaseModel):
    script_id: int = Field(gt=0)
    credential_id: int | None = Field(None, gt=0)


class ScriptRunOut(BaseModel):
    id: int
    script_id: int | None
    script_name: str
    script_content: str
    asset_id: int
    credential_id: int | None
    status: str
    output: str | None
    error: str | None
    exit_code: int | None
    started_at: datetime
    finished_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class CredentialCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: CredentialType
    username: str = Field(min_length=1, max_length=255)
    secret: str = Field(min_length=1)
    project: Label | None = None
    domain: str | None = None
    port: int | None = Field(None, ge=1, le=65535)
    # use_https: True → HTTPS/5986, False → HTTP/5985
    use_https: bool = False
    # verify_tls: проверять сертификат (только при use_https=True)
    verify_tls: bool = False


class CredentialUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    username: str | None = None
    secret: str | None = None
    project: Label | None = None
    domain: str | None = None
    port: int | None = Field(None, ge=1, le=65535)
    use_https: bool | None = None
    verify_tls: bool | None = None


class CredentialOut(BaseModel):
    id: int
    name: str
    type: str
    username: str
    project: str | None = None
    domain: str | None
    port: int | None
    use_https: bool
    verify_tls: bool
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class ScanOut(BaseModel):
    diagnostics: list[dict] = Field(default_factory=list)
    target_hostname: str | None = None
    target_ip: str | None = None
    id: int
    asset_id: int
    started_at: datetime | None
    finished_at: datetime | None
    cancel_requested_at: datetime | None = None
    status: str
    error: str | None
    software_count: int
    collectors_ok: int
    collectors_failed: int

    model_config = ConfigDict(from_attributes=True)


class ScanCreateOut(BaseModel):
    asset_id: int
    scan_id: int
    status: str


class InventoryEventOut(BaseModel):
    id: int
    scan_id: int
    event_type: str
    name: str
    old_version: str | None
    new_version: str | None
    source: str | None
    occurred_at: datetime


class DashboardOut(BaseModel):
    partial_assets: int = 0
    failures_by_status: dict[str, int] = Field(default_factory=dict)
    total_assets: int
    healthy_assets: int
    failed_assets: int
    total_software: int
    last_scan_at: datetime | None


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int
