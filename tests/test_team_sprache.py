"""The AI team in the reader's language: protocol lines, case files, work reports and their PDF."""
from __future__ import annotations

import io
import json

import pytest

from aegis import servertext
from aegis.team import case_text

CASE = """# Northern Lights: a page for tonight

*Kai · Coding-Agent · Programmierauftrag · 23.12.2026 14:47 · 0 von 0 Minuten*

## Kurzfazit
The page works.

## Auftrag
**Von Alex Morgan:** Build me a page. Dateien, Auftrag – fertig

## What I did
- Dateien – neu

## Dateien
- `app.js` – neu (2 KB)
- `PROJEKT.md` – geändert

## Von Ægis nachgeprüft
- Runden: 3 (1 mit echten Änderungen im Projektordner)
  - Bauen: neu: app.js, forecast.py; geändert: PROJEKT.md
  - Prüfrunde 1: keine Datei geändert
- Tests (von Ægis ausgeführt): 6 bestanden, alle grün

## Zusammenarbeit
- Vera: Which free source? Please check – now. – geliefert

### Vera (Rechercheagentin)
**Auftrag von Kai:** Which free source has a forecast?

**Ergebnis von Vera:**

Kurzfazit
NOAA – neu

## Arbeitsschritte
1. ✓ **Code: Datei schreiben** – app.js

## Tests
**6 bestanden, 0 fehlgeschlagen** – alles grün.

- Python (unittest): 6 bestanden, 0 fehlgeschlagen (0.09 s)

## Rückfragen
- Should I add an alert? – noch offen
- Another city? – **Antwort:** Yes

## Arbeitsweise
- 23.12. 14:47 – Kai legt los.
- 23.12. 14:47 – Kai gibt an Vera ab: Which free source – usable? Please check.
"""


def test_a_case_file_reads_english_and_keeps_the_words_of_people_and_models():
    text = case_text.body(CASE, True, "en")
    for line in ("## Task", "**From Alex Morgan:** Build me a page. Dateien, Auftrag – fertig",  # the user's words stay
                 "- Dateien – neu",  # … and so do the model's, in a section of its own
                 "## Files", "- `app.js` – new (2 KB)", "- `PROJEKT.md` – changed", "## Re-checked by Ægis",
                 "- Rounds: 3 (1 with real changes in the project folder)",
                 "  - Build: new: app.js, forecast.py; changed: PROJEKT.md", "  - Check round 1: no file changed",
                 "- Tests (run by Ægis): 6 passed, all green", "## Collaboration",
                 "- Vera: Which free source? Please check – now. – delivered", "### Vera (Research agent)",
                 "**Task from Kai:** Which free source has a forecast?", "**Result from Vera:**", "Summary", "NOAA – neu",
                 "**6 passed, 0 failed** – all green.", "- Python (unittest): 6 passed, 0 failed (0.09 s)",
                 "- Should I add an alert? – still open", "- Another city? – **Answer:** Yes",
                 "- 12-23 14:47 – Kai is starting.",
                 "- 12-23 14:47 – Kai hands over to Vera: Which free source – usable? Please check."):
        assert line in text.split("\n"), line
    assert "The page works." not in text and "Code: Datei schreiben" not in text  # shown above and in the work report


def test_german_readers_get_the_case_file_unchanged():
    assert case_text.in_language(CASE) == CASE and case_text.in_language(CASE, "de") == CASE
    text = case_text.body(CASE, False)
    assert text.startswith("## Auftrag\n**Von Alex Morgan:**") and "## Arbeitsschritte" in text


@pytest.mark.parametrize(("german", "english"), [
    ("Vera ist fertig: 3 Datei(en)", "Vera is done: 3 file(s)"),
    ("Vera übernimmt den Auftrag von Kai.", "Vera takes over the task from Kai."),
    ("Gebaut: neu: app.js, tests/a.py; geändert: PROJEKT.md.", "Built: new: app.js, tests/a.py; changed: PROJEKT.md."),
    ("Prüfrunde 1: geändert: a.py, b.py. Tests: 5 bestanden, 1 fehlgeschlagen.",
     "Check round 1: changed: a.py, b.py. Tests: 5 passed, 1 failed."),
    ("Prüfrunde 2: nichts geändert.", "Check round 2: nothing changed."),
    ("Selbstkontrolle: nichts mehr zu ändern.", "Self-check: nothing left to change."),
    ("Something a person wrote: neu", "Something a person wrote: neu")])
def test_protocol_lines(german, english):
    assert case_text.step_text(german, "en") == english and case_text.step_text(german) == german


