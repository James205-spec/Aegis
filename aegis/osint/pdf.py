"""PDF-Berichte für OSINT-Recherchen und Recherche-Akten – gestaltet wie ein Prüfbericht.

Aufbau eines Rechercheberichts (seit 0.65.0, siehe ``pdf_lage``):
  Seite 1     Lagebild: Titel, Urteil, das Wichtigste in Kürze (Funde mit Links), Steckbrief, Direkt öffnen
  Kapitel     Erkenntnisse (jeder Fund als Karte mit Zitat und Link), danach Firmensitz in 3D mit Bildabgleich, Befunde (Matrix + Register), KI-Analyse, Kennzahlen als
              Diagramme, Handelsregister, Impressum, Querverbindungen, Quellenabgleich, Social Media, Bilder,
              Ausschreibungen, Wikidata, Sanktionslisten, Datenlecks, Domains, Presse, Beziehungsgeflecht,
              Tiefenrecherche mit lokaler KI
              Zum Weiterrecherchieren (Links)
  Anhang      Quellen kompakt (Sprungziel aller Belegmarken), Suchprotokoll, Methodik und Recht

Eine Akte bekommt dasselbe Deckblatt, ein Inhaltsverzeichnis über alle Einträge, eine Übersicht der Recherchen
und je Eintrag ein Kapitel.
"""
from __future__ import annotations

import base64
import io
import re
from typing import Callable
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import (CondPageBreak, Flowable, Image, KeepTogether, NextPageTemplate, PageBreak, Spacer, Table, TableStyle)

from .. import servertext
from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports.design import (ACCENT, ACCENT_2, CONTENT_W, INK, INK_2, INK_3, LINE, MARGIN_L, MARGIN_R, NAVY, PAGE_W,
                              RISK_COLOR, RISK_LABEL, S, SEVERITY_COLOR, SOFT, ReportDoc, SectionHead, Sections,
                              data_table, facts_grid, graph_drawing, hexof, legal_block, markdown_flowables)
from . import finance, scene3d
from .report import SEVERITY_LABEL

__all__ = ["ACCENT", "ACCENT_2", "CONTENT_W", "INK", "INK_2", "INK_3", "LINE", "MARGIN_L", "MARGIN_R", "PAGE_W", "S",
           "SOFT", "ReportDoc", "Sections", "case_pdf", "chart_images", "data_table", "deep_block", "dossier_pdf",
           "facts_grid", "graph_drawing"]

# Kurzformen, die die übrigen Berichtsmodule weiterverwenden
_t, _p, _link, _date, _iso_de, _tint = D.t, D.p, D.link, D.date, D.iso_de, D.tint
WEIGHT_COLOR = {"hoch": SEVERITY_COLOR["hoch"], "mittel": SEVERITY_COLOR["mittel"], "niedrig": SEVERITY_COLOR["niedrig"]}


def chart_images(charts: list[dict], width: float = CONTENT_W, per_row: int = 2, source: str = "") -> list:
    """Die Diagramme der Oberfläche als nummerierte Vektor-Abbildungen."""
    return D.chart_figures(charts, width, per_row, source)


def _mark(text: str, color: colors.Color, style: str = "cell") -> Paragraph:
    """Urteil in einer Tabellenzelle: Farbmarke plus Wort."""
    return Paragraph(D.chip(text, color, 6.6), S[style])


