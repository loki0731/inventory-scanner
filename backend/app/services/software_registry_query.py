"""Parameterized queries shared by inventory, group previews and reports."""
import ipaddress
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import (BigInteger, Date, Numeric, Text, and_, case, cast, distinct, exists, false, func, literal, not_, or_, select, true, tuple_)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, array

from app.db.models import Asset, InventorySnapshot, ScanTaskRun, ScanTaskTarget
from app.db.software_registry import aliases, changes, groups, installations
from app.services.software_registry_projection import normalize


View = Literal["installations", "assets", "products", "vendors", "versions", "changes"]
Operator = Literal["equals", "not_equals", "contains", "not_contains", "starts_with", "ends_with",
                   "empty", "not_empty", "lt", "lte", "gt", "gte"]
FieldName = Literal["name", "original_name", "vendor", "version", "architecture", "os", "project", "asset_group",
                    "ip", "hostname", "fqdn", "subnet", "sources", "package_manager", "last_successful_inventory",
                    "status", "freshness", "segment", "event_type", "detected_at", "path"]
GROUP_FIELDS = {"name", "original_name", "vendor", "version", "os", "architecture", "package_manager", "sources"}
NUMERIC_VERSION = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12}){0,15}", re.ASCII)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    field: FieldName
    operator: Operator = "contains"
    values: list[str] = Field(default_factory=list, max_length=50)
    exclude: bool = False

    @model_validator(mode="after")
    def validate_values(self):
        if self.operator not in {"empty", "not_empty"} and (not self.values or any(not v or len(v) > 512 for v in self.values)):
            raise ValueError("Provide at least one nonempty value of at most 512 characters")
        if self.field == "subnet":
            if self.operator not in {"equals", "not_equals"} or not self.values:
                raise ValueError("Subnet accepts equals or not equals")
            self.values = [str(ipaddress.ip_network(value, strict=False)) for value in self.values]
        if self.operator in {"lt", "lte", "gt", "gte"}:
            if self.field in {"last_successful_inventory", "detected_at"}:
                from datetime import date
                self.values = [date.fromisoformat(value).isoformat() for value in self.values]
            elif self.field != "version" or not all(NUMERIC_VERSION.fullmatch(value) for value in self.values):
                raise ValueError("Comparison requires a dotted numeric release or an ISO date")
        return self


class GroupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=4000)
    color: str = Field(default="#64748b", pattern=r"^#[0-9a-fA-F]{6}$")
    asset_label: bool = False
    type: Literal["static", "dynamic"] = "static"
    logic: Literal["AND", "OR"] = "AND"
    products: list[str] = Field(default_factory=list, max_length=500)
    vendors: list[str] = Field(default_factory=list, max_length=500)
    rules: list[Rule] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def validate_definition(self):
        if any(rule.field not in GROUP_FIELDS for rule in self.rules):
            raise ValueError("Unsupported software group rule field")
        if any(not re.fullmatch(r"[a-f0-9]{32}", key) for key in self.products + self.vendors):
            raise ValueError("Product and vendor selectors must be inventory identifiers")
        return self

    def definition(self):
        return self.model_dump(exclude={"name", "description", "color"})


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    view: View = "installations"
    query: str = Field(default="", max_length=300)
    rules: list[Rule] = Field(default_factory=list, max_length=40)
    group_id: int | None = Field(default=None, gt=0)
    product_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    vendor_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    asset_id: int | None = Field(default=None, gt=0)
    active_only: bool = True
    sort: str = Field(default="", max_length=60)
    descending: bool = False
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=250)
    selected: list[str] = Field(default_factory=list, max_length=10000)


def identifier(*fields):
    return func.md5(cast(func.jsonb_build_array(*(func.lower(field) for field in fields)), Text))


