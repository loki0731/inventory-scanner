"""Report metadata, paginated preview, and export through the existing renderers."""
from hashlib import sha256
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Text, cast, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import bind_context
from app.core.auth import Principal, current_principal, require_permission
from app.db.database import get_session
from app.db.models import Asset, Project, utcnow
from app.db.report_models import ReportArtifact, ReportExport, ReportTemplate
from app.db.software_registry import groups
from app.services.report_engine import build_dataset, json_text_items
from app.services.report_fields import Config, DEFAULTS, FIELDS, SOURCES, ReportConfig, available_column, filter_domains
from app.services.software_registry_query import inventory_base, text_match
from app.services.report_output import consistent_dataset, dataset_row, identifier_columns, report_response, validate_export_configuration
from app.services.audit import audit, changed
from app.services.report_jobs import ACTIVE, actor_key, execute_export, public_job, record_export
from pydantic import Field


router = APIRouter(
    prefix="/api/v1/exports/reports", tags=["Report builder"],
    dependencies=[Depends(require_permission("inventory:read")), Depends(require_permission("exports:read"))],
)


def validate_report_access(source, principal):
    if source == "audit_log" and not principal.allows("audit:read"):
        raise HTTPException(403, "Audit read permission is required")


@router.get("/fields")
async def report_fields(principal: Principal = Depends(current_principal)):
    return {
        "sources": {key: {"label": label, "layouts": {
            layout: {"columns": [field_id for field_id, field in FIELDS.items()
                                if field_id != "asset.last_seen" and available_column(key, layout, field_id, field)],
                     "default_columns": DEFAULTS.get(key, DEFAULTS.get(layout, []))}
            for layout in layouts
        }, "filters": [field_id for field_id, field in FIELDS.items()
                        if field_id != "asset.last_seen" and field.filter_domain in filter_domains(key)
                        and not (key == "software_changes" and field.filter_domain == "software" and
                                 field.key in {"path", "installed_on", "status", "is_present", "freshness", "first_seen", "last_seen"})]}
                    for key, (label, layouts) in SOURCES.items() if key != "audit_log" or principal.allows("audit:read")},
        "fields": {key: field.metadata(key) for key, field in FIELDS.items()},
    }


Lookup = Literal["assets", "projects", "asset_groups", "vendors", "products", "software_groups"]


@router.get("/options/{kind}")
async def options(kind: Lookup, db: AsyncSession = Depends(get_session), q: str = Query("", max_length=255),
                  offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=50),
                  value: list[str] = Query(default=[], max_length=50), vendor: list[str] = Query(default=[], max_length=100)):
    if kind == "assets":
        asset = Asset.__table__
        statement = select(cast(asset.c.id, Text).label("value"),
                           func.concat(asset.c.hostname, " · ", asset.c.ip_address).label("label")
                           ).where(asset.c.pending_discovery.is_(False))
    elif kind == "projects":
        statement = select(Project.name.label("value"), Project.name.label("label"))
    elif kind == "asset_groups":
        tag = json_text_items(cast(Asset.tags, JSONB))
        statement = select(tag.label("value"), tag.label("label")).select_from(Asset).where(
            Asset.pending_discovery.is_(False)).distinct()
    elif kind == "software_groups":
        statement = select(groups.c.name.label("value"), groups.c.name.label("label"), groups.c.id.label("id"))
    else:
        c = inventory_base().c
        if kind == "vendors":
            statement = select(c.vendor_id.label("value"), func.min(c.vendor).label("label")
                               ).where(c.vendor.is_not(None), c.status != "REMOVED").group_by(c.vendor_id)
        else:
            statement = select(c.product_id.label("value"), func.min(c.name).label("label"),
                               func.min(c.vendor).label("vendor")).where(c.status != "REMOVED").group_by(c.product_id)
            if vendor:
                statement = statement.where(c.vendor_id.in_(vendor))
    result = statement.subquery()
    query = select(result)
    if value:
        query = query.where(result.c.value.in_(value))
    if q.strip():
        query = query.where(text_match(result.c.label, "contains", q.strip()))
    entries = (await db.execute(query.order_by(func.lower(result.c.label), result.c.value)
                                .offset(offset).limit(limit + 1))).mappings().all()
    return {"items": list(entries[:limit]), "next_offset": offset + limit if len(entries) > limit else None}


