from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Text, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert

from app.core.auth import require_permission
from app.core.logging import bind_context, operation_id
from app.db.database import get_session
from app.db.models import Asset, Credential, Project, Scan, ScanTask, utcnow
from app.domain.task_credentials import credential_platform
from app.schemas import (
    AssetCreate,
    AssetOut,
    AssetSoftwareLabel,
    AssetUpdate,
    BulkScanCreate,
    Page,
    Platform,
    ProjectCreate,
    ScanCreateOut,
)
from app.normalization.device import PROFILE_FIELDS
from app.services.audit import audit, changed
from app.services.catalogue_lock import lock_catalogue
from app.services.software_registry_query import asset_group_labels
from app.services.target_discovery import parse_targets
from app.services.scan_queue import ActiveScanError, AssetNotFoundError, create_scan, enqueue_scan


router = APIRouter(
    prefix="/api/v1/assets",
)


@router.get("", response_model=Page[AssetOut], dependencies=[Depends(require_permission("assets:read"))])
async def list_assets(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    q: Annotated[str, Query(max_length=255)] = "",
    db: AsyncSession = Depends(get_session),
    project: Annotated[str | None, Query(max_length=100)] = None,
    scheduled: bool = False,
    device_type: Annotated[str | None, Query(max_length=32)] = None,
    sort: Literal["hostname", "labels", "platform", "last_scan_at"] | None = None,
    direction: Literal["asc", "desc"] = "asc",
):
    query = select(Asset).where(Asset.pending_discovery.is_(False))
    if project == "":
        query = query.where(func.json_array_length(Asset.projects) == 0)
    elif project is not None:
        label = func.json_array_elements_text(Asset.projects).column_valued(joins_implicitly=True)
        query = query.where(select(1).where(label == project).exists())
    if device_type:
        query = query.where(Asset.device_profile["device_type"].astext == device_type)
    if scheduled:
        query = query.where(func.json_typeof(Asset.schedule) == "object")
    if search := q.strip():
        escaped = search.replace("/", "//").replace("%", "/%").replace("_", "/_")
        pattern = f"%{escaped}%"
        labels = [
            func.json_array_elements_text(column).column_valued(joins_implicitly=True)
            for column in (Asset.projects, Asset.tags)
        ]
        query = query.where(or_(
            *(column.ilike(pattern, escape="/") for column in
              (Asset.hostname, Asset.fqdn, Asset.ip_address, Asset.platform, Asset.description,
               *(Asset.device_profile[key].astext for key in PROFILE_FIELDS))),
            *(select(1).where(label.ilike(pattern, escape="/")).exists() for label in labels),
        ))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    if sort:
        column = {
            "hostname": func.lower(Asset.hostname),
            "labels": func.lower(func.concat(cast(Asset.projects, Text), ' ', cast(Asset.tags, Text))),
            "platform": func.coalesce(Asset.device_profile["platform"].astext, Asset.platform),
            "last_scan_at": case((Asset.platform == "imported", Asset.inventory_updated_at), else_=Asset.last_scan_at),
        }[sort]
        query = query.order_by((column.desc() if direction == "desc" else column.asc()).nulls_last())
    result = await db.execute(query.order_by(Asset.id).limit(limit).offset(offset))

    rows = result.scalars().all()
    principal = db.info.get("principal")
    labels_by_asset = await asset_group_labels(db, [asset.id for asset in rows]) if principal and principal.allows("inventory:read") else {}

    return Page[AssetOut](
        items=[
            AssetOut.model_validate(asset).model_copy(update={
                "software_labels": [AssetSoftwareLabel.model_validate(label) for label in labels_by_asset.get(asset.id, [])],
            })
            for asset in rows
        ],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get("/projects", dependencies=[Depends(require_permission("projects:read"))])
async def list_projects(db: AsyncSession = Depends(get_session)):
    labels = func.json_array_elements_text(Asset.projects).column_valued(joins_implicitly=True)
    rows = (await db.execute(
        select(labels.label("name"), func.count(func.distinct(Asset.id)).label("count"))
        .select_from(Asset).where(Asset.pending_discovery.is_(False)).group_by(labels).order_by(labels)
    )).mappings().all()
    unassigned = await db.scalar(select(func.count()).select_from(Asset).where(
        Asset.pending_discovery.is_(False), func.json_array_length(Asset.projects) == 0
    ))
    counts = {row["name"]: row["count"] for row in rows}
    for name in (await db.scalars(select(Project.name))).all():
        counts.setdefault(name, 0)
    return {"items": [{"name": name, "count": counts[name]} for name in sorted(counts, key=str.casefold)],
            "unassigned": unassigned}


async def register_projects(db: AsyncSession, names: list[str]) -> None:
    if not names:
        return
    principal = db.info.get("principal")
    if principal is not None and not principal.allows("projects:manage"):
        existing = set((await db.scalars(select(Project.name).where(Project.name.in_(names)))).all())
        if set(names) - existing:
            raise HTTPException(403, "Project management permission is required to create a project")
        return
    await db.execute(insert(Project).values([{"name": name} for name in sorted(set(names))])
                     .on_conflict_do_nothing())


def require_schedule_access(db: AsyncSession) -> None:
    principal = db.info.get("principal")
    if principal is not None and not principal.allows("scans:manage"):
        raise HTTPException(403, "Scan management permission is required to change a schedule")


@router.post("/projects", status_code=201, dependencies=[Depends(require_permission("projects:manage"))])
async def create_project(data: ProjectCreate, db: AsyncSession = Depends(get_session)):
    await lock_catalogue(db)
    if await db.get(Project, data.name) is not None:
        raise HTTPException(409, "A project with this name already exists")
    await register_projects(db, [data.name])
    await audit(db, "project.created", "project", data.name, resource_name=data.name)
    await db.commit()
    return {"name": data.name}


async def rewrite_project_memberships(db: AsyncSession, name: str, replacement: str | None) -> None:
    def rewrite(values: list[str]) -> list[str]:
        return list(dict.fromkeys(
            (replacement if value == name else value)
            for value in values if value != name or replacement is not None
        ))

    members = func.json_array_elements_text(Asset.projects).column_valued(joins_implicitly=True)
    assets = (await db.scalars(select(Asset).where(select(1).where(members == name).exists()))).all()
    for asset in assets:
        asset.projects = rewrite(asset.projects)
        asset.inventory_updated_at = utcnow()

    labels = func.json_array_elements_text(ScanTask.configuration["projects"]).column_valued(joins_implicitly=True)
    tasks = (await db.scalars(select(ScanTask).where(select(1).where(labels == name).exists()))).all()
    for task in tasks:
        task.configuration = {**task.configuration, "projects": rewrite(task.configuration["projects"])}


@router.put("/projects", dependencies=[Depends(require_permission("projects:manage"))])
async def rename_project(data: ProjectCreate, name: Annotated[str, Query(min_length=1, max_length=100)],
                         db: AsyncSession = Depends(get_session)):
    await lock_catalogue(db)
    project = await db.get(Project, name)
    if project is None:
        raise HTTPException(404, "Project not found")
    if name != data.name:
        if await db.get(Project, data.name) is not None:
            raise HTTPException(409, "A project with this name already exists")
        await rewrite_project_memberships(db, name, data.name)
        project.name = data.name
        await audit(db, "project.renamed", "project", details={"old_name": name, "name": data.name})
    await db.commit()
    return {"name": data.name}


@router.delete("/projects", status_code=204, dependencies=[Depends(require_permission("projects:manage"))])
async def delete_project(name: Annotated[str, Query(min_length=1, max_length=100)],
                         db: AsyncSession = Depends(get_session)) -> None:
    await lock_catalogue(db)
    project = await db.get(Project, name)
    if project is None:
        raise HTTPException(404, "Project not found")
    await rewrite_project_memberships(db, name, None)
    await db.delete(project)
    await audit(db, "project.deleted", "project", details={"name": name})
    await db.commit()


@router.post("", response_model=AssetOut, status_code=201, dependencies=[Depends(require_permission("assets:manage"))])
async def create_asset(
    data: AssetCreate,
    db: AsyncSession = Depends(get_session),
):
    if data.schedule is not None:
        require_schedule_access(db)
    await lock_catalogue(db)
    if data.credential_id:
        credential = await db.get(
            Credential,
            data.credential_id,
        )

        if not credential:
            raise HTTPException(
                status_code=400,
                detail="Credential not found",
            )

    values = data.model_dump()

    values["ip_address"] = str(data.ip_address)

    await register_projects(db, data.projects)
    obj = Asset(**values)

    db.add(obj)
    await db.flush()
    await audit(db, "asset.created", "asset", obj.id, resource_name=obj.hostname)

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)


