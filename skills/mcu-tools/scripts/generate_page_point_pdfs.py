#!/usr/bin/env python3
"""Generate print-ready PDFs directly from the reviewed Markdown files."""

from __future__ import print_function

import io
import os
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    CondPageBreak,
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)


from product_profile import ROOT
# Read the existing roc-workspace-mcu archive; never write generated files there.
DOCS_ROOT = os.environ.get(
    "WASH_DOCS_DIR", os.path.join(os.path.dirname(ROOT), "memory", "mcu")
)
MAIN_MD = os.path.join(
    DOCS_ROOT, "project-function-review", "页面功能点位对照表.md"
)
FAULT_MD = os.path.join(DOCS_ROOT, "project-function-review", "故障点位表.md")
OUTPUT_DIR = os.path.join(ROOT, "output", "pdf")
MAIN_PDF = os.path.join(OUTPUT_DIR, "340-页面功能点位表-打印版.pdf")
FAULT_PDF = os.path.join(OUTPUT_DIR, "340-故障点位表-打印版.pdf")

FONT_PATH = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
FONT_NAME = "PrintChinese"

PAGE_SIZE = landscape(A4)
PAGE_WIDTH, PAGE_HEIGHT = PAGE_SIZE
LEFT_MARGIN = 9 * mm
RIGHT_MARGIN = 9 * mm
TOP_MARGIN = 12 * mm
BOTTOM_MARGIN = 11 * mm
CONTENT_WIDTH = PAGE_WIDTH - LEFT_MARGIN - RIGHT_MARGIN

INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#667085")
RULE = colors.HexColor("#98a2b3")
HEADER_BG = colors.HexColor("#e8edf2")
ALT_ROW = colors.HexColor("#fafbfc")
ACCENT = colors.HexColor("#8f2525")


def register_fonts():
    if not os.path.exists(FONT_PATH):
        raise RuntimeError("Chinese font not found: {0}".format(FONT_PATH))
    pdfmetrics.registerFont(TTFont(FONT_NAME, FONT_PATH))
    pdfmetrics.registerFontFamily(
        FONT_NAME,
        normal=FONT_NAME,
        bold=FONT_NAME,
        italic=FONT_NAME,
        boldItalic=FONT_NAME,
    )


def split_table_row(line):
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    cells = []
    current = []
    escaped = False
    for char in text:
        if char == "|" and not escaped:
            cells.append("".join(current).strip())
            current = []
            continue
        current.append(char)
        if char == "\\" and not escaped:
            escaped = True
        else:
            escaped = False
    cells.append("".join(current).strip())
    return [cell.replace("\\|", "|") for cell in cells]


def is_table_separator(cells):
    return bool(cells) and all(
        re.match(r"^:?-{3,}:?$", cell.replace(" ", "")) is not None
        for cell in cells
    )


