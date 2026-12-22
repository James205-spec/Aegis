"""Ægis KI-Rechner – der Dienst auf dem PC, der für Ægis rechnet.

Aufbau
- Ollama läuft auf dem PC nur auf 127.0.0.1:11434 – aus dem Netz nicht erreichbar.
- Der KI-Rechner lauscht auf Port 11435 und nimmt nur Anfragen aus dem eigenen Netz an (Heimnetz, Tailscale,
  Loopback). Er kennt drei Arten von Anfragen:
  1. ``GET /aegis/rechner`` und ``POST /aegis/koppeln``: Erkennen und Koppeln. Koppeln braucht den Code, der am PC
     angezeigt wird (8 Zeichen, 30 Minuten gültig, einmal verwendbar, nach 5 Fehlversuchen gesperrt). Dafür bekommt
     Ægis einen Zugangsschlüssel (256 Bit); der KI-Rechner speichert davon nur den SHA-256.
  2. Mit Zugangsschlüssel (``Authorization: Bearer …``): ``/aegis/info`` (Hardware, Ollama, Auslastung) und die
     Ollama-Schnittstellen, die Ægis braucht (Modelle laden/löschen, rechnen, Tempo messen, Modelle anlegen). Alles
     andere lehnt er ab.
     Seit 0.33.0 außerdem ``/aegis/training…``: Feintuning auf der NVIDIA-Grafikkarte (siehe ``training.py``).
  3. Nur am PC selbst (127.0.0.1, Host-Kopf geprüft): die Statusseite mit Kopplungscode, Ollama, Hardware, Modellen
     und gekoppelten Geräten.

Gestartet wird er vom Windows-Installer bei der Anmeldung (``--hintergrund``); ein zweiter Start öffnet nur die
Statusseite.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import logging.handlers
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .. import __version__
from ..localai import hardware
from .training import Training, TrainingError

APP = "aegis-ki-rechner"
PORT = 11435
OLLAMA_URL = "http://127.0.0.1:11434"
CODE_SECONDS = 30 * 60
CODE_TRIES = 5
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # ohne 0/O und 1/I
MAX_JSON = 64 * 1024
MAX_JOB = 512 * 1024 * 1024  # Trainingsauftrag mit allen Beispielen (und ggf. einem übertragenen Adapter)
UPSTREAM_TIMEOUT = 900.0
OLLAMA_SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")
BUSY_PATHS = ("/api/chat", "/api/generate", "/api/embed", "/api/embeddings")
# Ollama-Schnittstellen, die Ægis nutzt (aegis/localai/ollama.py, aegis/llm/ollama.py)
ALLOWED = {
    ("GET", "/api/version"), ("GET", "/api/tags"), ("GET", "/api/ps"), ("POST", "/api/show"),
    ("POST", "/api/pull"), ("POST", "/api/chat"), ("POST", "/api/generate"), ("POST", "/api/embed"),
    ("POST", "/api/embeddings"), ("DELETE", "/api/delete"), ("POST", "/api/create"),
}

log = logging.getLogger("aegis.rechner")


def data_dir() -> Path:
    """Wo der KI-Rechner seine Einstellungen ablegt (je Benutzer)."""
    override = os.environ.get("AEGIS_RECHNER_DIR")
    if override:
        return Path(override)
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Aegis KI-Rechner"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Aegis KI-Rechner"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "aegis-ki-rechner"


def allowed_ip(ip: str) -> bool:
    """Nur das eigene Netz: Loopback, Heimnetz, Link-Local, Tailscale."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_loopback or addr.is_private or addr.is_link_local or (addr.version == 4 and addr in TAILSCALE)


