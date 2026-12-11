"""Consolidated software display built from source-level observations."""

import re
from collections import defaultdict

from app.domain.software_policy import is_inventory_software

ALIASES = {
    "kaspersky application": "Kaspersky Application",
    "kaspersky endpoint security for windows": "Kaspersky Endpoint Security for Windows",
    "kaspersky endpoint security для windows": "Kaspersky Endpoint Security for Windows",
    "kaspersky security center": "Kaspersky Security Center Network Agent",
    "агент администрирования kaspersky security center": "Kaspersky Security Center Network Agent",
    "wazuh agent": "Wazuh Agent",
    "wazuh windows agent": "Wazuh Agent",
    "zabbix agent 2": "Zabbix Agent 2",
}
PRIORITY = {
    "msi": 0, "registry": 1, "appx": 2, "winget": 3, "chocolatey": 3,
    "scoop": 3, "filesystem": 4, "service": 5,
}
ARCH_SUFFIX = re.compile(r"\s*\((64-bit|32-bit|x64|x86)\)$", re.I)


def consolidate_software(rows: list[dict]) -> list[dict]:
    windows = []
    result = []
    for row in rows:
        if not is_inventory_software(row["name"], row.get("source") or ""):
            continue
        if row.get("ecosystem") == "windows" and row.get("source") in PRIORITY and "sources" not in row:
            windows.append(row)
        else:
            result.append(row)

    # A generic binary product name identifies Agent 2 only when confirmed by
    # the installed package on this host and the observed release matches.
    agent_versions = {
        ".".join(row["version"].split(".")[:3])
        for row in windows
        if ARCH_SUFFIX.sub("", row["name"]).casefold() == "zabbix agent 2"
        and row.get("source") in {"msi", "registry"}
    }
    groups = defaultdict(list)
    for row in windows:
        name = " ".join(ARCH_SUFFIX.sub("", row["name"]).split())
        canonical = ALIASES.get(name.casefold(), name)
        if (name.casefold() == "zabbix" and row["source"] in {"service", "filesystem"}
                and ".".join(row["version"].split(".")[:3]) in agent_versions):
            canonical = "Zabbix Agent 2"
        if canonical == "Kaspersky Security Center Network Agent" and name.casefold() == "kaspersky security center":
            confirmed = any(
                other["name"].casefold() == "агент администрирования kaspersky security center"
                and other["version"] == row["version"]
                for other in windows
            )
            if row["source"] not in {"filesystem", "service"} or not confirmed:
                canonical = name

        # Preserve explicitly separate installed architectures. Service
        # architecture describes the host process context in this collector.
        architecture = row.get("architecture") or "unknown"
        suffix = ARCH_SUFFIX.search(row["name"])
        if suffix:
            architecture = {"64-bit": "x64", "32-bit": "x86"}.get(suffix[1].lower(), suffix[1].lower())
        groups[(canonical.casefold(), row.get("ecosystem"))].append((canonical, architecture, row))

    for entries in groups.values():
        installed_arches = {
            arch for _, arch, row in entries
            if arch in {"x64", "x86", "arm64", "arm"} and row["source"] not in {"service", "filesystem"}
        }
        partitions = defaultdict(list)
        for name, arch, row in entries:
            partition = arch if len(installed_arches) > 1 else ""
            if partition and (arch not in installed_arches or row["source"] == "service"):
                continue
            partitions[partition].append((name, arch, row))

        for members in partitions.values():
            ranked = sorted(members, key=lambda member: (
                member[2].get("observation_status") == "STALE",
                member[2]["version"] in {"unknown", "installed", ""},
                PRIORITY[member[2]["source"]],
                member[2]["name"].casefold(), member[2]["version"],
            ))
            name, architecture, best = ranked[0]
            merged = dict(best, name=name, normalized_name=name)
            merged["architecture"] = architecture
            merged["sources"] = sorted({row["source"] for _, _, row in ranked})
            merged["observations"] = [
                {
                    "source": row["source"], "architecture": arch, "name": row["name"],
                    "version": row["version"], "vendor": row.get("vendor"),
                    "status": row.get("observation_status"), "evidence": row.get("evidence"),
                    "observations": row.get("observations") or [],
                }
                for _, arch, row in ranked
            ]
            for field in ("vendor", "package_source"):
                if not merged.get(field):
                    merged[field] = next((row[field] for _, _, row in ranked if row.get(field)), None)
            if architecture == "unknown":
                merged["architecture"] = next(
                    (arch for _, arch, row in ranked if arch != "unknown" and row["source"] != "service"),
                    architecture,
                )
            first_seen = [row["first_seen"] for _, _, row in ranked if row.get("first_seen")]
            last_seen = [row["last_seen"] for _, _, row in ranked if row.get("last_seen")]
            if first_seen:
                merged["first_seen"] = min(first_seen)
            if last_seen:
                merged["last_seen"] = max(last_seen)
            result.append(merged)

    return sorted(result, key=lambda row: (row["name"].casefold(), row.get("source") or "", row.get("architecture") or ""))
