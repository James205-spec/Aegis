"""Shell-Sitzungen in einem Pseudo-Terminal – auf dem Gerät, auf dem Ægis läuft.

* Linux/macOS: ``pty`` (vollwertig: Farben, ``vim``, ``htop``, Strg+C, Fenstergröße).
* Windows: ``pywinpty`` (ConPTY, PowerShell). Fehlt das Paket, eine Zeilen-Shell (``cmd.exe`` über Pipes); die
  Oberfläche übernimmt dann Zeileneingabe und Echo (``mode == "pipe"``).

Die Ausgabe landet in einem Ringpuffer (``MAX_BUFFER`` Zeichen) mit fortlaufender Stelle (``end``): Die Oberfläche holt
sie per ``GET …/ausgabe?ab=<stelle>`` als NDJSON-Strom und setzt nach einem Abbruch genau dort wieder an. Wird das
Fenster geschlossen, läuft die Sitzung weiter; nach ``IDLE_SECONDS`` ohne Fenster beendet Ægis sie.

Sicherheit: nur Administratoren, erst nach dem Anmeldepasswort (``unlock``, gilt ``UNLOCK_SECONDS`` für diese
Anmeldung), jede Sitzung kommt ins Protokoll. Die Shell erbt keine Ægis-Geheimnisse aus der Umgebung (``_env``). Auf
dem Pi läuft sie als geschützter Dienstnutzer ``aegis`` (kein ``sudo``, nur das Datenverzeichnis beschreibbar) – volle
Rechte gibt es über einen gespeicherten Server ``127.0.0.1`` mit dem eigenen Konto.
"""
from __future__ import annotations

import asyncio
import codecs
import logging
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

log = logging.getLogger(__name__)

MAX_BUFFER = 400_000  # Zeichen Verlauf je Sitzung
MAX_SESSIONS = 8  # je Nutzer
IDLE_SECONDS = 12 * 3600  # ohne offenes Fenster
GONE_SECONDS = 600  # beendete Sitzung bleibt so lange abrufbar (letzte Ausgabe, Exit-Code)
UNLOCK_SECONDS = 8 * 3600
MAX_INPUT = 64_000
IS_WINDOWS = sys.platform == "win32"

# Ægis-Eingabeaufforderung: Akzentblau, Nutzer@Gerät gedimmt, Ordner violett
_ZSH_PROMPT = "%F{45}ægis%f %F{244}%n@%m%f %F{141}%~%f %F{45}❯%f "
_BASH_PROMPT = (r"\[\e[38;2;79;209;255m\]ægis\[\e[0m\] \[\e[38;5;244m\]\u@\h\[\e[0m\] "
                r"\[\e[38;2;167;139;250m\]\w\[\e[0m\] \[\e[38;2;79;209;255m\]❯\[\e[0m\] ")


class TerminalError(Exception):
    pass


def terminal_dir(core: "Core") -> Path:
    path = core.config.data_dir / "terminal"
    path.mkdir(parents=True, exist_ok=True)
    return path


def shell_allowed(core: "Core", user: dict | None) -> bool:
    """Darf dieser Nutzer eine echte Shell öffnen? Nur Admins, und nur, solange der Admin sie nicht abgeschaltet hat."""
    return bool(user) and user.get("role") == "admin" and core.get("terminal_shell") != "aus"


def available_mode() -> str:
    if not IS_WINDOWS:
        return "pty"
    try:
        import winpty  # noqa: F401
        return "conpty"
    except Exception:  # noqa: BLE001 – Paket fehlt oder lädt nicht: Zeilen-Shell
        return "pipe"


# --- Entsperren (je Anmeldung) ------------------------------------------------------------------------------------
def _unlocks(core: "Core") -> dict:
    return core.__dict__.setdefault("_terminal_unlocks", {})


def unlocked(core: "Core", session_key: str) -> bool:
    until = _unlocks(core).get(session_key, 0)
    return until > time.time()


