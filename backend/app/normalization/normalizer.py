"""
Нормализация и diff инвентаря.

normalize()       — из RawInventory → финальный JSON-payload (schema 1.2)
fingerprint()     — SHA-256 хеш payload для детекта изменений
diff_inventory()  — список событий installed/version_changed/removed

Схема 1.2 (добавлено по сравнению с 1.1):
  - software[].source теперь содержит источник:
      registry | appx | msi | winget | chocolatey | scoop |
      filesystem | service | windows_feature | windows_capability | driver |
      dpkg | rpm | apk
  - payload.services   — список Windows-сервисов
  - payload.features   — Windows Server Features (installed)
  - payload.capabilities — Windows Capabilities (installed)
  - payload.drivers    — OEM-драйверы
"""
import hashlib
import json
import re

from app.domain.inventory import RawInventory, UserAccount, UsersInventory
from app.domain.software_policy import is_inventory_software
from app.domain.storage import removable_evidence
from app.core.config import settings


# --- Санитизация: PostgreSQL не принимает NUL (0x00) в text/varchar ---
_NUL_RE = re.compile(r"\x00")


def _clean_str(value):
    """Убирает NUL-байты из строки. Не-строки возвращает как есть."""
    if not isinstance(value, str):
        return value
    return _NUL_RE.sub("", value)


