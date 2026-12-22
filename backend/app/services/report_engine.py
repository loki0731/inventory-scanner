"""Build a typed PostgreSQL dataset for preview and the existing document renderers."""
from dataclasses import dataclass
from datetime import date
import ipaddress

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Numeric, Text, and_, case, cast, distinct, exists, false,
                        func, literal, not_, or_, select, true, tuple_, union_all)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, array

from app.services.audit_query import AuditQuery, actor_type, audit_columns, audit_conditions, audit_order, event_code
from app.db.models import Asset, DeviceObservationRow, InventorySnapshot, Scan
from app.db.software_registry import groups
from app.services.report_fields import FIELDS, OPERATORS, Condition, FilterGroup, SoftwareRelation, filter_domains
from app.services.software_registry_projection import normalize
from app.services.software_registry_query import NUMERIC_VERSION, comparison, inventory_base, membership, numeric_version, text_match


def json_array(value):
    return case((func.jsonb_typeof(value) == "array", value), else_=cast(literal("[]"), JSONB))


def json_items(value):
    return cast(func.jsonb_array_elements(json_array(value)).column_valued(joins_implicitly=True), JSONB)


def json_text_items(value):
    return func.jsonb_array_elements_text(json_array(value)).column_valued(joins_implicitly=True)


def typed_ip(value):
    return case((func.pg_input_is_valid(value, "inet"), cast(value, INET)))


def clean_ip(value):
    # PostgreSQL accepts prefixes in collected interface addresses. Compare hosts
    # without the interface mask while retaining masks in the displayed values.
    return cast(func.host(typed_ip(value)), INET)


