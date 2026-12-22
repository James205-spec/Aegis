"""Search quality of one knowledge base (roadmap T7): test questions, measurement, training that is only kept if it helps."""
from __future__ import annotations

import asyncio
import json
import re

import numpy as np
import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.rag import store as store_module
from aegis.rag import suchanpassung as anpassung
from aegis.rag import suchtraining as st
from aegis.rag.suchanpassung import Tuning

from .conftest import make_kb, make_user, wait_indexed

DIM, N, HUBS = 48, 70, 6
RNG = np.random.default_rng(7)
TOPICS = RNG.normal(size=(N, 16)) @ np.linalg.qr(RNG.normal(size=(DIM, 16)))[0].T
TOPICS /= np.linalg.norm(TOPICS, axis=1, keepdims=True)
LEAN = np.linalg.qr(np.vstack([TOPICS, RNG.normal(size=(1, DIM))]).T)[0][:, -1]
LEAN -= TOPICS.T @ np.linalg.lstsq(TOPICS.T, LEAN, rcond=None)[0]
LEAN /= np.linalg.norm(LEAN)
# pseudo words without a common stem, so that only the vectors can find anything
WORDS = ["".join(RNG.choice(list("bdfgklmnprstvw")) + RNG.choice(list("aou")) for _ in range(5)) for _ in range(4000)]


def passage(i: int) -> str:
    return f"Abschnitt{i:03d} " + " ".join(WORDS[i * 25:i * 25 + 25])


class Provider:
    """An embedding model with a fault that can be learned: every question leans towards the same few passages."""
    lean = 1.6

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            if found := re.search(r"Abschnitt(\d+)", text):
                i = int(found[1])
                out.append(TOPICS[i] + (1.3 * LEAN if i < HUBS else 0))
            else:
                out.append(TOPICS[int(re.search(r"frage(\d+)", text)[1])] + self.lean * LEAN)
        return [v.tolist() for v in out]


@pytest.fixture
def leaning(client, admin, core, monkeypatch):
    """A knowledge base whose questions are found badly, with the questions already stored."""
    core.set("embed_provider", "mistral")
    core.set("embed_model", "test-embed")
    monkeypatch.setattr(store_module, "get_provider", lambda *_a, **_k: Provider())
    kb = {"id": make_kb(client, name="Handbuch")}
    files = [("files", (f"d{i:03d}.txt", passage(i).encode(), "text/plain")) for i in range(N)]
    assert client.post(f"/api/kb/{kb['id']}/documents", files=files).status_code == 200
    wait_indexed(client, kb["id"])
    for row in core.kb.database(kb["id"]).q("SELECT id, doc_id, page, text FROM chunks"):
        i = int(re.search(r"Abschnitt(\d+)", row["text"])[1])
        st._store(core, kb["id"], row, [f"frage{i}"], "ki", None)
    return kb


def job(client, kb_id: str) -> dict:
    import time
    for _ in range(400):
        state = client.get(f"/api/kb/{kb_id}/quality/job").json()["job"]
        if not state["running"]:
            return state
        time.sleep(0.05)
    raise AssertionError("does not finish")


# --- The learned parts -------------------------------------------------------------------------------------------------
def test_adapter_removes_a_lean_it_has_only_seen_on_other_passages():
    passages = anpassung.norm(TOPICS + np.where(np.arange(N)[:, None] < HUBS, 1.3 * LEAN, 0)).astype(np.float32)
    questions = anpassung.norm(TOPICS + 1.6 * LEAN).astype(np.float32)
    seen, unseen = np.arange(0, N, 2), np.arange(1, N, 2)
    u, v = anpassung.train_adapter(questions[seen], seen, passages, 0.003)
    tuned = Tuning(("x", "y"), u, v)

    def first(q):
        return float((np.argmax(q @ passages.T, axis=1) == unseen).mean())

    assert first(questions[unseen]) < 0.5
    assert first(np.array([tuned.question(q) for q in questions[unseen]])) > 0.8
    assert anpassung.RANK >= u.shape[1]


