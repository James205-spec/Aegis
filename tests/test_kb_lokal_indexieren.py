"""Wissensdatenbanken lokal oder per API indexieren (2026-11-28).

„Außerdem muss bitte auswählbar sein bei den Datenbanken, ob sie lokal indexiert werden oder ob eine API okay ist.
Die Qwen-Modelle müssten das doch können oder?“ – „Dann schlag mir auch das lokale Qwen-Embedding-Modell vor.“
"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.llm import chat_models
from aegis.localai import catalog
from aegis.localai.service import local_ai
from aegis.rag import privacy
from aegis.rag import routing as kb_routing
from aegis.rag.store import CLOUD_GUARD

from .conftest import ask, make_scanned_pdf, wait_indexed
from .ollama_fake import FakeOllama
from .test_localai import mac_hw  # noqa: F401 – Fixture

EMBED = "qwen3-embedding:0.6b"
SECRET = "Der Tresorcode im Lager lautet 4711-Kranich."
GB = 1024 ** 3


def _sse(chunks: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


class FakeMistral:
    """Nachgestellte Mistral-API: merkt sich alles, was hinausgeht."""

    def __init__(self, search: str = ""):
        self.requests: list[tuple[str, dict]] = []
        self.search = search  # erste Chat-Antwort ruft search_knowledge mit diesem Suchtext auf

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}") if request.content else {}
        self.requests.append((request.url.path, body))
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"embedding": [0.1] * 8} for _ in body.get("input", [])]})
        if request.url.path.endswith("/ocr"):
            return httpx.Response(200, json={"pages": [{"markdown": "OCR"}]})
        chats = [r for r in self.requests if r[0].endswith("/chat/completions")]
        if self.search and len(chats) == 1:
            return _sse([{"choices": [{"delta": {"tool_calls": [{"id": "Ab3dE9xYz", "function": {
                "name": "search_knowledge", "arguments": json.dumps({"query": self.search})}}]},
                "finish_reason": "tool_calls"}]}])
        return _sse([{"choices": [{"delta": {"content": "Antwort aus der Cloud."}}],
                      "usage": {"prompt_tokens": 10, "completion_tokens": 4}}])

    def sent(self) -> str:
        return json.dumps(self.requests, ensure_ascii=False)


@pytest.fixture
def fake():
    return FakeOllama({"llama3.2:3b": 2.0, EMBED: 0.64})


@pytest.fixture
def mistral():
    return FakeMistral()


@pytest.fixture
def setup(admin, core, fake, mistral, mac_hw):
    fake.web = mistral
    core.http_transport = fake.transport()
    local_ai(core).forget_nodes()
    # Cloud ist eingerichtet und Standard: Mistral für Chat und Embeddings
    admin.put("/api/settings", json={"mistral_api_key": "mistral-test-key", "llm_provider": "mistral",
                                     "llm_model": "mistral-large-latest", "embed_provider": "mistral",
                                     "embed_model": "mistral-embed"})
    mistral.requests.clear()  # Speichern prüft neue Modellkennungen bei Mistral (/v1/models) – gehört nicht zum Indexieren
    return admin


def local_kb(client, name: str = "Lager", text: str = SECRET, model: str = EMBED) -> str:
    response = client.post("/api/kb", json={"name": name, "description": "Interna", "indexing": "lokal",
                                            "embed_model": model})
    assert response.status_code == 200, response.text
    kb_id = response.json()["id"]
    assert response.json()["indexing"] == "lokal" and response.json()["embed_provider"] == "ollama"
    upload = client.post(f"/api/kb/{kb_id}/documents", files=[("files", ("Lager.txt", text.encode()))])
    assert upload.status_code == 200, upload.text
    return kb_id


def mistral_saw(mistral: FakeMistral, text: str) -> bool:
    return text in mistral.sent()


# --- 1. Vorschlag: Qwen3-Embedding ---------------------------------------------------------------------------------
def test_qwen3_embedding_is_suggested_per_hardware():
    pi = {"ram_gb": 8, "board": "Raspberry Pi 5", "bandwidth_gbs": 17}
    mac = {"ram_gb": 36, "apple_silicon": True, "chip": "M3 Pro"}
    pc_small = {"ram_gb": 16, "vram_gb": 0}
    assert catalog.recommend_embedding(pi)["tag"] == "qwen3-embedding:0.6b"
    assert catalog.recommend_embedding(mac)["tag"] == "qwen3-embedding:4b"
    assert catalog.recommend_embedding(pc_small)["tag"] == "qwen3-embedding:0.6b"
    assert catalog.recommend_embedding(None)["tag"] == catalog.DEFAULT_EMBEDDING
    assert all(catalog.is_embedding(m.tag) for m in catalog.EMBEDDINGS)
    assert not catalog.is_embedding("qwen3:8b") and catalog.is_embedding("bge-m3")
    assert [m.tag for m in catalog.EMBEDDINGS][:3] == ["qwen3-embedding:0.6b", "qwen3-embedding:4b", "qwen3-embedding:8b"]


def test_embedding_overview_and_lokal_page_suggest_and_hide_from_chat(setup, core):
    overview = setup.get("/api/kb/embeddings").json()
    assert overview["recommended"]["tag"] == "qwen3-embedding:4b"  # Mac mit 36 GB
    assert overview["recommended"]["why"] and overview["chosen"] == EMBED and overview["chosen_installed"]
    assert {m["name"] for m in overview["installed"]} == {EMBED}
    page = setup.get("/api/lokal").json()
    assert page["embed_recommended"]["hier"] == "qwen3-embedding:4b"
    assert {m["tag"] for m in page["embeddings"]} >= {"qwen3-embedding:0.6b", "qwen3-embedding:4b"}
    item = next(m for m in page["installed"] if m["name"] == EMBED)
    assert item["embedding"] is True and item["label"] == "Qwen3-Embedding 0.6B"
    assert EMBED not in {m["model"] for m in chat_models(core)}  # zum Chatten nicht wählbar


# --- 2. Lokal indexieren: nichts geht hinaus ------------------------------------------------------------------------
def test_local_kb_indexes_with_ollama_and_never_calls_the_api(setup, core, fake, mistral):
    kb_id = local_kb(setup)
    docs = wait_indexed(setup, kb_id)
    assert docs[0]["status"] == "indexiert", docs
    assert any(e["model"] == EMBED and SECRET in e["texts"][0] for e in fake.embeds)
    assert not mistral.requests  # weder Embeddings noch sonst etwas an Mistral
    # Suche: auch die Frage wird lokal in einen Vektor verwandelt
    found = setup.post("/api/kb/search", json={"query": "Tresorcode Lager", "kb_ids": [kb_id]}).json()
    assert found["hits"] and found["hits"][0]["score"] is not None
    assert fake.embeds[-1]["texts"][0].endswith("Query:Tresorcode Lager") and not mistral.requests


def test_api_kb_still_uses_the_cloud(setup, core, mistral):
    kb_id = setup.post("/api/kb", json={"name": "Handbuch"}).json()["id"]
    assert setup.get(f"/api/kb/{kb_id}/documents").json()["kb"]["indexing"] == "api"
    setup.post(f"/api/kb/{kb_id}/documents", files=[("files", ("Regeln.txt", "Urlaub: 30 Tage.".encode()))])
    wait_indexed(setup, kb_id)
    assert any(path.endswith("/embeddings") for path, _ in mistral.requests)


def test_scanned_page_in_local_kb_never_goes_to_mistral_ocr(setup, core, mistral):
    kb_id = setup.post("/api/kb", json={"name": "Scans", "indexing": "lokal", "embed_model": EMBED}).json()["id"]
    setup.post(f"/api/kb/{kb_id}/documents", files=[("files", ("scan.pdf", make_scanned_pdf()))])
    wait_indexed(setup, kb_id)
    assert not any("/ocr" in path for path, _ in mistral.requests)


def test_missing_embedding_model_waits_and_resumes_after_download(setup, core, fake):
    fake.models.pop(EMBED)
    local_ai(core).forget_nodes()
    kb_id = local_kb(setup)
    deadline = time.time() + 10
    while time.time() < deadline:
        doc = setup.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
        if doc["status"] == "wartet" and doc["error"]:
            break
        time.sleep(0.05)
    assert doc["status"] == "wartet" and "Embedding-Modell" in doc["error"] and "Qwen3-Embedding" in doc["error"]
    # Vorschlag laden → wartende Dokumente laufen von selbst weiter
    assert setup.post("/api/lokal/download", json={"node": "hier", "model": EMBED}).status_code == 200
    docs = wait_indexed(setup, kb_id)
    assert docs[0]["status"] == "indexiert"


# --- 3. Umstellen = neu indexieren -----------------------------------------------------------------------------------
def test_switching_api_to_local_and_back_reindexes(setup, core, fake, mistral):
    kb_id = setup.post("/api/kb", json={"name": "Handbuch", "indexing": "api"}).json()["id"]
    setup.post(f"/api/kb/{kb_id}/documents", files=[("files", ("Regeln.txt", "Urlaub: 30 Tage im Jahr.".encode()))])
    wait_indexed(setup, kb_id)
    before = len(fake.embeds)
    result = setup.put(f"/api/kb/{kb_id}/indexierung", json={"indexing": "lokal", "embed_model": EMBED}).json()
    assert result["changed"] and result["reindexing"] == 1
    assert result["kb"]["indexing"] == "lokal" and result["kb"]["embed_model"] == EMBED
    docs = wait_indexed(setup, kb_id)
    assert docs[0]["status"] == "indexiert" and len(fake.embeds) > before
    # Gleiche Einstellung noch einmal: nichts neu einlesen
    again = setup.put(f"/api/kb/{kb_id}/indexierung", json={"indexing": "lokal"}).json()
    assert again["changed"] is False and again["reindexing"] == 0
    # „Neu indexieren“ behält das lokale Modell (früher: zurück auf den Embedding-Anbieter der Einstellungen)
    setup.post(f"/api/kb/{kb_id}/reindex")
    assert core.kb.get(kb_id)["embed_model"] == EMBED
    wait_indexed(setup, kb_id)
    calls = len([p for p, _ in mistral.requests if p.endswith("/embeddings")])
    back = setup.put(f"/api/kb/{kb_id}/indexierung", json={"indexing": "api"}).json()
    assert back["kb"]["embed_model"] == "mistral-embed" and back["reindexing"] == 1
    wait_indexed(setup, kb_id)
    assert len([p for p, _ in mistral.requests if p.endswith("/embeddings")]) > calls
    assert setup.put(f"/api/kb/{kb_id}/indexierung", json={"indexing": "irgendwo"}).status_code == 422


def test_existing_setup_unchanged_and_hash_only_on_request(core):
    """Wer bisher die einfachen Offline-Vektoren nutzt, behält „über die API“ (= der eingestellte Anbieter) – „nur
    lokal“ ist eine bewusste Wahl. Die Offline-Vektoren gibt es dafür nur ausdrücklich (hash-384)."""
    core.set("embed_provider", "lokal")
    core.set("embed_model", "hash-384")
    assert core.kb.create("Offline", "", ["admin"], None)["indexing"] == "api"
    kb = core.kb.create("Offline lokal", "", ["admin"], None, indexing="lokal", embed_model="hash-384")
    assert kb["indexing"] == "lokal" and kb["embed_provider"] == "lokal" and kb["embed_model"] == "hash-384"
    assert core.kb.create("Qwen", "", ["admin"], None, indexing="lokal")["embed_model"] == "qwen3-embedding:0.6b"


# --- 4. Chat: „nur lokal“ bleibt lokal ------------------------------------------------------------------------------
def remember_local_model(client) -> None:
    """Lokales Chat-Modell wählen und zurück in den API-Modus (das Modell bleibt gemerkt)."""
    assert client.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"}).status_code == 200
    assert client.post("/api/lokal/modus", json={"mode": "standard"}).status_code == 200


def test_question_about_local_kb_is_answered_by_the_local_model(setup, core, fake, mistral):
    kb_id = local_kb(setup)
    wait_indexed(setup, kb_id)
    remember_local_model(setup)
    message, events = ask(setup, "Was steht im Lager zum Tresorcode?")
    meta = message["meta"]
    assert meta["provider"] == "ollama" and meta["model"] == "llama3.2:3b"
    assert meta["kb_privacy"]["switched"] is True and meta["kb_privacy"]["kbs"] == ["Lager"]
    start = next(e for e in events if e["type"] == "start")
    assert start["provider"] == "ollama" and start["kb_privacy"]["switched"]
    assert "4711" in message["content"]
    assert not any(p.endswith("/chat/completions") for p, _ in mistral.requests)
    assert not mistral_saw(mistral, "4711")


def test_general_local_kb_is_found_by_local_presearch(setup, core, fake, mistral):
    kb_id = local_kb(setup, name="Interna")
    wait_indexed(setup, kb_id)
    remember_local_model(setup)
    question = "Wie lautet der Tresorcode?"
    route = kb_routing.route(core, _admin(core), question)
    assert not any(u.get("focus") for u in route.used)  # nichts erkannt – allgemeine Datenbank
    decision = asyncio.run(privacy.decide(core, _admin(core), question, route))
    assert decision.switch and "passende Stellen" in decision.reason


def _admin(core) -> dict:
    return core.db.one("SELECT * FROM users WHERE role = 'admin'")


def test_unrelated_question_stays_in_cloud_and_hides_local_kb(setup, core, fake, mistral):
    kb_id = local_kb(setup, name="Interna")
    wait_indexed(setup, kb_id)
    remember_local_model(setup)
    mistral.search = "Tresorcode"  # die Cloud versucht trotzdem, in der lokalen Datenbank zu suchen
    message, _ = ask(setup, "Schreib mir einen kurzen Gruß an das Team zum Wochenende.")
    meta = message["meta"]
    assert meta["provider"] == "mistral"
    assert meta["kb_privacy"]["switched"] is False and meta["kb_privacy"]["hidden"] == ["Interna"]
    assert any(e["name"] == "Interna" and "nur lokal" in e["why"] for e in meta["route"]["excluded"])
    assert not mistral_saw(mistral, "4711")  # weder im Systemprompt noch im Suchergebnis
    tool_result = [m for _, body in mistral.requests for m in body.get("messages", []) if m.get("role") == "tool"]
    assert tool_result and "4711" not in tool_result[0]["content"]


def test_hide_setting_and_no_local_model_keep_cloud_out(setup, core, fake, mistral):
    kb_id = local_kb(setup)
    wait_indexed(setup, kb_id)
    # kein lokales Chat-Modell: die Cloud antwortet, sieht die Datenbank aber nicht – mit Hinweis
    fake.models.pop("llama3.2:3b")
    local_ai(core).forget_nodes()
    local_ai(core)._known = set()  # noqa: SLF001
    message, _ = ask(setup, "Was steht im Lager zum Tresorcode?")
    assert message["meta"]["provider"] == "mistral"
    assert "nur lokal" in message["meta"]["kb_privacy"]["hint"] and not mistral_saw(mistral, "4711")
    # „ausblenden“: selbst mit lokalem Modell bleibt die Antwort bei der API, ohne die Datenbank
    fake.models["llama3.2:3b"] = 2 * GB
    remember_local_model(setup)
    setup.put("/api/settings", json={"local_kb_chat": "ausblenden"})
    message, _ = ask(setup, "Was steht im Lager zum Tresorcode?")
    assert message["meta"]["provider"] == "mistral" and not mistral_saw(mistral, "4711")


def test_guard_blocks_reading_tools(setup, core):
    kb_id = local_kb(setup)
    wait_indexed(setup, kb_id)
    user = _admin(core)
    ctx = ToolContext(core=core, user=user, channel="web")
    doc_id = core.kb.documents(kb_id)[0]["id"]
    token = CLOUD_GUARD.set(True)
    try:
        listed = asyncio.run(TOOLS_BY_NAME["list_knowledge_bases"].handler(ctx))
        entry = next(k for k in listed["wissensdatenbanken"] if k["name"] == "Lager")
        assert entry["nur_lokal"] and "dokumente" not in entry
        read = asyncio.run(TOOLS_BY_NAME["read_document"].handler(ctx, document="Lager.txt"))
        assert "fehler" in read
        assert core.kb.chunks(kb_id, doc_id) == [] and core.kb.file(kb_id, doc_id) is None
        assert core.kb.find_documents(user, "Lager") == []
    finally:
        CLOUD_GUARD.reset(token)
    assert core.kb.chunks(kb_id, doc_id) and core.kb.file(kb_id, doc_id)  # ohne API-Antwort ganz normal


# --- 5. Im Chat einstellbar ------------------------------------------------------------------------------------------
def test_chat_tool_switches_indexing(setup, core):
    kb_id = setup.post("/api/kb", json={"name": "Verträge", "indexing": "api"}).json()["id"]
    ctx = ToolContext(core=core, user=_admin(core), channel="web")
    out = asyncio.run(TOOLS_BY_NAME["knowledge_base_settings"].handler(
        ctx, database="Verträge", indexing="lokal", embed_model=EMBED))
    assert out["indexierung"] == "Nur lokal" and out["embedding_modell"] == EMBED
    assert core.kb.get(kb_id)["indexing"] == "lokal"
    bad = asyncio.run(TOOLS_BY_NAME["knowledge_base_settings"].handler(
        ctx, database="Verträge", indexing="cloud"))
    assert "fehler" in bad
    schema = TOOLS_BY_NAME["knowledge_base_settings"].schema()
    assert "indexing" in json.dumps(schema)


def test_cloud_detection():
    class Core:
        def get(self, key):
            return {"custom_base_url": "http://192.168.1.5:11434/v1"}.get(key, "")

    assert privacy.cloud(Core(), "mistral") and privacy.cloud(Core(), "anthropic")
    assert not privacy.cloud(Core(), "ollama") and not privacy.cloud(Core(), "demo")
    assert not privacy.cloud(Core(), "custom")  # eigener Endpunkt im eigenen Netz


def test_cloud_detection_custom_in_internet():
    class Core:
        def get(self, key):
            return {"custom_base_url": "https://api.together.xyz/v1"}.get(key, "")

    assert privacy.cloud(Core(), "custom")


def test_migration_keeps_existing_databases_as_they_were(core):
    core.db.x("ALTER TABLE knowledge_bases DROP COLUMN indexing")
    for kb_id, provider in (("alt1", "lokal"), ("alt2", "mistral")):
        core.db.x("INSERT INTO knowledge_bases(id, name, embed_provider, embed_model, created_at) VALUES(?,?,?,?,0)",
                  (kb_id, kb_id, provider, "x"))
    core._migrate()  # noqa: SLF001 – wie beim Start nach dem Update
    assert core.kb.get("alt1")["indexing"] == "api" and core.kb.get("alt2")["indexing"] == "api"


def test_mac_answers_embed_jobs_from_the_pi(setup, core, fake):
    """Der Pi lässt die Vektoren vom Mac/PC rechnen: Auftrag „embed“ über die Weiterleitung (relay)."""
    worker = local_ai(core).worker
    sent: list[dict] = []

    async def capture(base, headers, job_id, body):
        sent.append(body)

    worker._send = capture  # noqa: SLF001
    asyncio.run(worker.run_job("http://pi", {}, {"id": "j1", "kind": "embed", "model": EMBED,
                                                 "texts": ["Tresorcode", "Urlaub"]}))
    assert sent[-1]["done"] and len(sent[-1]["result"]["vectors"]) == 2
    assert fake.embeds[-1]["texts"] == ["Tresorcode", "Urlaub"]
