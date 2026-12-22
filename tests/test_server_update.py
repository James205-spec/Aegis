"""Automatische Updates in Ægis selbst (aegis/selfupdate.py): Stand anzeigen, Prüfung anfordern, pausieren,
„beschäftigt?“ für das Update, Mitteilung nach dem Neustart, Chat-Werkzeug und der Blick der Mac-App auf den Pi."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from aegis import __version__, selfupdate
from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext, tools_for

from .conftest import ADMIN, EMPLOYEE, ask, login_as, make_user
from .test_sync import fill, move_and_pair, pi  # noqa: F401 – Fixture „pi“

STATUS = {
    "aktiv": True, "zustand": "aktualisiert", "meldung": "Ægis wurde auf 0.34.0 aktualisiert.",
    "geprueft_am": 1_763_130_000.0, "zweig": "main",
    "installiert": {"commit": "a1b2c3d", "version": "0.34.0"},
    "verfuegbar": {"commit": "a1b2c3d", "version": "0.34.0", "zeit": 1_763_129_000.0},
    "letztes_update": {"am": 1_763_130_000.0, "von": "0.33.1", "auf": "0.34.0", "commit": "a1b2c3d"},
    "fehlgeschlagen": None, "verlauf": [{"am": 1_763_130_000.0, "art": "aktualisiert", "text": "0.33.1 → 0.34.0"}],
    "intervall_min": 15, "naechste_pruefung": 1_763_130_900.0,
}


def install_updates(core, status: dict | None = STATUS):
    """Wie deploy/install.sh: Ordner anlegen; das Update schreibt danach seinen Status hinein."""
    folder = selfupdate.folder(core)
    folder.mkdir(exist_ok=True)
    if status is not None:
        (folder / "status.json").write_text(json.dumps(status), encoding="utf-8")
    return folder


def test_not_offered_without_installer(admin, core):
    data = admin.get("/api/server-update").json()
    assert data["ort"] == "hier" and data["eingerichtet"] is False
    assert admin.post("/api/server-update/pruefen").status_code == 409
    assert "server_update" in {t.name for t in tools_for(ToolContext(core=core, user=core.db.one(
        "SELECT * FROM users WHERE role = 'admin'")))}


def test_status_check_and_pause_from_the_settings(admin, core):
    folder = install_updates(core)
    data = admin.get("/api/server-update").json()
    assert data["eingerichtet"] and data["zustand"] == "aktualisiert"
    assert data["installiert"]["version"] == "0.34.0" and data["version_laufend"] == __version__
    assert data["pausiert"] is False and data["angefordert"] is False

    response = admin.post("/api/server-update/pruefen")
    assert response.status_code == 200, response.text
    assert response.json()["angefordert"] is True
    assert (folder / "anfordern").exists()  # aegis-update.path startet daraufhin das Update

    assert admin.post("/api/server-update/pause", json={"pausiert": True}).json()["pausiert"] is True
    assert (folder / "pausiert").exists()
    assert admin.post("/api/server-update/pause", json={"pausiert": False}).json()["pausiert"] is False
    assert not (folder / "pausiert").exists()
    actions = {r["action"] for r in core.db.q("SELECT action FROM audit_log")}
    assert {"server_update_requested", "server_update_paused", "server_update_resumed"} <= actions


def test_only_admins(admin, core):
    install_updates(core)
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/server-update").status_code == 403
    assert employee.post("/api/server-update/pruefen").status_code == 403
    assert not (selfupdate.folder(core) / "anfordern").exists()


def test_first_check_pending(admin, core):
    install_updates(core, status=None)
    data = admin.get("/api/server-update").json()
    assert data["eingerichtet"] and data["zustand"] == "neu"


def test_busy_endpoint_only_answers_the_local_updater(client):
    local = TestClient(client.app, client=("127.0.0.1", 40000))
    assert local.get("/api/server-update/beschaeftigt").json() == {"beschaeftigt": False, "gruende": []}
    # Über einen Proxy (Caddy, tailscale serve) oder von außen: nicht vorhanden
    assert local.get("/api/server-update/beschaeftigt", headers={"X-Forwarded-For": "100.64.0.7"}).status_code == 404
    assert client.get("/api/server-update/beschaeftigt").status_code == 404


def test_busy_while_an_answer_is_written_or_a_long_upload_runs(client, core):
    state = client.app.state
    assert selfupdate.busy_reasons(state) == []
    state.busy_conversations.add("c1")
    assert "eine Antwort wird geschrieben" in selfupdate.busy_reasons(state)
    state.busy_conversations.clear()
    state.requests_in_flight[object()] = time.monotonic()  # gerade erst begonnen: zählt noch nicht
    assert selfupdate.busy_reasons(state) == []
    state.requests_in_flight[object()] = time.monotonic() - 10
    assert "eine Übertragung läuft" in selfupdate.busy_reasons(state)
    state.requests_in_flight.clear()
    user = core.db.one("SELECT id FROM users LIMIT 1")
    if user:
        core.db.x("INSERT INTO osint_cases(id, user_id, kind, target, purpose, created_at, expires_at) "
                  "VALUES('x', ?, 'domain', 'beispiel.de', 'pruefung', ?, ?)", (user["id"], time.time(), time.time() + 99))
        assert "eine OSINT-Recherche läuft" in selfupdate.busy_reasons(state)


def test_requests_in_flight_are_tracked_and_released(admin):
    admin.get("/api/server-update")
    assert admin.app.state.requests_in_flight == {}


def test_admins_hear_about_the_update_once(admin, core):
    install_updates(core)
    text = selfupdate.announce(core)
    assert text and "0.34.0" in text
    rows = core.db.q("SELECT text, link FROM notifications")
    assert len(rows) == 1 and rows[0]["link"] == "/#/einstellungen?tab=updates"
    assert selfupdate.announce(core) is None  # nach dem nächsten Neustart nicht noch einmal
    assert len(core.db.q("SELECT id FROM notifications")) == 1


def test_admins_hear_about_a_rollback(admin, core):
    install_updates(core, {**STATUS, "zustand": "zurueckgerollt", "fehlgeschlagen": {
        "commit": "bad0001", "version": "0.34.0", "am": 1_763_131_000.0,
        "fehler": "Ægis antwortet nach dem Neustart nicht."}})
    text = selfupdate.announce(core)
    assert "gescheitert" in text and "antwortet nach dem Neustart nicht" in text and __version__ in text


def test_watchdog_reports_a_silent_self_update_once(admin, core):
    """Steht das Selbst-Update des Pi still (Timer aus, von Hand ohne Git installiert …), erfahren es die Admins –
    bis 0.64 blieb der Pi unbemerkt auf einem alten Stand."""
    import time as _time

    checked = _time.time() - 5 * 3600
    install_updates(core, {**STATUS, "zustand": "aktuell", "geprueft_am": checked, "aktiv": True})
    text = selfupdate.announce(core)
    assert text and "nicht mehr nach Updates gesehen" in text and "aegis-update.timer" in text
    assert selfupdate.announce(core) is None
    # Ein früheres „aktualisiert“ wird dabei nicht noch einmal gemeldet (gemerkte Ereignisse statt nur dem letzten)
    install_updates(core)
    assert selfupdate.announce(core)
    install_updates(core, {**STATUS, "zustand": "aktuell", "geprueft_am": checked, "aktiv": True})
    assert selfupdate.announce(core) is None
    install_updates(core)
    assert selfupdate.announce(core) is None
    # Pausiert ist kein Stillstand
    assert selfupdate.watchdog_event({"zustand": "pausiert", "geprueft_am": checked, "aktiv": True}) is None


def test_watchdog_reports_an_error_that_stays_for_hours():
    now = 1_800_000_000.0
    fresh = {"zustand": "fehler", "meldung": "GitHub nicht erreichbar", "fehler_seit": now - 600, "geprueft_am": now}
    assert selfupdate.watchdog_event(fresh, now) is None
    old = {**fresh, "fehler_seit": now - 7 * 3600}
    key, text, urgent = selfupdate.watchdog_event(old, now)
    assert key.startswith("fehler:") and "GitHub nicht erreichbar" in text and urgent


def test_chat_tool(admin, core):
    folder = install_updates(core)
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    tool = TOOLS_BY_NAME["server_update"].handler
    out = asyncio.run(tool(ctx, action="status"))
    assert out["installiert"] == "0.34.0" and out["letztes_update"].startswith("0.33.1 → 0.34.0")
    out = asyncio.run(tool(ctx, action="jetzt_pruefen"))
    assert "Prüfung angefordert" in out["erledigt"] and (folder / "anfordern").exists()
    out = asyncio.run(tool(ctx, action="pausieren"))
    assert out["pausiert"] is True
    out = asyncio.run(tool(ctx, action="fortsetzen"))
    assert out["pausiert"] is False
    status = asyncio.run(TOOLS_BY_NAME["system_status"].handler(ctx))
    assert status["automatische_updates"]["zustand"] == "aktualisiert"


def test_chat_answer_with_demo_model(admin, core):
    install_updates(core)
    answer, _ = ask(admin, "Ist der Pi auf dem neuesten Stand? Zeig mir die Updates.")
    assert "0.34.0" in answer["content"] and "Verlauf" in answer["content"]


def test_mac_app_sees_and_triggers_the_updates_of_the_pi(admin, pi):  # noqa: F811
    fill(admin)
    move_and_pair(admin, pi)
    pi_core = pi.app.state.core
    folder = install_updates(pi_core)
    data = admin.get("/api/server-update").json()
    assert data["ort"] == "server" and data["eingerichtet"] and data["installiert"]["version"] == "0.34.0"
    assert "protokoll" not in json.dumps(data)
    response = admin.post("/api/server-update/pruefen")
    assert response.status_code == 200, response.text
    assert (folder / "anfordern").exists()
    assert admin.post("/api/server-update/pause", json={"pausiert": True}).json()["pausiert"] is True
    assert (folder / "pausiert").exists()
    # Nur gekoppelte Geräte: ohne Gerätezugang nichts zu sehen
    assert TestClient(pi.app).get("/api/sync/server-update").status_code == 401


def test_mac_app_with_an_older_pi(admin, pi):  # noqa: F811
    fill(admin)
    move_and_pair(admin, pi)
    data = admin.get("/api/server-update").json()  # Pi ohne Ordner: noch nicht eingerichtet
    assert data["ort"] == "server" and data["eingerichtet"] is False