def _counts(findings: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for f in findings or []:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    return counts


# --- Deckblatt, Inhalt, Zusammenfassung ---------------------------------------------------------------------------
def _cover_strip(result: dict) -> list:
    risk, score = result.get("risk"), result.get("score")
    counts = _counts(result.get("findings"))
    parts = [f"{counts[k]} {SEVERITY_LABEL[k].lower()}" for k in ("hoch", "mittel", "niedrig") if counts.get(k)]
    cells = [("Gesamturteil", D.chip(RISK_LABEL.get(risk or "", "Ohne Bewertung"), RISK_COLOR.get(risk or "", INK_3), 8.6)),
             ("Prüfwert", f'<font name="{D.SERIF_MED}" size="13">{score if score is not None else "–"}</font>'
                          f'<font color="{hexof(INK_3)}" size="8"> / 100</font>'),
             ("Befunde", D.t(", ".join(parts) or "keine Auffälligkeiten")),
             ("Quellen", D.t(f"{len(result.get('sources') or [])} Fundstellen belegt"))]
    return [D.cover_strip(cells, RISK_COLOR.get(risk or "", NAVY))]


def _cover(hero: bytes | None, caption: str, strip: list) -> list:
    out: list = [NextPageTemplate("body")]
    if hero:
        out += [D.framed_image(hero, CONTENT_W, CONTENT_W * 0.5), Spacer(1, 1.5 * mm), D.p(caption, "tiny"),
                Spacer(1, 6 * mm)]
    else:
        out.append(Spacer(1, 18 * mm))
    return out + strip + [PageBreak()]


GUIDE = [
    ("Schwere der Befunde", D.severity_legend() + "<br/>Jeder Befund trägt seine Schwere als Wort und Farbmarke. "
                                                  "„Hoch“ verlangt eine Klärung vor der Entscheidung."),
    ("Prüfwert", "0 bis 100 – je höher, desto unauffälliger. Jeder Befund zieht Punkte ab; ab 80 gilt das Risiko als "
                 "gering, unter 50 als hoch."),
    ("Belege [n]", "Die blauen Nummern verweisen auf das Quellenverzeichnis im Anhang – mit Link und Abrufzeit. Im "
                   "PDF-Betrachter springt ein Klick dorthin."),
    ("KI-Einschätzungen", f'<font color="{hexof(ACCENT_2)}">Violett</font> markiert Texte eines Sprachmodells. Sie '
                          "stützen sich auf belegte Befunde, ändern das Urteil nicht und ersetzen keine Prüfung durch "
                          "einen Menschen."),
]


def _contents(guide: list[tuple[str, str]] | None = None) -> list:
    out: list = [Paragraph("INHALT", S["label"]), Spacer(1, 2 * mm), D.contents(), Spacer(1, 9 * mm)]
    out += [Paragraph("SO LESEN SIE DIESEN BERICHT", S["label"]), Spacer(1, 2 * mm), D.reading_guide(guide or GUIDE)]
    return out + [PageBreak()]


def _next_steps(result: dict, ai: dict) -> list[str]:
    steps = list(ai.get("steps") or [])[:4]
    if steps:
        return steps
    seen, out = set(), []
    for f in sorted(result.get("findings") or [], key=lambda f: D.SEVERITY_ORDER.index(f["severity"])):
        advice = (f.get("advice") or "").split(". ")[0].strip().rstrip(".")
        if advice and advice not in seen and f["severity"] in ("hoch", "mittel"):
            seen.add(advice)
            out.append(advice + ".")
        if len(out) == 4:
            break
    return out


def verdict_text(result: dict) -> str:
    """Das Urteil in einem Satz: wie viele ernste Befunde und in welchen Bereichen."""
    findings = result.get("findings") or []
    serious = [f for f in findings if f["severity"] == "hoch"]
    medium = [f for f in findings if f["severity"] == "mittel"]
    areas = list(dict.fromkeys(f.get("area") for f in serious + medium if f.get("area")))[:3]
    tr = servertext.translate  # whole sentence parts, each in the report's language
    count, middle = len(serious), len(medium)
    if serious:
        text = tr(f"{count} Befunde mit hoher Schwere") if count != 1 else tr("1 Befund mit hoher Schwere")
        if medium:
            text += " " + tr(f"und {middle} mit mittlerer")
    elif medium:
        text = tr(f"Keine schweren Befunde, aber {middle} mit mittlerer Schwere")
    else:
        return tr("Keine ernsten Auffälligkeiten in den abgefragten Quellen.") if findings or result.get("sources") \
            else (result.get("summary") or "")
    names = [tr(area) for area in areas]
    if len(names) > 1:
        first, last = ", ".join(names[:-1]), names[-1]
        return text + " " + tr(f"– vor allem in den Bereichen {first} und {last}.")
    if names:
        area = names[0]
        return text + " " + tr(f"– im Bereich {area}.")
    return text + "."


def summary_block(sec: Sections, result: dict, purpose: str = "") -> list:
    """Kapitel „Zusammenfassung“: Gesamturteil, Kennzahlen, wichtigste Befunde, nächste Schritte, Eckdaten."""
    findings = result.get("findings") or []
    counts = _counts(findings)
    sections = result.get("sections") or {}
    risk, score = result.get("risk"), result.get("score")
    out = sec.head("Zusammenfassung", "Das Ergebnis auf einer Seite – Einzelheiten und Belege in den folgenden Kapiteln")
    note = f"Zweck der Prüfung: {purpose}" if purpose else ""
    out += [D.verdict_panel(score, risk, verdict_text(result), note), Spacer(1, 5 * mm)]
    differing = (sections.get("consistency") or {}).get("differing")
    tiles = [(counts.get("hoch", 0), "Befunde mit hoher Schwere", SEVERITY_COLOR["hoch"]),
             (counts.get("mittel", 0), "mit mittlerer Schwere", SEVERITY_COLOR["mittel"]),
             (counts.get("niedrig", 0) + counts.get("info", 0), "niedrig oder Hinweis", SEVERITY_COLOR["niedrig"]),
             (len(result.get("sources") or []), "belegte Fundstellen", None)]
    if differing is not None:
        tiles[3] = (differing, "Angaben weichen zwischen Quellen ab", None)
    out += [D.kpi_tiles(tiles), Spacer(1, 4 * mm)]
    top = sorted([f for f in findings if f["severity"] in ("hoch", "mittel")],
                 key=lambda f: f["severity"] != "hoch")[:5]
    if top:
        out += [KeepTogether([Paragraph("WICHTIGSTE BEFUNDE", S["label"]), Spacer(1, 1)]
                             + D.findings_register(top[:1], compact=True))]
        out += D.findings_register(top[1:], compact=True)
    steps = _next_steps(result, sections.get("ai") or {})
    if steps:
        out += [Spacer(1, 4 * mm), KeepTogether([Paragraph("EMPFOHLENE NÄCHSTE SCHRITTE", S["label"]),
                                                 Spacer(1, 1.5)] + D.numbered(steps))]
    facts = facts_grid((result.get("facts") or [])[:9])
    if facts:
        more = len(result.get("facts") or []) - 9
        out += [Spacer(1, 4 * mm), KeepTogether([Paragraph(
            "ECKDATEN" + (f"  ·  {more} weitere im Kapitel „Eckdaten“" if more > 0 else ""), S["label"]),
            Spacer(1, 1.5), facts])]
    return out


# --- Firmensitz und Bilder --------------------------------------------------------------------------------------
def site_image(site: dict, name: str, width: int = 1500, height: int = 900) -> bytes | None:
    try:
        return scene3d.render(site, width, height, title=name, subtitle=site.get("address", ""), scale=2,
                              **({"style": "luftbild", "zoom": 1.25} if (site.get("ground") or {}).get("image") else {}))
    except Exception:  # noqa: BLE001 – ohne Bild bleibt der Bericht vollständig
        return None


def site_block(site: dict, name: str, width: float = CONTENT_W, between=None,
               png: bytes | None = None) -> list:
    """Der Firmensitz als 3D-Modell – berechnet aus den Gebäudeumrissen und Höhenangaben von OpenStreetMap."""
    png = png or site_image(site, name)
    if not png:
        return []
    credit = (f"Gebäude {site.get('attribution', '')}"
              + (f" auf dem Luftbild {site['ground']['credit']} ({site['ground']['license']})" if site.get("ground") else ""))
    out: list = [D.figure(D.framed_image(png, width, width * 900 / 1500),
                          f"3D-Modell des Firmensitzes {site.get('address', '')}".strip()
                          + (" – nummerierte Punkte: Standorte der Straßenfotos" if site.get("pins") else ""), credit)]
    out += (between() if callable(between) else between) or []  # Bildabgleich nach dem Modell (Abbildungsreihenfolge)
    hq = site.get("hq") or {}
    counts = site.get("counts") or {}
    about = "etwa " if hq and not hq.get("levels_known") else ""
    grid = facts_grid([
        {"label": "Anschrift", "value": site.get("address")},
        {"label": "Gebäude am Sitz", "value": (hq.get("name") or hq.get("kind_label")) if hq else
            "an der Anschrift ist kein Gebäude verzeichnet"},
        {"label": "Nutzung laut Karte", "value": hq.get("kind_label") if hq else ""},
        {"label": "Geschosse / Höhe", "value": f"{about}{hq['levels']} Geschosse · {about or 'rund '}"
                                                f"{finance.de(hq['height'])} m" if hq else ""},
        {"label": "Grundfläche", "value": f"rund {finance.de(hq['footprint'])} m²" if hq else ""},
        {"label": "Geschossfläche (geschätzt)", "value": f"rund {finance.de(hq['floor_area'])} m²" if hq else ""},
        {"label": "Umgebung", "value": f"{counts.get('buildings', 0)} Gebäude im Umkreis von {site.get('radius')} m"},
        {"label": "Koordinaten", "value": f"{site.get('lat')}, {site.get('lon')}"},
    ])
    if grid:
        out += [Spacer(1, 2 * mm), KeepTogether([Paragraph("GEBÄUDE AM SITZ", S["label"]), Spacer(1, 1.5), grid])]
    text = D.tr("Das Modell ist aus Gebäudeumrissen und Höhenangaben von OpenStreetMap berechnet (© OpenStreetMap-"
                "Mitwirkende); fehlende Höhen sind aus Geschosszahl oder Gebäudeart geschätzt.")
    if site.get("pins"):
        text += " " + D.tr("Blaue Nummern: Standorte der Straßenfotos mit Blickrichtung.")
    out += [Spacer(1, 1.5), Paragraph(D.t(text) + (f' <link href="{escape(site["map_url"], {chr(34): "&quot;"})}" '
                                                   f'color="{hexof(ACCENT)}">{D.t("Auf der Karte ansehen")}</link>'
                                                   if site.get("map_url") else ""), S["small"])]
    return out


def siteview_block(view: dict, hq: dict | None = None) -> list:
    """Abgleich OpenStreetMap ↔ Luftbild und Straßenfotos, dazu die nummerierten Fotos (Nummern wie im 3D-Modell)."""
    out: list = []
    check = view.get("assessment") or {}
    hq = hq or {}
    photos = view.get("photos") or []
    if photos:
        per_row = 4
        cell_w = CONTENT_W / per_row
        cells = []
        for photo in photos[:4]:
            try:
                raw = base64.b64decode(photo["thumb"].split(",", 1)[1])
                picture = D.framed_image(raw, cell_w - 3 * mm, (cell_w - 3 * mm) * 0.72, "proportional")
            except Exception:  # noqa: BLE001
                picture = Spacer(1, 1)
            day = _iso_de(photo.get("captured") or "") if photo.get("captured") else "Datum unbekannt"
            caption = (f'<font name="{D.SANS_SEMI}" color="{hexof(ACCENT)}">Foto {photo.get("n", "")}</font> · '
                       f'{day} · {photo["distance"]} m' + (" · Blick aufs Gebäude" if photo.get("facing") else "")
                       + f"<br/>{_t(photo['provider'])}{' · ' + _t(photo['author']) if photo.get('author') else ''} · "
                       f"{_t(photo['license'])}")
            cells.append([picture, Spacer(1, 1.2 * mm), Paragraph(D.markup(caption), S["tiny"])])
        cells += [""] * (per_row - len(cells))
        table = Table([cells], colWidths=[cell_w] * per_row, hAlign="LEFT")
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), 3 * mm)]))
        out += [D.figure(table, "Straßenfotos am Firmensitz – gespeicherte Aufnahmen, keine Live- oder "
                                "Verkehrskameras", "Mapillary und Panoramax; Gesichter und Kennzeichen von den Anbietern "
                                                  "unkenntlich gemacht")]
    if check and not check.get("error"):
        ok_color, warn_color = SEVERITY_COLOR["ok"], SEVERITY_COLOR["mittel"]

        def verdict(ok):
            if ok is True:
                return _mark("✓ passt", ok_color, "small")
            if ok is False:
                return _mark("weicht ab", warn_color, "small")
            return Paragraph(f'<font color="{hexof(INK_3)}">offen</font>', S["small"])

        foot_ok = {"passt": True, "groesser": False, "kleiner": False, "verschoben": False, "kein_gebaeude": False}
        fits = check.get("fits")
        rows = []
        if hq:
            rows.append(["Nutzung", hq.get("kind_label", ""), check.get("building_label", ""),
                         verdict(view.get("osm_match"))])
        if check.get("footprint"):
            rows.append(["Grundriss", f"rund {finance.de(hq['footprint'])} m²" if hq else "–",
                         [_p(check.get("footprint_label", ""), "cell")] + ([_p(check["footprint_note"], "tiny")]
                                                                          if check.get("footprint_note") else []),
                         verdict(foot_ok.get(check["footprint"]))])
        rows.append(["Tätigkeit", "–", [_p(check.get("fits_label", ""), "cell")]
                     + ([_p(check["reason"], "tiny")] if check.get("reason") else []),
                     verdict(True if fits == "passt" else False if fits == "passt_nicht" else None)])
        rows.append(["Firmenschild", "–", f"„{check['company_sign']}“" if check.get("company_sign") else "nicht zu sehen",
                     verdict(True if check.get("company_sign") else None)])
        out += [KeepTogether([Paragraph("ABGLEICH OPENSTREETMAP ↔ BILDER", S["label"]), Spacer(1, 1.5),
                              data_table(["Merkmal", "OpenStreetMap", "Luftbild und Straßenfotos (KI)", "Urteil"], rows,
                                         [15, 22, 47, 16])]), Spacer(1, 2 * mm)]
        if check.get("description"):
            out += [_p(check["description"], "muted"), Spacer(1, 1.5)]
        if check.get("notes"):
            out += [_p("Beobachtet: " + ", ".join(check["notes"]), "small"), Spacer(1, 1.5)]
        out += [Paragraph(f'<font color="{hexof(ACCENT_2)}">KI-Einschätzung</font> des Bildmodells '
                          f'{_t(check.get("model", ""))} – bitte prüfen. Das Bildmodell beschreibt nur Gebäude, Gelände '
                          "und Schilder.", S["small"]), Spacer(1, 3 * mm)]
    elif check.get("error"):
        out += [_p(check["error"], "muted"), Spacer(1, 2 * mm)]
    if not view.get("ortho") and view.get("ortho_note"):
        out += [_p(view["ortho_note"], "muted"), Spacer(1, 2 * mm)]
    if not photos:
        out.append(_p("Nur gespeicherte Aufnahmen, keine Live- oder Verkehrskameras.", "small"))
    return out


