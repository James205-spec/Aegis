"""PDF-Berichte des WhatsApp-Agenten: Verhaltensprofil (mit Schreibstil und sozialer Bilanz) und Kontaktprofil.

Verhaltensprofil:
  1. Auf einen Blick – Eckdaten, KI-Kurzbild und Kommunikationstyp
  2. Kommunikationsprofil – Dimensionen als Balken, Muster, Stärken, Entwicklungsfelder (je mit Zitat)
  3. Schreibstil – gemessene Regeln, Längenverteilung, Satzenden, Stilregeln und typische Formulierungen
  4. Nach Beziehung – Familie, Partnerschaft, Freunde, Arbeit im Vergleich
  5. Tagesrhythmus – Wochentag × Uhrzeit als Wärmekarte, Verlauf
  6. Soziale Bilanz – Punktzahl, Kontakte mit Rhythmus, Hinweise, Diagramme
  7. Methode und Grenzen

Kontaktprofil: Eckdaten, KI-Einschätzung mit Belegen, Diagramme, Wärmekarte, Themenwörter, Sprachnachrichten,
Bilder, Entwürfe und Methode. Emojis lassen sich in PDF-Schriften nicht zuverlässig darstellen und fehlen daher.
"""
from __future__ import annotations

import datetime as dt
import io
import re
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, NextPageTemplate, PageBreak, Spacer, Table, TableStyle

from ..osint.pdf import chart_images
from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports.design import (ACCENT, ACCENT_2, CONTENT_W, INK, INK_2, INK_3, LINE, NAVY, S, SOFT, ReportDoc, Sections,
                              data_table, facts_grid, hexof)
from . import stats as stats_mod
from . import text as tx

STATUS_COLOR = {"rhythmus": colors.HexColor("#0c8f5f"), "faellig": colors.HexColor("#e5a50a"),
                "ueberfaellig": colors.HexColor("#d03b3b"), "eingeschlafen": INK_3}
DIM_COLOR = {"regel": ACCENT, "ki": ACCENT_2}
FOOTER = "Persönlich · aus eigenen WhatsApp-Exporten · KI-Einschätzungen sind keine Diagnosen"
METHOD = (
    "Grundlage sind ausschließlich die vom Nutzer selbst exportierten WhatsApp-Chats. Kennzahlen sind regelbasiert: "
    "Ein Gespräch endet nach sechs Stunden Pause, Antwortzeiten zählen nur innerhalb von 24 Stunden, ein Kontakttag "
    "ist ein Tag mit mindestens einer Nachricht. Der Rhythmus vergleicht die Tage seit dem letzten Kontakt mit dem "
    "gewünschten Abstand. KI-Einschätzungen beschreiben nur das Kommunikationsverhalten im Chat; jede Aussage ist mit "
    "einem wörtlichen Zitat belegt, Aussagen ohne Beleg verwirft Ægis. Ægis stellt keine Diagnosen und leitet keine "
    "sensiblen Merkmale (Gesundheit, Religion, Politik, Sexualität, Herkunft) ab. Nicht importierte Chats, Anrufe "
    "und Treffen kennt Ægis nicht – die soziale Bilanz zeigt daher nur einen Ausschnitt.")


class SocialDoc(ReportDoc):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("footer", FOOTER)
        kwargs.setdefault("classification", "Persönlich")
        super().__init__(*args, **kwargs)


