"""Mac und PC holen den Stand des Pi ab und bauen sich selbst (aegis/geraete_update.py).

Echter Pi (zweite Ægis-Instanz) und echte Kopplung; gebaut wird mit einem nachgestellten build.sh, das wie das echte
eine App nach $AEGIS_MAC_OUT legt. Der Austausch (osascript, ditto, open) wird nur als Skript geprüft."""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aegis import geraete_update as gu
from aegis.agent.tools import TOOLS_BY_NAME

from .test_sync import fill, move_and_pair, pi  # noqa: F401 – Fixture „pi“

NEW = "9.0.0"
OLD_COMMIT, NEW_COMMIT = "a" * 40, "b" * 40
FAKE_BUILD = """#!/bin/bash
echo "Ægis $AEGIS_VERSION wird gebaut"
[ -n "${BAU_SCHEITERT:-}" ] && { echo "swiftc: error: kaputt" >&2; exit 1; }
mkdir -p "$AEGIS_MAC_OUT/Ægis.app/Contents/MacOS" "$AEGIS_MAC_CACHE"
echo "$AEGIS_VERSION" > "$AEGIS_MAC_OUT/Ægis.app/Contents/version"
"""


def make_archive(extra: dict[str, str] | None = None, build: str = FAKE_BUILD) -> bytes:
    buffer = io.BytesIO()
    files = {"aegis/__init__.py": f'__version__ = "{NEW}"\n', "requirements.txt": "fastapi\n",
             "desktop/macos/build.sh": build,
             "desktop/windows/build-app.ps1": "param($Version)\n", **(extra or {})}
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def publish(app_dir: Path, archive: bytes, commit: str = NEW_COMMIT, when: float = 2000.0,
            digest: str | None = None) -> None:
    """Wie install.sh bei jeder Installation aus dem Git-Klon (der Pi folgt main)."""
    (app_dir / "aegis").mkdir(parents=True, exist_ok=True)
    (app_dir / "aegis" / "__init__.py").write_text(f'__version__ = "{NEW}"\n')
    (app_dir / "quellstand.tar.gz").write_bytes(archive)
    (app_dir / "quellstand.sha256").write_text((digest or hashlib.sha256(archive).hexdigest()) + "\n")
    (app_dir / "COMMIT").write_text(commit + "\n")
    (app_dir / "STAND_ZEIT").write_text(f"{when}\n")


def run_now(args, cwd, env=None):
    """Statt abgekoppelt im Hintergrund: sofort ausführen (der Bau ist hier ein kurzes Skript)."""
    subprocess.run(args, cwd=cwd, env={**__import__("os").environ, **(env or {})}, check=False, timeout=60)
    return 4242


class Spy:
    def __init__(self):
        self.calls = []

    def __call__(self, args, cwd, env=None):
        self.calls.append((args, cwd))
        return 4343


@pytest.fixture
def setup(admin, pi, tmp_path, monkeypatch):  # noqa: F811
    fill(admin)
    move_and_pair(admin, pi)
    app_dir = tmp_path / "pi-app"
    monkeypatch.setattr(gu, "APP_DIR", app_dir)
    monkeypatch.setattr(gu, "_pid_alive", lambda pid: True)  # die Bau-PIDs hier sind ausgedacht
    app = tmp_path / "Applications" / "Ægis.app"
    (app / "Contents" / "Resources" / "python" / "bin").mkdir(parents=True)
    executable = str(app / "Contents" / "Resources" / "python" / "bin" / "python3")
    mac_core = admin.app.state.core
    busy: list[str] = []
    spy = Spy()
    here = {"commit": OLD_COMMIT, "zeit": 1000.0}  # Stand, mit dem der Mac gerade läuft

    def make(spawn=run_now):
        return gu.DeviceUpdater(mac_core, kind="mac", spawn=lambda a, c, e=None: (spy(a, c, e) if a[-1].endswith(
            "tauschen.sh") else spawn(a, c, e)), busy=lambda: list(busy), executable=executable,
            stand=lambda: (here["commit"], here["zeit"]))

    class S:
        pass

    s = S()
    s.mac, s.pi, s.app_dir, s.app, s.make, s.busy, s.spy, s.core = admin, pi, app_dir, app, make, busy, spy, mac_core
    s.here = here
    return s


# --- Pi -------------------------------------------------------------------------------------------------------------
def test_pi_offers_nothing_without_a_release(tmp_path):
    assert gu.release_info(tmp_path) is None
    (tmp_path / "COMMIT").write_text(NEW_COMMIT)
    assert gu.release_info(tmp_path) is None  # ohne Quellstand und Prüfsumme nichts


def test_pi_offers_its_release_only_to_paired_devices(setup):
    publish(setup.app_dir, make_archive())
    info = setup.core.sync.remote("GET", "/api/sync/freigabe")
    release = info["freigabe"]
    assert release["commit"] == NEW_COMMIT and release["stand"] == "bbbbbbb" and release["version"] == NEW
    assert release["zeit"] == 2000.0 and release["tag"] == "" and len(release["sha256"]) == 64
    anonymous = TestClient(setup.pi.app)
    assert anonymous.get("/api/sync/freigabe").status_code == 401
    assert anonymous.get("/api/sync/freigabe/quellstand").status_code == 401


