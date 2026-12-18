"""File schema and consistent inventory projection for manual export."""

import json
from datetime import datetime, timezone
from tempfile import SpooledTemporaryFile
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError, model_validator
from sqlalchemy import select, text

from app.core.config import settings
from app.db.models import Asset, InventoryFeedState, InventorySnapshot, Scan, Software
from app.domain.inventory import CollectionStatus
from app.services.inventory_projection import software_document
from app.domain.software_policy import is_inventory_software, WINDOWS_LEGACY_APPLICATION_SOURCES

Status = Literal["PRESENT", "STALE", "UNKNOWN"]
Completeness = Literal["COMPLETE", "PARTIAL", "STALE", "UNKNOWN"]
DatabaseID = Annotated[int, Field(ge=1, le=2_147_483_647)]
FAILED_SCANS = {"FAILED", "AUTH_FAILED", "UNREACHABLE", "TIMEOUT"}
COMPLETE_SOURCES = {"SUCCESS", "EMPTY"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExportSelection(StrictModel):
    asset_ids: list[DatabaseID] | None = Field(default=None, min_length=1, max_length=10000)
    platform: Literal["linux", "windows"] | None = None
    snapshot_id: DatabaseID | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.snapshot_id is not None and (self.asset_ids is not None or self.platform is not None):
            raise ValueError("A snapshot already identifies its asset")
        return self


class OS(StrictModel):
    name: str | None
    product_name: str | None
    edition: str | None
    display_version: str | None
    version: str | None
    full_version: str | None
    build: str | None
    ubr: int | None
    architecture: str | None
    distribution_id: str | None
    distribution_version: str | None
    kernel: str | None


class Evidence(StrictModel):
    msi_product_code: str | None
    msi_package_code: str | None
    appx_package_full_name: str | None
    appx_package_family_name: str | None
    winget_package_id: str | None
    source_package: str | None
    source_version: str | None
    package_version: str | None
    file_version: str | None


class Observation(StrictModel):
    raw_name: str | None
    raw_version: str | None
    version: str | None
    evidence: Evidence


class SoftwareExport(StrictModel):
    software_id: UUID
    name: str
    version: str | None
    raw_name: str | None
    raw_version: str | None
    vendor: str | None
    architecture: str | None
    source: str | None
    package_manager: str | None
    package_type: str | None
    epoch: str | None
    release: str | None
    repository: str | None
    cpe: None = None
    purl: str | None
    collection_status: CollectionStatus | None
    observation_status: Status
    first_seen: datetime | None
    last_seen: datetime | None
    evidence: Evidence
    observations: list[Observation]


class Component(StrictModel):
    kind: Literal["feature", "capability", "driver", "service"]
    name: str
    display_name: str | None
    version: str | None
    state: str | None
    role_type: str | None


class Update(StrictModel):
    kb: str
    description: str | None
    installed_at: str | None
    source: str | None


class Collector(StrictModel):
    source: str
    collector: str | None
    status: CollectionStatus
    scope: str | None


class ObservationError(StrictModel):
    collector: str
    status: str


class ScanExport(StrictModel):
    scan_id: PositiveInt
    status: str
    completed_at: datetime | None


class AssetExport(StrictModel):
    asset_id: UUID
    hostname: str | None
    ip_address: str | None
    platform: str | None
    os: OS | None
    software: list[SoftwareExport]
    updates: list[Update]
    components: list[Component]
    snapshot_id: PositiveInt | None
    last_scan: ScanExport | None
    last_successful_detection_at: datetime | None
    completeness: Completeness
    collectors: list[Collector]
    errors: list[ObservationError]


class ExportHeader(StrictModel):
    schema_version: Literal["1.0"]
    export_id: UUID
    exported_at: datetime
    source: Literal["inventory-scanner"]


class InventoryExport(ExportHeader):
    assets: list[AssetExport]


class ExportPreview(StrictModel):
    assets: int
    software: int
    incomplete_assets: int


class ExportError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(message)


def value(raw) -> str | None:
    if isinstance(raw, str) and raw.strip().casefold() not in {"", "unknown", "installed", "(none)"}:
        return raw
    if type(raw) is int:
        return str(raw)
    return None


def timestamp(raw) -> datetime | None:
    if isinstance(raw, str):
        try:
            raw = datetime.fromisoformat(raw)
        except ValueError:
            return None
    return raw if isinstance(raw, datetime) and raw.tzinfo is not None else None


def msi_identifier(raw) -> str | None:
    candidate = value(raw)
    if not candidate:
        return None
    try:
        UUID(candidate)
    except ValueError:
        return None
    return candidate


def evidence_fields(source: str | None, raw: dict) -> Evidence:
    # Export a closed set of identifiers. Never forward collector records or
    # opaque diagnostics, which can contain credentials or command output.
    return Evidence(
        msi_product_code=msi_identifier(raw.get("product_code")) if source in {"msi", "registry"} else None,
        msi_package_code=msi_identifier(raw.get("package_code")) if source == "msi" else None,
        appx_package_full_name=value(raw.get("package_full_name")) if source == "appx" else None,
        appx_package_family_name=value(raw.get("package_family_name")) if source == "appx" else None,
        winget_package_id=value(raw.get("package_id")) if source == "winget" else None,
        source_package=value(raw.get("source_package")), source_version=value(raw.get("source_version")),
        package_version=value(raw.get("version")), file_version=value(raw.get("file_version")),
    )


def merge_software(asset_id: UUID, items, result: dict[UUID, SoftwareExport]) -> None:
    for item in items:
        name = value(item.get("normalized_name") or item.get("name"))
        if not name or item.get("observation_status") == "REMOVED":
            continue
        source = value(item.get("source"))
        if not is_inventory_software(name, source or ""):
            continue
        arch = value(item.get("architecture"))
        identity = json.dumps([name.strip().casefold(), source, arch, item.get("ecosystem") or "system"])
        software_id = uuid5(asset_id, identity)
        raw = item.get("evidence") or {}
        raw = {**raw, "source_package": item.get("source_package") or raw.get("source_package")}
        observations = [
            Observation(
                raw_name=value(obs.get("raw_name")), raw_version=value(obs.get("raw_version")),
                version=value(obs.get("version")),
                evidence=evidence_fields(source, obs.get("evidence") or {}),
            )
            for obs in item.get("observations") or []
        ]
        version = value(item.get("normalized_version", item.get("version")))
        if software_id in result:
            previous = result[software_id]
            competing = Observation(raw_name=value(item.get("raw_name")), raw_version=value(item.get("raw_version")),
                                    version=version, evidence=evidence_fields(source, raw))
            if previous.version != version:
                first = Observation(raw_name=previous.raw_name, raw_version=previous.raw_version,
                                    version=previous.version, evidence=previous.evidence)
                if first not in previous.observations:
                    previous.observations.append(first)
                previous.version = previous.purl = None
            for observation in [competing, *observations]:
                if observation not in previous.observations:
                    previous.observations.append(observation)
            continue
        status = item.get("collection_status")
        observed = item.get("observation_status")
        result[software_id] = SoftwareExport(
            software_id=software_id, name=name, version=version,
            raw_name=value(item.get("raw_name")), raw_version=value(item.get("raw_version")),
            vendor=value(item.get("vendor")), architecture=arch, source=source,
            package_manager=value(item.get("package_manager")) or (source if source in {"dpkg", "rpm", "apk", "winget"} else None),
            package_type=value(item.get("package_type")), epoch=value(item.get("epoch") or raw.get("epoch")),
            release=value(item.get("release") or raw.get("release")), repository=value(item.get("repository")),
            purl=value(item.get("purl")) if item.get("observations") and version else None,
            collection_status=status if status in CollectionStatus._value2member_map_ else None,
            observation_status=observed if observed in {"PRESENT", "STALE"} else "UNKNOWN",
            first_seen=timestamp(item.get("first_seen")), last_seen=timestamp(item.get("last_seen")),
            evidence=evidence_fields(source, raw), observations=observations,
        )


def export_os(raw: dict) -> OS | None:
    if not raw:
        return None
    evidence = raw.get("evidence") or {}
    ubr = value(raw.get("ubr", evidence.get("UBR")))
    return OS(
        name=value(raw.get("name")), product_name=value(raw.get("product_name") or evidence.get("ProductName")),
        edition=value(raw.get("edition_id") or evidence.get("EditionID")),
        display_version=value(raw.get("display_version") or evidence.get("DisplayVersion")),
        version=value(raw.get("version")), full_version=value(raw.get("full_version") or evidence.get("full_version")),
        build=value(raw.get("current_build") or evidence.get("CurrentBuild") or raw.get("build")),
        ubr=int(ubr) if ubr and ubr.isascii() and ubr.isdecimal() and len(ubr) < 10 else None,
        architecture=value(raw.get("architecture")), distribution_id=value(raw.get("distribution_id") or evidence.get("ID")),
        distribution_version=value(raw.get("version_id") or evidence.get("VERSION_ID")), kernel=value(raw.get("kernel")),
    )


async def project_asset(db, asset, namespace, snapshot, reference_time) -> AssetExport:
    historical = snapshot is not None
    history = select(Scan).where(Scan.asset_id == asset.id, Scan.profile.in_(("full_inventory", "software_inventory")))
    if historical:
        last = await db.get(Scan, snapshot.scan_id)
        previous = history.where(Scan.id <= snapshot.scan_id)
    else:
        snapshot = await db.scalar(
            select(InventorySnapshot).where(InventorySnapshot.asset_id == asset.id)
            .order_by(InventorySnapshot.id.desc()).limit(1)
        )
        last = await db.scalar(history.where(Scan.finished_at.is_not(None)).order_by(Scan.id.desc()).limit(1))
        previous = history
    successful = await db.scalar(previous.with_only_columns(Scan.finished_at).where(
        Scan.status == "SUCCESS", Scan.finished_at.is_not(None),
    ).order_by(Scan.id.desc()).limit(1))
    payload = snapshot.payload if snapshot else {}
    saved = payload.get("asset") or {}
    operating_system = saved.get("os") or {}
    asset_id = uuid5(namespace, f"asset:{asset.id}")
    observations: dict[UUID, SoftwareExport] = {}
    if historical:
        merge_software(asset_id, payload.get("software") or [], observations)
    else:
        # Validate and project each batch before loading more raw collector rows.
        sql = select(Software).where(Software.asset_id == asset.id, Software.active.is_(True))
        if asset.platform == "windows":
            sql = sql.where(Software.source.not_in(WINDOWS_LEGACY_APPLICATION_SOURCES))
        rows = await db.stream_scalars(sql.order_by(Software.id).execution_options(yield_per=256))
        try:
            async for batch in rows.partitions():
                merge_software(asset_id, (
                    {**software_document(row), "ecosystem": row.ecosystem} for row in batch
                ), observations)
                if len(observations) > settings.inventory_export_max_bytes // 320:
                    raise ExportError(413, "Too many software records. Select fewer assets.")
        finally:
            await rows.close()
    software = list(observations.values())
    unavailable = not historical and last is not None and last.status in FAILED_SCANS
    expired = (
        not historical and snapshot is not None
        and (reference_time - snapshot.collected_at).total_seconds() > asset.scan_interval
    )
    if unavailable or expired:
        for item in software:
            if item.observation_status == "PRESENT":
                item.observation_status = "STALE"
    collectors = [
        Collector(source=source, collector=value(details.get("collector")), status=details["status"],
                  scope=value(details.get("scope")))
        for source, details in (payload.get("coverage") or {}).items()
        if details.get("status") in CollectionStatus._value2member_map_
    ]
    if unavailable:
        collectors = [entry.model_copy(update={"status": CollectionStatus.UNAVAILABLE}) for entry in collectors]
    errors = [
        ObservationError(collector=error["collector"], status=error["error"])
        for error in payload.get("collector_errors") or []
        if error.get("collector") and error.get("error") in {
            "FAILED", "AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "PARTIAL", "UNAVAILABLE", "UNSUPPORTED",
        }
    ]
    if unavailable:
        errors.append(ObservationError(collector="scan", status=last.status))

    completeness: Completeness = "UNKNOWN"
    if unavailable or expired or any(item.observation_status == "STALE" for item in software):
        completeness = "STALE"
    elif snapshot and last and (last.status == "PARTIAL_SUCCESS" or any(c.status not in COMPLETE_SOURCES for c in collectors)):
        completeness = "PARTIAL"
    elif payload.get("complete") is True and collectors:
        completeness = "COMPLETE"

    updates = [
        Update(kb=row["kb"], description=value(row.get("description")), installed_at=value(row.get("installed_on")),
               source=value((row.get("evidence") or {}).get("source")))
        for row in payload.get("updates") or [] if value(row.get("kb"))
    ]
    components = [
        Component(kind=kind, name=name, display_name=value(row.get("display_name")),
                  version=value(row.get("version") or row.get("product_version") or row.get("file_version")),
                  state=value(row.get("state") or row.get("status")), role_type=value(row.get("type")))
        for key, kind in (("features", "feature"), ("capabilities", "capability"), ("drivers", "driver"), ("services", "service"))
        for row in payload.get(key) or []
        if (name := value(row.get("name") or row.get("service_name")))
    ]
    return AssetExport(
        asset_id=asset_id, hostname=value(saved.get("hostname")) if historical else asset.hostname,
        ip_address=value(saved.get("ip_address")) if historical else asset.ip_address,
        platform=value(operating_system.get("type")) if historical else asset.platform,
        os=export_os(operating_system), software=software, updates=updates, components=components,
        snapshot_id=snapshot.id if snapshot else None,
        last_scan=ScanExport(scan_id=last.id, status=last.status, completed_at=last.finished_at) if last else None,
        last_successful_detection_at=successful, completeness=completeness, collectors=collectors, errors=errors,
    )


async def selection_rows(db, selection: ExportSelection):
    if selection.snapshot_id is not None:
        snapshot = await db.get(InventorySnapshot, selection.snapshot_id)
        if snapshot is None:
            raise ExportError(404, "Snapshot not found.")
        asset = await db.get(Asset, snapshot.asset_id)
        if asset is None:
            raise ExportError(404, "The asset for this snapshot was not found.")
        yield asset, snapshot
        return

    query = select(Asset).where(Asset.pending_discovery.is_(False))
    if selection.asset_ids is not None:
        ids = set(selection.asset_ids)
        existing = set((await db.scalars(select(Asset.id).where(Asset.id.in_(ids), Asset.pending_discovery.is_(False)))).all())
        if ids != existing:
            raise ExportError(404, "One or more selected assets were not found.")
        query = query.where(Asset.id.in_(ids))
    if selection.platform is not None:
        query = query.where(Asset.platform == selection.platform)

    after = 0
    while True:
        batch = (await db.scalars(query.where(Asset.id > after).order_by(Asset.id).limit(100))).all()
        if not batch:
            return
        for asset in batch:
            yield asset, None
        after = batch[-1].id


async def generate_export(db, selection: ExportSelection, *, preview: bool = False):
    header = ExportHeader(schema_version="1.0", export_id=uuid4(),
                          exported_at=datetime.now(timezone.utc), source="inventory-scanner")
    summary = ExportPreview(assets=0, software=0, incomplete_assets=0)
    file = None if preview else SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")

    def write(chunk: bytes) -> None:
        if file is None:
            return
        if file.tell() + len(chunk) > settings.inventory_export_max_bytes:
            raise ExportError(413, "The file exceeds the export size limit. Select fewer assets.")
        file.write(chunk)

    try:
        if file is not None:
            write(header.model_dump_json().encode("utf-8")[:-1] + b',"assets":[')
        # Cookie authentication reads the account in this request session.
        # Release that read transaction before opening the export snapshot.
        await db.rollback()
        async with db.begin():
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            namespace = UUID((await db.get(InventoryFeedState, 1)).scanner_instance_id)
            async for asset, snapshot in selection_rows(db, selection):
                document = await project_asset(db, asset, namespace, snapshot, header.exported_at)
                if file is not None:
                    if summary.assets:
                        write(b",")
                    write(document.model_dump_json().encode("utf-8"))
                summary.assets += 1
                summary.software += len(document.software)
                summary.incomplete_assets += document.completeness != "COMPLETE"
        if file is not None:
            write(b"]}")
            size = file.tell()
            file.seek(0)
            return file, size, header.export_id
        return summary
    except BaseException as exc:
        if file is not None:
            file.close()
        if isinstance(exc, ValidationError):
            raise ExportError(422, "Stored inventory data does not match the export format.") from exc
        raise
