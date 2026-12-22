"""Neue Fähigkeiten des Agenten: Websuche, Gedächtnis, geplante Aufträge, Tabellen, Diagramme, Dateien, Stopp."""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import json

import httpx
import pytest

from aegis import schedules
from aegis.agent import charts, documents, runner, tables, tools
from aegis.agent.runner import create_conversation, run_agent, sources_block, system_prompt
from aegis.agent.tools import ToolContext, tools_for
from aegis.agent.web import parse_duckduckgo
from aegis.db import now
from aegis.llm.base import ChatResult, Provider
from aegis.security import hash_password

from .conftest import EMPLOYEE, ask, login_as, make_kb, make_user, standalone_core


@pytest.fixture
def ctx(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    return ToolContext(core=core, user=user, conversation_id=conv["id"])


def run(coro):
    return asyncio.run(coro)


# --- Websuche ----------------------------------------------------------------
DDG_HTML = """
<div class="result results_links"><h2 class="result__title">
<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.mistral.ai%2Fcapabilities%2Focr%2F&amp;rut=abc">Mistral <b>OCR</b> – Dokumentation</a></h2>
<a class="result__snippet" href="//duckduckgo.com/l/?uddg=x">Die OCR-API liest <b>PDFs</b> und Bilder &amp; liefert Markdown.</a></div>
<div class="result"><a class="result__a" href="https://example.org/preise?a=1&amp;b=2">Preise</a>
<a class="result__snippet">Übersicht der Preise.</a></div>
<div class="result"><a class="result__a" href="javascript:alert(1)">Böse</a><a class="result__snippet">x</a></div>
"""


def test_duckduckgo_results_are_parsed_and_unsafe_links_dropped():
    hits = parse_duckduckgo(DDG_HTML)
    assert [h["url"] for h in hits] == ["https://docs.mistral.ai/capabilities/ocr/", "https://example.org/preise?a=1&b=2"]
    assert hits[0]["title"] == "Mistral OCR – Dokumentation"
    assert hits[0]["snippet"] == "Die OCR-API liest PDFs und Bilder & liefert Markdown."


def _search_backend(seen: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        host = request.url.host
        if host == "api.search.brave.com":
            if request.headers.get("x-subscription-token") != "brave-key":
                return httpx.Response(401, json={})
            return httpx.Response(200, json={"web": {"results": [
                {"title": "Brave <strong>Treffer</strong>", "url": "https://a.example/eins", "description": "Erster"},
                {"title": "Ohne Link", "url": "ftp://b.example", "description": "wird verworfen"}]}})
        if host == "api.tavily.com":
            assert request.headers["authorization"] == "Bearer tavily-key"
            assert json.loads(request.content) == {"query": "mindestlohn 2026", "max_results": 3}
            return httpx.Response(200, json={"results": [{"title": "Tavily", "url": "https://t.example/x",
                                                          "content": "Inhalt"}]})
        if host == "suche.firma.de":
            assert request.url.params["format"] == "json"
            return httpx.Response(200, json={"results": [
                {"title": "Mindestlohn 2026", "url": "https://www.bund.example/mindestlohn", "content": "13,90 Euro"},
                {"title": "Kommentar", "url": "https://blog.example/lohn", "content": "Einordnung"}]})
        if host == "html.duckduckgo.com":
            return httpx.Response(200, text=DDG_HTML)
        return httpx.Response(500)
    return handler


def test_web_search_supports_all_providers_and_numbers_sources(ctx, core):
    seen: list[httpx.Request] = []
    core.http_transport = httpx.MockTransport(_search_backend(seen))

    out = run(tools.web_search(ctx, "mistral ocr"))  # Standard: DuckDuckGo ohne Key
    assert [h["quelle"] for h in out["treffer"]] == [1, 2]
    assert ctx.sources[0]["kind"] == "web" and ctx.sources[0]["kb_name"] == "docs.mistral.ai"
    assert ctx.sources[0]["url"] == "https://docs.mistral.ai/capabilities/ocr/"

    core.set("search_provider", "brave")
    assert "API-Key" in run(tools.web_search(ctx, "x"))["fehler"]
    core.set("search_api_key", "falsch")
    assert "abgelehnt" in run(tools.web_search(ctx, "x"))["fehler"]
    core.set("search_api_key", "brave-key")
    out = run(tools.web_search(ctx, "x"))
    assert [h["titel"] for h in out["treffer"]] == ["Brave Treffer"] and out["treffer"][0]["quelle"] == 3

    core.set("search_provider", "tavily")
    core.set("search_api_key", "tavily-key")
    assert run(tools.web_search(ctx, "mindestlohn 2026", max_results=3))["treffer"][0]["url"] == "https://t.example/x"

    core.set("search_provider", "searxng")
    assert "Adresse" in run(tools.web_search(ctx, "x"))["fehler"]
    core.set("search_base_url", "https://suche.firma.de/")
    out = run(tools.web_search(ctx, "mindestlohn"))
    assert [s["n"] for s in ctx.sources] == list(range(1, len(ctx.sources) + 1))
    again = run(tools.web_search(ctx, "mindestlohn"))  # dieselbe Seite behält ihre Quellennummer
    assert [h["quelle"] for h in again["treffer"]] == [h["quelle"] for h in out["treffer"]]


def test_web_search_can_be_switched_off(admin, ctx, core):
    assert "web_search" in {t.name for t in tools_for(ctx)}
    core.set("search_provider", "aus")
    assert "web_search" not in {t.name for t in tools_for(ctx)}
    note = next(t for t in admin.get("/api/tools").json() if t["name"] == "web_search")["note"]
    assert "ausgeschaltet" in note
    kbs, skills = [], []
    assert "web_search" not in system_prompt(core, ctx.user, "web", kbs, skills, {t.name for t in tools_for(ctx)})
    assert admin.put("/api/settings", json={"search_base_url": "suche.firma.de"}).status_code == 422


def test_chat_answers_from_the_web_with_linked_sources(admin, core):
    core.http_transport = httpx.MockTransport(_search_backend([]))
    core.set("search_provider", "searxng")
    core.set("search_base_url", "https://suche.firma.de")
    message, events = ask(admin, "Suche im Web nach Mindestlohn 2026")
    step = next(e for e in events if e["type"] == "step")
    assert step["name"] == "web_search" and step["args"]["query"] == "Mindestlohn 2026"
    assert "13,90 Euro" in message["content"] and "[1]" in message["content"]
    source = message["meta"]["sources"][0]
    assert source["kind"] == "web" and source["cited"] and source["url"] == "https://www.bund.example/mindestlohn"
    assert source["kb_name"] == "bund.example"
    block = sources_block(message["meta"]["sources"], "https://aegis.firma.de")
    assert "[1] Mindestlohn 2026 (bund.example)\nhttps://www.bund.example/mindestlohn" in block
    assert message["meta"]["breakdown"]["tool_results"] > 0


# --- Gedächtnis --------------------------------------------------------------
def test_memory_is_kept_per_user_and_reaches_every_conversation(admin, core, ctx):
    make_user(admin, EMPLOYEE)
    message, events = ask(admin, "Merke dir, dass ich Angebote immer als PDF bekommen möchte.")
    assert next(e for e in events if e["type"] == "step")["name"] == "remember"
    assert "Gemerkt" in message["content"]
    memories = admin.get("/api/memories").json()
    assert [m["text"] for m in memories] == ["Ich Angebote immer als PDF bekommen möchte"]

    prompt = system_prompt(core, ctx.user, "telegram", [], [])
    assert "Ich Angebote immer als PDF bekommen möchte" in prompt and f"({memories[0]['id']})" in prompt
    other = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    assert "PDF bekommen" not in system_prompt(core, other, "web", [], [])
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/memories").json() == []
    assert employee.delete(f"/api/memories/{memories[0]['id']}").status_code == 404

    assert run(tools.remember(ctx, "Ich Angebote immer als PDF bekommen möchte"))["hinweis"] == "Das wusste ich bereits."
    assert "fehler" in run(tools.remember(ctx, " "))
    run(tools.remember(ctx, "Ada leitet das Projekt Hafenkante."))
    assert run(tools.forget(ctx, about="hafenkante"))["vergessen"] == ["Ada leitet das Projekt Hafenkante."]
    assert "fehler" in run(tools.forget(ctx, about="gibt es nicht"))
    assert "fehler" in run(tools.forget(ctx))
    assert admin.delete(f"/api/memories/{memories[0]['id']}").status_code == 200
    assert admin.post("/api/memories", json={"text": "  Duzt   die Kollegen. "}).json()["text"] == "Duzt die Kollegen."
    assert admin.post("/api/memories", json={"text": "x"}).status_code == 422
    assert admin.delete("/api/memories").status_code == 200 and admin.get("/api/memories").json() == []


def test_memory_is_capped_and_drops_the_oldest(ctx, core):
    for index in range(tools.MAX_MEMORIES + 2):
        run(tools.remember(ctx, f"Tatsache Nummer {index}"))
    texts = [r["text"] for r in core.db.q("SELECT text FROM memories ORDER BY id")]
    assert len(texts) == tools.MAX_MEMORIES and texts[0] == "Tatsache Nummer 2"


def test_earlier_conversations_can_be_searched(admin, ctx, core):
    make_kb(admin)
    ask(admin, "Wie hoch ist die Verpflegungspauschale?")
    out = run(tools.search_conversations(ctx, "Verpflegungspauschale"))
    assert out["treffer"] and out["treffer"][0]["gespraech"] == "Wie hoch ist die Verpflegungspauschale?"
    assert "/#/chat/" in out["treffer"][0]["link"]
    assert run(tools.search_conversations(ctx, "Quantencomputer"))["treffer"] == []
    make_user(admin, EMPLOYEE)
    other = ToolContext(core=core, user=core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],)))
    assert run(tools.search_conversations(other, "Verpflegungspauschale"))["treffer"] == []