def unlock(core: "Core", session_key: str) -> float:
    until = time.time() + UNLOCK_SECONDS
    store = _unlocks(core)
    for key, value in list(store.items()):
        if value < time.time():
            store.pop(key, None)
    store[session_key] = until
    return until


def lock(core: "Core", session_key: str) -> None:
    _unlocks(core).pop(session_key, None)


# --- eine Sitzung -------------------------------------------------------------------------------------------------
class Session:
    def __init__(self, user_id: int, kind: str, label: str, cols: int, rows: int, host_id: str = ""):
        self.id = secrets.token_urlsafe(9)
        self.token = secrets.token_urlsafe(24)  # für „run“ aus der Shell (bin/run → /api/terminal/run)
        self.user_id = user_id
        self.kind = kind  # shell | ssh | befehl
        self.label = label
        self.host_id = host_id
        self.cols, self.rows = cols, rows
        self.mode = "pty"
        self.created_at = time.time()
        self.seen_at = time.time()
        self.attached = 0
        self.exit_code: int | None = None
        self.ended_at: float | None = None
        self._chunks: list[str] = []
        self._base = 0  # Stelle des ersten Zeichens in _chunks
        self._size = 0
        self._lock = threading.Lock()
        self._waiters: set[asyncio.Future] = set()
        self._loop = asyncio.get_running_loop()
        self._proc: subprocess.Popen | None = None
        self._fd: int | None = None
        self._winpty = None

    # Ausgabe ----------------------------------------------------------------------------------------------------
    @property
    def end(self) -> int:
        return self._base + self._size

    def feed(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            # kleine Häppchen zusammenlegen (eine Taste = ein Stück): hält die Liste kurz
            if self._chunks and len(self._chunks[-1]) < 4096:
                self._chunks[-1] += text
            else:
                self._chunks.append(text)
            self._size += len(text)
            while self._size > MAX_BUFFER and len(self._chunks) > 1:
                gone = self._chunks.pop(0)
                self._size -= len(gone)
                self._base += len(gone)
        try:
            self._loop.call_soon_threadsafe(self._wake)
        except RuntimeError:  # Ereignisschleife schon beendet (Herunterfahren)
            pass

    def _wake(self) -> None:
        for fut in self._waiters:
            if not fut.done():
                fut.set_result(None)
        self._waiters.clear()

    def read_from(self, offset: int) -> tuple[int, str]:
        """Ausgabe ab ``offset`` – liegt die Stelle schon außerhalb des Puffers, ab dem ältesten Zeichen."""
        with self._lock:
            end = self.end
            start = max(offset, self._base)
            if start >= end:
                return end, ""
            # von hinten bis zur Stelle sammeln: meist sind das ein, zwei frische Stücke statt des ganzen Puffers
            parts: list[str] = []
            pos = end
            for chunk in reversed(self._chunks):
                parts.append(chunk)
                pos -= len(chunk)
                if pos <= start:
                    break
            parts.reverse()
            return end, "".join(parts)[start - pos:]

    async def wait(self, offset: int, timeout: float) -> None:
        if self.end > offset or self.ended_at is not None:
            return
        fut = self._loop.create_future()
        self._waiters.add(fut)
        try:
            await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            self._waiters.discard(fut)

    def _ended(self, code: int | None) -> None:
        self.exit_code = code if code is not None else -1
        self.ended_at = time.time()
        try:
            self._loop.call_soon_threadsafe(self._wake)
        except RuntimeError:
            pass

    # Prozess ----------------------------------------------------------------------------------------------------
    def start(self, argv: list[str], env: dict, cwd: str, mode: str) -> None:
        self.mode = mode
        if mode == "pty":
            self._start_pty(argv, env, cwd)
        elif mode == "conpty":
            self._start_conpty(argv, env, cwd)
        else:
            self._start_pipe(argv, env, cwd)

    def _start_pty(self, argv: list[str], env: dict, cwd: str) -> None:
        import fcntl
        import pty
        import termios

        master, slave = pty.openpty()
        self._set_size(slave, self.cols, self.rows)

        def child_setup() -> None:  # läuft im Kindprozess nach setsid(): Pseudo-Terminal als Steuerterminal
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        try:
            self._proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
                                          start_new_session=True, preexec_fn=child_setup, close_fds=True)
        finally:
            os.close(slave)
        self._fd = master
        threading.Thread(target=self._read_fd, name=f"terminal-{self.id}", daemon=True).start()

    def _read_fd(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                data = os.read(self._fd, 65536)
            except OSError:  # EIO: Shell beendet
                break
            if not data:
                break
            self.feed(decoder.decode(data))
        self.feed(decoder.decode(b"", final=True))
        code = self._proc.wait() if self._proc else None
        try:
            os.close(self._fd)
        except OSError:
            pass
        self._ended(code)

    def _start_conpty(self, argv: list[str], env: dict, cwd: str) -> None:  # pragma: no cover – nur Windows
        from winpty import PtyProcess

        self._winpty = PtyProcess.spawn(list(argv), cwd=cwd, env=env,
                                        dimensions=(self.rows, self.cols))

        def reader() -> None:
            while True:
                try:
                    data = self._winpty.read(65536)
                except EOFError:
                    break
                except Exception:  # noqa: BLE001
                    if not self._winpty.isalive():
                        break
                    time.sleep(0.05)
                    continue
                if data:
                    self.feed(data if isinstance(data, str) else data.decode("utf-8", "replace"))
            self._ended(getattr(self._winpty, "exitstatus", None))

        threading.Thread(target=reader, name=f"terminal-{self.id}", daemon=True).start()

    def _start_pipe(self, argv: list[str], env: dict, cwd: str) -> None:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      cwd=cwd, env=env, creationflags=flags, bufsize=0)

        def reader() -> None:
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while True:
                data = self._proc.stdout.read1(65536) if hasattr(self._proc.stdout, "read1") \
                    else self._proc.stdout.read(4096)
                if not data:
                    break
                self.feed(decoder.decode(data).replace("\r\n", "\n").replace("\n", "\r\n"))
            self._ended(self._proc.wait())

        threading.Thread(target=reader, name=f"terminal-{self.id}", daemon=True).start()

    @staticmethod
    def _set_size(fd: int, cols: int, rows: int) -> None:
        import fcntl
        import struct
        import termios

        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def write(self, data: str) -> None:
        if self.ended_at is not None:
            raise TerminalError("Die Sitzung ist beendet.")
        if self.mode == "pty" and self._fd is not None:
            raw = data.encode("utf-8", "replace")
            while raw:
                written = os.write(self._fd, raw)
                raw = raw[written:]
        elif self.mode == "conpty" and self._winpty is not None:  # pragma: no cover
            self._winpty.write(data)
        elif self._proc and self._proc.stdin:
            self._proc.stdin.write(data.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8", "replace"))
            self._proc.stdin.flush()

    def resize(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        if self.ended_at is not None:
            return
        try:
            if self.mode == "pty" and self._fd is not None:
                self._set_size(self._fd, cols, rows)
            elif self.mode == "conpty" and self._winpty is not None:  # pragma: no cover
                self._winpty.setwinsize(rows, cols)
        except OSError:
            pass

    def close(self) -> None:
        if self.ended_at is not None:
            return
        try:
            if self._winpty is not None:  # pragma: no cover
                self._winpty.terminate(force=True)
            elif self._proc is not None:
                if IS_WINDOWS:  # pragma: no cover
                    self._proc.kill()
                else:
                    try:
                        os.killpg(self._proc.pid, signal.SIGHUP)
                    except ProcessLookupError:
                        pass
                    threading.Timer(2.0, self._force_kill).start()
        except OSError:
            pass

    def _force_kill(self) -> None:
        if self.ended_at is None and self._proc is not None and not IS_WINDOWS:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def out(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "mode": self.mode, "host_id": self.host_id,
                "created_at": self.created_at, "running": self.ended_at is None, "exit_code": self.exit_code,
                "end": self.end, "cols": self.cols, "rows": self.rows}


# --- Verwaltung ---------------------------------------------------------------------------------------------------
def registry(core: "Core") -> dict[str, Session]:
    return core.__dict__.setdefault("_terminal_sessions", {})


def by_token(core: "Core", token: str) -> Session | None:
    if not token:
        return None
    for session in registry(core).values():
        if session.ended_at is None and secrets.compare_digest(session.token, token):
            return session
    return None


def tidy(core: "Core") -> None:
    """Räumt auf: beendete Sitzungen nach ``GONE_SECONDS``, verwaiste (kein Fenster) nach ``IDLE_SECONDS``."""
    t = time.time()
    for sid, session in list(registry(core).items()):
        if session.ended_at is not None and t - session.ended_at > GONE_SECONDS:
            registry(core).pop(sid, None)
        elif session.ended_at is None and not session.attached and t - session.seen_at > IDLE_SECONDS:
            log.info("Terminal-Sitzung %s ohne Fenster beendet", sid)
            session.close()


def list_for(core: "Core", user: dict) -> list[Session]:
    tidy(core)
    return sorted((s for s in registry(core).values() if s.user_id == user["id"]), key=lambda s: s.created_at)


def get(core: "Core", user: dict, session_id: str) -> Session:
    session = registry(core).get(session_id)
    if not session or session.user_id != user["id"]:
        raise TerminalError("Diese Terminal-Sitzung gibt es nicht mehr.")
    return session


def _clean_env(core: "Core", session: Session, bin_dir: Path) -> dict:
    """Umgebung der Shell: wie die von Ægis, aber ohne dessen Geheimnisse (Desktop-Schlüssel, Hauptschlüssel …)."""
    secret_keys = {"CREDENTIALS_DIRECTORY", "NOTIFY_SOCKET", "LISTEN_FDS", "LISTEN_PID", "LISTEN_FDNAMES",
                   "INVOCATION_ID", "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"}
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("AEGIS_") and k.upper() not in secret_keys}
    path = env.get("PATH") or os.defpath
    extra = [str(bin_dir)]
    if sys.platform == "darwin":  # Die Mac-App startet mit knappem PATH – Homebrew dazu
        extra += [p for p in ("/opt/homebrew/bin", "/usr/local/bin") if Path(p).is_dir() and p not in path.split(":")]
    env["PATH"] = os.pathsep.join(extra + [path])
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["TERM_PROGRAM"] = "Aegis"
    if not IS_WINDOWS and not any(env.get(k, "").lower().endswith(("utf-8", "utf8")) for k in ("LC_ALL", "LC_CTYPE", "LANG")):
        env["LANG"] = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    if not env.get("HOME") and not IS_WINDOWS:
        env["HOME"] = str(core.config.data_dir)
    env["AEGIS_TERMINAL"] = "1"
    env["AEGIS_TERMINAL_TOKEN"] = session.token
    env["AEGIS_TERMINAL_URL"] = own_url(core)
    return env


def own_url(core: "Core") -> str:
    host = core.config.host
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{core.config.port}"


def _home(env: dict, core: "Core") -> str:
    for candidate in (env.get("HOME"), env.get("USERPROFILE"), str(core.config.data_dir)):
        if candidate and Path(candidate).is_dir():
            return candidate
    return str(core.config.data_dir)


def _shell_argv(core: "Core", mode: str, env: dict) -> list[str]:
    from . import hosts

    folder = terminal_dir(core)
    if mode == "pipe":  # pragma: no cover – nur Windows ohne pywinpty
        return [os.environ.get("COMSPEC", "cmd.exe"), "/Q", "/K", "chcp 65001 >NUL"]
    if mode == "conpty":  # pragma: no cover – nur Windows
        profile = hosts.write_powershell_profile(core)
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"
        # -File statt -Command ". '…'": pywinpty setzt die Befehlszeile neu zusammen, dabei landeten die
        # Anführungszeichen im Befehl und PowerShell gab den Pfad nur als Text aus (run fehlte, 0.73.1).
        return [exe, "-NoLogo", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(profile)]
    shell = os.environ.get("SHELL") or ""
    if not shell or not Path(shell).exists() or shell.endswith(("nologin", "false")):
        shell = shutil.which("bash") or shutil.which("zsh") or "/bin/sh"
    name = Path(shell).name
    if name == "zsh":
        zdot = folder / "zsh"
        zdot.mkdir(exist_ok=True)
        home = env.get("HOME", "")
        (zdot / ".zshenv").write_text(f'[ -f "{home}/.zshenv" ] && ZDOTDIR="{home}" source "{home}/.zshenv"\n',
                                      encoding="utf-8")
        (zdot / ".zshrc").write_text(
            f'[ -f "{home}/.zshrc" ] && ZDOTDIR="{home}" source "{home}/.zshrc"\n'
            f'export PATH="{folder / "bin"}:$PATH"\n'
            f"PROMPT='{_ZSH_PROMPT}'\nRPROMPT=''\n", encoding="utf-8")
        env["ZDOTDIR"] = str(zdot)
        return [shell, "-i"]
    if name == "bash":
        rc = folder / "bashrc"
        rc.write_text('[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"\n'
                      f'export PATH="{folder / "bin"}:$PATH"\n'
                      f"PS1='{_BASH_PROMPT}'\n", encoding="utf-8")
        return [shell, "--rcfile", str(rc), "-i"]
    env["PS1"] = "ægis ❯ "
    return [shell, "-i"]


def spawn(core: "Core", user: dict, *, kind: str = "shell", argv: list[str] | None = None, label: str = "",
          cols: int = 100, rows: int = 30, host_id: str = "") -> Session:
    """Startet eine Sitzung: ``kind=shell`` die Shell des Geräts, sonst ``argv`` (z. B. ``ssh -F … name``)."""
    from . import hosts

    if not shell_allowed(core, user):
        raise TerminalError("Die Shell ist nur für Administratoren freigegeben.")
    tidy(core)
    running = [s for s in registry(core).values() if s.user_id == user["id"] and s.ended_at is None]
    if len(running) >= MAX_SESSIONS:
        raise TerminalError(f"Höchstens {MAX_SESSIONS} Terminal-Sitzungen gleichzeitig – bitte eine schließen.")
    cols = max(20, min(int(cols or 100), 400))
    rows = max(5, min(int(rows or 30), 200))
    mode = available_mode()
    session = Session(user["id"], kind, label or ("Shell" if kind == "shell" else kind), cols, rows, host_id)
    bin_dir = hosts.prepare_bin(core)
    env = _clean_env(core, session, bin_dir)
    if kind == "shell" or not argv:
        argv = _shell_argv(core, mode, env)
    if mode == "pipe" and kind != "shell":  # pragma: no cover – Zeilen-Shell: Programme über cmd starten
        argv = [os.environ.get("COMSPEC", "cmd.exe"), "/C", *argv]
    try:
        session.start(argv, env, _home(env, core), mode)
    except (OSError, ValueError) as exc:
        raise TerminalError(f"Das Terminal ließ sich nicht starten: {exc}") from exc
    registry(core)[session.id] = session
    core.audit("terminal_start", f"{session.label} ({kind}, {mode})", user)
    return session


def close_all(core: "Core") -> None:
    for session in list(registry(core).values()):
        session.close()
