from dataclasses import fields

from app.domain.inventory import CollectionStatus, RawInventory, SystemInfo


def merge_raw_inventory(base: RawInventory, extra: RawInventory) -> None:
    """Combine successful observations without treating incomplete coverage as absence."""
    base.software.extend(extra.software)
    for section in ("updates", "services", "features", "capabilities", "drivers", "collector_errors"):
        entries = getattr(base, section)
        entries.extend(entry for entry in getattr(extra, section) if entry not in entries)

    users = {user.identity(): user for user in base.users}
    for user in extra.users:
        users.setdefault(user.identity(), user)
    base.users = list(users.values())

    for field in fields(SystemInfo):
        current = getattr(base.system, field.name)
        value = getattr(extra.system, field.name)
        if isinstance(current, dict):
            for key, observed in value.items():
                if current.get(key) in (None, ""):
                    current[key] = observed
        elif isinstance(current, list) and isinstance(value, list):
            current.extend(entry for entry in value if entry not in current)
        elif current is None or current == "":
            setattr(base.system, field.name, value)

    complete = {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}
    positive = complete | {CollectionStatus.PARTIAL}
    for source, observation in extra.coverage.items():
        current = base.coverage.setdefault(source, observation.copy())
        first, second = current["status"], observation["status"]
        if first == second:
            continue
        if first in complete and second in complete:
            current["status"] = CollectionStatus.SUCCESS
        elif first in positive or second in positive:
            current["status"] = CollectionStatus.PARTIAL
