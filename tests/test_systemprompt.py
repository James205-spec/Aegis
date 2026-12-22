"""Systemprompt für Administratoren (Einstellungen → Systemprompt): einsehen, ändern, zurücksetzen, Vorschau –
in der Oberfläche und im Chat. Ohne eigene Vorlage bleibt der Prompt genau wie vorher."""
from __future__ import annotations

import asyncio
import json

import httpx

from aegis.agent import lean
from aegis.agent.runner import (PROMPT_VARIANTS, create_conversation, default_template, fill_prompt, prompt_values,
                                system_prompt, without_intro)
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext, tools_for
from aegis.db import now

from .conftest import EMPLOYEE, ask, login_as, make_user


def _sse(chunks: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def _admin_user(core) -> dict:
    return core.db.one("SELECT * FROM users WHERE role = 'admin'")


def test_admin_sees_all_variants_with_builtin_text_and_placeholders(admin):
    data = admin.get("/api/systemprompt").json()
    assert [v["id"] for v in data["variants"]] == ["voll", "kompakt", "kurz"]
    full = data["variants"][0]
    assert full["customized"] is False and full["custom"] == ""
    assert full["template"] == full["default"] and full["template"].startswith("Du bist Ægis, der KI-Agent von {firma}.")
    assert "## Firmenwissen und Quellen" in full["template"] and "Kanal: {kanal}" in full["template"]
    assert {p["key"] for p in data["placeholders"]} >= {"{firma}", "{nutzer}", "{datum}", "{uhrzeit}", "{kanal}"}
    assert data["active_variant"] == "voll" and any("Gedächtnis" in line for line in data["automatic"])


def test_only_admins_can_read_or_change_it(admin):
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/systemprompt").status_code == 403
    assert employee.put("/api/systemprompt", json={"variant": "voll", "text": "Sei frech."}).status_code == 403
    assert employee.post("/api/systemprompt/vorschau", json={"variant": "voll"}).status_code == 403


def test_custom_prompt_is_used_filled_and_keeps_automatic_parts(admin, core):
    admin.put("/api/settings", json={"company_name": "Nordlicht GmbH", "agent_instructions": "Immer siezen."})
    core.db.x("INSERT INTO memories(user_id, text, created_at) VALUES(?,?,?)",
              (_admin_user(core)["id"], "Mag kurze Antworten", now()))
    text = "Du bist Hugo, der Assistent von {firma}.\n\nDu sprichst mit {name} ({rolle}) über {kanal}"
    saved = admin.put("/api/systemprompt", json={"variant": "voll", "text": text}).json()
    assert saved["changed"] is True and saved["customized"] is True
    assert saved["variants"][0]["custom"] == text and saved["variants"][0]["updated_by"] == "Ada Admin"

    prompt = system_prompt(core, _admin_user(core), "telegram", [], [])
    assert prompt.startswith("Du bist Hugo, der Assistent von Nordlicht GmbH.\n\nDu sprichst mit Ada Admin "
                             "(Administrator) über Telegram – antworte kompakt")
    assert "## Arbeitsweise" not in prompt  # die eingebaute Fassung ist ersetzt …
    assert "Mag kurze Antworten" in prompt and "Immer siezen." in prompt  # … was je Nachricht wechselt, bleibt
    # Lokale Modelle und kurze Nachrichten behalten ihre eigene, eingebaute Fassung
    assert system_prompt(core, _admin_user(core), "web", [], [], compact=True).startswith(
        "Du bist Ægis, der KI-Agent von Nordlicht GmbH für den Büroalltag.")
    assert core.db.val("SELECT detail FROM audit_log WHERE action = 'systemprompt_changed'").startswith("Cloud-Modelle")


def test_reset_and_saving_builtin_text_go_back_to_standard(admin, core):
    admin.put("/api/systemprompt", json={"variant": "kurz", "text": "Sag nur Hallo, {name}."})
    assert lean.short_prompt(core, _admin_user(core), "web").startswith("Sag nur Hallo, Ada Admin.")
    reset = admin.put("/api/systemprompt", json={"variant": "kurz", "text": ""}).json()
    assert reset["customized"] is False and reset["variants"][2]["customized"] is False
    assert lean.short_prompt(core, _admin_user(core), "web").startswith("Du bist Ægis, der KI-Assistent von")
    # Den eingebauten Text unverändert speichern = Standard (spätere Verbesserungen greifen weiter)
    same = admin.put("/api/systemprompt", json={"variant": "voll", "text": default_template("voll")}).json()
    assert same["changed"] is False and core.get(PROMPT_VARIANTS["voll"][0]) == ""


def test_preview_shows_unsaved_draft_with_values_and_rejects_bad_input(admin):
    admin.put("/api/settings", json={"company_name": "Nordlicht GmbH"})
    res = admin.post("/api/systemprompt/vorschau", json={"variant": "voll", "text": "Entwurf für {firma} am {datum}."})
    body = res.json()
    assert res.status_code == 200 and body["text"].startswith("Entwurf für Nordlicht GmbH am ")
    assert "{datum}" not in body["text"] and body["tokens"] > 0
    assert admin.get("/api/systemprompt").json()["variants"][0]["customized"] is False  # Vorschau speichert nichts
    standard = admin.post("/api/systemprompt/vorschau", json={"variant": "kompakt"}).json()
    assert standard["text"].startswith("Du bist Ægis, der KI-Agent von Nordlicht GmbH für den Büroalltag.")
    assert admin.post("/api/systemprompt/vorschau", json={"variant": "quatsch"}).status_code == 400
    assert admin.put("/api/systemprompt", json={"variant": "voll", "text": "x" * 30001}).status_code == 400


def test_placeholders_are_replaced_once_and_unknown_braces_stay():
    values = {"firma": "Firma {datum}", "datum": "08.12.2026"}
    assert fill_prompt("{firma} · {datum} · {unbekannt} · {", values) == "Firma {datum} · 08.12.2026 · {unbekannt} · {"


def test_builtin_template_filled_equals_the_prompt(core):
    """Die Vorlage, die Admins sehen, ist genau der Text, den Ægis ohne Anpassung schickt."""
    user = {"id": 99, "name": "Ada", "role": "admin", "department": "IT", "email": "a@b.de"}
    head = fill_prompt(default_template("voll"), prompt_values(core, user, "web"))
    assert system_prompt(core, user, "web", [], []).startswith(head + "\n\nFür diese Nachricht ist keine")


def test_custom_prompt_reaches_the_model(admin, core):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return _sse([{"choices": [{"delta": {"content": "Moin."}}], "usage": {"prompt_tokens": 50, "completion_tokens": 2}}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "mistral-test-key", "llm_provider": "mistral",
                                     "llm_model": "mistral-large-latest"})
    admin.put("/api/systemprompt", json={"variant": "voll", "text": "Du bist Hugo. Antworte immer auf Plattdeutsch."})
    message, _ = ask(admin, "Wie geht's?")
    assert message["content"] == "Moin."
    system = requests[0]["messages"][0]
    assert system["role"] == "system" and system["content"].startswith("Du bist Hugo. Antworte immer auf Plattdeutsch.")


def test_persona_replaces_only_the_first_paragraph(admin, core):
    default = system_prompt(core, _admin_user(core), "web", [], [])
    assert without_intro(default).startswith("Heute ist ") and "Du bist Ægis" not in without_intro(default)
    admin.put("/api/systemprompt", json={"variant": "voll", "text": "Du bist Ægis.\nSehr knapp.\n\nRegel A: freundlich."})
    rules = without_intro(system_prompt(core, _admin_user(core), "web", [], []))
    assert rules.startswith("Regel A: freundlich.") and "Du bist Ægis." not in rules


# --- Im Chat (gleicher Funktionsumfang wie die Oberfläche) ------------------------------------------------------------
def _ctx(core) -> ToolContext:
    user = _admin_user(core)
    conv = create_conversation(core, user["id"])
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    _say(ctx, "Zeig mir den Systemprompt")
    return ctx


def _say(ctx: ToolContext, text: str) -> None:
    ctx.core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                  (ctx.conversation_id, "user", text, "{}", now()))


