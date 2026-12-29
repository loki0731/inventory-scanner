"""Compare complete device observations without depending on collection order."""
from collections import Counter

from app.normalization.device import SECTIONS


def _records(rows):
    return Counter(tuple(sorted(row.items())) for row in rows)


def _fields(section, item, before, after):
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old != new:
            yield {"section": section, "item": item, "field": key, "before": old, "after": new}


def _components(title, before, after):
    old, new = _records(before), _records(after)
    if old == new:
        return
    # Match only unambiguous identities. Preserve duplicate anonymous components.
    for key in ("name", "slot", "serial_number"):
        left = {row.get(key): row for row in before}
        right = {row.get(key): row for row in after}
        if None in left or None in right or len(left) != len(before) or len(right) != len(after):
            continue
        for label in sorted(left.keys() & right.keys()):
            yield from _fields(title, label, left[label], right[label])
            old[tuple(sorted(left[label].items()))] -= 1
            new[tuple(sorted(right[label].items()))] -= 1
        break
    for side, delta in (("before", old - new), ("after", new - old)):
        for fields, count in sorted(delta.items()):
            row = dict(fields)
            label = row.get("name") or row.get("slot") or row.get("serial_number") or "Component"
            details = ", ".join(f"{k}: {v}" for k, v in fields)
            yield {"section": title, "item": label, "field": "record",
                   "before": None, "after": None, side: f"{count} × {details}" if count > 1 else details}


def device_changes(before, after):
    yield from _fields("Overview", "Device",
                       {**before["profile"], "hostname": before["hostname"]},
                       {**after["profile"], "hostname": after["hostname"]})
    for key, title in SECTIONS.items():
        yield from _components(title, before["sections"].get(key, []), after["sections"].get(key, []))
