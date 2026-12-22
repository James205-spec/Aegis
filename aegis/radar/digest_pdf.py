"""Layout of the AI radar evening report (PDF, German like the app).

Page 1 carries content, not a cover: title, key figures, "Das Wichtigste in Kürze", the image of the most important
post and two charts. Then new models (with benchmark comparison against the chosen comparison model), important
announcements (with the images of the blogs), further news as a table, the comparison values and how the report was
made. Every entry links to its source; every image and every benchmark value names where it comes from.
"""
from __future__ import annotations

import datetime as dt
import io
from zoneinfo import ZoneInfo

from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Spacer, Table, TableStyle

from ..reports import charts
from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports import icons
from ..reports.design import ACCENT, ACCENT_2, CONTENT_W, INK_2, INK_3, LINE, NAVY, S, SERIES, SOFT, ReportDoc, Sections
from .classify import KIND_LABELS

MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November",
          "Dezember"]
KIND_ICON = {"modell": "spark", "repo": "file", "release": "flag", "beitrag": "news", "post": "users"}
KIND_COLOR = {k: D.colors.HexColor(SERIES[i]) for i, k in enumerate(["modell", "beitrag", "repo", "release", "post"])}


def _style(name: str, **kw) -> ParagraphStyle:
    return ParagraphStyle(name, parent=S["body"], **kw)


EYEBROW = _style("dg-eyebrow", fontName=D.SANS_SEMI, fontSize=7.4, leading=10, textColor=ACCENT)
TITLE = _style("dg-title", fontName=D.SERIF_SEMI, fontSize=24, leading=28, textColor=NAVY)
SUB = _style("dg-sub", fontSize=10, leading=14.4, textColor=INK_2)
META = _style("dg-meta", fontSize=7.4, leading=10.4, textColor=INK_3)
CARD_TITLE = _style("dg-card", fontName=D.SANS_SEMI, fontSize=10.4, leading=14, textColor=NAVY)
MODEL_TITLE = _style("dg-model", fontName=D.SERIF_SEMI, fontSize=14, leading=18, textColor=NAVY)
TEXT = _style("dg-text", fontSize=8.8, leading=12.8, textColor=D.INK)
SMALL = _style("dg-small", fontSize=7.6, leading=10.6, textColor=INK_2)
POINT = _style("dg-point", fontSize=9.4, leading=13.8, leftIndent=11, firstLineIndent=-11, spaceAfter=3)


def _when(ts: float | None, zone: ZoneInfo, with_day: bool = False) -> str:
    if not ts:
        return "–"
    moment = dt.datetime.fromtimestamp(ts, zone)
    return moment.strftime("%d.%m. %H:%M" if with_day else "%H:%M")


def _num(value: float, unit: str = "") -> str:
    text = f"{value:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".") if unit == "%" or value % 1 else \
        f"{value:,.0f}".replace(",", ".")
    return f"{text} %" if unit == "%" else text


def _delta(value: float, unit: str) -> str:
    if abs(value) < 0.05:
        return "gleich"
    sign = "+" if value > 0 else "−"
    text = _num(abs(value), "").rstrip()
    return f"{sign}{text} {'Pp.' if unit == '%' else ''}".strip()


def _host(url: str) -> str:
    return D.short_url(url, 40).split("/")[0] if url else ""


# --- building blocks -------------------------------------------------------------------------------------------
def title_block(data: dict, zone: ZoneInfo) -> list:
    day: dt.date = data["day"]
    title = f"KI-Neuigkeiten vom {day.day}. {MONTHS[day.month - 1]} {day.year}"
    since, until = _when(data["since"], zone, True), _when(data["until"], zone, True)
    window = f"{since} and {until}" if D.english() else f"{since} bis {until} Uhr"
    sub = f"Alles, was das KI-Radar zwischen {window} neu gefunden hat – verglichen mit {data['compare']}."
    meta = ["Ægis · KI-Radar", "Abendbericht" if data["origin"] == "abend" else "Vorschau (letzte 24 Stunden)",
            f"created {until}" if D.english() else f"erstellt {until} Uhr", data.get("company") or ""]
    return [Paragraph("KI-RADAR · ABENDBERICHT", EYEBROW), Spacer(1, 1.5 * mm), Paragraph(D.t(title), TITLE),
            Spacer(1, 1.4 * mm), Paragraph(D.t(sub), SUB), Spacer(1, 2 * mm),
            Paragraph(D.t("  ·  ".join(D.tr(m) for m in meta if m)), META), Spacer(1, 4.5 * mm)]


