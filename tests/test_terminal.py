"""Terminal (2026-12-09): echte Shell für Admins (gesperrt bis zum Anmeldepasswort), run-Befehle aus der Shell und der
Ægis-Konsole, gespeicherte SSH-Server mit eigener SSH-Konfiguration, Rechte, Abgleich und die Oberfläche."""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from aegis.sync import describe
from aegis.terminal import befehle, hosts, sessions

from .conftest import ADMIN, EMPLOYEE, login_as, make_user
from .test_osint import osint  # noqa: F401 – Fixture

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Pseudo-Terminal nur unter Linux/macOS")


_ANSI = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x1b]*\x1b\\\\")


def _plain(text: str) -> str:
    """Ausgabe ohne Farben (OSC 7777 bleibt drin – die Vorschau-Marke wird geprüft)."""
    return _ANSI.sub("", text)


def _core(client):
    return client.app.state.core


def _unlock(client):
    response = client.post("/api/terminal/entsperren", json={"password": ADMIN["password"]})
    assert response.status_code == 200, response.text


def _wait_output(session, needle: str, timeout: float = 10.0) -> str:
    end = time.time() + timeout
    while time.time() < end:
        _, text = session.read_from(0)
        if needle in text:
            return text
        time.sleep(0.05)
    raise AssertionError(f"„{needle}“ kam nicht. Ausgabe:\n{session.read_from(0)[1]}")


# --- Bausteine ------------------------------------------------------------------------------------------------------
def test_parse_and_detect_kind():
    assert befehle.parse(["polarstern.de", "--zweck", "marken", "--phishing", "--tief=10"]) == \
        (["polarstern.de"], {"zweck": "marken", "phishing": True, "tief": "10"})
    assert befehle.detect_kind("192.168.1.20") == "ip"
    assert befehle.detect_kind("2001:db8::1") == "ip"
    assert befehle.detect_kind("https://polarstern-logistik.de/impressum") == "domain"
    assert befehle.detect_kind("info@nordlicht.example") == "domain"
    assert befehle.detect_kind("Polarstern Logistik GmbH") == "company"
    assert befehle._purpose("marken", "x") == "markenschutz"
    with pytest.raises(befehle.RunError):
        befehle._purpose("quatsch", "x")


def test_alias_and_host_validation():
    assert hosts.alias_of("Pi im Wohnzimmer") == "pi-im-wohnzimmer"
    assert hosts.alias_of("Büro-Server Ü1") == "buero-server-ue1"
    assert hosts.clean_host(" 192.168.001.20 ".replace("001", "1")) == "192.168.1.20"
    assert hosts.clean_host("[2001:db8::1]") == "2001:db8::1"
    assert hosts.clean_host("Server.Example") == "server.example"
    for bad in ("", "-oProxyCommand=evil", "a b", "host;rm -rf", "x..y"):
        with pytest.raises(sessions.TerminalError):
            hosts.clean_host(bad)


# --- Rechte und Sperre ----------------------------------------------------------------------------------------------
def test_employee_gets_console_only(admin):
    make_user(admin, EMPLOYEE)
    worker = login_as(admin.app, EMPLOYEE)
    info = worker.get("/api/terminal").json()
    assert info["shell"] is False and info["mode"] == "konsole" and info["hosts"] == []
    assert worker.post("/api/terminal/sitzungen", json={}).status_code == 403
    assert worker.post("/api/terminal/entsperren", json={"password": EMPLOYEE["password"]}).status_code == 403
    assert worker.get("/api/terminal/server").status_code == 403
    # run geht – mit den eigenen Rechten
    out = worker.post("/api/terminal/run", json={"line": "hilfe"})
    assert out.status_code == 200 and "ÆGIS // RUN" in _plain(out.text)


