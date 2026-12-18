"""Maintain the global installation projection in the inventory transaction."""
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
import json

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.software_registry import changes, installations
from app.domain.storage import removable_path
from app.services.software_aggregation import consolidate_software, version_key


BUILTIN_ALIASES = {
    "vendor": {
        "google llc": "Google", "google inc.": "Google", "google inc": "Google", "google": "Google",
        "mozilla corporation": "Mozilla", "mozilla": "Mozilla",
        "microsoft corporation": "Microsoft", "корпорация майкрософт": "Microsoft", "microsoft": "Microsoft",
    },
    "product": {"google-chrome-stable": "Google Chrome", "google chrome stable": "Google Chrome",
                "google-chrome-beta": "Google Chrome Beta", "google-chrome-unstable": "Google Chrome Dev"},
}
COMPLETE = {"SUCCESS", "EMPTY"}
METADATA = ("original_name", "original_vendor", "path", "installation_date", "package_manager", "sources")


def clean(value):
    return " ".join(str(value).split()) if value else None


def normalize(kind, value):
    name = clean(value)
    return BUILTIN_ALIASES[kind].get(name.lower(), name) if name else None


def timestamp(value, fallback):
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else value or fallback
    except ValueError:
        return fallback


def installation_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def projected_rows(asset_id, payload, observed_at, consolidated=None, *, accept_partial=False):
    rows = {}
    coverage = payload.get("coverage") or {}
    for item in consolidate_software(payload.get("software", [])) if consolidated is None else consolidated:
        name = normalize("product", item.get("normalized_name") or item["name"])
        if not name:
            continue
        vendor = normalize("vendor", item.get("vendor"))
        version = item.get("normalized_version") or item.get("version")
        version = version if version and version_key(version) else None
        architecture = item.get("architecture")
        architecture = architecture if architecture not in (None, "", "unknown") else None
        source = item.get("source")
        sources = sorted(set(item.get("sources") or ([source] if source else [])))
        original_name = item.get("raw_name") or item.get("name")
        path = item.get("install_path")
        stable_path = path if source == "filesystem" and sources == ["filesystem"] else None
        if stable_path and item.get("ecosystem") == "windows":
            stable_path = stable_path.lower()
        key = sha256(json.dumps([
            name.lower(), (vendor or "").lower(), version_key(version or ""), architecture, stable_path,
        ], ensure_ascii=False).encode()).hexdigest()
        status = "STALE" if item.get("observation_status") == "STALE" else "PRESENT"
        completed = any(coverage.get(s, {}).get("status") in COMPLETE for s in sources)
        row = dict(
            asset_id=asset_id, key=key, base_name=name, base_vendor=vendor, original_name=original_name,
            original_vendor=item.get("vendor"), version=version, original_version=item.get("raw_version") or version,
            architecture=architecture, os=((payload.get("asset") or {}).get("os") or payload.get("os") or {}).get("name"), path=path,
            installation_date=installation_date(item.get("installation_date") or item.get("installed_at")),
            package_manager=item.get("package_manager"), sources=sources,
            details={"original_names": sorted({x for x in [original_name, *(
                observation.get("raw_name") or observation.get("name")
                for observation in item.get("observations") or [] if isinstance(observation, dict)
            )] if x}), "field_sources": item.get("field_sources") or {}},
            first_seen=timestamp(item.get("first_seen"), observed_at),
            last_seen=timestamp(item.get("last_seen"), observed_at),
            observed_at=observed_at, status=status,
            last_successful_inventory=observed_at if status == "PRESENT" and (completed or accept_partial) else None,
        )
        existing = rows.get(key)
        if existing:
            row["sources"] = sorted(set(existing["sources"]) | set(sources))
            row["details"]["original_names"] = sorted(set(existing["details"]["original_names"]) |
                                                       set(row["details"]["original_names"]))
            row["first_seen"] = min(existing["first_seen"], row["first_seen"])
            row["last_seen"] = max(existing["last_seen"], row["last_seen"])
            row["status"] = "PRESENT" if "PRESENT" in (status, existing["status"]) else "STALE"
            row["last_successful_inventory"] = row["last_successful_inventory"] or existing["last_successful_inventory"]
        rows[key] = row
    return rows


