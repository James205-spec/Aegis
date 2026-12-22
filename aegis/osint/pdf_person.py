"""PDF der Personenprüfung: je Kandidat eine gestaltete Personen-Akte.

Aufbau:
  Deckblatt   Name, Karte mit Standort und Wohnorten, Kurzurteil (Kandidaten, beste Übereinstimmung, Prüftiefe)
  Seite 2     Inhalt und Lesehilfe (Sicherheitsstufen, Belege, was Ægis bewusst nicht tut)
  Kapitel 1   Ausgangslage und Kandidaten im Vergleich
  je Kandidat Profil mit Übereinstimmung und Begründung, Eckdaten mit Sicherheitsstufe, Familienstand (nur mit
              wörtlichem Beleg), Zeitstrahl, Funktionen und Beteiligungen, Diagramme, Verbindungen als Geflecht und
              Liste, Firmen, Fundstellen auf Websites, Presse, Bilder, Rückwärtssuche, Sanktionslisten
  danach      Gleicher Nachname in der Umgebung, Presse ohne Zuordnung, Lokalzeitungen, bewusst Weggelassenes
"""
from __future__ import annotations

import base64
import datetime as dt

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import KeepTogether, PageBreak, Spacer, Table, TableStyle

from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports.design import (ACCENT, CONTENT_W, INK, INK_2, INK_3, LINE, NAVY, S, SEVERITY_COLOR, Sections,
                              data_table, graph_drawing, hexof)
from .pdf import chart_images, scout_block

_t, _p, _link, _iso_de = D.t, D.p, D.link, D.iso_de

CONF_COLOR = {"amtlich": colors.HexColor("#0c8f5f"), "selbst": colors.HexColor("#2457c5"),
              "presse": colors.HexColor("#6250d6"), "wikidata": colors.HexColor("#c98500"),
              "hinweis": colors.HexColor("#ec835a")}
CONF_LABEL = {"amtlich": "Amtlich belegt", "selbst": "Selbstauskunft", "presse": "Presse", "wikidata": "Wikidata",
              "hinweis": "Hinweis, unbestätigt"}
CONF_ORDER = ("amtlich", "selbst", "presse", "wikidata", "hinweis")
SERIES_FUNKTION, SERIES_BETEILIGUNG = colors.HexColor("#2a78d6"), colors.HexColor("#1baf7a")

GUIDE_PERSON = [
    ("Sicherheitsstufen", "&nbsp;&nbsp;".join(D.chip(CONF_LABEL[k], CONF_COLOR[k], 6.4) for k in CONF_ORDER)
     + "<br/>Jede Angabe trägt, woher sie stammt: amtlich (Handelsregister), Selbstauskunft (eigene Website), "
       "Presse, Wikidata oder ein unbestätigter Hinweis."),
    ("Übereinstimmung", "Wie gut ein Kandidat zur Suche passt – nach Name, Wohnort, Entfernung zum Standort und "
                        "Jahrgang. Ab 75 % gilt die Zuordnung als wahrscheinlich."),
    ("Belege [n]", "Die blauen Nummern verweisen auf das Quellenverzeichnis im Anhang – mit Link und Abrufzeit."),
    ("Bewusst nicht", "Keine Gesichtserkennung, keine sozialen Netzwerke, keine Personensuchmaschinen, kein "
                      "Familienstand aus Indizien. Gleicher Nachname ist höchstens ein Hinweis."),
]


def _conf(conf: str | None) -> str:
    """Sicherheitsstufe als Farbmarke mit Wort – nie nur Farbe."""
    if not conf:
        return ""
    return D.chip(CONF_LABEL.get(conf, conf), CONF_COLOR.get(conf, INK_3), 6)


def _src(n) -> str:
    return D.ref(n)


def _match_color(value: int) -> colors.Color:
    return CONF_COLOR["amtlich"] if value >= 75 else CONF_COLOR["hinweis"] if value >= 50 else INK_3


def match_ring(value: int, size: float = 26 * mm):
    return D.ring(value, _match_color(value), "Übereinstimmung", size, " %")


def monogram(name: str, size: float = 16 * mm):
    return D.monogram(name, size)