# --- Geplante Aufträge -------------------------------------------------------
def test_next_run_follows_the_rhythm():
    tuesday = dt.datetime(2026, 11, 10, 9, 30)  # ein Dienstag
    at = lambda *args: schedules.next_run(*args, tuesday)  # noqa: E731
    assert at("taeglich", "08:00", None, None, None) == dt.datetime(2026, 11, 11, 8, 0)
    assert at("taeglich", "17:15", None, None, None) == dt.datetime(2026, 11, 10, 17, 15)
    assert at("woechentlich", "08:00", 0, None, None) == dt.datetime(2026, 11, 16, 8, 0)
    assert at("woechentlich", "10:00", 1, None, None) == dt.datetime(2026, 11, 10, 10, 0)
    friday_evening = dt.datetime(2026, 11, 13, 18, 0)
    assert schedules.next_run("werktags", "08:00", None, None, None, friday_evening) == dt.datetime(2026, 11, 16, 8, 0)
    assert at("monatlich", "08:00", None, 1, None) == dt.datetime(2026, 12, 1, 8, 0)
    assert schedules.next_run("monatlich", "08:00", None, 31, None, dt.datetime(2027, 2, 1, 9, 0)) \
        == dt.datetime(2027, 2, 28, 8, 0)  # kurzer Monat: letzter Tag
    assert at("einmalig", "12:00", None, None, "2026-11-12") == dt.datetime(2026, 11, 12, 12, 0)
    assert at("einmalig", "08:00", None, None, "2026-11-10") is None


