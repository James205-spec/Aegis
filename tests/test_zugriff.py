"""Desktop-Zugriff (aegis/zugriff): Ægis bedient Mac oder PC nur nach „Erlauben“ per Knopf – im Chat oder in Telegram.

Die Steuerung des Rechners ist nachgebaut (FakeSteuerung): Sie zeichnet jeden Aufruf auf, sodass die Tests prüfen
können, dass vor dem Knopfdruck wirklich nichts passiert."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.security import hash_password
from aegis.zugriff import aktionen, plattform, service
from aegis.zugriff.aktionen import ZugriffError

from .conftest import EMPLOYEE, ask, login_as, make_user, standalone_core


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("AEGIS_ZUGRIFF_FAKE", "mac")
    ctl = plattform.FakeSteuerung("mac")
    plattform.set_steuerung(ctl)
    yield ctl
    plattform.set_steuerung(None)


@pytest.fixture
def mac(admin, core, tmp_path, fake):
    """Admin in der Ægis-App auf „seinem Mac“ (Ægis-Ordner vorhanden = eigener Rechner)."""
    core.config.drop_dir = str(tmp_path / "Ægis")
    return admin


def enable(client, rechte=("sehen",), aktiv=True) -> dict:
    response = client.put("/api/zugriff/dieser-rechner", json={"aktiv": aktiv, "rechte": list(rechte)})
    assert response.status_code == 200, response.text
    return response.json()


def tool_ctx(core, channel: str = "web") -> ToolContext:
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"], channel)
    return ToolContext(core=core, user=user, conversation_id=conv["id"], channel=channel)


def request(ctx: ToolContext, **args) -> dict:
    return run(TOOLS_BY_NAME["desktop_zugriff"].handler(ctx, **args))


# --- Schritte prüfen ----------------------------------------------------------------------------------------------
def test_steps_are_validated_and_dangerous_ones_refused():
    steps = aktionen.schritte([{"aktion": "screenshot"}, {"aktion": "Programm öffnen", "programm": "Rechner"},
                               {"aktion": "tippen", "text": "12*7="}, {"aktion": "tasten", "tasten": "Strg + Umschalt + N"},
                               {"aktion": "klick", "x": 100.4, "y": "200", "doppelt": True}])
    assert [s["aktion"] for s in steps] == ["bildschirm", "oeffnen", "tippen", "tasten", "klicken"]
    assert steps[3]["tasten"] == ["ctrl", "shift", "n"] and steps[4] == {"aktion": "klicken", "x": 100, "y": 200, "doppelt": True}
    assert aktionen.rechte_fuer(steps) == ["sehen", "programme", "bedienen"]
    assert aktionen.beschreiben(steps[3]) == "Tasten Strg+Umschalt+N drücken"
    for name in ("Terminal", "iTerm", "PowerShell", "cmd", "Windows Terminal", "Skript-Editor", "regedit"):
        with pytest.raises(ZugriffError, match="nie"):
            aktionen.schritt({"aktion": "oeffnen", "programm": name})
    for combo in ("Win+R", "cmd+space", "strg+alt+t"):
        with pytest.raises(ZugriffError, match="Ausführen-Dialog"):
            aktionen.tasten(combo)
    for target in ("~/Downloads/setup.exe", "/Users/robin/run.sh", "file:///etc/passwd", "javascript:alert(1)",
                   "ftp://server/x"):
        with pytest.raises(ZugriffError):
            aktionen.schritt({"aktion": "datei", "ziel": target})
    assert aktionen.schritt({"aktion": "datei", "ziel": "www.nordlicht.example"})["ziel"] == "https://www.nordlicht.example"
    with pytest.raises(ZugriffError, match="Pfad"):
        aktionen.schritt({"aktion": "oeffnen", "programm": "/bin/zsh; rm -rf ~"})
    with pytest.raises(ZugriffError, match="Höchstens 12"):
        aktionen.schritte([{"aktion": "bildschirm"}] * 13)
    with pytest.raises(ZugriffError, match="Nur zu warten"):
        aktionen.schritte([{"aktion": "warten", "sekunden": 2}])


# --- Freigabe nur auf dem Rechner selbst ------------------------------------------------------------------------------
def test_release_only_on_the_device_itself(admin, core, fake):
    response = admin.put("/api/zugriff/dieser-rechner", json={"aktiv": True, "rechte": ["sehen"]})
    assert response.status_code == 422 and "nie aus der Ferne" in response.json()["detail"]
    data = admin.get("/api/zugriff").json()
    assert data["dieser_rechner"]["verfuegbar"] is False and data["geraete"] == []
    ctx = tool_ctx(core)
    assert "Noch kein Rechner freigegeben" in request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}])["fehler"]


def test_release_is_stored_locally_not_in_the_synced_database(mac, core):
    data = enable(mac, ["sehen", "programme"])
    assert data["aktiv"] and data["rechte"] == ["sehen", "programme"] and data["ist_besitzer"]
    local = json.loads((core.config.data_dir / service.CONFIG_NAME).read_text())
    assert local["aktiv"] is True and local["rechte"] == ["sehen", "programme"]
    device = mac.get("/api/zugriff").json()["geraete"][0]
    assert device["hier"] and device["online"] and device["system"] == "mac"
    # Wer in der (abgeglichenen) Datenbank „aktiv“ setzt, schaltet den Rechner damit nicht frei
    enable(mac, ["sehen"], aktiv=False)
    core.db.x("UPDATE desktop_geraete SET aktiv = 1, rechte = ?", (json.dumps(["sehen", "programme", "bedienen"]),))
    assert service.load_local(core)["aktiv"] is False


# --- Ablauf: Anfrage → Knopf → Ausführung -------------------------------------------------------------------------------
def test_nothing_happens_before_allow_then_runs_once(mac, core, fake):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}, {"aktion": "fenster"}],
                  anlass="Was ist gerade offen?")
    assert out["wartet_auf_erlaubnis"] and "NICHTS passiert" in out["hinweis"]
    assert ctx.zugriffe == [{"id": out["zugriff_id"]}]
    assert service.execute_ready(core) == 0 and fake.calls == []  # ohne Knopf: nichts

    card = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert card["status"] == "wartet" and card["darf_entscheiden"]
    assert [s["text"] for s in card["schritte"]] == ["Bildschirmfoto machen", "Offene Programme und Fenster auflisten"]
    assert card["rechte"] == [aktionen.RECHTE["sehen"]]

    # Dieselbe Bitte noch einmal (Modell wiederholt sich): keine zweite Karte
    assert request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}, {"aktion": "fenster"}])["zugriff_id"] == out["zugriff_id"]

    decided = mac.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True}).json()
    assert decided["status"] == "erlaubt" and decided["decided_via"] == "chat"
    assert service.execute_ready(core) == 1
    assert fake.calls == [("bildschirm",), ("fenster",)]
    assert service.execute_ready(core) == 0 and len(fake.calls) == 2  # genau einmal

    done = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert done["status"] == "erledigt" and len(done["dateien"]) == 1
    shot = mac.get(done["dateien"][0]["url"])
    assert shot.status_code == 200 and shot.content[:3] == b"\xff\xd8\xff"  # JPEG
    assert "Safari" in done["ergebnis"][1]["ergebnis"]
    # Ergebnis steht als Nachricht im Gespräch – mit Bild, damit Ægis es bei der nächsten Frage kennt
    msg = core.db.one("SELECT * FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
                      (ctx.conversation_id,))
    meta = json.loads(msg["meta"])
    assert "Zugriff auf" in msg["content"] and "erlaubt im Chat" in msg["content"] and len(meta["files"]) == 1
    status = request(ctx, action="status")
    assert status["stand"] == "Erledigt" and status["bilder"] == 1
    log = [r["action"] for r in core.db.q("SELECT action FROM audit_log WHERE action LIKE 'zugriff_%' ORDER BY id")]
    assert log == ["zugriff_freigabe", "zugriff_anfrage", "zugriff_erlaubt", "zugriff_ausgefuehrt"]


def test_decline_and_expiry_do_nothing(mac, core, fake):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    first = request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}])
    assert mac.post(f"/api/zugriff/{first['zugriff_id']}/entscheiden", json={"erlauben": False}).json()["status"] == "abgelehnt"
    again = mac.post(f"/api/zugriff/{first['zugriff_id']}/entscheiden", json={"erlauben": True})
    assert again.status_code == 422 and "schon entschieden" in again.json()["detail"]

    second = request(ctx, geraet="mac", schritte=[{"aktion": "fenster"}])
    core.db.x("UPDATE desktop_zugriffe SET expires_at = ? WHERE id = ?", (now() - 1, second["zugriff_id"]))
    late = mac.post(f"/api/zugriff/{second['zugriff_id']}/entscheiden", json={"erlauben": True})
    assert late.status_code == 422 and "Abgelaufen" in late.json()["detail"]
    service.expire(core)
    assert core.db.val("SELECT status FROM desktop_zugriffe WHERE id = ?", (second["zugriff_id"],)) == "abgelaufen"
    assert service.execute_ready(core) == 0 and fake.calls == []


def test_rights_are_checked_when_asking_and_again_on_the_device(mac, core, fake):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    refused = request(ctx, geraet="mac", schritte=[{"aktion": "oeffnen", "programm": "Rechner"}, {"aktion": "tippen", "text": "1+1"}])
    assert "nicht freigegeben" in refused["fehler"] and "Tippen" in refused["fehler"]

    enable(mac, ["sehen", "programme", "bedienen"])
    out = request(ctx, geraet="mac", schritte=[{"aktion": "oeffnen", "programm": "Rechner"}, {"aktion": "tippen", "text": "1+1"}])
    mac.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True})
    enable(mac, ["sehen", "programme"])  # zwischen Erlauben und Ausführen „Tippen“ zurückgenommen
    service.execute_ready(core)
    row = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert row["status"] == "fehler" and "Tippen" in row["fehler"] and fake.calls == []


def test_forged_or_stale_approvals_are_not_executed(mac, core, fake):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    ids = [request(ctx, geraet="mac", schritte=[{"aktion": a}])["zugriff_id"] for a in ("bildschirm", "fenster", "programme")]
    user_id = ctx.user["id"]
    # 1) „erlaubt“ direkt in die Datenbank geschrieben (nicht über einen Knopf)
    core.db.x("UPDATE desktop_zugriffe SET status = 'erlaubt', decided_at = ?, decided_by = ?, decided_via = '' WHERE id = ?",
              (now(), user_id, ids[0]))
    # 2) vor über 10 Minuten erlaubt
    core.db.x("UPDATE desktop_zugriffe SET status = 'erlaubt', decided_at = ?, decided_by = ?, decided_via = 'chat' WHERE id = ?",
              (now() - 11 * 60, user_id, ids[1]))
    # 3) von jemand anderem erlaubt
    other = make_user(mac, EMPLOYEE)
    core.db.x("UPDATE desktop_zugriffe SET status = 'erlaubt', decided_at = ?, decided_by = ?, decided_via = 'chat' WHERE id = ?",
              (now(), other["id"], ids[2]))
    service.execute_ready(core)
    assert fake.calls == []
    reasons = [mac.get(f"/api/zugriff/{i}").json()["fehler"] for i in ids]
    assert "Knopf" in reasons[0] and "älter als 10 Minuten" in reasons[1] and "Besitzer" in reasons[2]


def test_other_users_cannot_see_or_decide(mac, client, core, fake):
    enable(mac, ["sehen"])
    out = request(tool_ctx(core), geraet="", schritte=[{"aktion": "bildschirm"}])
    make_user(mac, EMPLOYEE)
    max_client = login_as(client.app, EMPLOYEE)
    assert max_client.get(f"/api/zugriff/{out['zugriff_id']}").status_code == 404
    assert max_client.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True}).status_code == 404
    assert max_client.get("/api/zugriff").json()["geraete"] == []  # fremde Rechner sieht man nicht
    max_user = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    assert "Noch kein Rechner" in run(TOOLS_BY_NAME["desktop_zugriff"].handler(
        ToolContext(core=core, user=max_user), schritte=[{"aktion": "bildschirm"}]))["fehler"]


def test_failed_step_stops_the_rest(mac, core, fake):
    enable(mac, ["sehen", "programme", "bedienen"])
    ctx = tool_ctx(core)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "beenden", "programm": "Keynote"}, {"aktion": "tippen", "text": "x"}])
    mac.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True})
    service.execute_ready(core)
    row = mac.get(f"/api/zugriff/{out['zugriff_id']}").json()
    assert row["status"] == "fehler" and "läuft gerade nicht" in row["fehler"]
    assert ("tippen", "x") not in fake.calls and len(row["ergebnis"]) == 1


def test_click_points_follow_the_last_screenshot(mac, core, fake, monkeypatch):
    enable(mac, ["sehen", "bedienen"])
    big = plattform.verkleinern  # Retina: 2880 Pixel breit, Bildschirm 1440 Punkte → Bild 1440, Faktor 1

    def shot(bereich=""):
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGB", (3840, 2160), (10, 20, 30)).save(buf, "PNG")
        return big(buf.getvalue())  # 4K ohne Punktangabe: Bild 1600 breit, Klicks ×2,4
    monkeypatch.setattr(fake, "bildschirm", shot)
    ctx = tool_ctx(core)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}, {"aktion": "klicken", "x": 100, "y": 50}])
    mac.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True})
    service.execute_ready(core)
    assert ("klicken", 240, 120, False, False) in fake.calls
    assert service.load_local(core)["faktor"] == 2.4


def test_ui_elements_are_listed_with_their_middle_in_screenshot_points():
    from aegis.zugriff import elemente

    raw = [{"rolle": "AXButton", "name": "Sichern", "x": 1000, "y": 600, "b": 120, "h": 40},
           {"rolle": "AXButton", "name": "Sichern", "x": 1001, "y": 601, "b": 120, "h": 40},  # doppelt gemeldet
           {"rolle": "AXCheckBox", "unterrolle": "AXSwitch", "name": "WLAN", "x": 800, "y": 200, "b": 40, "h": 20,
            "zusatz": "ein"},
           {"rolle": "AXStaticText", "name": "Möchtest du sichern?", "x": 900, "y": 500, "b": 300, "h": 20},
           {"rolle": "AXButton", "name": "", "x": 10, "y": 10, "b": 30, "h": 30},  # ohne Namen
           {"rolle": "AXButton", "name": "Unsichtbar", "x": 10, "y": 10, "b": 0, "h": 0},
           {"rolle": "AXGroup", "name": "Gruppe", "x": 0, "y": 0, "b": 500, "h": 500}]  # keine Bedienrolle
    items = elemente.aufbereiten(raw, 2.0, breite=1440, hoehe=900)
    assert items == [{"rolle": "Schalter", "name": "WLAN", "x": 410, "y": 105, "zusatz": "ein"},
                     {"rolle": "Knopf", "name": "Sichern", "x": 530, "y": 310},
                     {"rolle": "Text", "name": "Möchtest du sichern?", "x": 525, "y": 255}]
    assert elemente.rolle("ControlType.Button") == "Knopf" and elemente.rolle("Edit") == "Textfeld"
    text = elemente.text({"programm": "TextEdit", "titel": "Brief"}, items, 1440, 900)
    assert text.splitlines()[0] == "Vorderes Fenster: TextEdit – „Brief“"
    assert "- Knopf „Sichern“ bei x 530, y 310" in text and "(Mitte, in Punkten des Bildschirmfotos 1440 × 900)" in text
    assert "Keine bedienbaren Elemente" in elemente.text(None, [])


def test_elements_step_reports_the_list_in_the_chat(mac, core, fake):
    enable(mac, ["sehen"])
    ctx = tool_ctx(core)
    out = request(ctx, geraet="mac", schritte=[{"aktion": "bildschirm"}, {"aktion": "elemente"}], anlass="Knöpfe")
    assert out["schritte"][1] == "Knöpfe, Felder und Menüs des vorderen Fensters mit Position auflisten"
    mac.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True})
    service.execute_ready(core)
    assert fake.calls == [("bildschirm",), ("elemente",)]
    msg = core.db.one("SELECT * FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
                      (ctx.conversation_id,))
    lines = msg["content"].splitlines()
    head = next(n for n, line in enumerate(lines) if line.startswith("2. ✓ Knöpfe"))
    assert lines[head].endswith(":") and lines[head + 1].startswith("   Vorderes Fenster: ")
    assert any(line.startswith("   - Knopf „Schließen“ bei x ") for line in lines)
    assert any(line.startswith("   - Zeile „Eintrag 1“ bei x ") for line in lines)
    assert service.ergebnis_text("Mac", "chat", [{"text": "Bildschirmfoto machen", "ok": True,
                                                  "ergebnis": "Bildschirmfoto 1440 × 900"}]).endswith(
        "1. ✓ Bildschirmfoto machen – Bildschirmfoto 1440 × 900")


# --- Im Chat (Demo-Modus) -----------------------------------------------------------------------------------------------
def test_chat_asks_with_a_card_and_never_runs_on_yes(mac, core, fake):
    enable(mac, ["sehen"])
    message, _ = ask(mac, "Mach ein Bildschirmfoto vom Mac")
    zugriffe = message["meta"]["zugriffe"]
    assert len(zugriffe) == 1 and "Erlauben" in message["content"]
    conv = core.db.val("SELECT conversation_id FROM messages WHERE id = ?", (message["id"],))
    ask(mac, "Ja", conversation=conv)  # ein „Ja“ im Text erlaubt nichts
    service.execute_ready(core)
    assert fake.calls == []
    assert mac.get(f"/api/zugriff/{zugriffe[0]['id']}").json()["status"] == "wartet"


def test_desktop_tools_only_load_when_the_message_fits():
    from aegis.agent import lean

    assert "Desktop" in lean.triggered("Mach ein Bildschirmfoto vom Mac")
    assert "Desktop" in lean.triggered("Öffne Excel auf meinem PC")
    assert "Desktop" not in lean.triggered("Wie viele Urlaubstage habe ich?")


# --- Telegram: dieselben Knöpfe von unterwegs ---------------------------------------------------------------------------
class FakeBot:
    """Bot-API nachgestellt: zeichnet alle Methoden mit Parametern auf."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "aegis_test_bot"}})
        body = json.loads(request.content) if request.headers.get("content-type", "").startswith("application/json") else {}
        self.calls.append((method, body))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 40 + len(self.calls)}})

    def of(self, method: str) -> list[dict]:
        return [body for name, body in self.calls if name == method]