@router.post("/preview")
async def preview(configuration: ReportConfig, db: AsyncSession = Depends(get_session),
                  offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=50),
                  principal: Principal = Depends(current_principal),
                  sort_column: int | None = Query(None, ge=0), direction: Literal["asc", "desc"] = "asc"):
    validate_report_access(configuration.data_source, principal)
    preview_order = (sort_column, direction) if sort_column is not None else None
    dataset, stats = await consistent_dataset(db, configuration, preview_order=preview_order)
    records = await db.execute(dataset.query.offset(offset).limit(limit))
    identifiers = identifier_columns(configuration)
    rows = [dataset_row(row, dataset.group_key, identifiers, offset + index if configuration.options.include_row_numbers else None)
            for index, row in enumerate(records, start=1)]
    headers = ["№", *dataset.headers] if configuration.options.include_row_numbers else dataset.headers
    return {"columns": headers, "rows": [values for values, _ in rows], "statistics": stats,
            "groups": [group for _, group in rows] if dataset.group_key else [], "offset": offset}




class TemplateInput(Config):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    visibility: Literal["personal", "shared"] = "personal"
    configuration: ReportConfig


def template_access(principal):
    visible = or_(ReportTemplate.actor == actor_key(principal), ReportTemplate.visibility == "shared")
    if principal.allows("audit:read"):
        return visible
    return visible & (ReportTemplate.configuration["data_source"].astext != "audit_log")


def may_edit(template, principal):
    return template.actor == actor_key(principal) or (
        template.visibility == "shared" and principal.allows("access:manage")
    )


def template_document(row, principal):
    return {key: getattr(row, key) for key in ("id", "name", "description", "visibility", "owner_id",
                                              "configuration", "created_at", "updated_at")} | {"editable": may_edit(row, principal)}


async def get_template(db, template_id, principal, lock=False):
    query = select(ReportTemplate).where(ReportTemplate.id == template_id, template_access(principal))
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "Report template not found")
    return row


async def validate_template(db, payload, principal):
    validate_report_access(payload.configuration.data_source, principal)
    if payload.visibility == "shared" and not principal.allows("access:manage"):
        raise HTTPException(403, "Sharing templates requires access management permission")
    try:
        # Validate the field expressions, operators, and asset scope without
        # fetching or rendering report rows.
        configuration = payload.configuration
        if configuration.layout == "matrix" and not configuration.matrix_products:
            configuration = configuration.model_copy(update={"layout": "by_installation"})
        await build_dataset(db, configuration)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def definition(payload):
    return {"name": payload.name, "description": payload.description, "visibility": payload.visibility,
            "configuration": payload.configuration.model_dump(mode="json")}