def test_schedule_validation_and_ownership(admin, core):
    make_user(admin, EMPLOYEE)
    bad = [{"prompt": "", "rhythm": "taeglich"}, {"prompt": "x", "rhythm": "stündlich"},
           {"prompt": "x", "rhythm": "taeglich", "time": "25:00"}, {"prompt": "x", "rhythm": "woechentlich"},
           {"prompt": "x", "rhythm": "monatlich", "day": 40}, {"prompt": "x", "rhythm": "einmalig", "date": "2001-01-01"}]
    for body in bad:
        assert admin.post("/api/schedules", json=body).status_code == 422, body
    created = admin.post("/api/schedules", json={"title": "Wochenstart", "prompt": "Fasse meine Aufgaben zusammen",
                                                 "rhythm": "woechentlich", "weekday": "Montag", "time": "8"}).json()
    assert created["description"] == "Jeden Montag um 08:00 Uhr" and created["enabled"] and created["next_run"] > now()
    assert dt.datetime.fromtimestamp(created["next_run"]).weekday() == 0

    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/schedules").json() == []
    for call in (employee.delete(f"/api/schedules/{created['id']}"),
                 employee.patch(f"/api/schedules/{created['id']}", json={"enabled": False}),
                 employee.post(f"/api/schedules/{created['id']}/run")):
        assert call.status_code == 404
    paused = admin.patch(f"/api/schedules/{created['id']}", json={"enabled": False}).json()
    assert not paused["enabled"] and paused["next_run"] is None
    assert admin.get("/api/overview").json()["schedules"] == []
    assert admin.patch(f"/api/schedules/{created['id']}", json={"enabled": True}).json()["next_run"]
    assert admin.delete(f"/api/schedules/{created['id']}").status_code == 200
    assert admin.get("/api/schedules").json() == []