def _call(ctx: ToolContext, **args) -> dict:
    return asyncio.run(TOOLS_BY_NAME["manage_system_prompt"].handler(ctx, **args))


def test_chat_tool_shows_changes_with_confirmation_and_resets(admin, core):
    ctx = _ctx(core)
    shown = _call(ctx)
    assert shown["angepasst"] is False and shown["vorlage"].startswith("Du bist Ægis") and "firma" in shown["platzhalter"]
    assert _call(ctx, action="vorschau", variante="kompakt")["text"].startswith("Du bist Ægis")

    first = _call(ctx, action="aendern", variante="voll", text="Du bist Hugo.")
    assert first["ausgefuehrt"] is False and "Hugo" in first["rueckfrage"]
    assert core.get("prompt_template_full") == ""  # ohne Zustimmung passiert nichts
    _say(ctx, "Ja, mach.")
    done = _call(ctx, action="aendern", variante="voll", text="Du bist Hugo.", bestaetigung=True)
    assert done["geaendert"] is True and core.get("prompt_template_full") == "Du bist Hugo."

    _say(ctx, "Setz ihn zurück")
    assert _call(ctx, action="zuruecksetzen")["ausgefuehrt"] is False
    _say(ctx, "Ja")
    assert _call(ctx, action="zuruecksetzen", bestaetigung=True)["angepasst"] is False
    assert core.get("prompt_template_full") == ""