def test_shell_needs_password_and_locks_after_failures(admin):
    info = admin.get("/api/terminal").json()
    assert info["shell"] is True and info["unlocked"] is False and info["sessions"] == []
    assert admin.post("/api/terminal/sitzungen", json={}).status_code == 423
    for _ in range(5):
        assert admin.post("/api/terminal/entsperren", json={"password": "falsch"}).status_code == 403
    assert admin.post("/api/terminal/entsperren", json={"password": ADMIN["password"]}).status_code == 429
    core = _core(admin)
    core.db.x("DELETE FROM login_attempts")
    _unlock(admin)
    assert admin.get("/api/terminal").json()["unlocked"] is True
    # Andere Anmeldung desselben Admins ist nicht entsperrt
    other = login_as(admin.app, ADMIN)
    assert other.get("/api/terminal").json()["unlocked"] is False
    assert admin.post("/api/terminal/sperren").status_code == 200
    assert admin.get("/api/terminal").json()["unlocked"] is False
    actions = [r["action"] for r in core.db.q("SELECT action FROM audit_log")]
    assert "terminal_unlock" in actions and "terminal_unlock_failed" in actions


def test_admin_can_switch_shell_off(admin):
    _unlock(admin)
    assert admin.put("/api/terminal/einstellungen", json={"shell": False}).status_code == 200
    info = admin.get("/api/terminal").json()
    assert info["shell"] is False and info["shell_enabled"] is False and info["mode"] == "konsole"
    assert admin.post("/api/terminal/sitzungen", json={}).status_code == 403
    # Nicht über das allgemeine Einstellungs-Werkzeug umschaltbar (Gruppe intern)
    assert _core(admin).get("terminal_shell") == "aus"
    assert admin.put("/api/terminal/einstellungen", json={"shell": True}).status_code == 200


# --- echte Shell -------------------------------------------------------------------------------------------------------
@posix_only
def test_shell_session_runs_commands_and_hides_secrets(admin, monkeypatch):
    monkeypatch.setenv("AEGIS_DESKTOP_TOKEN", "streng-geheim-123")
    monkeypatch.setenv("SHELL", shutil.which("bash") or "/bin/sh")
    _unlock(admin)
    response = admin.post("/api/terminal/sitzungen", json={"cols": 90, "rows": 24})
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["running"] and out["mode"] == "pty" and out["kind"] == "shell"
    session = sessions.registry(_core(admin))[out["id"]]
    assert admin.post(f"/api/terminal/sitzungen/{out['id']}/eingabe",
                      json={"data": "echo \"[$((6*7))]\"; env | grep -c streng-geheim; echo $AEGIS_TERMINAL; tput cols\r"}).status_code == 200
    text = _wait_output(session, "[42]")
    text = _wait_output(session, "\n90\r\n")
    assert "streng-geheim-123" not in text.replace("grep -c streng-geheim", "")
    assert admin.post(f"/api/terminal/sitzungen/{out['id']}/groesse", json={"cols": 120, "rows": 30}).status_code == 200
    admin.post(f"/api/terminal/sitzungen/{out['id']}/eingabe", json={"data": "tput cols\r"})
    _wait_output(session, "120\r\n")
    # run und ssh liegen im PATH der Shell
    bin_dir = sessions.terminal_dir(_core(admin)) / "bin"
    assert os.access(bin_dir / "run", os.X_OK)
    assert admin.get("/api/terminal/sitzungen").json()[0]["id"] == out["id"]
    # Fremde Sitzung: nicht sichtbar
    make_user(admin, {**EMPLOYEE, "email": "zweit@firma.de"}, role="admin")
    second = login_as(admin.app, {**EMPLOYEE, "email": "zweit@firma.de"})
    second.post("/api/terminal/entsperren", json={"password": EMPLOYEE["password"]})
    assert second.post(f"/api/terminal/sitzungen/{out['id']}/eingabe", json={"data": "x"}).status_code == 404
    # Schließen beendet die Shell
    assert admin.delete(f"/api/terminal/sitzungen/{out['id']}").status_code == 200
    end = time.time() + 5
    while session.ended_at is None and time.time() < end:
        time.sleep(0.05)
    assert session.ended_at is not None


def test_session_buffer_keeps_tail():
    import asyncio

    async def go():
        session = sessions.Session(1, "shell", "x", 80, 24)
        for i in range(2000):
            session.feed(f"Zeile {i:05d} " + "x" * 300 + "\n")
        end, text = session.read_from(0)
        assert end == session.end and len(text) <= sessions.MAX_BUFFER + 400
        assert text.rstrip().endswith("x") and "Zeile 01999" in text and "Zeile 00000" not in text
        _, tail = session.read_from(end - 10)
        assert len(tail) == 10

    asyncio.run(go())