def confidence_bar(counts: dict, width: float):
    if not any(counts.get(k) for k in CONF_ORDER):
        return None
    return D.distribution_bar(counts, width, order=CONF_ORDER, colors_map=CONF_COLOR, labels_map=CONF_LABEL)


def timeline_drawing(items: list[dict], width: float = CONTENT_W) -> Drawing | None:
    """Zeitstrahl der Funktionen und Beteiligungen laut Handelsregister."""
    rows = [i for i in items if i.get("start")][:14]
    if not rows:
        return None
    now = dt.date.today().year + 1
    first = min(int(r["start"][:4]) for r in rows)
    start = max(first - 1, now - 40)
    span = max(now - start, 4)
    label_w, row_h, top = 60 * mm, 7.6 * mm, 7 * mm
    track_w = width - label_w - 4 * mm
    height = top + row_h * len(rows) + 8 * mm

    def x_of(iso: str, fallback: float) -> float:
        if not iso:
            return fallback
        year, month = int(iso[:4]), int(iso[5:7] or 1) if len(iso) >= 7 else 1
        return label_w + max(0.0, min(1.0, (year + (month - 1) / 12 - start) / span)) * track_w

    d = Drawing(width, height)
    step = 10 if span > 24 else 5 if span > 10 else 2
    year = (start // step + 1) * step
    while year <= now:
        x = label_w + (year - start) / span * track_w
        d.add(Line(x, 7 * mm, x, height - top + 1.5 * mm, strokeColor=D.LINE_2, strokeWidth=0.5))
        d.add(String(x, height - top + 3 * mm, str(year), fontName=D.SANS, fontSize=6.6, fillColor=INK_3,
                     textAnchor="middle"))
        year += step
    this = label_w + (dt.date.today().year + dt.date.today().timetuple().tm_yday / 366 - start) / span * track_w
    d.add(Line(this, 7 * mm, this, height - top + 1.5 * mm, strokeColor=NAVY, strokeWidth=0.6, strokeDashArray=[1.5, 1.5]))
    d.add(String(this, height - top + 3 * mm, "heute", fontName=D.SANS_MED, fontSize=6.2, fillColor=NAVY,
                 textAnchor="middle"))
    for i, row in enumerate(rows):
        y = height - top - (i + 1) * row_h + 1.6 * mm
        d.add(Line(0, y - 1.6 * mm, width, y - 1.6 * mm, strokeColor=D.LINE_2, strokeWidth=0.3))
        d.add(String(0, y + 2.6 * mm, D.shorten(row["label"], D.SANS_SEMI, 7.2, label_w - 3 * mm),
                     fontName=D.SANS_SEMI, fontSize=7.2, fillColor=INK))
        d.add(String(0, y - 0.3 * mm, D.plain(f"{row['role']} · {row['start'][:4]}–"
                                              f"{row['end'][:4] if row['end'] else 'heute'}"),
                     fontName=D.SANS, fontSize=6.2, fillColor=INK_3))
        x1 = x_of(row["start"], label_w)
        x2 = x_of(row["end"], label_w + track_w) if row.get("end") else this
        color = SERIES_BETEILIGUNG if row.get("kind") == "beteiligung" else SERIES_FUNKTION
        d.add(Rect(x1, y, max(x2 - x1, 1.5), 3.2 * mm, rx=1.2, ry=1.2, fillColor=color, strokeColor=None))
        if not row.get("end"):
            d.add(Polygon([x2, y - 0.3 * mm, x2 + 2.2 * mm, y + 1.6 * mm, x2, y + 3.5 * mm], fillColor=color,
                          strokeColor=None))
    lx = label_w
    for color, text in ((SERIES_FUNKTION, "Funktion"), (SERIES_BETEILIGUNG, "Beteiligung"), (None, "Pfeil: läuft noch")):
        if color is not None:
            d.add(Rect(lx, 1.6 * mm, 2.4 * mm, 2.4 * mm, fillColor=color, strokeColor=None))
            lx += 3.4 * mm
        d.add(String(lx, 2 * mm, text, fontName=D.SANS, fontSize=6.8, fillColor=INK_2))
        lx += pdfmetrics.stringWidth(text, D.SANS, 6.8) + 6 * mm
    return d


def _box(content: list, width: float = CONTENT_W, color: colors.Color | None = None, dashed: bool = False):
    box = D.callout(content, "note", width=width)
    if color:
        box.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 2, color),
                                 ("BACKGROUND", (0, 0), (-1, -1), D.tint(color, 0.06))]))
    if dashed:
        box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE, None, (2, 2)),
                                 ("BACKGROUND", (0, 0), (-1, -1), colors.white)]))
    return box


