"""
Сервис сканирования активов.

Поддерживает Linux (SSH) и Windows (WinRM).
Windows-коллекторы выполняются в настраиваемом порядке согласно этапам 1–7.
"""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar
from time import monotonic
from dataclasses import dataclass, field
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decrypt_secret
from app.db.database import SessionLocal
from app.db.models import (
    Asset, Credential, InventoryEvent, InventorySnapshot, Scan, ScanTaskRun, ScanTaskTarget, Software,
)
from app.domain.inventory import CollectionStatus, RawInventory, UserAccount, UsersInventory, upgrade_users_section
from app.domain.software_policy import (
    WINDOWS_APPLICATION_SOURCES, WINDOWS_LEGACY_APPLICATION_SOURCES, is_inventory_software, windows_application_rows,
)
from app.domain.storage import removable_evidence
from app.domain.task_credentials import credential_platform, task_credential_ids
from app.connections.ssh import SSHConnection
from app.connections.winrm import WinRMConnection
from app.connections.network_ssh import NetworkSSHConnection
from app.connections.base import Connection

# Linux
from app.collectors.linux.system import LinuxSystemCollector
from app.collectors.linux.users import LinuxUsersCollector
from app.collectors.linux.dpkg import DpkgCollector
from app.collectors.linux.rpm import RpmCollector
from app.collectors.linux.apk import ApkCollector

# Сетевое оборудование (коммутаторы/маршрутизаторы/МСЭ) — SSH CLI
from app.collectors.network import NetworkDetectCollector, pick_network_collector

# Windows — порядок соответствует этапам 1–7
from app.collectors.windows.system import WindowsSystemCollector
from app.collectors.windows.registry import WindowsRegistryCollector   # 1
from app.collectors.windows.appx import WindowsAppxCollector           # 2
from app.collectors.windows.msi import WindowsMsiCollector             # 3
from app.collectors.windows.user_apps import WindowsUserAppsCollector
from app.collectors.windows.services import WindowsServicesCollector      # 6
from app.collectors.windows.features import WindowsFeaturesCollector      # 7
from app.collectors.windows.updates import WindowsUpdateCollector
from app.collectors.windows.users import WindowsUsersCollector

from app.services.software_aggregation import consolidate_software
from app.normalization.normalizer import normalize, diff_inventory, fingerprint
from app.services.inventory_projection import software_document
from app.services.errors import classify_error
from app.services.audit import audit
from app.core.logging import event, set_context
from app.services.scan_diagnostics import stage_event

from app.services.inventory_merge import merge_raw_inventory

logger = logging.getLogger(__name__)
scan_events: ContextVar[list | None] = ContextVar("scan_events", default=None)
scan_trace: ContextVar[dict | None] = ContextVar("scan_trace", default=None)


def record_stage(stage: str) -> None:
    trace = scan_trace.get()
    if trace is not None:
        trace["stage"] = stage
        trace["started"] = monotonic()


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
    (WindowsUserAppsCollector,    False, "installed user applications"),
    (WindowsServicesCollector,   False, "services"),                      # 6
    (WindowsFeaturesCollector,   False, "features/capabilities/drivers"), # 7
    (WindowsUpdateCollector,     False, "kb updates"),
    (WindowsUsersCollector, False, "user accounts"),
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
    stage_events: list[dict] = field(default_factory=list)


@dataclass
class CredentialInventory:
    status: str
    inventory: RawInventory | None = None
    error: str | None = None
    collectors_ok: int = 0
    collectors_failed: int = 0
    stage: str | None = None