# --- run ------------------------------------------------------------------------------------------------------------
def test_run_from_shell_with_session_token(admin):
    core = _core(admin)
    import asyncio

    async def make():
        return sessions.Session(core.db.one("SELECT id FROM users WHERE role='admin'")["id"], "shell", "x", 80, 24)

    session = asyncio.run(make())
    sessions.registry(core)[session.id] = session
    response = admin.post("/api/terminal/run", content="system\x1f".encode(),
                          headers={"X-Aegis-Terminal": session.token, "X-Aegis-Cols": "100"})
    assert response.status_code == 200, response.text
    assert "ÆGIS // SYSTEM" in _plain(response.text) and "Version" in response.text
    bad = admin.post("/api/terminal/run", content=b"system\x1f", headers={"X-Aegis-Terminal": "falsch"})
    assert bad.status_code == 401
    session.ended_at = time.time()  # beendete Sitzung: Schlüssel gilt nicht mehr
    assert admin.post("/api/terminal/run", content=b"system\x1f", headers={"X-Aegis-Terminal": session.token}).status_code == 401


def test_run_generic_tool_and_unknown(admin):
    out = admin.post("/api/terminal/run", json={"line": "calculate (17+4)*2"}).text
    out = _plain(out)
    assert "42" in out and "ÆGIS // CALCULATE" in out
    out = admin.post("/api/terminal/run", json={"line": "calculate --hilfe"}).text
    out = _plain(out)
    assert "expression" in out
    out = admin.post("/api/terminal/run", json={"line": "gibtsnicht"}).text
    out = _plain(out)
    assert "Unbekanntes Werkzeug" in out
    out = admin.post("/api/terminal/run", json={"line": "werkzeuge"}).text
    out = _plain(out)
    assert "calculate" in out


def test_run_osint_streams_steps_and_summary(osint):  # noqa: F811
    out = osint.post("/api/terminal/run", json={"line": "osint polarstern-logistik.example", "cols": 100}).text
    out = _plain(out)
    assert "ÆGIS // OSINT" in out and "Domain-Profil" in out and "Recherche abgeschlossen" in out
    assert "BEFUNDE" in out and "aegis:#/recherche/" in out and "✔" in out
    case = _core(osint).db.one("SELECT * FROM osint_cases ORDER BY created_at DESC LIMIT 1")
    assert case["channel"] == "terminal" and case["status"] == "fertig" and case["target"] == "polarstern-logistik.example"
    # Personenprüfung nur mit berechtigtem Interesse
    out = osint.post("/api/terminal/run", json={"line": 'person "Hanna Wendelmoor"'}).text
    out = _plain(out)
    assert "berechtigtes Interesse" in out


def test_run_adresse3d_builds_model_and_marks_preview(osint):  # noqa: F811
    out = osint.post("/api/terminal/run", json={"line": "3d Hafenstraße 1, 20457 Hamburg"}).text
    out = _plain(out)
    assert "ÆGIS // ADRESSE 3D" in out and "Lagerhalle" in out and "\x1b]7777;aegis-3d;" in out
    model_id = out.split("\x1b]7777;aegis-3d;")[1].split("\x07")[0]
    assert _core(osint).db.one("SELECT id FROM start_sites WHERE id = ?", (model_id,))