def snapshot_assets():
    a, s, scans = Asset.__table__, InventorySnapshot.__table__, Scan.__table__
    latest = select(s.c.payload, s.c.collected_at).where(s.c.asset_id == a.c.id).order_by(s.c.id.desc()).limit(1).lateral()
    payload = cast(latest.c.payload, JSONB)
    os = func.jsonb_extract_path(payload, "asset", "os")
    system = func.jsonb_extract_path(payload, "system")
    users = func.jsonb_extract_path(payload, "users")
    legacy_users = func.jsonb_extract_path(payload, "local_users")
    user_inventory = case((func.jsonb_typeof(users) == "object", users), else_=legacy_users)
    cpu = func.jsonb_extract_path_text(system, "cpu")
    threads = func.substring(cpu, r"\(([0-9]{1,6}) logical cores\)$")
    d = DeviceObservationRow.__table__
    imported = select(d.c.document, d.c.recorded_at).where(
        d.c.asset_id == a.c.id
    ).order_by(d.c.id.desc()).limit(1).lateral()
    interfaces = json_array(func.coalesce(
        func.jsonb_extract_path(imported.c.document, "sections", "interfaces"),
        func.jsonb_extract_path(payload, "network", "interfaces"),
    ))
    mac_entry = json_items(interfaces)
    mac = func.jsonb_extract_path_text(mac_entry, "mac")
    macs = select(func.to_jsonb(func.array_agg(distinct(mac)).filter(mac.is_not(None)))).correlate(latest, imported).scalar_subquery()
    interface = func.jsonb_array_elements(interfaces).table_valued("value").render_derived()
    address = func.jsonb_array_elements_text(json_array(
        func.jsonb_extract_path(interface.c.value, "addresses")
    )).table_valued("value").render_derived().lateral()
    addresses = select(func.to_jsonb(func.array_agg(distinct(address.c.value)))).select_from(
        interface.join(address, true())
    ).correlate(latest, imported).scalar_subquery()
    source = func.jsonb_each(case((func.jsonb_typeof(func.jsonb_extract_path(payload, "coverage")) == "object", func.jsonb_extract_path(payload, "coverage")),
                                  else_=cast(literal("{}"), JSONB))).table_valued("key", "value", joins_implicitly=True)
    sources = select(func.to_jsonb(func.array_agg(source.c.key).filter(
        func.jsonb_extract_path_text(source.c.value, "status").in_(["SUCCESS", "EMPTY", "PARTIAL"])
    ))).correlate(latest, imported).scalar_subquery()
    first_seen = select(func.min(s.c.collected_at)).where(s.c.asset_id == a.c.id).correlate(a).scalar_subquery()
    successful = select(func.max(scans.c.finished_at)).where(
        scans.c.asset_id == a.c.id, scans.c.status == "SUCCESS",
        scans.c.profile.in_(["full_inventory", "software_inventory"]),
    ).correlate(a).scalar_subquery()
    last_inventory = case((a.c.platform == "windows", func.coalesce(a.c.last_scan_at, successful)), else_=successful)
    complete = and_(a.c.last_scan_status == "SUCCESS", func.jsonb_extract_path_text(payload, "complete") == "true",
                    latest.c.collected_at >= func.now() - func.make_interval(0, 0, 0, 0, 0, 0, a.c.scan_interval))
    return select(
        a.c.id.label("asset_id"), a.c.ip_address.label("ip"), a.c.hostname, a.c.fqdn, a.c.segment,
        func.coalesce(a.c.device_profile["platform"].astext, a.c.platform).label("platform"),
        a.c.device_profile["device_type"].astext.label("device_type"),
        a.c.device_profile["vendor"].astext.label("device_vendor"),
        a.c.device_profile["model"].astext.label("device_model"),
        a.c.device_profile["firmware"].astext.label("firmware"),
        a.c.enabled, a.c.last_scan_status.label("inventory_status"), a.c.description,
        cast(a.c.projects, JSONB).label("project"), cast(a.c.tags, JSONB).label("tags"),
        func.jsonb_extract_path_text(os, "name").label("os_name"), func.jsonb_extract_path_text(os, "version").label("os_version"),
        func.jsonb_extract_path_text(os, "build").label("os_build"), func.jsonb_extract_path_text(os, "architecture").label("os_architecture"),
        func.jsonb_extract_path_text(os, "domain").label("domain"), func.coalesce(a.c.device_profile["serial_number"].astext, func.jsonb_extract_path_text(payload, "asset", "serial_number")).label("serial"),
        cpu.label("cpu"), cast(threads, BigInteger).label("cpu_threads"), func.jsonb_extract_path_text(system, "ram_bytes").cast(BigInteger).label("ram_bytes"),
        func.jsonb_extract_path_text(system, "uptime_seconds").cast(BigInteger).label("uptime_seconds"),
        (select(func.min(mac)).correlate(latest, imported).scalar_subquery()).label("mac"),
        macs.label("macs"), addresses.label("addresses"), interfaces.label("interfaces"),
        user_inventory.label("user_inventory"),
        sources.label("inventory_sources"), func.jsonb_extract_path(payload, "coverage").label("raw_coverage"),
        first_seen.label("asset_first_seen"), func.coalesce(imported.c.recorded_at, latest.c.collected_at).label("asset_last_seen"),
        func.coalesce(imported.c.recorded_at, last_inventory).label("last_success"),
        complete.label("complete_current"),
    ).select_from(a.outerjoin(latest, true()).outerjoin(imported, a.c.device_profile.is_not(None))).where(a.c.pending_discovery.is_(False)).subquery("report_assets")


def comparable(kind, value):
    if kind == "number":
        return int(str(value))
    if kind == "boolean":
        if str(value).lower() not in {"true", "false"}:
            raise ValueError("Use true or false for a boolean field")
        return str(value).lower() == "true"
    if kind == "date":
        return date.fromisoformat(str(value))
    if kind == "version":
        if not NUMERIC_VERSION.fullmatch(str(value)):
            raise ValueError("Version comparisons require a dotted numeric release")
        parts = [int(part) for part in str(value).split(".")]
        return cast(parts + [0] * (16 - len(parts)), ARRAY(Numeric))
    return str(value)


