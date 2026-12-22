"""Versioned configuration and field metadata shared by the report API and editor."""
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.software_report import ReportFormat
from app.services.audit_query import AuditQuery

Source = Literal["assets", "software_installations", "software_catalog", "software_groups",
                 "hardware", "network_interfaces", "users", "software_changes", "audit_log"]
Layout = Literal["by_installation", "by_asset", "by_product", "by_version", "by_vendor", "matrix", "detail"]
Operator = Literal["eq", "ne", "contains", "not_contains", "starts_with", "ends_with", "in",
                   "not_in", "empty", "not_empty", "gt", "gte", "lt", "lte", "between", "in_subnet"]

SOURCES = {
    "audit_log": ("Audit Log", ("detail",)),
    "assets": ("Assets", ("by_asset",)),
    "software_installations": ("Software Installations", ("by_installation", "by_asset", "by_product", "by_version", "by_vendor", "matrix")),
    "software_catalog": ("Software Catalog", ("by_product", "by_version", "by_vendor")),
    "software_groups": ("Software Groups", ("detail",)),
    "hardware": ("Hardware Inventory", ("by_asset",)),
    "network_interfaces": ("Network Interfaces", ("detail",)),
    "users": ("Users", ("detail",)),
    "software_changes": ("Software Changes", ("detail",)),
}
DEFAULTS = {
    "audit_log": ["audit.timestamp", "audit.actor", "audit.event_code", "audit.resource_type", "audit.resource_id", "audit.outcome"],
    "by_installation": ["asset.ip", "asset.hostname", "software.name", "software.version", "asset.last_success"],
    "by_asset": ["asset.ip", "asset.hostname", "asset.os"],
    "by_product": ["software.vendor", "software.name", "count.assets", "count.installations"],
    "by_version": ["software.name", "software.version", "count.assets"],
    "by_vendor": ["software.vendor", "count.products", "count.assets", "count.installations"],
    "matrix": ["asset.ip", "asset.hostname"],
    "software_changes": ["asset.hostname", "software.name", "change.event", "change.detected"],
    "software_groups": ["group.name", "group.type", "count.assets", "count.installations"],
    "hardware": ["asset.hostname", "hardware.cpu", "hardware.ram"],
    "network_interfaces": ["asset.hostname", "network.name", "network.addresses", "network.mac"],
    "users": ["asset.hostname", "asset.ip", "user.name", "user.account_type", "user.enabled",
              "user.sid", "user.uid", "user.gid", "user.shell", "user.collection_status",
              "user.collected_at", "user.retained"],
}

EQ = ("eq", "ne", "in", "not_in", "empty", "not_empty")
TEXT = ("contains", "not_contains", "starts_with", "ends_with")
ORDER = ("gt", "gte", "lt", "lte", "between")
OPERATORS = {
    "text": EQ + TEXT, "list": EQ + TEXT, "ip": EQ + ("in_subnet",),
    "ip_list": EQ + ("in_subnet",), "number": EQ + ORDER, "date": EQ + ORDER,
    "version": EQ + TEXT + ORDER, "boolean": ("eq", "ne", "empty", "not_empty"),
}

ASSET_LAYOUTS = {"by_asset", "by_installation", "matrix", "network_interfaces", "users", "software_changes"}
INSTALL_LAYOUTS = {"by_installation", "software_changes"}
SUMMARY_LAYOUTS = {"by_asset", "by_product", "by_version", "by_vendor", "software_groups"}


@dataclass(frozen=True)
class ReportField:
    label: str
    category: str
    kind: str
    key: str
    filter_domain: str | None
    layouts: frozenset[str]
    width: float = 1.4
    sortable: bool = True

    def metadata(self, field_id):
        return {"id": field_id, "label": self.label, "category": self.category, "type": self.kind,
                "operators": OPERATORS[self.kind] if self.filter_domain else [],
                "selectable": bool(self.layouts), "sortable": self.sortable,
                "groupable": self.sortable and self.kind not in {"list", "ip_list"},
                "layouts": sorted(self.layouts), "domain": self.filter_domain, "width": self.width,
                "format": "identifier" if field_id == "asset.id" or field_id.endswith("_id") else self.kind,
                "aggregation": ("count_distinct" if self.category == "count" else
                                "distinct_name_version_pairs" if field_id == "software.inventory" else None)}


FIELDS: dict[str, ReportField] = {}


