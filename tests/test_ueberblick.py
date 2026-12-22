"""Verbrauch & Kosten (aegis/usage.py), Leitstand „Läuft gerade“ (aegis/progress.py) und Überall-Suche
(aegis/search.py): Zählen, Preise, Budget-Warnung, Lokal-Wechsel, Rechte, Chat-Werkzeuge, Telegram."""
from __future__ import annotations

import asyncio
import json
from datetime import date

import httpx

from aegis import progress, search, usage
from aegis.agent.lean import TRIGGERS
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.llm import get_provider
from aegis.sync import describe

from .conftest import EMPLOYEE, login_as, make_kb, make_user


def _core(client):
    return client.app.state.core


def _admin_user(core):
    return core.db.one("SELECT * FROM users WHERE role = 'admin'")


def _mistral_transport(prompt_tokens=1200, completion_tokens=300):
    def handler(request: httpx.Request) -> httpx.Response:
        body = (
            'data: {"choices":[{"delta":{"content":"Hallo"}}]}\n\n'
            f'data: {{"choices":[],"usage":{{"prompt_tokens":{prompt_tokens},"completion_tokens":{completion_tokens}}}}}\n\n'
            "data: [DONE]\n\n")
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    return httpx.MockTransport(handler)


# --- Verbrauch & Kosten ---------------------------------------------------------------------------------------------
def test_price_lookup_longest_prefix_and_custom(admin):
    core = _core(admin)
    assert usage.price_for(core, "mistral", "mistral-small-latest")[:2] == (0.10, 0.30)
    assert usage.price_for(core, "openai", "gpt-5-mini")[:2] == (0.25, 2.00)  # nicht gpt-5
    assert usage.price_for(core, "ollama", "qwen3:8b")[:2] == (0.0, 0.0)
    pin, pout, known = usage.price_for(core, "custom", "irgendwas-neues")
    assert not known and (pin, pout) == usage.DEFAULT_PRICE
    core.set("usage_prices", json.dumps({"irgendwas": [2, 4]}))
    assert usage.price_for(core, "custom", "irgendwas-neues") == (2.0, 4.0, True)
    assert abs(usage.cost(core, "mistral", "mistral-small", 1_000_000, 1_000_000) - 0.40) < 1e-9


def test_cloud_calls_are_metered_with_area(admin):
    core = _core(admin)
    core.set("mistral_api_key", "test-key")
    core.http_transport = _mistral_transport()
    provider = get_provider(core, "mistral")
    asyncio.run(provider.chat("mistral-small", [{"role": "user", "content": "Hallo"}]))
    with usage.area("team"):
        asyncio.run(provider.chat("mistral-small", [{"role": "user", "content": "Hallo"}]))
        asyncio.run(provider.chat("mistral-small", [{"role": "user", "content": "Hallo"}]))
    rows = core.db.q("SELECT * FROM usage_daily ORDER BY area")
    assert [(r["area"], r["calls"], r["tokens_in"], r["tokens_out"]) for r in rows] == [
        ("chat", 1, 1200, 300), ("team", 2, 2400, 600)]
    assert rows[0]["model"] == "mistral-small-latest" and rows[0]["estimated"] == 0
    data = admin.get("/api/verbrauch").json()
    assert data["calls"] == 3 and data["cloud_tokens"] == 4500
    assert abs(data["total_eur"] - usage.cost(core, "mistral", "mistral-small", 3600, 900)) < 1e-6
    assert {a["key"] for a in data["areas"]} == {"chat", "team"}
    assert data["series"][-1]["day"] == date.today().isoformat() and data["series"][-1]["tokens"] == 4500