@router.post("/bulk-scan", status_code=202, dependencies=[Depends(require_permission("scans:manage"))])
async def bulk_scan(data: BulkScanCreate, db: AsyncSession = Depends(get_session)):
    try:
        targets = parse_targets(data.targets)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    with bind_context(correlation_id=operation_id()):
        result = await queue_bulk_targets(db, data, targets, scope="individual" if len(targets) == 1 else "bulk")
    await audit(db, "asset.bulk_scan_queued", "asset", details={"count": len(result["queued"])})
    await db.commit()
    return result


async def validate_credentials(
    db: AsyncSession, ids: list[int], platform: Platform | None,
) -> dict[int, Platform]:
    if not ids:
        return {}
    credentials = (await db.scalars(select(Credential).where(
        Credential.id.in_(ids)
    ).order_by(Credential.id).with_for_update(read=True))).all()
    platforms = {item.id: credential_platform(item.type) for item in credentials}
    if len(platforms) != len(ids):
        raise HTTPException(400, "A selected credential no longer exists. Choose a replacement.")
    if platform is not None and any(value != platform for value in platforms.values()):
        raise HTTPException(400, "Credentials must match the selected platform")
    return {credential_id: platforms[credential_id] for credential_id in ids}


async def queue_bulk_targets(
    db: AsyncSession, data: BulkScanCreate, targets: list[str], *, task_credential: bool = False, profile: str = 'full_inventory',
    scope: str = "individual", allowed_platforms: set[Platform] | None = None,
) -> dict:
    await lock_catalogue(db)
    await validate_credentials(db, [data.credential_id], data.platform)
    existing = (await db.scalars(
        select(Asset).where(Asset.segment == data.segment, Asset.ip_address.in_(targets)).order_by(Asset.id).with_for_update()
    )).all()
    by_address = {asset.ip_address: asset for asset in existing}
    if len(existing) != len(by_address):
        raise HTTPException(409, "Multiple existing assets share an address in this request")

    await register_projects(db, data.projects)
    queued = []
    skipped = []
    for address in targets:
        asset = by_address.get(address)
        if asset is None:
            asset = Asset(hostname=address, ip_address=address, platform=data.platform,
                          credential_id=data.credential_id, pending_discovery=True,
                          segment=data.segment, portable_paths=data.portable_paths,
                          projects=list(dict.fromkeys(data.projects)), tags=list(dict.fromkeys(data.tags)))
            db.add(asset)
            await db.flush()
        else:
            active = await db.scalar(select(Scan.id).where(
                Scan.asset_id == asset.id, Scan.status.in_(("QUEUED", "RUNNING")),
            ))
            if active is not None:
                skipped.append({"ip_address": address, "reason": "Asset already has an active scan"})
                continue

            if not asset.pending_discovery:
                if allowed_platforms is None and asset.platform != data.platform:
                    skipped.append({"ip_address": address, "reason": f"Asset platform is {asset.platform}; scan platform is {data.platform.value}"})
                    continue
                if allowed_platforms is not None and asset.platform not in allowed_platforms:
                    skipped.append({"ip_address": address, "reason": f"Asset platform is {asset.platform}; no matching credential"})
                    continue
                if not task_credential and asset.credential_id != data.credential_id:
                    skipped.append({"ip_address": address, "reason": "Asset has a different credential"})
                    continue

            projects = list(dict.fromkeys([*asset.projects, *data.projects]))
            tags = list(dict.fromkeys([*asset.tags, *data.tags]))
            if len(projects) > 50 or len(tags) > 50:
                skipped.append({"ip_address": address, "reason": "Asset exceeds its project or tag limit"})
                continue
            if asset.pending_discovery:
                asset.platform = data.platform
                asset.credential_id = data.credential_id
            if projects != asset.projects or tags != asset.tags:
                asset.projects = projects
                asset.tags = tags
                asset.inventory_updated_at = utcnow()
        try:
            scan_id = await enqueue_scan(db, asset.id, profile=profile, scope=scope)
        except ActiveScanError:
            skipped.append({"ip_address": address, "reason": "Asset already has an active scan"})
        else:
            queued.append({"asset_id": asset.id, "scan_id": scan_id, "ip_address": address})

    return {"queued": queued, "skipped": skipped}