def test_agent_plans_and_cancels_tasks_from_the_chat(admin, ctx):
    message, events = ask(admin, "Fasse mir jeden Montag um 7:30 Uhr meine offenen Aufgaben zusammen")
    step = next(e for e in events if e["type"] == "step")
    assert step["name"] == "schedule_task" and step["args"]["rhythm"] == "woechentlich"
    assert "Jeden Montag um 07:30 Uhr" in message["content"]
    plans = run(tools.list_scheduled_tasks(ctx))["auftraege"]
    assert len(plans) == 1 and plans[0]["anweisung"] == "Fasse mir meine offenen Aufgaben zusammen"
    assert run(tools.cancel_scheduled_task(ctx, plans[0]["id"]))["geloescht"]
    assert "fehler" in run(tools.cancel_scheduled_task(ctx, plans[0]["id"]))
    assert "fehler" in run(tools.schedule_task(ctx, "x", "y", "woechentlich", weekday="Blumentag"))


def test_due_tasks_run_the_agent_and_report_back(config):
    core = standalone_core(config)
    core.set("llm_provider", "demo")
    core.set("embed_provider", "lokal")
    user_id = core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
                        ("ada@firma.de", "Ada", hash_password("Sehr-Geheim-2026"), "admin", now()))
    user = core.user_by_id(user_id)

    async def scenario():
        from aegis import todos as todo_service

        todo_service.create_todo(core, user, "Angebot Hansa prüfen")
        daily = schedules.create(core, user, "Morgenlage", "Welche offenen Aufgaben habe ich?", "taeglich", "06:00")
        tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        once = schedules.create(core, user, "Einmal", "Zeige meine offenen Aufgaben", "einmalig", "09:00",
                                date=tomorrow)
        assert schedules.run_due(core) == []  # noch nichts fällig
        core.db.x("UPDATE schedules SET next_run = ?", (now() - 5,))
        tasks = schedules.run_due(core)
        assert len(tasks) == 2
        assert schedules.run_due(core) == []  # kein Doppellauf, während die Aufträge laufen
        await asyncio.gather(*tasks)

        rows = {r["title"]: r for r in core.db.q("SELECT * FROM schedules")}
        assert rows["Morgenlage"]["enabled"] == 1 and rows["Morgenlage"]["next_run"] > now()
        assert rows["Morgenlage"]["last_status"] == "ok" and rows["Morgenlage"]["last_run"]
        assert rows["Einmal"]["enabled"] == 0 and rows["Einmal"]["next_run"] is None
        conv = core.db.one("SELECT * FROM conversations WHERE id = ?", (rows["Morgenlage"]["conversation_id"],))
        assert conv["channel"] == "auftrag" and conv["title"] == "Auftrag: Morgenlage"
        answer = core.db.one("SELECT content, meta FROM messages WHERE conversation_id = ? AND role = 'assistant'",
                             (conv["id"],))
        assert "Angebot Hansa prüfen" in answer["content"]
        notes = core.db.q("SELECT text, link FROM notifications WHERE user_id = ?", (user_id,))
        assert {"text": "Auftrag „Morgenlage“ ist erledigt.", "link": f"#/chat/{conv['id']}"} in notes

        # Im geplanten Lauf kann Ægis keine weiteren Aufträge anlegen oder löschen
        ctx = ToolContext(core=core, user=user, channel="auftrag", conversation_id=conv["id"])
        names = {t.name for t in tools_for(ctx)}
        assert "schedule_task" not in names and "cancel_scheduled_task" not in names and "list_todos" in names
        assert "nicht anwesend" in system_prompt(core, user, "auftrag", [], [])

        await schedules.run(core, daily["id"])  # zweiter Lauf nutzt dieselbe Unterhaltung
        assert core.db.val("SELECT count(*) FROM conversations WHERE channel = 'auftrag'") == 2
        core.db.x("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
        assert await schedules.run(core, daily["id"]) is None
        assert core.db.one("SELECT enabled FROM schedules WHERE id = ?", (daily["id"],))["enabled"] == 0
        assert once["rhythm"] == "einmalig"

    asyncio.run(scenario())
    core.close()


def test_overview_lists_what_is_due(admin):
    today = dt.date.today()
    admin.post("/api/todos", json={"title": "Überfällig", "due_date": (today - dt.timedelta(days=2)).isoformat()})
    admin.post("/api/todos", json={"title": "Später", "due_date": (today + dt.timedelta(days=9)).isoformat()})
    admin.post("/api/todos", json={"title": "Fertig", "status": "erledigt"})
    admin.post("/api/memories", json={"text": "Arbeitet montags im Homeoffice."})
    data = admin.get("/api/overview").json()
    assert [t["title"] for t in data["todos"]] == ["Überfällig", "Später"]
    assert data["todos"][0]["overdue"] and not data["todos"][1]["overdue"]
    assert data["todo_count"] == 2 and data["overdue_count"] == 1
    assert data["memories"][0]["text"] == "Arbeitet montags im Homeoffice."


# --- Tabellen ----------------------------------------------------------------
SALES = ("# Tabellenblatt: Umsatz\nRegion | Monat | Umsatz | Stück\nNord | Januar | 1.200,50 € | 10\n"
         "Süd | Januar | 800 € | 7\nNord | Februar | 2.000 € | 15\nWest | Februar | 450,25 € | 3\n\n"
         "# Tabellenblatt: Kosten\nBereich | Betrag\nMiete | 1000\n")


@pytest.mark.parametrize("text, expected", [
    ("1.234,50", 1234.5), ("1,234.50", 1234.5), ("12 %", 12), ("99 €", 99), ("-3,5", -3.5), ("1.000", 1000),
    ("2.5", 2.5), ("1,5", 1.5), ("EUR 20", 20), ("Nord", None), ("", None), ("12a", None),
])
def test_numbers_are_read_in_german_and_english_notation(text, expected):
    assert tables.to_number(text) == expected


def test_tables_are_analysed_exactly():
    overview = tables.analyze(SALES)
    assert overview["tabelle"] == "Umsatz" and overview["zeilen_gesamt"] == 4
    assert overview["weitere_tabellen"] == ["Kosten"]
    assert {s["spalte"]: s["summe"] for s in overview["zahlenspalten"]} == {"Umsatz": 4450.75, "Stück": 35}

    grouped = tables.analyze(SALES, group_by="region", value="umsatz")
    assert grouped["ergebnis"] == [{"gruppe": "Nord", "wert": 3200.5, "zeilen": 2},
                                   {"gruppe": "Süd", "wert": 800, "zeilen": 1},
                                   {"gruppe": "West", "wert": 450.25, "zeilen": 1}]
    assert tables.analyze(SALES, value="Stück", operation="mittelwert")["ergebnis"] == 8.75
    filtered = tables.analyze(SALES, value="Umsatz", where="Monat = Februar und Umsatz > 500")
    assert filtered["ergebnis"] == 2000 and filtered["zeilen_ausgewertet"] == 1
    assert tables.analyze(SALES, group_by="Monat", operation="anzahl")["ergebnis"][0]["wert"] == 2
    assert tables.analyze(SALES, table="kosten", value="Betrag")["ergebnis"] == 1000
    for kwargs in ({"value": "Gewinn"}, {"operation": "median"}, {"where": "irgendwas"}, {"table": "Fehlt"},
                   {"group_by": "Region"}):
        with pytest.raises(tables.TableError):
            tables.analyze(SALES, **kwargs)
    with pytest.raises(tables.TableError):
        tables.analyze("Nur Text ohne Tabelle.")


def test_attachments_stay_readable_in_later_messages(admin, core):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Umsatz"
    for row in (["Region", "Umsatz"], ["Nord", 1200.5], ["Süd", 800], ["Nord", 2000]):
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    upload = admin.post("/api/attachments", files={"file": ("Umsatz 2026.xlsx", buffer.getvalue())})
    assert upload.status_code == 200, upload.text
    conv = admin.post("/api/conversations").json()["id"]
    ask(admin, "Hier ist die Liste", conversation=conv, attachment_ids=[upload.json()["id"]])
    stored = core.db.one("SELECT name, text FROM attachments WHERE conversation_id = ?", (conv,))
    assert stored["name"] == "Umsatz 2026.xlsx" and "Nord | 1200.5" in stored["text"]

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=conv)
    assert "Nord | 1200.5" in run(tools.read_attachment(ctx))["text"]
    out = run(tools.analyze_table(ctx, group_by="Region", value="Umsatz"))
    assert out["datei"] == "Umsatz 2026.xlsx" and out["ergebnis"][0] == {"gruppe": "Nord", "wert": 3200.5, "zeilen": 2}
    elsewhere = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    assert "fehler" in run(tools.read_attachment(elsewhere))
    assert "fehler" in run(tools.analyze_table(elsewhere, file="Umsatz"))
    admin.delete(f"/api/conversations/{conv}")
    assert core.db.val("SELECT count(*) FROM attachments") == 0  # mit der Unterhaltung gelöscht