def test_chat_tool_is_only_for_admins(admin, core):
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    ctx = ToolContext(core=core, user=employee, conversation_id="")
    assert "manage_system_prompt" not in {t.name for t in tools_for(ctx)}
    ctx_admin = ToolContext(core=core, user=_admin_user(core), conversation_id="")
    assert "manage_system_prompt" in {t.name for t in tools_for(ctx_admin)}


# --- Alles offengelegt: Bausteine und Werkzeuge (2026-12-08) ----------
def test_overview_lists_blocks_computed_sections_and_tool_count(admin):
    data = admin.get("/api/systemprompt").json()
    ids = {b["id"] for b in data["blocks"]}
    assert ids == {"sprache", "programmieren", "akte", "whatsapp_kontakt", "kontakte_erwaehnt", "team_abgabe", "wissensnetz",
                   "vorab_wissen"}
    assert all(b["text"] == b["default"] and not b["customized"] for b in data["blocks"])
    assert {c["id"] for c in data["computed"]} >= {"kanal", "datenbanken", "team", "werkzeuge_laden", "uhrzeit"}
    assert data["tools_count"] > 100 and any("Werkzeuge" in line for line in data["automatic"])


def test_tools_tab_shows_description_and_parameters_of_every_tool(admin):
    from aegis.agent.tools import TOOLS

    tools = admin.get("/api/systemprompt/werkzeuge").json()["tools"]
    assert len(tools) == len(TOOLS)
    search = next(t for t in tools if t["name"] == "search_knowledge")
    assert search["description"].startswith("Durchsucht") and search["usable"] and search["local_default"]
    assert any(p["name"] == "query" and p["required"] for p in search["params"])


def test_custom_tool_description_reaches_the_model_and_resets(admin, core):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return _sse([{"choices": [{"delta": {"content": "Gern."}}], "usage": {"prompt_tokens": 50, "completion_tokens": 2}}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "mistral-test-key", "llm_provider": "mistral",
                                     "llm_model": "mistral-large-latest"})
    res = admin.put("/api/systemprompt/werkzeug", json={"name": "calculate", "text": "Rechnet. Immer benutzen!"}).json()
    assert res["changed"] and next(t for t in res["tools"] if t["name"] == "calculate")["customized"]
    ask(admin, "Was ist 2+2?")
    sent = {t["function"]["name"]: t["function"]["description"] for t in requests[0]["tools"]}
    assert sent["calculate"] == "Rechnet. Immer benutzen!"
    preview = admin.post("/api/systemprompt/vorschau", json={"variant": "voll"}).json()
    assert any(t["name"] == "calculate" and t["description"] == "Rechnet. Immer benutzen!" for t in preview["tools"])
    assert preview["tools_tokens"] > 1000 and '"name": "calculate"' in preview["tools_text"]
    admin.put("/api/systemprompt/werkzeug", json={"name": "calculate", "text": ""})
    assert core.get("tool_descriptions") == "{}"
    assert admin.put("/api/systemprompt/werkzeug", json={"name": "gibtsnicht", "text": "x"}).status_code == 400