async def collect_scan(scan_id: int, asset_id: int, started: datetime) -> ScanResult:
    async with SessionLocal() as db:
        asset = await db.get(Asset, asset_id)
        if asset is None:
            return ScanResult("FAILED", "Asset not found")
        task = (await db.execute(
            select(ScanTaskTarget.ip_address, ScanTaskRun.configuration)
            .join(ScanTaskRun).where(ScanTaskTarget.scan_id == scan_id)
        )).one_or_none()
        configuration = {}
        credential_types = None
        if task is None:
            ids = task_credential_ids({"credential_id": asset.credential_id})
        else:
            address, configuration = task
            platform = configuration.get("platform")
            if address != asset.ip_address or (platform and platform != asset.platform):
                return ScanResult("FAILED", "Asset address or platform changed after the task was queued")
            ids = task_credential_ids(configuration)
            if platform is None:
                rows = await db.execute(select(Credential.id, Credential.type).where(Credential.id.in_(ids)))
                credential_types = dict(rows.tuples().all())
    profile = configuration.get("profile", "full_inventory")
    portable_paths = configuration.get("portable_paths") or asset.portable_paths or []
    if credential_types is not None:
        return await collect_by_credential_platform(asset, scan_id, started, profile, portable_paths, ids, credential_types)
    if not ids:
        return ScanResult("AUTH_FAILED", "No credential assigned")
    return await collect_for_target(asset, scan_id, started, profile, portable_paths, ids)


async def collect_by_credential_platform(
    asset: Asset, scan_id: int, started: datetime, profile: str, portable_paths: list[str], ids: list[int],
    credential_types: dict[int, str], credentials: dict[int, tuple[Credential, str]] | None = None,
) -> ScanResult:
    groups = {}
    for credential_id in ids:
        if credential_id not in credential_types:
            continue
        platform = credential_platform(credential_types[credential_id])
        if asset.pending_discovery or platform == asset.platform:
            groups.setdefault(platform, []).append(credential_id)

    if not groups:
        return ScanResult("AUTH_FAILED", "No matching credential available")

    original_platform = asset.platform
    first_result = None
    attempts = []
    events = []
    try:
        for platform, group in groups.items():
            asset.platform = platform
            timeout = settings.scan_timeout if len(groups) > 1 and len(group) == 1 else None
            try:
                async with asyncio.timeout(timeout):
                    result = await collect_for_target(asset, scan_id, started, profile, portable_paths, group, credentials)
            except TimeoutError:
                result = ScanResult("TIMEOUT", "Exceeded per-credential timeout")
            attempts.extend(result.credential_attempts)
            events.extend(result.stage_events)
            if first_result is None or result.status in {"SUCCESS", "PARTIAL_SUCCESS"}:
                first_result = result
            if result.status in {"SUCCESS", "PARTIAL_SUCCESS"}:
                break
    finally:
        asset.platform = original_platform

    first_result.credential_attempts = attempts
    first_result.stage_events = events
    return first_result


async def collect_for_target(
    asset: Asset, scan_id: int, started: datetime, profile: str, portable_paths: list[str], ids: list[int],
    credentials: dict[int, tuple[Credential, str]] | None = None,
) -> ScanResult:
    events = []
    token = scan_events.set(events)
    set_context(protocol="winrm" if asset.platform == "windows" else "ssh")
    try:
        result = await _collect_target(asset, scan_id, started, profile, portable_paths, ids, credentials)
        result.stage_events = events
        return result
    finally:
        scan_events.reset(token)


