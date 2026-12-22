"""Ægis als Mac-App: Backend nur auf 127.0.0.1, nur mit Zugangsschlüssel, endet mit der App;
dazu Bau-Skript, Release-Workflow und Updater-Bausteine."""
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from aegis import __version__, desktop
from aegis.app import create_app
from aegis.config import Config

ROOT = Path(__file__).resolve().parent.parent
MAC = ROOT / "desktop" / "macos"
TOKEN = "a" * 64
SHELLCHECK = shutil.which("shellcheck") or shutil.which("shellcheck", path=str(Path(sys.executable).parent))


# --- Zugangsschlüssel -----------------------------------------------------------------------------
@pytest.fixture
def desktop_client(tmp_path):
    app = create_app(Config(data_dir=tmp_path, background=False, desktop_token=TOKEN))
    with TestClient(app, base_url="http://127.0.0.1:51234") as client:
        yield client


def test_requests_without_token_are_rejected(desktop_client):
    response = desktop_client.get("/api/health")
    assert response.status_code == 403
    assert "nur aus der App heraus" in response.text
    assert desktop_client.get("/").status_code == 403
    assert desktop_client.get("/static/js/app.js").status_code == 403
    assert desktop_client.post("/api/auth/login", json={"email": "a@b.de", "password": "x"}).status_code == 403


def test_token_as_header_or_cookie_opens_aegis(desktop_client):
    assert desktop_client.get("/api/health", headers={"X-Aegis-Desktop": TOKEN}).json()["status"] == "ok"
    desktop_client.cookies.set("aegis_desktop", TOKEN)
    assert desktop_client.get("/").status_code == 200
    assert desktop_client.get("/static/js/app.js").status_code == 200


def test_wrong_token_and_foreign_host_are_rejected(desktop_client):
    assert desktop_client.get("/api/health", headers={"X-Aegis-Desktop": "b" * 64}).status_code == 403
    assert desktop_client.get("/api/health", headers={"X-Aegis-Desktop": TOKEN[:-1]}).status_code == 403
    # DNS-Rebinding: Seite eines Angreifers, deren Name auf 127.0.0.1 zeigt
    rebinding = {"X-Aegis-Desktop": TOKEN, "Host": "angreifer.example:51234"}
    assert desktop_client.get("/api/health", headers=rebinding).status_code == 403
    assert desktop_client.get("/api/health", headers={"X-Aegis-Desktop": TOKEN, "Host": "localhost:51234"}).status_code == 200


def test_server_mode_is_unchanged(tmp_path):
    app = create_app(Config(data_dir=tmp_path, background=False))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200


# --- Bausteine des Desktop-Backends -----------------------------------------------------------------
def test_binds_only_loopback_and_falls_back_when_port_is_taken():
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    try:
        sock = desktop.bind_loopback(port)
        try:
            host, actual = sock.getsockname()
            assert host == "127.0.0.1"
            assert actual != port and actual > 0
        finally:
            sock.close()
    finally:
        taken.close()
    sock = desktop.bind_loopback(0)
    assert sock.getsockname()[0] == "127.0.0.1"
    sock.close()


def test_lock_prevents_second_backend_on_same_data(tmp_path):
    first = desktop.acquire_lock(tmp_path / "data")
    try:
        assert oct((tmp_path / "data").stat().st_mode & 0o777) == "0o700"
        with pytest.raises(desktop.DesktopError) as error:
            desktop.acquire_lock(tmp_path / "data")
        assert error.value.code == desktop.EXIT_ALREADY_RUNNING
    finally:
        first.close()
    desktop.acquire_lock(tmp_path / "data").close()  # danach wieder frei