def images_block(pictures: list[dict], per_row: int = 3) -> list:
    """Bilder der Website mit Inhalt, Metadaten und Fundstellen – als Bildtafel."""
    cell_w = CONTENT_W / per_row
    cells = []
    for img in pictures[:12]:
        try:
            raw = base64.b64decode(img["thumb"].split(",", 1)[1])
            picture = D.framed_image(raw, cell_w - 4 * mm, (cell_w - 4 * mm) * 0.62, "proportional")
        except Exception:  # noqa: BLE001
            picture = Spacer(1, 1)
        vision = img.get("vision") or {}
        lines = [f'<font name="{D.SANS_SEMI}">{_t(img["id"])}</font> · Seite „{_t(img["page_kind"])}“'
                 + (f" · {_t(vision['kind_label'])}" if vision.get("kind_label") else "")]
        if vision.get("description"):
            lines.append(_t(vision["description"]))
        elif img.get("alt"):
            lines.append(_t(img["alt"]))
        marks = []
        if img.get("stock"):
            marks.append(D.chip("Bildagentur", SEVERITY_COLOR["mittel"], 6) + " " + _t(", ".join(img["stock"])))
        if (img.get("reverse") or {}).get("elsewhere"):
            marks.append(D.chip("auch auf", SEVERITY_COLOR["niedrig"], 6) + " "
                         + _t(", ".join(img["reverse"]["elsewhere"][:3])))
        if img.get("gps"):
            marks.append(f"GPS {img['gps']['lat']:.4f}, {img['gps']['lon']:.4f}"
                         + (f" · {img['gps_km']:.0f} km vom Sitz" if img.get("gps_km") is not None else ""))
        if vision.get("seals"):
            marks.append("Siegel: " + _t(", ".join(vision["seals"])))
        if img.get("exif", {}).get("Kamera"):
            marks.append("Kamera: " + _t(img["exif"]["Kamera"]))
        cells.append([picture, Spacer(1, 1.2 * mm), Paragraph(D.markup("<br/>".join(lines + marks)), S["tiny"])])
    rows = [cells[i:i + per_row] for i in range(0, len(cells), per_row)]
    if rows and len(rows[-1]) < per_row:
        rows[-1] += [""] * (per_row - len(rows[-1]))
    table = Table(rows, colWidths=[cell_w] * per_row, hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    return [table, Spacer(1, 1), _p("Vorschaubilder ohne Metadaten. Personen werden von der Bildanalyse nicht "
                                    "identifiziert; die Rückwärtssuche nennt nur Fundstellen.", "small")]


# --- Analyse und Register ---------------------------------------------------------------------------------------
def ai_block(ai: dict) -> list:
    """KI-Analyse: was erst im Zusammenhang auffällt. Klar als Einschätzung eines Sprachmodells gekennzeichnet."""
    out: list = []
    if ai.get("summary"):
        out += [D.callout([_p(ai["summary"], "lead")], "ai", "Fazit der KI-Analyse"), Spacer(1, 3 * mm)]
    for item in ai.get("items") or []:
        color = WEIGHT_COLOR.get(item.get("weight"), INK_3)
        refs = " · ".join(r["label"] for r in item.get("refs") or []) or ", ".join(item.get("evidence") or [])
        left = [Paragraph(D.chip(f"Gewicht {item.get('weight', '')}", color, 6.4), S["small"]), Spacer(1, 1),
                Paragraph(f"Sicherheit {_t(item.get('confidence', ''))}", S["tiny"])]
        right = [Paragraph(_t(item.get("title", "")), S["h3"]), _p(item.get("text", ""), "muted"), Spacer(1, 1.5),
                 Paragraph(f'<font name="{D.SANS_SEMI}" color="{hexof(ACCENT_2)}">Stützt sich auf:</font> ' + _t(refs),
                           S["small"])]
        row = Table([[left, right]], colWidths=[27 * mm, CONTENT_W - 27 * mm])
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                 ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE)]))
        out.append(KeepTogether(row))
    if not ai.get("items") and not ai.get("error"):
        out.append(_p("Das Modell hat über die Befunde hinaus keine Ungereimtheiten gefunden.", "muted"))
    for title, key in (("Rückfragen an den Geschäftspartner", "questions"), ("Nächste Prüfschritte", "steps")):
        if ai.get(key):
            out += [Spacer(1, 3 * mm), KeepTogether([Paragraph(D.t(D.tr(title).upper()), S["label"]), Spacer(1, 1.5)]
                                                    + D.numbered(ai[key][:1])) ] + D.numbered(ai[key])[1:]
    note = servertext.translate("Automatische Einschätzung eines Sprachmodells auf Grundlage der belegten Befunde und "
                                "Eckdaten. Sie ändert die Risikobewertung nicht und ersetzt keine Prüfung durch einen "
                                "Menschen.")
    dropped = ai.get("dropped") or 0
    if dropped == 1:
        note += " " + servertext.translate("1 Aussage ohne gültigen Beleg wurde verworfen.")
    elif dropped:
        note += " " + servertext.translate(f"{dropped} Aussagen ohne gültigen Beleg wurden verworfen.")
    return out + [Spacer(1, 2.5 * mm), _p(note, "small")]


def consistency_block(check: dict) -> list:
    """Dieselbe Angabe aus mehreren Quellen nebeneinander – Abweichungen markiert."""
    verdict = {"ok": ("stimmt überein", SEVERITY_COLOR["ok"]), "abweichung": ("weicht ab", SEVERITY_COLOR["hoch"]),
               "einzeln": ("nur eine Quelle", INK_3)}
    rows = []
    for row in check.get("rows") or []:
        values = "<br/>".join(
            (f'<font name="{D.SANS_SEMI}" color="{hexof(SEVERITY_COLOR["hoch"])}">{_t(v["value"])}</font>'
             if v.get("differs") else _t(v["value"]))
            + f' <font size="6.6" color="{hexof(INK_3)}">{_t(v["source"])}</font>' for v in row["values"])
        if row.get("note"):
            values += f'<br/><font size="7" color="{hexof(INK_2)}">{_t(row["note"])}</font>'
        text, color = verdict.get(row["status"], (row["status"], INK_3))
        rows.append([Paragraph(f'<font name="{D.SANS_SEMI}">{_t(row["field"])}</font>', S["cell"]),
                     Paragraph(values, S["cell"]), _mark(text, color)])
    if not rows:
        return []
    compared, differing = check.get("compared", 0), check.get("differing", 0)
    bar = D.distribution_bar({"ok": compared - differing, "hoch": differing}, CONTENT_W * 0.6, order=("ok", "hoch"),
                             labels_map={"ok": "stimmen überein", "hoch": "weichen ab"})
    return [bar, Spacer(1, 3 * mm), data_table(["Merkmal", "Werte je Quelle", "Urteil"], rows, [22, 58, 20]),
            Spacer(1, 1.5), _p(f"{compared} Merkmale ließen sich in mindestens zwei Quellen vergleichen, {differing} "
                               "davon weichen ab. Frei bearbeitbare Quellen (Wikidata) zählen weniger als Register.",
                               "small")]


def register_block(reg: dict) -> list:
    """Registerauszug: Stammdaten, Vertretung, Gesellschafter, Bilanzkennzahlen und Offenlegung."""
    def money(value):
        return finance.money(value, reg.get("currency") or "EUR")

    def neg(value):
        return _mark(money(value), SEVERITY_COLOR["hoch"], "cellr") if (value or 0) < 0 else money(value)

    out: list = []
    grid = facts_grid([
        {"label": "Firma", "value": reg["name"]}, {"label": "Register", "value": reg["register"]},
        {"label": "Status", "value": reg.get("status_label")},
        {"label": "Sitz", "value": reg.get("address")},
        {"label": "Eingetragen seit", "value": _iso_de(reg.get("incorporated") or "") if reg.get("incorporated") else ""},
        {"label": "Stamm-/Grundkapital", "value": money(reg["capital"]) if reg.get("capital") is not None else ""},
        {"label": "Branche (WZ)", "value": reg.get("industry")}, {"label": "LEI", "value": reg.get("lei")},
        {"label": "USt-IdNr.", "value": reg.get("vat_id")},
    ])
    if grid:
        out.append(grid)
    if reg.get("purpose"):
        out += [Spacer(1, 3 * mm), Paragraph("UNTERNEHMENSGEGENSTAND", S["label"]), Spacer(1, 1),
                _p(reg["purpose"], "muted")]

    def part(title: str, flow) -> list:
        return [Spacer(1, 4 * mm), KeepTogether([Paragraph(title, S["label"]), Spacer(1, 1.5), flow])]
    people = (reg.get("management") or []) + (reg.get("former_management") or [])[:8]
    if people:
        out += part("VERTRETUNG", data_table(
            ["Name", "Funktion", "Seit", "Bis", "Wohnort / Sitz"],
            [[Paragraph(f'<font name="{D.SANS_SEMI}">{_t(x["name"])}</font>' if not x["until"] else _t(x["name"]),
                        S["cell"]),
              x.get("role") or "–", _iso_de(x["since"]) if x.get("since") else "–",
              _iso_de(x["until"]) if x.get("until") else "im Amt", x.get("city") or "–"] for x in people],
            [30, 24, 14, 14, 18]))
    if reg.get("owners"):
        out += part("GESELLSCHAFTER", data_table(
            ["Name", "Art", "Anteil", "Sitz", "Seit"],
            [[o["name"], "Gesellschaft" if o["kind"] == "organisation" else "Person",
              f"{finance.de(o['share'], 1)} %" if o.get("share") is not None else "–",
              ", ".join(x for x in (o.get("city"), o.get("country")) if x) or "–",
              _iso_de(o["since"]) if o.get("since") else "–"] for o in reg["owners"][:16]], [36, 16, 12, 22, 14], {2}))
    rows = reg.get("financials") or []
    if rows:
        out += part("BILANZKENNZAHLEN (BUNDESANZEIGER)", data_table(
            ["Jahr", "Umsatz", "Jahresergebnis", "Eigenkapital", "Bilanzsumme", "Mitarbeiter"],
            [[r["year"], money(r["revenue"]), neg(r["earnings"]), neg(r["equity"]), money(r["total_assets"]),
              finance.de(r["employees"]) if r["employees"] is not None else "–"] for r in rows],
            [10, 18, 18, 18, 18, 13], {1, 2, 3, 4, 5}))
    reports = reg.get("reports") or []
    if reports:
        out += part("OFFENLEGUNG DER JAHRESABSCHLÜSSE", data_table(
            ["Abschluss", "Offengelegt am", "Nach Monaten", "Abschlussprüfer"],
            [[f"zum {_iso_de(r['end'])}", _iso_de(r["published"]) if r.get("published") else "–",
              _mark(finance.de(r["delay_months"]), SEVERITY_COLOR["hoch"], "cellr")
              if (r.get("delay_months") or 0) > 13 else
              (finance.de(r["delay_months"]) if r.get("delay_months") is not None else "–"),
              r.get("auditor") or "–"] for r in reports[-8:]], [22, 20, 16, 42], {2}))
        out += [Spacer(1, 1.5), _p("Kapitalgesellschaften müssen den Abschluss binnen zwölf Monaten offenlegen "
                                   "(§ 325 HGB).", "small")]
    history = []
    if len(reg.get("names") or []) > 1:
        history.append("Frühere Firmierung: " + " → ".join(
            f"{n['name']} (ab {_iso_de(n['since'])})" for n in reg["names"][-5:]))
    if len(reg.get("addresses") or []) > 1:
        history.append("Sitzverlegungen: " + " → ".join(
            f"{a['address'] or a['city']} (ab {_iso_de(a['since'])})" for a in reg["addresses"][-5:]))
    if len(reg.get("capitals") or []) > 1:
        history.append("Kapital: " + " → ".join(f"{money(c['amount'])} (ab {_iso_de(c['since'])})"
                                                for c in reg["capitals"][-5:]))
    if history:
        out += [Spacer(1, 4 * mm), Paragraph("VERÄNDERUNGEN IM REGISTER", S["label"]), Spacer(1, 1)]
        out += D.bullets(history, "muted")
    return out


