"""Shared projection for inventory observations."""

from datetime import datetime, timedelta

from app.db.models import Asset, InventorySnapshot, Software
from app.domain.software_policy import other_software_reason, windows_application_rows
from app.services.software_aggregation import consolidate_software


def software_document(row: Software) -> dict:
    observation = row.observation or {}
    evidence = row.evidence or {}
    install_path = evidence.get("install_location") or (evidence.get("path") if row.source != "registry" else None)
    if row.source == "registry" and not install_path and not observation.get("multiple_versions"):
        locations = {
            (item.get("evidence") or {}).get("install_location")
            for item in observation.get("observations") or []
            if item.get("version") == row.version
        } - {None, ""}
        if len(locations) == 1:
            install_path = locations.pop()
    return {
        "asset_id": row.asset_id, "software_id": row.id,
        "raw_name": observation.get("raw_name"),
        "raw_version": observation.get("raw_version"),
        "normalized_name": row.name,
        "normalized_version": None if observation.get("multiple_versions") or row.version in {"unknown", "installed"} else row.version,
        "version_upstream": None if observation.get("multiple_versions") or row.version_upstream in {"unknown", "installed"} else row.version_upstream,
        "vendor": row.vendor, "product": evidence.get("package_id") or evidence.get("product_code") or evidence.get("package_family_name"),
        "edition": evidence.get("edition"), "architecture": row.architecture,
        "package_type": {"dpkg": "deb", "rpm": "rpm", "apk": "apk", "msi": "msi", "appx": "appx"}.get(row.source),
        "package_manager": row.source if row.source in {
            "dpkg", "rpm", "apk", "winget", "chocolatey", "scoop",
        } else None,
        "source": row.source, "source_package": row.source_package,
        "package_source": row.package_source,
        "epoch": evidence.get("epoch"),
        "release": evidence.get("release"),
        "repository": evidence.get("repository"),
        "build": evidence.get("file_version"),
        "install_path": install_path,
        "installed_at": str(evidence["install_date"]) if evidence.get("install_date") else None,
        "first_seen": row.first_seen, "last_seen": row.last_seen,
        "updated_at": row.inventory_updated_at,
        "cpe_candidates": [], "purl": row.purl if observation.get("observations") else None,
        "evidence": evidence, "observations": observation.get("observations", []),
        "confidence": None,
        "collection_status": observation.get("collection_status"),
        "observation_status": row.observation_status or "UNKNOWN",
    }



def inventory_software(asset: Asset, snapshot: InventorySnapshot, reference_time: datetime) -> list[dict]:
    stale = (
        asset.last_scan_status in {"FAILED", "AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "CANCELLED"}
        or snapshot.collected_at < reference_time - timedelta(seconds=asset.scan_interval)
    )
    observations = snapshot.payload.get("software", [])
    if asset.platform == "windows":
        observations = windows_application_rows(observations, (snapshot.payload.get("storage") or {}).get("devices", []))
    software = consolidate_software(observations)
    return [
        {
            **item,
            **({"observation_status": "STALE"} if stale else {}),
            "other_software_reason": other_software_reason(item),
        }
        for item in software
    ]
