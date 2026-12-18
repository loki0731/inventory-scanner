"""Consolidated software display built from source-level observations."""

import re
from collections import defaultdict
from datetime import datetime
from pathlib import PureWindowsPath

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
    "oracle virtualbox": "Oracle VirtualBox",
    "oracle vm virtualbox": "Oracle VirtualBox",
    "microsoft.microsoftedge.stable": "Microsoft Edge",
    "com.notion.app.desktop.notion": "Notion",
    "microsoft office профессиональный плюс 2016": "Microsoft Office Professional Plus 2016",
    "1c:enterprise 8": "1С:Предприятие 8",
    "1c:enterprise 8.3": "1С:Предприятие 8",
    "1c:предприятие 8": "1С:Предприятие 8",
    "1c:предприятие 8.3": "1С:Предприятие 8",
    "1с:предприятие 8": "1С:Предприятие 8",
    "1с:предприятие 8.3": "1С:Предприятие 8",
}
PRIORITY = {
    "msi": 0, "registry": 1, "appx": 2, "winget": 3, "chocolatey": 3,
    "scoop": 3, "user_app": 3, "filesystem": 4, "service": 5,
}
ARCH_SUFFIX = re.compile(r"\s*\((64-bit|32-bit|64-разрядная|32-разрядная|x86-64|x64|x86|arm64|arm)(?:\s+edition)?\)$", re.I)
ARCH_NAMES = {"64-bit": "x64", "32-bit": "x86", "64-разрядная": "x64", "32-разрядная": "x86", "x86-64": "x64"}
ARCHITECTURES = {"x64", "x86", "arm64", "arm"}
SECONDARY_SOURCES = {"service", "filesystem"}
BUNDLED_EXECUTABLES = {
    ("end point security r80", "epwd.exe"): ("Check Point VPN", ("checkpoint", "endpoint connect", "watchdog")),
    ("openvpn gui", "openvpn-gui.exe"): ("OpenVPN", ("openvpn", "bin")),
    ("openvpnserv2", "openvpnserv2.exe"): ("OpenVPN", ("openvpn", "bin")),
    ("client", "vpnclient.exe"): ("S-Crypto VPN Client", ("s-crypto vpn client",)),
}
VC_REDISTRIBUTABLE = re.compile(
    r"(?P<family>Microsoft Visual C\+\+ \d{4}(?:[-–]\d{4})?) "
    r"(?:(?P<before>x86|x64) )?Redistributable(?: - (?P<after>x86|x64))?$",
    re.I,
)
UNKNOWN_VERSIONS = {"unknown", "installed", ""}
RELEASE = r"v?\d+(?:\.\d+)+(?:[ .-]?(?:alpha|beta|rc)(?:[ .-]?\d+)?)?"
NAME_RELEASE = re.compile(rf"(?:\s+(?:-\s+)?|-\s*)(?:\((?P<wrapped>{RELEASE})\)|(?P<bare>{RELEASE}))$", re.I)
VERSION_RELEASE = re.compile(rf"(?P<number>\d+(?:\.\d+)+)(?P<label>[ .-]?(?:alpha|beta|rc)(?:[ .-]?\d+)?)?", re.I)


def version_key(version: str) -> str:
    version = version.strip().casefold()
    if version in UNKNOWN_VERSIONS:
        return ""
    release = VERSION_RELEASE.fullmatch(version.removeprefix("v"))
    if not release:
        return version
    numbers = release["number"].split(".")
    numbers = [part.lstrip("0") or "0" for part in numbers]
    while len(numbers) > 1 and numbers[-1] == "0":
        numbers.pop()
    label = re.sub(r"[ .-]", "", release["label"] or "")
    return ".".join(numbers) + label