def _plain(value) -> str:
    """Ohne Emojis (die PDF-Schrift kennt sie nicht) und ohne leere Anführungszeichen, die dabei übrig bleiben."""
    text = tx.strip_emojis(str(value if value is not None else "")).replace("\u200d", "")
    text = re.sub(r"„\s*“,?\s*", "", text)
    text = re.sub(r",? am häufigsten\s*\.", ".", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def _t(value) -> str:
    return D.t(_plain(value))


def _p(value, style: str = "body") -> Paragraph:
    return Paragraph(_t(value), S[style])


def _quote(text: str) -> Paragraph:
    return Paragraph(f"„{_t(text)}“", S["quote"])


def _days(value: float | None) -> str:
    return "–" if value is None else f"{round(value)} Tage"


def _today() -> str:
    return dt.datetime.now().strftime("%d.%m.%Y")


def score_ring(value: int | None, label: str, size: float = 30 * mm) -> Drawing:
    color = STATUS_COLOR["rhythmus"] if (value or 0) >= 70 else STATUS_COLOR["faellig"] if (value or 0) >= 45 \
        else STATUS_COLOR["ueberfaellig"]
    return D.ring(value, color, label, size)


def dimension_bars(dims: list[dict], width: float = CONTENT_W) -> Drawing | None:
    """Ausprägungen 0–100 als schlanke Balken mit Skala; Farbe zeigt, ob gemessen (blau) oder KI (violett)."""
    dims = [d for d in dims if d.get("value") is not None]
    if not dims:
        return None
    row = 8.4 * mm
    label_w = 60 * mm
    bar_w = width - label_w - 12 * mm
    d = Drawing(width, row * len(dims) + 11 * mm)
    top = d.height - 5 * mm
    for tick in (0, 25, 50, 75, 100):
        x = label_w + bar_w * tick / 100
        d.add(Line(x, 6 * mm, x, top, strokeColor=D.LINE_2, strokeWidth=0.4))
        d.add(String(x, top + 1.4 * mm, str(tick), fontName=D.SANS, fontSize=6.2, fillColor=INK_3, textAnchor="middle"))
    for i, dim in enumerate(dims):
        y = top - (i + 1) * row
        color = DIM_COLOR.get(dim.get("source"), ACCENT)
        d.add(String(0, y + 3 * mm, D.shorten(_plain(dim["label"]), D.SANS_SEMI, 8, label_w - 4 * mm),
                     fontName=D.SANS_SEMI, fontSize=8, fillColor=INK))
        d.add(String(0, y - 0.2 * mm, "gemessen" if dim.get("source") == "regel" else "KI-Einschätzung",
                     fontName=D.SANS, fontSize=6.2, fillColor=color))
        d.add(Rect(label_w, y + 1.6 * mm, bar_w, 2.4 * mm, fillColor=SOFT, strokeColor=None))
        d.add(Rect(label_w, y + 1.6 * mm, max(1.5, bar_w * dim["value"] / 100), 2.4 * mm, fillColor=color,
                   strokeColor=None))
        d.add(String(label_w + bar_w + 3 * mm, y + 1.6 * mm, str(dim["value"]), fontName=D.SERIF_MED, fontSize=9,
                     fillColor=NAVY))
    d.add(String(0, 1 * mm, "0 = wenig ausgeprägt · 100 = stark ausgeprägt – bezogen auf das Schreiben im Chat",
                 fontName=D.SANS, fontSize=6.4, fillColor=INK_3))
    return d


HEAT = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#104281"]


def heatmap(grid: list[list[int]], width: float = CONTENT_W) -> Drawing | None:
    """Wochentag × Uhrzeit: einfarbige Abstufung hell → dunkel, Legende darunter."""
    peak = max((max(r) for r in grid), default=0)
    if not peak:
        return None
    left = 9 * mm
    cell_w = (width - left) / 24
    cell_h = 5.6 * mm
    d = Drawing(width, cell_h * 7 + 13 * mm)
    for day in range(7):
        y = d.height - (day + 1) * cell_h
        d.add(String(0, y + 1.8 * mm, stats_mod.WEEKDAYS[day], fontName=D.SANS, fontSize=7, fillColor=INK_2))
        for hour in range(24):
            value = grid[day][hour]
            if value:
                step = min(len(HEAT) - 1, int((value / peak) ** 0.7 * (len(HEAT) - 1) + 0.5))
                shade = colors.HexColor(HEAT[step])
            else:
                shade = SOFT
            d.add(Rect(left + hour * cell_w + 0.5, y + 0.5, cell_w - 1, cell_h - 1, fillColor=shade, strokeColor=None))
    for hour in range(0, 24, 3):
        d.add(String(left + hour * cell_w + cell_w / 2, 7.2 * mm, f"{hour} Uhr", fontName=D.SANS, fontSize=6.2,
                     fillColor=INK_3, textAnchor="middle"))
    d.add(String(left, 1.4 * mm, "weniger", fontName=D.SANS, fontSize=6.2, fillColor=INK_3))
    for i, color in enumerate(HEAT):
        d.add(Rect(left + 11 * mm + i * 4.2 * mm, 1 * mm, 3.8 * mm, 2.6 * mm, fillColor=colors.HexColor(color),
                   strokeColor=None))
    d.add(String(left + 11 * mm + len(HEAT) * 4.2 * mm + 1.5 * mm, 1.4 * mm, "mehr Nachrichten", fontName=D.SANS,
                 fontSize=6.2, fillColor=INK_3))
    return d


def _bullets(items: list[dict], title_key: str, text_key: str | None = None) -> list:
    out = []
    for item in items:
        body = [Paragraph(f'<font name="{D.SANS_SEMI}">{_t(item.get(title_key))}</font>'
                          + (f" – {_t(item.get(text_key))}" if text_key and item.get(text_key) else ""), S["body"])]
        if item.get("beleg"):
            body.append(_quote(item["beleg"]))
        box = Table([[body]], colWidths=[CONTENT_W])
        box.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 1.4, D.tint(ACCENT_2, 0.55)),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 2),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        out += [box, Spacer(1, 2.4 * mm)]
    return out