def is_loopback(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def normalize_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def token_hash(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def local_addresses() -> list[dict]:
    """IPv4-Adressen dieses PCs im eigenen Netz (Tailscale gekennzeichnet) – für die Anzeige am PC."""
    found: dict[str, None] = {}
    for probe in ("192.168.0.1", "10.255.255.255", "100.100.100.100"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 9))  # UDP: verschickt nichts, wählt nur die Netzwerkkarte
                found[sock.getsockname()[0]] = None
        except OSError:
            pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found[info[4][0]] = None
    except OSError:
        pass
    out = []
    for ip in found:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.is_loopback or not allowed_ip(ip):
            continue
        out.append({"ip": ip, "tailscale": addr in TAILSCALE})
    out.sort(key=lambda a: (a["tailscale"], a["ip"]))
    return out


class PairError(Exception):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.status = status


class Rechner:
    """Zustand des KI-Rechners: Kopplungscode, gekoppelte Geräte, Auslastung, Ollama."""

    def __init__(self, folder: Path | None = None, port: int = PORT, ollama_url: str | None = None,
                 name: str | None = None, hardware_info: dict | None = None):
        self.folder = Path(folder or data_dir())
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / "rechner.json"
        self.lock = threading.RLock()
        self.config: dict[str, Any] = {"clients": []}
        if self.path.exists():
            try:
                self.config = json.loads(self.path.read_text(encoding="utf-8")) or {"clients": []}
            except (OSError, ValueError):
                log.warning("rechner.json unlesbar – starte ohne gekoppelte Geräte")
        self.config.setdefault("clients", [])
        if not self.config.get("id"):  # feste Kennung dieses KI-Rechners – Ægis auf demselben PC erkennt sich daran
            self.config["id"] = secrets.token_hex(8)
            try:
                self.path.write_text(json.dumps(self.config, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
        self.id = str(self.config["id"])
        self.port = port
        self.ollama_url = (ollama_url or os.environ.get("AEGIS_RECHNER_OLLAMA") or self.config.get("ollama_url")
                           or OLLAMA_URL).rstrip("/")
        self.name = (name or self.config.get("name") or platform.node().split(".")[0] or "KI-Rechner")[:60]
        self.code = ""
        self.code_until = 0.0
        self.code_fails = 0
        self.busy = 0
        self.served = 0
        self.started = time.time()
        self.stop_event = threading.Event()
        fixture = os.environ.get("AEGIS_RECHNER_HARDWARE")  # Pfad zu JSON – nur für Bildschirmfotos
        if not hardware_info and fixture:
            hardware_info = json.loads(Path(fixture).read_text(encoding="utf-8"))
        self._hardware: tuple[float, dict] | None = (float("inf"), hardware.finish(dict(hardware_info))) \
            if hardware_info else None  # fest vorgegeben (Tests, Bildschirmfotos)
        self.install_state: dict[str, Any] = {"status": "", "error": ""}
        self.training = Training(self.folder, self.ollama_url, self.hardware)
        self.rotate_code()

    # --- Einstellungen -----------------------------------------------------------------------------------------
    def save(self) -> None:
        with self.lock:
            data = {**self.config, "name": self.name, "ollama_url": self.ollama_url}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)

    # --- Koppeln -------------------------------------------------------------------------------------------------
    def rotate_code(self) -> str:
        with self.lock:
            self.code = new_code()
            self.code_until = time.time() + CODE_SECONDS
            self.code_fails = 0
            return self.code

    def code_open(self) -> bool:
        return bool(self.code) and time.time() < self.code_until and self.code_fails < CODE_TRIES

    def pair(self, code: str, client_name: str, ip: str) -> dict:
        with self.lock:
            if not self.code_open():
                raise PairError("Am KI-Rechner ist gerade kein Kopplungscode gültig. Bitte dort auf der Statusseite "
                                "„Neuen Code“ wählen.", 423)
            if not hmac.compare_digest(normalize_code(code), normalize_code(self.code)):
                self.code_fails += 1
                left = CODE_TRIES - self.code_fails
                log.warning("Falscher Kopplungscode von %s (%d Versuche übrig)", ip, left)
                if left <= 0:
                    self.code = ""
                    raise PairError("Zu viele falsche Codes – der Code ist gesperrt. Bitte am KI-Rechner einen neuen "
                                    "anfordern.", 423)
                if left == 1:
                    raise PairError("Der Kopplungscode stimmt nicht (noch ein Versuch).")
                raise PairError(f"Der Kopplungscode stimmt nicht (noch {left} Versuche).")
            token = secrets.token_urlsafe(32)
            client = {"id": secrets.token_hex(6), "name": (client_name or "Ægis").strip()[:80] or "Ægis",
                      "token_sha256": token_hash(token), "paired_at": time.time(), "last_seen": time.time(),
                      "ip": ip}
            self.config["clients"].append(client)
            self.code = ""  # einmal verwendbar
            self.save()
        log.info("Gekoppelt: %s (%s)", client["name"], ip)
        return {"token": token, "id": client["id"], "name": self.name, "version": __version__,
                "hardware": self.hardware(), "ollama": self.ollama_status()}

    def client_for(self, header: str, ip: str) -> dict | None:
        scheme, _, token = (header or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        digest = token_hash(token.strip())
        with self.lock:
            for client in self.config["clients"]:
                if hmac.compare_digest(client.get("token_sha256", ""), digest):
                    if time.time() - client.get("last_seen", 0) > 60 or client.get("ip") != ip:
                        client["last_seen"], client["ip"] = time.time(), ip
                        self.save()
                    return client
        return None

    def remove_client(self, client_id: str) -> bool:
        with self.lock:
            before = len(self.config["clients"])
            self.config["clients"] = [c for c in self.config["clients"] if c.get("id") != client_id]
            if len(self.config["clients"]) != before:
                self.save()
                return True
        return False

    # --- Ollama und Hardware -----------------------------------------------------------------------------------
    def _ollama_get(self, path: str, timeout: float = 2.0) -> Any:
        with urllib.request.urlopen(urllib.request.Request(self.ollama_url + path), timeout=timeout) as response:  # noqa: S310 – feste Adresse
            return json.loads(response.read() or b"{}")

    def ollama_status(self) -> dict:
        try:
            version = str(self._ollama_get("/api/version").get("version", ""))
        except Exception:  # noqa: BLE001 – läuft nicht
            return {"online": False, "version": "", "installed": bool(ollama_program()), "exposed": exposed_warning()}
        return {"online": True, "version": version, "installed": True, "exposed": exposed_warning()}

    def models(self) -> list[dict]:
        try:
            tags = self._ollama_get("/api/tags", 4).get("models") or []
            running = {m.get("name") for m in (self._ollama_get("/api/ps", 3).get("models") or [])}
        except Exception:  # noqa: BLE001
            return []
        return [{"name": m.get("name"), "size": int(m.get("size") or 0), "running": m.get("name") in running,
                 "digest": m.get("digest", ""), "details": m.get("details") or {}} for m in tags if m.get("name")]

    def hardware(self) -> dict:
        if self._hardware and (self._hardware[0] == float("inf") or time.time() - self._hardware[0] < 600):
            return self._hardware[1]
        info = hardware.scan()
        self._hardware = (time.time(), info)
        return info

    def info(self) -> dict:
        return {"app": APP, "version": __version__, "id": self.id, "name": self.name, "hardware": self.hardware(),
                "ollama": self.ollama_status(), "busy": self.load(), "served": self.served,
                "os": platform.system().lower(), "training": self.training.summary()}

    def load(self) -> int:
        """Auslastung für „Verteilen“: laufende Anfragen, ein Training zählt wie zwei (es belegt die Grafikkarte)."""
        return self.busy + (2 if self.training.current else 0)

    def status(self) -> dict:
        """Alles für die Statusseite am PC."""
        with self.lock:
            clients = [{k: c.get(k) for k in ("id", "name", "paired_at", "last_seen", "ip")}
                       for c in self.config["clients"]]
            code = {"code": self.code if self.code_open() else "", "seconds": max(0, int(self.code_until - time.time()))
                    if self.code_open() else 0, "locked": self.code_fails >= CODE_TRIES}
        return {**self.info(), "port": self.port, "addresses": local_addresses(), "pairing": code, "clients": clients,
                "models": self.models(), "install": dict(self.install_state), "windows": platform.system() == "Windows",
                "started": self.started, "training_jobs": [
                    self.training.public(j, events=False) for j in sorted(
                        self.training.jobs.values(), key=lambda j: j.get("started") or 0, reverse=True)[:5]]}

    # --- Ollama starten und installieren (Windows) -----------------------------------------------------------------
    def start_ollama(self) -> bool:
        program = ollama_program()
        if not program:
            return False
        try:
            if program.name.lower() == "ollama app.exe":
                subprocess.Popen([str(program)], close_fds=True, creationflags=_DETACHED)  # noqa: S603
            else:
                subprocess.Popen([str(program), "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,  # noqa: S603
                                 close_fds=True, creationflags=_DETACHED, start_new_session=os.name != "nt")
        except OSError as exc:
            log.warning("Ollama ließ sich nicht starten: %s", exc)
            return False
        return True

    def install_ollama(self) -> None:
        """Lädt den offiziellen Ollama-Installer und startet ihn (nur Windows, sichtbar für den Nutzer)."""
        if self.install_state.get("status") == "laedt":
            return

        def run() -> None:
            target = Path(os.environ.get("TEMP") or self.folder) / "OllamaSetup.exe"
            self.install_state.update(status="laedt", error="", done=0, total=0)
            try:
                with urllib.request.urlopen(OLLAMA_SETUP_URL, timeout=60) as response, open(target, "wb") as out:  # noqa: S310
                    self.install_state["total"] = int(response.headers.get("Content-Length") or 0)
                    while chunk := response.read(1 << 20):
                        out.write(chunk)
                        self.install_state["done"] += len(chunk)
                self.install_state["status"] = "installiert"
                subprocess.Popen([str(target)], close_fds=True)  # noqa: S603 – der offizielle Installer, mit Fenster
            except Exception as exc:  # noqa: BLE001
                log.warning("Ollama-Download fehlgeschlagen: %s", exc)
                self.install_state.update(status="fehler", error=str(exc)[:200])

        threading.Thread(target=run, daemon=True, name="ollama-setup").start()


_DETACHED = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def ollama_program() -> Path | None:
    """Wo Ollama installiert ist – unter Windows die Tray-App, sonst das Programm ``ollama``."""
    if platform.system() == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / "Ollama"
        for name in ("ollama app.exe", "ollama.exe"):
            if (base / name).exists():
                return base / name
    found = shutil.which("ollama")
    return Path(found) if found else None


def exposed_warning() -> str:
    """Warnt, wenn Ollama selbst für das ganze Netz geöffnet wurde – dann ginge es am Zugangsschlüssel vorbei."""
    host = os.environ.get("OLLAMA_HOST", "")
    if platform.system() == "Windows" and not host:
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                host = str(winreg.QueryValueEx(key, "OLLAMA_HOST")[0])
        except OSError:
            host = ""
    host = host.strip().lower()
    if host and not host.startswith(("127.", "localhost", "[::1]", "http://127.", "http://localhost")):
        return (f"Ollama ist für das ganze Netz geöffnet (OLLAMA_HOST={host}). Dann kann jeder im Netz Ollama ohne "
                "Anmeldung nutzen. Für den KI-Rechner reicht 127.0.0.1 – bitte OLLAMA_HOST entfernen und Ollama neu "
                "starten.")
    return ""


# --- HTTP -------------------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AegisKIRechner"
    sys_version = ""
    rechner: Rechner  # vom Server gesetzt

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401 – leiser als die Vorgabe
        log.debug("%s %s", self.client_address[0], fmt % args)

    # Kurzwege
    @property
    def ip(self) -> str:
        return self.client_address[0]

    def _json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._discard_body()
        self._json(status, {"error": message})

    def _discard_body(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        while length > 0:
            chunk = self.rfile.read(min(length, 1 << 20))
            if not chunk:
                break
            length -= len(chunk)

    def _read_json(self, limit: int = MAX_JSON) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise PairError("Zu groß.", 413)
        raw = self.rfile.read(length) if length else b""
        try:
            data = json.loads(raw or b"{}")
        except ValueError as exc:
            raise PairError("Ungültige Daten.", 400) from exc
        if not isinstance(data, dict):
            raise PairError("Ungültige Daten.", 400)
        return data

    def _local_page_ok(self) -> bool:
        """Statusseite nur am PC selbst – und nur unter dem eigenen Namen (gegen DNS-Rebinding)."""
        if not is_loopback(self.ip):
            return False
        host = (self.headers.get("Host") or "").lower()
        return host in {f"127.0.0.1:{self.rechner.port}", f"localhost:{self.rechner.port}", f"[::1]:{self.rechner.port}"}

    def _local_action_ok(self) -> bool:
        """Aktionen der Statusseite: zusätzlich eigener Kopf (Webseiten können ihn ohne Rückfrage nicht setzen)."""
        if not self._local_page_ok() or self.headers.get("X-Aegis-Rechner") != "1":
            return False
        origin = self.headers.get("Origin")
        return not origin or origin in {f"http://127.0.0.1:{self.rechner.port}", f"http://localhost:{self.rechner.port}"}

    # Verteiler
    def do_GET(self) -> None:  # noqa: N802
        self._route()

    def do_POST(self) -> None:  # noqa: N802
        self._route()

    def do_DELETE(self) -> None:  # noqa: N802
        self._route()

    def do_HEAD(self) -> None:  # noqa: N802
        self._route()

    def _route(self) -> None:
        try:
            self._dispatch()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except PairError as exc:
            self._json(exc.status, {"error": str(exc)})
        except TrainingError as exc:
            self._json(exc.status, {"error": str(exc), **exc.extra})
        except Exception:  # noqa: BLE001
            log.exception("Fehler bei %s %s", self.command, self.path)
            try:
                self._json(500, {"error": "Interner Fehler im KI-Rechner."})
            except OSError:
                pass

    def _dispatch(self) -> None:
        if not allowed_ip(self.ip):
            self._error(403, "Nur aus dem eigenen Netz (Heimnetz oder Tailscale).")
            return
        path = urlsplit(self.path).path
        rechner = self.rechner
        method = self.command

        # Statusseite (nur am PC)
        if path in ("/", "/status") or path.startswith("/aktion/"):
            if not self._local_page_ok():
                self._error(404, "Nicht gefunden.")
                return
            if method == "GET" and path == "/":
                from .page import PAGE

                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                                 "script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                self.wfile.write(body)
                return
            if method == "GET" and path == "/status":
                self._json(200, rechner.status())
                return
            if method != "POST" or not self._local_action_ok():
                self._error(403, "Nur von der Statusseite.")
                return
            body = self._read_json()
            if path == "/aktion/code":
                self._json(200, {"code": rechner.rotate_code(), "seconds": CODE_SECONDS})
            elif path == "/aktion/entkoppeln":
                self._json(200, {"removed": rechner.remove_client(str(body.get("id") or ""))})
            elif path == "/aktion/ollama-starten":
                self._json(200, {"started": rechner.start_ollama()})
            elif path == "/aktion/ollama-installieren" and platform.system() == "Windows":
                rechner.install_ollama()
                self._json(200, {"status": "laedt"})
            elif path == "/aktion/name":
                rechner.name = str(body.get("name") or rechner.name).strip()[:60] or rechner.name
                rechner.save()
                self._json(200, {"name": rechner.name})
            elif path == "/aktion/training-einrichten":
                self._json(200, rechner.training.setup_tools())
            elif path == "/aktion/training-entfernen":
                self._json(200, rechner.training.remove_tools(weights=bool(body.get("weights"))))
            elif path == "/aktion/training-abbrechen":
                self._json(200, rechner.training.cancel(str(body.get("id") or rechner.training.current)))
            elif path == "/aktion/beenden":
                self._json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                rechner.stop_event.set()
            else:
                self._error(404, "Unbekannte Aktion.")
            return

        # Erkennen und Koppeln
        if path == "/aegis/rechner" and method == "GET":
            self._json(200, {"app": APP, "version": __version__, "id": rechner.id, "name": rechner.name,
                             "koppeln": rechner.code_open()})
            return
        if path == "/aegis/koppeln" and method == "POST":
            body = self._read_json()
            self._json(200, rechner.pair(str(body.get("code") or ""), str(body.get("client") or ""), self.ip))
            return

        # Ab hier nur mit Zugangsschlüssel
        client = rechner.client_for(self.headers.get("Authorization", ""), self.ip)
        if client is None:
            self._error(401, "Nicht gekoppelt oder Kopplung aufgehoben – bitte in Ægis neu koppeln.")
            return
        if path == "/aegis/info" and method == "GET":
            self._json(200, rechner.info())
            return
        if path == "/aegis/last" and method == "GET":
            self._json(200, {"busy": rechner.load(), "ollama": rechner.ollama_status()["online"],
                             "training": rechner.training.current})
            return
        if path.startswith("/aegis/training"):
            self._training(method, path)
            return
        if (method, path) in ALLOWED or (path.startswith("/api/blobs/sha256:") and method in ("HEAD", "POST")
                                         and all(c in "0123456789abcdef" for c in path[len("/api/blobs/sha256:"):])):
            self._proxy(method, path)
            return
        self._error(404, "Diese Schnittstelle gibt der KI-Rechner nicht frei.")

    def _training(self, method: str, path: str) -> None:
        training = self.rechner.training
        parts = [p for p in path.split("/") if p][2:]  # nach „aegis/training“
        try:
            if not parts and method == "GET":
                jobs = sorted(training.jobs.values(), key=lambda j: j.get("started") or 0, reverse=True)
                self._json(200, {**training.summary(), "jobs": [training.public(j, events=False) for j in jobs[:30]]})
            elif parts == ["werkzeuge"] and method == "POST":
                self._json(202, training.setup_tools())
            elif parts == ["werkzeuge"] and method == "DELETE":
                body = self._read_json()
                self._json(200, training.remove_tools(weights=bool(body.get("weights"))))
            elif parts == ["auftrag"] and method == "POST":
                self._json(200, training.start(self._read_json(MAX_JOB)))
            elif len(parts) == 2 and parts[0] == "auftrag" and method == "GET":
                since = parse_qs(urlsplit(self.path).query).get("seit", ["0"])[0]
                self._json(200, training.get(parts[1], int(since) if since.isdigit() else 0))
            elif len(parts) == 3 and parts[0] == "auftrag" and parts[2] == "adapter" and method == "GET":
                self._json(200, training.adapter_files(parts[1]))
            elif len(parts) == 2 and parts[0] == "auftrag" and method == "DELETE":
                self._json(200, training.delete(parts[1]))
            elif len(parts) == 3 and parts[0] == "auftrag" and parts[2] == "abbrechen" and method == "POST":
                self._json(200, training.cancel(parts[1]))
            elif len(parts) == 3 and parts[0] == "auftrag" and parts[2] == "beenden" and method == "POST":
                self._json(200, training.finish(parts[1]))
            elif len(parts) == 3 and parts[0] == "auftrag" and parts[2] == "neu-ansetzen" and method == "POST":
                self._json(200, training.kick(parts[1]))
            elif len(parts) == 3 and parts[0] == "auftrag" and parts[2] == "ablage" and method == "GET":
                self._json(200, training.storage(parts[1]))
            elif len(parts) == 3 and parts[0] == "auftrag" and parts[2] == "bereitstellen" and method == "POST":
                self._json(200, training.redeploy(parts[1], self._read_json()))
            else:
                self._error(404, "Unbekannte Trainings-Schnittstelle.")
        except TrainingError as exc:
            self._json(exc.status, {"error": str(exc), **exc.extra})

    # Weiterreichen an Ollama – Anfrage und Antwort fließen stückweise (Downloads, Chat, große Modelldateien)
    def _proxy(self, method: str, path: str) -> None:
        rechner = self.rechner
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            self._error(411, "Bitte mit Content-Length senden.")
            return
        length = int(self.headers.get("Content-Length") or 0)
        upstream = urlsplit(rechner.ollama_url)
        conn = http.client.HTTPConnection(upstream.hostname or "127.0.0.1", upstream.port or 11434,
                                          timeout=UPSTREAM_TIMEOUT)
        busy = path in BUSY_PATHS
        if busy:
            with rechner.lock:
                rechner.busy += 1
        remaining = length
        try:
            try:
                conn.putrequest(method, path, skip_accept_encoding=True)
                conn.putheader("Content-Type", self.headers.get("Content-Type") or "application/json")
                conn.putheader("Content-Length", str(length))
                conn.endheaders()
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 1 << 20))
                    if not chunk:
                        break
                    conn.send(chunk)
                    remaining -= len(chunk)
                response = conn.getresponse()
            except (ConnectionError, socket.timeout, OSError):
                self.close_connection = True  # Rest der Anfrage nicht mehr lesen
                self._json(502, {"error": "Ollama läuft auf dem KI-Rechner nicht (oder antwortet nicht)."})
                return
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type") or "application/json")
            self.send_header("Cache-Control", "no-store")
            if method == "HEAD":
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                data = response.read1(65536)
                if not data:
                    break
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            rechner.served += 1
        finally:
            conn.close()
            if busy:
                with rechner.lock:
                    rechner.busy -= 1


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # unter Windows hieße das: zwei Dienste auf einem Port


def make_server(rechner: Rechner, host: str = "0.0.0.0") -> Server:
    handler = type("BoundHandler", (Handler,), {"rechner": rechner})
    server = Server((host, rechner.port), handler)
    rechner.port = server.server_address[1]
    return server


# --- Start --------------------------------------------------------------------------------------------------------
def _setup_logging(folder: Path, quiet: bool) -> None:
    handler = logging.handlers.RotatingFileHandler(folder / "rechner.log", maxBytes=1_000_000, backupCount=3,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger("aegis.rechner")
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if not quiet and sys.stderr is not None:
        root.addHandler(logging.StreamHandler(sys.stderr))


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/aegis/rechner", timeout=2) as response:  # noqa: S310
            return json.loads(response.read()).get("app") == APP
    except Exception:  # noqa: BLE001
        return False


def _message_box(text: str) -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "Ægis KI-Rechner", 0x10)  # type: ignore[attr-defined]
            return
        except Exception:  # noqa: BLE001
            pass
    if sys.stderr is not None:
        print(text, file=sys.stderr)


def selftest(folder: Path, out: Path | None) -> int:
    """Startet den KI-Rechner auf einem freien Port, koppelt sich selbst und prüft die Schnittstellen (für CI)."""
    rechner = Rechner(folder, port=0)
    server = make_server(rechner, "127.0.0.1")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{rechner.port}"
    result: dict[str, Any] = {"version": __version__, "port": rechner.port}

    def call(method: str, path: str, body: dict | None = None, token: str = "") -> tuple[int, Any]:
        request = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body else None,
                                         headers={"Content-Type": "application/json",
                                                  **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    try:
        result["erkennen"] = call("GET", "/aegis/rechner")
        result["ohne_schluessel"] = call("GET", "/aegis/info")[0]
        result["falscher_code"] = call("POST", "/aegis/koppeln", {"code": "AAAA-AAAA", "client": "Selbsttest"})[0]
        status, paired = call("POST", "/aegis/koppeln", {"code": rechner.code, "client": "Selbsttest"})
        result["koppeln"] = status
        token = paired.get("token", "")
        status, info = call("GET", "/aegis/info", token=token)
        result["info"] = status
        result["hardware"] = info.get("hardware", {})
        result["ollama"] = info.get("ollama", {})
        result["verboten"] = call("POST", "/api/copy", {"source": "a", "destination": "b"}, token=token)[0]
        result["tags"] = call("GET", "/api/tags", token=token)[0]
        ok = (result["erkennen"][0] == 200 and result["ohne_schluessel"] == 401 and result["falscher_code"] == 403
              and result["koppeln"] == 200 and result["info"] == 200 and result["verboten"] == 404
              and bool(result["hardware"].get("summary")))
        result["ok"] = ok
    finally:
        server.shutdown()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if out:
        out.write_text(text, encoding="utf-8")
    elif sys.stdout is not None:
        print(text)
    return 0 if result.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="Aegis-KI-Rechner", description="Ægis KI-Rechner: rechnet für Ægis.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("AEGIS_RECHNER_PORT") or PORT))
    parser.add_argument("--host", default=os.environ.get("AEGIS_RECHNER_HOST") or "0.0.0.0")
    parser.add_argument("--ollama", default=None, help="Adresse von Ollama auf diesem PC (Standard 127.0.0.1:11434)")
    parser.add_argument("--hintergrund", action="store_true", help="Beim Anmelden: keine Statusseite öffnen")
    parser.add_argument("--selbsttest", nargs="?", const="", default=None, metavar="DATEI")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args(argv)
    if args.version:
        if sys.stdout is not None:
            print(__version__)
        return 0
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if args.selbsttest is not None:
        import tempfile

        return selftest(Path(tempfile.mkdtemp(prefix="aegis-rechner-test-")), Path(args.selbsttest) if args.selbsttest else None)
    _setup_logging(folder, quiet=args.hintergrund)
    page = f"http://127.0.0.1:{args.port}/"
    if _already_running(args.port):
        if not args.hintergrund:
            import webbrowser

            webbrowser.open(page)
        return 0
    rechner = Rechner(folder, port=args.port, ollama_url=args.ollama)
    try:
        server = make_server(rechner, args.host)
    except OSError as exc:
        _message_box(f"Der KI-Rechner kann Port {args.port} nicht öffnen ({exc}). Läuft dort ein anderes Programm?")
        return 1
    log.info("Ægis KI-Rechner %s auf Port %d (Ollama %s)", __version__, rechner.port, rechner.ollama_url)
    if not rechner.ollama_status()["online"] and rechner.start_ollama():
        log.info("Ollama gestartet")
    if not args.hintergrund:
        import webbrowser

        threading.Timer(0.6, webbrowser.open, args=(page,)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
