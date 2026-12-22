"""Erzeugt PDF-Dokumente, PowerPoint-Präsentationen und Kalendertermine aus Text."""
from __future__ import annotations

import datetime as dt
import io
import re
import secrets
from pathlib import Path
from xml.sax.saxutils import escape

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


def _inline(text: str) -> str:
    """Markdown-Fettdruck in das Mini-Markup von ReportLab übersetzen (alles andere wird maskiert)."""
    return _BOLD.sub(r"<b>\1</b>", escape(text))


def markdown_to_pdf(content: str, title: str = "") -> bytes:
    """Dokument aus Markdown im Ægis-Berichtsstil: Titelblock, Plex-Schrift, Tabellen im Buchsatz, Seite x von y."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Frame, ListFlowable, ListItem, PageTemplate, Paragraph, Spacer

    from ..reports import design as D

    D.begin_document()
    body = ParagraphStyle("doc", parent=D.S["body"], fontSize=10.2, leading=15.2, spaceAfter=6)
    heads = {1: ParagraphStyle("d1", parent=body, fontName=D.SERIF_MED, fontSize=21, leading=26, textColor=D.NAVY,
                               spaceBefore=4, spaceAfter=4),
             2: ParagraphStyle("d2", parent=body, fontName=D.SERIF_MED, fontSize=14.5, leading=19, textColor=D.NAVY,
                               spaceBefore=12, spaceAfter=4),
             3: ParagraphStyle("d3", parent=body, fontName=D.SANS_SEMI, fontSize=11.2, leading=15, textColor=D.NAVY,
                               spaceBefore=8, spaceAfter=3),
             4: ParagraphStyle("d4", parent=body, fontName=D.SANS_SEMI, fontSize=10.2, leading=14, spaceBefore=6,
                               spaceAfter=2)}
    cell = ParagraphStyle("dcell", parent=body, fontSize=9.2, leading=12.6, spaceAfter=0)
    head_cell = ParagraphStyle("dhead", parent=cell, fontName=D.SANS_SEMI, textColor=D.INK_2)

    def inline(text: str) -> str:
        return D.markup(_inline(text))

    story: list = []
    lines = content.replace("\r\n", "\n").split("\n")
    first_heading = next((m.group(2).strip() for m in (re.match(r"^(#{1,4})\s+(.*)", x.rstrip()) for x in lines) if m),
                         "")
    doc_title = title or first_heading or "Dokument"
    if not re.match(r"^#\s+", next((x for x in lines if x.strip()), "")):  # ohne eigene Überschrift: Titel setzen
        story += [Paragraph(D.t(doc_title), heads[1])]
    index, titled = 0, False
    while index < len(lines):
        line = lines[index].rstrip()
        heading = re.match(r"^(#{1,4})\s+(.*)", line)
        if not line.strip():
            index += 1
        elif heading:
            level = len(heading.group(1))
            story.append(Paragraph(inline(heading.group(2).strip()), heads[level]))
            if level == 1 and not titled:
                story += [D.RuleFlowable(18 * mm), Spacer(1, 4 * mm)]
                titled = True
            index += 1
        elif line.strip().startswith("|") and index + 1 < len(lines) and _TABLE_RULE.match(lines[index + 1]):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                if not _TABLE_RULE.match(lines[index]):
                    style = head_cell if not rows else cell
                    rows.append([Paragraph(inline(c.strip()), style)
                                 for c in lines[index].strip().strip("|").split("|")])
                index += 1
            width = max(len(r) for r in rows)
            rows = [r + [Paragraph("", cell)] * (width - len(r)) for r in rows]
            for col in range(width):  # Zahlenspalten rechtsbündig
                values = [r[col].getPlainText().strip() for r in rows[1:]]
                if values and all(re.fullmatch(r"[-+−]?[\d.,]+\s*(%|€|EUR|Tsd\.|Mio\.)?\s*€?", v) or not v for v in values):
                    for r in rows:
                        r[col].style = ParagraphStyle("num", parent=r[col].style, alignment=2)
            story += [D.booktabs(rows, None), Spacer(1, 8)]
        elif re.match(r"^\s*([-*•]|\d+[.)])\s+", line):
            ordered = bool(re.match(r"^\s*\d+[.)]\s+", line))
            items = []
            while index < len(lines) and re.match(r"^\s*([-*•]|\d+[.)])\s+", lines[index]):
                text = re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", lines[index])
                items.append(ListItem(Paragraph(inline(text), ParagraphStyle("li", parent=body, spaceAfter=2)),
                                      leftIndent=14))
                index += 1
            story.append(ListFlowable(items, bulletType="1" if ordered else "bullet", bulletFontName=D.SANS,
                                      bulletFontSize=9, bulletColor=D.ACCENT, leftIndent=16))
            story.append(Spacer(1, 4))
        else:
            paragraph = [line.strip()]
            index += 1
            while index < len(lines) and lines[index].strip() and not re.match(
                    r"^(#{1,4}\s|\s*([-*•]|\d+[.)])\s+|\s*\|)", lines[index]):
                paragraph.append(lines[index].strip())
                index += 1
            story.append(Paragraph(inline(" ".join(paragraph)), body))
    if not titled and story:
        story.insert(1, D.RuleFlowable(18 * mm))
        story.insert(2, Spacer(1, 4 * mm))
    stamp = dt.datetime.now().strftime("%d.%m.%Y")

    buffer = io.BytesIO()
    doc = D.ReportDoc(buffer, "Dokument", doc_title, "", "", doc_title, classification="", footer=f"Stand {stamp}",
                      brand=False)
    doc.pageTemplates = []
    frame = Frame(D.MARGIN_L, D.MARGIN_B, D.CONTENT_W, D.PAGE_H - D.MARGIN_T - D.MARGIN_B, leftPadding=0,
                  rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate("body", [frame], onPage=doc._page)])
    doc.title = doc_title
    doc.build_story(story or [Paragraph(" ", body)])
    return buffer.getvalue()


def markdown_to_pptx(content: str, title: str = "") -> bytes:
    """Jede Überschrift (# oder ##) beginnt eine Folie; Listenpunkte und Absätze werden ihr Inhalt."""
    from pptx import Presentation
    from pptx.util import Inches, Pt

    slides: list[dict] = []
    for raw in content.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        heading = re.match(r"^(#{1,3})\s+(.*)", line)
        if heading:
            slides.append({"title": _BOLD.sub(r"\1", heading.group(2).strip()), "level": len(heading.group(1)),
                           "points": []})
        elif line.strip():
            if not slides:
                slides.append({"title": title or "Präsentation", "level": 1, "points": []})
            indent = 1 if re.match(r"^\s{2,}([-*•]|\d+[.)])\s+", line) else 0
            text = _BOLD.sub(r"\1", re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", line).strip())
            slides[-1]["points"].append((indent, text))
    if not slides:
        slides.append({"title": title or "Präsentation", "level": 1, "points": []})

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    for index, item in enumerate(slides):
        is_cover = index == 0 and item["level"] == 1 and len(item["points"]) <= 2
        slide = deck.slides.add_slide(deck.slide_layouts[0 if is_cover else 1])
        slide.shapes.title.text = item["title"]
        body = slide.placeholders[1]
        body.left, body.width = Inches(0.9), Inches(11.5)
        slide.shapes.title.left, slide.shapes.title.width = Inches(0.9), Inches(11.5)
        frame = body.text_frame
        frame.word_wrap = True
        if is_cover:
            frame.text = " · ".join(text for _, text in item["points"])
            continue
        for number, (indent, text) in enumerate(item["points"][:12]):
            paragraph = frame.paragraphs[0] if number == 0 else frame.add_paragraph()
            paragraph.text = text
            paragraph.level = indent
            paragraph.font.size = Pt(22 if indent == 0 else 18)
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Zeilen laut RFC 5545 auf 75 Oktette umbrechen."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def calendar_event(title: str, start: dt.datetime, end: dt.datetime, location: str = "", description: str = "",
                   all_day: bool = False, organizer: str = "") -> bytes:
    """Ein Termin als iCalendar-Datei (.ics), die Outlook, Apple Kalender und Google Kalender öffnen."""
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Aegis//KI-Agent//DE", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "BEGIN:VEVENT", f"UID:{secrets.token_hex(12)}@aegis", f"DTSTAMP:{stamp}"]
    if all_day:
        lines += [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{end + dt.timedelta(days=1):%Y%m%d}"]
    else:  # „schwebende“ Ortszeit: der Termin erscheint zur genannten Uhrzeit im Kalender des Empfängers
        lines += [f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}"]
    lines.append(f"SUMMARY:{_ics_text(title)}")
    if location:
        lines.append(f"LOCATION:{_ics_text(location)}")
    if description:
        lines.append(f"DESCRIPTION:{_ics_text(description)}")
    if organizer:
        lines.append(f"ORGANIZER:mailto:{organizer}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return ("\r\n".join(_fold(line) for line in lines) + "\r\n").encode("utf-8")
