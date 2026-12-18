from app.normalization.normalizer import diff_inventory, normalize
from app.domain.inventory import RawInventory, SoftwareItem


def test_diff_install_remove_and_version_change():
    old = {"software": [
        {"name": "nginx", "version": "1.24", "source": "dpkg"},
        {"name": "curl", "version": "8.0", "source": "dpkg"},
    ]}
    new = {"software": [
        {"name": "nginx", "version": "1.26", "source": "dpkg"},
        {"name": "git", "version": "2.4", "source": "dpkg"},
    ]}
    events = diff_inventory(old, new)
    assert {(e["event_type"], e["name"]) for e in events} == {
        ("version_changed", "nginx"), ("installed", "git"), ("removed", "curl")
    }


def test_normalize_deduplicates():
    raw = RawInventory()
    raw.software.extend([
        SoftwareItem("nginx", "1.24", source="dpkg"),
        SoftwareItem("nginx", "1.24", source="dpkg"),
    ])
    payload = normalize(raw)
    assert len(payload["software"]) == 1


def test_consolidation_preserves_matching_registry_install_location():
    from app.services.software_aggregation import consolidate_software

    msi = {"name": "Example App", "source": "msi", "ecosystem": "windows", "version": "1.0"}
    registry = {**msi, "source": "registry", "install_path": r"C:\Program Files\Example"}
    consolidated = consolidate_software([msi, registry])
    assert len(consolidated) == 1
    assert consolidated[0]["install_path"] == registry["install_path"]
    assert consolidated[0]["field_sources"]["install_path"]["source"] == "registry"

    stale = consolidate_software([msi, {**registry, "observation_status": "STALE"}])
    assert not stale[0].get("install_path")
