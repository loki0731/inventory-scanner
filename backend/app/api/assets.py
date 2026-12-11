from ipaddress import ip_address, ip_network
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert

from app.core.auth import require_api_token
from app.db.database import get_session
from app.db.models import Asset, Credential, Project, Scan, utcnow
from app.schemas import (
    AssetCreate,
    AssetOut,
    AssetUpdate,
    BulkScanCreate,
    Page,
    ProjectCreate,
    ScanCreateOut,
)
from app.services.audit import audit
from app.services.scan_queue import ActiveScanError, AssetNotFoundError, create_scan, enqueue_scan


router = APIRouter(
    prefix="/api/v1/assets",
    dependencies=[Depends(require_api_token)],
)


@router.get("", response_model=Page[AssetOut])
async def list_assets(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    q: Annotated[str, Query(max_length=255)] = "",
    db: AsyncSession = Depends(get_session),
    project: Annotated[str | None, Query(max_length=100)] = None,
    scheduled: bool = False,
):
    query = select(Asset).where(Asset.pending_discovery.is_(False))
    if project == "":
        query = query.where(func.json_array_length(Asset.projects) == 0)
    elif project is not None:
        label = func.json_array_elements_text(Asset.projects).column_valued(joins_implicitly=True)
        query = query.where(select(1).where(label == project).exists())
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
              (Asset.hostname, Asset.fqdn, Asset.ip_address, Asset.platform, Asset.description)),
            *(select(1).where(label.ilike(pattern, escape="/")).exists() for label in labels),
        ))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    result = await db.execute(query.order_by(Asset.id).limit(limit).offset(offset))

    rows = result.scalars().all()

    return Page[AssetOut](
        items=[
            AssetOut.model_validate(asset)
            for asset in rows
        ],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get("/projects")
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
    if names:
        await db.execute(insert(Project).values([{"name": name} for name in sorted(set(names))])
                         .on_conflict_do_nothing())


@router.post("/projects", status_code=201)
async def create_project(data: ProjectCreate, db: AsyncSession = Depends(get_session)):
    await register_projects(db, [data.name])
    await db.commit()
    return {"name": data.name}


@router.post("", response_model=AssetOut, status_code=201)
async def create_asset(
    data: AssetCreate,
    db: AsyncSession = Depends(get_session),
):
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

    await db.execute(text("SELECT pg_advisory_xact_lock(83721601)"))
    values = data.model_dump()

    values["ip_address"] = str(data.ip_address)

    await register_projects(db, data.projects)
    obj = Asset(**values)

    db.add(obj)

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)


MAX_BULK_TARGETS = 4096


def parse_targets(value: str) -> list[str]:
    addresses: dict[str, None] = {}
    tokens = value.split()
    if not tokens:
        raise ValueError("Enter at least one IP address or CIDR")
    for token in tokens:
        try:
            if "/" in token:
                network = ip_network(token, strict=False)
                if network.num_addresses > MAX_BULK_TARGETS + 2:
                    raise ValueError(f"Network exceeds {MAX_BULK_TARGETS} hosts")
                targets = network.hosts()
            else:
                targets = (ip_address(token),)
        except ValueError as exc:
            raise ValueError(f"{token}: {exc}") from exc
        for address in targets:
            addresses[str(address)] = None
            if len(addresses) > MAX_BULK_TARGETS:
                raise ValueError(f"At most {MAX_BULK_TARGETS} distinct hosts per request")
    return list(addresses)


@router.post("/bulk-scan", status_code=202)
async def bulk_scan(data: BulkScanCreate, db: AsyncSession = Depends(get_session)):
    try:
        targets = parse_targets(data.targets)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    result = await queue_bulk_targets(db, data, targets)
    await db.commit()
    return result


