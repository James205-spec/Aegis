"""Live session for desktop access (0.87.0): one button press, then further requests from the same chat run for 15
minutes without a new card – and the tool hands the result straight back to the model (faster, like OpenAI Skydive).

What must never change: only the owner starts a session, only by button; only the rights shown at the start; never for
background jobs or another chat; the computer checks the session again before every step; stopping works at once in
the chat, in Telegram and on the computer itself."""
from __future__ import annotations

import threading
import time

from aegis.agent import zugriff_tools
from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.zugriff import service

from .test_zugriff import callback, enable, fake, mac, request, run, tg, tool_ctx  # noqa: F401 – fixtures


def start_live(client, core, ctx, steps=None) -> dict:
    """First request with a card, allowed with „Live-Sitzung“, run once on the computer."""
    out = request(ctx, geraet="mac", schritte=steps or [{"aktion": "bildschirm"}], anlass="Rechner bedienen")
    assert out["wartet_auf_erlaubnis"]
    card = client.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert card["sitzung_moeglich"] and card["sitzung_minuten"] == 15 and card["sitzung"] is None
    decided = client.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True, "sitzung": True}).json()
    assert decided["status"] == "erlaubt" and decided["sitzung"]["aktiv"]
    assert decided["sitzung"]["zugriff_id"] == out["zugriff_id"]
    service.execute_ready(core)
    return decided["sitzung"]


def run_soon(core, delay: float = 0.2) -> threading.Thread:
    """The computer picks the request up a moment later – as the background loop does."""
    def work():
        time.sleep(delay)
        service.execute_ready(core)
    thread = threading.Thread(target=work)
    thread.start()
    return thread


def test_live_session_runs_further_steps_without_card_and_returns_the_result(mac, core, fake):
    enable(mac, ["sehen", "programme", "bedienen"])
    ctx = tool_ctx(core)
    session = start_live(mac, core, ctx)
    assert session["rechte"] == ["Bildschirm sehen und offene Programme auflisten",
                                 "Programme, Dateien und Webseiten öffnen und schließen",
                                 "Tippen, Tasten drücken und klicken"]
    assert fake.calls == [("bildschirm",)]

    worker = run_soon(core)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "oeffnen", "programm": "Rechner"},
                                               {"aktion": "tippen", "text": "12*7="}])
    worker.join()
    # No card, no waiting for a later message: the result is in the tool answer itself
    assert "wartet_auf_erlaubnis" not in out and out["erlaubt"] and out["durch"] == "die Live-Sitzung"
    # the third step is the automatic look at the controls afterwards (D7, 0.93.0)
    assert out["fertig"] and not out["fehler"] and [s["ok"] for s in out["schritte"]] == [True, True, True]
    assert out["schritte"][2]["schritt"].startswith("Danach: melden, was sich")
    assert "nächsten Schritt" in out["hinweis"] and out["sitzung_bis"] > now()
    assert fake.calls[1:] == [("oeffnen", "Rechner", ""), ("tippen", "12*7="), ("elemente",)]

    row = core.db.one("SELECT * FROM desktop_zugriffe WHERE id = ?", (out["zugriff_id"],))
    assert row["decided_via"] == f"sitzung:{session['id']}" and row["status"] == "erledigt"
    msg = core.db.one("SELECT content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 1",
                      (ctx.conversation_id,))
    assert "erlaubt in der Live-Sitzung" in msg["content"]

    live = mac.get(f"/api/zugriff/sitzungen?conversation_id={ctx.conversation_id}").json()["sitzungen"]
    assert len(live) == 1 and live[0]["anfragen"] == 1 and live[0]["geraet"]
    log = [r["action"] for r in core.db.q("SELECT action FROM audit_log WHERE action LIKE 'zugriff_%' ORDER BY id")]
    assert "zugriff_sitzung" in log and log.count("zugriff_ausgefuehrt") == 2


def test_tool_reports_honestly_when_the_computer_has_not_answered_yet(mac, core, fake, monkeypatch):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    start_live(mac, core, ctx)
    monkeypatch.setattr(zugriff_tools, "WARTEN", 0.3)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "fenster"}])  # nobody runs it
    assert out["erlaubt"] and out["fertig"] is False and "noch nicht geantwortet" in out["hinweis"]