@router.get("/templates")
async def templates(db: AsyncSession = Depends(get_session), principal: Principal = Depends(current_principal),
                    offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    rows = (await db.scalars(select(ReportTemplate).where(template_access(principal))
                            .order_by(ReportTemplate.updated_at.desc(), ReportTemplate.id.desc())
                            .offset(offset).limit(limit + 1))).all()
    return {"items": [template_document(row, principal) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
            "can_share": principal.allows("access:manage")}


@router.post("/templates", status_code=201)
async def save_template(payload: TemplateInput, db: AsyncSession = Depends(get_session),
                        principal: Principal = Depends(current_principal)):
    await validate_template(db, payload, principal)
    row = ReportTemplate(**definition(payload), owner_id=principal.user_id, actor=actor_key(principal))
    db.add(row)
    await db.flush()
    await audit(db, "report_template.created", "report_template", row.id, resource_name=row.name)
    await db.commit()
    await db.refresh(row)
    return template_document(row, principal)


@router.post("/templates/import")
async def import_template(payload: TemplateInput, db: AsyncSession = Depends(get_session),
                          principal: Principal = Depends(current_principal)):
    if payload.visibility != "personal":
        raise HTTPException(422, "Import creates a personal template")
    await validate_template(db, payload, principal)
    values = definition(payload)
    digest = sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    actor = actor_key(principal)
    new_id = await db.scalar(insert(ReportTemplate).values(
        **values, owner_id=principal.user_id, actor=actor, import_key=digest
    ).on_conflict_do_nothing(constraint="uq_report_template_import").returning(ReportTemplate.id))
    row = await db.scalar(select(ReportTemplate).where(ReportTemplate.actor == actor, ReportTemplate.import_key == digest))
    if new_id is not None:
        await audit(db, "report_template.imported", "report_template", new_id, resource_name=row.name)
    await db.commit()
    return {"imported": new_id is not None, "template": template_document(row, principal)}


@router.get("/templates/{template_id}")
async def read_template(template_id: int, db: AsyncSession = Depends(get_session), principal: Principal = Depends(current_principal)):
    return template_document(await get_template(db, template_id, principal), principal)


@router.put("/templates/{template_id}")
async def update_template(template_id: int, payload: TemplateInput, db: AsyncSession = Depends(get_session),
                          principal: Principal = Depends(current_principal)):
    row = await get_template(db, template_id, principal, lock=True)
    if not may_edit(row, principal):
        raise HTTPException(403, "You cannot edit this template")
    await validate_template(db, payload, principal)
    before = {"name": row.name, "visibility": row.visibility}
    for key, value in definition(payload).items():
        setattr(row, key, value)
    await audit(db, "report_template.updated", "report_template", row.id, resource_name=row.name,
                details={"changes": changed(before, {"name": row.name, "visibility": row.visibility})})
    await db.commit()
    await db.refresh(row)
    return template_document(row, principal)


@router.post("/templates/{template_id}/copy", status_code=201)
async def copy_template(template_id: int, db: AsyncSession = Depends(get_session), principal: Principal = Depends(current_principal)):
    row = await get_template(db, template_id, principal)
    copy = ReportTemplate(name=row.name[:113] + " (copy)", description=row.description, visibility="personal",
                          configuration=row.configuration, owner_id=principal.user_id, actor=actor_key(principal))
    db.add(copy)
    await db.flush()
    await audit(db, "report_template.copied", "report_template", copy.id, resource_name=copy.name)
    await db.commit()
    await db.refresh(copy)
    return template_document(copy, principal)


@router.delete("/templates/{template_id}", status_code=204)
async def delete_template(template_id: int, db: AsyncSession = Depends(get_session),
                          principal: Principal = Depends(current_principal)):
    row = await get_template(db, template_id, principal, lock=True)
    if not may_edit(row, principal):
        raise HTTPException(403, "You cannot delete this template")
    await audit(db, "report_template.deleted", "report_template", row.id, resource_name=row.name)
    await db.delete(row)
    await db.commit()


async def own_export(db, export_id, principal):
    row = await db.scalar(select(ReportExport).where(ReportExport.id == export_id, ReportExport.actor == actor_key(principal)))
    if row is None:
        raise HTTPException(404, "Report export not found")
    validate_report_access(row.configuration["data_source"], principal)
    return row


async def enqueue_report(db, configuration, principal):
    validate_report_access(configuration.data_source, principal)
    validate_export_configuration(configuration)
    try:
        await build_dataset(db, configuration)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    await db.execute(text("SELECT pg_advisory_xact_lock(719454434, :owner)"), {"owner": principal.user_id or 0})
    count = await db.scalar(select(func.count()).select_from(ReportExport).where(
        ReportExport.actor == actor_key(principal), ReportExport.status.in_(ACTIVE)
    ))
    if count >= 5:
        raise HTTPException(429, "Wait for an active report or cancel it before starting another")
    return public_job(await record_export(db, configuration, principal, queued=True))


@router.post("/download")
async def download(configuration: ReportConfig, db: AsyncSession = Depends(get_session),
                   principal: Principal = Depends(current_principal)):
    validate_report_access(configuration.data_source, principal)
    validate_export_configuration(configuration)
    job = await record_export(db, configuration, principal, queued=False)
    job_id, created, correlation_id = job.id, job.created_at, job.correlation_id
    content = await execute_export(db, job)
    totals = (await db.execute(select(ReportExport.rows, ReportExport.assets).where(ReportExport.id == job_id))).one()
    with bind_context(correlation_id=correlation_id):
        await audit(db, "report.downloaded", "report_export", job_id, details={
            "format": configuration.format, "data_source": configuration.data_source,
            "rows": totals.rows, "assets": totals.assets,
        })
    await db.commit()
    return report_response(content, configuration, created)


@router.post("/exports", status_code=202)
async def enqueue(configuration: ReportConfig, db: AsyncSession = Depends(get_session),
                  principal: Principal = Depends(current_principal)):
    return await enqueue_report(db, configuration, principal)


@router.get("/exports")
async def exports(db: AsyncSession = Depends(get_session), principal: Principal = Depends(current_principal),
                  offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    query = select(ReportExport).where(ReportExport.actor == actor_key(principal))
    if not principal.allows("audit:read"):
        query = query.where(ReportExport.configuration["data_source"].astext != "audit_log")
    rows = (await db.scalars(query.order_by(ReportExport.id.desc()).offset(offset).limit(limit + 1))).all()
    return {"items": [public_job(row) for row in rows[:limit]], "next_offset": offset + limit if len(rows) > limit else None}


@router.get("/exports/{export_id}")
async def export_detail(export_id: int, db: AsyncSession = Depends(get_session),
                        principal: Principal = Depends(current_principal)):
    job = await own_export(db, export_id, principal)
    return {**public_job(job), "configuration": job.configuration}


@router.post("/exports/{export_id}/repeat", status_code=202)
async def repeat_export(export_id: int, db: AsyncSession = Depends(get_session),
                        principal: Principal = Depends(current_principal)):
    job = await own_export(db, export_id, principal)
    return await enqueue_report(db, ReportConfig.model_validate(job.configuration), principal)


@router.post("/exports/{export_id}/cancel", status_code=204)
async def cancel_export(export_id: int, db: AsyncSession = Depends(get_session),
                        principal: Principal = Depends(current_principal)):
    job = await own_export(db, export_id, principal)
    result = await db.execute(update(ReportExport).where(
        ReportExport.id == export_id, ReportExport.status.in_(ACTIVE),
    ).values(status="Cancelled", finished_at=utcnow()))
    if not result.rowcount:
        raise HTTPException(409, "Export is no longer active")
    with bind_context(correlation_id=job.correlation_id):
        await audit(db, "report.cancelled", "report_export", export_id, details={
            "format": job.configuration["format"], "data_source": job.configuration["data_source"],
        })
    await db.commit()


@router.get("/exports/{export_id}/file")
async def artifact(export_id: int, db: AsyncSession = Depends(get_session), principal: Principal = Depends(current_principal)):
    job = await own_export(db, export_id, principal)
    if job.status != "Completed" or not job.expires_at or job.expires_at <= utcnow():
        raise HTTPException(404, "Report file is unavailable. Run the report again.")
    content = await db.scalar(select(ReportArtifact.content).where(ReportArtifact.export_id == export_id))
    if content is None:
        raise HTTPException(404, "Report file is unavailable. Run the report again.")
    with bind_context(correlation_id=job.correlation_id):
        await audit(db, "report.downloaded", "report_export", job.id, details={
            "format": job.configuration["format"], "data_source": job.configuration["data_source"],
            "rows": job.rows, "assets": job.assets,
        })
    await db.commit()
    return report_response(content, ReportConfig.model_validate(job.configuration), job.created_at)


@router.delete("/exports/{export_id}/file", status_code=204)
async def delete_artifact(export_id: int, db: AsyncSession = Depends(get_session),
                          principal: Principal = Depends(current_principal)):
    job = await own_export(db, export_id, principal)
    if job.status != "Completed" or job.expires_at is None:
        raise HTTPException(404, "Report file is unavailable")
    await db.execute(delete(ReportArtifact).where(ReportArtifact.export_id == export_id))
    job.expires_at = None
    await db.commit()
