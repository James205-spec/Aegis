"""Der Pi zieht sich den neuesten Stand selbst, Mac und PC holen ihn beim Pi ab und bauen sich selbst.

Warum so: Die Mac-App braucht zum Bauen macOS (Swift, AppKit, Signatur), der Windows-Installer braucht Windows
(Inno Setup). Ein Raspberry Pi kann beides nicht bauen – er kann aber verteilen. GitHub Actions kostet Geld, deshalb
gibt es keine GitHub-Builds mehr (nur noch von Hand, Actions → Run workflow).

Ablauf
------
1. Commits landen auf ``main``. Der Pi holt sie sich selbst (``deploy/selbst_update.py``, alle 15 Minuten, wartet,
   bis zusammenhängende Pushes da sind und Ægis nichts zu tun hat). ``install.sh`` legt dabei den Quellstand als
   ``quellstand.tar.gz`` neben das installierte Programm – mit ``aegis/STAND`` (Commit und Zeit) darin.
2. Mac und PC sehen beim Pi einen anderen Stand (``GET /api/sync/freigabe``, Kennung ist der Commit), laden den
   Quellstand mit dem Gerätezugang, prüfen die SHA-256-Prüfsumme und bauen daraus im Hintergrund eine neue App – mit
   denselben Skripten wie bisher (``desktop/macos/build.sh``, ``desktop/windows/build-app.ps1``). Ægis läuft
   währenddessen weiter.
3. Ist der Bau fertig und gerade nichts zu tun (keine Antwort, kein Training, keine Recherche …), tauscht ein kleines
   Skript die App aus und startet sie neu. Auf dem Mac bleibt die alte Fassung als ``Ægis.app.alt`` liegen, unter
   Windows übernimmt das der Installer (fragt einmal nach Administratorrechten).
4. Nach dem Neustart meldet Ægis das Ergebnis – in der Glocke und über den Pi auch in Telegram.

Geht etwas schief, bleibt die bisherige App unverändert. Ist das Gerät schon neuer als der Pi (von Hand
aktualisiert), wartet es, bis der Pi nachzieht – zurückgebaut wird nie.

Selbstheilung (0.70.0)
----------------------
Nichts darf die automatischen Updates dauerhaft anhalten:

* Ein gescheiterter Stand wird von selbst noch einmal versucht – nach 10 Minuten, 1, 4 und 12 Stunden, danach
  täglich (``RETRY_STEPS``). Gemeldet wird nur der erste Fehlschlag, nicht jeder Versuch.
* Wache für jeden Zwischenzustand: „laedt“, „baut“ und „tauscht“ haben eine Frist; danach gilt der Versuch als
  gescheitert und wird wiederholt, statt für immer hängen zu bleiben.
* Nach dem Austausch meldet sich die neue App (``gestartet.json``). Tut sie das nicht binnen zehn Minuten, holt das
  Tauschskript die bisherige Fassung zurück: auf dem Mac ``Ægis.app.alt``, unter Windows der zuletzt erfolgreich
  installierte Installer (``letztes-setup``).
* Windows fragt nicht mehr bei jedem Update nach Administratorrechten: Der Installer richtet die geplante Aufgabe
  „\\Aegis\\Update installieren“ ein (``desktop/windows/update``), die das Tauschskript startet. Fehlt sie, fragt
  Windows wie bisher einmal nach.
* Windows sieht auch nach Updates, wenn Ægis nicht offen ist: Die App legt die Aufgabe „\\Aegis\\Updates pruefen“
  an (alle zwei Stunden, nachgeholt nach dem Einschalten). Sie startet Ægis unsichtbar mit ``--update-lauf``; das
  endet von selbst, sobald nichts mehr zu tun ist.

Abgebrochene Installation (0.71.1)
----------------------------------
Am 9.12.2026 brach der Installer von 0.71.0 auf einem PC mitten im Kopieren ab (Exit-Code 5). Inno Setup nimmt dabei
nur die *neu angelegten* Dateien zurück, die ersetzten bleiben neu – Ægis hatte neuen Code, aber 23 Dateien fehlten
(etwa ``aegis/rechner/wache.py``), und pythonw endete beim Start still. Weil ``aegis/STAND`` schon neu war, hielt das
Geräte-Update den Stand obendrein für installiert und versuchte es nie wieder. Seitdem:

* Der Installer schreibt ``{app}\\INSTALLIERT``: „laeuft“ vor dem Kopieren, den installierten Stand erst ganz am Ende.
  Steht dort etwas anderes als in ``aegis/STAND``, gilt die Installation als unvollständig: ``own_stand`` meldet dann
  keinen Stand, und das Geräte-Update baut und installiert den Stand des Pi neu – auch im Modus „von Hand“.
* Solange „laeuft“ dort steht (höchstens 15 Minuten), startet Ægis nicht (``windows_app``) – ein Klick auf das Symbol
  oder der Autostart sperrt sonst Dateien, die der Installer gerade ersetzt.
* Das Tauschskript beendet vor jedem Versuch alles, was aus dem Programmordner läuft, schreibt ein Installer-Protokoll
  (``setup.log``) und versucht es bei einem Abbruch noch zweimal.
* Fehlen beim Start Ægis-Dateien, endet die App nicht mehr still: Sie meldet es und repariert sich auf Wunsch mit dem
  zuletzt erfolgreich installierten Installer (``letztes-setup``).

Without a server (0.157.0)
--------------------------
Until then Mac and PC only got updates when they were paired with a server. A device without one – or with a server that
hands out no source, such as the Docker installation – now asks GitHub itself (aegis/github_stand.py) and goes on
exactly as above: build here, swap when idle, roll back if the new app stays silent. Differences:

* GitHub is asked at most every 15 minutes (``DIRECT_EVERY``), because it counts requests per network.
* ``main`` often moves several times a day. By itself the device updates at most once a day (``DIRECT_PAUSE``) and never
  to a commit younger than ten minutes; "Jetzt aktualisieren" works any time.
* An app built from a changed or unpublished checkout is marked ``eigenbau`` in ``aegis/STAND`` by the build scripts and is
  only replaced on request – an update would silently throw the changes away.
* Failures count across commits, so that a device without build tools does not report the same problem for every push.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Callable

from . import __version__, github_stand

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger(__name__)

FOLDER = "geraete-update"
STATUS_FILE = "status.json"
SETTINGS_FILE = "einstellungen.json"
RESULT_FILE = "ergebnis.json"
MODES = ("automatisch", "von_hand")
CHECK_EVERY = 600.0          # alle 10 Minuten beim Pi nachsehen (GitHub: höchstens alle DIRECT_EVERY Sekunden)
FIRST_CHECK_AFTER = 90.0     # nach dem Start erst einmal in Ruhe hochfahren
MAX_ARCHIVE = 300 * 1024 * 1024
LOAD_DEADLINE = 30 * 60.0    # so lange darf das Laden des Quellstands vom Pi höchstens dauern
RETRY_STEPS = (600, 3600, 4 * 3600, 12 * 3600, 24 * 3600)   # neuer Versuch nach einem Fehlschlag, danach täglich
SWAP_DEADLINE = 40 * 60.0    # Austausch samt Start der neuen Fassung (das Tauschskript wartet selbst bis zu 30 Min.)
START_WAIT = 600             # so lange wartet das Tauschskript, bis sich die neue App meldet – sonst zurück
GITHUB_FILE = "github.json"        # last answer from GitHub (only without a server)
STARTED_FILE = "gestartet.json"   # schreibt jede App beim Start: „ich laufe, mit Stand …“
LAST_GOOD = "letztes-setup"  # Windows: der zuletzt erfolgreich installierte Installer (zum Zurückkehren)
INSTALL_TASK = r"\Aegis\Update installieren"   # vom Installer angelegt: installiert ohne Nachfrage
CHECK_TASK = r"\Aegis\Updates pruefen"         # von der App angelegt: sieht nach, auch wenn Ægis zu ist
UPDATE_RUN_ENV = "AEGIS_UPDATE_LAUF"           # gesetzt von „aegis.windows_app --update-lauf“
INSTALLED_FILE = "INSTALLIERT"   # Windows, im Programmordner: „laeuft“ während der Installation, danach der Stand
SETUP_LOG = "setup.log"          # Protokoll des letzten Installer-Laufs (im Update-Ordner)
SETUP_TRIES = 3                  # so oft versucht das Tauschskript den Installer, wenn er mittendrin abbricht
APP_DIR = Path(__file__).resolve().parent.parent   # auf dem Pi: $PREFIX/app (dort liegt der Quellstand)
STAND_FILE = Path(__file__).resolve().parent / "STAND"   # „<commit> <zeit>“, schreibt install.sh in den Quellstand
_HISTORY = 10
DIRECT_EVERY = 15 * 60.0      # without a server: ask GitHub at most this often …
DIRECT_AGAIN = 20.0           # … and on request not more often than this
DIRECT_SETTLE = 10 * 60.0     # leave a fresh commit alone for a moment, more often follow (like the server)
DIRECT_PAUSE = 24 * 3600.0    # by itself at most one update a day
OWN_BUILD = "eigenbau"        # third word in aegis/STAND: built from a changed or unpublished checkout


class DeviceUpdateError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- Pi: den installierten Stand bereitstellen --------------------------------------------------------------------------
def _read(path: Path) -> str:
    with contextlib.suppress(OSError):
        return path.read_text(encoding="utf-8").strip()
    return ""


def release_info(app_dir: Path | None = None) -> dict[str, Any] | None:
    """Was der Pi an Mac und PC verteilt: den Stand, mit dem er gerade läuft (``install.sh`` legt den Quellstand
    bei jeder Installation aus dem Git-Klon daneben). Kennung ist der Commit, nicht die Versionsnummer."""
    base = app_dir or APP_DIR
    digest = (_read(base / "quellstand.sha256").split() or [""])[0]
    commit = _read(base / "COMMIT")[:40]
    try:
        size = (base / "quellstand.tar.gz").stat().st_size
    except OSError:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        return None
    version = ""
    match = re.search(r'^__version__ = "([^"]+)"', _read(base / "aegis" / "__init__.py"), re.M)
    if match:
        version = match.group(1)
    when = _read(base / "STAND_ZEIT")
    tag = _read(base / "FREIGABE")
    return {"version": version or __version__, "commit": commit, "stand": commit[:7],
            "zeit": float(when) if re.fullmatch(r"\d+(\.\d+)?", when) else None,
            "tag": tag if re.fullmatch(r"v\d+\.\d+\.\d+", tag) else "", "sha256": digest, "groesse": size}


def release_archive(app_dir: Path | None = None) -> Path | None:
    base = app_dir or APP_DIR
    return base / "quellstand.tar.gz" if release_info(base) else None


def own_stand(executable: str | None = None) -> str:
    """Mit welchem Stand (Commit) läuft dieses Ægis? Selbst gebaute Apps tragen ``aegis/STAND`` aus dem Quellstand
    des Pi; die Mac-App kennt ihren Commit außerdem aus der Info.plist, der Pi aus ``COMMIT`` neben dem Programm.

    Eine unvollständige Windows-Installation hat keinen Stand (``""``): Dann baut das Geräte-Update den Stand des Pi
    neu, statt die halb ausgetauschten Dateien für den neuen Stand zu halten."""
    if windows_install_incomplete(executable):
        return ""
    first = (_read(STAND_FILE).split() or [""])[0]
    if re.fullmatch(r"[0-9a-f]{7,40}", first):
        return first
    bundle = mac_bundle(executable)
    if bundle:
        with contextlib.suppress(OSError, ValueError, plistlib.InvalidFileException):
            with open(bundle / "Contents" / "Info.plist", "rb") as handle:
                commit = str(plistlib.load(handle).get("AegisCommit") or "")
                if re.fullmatch(r"[0-9a-f]{7,40}", commit):
                    return commit
    commit = _read(APP_DIR / "COMMIT")
    return commit[:40] if re.fullmatch(r"[0-9a-f]{7,40}", commit) else ""


def own_stand_time(executable: str | None = None) -> float | None:
    """Wann der eigene Stand entstand (Commit-Zeit aus ``aegis/STAND``) – um „neuer als der Pi“ zu erkennen."""
    if windows_install_incomplete(executable):
        return None
    parts = _read(STAND_FILE).split()
    if len(parts) > 1 and re.fullmatch(r"\d+(\.\d+)?", parts[1]):
        return float(parts[1])
    return None


def own_build() -> bool:
    """Built from a checkout with changes of its own? Then no update replaces it without being asked."""
    return OWN_BUILD in _read(STAND_FILE).split()[2:]


def missing_tools(kind: str | None) -> str:
    """What this device lacks to build itself, as a sentence – empty if everything is there. Only the Mac can be told
    apart beforehand; on Windows the build script fetches Inno Setup itself."""
    if kind != "mac" or sys.platform != "darwin":
        return ""
    try:
        path = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=20)
        # Without the tools /usr/bin/swiftc is only a stub that opens a dialog – so never just call it
        if path.returncode == 0 and subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], capture_output=True,
                                                   timeout=60).returncode == 0:
            return ""
    except (OSError, subprocess.SubprocessError):
        return ""  # cannot tell: let the build find out
    return ("Zum Bauen fehlen die Xcode Command Line Tools von Apple (kostenlos). „Noch einmal versuchen“ öffnet die "
            "Installation.")


def install_tools() -> None:
    """Opens Apple's own installation dialog; the user confirms it there."""
    if sys.platform == "darwin":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["/usr/bin/xcode-select", "--install"], capture_output=True, timeout=30)


