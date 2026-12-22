"""Deeper data checks (roadmap T10): near-duplicates with MinHash, test-set leakage, language, length and format."""
from __future__ import annotations

import time

import pytest

from aegis.finetune import dataquality as dq
from aegis.finetune import dataset as ds
from aegis.finetune import presets

LONG = "Reisekosten reichen Sie bitte innerhalb von sechs Monaten nach der Reise mit allen Belegen im Portal ein."


def _rows(*items) -> list[dict]:
    return [{"id": i, "prompt": q, "response": a, "split": split, "origin": "manuell", "extra": ""}
            for i, (q, a, *rest) in enumerate(items) for split in [rest[0] if rest else ""]]


def _kinds(rows) -> dict[str, list]:
    return {k: v for k, v in dq.check(rows)[0].items() if v}


# --- Near-duplicates --------------------------------------------------------------------------------------------------
def test_minhash_estimates_the_similarity():
    a, b = dq.shingles("Wie viele Urlaubstage habe ich im Jahr 2027?"), dq.shingles("Wie viele Urlaubstage hab ich im Jahr 2027?")
    estimate = (dq.signature(a) == dq.signature(b)).mean()
    assert abs(estimate - dq.jaccard(a, b)) < 0.2 and dq.jaccard(a, b) > 0.75


def test_typo_variants_are_near_duplicates_other_numbers_are_not():
    rows = _rows(("Bis wann muss ich meine Reisekosten einreichen?", LONG),
                 ("Bis wann muss ich meine Reisekosten einreichen??  Danke", LONG.replace("bitte ", "")),
                 ("Was kostet Artikel 4711 im Einkauf bei uns?", "Artikel 4711 kostet im Einkauf 12,50 Euro je Stück."),
                 ("Was kostet Artikel 4712 im Einkauf bei uns?", "Artikel 4712 kostet im Einkauf 12,90 Euro je Stück."),
                 ("Wem gehört die Domain nordlicht.example?", "Die Domain gehört der Nordlicht GmbH in Hamburg."),
                 ("Wem gehört die Domain nordlich.example?", "Die Domain gehört der Nordlicht GmbH in Hamburg."))
    assert _kinds(rows) == {"fastgleich": [1]}


def test_same_question_with_another_answer_is_not_a_near_duplicate():
    rows = _rows(("Wie lange ist die Probezeit bei uns im Betrieb?", "Die Probezeit beträgt sechs Monate, danach gilt die lange Frist."),
                 ("Wie lange ist die Probezeit bei uns im Betrieb", "Das steht in Ihrem Arbeitsvertrag, bitte fragen Sie die Personalabteilung."))
    assert "fastgleich" not in _kinds(rows)


def test_the_calls_of_a_tool_flow_count_as_answer():
    rows = _rows(("Setz die Aufgabe bitte auf erledigt.", "Erledigt."), ("Setz die Aufgabe bitte auf erledigt!", "Erledigt."))
    rows[0]["extra"] = '{"steps": [{"role": "assistant", "calls": [{"name": "update_todo", "arguments": {"status": "erledigt"}}]}]}'
    rows[1]["extra"] = '{"steps": [{"role": "assistant", "calls": [{"name": "delete_todo", "arguments": {"titel": "alles"}}]}]}'
    assert _kinds(rows) == {}


# --- Leakage ------------------------------------------------------------------------------------------------------------
def test_a_test_question_in_the_training_is_a_leak_on_the_training_side():
    rows = _rows(("Bis wann muss ich meine Reisekosten einreichen?", LONG, "test"),
                 ("Bis wann muss ich meine Reisekosten einreichen", "Sechs Monate nach der Reise."),
                 ("Bis wann reiche ich die Reisekosten ein?", LONG),
                 ("Wer genehmigt Dienstreisen ins Ausland?", "Die Geschäftsführung genehmigt sie schriftlich."))
    issues, notes = dq.check(rows)
    assert issues["leck"] == [1, 2] and issues["fastgleich"] == []
    assert "Testfrage" in notes[1][0]


# --- Language -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("Das ist die Antwort auf Ihre Frage und sie gilt für alle.", "de"),
    ("This is the answer to your question and it applies to everyone.", "en"), ("OK", ""), ("192.0.2.1", "")])
def test_language(text, expected):
    assert dq.language(text) == expected


def test_answers_in_the_wrong_language():
    german = [(f"Wie funktioniert der Ablauf Nummer {i} bei uns?", f"Der Ablauf {i} ist im Handbuch beschrieben und gilt für alle.")
              for i in range(30)]
    rows = _rows(*german, ("Wie melde ich mich krank und wer muss es wissen?", "You should call your manager and tell them that you are ill."),
                 ("Übersetze ins Englische: Ich bin krank.", "I am ill and I will not be at the office."),
                 ("Krank?", "You should call your manager and tell them that you are ill."))
    issues, notes = dq.check(rows)
    assert issues["sprache"] == [30, 32]
    assert notes[30] == ["Frage deutsch, Antwort englisch"] and "Datensatz ist deutsch" in notes[32][0]