def key_figures(data: dict) -> Table:
    return D.kpi_tiles([
        (str(len(data["models"])), "neue Modelle", KIND_COLOR["modell"]),
        (str(len(data["important"])), "wichtige Ankündigungen", KIND_COLOR["beitrag"]),
        (str(data["total"]), "Meldungen insgesamt", None),
        (str(data["sources"]), "Quellen mit Neuem", None),
    ])


def headline_box(data: dict) -> Table:
    points = [Paragraph(f"•&nbsp;&nbsp;{D.t(p)}", POINT) for p in data["headline"]]
    note = "Zusammengefasst von einem Sprachmodell aus den Meldungen unten." if data.get("headline_ai") else \
        "Aus den Meldungen unten zusammengestellt."
    return D.callout(points + [Spacer(1, 1), Paragraph(D.t(note), D.S["tiny"])],
                     kind="ai" if data.get("headline_ai") else "accent", title="Das Wichtigste in Kürze")


def _figure_image(image: dict, width: float, max_h: float | None = None):
    height = width * image["height"] / max(image["width"], 1)
    if max_h and height > max_h:
        return D.framed_image(image["data"], width, max_h, kind="proportional")
    return D.framed_image(image["data"], width)


def _caption_source(image: dict) -> str:
    return f"{image['host']} – Bild aus dem verlinkten Beitrag, Rechte beim Herausgeber"


def hero(data: dict) -> list:
    """Image of the day: the post behind the first new model, else the first important post with an image."""
    pool = [i for i in data["models"] + data["important"] if i.get("image")]
    pool.sort(key=lambda i: (not i.get("benchmarks"), i["kind"] != "modell"))
    if not pool:
        return []
    item = pool[0]
    item["hero"] = True
    return [D.figure(_figure_image(item["image"], CONTENT_W, 62 * mm), item["title"], _caption_source(item["image"]))]


def overview_charts(data: dict) -> list:
    half = (CONTENT_W - 8 * mm) / 2
    cells = []
    kinds = [(KIND_LABELS.get(k, k), v) for k, v in sorted(data["kinds"].items(), key=lambda kv: -kv[1])]
    if kinds:
        spec = {"type": "balken", "labels": [k for k, _ in kinds], "series": [{"name": "Meldungen",
                                                                               "values": [v for _, v in kinds]}]}
        cells.append(D.figure(charts.draw(spec, half), "Neues nach Art", "KI-Radar, eigene Zählung", half, keep=False))
    providers = sorted(data["providers"].items(), key=lambda kv: -kv[1])[:7]
    if providers:
        spec = {"type": "balken", "labels": [p for p, _ in providers],
                "series": [{"name": "Meldungen", "values": [v for _, v in providers]}]}
        cells.append(D.figure(charts.draw(spec, half), "Wer heute am meisten Neues hatte", "KI-Radar, eigene Zählung",
                              half, keep=False))
    out: list = []
    if len(cells) == 2:
        table = Table([cells], colWidths=[half + 8 * mm, half], hAlign="LEFT")
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (0, 0), 8 * mm), ("RIGHTPADDING", (1, 0), (1, 0), 0),
                                   ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        out.append(table)
    else:
        for cell in cells:
            out += cell
    stats = data.get("stats") or []
    if len(stats) >= 3 and any(day["total"] for day in stats):
        labels = [dt.date.fromisoformat(day["day"]).strftime("%d.%m.") for day in stats]
        models = [day["kinds"].get("modell", 0) for day in stats]
        others = [day["total"] - m for day, m in zip(stats, models)]
        spec = {"type": "saeulen", "labels": labels, "series": [{"name": "Neue Modelle", "values": models},
                                                                {"name": "Andere Meldungen", "values": others}]}
        out.append(D.figure(charts.draw(spec, CONTENT_W, 44 * mm), "Funde der letzten 14 Tage",
                            "KI-Radar, eigene Zählung"))
    return out