def same_stand(a: str | None, b: str | None) -> bool:
    """Gleicher Commit? Kurze und lange Schreibweise passen zueinander."""
    if not a or not b:
        return False
    n = min(len(a), len(b))
    return n >= 7 and a[:n] == b[:n]


def label(release: dict[str, Any] | None) -> str:
    if not release:
        return ""
    return f"Stand {release.get('stand') or (release.get('commit') or '')[:7]}"


# --- Gerät -------------------------------------------------------------------------------------------------------------
def platform_kind(core: "Core") -> str | None:
    """„mac“ oder „windows“ in der jeweiligen App – sonst (Pi, Entwicklung, Browser) gibt es hier nichts zu bauen."""
    if not core.config.desktop_token:
        return None
    if sys.platform == "darwin":
        return "mac"
    if os.name == "nt":
        return "windows"
    return None


def mac_bundle(executable: str | None = None) -> Path | None:
    """Pfad der laufenden Ægis.app (das eingebettete Python liegt darin)."""
    for parent in Path(executable or sys.executable).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def windows_app_dir(executable: str | None = None) -> Path | None:
    """Installationsordner der Windows-App ({app}\\python\\pythonw.exe)."""
    path = Path(executable or sys.executable).resolve()
    base = path.parent.parent
    return base if path.parent.name.lower() == "python" else None


def windows_install_incomplete(executable: str | None = None) -> bool:
    """Windows: Ist die Installation unvollständig – Installer abgebrochen oder noch dabei? Der Installer schreibt
    ``{app}\\INSTALLIERT``: „laeuft“ vor dem Kopieren, am Ende den Stand aus ``aegis/STAND`` (oder „fertig“, wenn der
    Quellstand keinen hat). Ohne die Datei (Installer vor 0.71.1, Entwicklung, Mac, Pi) gilt sie als vollständig."""
    app_dir = windows_app_dir(executable)
    if not app_dir:
        return False
    first = (_read(app_dir / INSTALLED_FILE).split() or [""])[0]
    if not first or first == "fertig":
        return False
    if not re.fullmatch(r"[0-9a-f]{7,40}", first):
        return True  # „laeuft“ – der Installer kam nicht bis zum Ende
    return not same_stand(first, (_read(STAND_FILE).split() or [""])[0])


def _spawn_detached(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> int:
    """Startet ein Skript, das unabhängig von Ægis weiterläuft (auch wenn die App beendet wird).

    Unter Windows bekommt PowerShell eine eigene, unsichtbare Konsole (CREATE_NO_WINDOW). Früher lief es mit
    DETACHED_PROCESS ganz ohne Konsole – auf einem neuen PC lief das Bauskript so gar nicht erst an (kein Protokoll,
    kein Prozess, Status blieb „baut“)."""
    kwargs: dict[str, Any] = {"cwd": str(cwd), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                              "stderr": subprocess.DEVNULL, "env": {**os.environ, **(env or {})}, "close_fds": True}
    if os.name == "nt":
        flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(args, creationflags=flags | 0x01000000, **kwargs).pid  # + BREAKAWAY_FROM_JOB
        except OSError:
            return subprocess.Popen(args, creationflags=flags, **kwargs).pid
    return subprocess.Popen(args, start_new_session=True, **kwargs).pid


def _pid_alive(pid: int) -> bool:
    """Läuft der Prozess noch? Im Zweifel „ja“ – ein Bau soll nie fälschlich als abgebrochen gelten."""
    if not pid or pid <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return ctypes.get_last_error() == 5  # Zugriff verweigert: es gibt ihn, er gehört nur jemand anderem
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        with contextlib.suppress(ChildProcessError):
            done, _ = os.waitpid(int(pid), os.WNOHANG)  # eigenes Kind: beendet heißt auch abholen (kein Zombie)
            return done != int(pid)
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:  # noqa: BLE001
        return True
    return True


def _powershell() -> str:
    """Windows PowerShell mit vollem Pfad – nicht darauf verlassen, dass PATH in der App stimmt."""
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    path = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(path) if os.name == "nt" and path.is_file() else "powershell.exe"


_task_cache: dict[str, tuple[float, bool]] = {}


def _task_exists(name: str) -> bool:
    """Gibt es die geplante Aufgabe (Windows)? Zehn Minuten zwischengespeichert – die Oberfläche fragt oft."""
    if os.name != "nt":
        return False
    cached = _task_cache.get(name)
    if cached and time.time() - cached[0] < 600:
        return cached[1]
    try:
        found = subprocess.run(["schtasks.exe", "/Query", "/TN", name], capture_output=True, timeout=20,
                               creationflags=0x08000000).returncode == 0
    except (OSError, subprocess.SubprocessError):
        found = False
    _task_cache[name] = (time.time(), found)
    return found


def check_task_script(pythonw: Path) -> str:
    """PowerShell, das die Aufgabe „\\Aegis\\Updates pruefen“ anlegt: alle zwei Stunden, verpasste Läufe werden nach dem
    Einschalten nachgeholt, ohne Zeitlimit (wird Ægis währenddessen geöffnet, ist es die normale App). Läuft mit den
    Rechten des Benutzers – dafür braucht es keine Administratorrechte."""
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$action = New-ScheduledTaskAction -Execute {_ps_quote(pythonw)} "
        "-Argument '-I -m aegis.windows_app --update-lauf' "
        f"-WorkingDirectory {_ps_quote(pythonw.parent.parent)}\n"
        "$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(30) "
        "-RepetitionInterval (New-TimeSpan -Hours 2) -RepetitionDuration (New-TimeSpan -Days 3650)\n"
        "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew\n"
        "Register-ScheduledTask -TaskPath '\\Aegis\\' -TaskName 'Updates pruefen' -Action $action -Trigger $trigger "
        "-Settings $settings -Description 'Ægis: auch bei geschlossener App nach Updates sehen' -Force | Out-Null\n")