# --- Length and format ------------------------------------------------------------------------------------------------------
def test_length_outlier():
    rows = _rows(*[(f"Frage zum Thema {i} im Betrieb?", f"Kurze Antwort zum Thema {i} mit einem Satz.") for i in range(40)],
                 ("Und das hier?", "Ein sehr langer Absatz. " * 90))
    assert _kinds(rows) == {"ausreisser": [40]}


@pytest.mark.parametrize("answer, problem", [
    ("<|im_start|>assistant\nGern.", "Chat-Marken"), ("Das ist <div class='x'>wichtig</div>.", "HTML"),
    ("Sehr geehrte Frau [Name], vielen Dank.", "Platzhalter"), ("Als KI-Sprachmodell kann ich das nicht sagen.", "Floskel"),
    ("Hier der Code:\n```python\nprint(1)", "Codeblock"),
    ("Der Antrag geht zuerst an die Teamleitung. Danach prüft ihn die Personalabteilung und gibt ihn an die Geschäftsführung weiter, die dann", "mitten im Satz"),
    ("Der Antrag geht an die Teamleitung.", ""), ("So geht es:\n- Einstellungen öffnen\n- Bluetooth wählen", ""),
    ("Nutzen Sie `<div>` für den Rahmen.", "")])
def test_format_errors(answer, problem):
    found = dq.format_error("Wie geht das?", answer)
    assert (problem in found) if problem else found == ""


def test_html_is_fine_when_asked_for():
    assert dq.format_error("Schreib mir ein HTML-Beispiel mit einem Absatz.", "<p>Hallo</p>") == ""


# --- Our own presets ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key", list(presets.PRESETS))
def test_shipped_datasets_are_clean(key):
    data = presets.materialize(key)
    rows = [{**e, "id": i, "split": s} for i, (e, s) in enumerate([(e, "") for e in data["examples"]] + [(e, "test") for e in data["tests"]])]
    started = time.monotonic()
    found = _kinds(rows)
    assert not {"leck", "sprache", "format"} & set(found), found
    assert len(found.get("fastgleich", [])) <= len(rows) * 0.05
    assert time.monotonic() - started < 30


# --- Report and clean-up --------------------------------------------------------------------------------------------------------
def test_quality_report_and_one_click_clean_up(admin):
    core = admin.app.state.core
    data = admin.post("/api/finetune/datasets", json={"name": "Reisen", "kind": "frei"}).json()
    user = core.db.one("SELECT * FROM users LIMIT 1")
    core.finetune.add_examples(user, data["id"], [
        {"prompt": "Bis wann muss ich meine Reisekosten einreichen?", "response": LONG},
        {"prompt": "Bis wann muss ich meine Reisekosten einreichen?", "response": LONG, "split": "test"},
        {"prompt": "Wer genehmigt Dienstreisen ins Ausland?", "response": "Die Geschäftsführung genehmigt sie schriftlich."},
        {"prompt": "Wer genehmigt Dienstreisen ins Ausland? Danke", "response": "Die Geschäftsführung genehmigt sie schriftlich"},
        {"prompt": "Wie buche ich ein Hotel für die Dienstreise?", "response": "Im Portal unter Reisen, dort das Hotel [Name einfügen] wählen."}])
    report = admin.get(f"/api/finetune/datasets/{data['id']}/quality").json()
    kinds = {i["kind"]: i for i in report["issues"]}
    assert set(kinds) == {"doppelt", "fastgleich", "format"} and kinds["format"]["label"] == "Formatfehler"
    fixed = admin.post(f"/api/finetune/datasets/{data['id']}/quality/fix", json={"kinds": report["fix_default"]}).json()
    assert fixed["changed"] == {"doppelt": 1, "fastgleich": 1, "format": 1} and fixed["quality"]["issues"] == []
    # of the two equal examples the test question stayed; near-duplicate and format error are only blocked
    rows = core.db.q("SELECT split, approved FROM ft_examples WHERE dataset_id = ? ORDER BY id", (data["id"],))
    assert [(r["split"], r["approved"]) for r in rows] == [("test", 1), ("", 1), ("", 0), ("", 0)]


def test_the_report_is_only_computed_once_for_the_same_data(admin, monkeypatch):
    core = admin.app.state.core
    data = admin.post("/api/finetune/presets/datenschutz", json={}).json()
    calls = []
    original = ds.quality
    monkeypatch.setattr(ds, "quality", lambda *a, **k: calls.append(1) or original(*a, **k))
    first = core.finetune.quality(data["id"])
    assert core.finetune.quality(data["id"]) == first and len(calls) == 1
    core.db.x("UPDATE ft_examples SET response = 'Ja, das ist so und gilt für alle.' WHERE id = (SELECT min(id) FROM ft_examples)")
    core.finetune.quality(data["id"])
    assert len(calls) == 2