def comparison_block(item: dict, data: dict) -> list:
    """Benchmarks of a new model next to the comparison model – chart for percentages, table for everything."""
    ref = data["reference"]
    rows = item.get("comparison") or []
    out: list = []
    source = item.get("bench_source") or ""
    link = D.href(source, D.short_url(source, 60)) if source else "Beitrag"
    if item.get("bench_searched"):
        found = f"gefunden über die Websuche: {link}"
    elif item.get("bench_post"):
        found = f"aus der Ankündigung „{D.t(item['bench_post'])}“: {link}"
    else:
        found = f"laut {link}"
    if rows:
        percent = [r for r in rows if r["unit"] == "%"][:8]
        if len(percent) >= 1:
            name = item["label"] or item["title"]
            spec = {"type": "saeulen", "unit": "%", "labels": [r["label"] for r in percent],
                    "series": [{"name": D.shorten(name, D.SANS, 7, 60 * mm), "values": [r["new"] for r in percent]},
                               {"name": ref["name"], "values": [r["ref"] for r in percent]}]}
            out.append(D.figure(charts.draw(spec, CONTENT_W, 50 * mm),
                                f"{name} im Vergleich zu {ref['name']} (gleiche Benchmarks, gleiche Version)",
                                f"{_host(source)} und {_host(ref.get('source', ''))}"))
        table = [["Benchmark", item["label"] or "Neues Modell", ref["name"], "Unterschied"]]
        notes = []
        for r in rows:
            mark = ""
            if r.get("ref_note"):
                notes.append(f"{r['label']}: {r['ref_note']}")
                mark = "*" * len(notes) if len(notes) <= 3 else f" ({len(notes)})"
            table.append([r["label"] + (f" ({r['note']})" if r["note"] else ""), _num(r["new"], r["unit"]),
                          _num(r["ref"], r["unit"]) + mark, _delta(r["delta"], r["unit"])])
        out.append(D.data_table(table[0], table[1:], [46, 18, 18, 18], numeric={1, 2, 3}))
        if notes:
            out.append(Paragraph(D.t(f"Vergleichswerte von {ref['name']}: " + "; ".join(
                f"{'*' * (i + 1) if i < 3 else f'({i + 1})'} {n}" for i, n in enumerate(notes)) + "."), SMALL))
        out.append(Paragraph(f"Werte {found}; Vergleichswerte: "
                             + (D.href(ref["source"], D.short_url(ref["source"], 60)) if ref.get("source") else "–"),
                             SMALL))
        return out
    values = item.get("benchmarks") or []
    if values:
        table = [[v["label"] + (f" ({v['note']})" if v.get("note") else ""), _num(v["value"], v.get("unit", ""))]
                 for v in values[:10]]
        out.append(D.data_table(["Benchmark", "Wert"], table, [70, 30], numeric={1}))
        out.append(Paragraph(f"Werte {found}. {D.t(ref['name'])} nennt für diese Benchmarks (in dieser Version) "
                             "keine Werte – deshalb kein direkter Vergleich.", SMALL))
        return out
    searched = " Auch die Websuche hat noch keine belastbaren Werte gefunden." if data.get("searched") else ""
    return [Paragraph(D.t(f"Noch keine Benchmark-Werte veröffentlicht – der Vergleich mit {ref['name']} folgt, "
                          f"sobald das Radar sie findet.{searched}"), SMALL)]


def model_card(item: dict, data: dict, zone: ZoneInfo) -> list:
    name = item["label"] or item["title"]
    seen = [item["source"]] + item.get("also", [])
    first = f"zuerst gesehen {_when(item['at'], zone)} Uhr bei {seen[0]}"
    also = (" · auch bei " + ", ".join(seen[1:3])) if len(seen) > 1 else ""
    facts = [D.chip(item["provider"] or "Modell", KIND_COLOR["modell"], 6.6),
             f'<font color="{D.hexof(INK_3)}">{D.t(first + also)}</font>']
    head = [Paragraph(D.t(name), MODEL_TITLE), Spacer(1, 0.6 * mm),
            Paragraph("&nbsp;&nbsp;&nbsp;".join(facts), SMALL)]
    if item["title"] != name:
        head.append(Paragraph(f'<font name="{D.MONO}" size="7.4" color="{D.hexof(INK_2)}">{D.t(item["title"])}</font>',
                              SMALL))
    text = item.get("kurz") or (item["summary"] if item["summary"] and item["summary"] != item["title"] else "")
    body: list = []
    if text:
        body.append(Paragraph(D.t(text[:600]), TEXT))
    if item["url"]:
        body.append(Paragraph(D.href(item["url"], D.short_url(item["url"], 80)), SMALL))
    image = []
    if item.get("image"):
        image = [Spacer(1, 2 * mm), D.figure(_figure_image(item["image"], CONTENT_W, 62 * mm), item["title"],
                                             _caption_source(item["image"]))]
    block = comparison_block(item, data)
    bench = [Spacer(1, 2.4 * mm), KeepTogether([Paragraph(f"BENCHMARKS IM VERGLEICH ZU "
                                                          f"{D.t(data['reference']['name'].upper())}", S["label"]),
                                                Spacer(1, 1.2 * mm), block[0]])] + block[1:]
    return [KeepTogether(head + [Spacer(1, 1.6 * mm)] + body), *image, *bench,
            Spacer(1, 3 * mm), _rule(), Spacer(1, 2 * mm)]


