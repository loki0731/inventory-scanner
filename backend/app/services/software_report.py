"""Software reports with a shared ordered column selection for all formats."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal
from unicodedata import normalize
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field, field_validator

ReportFormat = Literal["xlsx", "docx", "pdf"]
ReportColumn = Literal[
    "asset_hostname", "asset_ip", "asset_segment", "name", "version", "vendor", "architecture", "group", "sources", "observations",
    "field_sources", "package", "installation_date", "installed_size_bytes", "first_seen", "last_seen", "status",
]

COLUMNS: dict[ReportColumn, tuple[str, float]] = {
    "asset_hostname": ("Asset", 1.65),
    "asset_ip": ("IP address", 1.3),
    "asset_segment": ("Network segment", 1.15),
    "name": ("Software", 2.4),
    "version": ("Installed version", 1.35),
    "vendor": ("Vendor", 1.7),
    "architecture": ("Architecture", 0.9),
    "group": ("Software group", 1.1),
    "sources": ("Sources", 1.2),
    "observations": ("Source observations", 3.4),
    "field_sources": ("Field provenance", 2.8),
    "package": ("Package identifier", 2.0),
    "installation_date": ("Installed on", 1.0),
    "installed_size_bytes": ("Size (bytes)", 1.0),
    "first_seen": ("First seen", 1.45),
    "last_seen": ("Last seen", 1.45),
    "status": ("Observation status", 1.1),
}
MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
_INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_FONTS = Path("/usr/share/fonts/truetype/dejavu")


class ReportSelection(BaseModel):
    format: ReportFormat
    group: Literal["applications", "other", "all"] = "applications"
    columns: list[ReportColumn] = Field(min_length=1, max_length=len(COLUMNS))
    include_stale: bool = True

    @field_validator("columns")
    @classmethod
    def validate_columns(cls, columns: list[ReportColumn]) -> list[ReportColumn]:
        if len(columns) != len(set(columns)):
            raise ValueError("Select each column once")
        return columns


class FleetReportSelection(ReportSelection):
    query: str = Field(min_length=1, max_length=200)

    @field_validator("query", mode="before")
    @classmethod
    def trim_query(cls, value):
        return value.strip() if isinstance(value, str) else value


@dataclass
class SoftwareReport:
    title: str
    headers: list[str]
    widths: list[float]
    rows: list[list[str | int | date | datetime | None]]
    sheet: str = "Software"
    sections: list["SoftwareReport"] = field(default_factory=list)
    metadata: list[tuple[str, str | int]] = field(default_factory=list)


def _report_tables(report):
    if report.metadata:
        yield SoftwareReport("Summary", ["Field", "Value"], [1, 3], [list(item) for item in report.metadata], "Summary")
    yield report
    yield from report.sections


def _text(value: object) -> str:
    return _INVALID_TEXT.sub("", str(value)) if value is not None else ""


def _observation_lines(item: dict, parent: dict | None = None):
    parent = parent or {}
    source = item.get("source") or parent.get("source")
    name = item.get("raw_name") or item.get("name") or parent.get("name")
    version = item.get("raw_version") or item.get("version") or parent.get("version")
    evidence = item.get("evidence") or {}
    path = (evidence.get("install_location") or evidence.get("binary_path")
            or (evidence.get("path") if source == "filesystem" else None) or parent.get("path"))
    if item.get("observations"):
        identity = {"name": name, "version": version, "source": source, "path": path}
        for entry in item["observations"]:
            yield from _observation_lines(entry, identity)
    else:
        yield " · ".join(_text(part) for part in (source, name, version, path) if part)


def _values(item: dict, other: bool, columns: list[ReportColumn], asset: dict[str, str]):
    for column in columns:
        if column in asset:
            yield _text(asset[column])
        elif column == "group":
            yield "Other software" if other else "Applications"
        elif column == "sources":
            yield ", ".join(item.get("sources") or ([item["source"]] if item.get("source") else []))
        elif column == "observations":
            yield "\n".join(dict.fromkeys(_observation_lines(item)))
        elif column == "field_sources":
            yield "\n".join(
                f'{COLUMNS.get(field, (field, 0))[0]}: {_text(detail.get("source"))} · {_text(detail.get("reason"))}'
                for field, detail in (item.get("field_sources") or {}).items()
            )
        elif column == "package":
            yield _text(item.get("purl") or item.get("source_package") or item.get("package_source"))
        elif column == "status":
            yield {"PRESENT": "Present", "STALE": "Stale", "UNKNOWN": "Unknown"}.get(item.get("observation_status"), "Unknown")
        elif column == "installed_size_bytes":
            size = item.get(column)
            yield size if type(size) is int else None
        else:
            yield _text(item.get(column))


def search_terms(query: str) -> tuple[str, ...]:
    return tuple(normalize("NFKC", query).casefold().split())


def _search_values(item: dict):
    yield from (str(item[key]) for key in ("name", "raw_name", "vendor", "source_package", "purl") if item.get(key))
    for observation in item.get("observations") or []:
        yield from _search_values(observation)


def report_rows(software: list[dict], selection: ReportSelection, asset: dict[str, str], terms: tuple[str, ...] = ()):
    for item in software:
        other = bool(item.get("other_software_reason"))
        if selection.group != "all" and other != (selection.group == "other"):
            continue
        if not selection.include_stale and item.get("observation_status") == "STALE":
            continue
        if terms:
            indexed = normalize("NFKC", " ".join(_search_values(item))).casefold()
            if not all(term in indexed for term in terms):
                continue
        yield list(_values(item, other, selection.columns, asset))


def report_table(title: str, selection: ReportSelection, rows: list[list[str | int | None]]) -> SoftwareReport:
    return SoftwareReport(
        title=_text(title),
        headers=[COLUMNS[key][0] for key in selection.columns],
        widths=[COLUMNS[key][1] for key in selection.columns],
        rows=rows,
    )


def make_report(hostname: str, address: str, software: list[dict], selection: ReportSelection) -> SoftwareReport:
    asset = {"asset_hostname": hostname, "asset_ip": address}
    return report_table(f"{hostname} · {address}", selection, list(report_rows(software, selection, asset)))


def render_report(report: SoftwareReport, format: ReportFormat) -> bytes:
    writers = {"xlsx": _write_excel, "docx": _write_word, "pdf": _write_pdf}
    output = BytesIO()
    writers[format](output, report)
    return output.getvalue()


def _write_excel(output: BytesIO, report: SoftwareReport) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.properties.title = report.title
    book.remove(book.active)
    for report in _report_tables(report):
        sheet = book.create_sheet(report.sheet)
        sheet.append(report.headers)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24374A")
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for index, row in enumerate(report.rows, start=2):
            for column, value in enumerate(row, start=1):
                cell = sheet.cell(index, column)
                if isinstance(value, str):
                    # Write inventory names and versions as text even if they look
                    # like spreadsheet formulas or numbers.
                    cell.value = value
                    cell.data_type = "s"
                elif isinstance(value, datetime):
                    cell.value = value.replace(tzinfo=None)
                    cell.number_format = "yyyy-mm-dd hh:mm:ss"
                elif isinstance(value, date):
                    cell.value = value
                    cell.number_format = "yyyy-mm-dd"
                else:
                    cell.value = value
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        for i, width in enumerate(report.widths, start=1):
            sheet.column_dimensions[get_column_letter(i)].width = 13 * width + 5
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    book.save(output)


def _write_word(output: BytesIO, report: SoftwareReport) -> None:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.oxml import OxmlElement
    from docx.shared import Mm, Pt

    doc = Document()
    doc.core_properties.title = report.title
    doc.styles["Normal"].font.size = Pt(9)
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    wide = max(len(table.headers) for table in _report_tables(report)) > 8
    section.page_width = Mm(420 if wide else 297)
    section.page_height = Mm(297 if wide else 210)
    section.left_margin = section.right_margin = Mm(12)
    doc.add_heading(report.title, level=1)
    for table_report in _report_tables(report):
        if report.metadata or table_report is not report:
            doc.add_heading(table_report.sheet, level=2)
        if not table_report.rows:
            doc.add_paragraph("No matching software")
        table = doc.add_table(rows=1, cols=len(table_report.headers))
        table.style = "Table Grid"
        table.autofit = False
        available = section.page_width - section.left_margin - section.right_margin
        for column, weight in zip(table.columns, table_report.widths):
            column.width = int(available * weight / sum(table_report.widths))
        header = table.rows[0]
        header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, label in zip(header.cells, table_report.headers):
            cell.paragraphs[0].add_run(label).bold = True
        for values in table_report.rows:
            cells = table.add_row().cells
            for cell, value, column in zip(cells, values, table.columns):
                cell.width = column.width
                cell.text = _text(value)
    doc.save(output)


@lru_cache(maxsize=1)
def _load_pdf_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    pdfmetrics.registerFont(TTFont("KageRegular", str(_FONTS / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("KageBold", str(_FONTS / "DejaVuSans-Bold.ttf")))


def _write_pdf(output: BytesIO, report: SoftwareReport) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    _load_pdf_fonts()
    page = SimpleDocTemplate(
        output, title=report.title, pagesize=landscape(A3 if max(len(table.headers) for table in _report_tables(report)) > 8 else A4),
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24,
    )
    body = ParagraphStyle("ReportCell", fontName="KageRegular", fontSize=8, leading=10, splitLongWords=True)
    heading = ParagraphStyle("ReportHeading", parent=body, fontName="KageBold", fontSize=14, leading=18)
    header = ParagraphStyle("ReportHeader", parent=body, fontName="KageBold", textColor=colors.white)

    def paragraph(value, style):
        return Paragraph(escape(_text(value)).replace("\n", "<br/>"), style)

    entries = [paragraph(report.title, heading), Spacer(1, 10)]
    for table_report in _report_tables(report):
        if report.metadata or table_report is not report:
            entries.extend([Spacer(1, 10), paragraph(table_report.sheet, heading)])
        if not table_report.rows:
            entries.append(paragraph("No matching software", body))
        data = [[paragraph(label, header) for label in table_report.headers]]
        data.extend([paragraph(value, body) for value in row] for row in table_report.rows)
        widths = [(page.width - 12) * weight / sum(table_report.widths) for weight in table_report.widths]
        table = LongTable(data, colWidths=widths, repeatRows=1, splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#24374a")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#edf2f7")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cfd8e3")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        entries.append(table)
    page.build(entries)