def family_box(family: dict, width: float):
    if family.get("status"):
        content = [Paragraph("FAMILIENSTAND", S["label"]), Spacer(1, 1.5),
                   Paragraph(f'<font name="{D.SERIF_MED}" size="11">{_t(family["status"])}</font>', S["value"])]
        if family.get("quote"):
            content += [Spacer(1, 2), Paragraph(f"„{_t(family['quote'])}“", S["quote"])]
        content += [Spacer(1, 2), Paragraph(_conf(family.get("confidence")) + _src(family.get("source")), S["small"])]
        return _box(content, width, CONF_COLOR.get(family.get("confidence"), INK_3))
    return _box([Paragraph("FAMILIENSTAND", S["label"]), Spacer(1, 1.5),
                 Paragraph(f'<font name="{D.SERIF_MED}" size="11">Keine öffentliche Angabe</font>', S["value"]),
                 Spacer(1, 1.5),
                 _p(family.get("note") or "Ægis nennt den Familienstand nur, wenn eine öffentliche Quelle ihn "
                    "ausdrücklich angibt – nie aus Indizien wie Nachnamen.", "small")], width, dashed=True)


def _facts(cand: dict, width: float) -> Table | None:
    facts = [f for f in cand.get("facts") or [] if f.get("value") not in (None, "")][:12]
    if not facts:
        return None
    cells = [[Paragraph(_t(D.tr(f["label"]).upper()), S["label"]),
              Paragraph(_t(str(f["value"])[:140]) + _src(f.get("source")), S["value"]),
              Paragraph(_conf(f.get("confidence")), S["tiny"])] for f in facts]
    rows = [cells[i:i + 2] for i in range(0, len(cells), 2)]
    rows[-1] += [""] * (2 - len(rows[-1]))
    table = Table(rows, colWidths=[width / 2] * 2)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (0, 0), (-1, -1), 0.4, LINE),
        ("LINEABOVE", (0, 0), (-1, 0), 0.9, NAVY),
        ("TOPPADDING", (0, 0), (-1, -1), 4.4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5.4),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm)]))
    return table


def _thumb(data_url: str, width: float, height: float):
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1])
        return D.framed_image(raw, width, height, "proportional")
    except Exception:  # noqa: BLE001 – ein kaputtes Vorschaubild darf den Bericht nicht verhindern
        return Spacer(1, 1)