async def _collect_target(asset, scan_id, started, profile, portable_paths, ids, credentials):
    if profile in {"connection_check", "discovery"}:
        from app.services.connection_check import check_connection
        if credentials is None:
            async with SessionLocal() as db:
                selected = [(await db.get(Credential, credential_id), None) for credential_id in ids]
        else:
            selected = [credentials[credential_id] for credential_id in ids if credential_id in credentials]
        attempts = []
        for credential, secret in selected:
            if credential is None:
                continue
            attempt = await check_connection(asset, credential, secret=secret)
            attempts.append(attempt)
            for step in attempt["stages"]:
                scan_events.get().append(stage_event(
                    "port_availability" if step["stage"] == "connection" else step["stage"],
                    step["status"], duration_ms=step["duration_ms"], reason=step.get("reason_code"),
                ))
            if attempt["hostname"]:
                return ScanResult("SUCCESS", credential_attempts=attempts)
        errors = [step for attempt in attempts for step in attempt["stages"] if step["status"] not in {"SUCCESS", "SKIPPED"}]
        error = errors[0] if errors else {"status": "AUTH_FAILED", "stage": "credential"}
        return ScanResult(error["status"], f'{error["stage"]}: {error["status"]}', credential_attempts=attempts)

    aggregate = None
    attempts = []
    ok = failed = 0
    for credential_id in ids:
        attempt_started = monotonic()
        try:
            async with asyncio.timeout(settings.scan_timeout if len(ids) > 1 else None):
                asset.portable_paths = portable_paths
                asset.inventory_profile = profile
                if credentials is None:
                    result = await collect_with_credential(asset, credential_id, scan_id)
                elif credential_id in credentials:
                    result = await collect_with_credential(asset, credential_id, scan_id, credentials[credential_id])
                else:
                    result = CredentialInventory("AUTH_FAILED", error="Credential unavailable")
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
        attempts.append({
            "credential_id": credential_id, "status": result.status, "error": result.error,
            "duration_ms": round((monotonic() - attempt_started) * 1000),
            "stage": result.stage, "coverage": raw.coverage if raw else {},
        })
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
    stage_started = monotonic()
    record_stage("data_normalization")
    details = scan_events.get()
    try:
        payload = normalize(
            aggregate, scan_id=scan_id, started_at=started,
            finished_at=datetime.now(timezone.utc), status=status,
        )
    except Exception:
        event(logger, logging.ERROR, "SOFTWARE_NORMALIZATION_FAILED", "Inventory normalization failed", exc_info=True)
        if details is not None:
            details.append(stage_event("normalization", "FAILED", started=stage_started, reason="DATA_PARSE_FAILED"))
        return ScanResult("FAILED", "Inventory normalization failed", ok, failed, credential_attempts=attempts)
    if details is not None:
        details.append(stage_event("normalization", "SUCCESS", started=stage_started))
    event(logger, logging.INFO, "INVENTORY_COLLECTION_COMPLETED", "Inventory collection completed", status=status)
    if profile == "software_inventory":
        payload["profile"] = profile
        payload["complete"] = False
        if status == "SUCCESS":
            status = "PARTIAL_SUCCESS"
            payload["scan"]["status"] = status
    elif profile == "vulnerability_scan":
        # Заглушка: сбор полностью совпадает с full_inventory (полнота и
        # статус не меняются) — пометка профиля лишь фиксирует точку, где
        # позже появится кастомная/выборочная выгрузка в CVE Monitor.
        # См. app/services/cve_monitor_export.py.
        payload["profile"] = profile
    return ScanResult(status, error, ok, failed, payload, attempts)