def test_session_is_bound_to_chat_rights_and_people(mac, core, fake):
    enable(mac, ["sehen", "programme", "bedienen"])
    ctx = tool_ctx(core)
    start_live(mac, core, ctx, [{"aktion": "bildschirm"}])
    # Rights are those the computer granted when the session started – removing one ends the session at once
    enable(mac, ["sehen", "programme"])
    assert mac.get("/api/zugriff/sitzungen").json()["sitzungen"] == []
    ended = core.db.one("SELECT * FROM desktop_sitzungen")
    assert ended["ended_via"] == "rechner"

    enable(mac, ["sehen", "programme", "bedienen"])
    enable(mac, ["sehen"])  # only "sehen" left for the new session
    start_live(mac, core, ctx, [{"aktion": "bildschirm"}])
    enable(mac, ["sehen", "programme", "bedienen"])  # adding rights later does not widen the running session
    asks = request(ctx, geraet="mac", schritte=[{"aktion": "oeffnen", "programm": "Rechner"}])
    assert asks["wartet_auf_erlaubnis"]

    # Another chat of the same person: normal card
    other = tool_ctx(core)
    assert request(other, geraet="mac", schritte=[{"aktion": "fenster"}])["wartet_auf_erlaubnis"]
    # Background jobs never use a session, even in the same conversation
    job = ToolContext(core=core, user=ctx.user, conversation_id=ctx.conversation_id, channel="auftrag")
    out = run(TOOLS_BY_NAME["desktop_zugriff"].handler(job, geraet="mac", schritte=[{"aktion": "programme"}]))
    assert out["wartet_auf_erlaubnis"]
    pending = core.db.one("SELECT * FROM desktop_zugriffe WHERE id = ?", (out["zugriff_id"],))
    assert pending["status"] == "wartet"
    card = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert card["sitzung_moeglich"] is False  # no session button for background jobs


def test_no_session_without_a_chat_and_sessions_expire(mac, core, fake):
    enable(mac, ["sehen"])
    data = service.create(core, core.db.one("SELECT * FROM users WHERE role = 'admin'"), "mac",
                          [{"aktion": "bildschirm"}], "", "", "web")
    assert data["sitzung_moeglich"] is False
    decided = mac.post(f"/api/zugriff/{data['id']}/entscheiden", json={"erlauben": True, "sitzung": True}).json()
    assert decided["status"] == "erlaubt" and decided["sitzung"] is None  # allowed once, but no session

    ctx = tool_ctx(core)
    session = start_live(mac, core, ctx)
    core.db.x("UPDATE desktop_sitzungen SET ends_at = ? WHERE id = ?", (now() - 1, session["id"]))
    assert request(ctx, geraet="mac", schritte=[{"aktion": "fenster"}])["wartet_auf_erlaubnis"]


def test_ending_a_session_stops_the_next_step_and_queued_requests(mac, core, fake, monkeypatch):
    enable(mac, ["sehen", "bedienen"])
    ctx = tool_ctx(core)
    session = start_live(mac, core, ctx)
    monkeypatch.setattr(zugriff_tools, "WARTEN", 0.0)

    # Ended between "allowed" and "run": not executed
    queued = request(ctx, geraet="mac", schritte=[{"aktion": "fenster"}])
    assert mac.post(f"/api/zugriff/sitzungen/{session['id']}/beenden").json()["beendet"] == 1
    service.execute_ready(core)
    row = mac.get(f"/api/zugriff/{queued['zugriff_id']}").json()
    assert row["status"] == "fehler" and "beendet" in row["fehler"] and fake.calls == [("bildschirm",)]
    assert request(ctx, geraet="mac", schritte=[{"aktion": "fenster"}])["wartet_auf_erlaubnis"]

    # Ended while it runs: the computer checks before every step, the rest is not done
    session = start_live(mac, core, ctx)
    calls_before = len(fake.calls)
    original = fake.tippen

    def type_and_stop(text):
        original(text)
        service.beende_sitzung(core, None, session["id"], "telegram")
    monkeypatch.setattr(fake, "tippen", type_and_stop)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "tippen", "text": "a"}, {"aktion": "tippen", "text": "b"},
                                               {"aktion": "bildschirm"}])
    service.execute_ready(core)
    done = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert done["status"] == "fehler" and "beendet" in done["fehler"]
    assert fake.calls[calls_before:] == [("tippen", "a")]


