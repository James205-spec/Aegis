"""Schlanker Chat im Lokal-Modus (aegis/agent/lean.py): kurze Nachrichten ohne Werkzeuge und ohne Nachdenken,
Firmenwissen vorab aus dem Datenbank-Routing, Werkzeuge erst bei Bedarf über werkzeuge_laden."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent import lean
from aegis.agent.runner import create_conversation
from aegis.agent.tools import ToolContext, tools_for
from aegis.llm.ollama import OllamaChat, think_value
from aegis.localai.service import local_ai

from .conftest import ask, make_kb
from .ollama_fake import FakeOllama


@pytest.fixture
def fake():
    return FakeOllama({"qwen3:8b": 5.2, "llama3.2:3b": 2.0})


@pytest.fixture
def lokal(admin, core, fake, tmp_path, monkeypatch):
    from aegis.localai import hardware

    path = tmp_path / "hw.json"
    path.write_text(json.dumps({"chip": "M3 Pro", "ram_gb": 36.0, "bandwidth_gbs": 150.0, "apple_silicon": True}))
    monkeypatch.setenv("AEGIS_HARDWARE_FIXTURE", str(path))
    hardware._CACHE.clear()
    core.http_transport = fake.transport()
    local_ai(core).forget_nodes()
    assert admin.post("/api/lokal/modus", json={"mode": "lokal", "model": "qwen3:8b"}).status_code == 200
    return admin


def chats(fake) -> list[dict]:
    return [body for _, path, body in fake.requests if path == "/api/chat"]


def names(body: dict) -> set[str]:
    return {t["function"]["name"] for t in body.get("tools") or []}


# --- Art der Nachricht und Nachdenken ---------------------------------------------------------------------------
def test_short_messages_are_recognised():
    for text in ("Hallo", "Hallo Ægis!", "Guten Morgen, wie geht's dir?", "Danke dir!", "Moin", "Super, danke",
                 "Wie geht es dir?", "Tschüss, bis später"):
        assert lean.classify(text, []) == "kurz", text
    for text in ("Hallo, kannst du mir helfen?", "Lege eine Aufgabe an", "Wie lange ist die Probezeit?",
                 "Hallo, prüf bitte die Firma Polarstern", "Danke, und jetzt 3 Punkte dazu"):
        assert lean.classify(text, []) == "normal", text
    asked = [{"role": "user", "content": "Lade qwen3:8b"},
             {"role": "assistant", "content": "Soll ich qwen3:8b (5.2 GB) herunterladen?"}]
    assert lean.classify("Ja", asked) == "normal"  # Zustimmung zu einer Rückfrage braucht die Werkzeuge
    assert lean.classify("Danke", asked) == "kurz"
    assert lean.classify("Hallo", [], channel="auftrag") == "normal"
    assert lean.classify("Hallo", [], attachments=True) == "normal"


def test_thinking_only_when_it_helps(core):
    assert lean.wants_thinking(core, "Hallo", "kurz") is False
    assert lean.wants_thinking(core, "Wie spät ist es in Tokio?", "normal") is False
    assert lean.wants_thinking(core, "Warum ist der Umsatz gesunken? Vergleiche die Quartale.", "normal") is True
    core.set("local_think", "aus")
    assert lean.wants_thinking(core, "Warum ist das so?", "normal") is False
    core.set("local_think", "an")
    assert lean.wants_thinking(core, "Wie spät ist es?", "normal") is True
    assert lean.wants_thinking(core, "Hallo", "kurz") is False  # ein Gruß braucht nie eine Denkphase
    assert lean.think_flag("llama3.2:3b", False) is None  # Modell ohne Denkmodus: Feld weglassen
    assert lean.think_flag("qwen3:8b", False) is False and lean.think_flag("mein-eigenes:latest", True) is True
    assert think_value("gpt-oss:20b", False) == "low" and think_value("qwen3:8b", True) is True
    assert think_value("qwen3:8b", None) is None


def test_model_without_thinking_retries_without_the_field(fake):
    fake.no_think = {"llama3.2:3b"}
    chat = OllamaChat("http://127.0.0.1:11434", transport=fake.transport(), think=True)
    result = asyncio.run(chat.chat("llama3.2:3b", [{"role": "user", "content": "Warum?"}]))
    assert result.text and fake.thinks == [None]
    assert [b.get("think") for b in chats(fake)] == [True, None]
    assert all(b["keep_alive"] == "30m" for b in chats(fake))


# --- „Hallo“: ein kleiner Aufruf ---------------------------------------------------------------------------------
def test_hello_is_one_small_call_without_tools_and_thinking(lokal, core, fake):
    make_kb(lokal)
    message, events = ask(lokal, "Hallo")
    assert message["content"].startswith("Hallo Ada!")
    [body] = chats(fake)
    assert not body.get("tools") and body["think"] is False and body["keep_alive"] == -1  # bleibt geladen („immer“)
    system = body["messages"][0]["content"]
    assert len(system) < 900 and "Antworte kurz" in system and "## Datenbank-Auswahl" not in system
    meta = message["meta"]
    assert meta["lean"]["kind"] == "kurz" and meta["lean"]["tools"] == 0 and meta["usage"]["calls"] == 1
    assert meta["breakdown"]["tools"] <= 1 and meta["breakdown"]["system"] < 250
    start = next(e for e in events if e["type"] == "start")
    assert start["lean"]["kind"] == "kurz"


def test_cloud_mode_keeps_the_full_agent(admin, core):
    message, _ = ask(admin, "Hallo")
    assert "lean" not in message["meta"] and message["meta"]["breakdown"]["tools"] > 3000


# --- Firmenwissen vorab ---------------------------------------------------------------------------------------
def test_knowledge_is_prefetched_without_extra_model_call(lokal, core, fake):
    make_kb(lokal)
    message, events = ask(lokal, "Wie viele Tage Urlaub gibt es pro Jahr?")
    [body] = chats(fake)  # ein einziger Modellaufruf statt Suche + Antwort
    system = body["messages"][0]["content"]
    assert "## Gefundene Stellen im Firmenwissen" in system and "30 Tage Urlaub" in system
    assert "[1] Mitarbeiterhandbuch.pdf" in system
    assert "[1]" in message["content"] and message["meta"]["sources"][0]["cited"]
    step = next(e for e in events if e["type"] == "step")
    assert step["name"] == "search_knowledge" and step["prefetch"] and step["label"].startswith("Firmenwissen vorab")
    meta = message["meta"]
    assert meta["lean"]["prefetch"] >= 1 and meta["breakdown"]["knowledge"] > 0
    assert names(body) >= {"search_knowledge", "werkzeuge_laden"} and len(names(body)) <= 4
    assert body["think"] is False


def test_no_prefetch_for_tasks_or_without_databases(lokal, core, fake):
    message, _ = ask(lokal, "Wie viele Tage Urlaub gibt es pro Jahr?")  # noch keine Datenbank
    assert message["meta"]["lean"]["prefetch"] == 0
    assert "search_knowledge" not in names(chats(fake)[0])  # ohne Datenbank keine Wissenssuche
    make_kb(lokal)
    fake.requests.clear()
    ask(lokal, "Lege eine Aufgabe an: Urlaubsantrag einreichen")
    assert "## Gefundene Stellen" not in chats(fake)[0]["messages"][0]["content"]
    assert lean.wants_knowledge("Was steht im Handbuch zur Reisekostenpauschale?")
    assert not lean.wants_knowledge("Prüf bitte die Firma Polarstern?")


# --- Werkzeuge erst bei Bedarf ----------------------------------------------------------------------------------
def test_model_loads_missing_tools_itself(lokal, core, fake):
    message, events = ask(lokal, "Mach mir eine Grafik zum Umsatz: Januar 120, Februar 150, März 170")
    first, second, *_ = chats(fake)
    assert "create_chart" not in names(first) and "werkzeuge_laden" in names(first)
    loader = next(t["function"] for t in first["tools"] if t["function"]["name"] == "werkzeuge_laden")
    assert "Büro (" in loader["description"] and "OSINT (" in loader["description"]
    assert "create_chart" in names(second) and "Büro" not in json.dumps(
        next(t for t in second["tools"] if t["function"]["name"] == "werkzeuge_laden"), ensure_ascii=False)
    steps = [e for e in events if e["type"] == "step"]
    assert [s["name"] for s in steps] == ["werkzeuge_laden", "create_chart"]
    done = next(e for e in events if e["type"] == "step_done")
    assert done["result"] == "Geladen: Büro"
    assert message["meta"]["lean"]["loaded"] == ["Büro"] and message["meta"]["charts"]


def test_loaded_area_brings_its_rules_into_the_prompt(lokal, core, fake):
    fake.script = [{"tool": "werkzeuge_laden", "args": {"bereiche": ["osint"]}}, {"text": "Gern – welche Firma?"}]
    message, _ = ask(lokal, "Kannst du mir bei einer Sache helfen?")
    first, second = chats(fake)
    assert "osint_person" not in names(first) and "Personen prüfst du nur mit osint_person" not in \
        first["messages"][0]["content"]
    assert {"osint_person", "osint_company", "osint_dossier_add"} <= names(second)
    assert "Personen prüfst du nur mit osint_person" in second["messages"][0]["content"]  # OSINT-Rechtsrahmen
    assert message["meta"]["lean"]["loaded"] == ["OSINT"]


def test_load_tool_errors_and_unknown_tools(lokal, core, fake):
    fake.script = [{"tool": "werkzeuge_laden", "args": {}}, {"tool": "osint_company", "args": {"name": "X"}},
                   {"text": "Ok."}]
    message, events = ask(lokal, "Kannst du etwas für mich erledigen?")
    results = [e for e in events if e["type"] == "step_done"]
    assert not results[0]["ok"] and "Bereich" in results[0]["result"]
    assert not results[1]["ok"] and "nicht verfügbar" in results[1]["result"]  # nicht geladen = nicht nutzbar


def test_big_areas_are_narrowed_per_tool(lokal, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    every = tools_for(ToolContext(core=core, user=user))
    firm = {t.name for t in lean.lean_tools(every, "Prüf bitte die Firma Polarstern")}
    assert "osint_company" in firm and "osint_dossier_add" not in firm and "deep_research" not in firm
    assert "osint_dossier_create" in {t.name for t in lean.lean_tools(every, "Leg eine Akte zu Polarstern an")}
    assert "deep_research" in {t.name for t in lean.lean_tools(every, "Starte eine Tiefenrecherche zur Firma")}
    assert "osint_company" not in {t.name for t in lean.lean_tools(every, "Lege eine Aufgabe an: Angebot prüfen")}
    assert "finetune_train" in {t.name for t in lean.lean_tools(every, "Trainiere ein Modell mit LoRA")}
    assert lean.skill_hit("Schreib eine E-Mail an Herrn Kurz", [{"slug": "email"}])
    assert not lean.skill_hit("Hallo", [{"slug": "email"}])


def test_dossier_and_contact_conversations_keep_their_tools(lokal, core, fake):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    core.db.x("UPDATE conversations SET dossier_id = ? WHERE id = ?", ("akte1", conv["id"]))
    assert lean.forced_categories(core, conv["id"], None) == {"OSINT"}
    ask(lokal, "Was wissen wir bisher?", conversation=conv["id"])
    assert "osint_dossier_add" in names(chats(fake)[0])


def test_think_setting_via_api_and_status(lokal, core):
    assert lokal.get("/api/lokal").json()["settings"]["think"] == "auto"
    assert lokal.post("/api/lokal/einstellungen", json={"think": "aus"}).status_code == 200
    assert core.get("local_think") == "aus"
    assert lokal.post("/api/lokal/einstellungen", json={"think": "vielleicht"}).status_code == 422
    from aegis.agent.tools import TOOLS_BY_NAME

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    status = asyncio.run(TOOLS_BY_NAME["local_ai_status"].handler(ToolContext(core=core, user=user)))
    assert status["nachdenken"] == "aus"


def test_thinking_question_sends_think_true(lokal, core, fake):
    ask(lokal, "Warum sollten wir lokal rechnen? Wäge die Vor- und Nachteile ab.")
    assert chats(fake)[0]["think"] is True
    core.set("local_model", "llama3.2:3b")
    fake.requests.clear()
    ask(lokal, "Warum sollten wir lokal rechnen?")
    assert "think" not in chats(fake)[0]  # Modell ohne Denkmodus: Feld weglassen