def parse_markdown(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()

    blocks = []
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        stripped = line.strip()
        if not stripped:
            index += 1
            continue

        heading = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading:
            blocks.append(
                ("heading", len(heading.group(1)), heading.group(2).strip())
            )
            index += 1
            continue

        if stripped.startswith("|"):
            table_lines = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(split_table_row(lines[index]))
                index += 1
            if len(table_lines) < 2 or not is_table_separator(table_lines[1]):
                raise RuntimeError(
                    "invalid Markdown table in {0}".format(path)
                )
            header = table_lines[0]
            rows = table_lines[2:]
            for row in rows:
                if len(row) != len(header):
                    raise RuntimeError(
                        "table column mismatch in {0}: expected {1}, got {2}".format(
                            path, len(header), len(row)
                        )
                    )
            blocks.append(("table", header, rows))
            continue

        if stripped.startswith("- "):
            blocks.append(("bullet", stripped[2:].strip()))
            index += 1
            continue

        paragraph_lines = [stripped]
        index += 1
        while index < len(lines):
            candidate = lines[index].strip()
            if (
                not candidate
                or candidate.startswith("#")
                or candidate.startswith("|")
                or candidate.startswith("- ")
            ):
                break
            paragraph_lines.append(candidate)
            index += 1
        blocks.append(("paragraph", " ".join(paragraph_lines)))
    return blocks


def clean_text(value):
    text = str(value if value is not None else "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = text.replace("`", "")
    text = text.replace("**", "")
    text = text.replace("—", "-")
    return escape(text).replace("\n", "<br/>")


def paragraph(value, style):
    return Paragraph(clean_text(value), style)


def make_styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "TitleChinese",
            parent=base["Title"],
            fontName=FONT_NAME,
            fontSize=18,
            leading=23,
            textColor=INK,
            alignment=TA_LEFT,
            spaceAfter=4 * mm,
        ),
        "meta": ParagraphStyle(
            "MetaChinese",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=8.5,
            leading=11,
            textColor=MUTED,
            spaceAfter=1.5 * mm,
        ),
        "body": ParagraphStyle(
            "BodyChinese",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=8,
            leading=10.5,
            textColor=INK,
            spaceAfter=1.5 * mm,
        ),
        "h2": ParagraphStyle(
            "H2Chinese",
            parent=base["Heading2"],
            fontName=FONT_NAME,
            fontSize=13,
            leading=16,
            textColor=INK,
            spaceBefore=3 * mm,
            spaceAfter=2 * mm,
        ),
        "h3": ParagraphStyle(
            "H3Chinese",
            parent=base["Heading3"],
            fontName=FONT_NAME,
            fontSize=11.5,
            leading=14,
            textColor=INK,
            spaceBefore=3 * mm,
            spaceAfter=2 * mm,
        ),
        "h4": ParagraphStyle(
            "H4Chinese",
            parent=base["Heading4"],
            fontName=FONT_NAME,
            fontSize=9,
            leading=12,
            textColor=ACCENT,
            spaceBefore=1.5 * mm,
            spaceAfter=1.5 * mm,
        ),
        "header": ParagraphStyle(
            "HeaderCellChinese",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=7.2,
            leading=8.6,
            textColor=INK,
            alignment=TA_CENTER,
        ),
        "cell": ParagraphStyle(
            "CellChinese",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=7.1,
            leading=9.1,
            textColor=INK,
            alignment=TA_LEFT,
        ),
        "cell_center": ParagraphStyle(
            "CellCenterChinese",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=7.1,
            leading=9.1,
            textColor=INK,
            alignment=TA_CENTER,
        ),
    }


def page_footer(canvas, doc, document_name):
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#d0d5dd"))
    canvas.setLineWidth(0.35)
    canvas.line(
        LEFT_MARGIN,
        8 * mm,
        PAGE_WIDTH - RIGHT_MARGIN,
        8 * mm,
    )
    canvas.setFont(FONT_NAME, 7)
    canvas.setFillColor(MUTED)
    canvas.drawString(LEFT_MARGIN, 4.5 * mm, document_name)
    canvas.drawRightString(
        PAGE_WIDTH - RIGHT_MARGIN,
        4.5 * mm,
        "第 {0} 页".format(doc.page),
    )
    canvas.restoreState()


def column_widths(column_count):
    if column_count == 6:
        ratios = (0.14, 0.08, 0.22, 0.10, 0.31, 0.15)
    elif column_count == 4:
        ratios = (0.34, 0.12, 0.12, 0.42)
    elif column_count == 2:
        ratios = (0.35, 0.65)
    else:
        ratios = tuple(1.0 / column_count for unused in range(column_count))
    return [CONTENT_WIDTH * ratio for ratio in ratios]


def table_style(row_count, column_count):
    commands = [
        ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), INK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.35, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for row_index in range(2, row_count, 2):
        commands.append(
            ("BACKGROUND", (0, row_index), (-1, row_index), ALT_ROW)
        )
    if column_count == 6:
        for column in (1, 3):
            commands.append(("ALIGN", (column, 1), (column, -1), "CENTER"))
    elif column_count == 4:
        for column in (1, 2):
            commands.append(("ALIGN", (column, 1), (column, -1), "CENTER"))
    return TableStyle(commands)


def markdown_table(header, rows, styles):
    column_count = len(header)
    data = [
        [paragraph(cell, styles["header"]) for cell in header]
    ]
    for row in rows:
        rendered = []
        for column, cell in enumerate(row):
            centered = (
                (column_count == 6 and column in (1, 3))
                or (column_count == 4 and column in (1, 2))
            )
            rendered.append(
                paragraph(
                    cell,
                    styles["cell_center"] if centered else styles["cell"],
                )
            )
        data.append(rendered)
    result = LongTable(
        data,
        colWidths=column_widths(column_count),
        repeatRows=1,
        splitByRow=1,
        hAlign="LEFT",
    )
    result.setStyle(table_style(len(data), column_count))
    return result


def markdown_story(blocks, styles):
    story = []
    title = "340 点位表"
    first_body_text = True
    for block in blocks:
        kind = block[0]
        if kind == "heading":
            level, text = block[1], block[2]
            if level == 1:
                title = text
                story.append(paragraph(text, styles["title"]))
            elif level == 2:
                if text == "逐页面点位":
                    story.append(PageBreak())
                elif text == "未确认项":
                    story.append(CondPageBreak(12 * mm))
                else:
                    story.append(CondPageBreak(25 * mm))
                story.append(paragraph(text, styles["h2"]))
            elif level == 3:
                if text == "主界面":
                    story.append(PageBreak())
                else:
                    story.append(CondPageBreak(28 * mm))
                story.append(paragraph(text, styles["h3"]))
            else:
                story.append(CondPageBreak(20 * mm))
                story.append(paragraph(text, styles["h4"]))
            continue
        if kind == "table":
            story.append(markdown_table(block[1], block[2], styles))
            story.append(Spacer(1, 2.5 * mm))
            continue
        if kind == "bullet":
            story.append(
                paragraph("• " + block[1], styles["body"])
            )
            continue
        if kind == "paragraph":
            style = styles["meta"] if first_body_text else styles["body"]
            story.append(paragraph(block[1], style))
            first_body_text = False
    return title, story


def build_pdf(markdown_path, output_path):
    blocks = parse_markdown(markdown_path)
    styles = make_styles()
    title, story = markdown_story(blocks, styles)
    doc = SimpleDocTemplate(
        output_path,
        pagesize=PAGE_SIZE,
        leftMargin=LEFT_MARGIN,
        rightMargin=RIGHT_MARGIN,
        topMargin=TOP_MARGIN,
        bottomMargin=BOTTOM_MARGIN,
        title=title,
        author="Codex",
        pageCompression=1,
    )
    footer = lambda canvas, document: page_footer(
        canvas, document, title
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    table_rows = sum(
        len(block[2]) for block in blocks if block[0] == "table"
    )
    return table_rows


def main():
    if not os.path.isdir(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)
    register_fonts()
    main_rows = build_pdf(MAIN_MD, MAIN_PDF)
    fault_rows = build_pdf(FAULT_MD, FAULT_PDF)
    print("{0} ({1} Markdown table rows)".format(MAIN_PDF, main_rows))
    print("{0} ({1} Markdown table rows)".format(FAULT_PDF, fault_rows))


if __name__ == "__main__":
    main()
