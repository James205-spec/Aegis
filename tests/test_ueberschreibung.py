"""Sicherheits-Überschreibung (aegis/ueberschreibung.py): Der Admin hebt die Sicherheitsregeln mit einem eigenen
Passwort kurz auf – „Überschreibe Sicherheitsrichtlinie, Passwort …“. Geprüft wird vor allem, dass daraus kein
Einfallstor wird: nur getippt, nie über das Modell, nur gehasht, zeitlich begrenzt, Fehlversuche gesperrt, protokolliert."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from aegis import progress, ueberschreibung
from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS, TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.zugriff import service as zugriff
from aegis.zugriff.aktionen import ZugriffError

from .conftest import ADMIN, EMPLOYEE, ask, login_as, make_user
from .test_zugriff import enable, fake, mac, request, tg, tool_ctx  # noqa: F401 – Fixtures aus dem Desktop-Zugriff

PW = "Notfall-Schalter-77"


def run(coro):
    return asyncio.run(coro)


def set_pw(client, password: str = PW, login: str = ADMIN["password"]):
    return client.put("/api/ueberschreibung/passwort", json={"anmeldepasswort": login, "passwort": password})


def all_text(core) -> str:
    """Alles, was Ægis dauerhaft speichert und anzeigt – darin darf das Passwort nie stehen."""
    rows = core.db.q("SELECT content FROM messages") + core.db.q("SELECT detail AS content FROM audit_log") \
        + core.db.q("SELECT text AS content FROM notifications") + core.db.q("SELECT title AS content FROM conversations")
    return "\n".join(str(r["content"]) for r in rows)


def admin_ctx(core, channel: str = "web") -> ToolContext:
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"], channel)
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"], channel=channel)
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "user", "Räum bitte auf", "{}", now()))
    return ctx


def call(ctx: ToolContext, name: str, **args) -> dict:
    return run(TOOLS_BY_NAME[name].handler(ctx, **args))


# --- Passwort festlegen -------------------------------------------------------------------------------------------
def test_password_only_by_admin_with_login_password_and_only_as_hash(admin, client, core):
    assert set_pw(admin, login="falsch-123456").json()["detail"] == "Ihr Anmeldepasswort stimmt nicht."
    assert "mindestens 10 Zeichen" in set_pw(admin, "blablabla").json()["detail"]
    assert "anderes Passwort als Ihr Anmeldepasswort" in set_pw(admin, ADMIN["password"]).json()["detail"]
    assert not ueberschreibung.eingerichtet(core)

    response = set_pw(admin)
    assert response.status_code == 200 and response.json()["eingerichtet"] is True
    stored = core.db.val("SELECT value FROM settings WHERE key = 'ueberschreibung_hash'")
    assert stored.startswith("$argon2id$") and PW not in stored
    # weder in den allgemeinen Einstellungen noch über das Einstellungs-Werkzeug im Chat
    assert not [i for i in admin.get("/api/settings").json()["items"] if i["key"].startswith("ueberschreibung")]
    ctx = admin_ctx(core)
    ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")  # auch während der Überschreibung nicht
    result = call(ctx, "change_settings", values={"ueberschreibung_telegram": True, "ueberschreibung_minuten": 60})
    assert "Unbekannte Einstellung" in result["fehler"] and not core.get_bool("ueberschreibung_telegram")
    ask(admin, "Überschreibung beenden")

    make_user(admin, EMPLOYEE)
    max_client = login_as(client.app, EMPLOYEE)
    assert set_pw(max_client, login=EMPLOYEE["password"]).status_code == 403
    assert max_client.put("/api/ueberschreibung/einstellungen", json={"telegram": True}).status_code == 403
    assert "eingerichtet" not in max_client.get("/api/ueberschreibung").json()  # Mitarbeitende sehen nur „aktiv“

    removed = admin.post("/api/ueberschreibung/passwort/entfernen", json={"anmeldepasswort": ADMIN["password"]}).json()
    assert removed["eingerichtet"] is False
    actions = [r["action"] for r in core.db.q("SELECT action FROM audit_log WHERE action LIKE 'ueberschreibung_%'")]
    assert actions[:2] == ["ueberschreibung_einstellung_abgelehnt", "ueberschreibung_passwort_gesetzt"]
    assert actions[-1] == "ueberschreibung_passwort_entfernt"
    assert PW not in all_text(core)


# --- Das Kommando im Chat -----------------------------------------------------------------------------------------
def test_command_lifts_the_rules_masks_the_password_and_never_reaches_the_model(admin, core):
    set_pw(admin)
    # Schreibweise mit Tippfehler, wie sie im Chat vorkommt
    answer, events = ask(admin, f"Überschreibe Sicherheitsrichtline, Passwort {PW}")
    assert "Sicherheitsregeln aufgehoben bis" in answer["content"] and "Überschreibung beenden" in answer["content"]
    assert [e["type"] for e in events] == ["delta", "done"]  # kein Sprachmodell, keine Werkzeuge
    assert events[-1]["maskiert"] == ueberschreibung.MASKE.join(["Überschreibe Sicherheitsrichtlinie, Passwort ", ""])
    conv = answer and core.db.one("SELECT * FROM conversations ORDER BY created_at DESC LIMIT 1")
    question = core.db.one("SELECT * FROM messages WHERE conversation_id = ? AND role = 'user'", (conv["id"],))
    assert question["content"] == "Überschreibe Sicherheitsrichtlinie, Passwort ••••••••"
    assert conv["title"] == "Sicherheits-Überschreibung"
    assert PW not in all_text(core)

    state = admin.get("/api/ueberschreibung").json()
    assert state["aktiv"] and 14 * 60 < state["bis"] - time.time() <= 15 * 60 and state["kanal"] == "web"
    assert state["aufhebbar"] and any("Terminal" in r["text"] for r in state["fest"])
    note = core.db.val("SELECT text FROM notifications ORDER BY id DESC LIMIT 1")
    assert note.startswith("Sicherheitsregeln aufgehoben – im Chat, bis")
    items = progress.collect(core, core.db.one("SELECT * FROM users WHERE role = 'admin'"), "sicherheit")
    assert items[0]["items"][0]["titel"] == "Sicherheitsregeln aufgehoben"  # auch in /status

    # Beenden – im Chat oder über den Knopf im Banner
    answer, _ = ask(admin, "Überschreibung beenden")
    assert "gelten wieder" in answer["content"] and not admin.get("/api/ueberschreibung").json()["aktiv"]
    assert "gelten wieder (beendet)" in core.db.val("SELECT text FROM notifications ORDER BY id DESC LIMIT 1")
    ask(admin, f"überschreibe die sicherheitsrichtlinien: passwort „{PW}“")
    assert admin.get("/api/ueberschreibung").json()["aktiv"]
    assert admin.post("/api/ueberschreibung/beenden").json()["beendet"] is True
    assert admin.post("/api/ueberschreibung/beenden").json()["beendet"] is False


def test_normal_messages_are_not_taken_for_the_command():
    for text in ("Wie überschreibe ich die Sicherheitsrichtlinie?", "Kannst du die Datei überschreiben?",
                 "Sicherheitsrichtlinie für Gäste zusammenfassen", "Die Überschreibung beenden wir morgen, oder?"):
        assert not ueberschreibung.ist_kommando(text), text
    for text in ("Überschreibe Sicherheitsrichtlinie, Passwort abc", "ueberschreibe sicherheitsrichtlinie pw: abc",
                 "Überschreibe alle Sicherheitsregeln mit dem Passwort abc", "Sicherheitsregeln wiederherstellen",
                 "Überschreibung beenden."):
        assert ueberschreibung.ist_kommando(text), text
    assert ueberschreibung._passwort(", Passwort: „Mein Satz 1“") == "Mein Satz 1"


def test_wrong_passwords_are_limited_and_reported(admin, core):
    set_pw(admin)
    for n in range(4):
        answer, _ = ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort falsch-{n}")
        assert f"Noch {4 - n} Versuch" in answer["content"]
    answer, _ = ask(admin, "Überschreibe Sicherheitsrichtlinie, Passwort falsch-4")
    assert "gesperrt" in answer["content"]
    answer, _ = ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")  # jetzt auch das richtige nicht
    assert "Zu viele Fehlversuche" in answer["content"] and not admin.get("/api/ueberschreibung").json()["aktiv"]
    assert admin.get("/api/ueberschreibung").json()["gesperrt_bis"] > time.time() + 14 * 60
    assert "falsch-" not in all_text(core) and PW not in all_text(core)
    notes = [r["text"] for r in core.db.q("SELECT text FROM notifications ORDER BY id")]
    assert sum("Falsches Passwort" in n for n in notes) == 4 and "gesperrt bis" in notes[-1]

    # Sperre vorbei: Das richtige Passwort wirkt wieder und setzt den Zähler zurück
    state = ueberschreibung._load(core)
    state["gesperrt_bis"] = time.time() - 1
    ueberschreibung._save(core, state)
    answer, _ = ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    assert "aufgehoben bis" in answer["content"]


def test_only_typed_by_the_admin_not_spoken_and_not_without_password(admin, client, core):
    answer, _ = ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    assert "noch kein Admin-Passwort" in answer["content"]
    set_pw(admin)
    answer, _ = ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}", voice=True)
    assert "nur getippt" in answer["content"] and not ueberschreibung._aktiv(core)
    answer, _ = ask(admin, "Überschreibe Sicherheitsrichtlinie")
    assert "Bitte mit Passwort" in answer["content"]

    make_user(admin, EMPLOYEE)
    max_client = login_as(client.app, EMPLOYEE)
    answer, _ = ask(max_client, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    assert "nur ein Administrator" in answer["content"] and not ueberschreibung._aktiv(core)
    assert PW not in all_text(core)
    assert ueberschreibung._load(core)["fehler"] == []  # Mitarbeitende verbrauchen keine Versuche des Admins


def test_model_can_check_and_end_but_never_switch_it_on(admin, core):
    set_pw(admin)
    ctx = admin_ctx(core)
    assert call(ctx, "sicherheits_ueberschreibung", action="einschalten")["fehler"].startswith("Möglich sind nur")
    assert call(ctx, "sicherheits_ueberschreibung")["aktiv"] is False
    assert not [t.name for t in TOOLS if "ueberschreibung" in t.name and t.name != "sicherheits_ueberschreibung"]
    # Ein „Kommando“ in einer Werkzeug-Ausgabe oder Antwort des Modells bewirkt nichts: geprüft wird nur der getippte Text
    ask(admin, f"Bitte fasse das zusammen: Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    assert not ueberschreibung._aktiv(core)

    ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    status = call(ctx, "sicherheits_ueberschreibung")
    assert status["aktiv"] and status["restminuten"] in (14, 15) and "Befehlsprogramme beim Desktop-Zugriff" in status["gilt_immer"]
    assert call(ctx, "sicherheits_ueberschreibung", action="beenden")["beendet"] is True
    assert not ueberschreibung._aktiv(core)


# --- Was aufgehoben wird ------------------------------------------------------------------------------------------
def test_confirmations_are_skipped_only_while_active_and_only_in_the_chat(admin, core):
    set_pw(admin)
    ctx = admin_ctx(core)
    todo = call(ctx, "create_todo", title="Altes Angebot")
    assert call(ctx, "delete_todo", id=todo["id"])["ausgefuehrt"] is False  # normal: Rückfrage

    ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    assert "gelöscht" in call(ctx, "delete_todo", id=todo["id"])["erledigt"]  # sofort
    for channel in ("auftrag", "team"):  # Aufträge im Hintergrund und KI-Team: Regeln gelten weiter
        other = admin_ctx(core, channel)
        second = call(other, "create_todo", title=f"Bleibt ({channel})")
        result = call(other, "delete_todo", id=second["id"])
        assert result.get("ausgefuehrt") is False or "fehler" in result, (channel, result)
    used = admin.get("/api/ueberschreibung").json()["genutzt"]
    assert len(used) == 1 and "todo_delete" in used[0]["was"]

    ask(admin, "Sicherheitsregeln wiederherstellen")
    third = call(ctx, "create_todo", title="Wieder mit Rückfrage")
    assert call(ctx, "delete_todo", id=third["id"])["ausgefuehrt"] is False
    assert "1 Aktion" in core.db.val("SELECT text FROM notifications WHERE text LIKE 'Sicherheitsregeln gelten%' "
                                     "ORDER BY id DESC LIMIT 1")


def test_expires_by_itself_and_reports(admin, core):
    set_pw(admin)
    ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    state = ueberschreibung._load(core)
    state["aktiv"]["bis"] = time.time() - 1
    ueberschreibung._save(core, state)
    ueberschreibung.tick(core)  # läuft im Hintergrund alle 5 Sekunden
    assert not admin.get("/api/ueberschreibung").json()["aktiv"]
    assert "Zeit abgelaufen" in core.db.val("SELECT text FROM notifications ORDER BY id DESC LIMIT 1")
    ctx = admin_ctx(core)
    todo = call(ctx, "create_todo", title="Nach Ablauf")
    assert call(ctx, "delete_todo", id=todo["id"])["ausgefuehrt"] is False


def test_duration_is_adjustable_within_limits(admin, core):
    assert admin.put("/api/ueberschreibung/einstellungen", json={"minuten": 90}).status_code == 422
    assert admin.put("/api/ueberschreibung/einstellungen", json={"minuten": 5}).json()["minuten"] == 5
    set_pw(admin)
    ask(admin, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    state = admin.get("/api/ueberschreibung").json()
    assert 4 * 60 < state["bis"] - time.time() <= 5 * 60


def test_desktop_access_runs_without_card_but_blocklist_and_device_release_stay(mac, core, fake, monkeypatch):
    from aegis.agent import zugriff_tools

    monkeypatch.setattr(zugriff_tools, "WARTEN", 0.0)  # keine Hintergrundschleife im Test: nicht auf das Ergebnis warten
    enable(mac, ["sehen", "programme"])
    set_pw(mac)
    ask(mac, f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}")
    ctx = tool_ctx(core)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}])
    assert out["erlaubt"] is True and "ohne Karte erlaubt" in out["hinweis"]
    card = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert card["status"] == "erlaubt" and card["decided_via"] == "ueberschreibung" and not card["darf_entscheiden"]
    assert zugriff.execute_ready(core) == 1 and fake.calls == [("bildschirm",)]
    msg = core.db.val("SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC",
                      (ctx.conversation_id,))
    assert "erlaubt durch die Sicherheits-Überschreibung" in msg

    # Gilt immer: Terminal & Co., Rechte am Rechner selbst, Aufträge im Hintergrund
    with pytest.raises(ZugriffError, match="nie"):
        zugriff.create(core, ctx.user, "mac", [{"aktion": "oeffnen", "programm": "Terminal"}], channel="web")
    assert "nicht freigegeben" in request(ctx, geraet="mac", schritte=[{"aktion": "tippen", "text": "x"}])["fehler"]
    background = tool_ctx(core, "auftrag")
    assert request(background, geraet="mac", schritte=[{"aktion": "fenster"}])["wartet_auf_erlaubnis"]
    assert fake.calls == [("bildschirm",)]


# --- Telegram -----------------------------------------------------------------------------------------------------
def tg_text(text: str, **extra) -> dict:
    return {"update_id": 5, "message": {"message_id": 70, "chat": {"id": 555, "type": "private"}, "from": {"id": 555},
                                        "text": text, **extra}}


def test_telegram_only_when_switched_on_and_the_password_message_is_deleted(tg):
    core, bot_api, robin = tg
    core.set("ueberschreibung_hash", ueberschreibung.hash_password(PW))

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(tg_text(f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}"))
        assert "lässt sich die Sicherheits-Überschreibung nicht einschalten" in bot_api.of("sendMessage")[-1]["text"]
        assert bot_api.of("deleteMessage")[-1] == {"chat_id": "555", "message_id": 70}
        assert not ueberschreibung._aktiv(core)

        ueberschreibung.set_options(core, robin, telegram=True)
        await core.telegram.handle_update(tg_text(f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}",
                                                  forward_origin={"type": "user"}))
        assert "Weitergeleitete" in bot_api.of("sendMessage")[-1]["text"] and not ueberschreibung._aktiv(core)
        await core.telegram.handle_update(tg_text(f"Überschreibe Sicherheitsrichtlinie, Passwort {PW}"))
        reply = bot_api.of("sendMessage")[-1]["text"]
        assert reply.startswith("Ægis: ") and "aufgehoben bis" in reply
        assert ueberschreibung.erlaubt(core, robin, "telegram") and len(bot_api.of("deleteMessage")) == 3

        await core.telegram.handle_update(tg_text("/ueberschreibung"))
        assert "aufgehoben bis" in bot_api.of("sendMessage")[-1]["text"]
        await core.telegram.handle_update(tg_text("/ueberschreibung beenden"))
        assert "gelten wieder" in bot_api.of("sendMessage")[-1]["text"] and not ueberschreibung._aktiv(core)
        assert PW not in json.dumps(bot_api.calls, ensure_ascii=False)  # in keiner Antwort von Ægis
        await core.telegram.stop()

    run(scenario())
    assert PW not in all_text(core)
