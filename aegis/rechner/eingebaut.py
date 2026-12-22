"""Der KI-Rechner als Teil der Windows-App – ein- und ausschalten in den Einstellungen, ohne eigenes Programm.

Seit 0.40.0 bringt ``Aegis-Setup.exe`` den KI-Rechner selbst mit: Er ist dasselbe Python-Paket (``aegis.rechner``)
und läuft mit der Python-Laufzeit der App als eigener, unsichtbarer Prozess. So rechnet der PC für Mac, Pi und iPhone
auch dann weiter, wenn das Ægis-Fenster geschlossen ist.

* Einschalten: Ægis startet ``pythonw.exe -I -m aegis.rechner --hintergrund`` (ohne Konsole, losgelöst vom Fenster).
* Ausschalten: Ægis bittet den KI-Rechner über seine Statusseite, sich zu beenden (``/aktion/beenden``, nur von
  127.0.0.1 mit eigenem Kopf), und nimmt ihn aus dem Autostart.
* Autostart: Eintrag „Aegis KI-Rechner“ unter ``HKCU\\…\\CurrentVersion\\Run`` – je Benutzer, ohne Adminrechte. Seit
  0.43.0 startet er Ægis selbst ohne Fenster (``aegis.windows_app --hintergrund``), und Ægis startet den KI-Rechner:
  So ist der PC nach dem Anmelden für Mac, Pi und iPhone da – im Heimnetz direkt und über den Pi als Gerät, das
  ganze Chat-Läufe annimmt.
* Die Einstellung gilt nur für diesen PC und liegt deshalb nicht in der Datenbank (die gleicht sich mit Mac und Pi ab),
  sondern in ``%LOCALAPPDATA%\\Aegis\\ki-rechner.json``.
* Daten des KI-Rechners (Kennung, Kopplungen, Trainingswerkzeuge) bleiben wie beim früheren eigenen Programm unter
  ``%LOCALAPPDATA%\\Aegis KI-Rechner`` – ein Umstieg verliert keine Kopplung.

Verfügbar nur in der Windows-App: ``windows_app`` setzt ``AEGIS_EIGENER_RECHNER`` auf den App-Ordner.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .agent import APP, PORT

log = logging.getLogger("aegis.rechner.eingebaut")
ENV = "AEGIS_EIGENER_RECHNER"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Aegis KI-Rechner"
DEFAULTS = {"enabled": True, "autostart": True}
_FLAGS = 0x00000008 | 0x00000200 | 0x08000000 if os.name == "nt" else 0  # DETACHED | NEW_GROUP | NO_WINDOW
_lock = threading.Lock()


def available() -> bool:
    return bool(os.environ.get(ENV))


def manager() -> "Eingebaut | None":
    """Der eingebaute KI-Rechner dieser App – ``None`` außerhalb der Windows-App (Mac, Pi, Server)."""
    folder = os.environ.get(ENV)
    return Eingebaut(Path(folder)) if folder else None


def separate_program() -> Path | None:
    """Der früher getrennt installierte KI-Rechner (``Aegis-KI-Rechner-Setup.exe``), falls noch vorhanden."""
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if root:
            for sub in (("Aegis KI-Rechner",), ("Programs", "Aegis KI-Rechner")):
                exe = Path(root, *sub, "Aegis-KI-Rechner.exe")
                if exe.exists():
                    return exe
    return None


class Eingebaut:
    def __init__(self, home: Path, port: int | None = None):
        self.home = Path(home)
        self.port = port or int(os.environ.get("AEGIS_SELF_RECHNER_PORT") or PORT)
        self.file = self.home / "ki-rechner.json"

    # Einstellung (nur dieser PC) -----------------------------------------------------------------------------------
    def settings(self) -> dict:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {key: bool(data.get(key, default)) for key, default in DEFAULTS.items()}

    def _save(self, settings: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(settings), encoding="utf-8")
        os.replace(tmp, self.file)

    # Prozess -------------------------------------------------------------------------------------------------------
    @staticmethod
    def _python() -> list[str]:
        exe = Path(sys.executable)
        if os.name == "nt":
            quiet = exe.with_name("pythonw.exe")  # ohne Konsolenfenster
            exe = quiet if quiet.exists() else exe
        # -I (isoliert) wie die Startmenü-Verknüpfung, sofern Ægis in der Laufzeit installiert ist (App);
        # aus einem Quellordner (Tests, Entwicklung) ginge der Import sonst nicht
        installed = Path(__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
        return [str(exe), *(["-I"] if installed else [])]

    def command(self) -> list[str]:
        return [*self._python(), "-m", "aegis.rechner", "--hintergrund", "--port", str(self.port)]

    def app_command(self) -> list[str]:
        """Autostart: Ægis ohne Fenster – es startet den KI-Rechner selbst und bleibt als Gerät am Pi erreichbar."""
        return [*self._python(), "-m", "aegis.windows_app", "--hintergrund"]

    def _call(self, method: str, path: str, timeout: float = 2.0) -> dict:
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                         data=b"{}" if method == "POST" else None,
                                         headers={"Content-Type": "application/json", "X-Aegis-Rechner": "1"})
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 – nur 127.0.0.1
            return json.loads(response.read() or b"{}")

    def probe(self) -> dict:
        """Antwortet auf diesem PC ein Ægis KI-Rechner? (auch der früher getrennt installierte)"""
        try:
            data = self._call("GET", "/aegis/rechner", timeout=1.5)
        except (OSError, ValueError, urllib.error.URLError):
            return {}
        return data if data.get("app") == APP else {}

    def start(self, wait: float = 20.0) -> bool:
        with _lock:
            if self.probe():
                return True
            package_root = Path(__file__).resolve().parents[2]
            try:
                subprocess.Popen(self.command(), cwd=str(package_root), stdin=subprocess.DEVNULL,  # noqa: S603
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                                 creationflags=_FLAGS, start_new_session=os.name != "nt")
            except OSError as exc:
                log.warning("KI-Rechner ließ sich nicht starten: %s", exc)
                return False
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                if self.probe():
                    log.info("KI-Rechner auf Port %d gestartet", self.port)
                    return True
                time.sleep(0.25)
            log.warning("KI-Rechner antwortet nach %s Sekunden nicht", wait)
            return False

    def stop(self, wait: float = 10.0) -> bool:
        with _lock:
            if not self.probe():
                return True
            try:
                self._call("POST", "/aktion/beenden", timeout=3)
            except (OSError, ValueError, urllib.error.URLError) as exc:
                log.warning("KI-Rechner ließ sich nicht beenden: %s", exc)
                return False
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                if not self.probe():
                    log.info("KI-Rechner beendet")
                    return True
                time.sleep(0.25)
            return False

    # Autostart -----------------------------------------------------------------------------------------------------
    def autostart_line(self) -> str:
        return " ".join(f'"{part}"' if " " in part else part for part in self.app_command())

    def autostart_active(self) -> bool:
        if os.name != "nt":
            return (self.home / "autostart.txt").exists()
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, RUN_NAME)
            return True
        except OSError:
            return False

    def set_autostart(self, on: bool) -> None:
        if os.name != "nt":  # außerhalb von Windows (Tests): nur vermerken
            marker = self.home / "autostart.txt"
            if on:
                self.home.mkdir(parents=True, exist_ok=True)
                marker.write_text(self.autostart_line(), encoding="utf-8")
            else:
                marker.unlink(missing_ok=True)
            return
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if on:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, self.autostart_line())
            else:
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass

    # Zusammen ------------------------------------------------------------------------------------------------------
    def apply(self) -> bool:
        """Zustand an die Einstellung anpassen (beim Start der App und nach jeder Änderung)."""
        settings = self.settings()
        try:
            self.set_autostart(settings["enabled"] and settings["autostart"])
        except OSError as exc:
            log.warning("Autostart des KI-Rechners ließ sich nicht setzen: %s", exc)
        return self.start() if settings["enabled"] else self.stop()

    def update(self, enabled: bool | None = None, autostart: bool | None = None) -> dict:
        settings = self.settings()
        if enabled is not None:
            settings["enabled"] = bool(enabled)
        if autostart is not None:
            settings["autostart"] = bool(autostart)
        self._save(settings)
        ok = self.apply()
        return {**self.status(), "ok": ok}

    def status(self) -> dict:
        settings = self.settings()
        found = self.probe()
        out = {"available": True, **settings, "running": bool(found), "port": self.port,
               "autostart_active": self.autostart_active(), "version": str(found.get("version") or ""),
               "name": str(found.get("name") or ""), "separate": bool(separate_program()),
               "hardware": "", "gpu": False, "ollama": {"online": False, "installed": False}, "training": {},
               "clients": 0, "addresses": [], "pairing": {"code": "", "seconds": 0},
               "page": f"http://127.0.0.1:{self.port}/"}
        if found:
            try:
                local = self._call("GET", "/status", timeout=15)  # erster Aufruf: Hardware-Scan
            except (OSError, ValueError, urllib.error.URLError):
                local = {}
            hw = local.get("hardware") if isinstance(local.get("hardware"), dict) else {}
            ollama = local.get("ollama") if isinstance(local.get("ollama"), dict) else {}
            training = local.get("training") if isinstance(local.get("training"), dict) else {}
            out.update(hardware=str(hw.get("summary") or ""), gpu=bool(hw.get("gpus")),
                       ollama={"online": bool(ollama.get("online")), "installed": bool(ollama.get("installed")),
                               "version": str(ollama.get("version") or "")},
                       training={"can_train": bool(training.get("can_train")), "reason": training.get("reason", ""),
                                 "ready": bool((training.get("tools") or {}).get("ready")),
                                 "running": training.get("running") or ""},
                       clients=len(local.get("clients") or []),
                       addresses=[{"ip": str(a.get("ip") or ""), "tailscale": bool(a.get("tailscale"))}
                                  for a in local.get("addresses") or [] if isinstance(a, dict)][:6],
                       pairing={"code": str((local.get("pairing") or {}).get("code") or ""),
                                "seconds": int((local.get("pairing") or {}).get("seconds") or 0)})
        return out

    ACTIONS = {"ollama-starten": "/aktion/ollama-starten", "ollama-installieren": "/aktion/ollama-installieren",
               "code": "/aktion/code"}

    def action(self, name: str) -> dict:
        """Ollama starten oder installieren (offizieller Installer, mit Fenster) oder einen neuen Kopplungscode holen."""
        path = self.ACTIONS.get(name)
        if not path:
            raise ValueError("Unbekannte Aktion.")
        if not self.probe():
            raise ValueError("Der KI-Rechner ist aus – bitte zuerst einschalten.")
        return self._call("POST", path, timeout=10)
