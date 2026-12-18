"""Inventory collection policy and software display classification."""

import re
from pathlib import PureWindowsPath

from app.domain.storage import removable_evidence, removable_path

WINDOWS_APPLICATION_SOURCES = ("registry", "msi", "appx", "user_app")
WINDOWS_LEGACY_APPLICATION_SOURCES = ("filesystem", "service", "winget", "chocolatey", "scoop")


def windows_application_rows(rows, devices=()):
    """Apply the installed-software policy to source-level snapshot observations."""
    accepted = []
    for row in rows:
        sources = row.get("sources")
        if sources and any(source in WINDOWS_LEGACY_APPLICATION_SOURCES for source in sources):
            # Early consolidated snapshots may contain both installer and binary
            # evidence in one row. Recover the allowed observations individually.
            for observation in row.get("observations") or []:
                if observation.get("source") in WINDOWS_LEGACY_APPLICATION_SOURCES:
                    continue
                evidence = observation.get("evidence") or {}
                entry = {key: value for key, value in row.items()
                         if key not in {"sources", "field_sources", "observations", "install_path", "other_software_reason"}}
                entry.update(observation)
                entry["normalized_name"] = entry.get("name")
                entry["normalized_version"] = entry.get("version")
                entry["install_path"] = evidence.get("install_location") or (
                    evidence.get("path") if entry.get("source") != "registry" else None
                )
                entry["observation_status"] = observation.get("status", row.get("observation_status"))
                accepted.extend(windows_application_rows([entry], devices))
            continue
        if row.get("source") in WINDOWS_LEGACY_APPLICATION_SOURCES:
            continue
        if removable_evidence(row.get("evidence"), devices) or removable_path(row.get("install_path"), devices):
            continue
        accepted.append(row)
    return accepted

WINDOWS_COMPONENT_SOURCES = {"windows_feature", "windows_capability", "driver"}

# Embedded Windows UI packages. Keep other AppX products, including Microsoft
# applications with their own product/version lifecycle.
WINDOWS_SHELL_PACKAGES = {
    "inputapp", "microsoft.windows.capturepicker", "microsoft.windows.cortana",
    "microsoft.windows.shellexperiencehost", "microsoft.windows.startmenuexperiencehost",
    "microsoft.windows.search", "microsoft.windows.sechealthui",
}


def is_inventory_software(name: str, source: str) -> bool:
    if source in WINDOWS_COMPONENT_SOURCES:
        return False
    return source != "appx" or name.strip().casefold() not in WINDOWS_SHELL_PACKAGES


INSTALLER_SOURCES = {"msi", "registry", "winget", "chocolatey", "scoop"}
LINUX_PACKAGE_SOURCES = {"dpkg", "rpm", "apk"}
COMPONENT_DIRECTORIES = {
    "addins", "add-ins", "addons", "add-ons", "common files", "components", "dependencies", "drivers", "extensions",
    "helpers", "plugins", "plug-ins", "redist", "runtimes", "system32", "syswow64", "winsxs",
}
WINDOWS_DEPENDENCIES = re.compile(
    r"^(?:microsoft visual c\+\+.*(?:redistributable|runtime)|"
    r"(?:microsoft )?(?:\.net (?:framework|runtime|host|targeting pack|apphost pack)|"
    r"windows desktop runtime|asp\.net core (?:runtime|shared framework|targeting pack))|"
    r"(?:среда выполнения )?microsoft edge webview2|"
    r"windows (?:sdk\b(?!$)|app certification kit|deployment (?:customizations|tools)|pe |"
    r"subsystem for linux update)|"
    r"(?:microsoft )?(?:visual studio |office ).*(?:language pack|proofing|tools for office runtime)|"
    r"vs_[a-z0-9_]+$|fonts1c\b|"
    r"hp (?:digital imaging|ocr|scan twain|smart device agent)|"
    r"hp(?:smartdeviceagentbase|.*(?:driver|plugin|twain)\b)|"
    r"(?:\d+ bit )?hp cio components installer|основное программное обеспечение устройства hp |"
    r"(?:oracle (?:vm )?)?virtualbox (?:guest additions|extension pack|.*(?:driver|service)\b)|"
    r"vbox(?:drv|sup|usb|net|guest|sds)\w*|"
    r"(?:vmware )?usb arbitration service|vmware (?:tools|ovf tool)$|"
    r"kaspersky module$|mobarte$|microsoft equation editor$|"
    r"configuration manager client$|local administrator password solution$|"
    r"microsoft (?:policy platform|update health tools)|"
    r"google (?:update helper|updater)|adobe refresh manager|mozilla maintenance service|"
    r"исследование для улучшения продукции hp |\"?модуль установки и удаления драйвера |npcap(?: |$)|winpcap(?: |$))",
)
ADDON_NAME = re.compile(r"\b(?:add-in|addin|plugin|plug-in|language pack|proofing tools|redistributable)\b|\bdrivers?$|^(?:плагин|расширение)\b")
WINDOWS_LAUNCHABLE_APPX = {
    "microsoft.commandpalette", "microsoft.microsoftedge.dev", "microsoft.microsoftedge.stable",
    "microsoft.microsoftjournal", "microsoft.microsoftpcmanager", "microsoft.office.onenote",
    "microsoft.onedrivesync", "microsoft.outlookforwindows", "microsoft.powerautomatedesktop",
    "microsoft.powershell", "microsoft.skypeapp", "microsoft.teams", "microsoft.todos",
    "microsoft.visualstudiocode", "microsoft.whiteboard", "microsoft.windbg",
    "microsoft.windowsterminal", "microsoft.windowsterminalpreview",
    "microsoftcorporationii.windowssubsystemforlinux", "microsoftteams", "msteams",
}
OEM_APPX_PREFIXES = ("ad2f1837.hp", "appup.intel", "appup.thunderbolt", "b9eced6f.asus", "nvidiacorp.", "realteksemiconductorcorp.")