def test_reranker_learns_which_feature_counts():
    rng = np.random.default_rng(1)
    groups = []
    for _ in range(40):
        f = rng.normal(size=(10, len(anpassung.FEATURES))).astype(np.float32)
        groups.append((f, np.arange(10) == int(f[:, 2].argmax())))  # the title decides
    w = anpassung.train_weights(groups)
    assert w[2] > 1 and w[2] == max(np.abs(w[2:]))
    assert np.allclose(anpassung.train_weights([]), anpassung.START)


def test_tuning_keeps_the_standing_next_to_other_databases_and_survives_storage():
    tuned = Tuning(("x", "y"), np.eye(8, 2, dtype=np.float32), np.eye(8, 2, dtype=np.float32), np.array([0, 0, 1, 0, 0, 0], np.float32))
    totals = np.array([3.0, 2.0, 1.0], np.float32)
    features = np.array([[0, 0, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0], [0, 0, 2, 0, 0, 0]], np.float32)
    new = tuned.resort(features, totals)
    assert list(np.argsort(-new)) == [2, 1, 0]
    assert new.mean() == pytest.approx(totals.mean(), abs=1e-5) and new.std() == pytest.approx(totals.std(), abs=1e-5)
    again = Tuning.load(tuned.engine, tuned.dump())
    q = np.ones(8, np.float32) / np.sqrt(8)
    assert np.allclose(again.question(q), tuned.question(q)) and np.allclose(again.weights, tuned.weights)
    other = np.ones(5, np.float32)
    assert again.question(other) is other  # vectors of another model stay untouched


def test_a_few_lucky_questions_are_not_enough():
    assert st.by_chance(3, 1) > st.MAX_CHANCE and st.by_chance(0, 0) == 1.0
    assert st.by_chance(4, 0) <= st.MAX_CHANCE and st.by_chance(12, 4) <= st.MAX_CHANCE


def test_first_own_questions_are_for_control_and_no_passage_is_on_both_sides(client, core, leaning):
    kb_id = leaning["id"]
    db = core.kb.database(kb_id)
    chunk = next(c for c in db.q("SELECT id, doc_id, page, text FROM chunks") if st._part(c["text"]) == "training")
    for n in range(st.MIN_TEST + 3):
        st.add(core, {"id": None}, kb_id, f"frage{chunk['doc_id'] - 1} eigene{WORDS[n]}", chunk["id"])
    own = [r["part"] for r in st.questions(core, kb_id) if r["origin"] == "hand"]
    assert own.count("test") == st.MIN_TEST and own.count("training") == 3
    client.post(f"/api/kb/{kb_id}/quality/train")
    left = sum(r["part"] == "training" for r in st.questions(core, kb_id)) - 4
    assert job(client, kb_id)["result"]["training"] == left  # its own three and the one of the model are left out


# --- Training through the interface ------------------------------------------------------------------------------------
def test_training_is_measured_kept_and_can_be_switched_off(client, core, leaning):
    kb_id = leaning["id"]
    before = client.get(f"/api/kb/{kb_id}/quality").json()
    assert before["counts"]["total"] == N and before["counts"]["test"] >= st.MIN_TEST
    assert client.post(f"/api/kb/{kb_id}/quality/train").status_code == 200
    state = job(client, kb_id)
    assert not state["error"], state
    report = state["result"]
    assert report["kept"] and report["after"]["recall_1"] > report["before"]["recall_1"] + 0.2, report
    data = client.get(f"/api/kb/{kb_id}/quality").json()
    assert data["tuning"]["active"] and data["tuning"]["fits"]

    test = [q["question"] for q in data["questions"] if q["part"] == "test"]

    def first(question: str) -> bool:
        hits = client.post("/api/kb/search", json={"query": question}).json()["hits"]
        return hits[0]["text"].startswith(f"Abschnitt{int(question[5:]):03d}")

    with_it = sum(map(first, test))
    assert client.put(f"/api/kb/{kb_id}/quality/tuning", json={"active": False}).json()["active"] == 0
    assert sum(map(first, test)) < with_it  # the normal search really uses it, and stops when switched off
    client.put(f"/api/kb/{kb_id}/quality/tuning", json={"active": True})
    assert sum(map(first, test)) == with_it

    core.db.x("UPDATE knowledge_bases SET embed_model = 'other' WHERE id = ?", (kb_id,))
    assert core.kb.tuning(core.kb.get(kb_id)) is None
    assert client.get(f"/api/kb/{kb_id}/quality").json()["tuning"]["fits"] is False
    client.put(f"/api/kb/{kb_id}/quality/tuning", json={"active": False})
    assert client.put(f"/api/kb/{kb_id}/quality/tuning", json={"active": True}).status_code == 422