def imprint_block(imp: dict) -> list:
    address = ", ".join(x for x in (imp.get("co"), imp.get("street"),
                                    f"{imp.get('postal_code', '')} {imp.get('city', '')}".strip()) if x)
    grid = facts_grid([
        {"label": "Firma", "value": imp.get("name")}, {"label": "Anschrift", "value": address},
        {"label": "Register", "value": (f"{imp.get('register_type') or 'HRB'} {imp['register_number']}"
                                        + (f", {imp['register_court']}" if imp.get("register_court") else ""))
         if imp.get("register_number") else ""},
        {"label": "USt-IdNr.", "value": imp.get("vat_id")},
        {"label": "Vertretung", "value": ", ".join(imp.get("management") or [])},
        {"label": "Kontakt", "value": " · ".join(x for x in (imp.get("phone"), imp.get("email")) if x)},
    ])
    out: list = [grid] if grid else []
    if imp.get("address_from"):
        out += [Spacer(1, 2), _p(f"Das Impressum nennt keine Anschrift – sie stammt aus: {imp['address_from']}.", "small")]
    if imp.get("ai_fields"):
        out += [Spacer(1, 2), _p("Per KI gelesen (wörtlich im Impressum geprüft): " + ", ".join(imp["ai_fields"]), "small")]
    if imp.get("url"):
        out += [Spacer(1, 1.5), _link(imp["url"], "Impressum auf der Website")]
    return out


RELATION_COLOR = {"gleich": SEVERITY_COLOR["ok"], "verbunden": SEVERITY_COLOR["niedrig"],
                  "fremd": SEVERITY_COLOR["mittel"], "verzeichnis": SEVERITY_COLOR["info"],
                  "unklar": INK_3, "offline": INK_3}


def trails_block(trails: dict) -> list:
    """Querverbindungen: welcher Fund welches Werkzeug angestoßen hat – als nachvollziehbare Kette."""
    summary = trails.get("summary") or {}
    out: list = [D.kpi_tiles([(summary.get("steps", len(trails.get("steps") or [])), "Schritte"),
                              (trails.get("rounds") or 1, "Runden"),
                              (summary.get("sites", 0), "Websites zugeordnet"),
                              (summary.get("mentions", 0), "Fundstellen im Netz"),
                              (summary.get("leads", 0), "Spuren zum Weiterprüfen")])]
    if (trails.get("website") or {}).get("why"):
        out += [Spacer(1, 2), _p(f"Website gefunden über: {trails['website']['why']}", "small")]
    steps = trails.get("steps") or []
    if steps:
        out += D.subhead("Ablauf", [data_table(
            ["Nr.", "Ansatz", "Fund", "Ergebnis"],
            [[str(st["n"]) + (f" ← {st['via']}" if st.get("via") else ""), st["source"], st["found"],
              _mark(st["outcome"], SEVERITY_COLOR.get(st["kind"], SEVERITY_COLOR["info"]))] for st in steps[:30]],
            [9, 25, 30, 36])])
    sites = [x for x in trails.get("sites") or [] if x.get("relation") not in ("offline",)]
    if sites:
        out += D.subhead("Websites und ihre Impressen", [data_table(
            ["Domain", "Impressum nennt", "Zuordnung", "Gefunden über"],
            [[x["host"], ", ".join(v for v in (x.get("name"), x.get("address"), x.get("register")) if v) or "–",
              _mark(x.get("relation_label", ""), RELATION_COLOR.get(x.get("relation"), SEVERITY_COLOR["info"])),
              x.get("why", "")] for x in sites[:16]], [24, 38, 16, 22])])
    mentions = trails.get("mentions") or []
    if mentions:
        out += D.subhead("Fundstellen im Netz", [data_table(
            ["Anker", "Seite", "Weitere Firma dort"],
            [[m["anchor"], _link(m["url"], f"{m['title'][:70]} ({m['host']})", "cell"),
              ", ".join(m.get("others") or []) or "–"] for m in mentions[:14]], [18, 56, 26])])
    leads = trails.get("leads") or []
    if leads:
        out += [Spacer(1, 3 * mm), Paragraph("SPUREN ZUM WEITERPRÜFEN", S["label"]), Spacer(1, 1)]
        out += D.bullets([f"{x['target']} – {x['reason']}" for x in leads[:10]], "small")
    if trails.get("search"):
        out += [Spacer(1, 1.5), _p(f"Websuche: {trails['search']}", "small")]
    return out


SCOUT_REL_COLOR = {"sicher": SEVERITY_COLOR["ok"], "wahrscheinlich": SEVERITY_COLOR["mittel"],
                   "unklar": SEVERITY_COLOR["info"]}


def scout_block(scout: dict, brief: bool = False) -> list:
    """KI-Ermittler: Plan, Suchradius, Teil-Agenten und die belegten Funde mit Zitat.

    ``brief``: nur die Inhalte, die nicht schon unter „Erkenntnisse“ stehen (öffentliche Stellen im Umkreis,
    Stellenanzeigen, Veröffentlichungen) – Funde und Suchprotokoll stehen dann woanders."""
    if brief:
        return _scout_context(scout)
    stats = scout.get("stats") or {}
    out: list = [D.kpi_tiles([(stats.get("agents", 0), "Teil-Agenten"), (stats.get("rounds", 0), "Runden"),
                              (stats.get("queries", 0), "Suchanfragen"), (stats.get("pages", 0), "Seiten gelesen"),
                              (stats.get("facts", 0), "Belegte Funde")])]
    plan = (f"Plan vom Hauptmodell ({scout['model']})" if scout.get("planned_by") == "ki"
            else "Fester Suchplan (ohne KI)")
    area = scout.get("area") or {}
    if area.get("radius_km"):
        plan += (f" · Suchradius {area['radius_km']:g} km um {area.get('center_name')}: {area.get('places', 0)} Orte, "
                 f"{area.get('authorities_total', 0)} öffentliche Stellen")
    out += [Spacer(1, 2), _p(plan, "small")]
    summary = scout.get("summary") or {}
    facts = {f["id"]: f for f in scout.get("facts") or []}
    if summary.get("text"):
        out += [Spacer(1, 2 * mm), _p(("KI-Zusammenfassung: " if summary.get("by") == "ki" else "") + summary["text"])]
        if summary.get("points"):
            out += D.bullets([f"{p['text']} " + " ".join(f"[{facts[r]['source']}]" for r in p["facts"] if r in facts)
                              for p in summary["points"][:6]], "small")
    checked = [a for a in area.get("authorities") or [] if a.get("checked")]
    if checked:
        out += D.subhead("Öffentliche Stellen im Umkreis", [data_table(
            ["Stelle", "Art", "Entfernung", "Ergebnis"],
            [[a["name"], a["kind"], f"{a['km']:g} km",
              _mark("nennt den Namen" if a.get("named") else "durchsucht",
                    SEVERITY_COLOR["ok"] if a.get("named") else SEVERITY_COLOR["info"])] for a in checked[:14]],
            [40, 22, 14, 24])])
    if facts:
        out += D.subhead("Belegte Funde", [data_table(
            ["Art", "Fundstelle", "Bezug"],
            [[f["kind_label"], Paragraph((f"<b>{_t(f['text'])}</b><br/>" if f.get("text") else "")
                                         + f"„{_t(f['quote'][:300])}“ – " + _t(f["host"]) + f" [{f['source']}]", S["cell"]),
              _mark(f["relation_label"], SCOUT_REL_COLOR.get(f["relation"], SEVERITY_COLOR["info"]))]
             for f in list(facts.values())[:24]], [18, 64, 18])])
    jobs = scout.get("jobs") or {}
    if jobs.get("items"):
        out += D.subhead(f"Stellenanzeigen ({jobs['total']})", [data_table(
            ["Stelle", "Ort", "Veröffentlicht"],
            [[_link(j["url"], j["title"], "cell") if j.get("url") else j["title"],
              " ".join(x for x in (j.get("postal_code"), j.get("city")) if x) or "–", _iso_de(j.get("date") or "")]
             for j in jobs["items"][:12]], [56, 26, 18])])
    science = scout.get("science") or {}
    if science.get("found"):
        out += D.subhead("Wissenschaftliche Veröffentlichungen (OpenAlex)", [_p(
            f"{science.get('name')} · {science.get('institution') or 'ohne Einrichtung'} · {science.get('works_count')} "
            f"Werke · {'Einrichtung im Suchradius' if science.get('near') else 'Bezug unklar'} [{science.get('source')}]",
            "small")] + D.bullets([f"{w['title']} ({w.get('year') or 'o. J.'})" for w in science.get("works") or []][:4],
                                  "small"))
    tasks = scout.get("tasks") or []
    if tasks:
        out += D.subhead("Teil-Agenten", [data_table(
            ["Auftrag", "Runde", "Suchanfragen / Websites", "Funde"],
            [[t["title"], str(t["round"]), ", ".join([*t.get("searched", [])[:3], *t.get("sites", [])[:3]]) or "–",
              str(t["found"])] for t in tasks[:14]], [30, 9, 50, 11])])
    dropped = [f"{stats[k]} {label}" for k, label in (("dropped_radius", "außerhalb des Suchradius"),
                                                      ("dropped_blocked", "gesperrte Seiten"),
                                                      ("dropped_unverified", "KI-Angaben ohne wörtlichen Beleg"))
               if stats.get(k)]
    if dropped:
        out += [Spacer(1, 1.5), _p("Verworfen: " + ", ".join(dropped) + ".", "small")]
    return out


