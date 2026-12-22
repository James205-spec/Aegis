"""Wache über laufende Trainings (2026-12-08): „einige Male war der Datensatz einfach aufgehangen und hat
nicht weitergemacht – auch in diesem Zustand muss weiter trainiert werden können“ und „Trainingsläufe frühzeitig
beenden, aber trotzdem verschmelzen lassen“.

Gemeinsam für den Mac (``finetune/service.py``, MLX) und den KI-Rechner (``training.py``, PyTorch) – nur
Standardbibliothek, ohne Ægis-Importe, damit beide Seiten dasselbe rechnen:

- :class:`Watch` merkt sich, wann der Worker zuletzt etwas gemeldet hat, und sagt, ab wann er als hängend gilt. Vor dem
  ersten Trainingsschritt (Modell laden, Beispiele einlesen) großzügig, danach anhand der eigenen Schrittabstände.
- ``FINISH_FILE``: Liegt diese Datei im Auftragsordner (dem Arbeitsordner des Workers), hört der Worker nach dem
  laufenden Schritt auf und speichert seinen Stand – Ægis vergleicht, verschmilzt und stellt dann wie gewohnt bereit.
  Reagiert er nicht (hängt), beendet Ægis ihn nach ``FINISH_GRACE`` Sekunden und nimmt den letzten Zwischenstand.
- :func:`use_best`: legt einen gespeicherten besten Stand als Ergebnis an seinen Platz (wie es der Worker am Ende tut).
"""
from __future__ import annotations

import os
import re
import shutil
import time

FINISH_FILE = "beenden"
STATE_FOLDER = "weiter"    # exact checkpoint inside the adapter folder (roadmap T5): weights, optimizer, random state …
START_LIMIT = 45 * 60      # bis zum ersten Trainingsschritt: Modell laden, Beispiele einlesen, erste Prüfung
MIN_LIMIT = 15 * 60        # danach nie strenger als das …
GAP_FACTOR = 6             # … und mindestens das Sechsfache des längsten bisherigen Abstands zwischen zwei Meldungen
FINISH_GRACE = 4 * 60      # so lange darf der Worker nach „Beenden“ noch bis zum Speichern brauchen
CHECKPOINT_SECONDS = 10 * 60  # spätestens so oft legt der Worker einen Zwischenstand ab (zusätzlich zu save_every)
AUTO_RESUMES = 3           # so oft setzt Ægis ein hängendes oder unterbrochenes Training selbst fort


def scale() -> float:
    """Für Tests und Oberflächentests: alle Zeiten verkürzen (``AEGIS_FT_WATCH_SCALE=0.01``)."""
    try:
        value = float(os.environ.get("AEGIS_FT_WATCH_SCALE") or 1.0)
    except ValueError:
        return 1.0
    return value if value > 0 else 1.0


# Errors of the graphics driver after which the same training runs through on the next try (never: out of memory)
DRIVER_RE = re.compile(r"device lost|CUDA error: (?!out of memory)|cuDNN error|Caused GPU (Hang|Address Fault)|"
                       r"GPU (Hang|Timeout) Error|kIOGPUCommandBufferCallbackError(?!OutOfMemory)", re.I)


def crashed(returncode: int | None, final: dict, text: str) -> str:
    """Did the worker die without a word (killed, power management, driver crash) or did the driver give up? Then the
    training can go on from its checkpoint. Empty text: a real error that would come back."""
    if final.get("event") == "error":
        found = DRIVER_RE.search(text)
        return "Der Grafiktreiber ist ausgestiegen." if found else ""
    if returncode and not re.search(r"out of memory|No module named|Traceback", text, re.I):
        return "Das Training ist abgestürzt."
    return ""


def finish_grace() -> float:
    return FINISH_GRACE * scale()


class Watch:
    """Hängt der Worker? ``beat()`` bei jeder Ausgabezeile, ``step()`` bei jeder Meldung eines Trainingsschritts."""

    def __init__(self, now: float | None = None):
        self.started = now if now is not None else time.time()
        self.last = self.started
        self.last_step = 0.0
        self.max_gap = 0.0
        self.phase = ""

    def beat(self, now: float | None = None) -> None:
        self.last = now if now is not None else time.time()

    def step(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        if self.last_step:
            self.max_gap = max(self.max_gap, now - self.last_step)
        self.last_step = now
        self.last = now

    def limit(self) -> float:
        if self.phase == "download":  # der Download wacht selbst (hf_laden: Stillstand → neuer Anlauf)
            return float("inf")
        if not self.last_step:
            return START_LIMIT * scale()
        return max(MIN_LIMIT * scale(), GAP_FACTOR * self.max_gap)

    def silent(self, now: float | None = None) -> float:
        return (now if now is not None else time.time()) - self.last

    def stalled(self, now: float | None = None) -> bool:
        return self.silent(now) > self.limit()


def minutes(seconds: float) -> str:
    value = max(1, round(seconds / 60))
    return f"{value} Minute" if value == 1 else f"{value} Minuten"


def stall_text(seconds: float, iteration: int = 0) -> str:
    where = f" bei Schritt {iteration}" if iteration else ""
    return f"Das Training hing{where} – seit {minutes(seconds)} keine Rückmeldung mehr."


def use_best(folder: str) -> bool:
    """Bester geprüfter Stand → Ergebnis. MLX: ``best_adapters.safetensors`` → ``adapters.safetensors``; PyTorch:
    ``best/`` → in den Adapter-Ordner. Gibt zurück, ob ein bester Stand genommen wurde."""
    drop_state(folder)
    mlx_best = os.path.join(folder, "best_adapters.safetensors")
    if os.path.exists(mlx_best):
        os.replace(mlx_best, os.path.join(folder, "adapters.safetensors"))
        return True
    best = os.path.join(folder, "best")
    if os.path.isdir(best) and os.path.exists(os.path.join(best, "adapter_model.safetensors")):
        for name in os.listdir(best):
            os.replace(os.path.join(best, name), os.path.join(folder, name))
        try:
            os.rmdir(best)
        except OSError:
            pass
        return True
    return False


def has_checkpoint(folder: str) -> bool:
    """Liegt in diesem Adapter-Ordner ein brauchbarer Stand (letzter Zwischenstand oder bester Stand)?"""
    names = ("adapters.safetensors", "best_adapters.safetensors", "adapter_model.safetensors",
             os.path.join("best", "adapter_model.safetensors"))
    return any(os.path.exists(os.path.join(folder, name)) and os.path.getsize(os.path.join(folder, name)) > 0
               for name in names)


def has_state(folder: str) -> bool:
    """Is there an exact checkpoint? From it the training goes on as if it had never stopped."""
    return any(os.path.exists(os.path.join(folder, STATE_FOLDER, name)) for name in ("stand.pt", "stand.safetensors"))


def drop_state(folder: str) -> None:
    """The training is over (or starts anew) – the checkpoint is several times the size of the adapter."""
    shutil.rmtree(os.path.join(folder, STATE_FOLDER), ignore_errors=True)


def can_resume(folder: str) -> bool:
    return has_state(folder) or has_checkpoint(folder)