def predicate(column, field, op, value):
    kind = field.kind
    if op not in OPERATORS[kind]:
        raise ValueError(f"{op} is not valid for {field.label}")
    is_list = kind in {"list", "ip_list"}
    if op in {"empty", "not_empty"}:
        empty = or_(column.is_(None), func.jsonb_array_length(json_array(column)) == 0) if is_list else (
            or_(column.is_(None), column == "") if kind == "text" else column.is_(None)
        )
        return empty if op == "empty" else not_(empty)
    values = value if isinstance(value, list) else [value]
    cardinality = {"between": (2, 2), "in": (1, 100), "not_in": (1, 100), "in_subnet": (1, 100)}.get(op, (1, 1))
    if not cardinality[0] <= len(values) <= cardinality[1] or any(v is None or not str(v).strip() or len(str(v)) > 512 for v in values):
        raise ValueError(f"Provide valid values for {field.label}")
    if op == "between" or op in {"lt", "lte", "gt", "gte"}:
        source = numeric_version(column) if kind == "version" else cast(column, Date) if kind == "date" else column
        bounds = [comparable(kind, v) for v in values]
        result = source.between(*bounds) if op == "between" else comparison(source, op, bounds[0])
        return func.coalesce(result, false())

    entry = json_text_items(column) if is_list else column
    if kind in {"ip", "ip_list"}:
        addresses = clean_ip(entry)
        if op == "in_subnet":
            result = or_(*(addresses.op("<<=")(cast(str(ipaddress.ip_network(v, strict=False)), INET)) for v in values))
        else:
            result = addresses.in_([cast(str(ipaddress.ip_address(v)), INET) for v in values])
    elif kind in {"number", "date", "boolean"}:
        source = cast(entry, Date) if kind == "date" else entry
        result = source.in_([comparable(kind, v) for v in values])
    else:
        text_op = {"eq": "equals", "ne": "equals", "in": "equals", "not_in": "equals",
                   "not_contains": "contains"}.get(op, op)
        normalized = [str(v) for v in values]
        if text_op == "equals" and field.filter_domain == "software" and field.key in {"vendor", "name"}:
            kind_name = "product" if field.key == "name" else field.key
            normalized = list(dict.fromkeys([*normalized, *(normalize(kind_name, v) for v in normalized)]))
        result = or_(*(text_match(entry, text_op, v) for v in normalized))
    result = exists(select(literal(1)).where(result)) if is_list else func.coalesce(result, false())
    return not_(result) if op in {"ne", "not_in", "not_contains"} else result


def scope_predicate(c, scope):
    if scope.type in {"selected_assets", "current_selection"} and scope.asset_ids:
        return c.asset_id.in_(scope.asset_ids)
    if scope.type == "selected_networks":
        return or_(predicate(c.ip, FIELDS["asset.ip"], "in_subnet", scope.values),
                   predicate(c.addresses, FIELDS["asset.addresses"], "in_subnet", scope.values))
    if scope.type == "selected_projects":
        return predicate(c.project, FIELDS["asset.project"], "in", scope.values)
    if scope.type == "asset_groups":
        return predicate(c.tags, FIELDS["asset.tags"], "in", scope.values)
    if scope.type == "current_selection":
        project = true() if scope.project is None else (
            c.project.contains([scope.project]) if scope.project else func.jsonb_array_length(c.project) == 0
        )
        if scope.device_type:
            project = and_(project, c.device_type == scope.device_type)
        if not scope.query:
            return project
        matches = [text_match(c[key], "contains", scope.query) for key in ("hostname", "fqdn", "ip", "platform", "description", "device_type", "device_vendor", "device_model", "firmware", "serial")]
        matches.extend(predicate(c[key], FIELDS[field], "contains", scope.query)
                       for key, field in (("project", "asset.project"), ("tags", "asset.tags")))
        return and_(project, or_(*matches))
    return true()


def filter_expression(node, available, software, domains, depth=0, budget=None):
    if budget is None:
        budget = [0]
    budget[0] += 1
    if depth > 8 or budget[0] > 120:
        raise ValueError("Use at most 120 conditions and groups, nested up to 8 levels")
    if isinstance(node, SoftwareRelation):
        if software is None:
            raise ValueError("A software relationship cannot contain another relationship")
        criterion = filter_expression(node.conditions, {"software": software.c}, None, {"software"}, depth + 1, budget)
        asset = available["asset"]
        match_on_host = and_(software.c.asset_id == asset.asset_id, criterion)
        known = exists(select(literal(1)).select_from(software).where(match_on_host))
        fresh = exists(select(literal(1)).select_from(software).where(
            match_on_host, software.c.freshness == "current"
        ))
        needed = source_requirements(software, criterion)
        confirmed_missing = and_(not_(known), confirmed_coverage(asset, needed))
        # Unknown must remain NULL under NOT and OR, not become false.
        present = case((fresh, true()), (confirmed_missing, false()))
        return not_(present) if node.kind == "software_absent" else present
    if isinstance(node, Condition):
        field = FIELDS.get(node.field)
        if not field or field.filter_domain not in domains:
            raise ValueError(f"Field {node.field} is unavailable for filtering")
        domain = field.filter_domain
        columns = available.get(domain)
        if columns is None and domain == "software" and software is not None:
            match = filter_expression(node, {"software": software.c}, None, {"software"}, depth + 1, budget)
            return exists(select(literal(1)).select_from(software).where(
                software.c.asset_id == available["asset"].asset_id, match
            ))
        if columns is None or field.key not in columns:
            raise ValueError(f"Field {node.field} is unavailable for this data source")
        return predicate(columns[field.key], field, node.operator, node.value)
    if not node.conditions:
        if node.operator == "NOT":
            raise ValueError("NOT requires a condition")
        return true()
    parts = [filter_expression(child, available, software, domains, depth + 1, budget) for child in node.conditions]
    if node.operator == "OR":
        return or_(*parts)
    if node.operator == "NOT":
        return not_(and_(*parts))
    return and_(*parts)


