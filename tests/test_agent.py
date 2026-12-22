"""Agent: Chat-Ablauf, Quellenangaben, Tools, Anbieter (Mistral-API nachgestellt)."""
from __future__ import annotations

import json

import httpx

from .conftest import EMPLOYEE, MANAGER, ask, login_as, make_kb, make_user


def _sse(chunks: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def test_answer_from_knowledge_always_carries_sources_with_links(admin):
    kb_id = make_kb(admin)
    message, events = ask(admin, "Wie viele Tage Urlaub stehen mir zu?")
    assert "30 Tage Urlaub" in message["content"]
    assert "[1]" in message["content"]

    sources = message["meta"]["sources"]
    assert sources, "Antworten aus dem Firmenwissen brauchen Quellen"
    first = sources[0]
    assert first["n"] == 1 and first["cited"] is True
    assert first["title"] == "Mitarbeiterhandbuch.pdf" and first["page"] == 2 and first["kb_name"] == "Handbuch"
    assert first["url"].startswith(f"/#/quelle/{kb_id}/{first['doc_id']}?seite=2")
    assert "30 Tage Urlaub" in first["excerpt"]
    # Der Link führt zu einer abrufbaren Quelle
    assert admin.get(f"/api/kb/{kb_id}/documents/{first['doc_id']}", params={"page": 2}).status_code == 200

    types = [e["type"] for e in events]
    assert types[0] == "start" and types[-1] == "done"
    assert "step" in types and "step_done" in types and "delta" in types
    step = next(e for e in events if e["type"] == "step")
    assert step["name"] == "search_knowledge" and step["label"] == "Wissenssuche"


def test_context_details_are_reported(admin):
    make_kb(admin)
    message, events = ask(admin, "Wie hoch ist die Verpflegungspauschale?")
    meta = message["meta"]
    assert meta["provider"] == "demo" and meta["context_window"] == 128000
    breakdown = meta["breakdown"]
    assert breakdown["system"] > 100 and breakdown["tools"] > 100 and breakdown["knowledge"] > 0
    assert breakdown["user"] > 0 and breakdown["answer"] > 0
    assert meta["usage"]["calls"] == 2 and meta["usage"]["prompt_tokens"] > 0
    assert 0 < meta["context_used"] < meta["context_window"]
    assert meta["steps"][0]["kind"] == "tool" and meta["steps"][0]["ok"] is True and "Treffer" in meta["steps"][0]["result"]
    assert meta["knowledge_bases"] == ["Handbuch"]
    start = events[0]
    assert start["context_window"] == 128000 and start["breakdown"]["system"] > 0


def test_messages_are_persisted_with_title_and_history(admin):
    make_kb(admin)
    conv = admin.post("/api/conversations").json()["id"]
    ask(admin, "Wie viele Tage Urlaub stehen mir zu?", conversation=conv)
    _, events = ask(admin, "Und wie hoch ist die Verpflegungspauschale?", conversation=conv)
    assert events[0]["history_messages"] == 2
    data = admin.get(f"/api/conversations/{conv}").json()
    assert [m["role"] for m in data["messages"]] == ["user", "assistant", "user", "assistant"]
    assert data["conversation"]["title"] == "Wie viele Tage Urlaub stehen mir zu?"
    assert admin.get("/api/conversations").json()[0]["message_count"] == 4


def test_nothing_found_is_said_openly(admin):
    make_kb(admin)
    message, _ = ask(admin, "Quantenchromodynamik Gluonen Farbladung")
    assert "nichts gefunden" in message["content"]
    assert message["meta"]["sources"] == []


def test_agent_respects_knowledge_base_permissions(admin):
    make_kb(admin, "Führung", roles=["manager"],
            files={"gehalt.txt": "Die Gehaltsbänder der Stufe 3 liegen bei 60000 Euro.".encode()})
    make_user(admin, EMPLOYEE)
    make_user(admin, MANAGER, "manager")
    manager_msg, _ = ask(login_as(admin.app, MANAGER), "Wo liegen die Gehaltsbänder der Stufe 3?")
    assert "60000" in manager_msg["content"] and manager_msg["meta"]["sources"]
    employee_msg, _ = ask(login_as(admin.app, EMPLOYEE), "Wo liegen die Gehaltsbänder der Stufe 3?")
    assert "60000" not in json.dumps(employee_msg, ensure_ascii=False)
    assert employee_msg["meta"]["sources"] == []


def test_agent_creates_todo_through_chat(admin):
    message, _ = ask(admin, "Erstelle eine Aufgabe: Angebot für Kunde Müller schreiben")
    assert message["meta"]["steps"][0]["name"] == "create_todo"
    todos = admin.get("/api/todos").json()
    assert [t["title"] for t in todos] == ["Angebot für Kunde Müller schreiben"]
    assert "Angebot für Kunde Müller schreiben" in message["content"]


def test_conversations_are_private(admin):
    make_user(admin, EMPLOYEE)
    conv = admin.post("/api/conversations").json()["id"]
    other = login_as(admin.app, EMPLOYEE)
    assert other.get(f"/api/conversations/{conv}").status_code == 404
    assert other.post(f"/api/conversations/{conv}/messages", json={"text": "Hallo"}).status_code == 404
    assert other.delete(f"/api/conversations/{conv}").status_code == 404
    assert other.get("/api/conversations").json() == []


def test_chat_attachment_is_read_and_passed_to_the_model(admin):
    upload = admin.post("/api/attachments", files={"file": ("brief.txt", "Sehr geehrte Frau Sommer".encode())})
    assert upload.status_code == 200 and upload.json()["chars"] > 10
    message, _ = ask(admin, "Hallo", attachment_ids=[upload.json()["id"]])
    conv_id = admin.get("/api/conversations").json()[0]["id"]
    first = admin.get(f"/api/conversations/{conv_id}").json()["messages"][0]
    assert first["meta"]["attachments"][0]["name"] == "brief.txt"
    assert message["meta"]["breakdown"]["user"] > 5
    assert admin.post("/api/attachments", files={"file": ("x.exe", b"MZ")}).status_code == 415


def test_missing_api_key_gives_helpful_error(admin):
    admin.put("/api/settings", json={"llm_provider": "mistral", "llm_model": "mistral-large-latest"})
    message, events = ask(admin, "Hallo Ægis")
    assert events[-1]["type"] == "error"
    assert message["meta"]["error"] is True
    assert "API-Key" in message["content"] and "Einstellungen" in message["content"]


def test_mistral_tool_calling_roundtrip(admin, core):
    """Vollständiger Ablauf gegen eine nachgestellte Mistral-API: Tool-Aufruf → Suche → Antwort mit Quelle."""
    kb_id = make_kb(admin)
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.mistral.ai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer mistral-test-key"
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return _sse([
                {"choices": [{"delta": {"role": "assistant", "content": ""}}]},
                {"choices": [{"delta": {"tool_calls": [{"id": "Ab3dE9xYz", "function": {
                    "name": "search_knowledge", "arguments": "{\"query\": \"Urlaubsanspruch Tage\"}"}}]},
                    "finish_reason": "tool_calls"}],
                 "usage": {"prompt_tokens": 1500, "completion_tokens": 20}},
            ])
        return _sse([
            {"choices": [{"delta": {"content": "Ihnen stehen **30 Tage** "}}]},
            {"choices": [{"delta": {"content": "Urlaub pro Jahr zu [1]."}}],
             "usage": {"prompt_tokens": 2100, "completion_tokens": 18}},
        ])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "mistral-test-key", "llm_provider": "mistral",
                                     "llm_model": "mistral-large-latest"})
    message, events = ask(admin, "Wie viel Urlaub habe ich?")

    assert message["content"] == "Ihnen stehen **30 Tage** Urlaub pro Jahr zu [1]."
    assert "".join(e["text"] for e in events if e["type"] == "delta") == message["content"]
    meta = message["meta"]
    assert meta["provider"] == "mistral" and meta["model"] == "mistral-large-latest"
    assert meta["usage"] == {"prompt_tokens": 3600, "completion_tokens": 38, "calls": 2, "estimated": False,
                             "last_prompt_tokens": 2100}
    assert meta["sources"][0]["cited"] is True and meta["sources"][0]["url"].startswith(f"/#/quelle/{kb_id}/")

    first, second = requests
    assert first["model"] == "mistral-large-latest" and first["stream"] is True
    assert first["messages"][0]["role"] == "system" and "Ægis" in first["messages"][0]["content"]
    assert first["messages"][-1] == {"role": "user", "content": "Wie viel Urlaub habe ich?"}
    assert "search_knowledge" in {t["function"]["name"] for t in first["tools"]}
    assert second["messages"][-2]["tool_calls"][0]["id"] == "Ab3dE9xYz"
    tool_message = second["messages"][-1]
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "Ab3dE9xYz"
    assert "30 Tage Urlaub" in tool_message["content"] and '"quelle": 1' in tool_message["content"]


