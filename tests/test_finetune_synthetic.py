"""New examples from a teacher model (roadmap T6): what the teacher sees, what is sorted out, sensitive data stays local."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent.finetune_tools import finetune_dataset
from aegis.agent.tools import ToolContext
from aegis.finetune import FinetuneError, synthetic

SEEDS = [("Wie melde ich mich krank?", "Rufen Sie bis 8 Uhr Ihre Teamleitung an und schicken Sie das Attest ab dem dritten Tag."),
         ("Wer genehmigt eine Dienstreise?", "Die Teamleitung genehmigt sie vorab im Portal, bei Auslandsreisen auch die Geschäftsführung."),
         ("Wie lange ist die Probezeit?", "Die Probezeit dauert sechs Monate, danach gilt die vereinbarte Kündigungsfrist."),
         ("Wo bestelle ich Büromaterial?", "Im Einkaufsportal unter Verbrauchsmaterial, geliefert wird jeden Dienstag.")]
TOPICS = ["Parkplatz am Werkstor", "Schulung für neue Maschinen", "Betriebsarzt im Frühjahr", "Schlüssel fürs Archiv",
          "Homeoffice bei Handwerkerterminen", "Fahrrad im Leasing", "Kantine am Brückentag", "Besucher aus Übersee",
          "Umzug in ein anderes Büro", "Elternzeit für Väter", "Kopierer im dritten Stock", "Gleitzeit im Sommer",
          "Dienstwagen beim Wochenendausflug", "Arbeitskleidung im Winter", "Rauchmelder in der Werkstatt",
          "Zeugnis nach dem Praktikum", "Spende an den Sportverein", "Weiterbildung am Abend"]


def _pair(topic: str, answer: str = "") -> dict:
    return {"frage": f"Was gilt bei uns zum Thema {topic}?",
            "antwort": answer or f"Zum Thema {topic} hilft die Personalabteilung, sie kennt alle Regeln und nennt die nächsten Schritte."}


def _dataset(core, user, seeds=SEEDS, **fields) -> str:
    current = core.finetune.create_dataset(user, "Handbuch", **{"kind": "frei", "sensitive": False, "teacher": "demo:demo", **fields})
    core.finetune.add_examples(user, current["id"], [{"prompt": q, "response": a} for q, a in seeds])
    return current["id"]


def _user(core) -> dict:
    return core.db.one("SELECT * FROM users LIMIT 1")


def _run(core, monkeypatch, dataset_id: str, replies, **options) -> tuple[dict, list[str]]:
    """Runs a synthesis with canned replies (a list, or a function of the prompt); returns the dataset and all prompts."""
    seen: list[str] = []
    ft = core.finetune
    ft.teacher_pause = 0

    async def teacher(messages):
        seen.append(messages[0]["content"])
        reply = replies(seen[-1], len(seen)) if callable(replies) else (replies[len(seen) - 1] if len(seen) <= len(replies) else "")
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
    monkeypatch.setattr(type(ft), "_teacher", lambda self, spec: teacher)

    async def go():
        await ft.synthetic.start(_user(core), dataset_id, **options)
        task = ft._gen_tasks.get(dataset_id)
        if task:
            await task
    asyncio.run(go())
    return ft.dataset(dataset_id), seen


def _new(core, dataset_id: str) -> list[dict]:
    return core.db.q("SELECT * FROM ft_examples WHERE dataset_id = ? AND origin = 'lehrer' ORDER BY id", (dataset_id,))


# --- Writing ------------------------------------------------------------------------------------------------------------
def test_writes_new_and_harder_examples_until_the_number_is_reached(admin, core, monkeypatch):
    dataset_id = _dataset(core, _user(core))
    current, prompts = _run(core, monkeypatch, dataset_id, lambda _p, n: [_pair(t) for t in TOPICS[(n - 1) * 3:n * 3]], count=10)
    rows = _new(core, dataset_id)
    assert len(rows) == 10 and all(r["approved"] and r["source"] == "Lehrer-Modell demo" for r in rows)
    report = current["sources"]["lehrer"]
    assert (report["added"], report["requested"], report["blocked"]) == (10, 10, 0) and report["diversity"] > 30
    assert current["status"] == "bereit" and current["generating"] is False
    assert "NEUE Beispiele" in prompts[0] and "anspruchsvoller" in prompts[1]  # both ways take turns
    assert admin.get(f"/api/finetune/datasets/{dataset_id}/examples?filter=lehrer").json()["total"] == 10


def test_only_harder_versions(admin, core, monkeypatch):
    _, prompts = _run(core, monkeypatch, _dataset(core, _user(core)), [[_pair(t) for t in TOPICS[:3]]], count=3, methods=["schwerer"])
    assert len(prompts) == 1 and "anspruchsvoller" in prompts[0] and any(w in prompts[0] for w in synthetic.WAYS)


def test_review_first_stores_them_blocked(admin, core, monkeypatch):
    dataset_id = _dataset(core, _user(core))
    _run(core, monkeypatch, dataset_id, [[_pair(t) for t in TOPICS[:4]]], count=4, review=True)
    assert [r["approved"] for r in _new(core, dataset_id)] == [0] * 4


def test_thinking_models_and_code_fences_are_read():
    text = "<think>Vielleicht [1, 2]?</think>Hier:\n```json\n" + json.dumps([_pair("Urlaub")]) + "\n```"
    assert synthetic.parse(text)[0]["prompt"].startswith("Was gilt")


# --- Filter ---------------------------------------------------------------------------------------------------------------
def test_filter_sorts_out_bad_and_too_similar_ones(admin, core, monkeypatch):
    dataset_id = _dataset(core, _user(core))
    bad = [{"frage": "Wie melde ich mich krank??? ", "antwort": "Bitte bei der Teamleitung anrufen und das Attest schicken."},  # seed
           _pair("Parkplatz am Werkstor"), _pair("Parkplatz am Werkstor!"),
           _pair("Garderobe", "Als KI-Sprachmodell kann ich dazu leider nichts sagen."),
           _pair("Sauna", "You should ask the office for the key and they will give it to you."),
           _pair("WLAN", "Das Passwort lautet Sommer2026! und gilt für alle."), _pair("Tür", "Ja.")]
    current, _ = _run(core, monkeypatch, dataset_id, [bad], count=9)
    assert [r["prompt"] for r in _new(core, dataset_id)] == ["Was gilt bei uns zum Thema Parkplatz am Werkstor?"]
    assert current["sources"]["lehrer"]["rejected"] == {"aehnlich": 2, "format": 1, "sprache": 1, "geheimnis": 1, "laenge": 1}


def test_never_close_to_a_test_question_and_never_shows_one(admin, core, monkeypatch):
    user, dataset_id = _user(core), _dataset(core, _user(core))
    core.finetune.add_examples(user, dataset_id, [{"prompt": "Was gilt bei uns zum Thema Notausgang im Keller?",
                                                   "response": "Der Notausgang bleibt immer frei.", "split": "test"}])
    _, prompts = _run(core, monkeypatch, dataset_id, [[_pair("Notausgang im Keller"), _pair(TOPICS[0])]], count=2)
    assert len(_new(core, dataset_id)) == 1 and not any("Notausgang" in p for p in prompts)


def test_documents_new_numbers_are_blocked_for_review(admin, core, monkeypatch):
    dataset_id = _dataset(core, _user(core), kind="richtlinien")
    replies = [[_pair("Gleitzeit", "Die Kernzeit beginnt um 9:30 Uhr und endet um 15 Uhr, sagt die Regel."),
                _pair("Krankheit am Montag", "Rufen Sie bis 8 Uhr an:\n1. Teamleitung anrufen\n2. Attest schicken")]]
    current, prompts = _run(core, monkeypatch, dataset_id, replies, count=2, methods=["neu"])
    rows = _new(core, dataset_id)
    assert "Nur Fakten, die in den Beispielen oben stehen" in prompts[0]
    assert [r["approved"] for r in rows] == [0, 1] and "bitte prüfen: 9, 30, 15" in rows[0]["source"]
    assert current["sources"]["lehrer"]["blocked"] == 1


# --- Sensitive data ---------------------------------------------------------------------------------------------------------
def test_sensitive_datasets_only_use_a_local_teacher(admin, core):
    dataset_id = _dataset(core, _user(core), sensitive=True)
    denied = admin.post(f"/api/finetune/datasets/{dataset_id}/synthesize", json={"teacher": "mistral:mistral-large-latest"})
    assert denied.status_code == 422 and "sensibel" in denied.json()["detail"]
    assert core.finetune.dataset(dataset_id)["status"] != "erzeugt"


def test_cloud_teacher_never_sees_private_examples(admin, core, monkeypatch):
    private = [("Wie erreiche ich Frau Kern?", "Frau Kern erreichen Sie unter kern@nordlicht-gmbh.de oder in Raum 12."),
               ("Wie lautet das Gäste-Kennwort?", "Das Passwort lautet Hafen2026! für alle Gäste.")]
    dataset_id = _dataset(core, _user(core), SEEDS + private)
    current, prompts = _run(core, monkeypatch, dataset_id, lambda _p, n: [_pair(t) for t in TOPICS[(n - 1) * 3:n * 3]], count=12,
                            teacher="mistral:mistral-large-latest")
    assert prompts and not any("kern@" in p or "Hafen2026" in p for p in prompts)
    assert current["sources"]["lehrer"]["held_back"] == 2


def test_marked_sensitive_while_running_stops_the_cloud_teacher(admin, core, monkeypatch):
    user, dataset_id = _user(core), _dataset(core, _user(core))

    def reply(_prompt, n):
        core.finetune.update_dataset(user, dataset_id, sensitive=True)
        return [_pair(TOPICS[n])]
    current, prompts = _run(core, monkeypatch, dataset_id, reply, count=10, teacher="mistral:mistral-large-latest")
    assert len(prompts) == 1 and current["status"] == "fehler" and "sensibel" in current["error"]


# --- Errors, stop, tool -----------------------------------------------------------------------------------------------------
def test_needs_a_teacher_and_examples(admin, core):
    ft, user = core.finetune, _user(core)
    with pytest.raises(FinetuneError, match="Lehrer-Modell"):
        asyncio.run(ft.synthetic.start(user, _dataset(core, user, teacher="ohne")))
    with pytest.raises(FinetuneError, match="mindestens 3"):
        asyncio.run(ft.synthetic.start(user, _dataset(core, user, SEEDS[:2])))


def test_useless_teacher_gives_up_with_a_reason(admin, core, monkeypatch):
    dataset_id = _dataset(core, _user(core))
    current, prompts = _run(core, monkeypatch, dataset_id, lambda _p, _n: "Das kann ich nicht.", count=50)
    assert len(prompts) == synthetic.EMPTY_ROUNDS and current["status"] == "fehler" and "nichts Brauchbares" in current["error"]


def test_stop_keeps_what_is_there(admin, core, monkeypatch):
    ft, user, dataset_id = core.finetune, _user(core), _dataset(core, _user(core))
    calls = []

    async def teacher(_messages):
        calls.append(1)
        if len(calls) > 1:
            await asyncio.sleep(30)
        return json.dumps([_pair(t) for t in TOPICS[:4]])
    monkeypatch.setattr(type(ft), "_teacher", lambda self, spec: teacher)

    async def go():
        await ft.synthetic.start(user, dataset_id, 50)
        while len(calls) < 2:
            await asyncio.sleep(0.01)
        shown = synthetic.running(core, user)
        assert shown[0]["titel"] == "Datensatz: Handbuch" and shown[0]["prozent"] == 8.0
        with pytest.raises(FinetuneError, match="gerade schon"):
            await ft.synthetic.start(user, dataset_id, 5)
        return ft.synthetic.stop(user, dataset_id)
    current = asyncio.run(go())
    assert current["status"] == "bereit" and not current["generating"] and len(_new(core, dataset_id)) == 4


def test_chat_tool_asks_before_using_the_cloud(admin, core, monkeypatch):
    dataset_id = _dataset(core, _user(core), teacher="mistral:mistral-large-latest")

    async def teacher(_messages):
        return json.dumps([_pair(t) for t in TOPICS[:6]])
    monkeypatch.setattr(type(core.finetune), "_teacher", lambda self, spec: teacher)
    ctx = ToolContext(core=core, user=_user(core))

    async def go():
        asked = await finetune_dataset(ctx, action="lehrer", dataset=dataset_id, anzahl=6)
        assert not _new(core, dataset_id) and "Cloud-Modell" in json.dumps(asked, ensure_ascii=False)
        started = await finetune_dataset(ctx, action="lehrer", dataset=dataset_id, anzahl=6, teacher="demo:demo")
        await core.finetune._gen_tasks[dataset_id]
        return started
    assert asyncio.run(go())["gestartet"] is True and len(_new(core, dataset_id)) == 6