def test_tables_from_the_knowledge_base_respect_access_rights(admin, core):
    make_user(admin, EMPLOYEE)
    make_kb(admin, "Controlling", roles=["admin"], files={"Umsatzliste.csv": b"Region;Umsatz\nNord;100\nNord;50\nOst;7\n"})
    boss = ToolContext(core=core, user=core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    out = run(tools.analyze_table(boss, file="umsatzliste", group_by="Region", value="Umsatz"))
    assert out["ergebnis"] == [{"gruppe": "Nord", "wert": 150, "zeilen": 2}, {"gruppe": "Ost", "wert": 7, "zeilen": 1}]
    staff = ToolContext(core=core, user=core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],)))
    assert "fehler" in run(tools.analyze_table(staff, file="umsatzliste"))


# --- Diagramme ---------------------------------------------------------------
def test_chart_input_is_validated():
    spec = charts.normalize("Umsatz", "Bar", ["A", "B"], [{"name": "2026", "values": [1, "2,5"]}], "€")
    assert spec["type"] == "balken" and spec["series"][0]["values"] == [1.0, 2.5]
    assert charts.normalize("x", "balken", ["A"], [{"name": "a", "values": [1]}, {"name": "b", "values": [2]}])["type"] \
        == "saeulen"  # mehrere Reihen brauchen einen gruppierten Vergleich
    for args in (("x", "spirale", ["A"], [{"values": [1]}]), ("x", "balken", [], [{"values": []}]),
                 ("x", "balken", ["A", "B"], [{"values": [1]}]), ("x", "balken", ["A"], [{"values": ["viel"]}]),
                 ("x", "anteile", ["A", "B"], [{"values": [1, -1]}]), ("x", "balken", ["A"], []),
                 ("x", "linie", ["A"], [{"values": [1]}] * 8), ("x", "balken", ["A"], [{"values": [float("nan")]}])):
        with pytest.raises(charts.ChartError):
            charts.normalize(*args)
    assert charts.fmt(1234567.891, "€") == "1.234.567,89 €" and charts.fmt(12) == "12" and charts.fmt(0.5) == "0,5"