@router.get("/{asset_id}", response_model=AssetOut, dependencies=[Depends(require_permission("assets:read"))])
async def get_asset(
    asset_id: int,
    db: AsyncSession = Depends(get_session),
):
    obj = await db.get(Asset, asset_id)

    if not obj:
        raise HTTPException(
            status_code=404,
            detail="Asset not found",
        )

    principal = db.info.get("principal")
    labels = await asset_group_labels(db, [obj.id]) if principal and principal.allows("inventory:read") else {}
    return AssetOut.model_validate(obj).model_copy(update={
        "software_labels": [AssetSoftwareLabel.model_validate(label) for label in labels.get(obj.id, [])],
    })


@router.put("/{asset_id}", response_model=AssetOut, dependencies=[Depends(require_permission("assets:manage"))])
async def update_asset(
    asset_id: int,
    data: AssetUpdate,
    db: AsyncSession = Depends(get_session),
):
    if {"schedule", "enabled"} & data.model_fields_set:
        require_schedule_access(db)
    if {"ip_address", "segment", "projects", "credential_id"} & data.model_fields_set:
        await lock_catalogue(db)
    obj = await db.get(Asset, asset_id, with_for_update=True)

    if not obj:
        raise HTTPException(
            status_code=404,
            detail="Asset not found",
        )

    values = data.model_dump(exclude_unset=True)
    if obj.device_profile and values.keys() - {"projects", "tags", "description"}:
        raise HTTPException(409, "Device profiles are managed by Inventory")
    new_address = str(values.get("ip_address") or obj.ip_address)
    new_segment = values.get("segment", obj.segment)
    if (new_address, new_segment) != (obj.ip_address, obj.segment):
        conflicting = await db.scalar(select(Asset.id).where(
            Asset.id != obj.id, Asset.ip_address == new_address, Asset.segment == new_segment,
        ).limit(1))
        if conflicting:
            raise HTTPException(409, f"Address already belongs to asset #{conflicting} in this segment")
        obj.address_history = [*obj.address_history, {
            "ip_address": obj.ip_address, "segment": obj.segment, "changed_at": utcnow().isoformat(),
        }]

    if (
        "credential_id" in values
        and values["credential_id"] is not None
    ):
        credential = await db.get(
            Credential,
            values["credential_id"],
        )

        if not credential:
            raise HTTPException(
                status_code=400,
                detail="Credential not found",
            )

    if (
        "ip_address" in values
        and values["ip_address"] is not None
    ):
        values["ip_address"] = str(values["ip_address"])

    for key in ("hostname", "platform", "ip_address", "enabled", "scan_interval"):
        if key in values and values[key] is None:
            raise HTTPException(422, f"{key} cannot be null")

    if "schedule" in values and values["schedule"] != obj.schedule:
        obj.last_scheduled_at = None
    if "projects" in values:
        await register_projects(db, values["projects"])
    before = {key: getattr(obj, key) for key in values}
    for key, value in values.items():
        setattr(obj, key, value)
    await audit(db, "asset.updated", "asset", asset_id, resource_name=obj.hostname,
                details={"changes": changed(before, values)})

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)