def test_only_released_models_can_be_selected(admin, core):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content)["model"])
        return _sse([{"choices": [{"delta": {"content": "Hallo!"}}]}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "k", "llm_provider": "mistral",
                                     "llm_model": "mistral-large-latest",
                                     "mistral_models": "mistral-large-latest, mistral-small-latest"})
    models = admin.get("/api/models").json()
    assert [(m["model"], m["default"]) for m in models] == [("mistral-large-latest", True),
                                                            ("mistral-small-latest", False)]
    ask(admin, "Hallo", provider="mistral", model="mistral-small-latest")
    ask(admin, "Hallo", provider="mistral", model="nicht-freigegeben")
    ask(admin, "Hallo", provider="openai", model="gpt-5")  # kein OpenAI-Key hinterlegt
    assert seen == ["mistral-small-latest", "mistral-large-latest", "mistral-large-latest"]


def test_agent_stops_after_max_steps(admin, core):
    count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        count["n"] += 1
        body = json.loads(request.content)
        if "tools" in body:
            return _sse([{"choices": [{"delta": {"tool_calls": [{"id": f"call{count['n']:05d}", "function": {
                "name": "calculate", "arguments": "{\"expression\": \"1+1\"}"}}]}}]}])
        return _sse([{"choices": [{"delta": {"content": "Zusammenfassung."}}]}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "k", "llm_provider": "mistral", "agent_max_steps": 3})
    message, _ = ask(admin, "Rechne endlos")
    assert message["content"] == "Zusammenfassung."
    assert count["n"] == 4 and len(message["meta"]["steps"]) == 3