@pytest.mark.parametrize("kind, labels, series", [
    ("balken", ["Nord", "Süd", "West"], [{"name": "Umsatz", "values": [412, 388.5, -20]}]),
    ("saeulen", ["Q1", "Q2", "Q3"], [{"name": "2025", "values": [1, 2, 3]}, {"name": "2026", "values": [2, 3, 5]}]),
    ("linie", ["Jan", "Feb", "Mär", "Apr"], [{"name": "Web", "values": [120, 135, 160, 158]}]),
    ("anteile", list("ABCDEFGHI"), [{"name": "Kosten", "values": [9, 8, 7, 6, 5, 4, 3, 2, 1]}]),
])
def test_every_chart_type_renders_as_svg_and_png(kind, labels, series):
    spec = charts.normalize('Titel <script>alert(1)</script> & "mehr"', kind, labels, series, "Tsd. €")
    scene = charts.layout(spec)
    svg = charts.to_svg(scene, spec["title"])
    assert svg.startswith("<svg") and "<script" not in svg and "&lt;script&gt;" in svg
    assert 'data-tip="' in svg and scene.height > 100
    assert charts.to_png(scene)[:8] == b"\x89PNG\r\n\x1a\n"
    if kind == "anteile":  # mehr als sieben Teile: der Rest wird zu „Sonstige“
        assert "Sonstige" in svg and svg.count('class="mark') == 7
    assert charts.table_rows(spec)[0][1] == series[0]["name"]


