"""Der KI-Rechner in der Windows-App (seit 0.40.0): eingebaut statt eigenes Programm, in den Einstellungen schaltbar.

- Einschalten startet ``python -m aegis.rechner`` als eigenen Prozess (unter Windows mit pythonw.exe), Ausschalten
  beendet ihn über seine Statusseite; Autostart beim Anmelden (unter Windows ein Run-Eintrag, hier ein Vermerk).
- Die Einstellung gilt nur für diesen PC (``ki-rechner.json`` im App-Ordner, nicht in der Datenbank).
- Einstellungen → KI-Rechner (``/api/lokal/dieser-pc``) und im Chat (``local_ai_this_pc``) – nur in der App.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.rechner import agent, eingebaut
from aegis.rechner.eingebaut import Eingebaut

from .test_localai import RTX4090, fake, local, mac_hw  # noqa: F401 – Fixtures
from .test_rechner import free_port, pc, pc_ollama, wired  # noqa: F401 – Fixtures

ROOT = Path(__file__).resolve().parent.parent


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def rechner_dir(tmp_path, monkeypatch):
    folder = tmp_path / "Aegis KI-Rechner"
    monkeypatch.setenv("AEGIS_RECHNER_DIR", str(folder))
    return folder


def test_switch_starts_and_stops_the_built_in_ki_rechner(tmp_path, rechner_dir):
    manager = Eingebaut(tmp_path / "Aegis", port=free_port())
    assert manager.settings() == {"enabled": True, "autostart": True}  # Standard: an, startet beim Anmelden
    assert "aegis.rechner" in manager.command() and "--hintergrund" in manager.command()
    try:
        assert manager.apply() is True
        found = manager.probe()
        assert found["app"] == "aegis-ki-rechner" and found["id"]
        assert manager.autostart_active() and "aegis.windows_app --hintergrund" in manager.autostart_line()
        status = manager.status()
        assert status["running"] and status["enabled"] and status["hardware"]
        assert status["pairing"]["code"] and isinstance(status["addresses"], list)
        assert manager.action("code")["code"]
        # Daten wie beim früheren eigenen Programm – Kennung und Kopplungen bleiben
        assert (rechner_dir / "rechner.json").exists() or any(rechner_dir.iterdir())

        off = manager.update(enabled=False)
        assert off["ok"] and not off["running"] and not off["autostart_active"] and not manager.probe()
        assert json.loads((tmp_path / "Aegis" / "ki-rechner.json").read_text())["enabled"] is False
        with pytest.raises(ValueError, match="aus"):
            manager.action("code")

        on = manager.update(enabled=True, autostart=False)
        assert on["running"] and not on["autostart_active"]
        assert manager.probe()["id"] == found["id"]  # derselbe KI-Rechner wie vorher
    finally:
        manager.stop()
        manager.set_autostart(False)


def test_not_available_outside_the_windows_app(wired, monkeypatch):
    monkeypatch.delenv(eingebaut.ENV, raising=False)
    assert wired.get("/api/lokal/dieser-pc").json() == {"available": False}
    response = wired.put("/api/lokal/dieser-pc", json={"enabled": True})
    assert response.status_code == 404 and "Windows-PC" in response.json()["detail"]
    assert eingebaut.manager() is None


@pytest.fixture
def app_pc(wired, pc, tmp_path, monkeypatch):
    """Ægis als Windows-App, der KI-Rechner (``pc``) läuft auf demselben PC."""
    monkeypatch.setenv(eingebaut.ENV, str(tmp_path / "Aegis"))
    monkeypatch.setenv("AEGIS_SELF_RECHNER", "1")
    monkeypatch.setenv("AEGIS_SELF_RECHNER_PORT", str(pc.port))
    monkeypatch.setattr(agent, "local_addresses", lambda: [{"ip": "127.0.0.1", "tailscale": False}])
    return wired


def test_settings_tab_shows_and_switches_the_ki_rechner(app_pc, pc, core, tmp_path):
    status = app_pc.get("/api/lokal/dieser-pc").json()
    assert status["available"] and status["running"] and status["enabled"]
    assert "4090" in status["hardware"] and status["training"]["can_train"] is True
    assert status["ollama"]["online"] is True
    assert status["pairing"]["code"] == pc.rechner.code and status["addresses"][0]["ip"] == "127.0.0.1"
    code = app_pc.post("/api/lokal/dieser-pc/aktion", json={"aktion": "code"}).json()["code"]
    assert code == pc.rechner.code
    assert app_pc.post("/api/lokal/dieser-pc/aktion", json={"aktion": "loeschen"}).status_code == 422

    changed = app_pc.put("/api/lokal/dieser-pc", json={"autostart": False}).json()
    assert changed["running"] and changed["autostart"] is False and not changed["autostart_active"]
    off = app_pc.put("/api/lokal/dieser-pc", json={"enabled": False}).json()
    assert off["ok"] and off["running"] is False and pc.rechner.stop_event.is_set()
    assert json.loads((tmp_path / "Aegis" / "ki-rechner.json").read_text()) == {"enabled": False, "autostart": False}
    assert core.db.q("SELECT detail FROM audit_log WHERE action = 'ki_rechner_hier'")


def test_chat_switches_the_ki_rechner_of_this_pc(app_pc, pc, core, admin):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=dict(user))
    tool = TOOLS_BY_NAME["local_ai_this_pc"]
    assert tool.available(ctx)
    employee = ToolContext(core=core, user={**dict(user), "role": "mitarbeiter"})
    assert not tool.available(employee)
    status = run(tool.handler(ctx))
    assert status["laeuft"] and status["an"] and "4090" in status["grafikkarte"] and status["kann_trainieren"]
    result = run(tool.handler(ctx, an=False))
    assert "aus" in result["erledigt"] and result["laeuft"] is False and pc.rechner.stop_event.is_set()


def test_windows_app_starts_its_ki_rechner(tmp_path):
    """Die App selbst: Beim Start läuft der KI-Rechner mit (eigener Prozess), abschaltbar in den Einstellungen."""
    home = tmp_path / "Aegis"
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEGIS_")}
    env.update({"AEGIS_APP_HOME": str(home), "AEGIS_BACKGROUND": "0", "AEGIS_BROWSER": "-", "AEGIS_PORT": "0",
                "AEGIS_SELF_RECHNER_PORT": str(port), "AEGIS_RECHNER_DIR": str(tmp_path / "rechner")})
    proc = subprocess.Popen([sys.executable, "-m", "aegis.windows_app", "--ohne-fenster"], cwd=str(ROOT), env=env)
    manager = Eingebaut(home, port=port)
    try:
        deadline = time.time() + 90
        while time.time() < deadline and not ((home / "app.json").exists() and manager.probe()):
            assert proc.poll() is None, "Ægis endete sofort"
            time.sleep(0.3)
        assert manager.probe(), "KI-Rechner läuft nicht mit"
        info = json.loads((home / "app.json").read_text(encoding="utf-8"))
        base = f"http://127.0.0.1:{info['port']}"
        with httpx.Client(base_url=base, timeout=30, follow_redirects=True) as client:
            client.get(info["start"].replace(base, ""))
            client.post("/api/auth/setup", json={"name": "Robin", "email": "robin@example.org",
                                                 "password": "Sehr-geheim-2026"}, headers={"Origin": base})
            status = client.get("/api/lokal/dieser-pc").json()
            assert status["available"] and status["running"] and status["autostart_active"]
            off = client.put("/api/lokal/dieser-pc", json={"enabled": False}, headers={"Origin": base}).json()
            assert off["running"] is False and not manager.probe()
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
        manager.stop()
        manager.set_autostart(False)
