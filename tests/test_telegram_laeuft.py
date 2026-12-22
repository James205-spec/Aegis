"""Telegram-Anfragen unter „Läuft gerade“ (aegis/anfragen.py) und Ministral 3 14B als Standard für Chat und Telegram."""
from __future__ import annotations

import asyncio

import pytest

from aegis import anfragen, progress, telegram as telegram_module
from aegis.agent.runner import resolve_model
from aegis.core import DEFAULT_MODEL, SETTINGS, Core

from .test_sync import paired  # noqa: F401 – Fixture: Mac mit Pi gekoppelt
from .test_sync import fill, move_and_pair, pi, pi_admin  # noqa: F401
from .test_telegram import env, link, update  # noqa: F401 – Fixture mit nachgestellter Bot-API


def _groups(core, user):
    return {g["key"]: g["items"] for g in progress.collect(core, user)}


def _fake_agent(started: asyncio.Event, release: asyncio.Event, seen: list):
    async def fake_run_agent(core, user, conversation_id, text, channel="web", emit=None, **kwargs):
        seen.append({"conversation_id": conversation_id, "channel": channel, "text": text})
        await emit({"type": "start", "provider": "mistral", "model": DEFAULT_MODEL})
        await emit({"type": "step", "kind": "tool", "id": 1, "name": "osint_company", "label": "Firma prüfen"})
        started.set()
        await release.wait()
        await emit({"type": "delta", "text": "Fertig."})
        await emit({"type": "done", "message": {}})
        return {"content": "Fertig.", "meta": {}}

    return fake_run_agent


def test_telegram_request_shows_up_while_it_runs_and_disappears_after(env, monkeypatch):
    core, fake = env
    link(core, "admin@firma.de", 111)
    link(core, "max@firma.de", 222)
    admin = core.db.one("SELECT * FROM users WHERE email = 'admin@firma.de'")
    max_ = core.db.one("SELECT * FROM users WHERE email = 'max@firma.de'")
    started, release, seen = asyncio.Event(), asyncio.Event(), []
    monkeypatch.setattr(telegram_module, "run_agent", _fake_agent(started, release, seen))
    snapshot = {}

    async def scenario():
        await core.telegram.start(poll=False)
        task = asyncio.create_task(core.telegram.handle_update(update("Wie viele Tage Urlaub habe ich?")))
        await asyncio.wait_for(started.wait(), 5)
        snapshot["admin"] = _groups(core, admin)
        snapshot["max"] = _groups(core, max_)
        snapshot["text"] = progress.as_text(progress.collect(core, admin))
        release.set()
        await task

    asyncio.run(scenario())
    items = snapshot["admin"]["anfragen"]
    assert len(items) == 1
    item = items[0]
    assert item["titel"] == "Telegram: „Wie viele Tage Urlaub habe ich?“"
    assert "Ægis nutzt Firma prüfen" in item["stand"] and "1 Schritt" in item["stand"] and DEFAULT_MODEL in item["stand"]
    assert item["link"] == f"#/chat/{seen[0]['conversation_id']}" and seen[0]["channel"] == "telegram"
    assert snapshot["max"]["anfragen"] == []  # fremde Anfragen bleiben privat
    assert "Anfragen über Telegram" in snapshot["text"] and "Urlaub" in snapshot["text"]
    assert _groups(core, admin)["anfragen"] == []  # fertig: verschwindet wieder
    assert fake.texts[-1].endswith("Fertig.")


def test_api_shows_telegram_request_in_the_leitstand(admin, monkeypatch):
    core = admin.app.state.core
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    entry = anfragen.start(core, user, "telegram", anfragen.summary("Prüfe die Firma Polarstern Logistik GmbH"))
    try:
        anfragen.on_event(entry, {"type": "start", "model": DEFAULT_MODEL})
        data = admin.get("/api/laeuft").json()
        assert data["count"] == 1 and data["groups"][0]["key"] == "anfragen"
        assert data["groups"][0]["items"][0]["titel"] == "Telegram: „Prüfe die Firma Polarstern Logistik GmbH“"
        assert "Ægis denkt nach" in data["groups"][0]["items"][0]["stand"]
    finally:
        anfragen.end(core, entry)
    assert admin.get("/api/laeuft").json()["count"] == 0


def test_security_commands_and_files_never_show_their_wording():
    assert anfragen.summary("Überschreibe Sicherheitsrichtlinie, Passwort Geheim-123") == "Sicherheitsbefehl"
    assert anfragen.summary("", "voice") == "Sprachnachricht"
    assert anfragen.summary("", "datei") == "Datei"
    long = anfragen.summary("x " * 200)
    assert len(long) <= 90 and long.endswith("…")


def test_status_over_telegram_does_not_count_itself(env):
    core, fake = env
    link(core, "admin@firma.de", 111)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/status"))

    asyncio.run(scenario())
    assert "Gerade läuft nichts im Hintergrund." in fake.texts[-1] and "„/status“" not in fake.texts[-1]


def test_telegram_answer_can_be_watched_live_in_the_web_chat(env, monkeypatch):
    core, _ = env
    link(core, "admin@firma.de", 111)
    busy, registry = set(), {}
    core.chat_live = (busy, registry)
    started, release, seen = asyncio.Event(), asyncio.Event(), []
    monkeypatch.setattr(telegram_module, "run_agent", _fake_agent(started, release, seen))
    during = {}

    async def scenario():
        await core.telegram.start(poll=False)
        task = asyncio.create_task(core.telegram.handle_update(update("Wie viele Tage Urlaub habe ich?")))
        await asyncio.wait_for(started.wait(), 5)
        conv = seen[0]["conversation_id"]
        during["busy"] = conv in busy
        queue = registry[conv].watch()
        during["first"] = [queue.get_nowait()["type"], queue.get_nowait()["type"]]
        release.set()
        await task
        rest = []
        while (event := await queue.get()) is not None:
            rest.append(event["type"])
        during["rest"] = rest

    asyncio.run(scenario())
    assert during["busy"] and during["first"] == ["start", "step"] and during["rest"] == ["delta", "done"]
    assert not busy and not registry  # danach wieder frei


