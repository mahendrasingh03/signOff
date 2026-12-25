"""Render the Markdown our agents produce as a PDF."""

import io
from html import escape
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK, MUTED, LINE = (
    colors.HexColor("#17211c"),
    colors.HexColor("#5d6b64"),
    colors.HexColor("#d5ddd8"),
)
_base = getSampleStyleSheet()["BodyText"]
BODY = ParagraphStyle("body", _base, fontSize=10.5, leading=15.5, textColor=INK, spaceAfter=7)
CELL = ParagraphStyle("cell", BODY, fontSize=9, leading=12, spaceAfter=0)
HEADINGS = {
    f"h{level}": ParagraphStyle(
        f"h{level}", BODY, fontName="Helvetica-Bold", fontSize=size, leading=size * 1.25,
        spaceBefore=before, spaceAfter=6, keepWithNext=True,
    )
    for level, size, before in ((1, 21, 0), (2, 14.5, 12), (3, 12, 8), (4, 11, 6), (5, 10.5, 6),
                                (6, 10.5, 6))
}  # fmt: skip


def _inline(token: Token) -> str:
    """Convert inline Markdown to ReportLab markup, escaping all text."""
    out: list[str] = []
    for child in token.children or []:
        match child.type:
            case "text":
                out.append(escape(child.content))
            case "code_inline":
                out.append(f'<font face="Courier">{escape(child.content)}</font>')
            case "strong_open" | "strong_close":
                out.append("<b>" if child.nesting == 1 else "</b>")
            case "em_open" | "em_close":
                out.append("<i>" if child.nesting == 1 else "</i>")
            case "link_open":
                out.append(f'<a href="{escape(str(child.attrs["href"]))}" color="#0b6b4f">')
            case "link_close":
                out.append("</a>")
            case "softbreak":
                out.append(" ")
            case "hardbreak":
                out.append("<br/>")
            case _:
                out.append(escape(child.content))
    # The built-in PDF fonts cover Latin-1 text; map common typography and drop the rest visibly.
    text = "".join(out).translate({0x2192: "->", 0x2212: "-", 0x2010: "-", 0x2011: "-"})
    return text.encode("cp1252", "replace").decode("cp1252")


def render_pdf(markdown: str, title: str) -> bytes:
    tokens = MarkdownIt("commonmark", {"html": False}).enable("table").parse(markdown)
    story: list[Any] = []
    style, in_table = BODY, False
    bullet: str | None = None
    lists: list[int | None] = []
    rows: list[list[Paragraph]] = []
    for token in tokens:
        match token.type:
            case "heading_open":
                style = HEADINGS[token.tag]
            case "bullet_list_open":
                lists.append(None)
            case "ordered_list_open":
                lists.append(int(token.attrs.get("start", 1)))
            case "bullet_list_close" | "ordered_list_close":
                lists.pop()
            case "list_item_open":
                depth = 14 * len(lists)
                mark = "\u2022" if lists[-1] is None else f"{lists[-1]}."
                if lists[-1] is not None:
                    lists[-1] += 1
                bullet = mark
                style = ParagraphStyle(
                    "item", BODY, leftIndent=depth, bulletIndent=depth - 13, spaceAfter=3
                )
            case "table_open":
                rows, in_table = [], True
            case "tr_open":
                rows.append([])
            case "table_close":
                table = Table(rows, repeatRows=1, hAlign="LEFT",
                              colWidths=[170 * mm / len(rows[0])] * len(rows[0]))  # fmt: skip
                table.setStyle(TableStyle([
                    ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef3f0")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]))  # fmt: skip
                story += [table, Spacer(1, 9)]
                in_table = False
            case "inline" if in_table:
                rows[-1].append(Paragraph(_inline(token), CELL))
            case "inline":
                story.append(Paragraph(_inline(token), style, bulletText=bullet))
                style, bullet = BODY, None
            case "fence" | "code_block":
                code = escape(token.content).replace("\n", "<br/>")
                story.append(Paragraph(f'<font face="Courier">{code}</font>', CELL))
    out = io.BytesIO()
    document = SimpleDocTemplate(
        out, pagesize=A4, title=title, author="Signoff",
        leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
    )  # fmt: skip

    def footer(canvas: Any, doc: Any) -> None:
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {doc.page}")

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()
