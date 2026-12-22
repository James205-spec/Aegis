"""A long-running helper process for desktop access (roadmap D4, 0.88.0).

Before, every single action started a new PowerShell (Windows) or ``osascript`` (macOS) – that costs 0.3 to over 1
second each time, just for starting up. The helper starts once, loads everything it needs once and then answers one
request after another over its standard input/output.

Protocol (one line each way, base64 of UTF-8 JSON, so umlauts survive every console code page):

* request ``{"id": 7, "op": "fenster", "args": {...}}``
* answer ``{"id": 7, "ok": true, "out": "..."}`` or ``{"id": 7, "ok": false, "error": "..."}``
* after start-up the helper sends ``{"id": 0, "ok": true, "out": "bereit"}``

Safety: the helper only knows a fixed list of operations, written into its script by Ægis itself; a request names one of
them and passes plain values. Nothing in a request is ever run as code. Only Ægis talks to it (pipes, no port).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import queue
import subprocess
import threading
import time

from .aktionen import ZugriffError

log = logging.getLogger("aegis.zugriff.helfer")

LEERLAUF = 10 * 60  # unused this long: the helper ends (it starts again within ~1 s when needed)
START_ZEIT = 25.0


class HelferKaputt(ZugriffError):
    """The helper could not start or died – the caller falls back to one process per action."""


def kodieren(data: dict) -> str:
    return base64.b64encode(json.dumps(data, ensure_ascii=False).encode("utf-8")).decode("ascii")


def dekodieren(line: str) -> dict:
    return json.loads(base64.b64decode(line.strip()).decode("utf-8"))


class Helfer:
    def __init__(self, cmd: list[str], name: str, leerlauf: float = LEERLAUF, start_zeit: float = START_ZEIT,
                 env: dict | None = None):
        self.cmd = cmd
        self.name = name
        self.leerlauf = leerlauf
        self.start_zeit = start_zeit
        self.env = env
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue = queue.Queue()
        self._lock = threading.RLock()
        self._next = 0
        self._last = 0.0
        self._timer: threading.Timer | None = None
        self._stderr: list[str] = []
        self.starts = 0  # for tests and the latency log

    # --- lifecycle -----------------------------------------------------------------------------------------------
    def laeuft(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _reader(self, proc: subprocess.Popen, lines: queue.Queue) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)  # end of stream: the helper is gone

    def _drain(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stderr:  # type: ignore[union-attr]
                self._stderr = (self._stderr + [line.rstrip()])[-20:]
        except (OSError, ValueError):
            pass

    def starten(self) -> None:
        with self._lock:
            if self.laeuft():
                return
            self._stop_process()
            flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            try:
                proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="ascii", errors="replace", bufsize=1,
                                        env={**os.environ, **(self.env or {})}, creationflags=flags)
            except OSError as exc:
                raise HelferKaputt(f"{self.name}: Helfer startet nicht ({exc.__class__.__name__}).") from None
            self._proc, self._lines, self._stderr = proc, queue.Queue(), []
            threading.Thread(target=self._reader, args=(proc, self._lines), daemon=True,
                             name=f"aegis-helfer-{self.name}").start()
            threading.Thread(target=self._drain, args=(proc,), daemon=True).start()
            self.starts += 1
            try:
                ready = self._answer(0, self.start_zeit)
            except ZugriffError as exc:
                self._stop_process()
                raise HelferKaputt(f"{self.name}: Helfer meldet sich nicht ({exc})."
                                   + (f" {self._stderr[-1][:200]}" if self._stderr else "")) from None
            if not ready.get("ok"):
                self._stop_process()
                raise HelferKaputt(f"{self.name}: {ready.get('error') or 'Helfer nicht bereit'}")
            log.info("Helfer %s gestartet", self.name)

    def _stop_process(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def beenden(self) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._stop_process()

    def _arm_idle(self) -> None:
        if self._timer:
            self._timer.cancel()
        if self.leerlauf <= 0:
            return
        self._timer = threading.Timer(self.leerlauf, self._idle)
        self._timer.daemon = True
        self._timer.start()

    def _idle(self) -> None:
        with self._lock:
            if time.monotonic() - self._last >= self.leerlauf - 0.05:
                log.info("Helfer %s beendet (unbenutzt)", self.name)
                self._stop_process()

    # --- requests ------------------------------------------------------------------------------------------------
    def _answer(self, want: int, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ZugriffError("Der Rechner hat nicht rechtzeitig reagiert.")
            try:
                line = self._lines.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                raise HelferKaputt(f"{self.name}: Helfer unerwartet beendet."
                                   + (f" {self._stderr[-1][:200]}" if self._stderr else ""))
            if not line.strip():
                continue
            try:
                data = dekodieren(line)
            except (ValueError, UnicodeDecodeError):
                continue  # stray output (e.g. a warning) – not an answer
            if data.get("id") == want:
                return data
            # an answer to an earlier request that timed out: drop it

    def aufrufen(self, op: str, args: dict | None = None, timeout: float = 20.0) -> str:
        """Run one operation. ``ZugriffError`` for a message from the operation itself (e.g. „läuft nicht“) or a
        timeout, ``HelferKaputt`` when the helper itself is broken (the caller may fall back)."""
        with self._lock:
            self.starten()
            self._next += 1
            rid = self._next
            try:
                self._proc.stdin.write(kodieren({"id": rid, "op": op, "args": args or {}}) + "\n")  # type: ignore[union-attr]
                self._proc.stdin.flush()  # type: ignore[union-attr]
            except (OSError, ValueError, AttributeError):
                self._stop_process()
                raise HelferKaputt(f"{self.name}: Helfer nimmt nichts mehr an.") from None
            try:
                data = self._answer(rid, timeout)
            except HelferKaputt:
                self._stop_process()
                raise
            except ZugriffError:
                self._stop_process()  # hangs: start fresh next time instead of waiting on a stuck process
                raise
            finally:
                self._last = time.monotonic()
                self._arm_idle()
        if not data.get("ok"):
            raise ZugriffError(str(data.get("error") or "unbekannter Fehler")[:300])
        return str(data.get("out") or "")