@router.delete("/{asset_id}", status_code=204, dependencies=[Depends(require_permission("assets:manage"))])
async def delete_asset(
    asset_id: int,
    db: AsyncSession = Depends(get_session),
):
    await lock_catalogue(db)
    # The worker locks a scan row before updating its asset. Match that
    # order so deleting an asset can also remove queued or running scans.
    await db.execute(select(Scan.id).where(
        Scan.asset_id == asset_id, Scan.status.in_(("QUEUED", "RUNNING")),
    ).order_by(Scan.id).with_for_update())
    obj = await db.get(Asset, asset_id, with_for_update=True)
    if obj is None:
        raise HTTPException(404, "Asset not found")
    await db.delete(obj)
    await audit(db, "asset.deleted", "asset", asset_id)
    await db.commit()



@router.post(
    "/{asset_id}/scan",
    response_model=ScanCreateOut,
    status_code=202,
    dependencies=[Depends(require_permission("scans:manage"))],
)
async def manual_scan(
    asset_id: int,
):
    try:
        scan_id = await create_scan(asset_id)
    except AssetNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Asset not found") from exc
    except ActiveScanError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return ScanCreateOut(
        asset_id=asset_id,
        scan_id=scan_id,
        status="QUEUED",
    )


@router.post(
    "/{asset_id}/enable",
    response_model=AssetOut,
    dependencies=[Depends(require_permission("assets:manage")), Depends(require_permission("scans:manage"))],
)
async def set_enabled(
    asset_id: int,
    db: AsyncSession = Depends(get_session),
):
    obj = await db.get(Asset, asset_id)

    if not obj:
        raise HTTPException(
            status_code=404,
            detail="Asset not found",
        )

    before = obj.enabled
    if obj.platform == "imported":
        raise HTTPException(409, "Imported devices cannot be scheduled")
    obj.enabled = True
    await audit(db, "asset.enabled", "asset", asset_id, details={"changes": changed({"enabled": before}, {"enabled": True})})

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)


@router.post(
    "/{asset_id}/disable",
    response_model=AssetOut,
    dependencies=[Depends(require_permission("assets:manage")), Depends(require_permission("scans:manage"))],
)
async def set_disabled(
    asset_id: int,
    db: AsyncSession = Depends(get_session),
):
    obj = await db.get(Asset, asset_id)

    if not obj:
        raise HTTPException(
            status_code=404,
            detail="Asset not found",
        )

    before = obj.enabled
    obj.enabled = False
    await audit(db, "asset.disabled", "asset", asset_id, details={"changes": changed({"enabled": before}, {"enabled": False})})

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)