def _scout_context(scout: dict) -> list:
    out: list = []
    area = scout.get("area") or {}
    checked = [a for a in area.get("authorities") or [] if a.get("checked")]
    if checked:
        out += D.subhead(f"Öffentliche Stellen im Umkreis von {area.get('radius_km', 0):g} km um "
                         f"{area.get('center_name') or 'den Standort'}", [data_table(
                             ["Stelle", "Art", "Entfernung", "Ergebnis"],
                             [[_link(f"https://{a['host']}/", a["name"], "cell") if a.get("host") else a["name"],
                               a["kind"], f"{a['km']:g} km",
                               _mark("nennt den Namen" if a.get("named") else "durchsucht, kein Treffer",
                                     SEVERITY_COLOR["ok"] if a.get("named") else INK_3)] for a in checked[:14]],
                             [40, 20, 13, 27], {2})])
    jobs = scout.get("jobs") or {}
    if jobs.get("items"):
        cities = ", ".join(f"{c} ({n})" for c, n in (jobs.get("cities") or [])[:5])
        out += D.subhead(f"Stellenanzeigen ({jobs['total']})" + (f" · {cities}" if cities else ""), [data_table(
            ["Stelle", "Ort", "Veröffentlicht"],
            [[_link(j["url"], j["title"], "cell") if j.get("url") else j["title"],
              " ".join(x for x in (j.get("postal_code"), j.get("city")) if x) or "–", _iso_de(j.get("date") or "")]
             for j in jobs["items"][:12]], [56, 26, 18])])
    science = scout.get("science") or {}
    if science.get("found"):
        out += D.subhead("Wissenschaftliche Veröffentlichungen (OpenAlex)", [Paragraph(
            _t(f"{science.get('name')} · {science.get('institution') or 'ohne Einrichtung'} · "
               f"{science.get('works_count')} Werke · "
               f"{'Einrichtung im Suchradius' if science.get('near') else 'Bezug unklar'}") + D.ref(science.get("source")),
            S["small"])] + D.bullets([f"{w['title']} ({w.get('year') or 'o. J.'})" for w in science.get("works") or []][:6],
                                     "small"))
    return out


def social_block(social: dict) -> list:
    rows = [[p["label"], p["handle"], _mark("passt", SEVERITY_COLOR["ok"]) if p.get("fits", True)
             else _mark("fremder Name", SEVERITY_COLOR["niedrig"]), _link(p["url"], p["url"][:60], "cell")]
            for p in social.get("profiles") or []]
    rows += [[p["label"], "Platzhalter", _mark("Vorlage", SEVERITY_COLOR["mittel"]), _link(p["url"], p["url"][:60], "cell")]
             for p in social.get("placeholders") or []]
    rows += [[f"{p.title()} (Wikidata)", v["handle"], "–",
              _link(v["url"], v["url"][:60], "cell") if v.get("url") else "–"]
             for p, v in (social.get("wikidata") or {}).items()]
    out: list = [data_table(["Netzwerk", "Profil", "Name", "Adresse"], rows, [18, 26, 16, 40])] if rows else []
    if social.get("person_profiles"):
        out += [Spacer(1, 2), _p(f"{social['person_profiles']} verlinkte Personenprofile wurden bewusst nicht "
                                 "ausgewertet.", "small")]
    return out


def tenders_block(ted: dict) -> list:
    from .tenders import _money

    out: list = []
    if ted.get("items"):
        out.append(data_table(["Datum", "Rolle", "Auftraggeber", "Gegenstand", "Wert", "Zuordnung"],
                              [[_iso_de(i["date"]), i["role"], i["buyer"][:70],
                                _link(i["url"], i["title"][:80], "cell") if i.get("url") else i["title"][:80],
                                _money(i["value"], i["currency"]), i["matched_by"]] for i in ted["items"][:15]],
                              [13, 9, 22, 29, 13, 14], numeric={4}))
    else:
        out.append(_p("Keine Bekanntmachungen, die sicher zu dieser Firma gehören.", "muted"))
    if ted.get("unassigned_count"):
        out += [Spacer(1, 2), _p(f"{ted['unassigned_count']} Bekanntmachung(en) mit ähnlichem Namen, aber anderem Ort "
                                 "wurden bewusst nicht zugeordnet.", "small")]
    return out


def _company_sections(sec: Sections, sections: dict, brief: bool = False) -> list:
    out = []
    reg = sections.get("register") or {}
    wd = sections.get("wikidata") or {}
    check = sections.get("consistency") or {}
    if reg.get("found"):
        out += sec.head("Handelsregister", "Registerauszug mit Gesellschaftern und Bilanzkennzahlen · zugeordnet über "
                                           "Gericht und Nummer")
        out += register_block(reg)
    elif reg.get("candidates"):
        out += sec.head("Handelsregister", "Mehrere Firmen passen – keine wurde ausgewertet" if reg.get("ambiguous")
                        else "Kein eindeutiger Eintrag – ähnliche Firmen")
        out.append(data_table(["Firma", "Register", "Gericht", "Sitz", "Status"],
                              [[c["name"], c["register"], c["court"], c["city"], "aktiv" if c["active"] else "gelöscht"]
                               for c in reg["candidates"][:8]], [34, 16, 20, 18, 12]))
    imp = sections.get("imprint") or {}
    if imp.get("found"):
        out += sec.head("Impressum", "Pflichtangaben der Website nach § 5 DDG · gelesen mit "
                        + (imp.get("method") or "Regeln") + (f" ({imp['ai_model']})" if imp.get("ai_model") else ""))
        out += imprint_block(imp)
    elif imp.get("reachable") and "found" in imp:
        out += sec.head("Impressum", "Pflichtangaben der Website nach § 5 DDG")
        out.append(_p("Auf der Website wurde kein Impressum gefunden.", "muted"))
    trails = sections.get("trails") or {}
    if trails.get("steps"):
        out += sec.head("Querverbindungen", "Funde einer Quelle stoßen die nächste an – Websuche, Impressen fremder "
                                            "Websites, Rückwärtssuche, Register, Sanktionslisten")
        out += trails_block(trails)
    scout = sections.get("scout") or {}
    if scout.get("tasks") and not brief:
        out += sec.head("KI-Ermittler", "Selbstständige Suche: Plan, Teil-Agenten, Suchradius – nur wörtlich "
                                        "belegte Funde")
        out += scout_block(scout)
    elif scout.get("tasks"):
        context = scout_block(scout, brief=True)
        if context:
            out += sec.head("Stellen, Anzeigen, Veröffentlichungen", "Was der KI-Ermittler außer Textstellen gefunden "
                                                                     "hat – alles verlinkt", icon="briefcase")
            out += context
    if check.get("rows"):
        out += sec.head("Quellenabgleich", "Dieselbe Angabe aus mehreren öffentlichen Quellen – Abweichungen sind "
                                           "markiert")
        out += consistency_block(check)
    social = sections.get("social") or {}
    if social.get("profiles") or social.get("placeholders") or social.get("wikidata"):
        out += sec.head("Social Media", "Profile, die die Firma selbst verlinkt, und Kennungen aus Wikidata · die "
                                        "Netzwerke selbst werden nicht abgerufen")
        out += social_block(social)
    pictures = (sections.get("images") or {}).get("items") or []
    if pictures:
        info = sections.get("images") or {}
        bits = [f"{len(pictures)} Bilder"]
        if info.get("vision"):
            bits.append(f"beschrieben von {info['vision'].get('model')}")
        if info.get("reverse"):
            bits.append(f"{info['reverse'].get('searched', 0)} rückwärts gesucht (Google Cloud Vision)")
        out += sec.head("Bilder der Website", " · ".join(bits) + " · Metadaten der Originaldateien")
        out += images_block(pictures)
    ted = sections.get("tenders") or {}
    if "found" in ted:
        out += sec.head("EU-Ausschreibungen", "TED – Supplement zum Amtsblatt der EU · zugeordnet nur über USt-IdNr. "
                                              "oder Name mit Ort")
        out += tenders_block(ted)
    if wd.get("found"):
        out += sec.head("Wikidata-Steckbrief", "Gemeinschaftlich gepflegt – wichtige Angaben im Register prüfen")
        facts = [{"label": k, "value": v} for k, v in (
            ("Beschreibung", wd.get("description")), ("Gegründet", wd.get("inception")),
            ("Hauptsitz", ", ".join(x for x in (wd.get("hq"), wd.get("country")) if x)),
            ("Branche", ", ".join(wd.get("industry") or [])), ("Leitung", ", ".join(wd.get("ceo") or [])),
            ("Mutter / Eigentümer", ", ".join(dict.fromkeys((wd.get("parent") or []) + (wd.get("owner") or [])))),
            ("ISIN", wd.get("isin")), ("LEI", wd.get("lei")), ("Website", wd.get("website")))]
        grid = facts_grid(facts)
        out.append(KeepTogether([Paragraph(_t(wd["name"]), S["h3"]), Spacer(1, 1.5)] + ([grid] if grid else [])))
        if wd.get("subsidiaries"):
            out += [Spacer(1, 2.5 * mm), _p("Tochtergesellschaften: " + ", ".join(wd["subsidiaries"]), "muted")]
        out += [Spacer(1, 1.5), _link(wd["url"], f"Eintrag {wd['id']} bei Wikidata (CC0)")]
    return out