def test_training_with_wrong_questions_stays_switched_off(client, core, leaning, monkeypatch):
    kb_id = leaning["id"]
    monkeypatch.setattr(Provider, "lean", 0.0)  # the search is good already, and all practice questions are nonsense
    db = core.kb.database(kb_id)
    rows = db.q("SELECT id, doc_id, passage FROM search_questions WHERE part = 'training' ORDER BY id")
    for row, wrong in zip(rows, rows[7:] + rows[:7]):
        db.x("UPDATE search_questions SET doc_id = ?, passage = ? WHERE id = ?", (wrong["doc_id"], wrong["passage"], row["id"]))
    client.post(f"/api/kb/{kb_id}/quality/train")
    report = job(client, kb_id)["result"]
    assert report["before"]["recall_1"] > 0.8 and not report["kept"], report
    assert core.kb.tuning(core.kb.get(kb_id)) is None


def test_measurement_names_the_questions_that_were_missed(client, leaning):
    kb_id = leaning["id"]
    client.post(f"/api/kb/{kb_id}/quality/measure")
    result = job(client, kb_id)["result"]
    data = client.get(f"/api/kb/{kb_id}/quality").json()
    assert data["measured"]["n"] == N and data["measured"]["recall_1"] == result["recall_1"] < 1
    assert set(data["measured"]["missing"]) <= {q["id"] for q in data["questions"]}


# --- Questions ---------------------------------------------------------------------------------------------------------
@pytest.fixture
def handbook(client, admin):
    kb = {"id": make_kb(client, name="Personal")}
    texts = {"Urlaub.txt": "Jeder hat 30 Tage Urlaub im Jahr. Der Antrag geht zwei Wochen vorher an die Teamleitung, "
                           "Resturlaub verfällt am 31. März des Folgejahres. Sonderurlaub gibt es für den eigenen Umzug.",
             "Parken.txt": "Die Tiefgarage hat zwölf Stellplätze. Wer parken möchte, trägt sein Kennzeichen am Empfang ein. "
                           "Besucher nutzen die Plätze links neben der Einfahrt, das Laden von E-Autos ist kostenlos."}
    client.post(f"/api/kb/{kb['id']}/documents", files=[("files", (n, t.encode(), "text/plain")) for n, t in texts.items()])
    wait_indexed(client, kb["id"])
    return kb


def test_own_question_counts_as_control_and_goes_with_its_document(client, core, handbook):
    url = f"/api/kb/{handbook['id']}/quality"
    hit = client.post("/api/kb/search", json={"query": "Urlaub Tage"}).json()["hits"][0]
    data = client.post(f"{url}/questions", json={"question": "Wie viel Urlaub habe ich?", "chunk_id": hit["chunk_id"]}).json()
    assert data["counts"] == {"total": 1, "test": 1, "hand": 1, "training": 0}
    again = client.post(f"{url}/questions", json={"question": "wie viel URLAUB habe ich", "chunk_id": hit["chunk_id"]})
    assert again.status_code == 422
    assert client.post(f"{url}/questions", json={"question": "Und nun?", "chunk_id": 9999}).status_code == 422
    # reading the document in again keeps the question and still recognises the passage
    client.post(f"/api/kb/{handbook['id']}/documents/{hit['doc_id']}/reindex")
    wait_indexed(client, handbook["id"])
    client.post(f"{url}/measure")
    assert job(client, handbook["id"])["result"]["recall_6"] == 1.0
    assert client.post(f"{url}/train").status_code == 422  # far too few
    client.delete(f"/api/kb/{handbook['id']}/documents/{hit['doc_id']}")
    assert client.get(url).json()["counts"]["total"] == 0