def test_unknown_tool_and_bad_arguments_do_not_crash(admin, core):
    replies = iter([
        _sse([{"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "aaaaaaaa1", "function": {"name": "gibt_es_nicht", "arguments": "{}"}},
            {"index": 1, "id": "aaaaaaaa2", "function": {"name": "calculate", "arguments": "{\"falsch\": 1}"}},
        ]}}]}]),
        _sse([{"choices": [{"delta": {"content": "Das hat nicht geklappt."}}]}]),
    ])
    core.http_transport = httpx.MockTransport(lambda request: next(replies))
    admin.put("/api/settings", json={"mistral_api_key": "k", "llm_provider": "mistral"})
    message, _ = ask(admin, "Test")
    steps = message["meta"]["steps"]
    assert [s["ok"] for s in steps] == [False, False]
    assert "nicht verfügbar" in steps[0]["result"] and "Ungültige Parameter" in steps[1]["result"]
    assert message["content"] == "Das hat nicht geklappt."


def test_disabled_tools_are_not_offered(admin, core):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["tools"] = {t["function"]["name"] for t in json.loads(request.content)["tools"]}
        return _sse([{"choices": [{"delta": {"content": "ok"}}]}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "k", "llm_provider": "mistral"})
    assert admin.put("/api/tools", json={"name": "fetch_webpage", "enabled": False}).status_code == 200
    ask(admin, "Hallo")
    assert "fetch_webpage" not in captured["tools"] and "search_knowledge" in captured["tools"]
    # ohne SMTP und ohne Telegram-Bot gibt es diese Tools nicht
    assert "send_email" not in captured["tools"] and "send_telegram_message" not in captured["tools"]
    tools = {t["name"]: t for t in admin.get("/api/tools").json()}
    assert tools["fetch_webpage"]["enabled"] is False and tools["send_email"]["note"]