def case_story(case: dict, sec: Sections | None = None, hero: bytes | None = None, brief: bool = False) -> list:
    """Die Kapitel eines Rechercheberichts (ohne Deckblatt, Inhalt und Anhang).

    ``brief``: Seite 1 (Lagebild) und „Erkenntnisse“ stehen schon davor – keine eigene Zusammenfassung, kein
    KI-Ermittler-Kapitel mit Fundtabelle."""
    sec = sec or Sections()
    result = case.get("result") or {}
    sections = result.get("sections") or {}
    purpose = case.get("purpose_label", "") + (f" – {case['purpose_note']}" if case.get("purpose_note") else "")
    story: list = [] if brief else summary_block(sec, result, purpose)

    site = sections.get("site") or {}
    view = sections.get("siteview") or {}
    def compare() -> list:
        return siteview_block(view, site.get("hq")) if (view.get("ortho") or view.get("photos")
                                                         or view.get("assessment")) else []
    if site.get("found"):
        block = site_block(site, (sections.get("register") or {}).get("name") or case.get("target", ""),
                           between=compare, png=hero)
        if block:
            story += sec.head("Firmensitz in 3D", "OpenStreetMap-Gebäude auf dem amtlichen Luftbild – mit den "
                                                  "Straßenfotos als Kamerapunkte" if site.get("ground") else
                              "Standortmodell aus offenen Kartendaten – so sieht es an der Registeranschrift aus")
            story += block

    findings = sorted([f for f in result.get("findings") or [] if f["severity"] != "ok"],
                      key=lambda f: D.SEVERITY_ORDER.index(f["severity"]))
    good = [f for f in result.get("findings") or [] if f["severity"] == "ok"]
    if findings or good:
        count = len(findings)
        sorted_note = f"{count} Befunde, nach Schwere sortiert"
        story += sec.head("Befunde", sorted_note + " · "
                          + ("ein Klick auf [n] oder einen Link öffnet die Fundstelle" if brief else
                             "Belegmarken [n] verweisen auf das Quellenverzeichnis"), icon="alert-circle" if brief else None)
        matrix = D.finding_matrix(findings) if not brief or len(findings) >= 5 else None
        if matrix:
            story.append(D.figure(matrix, "Befundmatrix – wo sich die Auffälligkeiten häufen (Bereich × Schwere)"))
        story += D.findings_register(findings)
        if good:
            story += [Spacer(1, 4 * mm), KeepTogether([Paragraph("OHNE BEFUND – GEPRÜFT UND IN ORDNUNG", S["label"]),
                                                       Spacer(1, 1)] + D.findings_register(good[:1], compact=True))]
            story += D.findings_register(good[1:], compact=True)

    ai = sections.get("ai") or {}
    if ai.get("summary") or ai.get("items"):
        story += sec.head("KI-Analyse", f"Modell {ai.get('model', '')} ({ai.get('provider_label', '')}) · verbindet "
                                        "die Befunde zu Zusammenhängen")
        story += ai_block(ai)

    facts = result.get("facts") or []
    if len(facts) > 9 and brief:  # die ersten neun stehen schon im Steckbrief auf Seite 1
        story += sec.head("Weitere Eckdaten", "Stammdaten mit Beleg – ein Klick auf [n] öffnet die Fundstelle",
                          icon="list")
        story.append(facts_grid(facts[9:]))
    elif len(facts) > 9:
        story += sec.head("Eckdaten", "Alle Stammdaten mit Belegmarke")
        story.append(facts_grid(facts))

    charts = [c for c in result.get("charts") or [] if c.get("spec")]
    if charts:
        story += sec.head("Kennzahlen und Entwicklung", "Diagramme wie in der Oberfläche · Werte laut angegebener Quelle")
        story += chart_images([{**c, "source": "GDELT (Online-Nachrichten)" if c.get("key") == "zeitreihe" else
                                "Jahresabschlüsse im Bundesanzeiger über OpenRegister"} for c in charts])

    story += _company_sections(sec, sections, brief)

    sanctions = sections.get("sanctions") or {}
    if sanctions:
        hits = sanctions.get("hits") or []
        story += sec.head("Sanktionslisten", "Abgleich mit den Listen von EU, UN und OFAC – lokal, ohne Weitergabe")
        if hits:
            story.append(data_table(["Geprüft", "Listeneintrag", "Liste", "Ähnlichkeit", "Programm"],
                                    [[f"{h['query']} ({h.get('role') or ''})".replace(" ()", ""),
                                      f"{h['name']} · {h.get('kind_label', '')}", f"{h.get('list_label', '')} "
                                      f"{h.get('ref', '')}", _mark(f"{round(h['score'] * 100)} %",
                                                                   SEVERITY_COLOR["hoch"] if h["score"] >= 0.9
                                                                   else SEVERITY_COLOR["mittel"], "cellr"),
                                      h.get("programme") or "–"] for h in hits[:20]], [24, 30, 18, 12, 16], {3}))
            story += [Spacer(1, 2), _p("Treffer bedeuten Namensähnlichkeit. Vor jeder Entscheidung manuell prüfen "
                                       "(Geburtsdatum, Anschrift, Register).", "small")]
        else:
            checked = sanctions.get("checked") or []
            story.append(Paragraph(D.chip("Kein Treffer", SEVERITY_COLOR["ok"], 7) + "&nbsp; "
                                   + _t(f"Geprüft: {', '.join(checked[:14])}." if checked else ""), S["muted"]))

    leaks = sections.get("breaches") or {}
    if leaks:
        story += sec.head("Bekannte Datenlecks", f"Have I Been Pwned · Dienst {leaks.get('domain', '')} "
                                                  "(nicht einzelne E-Mail-Adressen)")
        if leaks.get("items"):
            story.append(data_table(["Dienst", "Datum", "Konten", "Abgeflossene Daten"],
                                    [[b["title"], _iso_de(b.get("date") or ""), f"{b['count']:,}".replace(",", "."),
                                      ", ".join((b.get("data_de") or b["data"])[:6])] for b in leaks["items"][:10]],
                                    [26, 13, 13, 48], {2}))
        else:
            story.append(Paragraph(D.chip("Kein bekannter Einbruch", SEVERITY_COLOR["ok"], 7), S["muted"]))
        story += [Spacer(1, 2), _p("Quelle: Have I Been Pwned (haveibeenpwned.com), CC BY 4.0.", "small")]

    looks = (sections.get("lookalikes") or {}).get("registered") or []
    if looks:
        story += sec.head("Verwechselbare Domains", "Registrierte Schreibvarianten – mögliche Phishing-Absender")
        story.append(data_table(["Domain", "Art", "Website", "E-Mail", "Einschätzung"],
                                [[r["display"], r["type"], "ja" if r["a"] else "nein", "ja" if r["mx"] else "nein",
                                  _mark(SEVERITY_LABEL[r["risk"]], SEVERITY_COLOR.get(r["risk"], INK_3))]
                                 for r in looks[:30]], [30, 26, 12, 12, 20]))

    file_meta = sections.get("file") or {}
    if file_meta:
        story += sec.head(f"Metadaten: {file_meta.get('name', '')}", file_meta.get("type", ""))
        grid = facts_grid([{"label": k, "value": v} for k, v in (file_meta.get("fields") or {}).items()])
        if grid:
            story.append(grid)
        if file_meta.get("gps"):
            gps = file_meta["gps"]
            story += [Spacer(1, 2 * mm), Paragraph(
                D.chip(f"GPS-Position {gps['lat']}, {gps['lon']}", SEVERITY_COLOR["hoch"], 7.4, upper=False) + " – "
                f'<link href="https://www.openstreetmap.org/?mlat={gps["lat"]}&amp;mlon={gps["lon"]}#map=16/'
                f'{gps["lat"]}/{gps["lon"]}" color="{hexof(ACCENT)}">auf der Karte zeigen</link>', S["body"])]

    articles = (sections.get("news") or {}).get("articles") or []
    if articles:
        story += sec.head("Presse", "Online-Nachrichten der letzten Monate (GDELT)")
        story.append(data_table(["Datum", "Quelle", "Titel", "Hinweis"],
                                [[_iso_de(a["date"]), a["domain"], _link(a["url"], a["title"], "cell") if a.get("url")
                                  else a["title"], _mark(", ".join(a["flags"]), SEVERITY_COLOR["mittel"])
                                  if a.get("flags") else "–"] for a in articles[:14]], [13, 18, 51, 18]))

    subs = (sections.get("certificates") or {}).get("subdomains") or []
    if subs:
        story += sec.head("Öffentlich bekannte Subdomains", f"{len(subs)} aus der Zertifikatstransparenz")
        story.append(Paragraph(_t(" · ".join(subs[:120])), S["mono"]))

    drawing = graph_drawing(result.get("graph") or {}, (result.get("graph") or {}).get("root"))
    if drawing:
        story += sec.head("Beziehungen", "Gefundene Firmen, Personen, Domains und ihre Verbindungen")
        story.append(D.figure(drawing, "Beziehungsgeflecht – rote Linien führen zu Sanktionslisteneinträgen"))
    return story


