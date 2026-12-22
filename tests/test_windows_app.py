"""Ægis als Windows-App: Backend nur auf 127.0.0.1, Fenster bekommt den Schlüssel über einen Einmal-Code,
zweiter Start öffnet nur ein Fenster, das Backend endet mit dem Fenster. Läuft auch unter Linux und macOS
(ohne Edge: ``AEGIS_BROWSER``) und im Windows-Workflow."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from aegis import __version__, windows_app
from aegis.app import create_app
from aegis.config import Config

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "b" * 64


def _env(home: Path, **extra: str) -> dict:
    """Ohne den eingebauten KI-Rechner (den prüft tests/test_rechner_eingebaut.py) – und falls doch, dann nicht auf
    dem echten Port 11435."""
    home.mkdir(parents=True, exist_ok=True)
    (home / "ki-rechner.json").write_text('{"enabled": false, "autostart": false}', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEGIS_")}
    env.update({"AEGIS_APP_HOME": str(home), "AEGIS_BACKGROUND": "0", "AEGIS_BROWSER": "-", "AEGIS_PORT": "0",
                "AEGIS_SELF_RECHNER_PORT": "1", "AEGIS_RECHNER_DIR": str(home.parent / "rechner"), **extra})
    return env


def _wait_run_file(home: Path, proc: subprocess.Popen, timeout: float = 90) -> dict:
    deadline = time.time() + timeout
    path = home / "app.json"
    while time.time() < deadline:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                pass
        if proc.poll() is not None:
            raise AssertionError(f"Ægis endete sofort: {proc.returncode}\n{_log(home)}")
        time.sleep(0.2)
    raise AssertionError(f"app.json fehlt\n{_log(home)}")


def _log(home: Path) -> str:
    path = home / "logs" / "backend.log"
    return path.read_text(encoding="utf-8")[-3000:] if path.exists() else ""


def test_start_code_is_exchanged_once_for_the_cookie(tmp_path):
    app = create_app(Config(data_dir=tmp_path, background=False, desktop_token=TOKEN))
    with TestClient(app, base_url="http://127.0.0.1:51234") as client:
        code = app.state.new_desktop_code()
        response = client.get(f"/desktop/start?code={code}", follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/"
        cookie = response.headers["set-cookie"]
        assert "aegis_desktop=" in cookie and "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
        assert client.get("/api/health").json()["status"] == "ok"   # Cookie gilt jetzt
        client.cookies.clear()
        assert client.get(f"/desktop/start?code={code}").status_code == 403   # nur einmal
        assert client.get("/desktop/start?code=falsch").status_code == 403
        assert client.get("/api/health").status_code == 403
    # Fremder Hostname (DNS-Rebinding) bekommt auch mit gültigem Code kein Cookie
    app = create_app(Config(data_dir=tmp_path / "b", background=False, desktop_token=TOKEN))
    with TestClient(app, base_url="http://boese.example") as client:
        assert client.get(f"/desktop/start?code={app.state.new_desktop_code()}").status_code == 403


def test_browser_search_prefers_edge(tmp_path, monkeypatch):
    edge = tmp_path / "x86" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    chrome = tmp_path / "pf" / "Google" / "Chrome" / "Application" / "chrome.exe"
    for path in (edge, chrome):
        path.parent.mkdir(parents=True)
        path.write_text("")
    monkeypatch.delenv("AEGIS_BROWSER", raising=False)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "x86"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    assert windows_app.find_browser() == str(edge)
    edge.unlink()
    assert windows_app.find_browser() == str(chrome)


def test_windows_app_runs_backend_locally_and_only_once(tmp_path):
    home = tmp_path / "Aegis"
    proc = subprocess.Popen([sys.executable, "-m", "aegis.windows_app", "--ohne-fenster"], cwd=str(ROOT),
                            env=_env(home))
    try:
        info = _wait_run_file(home, proc)
        assert info["version"] == __version__ and info["pid"] == proc.pid
        base = f"http://127.0.0.1:{info['port']}"
        assert httpx.get(f"{base}/api/health", timeout=5).status_code == 403   # ohne Schlüssel: nichts
        with httpx.Client(base_url=base, timeout=10, follow_redirects=True) as client:
            page = client.get(info["start"].replace(base, ""))
            assert page.status_code == 200 and "<html" in page.text.lower()
            assert client.get("/api/health").json() == {"status": "ok", "version": __version__}
        # Datenbank verschlüsselt, Daten im eigenen Ordner
        assert (home / "data" / "aegis.db").read_bytes()[:15] != b"SQLite format 3"
        # Zweiter Start auf denselben Daten: kein zweites Backend
        second = subprocess.run([sys.executable, "-m", "aegis.windows_app", "--ohne-fenster"], cwd=str(ROOT),
                                env=_env(home), timeout=60)
        assert second.returncode == 3
        assert proc.poll() is None
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_starts_without_console_like_pythonw(tmp_path):
    """pythonw.exe (Startmenü-Verknüpfung) hat kein stdout/stderr – Ægis muss trotzdem starten."""
    home = tmp_path / "Aegis"
    code = ("import sys; sys.stdout = None; sys.stderr = None; from aegis import windows_app; "
            "sys.exit(windows_app.main(['--ohne-fenster']))")
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=str(ROOT), env=_env(home))
    try:
        info = _wait_run_file(home, proc)
        assert httpx.get(f"http://127.0.0.1:{info['port']}/api/health", timeout=5).status_code == 403
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.mark.skipif(os.name == "nt", reason="Fenster-Attrappe als Shell-Skript")
def test_backend_ends_when_the_window_closes(tmp_path):
    """Ein „Browser“, der nach 17 Sekunden schließt: Ægis muss danach von selbst enden."""
    home = tmp_path / "Aegis"
    fake = tmp_path / "browser.sh"
    fake.write_text(f"#!/bin/sh\necho \"$@\" > {tmp_path / 'args.txt'}\nsleep 17\n")
    fake.chmod(0o755)
    proc = subprocess.Popen([sys.executable, "-m", "aegis.windows_app"], cwd=str(ROOT),
                            env=_env(home, AEGIS_BROWSER=str(fake)))
    try:
        _wait_run_file(home, proc)
        proc.wait(60)
        args = (tmp_path / "args.txt").read_text()
        assert "--app=http://127.0.0.1:" in args and "/desktop/start?code=" in args
        assert f"--user-data-dir={home / 'fenster'}" in args
        assert proc.returncode == 0 and not (home / "app.json").exists()
    finally:
        if proc.poll() is None:
            proc.kill()


@pytest.mark.skipif(os.name == "nt", reason="Fenster-Attrappe als Shell-Skript")
def test_background_mode_keeps_running_and_second_start_opens_a_window(tmp_path):
    """KI-Rechner an (seit 0.43.0): Ægis startet beim Anmelden ohne Fenster, ein Start über das Startmenü öffnet ein
    Fenster mit frischem Einmal-Code, und nach dem Schließen läuft Ægis weiter – der PC bleibt für Mac und Pi da."""
    from aegis.rechner.eingebaut import Eingebaut

    from .test_rechner import free_port

    home = tmp_path / "Aegis"
    fake = tmp_path / "browser.sh"
    fake.write_text(f"#!/bin/sh\necho \"$@\" > {tmp_path / 'args.txt'}\nsleep 16\n")
    fake.chmod(0o755)
    port = free_port()
    env = _env(home, AEGIS_BROWSER=str(fake), AEGIS_SELF_RECHNER_PORT=str(port))
    (home / "ki-rechner.json").write_text('{"enabled": true, "autostart": false}', encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "aegis.windows_app", "--hintergrund"], cwd=str(ROOT), env=env)
    try:
        info = _wait_run_file(home, proc)
        time.sleep(2)
        assert not (tmp_path / "args.txt").exists()  # Autostart: kein Fenster
        again = subprocess.run([sys.executable, "-m", "aegis.windows_app", "--hintergrund"], cwd=str(ROOT), env=env,
                               timeout=60)
        assert again.returncode == 0 and proc.poll() is None  # läuft schon: nichts tun
        second = subprocess.run([sys.executable, "-m", "aegis.windows_app"], cwd=str(ROOT), env=env, timeout=60)
        assert second.returncode == 0
        deadline = time.time() + 10
        while time.time() < deadline and not (tmp_path / "args.txt").exists():
            time.sleep(0.2)
        args = (tmp_path / "args.txt").read_text()
        assert f"--app=http://127.0.0.1:{info['port']}/desktop/start?code=" in args  # frischer Code vom laufenden Ægis
        time.sleep(20)  # Fenster ist zu
        assert proc.poll() is None, _log(home)
        assert "läuft im Hintergrund weiter" in _log(home)
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
        Eingebaut(home, port=port).stop()


# --- Halbe Installation (0.71.1) -------------------------------------------------------------------------------------
def test_does_not_start_while_the_installer_runs(tmp_path):
    marker = tmp_path / "INSTALLIERT"
    assert windows_app.installer_running(tmp_path) is False
    marker.write_text("laeuft", encoding="utf-8")
    assert windows_app.installer_running(tmp_path) is True
    old = time.time() - windows_app.INSTALL_RUNNING_MAX - 60
    os.utime(marker, (old, old))  # Installer abgestürzt: nach 15 Minuten startet Ægis wieder (und repariert sich)
    assert windows_app.installer_running(tmp_path) is False
    marker.write_text("b" * 40 + " 2000", encoding="utf-8")
    assert windows_app.installer_running(tmp_path) is False


def test_missing_aegis_file_is_told_apart_from_other_import_errors():
    assert windows_app.missing_aegis_file(ImportError("cannot import name 'wache'", name="aegis.rechner"))
    assert windows_app.missing_aegis_file(ModuleNotFoundError("x", name="aegis.farbwelt"))
    assert not windows_app.missing_aegis_file(ModuleNotFoundError("x", name="numpy"))
    assert not windows_app.missing_aegis_file(ValueError("aegis.x"))


def test_repair_uses_the_last_good_installer(tmp_path, monkeypatch):
    monkeypatch.delenv("AEGIS_DATA_DIR", raising=False)
    assert windows_app.last_good_setup(tmp_path) is None
    folder = tmp_path / "data" / "geraete-update" / "letztes-setup"
    folder.mkdir(parents=True)
    (folder / "Aegis-Setup-0.71.0.exe").write_bytes(b"MZ")
    setup = windows_app.last_good_setup(tmp_path)
    assert setup and setup.name == "Aegis-Setup-0.71.0.exe"
    install = tmp_path / "Aegis"
    script = windows_app.repair_script(setup, install, tmp_path / "setup.log")
    assert "-Verb RunAs" in script and "/VERYSILENT" in script and "/LOG=" in script
    assert f"'{install / 'python' / 'pythonw.exe'}'" in script and "'-I','-m','aegis.windows_app'" in script


def test_missing_file_at_start_is_logged_instead_of_a_silent_exit(tmp_path):
    """Fehlt eine Ægis-Datei (wie aegis/rechner/wache.py nach dem abgebrochenen Update), endet der Start nicht mehr
    still: Er schreibt ins Protokoll (und unter Windows gibt es eine Meldung samt Reparatur)."""
    home = tmp_path / "home"
    code = (
        "import sys, runpy, importlib.abc\n"
        "class Weg(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'aegis.rechner.wache':\n"
        "            raise ModuleNotFoundError('fehlt', name=name)\n"
        "sys.meta_path.insert(0, Weg())\n"
        "sys.argv = ['aegis', '--update-lauf']\n"
        "runpy.run_module('aegis.windows_app', run_name='__main__')\n")
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=_env(home), capture_output=True, text=True,
                          check=False, timeout=120)
    assert proc.returncode == 1, proc.stderr[-2000:]
    log = (home / "logs" / "backend.log").read_text(encoding="utf-8")
    assert "unvollständig installiert" in log and "wache" in log


# --- Fenster nach dem Update (0.72.1) ---------------------------------------------------------------------------------
def test_window_request_survives_until_the_next_start(tmp_path):
    """Ein Klick während des Updates (Ægis darf da nicht starten) oder ein zweiter Start, der gleichzeitig mit dem neu
    gestarteten Ægis kommt: Die Fenster-Anfrage bleibt liegen, bis ein Ægis sie beim Start abholt."""
    assert windows_app.take_window_request(tmp_path) is False
    windows_app.remember_window_wish(tmp_path)
    assert (tmp_path / "fenster.anfrage").exists()
    assert windows_app.take_window_request(tmp_path) is True
    assert not (tmp_path / "fenster.anfrage").exists()  # abgeholt – kein zweites Fenster
    windows_app.remember_window_wish(tmp_path)
    old = time.time() - windows_app.WINDOW_REQUEST_MAX - 60
    os.utime(tmp_path / "fenster.anfrage", (old, old))
    assert windows_app.take_window_request(tmp_path) is False  # uralt: zählt nicht, wird aber weggeräumt
    assert not (tmp_path / "fenster.anfrage").exists()


def test_silent_installer_does_not_start_aegis_with_admin_rights():
    iss = (ROOT / "desktop" / "windows" / "aegis-windows.iss").read_text("utf-8-sig")
    line = next(row for row in iss.splitlines() if "--hintergrund" in row and row.startswith("Filename"))
    assert "Check: RechnerAutostart and not WizardSilent" in line


@pytest.mark.skipif(os.name == "nt", reason="Fenster-Attrappe als Shell-Skript")
def test_background_start_opens_a_window_someone_asked_for_before(tmp_path):
    """Nach dem Update auf 0.72.0 lief Ægis unsichtbar, obwohl ein Fenster gewünscht war: Liegt beim Start eine frische
    Anfrage, kommt das Fenster – auch beim Start ohne Fenster."""
    home = tmp_path / "Aegis"
    fake = tmp_path / "browser.sh"
    fake.write_text(f"#!/bin/sh\necho \"$@\" > {tmp_path / 'args.txt'}\nsleep 30\n")
    fake.chmod(0o755)
    env = _env(home, AEGIS_BROWSER=str(fake))
    windows_app.remember_window_wish(home)
    proc = subprocess.Popen([sys.executable, "-m", "aegis.windows_app", "--hintergrund"], cwd=str(ROOT), env=env)
    try:
        info = _wait_run_file(home, proc)
        deadline = time.time() + 15
        while time.time() < deadline and not (tmp_path / "args.txt").exists():
            time.sleep(0.2)
        args = (tmp_path / "args.txt").read_text()
        assert f"--app=http://127.0.0.1:{info['port']}/desktop/start?code=" in args
        assert not (home / "fenster.anfrage").exists()
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
