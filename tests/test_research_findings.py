"""Tiefenrecherche: Funde gehen nicht mehr verloren (0.46.0).

Funde müssen im Bericht ankommen. Die Tests spielen nach, was kleine lokale Modelle wirklich tun – Überschriften, Fettdruck,
JSON, „NICHTS“ trotz passender Seite, Abschnitte ohne Quellen, ein Rechner, der beim Bericht ausfällt – und prüfen,
dass jeder Fund in Recherche, Markdown-Bericht, PDF und Chat ankommt.
"""
from __future__ import annotations

import asyncio
import json
import re

from aegis.agent.tools import ToolContext  # vor localai_tools importieren (Werkzeugliste)
from aegis.agent.localai_tools import deep_research_report, deep_research_status  # isort: skip
from aegis.localai import research as research_mod
from aegis.localai.research import covered, draft_markdown, page_quotes, parse_facts, research, target_tokens
from aegis.osint import pdf as osint_pdf
from aegis.osint import service as osint

from .research_fake import SmallModel, kind
from .test_localai_research import QUESTION, TARGET, finished_case, world  # noqa: F401 – Fixture

ROSTOCK = "https://www.logistik-heute.example/polarstern-rostock"


def run(coro):
    return asyncio.run(coro)


# --- Bausteine -----------------------------------------------------------------------------------------------------
def test_parse_facts_reads_what_small_models_really_write():
    messy = ("Hier sind die Fakten aus der Seite:\n\n**Wirtschaftliche Lage:**\n"
             "1. **Lager:** Die Polarstern Logistik GmbH eröffnete im März 2026 ein Lager in Rostock.\n"
             "2) Umsatz 2025: 61 Millionen Euro (plus 12 Prozent).\n"
             "* Zur Firma sind keine Insolvenzbekanntmachungen veröffentlicht.\n"
             "### Hinweis\n")
    assert parse_facts(messy) == ["Lager: Die Polarstern Logistik GmbH eröffnete im März 2026 ein Lager in Rostock.",
                                  "Umsatz 2025: 61 Millionen Euro (plus 12 Prozent).",
                                  "Zur Firma sind keine Insolvenzbekanntmachungen veröffentlicht."]
    assert parse_facts('```json\n["Die Firma hat 4 Standorte in Norddeutschland.", "Gegründet 2009 in Hamburg."]\n```') \
        == ["Die Firma hat 4 Standorte in Norddeutschland.", "Gegründet 2009 in Hamburg."]
    assert parse_facts('{"fakten": [{"fakt": "AEO-F-Bewilligung seit 2025."}]}') == ["AEO-F-Bewilligung seit 2025."]
    assert parse_facts("**Fakt 2:** Die Firma hat 140 Beschäftigte.") == ["Die Firma hat 140 Beschäftigte."]
    assert parse_facts("NICHTS") == [] and parse_facts("") == [] and parse_facts("<think>hmm</think>") == []
    assert parse_facts("Die Seite enthält keine relevanten Informationen zur Teilfrage.") == []
    assert parse_facts("Der Text bietet keine Angaben zum Gegenstand.") == []
    # Fließtext bleibt als Fund, doppelte fallen weg
    assert parse_facts("Die Stadtwerke Kiel vergaben 2025 die Lagerlogistik.\n- die stadtwerke kiel vergaben 2025 "
                       "die lagerlogistik.") == ["Die Stadtwerke Kiel vergaben 2025 die Lagerlogistik."]


def test_quotes_take_sentences_that_name_the_target():
    assert target_tokens("Polarstern Logistik GmbH") == ["polarstern", "logistik"]
    assert target_tokens("polarstern-logistik.example") == ["polarstern", "logistik"]
    text = ("Willkommen auf unserer Seite. Die Polarstern Logistik GmbH hat im März 2026 ein neues Lager in Rostock "
            "eröffnet. Polarstern ist auch ein Schiff. Das Wetter in Rostock war gut, die Sonne schien den ganzen Tag "
            "lang. Laut Polarstern Logistik schafft das Lager 140 Arbeitsplätze in der Region.")
    quotes = page_quotes(text, "Polarstern Logistik GmbH")
    assert quotes == ["Die Polarstern Logistik GmbH hat im März 2026 ein neues Lager in Rostock eröffnet.",
                      "Laut Polarstern Logistik schafft das Lager 140 Arbeitsplätze in der Region."]
    assert page_quotes("Ein Text ohne den Namen, aber lang genug für einen ganzen Satz.", "Polarstern Logistik") == []


