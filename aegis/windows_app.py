"""Ægis als Windows-App: Backend im eigenen Prozess, Oberfläche in einem App-Fenster von Microsoft Edge.

Wie die Mac-App gilt:

* Ægis lauscht nur auf ``127.0.0.1`` – aus dem Netz ist kein Port erreichbar.
* Jede Anfrage braucht den Zugangsschlüssel, den die App bei jedem Start neu erzeugt. Das Fenster bekommt ihn über
  einen Einmal-Code (``/desktop/start``) als Cookie – der Schlüssel selbst steht nie in einer Adresse.
* Das Fenster läuft mit eigenem Edge-Profil (``%LOCALAPPDATA%\\Aegis\\fenster``), getrennt vom normalen Browser.
* Ist der KI-Rechner eingeschaltet (Standard, Einstellungen → KI-Rechner), läuft Ægis nach dem Schließen des Fensters
  unsichtbar weiter und startet beim Anmelden an Windows mit (``--hintergrund``): Der PC bleibt für Mac, Pi und
  iPhone erreichbar, nimmt ganze Chat-Läufe an und trainiert weiter – nativ, ohne eigenes Server-Programm. Ist er
  aus, endet Ægis mit dem Fenster – außer es arbeitet gerade etwas (Antwort, Recherche, Training, Auftrag eines
  KI-Mitarbeiters): Das läuft unsichtbar zu Ende, erst danach endet Ægis. Beim erneuten Öffnen geht es an der
  zuletzt offenen Stelle weiter.
* Ein zweiter Start öffnet ein Fenster zum laufenden Ægis: Er legt ``fenster.anfrage`` in den App-Ordner, das
  laufende Ægis öffnet daraufhin ein Fenster mit frischem Einmal-Code.

Start: ``pythonw.exe -m aegis.windows_app`` (Verknüpfung aus dem Installer). ``--hintergrund`` startet ohne Fenster
(Autostart). ``--update-lauf`` startet ohne Fenster, nur um nach Updates zu sehen (geplante Aufgabe „\\Aegis\\Updates
pruefen“, alle zwei Stunden): Läuft Ægis schon, endet es sofort; sonst endet es, sobald das Geräte-Update nichts mehr
zu tun hat – außer jemand öffnet währenddessen ein Fenster, dann ist es die normale App. ``--ohne-fenster`` startet nur das Backend (für den Test im Windows-Workflow) und schreibt den
Startlink in ``app.json``.
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

# --- Schutz vor halben Installationen (0.71.1) --------------------------------------------------------------------
# Läuft vor allen anderen Ægis-Imports und braucht nur die Standardbibliothek: Fehlt nach einem abgebrochenen Update
# eine Ægis-Datei, scheitert schon der nächste Import – bis 0.71.0 endete pythonw dann still, ohne Fenster und ohne
# Protokoll (9.12.2026: aegis/rechner/wache.py fehlte). Einzelheiten: aegis/geraete_update.py,
# „Abgebrochene Installation“.
INSTALL_RUNNING_MAX = 15 * 60   # so lange gilt „laeuft“ im Merker INSTALLIERT als laufende Installation
REPAIR_PAUSE = 20 * 60          # frühestens dann wird eine Reparatur wieder angeboten


def _program_dir() -> Path | None:
    """Programmordner der installierten App ({app}\\python\\pythonw.exe) – sonst (Entwicklung, Tests) ``None``."""
    exe = Path(sys.executable).resolve()
    return exe.parent.parent if exe.parent.name.lower() == "python" else None


def installer_running(folder: Path | None = None) -> bool:
    """Ist der Installer gerade dabei? Dann startet Ægis nicht: Ein Klick auf das Symbol oder der Autostart würde
    Dateien öffnen, die der Installer gleich ersetzt – er bräche ab. Das Tauschskript startet Ægis danach selbst."""
    folder = folder or _program_dir()
    if folder is None:
        return False
    marker = folder / "INSTALLIERT"
    try:
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
        age = time.time() - marker.stat().st_mtime
    except OSError:
        return False
    return text.startswith("laeuft") and -60 < age < INSTALL_RUNNING_MAX


def missing_aegis_file(exc: BaseException) -> bool:
    """Fehlt eine Ægis-Datei (statt einer fremden Bibliothek)?"""
    name = getattr(exc, "name", None) or ""
    return isinstance(exc, ImportError) and (name == "aegis" or name.startswith("aegis."))


def _app_home() -> Path:
    return Path(os.environ.get("AEGIS_APP_HOME") or os.path.join(os.environ.get("LOCALAPPDATA") or Path.home(),
                                                                 "Aegis"))


def last_good_setup(home_dir: Path | None = None) -> Path | None:
    """Der zuletzt erfolgreich installierte Installer, den das Geräte-Update aufhebt (``letztes-setup``)."""
    base = home_dir or _app_home()
    data = Path(os.environ.get("AEGIS_DATA_DIR") or base / "data")
    found = sorted((data / "geraete-update" / "letztes-setup").glob("Aegis-Setup-*.exe"))
    return found[-1] if found else None


def repair_script(setup: Path, folder: Path, log_file: Path) -> str:
    """PowerShell: Installer still mit Administratorrechten (einmal Nachfrage), danach Ægis wieder öffnen."""
    def q(value: object) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    return (
        "$ErrorActionPreference = 'Continue'\n"
        "try {\n"
        f"  $p = Start-Process -FilePath {q(setup)} -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"
        f"('/LOG=\"' + {q(log_file)} + '\"') -Verb RunAs -Wait -PassThru\n"
        "  if ($p.ExitCode -eq 0) {\n"
        f"    Start-Process -FilePath {q(folder / 'python' / 'pythonw.exe')} -ArgumentList '-I','-m','aegis.windows_app' "
        f"-WorkingDirectory {q(folder)}\n"
        "  }\n"
        "} catch { }\n")


def broken_install(exc: BaseException, quiet: bool = False) -> None:
    """Ægis ist unvollständig installiert: ins Protokoll schreiben, Bescheid geben und – wenn das Geräte-Update den
    zuletzt erfolgreich installierten Installer aufgehoben hat – auf Wunsch damit reparieren. Danach holt sich Ægis
    den Stand des Pi wieder selbst."""
    import traceback

    base = _app_home()
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    folder = _program_dir()
    logs = base / "logs"
    with_log = logs / "backend.log"
    try:
        logs.mkdir(parents=True, exist_ok=True)
        with open(with_log, "a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} ERROR aegis.windows: Ægis ist unvollständig "
                         f"installiert (Programmordner {folder}):\n{detail}\n")
    except OSError:
        pass
    if quiet or os.name != "nt" or folder is None:
        return
    import ctypes

    missing = getattr(exc, "name", "") or "?"
    setup = last_good_setup(base)
    stamp = base / "reparatur.json"
    try:
        recent = time.time() - float(json.loads(stamp.read_text(encoding="utf-8")).get("am") or 0) < REPAIR_PAUSE
    except (OSError, ValueError, AttributeError):
        recent = False
    head = ("Ægis ist auf diesem PC unvollständig installiert – vermutlich wurde ein Update mittendrin "
            f"abgebrochen (es fehlt ein Teil von {missing}).")
    if setup and not recent:
        answer = ctypes.windll.user32.MessageBoxW(
            None, f"{head}\n\nJetzt mit dem zuletzt funktionierenden Installer reparieren ({setup.name})? Windows "
                  "fragt dazu einmal nach Administratorrechten. Deine Daten bleiben, wie sie sind; danach holt sich "
                  "Ægis den neuesten Stand wieder selbst vom Pi.", "Ægis", 0x4 | 0x30 | 0x10000)
        if answer == 6:  # Ja
            try:
                stamp.write_text(json.dumps({"am": time.time(), "setup": str(setup)}), encoding="utf-8")
                shell = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "WindowsPowerShell" / \
                    "v1.0" / "powershell.exe"
                subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                  "-WindowStyle", "Hidden", "-Command",
                                  repair_script(setup, folder, base / "data" / "geraete-update" / "setup.log")],
                                 creationflags=0x08000000 | 0x00000200, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        return
    ctypes.windll.user32.MessageBoxW(
        None, f"{head}\n\nBitte den neuesten Ægis-Installer noch einmal ausführen – deine Daten bleiben erhalten.\n\n"
              f"Einzelheiten: {with_log}", "Ægis", 0x10 | 0x10000)


WINDOW_REQUEST_MAX = 15 * 60    # so lange gilt eine Fenster-Anfrage, die noch kein laufendes Ægis abgeholt hat


def window_request_file(home_dir: Path | None = None) -> Path:
    """``fenster.anfrage``: Ein zweiter Start bittet das laufende Ægis um ein Fenster (siehe ``open_request``)."""
    return (home_dir or _app_home()) / "fenster.anfrage"


def remember_window_wish(home_dir: Path | None = None) -> None:
    """Start von Hand, während der Installer läuft: Ægis darf jetzt nicht starten – aber der Wunsch nach einem Fenster
    bleibt liegen, und das Ægis, das nach dem Update startet, öffnet es (0.72.1). Bis dahin passierte beim Klick auf
    das Symbol einfach nichts, und nach dem Update lief Ægis unsichtbar im Hintergrund."""
    try:
        target = window_request_file(home_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def take_window_request(home_dir: Path | None = None) -> bool:
    """Beim Start: Liegt eine frische Fenster-Anfrage, die noch niemand abgeholt hat? Dann will jemand ein Fenster –
    auch wenn dieses Ægis unsichtbar startet (Autostart, Update-Lauf, Neustart nach einem Update). Die Anfrage wird
    abgeholt; eine alte (Absturz vor Tagen) zählt nicht."""
    target = window_request_file(home_dir)
    try:
        fresh = time.time() - target.stat().st_mtime < WINDOW_REQUEST_MAX
    except OSError:
        return False
    target.unlink(missing_ok=True)
    return fresh


if __name__ == "__main__" and installer_running():
    if "--hintergrund" not in sys.argv and "--update-lauf" not in sys.argv:
        remember_window_wish()  # das Fenster kommt, sobald Ægis nach dem Update wieder läuft
    sys.exit(0)  # der Installer ersetzt gerade die Dateien – das Tauschskript startet Ægis danach selbst

try:
    from .desktop import EXIT_ALREADY_RUNNING, LOOPBACK_HOST, DesktopError, prepare
    from .rechner import eingebaut as rechner_eingebaut
except ImportError as _exc:
    if __name__ == "__main__" and missing_aegis_file(_exc):
        broken_install(_exc, quiet="--update-lauf" in sys.argv)
        sys.exit(1)
    raise

log = logging.getLogger("aegis.windows")
IDLE_SECONDS = 180          # ohne Edge-Fenster (anderer Browser): Ende nach 3 Minuten ohne Anfrage
EARLY_EXIT_SECONDS = 15     # endet der Browser so schnell, hat er das Fenster an einen anderen Prozess übergeben
CHECK_SECONDS = 10         # so oft fragt die App nach KI-Rechner und Hintergrundarbeit
UPDATE_RUN_MAX = 6 * 3600  # „--update-lauf“ endet spätestens nach sechs Stunden (ein Bau dauert rund 15 Minuten)
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def home() -> Path:
    base = os.environ.get("AEGIS_APP_HOME") or os.path.join(os.environ.get("LOCALAPPDATA") or Path.home(), "Aegis")
    return Path(base)


def data_dir() -> Path:
    return Path(os.environ.get("AEGIS_DATA_DIR") or home() / "data")


def run_file() -> Path:
    return home() / "app.json"


def open_request() -> Path:
    return home() / "fenster.anfrage"


def stays_in_background() -> bool:
    """Läuft Ægis ohne Fenster weiter? Ja, solange der KI-Rechner eingeschaltet ist (Einstellung nur dieses PCs)."""
    try:
        manager = rechner_eingebaut.manager() or rechner_eingebaut.Eingebaut(home())
        return manager.settings()["enabled"]
    except Exception:  # noqa: BLE001
        return False


def setup_logging() -> None:
    folder = home() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / "backend.log", maxBytes=2_000_000, backupCount=3,
                                                   encoding="utf-8")
    handlers: list[logging.Handler] = [handler]
    if sys.stdout is not None and getattr(sys.stdout, "isatty", lambda: False)():
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers, force=True)


def find_browser() -> str:
    """Edge (auf jedem Windows 10/11 vorhanden), sonst Chrome – beide können ein Fenster ohne Browserleiste."""
    override = os.environ.get("AEGIS_BROWSER")
    if override:
        return override if override == "-" or Path(override).exists() else ""
    roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for rel in (("Microsoft", "Edge", "Application", "msedge.exe"), ("Google", "Chrome", "Application", "chrome.exe")):
        for root in roots:
            if root and Path(root, *rel).exists():
                return str(Path(root, *rel))
    for name in ("msedge", "chrome", "microsoft-edge", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def open_window(url: str) -> subprocess.Popen | None:
    browser = find_browser()
    if not browser or browser == "-":
        if browser != "-":
            import webbrowser

            webbrowser.open(url)
        return None
    profile = home() / "fenster"
    profile.mkdir(parents=True, exist_ok=True)
    args = [browser, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--disable-sync", "--disable-features=msEdgeStartupBoost,msImplicitSignin", "--window-size=1360,900"]
    return subprocess.Popen(args, close_fds=True)  # noqa: S603


def _message(text: str) -> None:
    log.error("%s", text)
    if os.name == "nt" and "--ohne-fenster" not in sys.argv:
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "Ægis", 0x10)
        except Exception:  # noqa: BLE001 – ohne Oberfläche reicht das Protokoll
            pass


def _running_port() -> int:
    try:
        info = json.loads(run_file().read_text(encoding="utf-8"))
        port = int(info.get("port") or 0)
        with urllib.request.urlopen(f"http://{LOOPBACK_HOST}:{port}/api/health", timeout=2):  # noqa: S310
            pass
    except Exception as exc:  # noqa: BLE001 – 403 heißt: Ægis läuft (ohne Schlüssel)
        if getattr(exc, "code", 0) == 403:
            return port
        return 0
    return port


def _write_run_file(data: dict) -> None:
    target = run_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, target)


def _no_console() -> None:
    """pythonw.exe (Startmenü) hat weder stdout noch stderr. uvicorn und andere Bibliotheken schreiben aber dorthin
    bzw. fragen ``isatty()`` – ohne Ersatz bricht der Start sofort ab, ohne Meldung."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 – lebt so lange wie Ægis