async def validate_bulk_credential(db: AsyncSession, data: BulkScanCreate) -> None:
    credential = await db.get(Credential, data.credential_id, with_for_update={"read": True})
    if credential is None:
        raise HTTPException(400, "Selected credential no longer exists. Choose a replacement.")
    if (credential.type == "winrm_password") != (data.platform == "windows"):
        raise HTTPException(400, "Credential must match the selected platform")


async def queue_bulk_targets(
    db: AsyncSession, data: BulkScanCreate, targets: list[str], *, task_credential: bool = False,
) -> dict:
    await validate_bulk_credential(db, data)
    await db.execute(text("SELECT pg_advisory_xact_lock(83721601)"))
    existing = (await db.scalars(
        select(Asset).where(Asset.ip_address.in_(targets)).order_by(Asset.id).with_for_update()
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
                          projects=list(dict.fromkeys(data.projects)), tags=list(dict.fromkeys(data.tags)))
            db.add(asset)
            await db.flush()
        elif asset.platform != data.platform or (not task_credential and asset.credential_id != data.credential_id):
            skipped.append({"ip_address": address, "reason": "Asset has a different platform or credential"})
            continue
        else:
            projects = list(dict.fromkeys([*asset.projects, *data.projects]))
            tags = list(dict.fromkeys([*asset.tags, *data.tags]))
            if len(projects) > 50 or len(tags) > 50:
                skipped.append({"ip_address": address, "reason": "Asset exceeds its project or tag limit"})
                continue
            if projects != asset.projects or tags != asset.tags:
                asset.projects = projects
                asset.tags = tags
                asset.inventory_updated_at = utcnow()
        active = await db.scalar(select(Scan.id).where(
            Scan.asset_id == asset.id, Scan.status.in_(("QUEUED", "RUNNING")),
        ))
        if active is not None:
            skipped.append({"ip_address": address, "reason": "Asset already has an active scan"})
            continue
        try:
            scan_id = await enqueue_scan(db, asset.id)
        except ActiveScanError:
            skipped.append({"ip_address": address, "reason": "Asset already has an active scan"})
        else:
            queued.append({"asset_id": asset.id, "scan_id": scan_id, "ip_address": address})

    return {"queued": queued, "skipped": skipped}


@router.get("/{asset_id}", response_model=AssetOut)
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

    return AssetOut.model_validate(obj)


@router.put("/{asset_id}", response_model=AssetOut)
async def update_asset(
    asset_id: int,
    data: AssetUpdate,
    db: AsyncSession = Depends(get_session),
):
    if "ip_address" in data.model_fields_set:
        await db.execute(text("SELECT pg_advisory_xact_lock(83721601)"))
    obj = await db.get(Asset, asset_id, with_for_update=True)

    if not obj:
        raise HTTPException(
            status_code=404,
            detail="Asset not found",
        )

    values = data.model_dump(exclude_unset=True)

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
    for key, value in values.items():
        setattr(obj, key, value)

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)


@router.delete("/{asset_id}", status_code=204)
async def delete_asset(
    asset_id: int,
    db: AsyncSession = Depends(get_session),
):
    obj = await db.get(Asset, asset_id, with_for_update=True)
    if obj is None:
        raise HTTPException(404, "Asset not found")
    active = await db.scalar(select(Scan.id).where(
        Scan.asset_id == asset_id, Scan.status.in_(("QUEUED", "RUNNING")),
    ).limit(1))
    if active is not None:
        raise HTTPException(409, "Cancel active scans before deleting this asset")
    await db.delete(obj)
    await audit(db, "asset.deleted", "asset", asset_id)
    await db.commit()



@router.post(
    "/{asset_id}/scan",
    response_model=ScanCreateOut,
    status_code=202,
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

    obj.enabled = True

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)


@router.post(
    "/{asset_id}/disable",
    response_model=AssetOut,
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

    obj.enabled = False

    obj.inventory_updated_at = utcnow()
    await db.commit()
    await db.refresh(obj)

    return AssetOut.model_validate(obj)