VERIFIABLE_SOURCES = ("registry", "msi", "appx", "dpkg", "rpm", "apk", "winget")


def source_requirements(software, criterion):
    source = json_text_items(software.c.sources)
    return select(software.c.observed_platform.label("platform"), source.label("source")).select_from(software).where(
        criterion
    ).distinct().cte()


def confirmed_coverage(asset, required):
    expected = required.c.platform == asset.platform
    covered = and_(required.c.source.in_(VERIFIABLE_SOURCES),
                   func.jsonb_extract_path_text(asset.raw_coverage, required.c.source, "status").in_(["SUCCESS", "EMPTY"]))
    return and_(
        asset.complete_current,
        exists(select(literal(1)).select_from(required).where(expected)),
        not_(exists(select(literal(1)).select_from(required).where(expected, not_(func.coalesce(covered, false()))))),
    )


def filter_fields(node):
    if isinstance(node, Condition):
        yield node.field
    elif isinstance(node, SoftwareRelation):
        yield from filter_fields(node.conditions)
    else:
        for item in node.conditions:
            yield from filter_fields(item)


def software_rows(definitions, *, history=False, removed=False):
    base = inventory_base(history=history)
    c = base.c
    labels = [case((membership(c, row["definition"]), row["name"]), else_=None) for row in definitions]
    group_values = func.array_remove(array(labels, type_=Text), None) if labels else cast([], ARRAY(Text))
    query = select(c, func.to_jsonb(group_values).label("software_groups"))
    if history:
        query = query.add_columns(func.jsonb_extract_path_text(cast(c.old_value, JSONB), "version").label("previous_version"),
                                  func.jsonb_extract_path_text(cast(c.new_value, JSONB), "version").label("new_version"))
    else:
        query = query.add_columns((c.status != "REMOVED").label("is_present"),
                                  case((func.pg_input_is_valid(c.installation_date, "date"),
                                        cast(c.installation_date, Date))).label("installed_on"))
        if not removed:
            query = query.where(c.status != "REMOVED")
    return query.cte("report_changes" if history else "report_software")


def totals(c):
    return [
        func.count(distinct(c.asset_id)).label("assets_count"), func.count(c.installation_id).label("installations_count"),
        func.count(distinct(c.product_id)).label("products_count"), func.count(distinct(func.lower(c.vendor))).label("vendors_count"),
        func.count(distinct(tuple_(c.product_id, c.version))).filter(c.version.is_not(None)).label("versions_count"),
    ]


def project_counts(rows, keys):
    c = rows.c
    project = json_text_items(c.project)
    return select(*keys, func.count(distinct(project)).label("projects_count")).select_from(rows).group_by(*keys)


def inventory_columns(software):
    # Preserve the registry expressions, but take current asset metadata from
    # the asset and snapshot join rather than duplicate registry columns.
    return [column for column in software.c if column.key not in {
        "id", "asset_id", "ip", "hostname", "fqdn", "segment", "project", "asset_group", "os",
    }]


def aggregate_rows(rows, dimensions, extra=()):
    c = rows.c
    projects = project_counts(rows, dimensions).subquery()
    equality = and_(*(dimension.is_not_distinct_from(projects.c[dimension.key]) for dimension in dimensions))
    return select(*dimensions, *extra, *totals(c), func.coalesce(projects.c.projects_count, 0).label("projects_count")
                  ).select_from(rows.outerjoin(projects, equality)).group_by(*dimensions, projects.c.projects_count)


@dataclass
class Dataset:
    query: object
    headers: list[str]
    columns: list
    stats: object
    group_key: str | None


