"""Die tragenden Teile des OSINT-Berichts seit 0.65.0 – Inhalt vor Verwaltung.

Ein Bericht braucht Inhalt und anklickbare, verwertbare Links statt langer Quellenlisten. Daraus folgt:

  Seite 1      Lagebild statt Deckblatt und Inhaltsverzeichnis: Titel, Urteil, „Das Wichtigste in Kürze“ (die
               Funde selbst, nicht ihre Anzahl), Steckbrief mit Belegen, die direkt die Fundstelle öffnen
  Erkenntnisse Jeder Fund als Karte: Aussage, wörtliches Zitat, klickbarer Link auf die Seite, Bezug
  Weiter       Links zum Weiterrecherchieren (eigene Funde zuerst, dann geprüfte Nachschlagewerke)
  Anhang       Quellen kompakt: Schnittstellen-Abfragen gebündelt, jede Fundstelle mit Link für Menschen;
               „Wie gesucht wurde“ (Teil-Agenten, Suchanfragen, Verworfenes) statt mitten im Bericht
"""
from __future__ import annotations

from collections import OrderedDict

from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Spacer, Table, TableStyle

from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports import icons
from ..reports.design import (ACCENT, ACCENT_2, CONTENT_W, INK_2, INK_3, LINE, NAVY, RISK_COLOR, RISK_LABEL, S,
                              SEVERITY_COLOR, SOFT, Sections, hexof)
from .report import SEVERITY_LABEL

REL_COLOR = {"sicher": SEVERITY_COLOR["ok"], "wahrscheinlich": SEVERITY_COLOR["mittel"],
             "unklar": INK_3, "selbst": ACCENT, "hinweis": SEVERITY_COLOR["mittel"], "amtlich": SEVERITY_COLOR["ok"]}
KIND_ORDER = ["Rolle und Funktion", "Stellenausschreibung", "Veröffentlichung", "Verein und Ehrenamt", "Presse",
              "Fundstelle im Netz", "Wissenschaft", "Sonstiges"]
KIND_ICON = {"Rolle und Funktion": "briefcase", "Stellenausschreibung": "briefcase", "Veröffentlichung": "file",
             "Verein und Ehrenamt": "users", "Presse": "news", "Fundstelle im Netz": "globe", "Wissenschaft": "book",
             "Sonstiges": "info"}


def _style(name: str, **kw):
    from reportlab.lib.styles import ParagraphStyle

    return ParagraphStyle(name, parent=S["body"], **kw)


TITLE = _style("lage-title", fontName=D.SERIF_SEMI, fontSize=25, leading=29, textColor=NAVY)
EYEBROW = _style("lage-eyebrow", fontName=D.SANS_SEMI, fontSize=7.4, leading=10, textColor=ACCENT)
SUB = _style("lage-sub", fontSize=10.2, leading=14.6, textColor=INK_2)
META = _style("lage-meta", fontSize=7.4, leading=10.4, textColor=INK_3)
CLAIM = _style("lage-claim", fontName=D.SANS_SEMI, fontSize=9.2, leading=13, textColor=NAVY)
QUOTE = _style("lage-quote", fontName=D.SANS_IT, fontSize=8.5, leading=12.4, textColor=INK_2)
LINK = _style("lage-link", fontSize=7.8, leading=11, textColor=INK_2)
POINT = _style("lage-point", fontSize=9.2, leading=13.6, leftIndent=11, firstLineIndent=-11, spaceAfter=3.2)


