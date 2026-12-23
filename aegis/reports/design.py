"""Gestaltung der Ægis-Berichte: ein Satz Regeln für alle PDF-Exporte.

Leitlinien (wie bei Prüf- und Beratungsberichten):
  - Schrift IBM Plex: Serif für Titel und große Zahlen, Sans für Text und Tabellen, Mono für Kennungen und Belege
  - weißes Deckblatt mit klarer Typografie, Titelbild (3D-Modell, Karte) und Eckdaten statt Farbverlauf
  - Inhaltsverzeichnis mit Seitenzahlen, PDF-Lesezeichen, „Seite x von y“
  - Kapitel mit Nummer, Titel und Untertitel; Tabellen im Buchsatz-Stil (Linien statt Kästen)
  - Schwere und Sicherheit immer als Wort plus kleine Farbmarke – nie nur Farbe
  - Abbildungen nummeriert („Abb. 3“) mit Quelle; Belege [n] springen ins Quellenverzeichnis
"""
from __future__ import annotations

import contextvars
import datetime as dt
import math
import re
import unicodedata
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, Image, KeepTogether, PageTemplate,
                 Spacer, Table, TableStyle)
from reportlab.platypus import Paragraph as _PlatypusParagraph
from reportlab.platypus.tableofcontents import TableOfContents

from .. import servertext

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

PAGE_W, PAGE_H = A4
MARGIN_L, MARGIN_R = 22 * mm, 20 * mm
MARGIN_T, MARGIN_B = 24 * mm, 21 * mm
CONTENT_W = PAGE_W - MARGIN_L - MARGIN_R

# --- Farben ----------------------------------------------------------------------------------------------------
NAVY = colors.HexColor("#0f172a")      # Titel, starke Linien
INK = colors.HexColor("#1e293b")       # Fließtext
INK_2 = colors.HexColor("#475569")     # Nebentext
INK_3 = colors.HexColor("#64748b")     # Beschriftungen
LINE = colors.HexColor("#dfe4ec")      # Haarlinien
LINE_2 = colors.HexColor("#edf0f5")
SOFT = colors.HexColor("#f5f7fa")      # ruhige Flächen
ACCENT = colors.HexColor("#2563eb")    # Ægis-Blau (auch Farbe aller Links)
ACCENT_2 = colors.HexColor("#6d4fd8")  # alles, was ein Sprachmodell einschätzt
WHITE = colors.white

# Zustandsfarben (fest, nie für Datenreihen): immer mit Wort daneben
SEVERITY_COLOR = {"hoch": colors.HexColor("#d03b3b"), "mittel": colors.HexColor("#ec835a"),
                  "niedrig": colors.HexColor("#e5a50a"), "info": colors.HexColor("#256abf"),
                  "ok": colors.HexColor("#0ca30c")}
SEVERITY_LABEL = {"hoch": "Hoch", "mittel": "Mittel", "niedrig": "Niedrig", "info": "Hinweis", "ok": "In Ordnung"}
SEVERITY_ORDER = ("hoch", "mittel", "niedrig", "info", "ok")
RISK_COLOR = {"hoch": SEVERITY_COLOR["hoch"], "mittel": SEVERITY_COLOR["mittel"], "gering": SEVERITY_COLOR["ok"]}
RISK_LABEL = {"hoch": "Hohes Risiko", "mittel": "Mittleres Risiko", "gering": "Geringes Risiko"}
# Datenreihen: geprüfte Reihenfolge wie in der Oberfläche (aegis/agent/charts.py)
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]


def tint(color: colors.Color, amount: float) -> colors.Color:
    """Mischt eine Farbe mit Weiß (amount = Anteil der Farbe)."""
    return colors.Color(1 - (1 - color.red) * amount, 1 - (1 - color.green) * amount, 1 - (1 - color.blue) * amount)


def hexof(color: colors.Color) -> str:
    return f"#{color.hexval()[2:]}"


# --- Schrift ---------------------------------------------------------------------------------------------------
# Inter (OFL) für alles Lesbare, Inter Display für Titel und große Zahlen, IBM Plex Mono nur für Kennungen.
# Die Namen SERIF* bleiben aus Kompatibilität bestehen – sie stehen jetzt für die Titelschrift.
SANS, SANS_MED, SANS_SEMI, SANS_BOLD, SANS_IT = "Inter", "Inter-Medium", "Inter-SemiBold", "Inter-Bold", "Inter-Italic"
SERIF, SERIF_MED, SERIF_SEMI, SERIF_IT = "Inter", "InterDisplay-SemiBold", "InterDisplay-Bold", "Inter-Italic"
MONO, MONO_MED = "PlexMono", "PlexMono-Medium"
FALLBACK = "DejaVu"
_GLYPHS: set[int] = set()
_FALLBACK_GLYPHS: set[int] = set()


