"""Background loops with a pulse (nightly list P2).

Ægis runs a dozen endless loops next to the web server: reminders, sync, radar, training queue … Until 0.105 they were
bare tasks – one that crashed or got stuck stayed silent until somebody missed its work. ``Loops`` starts them all:

* **Pulse:** every time a loop wakes up, the time is noted (``_Pulse`` sits between the task and the coroutine, so the
  loops themselves need no extra line). No pulse for longer than ``idle`` seconds = stuck.
* **Crash:** the loop is started again by itself, with growing pauses (5 s … 5 min); reason and count are kept.
* **Restart by hand** from the health page (aegis/zustand.py) – offered only for loops that are stuck or crashed.

``ErrorLog`` keeps the last errors any part of Ægis has written to the log, without secrets, for the same page.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Coroutine

log = logging.getLogger("aegis.hintergrund")

FIRST_PAUSE, LONGEST_PAUSE = 5.0, 300.0
CALM_AFTER = 600.0  # ran this long without a crash: the next pause starts small again


class _Pulse:
    """Runs a coroutine and notes every wake-up."""

    def __init__(self, coro: Coroutine, beat: Callable[[], None]):
        self.coro = coro
        self.beat = beat

    def __await__(self):
        value: Any = None
        error: BaseException | None = None
        try:
            while True:
                self.beat()
                try:
                    waiting = self.coro.throw(error) if error is not None else self.coro.send(value)
                except StopIteration as done:
                    return done.value
                value, error = None, None
                try:
                    value = yield waiting
                except GeneratorExit:
                    raise
                except BaseException as exc:  # noqa: BLE001 – cancelling and errors belong to the loop
                    error = exc
        finally:
            self.coro.close()


@dataclass
class Loop:
    key: str
    factory: Callable[[], Awaitable[None]]
    idle: float
    task: asyncio.Task | None = None
    state: str = "laeuft"  # laeuft | abgestuerzt | fertig
    started: float = field(default_factory=time.time)
    pulse: float = field(default_factory=time.monotonic)
    crashes: int = 0
    last_error: str = ""
    last_crash: float | None = None

    def beat(self) -> None:
        self.pulse = time.monotonic()


class Loops:
    def __init__(self) -> None:
        self.entries: dict[str, Loop] = {}

    def start(self, key: str, factory: Callable[[], Awaitable[None]], idle: float = 900) -> None:
        """``idle``: longest time without a pulse that is still normal for this loop."""
        entry = Loop(key, factory, idle)
        self.entries[key] = entry
        entry.task = asyncio.create_task(self._run(entry), name=f"aegis-{key}")

    async def _run(self, entry: Loop) -> None:
        pause = FIRST_PAUSE
        while True:
            begun = time.monotonic()
            entry.state = "laeuft"
            entry.beat()
            try:
                await _Pulse(entry.factory(), entry.beat)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 – that's what this is for
                log.exception("Background loop %s", entry.key)
                entry.state = "abgestuerzt"
                entry.crashes += 1
                entry.last_error = redact(f"{type(exc).__name__}: {exc}")
                entry.last_crash = time.time()
                if time.monotonic() - begun > CALM_AFTER:
                    pause = FIRST_PAUSE
                await asyncio.sleep(pause)
                pause = min(pause * 2, LONGEST_PAUSE)
            else:
                entry.state = "fertig"  # some loops have nothing to do on this device and end by themselves
                return

    async def restart(self, key: str) -> None:
        entry = self.entries[key]
        if entry.task and not entry.task.done():
            entry.task.cancel()
            await asyncio.wait({entry.task}, timeout=5)
        self.start(key, entry.factory, entry.idle)
        self.entries[key].crashes, self.entries[key].last_error = entry.crashes, entry.last_error
        self.entries[key].last_crash = entry.last_crash

    def cancel(self) -> None:
        for entry in self.entries.values():
            if entry.task:
                entry.task.cancel()

    def status(self) -> list[dict]:
        out = []
        for entry in self.entries.values():
            quiet = time.monotonic() - entry.pulse
            state = "haengt" if entry.state == "laeuft" and quiet > entry.idle else entry.state
            out.append({"key": entry.key, "zustand": state, "puls_vor": round(quiet, 1), "abstuerze": entry.crashes,
                        "letzter_fehler": entry.last_error, "letzter_absturz": entry.last_crash, "seit": entry.started})
        return out


# --- The last errors ----------------------------------------------------------------------------------------------------
_SECRETS = [
    (re.compile(r"bot\d{5,}:[\w-]{20,}"), "bot•••"),  # the Telegram token is part of the address
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), r"\1 •••"),
    (re.compile(r"(?i)((?:api[_-]?key|key|token|secret|passwor[dt]|passwd|access_token|signature)[\"']?\s*[=:]\s*[\"']?)[^\s\"'&,;)]+"), r"\1•••"),
    (re.compile(r"\b(sk|pk|ghp|gho|hf|xox[abp])[-_][\w-]{12,}"), "•••"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "•••@•••"),
]


def redact(text: str, limit: int = 300) -> str:
    for pattern, new in _SECRETS:
        text = pattern.sub(new, text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class ErrorLog(logging.Handler):
    """The last errors from the log, equal ones counted together. Only in memory."""

    def __init__(self, size: int = 40):
        super().__init__(level=logging.ERROR)
        self.items: collections.OrderedDict[tuple[str, str], dict] = collections.OrderedDict()
        self.size = size
        self._guard = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                text = f"{text} – {type(record.exc_info[1]).__name__}: {record.exc_info[1]}"
            text = redact(text)
            with self._guard:
                old = self.items.pop((record.name, text), None)
                self.items[(record.name, text)] = {"quelle": record.name, "text": text, "am": record.created,
                                                   "anzahl": (old or {}).get("anzahl", 0) + 1}
                while len(self.items) > self.size:
                    self.items.popitem(last=False)
        except Exception:  # noqa: BLE001 – logging must never break anything
            self.handleError(record)

    def latest(self, limit: int = 20) -> list[dict]:
        with self._guard:
            return list(reversed(self.items.values()))[:limit]

    def clear(self) -> None:
        with self._guard:
            self.items.clear()