# --- Sammeln: alles, was die Recherche über den Gegenstand herausgefunden hat --------------------------------------
def insights(case: dict) -> list[dict]:
    """Alle inhaltlichen Funde (Zitat + Seite), einheitlich: kind, claim, quote, url, host, title, relation, label,
    source. Quellen: KI-Ermittler, Querverbindungen, Fundstellen der Personenprüfung."""
    result = case.get("result") or {}
    sections = result.get("sections") or {}
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(item: dict) -> None:
        key = (item.get("url") or "", (item.get("quote") or item.get("claim") or "")[:80])
        if key in seen or not (item.get("quote") or item.get("claim")):
            return
        seen.add(key)
        out.append(item)

    kinds = {"rolle": "Rolle und Funktion", "stelle": "Stellenausschreibung", "veroeffentlichung": "Veröffentlichung",
             "ehrenamt": "Verein und Ehrenamt", "presse": "Presse", "sonstiges": "Fundstelle im Netz"}
    for f in (sections.get("scout") or {}).get("facts") or []:
        add({"kind": "Wissenschaft" if f.get("host") == "openalex.org" else kinds.get(f.get("kind"), "Fundstelle im Netz"),
             "claim": f.get("text") or "", "quote": f.get("quote") or "", "url": f.get("url") or "",
             "host": f.get("host") or "", "title": f.get("title") or "", "relation": f.get("relation") or "unklar",
             "label": f.get("relation_label") or "", "source": f.get("source"), "by": f.get("by") or ""})
    for m in (sections.get("trails") or {}).get("mentions") or []:
        others = ", ".join(m.get("others") or [])
        add({"kind": "Fundstelle im Netz", "claim": f"Seite nennt {m.get('anchor') or case.get('target')}"
             + (f" – zusammen mit {others}" if others else ""), "quote": m.get("snippet") or "",
             "url": m.get("url") or "", "host": m.get("host") or "", "title": m.get("title") or "",
             "relation": "wahrscheinlich", "label": "Wahrscheinlich", "source": m.get("source")})
    person = sections.get("person") or {}
    for cand in (person.get("candidates") or [])[:3]:
        for m in cand.get("mentions") or []:
            if m.get("via") == "ki-ermittler":
                continue
            add({"kind": "Fundstelle im Netz", "claim": f"{m.get('page') or 'Seite'} nennt {cand['name']}",
                 "quote": m.get("snippet") or "", "url": m.get("url") or "", "host": m.get("host") or "",
                 "title": m.get("page") or "", "relation": m.get("confidence") or "hinweis",
                 "label": m.get("confidence_label") or "", "source": m.get("source")})
    order = {k: i for i, k in enumerate(KIND_ORDER)}
    rel = {"sicher": 0, "amtlich": 0, "selbst": 1, "wahrscheinlich": 1, "hinweis": 2, "unklar": 3}
    return sorted(out, key=lambda x: (order.get(x["kind"], 99), rel.get(x["relation"], 5)))


# --- Seite 1: Lagebild ------------------------------------------------------------------------------------------
def title_block(kicker: str, title: str, subtitle: str, meta: list[str]) -> list:
    out = [Paragraph(D.t(D.tr(kicker).upper()), EYEBROW), Spacer(1, 1.5 * mm), Paragraph(D.t(title), TITLE)]
    if subtitle:
        out += [Spacer(1, 1.2 * mm), Paragraph(D.t(subtitle), SUB)]
    out += [Spacer(1, 2 * mm), Paragraph(D.t("  ·  ".join(m for m in meta if m)), META), Spacer(1, 4 * mm)]
    return out


def status_row(cells: list[tuple[str, str, object]]) -> Table:
    """Kennzahlen-Leiste unter dem Titel: Beschriftung, Wert (Markup), optional Akzentfarbe als Oberkante."""
    row = []
    for label, value, _color in cells:
        row.append([Paragraph(D.t(D.tr(label).upper()), S["label"]), Spacer(1, 0.6 * mm),
                    Paragraph(D.markup(value), _style("st-v", fontName=D.SERIF_MED, fontSize=12.5, leading=16,
                                                       textColor=NAVY))])
    width = CONTENT_W / len(cells)
    table = Table([row], colWidths=[width] * len(cells), hAlign="LEFT")
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, -1), SOFT),
             ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
             ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]
    for i, (_l, _v, color) in enumerate(cells):
        style.append(("LINEABOVE", (i, 0), (i, 0), 2, color or LINE))
        if i:
            style.append(("LINEBEFORE", (i, 0), (i, 0), 0.6, colors_white()))
    table.setStyle(TableStyle(style))
    return table