def register_fonts() -> None:
    """Registriert Inter und IBM Plex Mono (beide OFL) und DejaVu als Ersatz für Zeichen, die Inter nicht kennt."""
    if SANS in pdfmetrics.getRegisteredFontNames():
        return
    files = {SANS: "Inter-Regular", SANS_MED: "Inter-Medium", SANS_SEMI: "Inter-SemiBold", SANS_BOLD: "Inter-Bold",
             SANS_IT: "Inter-Italic", "Inter-SemiBoldItalic": "Inter-SemiBoldItalic",
             SERIF_MED: "InterDisplay-SemiBold", SERIF_SEMI: "InterDisplay-Bold",
             MONO: "IBMPlexMono-Regular", MONO_MED: "IBMPlexMono-Medium"}
    for name, file in files.items():
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / f"{file}.ttf")))
    pdfmetrics.registerFontFamily(SANS, normal=SANS, bold=SANS_SEMI, italic=SANS_IT, boldItalic="Inter-SemiBoldItalic")
    pdfmetrics.registerFontFamily(SERIF_MED, normal=SERIF_MED, bold=SERIF_SEMI, italic=SANS_IT, boldItalic=SERIF_SEMI)
    pdfmetrics.registerFontFamily(MONO, normal=MONO, bold=MONO_MED, italic=MONO, boldItalic=MONO_MED)
    pdfmetrics.registerFont(TTFont(FALLBACK, str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FALLBACK + "-Bold", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily(FALLBACK, normal=FALLBACK, bold=FALLBACK + "-Bold", italic=FALLBACK,
                                  boldItalic=FALLBACK + "-Bold")
    # Ältere Bausteine zeichnen mit „Aegis“ – jetzt ebenfalls Inter
    if "Aegis" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Aegis", str(FONT_DIR / "Inter-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Aegis-Bold", str(FONT_DIR / "Inter-SemiBold.ttf")))
        pdfmetrics.registerFontFamily("Aegis", normal="Aegis", bold="Aegis-Bold", italic="Aegis",
                                      boldItalic="Aegis-Bold")
    _GLYPHS.update(pdfmetrics.getFont(SANS).face.charToGlyph.keys())
    _FALLBACK_GLYPHS.update(pdfmetrics.getFont(FALLBACK).face.charToGlyph.keys())


register_fonts()


def english() -> bool:
    """Whether the report is being made in English (``servertext.LANG`` of the request, Telegram chat or job)."""
    return servertext.LANG.get() != servertext.SOURCE


def tr(text) -> str:
    """A text the report shows, in the report's language: German texts the catalog knows are translated, everything
    else (names, findings, quotes) stays as it is (nightly list L4e)."""
    value = str(text if text is not None else "")
    if not english():
        return value
    done = servertext.translate(value)  # a label of a single word too ("erstellt")
    return done if done != value else servertext.translate_message(value)


class Paragraph(_PlatypusParagraph):
    """A paragraph whose text is shown in the report's language (see ``tr``): every report module builds its
    paragraphs with this class, so fixed texts written straight into the markup are translated too."""

    def __init__(self, text, *args, **kwargs):
        if english() and isinstance(text, str):
            text = servertext.translate_message(text)
        super().__init__(text, *args, **kwargs)


def plain(text) -> str:
    """Text für Zeichnungen (eine Schrift): unbekannte Zeichen vereinfachen statt Kästchen zu zeigen."""
    out = []
    for char in tr(text):
        if ord(char) in _GLYPHS:
            out.append(char)
        else:
            base = unicodedata.normalize("NFKD", char)
            out.append("".join(c for c in base if ord(c) in _GLYPHS and not unicodedata.combining(c)))
    return "".join(out)


def _fallback(markup: str) -> str:
    """Zeichen, die Plex nicht kennt, mit DejaVu setzen; was keine Schrift kennt (Emojis), entfällt."""
    out, run = [], []

    def flush():
        if run:
            out.append(f'<font name="{FALLBACK}">{"".join(run)}</font>')
            run.clear()
    for char in markup:
        code = ord(char)
        if code in _GLYPHS or char in "\n\t":
            flush()
            out.append(char)
        elif code in _FALLBACK_GLYPHS:
            run.append(char)
        else:
            flush()
    flush()
    return "".join(out)


def t(text) -> str:
    """Text sicher für Absätze: maskiert, **fett** erlaubt, fehlende Zeichen mit Ersatzschrift."""
    value = escape(tr(text))
    value = re.sub(r"`([^`\n]+)`", lambda m: f'<font name="{MONO}" size="8.6">{m.group(1)}</font>', value)
    return _fallback(re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", value))


def markup(text: str) -> str:
    """Bereits gebautes Absatz-Markup nur noch auf fehlende Zeichen prüfen."""
    return _fallback(text)


# --- Absatzformate ---------------------------------------------------------------------------------------------
def _styles() -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("base", fontName=SANS, fontSize=9, leading=13.8, textColor=INK)
    head = ParagraphStyle("head", parent=base, fontName=SANS_MED, fontSize=6.8, leading=9.4, textColor=INK_3)
    return {
        "body": base,
        "lead": ParagraphStyle("lead", parent=base, fontName=SANS, fontSize=10.6, leading=16.2, textColor=INK),
        "muted": ParagraphStyle("muted", parent=base, textColor=INK_2),
        "small": ParagraphStyle("small", parent=base, fontSize=7.8, leading=11.2, textColor=INK_2),
        "tiny": ParagraphStyle("tiny", parent=base, fontSize=7.2, leading=9.8, textColor=INK_3),
        "caption": ParagraphStyle("caption", parent=base, fontSize=7.6, leading=10.4, textColor=INK_2),
        "h1": ParagraphStyle("h1", parent=base, fontName=SERIF_MED, fontSize=20, leading=24, textColor=NAVY),
        "h2": ParagraphStyle("h2", parent=base, fontName=SERIF_MED, fontSize=13.5, leading=18, textColor=NAVY,
                             spaceAfter=2),
        "h3": ParagraphStyle("h3", parent=base, fontName=SANS_SEMI, fontSize=9.8, leading=13.6, textColor=NAVY,
                             spaceAfter=2),
        "label": ParagraphStyle("label", parent=base, fontName=SANS_SEMI, fontSize=6.6, leading=9.2, textColor=INK_3),
        "value": ParagraphStyle("value", parent=base, fontSize=8.8, leading=12.4),
        "big": ParagraphStyle("big", parent=base, fontName=SERIF_MED, fontSize=17, leading=21, textColor=NAVY),
        "cell": ParagraphStyle("cell", parent=base, fontSize=7.9, leading=11.2),
        "cellb": ParagraphStyle("cellb", parent=base, fontName=SANS_SEMI, fontSize=7.9, leading=11.2),
        "cellr": ParagraphStyle("cellr", parent=base, fontSize=7.9, leading=11.2, alignment=TA_RIGHT),
        "head": head,
        "headr": ParagraphStyle("headr", parent=head, alignment=TA_RIGHT),
        "advice": ParagraphStyle("advice", parent=base, fontSize=8.6, leading=12.2, textColor=INK),
        "center": ParagraphStyle("center", parent=base, alignment=TA_CENTER),
        "mono": ParagraphStyle("mono", parent=base, fontName=MONO, fontSize=7.8, leading=10.8, textColor=INK_2),
        "quote": ParagraphStyle("quote", parent=base, fontName=SERIF_IT, fontSize=8.6, leading=12.8, textColor=INK_2),
        "li": ParagraphStyle("li", parent=base, leftIndent=11, firstLineIndent=-9, spaceAfter=1.5),
    }


S = _styles()


def p(text, style: str = "body") -> Paragraph:
    return Paragraph(t(text), S[style])


def label(text: str) -> Paragraph:
    """Kleine Zwischenzeile in Versalien (Eyebrow)."""
    return Paragraph(t(tr(text).upper()), S["label"])


def link(url: str, text: str | None = None, style: str = "small") -> Paragraph:
    return Paragraph(href(url, text), S[style])


def href(url: str, text: str | None = None, arrow: bool = True, color: colors.Color | None = None) -> str:
    """Klickbarer Link als Absatz-Markup: blau, mit ↗ – im PDF-Betrachter öffnet ein Klick die Seite."""
    if not url:
        return t(text or "")
    safe = escape(url, {'"': "&quot;"})
    mark = "\u2009↗" if arrow and url.startswith(("http://", "https://")) else ""
    return f'<link href="{safe}" color="{hexof(color or ACCENT)}">{t(text or short_url(url))}{mark}</link>'


def short_url(url: str, most: int = 72) -> str:
    """Adresse ohne Protokoll und www, lange Pfade gekürzt – lesbar und trotzdem eindeutig."""
    value = re.sub(r"^https?://(www\.)?", "", url or "").rstrip("/")
    return value if len(value) <= most else value[:most - 1] + "…"


def date(ts: float | None, with_time: bool = True) -> str:
    if not ts:
        return "–"
    if english():
        return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
    return dt.datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


def iso_de(value: str) -> str:
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", value or "")
    if english():
        return match.group(0) if match else (value or "–")
    return f"{match.group(3)}.{match.group(2)}.{match.group(1)}" if match else (value or "–")


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    words, lines, line = str(text).split(), [], ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font, size) <= width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines or [""]


def shorten(text: str, font: str, size: float, width: float) -> str:
    text = plain(text)
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


# --- Laufende Zähler je Dokument (Abbildungen, bekannte Belege) --------------------------------------------------
class _State:
    def __init__(self):
        self.figures = 0
        self.sources: set[int] = set()
        self.links: dict[int, str] = {}


_STATE: contextvars.ContextVar[_State] = contextvars.ContextVar("aegis_report_state", default=_State())


def begin_document(sources: list | None = None) -> None:
    """Setzt Abbildungsnummern zurück und merkt sich, welche Quellennummern verlinkt werden dürfen.

    ``sources`` sind Nummern oder Quellen (dict mit ``n`` und optional ``link``): Hat eine Quelle einen Link für
    Menschen, öffnet ein Klick auf [n] direkt die Fundstelle im Netz, sonst springt er ins Quellenverzeichnis."""
    state = _State()
    for item in sources or []:
        if isinstance(item, dict):
            if isinstance(item.get("n"), int):
                state.sources.add(item["n"])
                if item.get("link"):
                    state.links[item["n"]] = item["link"]
        elif isinstance(item, int):
            state.sources.add(item)
    _STATE.set(state)


def source_link(n) -> str:
    """Der für Menschen nutzbare Link einer Quellennummer (leer, wenn es keinen gibt)."""
    return _STATE.get().links.get(n, "") if isinstance(n, int) else ""


def ref(numbers) -> str:
    """Belegmarken [n] – ein Klick öffnet die Fundstelle im Netz (oder springt ins Quellenverzeichnis)."""
    if numbers in (None, "", []):
        return ""
    if not isinstance(numbers, (list, tuple, set)):
        numbers = [numbers]
    state = _STATE.get()
    out = []
    for n in numbers:
        mark = f'<font name="{SANS_MED}" size="6.8" color="{hexof(ACCENT)}">[{escape(str(n))}]</font>'
        url = state.links.get(n) if isinstance(n, int) else None
        if url:
            out.append(f'<link href="{escape(url, {chr(34): "&quot;"})}">{mark}</link>')
        else:
            out.append(f'<a href="#quelle-{n}">{mark}</a>' if isinstance(n, int) and n in state.sources else mark)
    return "\u2009" + "".join(out)


def anchor(n: int) -> str:
    return f'<a name="quelle-{n}"/>'


# --- Seitenrahmen ----------------------------------------------------------------------------------------------
class NumberedCanvas(pdfcanvas.Canvas):
    """Schreibt „Seite x von y“ erst beim Speichern, wenn die Seitenzahl feststeht."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            spec = getattr(self, "_aegis_number", None)
            if spec:
                x, y, color, size = spec
                self.setFont(SANS, size)
                self.setFillColor(color)
                self.drawRightString(x, y, tr(f"Seite {self._pageNumber} von {total}"))
            super().showPage()
        super().save()


class SectionHead(Flowable):
    """Kapitelkopf: Symbol im getönten Feld, „Kapitel n“, Titel, Untertitel. Landet im Inhaltsverzeichnis."""

    def __init__(self, number: str, title: str, subtitle: str = "", toc: bool = True, icon: str | None = None):
        super().__init__()
        self.number, self.title, self.subtitle, self.toc, self.icon = str(number), title, subtitle, toc, icon
        self._lines: list[str] = []

    BADGE = 9.5 * mm
    GAP = 4 * mm

    def wrap(self, avail_w, avail_h):
        self.width = avail_w
        text_w = avail_w - self.BADGE - self.GAP
        self._title_lines = wrap(plain(self.title), SERIF_MED, 16, text_w)[:2]
        self._lines = wrap(plain(self.subtitle), SANS, 8.2, text_w)[:2] if self.subtitle else []
        self.height = 6.5 * mm + 4 * mm + len(self._title_lines) * 6.6 * mm + len(self._lines) * 3.9 * mm
        return avail_w, self.height

    def draw(self):
        from . import icons

        c = self.canv
        top = self.height
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.line(0, top - 0.3, self.width, top - 0.3)
        badge_y = top - 4.5 * mm - self.BADGE
        tint_fill = tint(ACCENT, 0.1)
        c.setFillColor(tint_fill)
        c.roundRect(0, badge_y, self.BADGE, self.BADGE, 2.6 * mm, stroke=0, fill=1)
        if self.icon:
            inner = self.BADGE * 0.56
            icons.draw(c, self.icon, (self.BADGE - inner) / 2, badge_y + (self.BADGE - inner) / 2, inner, ACCENT, 2.1)
        else:
            c.setFillColor(ACCENT)
            label = self.number.replace("Anhang ", "") if not self.number.isdigit() else self.number
            c.setFont(SERIF_SEMI, 12)
            c.drawCentredString(self.BADGE / 2, badge_y + self.BADGE / 2 - 4.2, plain(label)[:2])
        x = self.BADGE + self.GAP
        c.setFillColor(INK_3)
        c.setFont(SANS_SEMI, 6.6)
        c.drawString(x, top - 7.2 * mm, tr(f"KAPITEL {self.number}") if self.number.isdigit()
                     else tr(self.number).upper())
        c.setFillColor(NAVY)
        c.setFont(SERIF_MED, 16)
        y = top - 13.2 * mm
        for line in self._title_lines:
            c.drawString(x, y, line)
            y -= 6.6 * mm
        if self._lines:
            c.setFillColor(INK_2)
            c.setFont(SANS, 8.2)
            y += 2 * mm
            for line in self._lines:
                c.drawString(x, y, line)
                y -= 3.9 * mm


class Sections:
    """Vergibt Kapitelnummern fortlaufend, damit fehlende Abschnitte keine Lücken reißen."""

    def __init__(self, start: int = 0):
        self.count = start

    def head(self, title: str, subtitle: str = "", icon: str | None = None) -> list:
        self.count += 1
        return _keep_head([CondPageBreak(70 * mm), Spacer(1, 6 * mm),
                           SectionHead(str(self.count), title, subtitle, icon=icon), Spacer(1, 3.5 * mm)])

    def appendix(self, letter: str, title: str, subtitle: str = "", icon: str | None = None) -> list:
        return _keep_head([CondPageBreak(70 * mm), Spacer(1, 6 * mm),
                           SectionHead(f"Anhang {letter}", title, subtitle, icon=icon), Spacer(1, 3.5 * mm)])


def _keep_head(flows: list) -> list:
    """Kapitelkopf bleibt beim ersten Inhalt – keine Überschrift allein am Seitenende."""
    flows[2].keepWithNext = True
    flows[3].keepWithNext = True
    return flows


def subhead(text: str, keep: list | None = None) -> list:
    """Zwischenüberschrift innerhalb eines Kapitels – bleibt beim ersten Inhalt (keine Waise am Seitenende)."""
    head = [Spacer(1, 4 * mm), Paragraph(t(text), S["h3"]), Spacer(1, 1.2 * mm)]
    if keep:
        return [KeepTogether(head + keep[:1])] + keep[1:]
    return [CondPageBreak(28 * mm)] + head


def _draw_mark(c, x: float, y: float, size: float = 5.6 * mm, inverse: bool = False) -> None:
    """Bildmarke: abgerundetes Feld in Ægis-Blau mit „Æ“ in der Titelschrift."""
    c.setFillColor(WHITE if inverse else ACCENT)
    c.roundRect(x, y, size, size, size * 0.3, stroke=0, fill=1)
    c.setFillColor(ACCENT if inverse else WHITE)
    c.setFont(SERIF_SEMI, size * 0.6)
    c.drawCentredString(x + size / 2, y + size * 0.28, "Æ")


class ReportDoc(BaseDocTemplate):
    """Seitenrahmen aller Berichte: Deckblatt, Folgeseiten mit Kopf- und Fußzeile, Inhaltsverzeichnis.

    kicker/title/subtitle bilden den Titelblock des Deckblatts, ``meta`` die Eckdaten unten (Liste aus Paaren),
    ``hero`` ein Titelbild (PNG/JPEG) mit ``hero_caption``. ``header`` steht in der Kopfzeile der Folgeseiten.
    """

    def __init__(self, buffer, kicker: str, title: str, subtitle: str, meta_line: str, header: str, *,
                 meta: list[tuple[str, str]] | None = None, hero: bytes | None = None, hero_caption: str = "",
                 classification: str = "Vertraulich", footer: str = "Öffentliche Quellen · Befunde sind Hinweise, "
                 "keine Tatsachenfeststellungen", doc_label: str = "", brand: bool = True,
                 cover: bool = True):
        super().__init__(buffer, pagesize=A4, leftMargin=MARGIN_L, rightMargin=MARGIN_R, topMargin=MARGIN_T,
                         bottomMargin=MARGIN_B, title=f"{kicker.split(' · ')[0]}: {title}", author="Ægis",
                         creator="Ægis", subject=subtitle)
        self.kicker, self.cover_title, self.subtitle, self.meta_line, self.header = (kicker, title, subtitle,
                                                                                     meta_line, header)
        self.meta, self.hero, self.hero_caption = meta or [], hero, hero_caption
        self.classification, self.footer_text = classification, footer
        self.doc_label = doc_label or kicker.split(" · ")[0]
        self.brand = brand
        self._section_no = 0
        self._title_lines = wrap(plain(title), SERIF_MED, 30, CONTENT_W)[:3]
        cover_top = PAGE_H - 74 * mm - len(self._title_lines) * 12 * mm
        meta_h = self._meta_height()
        with_cover = cover
        cover = Frame(MARGIN_L, 22 * mm + meta_h, CONTENT_W, cover_top - 22 * mm - meta_h, id="cover",
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        body = Frame(MARGIN_L, MARGIN_B, CONTENT_W, PAGE_H - MARGIN_T - MARGIN_B, id="body",
                     leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        if with_cover is False:  # kein Deckblatt: Seite 1 trägt schon Inhalt (Titelblock als Flowable)
            self.addPageTemplates([PageTemplate("body", [body], onPage=self._page)])
        else:
            self.addPageTemplates([PageTemplate("cover", [cover], onPage=self._cover),
                                   PageTemplate("body", [body], onPage=self._page)])

    # Deckblatt ------------------------------------------------------------------------------------------------
    def _meta_rows(self) -> list[list[tuple[str, str]]]:
        items = [(k, v) for k, v in self.meta if v]
        return [items[i:i + 3] for i in range(0, len(items), 3)]

    def _meta_height(self) -> float:
        rows = self._meta_rows()
        return (len(rows) * 12 * mm + 8 * mm) if rows else 0

    def _cover(self, c, doc):
        c.saveState()
        _draw_mark(c, MARGIN_L, PAGE_H - 22 * mm)
        c.setFillColor(NAVY)
        c.setFont(SERIF_SEMI, 13)
        c.drawString(MARGIN_L + 8 * mm, PAGE_H - 20.6 * mm, "Ægis")
        c.setFillColor(INK_3)
        c.setFont(SANS, 7.6)
        c.drawString(MARGIN_L + 23 * mm, PAGE_H - 20.4 * mm, tr("Recherche und Analyse"))
        if self.classification:  # Einstufung als gerahmtes Etikett oben rechts
            text = tr(self.classification).upper()
            w = pdfmetrics.stringWidth(text, SANS_SEMI, 7.4) + 7 * mm
            c.setStrokeColor(SEVERITY_COLOR["hoch"])
            c.setLineWidth(0.8)
            c.rect(PAGE_W - MARGIN_R - w, PAGE_H - 22.2 * mm, w, 6.4 * mm, stroke=1, fill=0)
            c.setFillColor(SEVERITY_COLOR["hoch"])
            c.setFont(SANS_SEMI, 7.4)
            c.drawCentredString(PAGE_W - MARGIN_R - w / 2, PAGE_H - 20 * mm, text)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.line(MARGIN_L, PAGE_H - 28 * mm, PAGE_W - MARGIN_R, PAGE_H - 28 * mm)
        # Titelblock
        c.setFillColor(ACCENT)
        c.setFont(SANS_SEMI, 8.6)
        c.drawString(MARGIN_L, PAGE_H - 52 * mm, plain(tr(self.kicker).upper()))
        c.setFillColor(NAVY)
        c.setFont(SERIF_MED, 30)
        y = PAGE_H - 64 * mm
        for line in self._title_lines:
            c.drawString(MARGIN_L, y, line)
            y -= 12 * mm
        c.setStrokeColor(ACCENT)
        c.setLineWidth(2)
        c.line(MARGIN_L, y + 6.5 * mm, MARGIN_L + 18 * mm, y + 6.5 * mm)
        if self.subtitle:
            c.setFillColor(INK_2)
            c.setFont(SANS, 10.4)
            for i, line in enumerate(wrap(plain(self.subtitle), SANS, 10.4, CONTENT_W)[:2]):
                c.drawString(MARGIN_L, y + 0.5 * mm - i * 5 * mm, line)
        # Eckdaten unten
        rows = self._meta_rows()
        if rows:
            top = 22 * mm + self._meta_height() - 2 * mm
            c.setStrokeColor(NAVY)
            c.setLineWidth(0.9)
            c.line(MARGIN_L, top, PAGE_W - MARGIN_R, top)
            col = CONTENT_W / 3
            for r, row in enumerate(rows):
                for i, (key, value) in enumerate(row):
                    x, yy = MARGIN_L + i * col, top - 5 * mm - r * 12 * mm
                    c.setFillColor(INK_3)
                    c.setFont(SANS_MED, 6.6)
                    c.drawString(x, yy, plain(tr(key).upper()))
                    c.setFillColor(INK)
                    c.setFont(SANS, 8.6)
                    c.drawString(x, yy - 4.6 * mm, shorten(value, SANS, 8.6, col - 4 * mm))
        # Fußleiste
        c.setFillColor(NAVY)
        c.rect(0, 0, PAGE_W, 13 * mm, stroke=0, fill=1)
        c.setFillColor(colors.Color(1, 1, 1, alpha=0.78))
        c.setFont(SANS, 7.2)
        c.drawString(MARGIN_L, 5.2 * mm, plain(self.meta_line)[:150])
        c._aegis_number = (PAGE_W - MARGIN_R, 5.2 * mm, colors.Color(1, 1, 1, alpha=0.78), 7.2)
        c.restoreState()

    # Folgeseiten ----------------------------------------------------------------------------------------------
    def _page(self, c, doc):
        c.saveState()
        y = PAGE_H - 14 * mm
        x = MARGIN_L
        if self.brand:
            _draw_mark(c, MARGIN_L, y - 0.9 * mm, 3.8 * mm)
            c.setFillColor(NAVY)
            c.setFont(SERIF_SEMI, 8.6)
            c.drawString(MARGIN_L + 5.6 * mm, y, "Ægis")
            x = MARGIN_L + 15 * mm
        c.setFillColor(INK_3)
        c.setFont(SANS, 7.4)
        c.drawString(x, y, shorten(self.header, SANS, 7.4, CONTENT_W - 50 * mm))
        if self.classification:
            c.setFillColor(SEVERITY_COLOR["hoch"])
            c.setFont(SANS_SEMI, 6.8)
            c.drawRightString(PAGE_W - MARGIN_R, y, tr(self.classification).upper())
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.line(MARGIN_L, y - 3 * mm, PAGE_W - MARGIN_R, y - 3 * mm)
        c.line(MARGIN_L, 14.5 * mm, PAGE_W - MARGIN_R, 14.5 * mm)
        c.setFillColor(INK_3)
        c.setFont(SANS, 7)
        c.drawString(MARGIN_L, 10 * mm, shorten(self.footer_text, SANS, 7, CONTENT_W - 30 * mm))
        c._aegis_number = (PAGE_W - MARGIN_R, 10 * mm, INK_2, 7)
        c.restoreState()

    # Inhaltsverzeichnis und Lesezeichen -------------------------------------------------------------------------
    def afterFlowable(self, flowable):
        if isinstance(flowable, SectionHead) and flowable.toc:
            self._section_no += 1
            key = f"kapitel-{self._section_no}"
            self.canv.bookmarkPage(key)
            number = flowable.number if flowable.number.isdigit() else flowable.number.replace("Anhang ", "")
            self.canv.addOutlineEntry(f"{number}  {plain(flowable.title)}", key, level=0)
            self.notify("TOCEntry", (0, f"{number} {plain(flowable.title)}", self.page, key))

    def build_story(self, story: list) -> None:
        self._section_no = 0
        if any(isinstance(f, TableOfContents) for f in story):
            self.multiBuild(story, canvasmaker=NumberedCanvas, maxPasses=4)
        else:
            self.build(story, canvasmaker=NumberedCanvas)

    def handle_documentBegin(self):
        self._section_no = 0
        super().handle_documentBegin()


def contents() -> TableOfContents:
    """Inhaltsverzeichnis mit Punktführern und Seitenzahlen (klickbar)."""
    toc = TableOfContents()
    toc.dotsMinLevel = 0
    toc.levelStyles = [ParagraphStyle("toc0", fontName=SANS, fontSize=9.6, leading=13.2, textColor=INK,
                                      leftIndent=0, firstLineIndent=0, spaceBefore=0, spaceAfter=0.6)]
    return toc


# --- Bausteine -------------------------------------------------------------------------------------------------
def booktabs(rows: list, widths: list[float] | None, numeric: set[int] | None = None, head: bool = True,
             extra: list | None = None) -> Table:
    """Tabelle im Buchsatz-Stil: kräftige Linie oben und unten, Haarlinien zwischen den Zeilen."""
    table = Table(rows, colWidths=widths, repeatRows=1 if head else 0, hAlign="LEFT")
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 4.4), ("LEFTPADDING", (0, 0), (-1, -1), 4),
             ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("LINEABOVE", (0, 0), (-1, 0), 0.9, NAVY),
             ("LINEBELOW", (0, -1), (-1, -1), 0.9, NAVY)]
    if head:
        style += [("LINEBELOW", (0, 0), (-1, 0), 0.5, INK_3), ("BOTTOMPADDING", (0, 0), (-1, 0), 3.4),
                  ("LINEBELOW", (0, 1), (-1, -2), 0.3, LINE)]
    else:
        style.append(("LINEBELOW", (0, 0), (-1, -2), 0.3, LINE))
    table.setStyle(TableStyle(style + (extra or [])))
    return table


def data_table(head: list[str], rows: list[list], widths: list[float] | None = None,
               numeric: set[int] | None = None, width: float = CONTENT_W) -> Table:
    numeric = numeric or set()
    data = [[Paragraph(t(tr(h).upper()), S["headr" if i in numeric else "head"]) for i, h in enumerate(head)]]
    for row in rows:
        data.append([c if isinstance(c, (Flowable, list)) else Paragraph(t(c), S["cellr" if i in numeric else "cell"])
                     for i, c in enumerate(row)])
    if widths:
        total = sum(widths)
        widths = [width * w / total for w in widths]
    return booktabs(data, widths, numeric, head=any(head))


def facts_grid(facts: list[dict], columns: int = 3, width: float = CONTENT_W) -> Table | None:
    """Steckbrief: Beschriftung über dem Wert, Haarlinie darüber, Belegmarke klickbar."""
    facts = [f for f in facts if f.get("value") not in (None, "")]
    if not facts:
        return None
    cells = []
    for fact in facts:
        cells.append([Paragraph(t(tr(fact["label"]).upper()), S["label"]),
                      Paragraph(t(str(fact["value"])[:180]) + ref(fact.get("source")), S["value"])])
    rows = [cells[i:i + columns] for i in range(0, len(cells), columns)]
    rows[-1] += [""] * (columns - len(rows[-1]))
    table = Table(rows, colWidths=[width / columns] * columns, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (0, 0), (-1, -1), 0.4, LINE),
        ("LINEABOVE", (0, 0), (-1, 0), 0.9, NAVY),
        ("TOPPADDING", (0, 0), (-1, -1), 4.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm),
    ]))
    return table


def callout(content: list, kind: str = "note", title: str = "", width: float = CONTENT_W) -> Table:
    """Hervorgehobener Kasten: ``note`` (grau), ``ai`` (KI-Einschätzung, violette Linie), ``alert`` (rot)."""
    color = {"ai": ACCENT_2, "alert": SEVERITY_COLOR["hoch"], "accent": ACCENT}.get(kind)
    head = []
    if title:
        head = [Paragraph(f'<font color="{hexof(color or INK_3)}">{t(tr(title).upper())}</font>', S["label"]),
                Spacer(1, 1.6)]
    box = Table([[head + content]], colWidths=[width])
    style = [("BACKGROUND", (0, 0), (-1, -1), tint(color, 0.06) if color else SOFT),
             ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
             ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10)]
    if color:
        style.append(("LINEBEFORE", (0, 0), (0, -1), 2, color))
    box.setStyle(TableStyle(style))
    return box


def chip(text: str, color: colors.Color, size: float = 6.8, upper: bool = True) -> str:
    """Kennzeichen für Absätze: farbiger Punkt plus Wort (nie nur Farbe), z. B. „● Hoch“."""
    word = t(text)
    return (f'<font name="{SANS}" color="{hexof(color)}" size="{size + 1.4}">●</font>'
            f'<font name="{SANS_SEMI}" size="{size + 0.6}" color="{hexof(INK)}">\u2002{word}</font>')


def severity_chip(severity: str) -> str:
    return chip(SEVERITY_LABEL.get(severity, severity), SEVERITY_COLOR.get(severity, INK_3))


def bullets(items: list[str], style: str = "body") -> list:
    return [Paragraph(f"•&nbsp;&nbsp;{t(text)}", ParagraphStyle("li2", parent=S[style], leftIndent=10,
                                                                    firstLineIndent=-8, spaceAfter=2))
            for text in items if text]


def numbered(items: list[str]) -> list:
    out = []
    for i, text in enumerate(items, 1):
        out.append(Table([[Paragraph(f'<font name="{SERIF_MED}" color="{hexof(ACCENT)}">{i}</font>', S["body"]),
                           Paragraph(t(text), S["body"])]], colWidths=[7 * mm, CONTENT_W - 7 * mm],
                         style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return out


def figure(flow, caption: str, source: str = "", width: float = CONTENT_W, keep: bool = True):
    """Abbildung mit Nummer, Titel und Quelle darunter."""
    state = _STATE.get()
    state.figures += 1
    figure = t(f"Abb. {state.figures}")
    text = f'<font name="{SANS_SEMI}" color="{hexof(NAVY)}">{figure}</font>&nbsp;&nbsp;{t(caption)}'
    if source:
        text += f'<br/><font color="{hexof(INK_3)}">{t("Quelle:")} {t(source)}</font>'
    flows = [flow, Spacer(1, 1.8 * mm), Paragraph(text, S["caption"]), Spacer(1, 4.5 * mm)]
    return KeepTogether(flows) if keep else flows


def framed_image(data: bytes, width: float, height: float | None = None, kind: str = "direct"):
    """Bild mit feiner Rahmenlinie (proportional, wenn nur die Breite feststeht)."""
    from PIL import Image as PILImage
    import io

    try:
        with PILImage.open(io.BytesIO(data)) as probe:
            w, h = probe.size
    except Exception:  # noqa: BLE001 – kaputte Bilder werden ausgelassen
        return Spacer(1, 1)
    if height is None:
        height = width * h / w
    elif kind == "proportional":
        scale = min(width / w, height / h)
        width, height = w * scale, h * scale
    image = Image(io.BytesIO(data), width=width, height=height)
    box = Table([[image]], colWidths=[width], rowHeights=[height], hAlign="LEFT")
    box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return box


def kpi_tiles(items: list[tuple], width: float = CONTENT_W) -> Table:
    """Kennzahlen-Reihe: große Zahl in Serif, Beschriftung darunter, farbige Oberkante (optional)."""
    cols = len(items)
    cells, styles = [], [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                         ("RIGHTPADDING", (0, 0), (-1, -1), 3.5 * mm), ("TOPPADDING", (0, 0), (-1, -1), 5),
                         ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
    for i, item in enumerate(items):
        value, text = item[0], item[1]
        color = item[2] if len(item) > 2 else None
        note = item[3] if len(item) > 3 else ""
        cell = [Paragraph(f'<font name="{SERIF_MED}" size="21" color="{hexof(NAVY)}">{t(value)}</font>',
                          ParagraphStyle("kpi", parent=S["body"], leading=24)),
                Paragraph(t(text), S["small"])]
        if note:
            cell.append(Paragraph(t(note), S["tiny"]))
        cells.append(cell)
        styles.append(("LINEABOVE", (i, 0), (i, 0), 2 if color else 0.9, color or NAVY))
    table = Table([cells], colWidths=[width / cols] * cols, hAlign="LEFT")
    table.setStyle(TableStyle(styles))
    return table


class RatingScale(Flowable):
    """Gesamturteil als Skala 0–100 mit drei Zonen (hoch · mittel · gering) und Markierung beim Prüfwert."""

    def __init__(self, score: int | None, width: float, zones=((0, 50, "hoch", "hohes Risiko"),
                                                              (50, 80, "mittel", "mittleres Risiko"),
                                                              (80, 101, "gering", "geringes Risiko"))):
        super().__init__()
        self.score, self.width, self.zones = score, width, zones
        self.height = 15 * mm

    def wrap(self, avail_w, avail_h):
        return self.width, self.height

    def draw(self):
        c = self.canv
        bar_y, bar_h = 6.4 * mm, 2.6 * mm
        for low, high, key, text in self.zones:
            x1, x2 = self.width * low / 100, self.width * min(high, 100) / 100
            c.setFillColor(tint(RISK_COLOR[key], 0.85))
            c.rect(x1 + (0.6 if low else 0), bar_y, x2 - x1 - (0.6 if low else 0), bar_h, stroke=0, fill=1)
            c.setFillColor(INK_3)
            c.setFont(SANS, 6.6)
            c.drawString(x1 + (1 if low else 0), bar_y - 4 * mm, f"{low}–{min(high, 100)} · {text}")
        if self.score is not None:
            x = max(0.0, min(1.0, self.score / 100)) * self.width
            c.setFillColor(NAVY)
            c.setStrokeColor(WHITE)
            c.setLineWidth(1)
            path = c.beginPath()
            path.moveTo(x, bar_y + bar_h + 0.4)
            path.lineTo(x - 1.8 * mm, bar_y + bar_h + 3.6 * mm)
            path.lineTo(x + 1.8 * mm, bar_y + bar_h + 3.6 * mm)
            path.close()
            c.drawPath(path, stroke=1, fill=1)
            c.rect(x - 0.5, bar_y - 0.6, 1, bar_h + 1.2, stroke=0, fill=1)


def verdict_panel(score: int | None, risk: str | None, summary: str, note: str = "", width: float = CONTENT_W) -> Table:
    """Gesamturteil: Prüfwert groß, Urteil in Worten, Skala, kurze Begründung."""
    color = RISK_COLOR.get(risk or "", INK_3)
    left = [Paragraph("PRÜFWERT", S["label"]),
            Paragraph(f'<font name="{SERIF_MED}" size="34" color="{hexof(NAVY)}">{t("–" if score is None else score)}'
                      f'</font><font size="9" color="{hexof(INK_3)}"> / 100</font>',
                      ParagraphStyle("score", parent=S["body"], leading=38)),
            Paragraph("je höher, desto unauffälliger", S["tiny"])]
    right = [Paragraph("GESAMTURTEIL", S["label"]),
             Paragraph(chip(RISK_LABEL.get(risk or "", "Ohne Bewertung"), color, 9), ParagraphStyle(
                 "verdict", parent=S["body"], fontSize=11, leading=15)),
             Spacer(1, 2), RatingScale(score, width - 46 * mm - 14)]
    if summary:
        right += [Spacer(1, 1), Paragraph(t(summary), S["muted"])]
    if note:
        right += [Spacer(1, 1), Paragraph(t(note), S["small"])]
    table = Table([[left, right]], colWidths=[46 * mm, width - 46 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, -1), SOFT),
                               ("LINEABOVE", (0, 0), (-1, 0), 2, color),
                               ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
                               ("LINEAFTER", (0, 0), (0, 0), 0.4, LINE)]))
    return table


def distribution_bar(counts: dict, width: float, order=SEVERITY_ORDER, colors_map=None, labels_map=None,
                     height: float = 3.2 * mm) -> Drawing:
    """Gestapelte Leiste mit Legende darunter (Zahl + Wort, nie nur Farbe)."""
    colors_map = colors_map or SEVERITY_COLOR
    labels_map = labels_map or SEVERITY_LABEL
    keys = [k for k in order if counts.get(k)]
    total = sum(counts.get(k, 0) for k in keys) or 1
    legend, lx, line = [], 0.0, 0
    for key in keys:
        text = f"{counts[key]} {labels_map.get(key, key)}"
        need = 3.4 * mm + pdfmetrics.stringWidth(text, SANS, 7) + 4.5 * mm
        if lx and lx + need > width:
            lx, line = 0.0, line + 1
        legend.append((key, text, lx, line))
        lx += need
    h = height + 4 * mm + (line + 1) * 4.2 * mm
    d = Drawing(width, h)
    x = 0.0
    for key in keys:
        w = width * counts[key] / total
        d.add(Rect(x, h - height, max(w - 1.2, 1), height, fillColor=colors_map[key], strokeColor=None))
        x += w
    if not keys:
        d.add(Rect(0, h - height, width, height, fillColor=LINE, strokeColor=None))
    for key, text, lx, row in legend:
        y = h - height - 5 * mm - row * 4.2 * mm
        d.add(Rect(lx, y, 2.4 * mm, 2.4 * mm, fillColor=colors_map[key], strokeColor=None))
        d.add(String(lx + 3.4 * mm, y + 0.35 * mm, plain(text), fontName=SANS, fontSize=7, fillColor=INK_2))
    return d


def findings_register(findings: list[dict], width: float = CONTENT_W, compact: bool = False,
                      numbered_from: int | None = None) -> list:
    """Befunde als Register: links Schwere und Bereich, rechts Titel, Sachverhalt, Empfehlung und Belege."""
    out = []
    left_w = 27 * mm
    for i, f in enumerate(findings):
        severity = f.get("severity", "info")
        left = [Paragraph(severity_chip(severity), S["small"]), Spacer(1, 1),
                Paragraph(t(f.get("area") or ""), S["tiny"])]
        if numbered_from is not None:
            left.insert(0, Paragraph(f'<font name="{MONO}" size="7" color="{hexof(INK_3)}">B{numbered_from + i}</font>',
                                     S["tiny"]))
        right = [Paragraph(t(f.get("title", "")) + ref(f.get("sources")), S["h3"])]
        detail = f.get("detail") or ""
        if detail:
            if compact and len(detail) > 220:
                detail = detail[:220].rsplit(" ", 1)[0] + " …"
            right.append(Paragraph(t(detail), S["muted"]))
        if f.get("advice") and not compact:
            right += [Spacer(1, 1.5), Paragraph(f'<font name="{SANS_SEMI}">{t("Empfehlung:")}</font> ' + t(f["advice"]),
                                                S["advice"])]
        urls = list(dict.fromkeys(u for u in (source_link(n) for n in (f.get("sources") or [])) if u))
        if urls:  # Belege als echte Links: ein Klick öffnet die Fundstelle
            right.append(Paragraph("\u2003".join(href(u, short_url(u, 56)) for u in urls[:3]),
                                   ParagraphStyle("flink", parent=S["small"], spaceBefore=1.5)))
        row = Table([[left, right]], colWidths=[left_w, width - left_w])
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                 ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                                 ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE)]))
        out.append(row)
    return out


def finding_matrix(findings: list[dict], width: float = CONTENT_W) -> Drawing | None:
    """Befundmatrix: Bereiche × Schwere, Feldstärke nach Anzahl – zeigt auf einen Blick, wo es brennt."""
    areas: dict[str, dict[str, int]] = {}
    for f in findings:
        area = f.get("area") or "Sonstiges"
        areas.setdefault(area, {})
        areas[area][f["severity"]] = areas[area].get(f["severity"], 0) + 1
    if len(areas) < 2:
        return None
    order = [s for s in SEVERITY_ORDER if any(a.get(s) for a in areas.values())]

    def weight(item):
        return tuple(-item[1].get(s, 0) for s in SEVERITY_ORDER)
    rows = sorted(areas.items(), key=weight)[:16]
    label_w, head_h, row_h = 40 * mm, 7 * mm, 5.6 * mm
    cell_w = min((width - label_w - 22 * mm) / len(order), 24 * mm)
    height = head_h + row_h * len(rows) + 2
    d = Drawing(width, height)
    for j, sev in enumerate(order):
        x = label_w + j * cell_w
        d.add(String(x + cell_w / 2, height - 4.6 * mm, tr(SEVERITY_LABEL[sev]).upper(), fontName=SANS_MED, fontSize=6.4,
                     fillColor=INK_3, textAnchor="middle"))
    d.add(String(label_w + len(order) * cell_w + 4 * mm, height - 4.6 * mm, "GESAMT", fontName=SANS_MED,
                 fontSize=6.4, fillColor=INK_3))
    peak = max(v for a in areas.values() for v in a.values())
    for i, (area, counts) in enumerate(rows):
        y = height - head_h - (i + 1) * row_h
        d.add(Line(0, y, label_w + len(order) * cell_w + 18 * mm, y, strokeColor=LINE, strokeWidth=0.3))
        d.add(String(0, y + 1.8 * mm, shorten(area, SANS, 7.6, label_w - 3 * mm), fontName=SANS, fontSize=7.6,
                     fillColor=INK))
        for j, sev in enumerate(order):
            value = counts.get(sev, 0)
            x = label_w + j * cell_w
            if value:
                strength = 0.28 + 0.72 * (value / peak) ** 0.8
                d.add(Rect(x + 1, y + 0.8, cell_w - 2, row_h - 1.6, fillColor=tint(SEVERITY_COLOR[sev], strength),
                           strokeColor=None))
                d.add(String(x + cell_w / 2, y + 1.8 * mm, str(value), fontName=SANS_SEMI, fontSize=7.4,
                             fillColor=WHITE if strength > 0.62 and sev in ("hoch", "info", "ok") else INK,
                             textAnchor="middle"))
            else:
                d.add(String(x + cell_w / 2, y + 1.8 * mm, "·", fontName=SANS, fontSize=7.4, fillColor=LINE,
                             textAnchor="middle"))
        d.add(String(label_w + len(order) * cell_w + 4 * mm, y + 1.8 * mm, str(sum(counts.values())),
                     fontName=SANS_SEMI, fontSize=7.6, fillColor=NAVY))
    return d


def markdown_flowables(text: str) -> list:
    """Notizen und KI-Texte: Überschriften, Aufzählungen, Absätze, **Fettdruck**, Tabellen."""
    out, paragraph = [], []
    lines = (text or "").replace("\r\n", "\n").split("\n")

    def flush():
        if paragraph:
            out.append(Paragraph(t(" ".join(paragraph)), S["body"]))
            out.append(Spacer(1, 3))
            paragraph.clear()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        heading = re.match(r"^(#{1,4})\s+(.*)", stripped)
        bullet = re.match(r"^([-*•]|\d+[.)])\s+(.*)", stripped)
        if stripped.startswith("```"):
            flush()
            code_lines = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index])
                index += 1
            index += 1
            out += [code_block("\n".join(code_lines[:80])), Spacer(1, 4)]
            continue
        if not stripped:
            flush()
        elif heading:
            flush()
            out += [Spacer(1, 2), Paragraph(t(heading.group(2)), S["h3"])]
        elif stripped.startswith("|") and index + 1 < len(lines) and re.match(r"^\s*\|?[\s:|-]+\|?\s*$",
                                                                               lines[index + 1]):
            flush()
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                if not re.match(r"^\s*\|?[\s:|-]+\|?\s*$", lines[index]):
                    rows.append([c.strip() for c in lines[index].strip().strip("|").split("|")])
                index += 1
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            out += [data_table(rows[0], rows[1:]), Spacer(1, 4)]
            continue
        elif bullet:
            flush()
            marker = "•" if not bullet.group(1)[0].isdigit() else bullet.group(1)
            out.append(Paragraph(f"{escape(marker)}&nbsp;&nbsp;{t(bullet.group(2))}", S["li"]))
        else:
            paragraph.append(stripped)
        index += 1
    flush()
    return out


def code_block(text: str, width: float = CONTENT_W) -> Table:
    """Quelltext aus Berichten: Monospace auf ruhiger Fläche, Zeilenumbrüche bleiben."""
    body = escape(text.rstrip()).replace(" ", "&nbsp;").replace("\n", "<br/>")
    para = Paragraph(_fallback(body) or "&nbsp;", ParagraphStyle("code", parent=S["small"], fontName=MONO, fontSize=7.6,
                                                                leading=10.4, textColor=INK))
    box = Table([[para]], colWidths=[width])
    box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEBEFORE", (0, 0), (0, -1), 1.6, LINE)]))
    return box


def legal_block(text: str, title: str = "Rechtlicher Hinweis") -> list:
    return [CondPageBreak(40 * mm), Spacer(1, 5 * mm), callout([p(text, "small")], "note", title)]


def reading_guide(rows: list[tuple[str, str]]) -> Table:
    """Lesehilfe: kurze Erklärungen, wie der Bericht zu lesen ist."""
    data = [[Paragraph(markup(k), S["cellb"]), Paragraph(markup(v), S["small"])] for k, v in rows]
    return booktabs(data, [42 * mm, CONTENT_W - 42 * mm], head=False)


def severity_legend() -> str:
    return "&nbsp;&nbsp;&nbsp;".join(severity_chip(s) for s in SEVERITY_ORDER)


def monogram(name: str, size: float = 16 * mm) -> Drawing:
    parts = [x for x in str(name).split() if x]
    letters = (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper() if parts else "?"
    d = Drawing(size, size)
    d.add(Rect(0, 0, size, size, fillColor=NAVY, strokeColor=None))
    d.add(String(size / 2, size / 2 - size / 7, plain(letters), fontName=SERIF_MED, fontSize=size / 2.3,
                 fillColor=WHITE, textAnchor="middle"))
    return d


def ring(value: int | None, color: colors.Color, caption: str, size: float = 26 * mm, suffix: str = "") -> Drawing:
    """Schlanker Ring für Anteile (Übereinstimmung, Rhythmus) – Zahl in Serif, Beschriftung darunter."""
    from reportlab.graphics.shapes import Wedge

    d = Drawing(size, size)
    c = size / 2
    d.add(Circle(c, c, c, fillColor=LINE_2, strokeColor=None))
    if value:
        d.add(Wedge(c, c, c, 90 - 360 * max(0, min(value, 100)) / 100, 90, fillColor=color, strokeColor=None))
    d.add(Circle(c, c, c - 2.2 * mm, fillColor=WHITE, strokeColor=None))
    d.add(String(c, c - 1 * mm, ("–" if value is None else str(value)) + suffix, fontName=SERIF_MED,
                 fontSize=size / 3.9, fillColor=NAVY, textAnchor="middle"))
    d.add(String(c, c - 5.4 * mm, plain(caption), fontName=SANS, fontSize=5.8, fillColor=INK_3, textAnchor="middle"))
    return d


NODE_COLOR = {"domain": "#2a78d6", "subdomain": "#5598e7", "ip": "#6250d6", "mail": "#1baf7a", "ns": "#7c8494",
              "registrar": "#a3a29b", "ca": "#a3a29b", "network": "#6250d6", "company": "#2457c5",
              "sanction": "#d03b3b", "lookalike": "#eb6834", "person": "#e87ba4", "file": "#2a78d6",
              "place": "#d03b3b"}
NODE_LABEL = {"domain": "Domain", "subdomain": "Subdomain", "ip": "IP-Adresse", "mail": "Mailserver",
              "ns": "Nameserver", "registrar": "Registrar", "ca": "Zertifizierer", "network": "Netz",
              "company": "Firma", "sanction": "Sanktionslisteneintrag", "lookalike": "Verwechselbare Domain",
              "person": "Person", "file": "Datei", "place": "Ort"}


def graph_drawing(graph: dict, root: str | None, width: float = CONTENT_W, height: float = 96 * mm) -> Drawing | None:
    """Beziehungsgeflecht: Mittelpunkt, direkte Verbindungen innen, weitere außen, Legende der Arten."""
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    edges = [e for e in graph.get("edges") or [] if e["from"] in nodes and e["to"] in nodes]
    if len(nodes) < 2:
        return None
    root = root if root in nodes else next(iter(nodes))
    near = [n for n in nodes if n != root and any({e["from"], e["to"]} == {root, n} for e in edges)][:12]
    far = [n for n in nodes if n != root and n not in near][:16]
    legend_h = 8 * mm
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, fillColor=SOFT, strokeColor=None))
    cx, cy = width / 2, (height + legend_h) / 2
    area_h = height - legend_h
    pos = {root: (cx, cy)}
    for ring_no, items, rx, ry in ((1, near, width * 0.24, area_h * 0.29), (2, far, width * 0.42, area_h * 0.41)):
        for i, node in enumerate(items):
            angle = 2 * math.pi * i / max(len(items), 1) + (0.3 if ring_no == 2 else -math.pi / 2)
            pos[node] = (cx + rx * math.cos(angle), cy + ry * math.sin(angle))
    for edge in edges:
        if edge["from"] in pos and edge["to"] in pos:
            (x1, y1), (x2, y2) = pos[edge["from"]], pos[edge["to"]]
            alert = "sanction" in (nodes[edge["from"]]["kind"], nodes[edge["to"]]["kind"])
            d.add(Line(x1, y1, x2, y2, strokeColor=SEVERITY_COLOR["hoch"] if alert else colors.HexColor("#b9c0cc"),
                       strokeWidth=1 if alert else 0.6))
    for node_id, (x, y) in pos.items():
        node = nodes[node_id]
        color = NAVY if node_id == root else colors.HexColor(NODE_COLOR.get(node["kind"], "#2457c5"))
        r = 2.9 * mm if node_id == root else 1.7 * mm
        d.add(Circle(x, y, r + 1.1, fillColor=WHITE, strokeColor=None))
        d.add(Circle(x, y, r, fillColor=color, strokeColor=None))
        size = 7.6 if node_id == root else 6.6
        font = SANS_SEMI if node_id == root else SANS
        text = shorten(node["label"], font, size, 44 * mm)
        w = pdfmetrics.stringWidth(text, font, size)
        ly = y - r - 3.4 * mm
        d.add(Rect(x - w / 2 - 1.2, ly - 1.2, w + 2.4, size + 1.6, fillColor=colors.Color(1, 1, 1, alpha=0.85),
                   strokeColor=None))
        d.add(String(x, ly, text, fontName=font, fontSize=size, fillColor=INK, textAnchor="middle"))
    kinds = list(dict.fromkeys(nodes[n]["kind"] for n in pos if n != root))
    lx = 4 * mm
    for kind in kinds[:8]:
        text = NODE_LABEL.get(kind, kind)
        d.add(Circle(lx + 1.2 * mm, 3.6 * mm, 1.2 * mm, fillColor=colors.HexColor(NODE_COLOR.get(kind, "#2457c5")),
                     strokeColor=None))
        d.add(String(lx + 3.4 * mm, 2.7 * mm, text, fontName=SANS, fontSize=6.6, fillColor=INK_2))
        lx += 3.4 * mm + pdfmetrics.stringWidth(text, SANS, 6.6) + 5 * mm
        if lx > width - 30 * mm:
            break
    return d


def sources_table(sources: list[dict], width: float = CONTENT_W) -> Table:
    """Quellenverzeichnis: Nummer (Sprungziel der Belegmarken), Fundstelle mit Link, Quelle, Abrufzeit."""
    rows = [[Paragraph(f'{anchor(s["n"])}<font name="{MONO}" color="{hexof(ACCENT)}">[{s["n"]}]</font>', S["cell"]),
             Paragraph(f'<link href="{escape(s.get("url") or "", {chr(34): "&quot;"})}" color="{hexof(INK)}">'
                       f'{t(s.get("title") or s.get("url") or "")}</link><br/><font name="{MONO}" size="6.4" '
                       f'color="{hexof(INK_3)}">{t(_short_url(s.get("url") or ""))}</font>', S["cell"]),
             Paragraph(t(s.get("source_name", "")), S["small"]),
             Paragraph(t(date(s.get("retrieved_at"))), S["small"])] for s in sources]
    head = [Paragraph(h, S["head"]) for h in ("NR.", "FUNDSTELLE", "QUELLE", "ABGERUFEN")]
    return booktabs([head] + rows, [w * width / 100 for w in (8, 56, 20, 16)])


def _short_url(url: str) -> str:
    url = re.sub(r"^https?://(www\.)?", "", url)
    return url if len(url) <= 90 else url[:88] + "…"


def polygon_arrow(x: float, y: float, size: float, color) -> Polygon:
    return Polygon([x, y - size / 2, x + size, y, x, y + size / 2], fillColor=color, strokeColor=None)


def cover_strip(cells: list[tuple[str, str]], accent: colors.Color | None = None, width: float = CONTENT_W) -> Table:
    """Kurzurteil auf dem Deckblatt: Beschriftung über Wert, nebeneinander, Linie in der Urteilsfarbe darüber."""
    row = [[Paragraph(t(tr(k).upper()), S["label"]), Paragraph(markup(v), ParagraphStyle(
        "strip", parent=S["body"], fontSize=10, leading=13.5))] for k, v in cells]
    table = Table([row], colWidths=[width / len(cells)] * len(cells), hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (0, 0), (-1, 0), 2, accent or NAVY),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 3 * mm),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    return table


def chart_figures(charts: list[dict], width: float = CONTENT_W, per_row: int = 2, source: str = "") -> list:
    """Diagramme als nummerierte Abbildungen (Vektorgrafik), zwei nebeneinander."""
    from .charts import draw

    specs = [dict(c["spec"], _source=c.get("source") or source) for c in charts if c.get("spec")]
    if not specs:
        return []
    out, row = [], []
    gap = 8 * mm
    wide = [s for s in specs if s.get("type") in ("balken", "anteile") or len(s.get("labels") or []) > 14]
    narrow = [s for s in specs if s not in wide]
    for spec in wide:
        try:
            out.append(figure(draw(spec, width), spec.get("title", ""), spec["_source"]))
        except Exception:  # noqa: BLE001 – ein kaputtes Diagramm darf den Bericht nicht verhindern
            continue
    per_row = 1 if len(narrow) == 1 else per_row
    cell_w = (width - (per_row - 1) * gap) / per_row
    for spec in narrow:
        try:
            row.append(figure(draw(spec, cell_w, 50 * mm if per_row > 1 else 62 * mm), spec.get("title", ""), spec["_source"],
                              cell_w, keep=False))
        except Exception:  # noqa: BLE001
            continue
        if len(row) == per_row:
            out.append(_figure_row(row, cell_w, gap))
            row = []
    if row:
        out.append(_figure_row(row + [""] * (per_row - len(row)), cell_w, gap))
    return out


def _figure_row(cells: list, cell_w: float, gap: float) -> Table:
    widths = [cell_w + (gap if i < len(cells) - 1 else 0) for i in range(len(cells))]
    table = Table([cells], colWidths=widths, hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return table


class RuleFlowable(Flowable):
    """Kurze Akzentlinie unter einem Titel."""

    def __init__(self, width: float = 18 * mm, color=None, thickness: float = 2):
        super().__init__()
        self.rule_w, self.color, self.thickness = width, color or ACCENT, thickness

    def wrap(self, avail_w, avail_h):
        return self.rule_w, self.thickness + 1

    def draw(self):
        self.canv.setStrokeColor(self.color)
        self.canv.setLineWidth(self.thickness)
        self.canv.line(0, self.thickness / 2, self.rule_w, self.thickness / 2)