def register(category, domain, layouts, entries):
    for suffix, label, kind, key, *overrides in entries:
        allowed = overrides[0] if overrides else layouts
        width = overrides[1] if len(overrides) > 1 else 1.4
        FIELDS[f"{category}.{suffix}"] = ReportField(
            label, category, kind, key, domain, frozenset(allowed), width,
            kind not in {"list", "ip_list"} or (category == "asset" and suffix == "project"),
        )


register("audit", "audit", {"audit_log"}, [
    ("timestamp", "Time (UTC)", "date", "occurred_at"), ("actor", "Actor", "text", "actor_name"),
    ("actor_type", "Actor type", "text", "actor_type"), ("actor_id", "Actor ID", "number", "actor_id"),
    ("event_code", "Event code", "text", "event_code"), ("action", "Action", "text", "action"),
    ("resource_type", "Resource type", "text", "resource_type"), ("resource_id", "Resource ID", "text", "resource_id"),
    ("resource_name", "Resource name", "text", "resource_name"), ("outcome", "Outcome", "text", "outcome"),
    ("request_id", "Request ID", "text", "request_id"), ("correlation_id", "Correlation ID", "text", "correlation_id"),
    ("source_ip", "Source IP", "ip", "source_ip"),
])


register("asset", "asset", ASSET_LAYOUTS, [
    ("id", "Asset ID", "number", "asset_id"), ("ip", "IP address", "ip", "ip"),
    ("addresses", "All IP addresses", "ip_list", "addresses"), ("hostname", "Hostname", "text", "hostname"),
    ("fqdn", "FQDN", "text", "fqdn"), ("mac", "MAC address", "text", "mac"),
    ("macs", "All MAC addresses", "list", "macs"), ("os", "Operating system", "text", "os_name"),
    ("os_version", "OS version", "version", "os_version"), ("os_build", "OS build", "version", "os_build"),
    ("os_architecture", "OS architecture", "text", "os_architecture"), ("domain", "Domain", "text", "domain"),
    ("device_type", "Device type", "text", "device_type"),
    ("vendor", "Device vendor", "text", "device_vendor"),
    ("model", "Device model", "text", "device_model"),
    ("firmware", "Firmware", "text", "firmware"),
    ("platform", "Platform", "text", "platform"), ("serial", "Serial number", "text", "serial"),
    ("project", "Project", "list", "project"), ("group", "Asset group / tag", "list", "tags"),
    ("tags", "Tags", "list", "tags"), ("description", "Asset description", "text", "description"),
    ("status", "Inventory status", "text", "inventory_status"),
    ("first_seen", "First retained inventory", "date", "asset_first_seen"),
    ("last_seen", "Last seen", "date", "asset_last_seen"), ("last_success", "Last successful inventory", "date", "last_success"),
    ("source", "Asset inventory source", "list", "inventory_sources"),
    ("segment", "Network segment", "text", "segment"), ("enabled", "Enabled", "boolean", "enabled"),
])
register("hardware", "asset", ASSET_LAYOUTS, [
    ("cpu", "CPU", "text", "cpu"), ("threads", "CPU logical threads", "number", "cpu_threads"), ("ram", "RAM (bytes)", "number", "ram_bytes"),
    ("uptime", "Uptime (seconds)", "number", "uptime_seconds"),
])
register("network", "network", {"network_interfaces"}, [
    ("name", "Interface name", "text", "interface_name"),
    ("addresses", "Interface addresses / prefixes", "ip_list", "interface_addresses"),
    ("mac", "Interface MAC address", "text", "interface_mac"),
    ("subnets", "Interface subnets", "list", "interface_subnets"),
])
register("user", "user", {"users"}, [
    ("name", "Username", "text", "username", {"users"}, 2),
    ("account_type", "Account type", "text", "account_type"),
    ("enabled", "Account enabled", "boolean", "user_enabled"),
    ("sid", "SID", "text", "user_sid", {"users"}, 3),
    ("uid", "UID", "number", "user_uid"),
    ("gid", "GID", "number", "user_gid"),
    ("shell", "Login shell", "text", "login_shell"),
    ("collection_status", "Users collection status", "text", "users_status"),
    ("collected_at", "Users collected at (UTC)", "date", "users_collected_at"),
    ("retained", "Includes retained users", "boolean", "users_retained"),
])
register("software", "software", INSTALL_LAYOUTS, [
    ("product_id", "Product identifier", "text", "product_id", set()),
    ("vendor_id", "Vendor identifier", "text", "vendor_id", set()),
    ("name", "Software", "text", "name", INSTALL_LAYOUTS | {"by_product", "by_version"}),
    ("normalized_name", "Normalized software name", "text", "name", INSTALL_LAYOUTS | {"by_product", "by_version"}),
    ("original_name", "Original software name", "text", "original_name"),
    ("vendor", "Vendor", "text", "vendor", INSTALL_LAYOUTS | {"by_product", "by_version", "by_vendor"}),
    ("original_vendor", "Original vendor", "text", "original_vendor"),
    ("version", "Version", "version", "version", INSTALL_LAYOUTS | {"by_version"}),
    ("architecture", "Software architecture", "text", "architecture"),
    ("path", "Installation path", "text", "path", {"by_installation"}, 2.4),
    ("installed_on", "Installation date", "date", "installed_on", {"by_installation"}),
    ("package_manager", "Package manager", "text", "package_manager"),
    ("group", "Software group", "list", "software_groups"),
    ("status", "Installation status", "text", "status", {"by_installation"}),
    ("is_present", "Currently present", "boolean", "is_present", {"by_installation"}),
    ("freshness", "Software freshness", "text", "freshness", {"by_installation"}),
    ("first_seen", "Software first seen", "date", "first_seen", {"by_installation"}),
    ("last_seen", "Software last seen", "date", "last_seen", {"by_installation"}),
    ("source", "Software inventory source", "list", "sources"),
])
register("software", None, {"by_asset"}, [
    ("inventory", "Software and versions", "list", "software_inventory", {"by_asset"}, 3),
])
register("change", "change", {"software_changes"}, [
    ("event", "Event", "text", "event_type"), ("detected", "Detected at", "date", "detected_at"),
    ("before", "Previous version", "version", "previous_version"), ("after", "New version", "version", "new_version"),
])
register("group", "group", {"software_groups"}, [
    ("name", "Group", "text", "group_name"), ("description", "Group description", "text", "group_description"),
    ("type", "Group type", "text", "group_type"),
])
register("count", None, SUMMARY_LAYOUTS, [
    (name, f"{label} count", "number", f"{name}_count")
    for name, label in [("assets", "Asset"), ("installations", "Installation"), ("products", "Product"),
                        ("vendors", "Vendor"), ("versions", "Version"), ("projects", "Project")]
])