def main(argv: list[str] | None = None) -> int:
    _no_console()
    parser = argparse.ArgumentParser(prog="Ægis")
    parser.add_argument("--ohne-fenster", action="store_true", help="nur das Backend starten (Test)")
    parser.add_argument("--hintergrund", action="store_true", help="ohne Fenster starten (Autostart beim Anmelden)")
    parser.add_argument("--update-lauf", action="store_true",
                        help="unsichtbar nach Updates sehen und danach wieder enden (geplante Aufgabe)")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    setup_logging()
    try:
        return _main(args)
    except Exception as exc:  # noqa: BLE001 – ohne Konsole sähe man sonst nichts
        if missing_aegis_file(exc):
            broken_install(exc, quiet=args.update_lauf)  # fehlt eine Ægis-Datei: Reparatur anbieten statt Rätsel
            return 1
        log.exception("Ægis ließ sich nicht starten")
        if args.update_lauf:
            return 1  # im Hintergrund kein Meldungsfenster – alle zwei Stunden eins wäre schlimmer als keins
        _message(f"Ægis ließ sich nicht starten: {exc}\n\nEinzelheiten stehen im Protokoll unter "
                 f"{home() / 'logs' / 'backend.log'}.")
        return 1


def _main(args: argparse.Namespace) -> int:
    os.environ[rechner_eingebaut.ENV] = str(home())  # KI-Rechner in den Einstellungen (nur in der Windows-App)
    if args.update_lauf:
        from .geraete_update import UPDATE_RUN_ENV

        os.environ[UPDATE_RUN_ENV] = "1"  # das Geräte-Update legt gleich los statt nach anderthalb Minuten
        if not args.ohne_fenster and stays_in_background():
            # KI-Rechner an: Dann gehört Ægis ohnehin in den Hintergrund. Das Tauschskript startet nach einem Update
            # ohne offenes Fenster mit „--update-lauf“. Früher startete der Installer zusätzlich „--hintergrund“, seit
            # 0.72.1 nicht mehr (siehe aegis-windows.iss) – ohne das hier wäre der KI-Rechner bald wieder aus.
            args.hintergrund, args.update_lauf = True, False
    token = secrets.token_urlsafe(32)
    try:
        server, sock, lock, app = prepare(token, data_dir(), args.port or int(os.environ.get("AEGIS_PORT") or 48080))
    except DesktopError as exc:
        if args.update_lauf:
            log.info("Update-Lauf: %s", "Ægis läuft schon und sieht selbst nach" if exc.code == EXIT_ALREADY_RUNNING
                     else exc)
            return 0 if exc.code == EXIT_ALREADY_RUNNING else exc.code
        if exc.code == EXIT_ALREADY_RUNNING:
            port = _running_port()
            for _ in range(60):  # startet gerade (z. B. Autostart oder Installer kurz vorher): kurz warten
                if port:
                    break
                time.sleep(0.5)
                port = _running_port()
            if port and args.hintergrund:
                return 0  # läuft schon (z. B. Autostart nach einem Start von Hand)
            if port and not args.ohne_fenster:
                _ask_running_for_window(port)
                return 0
        _message(str(exc))
        return exc.code
    port = sock.getsockname()[1]
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="aegis-backend", daemon=True)
    thread.start()
    for _ in range(600):
        if server.started or not thread.is_alive():
            break
        time.sleep(0.1)
    if not server.started:
        lock.close()
        if args.update_lauf:
            log.error("Update-Lauf: Backend startete nicht")
            return 1
        _message("Ægis ließ sich nicht starten. Einzelheiten stehen im Protokoll unter "
                 f"{home() / 'logs' / 'backend.log'}.")
        return 1
    start = f"http://{LOOPBACK_HOST}:{port}/desktop/start?code={app.state.new_desktop_code()}"
    info = {"port": port, "pid": os.getpid(), "started": time.time(), "version": app.version}
    if args.ohne_fenster:
        info["start"] = start  # nur für den Test – die Datei liegt im eigenen Benutzerordner
    # Fenster-Anfrage abholen, bevor app.json steht: Bis 0.72.0 wurde sie erst danach gelöscht. Startete nach einem
    # Update ein zweites Ægis (mit Fenster) gleichzeitig mit diesem, fand es den Port, legte die Anfrage ab – und dieses
    # Ægis löschte sie gleich wieder. Es kam kein Fenster, Ægis lief unsichtbar (9.12.2026).
    wanted = False if args.ohne_fenster else take_window_request(home())
    _write_run_file(info)
    threading.Thread(target=_start_rechner, name="ki-rechner", daemon=True).start()
    log.info("Ægis %s läuft als Windows-App auf http://%s:%s (Daten: %s)", app.version, LOOPBACK_HOST, port,
             data_dir())
    try:
        if args.ohne_fenster:
            while thread.is_alive():
                thread.join(1)
        else:
            hidden = (args.hintergrund or args.update_lauf) and not wanted
            if wanted and (args.hintergrund or args.update_lauf):
                log.info("Fenster geöffnet (Anfrage von vorher, etwa ein Klick während des Updates).")
            _watch_window(None if hidden else open_window(start), app, thread,
                          background=args.hintergrund, port=port, update_run=args.update_lauf and not wanted)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join(10)
        lock.close()
        try:
            run_file().unlink()
        except OSError:
            pass
    return 0