def preview_sort(columns, config, preview_order):
    if preview_order is None:
        return None
    index, direction = preview_order
    if index >= len(columns):
        raise ValueError("Preview sort column is out of range")
    field = FIELDS[config.columns[index].field] if index < len(config.columns) else None
    column = columns[index]
    if field and field.kind == "ip":
        column = clean_ip(column)
    elif field and field.kind == "version":
        column = numeric_version(column)
    return (column.desc() if direction == "desc" else column.asc()).nulls_last()


def preview_group_direction(config, preview_order):
    if preview_order is not None:
        index, direction = preview_order
        if index < len(config.columns) and config.columns[index].field == config.group_by:
            return direction
    return None


def audit_dataset(config, preview_order=None):
    audit = audit_columns()
    selection = config.audit_query or AuditQuery()
    rows = select(*(column for column in audit if column.key not in {"details", "event_code", "actor_type"}),
                  event_code(audit).label("event_code"), actor_type(audit).label("actor_type")
                  ).where(*audit_conditions(audit, selection)).subquery()
    fields = rows.c
    display = [fields[FIELDS[column.field].key] for column in config.columns]
    headers = [column.label or FIELDS[column.field].label for column in config.columns]
    keys = [(sort.field, sort.direction) for sort in config.sorting if sort.field != config.group_by]
    group_direction = preview_group_direction(config, preview_order)
    if config.group_by:
        keys.insert(0, (config.group_by, group_direction or "asc"))
        display.append(fields[FIELDS[config.group_by].key].label("_group"))
    ordered = []
    for field, direction in keys:
        definition = FIELDS[field]
        column = fields[definition.key]
        expression = clean_ip(column) if definition.kind == "ip" else column
        ordered.append((expression.asc() if direction == "asc" else expression.desc()).nulls_last())
    preview = preview_sort(display[:len(config.columns)], config, preview_order)
    if preview is not None and group_direction is None:
        ordered.insert(int(bool(config.group_by)), preview)
    statement = select(*display).where(filter_expression(config.filters, {"audit": fields}, None, {"audit"}))
    return Dataset(statement.order_by(*ordered, *audit_order(fields, selection)), headers, display, None,
                   "_group" if config.group_by else None)