@pytest.fixture
def tg(config, tmp_path, fake):
    bot_api = FakeBot()
    core = standalone_core(config, httpx.MockTransport(bot_api))
    core.config.drop_dir = str(tmp_path / "Ægis")
    for name, email, role, chat in [("Robin", "robin@firma.de", "admin", "555"), ("Max", "max@firma.de", "mitarbeiter", "777")]:
        core.db.x("INSERT INTO users(email, name, password_hash, role, telegram_chat_id, created_at) VALUES(?,?,?,?,?,?)",
                  (email, name, hash_password("Sehr-Geheim-2026"), role, chat, now()))
    for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo"}.items():
        core.set(key, value)
    robin = core.db.one("SELECT * FROM users WHERE email = 'robin@firma.de'")
    service.set_this_device(core, robin, True, ["sehen", "programme", "bedienen"])
    yield core, bot_api, robin
    core.close()


def callback(data: str, chat: int = 555, sender: int | None = None) -> dict:
    return {"update_id": 9, "callback_query": {"id": "cb1", "data": data, "from": {"id": sender or chat},
                                               "message": {"message_id": 41, "chat": {"id": chat, "type": "private"}}}}


def test_telegram_prompt_with_buttons_and_result(tg, fake):
    core, bot_api, robin = tg

    async def scenario():
        await core.telegram.start(poll=False)
        conv = create_conversation(core, robin["id"], "telegram")
        data = service.create(core, robin, "mac", [{"aktion": "oeffnen", "programm": "Rechner"},
                                                   {"aktion": "tippen", "text": "12*7="}, {"aktion": "bildschirm"}],
                              "Rechnet 12 mal 7", conv["id"], "telegram")
        await service.telegram_tick(core)
        prompt = bot_api.of("sendMessage")[-1]
        assert prompt["chat_id"] == "555" and "<b>Ægis</b> fragt" in prompt["text"]
        assert "Programm „Rechner“ öffnen" in prompt["text"] and "Text eintippen: „12*7=“" in prompt["text"]
        buttons = prompt["reply_markup"]["inline_keyboard"][0]
        assert [b["text"] for b in buttons] == ["Erlauben", "Ablehnen"]
        assert buttons[0]["callback_data"] == f"zg:ja:{data['id']}"
        await service.telegram_tick(core)
        assert len(bot_api.of("sendMessage")) == 1  # nur einmal fragen

        # Fremdes Konto und fremder Absender im richtigen Chat: abgewiesen
        await core.telegram.handle_update(callback(f"zg:ja:{data['id']}", chat=777))
        await core.telegram.handle_update(callback(f"zg:ja:{data['id']}", chat=555, sender=999))
        assert [c["text"] for c in bot_api.of("answerCallbackQuery")][-2:] == [
            "Diese Zugriffsanfrage gibt es nicht.", "Dieses Telegram-Konto darf das nicht entscheiden."]
        assert service.get(core, robin, data["id"])["status"] == "wartet" and fake.calls == []

        await core.telegram.handle_update(callback(f"zg:ja:{data['id']}"))
        assert bot_api.of("answerCallbackQuery")[-1]["text"].startswith("Erlaubt")
        edited = bot_api.of("editMessageText")[-1]
        assert edited["message_id"] == 41 and "Erlaubt in Telegram" in edited["text"] and "reply_markup" not in edited

        service.execute_ready(core)
        assert [c[0] for c in fake.calls] == ["oeffnen", "tippen", "bildschirm"]
        await service.telegram_tick(core)
        result = bot_api.of("sendMessage")[-1]["text"]
        assert "<b>Ægis</b> · Zugriff auf" in result and "erledigt" in result
        photos = [name for name, _ in bot_api.calls if name == "sendPhoto"]
        assert photos == ["sendPhoto"]
        await core.telegram.stop()

    run(scenario())