def _start_rechner() -> None:
    """Den eingebauten KI-Rechner so einstellen, wie in den Einstellungen gewählt (Standard: an). Er läuft als
    eigener Prozess weiter, wenn das Fenster zugeht – Mac, Pi und iPhone rechnen weiter auf dem PC."""
    try:
        manager = rechner_eingebaut.manager()
        if manager is not None:
            manager.apply()
    except Exception:  # noqa: BLE001 – Ægis läuft auch ohne KI-Rechner
        log.exception("KI-Rechner ließ sich nicht einstellen")


def _ask_running_for_window(port: int, wait: float = 6.0) -> None:
    """Zweiter Start: das laufende Ægis bitten, ein Fenster mit frischem Einmal-Code zu öffnen (der Zugangsschlüssel
    wechselt mit jedem Start – ein Fenster aus einem älteren Lauf käme sonst nicht hinein)."""
    request = open_request()
    try:
        request.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        request = None
    deadline = time.monotonic() + wait
    while request is not None and time.monotonic() < deadline:
        if not request.exists():
            return  # abgeholt – das laufende Ægis öffnet das Fenster
        time.sleep(0.2)
    if request is not None:
        request.unlink(missing_ok=True)
    open_window(f"http://{LOOPBACK_HOST}:{port}/")  # älteres Ægis ohne Anfrage-Datei: das Profil hat das Cookie