def appendix(sec: Sections, result: dict, legal_note: str, case: dict | None = None) -> list:
    """Anhang: Quellenverzeichnis, nicht erreichbare Quellen, Suchprotokoll, Methodik und rechtlicher Hinweis.

    Mit ``case`` (neuer Bericht seit 0.65.0) kompakt: Schnittstellen-Abfragen gebündelt, jede Fundstelle mit Link
    für Menschen, Suchprotokoll des KI-Ermittlers und bei Personen das bewusst Weggelassene."""
    from . import pdf_lage

    out: list = []
    letters = iter("ABCDEFG")
    sources = result.get("sources") or []
    if sources:
        if case is not None:
            out += sec.appendix(next(letters), "Quellen", f"{len(sources)} Fundstellen · ein Klick öffnet die Seite, "
                                                         "gleichartige Abfragen sind gebündelt", icon="list")
            out += pdf_lage.sources_compact(sources)
        else:
            out += sec.appendix(next(letters), "Quellenverzeichnis", "Jede Fundstelle mit Abrufzeit – nachprüfbar")
            out.append(D.sources_table(sources))
    errors = result.get("errors") or []
    if errors:
        out += [Spacer(1, 4 * mm), Paragraph("NICHT ODER NUR TEILWEISE VERFÜGBAR", S["label"]), Spacer(1, 1)]
        out += D.bullets([f"{e['source_name']}: {e['message']}" for e in errors], "small")
    scout = (result.get("sections") or {}).get("scout") or {}
    if case is not None and scout.get("tasks"):
        out += sec.appendix(next(letters), "Wie gesucht wurde", "Suchprotokoll des KI-Ermittlers – die Funde selbst "
                                                                "stehen unter „Erkenntnisse“", icon="search")
        out += pdf_lage.search_log(scout)
    out += sec.appendix(next(letters), "Methodik und rechtlicher Hinweis",
                        "Wie dieser Bericht entsteht und wo seine Grenzen liegen", icon="shield" if case else None)
    omitted = ((result.get("sections") or {}).get("person") or {}).get("omitted") or []
    if case is not None and omitted:
        out += [Paragraph("BEWUSST WEGGELASSEN", S["label"]), Spacer(1, 1)]
        out += D.bullets([f"**{o['title']}:** {o['text']}" for o in omitted], "small")
        out.append(Spacer(1, 3 * mm))
    out += [_p("Ægis fragt ausschließlich öffentlich zugängliche Quellen über dokumentierte Schnittstellen ab, ordnet "
               "die Treffer nach festen Regeln zu und protokolliert jede Anfrage mit Zweck und Zeitpunkt. Befunde "
               "entstehen aus nachvollziehbaren Regeln (z. B. Offenlegungsfrist nach § 325 HGB, Namensähnlichkeit "
               "in Sanktionslisten); jede Aussage trägt eine Belegmarke. Sprachmodelle verbinden die Befunde nur zu "
               "Zusammenhängen und sind als KI-Einschätzung gekennzeichnet.", "muted")]
    out += legal_block(legal_note)
    return out


def _md_quellen(body: list[str]) -> list:
    rows = []
    for line in body:
        match = re.match(r"^-\s*\*\*\[(\d+)\]\*\*\s*(.*)$", line.strip())
        if not match:
            continue
        found = _MD_LINK.search(match.group(2))
        rows.append([Paragraph(f'<font name="{D.MONO}" color="{hexof(ACCENT)}">[{match.group(1)}]</font>', S["cell"]),
                     _link(found.group(2), found.group(1), "cell") if found else _p(match.group(2), "cell")])
    return rows


_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def deep_block(items: list[dict], sec: Sections | int) -> list:
    """Tiefenrecherchen mit lokaler KI: Leitfrage, Kurzfazit, Abschnitte mit Belegen, offene Punkte, Quellen."""
    if isinstance(sec, int):  # ältere Aufrufe übergeben die nächste Kapitelnummer
        sec = Sections(sec - 1)
    out: list = []
    for index, item in enumerate(items):
        lines = (item.get("report") or "").replace("\r\n", "\n").split("\n")
        parts: list[tuple[str, list[str]]] = []
        meta = ""
        for line in lines:
            if line.startswith("# "):
                continue
            if line.startswith("## "):
                parts.append((line[3:].strip(), []))
            elif not parts and line.strip().startswith("*") and not meta:
                meta = line.strip().strip("*")
            elif parts:
                parts[-1][1].append(line)
        meta = re.sub(r"^(?:Zwischenstand der )?Tiefenrecherche mit dem lokalen ", "", meta)  # steht schon im Titel
        title = "Tiefenrecherche mit lokaler KI" + (" – Zwischenstand" if item.get("interim") else "") + (
            f" ({index + 1})" if len(items) > 1 else "")
        out += sec.head(title, meta[:160])
        stats = re.findall(r"(\d+)\s+(Suchen|Seiten gelesen|Funde|Quellen)", meta)
        if stats:
            out += [D.kpi_tiles([(n, label) for n, label in stats[:4]]), Spacer(1, 4 * mm)]
        out += [Paragraph("LEITFRAGE", S["label"]), Spacer(1, 1), _p(item.get("question", ""), "lead"),
                Spacer(1, 4 * mm)]
        if item.get("interim"):
            out += [D.callout([_p("Die Recherche ist noch nicht abgeschlossen. Unten stehen die bisher festgehaltenen "
                                  "Funde mit ihren Quellen; das Modell hat sie noch nicht zu einem Bericht verdichtet.",
                                  "small")], "accent", "Zwischenstand"), Spacer(1, 3 * mm)]
        for head, body in parts:
            text = "\n".join(body).strip()
            if head == "Kurzfazit":
                out += [D.callout([_p(_MD_LINK.sub(r"\1", text), "lead")], "ai", "Kurzfazit"), Spacer(1, 3 * mm)]
            elif head == "Quellen":
                rows = _md_quellen(body)
                if rows:
                    title = Paragraph("QUELLEN DER TIEFENRECHERCHE", S["label"])
                    title.keepWithNext = True
                    out += [Spacer(1, 2 * mm), title, Spacer(1, 1.5), data_table(["Nr.", "Fundstelle"], rows, [7, 93])]
            else:
                flows = markdown_flowables(_MD_LINK.sub(r"\1", text))
                out += D.subhead(head, flows) + [Spacer(1, 1.5 * mm)]
        out += [Spacer(1, 2 * mm), Paragraph(
            f'<font color="{hexof(ACCENT_2)}">KI-Einschätzung</font> – automatisch mit einem lokalen Sprachmodell '
            "zusammengetragen, auf Grundlage öffentlich zugänglicher Webseiten. Aussagen sind mit Quellennummern "
            "belegt, aber nicht von Menschen geprüft – wichtige Punkte bitte an der Quelle nachlesen.", S["small"])]
    return out


def case_pdf(case: dict, legal_note: str, map_png: bytes | None = None) -> bytes:
    """Recherchebericht: Lagebild auf Seite 1, Erkenntnisse mit Links, Details, Weiterrecherche, kompakter Anhang."""
    from . import links, pdf_lage

    result = case.get("result") or {}
    sections = result.get("sections") or {}
    sources = links.with_links(result.get("sources") or [])
    D.begin_document(sources)
    buffer = io.BytesIO()
    created = _date(case.get("created_at"))
    person = case.get("kind") == "personcheck"
    purpose = case.get("purpose_label", "") + (f" ({case['purpose_note']})" if case.get("purpose_note") else "")
    kicker = "Personen-Akte · Personenprüfung" if person else f"OSINT-Bericht · {case.get('kind_label', '')}"
    doc = ReportDoc(buffer, kicker, case["target"], f"Zweck: {purpose}", f"Ægis · Fall {case['id']} · erstellt {created}",
                    f"{'Personen-Akte' if person else 'OSINT-Bericht'} · {case['target']}", cover=False,
                    footer="Öffentliche Quellen · Befunde sind Hinweise, keine Tatsachenfeststellungen")
    found = pdf_lage.insights(case)
    caption = ("Karte: angegebener Standort, Wohnorte der Kandidaten laut Handelsregister und Aufnahmeort des Bildes · "
               "© OpenStreetMap-Mitwirkende") if person and map_png else ""
    story = pdf_lage.lead_page(case, kicker, found, map_png if person else None, caption)
    sec = Sections()
    story += pdf_lage.insights_section(sec, case, found)
    if person:
        from .pdf_person import person_story

        story += person_story(case, map_png, sec, brief=True)
    else:
        story += case_story(case, sec, None, brief=True)
    from .service import deep_reports

    deep = deep_reports(case)
    if deep:
        story += deep_block(deep, sec)
    story += pdf_lage.follow_up_section(sec, case)
    story += appendix(sec, {**result, "sources": sources}, legal_note, case=case)
    doc.build_story(story)
    return buffer.getvalue()


