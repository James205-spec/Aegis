"""Die Akte eines KI-Mitarbeiters als PDF – im gemeinsamen Berichtsdesign (aegis/reports).

Aufbau:
  Deckblatt   „Akte · Vera, Rechercheagentin“, Gegenstand, Kurzurteil (Zeit, Funde, Neues, Quellen), Eckdaten
  Seite 2     Inhaltsverzeichnis
  Kapitel 1   Auf einen Blick: Kurzfazit, Kennzahlen, Neu seit der letzten Runde, wichtigste Funde
  danach      die Kapitel der Standardprüfung (Firmen-/Personen-/Domain-/IP-Bericht), Tiefenrecherche,
              bei freien Aufträgen das Ergebnis als Text
  zuletzt     Arbeitsweise (Protokoll), Anhang mit Quellen und rechtlichem Hinweis
"""
from __future__ import annotations

import datetime as dt
import io

from reportlab.lib.units import mm
from reportlab.platypus import Spacer

from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports.design import NAVY, S, ReportDoc, Sections, data_table, markdown_flowables
from . import case_text
from .service import KINDS, OSINT_KIND


def _hex(color: str):
    from reportlab.lib import colors

    try:
        return colors.HexColor(color)
    except (ValueError, TypeError):
        return NAVY


def akte_pdf(akte: dict, agent: dict, cases: list[dict], deep: dict | None, task: dict,
             avatars: dict[str, bytes] | None = None, agents: dict[str, dict] | None = None) -> bytes:
    """``avatars``: Profilbilder als PNG je Mitarbeiter (aus ``team_avatar_png``), ``agents``: Mitarbeiter je Kennung
    (Name, Rolle, Avatar-Farben) – für Deckblatt, Team-Grafik und Kollegen-Karten."""
    from ..osint import pdf as osint_pdf
    from ..osint import service as osint
    from . import pdf_work as W

    avatars, agents = avatars or {}, agents or {}
    akte = {**akte, "data": {**akte["data"], "work": case_text.work(akte["data"].get("work") or {})}}
    work = akte["data"].get("work") or {}
    is_work = task["kind"] not in OSINT_KIND

    stats = akte["data"]["stats"]
    sources = [s["n"] for c in cases for s in (c.get("result") or {}).get("sources") or [] if isinstance(s.get("n"), int)]
    D.begin_document(sources)
    buffer = io.BytesIO()
    created = D.date(dt.datetime.now().timestamp())
    who = agent["name"] + (f", {agent['role']}" if agent.get("role") else "")
    kind_label = KINDS.get(task["kind"], task["kind"])
    minutes = stats.get("minutes", 0)
    took = f"{minutes // 60} Std. {minutes % 60} Min." if minutes >= 60 else f"{minutes} Min." if minutes else "unter 1 Min."
    meta = [("Auftrag", kind_label + (f" · Runde {task['round']}" if task["round"] > 1 else "")),
            ("Bearbeitet von", who), ("Zeitbudget", f"{task['budget_minutes']} Minuten"),
            ("Anlass", task.get("note") or ""), ("Erstellt", created), ("Auftrags-Nr.", task["id"])]
    doc = ReportDoc(buffer, f"Akte · {who}", akte["subject"],
                    akte["data"].get("approach") and f"Ansatz dieser Runde: {akte['data']['approach']}"
                    or (f"{kind_label} – recherchiert von {agent['name']}" if task["kind"] in OSINT_KIND
                        else f"Ergebnis von {agent['name']}"),
                    f"Ægis KI-Team · {agent['name']} · Akte vom {created}", f"Akte · {akte['subject']}", meta=meta,
                    footer="Öffentliche Quellen · Befunde sind Hinweise, keine Tatsachenfeststellungen"
                    if task["kind"] in OSINT_KIND else "Erstellt von einem KI-Mitarbeiter · bitte wichtige Angaben prüfen")
    accent = _hex(agent.get("color") or "#24324f")
    if is_work:
        tools = [s for s in work.get("steps") or [] if s.get("kind") == "tool"]
        tests = work.get("tests")
        req = work.get("requester") or {}
        cells = [("Auftrag von", D.t(req.get("name") or "Auftraggeber")), ("Dauer", D.t(took)),
                 ("Arbeitsschritte", D.t(str(len(tools)))),
                 ("Tests", D.t(f"{tests.get('bestanden', 0)} von {tests.get('bestanden', 0) + tests.get('fehlgeschlagen', 0)}"
                               " grün" if tests else "–"))]
        strip = [*W.cover_team(akte, agent, avatars, agents), Spacer(1, 7 * mm), D.cover_strip(cells, D.ACCENT)]
    else:
        cells = [("Gesucht", D.t(took)), ("Funde", D.t(str(stats.get("findings", 0))))]
        if task["round"] > 1:
            cells.append(("Neu", D.t(str(stats.get("new", 0)))))
        cells.append(("Quellen", D.t(str(stats.get("sources", 0)))))
        strip = [D.cover_strip(cells, accent)]
    story = osint_pdf._cover(None, "", strip)
    story += [Paragraph("INHALT", S["label"]), Spacer(1, 2 * mm), D.contents(), Spacer(1, 4 * mm)]
    sec = Sections()
    story += sec.head("Auf einen Blick", f"Was {agent['name']} gebaut und erledigt hat" if is_work
                      else f"Was {agent['name']} herausgefunden hat")
    story += [D.callout([D.p(akte["summary"], "lead")], "ai", "Kurzfazit"), Spacer(1, 4 * mm)]
    if is_work:
        story += W.kpis(akte)
    else:
        tiles = [(took, "gesucht"), (stats.get("pages", 0), "Seiten gelesen"), (stats.get("sources", 0), "Quellen"),
                 (stats.get("findings", 0), "Funde")]
        if task["round"] > 1:
            tiles.append((stats.get("new", 0), "neu"))
        story += [D.kpi_tiles(tiles), Spacer(1, 4 * mm)]
    new = akte["data"].get("new") or []
    if task["round"] > 1:
        story += D.subhead("Neu seit der letzten Runde", D.bullets(new[:30]) if new else
                           [D.p("Seit der letzten Runde nichts Neues gefunden.", "muted")])
    highlights = akte["data"].get("highlights") or []
    if highlights and task["kind"] in OSINT_KIND and not (task["round"] > 1 and new):
        story += D.subhead("Wichtigste Funde", D.bullets(highlights[:8]))
    for case in cases:
        if case.get("kind") == "personcheck":
            from ..osint.pdf_person import person_story

            story += person_story(case, None, sec)
        else:
            story += osint_pdf.case_story(case, sec)
    if deep and (deep.get("report") or deep.get("draft")):
        item = {"question": deep.get("question", ""), "report": deep.get("report") or deep.get("draft"),
                "interim": not deep.get("report")}
        story += osint_pdf.deep_block([item], sec)
    elif akte["data"].get("deep_error"):
        story += sec.head("Tiefenrecherche", "Warum sie nicht gelaufen ist")
        story += [D.p(akte["data"]["deep_error"], "muted")]
    if is_work:
        answer = W.result_markdown(akte)
        if answer:
            story += sec.head("Ergebnis", f"Arbeitsbericht von {agent['name']}")
            story += markdown_flowables(answer)
    if work and (is_work or work.get("colleagues")):
        story += W.work_story(akte, agent, task, sec, avatars, agents)
    steps = [line[2:] for line in case_text.in_language("## Arbeitsweise" + akte["markdown"].split("## Arbeitsweise")[-1])
             .split("\n") if line.startswith("- ")] if "## Arbeitsweise" in akte["markdown"] else []
    if steps:
        story += sec.head("Arbeitsweise", f"Wie {agent['name']} vorgegangen ist")
        story += [data_table(["Zeit", "Schritt"], [s.split(" – ", 1) if " – " in s else ["", s] for s in steps],
                             [18, 82])]
    if cases:
        merged = {"sources": [s for c in cases for s in (c.get("result") or {}).get("sources") or []],
                  "errors": [e for c in cases for e in (c.get("result") or {}).get("errors") or []]}
        note = osint.LEGAL_NOTE_PERSON if task["kind"] == "person" else osint.LEGAL_NOTE
        story += osint_pdf.appendix(sec, merged, note)
    doc.build_story(story)
    return buffer.getvalue()