def _background_work(app) -> list[str]:
    """Was gerade arbeitet (Antwort, Recherche, Training, KI-Mitarbeiter) – dann bleibt Ægis ohne Fenster an."""
    try:
        from .selfupdate import background_work

        return background_work(app.state)
    except Exception:  # noqa: BLE001
        log.debug("Hintergrund-Prüfung", exc_info=True)
        return []


def _update_settled(app) -> bool:
    try:
        from .geraete_update import update_settled

        return update_settled(app.state.core)
    except Exception:  # noqa: BLE001
        log.debug("Update-Lauf: Stand unbekannt", exc_info=True)
        return True


def _watch_window(proc: subprocess.Popen | None, app, thread: threading.Thread, background: bool = False,
                  port: int = 0, update_run: bool = False) -> None:
    """Läuft, solange das Fenster offen ist – oder, mit eingeschaltetem KI-Rechner, ohne Fenster im Hintergrund weiter.
    Wird das Fenster geschlossen, während etwas arbeitet (Antwort, Recherche, Training, Auftrag), läuft das zu Ende.
    Ohne eigenes Fenster (anderer Browser) und ohne Hintergrund: bis drei Minuten lang niemand mehr fragt.

    ``update_run`` (``--update-lauf``): unsichtbar, endet, sobald das Geräte-Update nichts mehr zu tun hat und auch
    sonst nichts arbeitet. Öffnet jemand währenddessen ein Fenster, gilt ab da alles wie bei einer normalen App."""
    opened = time.monotonic()
    last_check, keep = 0.0, background or (stays_in_background() and not update_run)
    work: list[str] = []
    app.state.fenster_offen = proc is not None
    while thread.is_alive():
        time.sleep(1)
        # Für das Geräte-Update: Kommt Ægis nach dem Austausch mit Fenster zurück oder unsichtbar?
        app.state.fenster_offen = proc is not None and proc.poll() is None
        if open_request().exists():  # zweiter Start über das Startmenü: Fenster öffnen
            open_request().unlink(missing_ok=True)
            update_run = False
            if port:
                proc = open_window(f"http://{LOOPBACK_HOST}:{port}/desktop/start?code={app.state.new_desktop_code()}")
                opened = time.monotonic()
                app.state.last_request = time.monotonic()
                log.info("Fenster geöffnet (zweiter Start).")
            continue
        if time.monotonic() - last_check > CHECK_SECONDS:
            last_check, keep = time.monotonic(), stays_in_background() and not update_run
            work = [] if keep or proc is not None else _background_work(app)
        if update_run and proc is None:
            if time.monotonic() - opened > UPDATE_RUN_MAX:
                log.info("Update-Lauf endet nach der Höchstdauer.")
                return
            if work or not _update_settled(app):
                app.state.last_request = time.monotonic()
                continue
            if time.monotonic() - getattr(app.state, "last_request", opened) > IDLE_SECONDS:
                log.info("Update-Lauf fertig – Ægis endet wieder.")
                return
            continue
        if proc is not None:
            if proc.poll() is None:
                continue
            if time.monotonic() - opened > EARLY_EXIT_SECONDS:
                if keep:
                    log.info("Fenster geschlossen – Ægis läuft im Hintergrund weiter (KI-Rechner ist an).")
                    proc = None
                    continue
                work = _background_work(app)
                if work:
                    log.info("Fenster geschlossen – Ægis arbeitet im Hintergrund zu Ende (%s).", ", ".join(work))
                    app.state.last_request = time.monotonic()
                    proc = None
                    continue
                log.info("Fenster geschlossen – Ægis wird beendet.")
                return
            proc = None  # an einen anderen Browser-Prozess übergeben: ab jetzt nach Ruhe beenden
        if keep:
            continue
        if work:  # arbeitet noch: zählt wie eine Anfrage – erst drei Minuten nach dem Ende wird beendet
            app.state.last_request = time.monotonic()
            continue
        if time.monotonic() - getattr(app.state, "last_request", opened) > IDLE_SECONDS:
            log.info("Seit %s Sekunden keine Anfrage – Ægis wird beendet.", IDLE_SECONDS)
            return


if __name__ == "__main__":
    sys.exit(main())
