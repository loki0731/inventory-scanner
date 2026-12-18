"""Global software inventory and software groups."""
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.inventory import _report_attachment
from app.core.auth import require_permission
from app.core.config import settings
from app.db.database import get_session
from app.db.models import Asset, utcnow
from app.db.software_registry import aliases, groups
from app.services.audit import audit, changed
from app.services.software_registry_projection import normalize
from app.services.software_registry_query import (
    GroupInput, Rule, Selection, View, asset_software_links, filtered_rows, group_definitions, group_memberships,
    include_original_names, ordered_view, pin_members, resolved_members, statistics,
)
from app.services.software_report import ReportFormat, SoftwareReport

READ = Depends(require_permission("inventory:read"))
MANAGE = Depends(require_permission("assets:manage"))
EXPORT = Depends(require_permission("exports:read"))

router = APIRouter(prefix="/api/v1/software", tags=["Software inventory"], dependencies=[READ])
exports = APIRouter(prefix="/api/v1/exports/inventory/software/registry", tags=["Inventory reports"],
                    dependencies=[READ, EXPORT])


async def group_row(db, group_id):
    row = (await db.execute(select(groups).where(groups.c.id == group_id))).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Software group not found")
    return dict(row)


async def inventory_page(db, selection, definition=None):
    if selection.group_id and definition is None:
        definition = (await group_row(db, selection.group_id))["definition"]
    rows = filtered_rows(selection, definition)
    definitions = await group_definitions(db) if selection.view == "products" and selection.sort == "groups" else None
    query = ordered_view(rows, selection, definitions)
    records = [dict(row) for row in (await db.execute(
        query.offset(selection.offset).limit(selection.limit)
    )).mappings()]
    if selection.view == "products":
        await include_original_names(db, records, rows)
        memberships = await group_memberships(db, records, definitions)
        for record in records:
            record["groups"] = memberships.get(record["id"], [])
    stats = await statistics(db, rows, history=selection.view == "changes")
    stats["groups"] = await db.scalar(select(func.count()).select_from(groups))
    stats["available_assets"] = await db.scalar(select(func.count(Asset.id)).where(Asset.pending_discovery.is_(False)))
    total_key = {"changes": "installations", "versions": "releases"}.get(selection.view, selection.view)
    return {"items": records, "total": stats[total_key], "statistics": stats}


@router.post("/query")
async def query_inventory(selection: Selection, db: AsyncSession = Depends(get_session)):
    """Find installations or aggregate by asset, product, vendor or version."""
    return await inventory_page(db, selection)


async def read_view(view, db, query, offset, limit, **scopes):
    return await inventory_page(db, Selection(view=view, query=query, offset=offset, limit=limit, **scopes))


@router.get("/installations")
async def list_installations(q: str = Query("", max_length=300), vendor: str = Query("", max_length=512),
                             offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250),
                             db: AsyncSession = Depends(get_session)):
    rules = [Rule(field="vendor", operator="equals", values=[normalize("vendor", vendor)])] if vendor.strip() else []
    return await read_view("installations", db, q, offset, limit, rules=rules)


@router.get("/products")
async def list_products(q: str = Query("", max_length=300), offset: int = Query(0, ge=0),
                        limit: int = Query(50, ge=1, le=250), db: AsyncSession = Depends(get_session)):
    return await read_view("products", db, q, offset, limit)


@router.get("/vendors")
async def list_vendors(q: str = Query("", max_length=300), offset: int = Query(0, ge=0),
                       limit: int = Query(50, ge=1, le=250), db: AsyncSession = Depends(get_session)):
    return await read_view("vendors", db, q, offset, limit)


@router.get("/changes")
async def list_changes(q: str = Query("", max_length=300), offset: int = Query(0, ge=0),
                       limit: int = Query(50, ge=1, le=250), db: AsyncSession = Depends(get_session)):
    return await read_view("changes", db, q, offset, limit)



@router.get("/products/{product_id}")
async def get_product(product_id: str, db: AsyncSession = Depends(get_session)):
    if not valid_key(product_id):
        raise HTTPException(404, "Software product not found")
    result = await read_view("products", db, "", 0, 1, product_id=product_id)
    if not result["items"]:
        raise HTTPException(404, "Software product not found")
    return result["items"][0]


@router.get("/products/{product_id}/assets")
async def product_assets(product_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250),
                         db: AsyncSession = Depends(get_session)):
    if not valid_key(product_id):
        raise HTTPException(404, "Software product not found")
    return await read_view("assets", db, "", offset, limit, product_id=product_id)


@router.get("/vendors/{vendor_id}")
async def get_vendor(vendor_id: str, db: AsyncSession = Depends(get_session)):
    if not valid_key(vendor_id):
        raise HTTPException(404, "Software vendor not found")
    result = await read_view("vendors", db, "", 0, 1, vendor_id=vendor_id)
    if not result["items"]:
        raise HTTPException(404, "Software vendor not found")
    return result["items"][0]