async def collect_with_credential(
    asset: Asset, credential_id: int, scan_id: int, resolved: tuple[Credential, str] | None = None,
) -> CredentialInventory:
    connection: Connection | None = None
    raw_inventory = RawInventory(portable_paths=asset.portable_paths or [])
    ok = failed = 0
    stage = "Load scan configuration"
    record_stage(stage)
    connection_started = monotonic()
    events = scan_events.get()

    try:
        if resolved is not None:
            credential, secret = resolved
        else:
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
                await audit(db, "credential.used", "credential", credential_id,
                            details={"scan_id": scan_id, "asset_id": asset.id})
                await db.commit()

        software_only = getattr(asset, "inventory_profile", "full_inventory") == "software_inventory"
        if asset.platform == "linux":
            stage = f"SSH connection to {asset.ip_address}:{credential.port or 22}"
            record_stage(stage)
            connection = await _connect_ssh(asset, credential, secret)
            if events is not None:
                events.append(stage_event("connection", "SUCCESS", started=connection_started))
            stage = "Linux inventory collection"
            ok, failed = await _collect_linux(connection, raw_inventory, software_only=software_only)
        elif asset.platform == "windows":
            connection = _create_winrm(asset, credential, secret)
            stage = f"WinRM connection to {asset.ip_address}:{connection.port} ({'HTTPS' if connection.https else 'HTTP'})"
            record_stage(stage)
            await connection.connect()
            if events is not None:
                events.append(stage_event("connection", "SUCCESS", started=connection_started))
            stage = "Windows inventory collection"
            ok, failed = await _collect_windows(connection, raw_inventory, software_only=software_only)
        elif asset.platform == "network":
            stage = f"SSH connection to {asset.ip_address}:{credential.port or 22} (network device CLI)"
            record_stage(stage)
            connection = await _connect_network_ssh(asset, credential, secret)
            if events is not None:
                events.append(stage_event("connection", "SUCCESS", started=connection_started))
            stage = "Network device inventory collection"
            ok, failed = await _collect_network(connection, raw_inventory)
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
        if events is not None:
            reason = "UNSUPPORTED_OS" if exc.message.startswith("Unsupported platform") else None
            events.append(stage_event("system" if reason else "configuration", exc.status, reason=reason))
        return CredentialInventory(exc.status, error=exc.status, collectors_ok=ok, collectors_failed=failed, stage=stage)
    except Exception as exc:
        status = classify_error(exc)
        connecting = stage.startswith(("SSH connection", "WinRM connection"))
        reason = ("CONNECTION_REFUSED" if isinstance(exc, ConnectionRefusedError) else
                  "CONNECTION_TIMEOUT" if connecting and status == "TIMEOUT" else None)
        if events is not None:
            events.append(stage_event("authentication" if status == "AUTH_FAILED" else
                                      "connection" if connecting else "system", status,
                                      started=connection_started, reason=reason))
        code = ("SSH_CONNECTION_FAILED" if stage.startswith("SSH connection") else
                "WINRM_AUTH_FAILED" if status == "AUTH_FAILED" and asset.platform == "windows" else "SCAN_COLLECTION_FAILED")
        event(logger, logging.WARNING, code, "Credentialed inventory phase failed", status=status, exc_info=True)
        return CredentialInventory(status, error=f"{type(exc).__name__}: {status}",
                                   collectors_ok=ok, collectors_failed=failed, stage=stage)
    finally:
        if connection:
            try:
                await connection.close()
            except Exception:
                logger.warning("Error closing connection for scan %s", scan_id, exc_info=True)


def _update_users(payload: dict, previous: InventorySnapshot | None, scan: Scan) -> None:
    prior_payload = dict(previous.payload) if previous else {}
    upgrade_users_section(prior_payload)
    upgrade_users_section(payload)
    prior = prior_payload.get("users")
    incoming = payload.pop("users", None)
    if incoming is None or scan.profile == "software_inventory":
        if prior is not None:
            payload["users"] = prior
        return

    try:
        users = UsersInventory.model_validate(incoming)
    except ValidationError:
        users = UsersInventory(status=CollectionStatus.FAILED)
    users.retained = False
    users.collected_at = None
    if users.status == CollectionStatus.EMPTY:
        users.items = []
        users.collected_at = scan.finished_at
    elif users.status in {CollectionStatus.SUCCESS, CollectionStatus.PARTIAL} and users.items:
        users.collected_at = scan.finished_at
        if prior and users.status == CollectionStatus.PARTIAL:
            merged = {user.identity(): user for user in users.items}
            for user in UsersInventory.model_validate(prior).items:
                merged.setdefault(user.identity(), user)
            users.retained = len(merged) > len(users.items)
            users.items = sorted(merged.values(), key=UserAccount.sort_key)
    else:
        users.items = []
        if prior and users.status in {CollectionStatus.FAILED, CollectionStatus.UNAVAILABLE, CollectionStatus.PARTIAL}:
            prior_users = UsersInventory.model_validate(prior)
            users.items = prior_users.items
            users.collected_at = prior_users.collected_at
            users.retained = bool(users.items) or users.collected_at is not None
    payload["users"] = users.model_dump(mode="json", exclude_none=True)


