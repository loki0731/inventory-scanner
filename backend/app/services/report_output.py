"""Materialize the same query for preview, direct export and queued jobs."""
import asyncio
import json
import pickle
from contextlib import ExitStack
from tempfile import TemporaryFile
from urllib.parse import quote

from fastapi import HTTPException, Response
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.db.models import utcnow
from app.services.report_engine import build_dataset, dataset_stats
from app.services.report_fields import FIELDS, SOURCES
from app.services.software_report import MEDIA_TYPES, ReportStyle, SoftwareReport, render_report


render_slots = asyncio.Semaphore(1)


def validate_export_configuration(configuration):
    if configuration.layout == "matrix" and not configuration.matrix_products:
        raise HTTPException(422, "Select products for the software matrix")
    if configuration.format != "xlsx" and (
        len(configuration.columns) + len(configuration.matrix_products if configuration.layout == "matrix" else [])
        + configuration.options.include_row_numbers > 60
    ):
        raise HTTPException(422, "Choose at most 60 columns for Word and PDF, including matrix columns and numbering")


async def consistent_dataset(db, configuration):
    validate_export_configuration(configuration)
    await db.rollback()
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    await db.execute(text("SET LOCAL statement_timeout = '90s'"))
    try:
        dataset = await build_dataset(db, configuration)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return dataset, await dataset_stats(db, dataset)


def cell_value(value):
    if isinstance(value, list):
        return "; ".join(str(entry) for entry in value if entry is not None)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return value


def dataset_row(record, grouped, identifiers, row_number=None):
    raw = list(record)
    group = raw.pop() if grouped else None
    for index in identifiers:
        if raw[index] is not None:
            raw[index] = str(raw[index])
    values = [cell_value(value) for value in raw]
    return (values if row_number is None else [row_number, *values]), (str(cell_value(group)) if group is not None else "Unknown")


def identifier_columns(configuration):
    return [index for index, column in enumerate(configuration.columns) if column.field == "asset.id"]


class SpoolRows:
    """Replay trusted, internally serialized cells without retaining them in memory."""
    def __init__(self, stream):
        self.stream = stream
        self.count = 0

    def append(self, value):
        pickle.dump(value, self.stream, protocol=5)
        self.count += 1

    def __len__(self):
        return self.count

    def __iter__(self):
        self.stream.seek(0)
        for _ in range(self.count):
            yield pickle.load(self.stream)


async def generate_document(db, configuration, progress=None):
    dataset, stats = await consistent_dataset(db, configuration)
    if progress:
        await progress(stats, 0)
    if stats["rows"] > (1_048_575 if configuration.format == "xlsx" else 25_000):
        raise HTTPException(413, "Report exceeds the row limit for this format. Narrow the scope or use Excel.")
    if configuration.format != "xlsx" and stats["rows"] * len(dataset.headers) > 250_000:
        raise HTTPException(413, "Report exceeds the document cell limit. Choose fewer columns or use Excel.")
    options = configuration.options
    widths = [item.width or FIELDS[item.field].width for item in configuration.columns]
    widths.extend([1.5] * (len(dataset.headers) - len(widths)))
    alignments = [item.alignment for item in configuration.columns] + ["left"] * (len(dataset.headers) - len(configuration.columns))
    wraps = [options.wrap if item.wrap is None else item.wrap for item in configuration.columns]
    wraps.extend([options.wrap] * (len(dataset.headers) - len(wraps)))
    headers = dataset.headers
    if options.include_row_numbers:
        headers, widths, alignments, wraps = ["№", *headers], [0.65, *widths], ["right", *alignments], [False, *wraps]
    metadata = []
    now = utcnow()
    if options.include_date:
        metadata.append(("Generated (UTC)", now.isoformat(timespec="seconds")))
    if options.include_scope:
        metadata.extend([("Data source", SOURCES[configuration.data_source][0]), ("Asset scope", json.dumps(
            configuration.scope.model_dump(exclude_defaults=True) or {"type": "all_assets"}, ensure_ascii=False
        ))])
    if options.include_summary:
        metadata.extend((key.title(), value) for key, value in stats.items())
    if options.include_filters and configuration.audit_query:
        metadata.append(("Audit filters", json.dumps(configuration.audit_query.model_dump(
            mode="json", exclude_defaults=True, exclude_none=True), ensure_ascii=False)))
    if options.include_filters and configuration.filters.conditions:
        metadata.append(("Filters", json.dumps(configuration.filters.model_dump(exclude_none=True), ensure_ascii=False)))
    style = ReportStyle(page_size=options.page_size, orientation=options.orientation, font_size=options.font_size,
                        wrap=options.wrap, repeat_header=options.repeat_table_header, cover=options.cover_page,
                        auto_width=options.auto_width, auto_filter=options.auto_filter, freeze_header=options.freeze_header, page_numbers=options.page_numbers)
    report = SoftwareReport(configuration.title, headers, widths, [], sheet="Report", metadata=metadata,
                            style=style, alignments=alignments, wraps=wraps)
    with ExitStack() as stack:
        spool_budget = settings.inventory_export_max_bytes
        if configuration.format == "xlsx":
            report.rows = SpoolRows(stack.enter_context(TemporaryFile()))
            report.group_names = SpoolRows(stack.enter_context(TemporaryFile()))
            spool_budget *= 4
        estimated_bytes = 0
        identifiers = identifier_columns(configuration)
        records = await db.stream(dataset.query.execution_options(yield_per=500))
        try:
            async for record in records:
                values, group = dataset_row(record, dataset.group_key, identifiers,
                                            len(report.rows) + 1 if options.include_row_numbers else None)
                estimated_bytes += 24 * len(values) + sum(len(str(value).encode()) for value in values if value is not None)
                if progress and len(report.rows) and len(report.rows) % 5000 == 0:
                    await progress(stats, len(report.rows))
                if estimated_bytes > spool_budget:
                    raise HTTPException(413, "Report exceeds the export size limit. Narrow the scope or choose fewer columns.")
                report.rows.append(values)
                if dataset.group_key:
                    report.group_names.append(group)
        finally:
            await records.close()
        await db.rollback()
        if progress:
            await progress(stats, len(report.rows))
        try:
            async with render_slots:
                content = await run_in_threadpool(render_report, report, configuration.format)
        except ValueError as error:
            raise HTTPException(413, str(error)) from error
    if len(content) > settings.inventory_export_max_bytes:
        raise HTTPException(413, "Rendered file exceeds the export size limit.")
    return content, stats


def report_response(content, configuration, created_at):
    fallback = "inventory_report_" + str(created_at.date())
    response = Response(content, media_type=MEDIA_TYPES[configuration.format],
                        headers={"Cache-Control": "no-store",
                                 "Content-Disposition": f'attachment; filename="{fallback}.{configuration.format}"'})
    if configuration.filename:
        filename = configuration.filename.rsplit(".", 1)[0] if configuration.filename.lower().endswith(
            (".xlsx", ".docx", ".pdf")) else configuration.filename
        filename = "".join(ch for ch in filename if ch.isprintable() and ch not in '/\\:*?"<>|').strip(" .")
        if filename:
            suffix = configuration.format
            response.headers["Content-Disposition"] = (
                f'attachment; filename="{fallback}.{suffix}"; filename*=UTF-8\'\'{quote(filename + "." + suffix, safe="")}'
            )
    return response