@router.get("/vendors/{vendor_id}/installations")
async def vendor_installations(vendor_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250),
                               db: AsyncSession = Depends(get_session)):
    if not valid_key(vendor_id):
        raise HTTPException(404, "Software vendor not found")
    return await read_view("installations", db, "", offset, limit, vendor_id=vendor_id)


def valid_key(value):
    return len(value) == 32 and all(character in "0123456789abcdef" for character in value)


@router.get("/assets/{asset_id}/links")
async def asset_links(asset_id: int, db: AsyncSession = Depends(get_session)):
    return await asset_software_links(db, asset_id)


@router.get("/statistics")
async def inventory_statistics(db: AsyncSession = Depends(get_session)):
    result = await inventory_page(db, Selection(limit=1))
    return result["statistics"]


@router.get("/groups")
async def list_groups(q: str = Query("", max_length=150), offset: int = Query(0, ge=0),
                      limit: int = Query(50, ge=1, le=250), db: AsyncSession = Depends(get_session),
                      sort: Literal["name", "description", "type", "updated_at"] = "name",
                      direction: Literal["asc", "desc"] = "asc"):
    query = select(groups)
    if q.strip():
        query = query.where(groups.c.name.icontains(q.strip(), autoescape=True))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    column = {
        "name": func.lower(groups.c.name),
        "description": func.lower(func.nullif(groups.c.description, "")),
        "type": groups.c.definition["type"].as_string(),
        "updated_at": groups.c.updated_at,
    }[sort]
    order = (column.desc() if direction == "desc" else column.asc()).nulls_last()
    records = (await db.execute(query.order_by(order, groups.c.id).offset(offset).limit(limit))).mappings()
    return {"items": [dict(row) for row in records], "total": total}


@router.post("/groups/preview")
async def preview_group(payload: GroupInput, db: AsyncSession = Depends(get_session)):
    return await inventory_page(db, Selection(limit=25), payload.definition())


async def save_group(db, payload, group_id=None):
    values = {"name": payload.name, "description": payload.description, "color": payload.color,
              "definition": await pin_members(db, payload.definition()), "updated_at": utcnow()}
    try:
        if group_id is None:
            statement = insert(groups).values(**values, created_at=values["updated_at"])
        else:
            before = (await db.execute(select(groups).where(groups.c.id == group_id).with_for_update())).mappings().one_or_none()
            statement = update(groups).where(groups.c.id == group_id).values(**values)
        row = (await db.execute(statement.returning(*groups.c))).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Software group not found")
        updates = changed(
            {"name": before["name"], "rules": before["definition"].get("rules", []),
             "asset_label": before["definition"].get("asset_label", False)},
            {"name": row["name"], "rules": row["definition"].get("rules", []),
             "asset_label": row["definition"].get("asset_label", False)},
        ) if group_id is not None and before else {}
        await audit(db, "software_group.created" if group_id is None else "software_group.updated",
                    "software_group", row["id"], resource_name=row["name"], details={"changes": updates})
        await db.commit()
        return dict(row)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "A software group with this name already exists") from None


@router.post("/groups", status_code=201, dependencies=[MANAGE])
async def create_group(payload: GroupInput, db: AsyncSession = Depends(get_session)):
    return await save_group(db, payload)


@router.get("/groups/{group_id}")
async def get_group(group_id: int, db: AsyncSession = Depends(get_session)):
    group = await group_row(db, group_id)
    return {**group, "definition": await resolved_members(db, group["definition"]),
            "statistics": await statistics(db, filtered_rows(Selection(), group["definition"]))}


class GroupPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=4000)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    asset_label: bool | None = None
    type: Literal["static", "dynamic"] | None = None
    logic: Literal["AND", "OR"] | None = None
    products: list[str] | None = Field(default=None, max_length=500)
    vendors: list[str] | None = Field(default=None, max_length=500)
    rules: list[Rule] | None = Field(default=None, max_length=40)


@router.patch("/groups/{group_id}", dependencies=[MANAGE])
async def edit_group(group_id: int, payload: GroupPatch, db: AsyncSession = Depends(get_session)):
    group = await group_row(db, group_id)
    definition = await resolved_members(db, group["definition"])
    values = {key: value for key, value in definition.items() if not key.startswith("base_")}
    values.update(name=group["name"], description=group["description"], color=group["color"])
    values.update(payload.model_dump(exclude_unset=True))
    try:
        cleaned = GroupInput.model_validate(values)
    except ValidationError as error:
        raise HTTPException(422, error.errors(include_context=False, include_input=False, include_url=False)) from None
    return await save_group(db, cleaned, group_id)