async def save_inventory(db: AsyncSession, scan: Scan, asset: Asset, payload: dict) -> None:
    from app.services.device_inventory import record_device
    from app.services.software_registry_projection import update_registry

    await db.execute(select(Asset.id).where(Asset.id == asset.id).with_for_update())
    previous = await db.scalar(
        select(InventorySnapshot)
        .where(InventorySnapshot.asset_id == asset.id)
        .order_by(InventorySnapshot.id.desc())
        .limit(1)
    )
    if previous and previous.scan_id == scan.id:
        return
    if previous and scan.started_at:
        previous_scan = await db.get(Scan, previous.scan_id)
        if previous_scan and previous_scan.started_at and previous_scan.started_at > scan.started_at:
            return
    _update_users(payload, previous, scan)
    if previous and payload.get("profile") == "software_inventory":
        for section in ("updates", "features", "capabilities", "drivers"):
            if section in previous.payload:
                payload[section] = previous.payload[section]
        for source in ("updates", "windows_feature", "windows_capability", "driver"):
            if source in previous.payload.get("coverage", {}):
                payload["coverage"][source] = {
                    **previous.payload["coverage"][source],
                    "status": CollectionStatus.UNAVAILABLE, "reason": "Not collected by the software inventory profile",
                }
    asset.pending_discovery = False
    identity = payload.setdefault("asset", {})
    identity["asset_id"] = asset.id
    hostname = identity.get("hostname")
    fqdn = (identity.get("fqdn") or hostname or "").rstrip(".")
    if hostname:
        asset.hostname = hostname[:255]
    if "." in fqdn:
        asset.fqdn = fqdn[:255]
    if payload.get("device") is not None:
        await record_device(db, asset, scan, payload["device"])
    observed = payload["software"]
    devices = (payload.get("storage") or {}).get("devices", [])
    application_sources = payload.get("application_sources")
    excluded_sources = WINDOWS_LEGACY_APPLICATION_SOURCES if asset.platform == "windows" else ()
    if excluded_sources:
        observed = windows_application_rows(observed, devices)
    active = await _upsert_current_inventory(
        db, asset.id, observed, payload.get("coverage", {}), devices=devices, application_sources=application_sources, excluded_sources=excluded_sources,
    )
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
    await update_registry(db, snapshot, scan.finished_at or snapshot.collected_at, consolidated,
                          accept_partial=asset.platform == "windows", excluded_sources=excluded_sources)
    if settings.cve_monitor_import_url:
        from app.db.models import SnapshotDelivery
        db.add(SnapshotDelivery(snapshot_id=snapshot.id))
    # vulnerability_scan — заглушка для будущей кастомной выгрузки; сейчас
    # не делает ничего поверх обычной доставки снэпшота выше. См.
    # app/services/cve_monitor_export.py.
    from app.services.cve_monitor_export import maybe_export_vulnerability_snapshot
    await maybe_export_vulnerability_snapshot(asset, snapshot, scan.profile)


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


async def _collect_linux(connection: SSHConnection, raw: RawInventory, *, software_only: bool = False) -> tuple[int, int]:
    ok = failed = 0
    try:
        status = await _run_collector(LinuxSystemCollector(), connection, raw)
        if status == CollectionStatus.SUCCESS:
            ok += 1
        else:
            failed += 1
            raw.collector_errors.append({"collector": "linux.system", "error": status})
    except Exception as exc:
        raise ScanFailure(classify_error(exc), "Linux system collector failed") from exc

    collectors = _pick_linux_collectors(raw)
    if not collectors:
        raw.coverage["package_manager"] = {"collector": None, "status": CollectionStatus.UNSUPPORTED}
        raw.collector_errors.append({"collector": "package_manager", "error": "UNSUPPORTED"})
        failed += 1
    if not software_only:
        collectors.append(LinuxUsersCollector())
    for collector in collectors:
        try:
            status = await _run_collector(collector, connection, raw)
            if status in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}:
                ok += 1
            else:
                failed += 1
                raw.collector_errors.append({"collector": collector.name, "error": status})
        except Exception as exc:
            event(logger, logging.WARNING, "COLLECTOR_FAILED", "Collector failed", collector_id=collector.name,
                  error_code=classify_error(exc), exc_info=True)
            failed += 1
            raw.collector_errors.append({"collector": collector.name, "error": classify_error(exc)})

    return ok, failed


# ---------------------------------------------------------------------------
# Windows — этапы 1–7
# ---------------------------------------------------------------------------

