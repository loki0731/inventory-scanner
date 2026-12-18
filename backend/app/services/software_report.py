"""Software reports with a shared ordered column selection for all formats."""
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal
from unicodedata import normalize
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field, field_validator

from app.services.report_cover import COVER_LOGO, COVER_TITLE_COLOR, TABLE_HEADER_COLOR, add_word_cover, cover_background, cover_title, logo_width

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
    "first_seen": ("First inventory", 1.45),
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
class ReportStyle:
    page_size: str = "auto"
    orientation: str = "landscape"
    font_size: int | None = None
    wrap: bool = True
    repeat_header: bool = True
    cover: bool = False
    auto_width: bool = False
    auto_filter: bool = True
    freeze_header: bool = True
    page_numbers: bool = False
    include_summary: bool = True


@dataclass
class SoftwareReport:
    title: str
    headers: list[str]
    widths: list[float]
    rows: list[list[str | int | date | datetime | None]]
    sheet: str = "Software"
    sections: list["SoftwareReport"] = field(default_factory=list)
    metadata: list[tuple[str, str | int]] = field(default_factory=list)
    style: ReportStyle = field(default_factory=ReportStyle)
    alignments: list[str] = field(default_factory=list)
    wraps: list[bool] = field(default_factory=list)
    group_names: list[str] = field(default_factory=list)

    def alignment(self, index):
        return self.alignments[index] if self.alignments else "left"

    def wrap(self, index):
        return self.wraps[index] if self.wraps else self.style.wrap

    def grouped_rows(self):
        previous = None
        from itertools import repeat

        for row, name in zip(self.rows, self.group_names if self.group_names else repeat(None)):
            if name != previous:
                previous = name
                yield name, None
            yield None, row


def _report_tables(report):
    if report.metadata:
        label = "Summary" if report.style.include_summary else "Report details"
        yield SoftwareReport(label, ["Field", "Value"], [1, 3], [list(item) for item in report.metadata], label, style=report.style)
    yield report
    yield from report.sections