def test_chart_tool_attaches_picture_and_data(admin, ctx):
    out = run(tools.create_chart(ctx, "Umsatz nach Region", ["Nord", "Süd"], [{"name": "Umsatz", "values": [3, 5]}]))
    assert out["typ"] == "Balken" and ctx.files[0]["name"] == "Umsatz nach Region.png"
    assert ctx.charts[0]["table"] == [["", "Umsatz"], ["Nord", "3"], ["Süd", "5"]]
    picture = admin.get(ctx.files[0]["url"])
    assert picture.headers["content-type"] == "image/png" and picture.content[:4] == b"\x89PNG"
    assert "fehler" in run(tools.create_chart(ctx, "x", ["A"], [{"name": "a", "values": [1, 2]}]))

    message, events = ask(admin, "Erstelle ein Diagramm zum Umsatz nach Region: Nord 412, Süd 388, West 297")
    chart = message["meta"]["charts"][0]
    assert chart["title"] == "Umsatz nach Region" and chart["labels"] == ["Nord", "Süd", "West"]
    assert chart["svg"].startswith("<svg") and message["meta"]["files"][0]["mime"] == "image/png"
    assert next(e for e in events if e["type"] == "step_done")["charts"]

    message, _ = ask(admin, "Erstelle ein Diagramm: Umsatz nach Region in T€ – Nord 412, Süd 380")
    chart = message["meta"]["charts"][0]
    assert chart["title"] == "Umsatz nach Region" and chart["unit"] == "T€"
    assert "Nord: 412 T€" in chart["svg"]


# --- Dateien -----------------------------------------------------------------
def test_create_file_pdf_and_powerpoint(admin, ctx):
    from pptx import Presentation
    from pypdf import PdfReader

    text = ("# Angebot Büromöbel\n\nSehr geehrte Frau Özdemir, anbei unser **Angebot** über 1.250 €.\n\n"
            "## Positionen\n\n| Artikel | Preis |\n|---|---|\n| Stuhl „Ärgo“ | 349,50 € |\n\n- Lieferung frei Haus\n"
            "- Zahlbar in 14 Tagen\n\n1. Bestellen\n2. Liefern")
    out = run(tools.create_file(ctx, "Angebot", text, "pdf"))
    assert out["datei"] == "Angebot.pdf"
    response = admin.get(ctx.files[0]["url"])
    assert response.headers["content-type"] == "application/pdf"
    page = PdfReader(io.BytesIO(response.content)).pages[0].extract_text()
    for needle in ("Angebot Büromöbel", "Özdemir", "349,50 €", "Lieferung frei Haus", "Seite 1"):
        assert needle in page, needle
    assert "**" not in page

    deck_text = "# Quartalsbericht\nQ3 2026\n\n## Umsatz steigt um 12 %\n- Nord wächst\n  - vor allem Bremen\n- Süd stabil\n\n## Nächste Schritte\n- Budget planen"
    run(tools.create_file(ctx, "Bericht.docx", deck_text, "PowerPoint"))
    assert ctx.files[1]["name"] == "Bericht.pptx"
    deck = Presentation(io.BytesIO(admin.get(ctx.files[1]["url"]).content))
    titles = [slide.shapes.title.text for slide in deck.slides]
    assert titles == ["Quartalsbericht", "Umsatz steigt um 12 %", "Nächste Schritte"]
    points = [(p.text, p.level) for p in deck.slides[1].placeholders[1].text_frame.paragraphs]
    assert points == [("Nord wächst", 0), ("vor allem Bremen", 1), ("Süd stabil", 0)]


def test_calendar_event_file(admin, ctx):
    out = run(tools.create_calendar_event(ctx, "Jahresgespräch; Büro, 3. OG", "2026-12-01 14:00", duration_minutes=45,
                                          location="Raum Elbe", description="Bitte Ziele mitbringen.\nDanke"))
    assert out["zeit"] == "01.12.2026 14:00 bis 14:45 Uhr" and ctx.files[0]["name"].endswith(".ics")
    ics = admin.get(ctx.files[0]["url"]).content.decode()
    assert admin.get(ctx.files[0]["url"]).headers["content-type"].startswith("text/calendar")
    for line in ("BEGIN:VEVENT", "DTSTART:20261201T140000", "DTEND:20261201T144500",
                 "SUMMARY:Jahresgespräch\\; Büro\\, 3. OG", "LOCATION:Raum Elbe",
                 "DESCRIPTION:Bitte Ziele mitbringen.\\nDanke", "END:VCALENDAR"):
        assert line in ics.split("\r\n"), line
    run(tools.create_calendar_event(ctx, "Betriebsausflug", "12.06.2027"))
    whole_day = admin.get(ctx.files[1]["url"]).content.decode()
    assert "DTSTART;VALUE=DATE:20270612" in whole_day and "DTEND;VALUE=DATE:20270613" in whole_day
    assert "fehler" in run(tools.create_calendar_event(ctx, "x", "irgendwann"))
    assert "fehler" in run(tools.create_calendar_event(ctx, "x", "2026-12-01 14:00", end="2026-12-01 13:00"))
    long_line = documents._fold("SUMMARY:" + "ä" * 100)
    assert all(len(part.encode()) <= 75 for part in long_line.split("\r\n"))