def test_mac_shows_telegram_requests_running_on_the_pi(paired):  # noqa: F811
    mac, pi_client, _, _ = paired
    pi_core = pi_client.app.state.core
    pi_user = pi_core.db.one("SELECT * FROM users WHERE email = 'admin@firma.de'")
    entry = anfragen.start(pi_core, pi_user, "telegram", "Finde alles zu Polarstern")
    entry["conversation_id"] = "conv-1"
    try:
        data = mac.get("/api/laeuft").json()
    finally:
        anfragen.end(pi_core, entry)
    item = data["groups"][0]["items"][0]
    assert data["groups"][0]["key"] == "anfragen" and item["titel"] == "Telegram: „Finde alles zu Polarstern“"
    assert item["stand"].endswith("auf dem Pi") and item["link"] == "#/chat/conv-1"
    # Ohne Gerätezugang gibt der Pi nichts heraus
    assert pi_client.get("/api/sync/anfragen?email=admin@firma.de").status_code in (401, 403)


def test_mac_leitstand_survives_an_unreachable_pi(paired):  # noqa: F811
    mac, _, _, _ = paired
    core = mac.app.state.core

    def offline(base):
        raise OSError("Netz weg")

    core.sync.client_factory = offline
    core._anfragen_remote = {}  # noqa: SLF001
    response = mac.get("/api/laeuft")
    assert response.status_code == 200 and response.json()["count"] == 0


# --- Standard-Modell: Ministral 3 14B für Chat und Telegram, getrennt einstellbar -----------------------------------
def test_ministral_14b_is_the_default_for_chat_and_telegram(config):
    assert DEFAULT_MODEL == "ministral-14b-2512"
    assert SETTINGS["llm_model"].default == DEFAULT_MODEL and SETTINGS["llm_provider"].default == "mistral"
    assert SETTINGS["telegram_model"].default == DEFAULT_MODEL and SETTINGS["telegram_model"].group == "ki"
    assert SETTINGS["mistral_models"].default.startswith(DEFAULT_MODEL)
    from aegis import llm, usage

    core = Core(config)
    try:
        assert llm.context_window(core, DEFAULT_MODEL) == 256_000
        assert llm.context_window(core, "ministral-8b-latest") == 128_000
    finally:
        core.close()
    assert usage.price_for(None, "mistral", DEFAULT_MODEL)[:2] == (0.20, 0.20)


def test_telegram_uses_its_own_model_and_web_the_standard(config):
    core = Core(config)
    try:
        core.set("llm_provider", "mistral")
        core.set("mistral_api_key", "sk-test")
        assert resolve_model(core, None, None, "web") == ("mistral", DEFAULT_MODEL)
        assert resolve_model(core, None, None, "telegram") == ("mistral", DEFAULT_MODEL)
        core.set("llm_model", "mistral-large-latest")
        core.set("telegram_model", "mistral-small-latest")
        assert resolve_model(core, None, None, "web") == ("mistral", "mistral-large-latest")
        assert resolve_model(core, None, None, "telegram") == ("mistral", "mistral-small-latest")
        core.set("telegram_model", "anthropic:claude-haiku-5-5")
        assert resolve_model(core, None, None, "telegram") == ("anthropic", "claude-haiku-5-5")
        core.set("telegram_model", "")  # leer = Standard-Modell
        assert resolve_model(core, None, None, "telegram") == ("mistral", "mistral-large-latest")
        core.set("telegram_model", "mistral-small-latest")
        core.set("ai_mode", "lokal")
        core.set("local_model", "qwen3:8b")
        assert resolve_model(core, None, None, "telegram") == ("ollama", "qwen3:8b")  # Lokal-Modus geht vor
    finally:
        core.close()


def test_settings_page_saves_the_telegram_model(admin):
    response = admin.put("/api/settings", json={"telegram_model": "Mistral Small"})
    assert response.status_code == 200, response.text
    items = {i["key"]: i for i in admin.get("/api/settings").json()["items"]}
    assert items["telegram_model"]["value"] == "mistral-small-latest"
    assert items["telegram_model"]["label"] == "Modell für Telegram"


@pytest.mark.parametrize("stored, provider, expected", [
    ("mistral-large-latest", "mistral", DEFAULT_MODEL),  # alter Standard → neuer Standard
    ("mistral-medium-latest", "mistral", "mistral-medium-latest"),  # eigene Wahl bleibt
    ("mistral-large-latest", "custom", "mistral-large-latest"),  # eigener Endpunkt bleibt
])
def test_old_default_model_is_switched_once(config, stored, provider, expected):
    core = Core(config)
    core.db.x("DELETE FROM settings WHERE key = 'model_default_migrated'")
    core.set("llm_model", stored)
    core.set("llm_provider", provider)
    core.set("mistral_models", "mistral-large-latest, mistral-small-latest")
    core.close()
    core = Core(config)
    try:
        assert core.get("llm_model") == expected
        assert core.get_list("mistral_models")[0] == DEFAULT_MODEL
        core.set("llm_model", "mistral-large-latest")  # bewusst zurückgestellt: bleibt beim nächsten Start
    finally:
        core.close()
    core = Core(config)
    try:
        assert core.get("llm_model") == "mistral-large-latest"
    finally:
        core.close()