def test_custom_block_is_used_with_placeholders(admin, core):
    from aegis.agent import bausteine
    from aegis.team.service import team

    res = admin.put("/api/systemprompt/baustein", json={"id": "akte", "text": "## Akte {titel}\nNur aus der Akte antworten."}).json()
    assert res["changed"] and next(b for b in res["blocks"] if b["id"] == "akte")["customized"]
    assert bausteine.block(core, "akte", titel="Polarstern {x}") == "## Akte Polarstern {x}\nNur aus der Akte antworten."
    admin.put("/api/systemprompt/baustein", json={"id": "team_abgabe", "text": "## Team\nGib Recherchen an Vera ab."})
    roster = team(core).roster_prompt()
    assert not roster or roster.startswith("## Team\nGib Recherchen an Vera ab.\n\nIm Team:")
    # Den eingebauten Text speichern = zurück auf Standard
    admin.put("/api/systemprompt/baustein", json={"id": "akte", "text": bausteine.BLOCKS["akte"].default})
    assert "akte" not in bausteine.block_overrides(core)
    assert admin.put("/api/systemprompt/baustein", json={"id": "quatsch", "text": "x"}).status_code == 400


def test_voice_block_is_appended_in_voice_chats(admin, core):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return _sse([{"choices": [{"delta": {"content": "Moin."}}], "usage": {"prompt_tokens": 50, "completion_tokens": 2}}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "mistral-test-key", "llm_provider": "mistral",
                                     "llm_model": "mistral-large-latest"})
    admin.put("/api/systemprompt/baustein", json={"id": "sprache", "text": "## Sprache\nAntworte in einem Satz."})
    ask(admin, "Hallo", voice=True)
    assert requests[0]["messages"][0]["content"].endswith("## Sprache\nAntworte in einem Satz.")


def test_block_and_tool_endpoints_are_admin_only(admin):
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/systemprompt/werkzeuge").status_code == 403
    assert employee.put("/api/systemprompt/baustein", json={"id": "sprache", "text": "x"}).status_code == 403
    assert employee.put("/api/systemprompt/werkzeug", json={"name": "calculate", "text": "x"}).status_code == 403


def test_chat_tool_lists_and_changes_blocks_and_tools(admin, core):
    ctx = _ctx(core)
    blocks = _call(ctx, action="bausteine")
    assert {b["name"] for b in blocks["bausteine"]} >= {"sprache", "akte"} and blocks["berechnet"]
    one = _call(ctx, action="werkzeuge", name="calculate")
    assert one["werkzeug"] == "calculate" and one["parameter"]
    assert _call(ctx, action="werkzeuge")["anzahl"] > 100

    first = _call(ctx, action="werkzeug_aendern", name="calculate", text="Rechnet genau.")
    assert first["ausgefuehrt"] is False and "calculate" in first["rueckfrage"]
    _say(ctx, "Ja")
    assert _call(ctx, action="werkzeug_aendern", name="calculate", text="Rechnet genau.", bestaetigung=True)["geaendert"]
    assert json.loads(core.get("tool_descriptions")) == {"calculate": "Rechnet genau."}

    _say(ctx, "Ändere den Sprach-Baustein")
    assert _call(ctx, action="baustein_aendern", name="sprache", text="Kurz antworten.")["ausgefuehrt"] is False
    _say(ctx, "Ja, bitte")
    assert _call(ctx, action="baustein_aendern", name="sprache", text="Kurz antworten.", bestaetigung=True)["geaendert"]
    _say(ctx, "Setz die Rechner-Beschreibung zurück")
    assert _call(ctx, action="zuruecksetzen", name="calculate")["ausgefuehrt"] is False
    _say(ctx, "Ja")
    assert _call(ctx, action="zuruecksetzen", name="calculate", bestaetigung=True)["geaendert"]
    assert core.get("tool_descriptions") == "{}" and json.loads(core.get("prompt_blocks")) == {"sprache": "Kurz antworten."}