def colors_white():
    from reportlab.lib import colors

    return colors.white


def _points_from(case: dict, found: list[dict]) -> list[str]:
    """„Das Wichtigste in Kürze“ als Markup-Zeilen: Urteil, ernste Befunde, stärkste Funde – jeweils mit Link."""
    from .pdf import verdict_text

    result = case.get("result") or {}
    points: list[str] = []
    verdict = verdict_text(result)
    if verdict:
        points.append(D.t(verdict))
    sections = result.get("sections") or {}
    by_id = {f["id"]: f for f in (sections.get("scout") or {}).get("facts") or [] if f.get("id")}
    summary = (sections.get("scout") or {}).get("summary") or {}
    if summary.get("text") and found:
        refs = sorted({by_id[r]["source"] for p in summary.get("points") or [] for r in p.get("facts") or []
                       if r in by_id and by_id[r].get("source")})
        label = "KI-Zusammenfassung der Funde:" if summary.get("by") == "ki" else "Zusammengefasst:"
        points.append(f'<font color="{hexof(ACCENT_2 if summary.get("by") == "ki" else NAVY)}" name="{D.SANS_SEMI}">'
                      f"{label}</font> " + D.t(_cut(summary["text"], 320)) + D.ref(refs[:4]))
    for f in sorted([f for f in result.get("findings") or [] if f["severity"] in ("hoch", "mittel")],
                    key=lambda f: f["severity"] != "hoch")[:4]:
        points.append(D.chip(SEVERITY_LABEL[f["severity"]], SEVERITY_COLOR[f["severity"]], 6.6) + " "
                      + f'<font name="{D.SANS_SEMI}">{D.t(f["title"])}</font>'
                      + (f" – {D.t(_cut(f.get('detail') or '', 150))}" if f.get("detail") else "") + D.ref(f.get("sources")))
    strong = [x for x in found if x["relation"] in ("sicher", "amtlich", "selbst", "wahrscheinlich")] or found
    for item in strong[:6 if len(points) < 3 else 4]:
        text = item["claim"] or f"„{_cut(item['quote'], 170)}“"
        points.append(f'<font name="{D.SANS_SEMI}">{D.t(item["kind"])}:</font> {D.t(_cut(text, 190))} '
                      + D.href(item["url"], item["host"] or D.short_url(item["url"], 40)))
    ai = sections.get("ai") or {}
    if ai.get("summary"):
        points.append(f'<font color="{hexof(ACCENT_2)}" name="{D.SANS_SEMI}">KI-Einschätzung:</font> '
                      + D.t(_cut(ai["summary"], 260)))
    for item in (ai.get("items") or [])[:2]:
        text = (": ".join(x for x in (item.get("title"), item.get("text")) if x) if isinstance(item, dict)
                else str(item))
        if text:
            points.append(f'<font color="{hexof(ACCENT_2)}" name="{D.SANS_SEMI}">KI-Einschätzung:</font> '
                          + D.t(_cut(text, 220)))
    return points


def _cut(text: str, most: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"


def key_points(case: dict, found: list[dict]) -> list:
    points = _points_from(case, found)
    if not points:
        return []
    flows: list = [Paragraph("DAS WICHTIGSTE IN KÜRZE", S["label"]), Spacer(1, 1.6 * mm)]
    for text in points:
        flows.append(Paragraph(f'<font color="{hexof(ACCENT)}">›</font> {D.markup(text)}', POINT))
    return [KeepTogether(flows[:3])] + flows[3:]


def direct_links(case: dict, most: int = 6) -> list:
    """„Direkt öffnen“: die wichtigsten Links als zweispaltige Liste mit Symbol."""
    from .links import follow_up

    items = follow_up(case)[:most]
    if not items:
        return []
    cells = []
    for item in items:
        cells.append(Table([[icons.Icon("external", 3.4 * mm, ACCENT),
                             Paragraph(D.href(item["url"], item["label"], arrow=False) + "<br/>"
                                       + f'<font size="6.8" color="{hexof(INK_3)}">{D.t(D.short_url(item["url"], 52))}'
                                       "</font>", S["small"])]],
                           colWidths=[5.2 * mm, CONTENT_W / 2 - 9 * mm],
                           style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                  ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (0, 0), 1.6),
                                  ("TOPPADDING", (1, 0), (1, 0), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    rows = [cells[i:i + 2] for i in range(0, len(cells), 2)]
    rows[-1] += [""] * (2 - len(rows[-1]))
    table = Table(rows, colWidths=[CONTENT_W / 2] * 2, hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm), ("TOPPADDING", (0, 0), (-1, -1), 3.2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2), ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE)]))
    return [KeepTogether([Paragraph("DIREKT ÖFFNEN", S["label"]), Spacer(1, 1), table])]