def gallery(images: list[dict], reference: dict | None, per_row: int = 4) -> list:
    cell_w = CONTENT_W / per_row
    cells = []
    if reference and reference.get("thumb"):
        meta = [reference.get("taken") and f"Aufgenommen {reference['taken']}", reference.get("camera"),
                (f"Aufnahmeort {reference['distance_km']:.0f} km vom Standort" if reference.get("distance_km") is not None
                 else "mit GPS-Position") if reference.get("gps") else "ohne GPS-Position"]
        cells.append([_thumb(reference["thumb"], cell_w - 4 * mm, (cell_w - 4 * mm) * 0.75), Spacer(1, 1.2 * mm),
                      Paragraph(f'<font name="{D.SANS_SEMI}">Ihr Referenzbild</font> · nur Metadaten<br/>'
                                + _t(" · ".join(m for m in meta if m)), S["tiny"])])
    for img in images[:11]:
        lines = [f'<font name="{D.SANS_SEMI}">{_t(img["id"])}</font> · {_t(img.get("kind_label", ""))}']
        if img.get("alt"):
            lines.append(f"„{_t(img['alt'][:90])}“")
        elif img.get("kind") == "beim_namen" and img.get("context"):
            lines.append(f"Daneben: „{_t(img['context'][:80])}“")
        lines.append(_t(img.get("host", "")) + _src(img.get("source")) + "<br/>" + _conf(img.get("confidence")))
        cells.append([_thumb(img.get("thumb", ""), cell_w - 4 * mm, (cell_w - 4 * mm) * 0.75), Spacer(1, 1.2 * mm),
                      Paragraph("<br/>".join(lines), S["tiny"])])
    if not cells:
        return []
    rows = [cells[i:i + per_row] for i in range(0, len(cells), per_row)]
    rows[-1] += [""] * (per_row - len(rows[-1]))
    table = Table(rows, colWidths=[cell_w] * per_row, hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return [table, _p("Zuordnung über Bildunterschrift, Teamkarte, Dateiname, Wikidata oder Arbeitsort, nie über das "
                      "Gesicht. Ob eine abgebildete Person die gesuchte ist, entscheidet Ægis nicht.", "small")]


def reverse_table(cand: dict) -> list:
    """Rückwärtssuche: Seiten mit demselben Foto – mit Namensnennung zuerst."""
    info = cand.get("image_search") or {}
    if not info.get("reverse"):
        return []
    status = {"stock": "Bildagentur", "own": "eigene Website"}
    rows = [[Paragraph(f'<link href="{_t(x["url"])}" color="{hexof(ACCENT)}">{_t(x["host"])}</link>'
                       + (f"<br/>{_t(x['title'][:90])}" if x.get("title") else ""), S["cell"]),
             f"Foto {x['image']}", "gleiches Bild" if x.get("match") == "voll" else "Ausschnitt",
             Paragraph((status.get(x["kind"]) or (D.chip("nennt den Namen", CONF_COLOR["hinweis"], 6.2)
                                                  + (f"<br/>und {_t(', '.join(x['anchors']))}" if x.get("anchors") else "")
                                                  if x["named"] else "ohne Namensnennung" if x["opened"]
                                                  else "nicht geöffnet")) + _src(x.get("source")), S["cell"])]
            for x in (cand.get("image_trail") or [])[:12]]
    note = (f"{info['searched']} Foto(s) gesucht, {info['pages']} Fundstelle(n), davon {info['named']} mit vollem "
            "Namen." + (f" {info['social']} Treffer in sozialen Netzwerken nur gezählt, nicht geöffnet." if info.get("social")
                        else "") + (f" {info['ignored_similar']} „ähnlich aussehende“ Bilder verworfen (kein "
                                    "Gesichtsabgleich)." if info.get("ignored_similar") else ""))
    out: list = D.subhead("Rückwärtssuche: dasselbe Foto auf anderen Seiten",
                          [data_table(["Seite", "Bild", "Treffer", "Ergebnis"], rows, [44, 12, 16, 28])] if rows else None)
    return out + [Spacer(1, 1.5), _p(note, "small")]


def candidate_profile(cand: dict, section: dict) -> list:
    """Kopf der Personen-Akte: Bild oder Monogramm, Name, Ort, Übereinstimmung, Begründung, Eckdaten, Familienstand."""
    sub = " · ".join(x for x in [cand.get("city"), cand.get("birth_year") and f"Jahrgang {cand['birth_year']}",
                                 cand.get("distance_km") is not None and f"{cand['distance_km']:.0f} km vom Standort"
                                 or ""] if x)
    tags = [D.chip("im Handelsregister aktiv", CONF_COLOR["amtlich"], 6.4) if cand.get("active")
            else D.chip("keine aktive Funktion", INK_3, 6.4),
            D.chip("Treffer auf Sanktionsliste", SEVERITY_COLOR["hoch"], 6.4) if cand.get("sanctions")
            else D.chip("keine Sanktionstreffer", SEVERITY_COLOR["ok"], 6.4)]
    portrait = next((i for i in cand.get("images") or [] if i["id"] == cand.get("portrait") and i.get("thumb")), None)
    head = Table([[_thumb(portrait["thumb"], 20 * mm, 24 * mm) if portrait else monogram(cand["name"], 20 * mm),
                   [Paragraph(f"PERSONEN-AKTE · KANDIDAT {cand['n']}", S["label"]),
                    Paragraph(_t(cand["name"]), S["h1"]), Paragraph(_t(sub), S["muted"]), Spacer(1, 2),
                    Paragraph("&nbsp;&nbsp;&nbsp;".join(tags), S["small"])],
                   match_ring(cand.get("match") or 0, 26 * mm)]],
                 colWidths=[25 * mm, CONTENT_W - 55 * mm, 30 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * mm)]))
    out: list = [head, Spacer(1, 3 * mm)]
    if cand.get("reasons"):
        out += [Paragraph("WARUM DIESER KANDIDAT", S["label"]), Spacer(1, 1),
                Paragraph("&nbsp;&nbsp;·&nbsp;&nbsp;".join(f'<font color="{hexof(CONF_COLOR["amtlich"])}">✓</font> '
                                                           f"{_t(r)}" for r in cand["reasons"]), S["small"]),
                Spacer(1, 4 * mm)]
    left_w, right_w = CONTENT_W * 0.6 - 3 * mm, CONTENT_W * 0.4 - 3 * mm
    facts = _facts(cand, left_w)
    side: list = [family_box(cand.get("family") or {}, right_w), Spacer(1, 4 * mm)]
    bar = confidence_bar(cand.get("confidence_counts") or {}, right_w)
    if bar:
        side += [Paragraph("SICHERHEIT DER AUSSAGEN", S["label"]), Spacer(1, 1.5), bar]
    grid = Table([[facts or "", side]], colWidths=[left_w + 6 * mm, right_w])
    grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (0, 0), 6 * mm), ("RIGHTPADDING", (1, 0), (1, 0), 0)]))
    return out + [grid]