@router.post("/groups/{group_id}/copy", status_code=201, dependencies=[MANAGE])
async def copy_group(group_id: int, name: str = Query(min_length=1, max_length=150),
                     db: AsyncSession = Depends(get_session)):
    if not name.strip():
        raise HTTPException(422, "A software group name is required")
    group = await group_row(db, group_id)
    definition = await resolved_members(db, group["definition"])
    return await save_group(db, GroupInput(name=name, description=group["description"], color=group["color"],
                                           **{key: value for key, value in definition.items() if not key.startswith("base_")}))


@router.delete("/groups/{group_id}", status_code=204, dependencies=[MANAGE])
async def delete_group(group_id: int, db: AsyncSession = Depends(get_session)):
    if not (await db.execute(delete(groups).where(groups.c.id == group_id))).rowcount:
        raise HTTPException(404, "Software group not found")
    await audit(db, "software_group.deleted", "software_group", group_id)
    await db.commit()


@router.get("/groups/{group_id}/installations")
async def group_installations(group_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250),
                              db: AsyncSession = Depends(get_session)):
    return await read_view("installations", db, "", offset, limit, group_id=group_id)


@router.get("/groups/{group_id}/assets")
async def group_assets(group_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250),
                       db: AsyncSession = Depends(get_session)):
    return await read_view("assets", db, "", offset, limit, group_id=group_id)


class AliasInput(BaseModel):
    kind: Literal["product", "vendor"]
    original: str = Field(min_length=1, max_length=512)
    normalized: str = Field(min_length=1, max_length=512)


@router.get("/aliases")
async def list_aliases(db: AsyncSession = Depends(get_session)):
    return [dict(row) for row in (await db.execute(select(aliases).order_by(aliases.c.kind, aliases.c.original))).mappings()]


@router.put("/aliases", dependencies=[MANAGE])
async def save_alias(payload: AliasInput, db: AsyncSession = Depends(get_session)):
    original = normalize(payload.kind, payload.original)
    normalized = " ".join(payload.normalized.split())
    if not original or not normalized:
        raise HTTPException(422, "Alias names cannot be empty")
    values = dict(kind=payload.kind, original=original.lower(), normalized=normalized)
    statement = pg_insert(aliases).values(**values).on_conflict_do_update(
        index_elements=[aliases.c.kind, aliases.c.original], set_={"normalized": normalized},
    )
    await db.execute(statement)
    await audit(db, "software_alias.saved", "software_alias", details=values)
    await db.commit()
    return values


@router.delete("/aliases", status_code=204, dependencies=[MANAGE])
async def remove_alias(kind: Literal["product", "vendor"], original: str = Query(min_length=1, max_length=512),
                       db: AsyncSession = Depends(get_session)):
    value = normalize(kind, original)
    if not value or not (await db.execute(delete(aliases).where(
        aliases.c.kind == kind, aliases.c.original == value.lower()
    ))).rowcount:
        raise HTTPException(404, "Software alias not found")
    await audit(db, "software_alias.deleted", "software_alias", details={"kind": kind, "original": original})
    await db.commit()


COLUMNS = {
    "number": ("№", 0.5), "ip": ("IP address", 1.15), "hostname": ("Hostname", 1.45),
    "fqdn": ("FQDN", 1.55), "os": ("Operating system", 1.45), "segment": ("Segment", 1),
    "project": ("Project", 1.25), "asset_group": ("Asset group", 1.25), "name": ("Software", 1.8),
    "original_name": ("Original software name", 1.8), "vendor": ("Vendor", 1.45),
    "original_vendor": ("Original publisher", 1.45), "version": ("Version", 1.1),
    "original_version": ("Original version", 1.1), "architecture": ("Architecture", 0.9),
    "path": ("Installation path", 1.8), "installation_date": ("Installation date", 1.2),
    "package_manager": ("Package manager", 1.1), "sources": ("Inventory source", 1.25),
    "first_seen": ("First seen", 1.35), "last_seen": ("Last seen", 1.35),
    "last_successful_inventory": ("Last successful inventory", 1.45),
    "status": ("Installation status", 1.1), "freshness": ("Freshness", 1.1),
    "assets": ("Assets", 0.75), "products": ("Products", 1.3), "vendors": ("Vendors", 0.8),
    "versions": ("Versions", 0.8), "installations": ("Installations", 0.9),
    "projects": ("Projects", 0.8), "event_type": ("Event", 1.2), "detected_at": ("Detected", 1.35),
    "old_value": ("Before", 2), "new_value": ("After", 2), "scan_id": ("Scan", 0.65),
    "task_id": ("Task", 0.65), "original_names": ("Original names", 1.6),
    "architectures": ("Architectures", 1.2),
}
DEFAULTS = {
    "installations": ["number", "ip", "hostname", "os", "project", "vendor", "name", "version", "last_successful_inventory"],
    "assets": ["number", "ip", "hostname", "os", "project", "installations", "products", "last_successful_inventory"],
    "products": ["name", "vendor", "versions", "installations", "assets", "projects", "last_seen"],
    "vendors": ["vendor", "products", "installations", "assets", "versions", "last_seen"],
    "versions": ["name", "vendor", "version", "architecture", "assets", "installations", "last_seen"],
    "changes": ["detected_at", "event_type", "hostname", "name", "vendor", "old_value", "new_value", "sources", "task_id"],
}
SHEETS = {"installations": "Installations", "assets": "Assets", "products": "Products", "vendors": "Vendors",
          "versions": "Versions", "changes": "Changes"}