def display_identity(row: dict) -> tuple[str, str, str | None]:
    name = " ".join(row["name"].split())
    architecture = row.get("architecture") or "unknown"
    outer_arch = ARCH_SUFFIX.search(name)
    if outer_arch:
        architecture = ARCH_NAMES.get(outer_arch[1].lower(), outer_arch[1].lower())
        name = name[:outer_arch.start()]
    release = NAME_RELEASE.search(name)
    named_release = None
    if release:
        display_version = release["wrapped"] or release["bare"]
        observed_key = version_key(row["version"])
        display_key = version_key(display_version)
        # Some installer versions omit the prerelease label shown in the name.
        display_number = VERSION_RELEASE.fullmatch(display_version.lower().removeprefix("v"))["number"]
        if observed_key in {display_key, version_key(display_number)}:
            named_release = display_key
            name = name[:release.start()]
            suffix = ARCH_SUFFIX.search(name)
            if suffix:
                if not outer_arch:
                    architecture = ARCH_NAMES.get(suffix[1].lower(), suffix[1].lower())
                name = name[:suffix.start()]
    redistributable = VC_REDISTRIBUTABLE.fullmatch(name)
    if redistributable:
        architecture = (redistributable["before"] or redistributable["after"] or architecture).lower()
        name = f'{redistributable["family"].replace("–", "-")} Redistributable'
    return name, architecture, named_release


def installed_version_groups(members: list[tuple]) -> list[list[tuple]]:
    # Different version strings can describe one install. Preserve separate
    # rows when installer display names identify different releases explicitly.
    confirmed = {release for _, _, row, release in members if release and row["source"] not in SECONDARY_SOURCES}
    if len(confirmed) < 2:
        return [members]
    partitions = defaultdict(list)
    for member in members:
        _, _, row, named_release = member
        release = named_release or version_key(row["version"])
        partitions[release].append(member)
    return list(partitions.values())