def _clean_obj(value):
    """Рекурсивно чистит NUL во всех строках dict (включая ключи), list, tuple."""
    if isinstance(value, str):
        return _NUL_RE.sub("", value)
    if isinstance(value, dict):
        return {
            (_clean_str(k) if isinstance(k, str) else k): _clean_obj(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_clean_obj(x) for x in value]
    if isinstance(value, tuple):
        return tuple(_clean_obj(x) for x in value)
    return value


def _software_key(x: dict) -> tuple:
    return (
        x["name"].casefold(),
        x.get("source", "unknown"),
        x.get("ecosystem", "system"),
        x.get("architecture", "unknown"),
    )


def normalize(
    raw: RawInventory,
    *,
    scan_id=None,
    started_at=None,
    finished_at=None,
    status: str = "SUCCESS",
) -> dict:
    unique: dict[tuple, dict] = {}

    for item in raw.software:
        if raw.application_sources is not None and item.source not in raw.application_sources:
            continue
        if removable_evidence(item.evidence, raw.system.storage_devices):
            continue
        # 1) чистим NUL, 2) только потом strip()
        name = (_clean_str(item.name) or "").strip()
        if not name:
            continue

        source = _clean_str(item.source) or "unknown"
        if not is_inventory_software(name, source):
            continue
        ecosystem = _clean_str(item.ecosystem) or "system"
        arch = _clean_str(item.architecture) or "unknown"
        version = (_clean_str(item.version) or "").strip() or "unknown"

        vendor = _clean_str(item.vendor)
        vendor = vendor.strip() if vendor else None

        obj = {
            "name": name,
            "version": version,
            "version_upstream": _clean_str(item.version_upstream) or version,
            "vendor": vendor,
            "source": source,
            "source_package": _clean_str(item.source_package) or name,
            "package_source": _clean_str(item.package_source),
            "ecosystem": ecosystem,
            "architecture": arch,
            "purl": _clean_str(item.purl) if source in {"dpkg", "rpm", "apk"} else None,
            "raw_name": item.raw_name if item.raw_name is not None else item.name,
            "raw_version": item.raw_version if item.raw_version is not None else item.version,
            "evidence": _clean_obj(item.evidence),   # <-- тут был виновник
        }
        current = unique.setdefault(_software_key(obj), obj)
        observation = {key: obj[key] for key in ("raw_name", "raw_version", "version", "evidence", "purl")}
        observations = current.setdefault("observations", [])
        if observation not in observations:
            observations.append(observation)
        if current["version"] in {"unknown", "installed"} and version not in {"unknown", "installed"}:
            current.update({key: value for key, value in obj.items() if key != "observations" and value is not None})
        for key in ("vendor", "package_source", "purl"):
            if not current.get(key):
                current[key] = obj.get(key)

    for item in unique.values():
        item["observations"].sort(key=lambda value: json.dumps(value, sort_keys=True))
        item["multiple_versions"] = len({
            obs["version"] for obs in item["observations"] if obs["version"] not in {"unknown", "installed"}
        }) > 1
        if item["multiple_versions"]:
            item["purl"] = None

    s = raw.system
    platform_data = {}
    if s.platform == "windows":
        fields = {
            "product_name": "ProductName", "edition_id": "EditionID",
            "display_version": "DisplayVersion", "current_build": "CurrentBuild",
            "ubr": "UBR", "full_version": "full_version",
        }
        platform_data = {key: s.os_evidence.get(field) for key, field in fields.items()}
    elif s.platform == "linux":
        platform_data = {
            "distribution_id": s.os_evidence.get("ID"),
            "version_id": s.os_evidence.get("VERSION_ID"),
            "id_like": s.os_id_like,
            "version_codename": s.os_evidence.get("VERSION_CODENAME"),
        }

    payload = {
        "schema_version": "1.3",
        "scanner": {
            "id": settings.scanner_id,
            "version": settings.scanner_version,
        },
        "scan": {
            "id": str(scan_id) if scan_id is not None else None,
            "started_at": started_at.isoformat() if started_at else None,
            "finished_at": finished_at.isoformat() if finished_at else None,
            "status": status,
        },
        "asset": {
            "hostname": s.hostname,
            "fqdn": s.fqdn,
            "ip_address": s.ip_address,
            "serial_number": s.serial_number,
            "os": {
                "type": s.platform,
                "vendor": s.os_vendor,
                "name": s.os_name,
                "version": s.os_version,
                "architecture": s.architecture,
                "build": s.build,
                "kernel": s.kernel,
                "domain": s.domain,
                "evidence": s.os_evidence,
                **platform_data,
            },
        },
        "network": {"interfaces": s.network_interfaces},
        "system": {
            "cpu": s.cpu,
            "ram_bytes": s.ram_bytes,
            "uptime_seconds": s.uptime_seconds,
        },
        "software": sorted(
            unique.values(),
            key=lambda x: (x["name"].casefold(), x["source"], x["architecture"]),
        ),
        "updates": raw.updates,
        "services": raw.services,
        "features": raw.features,
        "capabilities": raw.capabilities,
        "drivers": raw.drivers,
        "collector_errors": raw.collector_errors,
        "coverage": raw.coverage,
        "complete": bool(raw.coverage) and all(
            value["status"] in {"SUCCESS", "EMPTY"} for value in raw.coverage.values()
        ),
    }

    if raw.application_sources is not None:
        payload["application_sources"] = list(raw.application_sources)
    if s.storage_devices is not None:
        payload["storage"] = {"devices": s.storage_devices}

    if users := raw.coverage.get("users"):
        payload["users"] = UsersInventory(
            status=users["status"], items=sorted(raw.users, key=UserAccount.sort_key),
        ).model_dump(mode="json", exclude_none=True)

    # Финальная страховка: чистит NUL во ВСЕХ строках payload,
    # включая asset/os, updates, services, features, capabilities, drivers,
    # а также ключи вложенных dict (evidence).
    if raw.device is not None:
        payload["device"] = raw.device.model_dump(mode="json", exclude_none=True)
    return _clean_obj(payload)


def fingerprint(payload: dict) -> str:
    """SHA-256 от стабильной части payload (без scan-метаданных)."""
    stable = {
        "asset": payload.get("asset"),
        "system": payload.get("system"),
        "network": payload.get("network"),
        "software": [
            {key: value for key, value in item.items() if key not in {"last_seen", "first_seen", "updated_at"}}
            for item in (payload.get("software") or [])
        ],
        "updates": payload.get("updates"),
    }
    if "device" in payload:
        stable["device"] = payload["device"]
    if "storage" in payload:
        stable["storage"] = payload["storage"]
    if users := payload.get("users"):
        if users["items"] or users.get("collected_at"):
            stable["users"] = users["items"]
    return hashlib.sha256(
        json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def diff_inventory(previous: dict | None, current: dict) -> list[dict]:
    """
    Сравнивает два payload, возвращает список событий.

    События: installed | version_changed | removed
    """
    old = {
        _software_key(x): x
        for x in (previous or {}).get("software", [])
    }
    new = {
        _software_key(x): x
        for x in current.get("software", [])
    }
    events: list[dict] = []

    for key, item in new.items():
        if key not in old:
            events.append({
                "event_type": "installed",
                "name": item["name"],
                "source_package": item.get("source_package"),
                "old_version": None,
                "new_version": item["version"],
                "new_version_upstream": item.get("version_upstream"),
                "source": item.get("source"),
                "purl": item.get("purl"),
            })
        elif old[key].get("version") != item.get("version"):
            events.append({
                "event_type": "version_changed",
                "name": item["name"],
                "source_package": item.get("source_package"),
                "old_version": old[key].get("version"),
                "old_version_upstream": old[key].get("version_upstream"),
                "new_version": item["version"],
                "new_version_upstream": item.get("version_upstream"),
                "source": item.get("source"),
                "purl": item.get("purl"),
            })

    for key, item in old.items():
        if key not in new:
            events.append({
                "event_type": "removed",
                "name": item["name"],
                "source_package": item.get("source_package"),
                "old_version": item.get("version"),
                "old_version_upstream": item.get("version_upstream"),
                "new_version": None,
                "source": item.get("source"),
                "purl": item.get("purl"),
            })

    return events