def _person_guide() -> list[tuple[str, str]]:
    from .pdf_person import GUIDE_PERSON

    return GUIDE_PERSON


# --- Recherche-Akten ---------------------------------------------------------------------------------------------
KIND_LABEL = {"recherche": "Recherche", "notiz": "Notiz", "link": "Link", "datei": "Datei"}


def _snapshot(item: dict, base_url: str) -> list:
    data = item.get("data") or {}
    if data.get("person"):
        from .pdf_person import snapshot_block

        return snapshot_block(item, base_url)
    out = []
    findings = data.get("findings") or []
    out += [D.verdict_panel(data.get("score"), data.get("risk"), verdict_text({"findings": findings, "sources": [1]})),
            Spacer(1, 4 * mm)]
    grid = facts_grid(data.get("facts") or [])
    if grid:
        out += [KeepTogether([Paragraph("ECKDATEN", S["label"]), Spacer(1, 1.5), grid]), Spacer(1, 4 * mm)]
    if findings:
        out += [KeepTogether([Paragraph("BEFUNDE", S["label"]), Spacer(1, 1)]
                             + D.findings_register(findings[:1], compact=True))]
        out += D.findings_register(findings[1:10], compact=True)
    if data.get("ok"):
        out += [Spacer(1, 2), Paragraph(D.chip("Ohne Befund", SEVERITY_COLOR["ok"], 6.6) + "&nbsp; "
                                        + _t("; ".join(data["ok"])), S["small"])]
    charts = data.get("charts") or []
    if charts:
        out += [Spacer(1, 4 * mm)] + chart_images(charts)
    if base_url and item.get("case_available"):
        out += [Spacer(1, 1.5), _link(f"{base_url}/#/recherche/{item['case_id']}", "Vollständiger Bericht in Ægis")]
    return out


def _file_item(item: dict, load_preview: Callable[[str], bytes | None] | None) -> list:
    info = item.get("data") or {}
    meta = info.get("meta") or {}
    out = []
    picture = load_preview(info["file_id"]) if load_preview and info.get("file_id") and info.get("media") == "image" \
        else None
    size = info.get("size") or 0
    human = f"{size / 1048576:.1f} MB".replace(".", ",") if size >= 1048576 else f"{max(1, size // 1024)} KB"
    if picture:
        out.append(D.figure(D.framed_image(picture, CONTENT_W, 100 * mm, "proportional"),
                            f"{info.get('name')} · {meta.get('type') or info.get('mime')} · {human}"))
    else:
        out.append(_p(f"{info.get('name')} · {meta.get('type') or info.get('mime')} · {human}", "small"))
    if item.get("content"):
        out += [Spacer(1, 2)] + markdown_flowables(item["content"])
    if meta.get("gps"):
        gps = meta["gps"]
        out.append(Paragraph(D.chip(f"Aufnahmeort {gps['lat']}, {gps['lon']}", SEVERITY_COLOR["hoch"], 7.4, upper=False) + " – "
                             f'<link href="https://www.openstreetmap.org/?mlat={gps["lat"]}&amp;mlon={gps["lon"]}'
                             f'#map=16/{gps["lat"]}/{gps["lon"]}" color="{hexof(ACCENT)}">Karte</link>', S["body"]))
    fields = [{"label": k, "value": v} for k, v in (meta.get("fields") or {}).items()
              if k not in ("Format", "Dateigröße")][:9]
    grid = facts_grid(fields)
    if grid:
        out += [Spacer(1, 3 * mm), KeepTogether([Paragraph("METADATEN DER DATEI", S["label"]), Spacer(1, 1.5), grid])]
    if info.get("text"):
        excerpt = info["text"][:1400] + ("…" if len(info["text"]) > 1400 else "")
        out += [Spacer(1, 3 * mm), Paragraph("AUSGELESENER TEXT", S["label"]), Spacer(1, 1),
                D.callout([Paragraph(_t(excerpt).replace("\n", "<br/>"), S["small"])])]
    return out


def dossier_pdf(dossier: dict, legal_note: str, base_url: str = "",
                load_preview: Callable[[str], bytes | None] | None = None) -> bytes:
    items = dossier.get("items") or []
    D.begin_document([])
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in KIND_LABEL}
    by_ai = sum(1 for i in items if i["author"] == "ki")
    buffer = io.BytesIO()
    meta = [("Angelegt", _date(dossier["created_at"])), ("Von", dossier.get("user_name") or "–"),
            ("Zuletzt geändert", _date(dossier["updated_at"])), ("Einträge", str(len(items))),
            ("Recherchen", str(counts["recherche"])), ("Von Ægis ergänzt", str(by_ai))]
    doc = ReportDoc(buffer, "Recherche-Akte", dossier["title"], dossier.get("description") or "Gesammelte Erkenntnisse",
                    f"Ægis · Akte angelegt {_date(dossier['created_at'], False)} · {len(items)} Einträge",
                    f"Recherche-Akte · {dossier['title']}", meta=meta,
                    footer="Öffentliche Quellen und eigene Notizen · Befunde sind Hinweise, keine Tatsachenfeststellungen")
    risky = [i for i in items if i["kind"] == "recherche"]
    worst = next((r for r in ("hoch", "mittel", "gering") if any(i["data"].get("risk") == r for i in risky)), None)
    strip = [D.cover_strip([
        ("Einträge", D.t(f"{len(items)} – {counts['recherche']} Recherchen, {counts['notiz']} Notizen, "
                         f"{counts['datei']} Dateien, {counts['link']} Links")),
        ("Höchstes Risiko", D.chip(RISK_LABEL.get(worst or "", "ohne Bewertung"), RISK_COLOR.get(worst or "", INK_3), 8.6)),
        ("Von Ægis ergänzt", D.t(f"{by_ai} Einträge"))], RISK_COLOR.get(worst or "", NAVY))]
    story: list = _cover(None, "", strip)
    story += [Paragraph("INHALT", S["label"]), Spacer(1, 2 * mm), D.contents(), Spacer(1, 4 * mm)]
    sec = Sections()
    story += sec.head("Überblick", "Was in dieser Akte steht und welche Recherchen auffallen")
    story += [D.kpi_tiles([(counts["recherche"], "Recherchen"), (counts["notiz"], "Notizen"),
                           (counts["datei"], "Dateien"), (counts["link"], "Links"), (by_ai, "von Ægis ergänzt")]),
              Spacer(1, 6 * mm)]
    if risky:
        story += [KeepTogether([Paragraph("RECHERCHEN IM ÜBERBLICK", S["label"]), Spacer(1, 1.5), data_table(
            ["Ziel", "Art", "Risiko", "Prüfwert", "Stand"],
            [[i["data"].get("target", ""), i["data"].get("kind_label", ""),
              _mark(RISK_LABEL.get(i["data"].get("risk") or "", "–"), RISK_COLOR.get(i["data"].get("risk") or "", INK_3)),
              str(i["data"].get("score", "–")), _date(i["data"].get("case_created_at"), False)] for i in risky],
            [34, 20, 22, 10, 14], {3})]), Spacer(1, 6 * mm)]
        top = [(i["data"].get("target", ""), f) for i in risky for f in i["data"].get("findings") or []
               if f["severity"] == "hoch"][:4]
        if top:
            regs = D.findings_register([{**f, "area": f"{target} · {f.get('area', '')}"} for target, f in top],
                                       compact=True)
            story += [KeepTogether([Paragraph("WICHTIGSTE BEFUNDE AUS DEN RECHERCHEN", S["label"]), Spacer(1, 1)]
                                   + regs[:1])] + regs[1:]
    for item in items:
        author = "Ægis (KI)" if item["author"] == "ki" else (item.get("user_name") or "Nutzer")
        label_text = item.get("kind_label") or KIND_LABEL.get(item["kind"], item["kind"])
        block: list = sec.head(item.get("title") or label_text, f"{label_text} · {author} · {_date(item['created_at'])}")
        if item["kind"] == "recherche":
            block += _snapshot(item, base_url)
        elif item["kind"] == "datei":
            block += _file_item(item, load_preview)
        elif item["kind"] == "link":
            block += [_link(item["url"], style="body")] + ([Spacer(1, 2)] + markdown_flowables(item["content"])
                                                           if item.get("content") else [])
        else:
            content = markdown_flowables(item.get("content") or "")
            block += [D.callout(content, "ai", "Von Ægis ergänzt")] if item["author"] == "ki" and content else content
        sources = (item.get("data") or {}).get("sources") if item["kind"] != "recherche" else None
        if sources:
            block += [Spacer(1, 2 * mm), Paragraph("QUELLEN", S["label"])] + [
                _link(s["url"], f"[{n}] {s.get('title') or s['url']}") for n, s in enumerate(sources[:10], 1)]
        story += block
    if not items:
        story.append(_p("Die Akte ist noch leer.", "muted"))
    story += legal_block(legal_note)
    doc.build_story(story)
    return buffer.getvalue()


# Für ältere Aufrufer (Personen-Akte, WhatsApp-Berichte)
def finding_card(finding: dict, width: float = CONTENT_W, compact: bool = False) -> Flowable:
    return D.findings_register([finding], width, compact)[0]


def severity_bar(counts: dict, width: float):
    return D.distribution_bar(counts, width)


Image = Image  # noqa: PLW0127 – weiter importierbar