def reconcile(previous, incoming, coverage, observed_at, scan_id, *, devices=(), application_sources=None, excluded_sources=()):
    updates, events = [], []
    added, removed = defaultdict(list), defaultdict(list)

    def lineage(row):
        return row["base_name"].lower(), (row["base_vendor"] or "").lower(), row["architecture"]

    def event(kind, old, new):
        row = new or old
        fields = ("asset_id", "base_name", "base_vendor", "original_name", "original_vendor",
                  "version", "architecture", "os", "package_manager", "sources")
        snapshot = lambda value: {key: value[key] for key in ("version", *METADATA)} if value else None
        events.append({
            **{field: row[field] for field in fields}, "scan_id": scan_id, "detected_at": observed_at,
            "event_type": kind, "old_value": snapshot(old), "new_value": snapshot(new),
        })

    for key, row in incoming.items():
        old = previous.get(key)
        if old is None:
            if row["status"] == "PRESENT":
                added[lineage(row)].append(row)
        else:
            row["first_seen"] = min(old["first_seen"], row["first_seen"])
            row["last_seen"] = max(old["last_seen"], row["last_seen"])
            row["last_successful_inventory"] = row["last_successful_inventory"] or old["last_successful_inventory"]
            if row["status"] == "PRESENT":
                if old["status"] == "REMOVED":
                    event("reappeared", old, row)
                elif any(old[field] != row[field] for field in METADATA):
                    event("metadata_changed", old, row)
        updates.append(row)

    for key, old in previous.items():
        if key in incoming or old["status"] == "REMOVED":
            continue
        confirmed = bool(old["sources"]) and all(coverage.get(source, {}).get("status") in COMPLETE
                                                  for source in old["sources"])
        # A known removable path is outside the inventory scope.
        confirmed = confirmed or removable_path(old["path"], devices)
        old_sources = set(old["sources"])
        excluded_source = bool(old_sources) and (old_sources.issubset(excluded_sources)
            or (application_sources is not None and not old_sources.intersection(application_sources)))
        confirmed = confirmed or excluded_source
        status = "REMOVED" if confirmed else "STALE"
        if status != old["status"]:
            updates.append({**old, "status": status, "observed_at": observed_at})
        if confirmed:
            removed[lineage(old)].append(old)

    for key in added.keys() | removed.keys():
        new, old = added[key], removed[key]
        if len(new) == len(old) == 1 and new[0]["version"] and old[0]["version"] and new[0]["version"] != old[0]["version"]:
            event("version_changed", old[0], new[0])
            continue
        for row in new:
            event("installed", None, row)
        for row in old:
            event("removed", row, None)
    return updates, events


def registry_update(table=installations):
    statement = pg_insert(table)
    return statement.on_conflict_do_update(
        index_elements=[table.c.asset_id, table.c.key],
        set_={column.name: statement.excluded[column.name] for column in table.columns
              if not column.primary_key},
        where=table.c.observed_at <= statement.excluded.observed_at,
    )


async def update_registry(db, snapshot, observed_at, consolidated, *, accept_partial=False, excluded_sources=()):
    previous = {row["key"]: dict(row) for row in (await db.execute(
        select(installations).where(installations.c.asset_id == snapshot.asset_id)
    )).mappings()}
    if any(row["observed_at"] > observed_at for row in previous.values()):
        return
    updates, events = reconcile(
        previous, projected_rows(snapshot.asset_id, snapshot.payload, observed_at, consolidated, accept_partial=accept_partial),
        snapshot.payload.get("coverage") or {}, observed_at, snapshot.scan_id,
        devices=(snapshot.payload.get("storage") or {}).get("devices", []),
        application_sources=snapshot.payload.get("application_sources"), excluded_sources=excluded_sources,
    )
    if updates:
        await db.execute(registry_update(), updates)
    if events:
        await db.execute(insert(changes), events)