def layout_key(source, layout):
    return source if layout == "detail" else layout


def filter_domains(source):
    if source == "audit_log":
        return {"audit"}
    shared = {"asset"}
    if source != "software_changes":
        shared.add("software")
    if source == "software_changes":
        shared.update(("software", "change"))
    if source == "network_interfaces":
        shared.add("network")
    if source == "software_groups":
        shared.add("group")
    if source == "users":
        shared.add("user")
    return shared


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Condition(Config):
    kind: Literal["condition"] = "condition"
    field: str = Field(max_length=80)
    operator: Operator
    value: str | int | bool | list[str] | None = None


class FilterGroup(Config):
    kind: Literal["group"] = "group"
    operator: Literal["AND", "OR", "NOT"] = "AND"
    conditions: list[Annotated["Condition | FilterGroup | SoftwareRelation", Field(discriminator="kind")]] = Field(
        default_factory=list, max_length=32,
    )

    @field_validator("conditions", mode="before")
    @classmethod
    def infer_node_kind(cls, nodes):
        if isinstance(nodes, list):
            return [
                {"kind": "condition" if "field" in node else "group", **node}
                if isinstance(node, dict) and "kind" not in node else node
                for node in nodes
            ]
        return nodes


class SoftwareRelation(Config):
    kind: Literal["software_exists", "software_absent"]
    conditions: FilterGroup


FilterGroup.model_rebuild()


class Scope(Config):
    type: Literal["all_assets", "selected_assets", "selected_projects", "asset_groups",
                  "selected_networks", "current_selection"] = "all_assets"
    asset_ids: list[Annotated[int, Field(gt=0)]] = Field(default_factory=list, max_length=10000)
    values: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=100)
    query: str = Field(default="", max_length=300)
    device_type: str | None = Field(default=None, max_length=32)
    project: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def require_scope_values(self):
        if self.type == "selected_assets" and not self.asset_ids:
            raise ValueError("Select at least one asset")
        if self.type in {"selected_projects", "asset_groups", "selected_networks"} and not self.values:
            raise ValueError("Add at least one value to the asset scope")
        return self