def _rule() -> Table:
    line = Table([[""]], colWidths=[CONTENT_W], rowHeights=[0.1])
    line.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE)]))
    return line


def news_card(item: dict, data: dict, zone: ZoneInfo) -> list:
    kind = item["kind"]
    tags = [D.chip(KIND_LABELS.get(kind, kind), KIND_COLOR.get(kind, INK_3), 6.4),
            f'<font color="{D.hexof(INK_3)}">{D.t(item["source"])} · {_when(item["at"], zone)} Uhr'
            + (D.t(f" · auch bei {', '.join(item['also'][:2])}") if item.get("also") else "") + "</font>"]
    title = D.href(item["url"], item["title"], arrow=False, color=NAVY) if item["url"] else D.t(item["title"])
    text: list = [Paragraph(title, CARD_TITLE), Spacer(1, 0.6 * mm), Paragraph("&nbsp;&nbsp;&nbsp;".join(tags), SMALL),
                  Spacer(1, 1.4 * mm)]
    if item.get("kurz"):
        text.append(Paragraph(f'<font color="{D.hexof(ACCENT_2)}">KI-Kurzfassung:</font> {D.t(item["kurz"])}', TEXT))
    summary = item["summary"] if item["summary"] and item["summary"] != item["title"] else ""
    if summary:
        text.append(Paragraph(D.t(summary[:520]), TEXT))
    if item["url"]:
        text.append(Spacer(1, 1 * mm))
        text.append(Paragraph(D.href(item["url"], D.short_url(item["url"], 70)), SMALL))
    rows: list = []
    image = None if item.get("hero") else item.get("image")  # the image of the day is not shown twice
    if image:
        img_w = 58 * mm
        pic = [_figure_image(image, img_w, 46 * mm), Spacer(1, 1 * mm),
               Paragraph(D.t(f"Bild: {image['host']}"), D.S["tiny"])]
        card = Table([[pic, text]], colWidths=[img_w + 5 * mm, CONTENT_W - img_w - 5 * mm], hAlign="LEFT")
    else:
        card = Table([[icons.Badge(KIND_ICON.get(kind, "news"), 7.4 * mm, KIND_COLOR.get(kind, ACCENT)), text]],
                     colWidths=[11 * mm, CONTENT_W - 11 * mm], hAlign="LEFT")
    card.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE)]))
    rows.append(card)
    if item.get("benchmarks") and not item.get("shown_with_model"):
        block = comparison_block(item, data)
        rows += [Spacer(1, 1.6 * mm), KeepTogether([Paragraph(f"BENCHMARKS LAUT BEITRAG · VERGLEICH MIT "
                                                               f"{D.t(data['reference']['name'].upper())}", S["label"]),
                                                     Spacer(1, 1 * mm), block[0]])] + block[1:] + [Spacer(1, 2 * mm)]
    elif item.get("benchmarks"):
        rows.append(Paragraph(D.t(f"Benchmarks dieses Beitrags: siehe {item['shown_with_model']} unter „Neue Modelle“."),
                              SMALL))
    return rows


def rest_table(data: dict, zone: ZoneInfo, most: int = 45) -> list:
    rows = []
    for item in data["rest"][:most]:
        title = D.href(item["url"], item["title"][:140], arrow=True) if item["url"] else D.t(item["title"][:140])
        rows.append([_when(item["at"], zone), Paragraph(title, D.S["cell"]), item["source"],
                     KIND_LABELS.get(item["kind"], item["kind"])])
    out: list = [D.data_table(["Zeit", "Meldung", "Quelle", "Art"], rows, [10, 60, 20, 10])]
    if len(data["rest"]) > most:
        out.append(Paragraph(D.t(f"… und {len(data['rest']) - most} weitere – alle im KI-Radar in Ægis."), SMALL))
    return out