def test_work_report_names_tools_like_the_app_does():
    report = {"steps": [{"kind": "tool", "name": "code_datei_schreiben", "label": "Code: Datei schreiben", "detail": "a.js"},
                        {"kind": "tool", "name": "team_kollege", "label": "Kollegen beauftragen",
                         "detail": "Auftrag an Vera: Dateien"},
                        {"kind": "tool", "name": "eigenes", "label": "Mein Werkzeug", "detail": ""},
                        {"kind": "note", "text": "Dateien"}],
              "tool_counts": {"Code: Datei schreiben": 1}, "colleagues": [{"agent": "Vera", "answer": "## Kurzfazit\nNOAA"}]}
    out = case_text.work(report, "en")
    assert out["tool_counts"] == {"Code: write file": 1, "Ask a colleague": 1, "Mein Werkzeug": 1}
    assert out["steps"][1]["detail"] == "Task for Vera: Dateien" and out["steps"][3]["text"] == "Dateien"
    assert out["colleagues"][0]["answer"] == "## Summary\nNOAA"
    assert case_text.work(report) is report


def test_numbers_in_charts_follow_the_language():
    from aegis.agent.charts import fmt

    assert fmt(1234.5) == "1.234,5"
    with servertext.using("en"):
        assert fmt(1234.5) == "1,234.5" and fmt(34.78, "%") == "34.78 %"


def _finished_case(core, user: dict) -> str:
    """A finished coding task in the database, written the way ``mission.finish`` does it – without a model."""
    from aegis.team import mission
    from aegis.team.service import team

    svc = team(core)
    svc.seed()
    task = svc.create_task(user, "kai", "code", "Northern Lights", instruction="Build me a page.")
    tests = {"ok": True, "bestanden": 6, "fehlgeschlagen": 0, "laeufe": [
        {"art": "Python (unittest)", "ok": True, "bestanden": 6, "fehlgeschlagen": 0, "sekunden": 0.09}]}
    steps = [{"kind": "tool", "name": "code_datei_schreiben", "label": "Code: Datei schreiben", "detail": "app.js (2 KB)",
              "ok": True, "ms": 100, "result": "", "ts": 1766400000}]
    svc.update_state(task["id"], work_log=steps, tests=tests, answer="## Kurzfazit\nThe page works.\n\n## Dateien\n"
                     "- `app.js` – neu (2 KB)", handoffs=[{"task_id": "x", "agent_id": "vera", "agent": "Vera",
                     "role": "Rechercheagentin", "by": "Kai", "what": "Find a source", "instruction": "Find a source",
                     "status": "fertig", "answer": "## Kurzfazit\nNOAA"}])
    svc.step(task["id"], "Kai legt los.")
    row, agent = svc.task_row(task["id"]), svc.agent("kai")
    akte = mission.compose(svc, row, agent, [], None, [], [], json.loads(row["state"]))
    core.db.x("INSERT INTO team_akten(id, agent_id, user_id, task_id, watch_id, kind, subject, title, summary, markdown, "
              "data, pdf, round, new_count, risk, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("a1", "kai", user["id"], task["id"], "", "code", akte["subject"], akte["title"], akte["summary"],
               akte["markdown"], json.dumps(akte["data"], default=str), None, 1, 0, "", 1766400000))
    return akte, agent, row


def test_case_file_task_and_pdf_reach_english_users(admin, core):
    from pypdf import PdfReader

    from aegis.team.pdf import akte_pdf

    user = core.db.one("SELECT * FROM users ORDER BY id LIMIT 1")
    akte, agent, row = _finished_case(core, user)
    german = admin.get("/api/team/akten/a1").json()
    english = admin.get("/api/team/akten/a1", headers={"X-Aegis-Lang": "en"}).json()
    assert "## Zusammenarbeit" in german["body"] and "## Kurzfazit" not in german["body"]
    assert "## Collaboration" in english["body"] and "Kai is starting." in english["body"]
    assert english["data"]["work"]["tool_counts"] == {"Code: write file": 1}
    task = admin.get(f"/api/team/tasks/{row['id']}", headers={"X-Aegis-Lang": "en"}).json()
    assert task["steps"][-1]["text"] == "Kai is starting." and task["status_label"] == "waiting"
    with servertext.using("en"):
        pdf = akte_pdf(akte, agent, [], None, dict(row))
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    for part in ("Research and analysis", "CONTENTS", "gives the task", "calls in", "delivered", "Code: write file",
                 "6 passed, 0 failed", "Kai is starting."):
        assert part in text, part
    for part in ("Recherche und Analyse", "INHALT", "beauftragt", "geliefert", "Datei schreiben", "bestanden", "legt los"):
        assert part not in text, part