def ensure_check_task(executable: str | None = None) -> bool:
    """Windows: Aufgabe „Updates prüfen“ anlegen, falls sie fehlt (bei jedem Start – wer sie löscht, bekommt sie
    zurück). Ohne sie gäbe es Updates nur, solange Ægis offen ist."""
    if os.name != "nt":
        return False
    app_dir = windows_app_dir(executable)
    if not app_dir:
        return False
    pythonw = app_dir / "python" / "pythonw.exe"
    _task_cache.pop(CHECK_TASK, None)
    if _task_exists(CHECK_TASK):
        return True
    try:
        result = subprocess.run([_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                 "-Command", check_task_script(pythonw)], capture_output=True, text=True, timeout=60,
                                creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Geräte-Update: Aufgabe „Updates prüfen“ ließ sich nicht anlegen: %s", exc)
        return False
    _task_cache.pop(CHECK_TASK, None)
    if result.returncode != 0:
        log.warning("Geräte-Update: Aufgabe „Updates prüfen“ ließ sich nicht anlegen: %s",
                    (result.stderr or result.stdout).strip()[-300:])
        return False
    log.info("Geräte-Update: Aufgabe „Updates prüfen“ angelegt (alle zwei Stunden, auch bei geschlossener App)")
    return True


def update_settled(core: "Core") -> bool:
    """Für „--update-lauf“: Ist für das Geräte-Update gerade nichts mehr zu tun (dann darf Ægis wieder enden)?"""
    worker = _updaters.get(id(core))
    if worker is None or not worker.kind:
        return True
    data = worker.state
    state = data.get("zustand")
    if state in ("laedt", "baut", "tauscht"):
        return False
    if state == "bereit" and worker.mode() == "automatisch":
        return False
    return bool(data.get("geprueft_am"))


def _ps_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _sh_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "'\\''") + "'"