def lead_page(case: dict, kicker: str, found: list[dict], hero: bytes | None = None, caption: str = "") -> list:
    """Seite 1: alles Wesentliche, bevor jemand blättert."""
    from .pdf import _counts

    result = case.get("result") or {}
    person = case.get("kind") == "personcheck"
    purpose = case.get("purpose_label", "") + (f" – {case['purpose_note']}" if case.get("purpose_note") else "")
    meta = [f"{D.tr('Fall')} {case.get('id', '')}", f"{D.tr('erstellt')} {D.date(case.get('created_at'))}",
            f"{D.tr('von')} {case.get('user_name') or 'Ægis'}",
            f"{D.tr('gelöscht am')} {D.date(case.get('expires_at'), False)}" if case.get("expires_at") else ""]
    out = title_block(kicker, case.get("target", ""), f"Zweck: {purpose}" if purpose else "", meta)
    risk, score = result.get("risk"), result.get("score")
    counts = _counts(result.get("findings"))
    serious = counts.get("hoch", 0) + counts.get("mittel", 0)
    cells: list[tuple[str, str, object]] = []
    if person:
        section = (result.get("sections") or {}).get("person") or {}
        cands = section.get("candidates") or []
        best = max((c.get("match") or 0 for c in cands), default=None)
        count = len(cands)
        cells.append(("Handelsregister", ("1 Kandidat" if count == 1 else f"{count} Kandidaten") if cands
                      else "kein Eintrag", None))
        cells.append(("Beste Übereinstimmung", f"{best} %" if best is not None else "–", None))
    else:
        cells.append(("Gesamturteil", D.chip(RISK_LABEL.get(risk or "", "Ohne Bewertung"), RISK_COLOR.get(risk or "", INK_3),
                                             9.4), RISK_COLOR.get(risk or "")))
        cells.append(("Prüfwert", f'{score if score is not None else "–"}<font size="8" color="{hexof(INK_3)}"> / 100'
                                  "</font>", None))
    cells.append(("Ernste Befunde", str(serious) if serious else "keine",
                  SEVERITY_COLOR["hoch"] if counts.get("hoch") else SEVERITY_COLOR["mittel"] if serious else None))
    cells.append(("Belegte Funde", str(len(found)), ACCENT if found else None))
    out += [status_row(cells), Spacer(1, 5 * mm)]
    out += key_points(case, found)
    facts = D.facts_grid((result.get("facts") or [])[:9])
    if facts:
        out += [Spacer(1, 3.5 * mm), KeepTogether([Paragraph("STECKBRIEF · EIN KLICK AUF [n] ÖFFNET DIE FUNDSTELLE",
                                                             S["label"]), Spacer(1, 1.2), facts])]
    out += [Spacer(1, 3.5 * mm)] + direct_links(case)
    if hero:
        out += [Spacer(1, 4 * mm), D.figure(D.framed_image(hero, CONTENT_W, CONTENT_W * 0.42), caption)]
    return out