def test_forged_session_approvals_are_not_executed(mac, core, fake):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    session = start_live(mac, core, ctx)
    other = tool_ctx(core)
    user_id = ctx.user["id"]
    a = request(other, geraet="mac", schritte=[{"aktion": "fenster"}])["zugriff_id"]
    b = request(other, geraet="mac", schritte=[{"aktion": "programme"}])["zugriff_id"]
    # A real session id, but from another chat – and an invented one
    core.db.x("UPDATE desktop_zugriffe SET status = 'erlaubt', decided_at = ?, decided_by = ?, decided_via = ? WHERE id = ?",
              (now(), user_id, f"sitzung:{session['id']}", a))
    core.db.x("UPDATE desktop_zugriffe SET status = 'erlaubt', decided_at = ?, decided_by = ?, decided_via = ? WHERE id = ?",
              (now(), user_id, "sitzung:erfunden", b))
    service.execute_ready(core)
    assert fake.calls == [("bildschirm",)]
    for zid in (a, b):
        assert "keine passende Live-Sitzung" in mac.get(f"/api/zugriff/{zid}").json()["fehler"]


def test_settings_list_and_end_all(mac, core, fake):
    enable(mac, ["sehen"])
    start_live(mac, core, tool_ctx(core))
    start_live(mac, core, tool_ctx(core))
    data = mac.get("/api/zugriff").json()
    assert len([s for s in data["sitzungen"] if s["aktiv"]]) == 2
    assert mac.post("/api/zugriff/sitzungen/beenden").json()["beendet"] == 2
    assert mac.get("/api/zugriff/sitzungen").json()["sitzungen"] == []
    # Turning access off on the computer also ends sessions
    start_live(mac, core, tool_ctx(core))
    enable(mac, ["sehen"], aktiv=False)
    assert mac.get("/api/zugriff/sitzungen").json()["sitzungen"] == []


def test_telegram_live_button_and_stop_command(tg, fake):
    core, bot_api, robin = tg

    async def scenario():
        await core.telegram.start(poll=False)
        conv = create_conversation(core, robin["id"], "telegram")
        data = service.create(core, robin, "mac", [{"aktion": "bildschirm"}], "Was ist offen?", conv["id"], "telegram")
        await service.telegram_tick(core)
        prompt = bot_api.of("sendMessage")[-1]
        rows = prompt["reply_markup"]["inline_keyboard"]
        assert [b["text"] for b in rows[0]] == ["Erlauben", "Ablehnen"]
        assert rows[1][0]["callback_data"] == f"zg:live:{data['id']}" and "Live-Sitzung" in rows[1][0]["text"]
        assert "/stopp beendet sie sofort" in prompt["text"]

        await core.telegram.handle_update(callback(f"zg:live:{data['id']}"))
        assert "Live-Sitzung läuft" in bot_api.of("answerCallbackQuery")[-1]["text"]
        assert service.aktive_sitzung(core, robin["id"], service.host(), conv["id"])
        service.execute_ready(core)

        follow = service.create(core, robin, "mac", [{"aktion": "fenster"}], "", conv["id"], "telegram")
        assert follow["status"] == "erlaubt"
        await service.telegram_tick(core)
        assert len([b for b in bot_api.of("sendMessage") if "fragt:" in b["text"]]) == 1  # no second prompt

        await core.telegram.handle_update({"update_id": 5, "message": {"chat": {"id": 555, "type": "private"},
                                                                         "from": {"id": 555}, "text": "/stopp"}})
        assert "Live-Sitzung am Rechner" in bot_api.of("sendMessage")[-1]["text"]
        assert service.aktive_sitzung(core, robin["id"], service.host(), conv["id"]) is None
        service.execute_ready(core)  # the follow-up was allowed by the session, which is now over
        assert "beendet" in service.get(core, robin, follow["id"])["fehler"]
        await core.telegram.stop()

    run(scenario())


def test_session_table_travels_with_the_sync(core):
    from aegis import sync

    infos = sync.describe(core.db, "main")
    assert "desktop_sitzungen" in infos and "desktop_zugriff_tg" not in infos