def test_missing_usage_is_estimated_and_local_counts_as_saved(admin):
    core = _core(admin)
    usage.record(core, "anthropic", "claude-sonnet-4-5", [{"role": "user", "content": "x" * 360}], "y" * 36)
    row = core.db.one("SELECT * FROM usage_daily WHERE provider = 'anthropic'")
    assert (row["tokens_in"], row["tokens_out"], row["estimated"]) == (100, 10, 1)
    usage.record(core, "ollama", "qwen3:8b", None, "", 500_000, 500_000)
    data = usage.summary(core)
    assert data["local_tokens"] == 1_000_000
    assert abs(data["saved_eur"] - 0.20) < 1e-9  # so viel hätte es bei mistral-small gekostet
    local = next(p for p in data["providers"] if p["key"] == "ollama")
    assert local["eur"] == 0 and local["local"] is True
    assert "Lokal erledigt" in usage.as_text(data)


def test_demo_provider_is_not_counted(admin):
    core = _core(admin)
    usage.record(core, "demo", "aegis-demo", [{"role": "user", "content": "Hallo"}], "Hi")
    assert core.db.val("SELECT count(*) FROM usage_daily") == 0


def test_budget_warns_once_per_step_and_notifies_admins(admin, monkeypatch):
    core = _core(admin)
    pushed = []
    original = core.notify

    def capture(user_id, text, link="", push=True, **kw):
        assert push is True  # geht auch an Telegram
        pushed.append(text)
        original(user_id, text, link, push=False, **kw)

    monkeypatch.setattr(core, "notify", capture)
    saved = admin.put("/api/verbrauch", json={"budget_eur": 1.0}).json()
    assert saved["budget_eur"] == 1.0
    usage.record(core, "openai", "gpt-5", None, "", 100_000, 50_000)  # 0,125 + 0,50 = 0,625 €
    assert core.get("usage_budget_warned") == ""
    usage.record(core, "openai", "gpt-5", None, "", 0, 20_000)  # +0,20 € → 82,5 %
    assert core.get("usage_budget_warned").endswith(":80")
    usage.record(core, "openai", "gpt-5", None, "", 0, 1_000)  # weiter über 80 %: keine zweite Warnung
    assert len([t for t in pushed if "80 %" in t]) == 1
    usage.record(core, "openai", "gpt-5", None, "", 0, 20_000)  # über 100 %
    assert core.get("usage_budget_warned").endswith(":100")
    assert any("aufgebraucht" in t for t in pushed)
    note = core.db.one("SELECT * FROM notifications ORDER BY id DESC LIMIT 1")
    assert note["link"] == "#/verbrauch"
    assert core.get("ai_mode") != "lokal"  # Standard: nur warnen


def test_budget_switches_to_local_mode_when_wanted(admin, monkeypatch):
    core = _core(admin)
    switched = []

    async def fake_set_mode(self, mode, model=None, user=None, node=None):
        switched.append(mode)
        core.set("ai_mode", mode)
        return {"mode": mode}

    from aegis.localai.service import LocalAI

    monkeypatch.setattr(LocalAI, "set_mode", fake_set_mode)
    admin.put("/api/verbrauch", json={"budget_eur": 0.5, "action": "lokal"})
    usage.record(core, "openai", "gpt-5", None, "", 0, 100_000)  # 1 € > 0,50 €
    assert switched == ["lokal"] and core.get("ai_mode") == "lokal"
    assert "Lokal-Modus" in core.db.one("SELECT text FROM notifications ORDER BY id DESC LIMIT 1")["text"]


def test_usage_settings_validation_and_rights(admin):
    assert admin.put("/api/verbrauch", json={"budget_eur": -3}).status_code == 400
    assert admin.put("/api/verbrauch", json={"action": "abschalten"}).status_code == 400
    assert admin.put("/api/verbrauch", json={"prices": {"gpt-x": [1]}}).status_code == 400
    ok = admin.put("/api/verbrauch", json={"prices": {"Mein-Modell": [0.2, 0.6]}}).json()
    assert ok["custom_prices"] == {"mein-modell": [0.2, 0.6]}
    assert admin.get("/api/verbrauch?monat=2026-1").status_code == 400
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    assert other.get("/api/verbrauch").status_code == 403
    assert other.put("/api/verbrauch", json={"budget_eur": 5}).status_code == 403