# --- Server ---------------------------------------------------------------------------------------------------------
def test_hosts_crud_config_and_sync(admin):
    response = admin.post("/api/terminal/server", json={"name": "Pi im Wohnzimmer", "host": "192.168.1.20", "username": "pi"})
    assert response.status_code == 200, response.text
    pi = response.json()
    assert pi["alias"] == "pi-im-wohnzimmer" and pi["command"] == "ssh pi-im-wohnzimmer" and pi["target"] == "pi@192.168.1.20"
    assert admin.post("/api/terminal/server", json={"name": "Pi im  Wohnzimmer", "host": "10.0.0.1"}).status_code == 400
    assert admin.post("/api/terminal/server", json={"name": "Böse", "host": "-oProxyCommand=sh"}).status_code == 400
    assert admin.post("/api/terminal/server", json={"name": "Böse", "host": "1.2.3.4", "username": "-x"}).status_code == 400
    assert admin.post("/api/terminal/server", json={"name": "Port", "host": "1.2.3.4", "port": 70000}).status_code == 400
    web = admin.post("/api/terminal/server", json={"name": "Webserver", "host": "web.example", "port": 2222}).json()
    assert web["target"] == "web.example:2222"
    text = hosts.config_path(_core(admin)).read_text(encoding="utf-8")
    assert "Host pi-im-wohnzimmer\n  HostName 192.168.1.20\n  Port 22\n  User pi" in text
    assert "Host webserver\n  HostName web.example\n  Port 2222" in text and "Include ~/.ssh/config" in text
    renamed = admin.put(f"/api/terminal/server/{web['id']}", json={"name": "Web Prod", "host": "web.example", "port": 22}).json()
    assert renamed["alias"] == "web-prod"
    assert [h["name"] for h in admin.get("/api/terminal/server").json()] == ["Pi im Wohnzimmer", "Web Prod"]
    assert admin.delete(f"/api/terminal/server/{web['id']}").status_code == 200
    assert "web-prod" not in hosts.config_path(_core(admin)).read_text(encoding="utf-8")
    status = admin.get("/api/terminal/server/status").json()
    assert set(status) == {pi["id"]}
    assert "terminal_hosts" in describe(_core(admin).db, "main")
    # run server listet sie
    out = admin.post("/api/terminal/run", json={"line": "server"}).text
    out = _plain(out)
    assert "ssh pi-im-wohnzimmer" in out
    # Mitarbeiter sehen sie nicht
    make_user(admin, EMPLOYEE)
    assert login_as(admin.app, EMPLOYEE).get("/api/terminal/server").status_code == 403


@pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="ssh-keygen fehlt")
def test_keygen_and_copy_command(admin):
    _unlock(admin)
    key = admin.post("/api/terminal/schluessel").json()["public_key"]
    assert key.startswith("ssh-ed25519 ") and "aegis@" in key
    assert admin.post("/api/terminal/schluessel").json()["public_key"] == key  # bleibt derselbe
    pi = admin.post("/api/terminal/server", json={"name": "Pi", "host": "192.168.1.20", "username": "pi"}).json()
    core = _core(admin)
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    argv = hosts.copy_key_argv(core, user, hosts.get_host(core, user, pi["id"]))
    assert argv[-2] == "pi" and key in argv[-1] and "authorized_keys" in argv[-1]
    assert "IdentityFile" in hosts.config_path(core).read_text(encoding="utf-8")


# --- Oberfläche -------------------------------------------------------------------------------------------------------
def test_ui_wiring():
    start = (WEB / "js/views/start.js").read_text(encoding="utf-8")
    assert "term-launch" in start and "#/terminal" in start
    app = (WEB / "js/app.js").read_text(encoding="utf-8")
    assert "openTerminal" in app and "#\\/terminal" in app and "closeTerminal()" in app
    view = (WEB / "js/views/terminal.js").read_text(encoding="utf-8")
    assert "alert(" not in view and "confirm(" not in view.replace("confirmDialog(", "")
    assert "document.body.append(el, dock)" in view, "eigenes Fenster über der App, kein Seiteninhalt"
    for name in ("xterm.mjs", "addon-fit.mjs", "addon-web-links.mjs", "addon-webgl.mjs", "xterm.css", "LICENSE"):
        assert (WEB / "vendor/xterm" / name).exists(), name
    for name in ("xterm.mjs", "addon-webgl.mjs"):
        assert "sourceMappingURL" not in (WEB / "vendor/xterm" / name).read_text(encoding="utf-8")


