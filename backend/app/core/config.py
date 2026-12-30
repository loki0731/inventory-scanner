from typing import Annotated, Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "Independent Credentialed Asset Inventory Scanner"
    database_url: str = "postgresql+asyncpg://scanner:scanner@postgres:5432/inventory"
    inventory_export_max_bytes: int = Field(default=64 * 1024 * 1024, ge=1024)
    api_token: SecretStr | None = None
    session_cookie_secure: bool = False
    credential_encryption_key: SecretStr = Field(min_length=1)
    scanner_id: str = "scanner-01"
    scanner_version: str = "1.0.0"
    max_concurrent_scans: int = Field(default=5, ge=1, le=100)
    ssh_connect_timeout: float = Field(default=10, gt=0)
    ssh_legacy_kex: bool = False
    winrm_connect_timeout: float = Field(default=15, gt=0)
    command_timeout: float = Field(default=30, gt=0)
    scan_timeout: float = Field(default=300, gt=0)
    scheduler_interval: int = Field(default=60, ge=10)
    remote_worker_tokens: dict[str, SecretStr] = Field(default_factory=dict)
    segment_scan_limits: dict[str, Annotated[int, Field(ge=1, le=100)]] = Field(default_factory=dict)
    cve_monitor_import_url: str | None = None
    cve_monitor_token: SecretStr | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    audit_retention_days: int = Field(default=0, ge=0)
    scan_diagnostics_retention_days: int = Field(default=0, ge=0)
    scan_retention_days: int = Field(default=0, ge=0)
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

settings = Settings()