async def _collect_windows(connection: WinRMConnection, raw: RawInventory, *, software_only: bool = False) -> tuple[int, int]:
    raw.application_sources = WINDOWS_APPLICATION_SOURCES
    ok = failed = 0

    for cls, critical, description in _WINDOWS_COLLECTORS:
        if software_only and cls in {WindowsFeaturesCollector, WindowsUpdateCollector, WindowsUsersCollector}:
            continue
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
            event(logger, logging.WARNING, "COLLECTOR_FAILED", "Collector failed", collector_id=collector.name,
                  error_code=classify_error(exc), exc_info=True)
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
# Сетевое оборудование (коммутаторы/маршрутизаторы/МСЭ) — SSH CLI
# ---------------------------------------------------------------------------

async def _collect_network(connection: NetworkSSHConnection, raw: RawInventory) -> tuple[int, int]:
    """Детект вендора/платформы, затем один вендор-специфичный коллектор,
    заполняющий raw.device (DeviceObservation) за один проход."""
    ok = failed = 0
    try:
        status = await _run_collector(NetworkDetectCollector(), connection, raw)
        if status in {CollectionStatus.SUCCESS, CollectionStatus.PARTIAL}:
            ok += 1
        else:
            failed += 1
            raw.collector_errors.append({"collector": "network.detect", "error": status})
    except Exception as exc:
        raise ScanFailure(classify_error(exc), "Network device detection failed") from exc

    collector = pick_network_collector(connection.vendor)
    try:
        status = await _run_collector(collector, connection, raw)
        if status in {CollectionStatus.SUCCESS, CollectionStatus.PARTIAL, CollectionStatus.EMPTY}:
            ok += 1
        else:
            failed += 1
            raw.collector_errors.append({"collector": collector.name, "error": status})
    except Exception as exc:
        event(logger, logging.WARNING, "COLLECTOR_FAILED", "Collector failed", collector_id=collector.name,
              error_code=classify_error(exc), exc_info=True)
        failed += 1
        raw.collector_errors.append({"collector": collector.name, "error": classify_error(exc)})

    return ok, failed


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _create_ssh(asset: Asset, credential: Credential, secret: str) -> SSHConnection:
    if credential.type not in {"ssh_password", "ssh_private_key"}:
        raise ScanFailure("AUTH_FAILED", "Invalid credential type for SSH")

    return SSHConnection(
        asset.ip_address,
        credential.port or 22,
        credential.username,
        password=secret if credential.type == "ssh_password" else None,
        private_key=secret if credential.type == "ssh_private_key" else None,
        timeout=settings.ssh_connect_timeout,
        command_timeout=settings.command_timeout,
    )


async def _connect_ssh(asset: Asset, credential: Credential, secret: str) -> SSHConnection:
    conn = _create_ssh(asset, credential, secret)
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


def _create_network_ssh(asset: Asset, credential: Credential, secret: str) -> NetworkSSHConnection:
    if credential.type not in {"ssh_password", "ssh_private_key"}:
        raise ScanFailure("AUTH_FAILED", "Invalid credential type for SSH")

    return NetworkSSHConnection(
        asset.ip_address,
        credential.port or 22,
        credential.username,
        password=secret if credential.type == "ssh_password" else None,
        private_key=secret if credential.type == "ssh_private_key" else None,
        timeout=settings.ssh_connect_timeout,
        command_timeout=settings.command_timeout,
    )


async def _connect_network_ssh(asset: Asset, credential: Credential, secret: str) -> NetworkSSHConnection:
    conn = _create_network_ssh(asset, credential, secret)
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

    event(logger, logging.DEBUG, "WINRM_TRANSPORT_CONFIGURED", "WinRM transport configured")
    return WinRMConnection(
        asset.ip_address, port, username, secret,
        https=use_https, verify_tls=verify_tls,
        timeout=settings.winrm_connect_timeout,
        command_timeout=settings.command_timeout,
    )


# ---------------------------------------------------------------------------
# Collector runner
# ---------------------------------------------------------------------------