def _titled(title: str, flows: list) -> list:
    """Überschrift bleibt beim ersten Eintrag (keine verwaisten Überschriften am Seitenende)."""
    return D.subhead(_plain(title), flows)


def _note(text: str) -> Table:
    return D.callout([_p(text, "small")], "note", "Hinweis")


def _intro(ring: Drawing, title: str, text: str, extra: list | None = None) -> Table:
    right = [Paragraph(_t(title), S["big"]), Spacer(1, 2), _p(text, "muted")] + (extra or [])
    table = Table([[ring, right]], colWidths=[38 * mm, CONTENT_W - 38 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LINEABOVE", (0, 0), (-1, 0), 2, NAVY),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                               ("LEFTPADDING", (0, 0), (0, 0), 6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 8)]))
    return table


def _score(value) -> str:
    return (f'<font name="{D.SERIF_MED}" size="13">{"–" if value is None else value}</font>'
            f'<font color="{hexof(INK_3)}" size="8"> / 100</font>')


def _cover(cells: list[tuple[str, str]], accent=None) -> list:
    """Deckblatt-Kurzurteil, danach Inhaltsverzeichnis auf Seite 2."""
    return [NextPageTemplate("body"), Spacer(1, 30 * mm), D.cover_strip(cells, accent), PageBreak(),
            Paragraph("INHALT", S["label"]), Spacer(1, 2 * mm), D.contents(), Spacer(1, 6 * mm)]


# --- Verhaltensprofil ---------------------------------------------------------------------
def profile_pdf(user: dict, me: dict, board: dict) -> bytes:
    buffer = io.BytesIO()
    st, feat, ai = me["stats"], me["style"], me.get("analysis") or {}
    span = f"{stats_mod.date_de(st.get('first_ts'))} bis {stats_mod.date_de(st.get('last_ts'))}" if not st.get("empty") else ""
    doc = SocialDoc(buffer, "Verhaltensprofil · WhatsApp", user["name"],
                    f"Aus {st.get('messages', 0)} eigenen Nachrichten in {st.get('chats', 0)} Chats" if not st.get("empty")
                    else "Noch keine Chats importiert",
                    f"Ægis · erstellt am {_today()} · nur für {user['name']}",
                    f"Verhaltensprofil · {user['name']}",
                    meta=[("Erstellt", _today()), ("Für", user["name"]), ("Zeitraum", span),
                          ("Grundlage", f"{st.get('chats', 0)} eigene WhatsApp-Exporte"),
                          ("KI-Modell", ai.get("model") or "ohne KI-Profil")])
    sec = Sections()
    if st.get("empty"):
        doc.build_story([NextPageTemplate("body"), PageBreak(), _p("Noch keine eigenen Nachrichten importiert.")])
        return buffer.getvalue()
    typ = (ai.get("typ") or {}).get("label") or st["chronotype"]
    story: list = _cover([("Soziale Bilanz", _score(board.get("score"))), ("Typ", _t(typ)),
                          ("Eigene Nachrichten", _t(f"{st['messages']:,}".replace(",", "."))),
                          ("Kontakte", _t(f"{st['contacts']} in {st['chats']} Chats"))])
    story += sec.head("Auf einen Blick", "Kurzbild, Kommunikationstyp und die wichtigsten Kennzahlen")
    story += [_intro(score_ring(board.get("score"), "soziale Bilanz"), typ,
                     ai.get("kurzbild") or "Für das KI-Kurzbild in Ægis unter WhatsApp → Ich „KI-Profil erstellen“ wählen. "
                     "Alle Kennzahlen unten sind regelbasiert gemessen.",
                     [Spacer(1, 3), _p((ai.get("typ") or {}).get("erklaerung") or "", "small")]), Spacer(1, 5 * mm)]
    story.append(facts_grid([
        {"label": "Eigene Nachrichten", "value": f"{st['messages']:,}".replace(",", ".")},
        {"label": "Empfangen", "value": f"{st['received']:,}".replace(",", ".")},
        {"label": "Chats / Kontakte", "value": f"{st['chats']} / {st['contacts']}"},
        {"label": "Tagestyp", "value": st["chronotype"]}, {"label": "Aktivste Stunde", "value": f"{st['peak_hour']} Uhr"},
        {"label": "Antwortzeit (Median)", "value": tx.human_duration(st["reply"])},
        {"label": "Antworten in 5 Min.", "value": f"{st['reply_fast']} %"},
        {"label": "Gespräche begonnen", "value": f"{st['initiated']} %"},
        {"label": "Nachrichten je Antwort", "value": str(st["burst"]).replace(".", ",")},
    ]))
    if ai:
        head = sec.head("Kommunikationsprofil", f"KI-Einschätzung mit {ai.get('model', '')} · jede Aussage mit Zitat belegt")
        bars = dimension_bars(ai.get("dimensionen") or [])
        story += head[:1] + [KeepTogether(head[1:] + ([bars, Spacer(1, 4 * mm)] if bars else []))]
        for key, title, field in (("muster", "Muster", "titel"), ("staerken", "Stärken", "punkt"),
                                  ("entwicklungsfelder", "Entwicklungsfelder", "punkt")):
            if ai.get(key):
                story += _titled(title, _bullets(ai[key], field, "beschreibung" if key == "muster" else None))
        if ai.get("rollen"):
            story += _titled("Ihre Rollen", _bullets(ai["rollen"], "beziehung", "beschreibung"))
        story.append(_note(ai.get("note") or ""))
    story += sec.head("Schreibstil", f"Gemessen an {feat.get('messages', 0)} eigenen Textnachrichten")
    story += [_p("• " + rule) for rule in me.get("rules") or []]
    if feat.get("enough"):
        lengths = stats_mod.chart("laenge", "Wie lang Ihre Nachrichten sind (Wörter)", "saeulen",
                                  [b["label"] for b in feat["length_buckets"]],
                                  [{"name": "Nachrichten", "values": [b["count"] for b in feat["length_buckets"]]}])
        endings = stats_mod.chart("enden", "Womit Ihre Nachrichten enden (%)", "balken",
                                  ["ohne Zeichen", "Punkt", "Ausrufezeichen", "Fragezeichen", "…", "Emoji"],
                                  [{"name": "%", "values": [feat["endings"].get(k, 0) for k in
                                                            ("ohne", "punkt", "ausruf", "frage", "dots", "emoji")]}], "%")
        story += [Spacer(1, 3 * mm)] + chart_images([c for c in (lengths, endings) if c])
        style_ai = ai.get("schreibstil") or {}
        if style_ai.get("beschreibung"):
            story += [Paragraph("In Worten (KI)", S["h3"]), _p(style_ai["beschreibung"], "muted"), Spacer(1, 2 * mm)]
        rows = []
        if style_ai.get("regeln"):
            rows.append(["Stilregeln", "\n".join(f"• {r}" for r in style_ai["regeln"])])
        if style_ai.get("typische_formulierungen"):
            rows.append(["Typische Formulierungen", ", ".join(f"„{r}“" for r in style_ai["typische_formulierungen"])])
        if feat.get("phrases"):
            rows.append(["Wiederkehrende Wendungen", ", ".join(f"„{r}“" for r in feat["phrases"][:10])])
        if style_ai.get("vermeiden"):
            rows.append(["Würden Sie nie schreiben", "; ".join(style_ai["vermeiden"])])
        if rows:
            story.append(data_table(["", ""], [[r[0], Paragraph(_t(r[1]).replace("\n", "<br/>"), S["cell"])] for r in rows],
                                    [1, 3]))
    if st["relations"]:
        story += sec.head("Nach Beziehung", "Wie Sie mit Familie, Partnerschaft, Freunden und Kollegen schreiben")
        story.append(data_table(["Beziehung", "Kontakte", "Nachrichten", "Wörter/Nachr.", "Emojis", "Fragen",
                                 "Antwortzeit", "Begonnen"],
                                [[r["label"], r["contacts"], r["messages"], str(r["avg_words"]).replace(".", ","),
                                  f"{r['emoji_share']} %", f"{r['question_share']} %", tx.human_duration(r["reply"]),
                                  f"{r['initiated']} %"] for r in st["relations"]],
                                [2.2, 1.2, 1.4, 1.5, 1.2, 1.2, 1.6, 1.3], {1, 2, 3, 4, 5, 6, 7}))
        story += [Spacer(1, 4 * mm)] + chart_images([c for c in st["charts"] if c["key"] in
                                                     ("beziehungen", "antwort_beziehung", "laenge_beziehung")])
    head = sec.head("Tagesrhythmus", "Wann Sie schreiben – Wochentag und Uhrzeit")
    grid = heatmap(st["heatmap"])
    story += head[:1] + [KeepTogether(head[1:] + ([grid, Spacer(1, 4 * mm)] if grid else []))]
    story += chart_images([c for c in st["charts"] if c["key"] in ("tageszeit", "verlauf")], per_row=1)
    story += sec.head("Soziale Bilanz", "Kontakt zu Familie, Partnerschaft und Freunden")
    people = [p for p in board["people"] if not p.get("empty")]
    if people:
        rows = []
        for p in sorted(people, key=lambda p: p["days_since"]):
            status = p["status"]
            color = STATUS_COLOR.get(status["key"], INK_3).hexval()[2:]
            rows.append([p["contact"]["name"], p["contact"]["relation_label"], _days(p["days_since"]),
                         f"alle {p['contact']['target']} T.", Paragraph(D.chip(status["label"], STATUS_COLOR.get(status["key"], INK_3), 6.6), S["cell"]),
                         p["last_30"], f"{p['initiated_me_90']} %" if p["sessions_90"] else "–"])
        story.append(data_table(["Kontakt", "Beziehung", "Zuletzt", "Ziel", "Rhythmus", "Nachr. 30 T.", "Sie beginnen"],
                                rows, [2.2, 1.7, 1.3, 1.3, 1.6, 1.3, 1.4], {2, 5, 6}))
    if board.get("hints"):
        story += [Spacer(1, 4 * mm)] + _titled("Hinweise", _bullets([{"t": h["title"], "x": h["text"]} for h in board["hints"]], "t", "x"))
    story += [Spacer(1, 2 * mm)] + chart_images(board.get("charts") or [])
    story += [_p(board.get("score_formula") or "", "small")]
    story += sec.head("Methode und Grenzen") + [_p(METHOD, "small")]
    doc.build_story(story)
    return buffer.getvalue()


# --- Kontaktprofil ---------------------------------------------------------------------------
def contact_pdf(user: dict, detail: dict) -> bytes:
    buffer = io.BytesIO()
    contact, pair, ai = detail["contact"], detail["stats"], detail.get("analysis") or {}
    name = contact["name"]
    doc = SocialDoc(buffer, "Kontaktprofil · WhatsApp", name,
                    f"{contact['relation_label']}" + (f" · {contact['relation_note']}" if contact["relation_note"] else ""),
                    f"Ægis · erstellt am {_today()} für {user['name']}",
                    f"Kontaktprofil · {name}",
                    meta=[("Erstellt", _today()), ("Für", user["name"]), ("Beziehung", contact["relation_label"]),
                          ("Grundlage", "eigener WhatsApp-Export"),
                          ("KI-Modell", ai.get("model") or "ohne KI-Einschätzung")])
    sec = Sections()
    if pair.get("empty"):
        doc.build_story([NextPageTemplate("body"), PageBreak(), _p("Für diesen Kontakt gibt es noch keine Nachrichten.")])
        return buffer.getvalue()
    status = pair["status"]
    fulfil = max(0, min(100, round(100 * status["goal"] / max(status["goal"], pair["days_since"] or 0.1))))
    story: list = _cover([("Rhythmus", D.chip(status["label"], STATUS_COLOR.get(status["key"], INK_3), 8.6)),
                          ("Zuletzt", _t(stats_mod.days_ago(pair['days_since']))),
                          ("Nachrichten", _t(f"{pair['messages']:,}".replace(",", "."))),
                          ("Ziel", _t(f"alle {status['goal']} Tage"))], STATUS_COLOR.get(status["key"], NAVY))
    story += sec.head("Auf einen Blick", "Wie es um den Kontakt steht – Rhythmus, Kurzbild und Kennzahlen")
    story += [_intro(score_ring(fulfil, "Rhythmus"), f"{status['label']} · zuletzt {stats_mod.days_ago(pair['days_since'])}",
                     ai.get("kurzbild") or f"Ziel: alle {status['goal']} Tage. Für die KI-Einschätzung in Ægis beim "
                     "Kontakt „KI-Einschätzung erstellen“ wählen."), Spacer(1, 5 * mm)]
    story.append(facts_grid([
        {"label": "Zeitraum", "value": f"{stats_mod.date_de(pair['first_ts'])} – {stats_mod.date_de(pair['last_ts'])}"},
        {"label": "Nachrichten", "value": f"{pair['messages']:,}".replace(",", ".")},
        {"label": "Ihr Anteil", "value": f"{pair['share_me']} % der Nachrichten, {pair['word_share_me']} % der Wörter"},
        {"label": "Kontakttage", "value": pair["contact_days"]},
        {"label": "Üblicher Abstand", "value": _days(pair["typical_gap"])},
        {"label": "Gespräche begonnen", "value": f"Sie {pair['initiated_me']} % · {name} {100 - pair['initiated_me']} %"},
        {"label": "Antwortzeit Sie", "value": tx.human_duration(pair["reply_me"])},
        {"label": f"Antwortzeit {name}", "value": tx.human_duration(pair["reply_them"])},
        {"label": "Längste Serie", "value": f"{pair['streak']} Tage in Folge" + (f" (bis {pair['streak_end']})" if pair["streak_end"] else "")},
        {"label": "Längste Funkstille", "value": f"{pair['silence']['days']} Tage ({pair['silence']['from']} – {pair['silence']['to']})"
         if pair.get("silence") else "–"},
        {"label": f"Sprachnachrichten {name}", "value": pair["them"]["voice_notes"]},
        {"label": "In Gruppen", "value": f"{detail.get('group_messages', 0)} Nachrichten von {name}"},
    ]))
    dims = list(pair.get("dimensions") or []) + list(ai.get("dimensionen") or [])
    head = sec.head("Kommunikationsverhalten", "Regelbasiert gemessen (blau) und KI-Einschätzung (violett)")
    bars = dimension_bars(dims)
    story += head[:1] + [KeepTogether(head[1:] + ([bars, Spacer(1, 3 * mm)] if bars else []))]
    if ai:
        if ai.get("ton"):
            story += [Paragraph(f"Ton: {_t(ai['ton']['label'])}", S["h3"]), _p(ai["ton"].get("erklaerung"), "muted"),
                      _quote(ai["ton"].get("beleg") or ""), Spacer(1, 3 * mm)]
        if ai.get("themen"):
            story += [Paragraph("Themen", S["h3"]),
                      data_table(["Thema", "Wie oft", "Beleg"], [[t["thema"], t.get("haeufigkeit") or "",
                                                                  Paragraph(f'„{_t(t.get("beleg"))}“', S["cell"])]
                                                                 for t in ai["themen"]], [2, 1, 4]), Spacer(1, 3 * mm)]
        for key, title, field in (("wichtig", f"Was {name} im Gespräch wichtig ist", "punkt"),
                                  ("dynamik", "Wie Ihre Gespräche laufen", "punkt"),
                                  ("offene_faeden", "Offene Fäden", "punkt"), ("anlaesse", "Anlässe", "anlass")):
            if ai.get(key):
                story += _titled(title, _bullets(
                    [{**i, field: f"{i[field]}" + (f" ({i['datum']})" if i.get("datum") else "")} for i in ai[key]], field))
        if ai.get("tipps"):
            story += [Paragraph("Tipps für den Kontakt", S["h3"])] + [_p(f"→ {t}") for t in ai["tipps"]]
        story += [Spacer(1, 3 * mm), _note(ai.get("note") or "")]
    story += sec.head("Grafiken", "Verlauf, Tageszeit, Wochentag, Antwortzeit und Medien")
    story += chart_images(pair.get("charts") or [])
    grid = heatmap(pair.get("heatmap") or [])
    if grid:
        story += [KeepTogether([Paragraph("Wann geschrieben wird (beide Seiten)", S["h3"]), grid])]
    story += sec.head("Sprache", "Häufige Wörter und Sprachnachrichten")
    story.append(data_table(["", "Sie", name], [
        ["Wörter je Nachricht", str(pair["me"]["avg_words"]).replace(".", ","), str(pair["them"]["avg_words"]).replace(".", ",")],
        ["Emojis", f"{pair['me']['emoji_share']} %", f"{pair['them']['emoji_share']} %"],
        ["Fragen", f"{pair['me']['question_share']} %", f"{pair['them']['question_share']} %"],
        ["Nachts (0–5 Uhr)", f"{pair['me']['night_share']} %", f"{pair['them']['night_share']} %"],
        ["Nachrichten am Stück", str(pair["burst_me"]).replace(".", ","), str(pair["burst_them"]).replace(".", ",")],
        ["Häufige Wörter", ", ".join(pair["me"]["topics"][:12]), ", ".join(pair["them"]["topics"][:12])],
    ], [1.4, 2, 2]))
    if detail.get("voice_notes"):
        story += [Spacer(1, 4 * mm), Paragraph("Sprachnachrichten (Voxtral-Transkript)", S["h3"])]
        story.append(data_table(["Datum", "Von", "Transkript"],
                                [[stats_mod.date_de(v["ts"]), "Sie" if v["is_me"] else name, v["text"][:600]]
                                 for v in detail["voice_notes"][:12]], [1, 0.8, 5]))
    pictures = [g for g in detail.get("gallery") or [] if g.get("vision")]
    if pictures:
        story += [Spacer(1, 4 * mm), Paragraph("Geteilte Bilder (KI-Beschreibung, Personen werden nie identifiziert)", S["h3"])]
        story.append(data_table(["Datum", "Von", "Beschreibung", "Anlass"],
                                [[stats_mod.date_de(g["ts"]), "Sie" if g["is_me"] else name, g["vision"].get("beschreibung", ""),
                                  g["vision"].get("anlass", "")] for g in pictures[:12]], [1, 0.8, 4, 1.4]))
    drafts = [d for d in detail.get("drafts") or [] if d["status"] == "freigegeben"]
    if drafts:
        story += sec.head("Freigegebene Entwürfe", "Ægis sendet nichts – Sie haben diese Texte selbst verschickt")
        story.append(data_table(["Freigegeben", "Text"], [[stats_mod.date_de(d["decided_at"]), d["final_text"][:400]]
                                                          for d in drafts[:10]], [1, 5]))
    story += sec.head("Methode und Grenzen") + [_p(METHOD, "small")]
    doc.build_story(story)
    return buffer.getvalue()
