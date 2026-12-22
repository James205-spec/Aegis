"""Breaks in a training (overnight queue, roadmap T17) – the part both training workers share, asked between two steps.

- Too hot: the worker rests until the graphics card has cooled down. Nothing is lost, the next step simply comes later.
- End of the night, or the MacBook is no longer on power (file ``pause`` in the job folder): the worker stores its exact
  checkpoint and ends with the event ``paused``. Ægis continues from there the next night.

The end of the night is known here (``until``), so a KI-Rechner also stops in time when no other Ægis can reach it.
Loaded from next to the workers (``_neighbour``); only the standard library.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

PAUSE_FILE = "pause"
FINISH_FILE = "beenden"
LOOK_EVERY = 20.0      # seconds between two looks at the temperature
LONGEST_REST = 1800.0  # then it goes on in any case: the card protects itself, and a training must not stand still forever
_HIDDEN = 0x08000000 if os.name == "nt" else 0  # no console window


def heat() -> tuple[str, float] | None:
    """("grad", 71.0) from the NVIDIA driver, ("druck", 0–4) from macOS (0 fine, 1 warm, 2 throttled …), or ``None``."""
    if sys.platform == "darwin":
        out = _run(["notifyutil", "-g", "com.apple.system.thermalpressurelevel"])
        try:
            return ("druck", float(out.split()[-1]))
        except (IndexError, ValueError):
            return None
    out = _run([shutil.which("nvidia-smi") or "nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"])
    values = [float(v) for v in out.split() if v.replace(".", "", 1).isdigit()]
    return ("grad", max(values)) if values else None


def _run(command: list[str]) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10, creationflags=_HIDDEN).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


class Breaks:
    """``plan``: {"until": time or 0, "hot": degrees (0 = no watch)}."""

    def __init__(self, plan: dict | None, emit, read=heat, sleep=time.sleep, clock=time.time):
        plan = plan or {}
        self.until, self.hot = float(plan.get("until") or 0), float(plan.get("hot") or 0)
        self.emit, self.read, self.sleep, self.clock = emit, read, sleep, clock
        self.looked = 0.0

    def too_hot(self, value: tuple[str, float], resting: bool) -> bool:
        kind, number = value
        limit = 2.0 if kind == "druck" else self.hot  # macOS reports pressure, not degrees
        margin = 1.0 if kind == "druck" else 8.0
        return number > limit - margin if resting else number >= limit

    def over(self) -> bool:
        """Is this training to stop here and continue later?"""
        return os.path.exists(PAUSE_FILE) or bool(self.until and self.clock() >= self.until)

    def between(self) -> bool:
        """After every step: rest if it is too hot; true if the training is to be paused."""
        now = self.clock()
        if self.hot and now - self.looked >= LOOK_EVERY:
            self.looked = now
            self._rest()
        return self.over()

    def _rest(self) -> None:
        value = self.read()
        if not value or not self.too_hot(value, False):
            return
        began = self.clock()
        while value and self.too_hot(value, True) and self.clock() - began < LONGEST_REST:
            if self.over() or os.path.exists(FINISH_FILE):
                break
            self.emit("kuehlen", on=True, kind=value[0], value=value[1])
            self.emit("alive")
            self.sleep(LOOK_EVERY / 2)
            value = self.read()
        self.looked = self.clock()
        self.emit("kuehlen", on=False, seconds=round(self.clock() - began, 1), **({"kind": value[0], "value": value[1]} if value else {}))