class Writer:
    seen: list[str] = []

    async def chat(self, model, messages, tools=None, on_text=None, temperature=0.7, **_):
        from aegis.llm import ChatResult
        Writer.seen.append(messages[-1]["content"])
        word = f"Stelle{len(Writer.seen)}"
        return ChatResult(text="Hier: " + json.dumps({"fragen": [f"{word} Frage {w}" for w in ("eins", "zwei", "drei")]}))


def test_model_writes_questions_for_both_parts(client, core, handbook, monkeypatch):
    async def options(_user):
        return [{"id": "mistral:big", "label": "Mistral: big", "local": False}, {"id": "ohne", "label": "–", "local": True},
                {"id": "ollama:qwen3-embedding:0.6b", "label": "–", "local": True}]
    monkeypatch.setattr(core.finetune, "teacher_options", options)
    monkeypatch.setattr("aegis.llm.get_provider", lambda *_: Writer())
    Writer.seen = []
    url = f"/api/kb/{handbook['id']}/quality"
    assert [w["id"] for w in client.get(url).json()["writers"]] == ["mistral:big"]  # no embedding model, no "without AI"
    assert client.post(f"{url}/generate", json={"count": 60}).status_code == 200
    assert job(client, handbook["id"])["result"] == {"added": 15, "failed": 0}
    data = client.get(url).json()
    parts: dict[str, set[str]] = {}
    for q in data["questions"]:
        parts.setdefault(q["passage"], set()).add(q["part"])
    assert len(parts) == 5 and all(len(p) == 1 for p in parts.values())  # questions about one passage never sit on both sides
    assert client.post(f"{url}/generate", json={"count": 10}).status_code == 422  # nothing left to ask about
    assert client.delete(f"{url}/questions").json()["counts"]["total"] == 0


def test_local_only_texts_are_never_shown_to_a_cloud_model(client, core, handbook, monkeypatch):
    async def options(_user):
        return [{"id": "mistral:big", "label": "Mistral: big", "local": False}]
    monkeypatch.setattr(core.finetune, "teacher_options", options)
    monkeypatch.setattr("aegis.llm.get_provider", lambda *_: Writer())
    Writer.seen = []
    core.db.x("UPDATE knowledge_bases SET indexing = 'lokal' WHERE id = ?", (handbook["id"],))
    url = f"/api/kb/{handbook['id']}/quality"
    assert client.get(url).json()["writers"] == []
    for body in ({"count": 10}, {"count": 10, "writer": "mistral:big"}):
        answer = client.post(f"{url}/generate", json=body)
        assert answer.status_code == 422 and "lokal" in answer.json()["detail"]
    assert Writer.seen == []


def test_only_administrators_and_the_chat_tool(client, core, handbook):
    data = {"name": "Mia", "email": "mia@firma.de", "password": "Sehr-Geheim-2026"}
    make_user(client, data)
    from .conftest import login_as
    assert login_as(client.app, data).get(f"/api/kb/{handbook['id']}/quality").status_code == 403
    tool = TOOLS_BY_NAME["search_quality"]
    boss = dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    out = asyncio.run(tool.handler(ToolContext(core, boss), database="Personal"))
    assert out["testfragen"]["total"] == 0 and out["link"].endswith("/suchqualitaet")
    assert "fehler" in asyncio.run(tool.handler(ToolContext(core, boss), database="Personal", action="messen"))
    assert not tool.available(ToolContext(core, {**boss, "role": "mitarbeiter"}))