class DeviceUpdater:
    """Zustand liegt gerätelokal in ``$DATA/geraete-update`` (wird nicht abgeglichen – jedes Gerät baut für sich)."""

    def __init__(self, core: "Core", kind: str | None = None, spawn: Callable[..., int] | None = None,
                 busy: Callable[[], list[str]] | None = None, executable: str | None = None,
                 stand: Callable[[], tuple[str, float | None]] | None = None,
                 alive: Callable[[int], bool] | None = None, window_open: Callable[[], bool] | None = None,
                 tasks: Callable[[str], bool] | None = None, incomplete: Callable[[], bool] | None = None,
                 own: Callable[[], bool] | None = None, tools: Callable[[], str] | None = None):
        self.core = core
        # Windows: War beim Austausch ein Fenster offen, kommt Ægis mit Fenster zurück, sonst unsichtbar
        self.window_open = window_open or (lambda: True)
        self.tasks = tasks or _task_exists
        self.alive = alive or _pid_alive
        self.kind = kind if kind is not None else platform_kind(core)
        self.spawn = spawn or _spawn_detached
        self.busy = busy or (lambda: [])
        self.executable = executable
        self.stand = stand or (lambda: (own_stand(self.executable), own_stand_time(self.executable)))
        self.incomplete = incomplete or (lambda: windows_install_incomplete(self.executable))
        self.own = own or own_build
        self.tools = tools or (lambda: missing_tools(self.kind))
        self.base = core.config.data_dir / FOLDER

    # --- Dateien ---------------------------------------------------------------------------------------------------
    def _read(self, name: str) -> dict[str, Any]:
        try:
            data = json.loads((self.base / name).read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, name: str, data: dict[str, Any]) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        tmp = self.base / f".{name}.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.base / name)

    @property
    def state(self) -> dict[str, Any]:
        return self._read(STATUS_FILE)

    def _save(self, **changes: Any) -> dict[str, Any]:
        data = self.state
        data.update(changes)
        data["geaendert_am"] = time.time()
        self._write(STATUS_FILE, data)
        return data

    def _history(self, data: dict[str, Any], art: str, text: str) -> None:
        items = data.setdefault("verlauf", [])
        items.insert(0, {"am": time.time(), "art": art, "text": text})
        del items[_HISTORY:]

    def mode(self) -> str:
        mode = self._read(SETTINGS_FILE).get("modus")
        return mode if mode in MODES else "automatisch"

    def set_mode(self, mode: str) -> dict[str, Any]:
        if mode not in MODES:
            raise DeviceUpdateError("Modus „automatisch“ oder „von_hand“.")
        self._write(SETTINGS_FILE, {"modus": mode})
        return self.status()

    def device_name(self) -> str:
        return {"mac": "diesem Mac", "windows": "diesem PC"}.get(self.kind or "", "diesem Gerät")

    # --- Stand -----------------------------------------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        data = self.state
        out = {
            "zustaendig": bool(self.kind),
            "geraet": self.kind or "",
            "version_hier": __version__,
            "modus": self.mode(),
            "zustand": data.get("zustand") or ("aktuell" if self.kind else "nicht_zustaendig"),
            "meldung": data.get("meldung") or "",
            "freigabe": data.get("freigabe"),
            "ziel": data.get("ziel"),
            "stand_hier": self.stand()[0] if self.kind else "",
            "geprueft_am": data.get("geprueft_am"),
            "fehlgeschlagen": data.get("fehlgeschlagen"),
            "naechster_versuch": self._retry_at(data.get("fehlgeschlagen")) if data.get("zustand") == "fehler" else None,
            "verlauf": data.get("verlauf", []),
            "gekoppelt": self.core.sync.is_client(),
            "quelle": data.get("quelle") or ("pi" if self.core.sync.is_client() else "github"),
        }
        if self.kind == "windows":
            out["ohne_nachfrage"] = self.tasks(INSTALL_TASK)
            out["auch_geschlossen"] = self.tasks(CHECK_TASK)
        if not self.kind:
            out["meldung"] = ("Hier wird nichts gebaut: Der Pi holt sich den neuesten Stand selbst, Mac und PC holen "
                              "ihn beim Pi ab (ohne Pi bei GitHub) und bauen sich daraus selbst.")
        elif out["zustand"] == "nicht_gekoppelt":  # left behind by a version before 0.157.0
            out["zustand"], out["meldung"] = "unbekannt", ""
        return out

    def _ask_github(self, fresh: bool = False) -> dict[str, Any]:
        """The newest state on GitHub, remembered for a while (the interface asks every two minutes)."""
        known = self._read(GITHUB_FILE)
        age = time.time() - float(known.get("am") or 0)
        if 0 <= age < (DIRECT_AGAIN if fresh else DIRECT_EVERY):
            if known.get("fehler"):
                raise github_stand.GithubError(known["fehler"], hidden=bool(known.get("verborgen")))
            if known.get("freigabe"):
                return known["freigabe"]
        try:
            release = github_stand.latest()
        except github_stand.GithubError as exc:
            self._write(GITHUB_FILE, {"am": time.time(), "fehler": str(exc), "verborgen": exc.hidden})
            raise
        self._write(GITHUB_FILE, {"am": time.time(), "freigabe": release})
        return release

    def _offer(self, fresh: bool) -> tuple[dict[str, Any] | None, str, str]:
        """What there is to install: (state, "pi" or "github", problem). The server comes first; GitHub steps in if
        there is no server or it hands out no source."""
        paired = self.core.sync.is_client()
        if paired:
            from .sync import SyncError

            try:
                info = self.core.sync.remote("GET", "/api/sync/freigabe")
            except SyncError as exc:
                return None, "pi", f"Pi nicht erreichbar: {exc}"
            release = info.get("freigabe") if isinstance(info, dict) else None
            if release:
                return release, "pi", ""
        try:
            return self._ask_github(fresh), "github", ""
        except github_stand.GithubError as exc:
            if paired:
                return None, "pi", ""  # as before: the server simply has nothing to offer yet
            return None, "github", f"{exc} Ægis sieht später von selbst noch einmal nach."

    def check(self, fresh: bool = False) -> dict[str, Any]:
        """Beim Pi – ohne Pi bei GitHub – nachsehen, ob es einen anderen Stand gibt. ``fresh``: jemand wartet darauf."""
        if not self.kind:
            return self.status()
        self._recover_interrupted_load()
        release, source, problem = self._offer(fresh)
        data = self.state
        busy_states = ("laedt", "baut", "bereit", "tauscht")
        if data.get("zustand") in busy_states:
            # „quelle“ belongs to the state being built and stays as it is
            self._save(geprueft_am=time.time(), freigabe=release or data.get("freigabe"))
            return self.status()
        if problem:
            changes: dict[str, Any] = {"geprueft_am": time.time(), "meldung": problem, "quelle": source}
            if source == "github" and (data.get("zustand") or "nicht_gekoppelt") in ("nicht_gekoppelt", "aktuell"):
                changes["zustand"] = "unbekannt"  # never claim to be up to date without having been able to look
            self._save(**changes)
            return self.status()
        failed = data.get("fehlgeschlagen") or {}
        here, here_time = self.stand()
        newer_here = bool(release and here_time and release.get("zeit") and float(release["zeit"]) < here_time)
        seen = {"freigabe": release, "geprueft_am": time.time(), "stand_hier": here, "quelle": source}
        direct = source == "github"
        if not release or same_stand(release.get("commit"), here):
            if not release:
                text = "Der Pi stellt noch keinen Stand bereit (er braucht dafür ein Update)."
            elif direct:
                text = f"Ægis läuft auf {self.device_name()} mit dem neuesten Stand."
            else:
                text = f"Ægis läuft auf {self.device_name()} mit demselben Stand wie der Pi."
            if direct and failed:
                seen["fehlgeschlagen"] = None  # up to date by other means: the next failure is a new one
            self._save(zustand="aktuell", meldung=text, **seen)
        elif newer_here:
            self._save(zustand="aktuell", meldung=(
                f"Ægis läuft auf {self.device_name()} schon mit einem neueren Stand als auf GitHub ({label(release)})."
                if direct else
                f"Ægis läuft auf {self.device_name()} schon mit einem neueren Stand als der Pi "
                f"({label(release)}). Sobald der Pi nachzieht, geht es von dort weiter."), **seen)
        elif same_stand(failed.get("commit"), release.get("commit")) and not self._retry_ready(failed):
            self._save(zustand="fehler", **seen)
        elif same_stand(failed.get("commit"), release.get("commit")):
            tries = int(failed.get("versuche") or 1)
            self._save(zustand="verfuegbar",
                       meldung=f"Ægis versucht {label(release)} noch einmal (Versuch {tries + 1}) – zuletzt: "
                               f"{str(failed.get('fehler') or 'Fehler')[:160]}", **seen)
        elif self.repair_needed():
            self._save(zustand="verfuegbar",
                       meldung=f"Ægis ist auf {self.device_name()} nur teilweise installiert (ein Update brach "
                               f"mittendrin ab) und installiert {label(release)} von selbst neu.", **seen)
        elif direct:
            until = self._held_until(release)
            if self.own():
                text = (f"Auf GitHub gibt es einen neueren Stand ({label(release)}). Diese App wurde aus einem eigenen, "
                        "geänderten Quellstand gebaut. Damit die Änderungen nicht verloren gehen, wird sie nur auf "
                        "Knopfdruck ersetzt.")
            elif until and self._automatic():
                text = (f"Auf GitHub gibt es einen neueren Stand ({label(release)}). Von selbst baut sich Ægis auf "
                        f"{self.device_name()} daraus ab {time.strftime('%d.%m., %H:%M', time.localtime(until))} Uhr.")
            else:
                text = (f"Auf GitHub gibt es einen neueren Stand ({label(release)}). Ægis kann sich auf "
                        f"{self.device_name()} daraus selbst bauen.")
            self._save(zustand="verfuegbar", meldung=text, **seen)
        else:
            self._save(zustand="verfuegbar",
                       meldung=f"Der Pi hat einen neueren Stand ({label(release)}). Ægis kann sich auf "
                               f"{self.device_name()} daraus selbst bauen.", **seen)
        return self.status()

    def _held_until(self, release: dict[str, Any]) -> float | None:
        """Directly from GitHub: until when the device waits before it updates by itself, None = no longer."""
        if self.repair_needed():
            return None
        data = self.state
        times = [float(release.get("zeit") or 0) + DIRECT_SETTLE]
        if data.get("zuletzt_aktualisiert"):
            times.append(float(data["zuletzt_aktualisiert"]) + DIRECT_PAUSE)
        times.append(self._retry_at(data.get("fehlgeschlagen")) or 0)
        until = max(times)
        return until if until > time.time() else None

    def _may_start(self) -> bool:
        """May the device start building without being asked?"""
        if not self._automatic():
            return False
        data = self.state
        if data.get("quelle") != "github":
            return True
        return self.repair_needed() or not (self.own() or self._held_until(data.get("freigabe") or {}))

    def _recover_interrupted_load(self) -> None:
        """„laedt“ gilt nur, solange dieser Prozess wirklich lädt. Wurde Ægis mitten im Laden beendet (oder hing das
        Laden), stand der Zustand bis 0.64.0 für immer auf „laedt“ – kein Neustart und kein „Jetzt aktualisieren“ kam
        da heraus, und jede neue Freigabe des Pi wurde übergangen. Jetzt wird so ein Laden verworfen und neu versucht."""
        data = self.state
        if data.get("zustand") != "laedt":
            return
        started = float(data.get("gestartet_am") or 0)
        mine = data.get("lade_pid") == os.getpid()
        if mine and time.time() - started < LOAD_DEADLINE + 900:
            return  # lädt gerade, in diesem Prozess
        target = data.get("ziel") or data.get("freigabe") or {}
        name = label(target) or "den neuen Stand"
        data["zustand"] = "verfuegbar"
        data["meldung"] = f"Das Laden von {name} wurde unterbrochen – Ægis versucht es noch einmal."
        for key in ("pid", "lade_pid", "produkt", "ziel", "arbeitsordner", "bau_seit"):
            data.pop(key, None)
        self._history(data, "fehler", f"Laden von {name} unterbrochen, wird neu versucht")
        data["geaendert_am"] = time.time()
        self._write(STATUS_FILE, data)
        self._cleanup(keep=None)
        log.warning("Geräte-Update: Laden von %s war unterbrochen (seit %s) – wird neu versucht", name,
                    time.strftime("%Y-%m-%d %H:%M", time.localtime(started)) if started else "?")

    def refresh(self, fresh: bool = False) -> dict[str, Any]:
        """Für die Oberfläche: ein fertiger Bau zeigt sich sofort, dann der Stand beim Pi oder auf GitHub."""
        if self.state.get("zustand") == "baut":
            self.poll_build()
        return self.check(fresh)

    # --- Laden und bauen -------------------------------------------------------------------------------------------
    def start(self, requested: bool = False) -> dict[str, Any]:
        """Quellstand laden, prüfen, entpacken und den Bau im Hintergrund starten."""
        if not self.kind:
            raise DeviceUpdateError("Auf diesem Gerät wird nichts gebaut – das machen Mac und PC selbst.", 409)
        self.check(fresh=requested)
        data = self.state
        if data.get("zustand") in ("laedt", "baut", "tauscht"):
            return self.status()
        if data.get("zustand") == "bereit":
            return self.install_if_idle(requested=requested)
        release = data.get("freigabe")
        if requested and data.get("zustand") == "fehler" and release and \
                not same_stand(release.get("commit"), self.stand()[0]):
            data["zustand"] = "verfuegbar"  # „Jetzt aktualisieren“ nach einem Fehlschlag: noch einmal versuchen
        if data.get("zustand") != "verfuegbar" or not release:
            if requested:
                raise DeviceUpdateError(data.get("meldung") or "Es gibt keinen neueren Stand.", 409)
            return self.status()
        failed = data.get("fehlgeschlagen") or {}
        if same_stand(failed.get("commit"), release.get("commit")) and not requested and not self._retry_ready(failed):
            return self.status()
        direct = data.get("quelle") == "github"
        name = label(release)
        lacking = self.tools()
        if lacking:
            if requested:
                install_tools()
            return self._fail(release, lacking)
        version = release.get("version") or __version__
        work = self.base / f"stand-{release.get('stand') or release['commit'][:7]}"
        shutil.rmtree(work, ignore_errors=True)
        if work.exists():  # Reste eines alten Baus sind gesperrt (Windows, Virenscanner): neuer Ordner statt Absturz
            work = work.with_name(f"{work.name}-{int(time.time())}")
        work.mkdir(parents=True, exist_ok=True)
        # „ziel“ ist der Stand, der jetzt gebaut wird. „freigabe“ zeigt weiter, was der Pi gerade anbietet, und kann
        # sich während des Baus ändern – Bau, Austausch und Fehlschlag beziehen sich immer auf „ziel“.
        self._save(zustand="laedt", meldung=f"{name} wird von GitHub geladen …" if direct else f"{name} wird vom Pi geladen …",
                   gestartet_am=time.time(),
                   ziel=dict(release), lade_pid=os.getpid())
        try:
            archive = work / "quellstand.tar.gz"
            src = work / "src"
            if direct:
                github_stand.download(release["commit"], archive, MAX_ARCHIVE, LOAD_DEADLINE)
                version = github_stand.unpack(archive, src, release, _safe_extract)
            else:
                digest = self.core.sync.download("/api/sync/freigabe/quellstand", archive, MAX_ARCHIVE,
                                                 deadline=LOAD_DEADLINE)
                if digest != release.get("sha256"):
                    raise DeviceUpdateError("Die Prüfsumme des Quellstands stimmt nicht – nichts wurde verändert.")
                _safe_extract(archive, src)
            archive.unlink(missing_ok=True)
            script = self._build_script(version, src, work)
        except Exception as exc:  # noqa: BLE001 – jeder Fehler endet als Meldung, die App bleibt unverändert
            reason = str(exc) if isinstance(exc, (DeviceUpdateError, github_stand.GithubError)) else f"{type(exc).__name__}: {exc}"
            return self._fail(release, f"Laden gescheitert: {reason}")
        try:
            pid = self.spawn(script["args"], work, script.get("env"))
        except OSError as exc:
            return self._fail(release, f"Bau ließ sich nicht starten: {exc}")
        state = self._save(zustand="baut", pid=pid, arbeitsordner=str(work), bau_seit=time.time(), lade_pid=None,
                           meldung=f"{name} wird auf {self.device_name()} gebaut. Ægis läuft so lange normal weiter.")
        self._history(state, "baut", f"Bau von {name} gestartet")
        self._write(STATUS_FILE, state)
        return self.status()

    def _build_script(self, version: str, src: Path, work: Path) -> dict[str, Any]:
        log_file, exit_file = work / "bau.log", work / "bau.exit"
        if self.kind == "mac":
            script = src / "desktop" / "macos" / "build.sh"
            if not script.is_file():
                raise DeviceUpdateError("Im Quellstand fehlt desktop/macos/build.sh.")
            runner = work / "bauen.sh"
            runner.write_text(
                "#!/bin/bash\n"
                "# Von Ægis angelegt: baut die neue Mac-App, ohne die laufende anzufassen\n"
                f"cd {_sh_quote(src)} || exit 1\n"
                f"export AEGIS_VERSION={_sh_quote(version)} AEGIS_MAC_OUT={_sh_quote(work / 'dist')} "
                f"AEGIS_MAC_CACHE={_sh_quote(self.base / 'cache-mac')}\n"
                "export PATH=\"/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin:$PATH\"\n"
                f"/bin/bash desktop/macos/build.sh > {_sh_quote(log_file)} 2>&1\n"
                f"echo $? > {_sh_quote(exit_file)}\n", encoding="utf-8")
            runner.chmod(0o700)
            return {"args": ["/bin/bash", str(runner)]}
        if self.kind == "windows":
            script = src / "desktop" / "windows" / "build-app.ps1"
            if not script.is_file():
                raise DeviceUpdateError("Im Quellstand fehlt desktop\\windows\\build-app.ps1.")
            runner = work / "bauen.ps1"
            log_q, exit_q = _ps_quote(log_file), _ps_quote(exit_file)
            # build-app.ps1 läuft in einer eigenen PowerShell (eigener Prozess), nicht per „& build-app.ps1 *>> log“ in
            # dieser Sitzung: Windows PowerShell 5.1 macht aus jeder Zeile, die Python oder pip auf stderr schreibt,
            # einen Fehler, und mit $ErrorActionPreference = 'Stop' in build-app.ps1 brach der Bau dann ab – etwa an der
            # erwarteten Warnung „Falscher Kopplungscode …“ im Selbsttest des KI-Rechners. Über Erfolg entscheidet
            # allein der Exit-Code. Die erste Zeile im Protokoll zeigt, dass das Skript überhaupt angelaufen ist.
            runner.write_text(
                "\ufeff# Von Ægis angelegt: baut den neuen Installer, ohne die laufende App anzufassen\n"
                "$ErrorActionPreference = 'Continue'\n"
                "$code = 1\n"
                "try {\n"
                f"  Set-Content -Path {log_q} -Value \"Bau gestartet $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')\" "
                "-Encoding UTF8\n"
                "  try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $env:PYTHONIOENCODING = 'utf-8' } "
                "catch { }\n"
                f"  $env:AEGIS_WIN_CACHE = {_ps_quote(self.base / 'cache-windows')}\n"
                "  $shell = [System.Diagnostics.Process]::GetCurrentProcess().MainModule.FileName\n"
                f"  & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File {_ps_quote(script)} "
                f"-Version {_ps_quote(version)} 2>&1 |\n"
                f"    ForEach-Object {{ \"$_\" }} | Out-File -FilePath {log_q} -Append -Encoding UTF8\n"
                "  $code = $LASTEXITCODE\n"
                "} catch {\n"
                f"  \"FEHLER: $_\" | Out-File -FilePath {log_q} -Append -Encoding UTF8\n"
                "  $code = 1\n"
                "}\n"
                "if ($null -eq $code) { $code = 1 }\n"
                f"Set-Content -Path {exit_q} -Value $code -Encoding ASCII\n", encoding="utf-8")
            return {"args": [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             "-WindowStyle", "Hidden", "-File", str(runner)]}
        raise DeviceUpdateError("Unbekanntes Gerät.", 409)

    def repair_needed(self) -> bool:
        """Unvollständige Installation (abgebrochener Installer): wird repariert wie im Modus „automatisch“ – „von
        Hand“ heißt „Updates erst auf Knopfdruck“, nicht „halb installiert stehen lassen“."""
        try:
            return bool(self.kind == "windows" and self.incomplete())
        except Exception:  # noqa: BLE001
            return False

    def _automatic(self) -> bool:
        return self.mode() == "automatisch" or self.repair_needed()

    def _retry_at(self, failed: dict[str, Any] | None) -> float | None:
        """Wann ein gescheiterter Stand von selbst noch einmal versucht wird (nur im automatischen Modus)."""
        if not failed or not self._automatic():
            return None
        tries = max(1, int(failed.get("versuche") or 1))
        return float(failed.get("am") or 0) + RETRY_STEPS[min(tries, len(RETRY_STEPS)) - 1]

    def _retry_ready(self, failed: dict[str, Any] | None) -> bool:
        due = self._retry_at(failed)
        return due is not None and time.time() >= due

    def _fail(self, release: dict[str, Any] | None, reason: str) -> dict[str, Any]:
        release = release or {}
        name = label(release) or "den neuen Stand"
        state = self.state
        before = state.get("fehlgeschlagen") or {}
        # Without a server a failure counts across commits: main moves often, and the cause is usually this device
        again_same = same_stand(before.get("commit"), release.get("commit")) or \
            (state.get("quelle") == "github" and bool(before))
        tries = int(before.get("versuche") or 1) + 1 if again_same else 1
        failed = {"commit": release.get("commit", ""), "stand": release.get("stand", ""),
                  "version": release.get("version", ""), "fehler": reason[:400], "am": time.time(), "versuche": tries}
        due = self._retry_at(failed)
        again = (f"Neuer Versuch um {time.strftime('%H:%M', time.localtime(due))}." if due else
                 "„Noch einmal versuchen“ startet ihn neu.")
        state.update(zustand="fehler", fehlgeschlagen=failed,
                     meldung=f"Update auf {name} gescheitert: {reason} Ægis läuft unverändert weiter. {again}")
        for key in ("pid", "lade_pid", "tausch_seit"):
            state.pop(key, None)
        self._history(state, "fehler", f"{name}: {reason[:160]}" + (f" (Versuch {tries})" if tries > 1 else ""))
        self._write(STATUS_FILE, state)
        # Nur der erste Fehlschlag eines Stands wird gemeldet – die Wiederholungen laufen still (sonst käme in Telegram
        # alle paar Stunden dieselbe Nachricht); gelingt ein Versuch, kommt die Erfolgsmeldung
        if tries == 1:
            self._announce(f"Update von Ægis auf {self.device_name()} auf {name} gescheitert: {reason} Es läuft weiter "
                           f"der bisherige Stand.{' Ægis versucht es von selbst noch einmal.' if due else ''}",
                           urgent=True)
        return self.status()

    # --- Bau fertig? -----------------------------------------------------------------------------------------------
    def _target(self, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Der Stand, der gerade gebaut, bereitgelegt oder eingetauscht wird.

        Ältere Zustandsdateien kennen „ziel“ noch nicht – dann steht der Stand im gebauten Quellstand
        (``src/aegis/STAND``) oder im Namen des Arbeitsordners. „freigabe“ taugt dafür nicht: ``check()`` setzt sie auf
        das, was der Pi gerade anbietet, und das kann längst ein neuerer Stand sein."""
        data = self.state if data is None else data
        target = data.get("ziel")
        if isinstance(target, dict) and target.get("commit"):
            return target
        work = Path(data.get("arbeitsordner") or "")
        if data.get("arbeitsordner"):
            with contextlib.suppress(OSError, ValueError, IndexError):
                commit, when = (work / "src" / "aegis" / "STAND").read_text(encoding="utf-8").split()[:2]
                return {"commit": commit, "stand": commit[:7], "zeit": float(when),
                        "version": (data.get("freigabe") or {}).get("version", "")}
            if work.name.startswith("stand-") and len(work.name) >= 13:
                return {"commit": work.name[6:], "stand": work.name[6:]}
        return {}

    def _installed_meanwhile(self) -> dict[str, Any] | None:
        """Läuft Ægis schon mit dem Stand, der gerade gebaut oder eingetauscht wird – oder sogar mit einem neueren (z. B.
        von Hand gebaut und installiert, ohne dass ``bau.exit`` oder ein Tauschergebnis entstand)? Dann ist für diesen
        Bau nichts mehr zu tun. Ein älteres Setup wird nie installiert – das wäre ein Rückbau."""
        data = self.state
        if data.get("zustand") not in ("laedt", "baut", "bereit", "tauscht"):
            return None
        target = self._target(data)
        if not target.get("commit"):
            return None
        here, here_time = self.stand()
        name = label(target) or "den neuen Stand"
        if same_stand(target["commit"], here):
            meldung, history = f"Ægis läuft auf {self.device_name()} schon mit {name}.", f"{name} ist installiert"
        elif here_time and target.get("zeit") and float(here_time) >= float(target["zeit"]):
            meldung = (f"Ægis läuft auf {self.device_name()} schon mit einem neueren Stand als {name} – der ältere "
                       "Bau wird verworfen und nicht installiert.")
            history = f"{name} verworfen, hier läuft schon ein neuerer Stand"
        else:
            return None
        data.update(zustand="aktuell", meldung=meldung)
        for key in ("pid", "produkt", "ziel"):
            data.pop(key, None)
        if same_stand((data.get("fehlgeschlagen") or {}).get("commit"), target["commit"]):
            data.pop("fehlgeschlagen", None)
        self._history(data, "aktualisiert", history)
        self._write(STATUS_FILE, data)
        (self.base / RESULT_FILE).unlink(missing_ok=True)
        self._cleanup(keep=None)
        if not same_stand(target["commit"], here):
            return self.check()  # bietet der Pi etwas noch Neueres an, geht es von dort weiter
        return self.status()

    def poll_build(self) -> dict[str, Any]:
        data = self.state
        if data.get("zustand") != "baut":
            return self.status()
        done = self._installed_meanwhile()
        if done:
            return done
        work = Path(data.get("arbeitsordner") or "")
        release = self._target(data)
        name = label(release)
        exit_file = work / "bau.exit"
        log_file = work / "bau.log"
        if not exit_file.exists():
            now = time.time()
            since = float(data.get("bau_seit") or data.get("gestartet_am") or now)
            pid = int(data.get("pid") or 0)
            if pid and not self.alive(pid) and not exit_file.exists():
                if not log_file.exists():
                    return self._fail(release, "Das Bauskript ist gar nicht erst angelaufen (kein Protokoll). "
                                               "„Noch einmal versuchen“ startet ihn neu.")
                return self._fail(release, f"Der Bau wurde unterbrochen, bevor er fertig war. Protokoll: {log_file}")
            if not log_file.exists() and now - since > 600:
                return self._fail(release, "Das Bauskript ist nach zehn Minuten noch nicht angelaufen (kein "
                                           "Protokoll). „Noch einmal versuchen“ startet ihn neu.")
            if now - float(data.get("gestartet_am") or now) > 3 * 3600:
                return self._fail(release, "Der Bau dauert länger als drei Stunden.")
            return self.status()
        code = exit_file.read_text(encoding="utf-8-sig").strip()
        if code != "0":
            tail = ""
            with contextlib.suppress(OSError):
                lines = [line.strip() for line in log_file.read_text(encoding="utf-8-sig", errors="replace")
                         .splitlines() if line.strip()]
                errors = [line for line in lines if line.startswith(("ERROR:", "FEHLER:"))]
                tail = (errors or lines or [""])[-1][:200]
            return self._fail(release, f"Bau endete mit Fehler{f' ({tail})' if tail else ''}. Protokoll: "
                                       f"{work / 'bau.log'}")
        product = self._product(work)
        if not product:
            return self._fail(release, "Der Bau ist fertig, aber die neue App fehlt.")
        state = self._save(zustand="bereit", produkt=str(product),
                           meldung=f"{name} ist gebaut. Ægis startet neu, sobald gerade nichts läuft.")
        self._history(state, "bereit", f"{name} ist gebaut")
        self._write(STATUS_FILE, state)
        return self.status()

    def _product(self, work: Path) -> Path | None:
        if self.kind == "mac":
            apps = sorted((work / "dist").glob("*.app"))
            return apps[0] if apps else None
        setups = sorted((work / "src" / "dist" / "windows").glob("Aegis-Setup-*.exe"))
        return setups[-1] if setups else None

    # --- Austauschen -----------------------------------------------------------------------------------------------
    def install_if_idle(self, requested: bool = False) -> dict[str, Any]:
        data = self.state
        if data.get("zustand") != "bereit":
            return self.status()
        if not self._automatic() and not requested:
            return self.status()
        done = self._installed_meanwhile()  # nie ein Setup installieren, das nicht neuer ist als das Laufende
        if done:
            return done
        reasons = self.busy()
        release = self._target(data)
        name = label(release)
        if reasons and not requested:
            self._save(meldung=f"{name} ist gebaut und wartet, bis Ægis fertig ist ({', '.join(reasons)}).")
            return self.status()
        product = Path(data.get("produkt") or "")
        work = Path(data.get("arbeitsordner") or self.base)
        if not data.get("produkt") or not product.exists():
            return self._fail(release, "Die gebaute App ist nicht mehr da – sie wird neu gebaut.")
        try:
            script = self._swap_script(release.get("commit", ""), product, work)
            (self.base / RESULT_FILE).unlink(missing_ok=True)
            self._save(zustand="tauscht", tausch_seit=time.time(),
                       meldung=f"Ægis wird auf {name} umgestellt und startet gleich neu …")
            self.spawn(script["args"], work, script.get("env"))
        except (OSError, DeviceUpdateError) as exc:
            return self._fail(release, f"Austausch ließ sich nicht starten: {exc}")
        return self.status()

    def _swap_script(self, commit: str, product: Path, work: Path) -> dict[str, Any]:
        result = self.base / RESULT_FILE
        log_file = work / "tausch.log"
        if self.kind == "mac":
            target = mac_bundle(self.executable)
            if not target:
                raise DeviceUpdateError("Die laufende Ægis.app wurde nicht gefunden.")
            bundle_id = "de.aegis.desktop"
            with contextlib.suppress(OSError, ValueError, plistlib.InvalidFileException):
                with open(target / "Contents" / "Info.plist", "rb") as handle:
                    bundle_id = plistlib.load(handle).get("CFBundleIdentifier") or bundle_id
            ok = json.dumps({"zustand": "getauscht", "commit": commit})
            back = json.dumps({"zustand": "fehler", "fehler": "Die neue App meldete sich nach dem Start nicht – Ægis "
                                                            "läuft wieder mit dem bisherigen Stand."})
            started = self.base / STARTED_FILE
            runner = work / "tauschen.sh"
            runner.write_text(
                "#!/bin/bash\n"
                "# Von Ægis angelegt: alte App beenden, neue an ihre Stelle, neu öffnen – und prüfen, ob sie läuft;\n"
                "# meldet sie sich nicht, kommt die bisherige Fassung (Ægis.app.alt) zurück\n"
                f"TARGET={_sh_quote(target)}; NEW={_sh_quote(product)}; RESULT={_sh_quote(result)}\n"
                f"STARTED={_sh_quote(started)}; COMMIT={_sh_quote(commit)}\n"
                f"exec >> {_sh_quote(log_file)} 2>&1\n"
                "sleep 2\n"
                "rm -f \"$STARTED\"\n"
                f"osascript -e 'tell application id \"{bundle_id}\" to quit' || true\n"
                "for i in $(seq 1 60); do pgrep -f \"$TARGET/Contents/MacOS/Aegis\" >/dev/null || break; sleep 1; done\n"
                "pkill -f \"$TARGET/Contents/MacOS/Aegis\" 2>/dev/null && sleep 3\n"
                "rm -rf \"$TARGET.alt\"\n"
                "if mv \"$TARGET\" \"$TARGET.alt\" && ditto \"$NEW\" \"$TARGET\"; then\n"
                f"  printf '%s' {_sh_quote(ok)} > \"$RESULT\"\n"
                "else\n"
                "  rm -rf \"$TARGET\"; mv \"$TARGET.alt\" \"$TARGET\"\n"
                "  printf '%s' '{\"zustand\": \"fehler\", \"fehler\": \"Die neue App ließ sich nicht an ihren Platz "
                "kopieren.\"}' > \"$RESULT\"\n"
                "  open \"$TARGET\"; exit 0\n"
                "fi\n"
                "open \"$TARGET\"\n"
                f"for i in $(seq 1 {START_WAIT}); do\n"
                "  grep -q \"${COMMIT:0:7}\" \"$STARTED\" 2>/dev/null && { echo \"Neue Fassung läuft\"; exit 0; }\n"
                "  sleep 1\n"
                "done\n"
                "echo \"Neue Fassung meldet sich nicht – zurück zur bisherigen\"\n"
                f"osascript -e 'tell application id \"{bundle_id}\" to quit' || true\n"
                "sleep 5\n"
                "pkill -f \"$TARGET/Contents/MacOS/Aegis\" 2>/dev/null && sleep 3\n"
                "if [ -d \"$TARGET.alt\" ]; then rm -rf \"$TARGET\" && mv \"$TARGET.alt\" \"$TARGET\"; fi\n"
                f"printf '%s' {_sh_quote(back)} > \"$RESULT\"\n"
                "open \"$TARGET\"\n", encoding="utf-8")
            runner.chmod(0o700)
            return {"args": ["/bin/bash", str(runner)]}
        if self.kind == "windows":
            app_dir = windows_app_dir(self.executable)
            if not app_dir:
                raise DeviceUpdateError("Der Installationsordner der Windows-App wurde nicht gefunden.")
            pythonw = app_dir / "python" / "pythonw.exe"
            ok = json.dumps({"zustand": "getauscht", "commit": commit})
            # Mit Fenster zurück, wenn eins offen war – sonst unsichtbar; „--update-lauf“ endet von selbst wieder
            start_args = "'-I','-m','aegis.windows_app'" + ("" if self.window_open() else ",'--update-lauf'")
            fallback = self.base / LAST_GOOD
            runner = work / "tauschen.ps1"
            q = _ps_quote
            runner.write_text(
                "\ufeff# Von Ægis angelegt: neuen Installer still ausführen, Ægis neu starten und prüfen, ob es läuft.\n"
                "# Ohne Nachfrage über die geplante Aufgabe des Installers, sonst einmal mit Administratorrechten.\n"
                "# Meldet sich die neue Fassung nicht, kommt der zuletzt erfolgreich installierte Stand zurück.\n"
                "$ErrorActionPreference = 'Continue'\n"
                f"$log = {q(log_file)}; $result = {q(result)}; $started = {q(self.base / STARTED_FILE)}\n"
                f"$base = {q(self.base)}; $commit = {q(commit[:7])}; $task = {q(INSTALL_TASK)}\n"
                f"$appdir = {q(app_dir)}; $setupLog = Join-Path $base {q(SETUP_LOG)}\n"
                "function Write-Log([string]$text) { \"$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $text\" | "
                "Out-File -FilePath $log -Append -Encoding UTF8 }\n"
                "function Set-Result([string]$json) { Set-Content -LiteralPath $result -Value $json -Encoding ASCII }\n"
                "# Alles beenden, was aus dem Programmordner läuft (App, KI-Rechner, ein Update-Lauf, ein gerade per Klick\n"
                "# gestartetes Ægis) – jede noch offene Datei dort lässt den Installer mittendrin abbrechen (Exit-Code 5)\n"
                "function Stop-App {\n"
                "  Get-Process | Where-Object { $_.Path -like ($appdir + '\\*') } | Stop-Process -Force "
                "-ErrorAction SilentlyContinue\n"
                "  Start-Sleep -Seconds 2\n"
                "}\n"
                "function Describe-Code([int]$c) {\n"
                "  switch ($c) {\n"
                "    -1 { 'Administratorrechte abgelehnt' }\n"
                "    -2 { 'die Aufgabe Update installieren lieferte kein Ergebnis' }\n"
                "    5 { 'der Installer brach mitten im Kopieren ab (Datei gesperrt?)' }\n"
                "    default { \"der Installer endete mit Code $c\" }\n"
                "  }\n"
                "}\n"
                "function Install-Setup([string]$setup) {\n"
                "  $request = Join-Path $base 'installieren.json'; $answer = Join-Path $base 'installieren-ergebnis.json'\n"
                "  Remove-Item -LiteralPath $answer -ErrorAction SilentlyContinue\n"
                "  $null = & schtasks.exe /Query /TN $task 2>&1\n"
                "  if ($LASTEXITCODE -eq 0) {\n"
                "    Set-Content -LiteralPath $request -Value (ConvertTo-Json @{ setup = $setup }) -Encoding UTF8\n"
                "    $null = & schtasks.exe /Run /TN $task 2>&1\n"
                "    if ($LASTEXITCODE -eq 0) {\n"
                "      Write-Log \"Installer ohne Nachfrage gestartet: $setup\"\n"
                "      for ($i = 0; $i -lt 1200; $i++) { if (Test-Path -LiteralPath $answer) { break }; Start-Sleep -Seconds 1 }\n"
                "      if (Test-Path -LiteralPath $answer) {\n"
                "        try { return [int]((Get-Content -LiteralPath $answer -Raw | ConvertFrom-Json).code) } catch { return -3 }\n"
                "      }\n"
                "      Write-Log 'Die Aufgabe lieferte nach 20 Minuten kein Ergebnis'; return -2\n"
                "    }\n"
                "    Write-Log \"Aufgabe ließ sich nicht starten ($LASTEXITCODE) – Rückfall auf die Nachfrage\"\n"
                "  }\n"
                "  try {\n"
                "    $p = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"
                "('/LOG=\"' + $setupLog + '\"') -Verb RunAs -Wait -PassThru\n"
                "    return $p.ExitCode\n"
                "  } catch { Write-Log \"Nachfrage: $_\"; return -1 }\n"
                "}\n"
                f"function Start-Aegis {{ Start-Process -FilePath {q(pythonw)} -ArgumentList {start_args} "
                f"-WorkingDirectory {q(app_dir)} }}\n"
                "Start-Sleep -Seconds 2\n"
                "Remove-Item -LiteralPath $started -ErrorAction SilentlyContinue\n"
                "# Bricht der Installer mittendrin ab (gesperrte Datei, Virenscanner), noch einmal – der nächste Lauf\n"
                "# ersetzt alle Dateien, auch die, die der abgebrochene schon getauscht hatte\n"
                "$code = -9\n"
                f"for ($try = 1; $try -le {SETUP_TRIES}; $try++) {{\n"
                "  Stop-App\n"
                f"  $code = Install-Setup {q(product)}\n"
                "  Write-Log \"Installer (Versuch $try) endete mit $code\"\n"
                "  if (Test-Path -LiteralPath $setupLog) { Copy-Item -LiteralPath $setupLog "
                "-Destination (Join-Path $base \"setup-$try.log\") -Force -ErrorAction SilentlyContinue }\n"
                "  if ($code -eq 0 -or $code -eq -1 -or $code -eq -2 -or $code -eq 2) { break }\n"
                "  Start-Sleep -Seconds 15\n"
                "}\n"
                "if ($code -ne 0) {\n"
                "  Set-Result (ConvertTo-Json -Compress @{ zustand = 'fehler'; fehler = ((Describe-Code $code) + "
                "'. Protokoll: ' + $setupLog) })\n"
                "  Start-Aegis; exit 0\n"
                "}\n"
                f"Set-Result {q(ok)}\n"
                "Start-Aegis\n"
                f"for ($i = 0; $i -lt {START_WAIT}; $i++) {{\n"
                "  if ((Test-Path -LiteralPath $started) -and ((Get-Content -LiteralPath $started -Raw) -match $commit)) "
                "{ Write-Log 'Neue Fassung läuft'; exit 0 }\n"
                "  Start-Sleep -Seconds 1\n"
                "}\n"
                "Write-Log 'Neue Fassung meldet sich nicht – zurück zum zuletzt installierten Stand'\n"
                f"$fallback = Get-ChildItem -LiteralPath {q(fallback)} -Filter 'Aegis-Setup-*.exe' -ErrorAction "
                "SilentlyContinue | Select-Object -First 1\n"
                "if ($fallback) {\n"
                f"  Get-Process | Where-Object {{ $_.Path -like ({q(app_dir)} + '\\*') }} | Stop-Process -Force "
                "-ErrorAction SilentlyContinue\n"
                "  $back = Install-Setup $fallback.FullName\n"
                "  Write-Log \"Rückkehr: Installer endete mit $back\"\n"
                "  Set-Result '{\"zustand\": \"fehler\", \"fehler\": \"Die neue Fassung meldete sich nach dem Start "
                "nicht – Ægis läuft wieder mit dem zuletzt installierten Stand.\"}'\n"
                "  Start-Aegis\n"
                "} else {\n"
                "  Set-Result '{\"zustand\": \"fehler\", \"fehler\": \"Die neue Fassung meldete sich nach dem Start "
                "nicht.\"}'\n"
                "}\n", encoding="utf-8")
            return {"args": [_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                             "-File", str(runner)]}
        raise DeviceUpdateError("Unbekanntes Gerät.", 409)

    # --- Nach dem Neustart -----------------------------------------------------------------------------------------
    def mark_started(self) -> None:
        """„Ich laufe, mit Stand …“ – darauf wartet das Tauschskript, bevor es die bisherige Fassung wegräumt."""
        with contextlib.suppress(OSError):
            self._write(STARTED_FILE, {"commit": self.stand()[0], "pid": os.getpid(), "am": time.time(),
                                       "version": __version__})

    def _keep_last_good(self, product: Path) -> None:
        """Windows: den gerade erfolgreich installierten Installer aufheben – meldet sich eine spätere Fassung nach dem
        Austausch nicht, installiert das Tauschskript ihn wieder (auf dem Mac übernimmt das Ægis.app.alt)."""
        if self.kind != "windows" or not product.is_file():
            return
        target = self.base / LAST_GOOD
        try:
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(product, target / product.name)
        except OSError:
            log.warning("Geräte-Update: Installer ließ sich nicht aufheben", exc_info=True)

    def after_start(self) -> str | None:
        """Ergebnis des Austauschs auswerten und einmal melden."""
        result = self._read(RESULT_FILE)
        if not result:
            if self._installed_meanwhile():
                return None
            data = self.state
            # Beim Austausch beendet, aber kein Ergebnis: das Skript lief nicht zu Ende – erneut versuchen dürfen,
            # aber nur, wenn die gebaute App noch da ist (und sie neuer ist als die laufende, siehe oben)
            if data.get("zustand") == "tauscht":
                if data.get("produkt") and Path(data["produkt"]).exists():
                    self._save(zustand="bereit", meldung="Der Austausch wurde unterbrochen und wird wiederholt.")
                else:
                    self._fail(self._target(data), "Der Austausch wurde unterbrochen, und die gebaute App ist nicht "
                                                   "mehr da.")
            return None
        (self.base / RESULT_FILE).unlink(missing_ok=True)
        data = self.state
        release = self._target(data)
        expected = result.get("commit") or release.get("commit", "")
        name = label(release) or "den neuen Stand"
        if result.get("zustand") == "getauscht" and same_stand(expected, self.stand()[0]):
            data.update(zustand="aktuell", meldung=f"Ægis wurde auf {self.device_name()} auf {name} aktualisiert.")
            data.pop("fehlgeschlagen", None)
            data.pop("pid", None)
            data.pop("tausch_seit", None)
            data["zuletzt_aktualisiert"] = time.time()
            self._history(data, "aktualisiert", f"auf {name} aktualisiert")
            self._write(STATUS_FILE, data)
            if data.get("produkt"):
                self._keep_last_good(Path(data["produkt"]))
            self._cleanup(keep=None)
            if data.get("quelle") == "github":
                text = f"Ægis wurde auf {self.device_name()} auf den neuesten Stand gebracht ({name}, Version {__version__})."
            else:
                text = f"Ægis wurde auf {self.device_name()} auf den Stand des Pi gebracht ({name}, Version {__version__})."
            self._announce(text, urgent=False)
            return text
        reason = result.get("fehler") or ("Nach dem Austausch läuft weiter der alte Stand."
                                          if result.get("zustand") == "getauscht" else "unbekannter Fehler")
        self._fail(release, str(reason))
        return reason

    def _cleanup(self, keep: str | None) -> None:
        for path in [*self.base.glob("v*"), *self.base.glob("stand-*")]:
            if path.is_dir() and path.name != keep:
                shutil.rmtree(path, ignore_errors=True)

    def _announce(self, text: str, urgent: bool) -> None:
        """An alle Administratoren. Gekoppelt meldet es der Pi: Dort läuft der Telegram-Bot, und die Mitteilung kommt
        über den Abgleich auch in die Glocke dieses Geräts (sonst stünde sie doppelt da)."""
        if self.core.sync.is_client():
            try:
                self.core.sync.remote("POST", "/api/sync/geraete-update/meldung", {"text": text, "dringend": urgent})
                return
            except Exception:  # noqa: BLE001 – Pi nicht erreichbar: wenigstens hier melden
                log.info("Geräte-Update: Pi nicht erreichbar, Meldung nur hier")
        try:
            for row in self.core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
                self.core.notify(row["id"], text, "/#/einstellungen?tab=updates", push=urgent, title="Ægis-Update",
                                 urgent=urgent)
        except Exception:  # noqa: BLE001
            log.exception("Geräte-Update: Meldung")

    # --- Takt ------------------------------------------------------------------------------------------------------
    def tick(self) -> dict[str, Any]:
        data = self.state
        # Ein gescheiterter Austausch zuerst: Bis 0.71.0 sah „schon installiert?“ nur auf aegis/STAND – das ersetzt aber
        # auch ein Installer, der danach abbricht. So galt ein halb installierter Stand als fertig (9.12.)
        if data.get("zustand") == "tauscht" and self._read(RESULT_FILE).get("zustand") == "fehler":
            self.after_start()
            return self.status()
        done = self._installed_meanwhile()
        if done:
            return done
        data = self.state
        state = data.get("zustand")
        if state == "baut":
            return self.poll_build()
        if state == "bereit":
            return self.install_if_idle()
        if state == "tauscht":
            # (Ein gescheiterter Austausch ist oben schon ausgewertet.) Wache: Läuft diese App nach der Frist immer noch, hat der Austausch nicht stattgefunden (Tauschskript
            # abgestürzt, blockiert, Nachfrage nie beantwortet) – als Fehlschlag werten und später erneut versuchen
            since = float(data.get("tausch_seit") or data.get("geaendert_am") or time.time())
            if time.time() - since > SWAP_DEADLINE:
                (self.base / RESULT_FILE).unlink(missing_ok=True)
                return self._fail(self._target(data), "Der Austausch kam nicht zustande (Tauschskript hängt oder "
                                                      "wurde beendet).")
            return self.status()
        status = self.check()
        if status["zustand"] == "verfuegbar" and self._may_start():
            return self.start()
        return status


def _safe_extract(archive: Path, target: Path, rename: Callable[[str], str | None] | None = None) -> None:
    """Nur Dateien und Ordner unterhalb von ``target`` – keine Links, keine absoluten Pfade, kein „..“.
    ``rename``: neuer Name je Eintrag, None lässt ihn weg (Archiv von GitHub mit äußerem Ordner)."""
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        members = []
        for member in tar.getmembers():
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise DeviceUpdateError(f"Unzulässiger Pfad im Quellstand: {member.name}")
            if not (member.isfile() or member.isdir()):
                continue  # git archive enthält keine Links, die Skripte brauchen auch keine
            if rename:
                inner = rename(member.name)
                if not inner:
                    continue
                member.name = inner
            members.append(member)
        if hasattr(tarfile, "data_filter"):
            tar.extractall(target, members=members, filter="data")
        else:  # pragma: no cover – Python < 3.12
            tar.extractall(target, members=members)
    for script in target.rglob("*.sh"):
        script.chmod(0o755)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- Einbindung in die App ----------------------------------------------------------------------------------------------
_updaters: dict[int, DeviceUpdater] = {}


def updater(core: "Core", app_state: Any = None) -> DeviceUpdater:
    current = _updaters.get(id(core))
    if current is None or current.core is not core:
        busy = None
        if app_state is not None:
            from . import selfupdate

            busy = lambda: selfupdate.busy_reasons(app_state)  # noqa: E731
        window = None
        if app_state is not None:
            window = lambda: bool(getattr(app_state, "fenster_offen", True))  # noqa: E731 – setzt die Windows-App
        current = DeviceUpdater(core, busy=busy, window_open=window)
        _updaters[id(core)] = current
    return current


async def loop(core: "Core", app_state: Any) -> None:
    worker = updater(core, app_state)
    if not worker.kind:
        return
    worker.mark_started()
    try:
        await asyncio.to_thread(worker.after_start)
    except Exception:  # noqa: BLE001
        log.exception("Geräte-Update nach dem Start")
    if worker.kind == "windows":
        try:
            await asyncio.to_thread(ensure_check_task)
        except Exception:  # noqa: BLE001
            log.exception("Geräte-Update: Aufgabe „Updates prüfen“")
    # Unsichtbar zum Nachsehen gestartet (--update-lauf): gleich loslegen, sonst erst in Ruhe hochfahren
    await asyncio.sleep(5 if os.environ.get(UPDATE_RUN_ENV) else FIRST_CHECK_AFTER)
    while True:
        try:
            state = (await asyncio.to_thread(worker.tick)).get("zustand")
        except Exception:  # noqa: BLE001
            log.exception("Geräte-Update")
            state = ""
        # Während gebaut wird oder die fertige App wartet, öfter nachsehen
        await asyncio.sleep(30 if state in ("baut", "bereit") else CHECK_EVERY)
