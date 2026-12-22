"""Ægis im Chat steuern (aegis/agent/control.py): alle Funktionen als Werkzeuge, Rückfragen vor riskanten Aktionen,
keine Geheimnisse durch das Sprachmodell, Rechte wie in der Oberfläche."""
from __future__ import annotations

import asyncio
import io
import json

import pytest

from aegis.agent import control
from aegis.agent.runner import create_conversation, system_prompt
from aegis.agent.tools import SECRET_MIME, TOOLS, TOOLS_BY_NAME, ToolContext, _find_file, tools_for
from aegis.db import now

from .conftest import EMPLOYEE, ask, login_as, make_user


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def ctx(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    out = ToolContext(core=core, user=user, conversation_id=conv["id"])
    say(out, "Hallo Ægis")
    return out


def say(ctx: ToolContext, text: str) -> None:
    """Simuliert eine neue Nachricht des Nutzers im Gespräch."""
    ctx.core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                  (ctx.conversation_id, "user", text, "{}", now()))


def call(ctx: ToolContext, tool_name: str, /, **args) -> dict:
    return run(TOOLS_BY_NAME[tool_name].handler(ctx, **args))


def confirmed(ctx: ToolContext, tool_name: str, /, **args) -> dict:
    """Erster Aufruf → Rückfrage, der Nutzer sagt „ja“, zweiter Aufruf mit Bestätigung."""
    first = call(ctx, tool_name, **args)
    assert first.get("ausgefuehrt") is False and first["rueckfrage"], first
    say(ctx, "Ja, bitte.")
    return call(ctx, tool_name, **args, bestaetigung=True)


# --- Abdeckung -----------------------------------------------------------------------------------
def test_every_ui_area_has_chat_tools():
    names = {t.name for t in TOOLS}
    expected = {
        # vorher schon da
        "create_todo", "schedule_task", "osint_company", "whatsapp_contact", "ai_radar", "remember",
        # neu: jede Funktion der Oberfläche auch im Chat
        "my_day", "notifications", "update_profile", "telegram_connect", "manage_memories", "push_devices",
        "manage_conversations", "delete_todo", "todo_comments", "manage_scheduled_task", "system_status", "speak_text",
        "show_settings", "change_settings", "test_ai_model", "api_keys", "manage_skills", "manage_tools", "audit_log",
        "manage_users", "sync_control", "osint_cases", "osint_dossier_manage", "osint_clean_file", "osint_admin",
        "whatsapp_manage_contact", "whatsapp_drafts", "whatsapp_my_analysis", "whatsapp_chats", "whatsapp_auto",
        "wellbeing", "ai_radar_manage",
    }
    assert expected <= names
    assert len(names) == len(TOOLS)  # keine doppelten Namen
    for tool in TOOLS:  # jedes Schema ist gültiges JSON-Schema-Objekt mit Beschreibung
        assert tool.description and tool.parameters["type"] == "object"
        json.dumps(tool.schema(), ensure_ascii=False)


def test_admin_tools_are_hidden_from_employees(admin, core):
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    names = {t.name for t in tools_for(ToolContext(core=core, user=employee))}
    for admin_only in ("show_settings", "change_settings", "manage_users", "api_keys", "audit_log", "manage_tools",
                       "manage_skills", "sync_control", "osint_admin"):
        assert admin_only not in names
    assert {"my_day", "notifications", "wellbeing", "whatsapp_chats", "delete_todo"} <= names
    assert "osint_cases" not in names  # OSINT ist für Mitarbeitende standardmäßig nicht freigegeben
    admin_user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    assert {"manage_users", "change_settings", "osint_cases"} <= {t.name for t in tools_for(ToolContext(core=core, user=admin_user))}