def _print_tables(report, usable_width_points):
    """Split wide tables across pages while retaining column and row order."""
    max_columns = max(1, int(usable_width_points // 50))
    for table in _report_tables(report):
        count = len(table.headers)
        for start in range(0, count, max_columns):
            end = min(start + max_columns, count)
            if count <= max_columns:
                yield table, False
                continue
            yield replace(
                table, sheet=f"{table.sheet} · Columns {start + 1}–{end} of {count}",
                headers=table.headers[start:end], widths=table.widths[start:end],
                rows=[row[start:end] for row in table.rows], alignments=table.alignments[start:end],
                wraps=table.wraps[start:end],
            ), start > 0


def _text(value: object) -> str:
    return _INVALID_TEXT.sub("", str(value)) if value is not None else ""


def _observation_lines(item: dict, parent: dict | None = None):
    parent = parent or {}
    source = item.get("source") or parent.get("source")
    name = item.get("raw_name") or item.get("name") or parent.get("name")
    version = item.get("raw_version") or item.get("version") or parent.get("version")
    evidence = item.get("evidence") or {}
    path = (evidence.get("install_location") or evidence.get("binary_path")
            or (evidence.get("path") if source in {"filesystem", "user_app"} else None) or parent.get("path"))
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
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook(write_only=True)
    book.properties.title = _text(report.title)
    for report in _report_tables(report):
        sheet = book.create_sheet(report.sheet)
        width = [13 * value + 5 for value in report.widths]
        if report.style.auto_width:
            width = [len(label) + 3 for label in report.headers]
            for row in report.rows:
                for index, value in enumerate(row):
                    width[index] = max(width[index], min(80, max(map(len, _text(value).splitlines()), default=0) + 2))
        for index, size in enumerate(width, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = min(size, 80)
        if report.style.freeze_header:
            sheet.freeze_panes = "A2"
        fonts = {
            "header": Font(bold=True, color="FFFFFF", sz=report.style.font_size),
            "group": Font(bold=True, sz=report.style.font_size),
            "body": Font(sz=report.style.font_size),
        }
        fills = {"header": PatternFill("solid", fgColor=TABLE_HEADER_COLOR), "group": PatternFill("solid", fgColor="F7EDF4")}
        aligns = [Alignment(horizontal=report.alignment(i), wrap_text=report.wrap(i), vertical="top")
                  for i in range(len(report.headers))]

        def cell(value, index, mode="body"):
            if isinstance(value, str):
                value = _text(value)
                if len(value.encode("utf-16-le")) // 2 > 32767:
                    raise ValueError("A report cell exceeds the Excel limit of 32,767 characters.")
                result = WriteOnlyCell(sheet, value)
                result.data_type = "s"
            else:
                result = WriteOnlyCell(sheet, value.replace(tzinfo=None) if isinstance(value, datetime) else value)
                if isinstance(value, date):
                    result.number_format = "yyyy-mm-dd hh:mm:ss" if isinstance(value, datetime) else "yyyy-mm-dd"
            result.font = fonts[mode]
            result.alignment = aligns[index] if mode == "body" else Alignment(wrap_text=True, vertical="center")
            if mode != "body":
                result.fill = fills[mode]
            return result

        sheet.append([cell(label, i, "header") for i, label in enumerate(report.headers)])
        row_number = 1
        for group, row in report.grouped_rows():
            row_number += 1
            if row_number > 1_048_576:
                raise ValueError("Report exceeds the Excel worksheet row limit, including group headings.")
            if group is not None:
                sheet.append([cell(group if i == 0 else None, i, "group") for i in range(len(report.headers))])
            else:
                sheet.append([cell(value, i) for i, value in enumerate(row)])
        if report.style.auto_filter:
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(report.headers))}{row_number}"
    book.save(output)


def _write_word(output: BytesIO, report: SoftwareReport) -> None:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = report.title
    doc.styles["Normal"].font.size = Pt(report.style.font_size or 9)
    section = doc.sections[0]
    paper = _paper(report)
    portrait = report.style.orientation == "portrait"
    section.orientation = WD_ORIENT.PORTRAIT if portrait else WD_ORIENT.LANDSCAPE
    dimensions = {"A3": (297, 420), "A4": (210, 297), "Letter": (216, 279)}
    width, height = dimensions[paper] if portrait else dimensions[paper][::-1]
    section.page_width, section.page_height = Mm(width), Mm(height)
    section.left_margin = section.right_margin = Mm(12)
    if report.style.page_numbers:
        section.different_first_page_header_footer = True
        paragraph = section.footer.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        page_field = OxmlElement("w:fldSimple")
        page_field.set(qn("w:instr"), "PAGE")
        paragraph._p.append(page_field)
    if report.style.cover:
        add_word_cover(doc, section, _text(report.title))
        doc.add_page_break()
    else:
        doc.add_heading(_text(report.title), level=1)
    available = section.page_width - section.left_margin - section.right_margin
    for table_report, continued in _print_tables(report, available / 12700):
        if continued:
            doc.add_page_break()
        if report.metadata or table_report is not report:
            doc.add_heading(table_report.sheet, level=2)
        if not table_report.rows:
            doc.add_paragraph("No matching records")
        table = doc.add_table(rows=1, cols=len(table_report.headers))
        table.style = "Table Grid"
        table.autofit = False
        baseline = min(12700 * 26, available / (2 * len(table_report.widths)))
        remaining = available - baseline * len(table_report.widths)
        for column, weight in zip(table.columns, table_report.widths):
            column.width = int(baseline + remaining * weight / sum(table_report.widths))
        header = table.rows[0]
        if report.style.repeat_header:
            header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, label, column in zip(header.cells, table_report.headers, table.columns):
            cell.width = column.width
            shading = OxmlElement("w:shd")
            shading.set(qn("w:fill"), TABLE_HEADER_COLOR)
            cell._tc.get_or_add_tcPr().append(shading)
            run = cell.paragraphs[0].add_run(_text(label))
            run.bold = True
            run.font.color.rgb = RGBColor.from_string("FFFFFF")
        for group, values in table_report.grouped_rows():
            cells = table.add_row().cells
            if group is not None:
                cell = cells[0].merge(cells[-1]) if len(cells) > 1 else cells[0]
                cell.paragraphs[0].add_run(_text(group)).bold = True
                continue
            for index, (cell, value, column) in enumerate(zip(cells, values, table.columns)):
                cell.width = column.width
                cell.text = _text(value)
                if not table_report.wrap(index):
                    cell._tc.get_or_add_tcPr().append(OxmlElement("w:noWrap"))
                cell.paragraphs[0].alignment = {
                    "left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT,
                    "center": WD_ALIGN_PARAGRAPH.CENTER,
                }[table_report.alignment(index)]
    doc.save(output)


def _paper(report):
    if report.style.page_size != "auto":
        return report.style.page_size
    return "A3" if max(len(table.headers) for table in _report_tables(report)) > 8 else "A4"


@lru_cache(maxsize=1)
def _load_pdf_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    pdfmetrics.registerFont(TTFont("KageRegular", str(_FONTS / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("KageBold", str(_FONTS / "DejaVuSans-Bold.ttf")))


def _write_pdf(output: BytesIO, report: SoftwareReport) -> None:
    from reportlab.lib import colors
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.lib.pagesizes import A3, A4, letter, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    _load_pdf_fonts()
    paper = {"A3": A3, "A4": A4, "Letter": letter}[_paper(report)]
    page = SimpleDocTemplate(
        output, title=report.title, pagesize=paper if report.style.orientation == "portrait" else landscape(paper),
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=36,
    )
    size = report.style.font_size or 8
    body = ParagraphStyle("ReportCell", fontName="KageRegular", fontSize=size, leading=size + 2, splitLongWords=True)
    heading = ParagraphStyle("ReportHeading", parent=body, fontName="KageBold", fontSize=14, leading=18)
    header = ParagraphStyle("ReportHeader", parent=body, fontName="KageBold", textColor=colors.white)

    def paragraph(value, style):
        return Paragraph(escape(_text(value)).replace("\n", "<br/>"), style)

    def _pdf_fit(value, width, font_size, style):
        # Reduce the font for a single physical line while preserving the value.
        value = " ".join(_text(value).split())
        needed = stringWidth(value, style.fontName, font_size)
        if needed > width and width > 0:
            font_size *= width / needed
        single_line = ParagraphStyle("Single line", parent=style, fontSize=font_size, splitLongWords=False)
        return paragraph(value, single_line)

    if report.style.cover:
        width, height = page.pagesize
        logo = Image(str(COVER_LOGO))
        aspect_ratio = logo.imageHeight / logo.imageWidth
        logo.drawWidth = logo_width(width)
        logo.drawHeight = logo.drawWidth * aspect_ratio
        title, title_size = cover_title(_text(report.title))
        cover_heading = ParagraphStyle("CoverHeading", parent=heading, alignment=1, fontSize=title_size, leading=title_size + 7,
                                       textColor=colors.HexColor("#" + COVER_TITLE_COLOR))
        entries = [Spacer(1, height * 0.18 - page.topMargin), logo, Spacer(1, 20),
                   paragraph(title, cover_heading), PageBreak()]
    else:
        entries = [paragraph(report.title, heading), Spacer(1, 10)]
    if report.metadata and not report.style.include_summary:
        # Keep separately requested date, scope and filters without a summary table.
        for label, value in report.metadata:
            entries.append(paragraph(f"{label}: {value}", body))
        entries.append(Spacer(1, 10))
        report = replace(report, metadata=[])
    usable = page.width - 12
    for table_report, continued in _print_tables(report, usable):
        if continued:
            entries.append(PageBreak())
        if report.metadata or table_report is not report:
            entries.extend([Spacer(1, 10), paragraph(table_report.sheet, heading)])
        if not table_report.rows:
            entries.append(paragraph("No matching records", body))
        styles = [ParagraphStyle(f"Column {i}", parent=body, alignment={"left": 0, "center": 1, "right": 2}[table_report.alignment(i)])
                  for i in range(len(table_report.headers))]
        group_styles = []
        baseline = min(26, usable / (2 * len(table_report.widths)))
        widths = [baseline + (usable - baseline * len(table_report.widths)) * weight / sum(table_report.widths)
                  for weight in table_report.widths]
        padding = min(4, min(widths) * 0.12)
        data = [[paragraph(label, header) for label in table_report.headers]]
        for group, row in table_report.grouped_rows():
            if group is not None:
                index = len(data)
                group_styles.extend([("SPAN", (0, index), (-1, index)),
                                     ("BACKGROUND", (0, index), (-1, index), colors.HexColor("#F3DBE9"))])
                data.append([paragraph(group, heading)] + [""] * (len(widths) - 1))
            else:
                data.append([paragraph(value, style) if table_report.wrap(i) else
                             _pdf_fit(value, widths[i] - 2 * padding, size, style)
                             for i, (value, style) in enumerate(zip(row, styles))])
        table = LongTable(data, colWidths=widths, repeatRows=int(report.style.repeat_header), splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + TABLE_HEADER_COLOR)),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FAF4F8")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#DAC8D5")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), padding),
            ("RIGHTPADDING", (0, 0), (-1, -1), padding),
            *group_styles,
        ]))
        entries.append(table)
    def footer(canvas, document):
        if report.style.page_numbers and document.page > 1:
            canvas.setFont("KageRegular", 8)
            canvas.drawRightString(document.pagesize[0] - 24, 12, str(document.page))

    def cover(canvas, document):
        width, height = document.pagesize
        canvas.drawImage(ImageReader(BytesIO(cover_background())), 0, 0, width=width, height=height)

    page.build(entries, onFirstPage=cover if report.style.cover else footer, onLaterPages=footer)