def test_forecast_and_month_list(admin):
    core = _core(admin)
    core.db.x("INSERT INTO usage_daily(id, day, node, provider, model, area, calls, tokens_in, tokens_out, estimated, "
              "updated_at) VALUES('x|2025-01-05|mistral|mistral-large|chat', '2025-01-05', 'x', 'mistral', "
              "'mistral-large', 'chat', 3, 1000000, 0, 0, 0)")
    old = usage.summary(core, "2025-01")
    assert old["total_eur"] == 0.5 and old["current"] is False and old["forecast_eur"] is None
    assert old["month_label"] == "Januar 2025"
    assert usage.month_key() in old["months"] and "2025-01" in old["months"]


def test_usage_rows_sync_between_devices(admin):
    core = _core(admin)
    assert "usage_daily" in describe(core.db, "main")  # gleicht sich ab – die Kennung enthält das Gerät


def test_usage_chat_tool_and_trigger(admin):
    core = _core(admin)
    usage.record(core, "mistral", "mistral-medium", None, "", 1_000_000, 100_000)
    ctx = ToolContext(core, _admin_user(core))
    out = asyncio.run(TOOLS_BY_NAME["verbrauch"].handler(ctx))
    assert out["kosten_eur"] == 0.6 and out["anbieter"][0]["name"] == "Mistral AI"
    set_out = asyncio.run(TOOLS_BY_NAME["verbrauch"].handler(ctx, action="budget", budget_eur=20, bei_erreichen="lokal"))
    assert set_out["ok"] and set_out["bei_erreichen"] == "in den Lokal-Modus wechseln"
    import re

    assert re.search(TRIGGERS["System"], "was hat die ki diesen monat gekostet")
    employee = dict(_admin_user(core), role="mitarbeiter")
    assert not TOOLS_BY_NAME["verbrauch"].available(ToolContext(core, employee))


def test_usage_nav_entry_for_admins_only(admin):
    shop = {item["id"]: item for item in admin.get("/api/navigation").json()["items"]}
    assert shop["verbrauch"]["admin"] is True and shop["verbrauch"]["pinned"] is True
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    assert "verbrauch" not in {i["id"] for i in other.get("/api/navigation").json()["items"]}


# --- Leitstand ------------------------------------------------------------------------------------------------------
def test_running_endpoint_lists_only_active_groups(admin):
    core = _core(admin)
    data = admin.get("/api/laeuft").json()
    assert data == {"groups": [], "count": 0}
    progress.register("probe", "Probe", lambda c, u: [{"titel": "Training X", "prozent": 42, "stand": "Schritt 4",
                                                       "link": "#/feintuning"}])
    try:
        data = admin.get("/api/laeuft").json()
        assert data["count"] == 1 and data["groups"][0]["label"] == "Probe"
        assert data["groups"][0]["items"][0]["prozent"] == 42
    finally:
        progress.SOURCES.pop("probe")
    assert "wissen" in progress.SOURCES  # neue Quelle: Dokumente, die gerade eingelesen werden


def test_running_osint_links_point_to_recherche(admin):
    core = _core(admin)
    user = _admin_user(core)
    core.db.x("INSERT INTO osint_cases(id, user_id, kind, target, purpose, status, created_at, expires_at) "
              "VALUES('c1', ?, 'domain', 'beispiel.de', 'pruefung', 'laeuft', ?, ?)", (user["id"], 0, 9e9))
    items = progress._osint(core, user)  # noqa: SLF001
    assert items[0]["link"] == "#/recherche/c1"