async def build_dataset(db, config, *, preview_order=None):
    if config.data_source == "audit_log":
        return audit_dataset(config, preview_order)
    uses_groups = config.data_source == "software_groups" or "software.group" in {
        *(column.field for column in config.columns), *filter_fields(config.filters),
    }
    definitions = []
    if uses_groups:
        definitions = (await db.execute(select(groups).order_by(groups.c.name).limit(257))).mappings().all()
        if len(definitions) > 256:
            raise ValueError("Group reports support up to 256 software group definitions")
    scoped = snapshot_assets()
    assets = select(scoped).where(scope_predicate(scoped.c, config.scope)).cte("scoped_assets")
    software = software_rows(definitions, removed=config.include_removed)
    # Relationship predicates always use current observations. Removed
    # installations never satisfy a query for software on an asset.
    related = select(software).where(software.c.is_present).subquery("related_software")
    a = assets.c
    domains = filter_domains(config.data_source)
    initial = {"asset": a}
    source = config.data_source
    layout = config.layout
    statistic_rows = None

    if source in {"assets", "hardware", "network_interfaces"}:
        if source == "network_interfaces":
            interface = func.jsonb_array_elements(a.interfaces).table_valued("value", with_ordinality="ordinal").render_derived().lateral()
            value = cast(interface.c.value, JSONB)
            addresses = json_array(func.jsonb_extract_path(value, "addresses"))
            prefix = json_text_items(addresses)
            subnet = cast(func.network(typed_ip(prefix)), Text)
            subnets = select(func.to_jsonb(func.array_agg(distinct(subnet)).filter(subnet.is_not(None)))
                             ).correlate(interface).scalar_subquery()
            network = select(a, func.jsonb_extract_path_text(value, "name").label("interface_name"), func.jsonb_extract_path_text(value, "mac").label("interface_mac"),
                             addresses.label("interface_addresses"), subnets.label("interface_subnets"),
                             func.concat(a.asset_id, ":", interface.c.ordinal).label("id")
                             ).select_from(assets.join(interface, true())).subquery()
            fields = {"asset": network.c, "network": network.c}
            table = select(network).where(filter_expression(config.filters, fields, related, domains))
        else:
            table = select(a, a.asset_id.label("id")).where(filter_expression(config.filters, initial, related, domains))
            if source == "hardware":
                table = table.where(or_(a.cpu.is_not(None), a.ram_bytes.is_not(None), a.uptime_seconds.is_not(None)))
    elif source == "users":
        user_list = json_array(func.jsonb_extract_path(a.user_inventory, "items"))
        account = func.jsonb_array_elements(user_list).table_valued(
            "value", with_ordinality="ordinal"
        ).render_derived().lateral()
        value = cast(account.c.value, JSONB)
        username = func.jsonb_extract_path_text(value, "name")
        users = select(
            a,
            username.label("username"),
            func.coalesce(func.jsonb_extract_path_text(value, "account_type"), "local").label("account_type"),
            cast(func.jsonb_extract_path_text(value, "enabled"), Boolean).label("user_enabled"),
            func.jsonb_extract_path_text(value, "sid").label("user_sid"),
            cast(func.jsonb_extract_path_text(value, "uid"), BigInteger).label("user_uid"),
            cast(func.jsonb_extract_path_text(value, "gid"), BigInteger).label("user_gid"),
            func.jsonb_extract_path_text(value, "shell").label("login_shell"),
            func.jsonb_extract_path_text(a.user_inventory, "status").label("users_status"),
            cast(func.jsonb_extract_path_text(a.user_inventory, "collected_at"), DateTime(timezone=True)).label("users_collected_at"),
            func.coalesce(cast(func.jsonb_extract_path_text(a.user_inventory, "retained"), Boolean), false()).label("users_retained"),
            func.concat(a.asset_id, ":", account.c.ordinal).label("id"),
        ).select_from(assets.join(account, true())).where(
            username.is_not(None), username != ""
        ).subquery("report_users")
        fields = {"asset": users.c, "user": users.c}
        table = select(users).where(filter_expression(config.filters, fields, related, domains))
    elif source == "software_changes":
        rows = software_rows(definitions, history=True)
        predicate_ = filter_expression(config.filters, {**initial, "software": rows.c, "change": rows.c}, related, domains)
        table = select(a, *inventory_columns(rows), rows.c.id).select_from(assets.join(rows, a.asset_id == rows.c.asset_id)).where(predicate_)
    else:
        c = software.c
        fields = {**initial, "software": c}
        if source == "software_groups":
            branches = [select(literal(row["id"]).label("group_id"),
                               literal(row["name"]).label("group_name"),
                               literal(row["description"]).label("group_description"),
                               literal(row["definition"]["type"]).label("group_type"), a, c.id.label("installation_id"),
                               c.product_id, c.version, c.vendor
                               ).select_from(assets.join(software, a.asset_id == c.asset_id))
                        .where(membership(c, row["definition"])) for row in definitions]
            if not branches:
                # A typed empty relation keeps column names and statistics stable.
                branches.append(select(literal(0).label("group_id"), literal("").label("group_name"),
                                       literal("").label("group_description"), literal("").label("group_type"),
                                       a, c.id.label("installation_id"), c.product_id, c.version, c.vendor)
                                .select_from(assets.join(software, a.asset_id == c.asset_id)).where(false()))
            group_rows = (union_all(*branches) if len(branches) > 1 else branches[0]).subquery()
            # Preserve the full software projection for nested group filters.
            g = group_rows.c
            candidate = select(g, c.name, c.original_name, c.original_vendor, c.architecture, c.path,
                               c.installed_on, c.package_manager, c.software_groups, c.status, c.is_present,
                               c.freshness, c.first_seen, c.last_seen, c.sources).join(
                software, g.installation_id == c.id
            ).subquery()
            q = candidate.c
            rows = select(candidate).where(filter_expression(config.filters, {"asset": q, "software": q, "group": q},
                                                               related, domains)).cte("group_matches")
            statistic_rows = select(rows.c.asset_id, rows.c.project, rows.c.installation_id, rows.c.product_id,
                                    rows.c.version, rows.c.vendor).distinct().cte("report_matches")
            r = rows.c
            table = aggregate_rows(rows, [r.group_id, r.group_name, r.group_description, r.group_type],
                                   [r.group_id.label("id")])
        else:
            match = filter_expression(config.filters, fields, related, domains)
            matched = select(a, *inventory_columns(software), c.id.label("installation_id")).select_from(
                assets.join(software, a.asset_id == c.asset_id)
            ).where(match)
            if config.software_mode == "all_on_matching_assets" and layout != "matrix":
                chosen = matched.with_only_columns(a.asset_id).distinct().subquery()
                matched = select(a, *inventory_columns(software), c.id.label("installation_id")).select_from(
                    assets.join(chosen, a.asset_id == chosen.c.asset_id).join(software, a.asset_id == c.asset_id)
                )
            rows = matched.cte("report_matches")
            statistic_rows = rows
            r = rows.c
            if layout == "by_installation":
                table = select(r, r.installation_id.label("id"))
            elif layout == "by_asset":
                paired = func.concat_ws(" · ", r.name, r.version, r.architecture,
                                        func.nullif(cast(r.sources, Text), "[]"))
                grouped = aggregate_rows(rows, [r.asset_id], [
                    func.to_jsonb(func.array_agg(distinct(paired))).label("software_inventory"),
                ]).subquery()
                table = select(a, *(col for col in grouped.c if col.key != "asset_id"), a.asset_id.label("id")
                               ).select_from(assets.join(grouped, a.asset_id == grouped.c.asset_id))
            elif layout == "matrix":
                selected_assets = filter_expression(config.filters, initial, related, domains)
                matrix_rows = select(rows).where(r.product_id.in_(config.matrix_products)).cte("matrix_installations")
                m = matrix_rows.c
                statistic_rows = select(a.asset_id, m.installation_id, m.product_id, m.vendor).select_from(
                    assets.outerjoin(matrix_rows, a.asset_id == m.asset_id)
                ).where(selected_assets).subquery()
                table, matrix_labels = await matrix(db, assets, matrix_rows, related, config, selected_assets)
            else:
                if layout == "by_product":
                    dimensions = [r.product_id]
                    extra = [func.min(r.name).label("name"), func.min(r.vendor).label("vendor")]
                elif layout == "by_version":
                    dimensions = [r.product_id, r.version]
                    extra = [func.min(r.name).label("name"), func.min(r.vendor).label("vendor")]
                else:
                    dimensions = [r.vendor_id]
                    extra = [func.min(r.vendor).label("vendor")]
                identity = func.concat_ws(":", *(cast(column, Text) for column in dimensions if column.key != "version"),
                                          func.coalesce(r.version, "") if layout == "by_version" else literal(""))
                extra.append(identity.label("id"))
                table = aggregate_rows(rows, dimensions, extra)

    dataset = table.subquery("report_layout")
    columns = [dataset.c[FIELDS[column.field].key]
               for column in config.columns]
    headers = [column.label or FIELDS[column.field].label for column in config.columns]
    order = []
    grouping = [config.group_by] if config.group_by else []
    group_direction = preview_group_direction(config, preview_order)
    sorting = [(name, group_direction or "asc") for name in grouping] + [
        (sort.field, sort.direction) for sort in config.sorting if sort.field not in grouping
    ]
    for field_id, direction in sorting:
        definition = FIELDS[field_id]
        column = dataset.c[definition.key]
        expression = numeric_version(column) if definition.kind == "version" else clean_ip(column) if definition.kind == "ip" else column
        order.append((expression.desc() if direction == "desc" else expression.asc()).nulls_last())
        if field_id == config.group_by and definition.kind in {"ip", "version"}:
            order.append(func.md5(cast(column, Text)).asc().nulls_last())
    if layout == "matrix":
        columns.extend(dataset.c[f"matrix_{index}"] for index in range(len(matrix_labels)))
        headers.extend(matrix_labels)
    preview = preview_sort(columns, config, preview_order)
    if preview is not None and group_direction is None:
        group_field = FIELDS[config.group_by] if config.group_by else None
        order.insert(0 if group_field is None else 2 if group_field.kind in {"ip", "version"} else 1, preview)
    group_key = None
    if config.group_by:
        key = FIELDS[config.group_by].key
        columns.append(dataset.c[key].label("_group"))
        group_key = "_group"
    query = select(*columns).select_from(dataset).order_by(*order, dataset.c.id)
    if statistic_rows is None:
        stat_source = dataset
        if source == "software_changes":
            cols = dataset.c
            stat_source = select(cols, cast(literal(None), Text).label("installation_id")).subquery()
    else:
        stat_source = statistic_rows
    return Dataset(query, headers, columns, stat_source, group_key)