def test_window_states_and_speed_rules():
    """0.74.0: Vollbild beim Öffnen, frei verschiebbar/größenveränderbar, ablegbar; WebGL; keine
    Dauer-Animationen und kein backdrop-filter im Fenster (jede laufende Animation ließ Zeichen 30–150 ms warten)."""
    view = (WEB / "js/views/terminal.js").read_text(encoding="utf-8")
    for needle in ("setState('min')", "status.state === 'float' ? 'float' : 'max'", "WebglAddon", "onContextLoss",
                   "requestFullscreen", "store.set(GEO_KEY", "translate3d("):
        assert needle in view, needle
    css = (WEB / "css/terminal.css").read_text(encoding="utf-8")
    assert "backdrop-filter" not in css
    assert "@property" not in css and "--term-ang" not in css, "kein animierter Farbverlauf-Winkel (malt jedes Bild neu)"
    infinite = [line for line in css.splitlines() if "infinite" in line]
    assert all("term-lock-ring" in line for line in infinite), f"Dauer-Animation außerhalb der Sperre: {infinite}"
    assert "html.term-max #app { content-visibility: hidden; }" in css
    native = (WEB / "js/native.js").read_text(encoding="utf-8")
    assert ".term-window.open" in native, "Vollbild-Terminal sperrt Wischgesten der Seite dahinter"


def test_vendor_precached(client):
    """Das Fenster soll sofort aufgehen – auch vom langsamen Pi: xterm kommt aus dem Service-Worker-Speicher."""
    from aegis.app import web_assets

    _, precache = web_assets()
    assert "/static/vendor/xterm/xterm.mjs" in precache and "/static/vendor/xterm/addon-webgl.mjs" in precache
    assert "/static/js/views/terminal.js" in precache


def test_chat_tool_manages_servers(admin):
    import asyncio

    from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

    core = _core(admin)
    user = dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    tool = TOOLS_BY_NAME["terminal_server"]
    ctx = ToolContext(core, user)
    assert tool.available(ctx)
    out = asyncio.run(tool.handler(ctx, aktion="anlegen", name="NAS Keller", adresse="192.168.1.50", benutzer="admin"))
    assert out["ok"] and out["befehl"] == "ssh nas-keller"
    out = asyncio.run(tool.handler(ctx, aktion="liste"))
    assert out["server"][0]["ziel"] == "admin@192.168.1.50"
    assert asyncio.run(tool.handler(ctx, aktion="entfernen", server="nas-keller"))["entfernt"] == "NAS Keller"
    make_user(admin, EMPLOYEE)
    worker = dict(core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],)))
    assert not tool.available(ToolContext(core, worker))


def test_windows_powershell_loads_aegis_profile(admin, monkeypatch, tmp_path):
    """0.73.1: Unter Windows fehlte „run“ in der PowerShell. pywinpty setzt die Befehlszeile neu zusammen; aus
    -Command ". 'Pfad'" wurde ein Text in Anführungszeichen, den PowerShell nur ausgab. Jetzt: -File <Profil>, als Liste."""
    core = _core(admin)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: r"C:\Windows\powershell.exe" if name == "powershell" else None)
    argv = sessions._shell_argv(core, "conpty", {})
    assert argv[argv.index("-File") + 1] == str(hosts.config_path(core).parent / "aegis-profil.ps1")
    assert "-Command" not in argv and "-NoExit" in argv
    profile = Path(argv[argv.index("-File") + 1]).read_text(encoding="utf-8-sig")
    assert "function global:run" in profile and "function global:prompt" in profile

    calls = []

    class FakePty:
        @classmethod
        def spawn(cls, given, **kwargs):
            calls.append(given)
            raise RuntimeError("Ende der Probe")

    monkeypatch.setitem(sys.modules, "winpty", type(sys)("winpty"))
    sys.modules["winpty"].PtyProcess = FakePty
    session = sessions.Session.__new__(sessions.Session)
    session.rows, session.cols = 24, 80
    with pytest.raises(RuntimeError):
        session._start_conpty(argv, {}, str(tmp_path))
    assert calls == [argv]  # Liste, kein zusammengesetzter Text


def test_terminal_reports_not_typed_into_shell():
    """Antworten von xterm.js auf alte Abfragen („[?1;2c“) gehen beim Wiederanzeigen nicht an die Shell."""
    view = (WEB / "js/views/terminal.js").read_text(encoding="utf-8")
    assert "dropReport(data)" in view and "if (this.replaying) return true" in view
    assert "repaint()" in view
