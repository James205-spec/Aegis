"""Ægis als Mac- und Windows-App: Backend, das nur lebt, solange die App offen ist.

Die Mac-App (``desktop/macos``) startet diesen Prozess beim Öffnen und beendet ihn beim Schließen. Unter Windows
startet ``aegis.windows_app`` dasselbe Backend im eigenen Prozess und zeigt es in einem App-Fenster von Edge.
Dabei gilt:

* Ægis lauscht ausschließlich auf ``127.0.0.1`` – von außen ist kein Port erreichbar.
* Jede Anfrage muss den Zugangsschlüssel tragen, den die App bei jedem Start neu erzeugt
  (Cookie ``aegis_desktop`` oder Kopfzeile ``X-Aegis-Desktop``). Andere Programme auf dem Mac
  oder Webseiten im Browser kommen damit nicht an Ægis heran.
* Stirbt die App (Absturz, „Sofort beenden“), beendet sich das Backend von selbst.
* Ein zweites Backend auf denselben Daten wird abgelehnt.

Start: ``python -m aegis.desktop`` mit den Umgebungsvariablen ``AEGIS_DATA_DIR``,
``AEGIS_DESKTOP_TOKEN``, optional ``AEGIS_PORT`` (Wunsch-Port), ``AEGIS_DESKTOP_PORT_FILE``
(dorthin wird der tatsächliche Port geschrieben) und ``AEGIS_PARENT_PID``.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

LOOPBACK_HOST = "127.0.0.1"
EXIT_ALREADY_RUNNING = 3
EXIT_BAD_CONFIG = 4
MIN_TOKEN_LENGTH = 32

log = logging.getLogger("aegis.desktop")


class DesktopError(Exception):
    def __init__(self, message: str, code: int = EXIT_BAD_CONFIG):
        super().__init__(message)
        self.code = code


def bind_loopback(preferred: int) -> socket.socket:
    """Bindet einen Socket an 127.0.0.1 – am Wunsch-Port, sonst an einem freien Port.

    Ein fester Port hält den Ursprung der Oberfläche stabil (Einstellungen im Browser-Speicher bleiben
    erhalten); ist er belegt, nimmt Ægis einen freien, statt nicht zu starten.
    """
    for port in ([preferred] if preferred else []) + [0]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind((LOOPBACK_HOST, port))
        except OSError as exc:
            sock.close()
            if exc.errno in (errno.EADDRINUSE, errno.EACCES) and port:
                log.info("Port %s ist belegt – nehme einen freien Port.", port)
                continue
            raise
        sock.listen(128)
        sock.set_inheritable(True)
        return sock
    raise DesktopError("Kein freier Port auf 127.0.0.1 gefunden.")  # pragma: no cover


def _lock_file(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # sperrt das erste Byte, bis der Prozess endet
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def acquire_lock(data_dir: Path):
    """Verhindert, dass zwei Backends gleichzeitig dieselben verschlüsselten Datenbanken öffnen."""
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(data_dir, 0o700)
    handle = open(data_dir / "desktop.lock", "a+")  # noqa: SIM115 – bleibt bis zum Prozessende offen
    try:
        _lock_file(handle)
    except OSError as exc:
        handle.close()
        raise DesktopError("Ægis läuft bereits mit diesen Daten.", EXIT_ALREADY_RUNNING) from exc
    if os.name == "nt":
        return handle  # unter Windows den gesperrten Inhalt nicht anfassen
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def write_port_file(path: str | None, port: int) -> None:
    if not path:
        return
    target = Path(path)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"port": port, "pid": os.getpid()}))
    os.replace(tmp, target)


def parent_alive(parent_pid: int) -> bool:
    if os.getppid() != parent_pid:
        return False  # neu zugeordnet (launchd) – die App gibt es nicht mehr
    try:
        os.kill(parent_pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch_parent(parent_pid: int, on_gone, interval: float = 1.0) -> threading.Thread:
    """Beendet das Backend, sobald die App verschwunden ist – auch nach einem Absturz."""
    def run() -> None:
        while parent_alive(parent_pid):
            time.sleep(interval)
        log.warning("Die Mac-App läuft nicht mehr – Ægis wird beendet.")
        on_gone()

    thread = threading.Thread(target=run, name="aegis-parent-watch", daemon=True)
    thread.start()
    return thread


def _hard_exit_later(seconds: float) -> None:
    def run() -> None:
        time.sleep(seconds)
        os._exit(0)
    threading.Thread(target=run, daemon=True).start()


def _use_bundled_certificates() -> None:
    """Die mitgelieferte Python-Laufzeit kennt die Zertifikate von macOS nicht – certifi verwenden."""
    try:
        import certifi
    except ImportError:  # pragma: no cover – kommt mit httpx
        return
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    try:
        return run()
    except DesktopError as exc:
        log.error("%s", exc)
        return exc.code


def prepare(token: str, data_dir: Path, preferred_port: int = 0):
    """Backend für eine App vorbereiten (noch nicht gestartet): Sperre, Socket auf 127.0.0.1, Server.

    Gibt ``(server, sock, lock, app)`` zurück. Gemeinsam für die Mac-App (eigener Prozess) und die Windows-App
    (Backend im Prozess der App)."""
    if len(token) < MIN_TOKEN_LENGTH:
        raise DesktopError("AEGIS_DESKTOP_TOKEN fehlt oder ist zu kurz.")
    # In der App gibt es keinen anderen Host als 127.0.0.1 – auch nicht per Umgebungsvariable
    if os.environ.get("AEGIS_HOST", LOOPBACK_HOST) != LOOPBACK_HOST:
        raise DesktopError("Die App lauscht nur auf 127.0.0.1.")
    data_dir = Path(data_dir).expanduser().resolve()
    _use_bundled_certificates()
    lock = acquire_lock(data_dir)

    import uvicorn

    from .app import create_app
    from .config import Config

    config = Config.from_env()
    config.data_dir = data_dir
    config.host = LOOPBACK_HOST
    config.desktop_token = token
    try:
        sock = bind_loopback(preferred_port)
    except BaseException:
        lock.close()
        raise
    config.port = sock.getsockname()[1]
    app = create_app(config)
    server = uvicorn.Server(uvicorn.Config(app, log_level="info", access_log=False, lifespan="on",
                                           timeout_graceful_shutdown=3, server_header=False))
    return server, sock, lock, app


def run() -> int:
    token = os.environ.get("AEGIS_DESKTOP_TOKEN", "")
    data_dir_raw = os.environ.get("AEGIS_DATA_DIR")
    if not data_dir_raw:
        raise DesktopError("AEGIS_DATA_DIR fehlt.")
    server, sock, lock, app = prepare(token, Path(data_dir_raw), int(os.environ.get("AEGIS_PORT") or 0))
    port = sock.getsockname()[1]

    def stop() -> None:
        server.should_exit = True
        _hard_exit_later(10)

    parent = os.environ.get("AEGIS_PARENT_PID")
    if parent and parent.isdigit():
        watch_parent(int(parent), stop)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: stop())

    write_port_file(os.environ.get("AEGIS_DESKTOP_PORT_FILE"), port)
    log.info("Ægis %s läuft für die Mac-App auf http://%s:%s (Daten: %s)", app.version, LOOPBACK_HOST, port, data_dir_raw)
    try:
        server.run(sockets=[sock])
    finally:
        lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