# --- Erkenntnisse ------------------------------------------------------------------------------------------------
def insight_card(item: dict, width: float = CONTENT_W) -> Table:
    icon = KIND_ICON.get(item["kind"], "info")
    color = REL_COLOR.get(item["relation"], INK_3)
    head = D.t(item["claim"]) if item["claim"] else D.t(item["title"] or item["host"])
    tag = D.chip(item["label"], color, 6.2) if item.get("label") else ""
    body: list = [Paragraph(f"{head}" + (f" {tag}" if tag else ""), CLAIM)]
    if item["quote"] and item["quote"] != item["claim"]:
        body.append(Paragraph(f"„{D.t(_cut(item['quote'], 420))}“", QUOTE))
    page = item["title"] if item["title"] and item["title"] != head else ""
    body.append(Paragraph(D.href(item["url"], D.short_url(item["url"], 80)) + (
        f'<font color="{hexof(INK_3)}"> · {D.t(_cut(page, 70))}</font>' if page else "")
        + (f'<font color="{hexof(ACCENT_2)}"> · von der KI gefunden, Zitat geprüft</font>'
           if item.get("by") == "ki" else ""), LINK))
    table = Table([[icons.Badge(icon, 7.4 * mm, ACCENT), body]], colWidths=[10.5 * mm, width - 10.5 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE)]))
    return table


def insights_section(sec: Sections, case: dict, found: list[dict]) -> list:
    if not found:
        return []
    person = case.get("kind") == "personcheck"
    out = sec.head("Erkenntnisse", f"{len(found)} Funde mit wörtlichem Zitat und Link zur Seite – "
                   + ("was öffentlich über die Person steht" if person else "was öffentlich über die Firma steht"),
                   icon="search")
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for item in found:
        groups.setdefault(item["kind"], []).append(item)
    for kind, items in groups.items():
        cards = [insight_card(x) for x in items]
        out += D.subhead(f"{kind} ({len(items)})", cards[:1]) + cards[1:]
    return out


def follow_up_section(sec: Sections, case: dict) -> list:
    from .links import follow_up

    items = follow_up(case)
    if not items:
        return []
    out = sec.head("Zum Weiterrecherchieren", "Alle Links öffnen die Seite direkt – eigene Funde zuerst, dann "
                                              "Nachschlagewerke", icon="external")
    rows = [[Paragraph(D.href(i["url"], i["label"], arrow=True), S["cellb"]),
             Paragraph(D.t(i["why"]), S["small"]),
             Paragraph(f'<font color="{hexof(INK_3)}">{D.t(D.short_url(i["url"], 46))}</font>', S["tiny"])]
            for i in items]
    # Spacer ohne keepWithNext: die Tabelle darf direkt unter dem Kopf beginnen und auf die nächste Seite laufen
    out += [Spacer(1, 0.1), D.data_table(["Link", "Wozu", "Adresse"], rows, [36, 38, 26])]
    return out


# --- Anhang: Quellen kompakt und „Wie gesucht wurde“ ---------------------------------------------------------------
TECHNICAL = {"dns": "DNS-Abfragen", "gleif": "GLEIF-Abfragen", "news": "Pressesuchen (GDELT)", "rdap": "RDAP-Abfragen",
             "sanctions_eu": "Sanktionslisten", "sanctions_un": "Sanktionslisten", "sanctions_ofac": "Sanktionslisten"}