class Column(Config):
    field: str = Field(max_length=80)
    label: str | None = Field(default=None, min_length=1, max_length=120)
    width: float | None = Field(default=None, ge=0.5, le=5)
    alignment: Literal["left", "center", "right"] = "left"
    wrap: bool | None = None


class Sort(Config):
    field: str = Field(max_length=80)
    direction: Literal["asc", "desc"] = "asc"


class Options(Config):
    page_size: Literal["auto", "A4", "A3", "Letter"] = "auto"
    orientation: Literal["portrait", "landscape"] = "landscape"
    font_size: int = Field(default=9, ge=6, le=18)
    auto_width: bool = False
    wrap: bool = True
    include_row_numbers: bool = False
    repeat_table_header: bool = True
    cover_page: bool = True
    include_summary: bool = True
    include_filters: bool = False
    include_date: bool = False
    include_scope: bool = True
    auto_filter: bool = True
    freeze_header: bool = True
    page_numbers: bool = True


class ReportConfig(Config):
    schema_version: Literal[1] = 1
    title: str = Field(default="Inventory report", min_length=1, max_length=200)
    filename: str | None = Field(default=None, min_length=1, max_length=100)
    data_source: Source = "software_installations"
    scope: Scope = Field(default_factory=Scope)
    filters: FilterGroup = Field(default_factory=FilterGroup)
    columns: list[Column] = Field(min_length=1, max_length=64)
    layout: Layout = "by_installation"
    sorting: list[Sort] = Field(default_factory=list, max_length=8)
    group_by: str | None = Field(default=None, max_length=80)
    format: ReportFormat = "xlsx"
    options: Options = Field(default_factory=Options)
    software_mode: Literal["matching_only", "all_on_matching_assets"] = "matching_only"
    include_removed: bool = False
    audit_query: AuditQuery | None = None
    matrix_products: list[Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]] = Field(default_factory=list, max_length=24)
    matrix_value: Literal["versions", "installation_status", "yes_no", "count"] = "versions"

    @model_validator(mode="before")
    @classmethod
    def limit_tree(cls, value):
        if not isinstance(value, dict):
            return value
        pending = [(value.get("filters"), 0)]
        count = 0
        while pending:
            node, depth = pending.pop()
            if not isinstance(node, dict):
                continue
            count += 1
            if count > 120 or depth > 8:
                raise ValueError("Use at most 120 conditions and groups, nested up to 8 levels")
            children = node.get("conditions")
            if isinstance(children, list):
                pending.extend((child, depth + 1) for child in children)
            elif isinstance(children, dict):
                pending.append((children, depth + 1))
        return value

    @model_validator(mode="after")
    def validate_layout(self):
        if self.data_source == "audit_log" and self.scope.type != "all_assets":
            raise ValueError("Audit Log reports use the audit filters")
        if self.audit_query is not None and self.data_source != "audit_log":
            raise ValueError("Audit filters require the Audit Log source")
        if self.layout not in SOURCES[self.data_source][1]:
            raise ValueError("Choose a layout available for this data source")
        if self.layout == "matrix" and len(self.matrix_products) != len(set(self.matrix_products)):
            raise ValueError("Select distinct products for the matrix")
        if len({c.field for c in self.columns}) != len(self.columns):
            raise ValueError("Select each column once")
        for field in [c.field for c in self.columns] + [s.field for s in self.sorting] + ([self.group_by] if self.group_by else []):
            definition = FIELDS.get(field)
            if not definition or not available_column(self.data_source, self.layout, field, definition):
                raise ValueError(f"Field {field} is unavailable for this layout")
        for field in [s.field for s in self.sorting] + ([self.group_by] if self.group_by else []):
            if not FIELDS[field].sortable:
                raise ValueError(f"Field {field} cannot be sorted or grouped")
        return self


def available_column(source, layout, field_id, definition):
    if source == "audit_log":
        return definition.category == "audit"
    if layout_key(source, layout) not in definition.layouts:
        return False
    if source == "software_changes" and definition.key in {"path", "status", "is_present", "freshness", "first_seen", "installed_on"} and definition.category == "software":
        return False
    if source in {"assets", "hardware"} and (field_id.startswith("count.") or field_id == "software.inventory"):
        return False
    return True