async def matrix(db, assets, rows, observed, config, selected_assets):
    a, c = assets.c, rows.c
    product_rows = (await db.execute(
        select(observed.c.product_id, func.min(observed.c.name).label("name"),
               func.min(observed.c.vendor).label("vendor"))
        .where(observed.c.product_id.in_(config.matrix_products)).group_by(observed.c.product_id)
    )).mappings()
    products = {row["product_id"]: row for row in product_rows}
    if set(config.matrix_products) - products.keys():
        raise ValueError("A selected matrix product is no longer available")
    # Resolve applicable channels by product and platform, including
    # channels that cannot establish absence (for example portable files).
    source = json_text_items(observed.c.sources)
    source_rows = select(observed.c.product_id, observed.c.observed_platform.label("platform"), source.label("source")
                         ).select_from(observed).where(observed.c.product_id.in_(config.matrix_products)).distinct().cte()
    labels, values = [], []
    for index, key in enumerate(config.matrix_products):
        product = products[key]
        label = product["name"]
        if sum(item["name"] == label for item in products.values()) > 1:
            label = f"{label} · {product['vendor'] or 'Unknown vendor'}"
        labels.append(label)
        where_product = c.product_id == key
        actual = func.count(c.installation_id).filter(where_product)
        fresh = func.bool_and(c.freshness == "current").filter(where_product)
        releases = func.array_agg(distinct(c.version)).filter(and_(where_product, c.version.is_not(None)))
        found = {"versions": func.coalesce(func.array_to_string(releases, ", "), "Version unavailable"),
                 "installation_status": literal("Installed"), "yes_no": literal("Yes"),
                 "count": actual}[config.matrix_value]
        absent = {"versions": "Not installed", "installation_status": "Not installed", "yes_no": "No", "count": "0"}[config.matrix_value]
        required = select(source_rows.c.platform, source_rows.c.source).where(source_rows.c.product_id == key).cte()
        absent_confirmed = confirmed_coverage(a, required)
        # Filtered-out installations cannot establish physical absence.
        previously_observed = exists(select(literal(1)).select_from(observed).where(
            observed.c.asset_id == a.asset_id, observed.c.product_id == key
        ))
        confirmed = and_(absent_confirmed, not_(previously_observed))
        stale = func.concat(found, " (stale)")
        if config.matrix_value == "count":
            value = case(
                (actual > 0, case((fresh, func.to_jsonb(found)), else_=func.to_jsonb(stale))),
                (confirmed, func.to_jsonb(0)), else_=func.to_jsonb(cast(literal("Unknown"), Text)),
            )
        else:
            value = case((actual > 0, case((fresh, found), else_=stale)), (confirmed, absent), else_="Unknown")
        values.append(value.label(f"matrix_{index}"))
    # Select static columns outside the grouping, including JSON and snapshot
    # attributes, so the pivot itself groups only on stable database asset IDs.
    pivot = select(a.asset_id, *values).select_from(assets.outerjoin(rows, a.asset_id == c.asset_id)
              ).where(selected_assets).group_by(a.asset_id, a.platform, a.raw_coverage, a.complete_current).subquery()
    return select(a, a.asset_id.label("id"), *(col for col in pivot.c if col.key != "asset_id")).join(
        pivot, a.asset_id == pivot.c.asset_id
    ), labels


async def dataset_stats(db, dataset):
    if dataset.stats is None:
        total = await db.scalar(select(func.count()).select_from(dataset.query.order_by(None).subquery()))
        return {"rows": total, "assets": 0, "installations": 0, "products": 0, "vendors": 0}
    c = dataset.stats.c
    stats = [func.count(distinct(c.asset_id)).label("assets")]
    for name in ("installation_id", "product_id", "vendor"):
        if name in c:
            column = func.lower(c[name]) if name == "vendor" else c[name]
            stats.append(func.count(distinct(column)).label(
                {"installation_id": "installations", "product_id": "products", "vendor": "vendors"}[name]))
    counts = dict((await db.execute(select(*stats))).mappings().one())
    total = await db.scalar(select(func.count()).select_from(dataset.query.order_by(None).subquery()))
    if "username" in c:
        return {"rows": total, "assets": counts["assets"]}
    return {**dict.fromkeys(("assets", "installations", "products", "vendors"), 0), **counts, "rows": total}