def relations_table(relations: list[dict]) -> Table | None:
    if not relations:
        return None
    rows = []
    for r in relations[:16]:
        basis = _t(r.get("basis") or "")
        if r.get("quote"):
            basis = f'<font name="{D.SERIF_IT}">„{_t(r["quote"])}“</font><br/>{basis}'
        rows.append([Paragraph(f'<font name="{D.SANS_SEMI}">{_t(r["name"])}</font>', S["cell"]),
                     Paragraph(_t(r["relation"]), S["cell"]),
                     Paragraph(_conf(r.get("confidence")) + _src(r.get("source")), S["cell"]),
                     Paragraph(basis, S["cell"])])
    return data_table(["Name", "Beziehung", "Sicherheit", "Grundlage"], rows, [22, 16, 18, 44])


def _part(title: str, flows: list) -> list:
    return D.subhead(title, flows)


def candidate_story(sec: Sections, cand: dict, section: dict) -> list:
    out: list = sec.head(f"{cand['name']}" + (f" ({cand['city']})" if cand.get("city") else ""),
                         f"Personen-Akte · Kandidat {cand['n']} · Übereinstimmung {cand.get('match', 0)} % · jede "
                         "Angabe mit Sicherheitsstufe und Beleg")
    out += candidate_profile(cand, section)
    for f in cand.get("findings") or []:
        out += [Spacer(1, 3 * mm), D.callout([Paragraph(f'<font name="{D.SANS_SEMI}">{_t(f["title"])}</font>',
                                                        S["value"]), _p(f.get("detail") or "", "small")], "alert")]
    line = timeline_drawing(cand.get("timeline") or [])
    if line:
        out += [Spacer(1, 3 * mm), D.figure(line, "Zeitstrahl laut Handelsregister – Funktionen und Beteiligungen",
                                            "Handelsregister über OpenRegister")]
    if cand.get("positions"):
        out += _part("Funktionen", [data_table(
            ["Firma", "Funktion", "Zeitraum", "Status"],
            [[p["company"], p["role"], f"{_iso_de(p['since']) if p['since'] else '?'} – "
              f"{_iso_de(p['until']) if p['until'] else 'heute'}",
              Paragraph(D.chip("aktiv", CONF_COLOR["amtlich"], 6.4), S["cell"]) if p["active"] else "beendet"]
             for p in cand["positions"][:14]], [38, 24, 26, 12])])
    if cand.get("holdings"):
        out += _part("Beteiligungen", [data_table(
            ["Firma", "Art", "Anteil", "Zeitraum"],
            [[h["company"], h["relation"], f"{h['share']:g} %" if h.get("share") is not None else "–",
              f"{_iso_de(h['since']) if h['since'] else '?'} – {_iso_de(h['until']) if h['until'] else 'heute'}"]
             for h in cand["holdings"][:14]], [42, 20, 12, 26], {2})])
    charts = [c for c in cand.get("charts") or [] if c.get("spec")]
    if charts:
        out += _part("Grafiken", chart_images([{**c, "source": "Handelsregister über OpenRegister" if c.get("key") !=
                                                "sicherheit" else "Belege dieser Personen-Akte"} for c in charts]))
    drawing = graph_drawing(cand.get("graph") or {}, (cand.get("graph") or {}).get("root"), height=80 * mm)
    if drawing or cand.get("relations"):
        flows: list = []
        if drawing:
            flows.append(D.figure(drawing, f"Verbindungen von {cand['name']} – Firmen und Personen"))
        table = relations_table(cand.get("relations") or [])
        flows.append(table if table else _p("Keine belegten Verbindungen gefunden.", "muted"))
        flows += [Spacer(1, 1.5), _p("Verwandtschaft nur, wenn eine Quelle sie wörtlich nennt. Gleicher Nachname "
                                     "allein ist höchstens ein Hinweis.", "small")]
        out += _part("Verbindungen", flows)
    if cand.get("companies"):
        out += _part("Firmen", [data_table(
            ["Firma", "Register", "Sitz", "Rolle der Person", "Status"],
            [[Paragraph(f'<font name="{D.SANS_SEMI}">{_t(c["name"])}</font>' + _src(c.get("source"))
                        + (f"<br/>{_t(c['website'])}" if c.get("website") else ""), S["cell"]),
              c.get("register") or "–", c.get("address") or c.get("city") or "–",
              ", ".join(c.get("roles") or []) or "–", c.get("status_label") or "–"] for c in cand["companies"][:10]],
            [30, 22, 22, 16, 10])])
    if cand.get("mentions"):
        out += _part("Fundstellen auf Websites", [data_table(
            ["Seite", "Textstelle", "Sicherheit"],
            [[Paragraph(f"{_t(m['page'])}<br/>{_t(m['host'])}", S["cell"]),
              Paragraph(f'<font name="{D.SERIF_IT}">„{_t(m.get("snippet", "")[:280])}“</font>', S["cell"]),
              Paragraph(_conf(m.get("confidence")) + _src(m.get("source")), S["cell"])] for m in cand["mentions"][:10]],
            [24, 56, 20])])
    if cand.get("press"):
        out += _part("Presse und Lokalzeitungen", [data_table(
            ["Datum", "Zeitung", "Titel", "Sicherheit"],
            [[_iso_de(a.get("date") or ""), a.get("paper") or a.get("domain", ""),
              Paragraph(f'<link href="{_t(a["url"])}" color="{hexof(ACCENT)}">{_t(a["title"])}</link>'
                        + (f"<br/><font color='{hexof(INK_3)}'>{_t(a.get('basis') or '')}</font>"
                           if a.get("basis") else ""), S["cell"]),
              Paragraph(_conf(a.get("confidence")) + _src(a.get("source")), S["cell"])] for a in cand["press"][:12]],
            [13, 20, 47, 20])])
    pictures = gallery(cand.get("images") or [], section.get("image") if cand["n"] == 1 else None)
    if pictures:
        out += _part("Bilder der Person", pictures)
    out += reverse_table(cand)
    hits = cand.get("sanctions") or []
    out += [Spacer(1, 4 * mm), KeepTogether([Paragraph("SANKTIONSLISTEN", S["label"]), Spacer(1, 1),
                                             Paragraph(D.chip(f"{len(hits)} Treffer", SEVERITY_COLOR["hoch"], 7) + " "
                                                       + _t("; ".join(f"{h['name']} ({h.get('list_label', '')} "
                                                                      f"{h.get('ref', '')})" for h in hits))
                                                       if hits else D.chip("Kein Treffer", SEVERITY_COLOR["ok"], 7)
                                                       + " in den Listen von EU, UN und OFAC.", S["body"])])]
    return out