def test_covered_needs_the_source_and_the_substance():
    note = {"q": 0, "text": "Neues Lager in Rostock mit 24.000 Quadratmetern seit März 2026.", "src": 3}
    assert covered(note, "Im März 2026 eröffnete ein Lager in Rostock mit 24.000 Quadratmetern [3].")
    assert covered(note, "Im März 2026 kam ein Lager in Rostock (24.000 Quadratmeter) dazu [1, 3].")
    assert not covered(note, "Im März 2026 eröffnete ein Lager in Rostock mit 24.000 Quadratmetern.")  # ohne Quelle
    assert not covered(note, "Die Firma wächst [3].")  # Quelle genannt, Inhalt fehlt


# --- Ablauf mit einem „kleinen Modell“ ----------------------------------------------------------------------------
def test_small_model_findings_all_end_up_in_report_case_and_pdf(world, core, monkeypatch):  # noqa: F811
    """Unordentliche Notizen, „NICHTS“ trotz passender Seite, Abschnitt greift nur einen Fund auf, Kurzfazit fällt aus."""
    monkeypatch.setattr(research_mod, "RETRY_WAIT", 0.01)
    user = world["user"]
    world["fake"].hook = SmallModel()
    case = finished_case(core, user)
    item = research(core).start(user, case["id"], QUESTION, 30)
    done = run(research(core).run(item["id"]))
    assert done["status"] == "fertig" and not done["error"], done["log"][-5:]
    report = done["report"]
    notes = done["notes"]
    assert len(notes) >= 8 and done["counts"]["notes"] == len(notes)
    assert any(n["quote"] for n in notes), "„NICHTS“ trotz Gegenstand → wörtliche Auszüge"
    # Jeder Fund steht im Bericht – entweder im Text des Modells oder unter „Weitere Funde“
    for note in notes:
        assert note["text"] in report, note
    assert "**Weitere Funde:**" in report and "Auszug: „" in report
    assert "## Kurzfazit" in report and f"{len(notes)} belegte Funde" in report  # Fazit ohne Modell
    assert "Fakt 1:" not in report and "Hier sind" not in report   # Einleitung und Etiketten des Modells weg
    # Lesen und Abschnitte ohne Denkphase
    thinks = [body.get("think") for _m, path, body in world["fake"].requests
              if path == "/api/chat" and kind(body["messages"]) in ("lesen", "abschnitt", "suche", "pruefen")]
    assert thinks and all(t is False for t in thinks)
    # In der Recherche, im Markdown und im PDF
    full = osint.get_case(core, case["id"], user)
    text = osint.report_markdown(full)
    assert "## Tiefenrecherche mit lokaler KI: " in text and "(Zwischenstand)" not in text
    for note in notes[:5]:
        assert note["text"] in text
    pdf = osint_pdf.case_pdf(full, osint.legal_note(full))
    assert pdf.startswith(b"%PDF") and len(pdf) > len(osint_pdf.case_pdf({**full, "deep": []}, osint.legal_note(full))) + 3000


def test_model_gone_while_writing_report_keeps_every_finding(world, core, monkeypatch):  # noqa: F811
    """Früher: Modellfehler beim Bericht → „Fehlgeschlagen“, alle Funde weg. Jetzt: Stichpunkte mit Quellen."""
    monkeypatch.setattr(research_mod, "RETRY_WAIT", 0.01)
    user = world["user"]
    world["fake"].hook = lambda messages, data: 500 if kind(messages) in ("abschnitt", "fazit") else None
    case = finished_case(core, user)
    item = research(core).start(user, case["id"], QUESTION, 30)
    done = run(research(core).run(item["id"]))
    assert done["status"] == "fertig", done["error"]
    assert done["notes"] and all(n["text"] in done["report"] for n in done["notes"])
    assert "## Quellen" in done["report"] and "[1]" in done["report"]
    assert any("Funde als Stichpunkte" in e["text"] for e in done["log"])
    # je Abschnitt höchstens REPORT_RETRIES Versuche, dann weiter
    sections = [1 for _m, path, body in world["fake"].requests if path == "/api/chat" and kind(body["messages"]) == "abschnitt"]
    assert len(sections) <= research_mod.REPORT_RETRIES * len(done["plan"])


def test_only_thinking_gets_a_second_try_without_thinking(world, core):  # noqa: F811
    user = world["user"]

    def thinker(messages, data):
        if kind(messages) == "fazit" and data.get("think") is not False:
            return "<think>Okay, the user wants a summary. Let me think about the notes …</think>"
        return None

    world["fake"].hook = thinker
    case = finished_case(core, user)
    item = research(core).start(user, case["id"], QUESTION, 30)
    done = run(research(core).run(item["id"]))
    assert done["status"] == "fertig" and "Polarstern Logistik GmbH wächst" in done["report"]