# --- Überall-Suche --------------------------------------------------------------------------------------------------
def _seed(core, user_id):
    core.db.x("INSERT INTO conversations(id, user_id, title, channel, created_at, updated_at) "
              "VALUES('k1', ?, 'Urlaubsplanung', 'web', 1, 1)", (user_id,))
    core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES('k1', 'assistant', "
              "'Die Polarstern Logistik liefert nur dienstags. Bitte vorher anrufen.', 2)")
    core.db.x("INSERT INTO todos(title, description, status, priority, creator_id, created_at, updated_at) "
              "VALUES('Vertrag Polarstern prüfen', '', 'offen', 'normal', ?, 3, 3)", (user_id,))
    core.db.x("INSERT INTO notes(user_id, title, content, created_at) VALUES(?, 'Lieferanten', "
              "'Polarstern: Ansprechpartnerin Frau Kühn', 4)", (user_id,))


def test_search_finds_content_across_areas(admin):
    core = _core(admin)
    user = _admin_user(core)
    _seed(core, user["id"])
    data = admin.get("/api/suche", params={"q": "polarstern"}).json()
    keys = [g["key"] for g in data["groups"]]
    assert {"chats", "aufgaben", "notizen"} <= set(keys)
    chat = next(g for g in data["groups"] if g["key"] == "chats")["items"][0]
    assert chat["title"] == "Urlaubsplanung" and "Polarstern Logistik" in chat["snippet"]
    assert chat["link"] == "#/chat/k1" and chat["hint"] == "Ægis"
    # Alle Wörter müssen passen
    assert admin.get("/api/suche", params={"q": "polarstern dienstags"}).json()["total"] == 1
    assert admin.get("/api/suche", params={"q": "x"}).json()["total"] == 0


def test_search_respects_ownership(admin):
    core = _core(admin)
    _seed(core, _admin_user(core)["id"])
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    assert other.get("/api/suche", params={"q": "polarstern"}).json()["total"] == 0


def test_search_includes_knowledge_keyword_hits(admin):
    make_kb(admin)
    data = admin.get("/api/suche", params={"q": "Verpflegungspauschale"}).json()
    wissen = next(g for g in data["groups"] if g["key"] == "wissen")
    assert wissen["items"][0]["link"].startswith("#/quelle/")
    assert "28 Euro" in wissen["items"][0]["snippet"]


def test_search_snippet_and_text():
    text = "a " * 200 + "Hier steht das Stichwort mitten im Satz." + " b" * 200
    out = search.snippet(text, ["stichwort"])
    assert out.startswith("…") and "Stichwort" in out and out.endswith("…")
    data = {"query": "x", "total": 1, "groups": [{"label": "Chats", "items": [
        {"title": "T", "hint": "du", "snippet": "S", "link": "#/chat/1"}]}]}
    assert "https://a.de/#/chat/1" in search.as_text(data, "https://a.de")


def test_search_chat_tool(admin):
    core = _core(admin)
    user = _admin_user(core)
    _seed(core, user["id"])
    out = asyncio.run(TOOLS_BY_NAME["ueberall_suchen"].handler(ToolContext(core, user), query="Kühn"))
    assert out["anzahl"] == 1 and out["treffer"][0]["bereich"] == "Notizen"
    import re

    assert re.search(TRIGGERS["Gedächtnis"], "wo hatten wir über polarstern gesprochen")


# --- Telegram -------------------------------------------------------------------------------------------------------
from .test_team import tg  # noqa: E402,F401 – Fixture
from .test_telegram import update  # noqa: E402


def test_telegram_kosten_budget_and_ueberall(tg):  # noqa: F811
    core, fake = tg
    user = _admin_user(core)
    _seed(core, user["id"])
    usage.record(core, "mistral", "mistral-large", None, "", 2_000_000, 0)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/kosten"))
        await core.telegram.handle_update(update("/budget 25 lokal"))
        await core.telegram.handle_update(update("/ueberall Polarstern"))

    asyncio.run(scenario())
    kosten, budget, found = fake.texts[-3:]
    assert kosten.startswith("Verbrauch & Kosten") and "1,00 €" in kosten
    assert "Monatsbudget gespeichert" in budget and core.get("usage_budget_action") == "lokal"
    assert core.get_float("usage_budget_eur") == 25.0
    assert found.startswith("Überall-Suche „Polarstern“") and "Urlaubsplanung" in found
