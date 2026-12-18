"""Identify software evidence associated with a detected removable drive."""
import ntpath


def removable_path(path, devices):
    if not isinstance(path, str):
        return False
    drive, _ = ntpath.splitdrive(path.strip().strip('"'))
    if len(drive) != 2 or not drive.endswith(":"):
        return False
    return any(device.get("removable") and device.get("name", "").casefold() == drive.casefold()
               for device in devices or [])


def removable_evidence(evidence, devices):
    evidence = evidence or {}
    path = evidence.get("install_location") or evidence.get("binary_path") or evidence.get("path")
    return removable_path(path, devices)