_COLLECTOR_SCOPES = {
    "users": "Local and domain user accounts visible to this asset",
    "registry": "Accessible machine and user uninstall hives",
    "msi": "Products visible to Windows Installer under this account",
    "appx": "AppX packages visible under the reported user scope",
    "user_app": "Start Menu shortcuts targeting applications in local user AppData folders",
    "service": "Windows services visible to this account",
    "dpkg": "Installed dpkg package database",
    "rpm": "Installed RPM package database",
    "apk": "Installed APK package database",
    "device": "Hardware, interfaces and optics reported by the device CLI",
}

_WINDOWS_SOURCES = {
    "windows.services": ("service",),
    "windows.features": ("windows_feature", "windows_capability", "driver"),
}

_NETWORK_SOURCES = {
    "network.detect": ("system",),
    "network.hardware": ("device",),
}


async def _run_collector(collector, connection, raw: RawInventory) -> CollectionStatus:
    sources = (
        _WINDOWS_SOURCES.get(collector.name)
        or _NETWORK_SOURCES.get(collector.name)
        or (collector.name.split(".", 1)[-1],)
    )
    before = (
        len(raw.software), len(raw.updates), len(raw.services),
        len(raw.features), len(raw.capabilities), len(raw.drivers),
    )
    started = monotonic()
    events = scan_events.get()
    kind = collector.name.rsplit(".", 1)[-1]
    category = ("system" if kind in {"system", "detect"} else "network" if "network" in kind else
                "identity" if kind in {"users", "groups"} else "hardware" if "hardware" in kind else "software")
    record_stage(collector.name)
    try:
        reported = await asyncio.wait_for(collector.collect(connection, raw), settings.command_timeout)
    except Exception as exc:
        if events is not None:
            reason = classify_error(exc)
            events.append(stage_event(category, reason, started=started, collector=collector.name))
        status = CollectionStatus.UNAVAILABLE if classify_error(exc) in {
            "AUTH_FAILED", "UNREACHABLE", "TIMEOUT",
        } else CollectionStatus.FAILED
        for source in sources:
            raw.coverage[source] = {
                **raw.coverage.get(source, {}), "collector": collector.name, "status": status,
                "duration_ms": round((monotonic() - started) * 1000), "reason": classify_error(exc),
                "scope": _COLLECTOR_SCOPES.get(source, collector.name),
            }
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
        entry["duration_ms"] = round((monotonic() - started) * 1000)
        entry.setdefault("scope", _COLLECTOR_SCOPES.get(source, collector.name))
        entry["observations"] = len(raw.users) if source == "users" else sum(item.source == source for item in raw.software)
        if entry["status"] not in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}:
            entry.setdefault("reason", "Scope verification incomplete" if entry["status"] == CollectionStatus.PARTIAL
                             else "Collector reported no verified coverage")
        if source == "updates":
            entry["scope"] = "Win32_QuickFixEngineering"
    if events is not None:
        events.append(stage_event(category, status, started=started, collector=collector.name))
    return status


def _software_key(name: str, source: str, ecosystem: str, architecture: str) -> tuple:
    return name.casefold(), source, ecosystem, architecture


async def _upsert_current_inventory(db, asset_id: int, items: list[dict], coverage: dict, *,
                                    devices=(), application_sources=None, excluded_sources=()):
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
        if source in excluded_sources or (application_sources is not None and source not in application_sources):
            continue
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
        observations = (row.observation or {}).get("observations") or []
        evidence = [entry.get("evidence") for entry in observations] or [row.evidence]
        excluded_storage = bool(devices) and all(removable_evidence(entry, devices) for entry in evidence)
        excluded_source = row.source in excluded_sources or (
            application_sources is not None and row.source not in application_sources
        )
        removed = excluded_source or excluded_storage or status in {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}
        state = "REMOVED" if removed else "STALE"
        if row.observation_status != state or (row.observation or {}).get("collection_status") != status:
            row.observation_status = state
            row.observation = {**(row.observation or {}), "collection_status": status}
            row.inventory_updated_at = now
            row.active = not removed

    await db.flush()
    return [row for row in current if row.active]