def test_telegram_decline_and_web_requests_also_ask_there(tg, fake):
    core, bot_api, robin = tg

    async def scenario():
        await core.telegram.start(poll=False)
        web = service.create(core, robin, "", [{"aktion": "fenster"}], "", "", "web")
        await service.telegram_tick(core)
        assert "Offene Programme" in bot_api.of("sendMessage")[-1]["text"]  # „Auch in Telegram nachfragen“ ist an
        await core.telegram.handle_update(callback(f"zg:nein:{web['id']}"))
        assert service.get(core, robin, web["id"])["status"] == "abgelehnt"
        assert "Abgelehnt in Telegram" in bot_api.of("editMessageText")[-1]["text"]

        core.set("zugriff_telegram", "0")
        quiet = service.create(core, robin, "", [{"aktion": "programme"}], "", "", "web")
        count = len(bot_api.of("sendMessage"))
        await service.telegram_tick(core)
        assert len(bot_api.of("sendMessage")) == count  # aus: Anfragen aus dem Chat nur im Chat
        assert service.get(core, robin, quiet["id"])["status"] == "wartet"
        await core.telegram.stop()

    run(scenario())


def test_telegram_command_lists_devices(tg):
    core, bot_api, robin = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update({"update_id": 3, "message": {"chat": {"id": 555, "type": "private"},
                                                                         "from": {"id": 555}, "text": "/zugriff"}})
        text = bot_api.of("sendMessage")[-1]["text"]
        assert "Desktop-Zugriff" in text and "(Mac) – freigegeben" in text
        await core.telegram.stop()

    run(scenario())


def test_status_command_shows_waiting_access(tg):
    from aegis import progress

    core, _, robin = tg
    service.create(core, robin, "mac", [{"aktion": "bildschirm"}])
    groups = progress.collect(core, robin, "zugriff")
    assert groups and groups[0]["items"][0]["stand"] == "Wartet auf Ihre Erlaubnis"