def versioned_observations(row: dict) -> list[dict]:
    """Recover versions stored together under the same source identity."""
    if version_key(row["version"]):
        return [row]
    by_version = defaultdict(list)
    for observation in row.get("observations") or []:
        version = observation.get("version") or row["version"]
        by_version[version_key(version)].append(observation)
    if not any(by_version):
        return [row]

    result = []
    for key, observations in by_version.items():
        first = observations[0]
        version = first["version"] if key else row["version"]
        result.append(dict(
            row, version=version, version_upstream=None,
            raw_name=first.get("raw_name") or row.get("raw_name"),
            raw_version=first.get("raw_version") or version,
            evidence=first.get("evidence") or row.get("evidence"), observations=observations,
        ))
    return result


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
    installed_names = {
        display_identity(row)[0].casefold() for row in windows if row["source"] in {"msi", "registry"}
    }
    groups = defaultdict(list)
    for row in windows:
        name, architecture, named_release = display_identity(row)
        canonical = ALIASES.get(name.casefold(), name)
        if row["source"] in SECONDARY_SOURCES:
            evidence = row.get("evidence") or {}
            path = PureWindowsPath((evidence.get("path") or evidence.get("binary_path") or "").casefold())
            folders = path.parts[:-1]
            bundle = BUNDLED_EXECUTABLES.get((name.casefold(), path.name))
            if bundle:
                parent, directory = bundle
                if parent.casefold() in installed_names and folders[-len(directory):] == directory:
                    canonical = parent
            if canonical == "Kaspersky Application" and any(
                re.fullmatch(r"kes\.\d+(?:\.\d+)+", part) for part in folders
            ):
                canonical = "Kaspersky Endpoint Security for Windows"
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

        groups[(canonical.casefold(), row.get("ecosystem"))].append((canonical, architecture, row, named_release))

    for entries in groups.values():
        named_releases = {release for _, _, _, release in entries if release}
        if len(named_releases) > 1:
            entries = [
                (name, arch, observation, release)
                for name, arch, row, release in entries
                for observation in versioned_observations(row)
            ]
        installed_arches = {
            arch for _, arch, row, _ in entries
            if arch in ARCHITECTURES and row["source"] not in SECONDARY_SOURCES
        }
        arches_by_version = defaultdict(set)
        if len(installed_arches) > 1:
            for _, arch, row, named_release in entries:
                release = named_release or version_key(row["version"])
                if arch in installed_arches and release and row["source"] not in SECONDARY_SOURCES:
                    arches_by_version[release].add(arch)

        partitions = defaultdict(list)
        for entry in entries:
            _, arch, row, named_release = entry
            partition = ""
            if len(installed_arches) > 1:
                if arch in installed_arches and row["source"] != "service":
                    partition = arch
                else:
                    matching = arches_by_version[named_release or version_key(row["version"])]
                    partition = next(iter(matching)) if len(matching) == 1 else "unknown"
            partitions[partition].append(entry)

        for members in (group for partition in partitions.values() for group in installed_version_groups(partition)):
            ranked = sorted(members, key=lambda member: (
                member[2].get("observation_status") == "STALE",
                member[2]["version"] in {"unknown", "installed", ""},
                PRIORITY[member[2]["source"]],
                member[2]["name"].casefold(), member[2]["version"],
            ))
            name, architecture, best, _ = ranked[0]
            merged = dict(best, name=name, normalized_name=name)
            merged["architecture"] = architecture
            field_sources = {
                "name": {"source": best["source"], "reason": "Normalized name from preferred observation"},
                "version": {"source": best["source"], "reason": "Current observations and installer priority"},
            }
            for field in ("vendor", "architecture"):
                if merged.get(field) and merged[field] != "unknown":
                    field_sources[field] = {"source": best["source"], "reason": "Preferred observation"}
            for _, _, row, _ in ranked:
                record = (row.get("evidence") or {}).get("raw_record") or {}
                size = record.get("EstimatedSize")
                if "installed_size_bytes" not in merged and type(size) is int and 0 < size <= 0xFFFFFFFF:
                    merged["installed_size_bytes"] = size * 1024
                    field_sources["installed_size_bytes"] = {"source": row["source"], "reason": "Installer size estimate"}
                date = row.get("installed_at") or record.get("InstallDate")
                if not date or "installation_date" in merged:
                    continue
                try:
                    parsed = datetime.strptime(str(date).replace("/", "").replace("-", ""), "%Y%m%d")
                except ValueError:
                    continue
                merged["installation_date"] = parsed.date().isoformat()
                field_sources["installation_date"] = {"source": row["source"], "reason": "Installer record"}
            merged["field_sources"] = field_sources
            merged["sources"] = sorted({row["source"] for _, _, row, _ in ranked})
            merged["observations"] = [
                {
                    "source": row["source"], "architecture": arch, "name": row["name"],
                    "raw_name": row.get("raw_name"), "raw_version": row.get("raw_version"),
                    "version": row["version"], "vendor": row.get("vendor"),
                    "status": row.get("observation_status"), "evidence": row.get("evidence"),
                    "observations": row.get("observations") or [],
                }
                for _, arch, row, _ in ranked
            ]
            for field in ("vendor", "package_source"):
                if not merged.get(field):
                    observed = next((row for _, _, row, _ in ranked if row.get(field)), None)
                    merged[field] = observed[field] if observed else None
                    if observed:
                        field_sources[field] = {"source": observed["source"], "reason": "First observation with a value"}
            if not merged.get("install_path"):
                locations = {
                    row["install_path"]: row["source"]
                    for _, _, row, _ in ranked
                    if row.get("install_path") and row["source"] in {"registry", "msi"}
                    and row.get("observation_status") != "STALE"
                    and version_key(row["version"]) == version_key(best["version"])
                }
                if len(locations) == 1:
                    location, source = locations.popitem()
                    merged["install_path"] = location
                    field_sources["install_path"] = {"source": source, "reason": "Matching installer observation"}
            if architecture == "unknown":
                observed = next(
                    ((arch, row["source"]) for _, arch, row, _ in ranked if arch != "unknown" and row["source"] != "service"),
                    None,
                )
                if observed:
                    merged["architecture"], source = observed
                    field_sources["architecture"] = {"source": source, "reason": "First confirmed observed architecture"}
            first_seen = [row["first_seen"] for _, _, row, _ in ranked if row.get("first_seen")]
            last_seen = [row["last_seen"] for _, _, row, _ in ranked if row.get("last_seen")]
            if first_seen:
                merged["first_seen"] = min(first_seen)
            if last_seen:
                merged["last_seen"] = max(last_seen)
            result.append(merged)

    return sorted(result, key=lambda row: (row["name"].casefold(), row.get("source") or "", row.get("architecture") or "", row.get("version") or ""))