def cover_strip(case: dict) -> list:
    """Kurzurteil auf dem Deckblatt der Personenprüfung."""
    section = ((case.get("result") or {}).get("sections") or {}).get("person") or {}
    candidates = section.get("candidates") or []
    best = max((c.get("match") or 0 for c in candidates), default=None)
    loc = section.get("location") or {}
    cells = [("Kandidaten", D.t(f"{len(candidates)} im Handelsregister" if candidates else "keine passende Person")),
             ("Beste Übereinstimmung", D.chip(f"{best} %", _match_color(best), 8.6) if best is not None else "–"),
             ("Standort", D.t(f"{loc.get('name') or loc.get('label')} · {loc.get('radius_km', 0):g} km" if loc
                              else "ohne Ort")),
             ("Prüftiefe", D.t(section.get("mode_label") or "–"))]
    return [D.cover_strip(cells, _match_color(best) if best is not None else NAVY)]


def overview(sec: Sections, case: dict, section: dict) -> list:
    """Kapitel 1: Ausgangslage und Kandidaten im Vergleich."""
    loc = section.get("location") or {}
    img = section.get("image") or {}
    rows = [["Gesucht", section.get("query") or case["target"]],
            ["Standort", f"{loc.get('name') or loc.get('label')} · Umkreis {loc.get('radius_km', 0):g} km" if loc else
             "ohne Ort"],
            ["Bild", (img.get("name", "") + (f" · Aufnahmeort {img['distance_km']:.0f} km vom Standort"
                                              if img.get("distance_km") is not None else "")) if img else "ohne Bild"],
            ["Prüftiefe", section.get("mode_label") or ""],
            ["Anlass", f"{case.get('purpose_label', '')}" + (f" – {case['purpose_note']}" if case.get("purpose_note")
                                                             else "")],
            ["Gleichnamige", f"{section.get('considered') or 0} im Handelsregister, "
                             f"{len(section.get('candidates') or [])} als Kandidaten" if section.get("register")
             else "Handelsregister nicht eingerichtet"]]
    out = sec.head("Ausgangslage und Kandidaten", "Wonach gesucht wurde und welche gleichnamigen Personen in Frage kommen")
    out += [Paragraph("AUSGANGSLAGE", S["label"]), Spacer(1, 1.5),
            D.booktabs([[Paragraph(D.t(D.tr(k).upper()), S["label"]), Paragraph(_t(v), S["value"])] for k, v in rows],
                       [32 * mm, CONTENT_W - 32 * mm], head=False), Spacer(1, 6 * mm)]
    candidates = section.get("candidates") or []
    if candidates:
        out += [KeepTogether([Paragraph("KANDIDATEN IM VERGLEICH", S["label"]), Spacer(1, 1.5), data_table(
            ["Nr.", "Name", "Wohnort laut Register", "Jg.", "Übereinstimmung", "Aktive Funktion"],
            [[str(c["n"]), Paragraph(f'<font name="{D.SANS_SEMI}">{_t(c["name"])}</font>', S["cell"]),
              c.get("city") or "–", c.get("birth_year") or "–",
              Paragraph(D.chip(f"{c.get('match', 0)} %", _match_color(c.get("match", 0)), 6.8), S["cellr"]),
              "; ".join(f"{p['role']}, {p['company']}" for p in c.get("positions") or [] if p["active"])[:90] or "–"]
             for c in candidates], [6, 20, 20, 8, 15, 31], {4})])]
    else:
        out.append(_p("Keine passende Person im Handelsregister. Privatpersonen ohne Funktion in einer Firma stehen dort "
                      "nicht – Ægis legt über sie bewusst kein Profil aus Indizien an.", "muted"))
    return out