def sources_compact(sources: list[dict]) -> list:
    """Quellenverzeichnis ohne Ballast: jede Fundstelle eine Zeile mit Link für Menschen, gleichartige
    Schnittstellen-Abfragen (DNS, Sanktionslisten …) in einer Zeile gebündelt. Alle Nummern bleiben Sprungziele."""
    if not sources:
        return []
    bundles: OrderedDict[str, list[dict]] = OrderedDict()
    singles: list[dict] = []
    for s in sources:
        group = TECHNICAL.get(s.get("source") or "")
        is_page = s.get("source") == "news" and "api.gdeltproject.org" not in (s.get("url") or "")
        if group and not is_page:
            bundles.setdefault(group, []).append(s)
        else:
            singles.append(s)
    rows = []
    for s in singles:
        link = s.get("link") or ""
        title = D.href(link, s.get("title") or link, arrow=False, color=NAVY) if link else D.t(s.get("title") or "")
        sub = (D.href(link, D.short_url(link, 84)) if link else
               f'<font color="{hexof(INK_3)}">{D.t(s.get("source_name", ""))} · keine öffentliche Seite</font>')
        rows.append([Paragraph(f'{D.anchor(s["n"])}<font name="{D.SANS_SEMI}" color="{hexof(ACCENT)}">{s["n"]}</font>',
                               S["cell"]),
                     Paragraph(f"{title}<br/>{sub}", S["cell"]),
                     Paragraph(D.t(s.get("source_name", "")) + f'<br/><font color="{hexof(INK_3)}">'
                               f'{D.t(D.date(s.get("retrieved_at")))}</font>', S["tiny"])])
    for group, items in bundles.items():
        anchors = "".join(D.anchor(s["n"]) for s in items)
        numbers = ", ".join(str(s["n"]) for s in items)
        what = "; ".join(D.t(_cut(s.get("title") or "", 60)) for s in items[:8])
        links = [s.get("link") for s in items if s.get("link")]
        more = ("<br/>" + " ".join(D.href(u, D.short_url(u, 40)) for u in links[:3])) if links else ""
        rows.append([Paragraph(f'{anchors}<font name="{D.SANS_SEMI}" color="{hexof(ACCENT)}">{numbers}</font>',
                               S["cell"]),
                     Paragraph(f'<font name="{D.SANS_SEMI}">{D.t(group)} ({len(items)})</font><br/>'
                               f'<font color="{hexof(INK_2)}">{what}</font>{more}', S["cell"]),
                     Paragraph(f'<font color="{hexof(INK_3)}">{D.t(D.date(items[0].get("retrieved_at")))}</font>',
                               S["tiny"])])
    head = [Paragraph(h, S["head"]) for h in ("NR.", "FUNDSTELLE", "QUELLE · ABRUF")]
    return [Spacer(1, 0.1), D.booktabs([head] + rows, [10 * mm, CONTENT_W - 10 * mm - 34 * mm, 34 * mm])]


def search_log(scout: dict) -> list:
    """Wie der KI-Ermittler gesucht hat – Nachweis, nicht Inhalt (der steht unter „Erkenntnisse“)."""
    if not scout.get("tasks"):
        return []
    stats = scout.get("stats") or {}
    plan = (f"Plan vom Modell {scout['model']}" if scout.get("planned_by") == "ki" else "Fester Suchplan (ohne KI)")
    bits = [plan, f"{stats.get('agents', 0)} Teil-Agenten", f"{stats.get('rounds', 0)} Runden",
            f"{stats.get('queries', 0)} Suchanfragen", f"{stats.get('pages', 0)} Seiten gelesen",
            f"{stats.get('facts', 0)} Funde festgehalten"]
    out: list = [Paragraph(D.t(" · ".join(bits)), S["small"]), Spacer(1, 2 * mm)]
    rows = []
    for task in scout.get("tasks") or []:
        searched = ", ".join(f"„{q}“" for q in task.get("searched", [])[:3])
        sites = ", ".join(task.get("sites", [])[:3])
        rows.append([task["title"], " · ".join(x for x in (searched, sites) if x) or "–", str(task.get("found", 0))])
    out.append(D.data_table(["Teil-Agent", "Suchanfragen / Websites", "Funde"], rows, [30, 60, 10], {2}))
    dropped = [f"{stats[k]} {label}" for k, label in (("dropped_radius", "Seiten außerhalb des Suchradius"),
                                                      ("dropped_blocked", "gesperrte Seiten (Netzwerke, Personensuche)"),
                                                      ("dropped_unverified", "KI-Angaben ohne Beleg im Seitentext"),
                                                      ("dropped_sensitive", "Textstellen mit sensiblen Daten"))
               if stats.get(k)]
    if dropped:
        out += [Spacer(1, 1.5), Paragraph(D.t("Bewusst nicht übernommen: " + ", ".join(dropped) + "."), S["small"])]
    return out
