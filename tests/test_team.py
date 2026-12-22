"""AI Team (0.49.0): KI-Mitarbeiter mit Avatar, eigener Datenbank, Werkzeugen und Persönlichkeit; Aufträge mit
Zeitbudget, Akten als PDF, „Im Blick behalten“ und Telegram (auch Sprachnachrichten).

Ein Auftrag per Telegram mit Zeitbudget: suchen, Akte als PDF ablegen, Bericht schicken, danach im Blick behalten.
"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.localai.research import research
from aegis.security import hash_password
from aegis.team import avatars, intent, mission
from aegis.team.presets import ROLES, VERA
from aegis.team.service import STAGGER_DAYS, TeamError, TeamService, team

from .conftest import ask, standalone_core
from .test_localai_research import TARGET, world  # noqa: F401 – Fixture
from .test_telegram import FakeTelegram, link, update
from .test_voice import FakeMistral

ANLASS = "Rahmenvertrag Lagerlogistik 2027"


def run(coro):
    return asyncio.run(coro)


async def drive(svc: TeamService) -> None:
    """Ein Takt des KI-Teams und alle Abläufe, die er angestoßen hat."""
    await svc.tick()
    while svc._jobs:
        await asyncio.gather(*list(svc._jobs), return_exceptions=True)


def finish_mission(core, svc: TeamService, task_id: str) -> dict:
    """Standardprüfung → Tiefenrecherche (Fake-Modell) → Akte."""
    run(drive(svc))
    state = json.loads(svc.task_row(task_id)["state"])
    if state.get("research_id"):
        run(research(core).run(state["research_id"]))
        run(drive(svc))
    return svc.task(task_id)


# --- Auftragsverständnis --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, kind, target, minutes", [
    ("finde person Hanna Wendelmoor du hast vier Stunden", "person", "Hanna Wendelmoor", 240),
    ("Such die Firma Nordwind AG raus und behalte sie im Blick", "firma", "Nordwind AG", None),
    ("Prüf mal polarstern-logistik.example, du hast eine halbe Stunde", "domain", "polarstern-logistik.example", 30),
    ("Recherchiere die IP 185.199.108.153 – zwei Stunden", "ip", "185.199.108.153", 120),
    ("Finde alles über die Polarstern Logistik GmbH, du hast 90 Minuten", "firma", "Polarstern Logistik GmbH", 90),
])
def test_missions_are_understood_from_free_text(text, kind, target, minutes):
    found = intent.parse_mission(text)
    assert found is not None, text
    assert (found.kind, found.target, found.minutes) == (kind, target, minutes)


def test_mission_details_and_non_missions():
    found = intent.parse_mission("Finde Person Hanna Wendelmoor wegen Pachtvertrag Hofstelle, du hast 3 Stunden")
    assert found.note.startswith("Pachtvertrag Hofstelle") and found.minutes == 180
    assert intent.parse_mission("Such die Firma Nordwind AG raus und behalte sie im Blick").watch is True
    assert intent.parse_mission("Wie viele Tage Urlaub habe ich?") is None
    assert intent.parse_mission("Finde meine Notizen von gestern") is None
    assert intent.parse_minutes("du hast 20 Stunden") == 720  # gedeckelt
    assert intent.yes("Ja, gern") and intent.yes("jo mach") and not intent.yes("nein danke")
    assert intent.no("Nein danke") and not intent.no("Ja")
    assert intent.addressed("Vera, was hast du über Nordwind?", ["Vera", "Theo"]) == ("Vera", "was hast du über Nordwind?")
    assert intent.addressed("Was macht das Wetter?", ["Vera"]) is None


def test_avatars_are_validated_and_reproducible():
    one, two = avatars.random_avatar("Theo"), avatars.random_avatar("Theo")
    assert one == two and one["hair"] in avatars.HAIR and one["background"] in avatars.BACKGROUNDS
    cleaned = avatars.clean({"hair": "irokese", "accessory": "brille", "skin": "javascript:1"}, "Mia")
    assert cleaned["accessory"] == "brille" and cleaned["hair"] in avatars.HAIR
    assert cleaned["skin"].startswith("#") and "image" not in cleaned
    with pytest.raises(avatars.AvatarError):
        avatars.clean({"image": "data:text/html,<script>x</script>"}, "Mia")
    picture = avatars.clean({"image": "data:image/png;base64,iVBORw0KGgo="}, "Mia")
    assert picture["image"].startswith("data:image/png")
    assert avatars.main_color({"background": "minze"}) == "#12b8c9"


# --- Mitarbeiter --------------------------------------------------------------------------------------------------
def test_vera_is_preconfigured_and_members_can_be_created(admin, core):
    overview = admin.get("/api/team").json()
    vera = overview["agents"][0]
    assert vera["name"] == "Vera" and vera["role"] == "Rechercheagentin" and vera["runtime"] == "lokal"
    assert vera["settings"]["missions"] and vera["avatar"]["character"] == "hacker"
    assert len(vera["tools"]) >= 20 and {"osint_company", "osint_person", "deep_research", "team_auftrag", "web_search"} <= set(vera["tools"])
    assert vera["kb"] and vera["kb"]["name"] == "Team · Vera"  # eigene, verschlüsselte Datenbank
    assert core.kb.get(vera["kb"]["id"])["scope"] == "passend"
    kai = overview["agents"][1]  # Coding-Agent, ebenfalls vorkonfiguriert
    assert kai["name"] == "Kai" and kai["preset"] == "coding" and kai["avatar"]["character"] == "coder"
    assert {"code_datei_schreiben", "code_ausfuehren", "team_notiz", "team_kollege"} <= set(kai["tools"])
    # Vera und Kai kommen nur einmal – auch nicht zurück, wenn man sie löscht
    team(core).seed()
    assert len(admin.get("/api/team").json()["agents"]) == 2
    meta = admin.get("/api/team/meta").json()
    assert set(meta["roles"]) >= {"recherche", "assistenz", "analyse"} and meta["avatar"]["hair"]
    assert "team_auftrag" in [t["name"] for t in meta["tools"]["KI-Team"]]
    # Eigener Mitarbeiter aus der Vorlage „Assistenz“, über die API
    response = admin.post("/api/team/agents", json={"name": "Theo", "preset": "assistenz", "runtime": "api",
                                                     "personality": "Ruhig, präzise, freundlich.",
                                                     "avatar": {"hair": "locken", "accessory": "headset"},
                                                     "tools": ["web_search", "gibt_es_nicht", "save_note"]})
    assert response.status_code == 200, response.text
    theo = response.json()
    assert theo["role"] == ROLES["assistenz"]["role"] and theo["runtime"] == "api"
    assert theo["tools"] == ["web_search", "save_note"] and theo["avatar"]["accessory"] == "headset"
    assert theo["settings"]["missions"] is False and theo["kb"]["name"] == "Team · Theo"
    assert admin.post("/api/team/agents", json={"name": "theo"}).status_code == 409   # Name doppelt
    assert admin.post("/api/team/agents", json={"name": ""}).status_code == 400
    changed = admin.put(f"/api/team/agents/{theo['id']}", json={"enabled": False, "routine": "Postfach sichten",
                                                               "routine_rhythm": "werktags"}).json()
    assert changed["enabled"] is False and changed["routine_rhythm"] == "werktags"
    kb_id = theo["kb"]["id"]
    assert admin.delete(f"/api/team/agents/{theo['id']}?datenbank=true").status_code == 200
    assert core.kb.get(kb_id) is None
    assert admin.delete(f"/api/team/agents/{vera['id']}").status_code == 200
    assert admin.delete(f"/api/team/agents/{kai['id']}").status_code == 200
    team(core).seed()
    assert admin.get("/api/team").json()["agents"] == []


def test_chat_with_a_member_uses_persona_tools_and_own_database(admin, core):
    vera = admin.get("/api/team").json()["agents"][0]
    conv_id = admin.post(f"/api/team/agents/{vera['id']}/chat").json()["conversation_id"]
    assert admin.post(f"/api/team/agents/{vera['id']}/chat").json()["conversation_id"] == conv_id  # eines je Kanal
    svc = team(core)
    prompt = svc.persona_prompt(svc.agent(vera["id"]))
    assert prompt.startswith("Du bist Vera, Rechercheagentin") and "## Deine Persönlichkeit" in prompt
    message, _ = ask(admin, "Was kannst du für mich tun?", conversation=conv_id)
    assert message["meta"]["agent"]["name"] == "Vera"
    conv = admin.get(f"/api/conversations/{conv_id}").json()["conversation"]
    assert conv["agent"]["name"] == "Vera"
    listed = next(c for c in admin.get("/api/conversations").json() if c["id"] == conv_id)
    assert listed["agent_name"] == "Vera"
    # normales Gespräch bleibt Ægis
    plain, _ = ask(admin, "Hallo")
    assert "agent" not in plain["meta"]


def test_member_without_permission_cannot_manage(admin, core, client):
    from .conftest import EMPLOYEE, login_as, make_user

    make_user(admin, EMPLOYEE)
    other = login_as(client.app, EMPLOYEE)
    assert other.get("/api/team").status_code == 200
    assert other.post("/api/team/agents", json={"name": "Mia"}).status_code == 403


# --- Auftrag → Akte → Im Blick behalten ---------------------------------------------------------------------------
def test_mission_runs_standard_check_and_deep_research_and_files_an_akte(world, core):  # noqa: F811
    user, client = world["user"], world["client"]
    svc = team(core)
    svc.seed()
    vera = svc.research_agent()
    task = svc.create_task(user, vera["id"], "firma", TARGET, 60, ANLASS, purpose="lieferantenpruefung")
    assert task["status"] == "wartet" and task["budget_minutes"] == 60
    done = finish_mission(core, svc, task["id"])
    assert done["status"] == "fertig" and done["akte_id"], done
    steps = " ".join(s["text"] for s in done["steps"])
    assert "Standardprüfung" in steps and "Tiefenrecherche läuft" in steps
    akte = client.get(f"/api/team/akten/{done['akte_id']}").json()
    assert akte["subject"] == TARGET and akte["agent"]["name"] == "Vera" and akte["has_pdf"]
    assert "Polarstern" in akte["summary"] and akte["stats"]["sources"] > 0 and akte["stats"]["findings"] > 0
    assert "## Kurzfazit" in akte["markdown"] and "## Arbeitsweise" in akte["markdown"]
    assert akte["read"] is True  # einmal geöffnet
    pdf = client.get(f"/api/team/akten/{done['akte_id']}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 20000
    # in Veras Datenbank abgelegt
    docs = core.kb.documents(vera["kb_id"])
    assert any("Polarstern" in d["filename"] for d in docs), docs
    # Akten-Liste mit Filter und Suche
    assert done["akte_id"] in [a["id"] for a in client.get("/api/team/akten?q=Polarstern").json()]
    assert client.get("/api/team/akten?art=person").json() == []
    # Im Blick behalten: Beobachtung übernimmt die bekannten Funde
    watch = client.post("/api/team/watches", json={"task_id": task["id"]}).json()
    assert watch["target"] == TARGET and watch["rounds"] == 1 and watch["enabled"]
    assert watch["next_run"] > now() + 0.9 * 86400  # erste Runde nach einem Tag
    row = core.db.one("SELECT known FROM team_watches WHERE id = ?", (watch["id"],))
    known = json.loads(row["known"])
    assert len(known) > 10
    # Runde 2: fällig, neuer Ansatz; Funde zur Hälfte „vergessen“ → als neu erkannt
    core.db.x("UPDATE team_watches SET next_run = ?, known = ? WHERE id = ?",
              (now() - 1, json.dumps(known[: len(known) // 2]), watch["id"]))
    run(drive(svc))
    second = core.db.one("SELECT * FROM team_tasks WHERE watch_id = ? AND round = 2", (watch["id"],))
    assert second is not None
    assert json.loads(second["state"]).get("approach")  # neuer Suchansatz
    done2 = finish_mission(core, svc, second["id"])
    assert done2["status"] == "fertig"
    akte2 = svc.akte(done2["akte_id"], user)
    assert akte2["round"] == 2 and akte2["new_count"] > 0 and "Neu seit der letzten Runde" in akte2["markdown"]
    after = svc.watch(watch["id"], user)
    assert after["rounds"] == 2 and after["next_run"] > now() + (STAGGER_DAYS[1] - 0.1) * 86400
    # Akte-Zeitleiste über beide Runden
    full = client.get(f"/api/team/akten/{done2['akte_id']}").json()
    assert len(full.get("timeline") or []) == 2
    # Stopp: Beobachtung aus
    assert client.patch(f"/api/team/watches/{watch['id']}", json={"enabled": False}).json()["enabled"] is False


def test_tasks_wait_until_the_computer_is_on(admin, core, monkeypatch):
    core.set("osint_enabled", "1")
    svc = team(core)
    vera = admin.get("/api/team").json()["agents"][0]
    response = admin.post(f"/api/team/agents/{vera['id']}/tasks",
                          json={"kind": "firma", "target": "Nordwind AG", "hours": 2, "note": ANLASS})
    assert response.status_code == 200, response.text
    task = response.json()
    assert task["budget_minutes"] == 120

    async def off(fresh=False):
        return {"lokal": False, "model": "qwen3:8b", "reason": "Der lokale Rechner ist gerade aus.", "nodes": []}

    monkeypatch.setattr(svc, "compute", off)
    run(drive(svc))
    waiting = svc.task(task["id"])
    assert waiting["status"] == "wartet" and waiting["phase"] == "rechner"
    assert "Rechner" in waiting["phase_label"]
    # Personenprüfung ohne Anlass: nein
    bad = admin.post(f"/api/team/agents/{vera['id']}/tasks", json={"kind": "person", "target": "Hanna Wendelmoor"})
    assert bad.status_code == 400 and "Anlass" in bad.json()["detail"]
    # Abbrechen
    assert admin.post(f"/api/team/tasks/{task['id']}/stop", json={"cancel": True}).json()["status"] == "abgebrochen"


def test_watch_intervals_are_staggered():
    assert [TeamService.interval_days("gestaffelt", r) for r in range(1, 7)] == [1, 3, 7, 14, 30, 30]
    assert TeamService.interval_days("taeglich", 5) == 1


# --- Telegram -----------------------------------------------------------------------------------------------------
@pytest.fixture
def tg(config):
    fake = FakeTelegram()
    mistral = FakeMistral(transcript="Vera, finde die Firma Nordwind AG wegen Lieferantenprüfung, du hast zwei Stunden")

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.mistral.ai":
            return mistral(request)
        return fake(request)

    core = standalone_core(config, httpx.MockTransport(route))
    core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
              ("admin@firma.de", "Ada Admin", hash_password("Sehr-Geheim-2026"), "admin", now()))
    for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                       "embed_provider": "lokal", "embed_model": "hash-384", "osint_enabled": "1",
                       "mistral_api_key": "mistral-test-key", "telegram_voice_reply": "0",
                       "public_base_url": "https://aegis.firma.de"}.items():
        core.set(key, value)
    link(core, "admin@firma.de", 111)
    yield core, fake
    core.close()


def test_telegram_person_mission_asks_for_reason_then_starts(tg):
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Finde Person Hanna Wendelmoor, du hast vier Stunden"))
        await core.telegram.handle_update(update("Pachtvertrag Hofstelle, Termin am 28.11."))
        await core.telegram.handle_update(update("Sie wohnt in Dörpstedt und steht auf www.hofgut-wendelmoor.de"))

    run(scenario())
    assert "Was ist der geschäftliche Anlass" in fake.texts[0] and fake.texts[0].startswith("Vera:")
    assert "Anhaltspunkte" in fake.texts[1] and "Websites" in fake.texts[1]  # Rückfrage nach Ort und Websites
    assert "Verstanden – ich recherchiere nach Hanna Wendelmoor" in fake.texts[2] and "4 Stunden" in fake.texts[2]
    assert "erst die Standardprüfung, dann die Tiefenrecherche".lower() in fake.texts[2].lower()
    assert "Dörpstedt" in fake.texts[2] and not any(ch in "".join(fake.texts) for ch in "🕵👁⏸🗂🤝")
    task = core.db.one("SELECT * FROM team_tasks")
    assert (task["kind"], task["target"], task["budget_minutes"], task["channel"]) == \
        ("person", "Hanna Wendelmoor", 240, "telegram")
    assert task["note"].startswith("Pachtvertrag Hofstelle")
    hints = json.loads(task["state"])["hints"]
    assert hints["ort"] == "Dörpstedt" and hints["websites"] == ["https://www.hofgut-wendelmoor.de"]
    assert core.db.val("SELECT count(*) FROM audit_log WHERE action = 'team_task'") == 1


def test_telegram_voice_message_goes_to_vera(tg):
    core, fake = tg
    fake.files["V1"] = b"OggS-sprachnachricht"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update(voice={"file_id": "V1", "duration": 4, "mime_type": "audio/ogg"}))

    run(scenario())
    assert fake.texts[0].startswith("🎙 „Vera, finde die Firma Nordwind AG")
    assert "zur Firma Nordwind AG" in fake.texts[1] and "2 Stunden" in fake.texts[1]
    task = core.db.one("SELECT * FROM team_tasks")
    assert task["kind"] == "firma" and task["purpose"] == "lieferantenpruefung" and task["budget_minutes"] == 120


def test_telegram_report_pdf_and_watch_question(tg):
    core, fake = tg
    svc = team(core)
    svc.seed()
    vera = svc.research_agent()
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    task = svc.create_task(user, vera["id"], "firma", "Nordwind AG", 30, ANLASS, channel="telegram",
                           purpose="lieferantenpruefung")
    svc.save_state(task["id"], status="laeuft", phase="akte", started_at=now() - 1800)

    async def scenario():
        await core.telegram.start(poll=False)
        await mission.finish(svc, task["id"])
        await core.telegram.handle_update(update("Ja, bitte"))
        await core.telegram.handle_update(update("/team"))
        await core.telegram.handle_update(update("Hör auf, Nordwind AG zu beobachten"))

    run(scenario())
    report = next(t for t in fake.texts if "Meine Akte zu Nordwind AG" in t)
    assert report.startswith("<b>Vera:</b>") and "🗂" not in report
    assert "Kurzfazit" in report and "https://aegis.firma.de/#/akten/" in report
    assert fake.documents and fake.documents[0][0].startswith("Akte Nordwind AG") and b"%PDF" in fake.documents[0][1]
    assert any("Soll ich Nordwind AG im Blick behalten?" in t for t in fake.texts)
    assert any("ich behalte Nordwind AG im Blick" in t for t in fake.texts)
    assert any("Dein KI-Team" in t and "Vera" in t and "Im Blick" in t for t in fake.texts)
    assert any("beobachte Nordwind AG nicht mehr" in t for t in fake.texts)
    watch = core.db.one("SELECT * FROM team_watches")
    assert watch["target"] == "Nordwind AG" and watch["enabled"] == 0 and watch["channel"] == "telegram"


def test_telegram_messages_without_mission_still_go_to_aegis(tg):
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Wie spät ist es?"))

    run(scenario())
    assert core.db.val("SELECT count(*) FROM team_tasks") == 0
    conv = core.db.one("SELECT * FROM conversations")
    assert conv["agent_id"] == "" and conv["channel"] == "telegram"


def test_telegram_member_addressed_by_name_answers_in_own_conversation(tg):
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Vera, was kannst du alles?"))
        await core.telegram.handle_update(update("Und was ist der Unterschied zu Ægis?"))

    run(scenario())
    vera = team(core).research_agent()
    conv = core.db.one("SELECT * FROM conversations WHERE agent_id = ?", (vera["id"],))
    assert conv and conv["channel"] == "telegram"
    assert core.db.val("SELECT count(*) FROM messages WHERE conversation_id = ?", (conv["id"],)) == 2
    assert fake.texts[0].startswith("Vera") or "Vera" in fake.texts[0]
    # Folgefrage ohne Namen geht wieder an Ægis
    assert core.db.val("SELECT count(*) FROM conversations WHERE agent_id = ''") == 1


# --- Chat-Werkzeuge -----------------------------------------------------------------------------------------------
def test_team_tools_in_chat(admin, core):
    core.set("osint_enabled", "1")
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user)

    def call(tool, **kwargs):
        return run(TOOLS_BY_NAME[tool].handler(ctx, **kwargs))

    started = call("team_auftrag", art="firma", ziel="Nordwind AG", stunden=1.5, anlass=ANLASS,
                   im_blick_behalten=True)
    assert started["gestartet"], started
    assert started["mitarbeiter"] == "Vera" and started["minuten"] == 90
    assert json.loads(core.db.val("SELECT state FROM team_tasks WHERE id = ?", (started["auftrag"],)))[
        "watch_requested"]
    assert call("team_auftrag", art="person", ziel="Hanna Wendelmoor")["gestartet"] is False
    status = call("team_status")
    assert status["mitarbeiter"][0]["name"] == "Vera" and status["laufend"][0]["ziel"] == "Nordwind AG"
    created = call("team_mitarbeiter", aktion="anlegen", name="Mia", rolle="analyse")
    assert created["ok"] and created["angelegt"] == "Mia"
    assert {a["name"] for a in call("team_mitarbeiter")["mitarbeiter"]} == {"Vera", "Kai", "Mia"}
    assert call("team_akten")["akten"] == []
    assert call("team_im_blick")["beobachtungen"] == []
    with pytest.raises(TeamError):
        team(core).create_task(user, "gibt-es-nicht", "firma", "X AG")


def test_presets_only_use_existing_tools():
    for role in ROLES.values():
        assert all(t in TOOLS_BY_NAME for t in role["tools"]), role["label"]
    assert VERA["name"] == "Vera" and VERA["settings"]["missions"]


# --- 0.49.1: eine Vera auf allen Geräten, Abgleich holt nach dem Update des Pi nach -----------------------------
from .test_sync import move_and_pair, pi, pi_admin, sync  # noqa: E402,F401 – Fixture


def _veras(client) -> list[dict]:
    return client.app.state.core.db.q("SELECT id, name, kb_id FROM team_agents WHERE preset = 'recherche'")


def test_vera_has_one_id_everywhere_and_duplicates_are_cleaned_up(admin):
    core = admin.app.state.core
    svc = team(core)
    svc.seed()
    assert [v["id"] for v in _veras(admin)] == ["vera"], "feste Kennung für die Vorlage"
    # So sah es nach 0.49.0 aus: Mac und PC hatten je eine eigene Vera angelegt, der Abgleich brachte sie zusammen
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    twin = svc.create_agent(user, {"preset": "recherche", "name": "Vera Mac"}, seed=True)
    busy = svc.create_agent(user, {"preset": "recherche", "name": "Vera PC"}, seed=True)
    core.db.x("UPDATE team_agents SET name = 'Vera' WHERE id IN (?, ?)", (twin["id"], busy["id"]))
    twin_kb = twin["kb_id"]
    assert twin_kb and core.kb.get(twin_kb)
    core.db.x("INSERT INTO team_tasks(id, agent_id, user_id, kind, target, status, created_at) VALUES(?,?,?,?,?,?,?)",
              ("t-busy", busy["id"], user["id"], "firma", "Nordwind AG", "fertig", 1.0))
    assert len(_veras(admin)) == 3
    assert svc.dedupe_seeded() == 2
    left = {v["id"] for v in _veras(admin)}
    assert left == {busy["id"]}, "die mit Arbeit bleibt, die leeren Doppelten gehen"
    assert core.kb.get(twin_kb) is None, "ihre leere Datenbank geht mit"
    assert svc.dedupe_seeded() == 0


def test_paired_device_gets_vera_from_the_pi_instead_of_seeding_its_own(admin, pi):  # noqa: F811
    move_and_pair(admin, pi)
    mac_core = admin.app.state.core
    mac_core.db.x("DELETE FROM settings WHERE key = 'team_seeded'")
    with quiet_sync(mac_core):
        mac_core.db.x("DELETE FROM team_agents")
    team(mac_core).seed()
    assert _veras(admin) == [], "gekoppeltes Gerät legt keine eigene Vera an"
    pi_client = pi_admin(pi)
    pi_core = pi_client.app.state.core
    pi_core.db.x("DELETE FROM settings WHERE key = 'team_seeded'")
    team(pi_core).seed()
    sync(admin)
    assert [v["id"] for v in _veras(admin)] == ["vera"]


def test_new_pi_version_triggers_a_full_check(admin, pi):  # noqa: F811
    move_and_pair(admin, pi)
    svc = admin.app.state.core.sync
    sync(admin)
    row = svc.client()
    assert row["hub_version"], "der Pi nennt seine Version beim Abgleich"
    admin.app.state.core.db.x("UPDATE sync_client SET last_full = ?, full_version = 99 WHERE id = 1", (time.time(),))
    assert not svc.full_due()
    admin.app.state.core.db.x("UPDATE sync_client SET hub_version = '0.48.1' WHERE id = 1")
    sync(admin)
    assert svc.client()["hub_version"] != "0.48.1"
    assert svc.full_due(), "nach einem Update des Pi holt das Gerät einmal alles nach"


def quiet_sync(core):
    from aegis.sync import quiet

    return quiet(core.db)


def test_paired_device_shows_the_pi_bot_and_gets_link_codes_from_the_pi(admin, pi, monkeypatch):  # noqa: F811
    """Vorher: Auf dem Mac hieß es „Bot nicht eingerichtet“ und ein dort erzeugter Code war dem Bot auf dem Pi
    unbekannt (Codes reisen nicht mit)."""
    move_and_pair(admin, pi)
    pi_core = pi.app.state.core
    monkeypatch.setattr(pi_core.telegram, "running", True, raising=False)
    monkeypatch.setattr(pi_core.telegram, "username", "aegis_test_bot", raising=False)
    status = admin.get("/api/telegram/status").json()
    assert status["running"] is True and status["username"] == "aegis_test_bot" and status["ort"] == "pi"
    link = admin.post("/api/me/telegram-link")
    assert link.status_code == 200, link.text
    code = link.json()["code"]
    assert link.json()["bot_username"] == "aegis_test_bot"
    assert pi_core.db.one("SELECT * FROM telegram_links WHERE code = ?", (code,)), "der Pi kennt den Code"
    assert not admin.app.state.core.db.one("SELECT * FROM telegram_links WHERE code = ?", (code,))


def test_device_long_polls_do_not_block_the_pi_update():
    from aegis.app import InFlightMiddleware

    assert "/api/lokal/knoten/poll" in InFlightMiddleware._IGNORE