# --- Zwischenstand während der Suche ------------------------------------------------------------------------------
def running_with_notes(core, user) -> tuple[dict, dict]:
    case = finished_case(core, user)
    item = research(core).start(user, case["id"], QUESTION, 120)
    state = {"plan": [{"q": "Wie hat sich die Polarstern Logistik GmbH seit 2024 wirtschaftlich entwickelt?",
                       "status": "fertig", "depth": 1, "notes": 2},
                      {"q": "Welche öffentlichen Aufträge hat die Firma?", "status": "laeuft", "depth": 1, "notes": 1}],
             "sources": [{"n": 1, "url": ROSTOCK, "title": "Polarstern Logistik eröffnet Lager in Rostock"},
                         {"n": 2, "url": "https://www.vergabe-nord.example/zuschlag-2025-114", "title": "Zuschlag Kiel"}],
             "notes": [{"q": 0, "text": "Neues Lager in Rostock mit 140 Arbeitsplätzen seit März 2026.", "src": 1},
                       {"q": 0, "text": "Umsatz 2025 laut Unternehmen 61 Millionen Euro.", "src": 1},
                       {"q": 1, "text": "Die Polarstern Logistik GmbH erhielt 2025 den Zuschlag der Stadtwerke Kiel.",
                        "src": 2, "quote": True}],
             "log": [], "searches": 6, "pages": 5, "skipped": [{"url": "https://www.hafen-nord.example/x", "title": "Hafen"}]}
    core.db.x("UPDATE local_research SET status = 'laeuft', started_at = 1, used_seconds = 1500, state = ? WHERE id = ?",
              (json.dumps(state), item["id"]))
    return case, research(core).get(item["id"], None)


def test_findings_are_visible_while_it_still_runs(world, core):  # noqa: F811
    user, client = world["user"], world["client"]
    case, item = running_with_notes(core, user)
    assert item["report"] == "" and item["counts"]["notes"] == 3 and len(item["notes"]) == 3
    assert item["notes"][2]["quote"] and item["skipped"][0]["title"] == "Hafen"
    draft = item["draft"]
    assert draft.startswith(f"# {QUESTION}") and "Zwischenstand" in draft and "3 Funde aus 2 Quellen" in draft
    assert "## Wie hat sich die Polarstern" in draft and "- Umsatz 2025 laut Unternehmen 61 Millionen Euro. [1]" in draft
    assert "Auszug: „Die Polarstern Logistik GmbH erhielt 2025" in draft and "**[2]**" in draft
    # API, Recherche, Markdown, PDF
    api = client.get(f"/api/osint/tiefenrecherche/{item['id']}").json()
    assert api["draft"] == draft and api["notes"][0]["text"].startswith("Neues Lager")
    full = client.get(f"/api/osint/cases/{case['id']}").json()
    text = osint.report_markdown(full)
    assert "## Tiefenrecherche mit lokaler KI (Zwischenstand): " in text and "61 Millionen Euro" in text
    pdf = osint_pdf.case_pdf(full, osint.legal_note(full))
    assert len(pdf) > len(osint_pdf.case_pdf({**full, "deep": []}, osint.legal_note(full))) + 1000
    md = client.get(f"/api/osint/tiefenrecherche/{item['id']}/bericht.md")
    assert md.status_code == 200 and "Zwischenstand" in md.text
    # Chat: Stand mit den neuesten Funden, Bericht als Zwischenstand
    ctx = ToolContext(core, user, "conv")
    status = run(deep_research_status(ctx, item["id"]))
    assert status["recherche"]["funde"] == 3 and any("61 Millionen" in f and ROSTOCK in f for f in status["neueste_funde"])
    report = run(deep_research_report(ctx))
    assert report["zwischenstand"] is True and "61 Millionen Euro" in report["bericht"]


def test_failed_or_cancelled_runs(world, core):  # noqa: F811
    user = world["user"]
    case, item = running_with_notes(core, user)
    core.db.x("UPDATE local_research SET status = 'fehler', error = 'Rechner weg' WHERE id = ?", (item["id"],))
    full = osint.get_case(core, case["id"], user)
    assert "61 Millionen Euro" in osint.report_markdown(full)   # gescheitert: Funde bleiben im Bericht
    core.db.x("UPDATE local_research SET status = 'abgebrochen' WHERE id = ?", (item["id"],))
    full = osint.get_case(core, case["id"], user)
    assert "Tiefenrecherche" not in "\n".join(osint.deep_markdown(full))   # verworfen: nicht im Bericht
    assert draft_markdown({"question": "x", "model": "m", "used_seconds": 0}, {"notes": []}) == ""