def test_system_prompt_says_everything_works_in_chat(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    prompt = system_prompt(core, user, "web", [], [], {t.name for t in TOOLS})
    assert "Alles, was Ægis in der Oberfläche kann, kannst du auch hier im Chat" in prompt
    assert "bestaetigung=true" in prompt


# --- Rückfrage -----------------------------------------------------------------------------------
def test_risky_action_needs_a_later_yes_from_the_user(ctx):
    todo = call(ctx, "create_todo", title="Altes Angebot ablegen")
    first = call(ctx, "delete_todo", id=todo["id"])
    assert first["ausgefuehrt"] is False and "Altes Angebot ablegen" in first["rueckfrage"]
    # Das Modell bestätigt im selben Schritt selbst: zählt nicht
    again = call(ctx, "delete_todo", id=todo["id"], bestaetigung=True)
    assert again["ausgefuehrt"] is False
    assert ctx.core.db.one("SELECT id FROM todos WHERE id = ?", (todo["id"],))
    say(ctx, "Ja, lösch sie.")
    done = call(ctx, "delete_todo", id=todo["id"], bestaetigung=True)
    assert "gelöscht" in done["erledigt"]
    assert not ctx.core.db.one("SELECT id FROM todos WHERE id = ?", (todo["id"],))


def test_no_or_other_arguments_do_not_execute(ctx):
    todo = call(ctx, "create_todo", title="Behalten")
    other = call(ctx, "create_todo", title="Auch behalten")
    call(ctx, "delete_todo", id=todo["id"])
    say(ctx, "Ja")
    # Bestätigung gilt nur für genau diese Aktion mit genau diesen Angaben
    assert call(ctx, "delete_todo", id=other["id"], bestaetigung=True)["ausgefuehrt"] is False
    call(ctx, "delete_todo", id=todo["id"])
    say(ctx, "Nein, doch nicht.")
    assert call(ctx, "delete_todo", id=todo["id"], bestaetigung=True)["abgebrochen"] is True
    # ohne bestaetigung=true wird auch nach „ja“ nicht gelöscht
    call(ctx, "delete_todo", id=todo["id"])
    say(ctx, "ja")
    assert call(ctx, "delete_todo", id=todo["id"])["ausgefuehrt"] is False
    assert ctx.core.db.val("SELECT count(*) FROM todos") == 2


def test_scheduled_tasks_never_run_risky_actions(ctx):
    ctx.channel = "auftrag"
    todo = call(ctx, "create_todo", title="Nicht anfassen")
    assert "geplanten Auftrag" in call(ctx, "delete_todo", id=todo["id"], bestaetigung=True)["fehler"]


# --- Einstellungen & Schlüssel -------------------------------------------------------------------
def test_settings_show_and_change_with_confirmation(ctx):
    overview = call(ctx, "show_settings")
    assert "ki" in overview["bereiche"] and "intern" not in overview["bereiche"]
    ki = call(ctx, "show_settings", group="ki")
    assert any(s["einstellung"] == "temperature" for s in ki["einstellungen"])
    keys = call(ctx, "show_settings", group="mistral")["einstellungen"]
    assert next(s for s in keys if s["einstellung"] == "mistral_api_key")["wert"] == "fehlt"
    result = confirmed(ctx, "change_settings", values={"company_name": "Nordlicht GmbH", "temperature": "0.2"})
    assert set(result["geaendert"]) == {"Firmenname", "Temperatur"}
    assert ctx.core.get("company_name") == "Nordlicht GmbH"
    audit = ctx.core.db.one("SELECT detail FROM audit_log WHERE action = 'settings_changed' ORDER BY id DESC")
    assert "company_name" in audit["detail"]
    assert "Unbekannte" in call(ctx, "change_settings", values={"disabled_tools": "[]"})["fehler"]
    bad = confirmed(ctx, "change_settings", values={"agent_max_steps": "viele"})
    assert "ganze Zahl" in bad["fehler"]


def test_secrets_are_never_taken_in_chat(ctx):
    refused = call(ctx, "change_settings", values={"mistral_api_key": "sk-geheim"})
    assert "nimmt Ægis im Chat bewusst nicht an" in refused["fehler"]
    assert ctx.core.get("mistral_api_key") == ""
    assert "nicht an" in call(ctx, "api_keys", action="setzen", key="mistral_api_key")["fehler"]
    ctx.core.set("mistral_api_key", "sk-test-1234567890abcd")
    overview = call(ctx, "api_keys")
    dump = json.dumps(overview, ensure_ascii=False)
    assert "sk-test" not in dump and "abcd" not in dump
    mistral = next(k for k in overview["schluessel"] if k["schluessel"] == "mistral_api_key")
    assert mistral["zustand"] == "gesetzt"


# --- Benutzer ------------------------------------------------------------------------------------
def test_create_user_puts_password_only_into_a_file(ctx, admin):
    result = confirmed(ctx, "manage_users", action="anlegen", name="Paula Praktikantin", email="paula@firma.de",
                       role="Mitarbeiter")
    assert result["angelegt"] == "paula@firma.de"
    file_info = ctx.files[-1]
    assert file_info["mime"] == SECRET_MIME and file_info["url"] == result["zugangsdaten"]
    text = bytes(ctx.core.db.val("SELECT content FROM files WHERE id = ?", (file_info["id"],))).decode()
    password = text.split("Startpasswort: ", 1)[1].split("\n", 1)[0]
    assert password not in json.dumps(result, ensure_ascii=False)  # das Modell sieht es nie
    stored = ctx.core.db.val("SELECT password_hash FROM users WHERE email = 'paula@firma.de'")
    assert password not in stored and stored.startswith("$argon2")
    paula = login_as(admin.app, {"email": "paula@firma.de", "password": password})
    assert paula.get("/api/me").json()["name"] == "Paula Praktikantin"
    # Zugangsdaten lassen sich nicht in Wissensdatenbanken oder auf den Rechner weiterreichen
    assert _find_file(ctx, "Zugang Paula Praktikantin.txt") is None
    assert _find_file(ctx, None) is None


def test_change_role_deactivate_and_reset_password(ctx, admin):
    make_user(admin, EMPLOYEE)
    assert "Teamleitung" in confirmed(ctx, "manage_users", action="aendern", account="max@firma.de",
                                      role="manager")["erledigt"]
    assert ctx.core.db.val("SELECT role FROM users WHERE email = 'max@firma.de'") == "manager"
    confirmed(ctx, "manage_users", action="deaktivieren", account="Max Mitarbeiter")
    assert ctx.core.db.val("SELECT active FROM users WHERE email = 'max@firma.de'") == 0
    confirmed(ctx, "manage_users", action="aktivieren", account="max@firma.de")
    reset = confirmed(ctx, "manage_users", action="passwort_zuruecksetzen", account="max@firma.de")
    assert reset["zugangsdaten"].startswith("/api/files/")
    assert admin.post("/api/auth/login", json={"email": "max@firma.de", "password": EMPLOYEE["password"]}).status_code == 401
    # Schutz: letzter Admin, eigenes Konto
    me = ctx.user["email"]
    assert "letzte" in call(ctx, "manage_users", action="aendern", account=me, role="mitarbeiter")["fehler"]
    assert "eigene" in call(ctx, "manage_users", action="deaktivieren", account=me)["fehler"]
    listing = call(ctx, "manage_users")
    assert {k["email"] for k in listing["konten"]} == {me, "max@firma.de"}


# --- Skills, Werkzeuge, Protokoll, Status ----------------------------------------------------------
def test_skills_tools_audit_and_status(ctx):
    skills = call(ctx, "manage_skills")["skills"]
    builtin = next(s for s in skills if s["mitgeliefert"])
    assert "deaktiviert" in call(ctx, "manage_skills", action="deaktivieren", skill=builtin["name"])["erledigt"]
    assert "nur deaktivieren" in call(ctx, "manage_skills", action="loeschen", skill=builtin["slug"])["fehler"]
    run(TOOLS_BY_NAME["create_skill"].handler(ctx, name="Angebot prüfen", description="Angebote gegenlesen",
                                               instructions="1. Preise prüfen 2. Fristen prüfen 3. Zusammenfassen"))
    confirmed(ctx, "manage_skills", action="loeschen", skill="Angebot prüfen")
    assert not ctx.core.db.one("SELECT id FROM skills WHERE name = 'Angebot prüfen'")

    assert "eingeschaltet" in call(ctx, "manage_tools", action="einschalten", tool="web_search")["erledigt"]
    assert "ausgeschaltet" in call(ctx, "manage_tools", action="ausschalten", tool="Websuche")["erledigt"]
    assert "web_search" in ctx.core.disabled_tools()
    assert "bleibt an" in call(ctx, "manage_tools", action="ausschalten", tool="manage_tools")["fehler"]

    log = call(ctx, "audit_log", search="tool_toggled")["protokoll"]
    assert log and "web_search" in log[0]["detail"]
    status = call(ctx, "system_status")
    from aegis import __version__

    assert status["version"] == __version__ and "verschluesselung" in status


# --- Persönliches ----------------------------------------------------------------------------------
def test_personal_area(ctx):
    call(ctx, "create_todo", title="Rechnung prüfen", due_date="2020-01-01")
    ctx.core.notify(ctx.user["id"], "Auftrag erledigt", "#/chat/x", push=False)
    day = call(ctx, "my_day")
    assert day["aufgaben"][0]["ueberfaellig"] is True and day["ungelesene_mitteilungen"] == 1
    assert call(ctx, "notifications")["ungelesen"] == 1
    call(ctx, "notifications", action="gelesen")
    assert call(ctx, "notifications")["ungelesen"] == 0

    assert call(ctx, "update_profile", department="Einkauf")["abteilung"] == "Einkauf"
    run(TOOLS_BY_NAME["remember"].handler(ctx, fact="Mag kurze Antworten"))
    assert call(ctx, "manage_memories")["gedaechtnis"][0]["text"] == "Mag kurze Antworten"
    confirmed(ctx, "manage_memories", action="alle_loeschen")
    assert call(ctx, "manage_memories")["gedaechtnis"] == []

    other = create_conversation(ctx.core, ctx.user["id"], title="Alter Chat")
    assert any(g["titel"] == "Alter Chat" for g in call(ctx, "manage_conversations")["gespraeche"])
    call(ctx, "manage_conversations", action="umbenennen", conversation=other["id"], title="Angebot Hansa")
    confirmed(ctx, "manage_conversations", action="loeschen", conversation="Angebot Hansa")
    assert not ctx.core.db.one("SELECT id FROM conversations WHERE id = ?", (other["id"],))
    assert "selbst" in call(ctx, "manage_conversations", action="loeschen")["fehler"]  # laufendes Gespräch

    todo = call(ctx, "update_todo", id=day["aufgaben"][0]["id"], comment="Mit Buchhaltung klären")
    assert call(ctx, "todo_comments", id=todo["id"])["kommentare"][0]["text"] == "Mit Buchhaltung klären"

    plan = run(TOOLS_BY_NAME["schedule_task"].handler(ctx, title="Wochenbericht", prompt="Fasse die Woche zusammen",
                                                       rhythm="woechentlich", weekday="freitag"))
    assert "pausiert" in call(ctx, "manage_scheduled_task", id=plan["id"], action="pausieren")["erledigt"]
    assert not ctx.core.db.val("SELECT enabled FROM schedules WHERE id = ?", (plan["id"],))
    assert "läuft wieder" in call(ctx, "manage_scheduled_task", id=plan["id"], action="fortsetzen")["erledigt"]

    assert "läuft nicht" in call(ctx, "telegram_connect")["fehler"]  # Bot im Test aus
    assert call(ctx, "push_devices")["geraete"] == []


# --- OSINT -----------------------------------------------------------------------------------------
def test_clean_attached_file_and_manage_dossier(ctx):
    from docx import Document

    from aegis.osint import metadata

    document = Document()
    document.add_paragraph("Angebot")
    document.core_properties.author = "Max Mustermann"
    buffer = io.BytesIO()
    document.save(buffer)
    data = buffer.getvalue()
    ctx.core.db.x("INSERT INTO attachments(id, conversation_id, user_id, name, text, meta, created_at) "
                  "VALUES(?,?,?,?,?,?,?)", ("a1", ctx.conversation_id, ctx.user["id"], "Angebot.docx", "Angebot", "", now()))
    assert "noch einmal anhängen" in call(ctx, "osint_clean_file")["fehler"]
    control.keep_upload(ctx.user["id"], "Angebot.docx", data)
    result = call(ctx, "osint_clean_file", file="Angebot")
    content = bytes(ctx.core.db.val("SELECT content FROM files WHERE id = ?", (ctx.files[-1]["id"],)))
    assert result["datei"] == "Angebot (bereinigt).docx"
    assert "Max Mustermann" not in json.dumps(metadata.inspect("Angebot.docx", content), ensure_ascii=False)

    created = run(TOOLS_BY_NAME["osint_dossier_create"].handler(ctx, title="Lieferant Hansa"))
    run(TOOLS_BY_NAME["osint_dossier_add"].handler(ctx, dossier="Lieferant Hansa", content="Erster Eindruck gut"))
    assert "Hansa Logistik" in call(ctx, "osint_dossier_manage", action="umbenennen", dossier="Lieferant Hansa",
                                    title="Hansa Logistik")["erledigt"]
    pdf = call(ctx, "osint_dossier_manage", action="pdf", dossier="Hansa Logistik")
    assert bytes(ctx.core.db.val("SELECT content FROM files WHERE id = ?", (ctx.files[-1]["id"],))).startswith(b"%PDF")
    assert pdf["datei"].endswith(".pdf")
    confirmed(ctx, "osint_dossier_manage", action="loeschen", dossier=created["akte"])
    assert not ctx.core.db.one("SELECT id FROM osint_dossiers WHERE id = ?", (created["akte"],))
    assert call(ctx, "osint_cases")["recherchen"] == []
    assert any(q["id"] for q in call(ctx, "osint_admin")["quellen"])


# --- WhatsApp & Befinden ------------------------------------------------------------------------------
def test_whatsapp_contact_chats_and_wellbeing(ctx, admin):
    from tests import social_fixtures as fx
    from tests.test_social import upload

    name, data = fx.mama_export()
    preview = upload(admin, name, data)
    chat = admin.post(f"/api/whatsapp/import/{preview['token']}", json={"me_name": fx.ME, "relation": "familie"}).json()

    updated = call(ctx, "whatsapp_manage_contact", contact="Mama", target_days=3, notes="Sonntags anrufen")
    assert updated["rhythmus_tage"] == 3
    assert call(ctx, "whatsapp_manage_contact", contact="Mama", relation="Freunde")["beziehung"] == "Freunde"
    report = call(ctx, "whatsapp_manage_contact", contact="Mama", action="pdf")
    assert report["datei"].startswith("Kontaktprofil")
    chats = call(ctx, "whatsapp_chats")["chats"]
    assert chats and chats[0]["id"] == chat["id"]

    assert call(ctx, "wellbeing")["zustimmung"] is False
    confirmed(ctx, "wellbeing", action="zustimmen")
    assert call(ctx, "wellbeing", action="einschaetzung", mood=4, note="ruhiger Tag")["erledigt"].endswith("eher gut.")
    assert call(ctx, "wellbeing", action="arbeitszeit_nachtragen", day="2026-11-10", start="08:30", end="17:00")["id"]
    overview = call(ctx, "wellbeing")
    assert overview["zustimmung"] is True and overview["heute_eingeschaetzt"] == 4
    confirmed(ctx, "wellbeing", action="zustimmung_zurueckziehen")
    assert ctx.core.db.val("SELECT count(*) FROM wellbeing_checkins") == 0

    confirmed(ctx, "whatsapp_manage_contact", contact="Mama", action="loeschen")
    assert call(ctx, "whatsapp_chats")["chats"] == []


# --- KI-Radar ---------------------------------------------------------------------------------------
def test_radar_sources_and_prefs(ctx):
    sources = call(ctx, "ai_radar_manage")["quellen"]
    first = sources[0]
    assert "pausiert" in call(ctx, "ai_radar_manage", action="pausieren", source=first["name"])["erledigt"]
    assert not ctx.core.radar.source(first["id"])["enabled"]
    assert "hoch" in call(ctx, "ai_radar_manage", action="prioritaet", source=first["id"], value="hoch")["erledigt"]
    assert "alle 30 Minuten" in call(ctx, "ai_radar_manage", action="takt", source=first["id"], value="30")["erledigt"]
    assert "lassen sich pausieren" in confirmed(ctx, "ai_radar_manage", action="loeschen", source=first["id"])["fehler"]
    assert call(ctx, "ai_radar_manage", action="mitteilungen", value="alle")["erledigt"].endswith("alle.")


def test_employee_cannot_manage_radar_sources(admin, core):
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    conv = create_conversation(core, employee["id"])
    ectx = ToolContext(core=core, user=employee, conversation_id=conv["id"])
    first = core.radar.sources()[0]
    assert "Teamleitungen" in call(ectx, "ai_radar_manage", action="pausieren", source=first["name"])["fehler"]


# --- Durch den echten Chat (Demo-Anbieter) ------------------------------------------------------------
def test_chat_roundtrip_with_question_and_yes(admin, core):
    conv = admin.post("/api/conversations").json()["id"]
    answer, events = ask(admin, "Setz den Firmennamen auf Nordlicht Logistik", conversation=conv)
    assert "**Rückfrage:**" in answer["content"] and "Nordlicht Logistik" in answer["content"]
    assert core.get("company_name") != "Nordlicht Logistik"
    answer, events = ask(admin, "Ja", conversation=conv)
    assert "Firmenname" in answer["content"] and core.get("company_name") == "Nordlicht Logistik"
    steps = [e for e in events if e["type"] == "step"]
    assert steps[0]["name"] == "change_settings" and steps[0]["args"]["bestaetigung"] is True

    answer, _ = ask(admin, "Lege ein Konto an für Jonas Weber (jonas@firma.de) als Mitarbeiter")
    assert "**Rückfrage:**" in answer["content"]
    answer, _ = ask(admin, "Welche API-Schlüssel sind hinterlegt?")
    assert "Schlüsseln" in answer["content"]
