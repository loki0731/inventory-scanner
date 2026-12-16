"""CYBER5 styling shared by PDF and Word title pages."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path

COVER_LOGO = Path(__file__).resolve().parents[1] / "assets" / "cyber5logo.png"
COVER_TITLE_COLOR = "281124"


@lru_cache(maxsize=1)
def cover_background() -> bytes:
    from PIL import Image, ImageDraw, ImageOps

    width, height = 640, 960
    gradient = Image.linear_gradient("L").resize((width, height))
    background = ImageOps.colorize(gradient, "#FCF8FC", "#F2E0ED")
    draw = ImageDraw.Draw(background)
    draw.rectangle((0, height - 19, width, height), fill="#290C2A")
    draw.polygon(((width * 0.70, height), (width * 0.74, height - 19),
                  (width, height - 19), (width, height)), fill="#CF0048")

    content = BytesIO()
    background.save(content, "PNG", optimize=True)
    return content.getvalue()


def logo_width(page_width: float) -> float:
    return min(page_width * 0.78, 450)


def cover_title(title: str) -> tuple[str, int]:
    text = " ".join(title.split())
    return text, 18 if len(text) > 100 else 30


def add_word_cover(document, section, title: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    section.different_first_page_header_footer = True
    paragraph = section.first_page_header.paragraphs[0]
    picture = paragraph.add_run().add_picture(BytesIO(cover_background()),
                                               width=section.page_width, height=section.page_height)
    inline = picture._inline
    # Anchor the full-page artwork behind the body text, only in the first-page header.
    anchor = OxmlElement("wp:anchor")
    for name in ("distT", "distB", "distL", "distR", "simplePos", "relativeHeight", "locked"):
        anchor.set(name, "0")
    for name in ("behindDoc", "layoutInCell", "allowOverlap"):
        anchor.set(name, "1")
    position = OxmlElement("wp:simplePos")
    position.set("x", "0")
    position.set("y", "0")
    anchor.append(position)
    for axis in ("H", "V"):
        position = OxmlElement("wp:position" + axis)
        position.set("relativeFrom", "page")
        offset = OxmlElement("wp:posOffset")
        offset.text = "0"
        position.append(offset)
        anchor.append(position)
    anchor.append(inline.find(qn("wp:extent")))
    anchor.append(OxmlElement("wp:wrapNone"))
    for name in ("wp:docPr", "wp:cNvGraphicFramePr", "a:graphic"):
        anchor.append(inline.find(qn(name)))
    inline.getparent().replace(inline, anchor)

    spacer = document.add_paragraph()
    spacer.paragraph_format.line_spacing = Pt(max(1, section.page_height.pt * 0.18 - section.top_margin.pt))
    spacer.paragraph_format.space_after = Pt(0)
    logo = document.add_paragraph()
    logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    logo.paragraph_format.space_after = Pt(20)
    mark = logo.add_run().add_picture(str(COVER_LOGO), width=Pt(logo_width(section.page_width.pt)))
    mark._inline.docPr.set("descr", "CYBER5")
    heading = document.add_heading(level=1)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    heading.paragraph_format.space_before = Pt(0)
    heading.paragraph_format.keep_with_next = False
    text, size = cover_title(title)
    heading.paragraph_format.line_spacing = Pt(size + 7)
    run = heading.add_run(text)
    run.font.name = "DejaVu Sans"
    run.font.size = Pt(size)
    run.font.bold = True
    run.font.color.rgb = RGBColor.from_string(COVER_TITLE_COLOR)