def inventory_base(history=False, *, asset_dates=False):
    table = changes if history else installations
    product_alias, vendor_alias = aliases.alias("product_alias"), aliases.alias("vendor_alias")
    name = func.coalesce(product_alias.c.normalized, table.c.base_name)
    vendor = func.coalesce(vendor_alias.c.normalized, table.c.base_vendor)
    asset = Asset.__table__
    source = (table.join(asset, table.c.asset_id == asset.c.id)
              .outerjoin(product_alias, and_(product_alias.c.kind == "product",
                                             product_alias.c.original == func.lower(table.c.base_name)))
              .outerjoin(vendor_alias, and_(vendor_alias.c.kind == "vendor",
                                            vendor_alias.c.original == func.lower(table.c.base_vendor))))
    fields = [
        table.c.asset_id, asset.c.ip_address.label("ip"), asset.c.hostname, asset.c.fqdn,
        asset.c.platform.label("observed_platform"),
        asset.c.segment, cast(asset.c.projects, JSONB).label("project"),
        cast(asset.c.tags, JSONB).label("asset_group"), table.c.os,
        name.label("name"), vendor.label("vendor"), table.c.original_name, table.c.original_vendor,
        table.c.base_name, table.c.base_vendor,
        identifier(name, vendor).label("product_id"), identifier(vendor).label("vendor_id"),
        identifier(table.c.base_name, table.c.base_vendor).label("base_product_id"),
        identifier(table.c.base_vendor).label("base_vendor_id"),
        table.c.version, table.c.architecture, table.c.sources, table.c.package_manager,
    ]
    if history:
        targets = ScanTaskTarget.__table__
        task = (select(ScanTaskRun.task_id).join(targets, targets.c.run_id == ScanTaskRun.id).where(targets.c.scan_id == table.c.scan_id)
                .order_by(targets.c.id.desc()).limit(1).scalar_subquery())
        fields += [cast(table.c.id, Text).label("id"), table.c.scan_id, task.label("task_id"),
                   table.c.event_type, table.c.detected_at, table.c.old_value, table.c.new_value]
    else:
        status = case((table.c.status == "REMOVED", "REMOVED"),
                      (asset.c.last_scan_status.in_(["FAILED", "AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "CANCELLED"]),
                       "STALE"), else_=table.c.status)
        age_limit = func.now() - func.make_interval(0, 0, 0, 0, 0, 0, asset.c.scan_interval)
        freshness = case((status == "REMOVED", "removed"),
                         (or_(status == "STALE", table.c.last_seen < age_limit), "outdated"),
                         else_="current")
        # A partial Windows collection can confirm presence even when its source cannot confirm absence.
        windows_inventory = case(
            (table.c.status == "PRESENT", func.greatest(table.c.last_successful_inventory, table.c.observed_at)),
            else_=func.coalesce(table.c.last_successful_inventory, table.c.last_seen),
        )
        if asset_dates:
            windows_inventory = func.coalesce(asset.c.last_scan_at, windows_inventory)
        last_inventory = case((asset.c.platform == "windows", windows_inventory), else_=table.c.last_successful_inventory)
        fields += [func.concat(table.c.asset_id, ":", table.c.key).label("id"),
                   table.c.path, table.c.original_version, table.c.installation_date, table.c.first_seen,
                   table.c.last_seen, last_inventory.label("last_successful_inventory"), table.c.details,
                   status.label("status"), freshness.label("freshness")]
    return select(*fields).select_from(source).where(asset.c.pending_discovery.is_(False)).subquery("software_rows")


def text_match(column, operation, value):
    expression = func.lower(cast(column, Text))
    value = value.lower()
    if operation in {"equals", "not_equals"}:
        return expression == value
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = {"contains": f"%{escaped}%", "not_contains": f"%{escaped}%",
               "starts_with": f"{escaped}%", "ends_with": f"%{escaped}"}[operation]
    return expression.like(pattern, escape="\\")


def comparison(column, op, other):
    return {"lt": column.__lt__, "lte": column.__le__, "gt": column.__gt__, "gte": column.__ge__}[op](other)


def numeric_version(column):
    # Compare numeric components and pad missing trailing components with zero.
    safe = case((column.op("~")(f"^(?:{NUMERIC_VERSION.pattern})$"), func.string_to_array(column, ".")))
    numeric = cast(safe, ARRAY(Numeric))
    return func.trim_array(func.array_cat(numeric, cast([0] * 16, ARRAY(Numeric))), func.cardinality(numeric))


def rule_predicate(columns, rule):
    op, field, values = rule.operator, rule.field, rule.values
    if field == "subnet":
        column = cast(func.nullif(columns.ip, ""), INET)
        match = or_(*(column.op("<<=")(cast(literal(value), INET)) for value in values))
    elif field not in columns:
        return false()
    else:
        column = columns[field]
        array_field = field in {"project", "asset_group", "sources"}
        if op in {"empty", "not_empty"}:
            empty = column.is_(None) | (func.jsonb_array_length(column) == 0 if array_field else cast(column, Text) == "")
            match = empty if op == "empty" else not_(empty)
        elif op in {"lt", "lte", "gt", "gte"}:
            if field == "version":
                match = or_(*(comparison(numeric_version(column), op, cast(
                    [int(part) for part in value.split(".")] + [0] * (15 - value.count(".")), ARRAY(Numeric)
                )) for value in values))
            else:
                match = or_(*(comparison(cast(func.timezone("UTC", column), Date), op, cast(literal(value), Date))
                              for value in values))
        elif array_field:
            entries = func.jsonb_array_elements_text(column).column_valued(joins_implicitly=True)
            match = exists(select(literal(1)).where(or_(*(text_match(entries, op, value) for value in values))))
        else:
            if op in {"equals", "not_equals"} and field in {"name", "vendor"}:
                kind = "product" if field == "name" else "vendor"
                values = list(dict.fromkeys([*values, *(normalize(kind, value) for value in values)]))
            match = or_(*(text_match(column, op, value) for value in values))
    match = func.coalesce(match, false())
    negate = op in {"not_equals", "not_contains"}
    return not_(match) if rule.exclude != negate else match


def membership(columns, definition):
    includes = []
    if definition.get("products"):
        includes.append(columns.product_id.in_(definition["products"]))
    if definition.get("vendors"):
        includes.append(columns.vendor_id.in_(definition["vendors"]))
    if definition.get("base_products"):
        includes.append(columns.base_product_id.in_(definition["base_products"]))
    if definition.get("base_vendors"):
        includes.append(columns.base_vendor_id.in_(definition["base_vendors"]))
    if definition.get("type") == "static":
        return or_(false(), *includes)
    rules = [Rule.model_validate(rule) for rule in definition.get("rules", [])]
    positive = [rule_predicate(columns, rule) for rule in rules if not rule.exclude]
    excluded = [rule_predicate(columns, rule) for rule in rules if rule.exclude]
    combine = and_ if definition.get("logic") == "AND" else or_
    condition = combine(*positive) if positive else (true() if excluded else false())
    return and_(or_(condition, *includes), *excluded)


def filtered_rows(selection, definition=None, *, cte_name="matched_software"):
    rows = inventory_base(selection.view == "changes", asset_dates=selection.view == "assets")
    columns = rows.c
    filters = [rule_predicate(columns, rule) for rule in selection.rules]
    if selection.active_only and "status" in columns and not any(r.field == "status" for r in selection.rules):
        filters.append(columns.status != "REMOVED")
    if selection.query:
        fields = ("ip", "hostname", "fqdn", "name", "original_name", "vendor", "original_vendor", "version",
                  "os", "architecture", "package_manager", "path", "project", "asset_group", "sources", "segment")
        filters.extend(or_(*(text_match(columns[field], "contains", word) for field in fields if field in columns))
                       for word in selection.query.split())
    for name in ("product_id", "vendor_id", "asset_id"):
        value = getattr(selection, name)
        if value is not None:
            filters.append(columns[name] == value)
    if definition is not None:
        filters.append(membership(columns, definition))
    if selection.selected:
        row_id = {
            "assets": lambda: cast(columns.asset_id, Text),
            "products": lambda: columns.product_id,
            "vendors": lambda: columns.vendor_id,
            "versions": lambda: identifier(columns.product_id, columns.version, columns.architecture),
        }.get(selection.view, lambda: columns.id)
        filters.append(row_id().in_(selection.selected))
    return select(rows).where(*filters).cte(cte_name)


def project_totals(rows, *group_columns):
    project = func.jsonb_array_elements_text(rows.c.project).column_valued(joins_implicitly=True)
    return select(*group_columns, func.count(distinct(project)).label("projects")).select_from(rows).group_by(*group_columns)


def make_view(rows, view):
    c = rows.c
    if view in {"installations", "changes"}:
        return select(rows)
    counts = [func.count().label("installations"), func.count(distinct(c.asset_id)).label("assets"),
              func.max(c.last_seen).label("last_seen")]
    if view == "assets":
        return select(cast(c.asset_id, Text).label("id"), c.asset_id, c.ip, c.hostname, c.fqdn, func.max(c.os).label("os"), c.segment,
                      c.project, func.count().label("installations"),
                      func.array_agg(distinct(c.name)).label("products"),
                      func.max(c.last_successful_inventory).label("last_successful_inventory")
                      ).group_by(c.asset_id, c.ip, c.hostname, c.fqdn, c.segment, c.project)
    if view == "vendors":
        return select(c.vendor_id.label("id"), func.min(c.vendor).label("vendor"),
                      func.count(distinct(c.product_id)).label("products"),
                      func.count(distinct(tuple_(c.product_id, c.version))).filter(c.version.is_not(None)).label("versions"), *counts
                      ).where(c.vendor.is_not(None)).group_by(c.vendor_id)
    if view == "versions":
        return select(identifier(c.product_id, c.version, c.architecture).label("id"), c.product_id,
                      func.min(c.name).label("name"), func.min(c.vendor).label("vendor"), c.version,
                      c.architecture, *counts).group_by(c.product_id, c.version, c.architecture)
    projects = project_totals(rows, c.product_id).subquery()
    return select(c.product_id.label("id"), func.min(c.name).label("name"), func.min(c.vendor).label("vendor"),
                  func.array_agg(distinct(c.original_name)).label("original_names"),
                  func.array_agg(distinct(c.architecture)).label("architectures"),
                  func.count(distinct(c.version)).label("versions"),
                  func.coalesce(projects.c.projects, 0).label("projects"),
                  func.min(c.first_seen).label("first_seen"), *counts
                  ).outerjoin(projects, projects.c.product_id == c.product_id).group_by(c.product_id, projects.c.projects)


def ordered_view(rows, selection, definitions=()):
    table = make_view(rows, selection.view).subquery()
    default = {"installations": "name", "assets": "hostname", "products": "name", "vendors": "vendor",
               "versions": "name", "changes": "detected_at"}[selection.view]
    sort = table.c.get(selection.sort, table.c[default])
    descending = selection.descending or (selection.view == "changes" and not selection.sort)
    if sort.key == "version":
        numeric = numeric_version(sort)
        release_order = (numeric.desc() if descending else numeric.asc()).nulls_last()
        return select(table).order_by(release_order, sort.asc().nulls_last(), table.c.id)
    query = select(table)
    if selection.view == "products" and selection.sort == "groups":
        if not definitions:
            return query.order_by(table.c.id)
        base = filtered_rows(Selection(), cte_name="group_sort_software")
        names = array([case((func.bool_or(membership(base.c, group["definition"])), group["name"]))
                       for group in definitions])
        matches = select(base.c.product_id, func.nullif(func.array_to_string(names, ", "), "").label("names")
                         ).group_by(base.c.product_id).subquery()
        query = query.outerjoin(matches, matches.c.product_id == table.c.id)
        sort = func.lower(matches.c.names)
    elif sort.key in {"old_value", "new_value"}:
        sort = cast(sort, Text)
    return query.order_by((sort.desc() if descending else sort.asc()).nulls_last(), table.c.id)


async def statistics(db, rows, history=False):
    c = rows.c
    name = func.lower(c.name).label("name")
    vendor = func.lower(c.vendor).label("vendor")
    dimensions = [name, vendor, c.version]
    if not history:
        dimensions.append(c.architecture)
    releases = select(*dimensions, func.count().label("size")).group_by(*dimensions).subquery()
    r = releases.c
    result = dict((await db.execute(select(
        cast(func.coalesce(func.sum(r.size), 0), BigInteger).label("installations"),
        func.count(distinct(tuple_(r.name, r.vendor))).label("products"),
        func.count(distinct(r.vendor)).label("vendors"),
        func.count(distinct(tuple_(r.name, r.vendor, r.version))).filter(r.version.is_not(None)).label("versions"),
        func.count().label("releases"),
    ))).mappings().one())
    host_fields = [c.asset_id]
    if not history:
        host_fields.append(func.bool_or(c.freshness == "outdated").label("outdated"))
    found_assets = select(*host_fields).group_by(c.asset_id).cte("found_assets")
    assets = Asset.__table__
    project = func.jsonb_array_elements_text(cast(assets.c.projects, JSONB)).table_valued("project").render_derived()
    metrics = [func.count(distinct(found_assets.c.asset_id)).label("assets"),
               func.count(distinct(project.c.project)).label("projects")]
    if not history:
        metrics.append(func.count(distinct(found_assets.c.asset_id)).filter(found_assets.c.outdated).label("outdated"))
    host_stats = await db.execute(select(*metrics).select_from(
        found_assets.join(assets, assets.c.id == found_assets.c.asset_id).outerjoin(project, true())
    ))
    result.update(host_stats.mappings().one())
    return result


async def group_definitions(db):
    return (await db.execute(select(groups).order_by(func.lower(groups.c.name), groups.c.id))).mappings().all()


async def group_memberships(db, rows, definitions=None):
    """Match a page of products against groups using the same membership SQL."""
    if not rows:
        return {}
    if definitions is None:
        definitions = await group_definitions(db)
    if not definitions:
        return {}
    base = filtered_rows(Selection())
    ids = {row["id"] for row in rows}
    predicates = [func.bool_or(membership(base.c, group["definition"])).label(str(group["id"]))
                  for group in definitions]
    matches = (await db.execute(select(base.c.product_id, *predicates)
                                .where(base.c.product_id.in_(ids)).group_by(base.c.product_id))).mappings()
    return {row["product_id"]: [{"id": group["id"], "name": group["name"], "color": group["color"]}
                                for group in definitions if row[str(group["id"])]]
            for row in matches}


async def asset_group_labels(db, asset_ids):
    """Project opted-in groups onto assets using existing installation records."""
    if not asset_ids:
        return {}
    definitions = (await db.execute(select(groups).where(
        groups.c.definition["asset_label"].as_boolean().is_(True)
    ).order_by(func.lower(groups.c.name), groups.c.id))).mappings().all()
    if not definitions:
        return {}
    base = filtered_rows(Selection())
    c = base.c
    predicates = []
    for group in definitions:
        matches = membership(c, group["definition"])
        predicates.append(func.bool_or(matches).label(f"match_{group['id']}"))
        predicates.append(func.bool_or(and_(matches, c.freshness == "current")).label(f"current_{group['id']}"))
    rows = (await db.execute(select(c.asset_id, *predicates).where(
        c.asset_id.in_(asset_ids)
    ).group_by(c.asset_id))).mappings()
    rows = rows.all()
    database_groups = [group for group in definitions if group["name"].startswith("DB · ")]
    candidates = [row["asset_id"] for row in rows if any(
        row[f"current_{group['id']}"] for group in database_groups
    )]
    running_services = {}
    if candidates:
        snapshots = (await db.execute(
            select(InventorySnapshot.asset_id, InventorySnapshot.payload["coverage"], InventorySnapshot.payload["services"])
            .where(InventorySnapshot.asset_id.in_(candidates))
            .distinct(InventorySnapshot.asset_id)
            .order_by(InventorySnapshot.asset_id, InventorySnapshot.id.desc())
        )).all()
        for asset_id, coverage, services in snapshots:
            if (coverage or {}).get("service", {}).get("status") not in {"SUCCESS", "PARTIAL"}:
                continue
            running_services[asset_id] = {
                name.strip().casefold()
                for service in services or []
                if (service.get("state") or "").strip().casefold() == "running"
                for name in (service.get("name"), service.get("display_name")) if name
            }

    def visible(group, row):
        if not group["name"].startswith("DB · "):
            return row[f"match_{group['id']}"]
        if not row[f"current_{group['id']}"]:
            return False
        names = {group["name"].removeprefix("DB · ").strip().casefold()}
        for rule in group["definition"].get("rules", []):
            if rule["field"] == "name" and rule["operator"] == "equals" and not rule.get("exclude"):
                names.update(value.strip().casefold() for value in rule["values"])
        return bool(names & running_services.get(row["asset_id"], set()))

    return {
        row["asset_id"]: [
            {"id": group["id"], "name": group["name"], "color": group["color"],
             "stale": not row[f"current_{group['id']}"]}
            for group in definitions if visible(group, row)
        ] for row in rows
    }


async def asset_software_links(db, asset_id):
    definitions = (await db.execute(select(groups))).mappings().all()
    base = filtered_rows(Selection(asset_id=asset_id))
    c = base.c
    selected = (c.product_id, c.base_name, c.base_vendor, c.original_name, c.name, c.vendor,
                c.version, c.architecture, c.first_seen, c.last_successful_inventory)
    predicates = [membership(c, group["definition"]).label(str(group["id"])) for group in definitions]
    rows = (await db.execute(select(*selected, *predicates))).mappings()
    return [{**{column.name: row[column.name] for column in selected},
             "groups": [{"id": group["id"], "name": group["name"], "color": group["color"]}
                        for group in definitions if row[str(group["id"])]]}
            for row in rows]


async def include_original_names(db, records, rows):
    if not records:
        return
    c = rows.c
    name = func.jsonb_array_elements_text(c.details["original_names"]).column_valued(joins_implicitly=True)
    names = (await db.execute(select(c.product_id, func.array_agg(distinct(name)).label("variants"))
                             .where(c.product_id.in_([record["id"] for record in records]))
                             .group_by(c.product_id))).mappings()
    variants = {row["product_id"]: row["variants"] for row in names}
    for record in records:
        record["original_names"] = sorted(set(variants.get(record["id"], [])) |
                                           {item for item in record["original_names"] if item})


async def pin_members(db, definition):
    # Store canonical selections and their underlying identities so a later
    # display alias cannot silently remove software from a static group.
    rows = filtered_rows(Selection(active_only=False))
    for member, kind in (("products", "product"), ("vendors", "vendor")):
        if definition.get(member):
            original = rows.c["base_" + kind + "_id"]
            normalized = rows.c[kind + "_id"]
            definition["base_" + member] = list((await db.scalars(
                select(original).where(normalized.in_(definition[member])).distinct()
            )).all())
    return definition


async def resolved_members(db, definition):
    result = dict(definition)
    rows = filtered_rows(Selection(active_only=False))
    for member, kind in (("products", "product"), ("vendors", "vendor")):
        if definition.get("base_" + member):
            original = rows.c["base_" + kind + "_id"]
            normalized = rows.c[kind + "_id"]
            resolved = list((await db.scalars(select(normalized)
                              .where(original.in_(definition["base_" + member])).distinct())).all())
            if resolved:
                result[member] = resolved
    return result