def test_only_admins_can_let_aegis_create_skills(admin, core, ctx):
    make_user(admin, EMPLOYEE)
    staff = ToolContext(core=core, user=core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],)))
    assert "create_skill" not in {t.name for t in tools_for(staff)}
    assert "create_skill" in {t.name for t in tools_for(ctx)}
    out = run(tools.create_skill(ctx, "Reklamation prüfen", "Kundenreklamationen bearbeiten",
                                 "Zuerst die Bestellnummer erfragen, dann im Firmenwissen die Garantie prüfen."))
    assert out["slug"] == "reklamation-pruefen"
    assert "Bestellnummer" in run(tools.load_skill(ctx, "reklamation-pruefen"))["anleitung"]
    assert "fehler" in run(tools.create_skill(ctx, "x", "y", "zu kurz"))
    slugs = {s["slug"] for s in admin.get("/api/skills").json()}
    assert {"webrecherche", "datenanalyse", "praesentation", "tagesbriefing"} <= slugs


# --- Stopp und neu erzeugen --------------------------------------------------
class SlowProvider(Provider):
    """Schreibt ein paar Wörter und wartet dann endlos – wie ein Modell mitten in der Antwort."""
    id = "demo"
    configured = True

    def __init__(self, started: asyncio.Event):
        super().__init__()
        self.started = started

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3) -> ChatResult:
        for word in ("Die ", "Antwort ", "beginnt"):
            await on_delta(word)
        self.started.set()
        await asyncio.sleep(3600)
        return ChatResult(text="nie erreicht")


def test_stopping_keeps_what_was_written_so_far(config, monkeypatch):
    core = standalone_core(config)
    core.set("llm_provider", "demo")
    user_id = core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
                        ("ada@firma.de", "Ada", hash_password("Sehr-Geheim-2026"), "admin", now()))
    user = core.user_by_id(user_id)

    async def scenario():
        started = asyncio.Event()
        monkeypatch.setattr(runner, "get_provider", lambda core_, provider_id: SlowProvider(started))
        conv = create_conversation(core, user_id)
        events: list[dict] = []

        async def emit(event: dict) -> None:
            events.append(event)

        task = asyncio.create_task(run_agent(core, user, conv["id"], "Erzähl etwas", emit=emit))
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        message = await asyncio.wait_for(task, 5)
        assert message["content"] == "Die Antwort beginnt" and message["meta"]["stopped"] is True
        assert events[-1]["type"] == "stopped" and events[-1]["message"]["id"] == message["id"]
        rows = core.db.q("SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id", (conv["id"],))
        assert [r["role"] for r in rows] == ["user", "assistant"]

    asyncio.run(scenario())
    core.close()


def test_stop_and_regenerate_endpoints(admin):
    make_kb(admin)
    conv = admin.post("/api/conversations").json()["id"]
    assert admin.post(f"/api/conversations/{conv}/stop").json() == {"stopped": False}
    assert admin.delete(f"/api/conversations/{conv}/last-exchange").status_code == 404
    ask(admin, "Wie viele Tage Urlaub stehen mir zu?", conversation=conv)
    ask(admin, "Und wie hoch ist die Verpflegungspauschale?", conversation=conv)
    removed = admin.delete(f"/api/conversations/{conv}/last-exchange").json()
    assert removed == {"text": "Und wie hoch ist die Verpflegungspauschale?"}
    messages = admin.get(f"/api/conversations/{conv}").json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"] and "Urlaub" in messages[0]["content"]
    assert admin.post("/api/conversations/unbekannt/stop").status_code == 404