class RegistryReport(BaseModel):
    format: ReportFormat
    selection: Selection
    scope: Literal["filtered", "all", "selected"] = "filtered"
    view: View | None = None
    columns: list[str] = Field(default_factory=list, max_length=len(COLUMNS))
    sections: list[Literal["assets", "products", "versions", "installations"]] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def validate_report(self):
        if len(set(self.columns)) != len(self.columns) or any(column not in COLUMNS for column in self.columns):
            raise ValueError("Choose valid report columns without duplicates")
        if self.scope == "selected" and not self.selection.selected:
            raise ValueError("Select records before requesting a selected-rows export")
        return self


def display(value):
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, list):
        return ", ".join(str(entry) for entry in value if entry is not None)
    if isinstance(value, dict):
        return "\n".join(f"{key}: {display(entry)}" for key, entry in value.items() if entry is not None)
    return value


def export_cell(key, value, format):
    if format == "xlsx":
        if isinstance(value, datetime):
            return value
        if key == "installation_date" and value:
            return date.fromisoformat(value)
    return display(value)


async def export_table(db, rows, selection, view, columns, budget, format):
    definitions = await group_definitions(db) if view == "products" and selection.sort == "groups" else None
    query = ordered_view(rows, selection.model_copy(update={"view": view}), definitions)
    result = await db.stream(query.execution_options(yield_per=500))
    data = []
    try:
        async for record in result.mappings():
            values = [len(data) + 1 if key == "number" else export_cell(key, record.get(key), format) for key in columns]
            budget[0] += 24 * len(values) + sum(len(str(value).encode()) for value in values if value is not None)
            if budget[0] > budget[1]:
                raise HTTPException(413, "Report exceeds the export size limit. Reduce the selection or columns.")
            data.append(values)
    finally:
        await result.close()
    return SoftwareReport(SHEETS[view], [COLUMNS[key][0] for key in columns],
                          [COLUMNS[key][1] for key in columns], data, SHEETS[view])


@exports.post("")
async def export_registry(request: RegistryReport, db: AsyncSession = Depends(get_session)):
    """Export the whole selected SQL result, independent of the UI page."""
    # The browser permission check uses this session. Start a fresh read
    # transaction so the summary and each report table see one DB snapshot.
    await db.rollback()
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    selection = request.selection
    if request.scope == "all":
        selection = Selection(view=selection.view, active_only=selection.active_only)
    elif request.scope == "filtered":
        selection = selection.model_copy(update={"selected": []})
    view = request.view or selection.view
    if (view == "changes") != (selection.view == "changes"):
        raise HTTPException(422, "Choose the Changes view to export software history")
    definition, label = None, "All Assets"
    if selection.group_id:
        group = await group_row(db, selection.group_id)
        definition, label = group["definition"], group["name"]
    rows = filtered_rows(selection, definition)
    stats = await statistics(db, rows, history=view == "changes")
    if selection.vendor_id or selection.product_id:
        field = rows.c.vendor if selection.vendor_id else rows.c.name
        label = await db.scalar(select(func.min(field))) or label
    budget = [0, settings.inventory_export_max_bytes]
    report = await export_table(db, rows, selection, view, request.columns or DEFAULTS[view], budget, request.format)
    for extra in dict.fromkeys(request.sections):
        if extra != view and view != "changes":
            report.sections.append(await export_table(db, rows, selection, extra, DEFAULTS[extra], budget, request.format))
    now = utcnow()
    report.title = f"Software Inventory · {label}"
    report.metadata = [("Scope", label)]
    report.metadata.extend((key.replace("_", " ").capitalize(), value) for key, value in stats.items())
    await db.rollback()
    prefix = ("software_group" if selection.group_id else "software_vendor" if selection.vendor_id
              else "software_product" if selection.product_id else "software_inventory")
    suffix = "".join(character.lower() if character.isascii() and character.isalnum() else "_" for character in label)
    return await _report_attachment(report, request, f"{prefix}_{suffix[:48].strip('_') or 'all'}_{now.date()}")