def reference_block(data: dict) -> list:
    ref = data["reference"]
    if not ref["values"]:
        return [Paragraph(D.t(f"Für {ref['name']} hat Ægis noch keine Benchmark-Werte gefunden. Tipp: unter "
                              "Einstellungen → KI-Radar die Adresse der Ankündigung des Modells eintragen."), TEXT)]
    origin = {"offiziell": "offizielle Werte des Herstellers, in Ægis hinterlegt",
              "gefunden": "von Ægis in einer Ankündigung gefunden (wörtlich geprüft)"}.get(ref.get("origin"), "")
    rows = [[v["label"], _num(v["value"], v.get("unit", "")), v.get("note") or "",
             Paragraph(D.href(v.get("source") or ref.get("source", ""), _host(v.get("source") or ref.get("source", ""))),
                       D.S["cell"])] for v in ref["values"]]
    out = [D.data_table(["Benchmark", "Wert", "Hinweis", "Quelle"], rows, [40, 15, 22, 23], numeric={1})]
    line = f"{ref['name']}: {origin}" + (f", Stand {D.iso_de(ref['date'])}" if ref.get("date") else "") + "."
    out.append(Paragraph(D.t(line), SMALL))
    return out


def method_block(data: dict, zone: ZoneInfo) -> list:
    points = [
        f"Zeitraum: {_when(data['since'], zone, True)} bis {_when(data['until'], zone, True)} Uhr ({data['zone']}). "
        f"Gezählt wird jede Neuigkeit einmal – taucht sie in mehreren Quellen auf, steht das unter „auch bei“.",
        "Bilder stammen aus den verlinkten Beiträgen (Vorschaubild der Seite). Ægis lädt sie nur, wenn robots.txt den "
        "Abruf erlaubt; die Rechte liegen bei den Herausgebern.",
        "Benchmark-Werte stehen wörtlich auf der verlinkten Seite. Ægis vergleicht nur gleiche Benchmarks in gleicher "
        "Version und rechnet nichts hoch. In Vergleichstabellen gilt die erste Zahl nach dem Benchmark – bitte im "
        "Zweifel auf der Seite nachsehen.",
        f"Vergleichsmodell: {data['compare']}. Ändern im KI-Radar unter „Benachrichtigungen“ – dort auch Uhrzeit, "
        "Dauer-Benachrichtigungen statt PDF oder alles aus.",
    ]
    return [Paragraph(f"•&nbsp;&nbsp;{D.t(p)}", POINT) for p in points]


# --- document ------------------------------------------------------------------------------------------------------
def render(data: dict) -> bytes:
    zone = ZoneInfo(data.get("zone") or "Europe/Berlin")
    links = [{"title": i["title"], "link": i["url"]} for i in data["items"] if i.get("url")]
    D.begin_document(links)
    buffer = io.BytesIO()
    day: dt.date = data["day"]
    doc = ReportDoc(buffer, "KI-Radar · Abendbericht", f"KI-Neuigkeiten vom {day.strftime('%d.%m.%Y')}",
                    f"Verglichen mit {data['compare']}", f"Ægis · KI-Radar · {day.strftime('%d.%m.%Y')}",
                    f"KI-Radar · Abendbericht {day.strftime('%d.%m.%Y')}", cover=False,
                    classification="Intern", footer="Öffentliche Quellen · Links führen zu den Originalbeiträgen")
    story = title_block(data, zone) + [key_figures(data), Spacer(1, 5 * mm), headline_box(data), Spacer(1, 5 * mm)]
    story += hero(data)
    story += overview_charts(data)
    sec = Sections()
    if data["models"]:
        story += sec.head("Neue Modelle", f"{len(data['models'])} neu – Benchmarks im Vergleich zu {data['compare']}",
                          icon="spark")
        for item in data["models"]:
            story += model_card(item, data, zone)
    if data["important"]:
        story += sec.head("Wichtige Ankündigungen", "aus Blogs, Changelogs und Profilen der Anbieter", icon="news")
        for item in data["important"]:
            story += news_card(item, data, zone)
    if data["rest"]:
        story += sec.head("Weitere Meldungen", f"{len(data['rest'])} Einträge – jeder Titel öffnet die Quelle",
                          icon="list")
        story += [Spacer(1, 0.1)] + rest_table(data, zone)
    story += sec.head(f"Vergleichswerte: {data['reference']['name']}", "womit neue Modelle verglichen werden",
                      icon="chart")
    story += [Spacer(1, 0.1)] + reference_block(data)
    story += sec.appendix("A", "So entsteht der Bericht", icon="info")
    story += method_block(data, zone)
    doc.build_story(story)
    return buffer.getvalue()
