"""
Сервис сканирования активов.

Поддерживает Linux (SSH) и Windows (WinRM).
Windows-коллекторы выполняются в настраиваемом порядке согласно этапам 1–7.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decrypt_secret
from app.db.database import SessionLocal
from app.db.models import (
    Asset, Credential, InventoryEvent, InventorySnapshot, Scan, ScanTaskRun, ScanTaskTarget, Software,
)
from app.domain.inventory import CollectionStatus, RawInventory
from app.domain.software_policy import is_inventory_software
from app.domain.task_credentials import task_credential_ids
from app.connections.ssh import SSHConnection
from app.connections.winrm import WinRMConnection
from app.connections.base import Connection

# Linux
from app.collectors.linux.system import LinuxSystemCollector
from app.collectors.linux.dpkg import DpkgCollector
from app.collectors.linux.rpm import RpmCollector
from app.collectors.linux.apk import ApkCollector

# Windows — порядок соответствует этапам 1–7
from app.collectors.windows.system import WindowsSystemCollector
from app.collectors.windows.registry import WindowsRegistryCollector   # 1
from app.collectors.windows.appx import WindowsAppxCollector           # 2
from app.collectors.windows.msi import WindowsMsiCollector             # 3
from app.collectors.windows.pkgmgr import (                            # 4
    WinGetCollector, ChocolateyCollector, ScoopCollector,
)
from app.collectors.windows.filesystem import WindowsFilesystemCollector  # 5
from app.collectors.windows.services import WindowsServicesCollector      # 6
from app.collectors.windows.features import WindowsFeaturesCollector      # 7
from app.collectors.windows.updates import WindowsUpdateCollector

from app.services.software_aggregation import consolidate_software
from app.normalization.normalizer import normalize, diff_inventory, fingerprint
from app.services.inventory_projection import software_document
from app.services.errors import classify_error
from app.services.inventory_merge import merge_raw_inventory

logger = logging.getLogger(__name__)

_DPKG_IDS = {"debian", "ubuntu", "linuxmint", "pop", "kali", "mx", "raspbian", "elementary"}
_APK_IDS = {"alpine"}
_RPM_IDS = {"rhel", "centos", "fedora", "rocky", "almalinux", "ol", "amzn",
            "suse", "opensuse", "opensuse-leap", "opensuse-tumbleweed", "sles"}

# Windows-коллекторы: (класс, критичный?, описание)
# Критичный = True  → ошибка переводит скан в FAILED
# Критичный = False → ошибка → PARTIAL_SUCCESS, сбор продолжается
_WINDOWS_COLLECTORS = [
    (WindowsSystemCollector,     True,  "system info"),
    (WindowsRegistryCollector,   False, "registry (HKLM+HKCU+HKU)"),   # 1
    (WindowsAppxCollector,       False, "appx/msix store apps"),         # 2
    (WindowsMsiCollector,        False, "windows installer api"),         # 3
    (WinGetCollector,            False, "winget"),                        # 4
    (ChocolateyCollector,        False, "chocolatey"),                    # 4
    (ScoopCollector,             False, "scoop"),                         # 4
    (WindowsFilesystemCollector, False, "filesystem (portable)"),         # 5
    (WindowsServicesCollector,   False, "services"),                      # 6
    (WindowsFeaturesCollector,   False, "features/capabilities/drivers"), # 7
    (WindowsUpdateCollector,     False, "kb updates"),
]


class ScanFailure(Exception):
    def __init__(self, status: str, message: str) -> None:
        self.status = status
        self.message = message
        super().__init__(message)


# ---------------------------------------------------------------------------
# Collection and inventory persistence
# ---------------------------------------------------------------------------


@dataclass
class ScanResult:
    status: str
    error: str | None = None
    collectors_ok: int = 0
    collectors_failed: int = 0
    payload: dict | None = None
    credential_attempts: list[dict] = field(default_factory=list)


@dataclass
class CredentialInventory:
    status: str
    inventory: RawInventory | None = None
    error: str | None = None
    collectors_ok: int = 0
    collectors_failed: int = 0


async def collect_scan(scan_id: int, asset_id: int, started: datetime) -> ScanResult:
    async with SessionLocal() as db:
        asset = await db.get(Asset, asset_id)
        if asset is None:
            return ScanResult("FAILED", "Asset not found")
        task = (await db.execute(
            select(ScanTaskTarget.ip_address, ScanTaskRun.configuration)
            .join(ScanTaskRun).where(ScanTaskTarget.scan_id == scan_id)
        )).one_or_none()
        if task is None:
            ids = task_credential_ids({"credential_id": asset.credential_id})
        else:
            address, configuration = task
            if address != asset.ip_address or configuration["platform"] != asset.platform:
                return ScanResult("FAILED", "Asset address or platform changed after the task was queued")
            ids = task_credential_ids(configuration)
    if not ids:
        return ScanResult("AUTH_FAILED", "No credential assigned")

    aggregate = None
    attempts = []
    ok = failed = 0
    for credential_id in ids:
        try:
            async with asyncio.timeout(settings.scan_timeout if len(ids) > 1 else None):
                result = await collect_with_credential(asset, credential_id, scan_id)
        except TimeoutError:
            result = CredentialInventory("TIMEOUT", error=f"Exceeded per-credential timeout ({settings.scan_timeout}s)")
        raw = result.inventory
        if raw is not None and aggregate is not None and (
            raw.system.hostname.casefold() != aggregate.system.hostname.casefold()
            or (raw.system.serial_number and aggregate.system.serial_number
                and raw.system.serial_number != aggregate.system.serial_number)
        ):
            result = CredentialInventory("FAILED", error="Reported host identity differs from other observations for this IP")
            raw = None
        attempts.append({"credential_id": credential_id, "status": result.status, "error": result.error})
        ok += result.collectors_ok
        failed += result.collectors_failed
        if raw is None:
            continue
        for item in raw.software:
            item.evidence = {**item.evidence, "credential_id": credential_id}
        if aggregate is None:
            aggregate = raw
        else:
            merge_raw_inventory(aggregate, raw)

    errors = [
        f"Credential #{item['credential_id']}: {item['error']}"
        for item in attempts if item["error"]
    ]
    error = ("; ".join(errors)[:4000] if len(ids) > 1 else attempts[0]["error"]) or None
    if aggregate is None:
        status = next(
            (value for value in ("AUTH_FAILED", "FAILED", "TIMEOUT", "UNREACHABLE")
             if any(item["status"] == value for item in attempts)),
            "FAILED",
        )
        return ScanResult(status, error, ok, failed, credential_attempts=attempts)
    if any(item["status"] not in {"SUCCESS", "PARTIAL_SUCCESS"} for item in attempts):
        # A failed account may have exposed software that the other account
        # cannot see. Its absence cannot confirm an uninstall.
        for coverage in aggregate.coverage.values():
            if coverage["status"] in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}:
                coverage["status"] = CollectionStatus.PARTIAL
    status = "SUCCESS" if all(item["status"] == "SUCCESS" for item in attempts) else "PARTIAL_SUCCESS"
    payload = normalize(
        aggregate, scan_id=scan_id, started_at=started,
        finished_at=datetime.now(timezone.utc), status=status,
    )
    return ScanResult(status, error, ok, failed, payload, attempts)


async def collect_with_credential(asset: Asset, credential_id: int, scan_id: int) -> CredentialInventory:
    connection: Connection | None = None
    raw_inventory = RawInventory()
    ok = failed = 0
    stage = "Load scan configuration"

    try:
        async with SessionLocal() as db:
            credential = await db.get(Credential, credential_id, with_for_update={"key_share": True, "read": True})
            if credential is None:
                raise ScanFailure("AUTH_FAILED", "Credential not found")
            try:
                secret = decrypt_secret(credential.encrypted_secret)
            except InvalidTag as exc:
                raise ScanFailure(
                    "FAILED", "Saved credential could not be decrypted. Check the scanner encryption key or re-enter the credential."
                ) from exc
            credential.last_used_at = datetime.now(timezone.utc)
            await db.commit()

        if asset.platform == "linux":
            stage = f"SSH connection to {asset.ip_address}:{credential.port or 22}"
            connection = await _connect_ssh(asset, credential, secret)
            stage = "Linux inventory collection"
            ok, failed = await _collect_linux(connection, raw_inventory)
        elif asset.platform == "windows":
            connection = _create_winrm(asset, credential, secret)
            stage = f"WinRM connection to {asset.ip_address}:{connection.port} ({'HTTPS' if connection.https else 'HTTP'})"
            await connection.connect()
            stage = "Windows inventory collection"
            ok, failed = await _collect_windows(connection, raw_inventory)
        else:
            raise ScanFailure("FAILED", f"Unsupported platform: {asset.platform}")

        if not raw_inventory.system.hostname:
            raise ScanFailure("FAILED", "System collector returned no hostname")

        error = None
        if failed:
            collectors = ", ".join(
                f"{entry.get('collector', '?')} ({entry.get('error', 'UNKNOWN')})"
                for entry in raw_inventory.collector_errors
            )
            error = f"{failed} collector(s) failed: {collectors}"
        return CredentialInventory("PARTIAL_SUCCESS" if failed else "SUCCESS", raw_inventory, error, ok, failed)
    except ScanFailure as exc:
        return CredentialInventory(exc.status, error=exc.message[:4000], collectors_ok=ok, collectors_failed=failed)
    except Exception as exc:
        logger.error("Scan %s error: %s", scan_id, exc, exc_info=True)
        message = str(exc).strip() or type(exc).__name__
        return CredentialInventory(classify_error(exc), error=f"{stage}: {message}"[:4000],
                                   collectors_ok=ok, collectors_failed=failed)
    finally:
        if connection:
            try:
                await connection.close()
            except Exception:
                logger.warning("Error closing connection for scan %s", scan_id, exc_info=True)


async def save_inventory(db: AsyncSession, scan: Scan, asset: Asset, payload: dict) -> None:
    previous = await db.scalar(
        select(InventorySnapshot)
        .where(InventorySnapshot.asset_id == asset.id)
        .order_by(InventorySnapshot.id.desc())
        .limit(1)
    )
    asset.pending_discovery = False
    identity = payload.setdefault("asset", {})
    identity["asset_id"] = asset.id
    hostname = identity.get("hostname")
    fqdn = (identity.get("fqdn") or hostname or "").rstrip(".")
    if hostname:
        asset.hostname = hostname[:255]
    if "." in fqdn:
        asset.fqdn = fqdn[:255]
    observed = payload["software"]
    active = await _upsert_current_inventory(db, asset.id, observed, payload.get("coverage", {}))
    # Keep the existing export usable during partial scans. It includes the
    # last observation for a source that could not be verified.
    payload["software"] = [
        {
            **item, "name": item["normalized_name"], "version": item["normalized_version"] or "unknown",
            "ecosystem": row.ecosystem, "package_source": row.package_source,
        }
        for row in active
        if is_inventory_software(row.name, row.source)
        for item in [jsonable_encoder(software_document(row))]
    ]
    baseline = (
        {**previous.payload, "software": consolidate_software(previous.payload.get("software", []))}
        if previous else None
    )
    consolidated = consolidate_software(payload["software"])
    scan.software_count = sum(row.get("observation_status") != "STALE" for row in consolidated)
    for event in diff_inventory(baseline, {**payload, "software": consolidated}):
        db.add(InventoryEvent(asset_id=asset.id, scan_id=scan.id, **event))

    fp = fingerprint(payload)
    snapshot = InventorySnapshot(asset_id=asset.id, scan_id=scan.id, fingerprint=fp, payload=payload)
    db.add(snapshot)
    asset.inventory_updated_at = scan.finished_at
    asset.last_scan_at = scan.finished_at
    asset.inventory_fingerprint = fp
    await db.flush()


async def save_unavailable_inventory(db, scan: Scan, asset: Asset) -> None:
    sources = (await db.scalars(
        select(Software.source).where(Software.asset_id == asset.id, Software.active.is_(True)).distinct()
    )).all()
    coverage = {source: {"status": CollectionStatus.UNAVAILABLE} for source in sources}
    await _upsert_current_inventory(db, asset.id, [], coverage)
    asset.inventory_updated_at = scan.finished_at
    await db.flush()


# ---------------------------------------------------------------------------
# Linux
# ---------------------------------------------------------------------------

def _pick_linux_collectors(raw: RawInventory) -> list:
    os_id = (raw.system.os_vendor or "").lower()
    id_like = set((raw.system.os_id_like or "").lower().split())

    if os_id in _DPKG_IDS or id_like & _DPKG_IDS:
        return [DpkgCollector()]
    if os_id in _APK_IDS or id_like & _APK_IDS:
        return [ApkCollector()]
    if os_id in _RPM_IDS or id_like & _RPM_IDS:
        return [RpmCollector()]
    return []


async def _collect_linux(connection: SSHConnection, raw: RawInventory) -> tuple[int, int]:
    ok = failed = 0
    try:
        status = await _run_collector(LinuxSystemCollector(), connection, raw)
        if status == CollectionStatus.SUCCESS:
            ok += 1
        else:
            failed += 1
            raw.collector_errors.append({"collector": "linux.system", "error": status})
    except Exception as exc:
        message = str(exc).strip() or type(exc).__name__
        raise ScanFailure(classify_error(exc), f"Linux system collector: {message[:500]}") from exc

    collectors = _pick_linux_collectors(raw)
    if not collectors:
        raw.coverage["package_manager"] = {"collector": None, "status": CollectionStatus.UNSUPPORTED}
        raw.collector_errors.append({"collector": "package_manager", "error": "UNSUPPORTED"})
        return ok, failed + 1
    for collector in collectors:
        try:
            status = await _run_collector(collector, connection, raw)
            if status in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}:
                ok += 1
            else:
                failed += 1
                raw.collector_errors.append({"collector": collector.name, "error": status})
        except Exception as exc:
            logger.warning("Collector %s failed: %s", collector.name, exc)
            failed += 1
            raw.collector_errors.append({"collector": collector.name, "error": classify_error(exc)})

    return ok, failed


# ---------------------------------------------------------------------------
# Windows — этапы 1–7
# ---------------------------------------------------------------------------

async def _collect_windows(connection: WinRMConnection, raw: RawInventory) -> tuple[int, int]:
    ok = failed = 0

    for cls, critical, description in _WINDOWS_COLLECTORS:
        collector = cls()
        try:
            status = await _run_collector(collector, connection, raw)
            if status in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}:
                ok += 1
            else:
                failed += 1
                raw.collector_errors.append({"collector": collector.name, "error": status})
            logger.debug("Windows collector OK: %s (%s)", collector.name, description)
        except Exception as exc:
            logger.warning("Windows collector FAILED: %s (%s): %s", collector.name, description, exc)
            failed += 1
            raw.collector_errors.append({
                "collector": collector.name,
                "description": description,
                "error": classify_error(exc),
            })
            if critical:
                message = str(exc).strip() or type(exc).__name__
                raise ScanFailure(classify_error(exc), f"Windows {description} collector: {message[:500]}") from exc

    return ok, failed


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

async def _connect_ssh(asset: Asset, credential: Credential, secret: str) -> SSHConnection:
    if credential.type not in {"ssh_password", "ssh_private_key"}:
        raise ScanFailure("AUTH_FAILED", "Invalid credential type for SSH")

    conn = SSHConnection(
        asset.ip_address,
        credential.port or 22,
        credential.username,
        password=secret if credential.type == "ssh_password" else None,
        private_key=secret if credential.type == "ssh_private_key" else None,
        timeout=settings.ssh_connect_timeout,
        command_timeout=settings.command_timeout,
    )
    try:
        await asyncio.wait_for(conn.connect(), settings.ssh_connect_timeout)
        return conn
    except asyncio.CancelledError:
        await conn.close()
        raise
    except asyncio.TimeoutError:
        await conn.close()
        raise ScanFailure("TIMEOUT", "SSH connection timed out")
    except Exception:
        try:
            await conn.close()
        except Exception:
            pass
        raise


def _create_winrm(asset: Asset, credential: Credential, secret: str) -> WinRMConnection:
    if credential.type != "winrm_password":
        raise ScanFailure("AUTH_FAILED", "Invalid credential type for WinRM")

    use_https = getattr(credential, "use_https", False)
    verify_tls = credential.verify_tls if use_https else False
    port = credential.port or (5986 if use_https else 5985)

    username = credential.username.strip()
    if "\\" not in username and "@" not in username:
        username = (
            f"{credential.domain}\\{username}" if credential.domain
            else f".\\{username}"
        )

    logger.info("WinRM → %s:%s https=%s user=%s", asset.ip_address, port, use_https, username)
    return WinRMConnection(
        asset.ip_address, port, username, secret,
        https=use_https, verify_tls=verify_tls,
        timeout=settings.winrm_connect_timeout,
        command_timeout=settings.command_timeout,
    )


# ---------------------------------------------------------------------------
# Collector runner
# ---------------------------------------------------------------------------

_WINDOWS_SOURCES = {
    "windows.services": ("service",),
    "windows.features": ("windows_feature", "windows_capability", "driver"),
}


async def _run_collector(collector, connection, raw: RawInventory) -> CollectionStatus:
    sources = _WINDOWS_SOURCES.get(collector.name, (collector.name.split(".", 1)[-1],))
    before = (
        len(raw.software), len(raw.updates), len(raw.services),
        len(raw.features), len(raw.capabilities), len(raw.drivers),
    )
    try:
        reported = await asyncio.wait_for(collector.collect(connection, raw), settings.command_timeout)
    except Exception as exc:
        status = CollectionStatus.UNAVAILABLE if classify_error(exc) in {
            "AUTH_FAILED", "UNREACHABLE", "TIMEOUT",
        } else CollectionStatus.FAILED
        for source in sources:
            raw.coverage[source] = {"collector": collector.name, "status": status}
        raise

    after = (
        len(raw.software), len(raw.updates), len(raw.services),
        len(raw.features), len(raw.capabilities), len(raw.drivers),
    )
    if reported is not None:
        status = reported
    elif collector.name == "linux.system":
        status = CollectionStatus.SUCCESS if all(raw.system.os_evidence.get(field) for field in ("ID", "VERSION_ID")) else CollectionStatus.PARTIAL
    elif collector.name == "windows.system":
        build = raw.system.os_evidence
        status = CollectionStatus.SUCCESS if build.get("CurrentBuild") and build.get("UBR") is not None else CollectionStatus.PARTIAL
    elif collector.name.startswith("windows."):
        # These commands can silently skip users, keys or protected paths.
        # Their positive observations are useful, but absence proves nothing.
        status = CollectionStatus.PARTIAL if after != before else CollectionStatus.UNAVAILABLE
    else:
        status = CollectionStatus.SUCCESS if after != before else CollectionStatus.EMPTY
    for source in sources:
        entry = raw.coverage.setdefault(source, {"collector": collector.name, "status": status})
        if source == "updates":
            entry["scope"] = "Win32_QuickFixEngineering"
    return status


def _software_key(name: str, source: str, ecosystem: str, architecture: str) -> tuple:
    return name.casefold(), source, ecosystem, architecture


async def _upsert_current_inventory(db, asset_id: int, items: list[dict], coverage: dict):
    current = (await db.scalars(
        select(Software).where(Software.asset_id == asset_id).order_by(Software.id)
    )).all()
    by_key = {
        _software_key(row.name, row.source, row.ecosystem, row.architecture): row for row in current
    }
    seen = set()
    now = datetime.now(timezone.utc)

    for item in items:
        source = item.get("source", "unknown")
        ecosystem = item.get("ecosystem", "system")
        architecture = item.get("architecture", "unknown")
        key = _software_key(item["name"], source, ecosystem, architecture)
        row = by_key.get(key)
        if row is None:
            row = Software(asset_id=asset_id, name=item["name"], source=source,
                           ecosystem=ecosystem, architecture=architecture, first_seen=now)
            db.add(row)
            current.append(row)
            by_key[key] = row

        row.version = item["version"]
        row.version_upstream = item.get("version_upstream")
        row.vendor = item.get("vendor")
        row.source_package = item.get("source_package")
        row.package_source = item.get("package_source")
        row.purl = item.get("purl")
        row.evidence = item.get("evidence")
        row.observation = {
            **{key: item.get(key) for key in ("raw_name", "raw_version", "observations", "multiple_versions")},
            "collection_status": coverage.get(source, {}).get("status"),
        }
        row.observation_status = "PRESENT"
        row.last_seen = row.inventory_updated_at = now
        row.active = True
        seen.add(key)

    for row in current:
        key = _software_key(row.name, row.source, row.ecosystem, row.architecture)
        if not row.active or key in seen:
            continue
        status = coverage.get(row.source, {}).get("status")
        # Sources without complete coverage cannot confirm an absence.
        removed = status in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}
        state = "REMOVED" if removed else "STALE"
        if row.observation_status != state or (row.observation or {}).get("collection_status") != status:
            row.observation_status = state
            row.observation = {**(row.observation or {}), "collection_status": status}
            row.inventory_updated_at = now
            row.active = not removed

    await db.flush()
    return [row for row in current if row.active]