@pytest.mark.parametrize("env, message", [
    ({"AEGIS_DESKTOP_TOKEN": "zu-kurz"}, "TOKEN"),
    ({"AEGIS_DESKTOP_TOKEN": TOKEN, "AEGIS_DATA_DIR": ""}, "AEGIS_DATA_DIR"),
    ({"AEGIS_DESKTOP_TOKEN": TOKEN, "AEGIS_HOST": "0.0.0.0"}, "127.0.0.1"),
])
def test_refuses_unsafe_configuration(tmp_path, monkeypatch, env, message):
    monkeypatch.setenv("AEGIS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AEGIS_HOST", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(desktop.DesktopError, match=message):
        desktop.run()


def test_parent_watch_notices_reassignment(monkeypatch):
    assert desktop.parent_alive(os.getppid())
    assert not desktop.parent_alive(os.getppid() + 100000)


# --- Echter Prozess: Start, Port-Datei, Ende mit der App ------------------------------------------
def _wait_for(path: Path, timeout: float = 60) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            return json.loads(path.read_text())
        time.sleep(0.1)
    raise AssertionError(f"{path} wurde nicht angelegt")


def _gone(pid: int, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def test_backend_process_lives_only_as_long_as_the_app(tmp_path):
    """Eine „App“ (Elternprozess) startet das Backend und stirbt hart – das Backend muss folgen."""
    port_file = tmp_path / "port.json"
    pid_file = tmp_path / "backend.pid"
    parent = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import os, subprocess, sys, time
        env = dict(os.environ, AEGIS_DATA_DIR={str(tmp_path / 'data')!r}, AEGIS_DESKTOP_TOKEN={TOKEN!r},
                   AEGIS_DESKTOP_PORT_FILE={str(port_file)!r}, AEGIS_PARENT_PID=str(os.getpid()),
                   AEGIS_BACKGROUND='0', AEGIS_PORT='0')
        child = subprocess.Popen([sys.executable, '-m', 'aegis.desktop'], env=env, cwd={str(ROOT)!r})
        open({str(pid_file)!r}, 'w').write(str(child.pid))
        time.sleep(600)
    """)])
    try:
        info = _wait_for(port_file)
        backend_pid = int(pid_file.read_text())
        assert info["pid"] == backend_pid
        base = f"http://127.0.0.1:{info['port']}"
        deadline = time.time() + 60
        while True:
            try:
                response = httpx.get(f"{base}/api/health", headers={"X-Aegis-Desktop": TOKEN}, timeout=2)
                break
            except httpx.TransportError:
                assert time.time() < deadline, "Backend antwortet nicht"
                time.sleep(0.2)
        assert response.json() == {"status": "ok", "version": __version__}
        assert httpx.get(f"{base}/api/health", timeout=2).status_code == 403
        # Datenbank verschlüsselt, Hauptschlüssel nur für den Benutzer
        assert (tmp_path / "data" / "aegis.db").read_bytes()[:15] != b"SQLite format 3"
        assert oct((tmp_path / "data" / "master.key").stat().st_mode & 0o777) == "0o600"
        # Die „App“ stürzt ab
        parent.send_signal(signal.SIGKILL)
        parent.wait(10)
        assert _gone(backend_pid, 20), "Backend lief nach dem Ende der App weiter"
    finally:
        if parent.poll() is None:
            parent.kill()
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


# --- Mac-App: Bau, Version, Release ----------------------------------------------------------------
def test_version_is_semantic_and_has_changelog_entry():
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## {re.escape(__version__)}\b", changelog, re.M), "CHANGELOG.md braucht einen Abschnitt zur Version"


def test_info_plist_is_valid_and_allows_only_local_http():
    raw = (MAC / "Resources" / "Info.plist").read_text().replace("__VERSION__", "1.2.3").replace("__BUILD__", "7")
    plist = plistlib.loads(raw.encode())
    assert plist["CFBundleIdentifier"] == "de.aegis.desktop"
    assert plist["CFBundleDisplayName"] == "Ægis"
    assert plist["CFBundleExecutable"] == "Aegis"
    assert plist["NSAppTransportSecurity"] == {"NSAllowsLocalNetworking": True}
    assert "NSAllowsArbitraryLoads" not in raw


def test_build_script_pins_python_and_is_valid_bash():
    script = (MAC / "build.sh").read_text()
    subprocess.run(["bash", "-n", str(MAC / "build.sh")], check=True)
    assert re.search(r'PYTHON_SHA256="[0-9a-f]{64}"', script), "Python-Laufzeit muss per Prüfsumme gepinnt sein"
    assert "shasum -a 256 -c" in script
    assert "--only-binary=:all:" in script
    assert "requirements.txt" in script
    assert "codesign --verify --deep --strict" in script
    assert "PRAGMA cipher_version" in script  # Selbsttest: SQLCipher (AES-256) in der App


@pytest.mark.skipif(not SHELLCHECK, reason="shellcheck nicht installiert")
@pytest.mark.parametrize("script", ["build.sh", "scripts/smoke-test.sh", "scripts/update-test.sh", "scripts/test-swift.sh",
                                    "scripts/next-version.sh"])
def test_mac_scripts_pass_shellcheck(script):
    subprocess.run([SHELLCHECK, "-x", str(MAC / script)], check=True)


def test_release_workflow_publishes_the_mac_app():
    workflow = (ROOT / ".github" / "workflows" / "mac-app.yml").read_text()
    assert "runs-on: macos-" in workflow
    assert "desktop/macos/build.sh" in workflow
    assert "smoke-test.sh" in workflow and "update-test.sh" in workflow and "test-swift.sh" in workflow
    assert "contents: write" in workflow
    assert "gh release create" in workflow
    assert "Aegis-macOS-arm64.zip" in workflow


def test_nothing_sends_people_to_the_empty_releases_page():
    # The GitHub releases are gone: app texts, the Mac menu and the docs must not offer a download there.
    texts = [*(ROOT / "aegis" / "web" / "i18n").glob("*.json"), ROOT / "README.md", *(ROOT / "docs").glob("*.md"),
             MAC / "Sources" / "AppDelegate.swift"]
    for path in texts:
        assert not re.search(r"GitHub → Releases|(Aegis|updateRepository\))/releases", path.read_text()), path.name


def test_nothing_builds_or_releases_unless_started_by_hand():
    # No GitHub builds on their own. Whatever builds the apps or publishes a release may only be started by hand.
    publishing = [path for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
                  if re.search(r"gh release|contents: write|build-app\.ps1|macos/build\.sh|action-gh-release", path.read_text())]
    assert {"mac-app.yml", "windows-rechner.yml"} <= {path.name for path in publishing}
    for path in publishing:
        triggers = re.search(r"^on:\n((?:[ #].*\n|\n)+)", path.read_text(), re.M).group(1)
        assert re.findall(r"^  (\w+):", triggers, re.M) == ["workflow_dispatch"], path.name


def test_no_workflow_starts_on_a_push_or_a_schedule():
    # Many pushes a day used up the Actions budget, and every blocked or failed run sent an e-mail.
    for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        triggers = re.search(r"^on:\n((?:[ #].*\n|\n)+)", path.read_text(), re.M).group(1)
        assert set(re.findall(r"^  (\w+):", triggers, re.M)) <= {"workflow_dispatch", "pull_request"}, path.name


def test_release_workflow_releases_whatever_version_main_has():
    workflow = (ROOT / ".github" / "workflows" / "mac-app.yml").read_text()
    assert "next-version.sh" in workflow
    release_step = workflow[workflow.index("Publish the GitHub release"):]
    condition = release_step.splitlines()[1]
    assert "refs/heads/main" in condition and "pull_request" in condition
    assert "release ==" not in condition, "Release darf nicht mehr von einer neuen Versionsnummer abhängen"
    assert "git log" in release_step  # Text fürs Update ohne CHANGELOG-Abschnitt


@pytest.mark.parametrize("file_version, tags, expected", [
    ("0.3.0", "", "0.3.0"),                         # noch gar kein Release
    ("0.3.0", "v0.2.0", "0.3.0"),                   # Version von Hand erhöht
    ("0.3.0", "v0.2.0\nv0.3.0", "0.3.1"),          # schon veröffentlicht → nächste Patch-Version
    ("0.3.0", "v0.3.0\nv0.3.1\nv0.3.2", "0.3.3"),
    ("0.3.0", "v0.9.9\nv0.10.1\nv0.2.0", "0.10.2"),  # numerisch sortiert, nicht alphabetisch
    ("0.4.0", "v0.3.7", "0.4.0"),
    ("0.3.0", "v0.4.0\nnightly\nv1.0", "0.4.1"),  # fremde Tags werden übergangen
])
def test_next_version(file_version, tags, expected):
    result = subprocess.run(["bash", str(MAC / "scripts" / "next-version.sh"), file_version],
                            input=tags, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == expected


def test_next_version_rejects_invalid_version():
    result = subprocess.run(["bash", str(MAC / "scripts" / "next-version.sh"), "0.3"], input="", capture_output=True, text=True)
    assert result.returncode != 0


def test_app_never_listens_beyond_loopback_in_swift_sources():
    sources = "\n".join(p.read_text() for p in (MAC / "Sources").glob("*.swift"))
    assert '"127.0.0.1"' in sources
    assert "0.0.0.0" not in sources
    assert '"-I", "-B", "-u", "-m", "aegis.desktop"' in sources
    # Der Download-Link von GitHub bekommt den Token nicht zu sehen
    assert 'setValue(nil, forHTTPHeaderField: "Authorization")' in sources


def swift_text(source: str, start: int) -> tuple[str, list[str], int]:
    """The string literal at ``start``: its text, the values inserted into it and the position behind it."""
    quote = '"""' if source.startswith('"""', start) else '"'
    at = begin = start + len(quote)
    values = []
    while not source.startswith(quote, at):
        if source.startswith("\\(", at):  # inserted value, may contain brackets and strings of its own
            depth, end = 1, at + 2
            while depth:
                depth += {"(": 1, ")": -1}.get(source[end], 0)
                end += 1
            values.append(source[at:end])
            at = end
        else:
            at += 2 if source[at] == "\\" else 1
    return source[begin:at], values, at + len(quote)


def test_mac_app_has_every_text_in_german_and_english():
    # tr("German", "English") keeps both versions side by side; both show the same values
    count = 0
    for path in sorted((MAC / "Sources").glob("*.swift")):
        source = path.read_text(encoding="utf-8")
        for call in re.finditer(r'(?<!func )\btr\(\s*(?=")', source):
            german, values, at = swift_text(source, call.end())
            gap = re.match(r",\s*", source[at:])
            assert gap, german
            english, same, at = swift_text(source, at + gap.end())
            assert source[at] == ")" and sorted(values) == sorted(same), german
            assert english and not re.search(r"[äöüß„]|\b(und|der|nicht)\b", english), english
            count += 1
        # Whatever a menu, button or dialog shows goes through tr()
        for shown in re.findall(r'(?:withTitle|title|messageText|informativeText|prompt|message|toast|reply)(?:: | = |\()"([^"]+)"', source):
            assert shown in ("Ægis", "OK"), f"{path.name}: {shown}"
    assert count > 100


def test_mac_app_declares_both_languages():
    info = (MAC / "Resources" / "Info.plist").read_text(encoding="utf-8")
    assert re.search(r"CFBundleLocalizations</key>\s*<array>\s*<string>en</string>\s*<string>de</string>", info)
    keys = [set(re.findall(r'^"(\w+)" = ".+";$', (MAC / "Resources" / f"{lang}.lproj" / "InfoPlist.strings").read_text(encoding="utf-8"), re.M))
            for lang in ("en", "de")]
    assert keys[0] == keys[1] and set(re.findall(r"NS\w+UsageDescription", info)) <= keys[0]
    assert "en.lproj" in (MAC / "build.sh").read_text() and "de.lproj" in (MAC / "build.sh").read_text()


@pytest.mark.parametrize("name", ["aegis-windows.iss", "aegis-ki-rechner.iss"])
def test_windows_installers_speak_german_and_english(name):
    iss = (ROOT / "desktop" / "windows" / name).read_text(encoding="utf-8-sig")
    languages = re.findall(r'^Name: "(\w+)"; MessagesFile:', iss, re.M)
    assert languages == ["english", "german"]  # the first one is for every other language
    texts = {lang: dict(re.findall(rf"^{lang}\.(\w+)=(.+)$", iss, re.M)) for lang in languages}
    assert set(texts["english"]) == set(texts["german"])
    for key, english in texts["english"].items():
        assert not re.search(r"[äöüß„]|\b(und|der|nicht)\b", english), english
        assert re.findall(r"%\w", english) == re.findall(r"%\w", texts["german"][key]), key
    used = set(re.findall(r"\{cm:(\w+)\}", iss)) | set(re.findall(r"CustomMessage\('(\w+)'\)", iss))
    assert used == set(texts["english"]) - {"WelcomeLabel2", "FinishedLabel"}
    for shown in re.findall(r'(?:Description|GroupDescription|Comment|StatusMsg): "([^"]+)"', iss):
        assert shown.startswith("{cm:"), shown
    code = re.sub(r"\{.*?\}|\(\*.*?\*\)", "", iss[iss.index("[Code]"):], flags=re.S)
    assert not re.search(r"'[^'\n]*[äöüßÄÖÜ][^'\n]*'", code)


def test_web_ui_knows_the_mac_app():
    pwa = (ROOT / "aegis" / "web" / "js" / "pwa.js").read_text()
    assert "window.aegisDesktop" in pwa
    assert "unregister" in pwa  # kein Service Worker in der Mac-App
    assert "aegisDesktop" in (MAC / "Sources" / "MainWindow.swift").read_text()