def _windows_evidence_reason(observation: dict) -> str | None:
    name = (observation.get("name") or "").casefold()
    source = observation.get("source")
    evidence = observation.get("evidence") or {}
    record = evidence.get("raw_record") or {}
    if source == "registry":
        parent = record.get("ParentDisplayName")
        if parent:
            return f"Installed component of {parent}"
        if record.get("ParentKeyName") or record.get("SystemComponent") in (1, "1"):
            return "Component marked in Windows uninstall metadata"
    if source == "appx":
        if evidence.get("is_framework") or record.get("IsResourcePackage"):
            return "AppX framework or resource package"
        if name.startswith(OEM_APPX_PREFIXES):
            return "Hardware support package"
        if name in WINDOWS_LAUNCHABLE_APPX:
            return None
        if name.startswith("microsoft") or "extension" in name or name.startswith("kaspersky.shellex"):
            return "Windows package or extension"
        return None
    if source == "filesystem":
        file_path = evidence.get("path") or observation.get("install_path")
        if not file_path:
            return "Executable with no installation details"
        folders = PureWindowsPath(file_path.casefold()).parts[1:-1]
        if COMPONENT_DIRECTORIES.intersection(folders):
            return "Executable in a component directory"
        if "windows" in folders or name.endswith(" installer"):
            return "Operating-system executable or installer"
    if source == "service":
        binary = PureWindowsPath(evidence.get("binary_path") or "")
        if name in {"oracle virtualbox", "oracle vm virtualbox"} and binary.name.casefold() == "vboxsds.exe":
            return None
        return "Only detected as a Windows service"
    return None


def other_software_reason(row: dict) -> str | None:
    """Describe the evidence for placing a displayed row under Other software."""
    name = row["name"].casefold()
    source = row.get("source")
    if source in LINUX_PACKAGE_SOURCES:
        if (row.get("evidence") or {}).get("automatically_installed") or re.fullmatch(r"lib[a-z0-9+.-]*\d(?:t64)?", name):
            return "Library or automatically installed package"
        if name.endswith(("-libs", "-common", "-lang", "-data", "-dbgsym", "-debuginfo")):
            return "Package support files"
        return None
    if row.get("ecosystem") != "windows":
        return None
    if (WINDOWS_DEPENDENCIES.search(name) or ADDON_NAME.search(name)
            or re.fullmatch(r"\{[0-9a-f-]{36}\}", name)):
        return "Dependency, add-on or system component"
    if re.match(r"^(?:(?:(?:security|definition) )?update for |пакет (?:sdk|нацеливания) microsoft \.net )", name):
        return "Operating-system or application update"

    observations = row.get("observations") if row.get("sources") else None
    observations = observations or [row]
    current = [item for item in observations if (item.get("status") or item.get("observation_status")) != "STALE"]
    observations = current or observations

    registry = [item for item in observations if item.get("source") == "registry"]
    if registry:
        reasons = [_windows_evidence_reason(item) for item in registry]
        return reasons[0] if all(reasons) else None
    if any(item.get("source") in INSTALLER_SOURCES for item in observations):
        return None

    reasons = [_windows_evidence_reason(item) for item in observations]
    return reasons[0] if all(reasons) else None