# --- Gerät: der ganze Weg ---------------------------------------------------------------------------------------------
def test_install_sh_puts_the_stand_into_the_source(tmp_path):
    """Der Block aus install.sh: Quellstand mit aegis/STAND (Commit und Zeit), ganz ohne Tag."""
    import os
    root = Path(__file__).resolve().parents[1]
    text = (root / "deploy" / "install.sh").read_text(encoding="utf-8")
    block = text[text.index("# Source archive for Mac and PC"):text.index("PY_SYS=")]
    src = tmp_path / "klon"
    (src / "aegis").mkdir(parents=True)
    (src / "desktop").mkdir()
    (src / "aegis" / "__init__.py").write_text('__version__ = "1.0.0"\n')
    (src / "desktop" / "build.sh").write_text("echo bau\n")
    (src / "requirements.txt").write_text("fastapi\n")
    (src / "CHANGELOG.md").write_text("# Änderungen\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(src)]
    subprocess.run([*git[:5], "init", "-q", str(src)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    new = tmp_path / "app.neu"
    (new / "aegis").mkdir(parents=True)
    (new / "COMMIT").write_text(commit + "\n")
    subprocess.run(["bash", "-e", "-c", block], check=True,
                   env={**os.environ, "SRC": str(src), "NEW": str(new), "GIT_SRC": "1"})
    info = gu.release_info(new)
    assert info and info["commit"] == commit and info["zeit"] and not (new / "FREIGABE").exists()
    with tarfile.open(new / "quellstand.tar.gz") as tar:
        stand = tar.extractfile("aegis/STAND").read().decode().split()
        assert "desktop/build.sh" in tar.getnames()
    assert stand[0] == commit and float(stand[1]) == info["zeit"]
    assert (new / "aegis" / "STAND").read_text().split()[0] == commit  # auch der Pi selbst kennt seinen Stand


def test_mac_builds_itself_from_the_release_of_the_pi(setup, monkeypatch):
    archive = make_archive()
    publish(setup.app_dir, archive)
    worker = setup.make()
    assert worker.check()["zustand"] == "verfuegbar"

    state = worker.tick()  # automatisch: laden, prüfen, bauen
    assert state["zustand"] == "baut", state
    work = setup.core.config.data_dir / "geraete-update" / "stand-bbbbbbb"
    assert (work / "src" / "desktop" / "macos" / "build.sh").exists()
    assert not (work / "quellstand.tar.gz").exists()
    assert "wird gebaut" in (work / "bau.log").read_text(encoding="utf-8")
    assert (setup.core.config.data_dir / "geraete-update" / "cache-mac").is_dir()  # Cache bleibt zwischen Ständen
    assert setup.make().status()["stand_hier"] == OLD_COMMIT

    # Bau fertig, aber Ægis ist beschäftigt: warten
    setup.busy.append("eine Antwort wird geschrieben")
    state = worker.tick()
    assert state["zustand"] == "bereit"
    state = worker.tick()
    assert state["zustand"] == "bereit" and "eine Antwort wird geschrieben" in state["meldung"]
    assert not setup.spy.calls

    # Nichts mehr los: austauschen
    setup.busy.clear()
    assert worker.tick()["zustand"] == "tauscht"
    (args, _), = setup.spy.calls
    script = Path(args[-1]).read_text(encoding="utf-8")
    assert str(setup.app) in script and str(work / "dist" / "Ægis.app") in script
    assert "ditto" in script and 'mv "$TARGET" "$TARGET.alt"' in script and 'open "$TARGET"' in script
    assert 'tell application id "de.aegis.desktop" to quit' in script

    assert NEW_COMMIT in script  # Ergebnis nennt den Commit

    # Neustart mit dem neuen Stand: Ergebnis melden – über den Pi (dort läuft Telegram)
    (setup.core.config.data_dir / "geraete-update" / gu.RESULT_FILE).write_text(
        json.dumps({"zustand": "getauscht", "commit": NEW_COMMIT}))
    setup.here.update(commit=NEW_COMMIT, zeit=2000.0)
    pushed = []
    pi_core = setup.pi.app.state.core
    monkeypatch.setattr(pi_core.telegram, "push", lambda uid, text: pushed.append(text))
    text = setup.make().after_start()
    assert text.startswith("Ægis wurde auf diesem Mac auf den Stand des Pi gebracht (Stand bbbbbbb")
    assert pushed == [text]
    assert pi_core.db.val("SELECT count(*) FROM notifications WHERE text = ?", (text,)) == 1
    assert setup.core.db.val("SELECT count(*) FROM notifications WHERE text = ?", (text,)) == 0  # kommt per Abgleich
    status = setup.make().status()
    assert status["zustand"] == "aktuell" and status["verlauf"][0]["art"] == "aktualisiert"
    assert not work.exists()  # Arbeitsordner aufgeräumt


def test_wrong_checksum_changes_nothing_and_is_not_retried_at_once(setup):
    publish(setup.app_dir, make_archive(), digest="0" * 64)
    worker = setup.make()
    state = worker.tick()
    assert state["zustand"] == "fehler" and "Prüfsumme" in state["meldung"]
    assert state["fehlgeschlagen"]["commit"] == NEW_COMMIT
    assert worker.tick()["zustand"] == "fehler"  # nicht immer wieder
    publish(setup.app_dir, make_archive())  # Pi hat es repariert, „Noch einmal versuchen“
    assert worker.start(requested=True)["zustand"] == "baut"


def test_failed_build_is_reported_with_the_log(setup, monkeypatch):
    publish(setup.app_dir, make_archive())
    monkeypatch.setenv("BAU_SCHEITERT", "1")
    worker = setup.make()
    assert worker.tick()["zustand"] == "baut"
    state = worker.tick()
    assert state["zustand"] == "fehler"
    assert "swiftc: error: kaputt" in state["meldung"] and "bau.log" in state["meldung"]
    pi_core = setup.pi.app.state.core
    assert pi_core.db.val("SELECT count(*) FROM notifications WHERE text LIKE '%gescheitert%'") == 1


def test_manual_mode_only_on_request(setup):
    publish(setup.app_dir, make_archive())
    worker = setup.make()
    worker.set_mode("von_hand")
    assert worker.tick()["zustand"] == "verfuegbar"
    assert worker.start(requested=True)["zustand"] == "baut"
    assert worker.tick()["zustand"] == "bereit"
    assert worker.tick()["zustand"] == "bereit"  # wartet auf den Knopf
    assert worker.start(requested=True)["zustand"] == "tauscht"


def test_same_stand_is_not_rebuilt(setup):
    publish(setup.app_dir, make_archive(), commit=OLD_COMMIT)
    assert setup.make().tick()["zustand"] == "aktuell"
    setup.here["commit"] = OLD_COMMIT[:7]  # kurz und lang passen zueinander
    assert setup.make().tick()["zustand"] == "aktuell"


def test_device_newer_than_the_pi_waits_for_the_pi(setup):
    """Von Hand aktualisiert: nicht auf den älteren Stand des Pi zurückbauen."""
    publish(setup.app_dir, make_archive(), when=500.0)
    state = setup.make().tick()
    assert state["zustand"] == "aktuell" and "neueren Stand als der Pi" in state["meldung"]
    assert not setup.spy.calls


def test_unknown_own_stand_builds_once(setup):
    """Ältere Apps ohne aegis/STAND: einmal bauen, danach kennt die App ihren Stand."""
    publish(setup.app_dir, make_archive())
    setup.here.update(commit="", zeit=None)
    assert setup.make().check()["zustand"] == "verfuegbar"


def test_unsafe_archive_is_rejected(setup):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("../ausbruch.sh")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    publish(setup.app_dir, buffer.getvalue())
    state = setup.make().tick()
    assert state["zustand"] == "fehler" and "Unzulässiger Pfad" in state["meldung"]
    assert not (setup.core.config.data_dir / "geraete-update" / "ausbruch.sh").exists()


def test_interrupted_swap_is_retried(setup):
    publish(setup.app_dir, make_archive())
    worker = setup.make()
    worker.tick()
    worker.tick()
    assert worker.tick()["zustand"] == "tauscht"
    # App wurde beendet, das Skript kam nicht zum Ende
    worker.after_start()
    assert worker.status()["zustand"] == "bereit"


def test_windows_scripts(setup, tmp_path):
    publish(setup.app_dir, make_archive())
    spy = Spy()
    install = tmp_path / "Programme" / "Aegis"
    (install / "python").mkdir(parents=True)
    worker = gu.DeviceUpdater(setup.core, kind="windows", spawn=spy, executable=str(install / "python" / "pythonw.exe"),
                              stand=lambda: (OLD_COMMIT, 1000.0))
    assert worker.tick()["zustand"] == "baut"
    args, _ = spy.calls[0]
    assert args[0].lower().endswith("powershell.exe") and args[-1].endswith("bauen.ps1")
    build = Path(args[-1]).read_text(encoding="utf-8")
    assert build.startswith("﻿") and "build-app.ps1" in build and f"-Version '{NEW}'" in build
    assert "AEGIS_WIN_CACHE" in build
    work = Path(args[-1]).parent
    (work / "src" / "dist" / "windows").mkdir(parents=True)
    (work / "src" / "dist" / "windows" / f"Aegis-Setup-{NEW}.exe").write_bytes(b"MZ")
    (work / "bau.exit").write_text("0\r\n", encoding="utf-8")
    assert worker.tick()["zustand"] == "bereit"
    assert worker.tick()["zustand"] == "tauscht"
    swap = Path(spy.calls[1][0][-1]).read_text(encoding="utf-8")
    assert "/VERYSILENT" in swap and "-Verb RunAs" in swap and "aegis.windows_app" in swap
    assert str(install / "python" / "pythonw.exe") in swap


# --- Oberfläche, Chat ----------------------------------------------------------------------------------------------
def test_settings_api_on_a_device_without_app(admin):
    data = admin.get("/api/server-update/geraet").json()
    assert data["zustaendig"] is False and "nichts gebaut" in data["meldung"]
    response = admin.post("/api/server-update/geraet/jetzt")
    assert response.status_code == 409
    assert admin.post("/api/server-update/geraet/modus", json={"modus": "falsch"}).status_code == 400
    assert admin.post("/api/server-update/geraet/modus", json={"modus": "von_hand"}).json()["modus"] == "von_hand"


def test_chat_tool_is_registered_for_admins():
    tool = TOOLS_BY_NAME["device_update"]
    assert "kein GitHub-Build" in tool.description and "Stand auf dem Pi" in tool.description
    assert "ohne GitHub-Build" in TOOLS_BY_NAME["server_update"].description


def test_windows_self_build_makes_its_own_icon(tmp_path):
    """Der PC baut aus dem Quellstand des Pi – darin gibt es kein dist\\windows\\aegis.ico (nicht im Repository).
    build-app.ps1 muss das Symbol selbst erzeugen, bevor es kopiert und an Inno Setup gegeben wird."""
    root = Path(__file__).resolve().parents[1]
    script = (root / "desktop" / "windows" / "build-app.ps1").read_text(encoding="utf-8")
    assert script.startswith("﻿")
    make = script.index("make_icon.py")
    assert script.index("pip install") < make < script.index("Copy-Item $Icon") < script.index("$iscc")
    assert "Join-Path $Dist 'aegis.ico'" in script[:make + 200]

    # Genau die Dateien, die install.sh in quellstand.tar.gz packt (git archive … aegis desktop …)
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "desktop"], capture_output=True, text=True,
                            check=True).stdout.split()
    assert "desktop/windows/make_icon.py" in listed
    assert "desktop/macos/Resources/AppIcon-1024.png" in listed
    assert not any(name.endswith("aegis.ico") for name in listed)
    src = tmp_path / "src"
    for name in ("desktop/windows/make_icon.py", "desktop/macos/Resources/AppIcon-1024.png"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_bytes((root / name).read_bytes())
    icon = src / "dist" / "windows" / "aegis.ico"
    subprocess.run([__import__("sys").executable, "-I", "-B", str(src / "desktop/windows/make_icon.py"), str(icon)],
                   check=True, timeout=60)
    from PIL import Image
    with Image.open(icon) as image:
        assert image.format == "ICO"
        assert (256, 256) in image.info["sizes"] and (16, 16) in image.info["sizes"]


# --- Windows: Selbst-Bau bricht nicht an Warnungen ab, ein nicht angelaufener Bau bleibt nicht auf „baut“ ----------
def _windows_worker(setup, tmp_path, alive=lambda pid: True):
    publish(setup.app_dir, make_archive())
    spy = Spy()
    install = tmp_path / "Programme" / "Aegis"
    (install / "python").mkdir(parents=True, exist_ok=True)
    worker = gu.DeviceUpdater(setup.core, kind="windows", spawn=spy, executable=str(install / "python" / "pythonw.exe"),
                              stand=lambda: (OLD_COMMIT, 1000.0), alive=alive)
    return worker, spy


def test_windows_build_runs_build_app_in_its_own_process(setup, tmp_path):
    """Befund vom neuen PC: ``& build-app.ps1 *>> bau.log`` lief in derselben Windows-PowerShell-5.1-Sitzung. Die
    Warnung „Falscher Kopplungscode …“ des Selbsttests auf stderr wurde dort zum NativeCommandError, und mit
    $ErrorActionPreference = 'Stop' brach der Bau ab. Jetzt: eigener Prozess, nur der Exit-Code zählt."""
    worker, spy = _windows_worker(setup, tmp_path)
    assert worker.tick()["zustand"] == "baut"
    args, _ = spy.calls[0]
    assert "-NonInteractive" in args and args[args.index("-File") + 1].endswith("bauen.ps1")
    build = Path(args[-1]).read_text(encoding="utf-8")
    assert build.startswith("﻿")
    # nicht mehr im selben Prozess aufgerufen und auch nicht mit *>> umgeleitet
    assert not re.search(r"&\s*'[^']*build-app\.ps1'", build)
    assert "*>>" not in build
    call = next(line for line in build.splitlines() if "build-app.ps1" in line)
    assert call.lstrip().startswith("& $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File '")
    assert "GetCurrentProcess().MainModule.FileName" in build
    assert f"-Version '{NEW}' 2>&1 |" in call
    assert "$ErrorActionPreference = 'Continue'" in build and "'Stop'" not in build
    # Exit-Code des Kindprozesses landet in bau.exit, ein Startfehler gilt als 1
    assert "$code = $LASTEXITCODE" in build and "$code = 1" in build
    assert build.rstrip().splitlines()[-1].startswith("Set-Content -Path '") and "bau.exit" in build.splitlines()[-1]
    # Erste Zeile im Protokoll sofort – daran sieht Ægis, dass das Skript angelaufen ist
    first = build.index("Bau gestartet")
    assert first < build.index("& $shell") and "bau.log" in build[:first]
    assert "Out-File -FilePath" in build and "-Encoding UTF8" in build


def test_windows_build_app_ignores_harmless_stderr():
    """build-app.ps1 ruft jedes Programm über Invoke-Native auf: Ausgabe ins Protokoll, Erfolg nur per Exit-Code."""
    root = Path(__file__).resolve().parents[1]
    script = (root / "desktop" / "windows" / "build-app.ps1").read_text(encoding="utf-8")
    assert script.startswith("﻿")
    helper = script[script.index("function Invoke-Native"):script.index("$Root =")]
    assert "$ErrorActionPreference = 'Continue'" in helper and "2>&1" in helper and "finally" in helper
    assert "$ErrorActionPreference = $vorher" in helper and "LASTEXITCODE" in helper
    assert "trap {" in script and "ERROR:" in script
    body = script[script.index("$Root ="):]
    assert "2>$null" not in body  # in 5.1 bricht auch das mit 'Stop' ab
    # Kein Programmaufruf außerhalb von Invoke-Native (bis auf die zwei Abfragen der Pfade)
    lines = body.splitlines()
    depth = 0
    for line in lines:
        text = line.strip()
        inside = depth > 0 or text.startswith("Invoke-Native ")
        if text.startswith("Invoke-Native ") and text.endswith("{"):
            depth += 1
        elif depth and text == "}":
            depth -= 1
        if re.match(r"^(&\s*\$(Py|iscc)\b|\$check\s*\|\s*&|tar\s|robocopy\s)", text):
            assert inside, f"Programm ohne Invoke-Native: {text}"
    for needle in ("--selbsttest", "pip install", "make_icon.py", "robocopy (", "compileall", "$check | & $Py",
                   "tar -xzf", "& $iscc"):
        start = body.index(needle)
        assert "Invoke-Native" in body[max(0, start - 200):start], needle
    assert "-HoechsterErfolg 7" in body  # robocopy meldet Erfolg mit 1–7
    selftest = body.index("--selbsttest")
    assert "wrong pairing code" in body[selftest - 300:selftest]
    assert body.rstrip().endswith("exit 0")


def test_windows_build_that_never_started_is_reported(setup, tmp_path):
    """Zweiter Befund: Der versteckte Start lief nicht an – kein bau.log, kein Prozess, der Status blieb „baut“."""
    running = {"ok": True}
    worker, spy = _windows_worker(setup, tmp_path, alive=lambda pid: running["ok"])
    assert worker.tick()["zustand"] == "baut"
    assert worker.state["pid"] == 4343 and worker.state.get("bau_seit")
    assert worker.tick()["zustand"] == "baut"  # Prozess läuft noch, alles gut
    running["ok"] = False
    status = worker.tick()
    assert status["zustand"] == "fehler"
    assert "gar nicht erst angelaufen" in status["meldung"] and "Noch einmal versuchen" in status["meldung"]
    assert "pid" not in worker.state
    # „Jetzt aktualisieren“ startet denselben Stand noch einmal
    running["ok"] = True
    assert worker.start(requested=True)["zustand"] == "baut"
    assert len(spy.calls) == 2


def test_windows_build_without_log_after_ten_minutes_is_reported(setup, tmp_path):
    worker, _ = _windows_worker(setup, tmp_path)
    assert worker.tick()["zustand"] == "baut"
    worker._save(bau_seit=worker.state["bau_seit"] - 601)
    status = worker.tick()
    assert status["zustand"] == "fehler" and "zehn Minuten" in status["meldung"]


def test_windows_build_interrupted_and_failed_builds(setup, tmp_path):
    running = {"ok": True}
    worker, _ = _windows_worker(setup, tmp_path, alive=lambda pid: running["ok"])
    assert worker.tick()["zustand"] == "baut"
    work = Path(worker.state["arbeitsordner"])
    (work / "bau.log").write_text("﻿Bau gestartet 2026-11-28 18:00:00\r\n> Python einbetten\r\n", encoding="utf-8")
    assert worker.tick()["zustand"] == "baut"  # Protokoll da, Prozess läuft
    running["ok"] = False
    status = worker.tick()
    assert status["zustand"] == "fehler" and "unterbrochen" in status["meldung"] and "bau.log" in status["meldung"]

    # Endet der Bau mit Fehler, zeigt die Meldung die FEHLER-Zeile – nicht den PowerShell-Kasten danach
    worker2, _ = _windows_worker(setup, tmp_path)
    assert worker2.start(requested=True)["zustand"] == "baut"
    work = Path(worker2.state["arbeitsordner"])
    (work / "bau.log").write_text(
        "﻿Bau gestartet\r\n> Selbsttest des KI-Rechners\r\nFalscher Kopplungscode von 127.0.0.1 (4 Versuche übrig)\r\n"
        "FEHLER: Inno Setup fehlt (build.ps1 installiert es)\r\n    + CategoryInfo : NotSpecified\r\n", encoding="utf-8")
    (work / "bau.exit").write_text("1\r\n", encoding="ascii")
    status = worker2.tick()
    assert status["zustand"] == "fehler" and "Inno Setup fehlt" in status["meldung"]


def test_build_that_wrote_its_exit_file_is_not_called_interrupted(setup, tmp_path):
    """Prozess weg, aber bau.exit liegt da: ganz normal fertig."""
    worker, _ = _windows_worker(setup, tmp_path, alive=lambda pid: False)
    worker.spawn = lambda args, cwd, env=None: ((Path(cwd) / "bau.exit").write_text("0", encoding="ascii"), 77)[1]
    assert worker.tick()["zustand"] == "baut"
    work = Path(worker.state["arbeitsordner"])
    (work / "src" / "dist" / "windows").mkdir(parents=True)
    (work / "src" / "dist" / "windows" / f"Aegis-Setup-{NEW}.exe").write_bytes(b"MZ")
    assert worker.tick()["zustand"] in ("bereit", "tauscht")


def test_pid_alive():
    import os
    import sys
    assert gu._pid_alive(os.getpid())
    assert not gu._pid_alive(0)
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert not gu._pid_alive(child.pid)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert gu._pid_alive(sleeper.pid)
    finally:
        sleeper.kill()
        sleeper.wait()


def test_windows_spawn_uses_a_hidden_console(monkeypatch, tmp_path):
    """Unter Windows: CREATE_NO_WINDOW statt DETACHED_PROCESS (PowerShell ohne jede Konsole lief nicht an)."""
    seen = []

    class FakePopen:
        def __init__(self, args, **kwargs):
            seen.append(kwargs)
            self.pid = 99

    monkeypatch.setattr(gu.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(gu.os, "name", "nt")
    assert gu._spawn_detached(["powershell.exe", "-File", "x.ps1"], tmp_path) == 99
    flags = seen[0]["creationflags"]
    assert flags & 0x08000000 and not flags & 0x00000008
    assert seen[0]["stdin"] is subprocess.DEVNULL


def test_build_by_hand_ends_the_build_state(setup, tmp_path):
    """Auf dem PC von Hand gebaut und selbst installiert: kein bau.exit, kein Tauschergebnis – der Status blieb
    „baut“. Läuft Ægis schon mit dem Stand, ist das Update erledigt."""
    worker, _ = _windows_worker(setup, tmp_path, alive=lambda pid: False)
    here = {"commit": OLD_COMMIT}
    worker.stand = lambda: (here["commit"], 1000.0)
    assert worker.tick()["zustand"] == "baut"
    work = Path(worker.state["arbeitsordner"])
    (work / "bau.log").write_text("Bau gestartet\n", encoding="utf-8")
    here["commit"] = NEW_COMMIT  # neue App von Hand installiert, Ægis neu gestartet
    assert worker.after_start() is None
    status = worker.status()
    assert status["zustand"] == "aktuell" and "schon mit" in status["meldung"]
    assert "pid" not in worker.state and not work.exists()
    assert worker.tick()["zustand"] == "aktuell"


def test_installed_stand_also_ends_bereit_and_tauscht(setup, tmp_path):
    worker, _ = _windows_worker(setup, tmp_path)
    here = {"commit": OLD_COMMIT}
    worker.stand = lambda: (here["commit"], 1000.0)
    assert worker.tick()["zustand"] == "baut"
    worker._save(zustand="tauscht")
    here["commit"] = NEW_COMMIT
    assert worker.tick()["zustand"] == "aktuell"


# --- Nie zurückbauen: Ziel des Baus getrennt von dem, was der Pi gerade anbietet -------------------------------------
THIRD_COMMIT = "c" * 40


def _built_and_ready(setup):
    publish(setup.app_dir, make_archive())
    worker = setup.make()
    setup.busy.append("Training läuft")  # fertig gebaut, wartet
    assert worker.tick()["zustand"] == "baut"
    assert worker.tick()["zustand"] == "bereit"
    return worker


def test_hand_build_newer_than_waiting_product_is_never_downgraded(setup):
    """Befund vom PC: Ein altes „tauscht“ mit dem Setup von 839eab9 überstand Handbau und Installation eines neueren
    Stands. Nach dem Neustart wurde daraus „bereit“, und Ægis wollte das alte Setup installieren (Rückbau)."""
    worker = _built_and_ready(setup)
    product = Path(worker.state["produkt"])
    worker._save(zustand="tauscht")  # Austausch begonnen, aber nie fertig
    setup.busy.clear()
    # Von Hand ein neuerer Stand gebaut und installiert, Ægis neu gestartet
    setup.here.update(commit=THIRD_COMMIT, zeit=3000.0)
    fresh = setup.make()
    assert fresh.after_start() is None
    status = fresh.status()
    assert status["zustand"] == "aktuell", status
    assert "neueren Stand" in status["meldung"]
    assert "verworfen" in status["verlauf"][0]["text"]
    assert "produkt" not in fresh.state and "ziel" not in fresh.state
    assert not product.exists()
    for _ in range(3):
        assert fresh.tick()["zustand"] == "aktuell"
    assert not setup.spy.calls  # kein Tauschskript, kein altes Setup


def test_old_state_without_ziel_uses_the_built_stand(setup):
    """Zustandsdateien von vorher kennen „ziel“ nicht, und „freigabe“ zeigt schon den neueren Stand des Pi."""
    worker = _built_and_ready(setup)
    data = worker.state
    work = Path(data["arbeitsordner"])
    (work / "src" / "aegis").mkdir(parents=True, exist_ok=True)
    (work / "src" / "aegis" / "STAND").write_text(f"{NEW_COMMIT} 2000\n", encoding="utf-8")
    data.pop("ziel")
    data["zustand"] = "tauscht"
    data["freigabe"] = {"commit": THIRD_COMMIT, "stand": "ccccccc", "zeit": 3000.0, "version": NEW}
    worker._write(gu.STATUS_FILE, data)
    assert worker._target()["commit"] == NEW_COMMIT
    setup.here.update(commit=THIRD_COMMIT, zeit=3000.0)
    setup.busy.clear()
    assert setup.make().after_start() is None
    assert setup.make().status()["zustand"] == "aktuell"
    assert not setup.spy.calls


def test_release_changes_while_building(setup):
    """Der Pi zieht während des Baus weiter: Gebaut und eingetauscht wird, was gestartet wurde. Danach geht es mit dem
    neueren Stand des Pi weiter – er wird nicht übersprungen."""
    worker = _built_and_ready(setup)
    publish(setup.app_dir, make_archive(), commit=THIRD_COMMIT, when=3000.0)
    worker.check()
    assert worker.state["freigabe"]["commit"] == THIRD_COMMIT
    assert worker.state["ziel"]["commit"] == NEW_COMMIT  # check() fasst das Ziel nicht an
    setup.busy.clear()
    assert worker.tick()["zustand"] == "tauscht"
    script = Path(setup.spy.calls[0][0][-1]).read_text(encoding="utf-8")
    assert NEW_COMMIT in script and THIRD_COMMIT not in script

    # Austausch scheitert (z. B. Rechte abgelehnt): sofort gemeldet, nicht erst nach einem Neustart …
    (setup.core.config.data_dir / "geraete-update" / gu.RESULT_FILE).write_text(
        json.dumps({"zustand": "fehler", "fehler": "Installer endete mit 1223 (Administratorrechte abgelehnt?)"}))
    status = worker.tick()
    assert status["zustand"] == "fehler" and "abgelehnt" in status["meldung"]
    # … und als fehlgeschlagen gilt der gebaute Stand, nicht die neuere Freigabe
    assert worker.state["fehlgeschlagen"]["commit"] == NEW_COMMIT
    assert worker.check()["zustand"] == "verfuegbar"
    assert worker.tick()["zustand"] == "baut"  # Automatik nimmt sich den neueren Stand vor
    assert worker.state["ziel"]["commit"] == THIRD_COMMIT


def test_swap_after_release_moved_on_reports_the_built_stand(setup):
    worker = _built_and_ready(setup)
    publish(setup.app_dir, make_archive(), commit=THIRD_COMMIT, when=3000.0)
    worker.check()
    setup.busy.clear()
    assert worker.tick()["zustand"] == "tauscht"
    (setup.core.config.data_dir / "geraete-update" / gu.RESULT_FILE).write_text(
        json.dumps({"zustand": "getauscht", "commit": NEW_COMMIT}))
    assert worker.tick()["zustand"] == "tauscht"  # „getauscht“ wertet erst die neue App aus
    setup.here.update(commit=NEW_COMMIT, zeit=2000.0)
    text = setup.make().after_start()
    assert text and "bbbbbbb" in text
    assert setup.make().check()["zustand"] == "verfuegbar"  # danach der neuere Stand des Pi


def test_missing_product_is_not_swapped(setup):
    worker = _built_and_ready(setup)
    Path(worker.state["produkt"]).rename(Path(worker.state["produkt"]).with_name("weg.app"))
    setup.busy.clear()
    status = worker.tick()
    assert status["zustand"] == "fehler" and "nicht mehr da" in status["meldung"]
    assert not setup.spy.calls


# --- Unterbrochenes Laden (bis 0.64.0 blieb „laedt“ für immer stehen) ---------------------------------------------------
def _stuck_loading(setup, **extra):
    """So sah der Mac am 2026-12-08 aus: Ægis wurde am 30.11. mitten im Laden beendet."""
    worker = setup.make()
    work = setup.core.config.data_dir / "geraete-update" / "stand-ccccccc"
    work.mkdir(parents=True)
    (work / "quellstand.tar.gz").write_bytes(b"halb")
    worker._write(gu.STATUS_FILE, {
        "zustand": "laedt", "meldung": "Stand ccccccc wird vom Pi geladen …", "gestartet_am": 1500.0,
        "ziel": {"commit": "c" * 40, "stand": "ccccccc", "zeit": 1500.0, "version": "8.0.0"},
        "arbeitsordner": str(setup.core.config.data_dir / "geraete-update" / "stand-0000000"), **extra})
    return worker, work


def test_load_interrupted_by_quitting_is_retried_with_the_current_release(setup):
    publish(setup.app_dir, make_archive())
    worker, old_work = _stuck_loading(setup)  # alte Zustandsdatei ohne lade_pid
    state = worker.tick()
    assert state["zustand"] == "baut", state
    assert state["ziel"]["commit"] == NEW_COMMIT  # die aktuelle Freigabe, nicht das alte Ziel
    assert not old_work.exists()
    assert any("unterbrochen" in item["text"] for item in state["verlauf"])
    assert "fehlgeschlagen" not in worker.state  # kein Fehlschlag – es wird ohne Zutun neu versucht


def test_load_of_another_process_counts_as_interrupted(setup):
    publish(setup.app_dir, make_archive())
    worker, _ = _stuck_loading(setup, lade_pid=-1, gestartet_am=__import__("time").time())
    assert worker.check()["zustand"] == "verfuegbar"


def test_running_load_in_this_process_is_left_alone(setup):
    import os
    import time

    publish(setup.app_dir, make_archive())
    worker, work = _stuck_loading(setup, lade_pid=os.getpid(), gestartet_am=time.time())
    assert worker.check()["zustand"] == "laedt"
    assert work.exists()
    assert worker.start(requested=True)["zustand"] == "laedt"  # kein zweites Laden nebenher
    # … aber nicht ewig: nach der Frist gilt es als hängengeblieben
    data = worker.state
    data["gestartet_am"] = time.time() - gu.LOAD_DEADLINE - 3600
    worker._write(gu.STATUS_FILE, data)
    assert worker.check()["zustand"] == "verfuegbar"


def test_manual_update_gets_out_of_a_stuck_load(setup):
    publish(setup.app_dir, make_archive())
    worker, _ = _stuck_loading(setup)
    (setup.core.config.data_dir / "geraete-update" / gu.SETTINGS_FILE).write_text('{"modus": "von_hand"}')
    assert worker.start(requested=True)["zustand"] == "baut"


def test_download_deadline(setup, monkeypatch):
    """Ein Download, der nur noch tröpfelt, endet nach der Frist mit einer Meldung statt stundenlang zu laufen."""
    publish(setup.app_dir, make_archive())
    monkeypatch.setattr(gu, "LOAD_DEADLINE", 1e-9)  # schon der erste Block kommt „zu spät“
    worker = setup.make()
    state = worker.tick()
    assert state["zustand"] == "fehler" and "Download vom Pi dauert länger als" in state["meldung"], state
    assert "lade_pid" not in worker.state


# --- Selbstheilung (0.70.0) -------------------------------------------------------------------------------------------
def _age_failure(worker, seconds: float) -> None:
    """Den letzten Fehlschlag so tun lassen, als sei er ``seconds`` her."""
    state = worker.state
    state["fehlgeschlagen"]["am"] -= seconds
    worker._write(gu.STATUS_FILE, state)


def _pi_notifications(setup, like: str) -> int:
    return setup.pi.app.state.core.db.val("SELECT count(*) FROM notifications WHERE text LIKE ?", (like,))


def test_failed_stand_is_retried_by_itself_with_growing_pauses(setup):
    """Bis 0.64 blieb ein gescheiterter Stand für immer liegen, bis der Pi einen neueren hatte – die automatischen
    Updates „flogen raus“. Jetzt versucht Ægis es nach 10 Minuten, 1, 4 und 12 Stunden und danach täglich."""
    publish(setup.app_dir, make_archive(), digest="0" * 64)  # z. B. kaputt übertragen
    worker = setup.make()
    state = worker.tick()
    assert state["zustand"] == "fehler" and state["fehlgeschlagen"]["versuche"] == 1
    assert state["naechster_versuch"] and "Neuer Versuch um" in state["meldung"]
    assert worker.tick()["zustand"] == "fehler"  # nicht sofort
    _age_failure(worker, gu.RETRY_STEPS[0] + 1)
    state = worker.tick()  # zweiter Versuch, scheitert wieder
    assert state["zustand"] == "fehler" and state["fehlgeschlagen"]["versuche"] == 2
    assert state["naechster_versuch"] - state["fehlgeschlagen"]["am"] == pytest.approx(gu.RETRY_STEPS[1])
    assert "(Versuch 2)" in state["verlauf"][0]["text"]
    assert _pi_notifications(setup, "%gescheitert%") == 1  # nur der erste Fehlschlag wird gemeldet
    publish(setup.app_dir, make_archive())  # wieder heil
    _age_failure(worker, gu.RETRY_STEPS[1] + 1)
    assert worker.check()["zustand"] == "verfuegbar" and "noch einmal" in worker.status()["meldung"]
    assert worker.tick()["zustand"] == "baut"


def test_retry_pause_ends_with_daily_attempts():
    worker = gu.DeviceUpdater.__new__(gu.DeviceUpdater)
    worker.mode = lambda: "automatisch"
    assert worker._retry_at({"am": 0, "versuche": 1}) == gu.RETRY_STEPS[0]
    assert worker._retry_at({"am": 0, "versuche": 3}) == 4 * 3600
    assert worker._retry_at({"am": 0, "versuche": 40}) == 24 * 3600
    worker.mode = lambda: "von_hand"
    assert worker._retry_at({"am": 0, "versuche": 1}) is None  # „Nur auf Knopfdruck“: nicht von selbst


def test_manual_mode_does_not_retry_by_itself(setup):
    publish(setup.app_dir, make_archive(), digest="0" * 64)
    worker = setup.make()
    worker.set_mode("von_hand")
    assert worker.start(requested=True)["zustand"] == "fehler"
    _age_failure(worker, 10 * 24 * 3600)
    assert worker.tick()["zustand"] == "fehler"
    assert worker.status()["naechster_versuch"] is None


def test_stuck_swap_counts_as_failure_and_is_retried(setup):
    """Tauschskript abgestürzt oder Nachfrage nie beantwortet: „tauscht“ blieb bis 0.64 für immer stehen."""
    worker = _built_and_ready(setup)
    setup.busy.clear()
    assert worker.tick()["zustand"] == "tauscht"
    assert worker.tick()["zustand"] == "tauscht"  # innerhalb der Frist: abwarten
    state = worker.state
    state["tausch_seit"] -= gu.SWAP_DEADLINE + 1
    worker._write(gu.STATUS_FILE, state)
    state = worker.tick()
    assert state["zustand"] == "fehler" and "Austausch kam nicht zustande" in state["meldung"]
    assert state["naechster_versuch"]


def test_failed_build_folder_that_cannot_be_removed_does_not_block(setup, monkeypatch):
    publish(setup.app_dir, make_archive())
    locked = setup.core.config.data_dir / "geraete-update" / "stand-bbbbbbb"
    (locked / "gesperrt").mkdir(parents=True)
    monkeypatch.setattr(gu.shutil, "rmtree", lambda *a, **k: None)  # Windows: Dateien gesperrt
    state = setup.make().tick()
    assert state["zustand"] == "baut"
    assert Path(setup.make().state["arbeitsordner"]).name.startswith("stand-bbbbbbb-")


def test_every_app_reports_that_it_started(setup):
    worker = setup.make()
    worker.mark_started()
    data = json.loads((setup.core.config.data_dir / "geraete-update" / gu.STARTED_FILE).read_text())
    assert data["commit"] == OLD_COMMIT and data["pid"] > 0


def test_mac_swap_script_checks_the_new_app_and_rolls_back(setup):
    worker = _built_and_ready(setup)
    setup.busy.clear()
    assert worker.tick()["zustand"] == "tauscht"
    script = Path(setup.spy.calls[0][0][-1]).read_text(encoding="utf-8")
    assert gu.STARTED_FILE in script and f"seq 1 {gu.START_WAIT}" in script
    assert 'mv "$TARGET.alt" "$TARGET"' in script and "meldete sich nach dem Start nicht" in script


def _fake_mac_tools(tmp_path: Path, start_ok: bool) -> Path:
    """osascript, ditto und open für Linux nachgestellt; „open“ startet die App – oder eben nicht."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "osascript").write_text("#!/bin/bash\nexit 0\n")
    (bin_dir / "ditto").write_text('#!/bin/bash\ncp -R "$1" "$2"\n')
    marker = "printf '{\"commit\": \"%s\"}' \"$(cat \"$1/Contents/stand\")\" > \"$STARTED\"" if start_ok else "true"
    (bin_dir / "open").write_text(f"#!/bin/bash\necho \"$1\" >> \"$(dirname \"$STARTED\")/geoeffnet\"\n{marker}\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    return bin_dir


@pytest.mark.parametrize("start_ok", [True, False])
def test_mac_swap_script_really_swaps_and_rolls_back(setup, tmp_path, monkeypatch, start_ok):
    """Das echte Tauschskript, mit nachgestellten Mac-Werkzeugen: Meldet sich die neue App nicht, ist danach wieder
    die bisherige an ihrem Platz – und das Ergebnis sagt es."""
    monkeypatch.setattr(gu, "START_WAIT", 3)
    worker = _built_and_ready(setup)
    product = Path(worker.state["produkt"])
    (product / "Contents" / "stand").write_text(NEW_COMMIT)
    (setup.app / "Contents" / "stand").write_text(OLD_COMMIT)
    setup.busy.clear()
    assert worker.tick()["zustand"] == "tauscht"
    args, cwd = setup.spy.calls[0]
    base = setup.core.config.data_dir / "geraete-update"
    env = {"PATH": f"{_fake_mac_tools(tmp_path, start_ok)}:/usr/bin:/bin", "STARTED": str(base / gu.STARTED_FILE)}
    subprocess.run(args, cwd=cwd, env=env, check=True, timeout=60)
    result = json.loads((base / gu.RESULT_FILE).read_text())
    running = (setup.app / "Contents" / "stand").read_text()
    if start_ok:
        assert result == {"zustand": "getauscht", "commit": NEW_COMMIT}
        assert running == NEW_COMMIT and (setup.app.parent / "Ægis.app.alt").is_dir()
    else:
        assert result["zustand"] == "fehler" and "bisherigen Stand" in result["fehler"]
        assert running == OLD_COMMIT and not (setup.app.parent / "Ægis.app.alt").exists()
        assert (base / "geoeffnet").read_text().count(str(setup.app)) == 2  # neue geöffnet, dann wieder die alte
        status = worker.after_start()  # die alte App wertet es aus: Fehlschlag, später neuer Versuch
        assert "bisherigen Stand" in status and worker.status()["naechster_versuch"]


def _windows_ready(setup, tmp_path, window_open=True, tasks=lambda name: True):
    publish(setup.app_dir, make_archive())
    spy = Spy()
    install = tmp_path / "Programme" / "Aegis"
    (install / "python").mkdir(parents=True)
    worker = gu.DeviceUpdater(setup.core, kind="windows", spawn=spy, executable=str(install / "python" / "pythonw.exe"),
                              stand=lambda: (OLD_COMMIT, 1000.0), window_open=lambda: window_open, tasks=tasks)
    assert worker.tick()["zustand"] == "baut"
    work = Path(spy.calls[0][0][-1]).parent
    (work / "src" / "dist" / "windows").mkdir(parents=True)
    (work / "src" / "dist" / "windows" / f"Aegis-Setup-{NEW}.exe").write_bytes(b"MZ")
    (work / "bau.exit").write_text("0\r\n", encoding="utf-8")
    assert worker.tick()["zustand"] == "bereit"
    assert worker.tick()["zustand"] == "tauscht"
    return worker, Path(spy.calls[1][0][-1]).read_text(encoding="utf-8"), install


def test_windows_swap_without_asking_for_admin_rights(setup, tmp_path):
    worker, swap, install = _windows_ready(setup, tmp_path)
    assert swap.startswith("﻿")
    # Erst die geplante Aufgabe des Installers (keine Nachfrage), nur ohne sie einmal per Benutzerkontensteuerung
    assert "schtasks.exe /Query /TN $task" in swap and "schtasks.exe /Run /TN $task" in swap
    assert swap.index("schtasks.exe /Run") < swap.index("-Verb RunAs")
    assert gu.INSTALL_TASK in swap and "installieren.json" in swap and "installieren-ergebnis.json" in swap
    # Fenster war offen: mit Fenster zurück; Rückkehr zum zuletzt installierten Stand, wenn die neue sich nicht meldet
    assert "'-I','-m','aegis.windows_app' -WorkingDirectory" in swap and "--update-lauf" not in swap
    assert gu.STARTED_FILE in swap and gu.LAST_GOOD in swap and f"$i -lt {gu.START_WAIT}" in swap
    assert f"{install}\\*" in swap.replace("' + '", "")
    status = worker.status()
    assert status["ohne_nachfrage"] is True and status["auch_geschlossen"] is True


def test_windows_swap_without_window_comes_back_invisible(setup, tmp_path):
    _, swap, _ = _windows_ready(setup, tmp_path, window_open=False)
    assert "'-I','-m','aegis.windows_app','--update-lauf'" in swap


def test_windows_keeps_the_last_good_installer(setup, tmp_path):
    worker, _, _ = _windows_ready(setup, tmp_path, tasks=lambda name: False)
    assert worker.status()["ohne_nachfrage"] is False
    (setup.core.config.data_dir / "geraete-update" / gu.RESULT_FILE).write_text(
        json.dumps({"zustand": "getauscht", "commit": NEW_COMMIT}))
    worker.stand = lambda: (NEW_COMMIT, 2000.0)
    assert worker.after_start()
    kept = setup.core.config.data_dir / "geraete-update" / gu.LAST_GOOD / f"Aegis-Setup-{NEW}.exe"
    assert kept.read_bytes() == b"MZ"
    assert not list((setup.core.config.data_dir / "geraete-update").glob("stand-*"))  # Bauordner aufgeräumt


def test_update_run_ends_only_when_nothing_is_left_to_do(setup):
    worker = gu.updater(setup.core)
    worker.kind = "mac"
    worker._write(gu.STATUS_FILE, {"zustand": "baut"})
    assert gu.update_settled(setup.core) is False
    worker._write(gu.STATUS_FILE, {"zustand": "bereit", "geprueft_am": 1.0})
    assert gu.update_settled(setup.core) is False  # automatisch: gleich wird getauscht
    worker._write(gu.STATUS_FILE, {"zustand": "aktuell", "geprueft_am": 1.0})
    assert gu.update_settled(setup.core) is True
    worker._write(gu.STATUS_FILE, {"zustand": "aktuell"})
    assert gu.update_settled(setup.core) is False  # noch nie nachgesehen


def test_check_task_runs_every_two_hours_without_admin_rights(tmp_path):
    script = gu.check_task_script(tmp_path / "Aegis" / "python" / "pythonw.exe")
    assert "--update-lauf" in script and "-RepetitionInterval (New-TimeSpan -Hours 2)" in script
    assert "-StartWhenAvailable" in script and "TaskName 'Updates pruefen'" in script
    assert "RunLevel" not in script  # Rechte des Benutzers – braucht keine Administratorrechte


def test_installer_sets_up_the_install_task():
    iss = (Path(__file__).resolve().parent.parent / "desktop" / "windows" / "aegis-windows.iss").read_text("utf-8-sig")
    assert r'Source: "{#Root}\desktop\windows\update\*.ps1"; DestDir: "{app}\update"' in iss
    assert "aufgabe-einrichten.ps1" in iss and r'/Delete /F /TN ""\Aegis\Update installieren""' in iss
    folder = Path(__file__).resolve().parent.parent / "desktop" / "windows" / "update"
    setup_task = (folder / "aufgabe-einrichten.ps1").read_text("utf-8-sig")
    assert "-RunLevel Highest" in setup_task and "-TaskName 'Update installieren'" in setup_task
    install = (folder / "installieren.ps1").read_text("utf-8-sig")
    # Mit erhöhten Rechten wird nur ein Ægis-Installer aus dem eigenen Update-Ordner gestartet
    assert "Aegis\\data\\geraete-update" in install and "^Aegis-Setup-" in install and "StartsWith($root" in install


# --- Abgebrochene Installation (0.71.1, 9.12.2026) ------------------------------------------------------
def _install_dir(tmp_path: Path, marker: str | None) -> str:
    install = tmp_path / "Aegis"
    (install / "python").mkdir(parents=True, exist_ok=True)
    if marker is not None:
        (install / gu.INSTALLED_FILE).write_text(marker, encoding="utf-8")
    return str(install / "python" / "pythonw.exe")


@pytest.mark.parametrize("marker, complete", [
    (None, True),                    # Installer vor 0.71.1: kein Merker, gilt als vollständig
    (f"{NEW_COMMIT} 2000", True),    # fertig, gleicher Stand wie aegis/STAND
    ("fertig 0.71.1", True),         # fertig, Bau ohne aegis/STAND
    ("laeuft", False),               # Installer kam nicht bis zum Ende
    (f"{OLD_COMMIT} 1000", False),   # Dateien vom neuen Stand, zuletzt fertig installiert war ein anderer
])
def test_half_finished_windows_install_has_no_stand(tmp_path, monkeypatch, marker, complete):
    stand = tmp_path / "STAND"
    stand.write_text(f"{NEW_COMMIT} 2000\n")
    monkeypatch.setattr(gu, "STAND_FILE", stand)
    exe = _install_dir(tmp_path, marker)
    assert gu.windows_install_incomplete(exe) is (not complete)
    assert gu.own_stand(exe) == (NEW_COMMIT if complete else "")
    assert gu.own_stand_time(exe) == (2000.0 if complete else None)
    # Mac, Pi und Entwicklung haben keinen Programmordner mit python\pythonw.exe – dort nie „unvollständig“
    assert gu.windows_install_incomplete(str(tmp_path / "bin" / "python3")) is False


def test_half_installed_stand_is_reinstalled_even_in_manual_mode(setup, tmp_path):
    publish(setup.app_dir, make_archive())
    spy = Spy()
    worker = gu.DeviceUpdater(setup.core, kind="windows", spawn=spy, executable=_install_dir(tmp_path, "laeuft"),
                              stand=lambda: ("", None), incomplete=lambda: True)
    worker.set_mode("von_hand")
    status = worker.tick()
    assert status["zustand"] == "baut" and spy.calls  # repariert sich selbst, ohne Knopfdruck
    work = Path(spy.calls[0][0][-1]).parent
    (work / "src" / "dist" / "windows").mkdir(parents=True)
    (work / "src" / "dist" / "windows" / f"Aegis-Setup-{NEW}.exe").write_bytes(b"MZ")
    (work / "bau.exit").write_text("0\r\n", encoding="utf-8")
    assert worker.tick()["zustand"] == "bereit"
    assert worker.tick()["zustand"] == "tauscht"
    # Ohne Reparatur bleibt es im Modus „von Hand“ beim Knopfdruck
    plain = gu.DeviceUpdater(setup.core, kind="windows", spawn=Spy(), executable=_install_dir(tmp_path, None),
                             stand=lambda: (OLD_COMMIT, 1000.0), incomplete=lambda: False)
    plain._write(gu.STATUS_FILE, {})
    assert plain.tick()["zustand"] == "verfuegbar"


def test_failed_swap_is_not_taken_for_installed(setup, tmp_path):
    """Der abgebrochene Installer hatte aegis/STAND schon ersetzt: Bis 0.71.0 hieß das „installiert“, obwohl das
    Tauschskript „fehler“ meldete – der halbe Stand blieb für immer liegen."""
    worker, _, _ = _windows_ready(setup, tmp_path)
    (setup.core.config.data_dir / "geraete-update" / gu.RESULT_FILE).write_text(
        json.dumps({"zustand": "fehler", "fehler": "der Installer brach mitten im Kopieren ab"}))
    worker.stand = lambda: (NEW_COMMIT, 2000.0)  # STAND ist schon neu
    status = worker.tick()
    assert status["zustand"] == "fehler" and "Kopieren" in status["fehlgeschlagen"]["fehler"]


def test_windows_swap_stops_the_app_retries_and_keeps_the_installer_log(setup, tmp_path):
    _, swap, install = _windows_ready(setup, tmp_path)
    assert "function Stop-App" in swap and f"$appdir = '{install}'" in swap
    loop = swap[swap.index("for ($try = 1;"):]
    assert f"$try -le {gu.SETUP_TRIES}" in loop and loop.index("Stop-App") < loop.index("Install-Setup")
    assert "('/LOG=\"' + $setupLog + '\"')" in swap and f"Join-Path $base '{gu.SETUP_LOG}'" in swap
    assert "Describe-Code" in swap and "Datei gesperrt" in swap
    # Abgelehnte Administratorrechte werden nicht wiederholt
    assert "$code -eq -1" in loop


def test_installer_writes_the_install_marker():
    root = Path(__file__).resolve().parent.parent
    iss = (root / "desktop" / "windows" / "aegis-windows.iss").read_text("utf-8-sig")
    prepare = iss[iss.index("function PrepareToInstall"):iss.index("function NextButtonClick")]
    assert "WriteInstalledMarker('laeuft')" in prepare and "WaitForExit" in prepare
    post = iss[iss.index("procedure CurStepChanged"):]
    assert r"site-packages\aegis\STAND" in post and "WriteInstalledMarker(Trim(String(Stand)))" in post
    assert r"SaveStringToFile(ExpandConstant('{app}\INSTALLIERT')" in iss
    assert r'Type: files; Name: "{app}\INSTALLIERT"' in iss
    install = (root / "desktop" / "windows" / "update" / "installieren.ps1").read_text("utf-8-sig")
    assert "('/LOG=\"' + $setupLog + '\"')" in install and "Join-Path $base 'setup.log'" in install