def person_story(case: dict, map_png: bytes | None = None, sec: Sections | None = None, brief: bool = False) -> list:
    """Kapitel der Personenprüfung. ``brief`` (Bericht seit 0.65.0): Funde des KI-Ermittlers stehen schon unter
    „Erkenntnisse“, das Suchprotokoll und das bewusst Weggelassene im Anhang."""
    sec = sec or Sections()
    result = case.get("result") or {}
    section = (result.get("sections") or {}).get("person") or {}
    story = overview(sec, case, section)
    for cand in (section.get("candidates") or [])[:3]:
        story += [PageBreak()] + candidate_story(sec, cand, section)  # jede Personen-Akte beginnt auf neuer Seite
    scout = (result.get("sections") or {}).get("scout") or {}
    if scout.get("tasks") and brief:
        context = scout_block(scout, brief=True)
        if context:
            story += sec.head("Suche im Umkreis", "Öffentliche Stellen, Veröffentlichungen – alles verlinkt",
                              icon="landmark")
            story += context
    elif scout.get("tasks"):
        story += [PageBreak()] + sec.head("KI-Ermittler", "Selbstständige Suche: Behörden im Umkreis, Ausschreibungen, "
                                                          "Dokumente – nur wörtlich belegte Funde")
        story += scout_block(scout)
    surname = section.get("surname_companies") or []
    if surname:
        story += sec.head("Gleicher Nachname in der Umgebung", "Firmen mit dem Nachnamen · Impressum und „Über uns“ "
                                                               "gelesen · Hinweis, unbestätigt")
        story.append(data_table(["Firma", "Ort", "Entfernung", "Personen gleichen Nachnamens", "Website"],
                                [[Paragraph(f'<font name="{D.SANS_SEMI}">{_t(c["name"])}</font>' + _src(c.get("source")),
                                            S["cell"]),
                                  c.get("city") or "–", f"{c['distance_km']:.0f} km" if c.get("distance_km") is not None
                                  else "–", ", ".join(p["name"] for p in c.get("people") or []) or "–",
                                  ("nennt Kandidat " + ", ".join(map(str, c["mentions"]))) if c.get("mentions")
                                  else ("gelesen" if c.get("website_checked") else "–")] for c in surname[:12]],
                                [28, 16, 12, 26, 18], {2}))
    unassigned = section.get("unassigned_press") or []
    if unassigned:
        story += sec.head("Presse ohne eindeutige Zuordnung", "Nennt den Namen, gehört aber zu keinem Kandidaten sicher")
        story.append(data_table(["Datum", "Quelle", "Titel"], [[_iso_de(a.get("date") or ""), a.get("domain", ""),
                                                               _link(a["url"], a["title"], "cell")]
                                                              for a in unassigned[:12]], [14, 22, 64]))
    local = section.get("local_press") or {}
    if local.get("regions"):
        story += sec.head("Durchsuchte Lokalzeitungen", f"{local.get('found', 0)} Treffer · nur frei zugängliche "
                                                         "Artikel, Bezahlschranken werden nicht umgangen")
        story.append(D.booktabs([[Paragraph(_t(r["state"]), S["cellb"]),
                                  Paragraph(_t(", ".join(p["name"] for p in r["papers"])), S["small"])]
                                 for r in local["regions"]], [40 * mm, CONTENT_W - 40 * mm], head=False))
    omitted = section.get("omitted") or []
    if omitted and not brief:
        story += sec.head("Bewusst weggelassen", "Was Ægis bei Personen aus rechtlichen Gründen nicht tut")
        story.append(D.booktabs([[Paragraph(_t(o["title"]), S["cellb"]), Paragraph(_t(o["text"]), S["small"])]
                                 for o in omitted], [42 * mm, CONTENT_W - 42 * mm], head=False))
    return story


def snapshot_block(item: dict, base_url: str = "") -> list:
    """Personen-Akte als Momentaufnahme im Akten-PDF: Profil, Familienstand, Verbindungen, Bilder, Grafiken."""
    data = item.get("data") or {}
    out: list = []
    for cand in data.get("person") or []:
        cand = {**cand, "graph": {}, "findings": [], "active": bool(cand.get("positions")),
                "family": cand.get("family") or {}}
        out += candidate_profile(cand, {})
        table = relations_table(cand.get("relations") or [])
        if table:
            out += _part("Verbindungen", [table])
        pictures = gallery(cand.get("images") or [], None)
        if pictures:
            out += _part("Gefundene Bilder", pictures)
        charts = [c for c in cand.get("charts") or [] if c.get("spec")]
        if charts:
            out += [Spacer(1, 3 * mm)] + chart_images(charts)
    if base_url and item.get("case_available"):
        out.append(_link(f"{base_url}/#/recherche/{item['case_id']}", "Vollständige Personenprüfung in Ægis"))
    return out
