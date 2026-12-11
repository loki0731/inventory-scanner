"""Separate OS components from independently identifiable software."""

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
