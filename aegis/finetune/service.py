"""Feintuning lokaler Modelle: Datensätze, Trainingsaufträge, Werkzeuge und Bereitstellen im Lokal-Modus.

Ablauf
1. **Datensatz**: Beispiele aus Wissensdatenbanken, eingefügtem Text oder Charakterzügen (``dataset.py``). Der Nutzer
   prüft und bearbeitet sie; nur freigegebene gehen ins Training.
2. **Auftrag**: Basismodell (``catalog.py``) + Voreinstellung. Der Auftrag liegt in der Datenbank und reist mit dem
   Abgleich Mac ↔ Pi. Ausführen kann ihn jedes Gerät, das feintunen kann (Mac mit Apple Silicon, Ægis geöffnet) –
   so lässt sich das Training auch vom iPhone über den Pi starten; der Mac übernimmt es, sobald er online ist.
3. **Training**: ``mlx_worker.py`` läuft mit dem Python der Feintuning-Werkzeuge (eigene Umgebung mit mlx-lm unter
   ``<daten>/finetune/env``) als eigener Prozess. Der Mac schläft währenddessen nicht ein (``caffeinate``).
4. **Danach**: Vorher/Nachher-Vergleich, Umwandlung des Adapters ins PEFT-Format, Bereitstellen in Ollama
   (``bridge.py`` → ``aegis/localai``). Das neue Modell erscheint im Lokal-Modus als „Feintuning“.

Datenschutz: Die Beispiele liegen verschlüsselt in der Datenbank. Nur während des Trainings stehen sie als JSONL im
Auftragsordner (Rechte 700) und werden danach sofort gelöscht. Ein Datensatz „sensibel“ darf nur ohne KI oder mit
einem lokalen Lehrer-Modell erzeugt werden.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import math
import os
import re
import secrets
import shutil
import sys
import time
import zlib
from pathlib import Path
from typing import Any

from ..db import now
from ..jsonsafe import dumps as safe_dumps
from ..jsonsafe import finite
from . import adapters as adapterfmt
from .arena import Arena
from .judge import Judge
from .modeltests import ModelTests
from .synthetic import Synthesis
from .versions import SINGLE, VersionError, Versions, training_rows
from .zusammenfuehren import Merging
from . import lesestoff
from .nacht import Night
from .pausen import PAUSE_FILE
from .autopilot import Autopilot
from . import advice as advisor
from . import bridge, catalog, checks
from . import dataset as ds
from . import evaluate, presets
from . import preference
from . import belohnung, hf_formate, hub, klicks, mischen, modelfile, paket, vorzug
from . import probe as prober
from . import toolcalls
from ..rechner import gguf, wache
from . import web as webscrape

log = logging.getLogger("aegis.finetune")

WORKER = Path(__file__).with_name("mlx_worker.py")
MARK = "@@AEGIS "
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MIN_EXAMPLES = 10
SEEN_FRESH = 7 * 86400   # so lange gilt ein Gerät als „bekannt“
ONLINE = 120             # so lange gilt es als „gerade online“
REMOTE_OFFLINE = 30 * 60  # so lange darf ein trainierender KI-Rechner schweigen, bevor Ægis „unterbrochen“ meldet
SAME_START = 30           # gleiches Training binnen so vieler Sekunden noch einmal gestartet → dasselbe zurückgeben

# Stufen: Durchläufe über die Daten UND eine Mindestzahl an Trainingsschritten. Ohne Mindestzahl war ein kleiner
# Datensatz (z. B. 26 Beispiele) nach ~20 Schritten – auf einem schnellen Mac wenige Sekunden – schon „fertig“.
PRESETS = {
    "schnell": {"label": "Schnell", "epochs": 3, "min_iters": 150, "rank": 8, "num_layers": 16, "learning_rate": 2e-5,
                "hint": "Tonfall und Stil – einige Minuten."},
    "ausgewogen": {"label": "Ausgewogen", "epochs": 5, "min_iters": 400, "rank": 16, "num_layers": -1,
                   "learning_rate": 1e-5, "hint": "Empfohlen für Richtlinien und Firmenwissen."},
    "gruendlich": {"label": "Gründlich", "epochs": 10, "min_iters": 1000, "rank": 32, "num_layers": -1,
                   "learning_rate": 1e-5, "hint": "Alle Schichten, viele Durchläufe – dauert deutlich länger."},
    "intensiv": {"label": "Sehr gründlich", "epochs": 20, "min_iters": 2500, "rank": 64, "num_layers": -1,
                 "learning_rate": 8e-6, "hint": "Maximal: hoher Rang, alle Schichten, sehr viele Schritte – oft Stunden."},
}
# Wunschdauer statt Stufe: Ægis rechnet aus, wie viele Schritte in die Zeit passen (Minuten → Bezeichnung)
DURATIONS = {0: "Automatisch", 15: "15 Min.", 30: "30 Min.", 60: "1 Std.", 120: "2 Std.", 240: "4 Std.",
             480: "Über Nacht (8 Std.)"}
MAX_ITERS = 100_000
BULK_ORIGINS = ("huggingface", "web")
# Origin of new examples → reason of the dataset version they create (versions.REASONS)
VERSION_REASONS = {"import": "import", "huggingface": "huggingface", "web": "web", "vorlage": "vorlage", "lehrer": "lehrer",
                   "generiert": "erzeugt", "regel": "erzeugt", "chat": "quellen", "schreibstil": "quellen",
                   "umformuliert": "erweitert", "abgrenzung": "erweitert"}
OOM_RE = re.compile(r"out of memory|Insufficient Memory|OutOfMemory|kIOGPUCommandBufferCallbackErrorOutOfMemory|"
                    r"Grafikspeicher hat nicht gereicht", re.I)
IMPORT_TOKENS = 2048  # Vorgabe für Hugging Face; Aufbereiten und Web behalten Beispiele bis ds.LONG_TOKENS (seit T20)
STATUS_LABELS = {
    "wartet": "Wartet auf einen Rechner", "laeuft": "Läuft", "fertig": "Fertig", "fehler": "Fehler",
    "abgebrochen": "Abgebrochen", "unterbrochen": "Unterbrochen",
}
PHASE_LABELS = {
    "vorbereiten": "Daten vorbereiten", "zusammenfuehren": "Trainings zusammenführen", "download": "Basismodell laden (einmalig)", "laden": "Modell starten",
    "daten": "Beispiele einlesen", "lesen": "Wissensdatenbanken lesen", "training": "Training", "vergleich": "Vorher/Nachher vergleichen",
    "export": "Adapter umwandeln", "verschmelzen": "Mit dem Basismodell verschmelzen",
    "werkzeuge": "Werkzeuge für die Modelldatei laden (einmalig)", "umwandeln": "In eine Modelldatei umwandeln",
    "wichtigkeit": "Wichtige Gewichte messen", "komprimieren": "Modelldatei komprimieren",
    "bereitstellen": "Im Lokal-Modus bereitstellen", "basismodell": "Basismodell für Ollama laden",
    "probelauf": "Probelauf im Lokal-Modus", "adapter": "Vorgänger-Adapter holen",
    "selbstpruefung": "Eigene Antworten prüfen", "referenz": "Ausgangsstand messen",
    "beenden": "Beenden – Stand sichern",
}
# Ab hier ist das Training selbst vorbei: „Jetzt beenden“ hat nichts mehr zu beenden
AFTER_TRAINING = ("vergleich", "export", "verschmelzen", "werkzeuge", "umwandeln", "wichtigkeit", "komprimieren",
                  "bereitstellen", "basismodell", "probelauf")
# Expertenmodus: was der Nutzer verstellen darf, mit Grenzen (Typ, kleinster, größter Wert)
ADVANCED = {
    "epochs": (int, 1, 200), "rank": (int, 2, 128), "num_layers": (int, -1, 200), "learning_rate": (float, 1e-7, 1e-3),
    "batch_size": (int, 1, 64), "grad_accumulation_steps": (int, 1, 64), "max_seq_length": (int, 256, ds.MAX_TOKENS),
    "dropout": (float, 0.0, 0.5), "scale": (float, 1.0, 64.0), "warmup": (int, 0, 2000), "patience": (int, 0, 20),
    "weight_decay": (float, 0.0, 0.5), "seed": (int, 0, 2 ** 31 - 1), "eval_every": (int, 5, 5000),
    "iters": (int, 10, MAX_ITERS), "minutes": (int, 0, 1440),
    "neftune": (float, 0.0, 15.0), "loraplus": (float, 0.0, 32.0), "beta": (float, 0.01, 5.0), "gamma": (float, 0.0, 3.0),
    "samples": (int, 2, 16), "text_passes": (float, 0.5, 5.0),
}
CHOICES = {
    "schedule": ("konstant", "cosinus"), "targets": ("standard", "attention", "alle"), "optimizer": ("adam", "adamw"),
    "objective": ("sft", *vorzug.OBJECTIVES, "grpo"), "quant": modelfile.QUANTS,
}
FLAGS = ("keep_best", "mask_prompt", "grad_checkpoint", "only_on_power", "packing", "self_play")
DPO_SELF_PLAY = 40     # so viele Trainingsfragen beantwortet das Modell vorab selbst


ADAPTER_CHUNK = 4 * 1024 * 1024        # Trainings angleichen: so groß ist ein Stück beim Holen über den Pi
ADAPTER_MAX_BYTES = 4 * 1024 ** 3     # größer ist kein LoRA-Adapter
STUCK_TELL = 6 * 3600                 # so lange darf ein Training auf einem Gerät fehlen, bevor Ægis Bescheid sagt


def _thousands(n: int) -> str:
    return f"{n:,}".replace(",", ".")


NIGHT_OVER = "Die Nacht ist vorbei. Das Training geht in der nächsten Nacht genau hier weiter."


class FinetuneError(Exception):
    pass


class _Lost(Exception):
    """Ein anderes Gerät hat dasselbe Training zuerst übernommen – hier still aufhören, nichts mehr schreiben."""


class _Stalled(FinetuneError):
    """Der Worker hing (keine Rückmeldung mehr) bzw. reagierte nach „Beenden“ nicht – Ægis hat ihn beendet.
    ``finish``: auf Wunsch beendet → mit dem letzten Zwischenstand fertigstellen; sonst ab dort weitertrainieren."""

    def __init__(self, message: str, finish: bool = False, kicked: bool = False, paused: bool = False):
        super().__init__(message)
        self.paused = paused  # overnight queue (T17): continues later on purpose
        self.finish = finish
        self.kicked = kicked


class AdapterElsewhere(FinetuneError):
    """Das Ergebnis eines Trainings liegt auf einem Gerät, das dieses Ægis nicht erreicht (z. B. der Mac vom Pi aus)."""


async def _maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _loads(text: str | None, default: Any) -> Any:
    try:
        return finite(json.loads(text)) if text else default
    except ValueError:
        return default


def download_state(event: dict) -> dict:
    """Download-Meldung des Workers → Fortschritt: Dateien, Bytes, Tempo, Restzeit, große Dateien einzeln, Stillstand.
    Ältere Worker melden nur ``done``/``total`` (Dateien) – dann bleibt es dabei."""
    def num(value: Any) -> int:
        try:
            return max(0, int(float(value or 0)))
        except (TypeError, ValueError):
            return 0

    out: dict[str, Any] = {"done": num(event.get("done")), "total": num(event.get("total"))}
    for key in ("bytes", "total_bytes", "speed", "eta", "stalled", "restarts"):
        if event.get(key) is not None:
            out[key] = num(event.get(key))
    if event.get("repo"):
        out["repo"] = str(event["repo"])[:120]
    if event.get("note"):
        out["note"] = str(event["note"])[:240]
    files = event.get("files")
    if isinstance(files, list):
        out["files"] = [{"name": str(f.get("name", ""))[:120], "bytes": num(f.get("bytes")), "total": num(f.get("total")),
                         "speed": num(f.get("speed"))} for f in files[:6] if isinstance(f, dict)]
    return out


def _de(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def size_text(n: float) -> str:
    """Bytes lesbar: 812 MB, 3,9 GB."""
    if n >= 1e9:
        return f"{_de(n / 1e9)} GB"
    if n >= 1e6:
        return f"{_de(n / 1e6, 0)} MB"
    return f"{_de(n / 1e3, 0)} KB"


def technik_text(params: dict, cuda: bool) -> str:
    """Ein Satz zur Trainingstechnik im Plan – was Ægis so macht wie Unsloth, Axolotl und LLaMA-Factory (seit 0.54)."""
    layers = "allen Schichten" if int(params.get("num_layers") or -1) < 0 else f"den letzten {params['num_layers']} Schichten"
    what = {"alle": f"allen sieben Modulen in {layers}", "attention": f"den vier Aufmerksamkeits-Modulen in {layers}",
            "standard": f"zwei Modulen (q, v) in {layers}"}.get(params.get("targets") or "standard", layers)
    bits = [f"Lernt an {what}"]
    if cuda:
        tricks = ["speichersparende Verlustberechnung in Stücken", "Mittel über alle gelernten Tokens beim Sammeln",
                  "Prüfung der Endmarke"]
        if params.get("packing", True):
            tricks.insert(0, "Packing ohne Auffüllen")
        if params.get("neftune"):
            tricks.append(f"NEFTune {params['neftune']:g}")
        if params.get("loraplus"):
            tricks.append(f"LoRA+ ×{params['loraplus']:g}")
        bits.append("Profi-Technik wie Unsloth und Axolotl: " + ", ".join(tricks)
                    + " – der PC prüft beim Start selbst, dass alles genau so rechnet wie ohne")
    return "; ".join(bits) + "."


OBJECTIVE_NAMES = {"dpo": "DPO", "orpo": "ORPO", "simpo": "SimPO", "kto": "KTO", "grpo": "GRPO"}
OBJECTIVE_TEXT = {
    "dpo": "Das Modell lernt, die richtige Antwort vorzuziehen (Stärke β {beta}).",
    "orpo": "ORPO lernt Antworten und Vorliebe in einem Durchgang (Stärke λ {beta}), ohne Vergleich mit dem alten Stand.",
    "simpo": "SimPO vergleicht den Durchschnitt je Token (Stärke β {beta}, Abstand γ {gamma}): Lange Antworten haben keinen Vorteil, "
             "und der Durchlauf für den Vergleichsstand entfällt.",
    "kto": "KTO braucht keine Paare: Jede einzelne Antwort zählt als gut oder schlecht (Stärke β {beta}).",
}


def is_preference(params: dict) -> bool:
    return (params.get("objective") or "sft") != "sft"


REWARD_MAX_B = 4.5     # training with rewards (T9): the model writes hundreds of answers itself, so only small ones
REWARD_MIN_TASKS = 10


def reward_text(params: dict) -> str:
    """What training with rewards does, for the plan (roadmap T9)."""
    kinds = ", ".join(f"{n} {belohnung.KIND_LABELS[k]}" for k, n in (params.get("task_kinds") or {}).items())
    return (f"Belohnungstraining (GRPO) mit {params.get('tasks', 0)} prüfbaren Aufgaben ({kinds}): Das Modell versucht jede Aufgabe "
            f"{params.get('samples', 6)}-mal, ein Programm prüft jeden Versuch und vergibt 0 bis 100 Punkte. Versuche, die besser waren "
            "als die übrigen, werden wahrscheinlicher. Geprüft wird ohne KI. Was sich nicht prüfen lässt (Stil, freie Texte), bleibt "
            "außen vor. Wird das Modell nicht besser, bleibt der Ausgangsstand.")


def dpo_text(params: dict) -> str:
    """Erklärung im Plan, was das Präferenztraining macht (seit 0.55, weitere Verfahren seit T8)."""
    objective = params.get("objective") or "dpo"
    if objective == "grpo":
        return reward_text(params)
    how = OBJECTIVE_TEXT[objective].format(beta=_de(float(params.get("beta") or 0.1), 2), gamma=_de(float(params.get("gamma") or 0), 1))
    if objective == "kto":
        downs = params.get("thumbs_down") or 0
        real = f"{downs} Daumen runter aus dem Chat, dazu " if downs else ""
        return (f"Präferenztraining (KTO) mit {params.get('pairs', 0)} einzelnen Antworten: die Musterantworten als gute, {real}"
                f"gezielt verfälschte und eigene falsche als schlechte. {how} Keine Testfrage wird dafür verwendet.")
    own = (f"Zuerst beantwortet das Modell bis zu {DPO_SELF_PLAY} Trainingsfragen selbst – wo es danebenliegt, wird "
           "genau diese Antwort zur abgelehnten. ") if params.get("self_play", True) else ""
    return (f"Präferenztraining ({OBJECTIVE_NAMES[objective]}): {own}Dazu kommen etwa {params.get('pairs', 0)} gezielt verfälschte "
            "Fassungen der Musterantworten (falsche Zahlen, erfundene Zusätze, Ausweichen, Erfinden statt Abgrenzen). "
            f"{how} Keine Testfrage wird dafür verwendet.")


def technik_short(tech: dict | None) -> str:
    """Kurzform für Status, Chat und Telegram, z. B. „Packing, Verlust in Stücken, Auslastung 94 %“."""
    if not isinstance(tech, dict):
        return ""
    bits = []
    if tech.get("objective") == "grpo":
        bits.append(f"Belohnungstraining (GRPO) mit {tech.get('tasks', 0)} prüfbaren Aufgaben, je {tech.get('samples', 0)} Versuche")
        if isinstance(tech.get("accuracy"), (int, float)):
            bits.append(f"{tech['accuracy'] * 100:.0f} von 100 Punkten")
    elif tech.get("objective") in OBJECTIVE_NAMES:
        bits.append(f"Präferenztraining ({OBJECTIVE_NAMES[tech['objective']]}) mit {tech.get('pairs', 0)} "
                    + ("Antworten" if tech["objective"] == "kto" else "Paaren"))
        if tech.get("self_play_wrong"):
            bits.append(f"{tech['self_play_wrong']} eigene Fehler")
        if isinstance(tech.get("accuracy"), (int, float)):
            bits.append(f"richtig vorgezogen {tech['accuracy'] * 100:.0f} %")
    if tech.get("packing"):
        bits.append("Packing")
    if tech.get("chunked_loss"):
        bits.append("Verlust in Stücken")
    if tech.get("swap"):
        bits.append(f"{tech['swap']} von {tech.get('swap_total') or '?'} Schichten im Arbeitsspeicher")
    if tech.get("neftune"):
        bits.append(f"NEFTune {tech['neftune']:g}")
    if tech.get("loraplus"):
        bits.append(f"LoRA+ ×{tech['loraplus']:g}")
    if isinstance(tech.get("fill"), (int, float)):
        bits.append(f"Auslastung {tech['fill'] * 100:.0f} %".replace(".", ","))
    return ", ".join(bits)


def download_text(d: dict, with_repo: bool = True) -> str:
    """Eine Zeile für Status, Telegram und Chat, z. B. „Basismodell Qwen/Qwen3-4B lädt: 6,3 von 8,0 GB (79 %),
    16,8 MB/s, noch ca. 2 Min. – Datei 8 von 10“."""
    bits = []
    if d.get("total_bytes"):
        pct = round(100 * (d.get("bytes") or 0) / d["total_bytes"])
        bits.append(f"{size_text(d.get('bytes') or 0)} von {size_text(d['total_bytes'])} ({pct} %)")
    elif d.get("bytes"):
        bits.append(f"{size_text(d['bytes'])} geladen")
    if d.get("speed"):
        bits.append(f"{_de(d['speed'] / 1e6)} MB/s")
    if d.get("eta"):
        eta = int(d["eta"])
        bits.append(f"noch ca. {max(1, round(eta / 60))} Min." if eta >= 60 else f"noch ca. {eta} s")
    head = f"Basismodell {d['repo']} lädt" if with_repo and d.get("repo") else "Basismodell lädt"
    text = head + (": " + ", ".join(bits) if bits else "")
    if d.get("total"):
        text += f" – Datei {d.get('done') or 0} von {d['total']}"
    if d.get("stalled"):
        text += f" – seit {max(1, round(d['stalled'] / 60))} Min. kommt nichts an, Ægis setzt gleich neu an"
    elif d.get("restarts"):
        text += f" – {d['restarts']}× neu angesetzt"
    return text


def download_percent(d: dict) -> float | None:
    if d.get("total_bytes"):
        return round(100 * (d.get("bytes") or 0) / d["total_bytes"], 1)
    if d.get("total"):
        return round(100 * (d.get("done") or 0) / d["total"], 1)
    return None


def _absolute(trained: dict, which: str, resume_from: int) -> int:
    """Last/best step within the whole training. Workers since T5 report it directly (``last_abs``/``best_abs``)."""
    if trained.get(f"{which}_abs") is not None:
        return int(trained[f"{which}_abs"])
    value = trained.get(f"{which}_iteration")
    return int(value) + resume_from if value else 0


def _loss(value: Any) -> float | None:
    """Verlustwert aus dem Training – None, wenn er fehlt oder ungültig ist (NaN/Unendlich, z. B. ohne Prüfsatz)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, 4) if math.isfinite(value) else None


def _has_bad_number(text: str | None) -> bool:
    def bad(_: str) -> None:
        raise ValueError("NaN")
    try:
        json.loads(text or "null", parse_constant=bad)
    except ValueError:
        return True
    return False


def _clean_series(points: Any) -> list:
    return [p for p in points or [] if isinstance(p, (list, tuple)) and len(p) >= 2 and _loss(p[1]) is not None]


def _gpu_name(hw: dict) -> str:
    cards = [g for g in hw.get("gpus") or [] if str(g.get("vendor", "")).lower() in ("nvidia", "amd")]
    best = max(cards, key=lambda g: float(g.get("vram_gb") or 0), default=None)
    return str(best.get("name", "")) if best else ""


def slug(text: str) -> str:
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "æ": "ae", "ø": "oe", "å": "aa"})
    out = re.sub(r"[^a-z0-9]+", "-", (text or "").lower().translate(table)).strip("-")
    return out[:40] or "modell"


class FinetuneService:
    def __init__(self, core: Any):
        self.core = core
        # Für Tests und Oberflächen-Aufnahmen
        self.hardware_override: dict | None = None
        self.ollama_override: Any = None
        self.python_override: str | None = None
        self.tools_job: dict = {"state": "", "lines": [], "error": "", "started_at": 0}
        self._tools_cache: tuple[float, dict] | None = None
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._cancel: set[str] = set()
        # Übernahmen dieses Ægis (Auftrag → {by, device, at}): Haben zwei Geräte denselben Auftrag übernommen, bevor der
        # Abgleich (alle 15 s) es ihnen zeigen konnte, gilt die frühere Übernahme – die andere hört still auf (0.48.0)
        self._claims: dict[str, dict] = {}
        self._lost: set[str] = set()
        # Beenden/Neu ansetzen (seit 0.64): Auftrag → Zeitpunkt der ft_finish-Zeile, die dieses Ægis schon umgesetzt hat
        self._finish_done: dict[str, float] = {}
        self._last_iteration: dict[str, int] = {}
        self._gen_tasks: dict[str, asyncio.Task] = {}
        self._rebuild_tasks: dict[str, asyncio.Task] = {}  # finished trainings getting another compression (T14)
        self.min_examples = MIN_EXAMPLES
        self.autopilot = Autopilot(self)
        self._quality_cache: dict[str, tuple[int, dict]] = {}
        self.arena = Arena(self)  # blind A/B comparison of two local models (roadmap T2)
        self.modeltests = ModelTests(self)  # fixed question sets for local models (roadmap T4)
        self.judge = Judge(self)  # a local model grades the answers before/after a training (roadmap T12)
        self.reading = lesestoff.Reading(self)  # knowledge bases read before the examples (roadmap T15)
        self.night = Night(self)  # overnight queue, breaks and morning report (roadmap T17)
        self.merging = Merging(self)  # several finished trainings become one model (roadmap T13)
        self.versions = Versions(self)  # every change of a dataset can be compared and taken back (roadmap T11)
        self._last_flush = 0.0
        self.synthetic = Synthesis(self)  # new examples from a teacher model (roadmap T6)
        self.teacher_pause = 1.0  # tests: 0
        self.web_delay: float | None = None  # Tests/e2e: Pause zwischen Seiten (sonst robots.txt bzw. 1 s)
        self._running: str = ""
        self._last_beat = 0.0
        self._last_write: dict[str, float] = {}
        # Ægis KI-Rechner: Auftrag → Rechner, die dieses Ægis gerade verfolgt
        self._remote: dict[str, str] = {}
        self._last_remote = 0.0
        self._remote_cache: tuple[float, list[dict]] | None = None
        self._auto_tools: dict[str, float] = {}
        self._machines: tuple[float, list] | None = None
        self._own_agent = ""  # Kennung des eingebauten KI-Rechners, wenn dieser Rechner selbst einer ist
        self.remote_poll = 2.0
        self.probe_timeout = 300.0  # Probelauf: das Modell muss erst geladen werden (große Modelle: bis Minuten)
        # Fertige Modelle auf alle Rechner (seit 0.36.0)
        self._last_spread = 0.0
        self.spread_every = 60.0
        self._spread_task: asyncio.Task | None = None
        # Trainings angleichen (seit 0.61.0): jedes Gerät holt sich das neueste Training jedes Modells
        self._last_sync = 0.0
        self._sync_task: asyncio.Task | None = None
        self._sync_state: dict[str, dict] = {}
        # Trainingspakete über den Pi (seit 0.68.0): das trainierende Gerät legt ab, alle anderen holen
        self._last_share = 0.0
        self.share_every = 120.0
        self._share_task: asyncio.Task | None = None
        self._share_state: dict[str, dict] = {}
        self._paket_cache: dict[str, tuple[dict, dict]] = {}
        self._pi_full_until = 0.0
        self._pi_seen: set[str] = set()

    # --- Grundlagen -------------------------------------------------------------------------------
    @property
    def db(self):
        return self.core.db

    def enabled(self) -> bool:
        return self.core.get("finetune_enabled") == "1"

    def allowed(self, user: dict | None) -> bool:
        if not user or not self.enabled():
            return False
        return user.get("role") in self.core.get("finetune_roles").split(",")

    def require(self, user: dict) -> None:
        if not self.allowed(user):
            raise FinetuneError("Feintuning ist für Ihre Rolle nicht freigegeben.")

    @property
    def root(self) -> Path:
        path = self.core.config.data_dir / "finetune"
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)
        return path

    def job_dir(self, job_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{12}", job_id or ""):
            raise FinetuneError("Ungültige Auftragskennung.")
        return self.root / "jobs" / job_id

    def node(self) -> str:
        try:
            return self.core.sync.node() or "hier"
        except Exception:  # noqa: BLE001
            return "hier"

    def hardware(self) -> dict:
        return bridge.hardware(self.core)

    # --- Kann dieser Rechner feintunen? -------------------------------------------------------------
    @staticmethod
    def capability(hw: dict) -> dict:
        if hw.get("apple_silicon"):
            ram = float(hw.get("ram_gb") or 0)
            if ram < 8:
                return {"can_train": False, "backend": "mlx", "reason": "Weniger als 8 GB Arbeitsspeicher – zu wenig "
                        "für ein Training."}
            return {"can_train": True, "backend": "mlx", "reason": "Apple Silicon mit MLX – Training auf der GPU des "
                    "Macs."}
        nvidia = [g for g in hw.get("gpus") or [] if str(g.get("vendor", "")).lower() == "nvidia"]
        if str(hw.get("os", "")).lower() == "linux" and nvidia and max(g.get("vram_gb", 0) for g in nvidia) >= 6:
            return {"can_train": True, "backend": "mlx-cuda", "reason": "Linux mit NVIDIA-Grafikkarte – MLX mit CUDA "
                    "(noch experimentell)."}
        if str(hw.get("machine", "")).startswith(("arm", "aarch")) and str(hw.get("os", "")).lower() == "linux":
            reason = "Ein Raspberry Pi ist für Training viel zu schwach. Starten Sie das Feintuning hier – es läuft " \
                     "dann auf dem Mac, sobald Ægis dort geöffnet ist."
        elif hw.get("os") == "Darwin":
            reason = "Intel-Macs haben keine passende GPU für MLX. Feintuning braucht einen Mac mit M-Chip."
        else:
            reason = "Kein Mac mit Apple Silicon und keine NVIDIA-Grafikkarte gefunden."
        return {"can_train": False, "backend": "", "reason": reason}

    def python(self) -> str:
        if self.python_override:
            return self.python_override
        env = os.environ.get("AEGIS_FINETUNE_PYTHON", "").strip()
        if env:
            return env
        candidate = self.root / "env" / "bin" / "python"
        return str(candidate) if candidate.exists() else ""

    async def tools_status(self, refresh: bool = False) -> dict:
        if self._tools_cache and not refresh and time.time() - self._tools_cache[0] < 60:
            return self._tools_cache[1]
        python = self.python()
        status = {"ready": False, "python": python, "version": "", "own_env": python == str(self.root / "env" / "bin"
                                                                                                 / "python"),
                  "size_mb": 0, "weights": self.weights_cache()}
        if python:
            try:
                proc = await asyncio.create_subprocess_exec(
                    python, "-I", "-c", "import mlx.core as m, mlx_lm; print(mlx_lm.__version__, m.__version__)",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                out, _ = await asyncio.wait_for(proc.communicate(), 60)
                if proc.returncode == 0:
                    parts = out.decode().split()
                    status.update(ready=True, version=parts[0] if parts else "", mlx=parts[1] if len(parts) > 1 else "")
            except (OSError, asyncio.TimeoutError):
                pass
        env = self.root / "env"
        if env.exists():
            status["size_mb"] = round(sum(f.stat().st_size for f in env.rglob("*") if f.is_file()) / 1024 ** 2)
        self._tools_cache = (time.time(), status)
        return status

    def weights_cache(self) -> list[dict]:
        """Für das Training geladene Basismodelle (Hugging-Face-Cache) mit Größe – einzeln löschbar."""
        hub = self.root / "hf" / "hub"
        out = []
        if hub.exists():
            for folder in sorted(hub.glob("models--*")):
                repo = folder.name[len("models--"):].replace("--", "/")
                size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
                model = catalog.find(repo)
                out.append({"repo": repo, "label": model.label if model else repo, "size_gb": round(size / 1024 ** 3, 2)})
        return out

    async def installed_models(self) -> dict[str, dict]:
        """Basismodelle, die schon auf einem Rechner liegen: in Ollama (Lokale KI) oder als Trainingsgewichte.
        key → {"ollama": [Tags], "on": [Rechner], "weights": bool, "text": kurze Angabe für die Oberfläche}."""
        found: dict[str, dict] = {}
        registry = bridge._localai("models")
        for name, node in await bridge.inventory(self.core):
            model = catalog.match_ollama(name)
            if model is None and registry is not None:  # eigenes Exemplar (z. B. „vera:8b“ aus qwen3:8b)
                origin = ((registry.get(self.core, name) or {}).get("meta") or {}).get("copy_of", "")
                model = catalog.match_ollama(origin) if origin else None
            if model:
                entry = found.setdefault(model.key, {"ollama": [], "on": [], "weights": False})
                if name not in entry["ollama"]:
                    entry["ollama"].append(name)
                if node and node not in entry["on"]:
                    entry["on"].append(node)
        for weights in self.weights_cache():
            model = catalog.find(weights["repo"]) or next(
                (m for m in catalog.BASE_MODELS if m.full_repo == weights["repo"]), None)
            if model:
                found.setdefault(model.key, {"ollama": [], "on": [], "weights": False})["weights"] = True
        for entry in found.values():
            where = f" auf {', '.join(entry['on'])}" if entry["on"] else ""
            entry["text"] = ("Trainingsbereit, kein Download" if entry["weights"]
                             else f"In Lokale KI{where} – fürs Training lädt Ægis einmalig die MLX-Gewichte")
        return found

    async def recommended_model(self, hw: dict | None = None, images: bool = False) -> catalog.BaseModel | None:
        return catalog.recommend(hw or self.planning_hardware()[0], await self.installed_models(), images=images)

    def delete_weights(self, repo: str) -> None:
        folder = self.root / "hf" / "hub" / ("models--" + repo.replace("/", "--"))
        if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", repo) or not folder.exists():
            raise FinetuneError("Diese Trainingsgewichte gibt es nicht.")
        shutil.rmtree(folder)
        self._tools_cache = None

    async def setup_tools(self, user: dict) -> dict:
        """Eigene Python-Umgebung mit mlx-lm einrichten (einmalig, ~250 MB Download)."""
        self.require(user)
        if user.get("role") != "admin":
            raise FinetuneError("Werkzeuge richten Administratoren ein.")
        cap = self.capability(self.hardware())
        if not cap["can_train"]:
            raise FinetuneError(cap["reason"])
        if self.tools_job.get("state") == "laeuft":
            return self.tools_job
        self.tools_job = {"state": "laeuft", "lines": [], "error": "", "started_at": now(), "step": "Umgebung anlegen"}
        packages = ["mlx-lm"] if cap["backend"] == "mlx" else ["mlx[cuda]", "mlx-lm"]
        asyncio.get_running_loop().create_task(self._setup(packages, user))
        self.core.audit("finetune_tools_setup", " ".join(packages), user)
        return self.tools_job

    async def _run_cmd(self, *cmd: str) -> int:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        assert proc.stdout
        async for raw in proc.stdout:
            line = ANSI.sub("", raw.decode(errors="replace")).strip()
            if not line:
                continue
            self.tools_job["lines"] = (self.tools_job["lines"] + [line])[-12:]
            if line.startswith(("Collecting", "Downloading")):
                self.tools_job["step"] = line[:120]
            elif line.startswith("Installing collected"):
                self.tools_job["step"] = "Pakete installieren …"
        return await proc.wait()

    async def _setup(self, packages: list[str], user: dict) -> None:
        env = self.root / "env"
        try:
            if not (env / "bin" / "python").exists():
                if await self._run_cmd(sys.executable, "-m", "venv", str(env)) != 0:
                    raise FinetuneError("Die Python-Umgebung ließ sich nicht anlegen.")
            self.tools_job["step"] = "mlx-lm herunterladen"
            code = await self._run_cmd(str(env / "bin" / "python"), "-m", "pip", "install", "--upgrade",
                                       "--disable-pip-version-check", "--only-binary=:all:", *packages)
            if code != 0:
                raise FinetuneError("Die Installation von mlx-lm ist fehlgeschlagen: "
                                    + (self.tools_job["lines"][-1] if self.tools_job["lines"] else ""))
            self._tools_cache = None
            status = await self.tools_status(refresh=True)
            if not status["ready"]:
                raise FinetuneError("mlx-lm ist installiert, startet aber nicht.")
            self.tools_job.update(state="fertig", step=f"Bereit – mlx-lm {status['version']}")
            self.heartbeat(force=True)
        except (FinetuneError, OSError) as exc:
            self.tools_job.update(state="fehler", error=str(exc))
            log.warning("Feintuning-Werkzeuge: %s", exc)

    async def remove_tools(self, user: dict, weights: bool = True) -> dict:
        self.require(user)
        if user.get("role") != "admin":
            raise FinetuneError("Werkzeuge entfernen Administratoren.")
        if self._running:
            raise FinetuneError("Gerade läuft ein Training. Bitte zuerst abbrechen.")
        freed = 0
        for folder in [self.root / "env"] + ([self.root / "hf"] if weights else []):
            if folder.exists():
                freed += sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
                shutil.rmtree(folder)
        self._tools_cache = None
        self.tools_job = {"state": "", "lines": [], "error": "", "started_at": 0}
        self.heartbeat(force=True)
        self.core.audit("finetune_tools_remove", f"{freed // 1024 ** 2} MB", user)
        return {"freed_mb": round(freed / 1024 ** 2)}

    # --- Geräte -----------------------------------------------------------------------------------
    def heartbeat(self, force: bool = False) -> None:
        if not force and time.time() - self._last_beat < 300:
            return
        self._last_beat = time.time()
        hw = dict(self.hardware())
        if self._own_agent:  # Windows-App: der eingebaute KI-Rechner ist derselbe PC → nur einmal zeigen
            hw["agent_id"] = self._own_agent
        cap = self.capability(hw)
        ready = bool(self._tools_cache and self._tools_cache[1].get("ready"))
        name = hw.get("name") or hw.get("model_name") or hw.get("hostname") or hw.get("chip") or "Dieser Rechner"
        self.db.x("INSERT INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET name = excluded.name, hardware = excluded.hardware, "
                  "can_train = excluded.can_train, tools = excluded.tools, last_seen = excluded.last_seen",
                  (self.node(), str(name)[:80], json.dumps(hw), int(cap["can_train"]),
                   "bereit" if ready else "fehlt", now()))
        self._machines = None

    @staticmethod
    def _machine_keys(hw: dict) -> set[str]:
        """Woran Ægis denselben Rechner erkennt: Kennung des KI-Rechners und Rechnername."""
        keys = set()
        if hw.get("agent_id"):
            keys.add("agent:" + str(hw["agent_id"]))
        host = str(hw.get("hostname") or "").strip().lower()
        if host and host not in ("localhost", "raspberrypi"):
            keys.add("host:" + host)
        return keys

    def machines(self) -> list[list[dict]]:
        """Einträge in ft_devices nach Rechnern gruppiert. Ein PC steht dort sonst bis zu dreimal: als Ægis-App, als
        KI-Rechner vom Mac aus gekoppelt und als KI-Rechner von sich selbst aus gekoppelt (seit 0.42 nur einmal)."""
        if self._machines and time.monotonic() - self._machines[0] < 3:
            return self._machines[1]
        groups: list[dict] = []
        for row in self.db.q("SELECT * FROM ft_devices WHERE last_seen > ? ORDER BY last_seen DESC",
                             (now() - SEEN_FRESH,)):
            hw = _loads(row["hardware"], {})
            keys = self._machine_keys(hw if isinstance(hw, dict) else {})
            hits = [g for g in groups if g["keys"] & keys]
            group = hits[0] if hits else {"keys": set(), "rows": []}
            for other in hits[1:]:  # verbindet zwei bisher getrennte Gruppen
                group["keys"] |= other["keys"]
                group["rows"] += other["rows"]
                groups.remove(other)
            if not hits:
                groups.append(group)
            group["keys"] |= keys
            group["rows"].append({**row, "hw": hw if isinstance(hw, dict) else {}})
        result = [g["rows"] for g in groups]
        self._machines = (time.monotonic(), result)
        return result

    def aliases(self, device: str) -> set[str]:
        """Alle Kennungen, unter denen dieser Rechner bekannt ist (rechner:A vom Mac, rechner:B vom PC selbst …)."""
        if not device:
            return set()
        for rows in self.machines():
            ids = {r["id"] for r in rows}
            if device in ids:
                return ids
        return {device}

    def devices(self, remote: dict | None = None) -> list[dict]:
        """Ein Eintrag je Rechner. Für das Training zählt die Kennung, über die dieses Ægis den Rechner erreicht."""
        remote = remote or {}
        me = self.node()
        out = []
        for rows in self.machines():
            ids = [r["id"] for r in rows]
            here = me in ids
            usable = [r for r in rows if r["id"] in remote]
            trainers = [r for r in rows if r["can_train"]]
            pick = (next((r for r in usable if remote[r["id"]].get("online")), None) or (usable[0] if usable else None)
                    or (next(r for r in rows if r["id"] == me) if here and not [t for t in trainers if t["id"] != me]
                        else None)
                    or (trainers[0] if trainers else rows[0]))
            hw = pick["hw"]
            local_hw = next((r["hw"] for r in rows if r["id"] == me), None) or {}
            win = str(local_hw.get("os") or hw.get("os") or "").lower() == "windows"
            name = ("Dieser PC" if win else "Dieser Mac" if local_hw.get("apple_silicon") or
                    str(local_hw.get("os", "")).lower() in ("darwin", "macos") else "Dieser Rechner") if here \
                else pick["name"]
            if not here and len(rows) > 1:
                name = next((r["name"] for r in rows if not self.is_remote(r["id"]) and r["name"]), pick["name"])
            running = next((j for j, d in self._remote.items() if d in ids), "") or (self._running if here else "")
            out.append({"id": pick["id"], "name": name, "here": here, "aliases": ids,
                        "can_train": bool(pick["can_train"]), "tools": pick["tools"],
                        "last_seen": max(r["last_seen"] for r in rows),
                        "online": any(now() - r["last_seen"] < ONLINE for r in rows) or here,
                        "chip": hw.get("chip", ""), "ram_gb": hw.get("ram_gb", 0),
                        "remote": self.is_remote(pick["id"]), "gpu": _gpu_name(hw), "vram_gb": hw.get("vram_gb", 0),
                        "kind": "pc" if win or _gpu_name(hw) else "mac" if hw.get("apple_silicon") else "andere",
                        "running": running})
        out.sort(key=lambda d: (not d["here"], not d["can_train"], -d["last_seen"]))
        return out

    @staticmethod
    def _device_out(device: dict, remote: dict | None) -> dict:
        if remote:
            device.update(online=remote["online"], tools=("bereit" if remote["tools_ready"] else
                                                          "einrichten" if remote["tools_state"] == "laeuft" else "fehlt"),
                          tools_error=remote["tools_error"], tools_lines=remote["tools_lines"][-6:],
                          reason=remote["reason"], gpu=remote["gpu"] or device.get("gpu", ""),
                          vram_gb=remote["vram_gb"] or device.get("vram_gb", 0),
                          busy=remote["running"] or device.get("running", ""))
        return device

    def training_devices(self) -> list[tuple[str, str, dict]]:
        """Alle Rechner, die trainieren können: dieser (zuerst), der bekannte Mac, gekoppelte KI-Rechner."""
        out: list[tuple[str, str, dict]] = []
        hw = self.hardware()
        if self.capability(hw)["can_train"]:
            out.append((self.node(), "hier", hw))
        mine = self.aliases(self.node())
        for row in self.db.q("SELECT * FROM ft_devices WHERE can_train = 1 AND last_seen > ? AND id != ? "
                             "ORDER BY last_seen DESC", (now() - SEEN_FRESH, self.node())):
            out.append((row["id"], "Dieser PC" if row["id"] in mine else row["name"], _loads(row["hardware"], {})))
        return out

    # --- Ægis KI-Rechner (PC mit NVIDIA, seit 0.33.0) ---------------------------------------------------------------
    @staticmethod
    def is_remote(device: str) -> bool:
        return str(device or "").startswith("rechner:")

    def _localai(self) -> Any:
        try:
            from ..localai.service import local_ai
        except ImportError:  # pragma: no cover – Lokal-Modus fehlt
            return None
        return local_ai(self.core)

    def node_label(self) -> str:
        hw = self.hardware()
        return str(hw.get("name") or hw.get("model_name") or hw.get("chip") or "Ægis")[:60]

    async def remote_devices(self, fresh: bool = False) -> list[dict]:
        """Gekoppelte KI-Rechner mit Trainingsstand. Schreibt ihren Herzschlag in ft_devices, damit Pi und iPhone sie
        sehen und Empfehlungen ihre Grafikkarte kennen."""
        if self._remote_cache and not fresh and time.time() - self._remote_cache[0] < 8:
            return self._remote_cache[1]
        service = self._localai()
        if service is None:
            return []
        try:
            nodes = await asyncio.wait_for(service.nodes(fresh=fresh, hidden=True), timeout=15)
        except Exception:  # noqa: BLE001
            return self._remote_cache[1] if self._remote_cache else []
        out = []
        for node in nodes:
            training = node.get("training") or {}
            if node.get("via") != "aegis" or not training or node.get("duplicate_of"):
                continue
            tools = training.get("tools") or {}
            hw = dict(node.get("hardware") or {})
            if node.get("agent_id"):
                hw["agent_id"] = node["agent_id"]
            if node.get("same_machine") and node.get("agent_id") and self._own_agent != node["agent_id"]:
                self._own_agent = node["agent_id"]
                self.heartbeat(force=True)
            dev = {"id": node["id"], "name": node["name"], "hardware": hw, "node": node,
                   "here": bool(node.get("same_machine")),
                   "online": bool(node.get("reachable", node.get("online"))), "can_train": bool(training.get("can_train")),
                   "tools_ready": bool(tools.get("ready")), "tools_state": tools.get("state", ""),
                   "tools_error": tools.get("error", ""), "tools_lines": tools.get("lines") or [],
                   "running": training.get("running", ""), "reason": training.get("reason", ""),
                   "pictures": bool(training.get("pictures")), "objectives": training.get("objectives") or ["dpo"],
                   "merges": bool(training.get("merges")), "reads": bool(training.get("reads")), "gpu": training.get("gpu", ""), "vram_gb": training.get("vram_gb", 0)}
            out.append(dev)
            state = "bereit" if dev["tools_ready"] else ("einrichten" if dev["tools_state"] == "laeuft" else "fehlt")
            self.db.x("INSERT INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?) "
                      "ON CONFLICT(id) DO UPDATE SET name = excluded.name, hardware = excluded.hardware, "
                      "can_train = excluded.can_train, tools = excluded.tools, last_seen = excluded.last_seen",
                      (node["id"], str(node["name"])[:80], json.dumps(hw), int(dev["can_train"]), state, now()))
        self._remote_cache = (time.time(), out)
        self._machines = None
        return out

    def _same(self, devices: list[dict], device: str) -> dict | None:
        """Den PC in der Liste finden – auch, wenn er hier unter einer anderen Kennung gekoppelt ist als dort, wo das
        Training gestartet wurde (rechner:A vom Mac aus, rechner:B vom PC selbst)."""
        exact = next((d for d in devices if d["id"] == device), None)
        if exact:
            return exact
        names = self.aliases(device)
        return next((d for d in devices if d["id"] in names), None)

    async def remote_device(self, device: str) -> dict:
        devices = await self.remote_devices(fresh=True)
        dev = self._same(devices, device) or next(
            (d for d in devices if d["name"].lower() == str(device or "").strip().lower()), None)
        if not dev:
            raise FinetuneError("Diesen KI-Rechner kennt Ægis nicht – oder er kann nicht trainieren.")
        if not dev["online"]:
            raise FinetuneError(f"{dev['name']} ist gerade nicht erreichbar – ist der PC an?")
        return dev

    async def setup_remote_tools(self, user: dict, device: str) -> dict:
        """Trainingswerkzeuge (PyTorch mit CUDA) auf dem KI-Rechner einrichten – läuft dort im Hintergrund."""
        self.require(user)
        if user.get("role") != "admin":
            raise FinetuneError("Werkzeuge richten Administratoren ein.")
        dev = await self.remote_device(device)
        if not dev["can_train"]:
            raise FinetuneError(dev["reason"] or f"{dev['name']} kann nicht trainieren.")
        try:
            tools = await self._localai().client_for(dev["node"]).agent_call("POST", "/aegis/training/werkzeuge", {},
                                                                             timeout=30)
        except Exception as exc:  # noqa: BLE001
            raise FinetuneError(f"{dev['name']}: {exc}") from exc
        self._remote_cache = None
        self.core.audit("finetune_tools_setup", f"KI-Rechner {dev['name']}", user)
        return {"device": dev["id"], "name": dev["name"], "tools": tools}

    def device_hardware(self, device: str) -> tuple[dict, str]:
        """Hardware eines bestimmten Trainingsrechners (für „Trainiert auf …“)."""
        if device in ("hier", self.node()):
            return self.hardware(), "hier"
        row = self.db.one("SELECT * FROM ft_devices WHERE id = ? OR lower(name) = lower(?)", (device, device))
        if not row or not row["can_train"]:
            raise FinetuneError("Dieser Rechner kann nicht trainieren oder ist Ægis unbekannt.")
        if row["id"] in self.aliases(self.node()):  # Windows-App: der eingebaute Trainingsteil ist dieser PC
            return _loads(row["hardware"], {}), "Dieser PC"
        return _loads(row["hardware"], {}), row["name"]

    def _remote_ids(self) -> dict:
        return {d["id"]: d for d in (self._remote_cache[1] if self._remote_cache else [])}

    def resolve_device(self, device: str) -> str:
        """„KI-PC Büro“, „ki-rechner“, „mac“, „automatisch“ → Geräte-ID (leer = automatisch)."""
        text = str(device or "").strip()
        if text.lower() in ("", "auto", "automatisch", "egal"):
            return ""
        if text.lower() in ("hier", "dieser pc", "dieser rechner") or (
                text.lower() in ("mac", "dieser mac") and self.capability(self.hardware())["can_train"]):
            local = self.capability(self.hardware())["can_train"]
            if local:
                return self.node()
            here = next((d for d in self.devices(self._remote_ids()) if d["here"] and d["can_train"]), None)
            if here:  # Windows-App: dieser PC trainiert über seinen eingebauten Trainingsteil
                return here["id"]
        if text.lower() in ("hier", "mac", "dieser mac", "dieser rechner"):
            row = self.db.one("SELECT id FROM ft_devices WHERE can_train = 1 AND id NOT LIKE 'rechner:%' "
                              "ORDER BY last_seen DESC")
            if row:
                return row["id"]
            raise FinetuneError("Kein Mac zum Trainieren bekannt.")
        merged = self.devices(self._remote_ids())
        for dev in merged:  # ein Eintrag je Rechner – die Kennung, über die dieses Ægis ihn erreicht
            if dev["can_train"] and (text == dev["id"] or text in dev["aliases"] or text.lower() == dev["name"].lower()):
                return dev["id"]
        rows = self.db.q("SELECT id, name FROM ft_devices WHERE can_train = 1")
        for row in rows:
            if text in (row["id"], row["name"]) or text.lower() == row["name"].lower():
                return next((d["id"] for d in merged if row["id"] in d["aliases"]), row["id"])
        if text.lower() in ("pc", "ki-rechner", "ki-pc", "windows", "windows-pc", "rechner"):
            remote = sorted((d for d in merged if d["remote"] and d["can_train"]), key=lambda d: not d["online"])
            if remote:
                return remote[0]["id"]
        raise FinetuneError(f"Keinen Trainingsrechner „{text}“ gefunden.")

    def planning_hardware(self) -> tuple[dict, str]:
        """Für Empfehlungen: dieser Rechner – oder, wenn er nicht trainieren kann (Pi), der bekannte Mac."""
        hw = self.hardware()
        if self.capability(hw)["can_train"]:
            return hw, "hier"
        mine = self.aliases(self.node())
        own = next((r for r in self.db.q("SELECT * FROM ft_devices WHERE can_train = 1 ORDER BY last_seen DESC")
                    if r["id"] in mine), None)
        if own:  # Windows-App mit eigener Grafikkarte
            return _loads(own["hardware"], {}), "Dieser PC"
        row = self.db.one("SELECT * FROM ft_devices WHERE can_train = 1 AND last_seen > ? ORDER BY last_seen DESC",
                          (now() - SEEN_FRESH,))
        if row:
            return _loads(row["hardware"], {}), row["name"]
        return hw, ""

    # --- Übersicht --------------------------------------------------------------------------------
    @staticmethod
    async def _safe(coro: Any, default: Any, what: str) -> Any:
        try:
            return await coro
        except Exception:  # noqa: BLE001
            log.exception("Feintuning-Übersicht: %s", what)
            return default

    @staticmethod
    def _safe_sync(fn: Any, default: Any) -> Any:
        try:
            return fn()
        except Exception:  # noqa: BLE001
            log.exception("Feintuning-Übersicht")
            return default

    async def meta(self, user: dict) -> dict:
        self.require(user)
        self.heartbeat()
        # Ein Teil, der klemmt (KI-Rechner nicht erreichbar, Ollama aus, Werkzeugordner gesperrt), darf die Seite nie
        # mit „500 Internal Server Error“ sperren – dann fehlt eben nur dieser Teil.
        remote = {d["id"]: d for d in await self._safe(self.remote_devices(), [], "Rechner")}
        hw = self.hardware()
        cap = self.capability(hw)
        plan_hw, plan_on = self.planning_hardware()
        tools = await self._safe(self.tools_status(), {"ready": False, "weights": []}, "Werkzeuge") \
            if cap["can_train"] else {"ready": False, "weights": self._safe_sync(self.weights_cache, [])}
        installed = await self._safe(self.installed_models(), {}, "Basismodelle")
        rec = catalog.recommend(plan_hw, installed)
        devices = [self._device_out(d, remote.get(d["id"])) for d in self.devices(remote)]
        this_pc = await self._safe(self._this_pc(hw, devices), None, "Dieser PC")
        if this_pc:  # Windows-App: der PC trainiert selbst – ohne extra Programm, ohne „KI-Rechner“ einrichten
            cap = this_pc["capability"]
        return {
            "hardware": hw, "capability": cap, "tools": tools, "tools_job": self.tools_job,
            "plan_on": "hier" if plan_on == "Dieser PC" else plan_on,
            "plan_hardware": plan_hw if plan_on not in ("hier", "") else None,
            "models": catalog.describe(plan_hw, installed), "recommended": rec.key if rec else "",
            "recommended_images": getattr(catalog.recommend(plan_hw, installed, images=True), "key", "") or next(
                (m.key for m in catalog.BASE_MODELS if m.images), ""),
            "presets": {k: {kk: vv for kk, vv in v.items()} for k, v in PRESETS.items()},
            "methods": catalog.METHODS, "advanced": {k: [v[1], v[2]] for k, v in ADVANCED.items()},
            "choices": CHOICES, "durations": DURATIONS, "dataset_presets": self.preset_list(),
            "kinds": {k: {kk: vv for kk, vv in v.items() if kk != "system"} for k, v in ds.KINDS.items()},
            "devices": devices, "running": self._running, "this_pc": this_pc,
            "datasets": self.datasets(user), "jobs": self.jobs(user), "autopilot": self.autopilot.runs(user)[:8],
            "exemplars": await self._safe(self.exemplars(), [], "Exemplare"),
            "is_admin": user.get("role") == "admin", "company": self.core.get("company_name"),
            "spread": self.core.get("finetune_spread") == "1",
            "night": {"from": self.core.get("finetune_night_start"), "to": self.core.get("finetune_night_end")},
        }

    async def _this_pc(self, hw: dict, devices: list[dict]) -> dict | None:
        """Auf einem Windows-PC trainiert Ægis selbst (PyTorch mit CUDA im eingebauten Trainingsteil der App). Für die
        Oberfläche ist das „Dieser PC“ – nicht ein zweites Gerät namens KI-Rechner."""
        if str(hw.get("os", "")).lower() != "windows":
            return None
        here = next((d for d in devices if d["here"]), None)
        twin = here if here and here.get("remote") else None
        gpu = _gpu_name(hw)
        if twin:
            ready = twin.get("tools") == "bereit"
            reason = twin.get("reason") if not twin.get("can_train") else \
                f"{twin.get('gpu') or gpu or 'NVIDIA'} – trainiert direkt auf diesem PC (PyTorch mit CUDA)."
            return {"device": twin["id"], "name": twin["name"], "ready": ready, "tools": twin.get("tools", "fehlt"),
                    "tools_error": twin.get("tools_error", ""), "tools_lines": twin.get("tools_lines") or [],
                    "busy": twin.get("busy") or twin.get("running") or "",
                    "capability": {"can_train": bool(twin.get("can_train")), "backend": "cuda", "reason": reason or ""}}
        own: dict = {}
        local = self._localai()
        if local is not None and hasattr(local, "own_rechner"):
            own = await self._safe(local.own_rechner(), {}, "eingebauter Trainingsteil")
        if own.get("available") and not own.get("enabled", True):
            return {"device": "", "name": "Dieser PC", "ready": False, "tools": "aus", "can_enable": True,
                    "capability": {"can_train": False, "backend": "cuda",
                                   "reason": "Rechnen und Trainieren auf diesem PC ist ausgeschaltet – mit "
                                             "„Einschalten“ trainiert Ægis direkt hier."}}
        if gpu:
            return {"device": "", "name": "Dieser PC", "ready": False, "tools": "startet",
                    "capability": {"can_train": False, "backend": "cuda",
                                   "reason": f"{gpu} gefunden – Ægis bereitet das Training auf diesem PC vor …"}}
        return None

    # --- Datensätze -------------------------------------------------------------------------------
    def _dataset_out(self, row: dict, counts: bool = True) -> dict:
        out = dict(row)
        for key, default in (("traits", {}), ("sources", {}), ("progress", {})):
            out[key] = _loads(row.get(key), default)
        out["sensitive"] = bool(row["sensitive"])
        out["kind_label"] = ds.KINDS.get(row["kind"], ds.KINDS["frei"])["label"]
        if counts:
            stat = self.db.one("SELECT count(*) AS total, coalesce(sum(approved), 0) AS approved FROM ft_examples "
                               "WHERE dataset_id = ?", (row["id"],))
            out.update(examples=stat["total"], approved=stat["approved"],
                       tests=self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND split = 'test'",
                                         (row["id"],)))
            approved = self.db.q("SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ? AND "
                                 "approved = 1", (row["id"],))
            out["flows"] = sum(1 for r in approved if r["extra"] and '"steps"' in r["extra"])
            out["images"] = sum(1 for r in approved if r["extra"] and '"image"' in r["extra"])
            out["clicks"] = sum(1 for r in approved if r["extra"] and '"klick"' in r["extra"])
            out["stats"] = ds.stats(approved, row["system_prompt"])
        out["generating"] = row["id"] in self._gen_tasks and not self._gen_tasks[row["id"]].done()
        return out

    def datasets(self, user: dict) -> list[dict]:
        return [self._dataset_out(r) for r in self.db.q("SELECT * FROM ft_datasets ORDER BY updated_at DESC")]

    def dataset(self, dataset_id: str) -> dict:
        row = self.db.one("SELECT * FROM ft_datasets WHERE id = ?", (dataset_id,))
        if not row:
            row = self.db.one("SELECT * FROM ft_datasets WHERE lower(name) = lower(?)", ((dataset_id or "").strip(),))
        if not row:
            raise FinetuneError("Datensatz nicht gefunden.")
        return self._dataset_out(row)

    def create_dataset(self, user: dict, name: str, kind: str = "richtlinien", description: str = "",
                       system_prompt: str | None = None, traits: dict | None = None, sources: dict | None = None,
                       teacher: str = "", per_passage: int = 4, style: str = "", sensitive: bool = True) -> dict:
        self.require(user)
        name = (name or "").strip()[:80]
        if not name:
            raise FinetuneError("Bitte einen Namen für den Datensatz angeben.")
        if kind not in ds.KINDS:
            raise FinetuneError(f"Unbekannte Art: {kind}")
        traits = self._clean_traits(traits or {})
        if system_prompt is None:
            system_prompt = ds.system_prompt(kind, self.core.get("company_name"), traits)
        dataset_id = secrets.token_hex(6)
        sources = self._clean_sources(user, sources or {})
        self.db.x("INSERT INTO ft_datasets(id, name, kind, description, system_prompt, traits, sources, teacher, "
                  "per_passage, style, sensitive, created_by, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (dataset_id, name, kind, description.strip()[:500], system_prompt.strip()[:4000],
                   json.dumps(traits, ensure_ascii=False), json.dumps(sources, ensure_ascii=False), teacher or "",
                   max(1, min(int(per_passage or 4), 12)), style.strip()[:300], int(bool(sensitive)), user["id"],
                   now(), now()))
        self.core.audit("finetune_dataset_create", name, user)
        return self.dataset(dataset_id)

    def _clean_traits(self, traits: dict) -> dict:
        def as_list(value: Any) -> list[str]:
            if isinstance(value, str):
                value = re.split(r"[,\n]", value)
            return [str(v).strip()[:80] for v in value or [] if str(v).strip()][:20]
        examples = [{"frage": str(e.get("frage", "")).strip()[:1500], "antwort": str(e.get("antwort", "")).strip()[:4000]}
                    for e in traits.get("beispiele") or [] if isinstance(e, dict)][:50]
        return {"name": str(traits.get("name") or "").strip()[:60],
                "beschreibung": str(traits.get("beschreibung") or "").strip()[:800],
                "eigenschaften": as_list(traits.get("eigenschaften")), "tonfall": str(traits.get("tonfall") or "").strip()[:200],
                "tabus": as_list(traits.get("tabus")), "beispiele": [e for e in examples if e["frage"] and e["antwort"]]}

    def _clean_sources(self, user: dict, sources: dict) -> dict:
        kb_ids = []
        for kb in sources.get("kb_ids") or []:
            try:
                kb_ids.append(self.core.kb.require(str(kb), user)["id"])
            except Exception:  # noqa: BLE001
                match = next((k for k in self.core.kb.list_for(user) if k["name"].lower() == str(kb).lower()), None)
                if not match:
                    raise FinetuneError(f"Wissensdatenbank „{kb}“ nicht gefunden.") from None
                kb_ids.append(match["id"])
        contacts = [str(c) for c in sources.get("contact_ids") or []][:200]
        if contacts:  # nur eigene WhatsApp-Kontakte
            own = {r["id"] for r in self.db.q("SELECT id FROM social_contacts WHERE user_id = ?", (user["id"],))}
            contacts = [c for c in contacts if c in own]
        chats = [str(c) for c in sources.get("conversation_ids") or []][:200]
        if chats:  # nur eigene Gespräche mit Ægis
            own = {r["id"] for r in self.db.q("SELECT id FROM conversations WHERE user_id = ?", (user["id"],))}
            chats = [c for c in chats if c in own]
        return {"kb_ids": kb_ids, "doc_ids": [int(d) for d in sources.get("doc_ids") or []][:500],
                "text": str(sources.get("text") or "")[:400_000], "contact_ids": contacts,
                "conversation_ids": chats, "all_whatsapp": bool(sources.get("all_whatsapp"))}

    def update_dataset(self, user: dict, dataset_id: str, **fields: Any) -> dict:
        self.require(user)
        current = self.dataset(dataset_id)
        updates: dict[str, Any] = {}
        for key in ("name", "description", "system_prompt", "teacher", "style"):
            if fields.get(key) is not None:
                updates[key] = str(fields[key]).strip()[:4000]
        if fields.get("per_passage") is not None:
            updates["per_passage"] = max(1, min(int(fields["per_passage"]), 12))
        if fields.get("sensitive") is not None:
            updates["sensitive"] = int(bool(fields["sensitive"]))
        if fields.get("traits") is not None:
            updates["traits"] = json.dumps(self._clean_traits(fields["traits"]), ensure_ascii=False)
        if fields.get("sources") is not None:
            updates["sources"] = json.dumps(self._clean_sources(user, fields["sources"]), ensure_ascii=False)
        if updates:
            if "system_prompt" in updates:
                self.versions.before_edit(current["id"])
            updates["updated_at"] = now()
            self.db.x(f"UPDATE ft_datasets SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?",
                      (*updates.values(), current["id"]))
        return self.dataset(current["id"])

    def delete_dataset(self, user: dict, dataset_id: str) -> None:
        self.require(user)
        current = self.dataset(dataset_id)
        task = self._gen_tasks.pop(current["id"], None)
        if task:
            task.cancel()
        self.db.x("DELETE FROM ft_datasets WHERE id = ?", (current["id"],))
        self.core.audit("finetune_dataset_delete", current["name"], user)

    def examples(self, dataset_id: str, query: str = "", offset: int = 0, limit: int = 100, filter: str = "",
                 ids: list[int] | None = None) -> dict:
        current = self.dataset(dataset_id)
        where, params = "dataset_id = ?", [current["id"]]
        if query.strip():
            where += " AND (prompt LIKE ? OR response LIKE ? OR source LIKE ?)"
            params += [f"%{query.strip()}%"] * 3
        if filter == "test":
            where += " AND split = 'test'"
        elif filter == "aus":
            where += " AND approved = 0"
        elif filter in ("generiert", "regel", "manuell", "import", "umformuliert", "abgrenzung", "chat", "schreibstil",
                        "web", "vorlage", "huggingface", "feedback", "arena", "lehrer"):
            where += " AND origin = ?"
            params.append(filter)
        if ids is not None:
            ids = [int(i) for i in ids][:2000] or [-1]
            where += f" AND id IN ({','.join('?' * len(ids))})"
            params += ids
        rows = self.db.q(f"SELECT * FROM ft_examples WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
                         (*params, max(1, min(limit, 500)), max(0, offset)))
        total = self.db.val(f"SELECT count(*) FROM ft_examples WHERE {where}", params)
        return {"items": [self._example_out(r) for r in rows], "total": total}

    @staticmethod
    def _example_out(row: dict) -> dict:
        """Beispiel für Oberfläche und API – Werkzeug-Abläufe mit Kurzfassung der Schritte statt rohem JSON."""
        out = {**row, "approved": bool(row["approved"])}
        extra = out.pop("extra", "")
        if extra:
            out["flow"] = ds.flow_summary({"extra": extra})
            flow = ds.parse_extra(extra)
            if flow:  # vollständige Schritte zum Bearbeiten
                out["steps"] = flow["steps"]
                out["tools"] = [t.get("name") for t in flow.get("tools") or [] if isinstance(t, dict)]
            image = ds.extra_image(extra)
            if image:
                out["image"] = {"art": image.get("art") or "foto", "datei": image.get("datei") or "",
                                "text": image.get("text") or [], "eigenes_foto": bool(image.get("data")),
                                "url": f"/api/finetune/examples/{row['id']}/image"}
                click = ds.extra_click(extra)
                if click:
                    out["klick"] = {**click, "breite": image["breite"], "hoehe": image["hoehe"]}
        return out

    def add_examples(self, user: dict, dataset_id: str, items: list[dict], origin: str = "manuell",
                     dedupe: bool = False) -> int:
        self.require(user)
        current = self.dataset(dataset_id)
        rows = []
        seen: set[str] = set()
        dedupe = dedupe or origin in BULK_ORIGINS
        if dedupe:  # Massenquellen: nichts doppelt übernehmen, was der Datensatz schon hat
            seen = {ds._key(r["prompt"]) + "\x00" + ds._key(r["response"]) + ds.picture_key(r) for r in self.db.q(
                "SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ?", (current["id"],))}
        for item in items:
            prompt, response = ds.clean_text(item.get("prompt", "")), ds.clean_text(item.get("response", ""))
            if dedupe:
                key = ds._key(prompt) + "\x00" + ds._key(response) + ds.picture_key(item)
                if key in seen:
                    continue
                seen.add(key)
            extra = item.get("extra") or ""
            if extra and not isinstance(extra, str):
                extra = json.dumps(extra, ensure_ascii=False)
            if extra and not ds.keeps_extra(extra):
                extra = ""
            if prompt and response:
                rows.append((current["id"], prompt[:ds.MAX_CHARS], response[:ds.MAX_CHARS], str(item.get("source", ""))[:300],
                             item.get("origin") or origin, int(item.get("approved", True)), extra,
                             "test" if item.get("split") == "test" else "", now()))
        if rows:
            if len(rows) <= SINGLE:
                self.versions.before_edit(current["id"])
                recorded = contextlib.nullcontext()
            else:
                recorded = self.versions.change(current["id"], VERSION_REASONS.get(rows[0][4], "einzeln"), user=user)
            with recorded:
                self.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, source, origin, approved, extra, "
                             "split, created_at) VALUES(?,?,?,?,?,?,?,?,?)", rows)
                self.db.x("UPDATE ft_datasets SET updated_at = ?, status = CASE WHEN status = 'entwurf' THEN 'bereit' "
                          "ELSE status END WHERE id = ?", (now(), current["id"]))
        return len(rows)

    def update_example(self, user: dict, example_id: int, **fields: Any) -> dict:
        self.require(user)
        row = self.db.one("SELECT * FROM ft_examples WHERE id = ?", (example_id,))
        if not row:
            raise FinetuneError("Beispiel nicht gefunden.")
        updates = {}
        for key, limit in (("prompt", ds.MAX_CHARS), ("response", ds.MAX_CHARS)):
            if fields.get(key) is not None:
                value = str(fields[key]).strip()
                if not value:
                    raise FinetuneError("Frage und Antwort dürfen nicht leer sein.")
                updates[key] = value[:limit]
        if fields.get("approved") is not None:
            updates["approved"] = int(bool(fields["approved"]))
        if fields.get("split") is not None:
            updates["split"] = "test" if fields["split"] in ("test", True) else ""
        if fields.get("steps") is not None or fields.get("image_text") is not None:
            extra = ds.extra_dict(row.get("extra"))
            if fields.get("steps") is not None:
                if not ds.parse_extra(extra):
                    raise FinetuneError("Dieses Beispiel ist kein Werkzeug-Ablauf.")
                try:
                    extra["steps"] = ds.clean_steps(fields["steps"], bool(extra.get("endet_mit_aufruf")))
                except ds.DatasetError as exc:
                    raise FinetuneError(str(exc)) from None
            if fields.get("image_text") is not None:
                image = ds.extra_image(extra)
                if not image:
                    raise FinetuneError("Dieses Beispiel hat kein Bild.")
                from . import desktop_bilder, osint_bilder

                prompt = updates.get("prompt") or row["prompt"]
                if image.get("art") in desktop_bilder.ARTEN and not image.get("data"):
                    # gezeichneter Bildschirm: eine Zeile je Bedienelement; die Elementliste im Ergebnis zieht mit
                    desktop_bilder.namen_setzen(image, list(fields["image_text"]))
                    for step in extra.get("steps") or []:
                        if step.get("bild") and step.get("vorgegeben"):
                            step["content"] = desktop_bilder.ergebnis_erneuern(step.get("content") or "", image)
                else:
                    image["text"] = [str(x)[:200] for x in fields["image_text"] if str(x).strip()][:14]
                extra["image"] = image
                # die Frage zeigt, was die Texterkennung liest: mitziehen (nur, wenn das Bild an der Frage hängt)
                if "--- Angehängte Datei:" in prompt or image.get("art") not in desktop_bilder.ARTEN:
                    updates["prompt"] = osint_bilder.with_attachment(prompt, image)[:ds.MAX_CHARS]
            updates["extra"] = json.dumps(extra, ensure_ascii=False)
        if updates:
            self.versions.before_edit(row["dataset_id"])
            self.db.x(f"UPDATE ft_examples SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?",
                      (*updates.values(), example_id))
        row = self.db.one("SELECT * FROM ft_examples WHERE id = ?", (example_id,))
        return self._example_out(row)

    def example_image(self, example_id: int) -> tuple[bytes, str]:
        """Das Bild eines Beispiels – gezeichnet aus seiner Beschreibung oder das hochgeladene Foto."""
        from . import osint_bilder

        row = self.db.one("SELECT extra FROM ft_examples WHERE id = ?", (example_id,))
        image = ds.extra_image(row["extra"]) if row else None
        if not image:
            raise FinetuneError("Dieses Beispiel hat kein Bild.")
        return osint_bilder.render(image), osint_bilder.mime(image)

    def click_image(self, job_id: str, index: int) -> bytes:
        """Screen number ``index`` of the click test of a training, drawn from its description."""
        from .desktop_malen import render

        result = _loads(self.db.val("SELECT result FROM ft_jobs WHERE id = ?", (job_id,)), {})
        rows = (result.get("klick_eval") or {}).get("rows") or []
        if not 0 <= index < len(rows) or not rows[index].get("bild"):
            raise FinetuneError("Dieses Bild gibt es nicht.")
        return render(rows[index]["bild"])

    def replace_example_image(self, user: dict, example_id: int, name: str, data: bytes) -> dict:
        """Eigenes Foto statt des gezeichneten Bildes. Die Textzeilen (was die Texterkennung „liest“) bleiben und
        lassen sich danach anpassen."""
        from . import osint_bilder

        self.require(user)
        row = self.db.one("SELECT * FROM ft_examples WHERE id = ?", (example_id,))
        if not row:
            raise FinetuneError("Beispiel nicht gefunden.")
        if len(data) > 25 * 1024 * 1024:
            raise FinetuneError("Das Foto ist größer als 25 MB.")
        extra = ds.extra_dict(row["extra"])
        if (ds.extra_image(extra) or {}).get("art") in ("mac", "windows"):
            raise FinetuneError("Gezeichnete Bildschirme lassen sich nicht durch ein Foto ersetzen – die Klickpunkte im "
                                "Ablauf gehören zur Zeichnung. Die Beschriftungen kannst du ändern.")
        try:
            extra["image"] = osint_bilder.from_upload(name or "foto.jpg", data, ds.extra_image(extra) or {})
        except Exception as exc:  # noqa: BLE001 – kaputte oder unbekannte Bilder
            raise FinetuneError("Das Bild lässt sich nicht lesen.") from exc
        prompt = osint_bilder.with_attachment(row["prompt"], extra["image"])[:ds.MAX_CHARS]
        self.versions.before_edit(row["dataset_id"])
        self.db.x("UPDATE ft_examples SET extra = ?, prompt = ? WHERE id = ?",
                  (json.dumps(extra, ensure_ascii=False), prompt, example_id))
        return self._example_out(self.db.one("SELECT * FROM ft_examples WHERE id = ?", (example_id,)))

    def grow_preset(self, user: dict, dataset_id: str, count: int = 500) -> dict:
        """„Mehr erzeugen“: weitere Beispiele aus einer neuen erfundenen Welt der Vorlage, aus der der Datensatz
        stammt (z. B. OSINT). Jeder Aufruf nimmt den nächsten Startwert – nichts wiederholt sich."""
        self.require(user)
        current = self.dataset(dataset_id)
        info = dict((current["sources"] or {}).get("vorlage") or {})
        key = info.get("key", "")
        if key not in presets.PRESETS or not presets.PRESETS[key].get("grows"):
            raise FinetuneError("Dieser Datensatz stammt nicht aus einer Vorlage, die weitere Beispiele erzeugen kann.")
        count = max(50, min(int(count or 500), 5000))
        seeds = [int(x) for x in info.get("seeds") or [presets.PRESETS[key].get("seed", presets.preset_osint.SEED)]]
        seed = max(seeds) + 1
        items = presets.grow(key, seed, count, self.core.get("company_name"), self._assistant_name())
        # dieselbe Frage mit anderer Antwort wäre ein Widerspruch – solche Fragen bleiben weg
        asked = {ds._key(r["prompt"]) for r in self.db.q("SELECT prompt FROM ft_examples WHERE dataset_id = ?",
                                                           (current["id"],))}
        items = [i for i in items if ds.extra_click(i.get("extra")) or ds._key(ds.clean_text(i["prompt"])) not in asked]
        added = self.add_examples(user, current["id"], items, origin="vorlage", dedupe=True)
        sources = dict(current["sources"])
        sources["vorlage"] = {**info, "seeds": seeds + [seed], "added": int(info.get("added") or 0) + added}
        self.db.x("UPDATE ft_datasets SET sources = ?, updated_at = ? WHERE id = ?",
                  (json.dumps(sources, ensure_ascii=False), now(), current["id"]))
        self.core.audit("finetune_preset_grow", f"{key} +{added}", user)
        return {"added": added, "seed": seed, "dataset": self.dataset(current["id"])}

    def delete_example(self, user: dict, example_id: int) -> None:
        self.require(user)
        dataset_id = self.db.val("SELECT dataset_id FROM ft_examples WHERE id = ?", (example_id,))
        if dataset_id:
            self.versions.before_edit(dataset_id)
        self.db.x("DELETE FROM ft_examples WHERE id = ?", (example_id,))

    def bulk(self, user: dict, dataset_id: str, ids: list[int], action: str) -> dict:
        """Mehrere Beispiele auf einmal: freigeben, sperren, löschen, als Testfrage markieren oder zurück ins Training."""
        self.require(user)
        current = self.dataset(dataset_id)
        ids = [int(i) for i in ids][:5000]
        if not ids:
            return {"changed": 0}
        marks = ",".join("?" * len(ids))
        sql = {"freigeben": "UPDATE ft_examples SET approved = 1", "sperren": "UPDATE ft_examples SET approved = 0",
               "test": "UPDATE ft_examples SET split = 'test'", "training": "UPDATE ft_examples SET split = ''",
               "loeschen": "DELETE FROM ft_examples"}.get(action)
        if not sql:
            raise FinetuneError(f"Unbekannte Aktion: {action}")
        before = self.db.val(f"SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND id IN ({marks})",
                             (current["id"], *ids))
        if len(ids) <= SINGLE:
            self.versions.before_edit(current["id"])
        with self.versions.change(current["id"], "auswahl", action, user) if len(ids) > SINGLE else contextlib.nullcontext():
            self.db.x(f"{sql} WHERE dataset_id = ? AND id IN ({marks})", (current["id"], *ids))
            self.db.x("UPDATE ft_datasets SET updated_at = ? WHERE id = ?", (now(), current["id"]))
        return {"changed": before, "action": action}

    def import_examples(self, user: dict, dataset_id: str, text: str, filename: str = "",
                        options: dict | None = None) -> dict:
        opts = self.hub_options(options) if options else None
        try:
            items = ds.parse_import(text, filename, opts)
        except ds.DatasetError as exc:
            raise FinetuneError(str(exc)) from exc
        return self._store_import(user, dataset_id, items, filename, opts)

    def import_file(self, user: dict, dataset_id: str, data: bytes, filename: str = "",
                    options: dict | None = None) -> dict:
        """Hochgeladene Datei – auch Parquet (mit ``pyarrow``) und gepacktes JSONL (``.jsonl.gz``)."""
        name = (filename or "").lower()
        if name.endswith(".gz"):
            import gzip

            try:
                data = gzip.decompress(data)
            except OSError as exc:
                raise FinetuneError("Die gepackte Datei ließ sich nicht entpacken.") from exc
            filename = filename[:-3]
            name = name[:-3]
        if name.endswith(".parquet"):
            opts = self.hub_options(options)
            try:
                rows = hub._parquet_rows(data, 0, hub.MAX_IMPORT)
            except hub.HubError as exc:
                raise FinetuneError(str(exc).replace("und der Datensatz-Server hat ihn nicht aufbereitet", "")) from exc
            except Exception as exc:  # noqa: BLE001 – kaputte Datei
                raise FinetuneError(f"Die Parquet-Datei ließ sich nicht lesen ({exc.__class__.__name__}).") from exc
            items = ds.parse_rows(rows, opts)
            return self._store_import(user, dataset_id, items, filename, opts)
        return self.import_examples(user, dataset_id, data.decode("utf-8", "replace"), filename, options)

    def _store_import(self, user: dict, dataset_id: str, items: list[dict], filename: str,
                      opts: dict | None) -> dict:
        if opts:
            items, _report = ds.prepare(items, "", opts["max_tokens"])
            if opts.get("als_testfragen"):
                items = [{**i, "split": "test"} for i in items]
        source = f"Import › {Path(filename).name}" if filename else "Import"
        system = self.dataset(dataset_id)["system_prompt"].strip()
        for item in items:  # eigener Export: die Systemanweisung des Datensatzes nicht doppelt in den Ablauf
            extra = item.get("extra") or {}
            if system and str(extra.get("system", "")).startswith(system):
                extra["system"] = extra["system"][len(system):].strip()
        with self.versions.change(self.dataset(dataset_id)["id"], "import", Path(filename).name, user):
            added = self.add_examples(user, dataset_id, [{**i, "source": source} for i in items], origin="import")
        return {"added": added, "dataset": self.dataset(dataset_id)}

    def add_from_sources(self, user: dict, dataset_id: str, conversation_ids: list[str] | None = None,
                         contact_ids: list[str] | None = None, whatsapp: bool = False, limit: int = 400) -> dict:
        """Eigene Chats mit Ægis und/oder eigene WhatsApp-Antworten als Beispiele übernehmen (bleibt auf dem Gerät)."""
        self.require(user)
        current = self.dataset(dataset_id)
        items: list[dict] = []
        if conversation_ids is not None:
            clean = self._clean_sources(user, {"conversation_ids": conversation_ids})["conversation_ids"]
            if conversation_ids and not clean:
                raise FinetuneError("Diese Gespräche gehören nicht zu Ihrem Konto.")
            items += [{**p, "origin": "chat"} for p in ds.chat_pairs(self.core, user, clean or None, limit)]
        if whatsapp or contact_ids:
            clean = self._clean_sources(user, {"contact_ids": contact_ids or []})["contact_ids"]
            if contact_ids and not clean:
                raise FinetuneError("Diese WhatsApp-Kontakte gehören nicht zu Ihrem Konto.")
            items += [{**p, "origin": "schreibstil"} for p in ds.whatsapp_pairs(self.core, user, clean or None, limit)]
        if not items:
            raise FinetuneError("Keine passenden Nachrichten gefunden. Für den Schreibstil braucht es importierte "
                                "WhatsApp-Einzelchats mit eigenen Antworten.")
        if any(i["origin"] == "schreibstil" for i in items) and not current["sensitive"]:
            self.db.x("UPDATE ft_datasets SET sensitive = 1 WHERE id = ?", (current["id"],))  # privat bleibt privat
        added = self.add_examples(user, current["id"], items)
        return {"added": added, "dataset": self.dataset(current["id"])}

    def source_options(self, user: dict) -> dict:
        """Eigene Gespräche mit Ægis und eigene WhatsApp-Kontakte zur Auswahl (nur des angemeldeten Nutzers)."""
        chats = self.db.q("SELECT c.id, c.title, c.updated_at, (SELECT count(*) FROM messages m WHERE "
                          "m.conversation_id = c.id AND m.role = 'assistant') AS answers FROM conversations c "
                          "WHERE c.user_id = ? ORDER BY c.updated_at DESC LIMIT 60", (user["id"],))
        contacts = self.db.q("SELECT k.id, k.name, k.relation, (SELECT count(*) FROM social_messages m JOIN social_chats "
                             "c ON c.id = m.chat_id WHERE c.contact_id = k.id AND c.kind = 'einzel' AND m.is_me = 1) "
                             "AS mine FROM social_contacts k WHERE k.user_id = ? ORDER BY mine DESC, k.name LIMIT 200",
                             (user["id"],))
        return {"conversations": [dict(c) for c in chats if c["answers"]],
                "contacts": [dict(c) for c in contacts if c["mine"]]}

    def quality(self, dataset_id: str, max_tokens: int = ds.LONG_TOKENS) -> dict:
        current = self.dataset(dataset_id)
        # Test questions first: of two equal examples the test question stays
        rows = self.db.q("SELECT id, prompt, response, origin, extra, split FROM ft_examples WHERE dataset_id = ? AND "
                         "approved = 1 ORDER BY split DESC, id", (current["id"],))
        # Thousands of examples take seconds on the Pi – the same data is only checked once
        stamp = zlib.crc32(repr((max_tokens, current["system_prompt"], [tuple(dict(r).values()) for r in rows])).encode())
        cached = self._quality_cache.get(current["id"])
        if not cached or cached[0] != stamp:
            cached = (stamp, ds.quality(rows, max_tokens=max_tokens, system=current["system_prompt"]))
            self._quality_cache.pop(current["id"], None)
            self._quality_cache[current["id"]] = cached
            while len(self._quality_cache) > 8:
                self._quality_cache.pop(next(iter(self._quality_cache)))
        report = dict(cached[1], fix_default=list(self.FIX_BY_DEFAULT))
        report["origins"] = {r["origin"]: r["n"] for r in self.db.q(
            "SELECT origin, count(*) AS n FROM ft_examples WHERE dataset_id = ? GROUP BY origin", (current["id"],))}
        report["tests"] = self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND split = 'test'",
                                      (current["id"],))
        return report

    def prepare_dataset(self, user: dict, dataset_id: str, max_tokens: int = ds.LONG_TOKENS) -> dict:
        """Datensatz dauerhaft trainierbar machen: säubern (HTML-Reste, Leerraum), Leeres und Doppeltes löschen, zu
        lange Beispiele an einer Satzgrenze kürzen. Testfragen und gesperrte Beispiele werden mit aufbereitet."""
        self.require(user)
        current = self.dataset(dataset_id)
        if current["generating"]:
            raise FinetuneError("Für diesen Datensatz entstehen gerade Beispiele – bitte danach aufbereiten.")
        rows = self.db.q("SELECT id, prompt, response, split, approved, extra FROM ft_examples WHERE dataset_id = ? "
                         "ORDER BY split DESC, approved DESC, id", (current["id"],))  # Testfragen behalten Vorrang
        kept, report = ds.prepare(rows, current["system_prompt"], max(256, min(ds.MAX_TOKENS, int(max_tokens))))
        keep = {r["id"]: r for r in kept}
        remove = [r["id"] for r in rows if r["id"] not in keep]
        original = {r["id"]: (r["prompt"], r["response"]) for r in rows}
        changes = [(r["prompt"][:ds.MAX_CHARS], r["response"][:ds.MAX_CHARS], r["id"]) for r in kept
                   if original[r["id"]] != (r["prompt"], r["response"])]
        with self.versions.change(current["id"], "aufbereitet", ds.prepare_summary(report), user):
            if remove:
                self.db.many("DELETE FROM ft_examples WHERE id = ?", [(i,) for i in remove])
            if changes:
                self.db.many("UPDATE ft_examples SET prompt = ?, response = ? WHERE id = ?", changes)
            self.db.x("UPDATE ft_datasets SET updated_at = ? WHERE id = ?", (now(), current["id"]))
        self.core.audit("finetune_prepare", f"{current['name']}: {ds.prepare_summary(report) or 'nichts zu tun'}", user)
        return {**report, "removed": len(remove), "changed": len(changes), "summary": ds.prepare_summary(report),
                "dataset": self.dataset(current["id"])}

    # One-click clean-up: what is wrong in almost every case. The rest (short, long, personal data, other language …) can be
    # meant that way – the user ticks it.
    FIX_BY_DEFAULT = ("doppelt", "fastgleich", "leck", "geheimnis", "echo", "widerspruch", "format")

    def fix_quality(self, user: dict, dataset_id: str, kinds: list[str]) -> dict:
        """Doppelte löschen, alles andere Beanstandete sperren (nicht löschen – der Nutzer kann es prüfen)."""
        self.require(user)
        report = self.quality(dataset_id)
        changed = {}
        with self.versions.change(self.dataset(dataset_id)["id"], "bereinigt", user=user):
            for issue in report["issues"]:
                if issue["kind"] not in kinds:
                    continue
                action = "loeschen" if issue["kind"] == "doppelt" else "sperren"
                changed[issue["kind"]] = self.bulk(user, dataset_id, issue["ids"], action)["changed"]
        return {"changed": changed, "quality": self.quality(dataset_id)}

    async def augment(self, user: dict, dataset_id: str, paraphrases: int = 2, refusals: int = 8,
                      contact: str = "", limit: int = 120) -> dict:
        """Datensatz erweitern: jede Frage umformulieren (gleiche Antwort) und Abgrenzungs-Beispiele dazu.

        Mit Lehrer-Modell (beim sensiblen Datensatz nur lokal) klingen die Fragen natürlicher; ohne KI nimmt Ægis
        feste Umformulierungen und typische Fragen außerhalb des Themas."""
        self.require(user)
        current = self.dataset(dataset_id)
        teacher_spec = current["teacher"] or "ohne"
        if current["sensitive"] and not self._is_local_teacher(teacher_spec):
            teacher_spec = "ohne"
        teacher = self._teacher(teacher_spec)
        rows = self.db.q("SELECT prompt, response, source FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND "
                         "split = '' AND origin NOT IN ('umformuliert', 'abgrenzung') ORDER BY id LIMIT ?",
                         (current["id"], max(1, min(limit, 400))))
        paraphrases = max(0, min(int(paraphrases or 0), 5))
        items: list[dict] = []
        if paraphrases and rows:
            if teacher:
                for start in range(0, len(rows), 10):
                    chunk = rows[start:start + 10]
                    listing = "\n".join(f"{i + 1}. {r['prompt']}" for i, r in enumerate(chunk))
                    try:
                        found = ds.parse_paraphrases(await teacher([{"role": "user", "content": ds.PARA_PROMPT.format(
                            n=paraphrases, fragen=listing)}]))
                    except Exception as exc:  # noqa: BLE001 – Lehrer nicht erreichbar → ohne KI weiter
                        log.info("Feintuning: Umformulieren ohne KI (%s)", exc)
                        found = {}
                    for i, row in enumerate(chunk):
                        variants = found.get(i + 1) or ds.paraphrase_rule(row["prompt"], paraphrases)
                        items += [{"prompt": v, "response": row["response"], "source": row["source"],
                                   "origin": "umformuliert"} for v in variants[:paraphrases]]
            else:
                for row in rows:
                    items += [{"prompt": v, "response": row["response"], "source": row["source"],
                               "origin": "umformuliert"} for v in ds.paraphrase_rule(row["prompt"], paraphrases)]
        refusals = max(0, min(int(refusals or 0), 30))
        if refusals:
            got: list[dict] = []
            if teacher:
                topics = ", ".join(sorted({(r["source"] or "").split("›")[-1].strip() for r in rows if r["source"]})[:15]
                                   ) or current["name"]
                try:
                    got = [{**p, "source": "Abgrenzung", "origin": "abgrenzung"} for p in ds.parse_pairs(
                        await teacher([{"role": "user", "content": ds.REFUSE_PROMPT.format(
                            themen=topics, n=refusals, stelle=contact or "die zuständige Stelle",
                            stil=current["style"] or "freundlich, kurz")}]))][:refusals]
                except Exception as exc:  # noqa: BLE001
                    log.info("Feintuning: Abgrenzung ohne KI (%s)", exc)
            items += got or ds.refusal_rule(refusals, contact)
        if not items:
            raise FinetuneError("Nichts zu erweitern – es gibt noch keine freigegebenen Beispiele.")
        existing = {(r["prompt"].strip().lower()) for r in self.db.q(
            "SELECT prompt FROM ft_examples WHERE dataset_id = ?", (current["id"],))}
        fresh = [i for i in items if i["prompt"].strip().lower() not in existing]
        with self.versions.change(current["id"], "erweitert", user=user):
            added = self.add_examples(user, current["id"], fresh)
        return {"added": added, "paraphrased": sum(1 for i in fresh if i["origin"] == "umformuliert"),
                "refusals": sum(1 for i in fresh if i["origin"] == "abgrenzung"), "teacher": teacher_spec,
                "dataset": self.dataset(current["id"])}

    # --- Fertige Datensätze ----------------------------------------------------------------------------
    def preset_list(self) -> list[dict]:
        return presets.overview(self.core.get("company_name"), self._assistant_name())

    def _assistant_name(self) -> str:
        try:
            return (self.core.get("assistant_name") or "Ægis").strip() or "Ægis"
        except KeyError:  # (noch) keine eigene Einstellung für den Namen des Assistenten
            return "Ægis"

    def create_from_preset(self, user: dict, key: str, name: str = "", assistant: str = "",
                           size: str | None = None) -> dict:
        """Übernimmt eine Vorlage als eigenen Datensatz: Beispiele freigegeben, Testfragen beiseitegelegt. Große
        Vorlagen (OSINT) haben einen wählbaren Umfang (``size``)."""
        self.require(user)
        if key not in presets.PRESETS:
            raise FinetuneError(f"Unbekannte Vorlage „{key}“. Verfügbar: {', '.join(presets.PRESETS)}.")
        if size and presets.sizes(presets.PRESETS[key]) and size not in presets.sizes(presets.PRESETS[key]):
            raise FinetuneError(f"Unbekannter Umfang „{size}“. Möglich: {', '.join(presets.sizes(presets.PRESETS[key]))}.")
        data = presets.materialize(key, self.core.get("company_name"), (assistant or "").strip()[:40]
                                   or self._assistant_name(), size)
        current = self.create_dataset(user, name or data["name"], data["kind"], data["description"],
                                      system_prompt=data["system"], traits=data["traits"], sensitive=False)
        with self.versions.change(current["id"], "vorlage", data["name"], user):
            self._fill_preset(user, current, key, data)
        self.core.audit("finetune_preset", key, user)
        return self.dataset(current["id"])

    def _fill_preset(self, user: dict, current: dict, key: str, data: dict) -> None:
        self.add_examples(user, current["id"], [{**e, "source": e.get("source") or "Vorlage"} for e in data["examples"]],
                          origin="vorlage")
        self.add_examples(user, current["id"], [{**e, "source": "Vorlage (Testfrage)"} for e in data["tests"]],
                          origin="vorlage")
        if data.get("test_flows"):
            self.add_examples(user, current["id"], [{**e, "split": "test"} for e in data["test_flows"]], origin="vorlage")
        tests = [e["prompt"] for e in data["tests"]]
        if tests:
            marks = ",".join("?" * len(tests))
            self.db.x(f"UPDATE ft_examples SET split = 'test' WHERE dataset_id = ? AND prompt IN ({marks})",
                      (current["id"], *tests))
        # Werkzeug-Abläufe: jeden zehnten als Testfrage beiseitelegen – daran misst Ægis nach dem Training, ob die
        # Aufrufe sitzen (Werkzeug-Bewertung vorher/nachher), an Abläufen, die das Modell nie gesehen hat
        flows = [r["id"] for r in self.db.q("SELECT id FROM ft_examples WHERE dataset_id = ? AND extra != '' "
                                            "ORDER BY id", (current["id"],))]
        picked = flows[4::10] if len(flows) >= 30 and not data.get("test_flows") else []
        if picked:
            self.db.x(f"UPDATE ft_examples SET split = 'test' WHERE id IN ({','.join('?' * len(picked))})", tuple(picked))
        info = {"key": key, "size": data.get("size") or ""}
        if presets.PRESETS[key].get("grows"):
            info["seeds"] = [presets.PRESETS[key].get("seed", presets.preset_osint.SEED)]
        sources = {**self.dataset(current["id"])["sources"], "vorlage": info}
        self.db.x("UPDATE ft_datasets SET sources = ? WHERE id = ?", (json.dumps(sources, ensure_ascii=False),
                                                                      current["id"]))

    # --- Webseiten als Quelle ----------------------------------------------------------------------------
    def start_web(self, user: dict, dataset_id: str, urls: list[str] | str, mode: str = "seiten", max_pages: int = 20,
                  faq: bool = True, texts: bool = True, target: int = 40) -> dict:
        """Liest öffentliche Webseiten im Hintergrund (robots.txt, Pausen, SSRF-Schutz) und macht daraus Beispiele:
        gefundene Fragen und Antworten direkt, den übrigen Text über die normale Erzeugung."""
        self.require(user)
        current = self.dataset(dataset_id)
        if current["generating"]:
            raise FinetuneError("Für diesen Datensatz entstehen gerade schon Beispiele.")
        if mode not in webscrape.MODES:
            raise FinetuneError("Bereich ist „seiten“ (nur diese Adressen) oder „bereich“ (verlinkte Seiten im selben "
                                "Ordner der Website).")
        start = webscrape.parse_urls(urls)
        if not start:
            raise FinetuneError("Bitte mindestens eine Webadresse angeben, z. B. https://www.beispiel.de/faq")
        bad = [(u, webscrape.blocked_reason(u)) for u in start if webscrape.blocked_reason(u)]
        if bad and len(bad) == len(start):
            raise FinetuneError(f"{bad[0][0]}: {bad[0][1]}.")
        limit = max(1, min(int(max_pages or 20), webscrape.MAX_PAGES))
        sources = dict(current["sources"])
        sources["web"] = {"urls": start, "mode": mode, "max_pages": limit, "pages": [], "skipped": [], "at": now()}
        self.db.x("UPDATE ft_datasets SET sources = ?, status = 'erzeugt', error = '', progress = ?, updated_at = ? "
                  "WHERE id = ?", (json.dumps(sources, ensure_ascii=False),
                                   json.dumps({"phase": "web", "done": 0, "total": limit if mode == "bereich"
                                               else len(start), "examples": 0}), now(), current["id"]))
        task = asyncio.get_running_loop().create_task(
            self._recorded(self._web(user, current, start, mode, limit, faq, texts, target), current["id"], "web", start[0], user))
        self._gen_tasks[current["id"]] = task
        self.core.audit("finetune_web", f"{current['name']}: {', '.join(start)[:300]}", user)
        return self.dataset(current["id"])

    async def _web(self, user: dict, current: dict, urls: list[str], mode: str, limit: int, faq: bool, texts: bool,
                   target: int) -> None:
        dataset_id = current["id"]

        async def progress(info: dict) -> None:
            self.db.x("UPDATE ft_datasets SET progress = ? WHERE id = ?", (json.dumps(
                {"phase": "web", "done": info["pages"] + info["skipped"], "total": max(info["limit"], 1),
                 "pages": info["pages"], "skipped": info["skipped"], "current": info["current"], "examples": 0}),
                dataset_id))

        try:
            result = await webscrape.scrape(urls, mode, limit, transport=self.core.http_transport, progress=progress,
                                            delay=self.web_delay)
            pages, skipped = result["pages"], result["skipped"]
            added = 0
            if faq:
                pairs = [{"prompt": f["q"], "response": f["a"], "source": p["url"][:300]} for p in pages for f in p["faq"]]
                added += self.add_examples(user, dataset_id, ds.prepare(pairs, "", ds.LONG_TOKENS)[0], origin="web")
            fresh = self.dataset(dataset_id)
            sources = dict(fresh["sources"])
            sources["web"] = {**sources.get("web", {}), "pages": [
                {"url": p["url"], "title": p["title"], "chars": len(p["text"]), "faq": len(p["faq"])} for p in pages],
                "skipped": skipped[:50], "at": now()}
            self.db.x("UPDATE ft_datasets SET sources = ? WHERE id = ?", (json.dumps(sources, ensure_ascii=False),
                                                                         dataset_id))
            passages: list[dict] = []
            if texts:
                for page in pages:
                    passages += ds.split_text(page["text"], f"{page['title']} – {page['url']}"[:300])
            if passages and target:
                teacher = fresh["teacher"] or "ohne"
                if fresh["sensitive"] and not self._is_local_teacher(teacher):
                    teacher = "ohne"
                self.db.x("UPDATE ft_datasets SET progress = ? WHERE id = ?", (json.dumps(
                    {"phase": "erzeugen", "done": 0, "total": len(passages), "examples": added}), dataset_id))

                async def gen_progress(done: int, total: int, count: int) -> None:
                    self.db.x("UPDATE ft_datasets SET progress = ? WHERE id = ?", (json.dumps(
                        {"phase": "erzeugen", "done": done, "total": total, "examples": added + count}), dataset_id))
                kind = fresh["kind"] if fresh["kind"] in ("richtlinien", "wissen") else "wissen"
                examples = await ds.build(passages, kind, fresh["per_passage"], fresh["style"], self._teacher(teacher),
                                          traits=fresh["traits"], target=target, progress=gen_progress)
                for example in examples:
                    example["origin"] = "web"
                added += self.add_examples(user, dataset_id, ds.prepare(examples, "", ds.LONG_TOKENS)[0], origin="web")
            if not pages:
                reason = skipped[0]["reason"] if skipped else "keine Antwort"
                raise FinetuneError(f"Keine Seite lesbar ({reason}).")
            self.db.x("UPDATE ft_datasets SET status = 'bereit', updated_at = ? WHERE id = ?", (now(), dataset_id))
            self.core.notify(user["id"], f"Datensatz „{current['name']}“: {len(pages)} Webseiten gelesen, {added} "
                             "Beispiele – bitte prüfen.", f"#/feintuning/daten/{dataset_id}", push=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Feintuning-Web %s: %s", dataset_id, exc)
            self.db.x("UPDATE ft_datasets SET status = 'fehler', error = ? WHERE id = ?", (str(exc)[:500], dataset_id))
        finally:
            self._gen_tasks.pop(dataset_id, None)

    # --- Öffentliche Datensätze (Hugging Face) ------------------------------------------------------
    def hf_token(self) -> str:
        try:
            return (self.core.get("huggingface_token") or "").strip()
        except KeyError:
            return ""

    async def hub_search(self, user: dict, query: str, german: bool = False, limit: int = 20) -> dict:
        self.require(user)
        try:
            items = await hub.search(query, german, limit, transport=self.core.http_transport, token=self.hf_token())
        except hub.HubError as exc:
            raise FinetuneError(str(exc)) from exc
        return {"query": query, "german": german, "items": items, "suggestions": [
            {"label": label, "query": q} for label, q in hub.SEARCHES], "token": bool(self.hf_token())}

    async def hub_preview(self, user: dict, dataset: str, config: str = "", split: str = "",
                          spalten: dict | None = None, options: dict | None = None) -> dict:
        self.require(user)
        try:
            info = await hub.preview(dataset, config, split, transport=self.core.http_transport,
                                     token=self.hf_token(), spalten=spalten, options=self.hub_options(options))
        except hub.HubError as exc:
            raise FinetuneError(str(exc)) from exc
        tip = next((e for e in hub.EMPFEHLUNGEN if e["id"].lower() == info["dataset"].lower()), None)
        if tip:
            info["empfehlung"] = tip
        return info

    @staticmethod
    def hub_options(options: dict | None) -> dict:
        """Einstellungen für den Import geprüft: Zuordnung, Filter, Gedanken, Länge, Testfragen."""
        options = dict(options or {})
        mapping = options.get("zuordnung")
        if isinstance(mapping, str):
            mapping = "auto" if mapping.strip().lower() in ("auto", "automatisch", "ja", "true") else None
        elif isinstance(mapping, dict):
            mapping = {str(k)[:120]: (v if isinstance(v, (str, dict)) else "") for k, v in list(mapping.items())[:200]}
        else:
            mapping = None
        words = options.get("filter")
        if isinstance(words, str):
            words = [w.strip() for w in re.split(r"[,;]", words) if w.strip()]
        words = [str(w)[:40] for w in words or []][:10]
        try:
            max_tokens = int(options.get("max_tokens") or IMPORT_TOKENS)
        except (TypeError, ValueError):
            max_tokens = IMPORT_TOKENS
        return {"zuordnung": mapping, "nur_zugeordnet": bool(options.get("nur_zugeordnet")) and bool(mapping),
                "filter": words, "gedanken": bool(options.get("gedanken")),
                "system": options.get("system") if options.get("system") in ("auto", "behalten", "weg") else "auto",
                "max_tokens": max(512, min(ds.LONG_TOKENS, max_tokens)), "als_testfragen": bool(options.get("als_testfragen"))}

    async def start_hub_import(self, user: dict, dataset: str, config: str = "", split: str = "", limit: int = 500,
                               offset: int = 0, dataset_id: str = "", name: str = "", spalten: dict | None = None,
                               options: dict | None = None) -> dict:
        """Übernimmt Zeilen eines Hugging-Face-Datensatzes im Hintergrund – in einen bestehenden oder neuen Datensatz.
        ``options``: Werkzeug-Zuordnung (``zuordnung`` = "auto" oder {fremd: ægis}), ``nur_zugeordnet``, ``filter``
        (Stichwörter in Werkzeugnamen), ``gedanken`` (<think> behalten), ``max_tokens``, ``als_testfragen``."""
        self.require(user)
        opts = self.hub_options(options)
        info = await self.hub_preview(user, dataset, config, split, spalten, opts)
        if not info["usable"]:
            raise FinetuneError(f"„{info['dataset']}“ hat kein Format, das Ægis erkennt (Spalten: "
                                f"{', '.join(info['columns'][:8])}). Passend sind z. B. instruction/output, "
                                "question/answer, Chat-Verläufe (messages/conversations) mit oder ohne "
                                "Werkzeugaufrufe, query/tools/answers oder Recherche-Verläufe mit Tags. Die Spalten "
                                "lassen sich auch von Hand zuordnen.")
        if dataset_id:
            current = self.dataset(dataset_id)
        else:
            current = self.create_dataset(user, name or info["dataset"].split("/")[-1].replace("_", " ")[:80], "frei",
                                          f"Aus Hugging Face: {info['dataset']} ({info['config']}/{info['split']})",
                                          sensitive=False)
        if current["generating"]:
            raise FinetuneError("Für diesen Datensatz entstehen gerade schon Beispiele.")
        limit = max(1, min(int(limit or 500), hub.MAX_IMPORT))
        total = min(limit, max(0, info["total"] - int(offset or 0))) if info["total"] else limit
        sources = dict(current["sources"])
        sources["huggingface"] = {"dataset": info["dataset"], "config": info["config"], "split": info["split"],
                                  "offset": int(offset or 0), "limit": limit, "format": info["format"]["label"],
                                  "license": (info.get("empfehlung") or {}).get("lizenz", ""), "at": now(),
                                  "spalten": spalten or None, "options": {**opts, "zuordnung": opts["zuordnung"]}}
        self.db.x("UPDATE ft_datasets SET sources = ?, status = 'erzeugt', error = '', progress = ?, updated_at = ? "
                  "WHERE id = ?", (json.dumps(sources, ensure_ascii=False),
                                   json.dumps({"phase": "hub", "done": 0, "total": total, "examples": 0}), now(),
                                   current["id"]))
        task = asyncio.get_running_loop().create_task(self._recorded(
            self._hub_import(user, current, info, limit, int(offset or 0), opts), current["id"], "huggingface",
            info["dataset"], user))
        self._gen_tasks[current["id"]] = task
        self.core.audit("finetune_hub", f"{current['name']}: {info['dataset']} ({limit})", user)
        return self.dataset(current["id"])

    async def _hub_import(self, user: dict, current: dict, info: dict, limit: int, offset: int,
                          opts: dict | None = None) -> None:
        dataset_id = current["id"]
        opts = opts or self.hub_options(None)
        opts["_aegis"] = hf_formate._aegis_schemas()  # einmal statt je Zeile
        added = seen = skipped = shortened = flows = 0
        try:
            async with hub._client(self.core.http_transport, self.hf_token()) as client:
                position = offset
                while seen < limit:
                    data = await hub.rows(info["dataset"], info["config"], info["split"], position,
                                          min(hub.PAGE, limit - seen), client=client)
                    batch = data.get("rows") or []
                    if not batch:
                        break
                    items = []
                    for row in batch:
                        found = hub.convert(row.get("row") or {}, info["format"], opts)
                        skipped += 0 if found else 1  # passt nicht, Filter, fehlende Pflichtangabe
                        for example in found:
                            item = {"prompt": example["prompt"], "response": example["response"],
                                    "source": f"huggingface:{info['dataset']}"[:300]}
                            if example.get("extra"):
                                item["extra"] = example["extra"]
                            if opts.get("als_testfragen"):
                                item["split"] = "test"
                            items.append(item)
                    items, report = ds.prepare(items, "", opts["max_tokens"])  # trainierbar machen: säubern, kürzen
                    skipped += report["empty"] + report["too_long"]
                    shortened += report["shortened"]
                    flows += sum(1 for i in items if i.get("extra"))
                    added += self.add_examples(user, dataset_id, items, origin="huggingface")
                    seen += len(batch)
                    position += len(batch)
                    self.db.x("UPDATE ft_datasets SET progress = ? WHERE id = ?", (json.dumps(
                        {"phase": "hub", "done": seen, "total": limit, "examples": added}), dataset_id))
                    if len(batch) < hub.PAGE and position >= (info["total"] or position):
                        break
            if not added:
                raise FinetuneError("Keine verwendbaren Zeilen gefunden.")
            fresh = self.dataset(dataset_id)
            sources = dict(fresh["sources"])
            sources["huggingface"] = {**sources.get("huggingface", {}), "rows": seen, "added": added,
                                      "skipped": skipped, "shortened": shortened, "flows": flows, "at": now()}
            self.db.x("UPDATE ft_datasets SET sources = ?, status = 'bereit', updated_at = ? WHERE id = ?",
                      (json.dumps(sources, ensure_ascii=False), now(), dataset_id))
            self.core.notify(user["id"], f"Datensatz „{current['name']}“: {added} Beispiele aus Hugging Face "
                             f"({info['dataset']}) übernommen" + (f", davon {flows} Werkzeug-Abläufe" if flows else "")
                             + ".", f"#/feintuning/daten/{dataset_id}", push=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Feintuning-Hub %s: %s", dataset_id, exc)
            message = str(exc)
            if added:
                message = f"Nach {added} Beispielen abgebrochen: {message}"
            self.db.x("UPDATE ft_datasets SET status = ?, error = ? WHERE id = ?",
                      ("bereit" if added else "fehler", message[:500], dataset_id))
        finally:
            self._gen_tasks.pop(dataset_id, None)

    # --- Modelle umbenennen ------------------------------------------------------------------------------
    async def rename_model(self, user: dict, model: str, label: str, technical: str | None = None) -> dict:
        """Gibt einem lokalen Modell einen neuen Anzeigenamen (z. B. „Ægis“) und – wenn es auf diesem Rechner liegt –
        auch eine neue Ollama-Kennung (``aegis``). Feingetunte Modelle dürfen alle mit Feintuning-Recht umbenennen,
        andere lokale Modelle nur Admins. Ist das Modell gerade im Lokal-Modus aktiv, zieht Ægis die Auswahl mit."""
        self.require(user)
        model, label = (model or "").strip(), re.sub(r"\s+", " ", label or "").strip()[:40]
        job = self.db.one("SELECT * FROM ft_jobs WHERE model_name = ? OR id = ? ORDER BY created_at DESC LIMIT 1",
                          (model, model)) or self.db.one(
            "SELECT * FROM ft_jobs WHERE lower(name) = lower(?) AND model_name != '' ORDER BY created_at DESC LIMIT 1",
            (model,))
        if job:
            model = job["model_name"]
        elif user.get("role") != "admin":
            raise FinetuneError("Nur Admins können Modelle umbenennen, die nicht aus dem Feintuning stammen.")
        if not model or not label:
            raise FinetuneError("Bitte Modell und neuen Namen angeben.")
        new = (technical or "").strip().lower() or slug(label)
        if not re.fullmatch(r"[a-z0-9][a-z0-9._\-]{0,60}(:[a-z0-9._\-]{1,30})?", new):
            raise FinetuneError("Die technische Kennung darf nur Kleinbuchstaben, Ziffern, Punkt, Bindestrich und "
                                "einen Doppelpunkt enthalten, z. B. „aegis“ oder „aegis:v2“.")
        here = await self.local_models()
        notes: list[str] = []
        renamed = False
        same = new == model or f"{new}:latest" == model or new == model.removesuffix(":latest")
        if not same:
            if new in here or f"{new}:latest" in here:
                raise FinetuneError(f"Die Kennung „{new}“ ist auf diesem Rechner schon vergeben. Bitte eine andere "
                                    "wählen oder das andere Modell zuerst löschen.")
            if model in here:
                client = bridge.ollama(self.core)
                try:
                    await _maybe(client.create_model(new, model))  # Kopie teilt die Dateien, kostet kaum Platz
                except Exception as exc:  # noqa: BLE001
                    raise FinetuneError(f"Umbenennen in Ollama fehlgeschlagen: {exc}") from exc
                try:
                    await _maybe(client.delete(model))
                except Exception as exc:  # noqa: BLE001 – alte Kennung bleibt dann zusätzlich stehen
                    notes.append(f"Die alte Kennung „{model}“ ließ sich nicht entfernen: {exc}")
                renamed = True
            else:
                notes.append("Das Modell liegt nicht auf diesem Rechner – geändert ist nur der Anzeigename. Die "
                             "technische Kennung lässt sich auf dem Rechner ändern, auf dem es liegt.")
        final = new if renamed else model
        entry = None
        module = bridge._localai("models")
        if module is not None:
            entry = module.get(self.core, model)
            module.register_model(self.core, final, (entry or {}).get("source") or ("feintuning" if job else "eigen"),
                                  label=label, base=(entry or {}).get("base", ""), meta=(entry or {}).get("meta") or {})
            if renamed:
                module.forget(self.core, model)
        if renamed:
            self.db.x("UPDATE ft_jobs SET model_name = ? WHERE model_name = ?", (final, model))
            self.arena.rename(model, final)
            self.modeltests.rename(model, final)
            if self.core.get("local_model") == model:
                self.core.set("local_model", final, user["id"])
                notes.append("Der Lokal-Modus nutzt jetzt den neuen Namen.")
        if job:
            result = self.job(job["id"])["result"]
            result["label"] = label
            self.db.x("UPDATE ft_jobs SET result = ? WHERE id = ?", (safe_dumps(result), job["id"]))
        self.core.audit("local_model_rename", f"{model} → {final} („{label}“)", user)
        return {"model": final, "previous": model, "label": label, "renamed": renamed, "notes": notes,
                "job_id": job["id"] if job else ""}

    def export_jsonl(self, dataset_id: str, images: bool = False) -> str:
        """Alle freigegebenen Beispiele als JSONL (Chat-Format). Mit ``images`` bekommen Bild-Beispiele das Bild selbst
        dazu – als Teil der ersten Nutzer-Nachricht (``{"type": "image", "image": "data:…"}``), so wie es
        Trainingsprogramme für bildfähige Modelle wie Qwen-VL erwarten."""
        from . import osint_bilder

        current = self.dataset(dataset_id)
        rows = self.db.q("SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ? AND approved = 1 "
                         "ORDER BY id", (current["id"],))
        lines = []
        for r in rows:
            chat = ds.to_chat(r, current["system_prompt"], marks=True)
            image = ds.extra_image(r["extra"]) if images else None
            if image:  # an die markierte Nachricht (Bildschirmfoto im Ergebnis), sonst an die erste Frage
                first = next((m for m in chat["messages"] if m.get("_bild")), None) or \
                    next(m for m in chat["messages"] if m["role"] == "user")
                first["content"] = [{"type": "image", "image": osint_bilder.data_url(image)},
                                    {"type": "text", "text": first["content"]}]
            chat["messages"] = [ds.unmark(m) for m in chat["messages"]]
            lines.append(json.dumps(chat, ensure_ascii=False))
        return "\n".join(lines) + "\n"

    # --- Beispiele erzeugen ---------------------------------------------------------------------------
    def _is_local_teacher(self, spec: str) -> bool:
        pid = spec.partition(":")[0]
        if pid in ("ollama", "demo", "", "ohne"):
            return True
        if pid == "custom":
            base = self.core.get("custom_base_url")
            return bool(re.match(r"https?://(127\.0\.0\.1|localhost|\[::1\])[:/]", base))
        return False

    async def teacher_options(self, user: dict) -> list[dict]:
        from ..llm import chat_models

        options = [{"id": "ohne", "label": "Ohne KI (Regeln, offline)", "local": True}]
        for name in await self.local_models():
            options.append({"id": f"ollama:{name}", "label": f"Lokal: {name}", "local": True})
        for model in chat_models(self.core, with_local=False):
            spec = f"{model['provider']}:{model['model']}"
            options.append({"id": spec, "label": f"{model['provider_label']}: {model['model']}",
                            "local": self._is_local_teacher(spec)})
        return options

    async def local_models(self) -> list[str]:
        try:
            client = bridge.ollama(self.core)
            tags = await asyncio.wait_for(_maybe(client.tags()), 4)
        except Exception:  # noqa: BLE001 – Ollama aus oder nicht installiert
            return []
        if isinstance(tags, dict):
            tags = tags.get("models") or []
        out = []
        for tag in tags or []:
            name = tag if isinstance(tag, str) else (tag.get("name") or tag.get("model") or "")
            if name:
                out.append(name)
        return out

    def _teacher(self, spec: str):
        from .. import usage
        from ..llm import get_provider

        spec = (spec or "").strip()
        if spec in ("", "ohne"):
            return None
        pid, _, model = spec.partition(":")
        provider = get_provider(self.core, pid)

        async def call(messages: list[dict]) -> str:
            from .. import servertext

            with usage.area("feintuning"), servertext.using("de"):  # training data stays German
                result = await provider.chat(model, messages, temperature=0.7)
            return result.text
        return call

    def require_teacher(self, current: dict, spec: str) -> None:
        """Nur lokale Lehrer für sensible Datensätze und für Inhalte aus nur lokal indexierten Wissensdatenbanken."""
        if self._is_local_teacher(spec):
            return
        if current["sensitive"]:
            raise FinetuneError("Der Datensatz ist als sensibel markiert. Beispiele entstehen dann nur ohne KI oder mit "
                                "einem lokalen Lehrer-Modell – sonst gingen die Inhalte an einen Cloud-Anbieter.")
        if current["sources"].get("kb_ids"):
            from ..rag.store import is_local

            local_kbs = [kb["name"] for kb in (self.core.kb.get(k) for k in current["sources"]["kb_ids"]) if is_local(kb)]
            if local_kbs:
                raise FinetuneError(", ".join(f"„{n}“" for n in local_kbs) + " wird nur lokal indexiert. Beispiele "
                                    "daraus entstehen nur ohne KI oder mit einem lokalen Lehrer-Modell.")

    async def generate(self, user: dict, dataset_id: str, replace: bool = False, target: int = 60) -> dict:
        self.require(user)
        current = self.dataset(dataset_id)
        if current["generating"]:
            raise FinetuneError("Für diesen Datensatz entstehen gerade schon Beispiele.")
        teacher_spec = current["teacher"] or "ohne"
        self.require_teacher(current, teacher_spec)
        sources = current["sources"]
        passages: list[dict] = []
        if current["kind"] == "schreibstil":
            result = self.add_from_sources(user, current["id"], contact_ids=sources.get("contact_ids") or None,
                                           whatsapp=True, limit=max(target, 600) if target else 600)
            return result["dataset"]
        if current["kind"] != "charakter":
            if sources.get("conversation_ids"):
                self.add_from_sources(user, current["id"], conversation_ids=sources["conversation_ids"])
            if sources.get("kb_ids"):
                passages += ds.kb_passages(self.core, user, sources["kb_ids"], sources.get("doc_ids") or None)
            if sources.get("text"):
                passages += ds.split_text(sources["text"], "Eingefügter Text")
            if not passages and sources.get("conversation_ids"):
                return self.dataset(current["id"])
            if not passages:
                raise FinetuneError("Keine Inhalte gefunden. Wählen Sie eine Wissensdatenbank mit fertig eingelesenen "
                                    "Dokumenten oder fügen Sie Text ein.")
        elif not current["traits"].get("name") and not current["traits"].get("beschreibung"):
            raise FinetuneError("Beschreiben Sie den Charakter (Name, Eigenschaften, Tonfall).")
        self.db.x("UPDATE ft_datasets SET status = 'erzeugt', error = '', progress = ?, updated_at = ? WHERE id = ?",
                  (json.dumps({"done": 0, "total": max(1, len(passages)), "examples": 0}), now(), current["id"]))
        task = asyncio.get_running_loop().create_task(
            self._recorded(self._generate(user, current, passages, teacher_spec, replace, target), current["id"], "erzeugt", "",
                           user))
        self._gen_tasks[current["id"]] = task
        return self.dataset(current["id"])

    async def _recorded(self, work: Any, dataset_id: str, reason: str, detail: str, user: dict) -> None:
        """Background work that adds many examples: the dataset version before and after it (roadmap T11)."""
        with self.versions.change(dataset_id, reason, detail, user):
            await work

    async def _generate(self, user: dict, current: dict, passages: list[dict], teacher_spec: str, replace: bool,
                        target: int) -> None:
        dataset_id = current["id"]

        async def progress(done: int, total: int, count: int) -> None:
            self.db.x("UPDATE ft_datasets SET progress = ? WHERE id = ?",
                      (json.dumps({"done": done, "total": total, "examples": count}), dataset_id))

        try:
            examples = await ds.build(passages, current["kind"], current["per_passage"], current["style"],
                                      self._teacher(teacher_spec), traits=current["traits"], target=target,
                                      progress=progress)
            if replace:
                self.db.x("DELETE FROM ft_examples WHERE dataset_id = ? AND origin != 'manuell'", (dataset_id,))
            added = self.add_examples(user, dataset_id, examples, origin="generiert")
            self.db.x("UPDATE ft_datasets SET status = 'bereit', updated_at = ? WHERE id = ?", (now(), dataset_id))
            self.core.notify(user["id"], f"Datensatz „{current['name']}“: {added} Beispiele erzeugt – bitte prüfen.",
                             f"#/feintuning/daten/{dataset_id}", push=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 – Fehler des Lehrer-Modells verständlich anzeigen
            log.warning("Feintuning-Datensatz %s: %s", dataset_id, exc)
            self.db.x("UPDATE ft_datasets SET status = 'fehler', error = ? WHERE id = ?", (str(exc)[:500], dataset_id))
        finally:
            self._gen_tasks.pop(dataset_id, None)

    # --- Aufträge ---------------------------------------------------------------------------------
    def plan(self, dataset_id: str, base_key: str, preset: str = "ausgewogen", overrides: dict | None = None,
             method: str = "lora", parent_id: str = "", device: str = "", user: dict | None = None) -> dict:
        """``user``: whose rights count for the knowledge bases in ``overrides["texts"]`` (roadmap T15)."""
        current = self.dataset(dataset_id)
        model = catalog.find(base_key)
        if not model:
            raise FinetuneError(f"Unbekanntes Basismodell: {base_key}")
        if preset not in PRESETS:
            raise FinetuneError(f"Unbekannte Voreinstellung: {preset}")
        method = (method or "lora").lower()
        reason = catalog.method_allowed(model, method)
        if reason:
            raise FinetuneError(reason)
        if current["clicks"] and not model.images:
            raise FinetuneError(f"{model.label} sieht keine Bilder. Für Klickziele braucht es Qwen3-VL auf einem PC mit "
                                "NVIDIA-Grafikkarte.")
        if current["clicks"] and is_preference(overrides or {}):
            raise FinetuneError("Präferenztraining geht mit Klick-Datensätzen nicht, sie haben genau eine richtige Antwort.")
        parent = None
        if parent_id:
            parent = self.job(parent_id)
            if parent["base_key"] != model.key or parent["params"].get("method", "lora") != method:
                raise FinetuneError("Weitertrainieren geht nur mit demselben Basismodell und derselben Methode wie "
                                    f"„{parent['name']}“ ({parent['base_label']}, "
                                    f"{catalog.METHODS[parent['params'].get('method', 'lora')]['label']}).")
            if parent["status"] != "fertig":
                raise FinetuneError("Weitertrainieren geht nur von einem fertigen Training aus.")
        candidates = self.training_devices()
        fits_on = [d for d, _, h in candidates if catalog.fit(model, h, method)["level"] != "zu_gross"]
        if device:
            hw, plan_on = self.device_hardware(device)
            device = self.node() if plan_on == "hier" else device
        elif candidates:  # automatisch: geplant für den Rechner, auf den es am besten passt (bei Gleichstand dieser)
            rank = {"gut": 2, "knapp": 1, "zu_gross": 0}
            best = max(candidates, key=lambda c: rank[catalog.fit(model, c[2], method)["level"]])
            hw, plan_on = best[2], best[1]
        else:
            hw, plan_on = self.planning_hardware()
        moves = method == "lora"  # LoRA wandert zwischen Mac und PC; DoRA und Voll-Training bleiben, wo sie liegen
        if parent and parent.get("device") and device != parent["device"] and not moves:
            device = parent["device"]  # Weitertrainieren geht dort, wo der Vorgänger liegt
            hw, plan_on = self.device_hardware(device)
            device = self.node() if plan_on == "hier" else device
        fit = catalog.fit(model, hw, method)
        cuda = catalog.is_cuda(hw)
        current, data, version = self._training_data(current, str((overrides or {}).get("version_id") or ""))
        raw, flows_skipped = self._tool_rows(model, [r for r in data if r["split"] != "test"])
        reach = min(ds.MAX_TOKENS, catalog.context(model))
        cap, long = ds.SHORT_TOKENS, 0
        if not is_preference(overrides or {}):  # long examples stay whole where model and memory allow it (roadmap T20)
            cap, long = ds.wanted_length(raw, current["system_prompt"], min(ds.LONG_TOKENS, reach))
        try:
            asked = int((overrides or {}).get("max_seq_length") or 0)
        except (TypeError, ValueError):
            asked = 0
        if asked:
            cap = max(256, min(reach, asked))
        prepared, first = ds.prepare(raw, current["system_prompt"], cap)
        n = len(prepared)
        tests = sum(r["split"] == "test" for r in data)
        if n < MIN_EXAMPLES:
            raise FinetuneError(f"Für ein Training braucht es mindestens {MIN_EXAMPLES} freigegebene Beispiele "
                                f"(jetzt {n}). Empfohlen sind 50 oder mehr.")
        overrides = {k: v for k, v in (overrides or {}).items() if v not in (None, "")}
        p = dict(PRESETS[preset])
        batch = 4
        if "batch_size" in overrides:
            batch = int(overrides["batch_size"])
        batch = max(1, min(batch, n // 3))
        n_valid = ds.valid_count(n, batch)
        n_train = n - n_valid
        pictures = sum(ds.extra_click(r.get("extra")) is not None for r in prepared)
        params: dict[str, Any] = {
            "preset": preset, "method": method, "epochs": p["epochs"], "rank": p["rank"],
            "num_layers": p["num_layers"],
            "learning_rate": p["learning_rate"] * (0.1 if method == "full" else 1.0), "batch_size": batch,
            "grad_accumulation_steps": 1, "grad_checkpoint": model.params_b >= 7,
            "max_seq_length": cap, "dropout": 0.05 if n < 200 else 0.0, "scale": 20.0,
            # Seit 0.54 wie Unsloth, Axolotl und LLaMA-Factory: alle sieben Module jeder Schicht (QLoRA-Studie: nur
            # so erreicht LoRA die Qualität eines Voll-Trainings), auf dem PC Packing ohne Auffüllen
            "schedule": "cosinus", "warmup": 0, "targets": "alle", "optimizer": "adam", "weight_decay": 0.0,
            "patience": 0, "keep_best": True, "mask_prompt": True, "seed": 7, "only_on_power": False, "minutes": 0,
            "packing": True, "neftune": 0.0, "loraplus": 0.0, "objective": "sft", "beta": 0.1, "self_play": True,
            "quant": "auto", **({"bilder": pictures, "packing": False} if pictures else {}),
        }
        if n < 100:  # kleine Datensätze werden oft wiederholt: etwas mehr Dropout gegen Auswendiglernen
            params["dropout"] = 0.1
        for key, value in overrides.items():
            if key in ADVANCED:
                kind, low, high = ADVANCED[key]
                try:
                    number = kind(value)
                except (TypeError, ValueError):
                    raise FinetuneError(f"Ungültiger Wert für {key}: {value}") from None
                if not low <= number <= high:
                    raise FinetuneError(f"{key} muss zwischen {low} und {high} liegen.")
                params[key] = min(number, reach) if key == "max_seq_length" else number
            elif key in CHOICES:
                if value not in CHOICES[key]:
                    raise FinetuneError(f"{key}: erlaubt sind {', '.join(CHOICES[key])}.")
                params[key] = value
            elif key in FLAGS:
                params[key] = value in (True, 1, "1", "true", "ja", "on")
        if "batch_size" in overrides:
            params["batch_size"] = max(1, min(params["batch_size"], n // 3))
        if parent:  # der Adapter muss zum Vorgänger passen: gleicher Rang, gleiche Schichten und Module
            for key in ("rank", "scale", "num_layers", "targets"):
                if key in parent["params"]:
                    params[key] = parent["params"][key]
        # Speicher: Batch, Länge, Checkpointing und Schichten so wählen, dass es sicher in die Grafikkarte passt
        fixed = {k for k in ("batch_size", "max_seq_length", "num_layers", "rank", "grad_checkpoint") if k in overrides}
        if parent:
            fixed |= {"num_layers", "rank"}
        reads = bool(overrides.get("texts")) and params["objective"] == "sft"
        if overrides.get("texts") and not reads:
            raise FinetuneError("Wissensdatenbanken lesen geht nur beim normalen Training, nicht beim Präferenz- oder Belohnungstraining.")
        longest = max(lesestoff.MAX_BLOCK if reads else 256, -(-first["max_tokens"] // 128) * 128)
        want = {"batch_size": params["batch_size"], "max_seq_length": min(params["max_seq_length"], longest)
                if "max_seq_length" not in overrides else params["max_seq_length"],
                "num_layers": params["num_layers"], "rank": params["rank"], "grad_checkpoint": params["grad_checkpoint"]}
        bf16 = cuda and method != "full" and not catalog.cuda_quantize(model, hw, method)
        memory = catalog.choose_settings(model, hw, method, want, fixed, bf16=bf16)
        for key in want:
            params[key] = memory[key]
        params["layers_total"] = catalog.arch(model)[0]
        params["swap"] = memory["swap"]  # so viele Schichten liegen im Arbeitsspeicher des PCs (seit T3)
        if params["batch_size"] < want["batch_size"] and "grad_accumulation_steps" not in overrides:
            params["grad_accumulation_steps"] = max(1, want["batch_size"] // params["batch_size"])
        prepared, prep_report = ds.prepare(raw, current["system_prompt"], params["max_seq_length"])
        params.update(memory_gb=memory["need_gb"], memory_reduced=memory["reduced"], prepared=prep_report)
        if memory["fits"]:
            fit = {**fit, "level": "knapp" if memory["reduced"] and fit["level"] == "gut" else
                   ("gut" if fit["level"] == "zu_gross" else fit["level"]), "need_gb": memory["need_gb"]}
            if fit["level"] == "knapp" and not fit["text"].startswith("knapp"):
                fit["text"] = "knapp – mit kleineren Schritten"
            elif fit["level"] == "gut":
                fit["text"] = "passt gut"
        else:
            fit = {**fit, "level": "zu_gross", "need_gb": memory["need_gb"],
                   "text": f"zu groß – braucht auch mit den kleinsten Einstellungen etwa {memory['need_gb']:.0f} GB "
                           f"Grafikspeicher, frei nutzbar sind {memory['usable_gb']:.0f} GB"}
        avg = ds.stats(prepared, current["system_prompt"])["avg_tokens"] or current["stats"]["avg_tokens"] or 100
        # Auf dem PC zählt ein Schritt alle gesammelten Teil-Batches, auf dem Mac (mlx-lm) jeden Teil-Batch einzeln
        gathered = max(1, int(params["grad_accumulation_steps"])) if cuda else 1
        per_step = params["batch_size"] * gathered
        waiting = catalog.swap_seconds(model, params["swap"]) * gathered * 1.12  # Schichten holen, auch beim Prüfen
        per_iter = catalog.estimate_seconds(model, hw, 10_000 * per_step * avg, method) / 10_000 + waiting
        if params["minutes"] and per_iter > 0:  # Wunschdauer: so viele Schritte, wie in die Zeit passen
            params["iters"] = int(params["minutes"] * 60 / per_iter)
        elif "iters" not in overrides:
            by_epochs = math.ceil(params["epochs"] * n_train / per_step)
            params["iters"] = max(p["min_iters"] if "epochs" not in overrides else 20, by_epochs)
        params["iters"] = max(10, min(MAX_ITERS, int(params["iters"])))
        attempts = 1
        if is_preference(params):
            if params["objective"] == "grpo":
                self._plan_rewards(params, parent, prepared[:n_train], current, overrides, method, model)
            else:
                self._plan_preference(params, parent, prepared[:n_train], current, overrides, method)
            per_step = params["batch_size"] * (max(1, int(params["grad_accumulation_steps"])) if cuda else 1)
            if params["objective"] == "grpo":  # writing an answer takes about as long as learning from two; plus the starting state
                attempts = 3.5 * params["samples"]
        params["repeats"] = round(params["iters"] * per_step / max(n_train, 1), 1)  # je Beispiel
        texts = self.reading.plan(user, overrides, params, per_step, avg) if reads else None  # adds its steps
        if params["schedule"] == "cosinus" and not overrides.get("warmup"):
            params["warmup"] = min(200, max(0, params["iters"] // 20))
        params["eval_every"] = int(overrides.get("eval_every") or max(10, params["iters"] // (6 if attempts > 1 else 20)))
        lessons = params["iters"] - (texts["steps"] if texts else 0)
        tokens = round(lessons * per_step * avg * attempts) + (lesestoff.tokens(texts, per_step) if texts else 0)
        seconds = catalog.estimate_seconds(model, hw, tokens, method) + int(waiting * params["iters"])
        repo = model.full_repo if method == "full" else model.mlx_repo
        cached = not cuda and any(w["repo"] == repo for w in self.weights_cache())
        download = 0 if cached else (round(model.params_b * 2.05, 1) if method == "full" or cuda else model.weights_gb)
        mode = catalog.deploy_mode(model, method) if params["quant"] == "auto" else "fused"
        params.update(n_train=n_train, n_valid=n_valid, n_test=tests, tokens=tokens, est_seconds=seconds,
                      deploy=mode, parent_id=parent["id"] if parent else "", target=device, fits_on=fits_on,
                      backend="cuda" if cuda else "mlx",
                      **({"version_id": version["id"], "version_number": version["number"]} if version else {}))
        if cuda:
            params["quantize"] = catalog.cuda_quantize(model, hw, method)
        warnings = []
        if fit["level"] == "zu_gross":
            warnings.append(f"{model.label} ist für diesen Rechner mit {catalog.METHODS[method]['label']} zu groß "
                            f"({fit['text']}). Wählen Sie ein kleineres Modell oder LoRA.")
        notes = []
        if params["swap"]:
            notes.append(f"{params['swap']} von {catalog.arch(model)[0]} Schichten liegen im Arbeitsspeicher des PCs "
                         f"(~{catalog.swap_gb(model, params['swap']):.0f} GB) und kommen nur zum Rechnen auf die "
                         "Grafikkarte. Das Ergebnis ist dasselbe, jeder Schritt dauert etwas länger. Bitte während des "
                         "Trainings keine speicherhungrigen Programme öffnen.")
        if memory["reduced"] and memory["fits"]:
            accum = params["grad_accumulation_steps"]
            notes.append(f"Damit es sicher in den Grafikspeicher passt (~{memory['need_gb']:.0f} von "
                         f"{memory['usable_gb']:.0f} GB), stellt Ægis kleiner ein: "
                         + ", ".join(r + (f" (×{accum} gesammelt – lernt wie mit größerem Batch)"
                                          if r.startswith("Batch") and accum > 1 else "") for r in memory["reduced"])
                         + ".")
        if flows_skipped:
            notes.append(f"{model.label} kennt keine Werkzeugaufrufe: Die {flows_skipped} Werkzeug-Abläufe des "
                         "Datensatzes werden übersprungen, nur die übrigen Beispiele trainiert. Für Tool Calling "
                         "Qwen, Llama oder Mistral wählen.")
        elif any(ds.is_flow(r) for r in raw):
            notes.append("Werkzeug-Abläufe werden in der Schreibweise des Modells trainiert (Aufruf → Ergebnis → "
                         "Antwort) – so erkennt Ollama die Aufrufe später wieder.")
        length = params["max_seq_length"]
        if asked > reach:
            notes.append(f"{model.label} liest höchstens {_thousands(reach)} Tokens am Stück, länger lernt es nicht sinnvoll. Für längere Beispiele "
                         "Llama 3, Mistral, Qwen 3 oder Gemma 3 wählen.")
        if long and length > ds.SHORT_TOKENS:
            notes.append(f"Langer Kontext: {long} Beispiele haben mehr als {_thousands(ds.SHORT_TOKENS)} Tokens. Das Training nimmt je Beispiel bis zu "
                         f"{_thousands(length)} Tokens; das braucht mehr Speicher und Zeit.")
        elif long:
            notes.append(f"{long} Beispiele haben mehr als {_thousands(length)} Tokens und werden fürs Training gekürzt, weil "
                         + ("der Speicher nicht für mehr reicht." if not asked else "die Höchstlänge so eingestellt ist."))
        if length > self.core.get_int("local_context", 16_384):
            notes.append(f"Im Chat liest ein lokales Modell zurzeit {_thousands(self.core.get_int('local_context', 16_384))} Tokens am Stück. Damit es die "
                         "volle Länge nutzt, unter Einstellungen → Lokale KI das Kontextfenster vergrößern.")
        summary = ds.prepare_summary(prep_report)
        if summary:
            notes.append(f"Fürs Training aufbereitet: {summary}. Die Beispiele im Datensatz bleiben unverändert.")
        if mode == "fused":
            space = catalog.fused_disk_gb(model) * 2  # merged weights and the 16-bit file made from them (T14)
            notes.append(f"Wird vor dem Bereitstellen verschmolzen: kurzzeitig ~{space:.0f} GB "
                         "freier Speicherplatz nötig, danach ein eigenständiges Modell in Ollama.")
            notes.append(modelfile.plan_note(model, hw, params["quant"]))
        if params.get("bilder"):
            notes.append(f"{params['bilder']} Beispiele mit Bildschirm: Der PC zeichnet die Bilder selbst, kurz bevor er sie "
                         "braucht. Danach prüft Ægis an fremden Bildschirmen, wie oft der Klick sitzt. Die Bildschirme sind "
                         "gezeichnet, echte Programme sehen vielfältiger aus.")
        if model.vision:
            notes.append("Nur der Text-Teil wird trainiert, die Bildverarbeitung bleibt unverändert.")
        if cuda:
            notes.append(f"Trainiert auf {plan_on} mit der NVIDIA-Grafikkarte (PyTorch). "
                         + ("Das Modell wird beim Laden auf 4 Bit verkleinert (QLoRA). " if params.get("quantize")
                            else "Das Modell passt unverkleinert auf die Karte (bf16). ")
                         + "Das Ergebnis liegt danach im Ollama des PCs.")
            notes.append(technik_text(params, cuda=True))
        elif params.get("targets") == "alle":
            notes.append(technik_text(params, cuda=False))
        if self.core.get("finetune_spread") == "1" and \
                self.db.one("SELECT 1 FROM ft_devices WHERE id LIKE 'rechner:%' AND can_train = 1"):
            notes.append("Das fertige Modell kommt danach von selbst auch auf die anderen Rechner (Mac und PC) – über "
                         "den Pi, auch wenn dieser Rechner dann aus ist. Abschaltbar unter Feintuning → „Fertige "
                         "Modelle auf allen Rechnern“.")
        if method in ("dora", "full") and len(self.devices(self._remote_ids())) > 1 and \
                any(d["can_train"] for d in self.devices(self._remote_ids()) if not d["here"]):
            # Seit 0.68.0 reist auch DoRA/Voll – als fertiges Modell. Weitertrainieren auf dem anderen Rechner geht nur
            # mit einem LoRA-Adapter.
            notes.append(f"{catalog.METHODS[method]['label']}: Das fertige Modell kommt auf alle Rechner (als ganze "
                         "Modelldatei, einige GB). Weitertrainieren lässt es sich aber nur auf dem Rechner, der "
                         "trainiert – dafür LoRA wählen.")
        if params["repeats"] >= 30:
            notes.append(f"Kleiner Datensatz: Jedes Beispiel kommt im Training etwa {params['repeats']:.0f}-mal vor. "
                         "Ægis behält den besten geprüften Zwischenstand, damit das Modell nicht auswendig lernt – "
                         "mehr Beispiele (Erweitern, öffentliche Datensätze, Webseiten) bringen aber mehr.")
        if tests < 3:
            notes.append("Tipp: Einige Beispiele als Testfragen markieren – dann bewertet Ægis das Ergebnis an Fragen, "
                         "die das Modell beim Training nie gesehen hat.")
        if texts:
            notes.insert(0, self.reading.note(texts))
        if is_preference(params):
            notes.insert(0, dpo_text(params))
            flows = sum(ds.is_flow(r) for r in prepared)
            if flows and not parent and params["objective"] != "grpo":
                notes.insert(1, f"Die {flows} Werkzeug-Abläufe lernt das Modell dabei nicht mit, Präferenzen gibt es nur zu einfachen "
                                "Fragen. Mit Werkzeugen besser zuerst normal trainieren und danach schärfen.")
        if parent:
            elsewhere = parent.get("device") and parent["device"] != (device or parent["device"])
            notes.append(f"Baut auf „{parent['name']}“ auf und trainiert dessen Ergebnis weiter."
                         + (" Der Adapter kommt dafür vom Rechner, der den Vorgänger trainiert hat, und wird passend "
                            "umgewandelt (Mac ↔ PC)." if elsewhere else ""))
        return {"params": params, "fit": fit, "model": model.key, "model_label": model.label, "plan_on": plan_on,
                "device": device, "backend": params["backend"],
                "download_gb": download, "est_seconds": seconds, "method": method,
                "method_label": catalog.METHODS[method]["label"], "deploy": mode,
                "warning": " ".join(warnings), "notes": notes}

    def _pairs(self, params: dict, rows: list[dict], system: str, merge: bool = False, seed: int = 7,
               limit: int | None = None, downs: list[dict] | None = None) -> list[dict]:
        """Rows for the preference training of this objective (roadmap T8), for GRPO the checkable tasks (T9)."""
        if params["objective"] == "grpo":
            return belohnung.tasks([ds.to_chat(r, system, merge) for r in rows], limit or belohnung.MAX_TASKS)
        if params["objective"] == "kto":
            return preference.build_thumbs(rows, system, downs or [], merge, seed=seed, **({"limit": limit} if limit else {}))
        if params["objective"] == "orpo" and not params.get("parent_id"):  # learns the answers too: every example once
            return preference.build_pairs(rows, system, merge, seed=seed, limit=limit or 5000, per_row=1)
        return preference.build_pairs(rows, system, merge, seed=seed, limit=limit or preference.MAX_PAIRS)

    def _plan_preference(self, params: dict, parent: dict | None, train_rows: list[dict], current: dict, overrides: dict,
                         method: str) -> None:
        """Präferenztraining (seit 0.55): baut auf einem fertigen Training auf (ORPO geht auch ohne), Paare entstehen beim
        Start selbst."""
        from .. import feedback

        objective = params["objective"]
        if not parent and objective != "orpo":
            raise FinetuneError("Präferenztraining baut auf einem fertigen Training auf: zuerst normal trainieren, "
                                "dann beim fertigen Modell „Mit Präferenzen schärfen“ wählen. Ohne Vorgänger geht ORPO.")
        numbers = vorzug.DEFAULTS[objective]
        if "beta" not in overrides:
            params["beta"] = numbers["beta"]
        params["gamma"] = float(overrides.get("gamma", numbers.get("gamma", 0.0)))
        params["parent_id"] = parent["id"] if parent else ""
        if method == "full":
            raise FinetuneError("Präferenztraining gibt es für LoRA und DoRA, nicht für das Voll-Training.")
        downs = feedback.thumbs_down(self.core, current["id"]) if objective == "kto" else []
        pairs = len(self._pairs(params, train_rows, current["system_prompt"], downs=downs))
        if objective == "kto":
            params["thumbs_down"] = len(downs)
        if not pairs:
            raise FinetuneError("Aus diesen Beispielen lassen sich keine Präferenz-Paare bilden – es braucht einfache "
                                "Frage-Antwort-Beispiele (Werkzeug-Abläufe zählen nicht).")
        own = DPO_SELF_PLAY if params.get("self_play", True) else 0
        params["pairs"] = pairs
        # Jedes Paar sind zwei Antworten: halber Batch, gleiche Wirkung über das Sammeln
        if "batch_size" not in overrides and params["batch_size"] > 1:
            params["batch_size"] = max(1, min(4, params["batch_size"] // 2))
            params["grad_accumulation_steps"] = max(1, int(params.get("grad_accumulation_steps") or 1)) * 2
        if "learning_rate" not in overrides and parent:  # behutsam: halb so schnell wie der Vorgänger
            params["learning_rate"] = float(parent["params"].get("learning_rate") or params["learning_rate"]) * 0.5
        if "iters" not in overrides and not params.get("minutes") and parent:
            params["iters"] = max(30, min(3000, math.ceil(2 * (pairs + own) / params["batch_size"])))
        params["packing"] = False
        params["mask_prompt"] = True

    def _plan_rewards(self, params: dict, parent: dict | None, rows: list[dict], current: dict, overrides: dict, method: str,
                      model: catalog.BaseModel) -> None:
        """Training with rewards (GRPO, roadmap T9): tasks a program can check, several attempts each."""
        if method == "full":
            raise FinetuneError("Belohnungstraining gibt es für LoRA und DoRA, nicht für das Voll-Training.")
        if model.params_b > REWARD_MAX_B:
            raise FinetuneError(f"Belohnungstraining geht nur mit kleinen Modellen bis 4B, {model.label} ist zu groß: Es schreibt dabei "
                                "Hunderte Antworten selbst. Gut geeignet sind Qwen3 4B und Llama 3.2 3B.")
        if params.get("swap"):
            raise FinetuneError("Belohnungstraining braucht das ganze Modell auf der Grafikkarte. Bitte ein kleineres Modell wählen.")
        tasks = self._pairs(params, rows, current["system_prompt"])
        if len(tasks) < REWARD_MIN_TASKS:
            raise FinetuneError(f"Nur {len(tasks)} der Beispiele kann ein Programm prüfen, nötig sind {REWARD_MIN_TASKS}. Prüfbar sind "
                                "Werkzeug-Abläufe, Rechnungen mit „Ergebnis:“, Fakten mit Quellennummer und kurze Antworten mit Zahlen. "
                                "Passend dazu gibt es die Vorlage „Prüfbare Aufgaben“.")
        params.update(tasks=len(tasks), task_kinds=belohnung.summary(tasks), parent_id=parent["id"] if parent else "",
                      packing=False, mask_prompt=True, neftune=0.0, dropout=0.0, self_play=False)
        params["samples"] = int(overrides.get("samples") or belohnung.DEFAULTS["samples"])
        if "beta" not in overrides:
            params["beta"] = belohnung.DEFAULTS["beta"]
        params["rows_at_once"] = max(1, min(4, params["batch_size"]))  # what fits into memory at the same time
        if "batch_size" not in overrides:
            params["batch_size"] = 2
        params["grad_accumulation_steps"] = 1
        if "max_seq_length" not in overrides:
            seen = params["prepared"]  # attempts may get longer than the right answer; where memory is short, the length stays
            if not seen["too_long"] and not seen["shortened"]:
                params["max_seq_length"] = max(params["max_seq_length"], -(-seen["max_tokens"] // 128) * 128 + 256)
        if "learning_rate" not in overrides:
            params["learning_rate"] = float(((parent or {}).get("params") or params).get("learning_rate") or params["learning_rate"]) * 0.5
        if "iters" not in overrides and not params.get("minutes"):
            params["iters"] = max(60, min(500, math.ceil(1.5 * len(tasks) / params["batch_size"])))

    # --- Eigene Exemplare trainieren (2026-11-30) ------------------------------------------------------
    def exemplar_target(self, name: str) -> dict:
        """Ein Exemplar aus „Lokale KI“ (z. B. „Vera“ = vera:4b aus qwen3:4b) als Trainingsziel: Das Training gehört nur
        ihm, das Ergebnis ersetzt in Ollama das Exemplar (gleiche Kennung, gleicher Name). Ein neues Exemplar startet so
        mit leerer Trainingsliste."""
        registry = bridge._localai("models")
        wanted = (name or "").strip()
        entry = registry.get(self.core, wanted) if registry is not None and wanted else None
        if entry is None and registry is not None and wanted:  # auch über den Anzeigenamen
            entry = next((e for n, e in registry.all_models(self.core).items()
                          if (e.get("label") or "").lower() == wanted.lower() and self._is_exemplar(e)), None)
        if not entry or not self._is_exemplar(entry):
            raise FinetuneError(f"„{wanted}“ ist kein eigenes Exemplar. Unter Lokale KI → „Noch ein Exemplar“ "
                                "anlegen und dann hier auswählen.")
        info = registry.lineage(self.core, entry["name"])
        model = catalog.find(info["origin"] or entry.get("base") or "")
        if not model:
            raise FinetuneError(f"Für „{entry.get('label') or entry['name']}“ gibt es kein trainierbares Basismodell "
                                f"({info['origin'] or entry.get('base') or 'unbekannt'}).")
        return {"name": entry["name"], "label": entry.get("label") or entry["name"], "base_key": model.key,
                "base_label": model.label, "base_ollama": model.ollama}

    @staticmethod
    def _is_exemplar(entry: dict) -> bool:
        return entry.get("source") == "kopie" or bool((entry.get("meta") or {}).get("exemplar"))

    async def exemplars(self) -> list[dict]:
        """Alle Exemplare, die auf einem Rechner liegen – mit ihren eigenen Trainings."""
        registry = bridge._localai("models")
        if registry is None:
            return []
        names = {name for name, _ in await bridge.inventory(self.core)}
        out = []
        for name, entry in registry.all_models(self.core).items():
            if name not in names or not self._is_exemplar(entry):
                continue
            try:
                target = self.exemplar_target(name)
            except FinetuneError:
                continue
            info = registry.lineage(self.core, name)
            jobs = self.db.q("SELECT id, status FROM ft_jobs WHERE model_name = ? ORDER BY created_at DESC", (name,))
            out.append({**target, "trained": info["trained"], "datasets": info["datasets"], "jobs": len(jobs),
                        "copy_of_trained": bool((entry.get("meta") or {}).get("with_training"))})
        return sorted(out, key=lambda e: e["label"].lower())

    async def _register_result(self, job: dict, model: catalog.BaseModel, extra: dict) -> None:
        """Ergebnis im Register eintragen. Beim eigenen Exemplar bleiben Name und Herkunft – es ist jetzt trainiert."""
        meta = {"job_id": job["id"], "dataset": job["dataset_name"], "base": model.key, **extra}
        exemplar = job["params"].get("exemplar")
        if exemplar:
            registry = bridge._localai("models")
            entry = registry.get(self.core, exemplar) if registry is not None else None
            label = (entry or {}).get("label") or job["params"].get("exemplar_label") or exemplar
            await _maybe(bridge.register_model(self.core, exemplar, label, model.ollama,
                                               {**meta, "exemplar": True, "copy_of": model.ollama,
                                                "with_training": False}, source="kopie"))
            return
        await _maybe(bridge.register_model(self.core, job["model_name"], f"{job['name']} (Feintuning)", model.ollama,
                                           meta))

    def _model_name(self, name: str) -> str:
        base = f"aegis-{slug(name)}"
        taken = {r["model_name"] for r in self.db.q("SELECT model_name FROM ft_jobs WHERE model_name LIKE ?",
                                                    (base + ":%",))}
        version = 1
        while f"{base}:v{version}" in taken:
            version += 1
        return f"{base}:v{version}"

    def create_job(self, user: dict, dataset_id: str, base_key: str, preset: str = "ausgewogen", name: str = "",
                   overrides: dict | None = None, method: str = "lora", parent_id: str = "",
                   start_after: float | None = None, group_id: str = "", variant: str = "", device: str = "",
                   request_id: str = "", internal: dict | None = None, exemplar: str = "", night: bool = False) -> dict:
        self.require(user)
        target = self.exemplar_target(exemplar) if exemplar else None
        if target:  # eigenes Exemplar trainieren (2026-11-30): Basismodell kommt vom Exemplar
            base_key = target["base_key"]
        request_id = re.sub(r"[^A-Za-z0-9_-]", "", request_id or "")[:64]
        if request_id:  # derselbe Klick zweimal angekommen (Doppelklick, Netz wiederholt): dasselbe Training zurück
            for row in self.db.q("SELECT id, params FROM ft_jobs WHERE created_at > ? ORDER BY created_at DESC",
                                 (now() - 3600,)):
                if _loads(row["params"], {}).get("request_id") == request_id:
                    return self.job(row["id"])
        plan = self.plan(dataset_id, base_key, preset, overrides, method=method, parent_id=parent_id, device=device, user=user)
        if plan["warning"]:
            raise FinetuneError(plan["warning"])
        current = self.dataset(dataset_id)
        name = (name or current["name"]).strip()[:80]
        if night:  # overnight queue (T17): runs in the window of the night, one after the other
            plan["params"]["night"] = {"order": self.night.next_order()}
        elif start_after and start_after > now():
            plan["params"]["start_after"] = float(start_after)
        if group_id:
            plan["params"].update(group_id=group_id, variant=variant[:60])
        if internal:  # vom Autopiloten: z. B. Probeläufe nicht bereitstellen, Zugehörigkeit zum Lauf
            plan["params"].update({k: v for k, v in internal.items() if k in ("no_deploy", "autopilot", "stage", "focus_ids")})
        twin = None if group_id else self._same_start(user, current["id"], plan, name)
        if twin:  # dasselbe Training eben schon gestartet (zweiter Klick, Chat ruft das Werkzeug doppelt auf)
            log.info("Feintuning: „%s“ läuft schon (%s) – kein zweites Training", name, twin["id"])
            return twin
        if request_id:
            plan["params"]["request_id"] = request_id
        if target:
            plan["params"].update(exemplar=target["name"], exemplar_label=target["label"])
            if parent_id and (self.job(parent_id)["params"].get("exemplar") or "") != target["name"]:
                raise FinetuneError(f"Weitertrainieren geht hier nur mit einem Training von „{target['label']}“.")
        job_id = secrets.token_hex(6)
        self.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, params, status, model_name, created_by, "
                  "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (job_id, current["id"], name, plan["model"], json.dumps(plan["params"]), "wartet",
                   target["name"] if target else self._model_name(name), user["id"], now()))
        self.core.audit("finetune_job_create", f"{name} ({plan['model_label']}, {plan['method_label']})", user)
        return self.job(job_id)

    def _same_start(self, user: dict, dataset_id: str, plan: dict, name: str) -> dict | None:
        """Ein gleiches Training, das derselbe Nutzer gerade erst (vor < 30 s) gestartet hat und das noch wartet/läuft."""
        keys = ("method", "preset", "parent_id", "target", "start_after", "iters", "group_id", "objective", "exemplar", "version_id", "texts")
        mine = {k: plan["params"].get(k) for k in keys}
        for row in self.db.q("SELECT * FROM ft_jobs WHERE created_by = ? AND dataset_id = ? AND base_key = ? AND name = ? "
                             "AND status IN ('wartet', 'laeuft') AND created_at > ? ORDER BY created_at DESC",
                             (user["id"], dataset_id, plan["model"], name, now() - SAME_START)):
            params = _loads(row["params"], {})
            if {k: params.get(k) for k in keys} == mine and not self._stop_requested(row["id"]):
                return self._job_out(row)
        return None

    def create_variants(self, user: dict, dataset_id: str, base_key: str, variants: list[dict], name: str = "",
                        start_after: float | None = None, device: str = "", night: bool = False) -> dict:
        """Mehrere Varianten nacheinander trainieren (z. B. Schnell/Ausgewogen/Gründlich oder LoRA gegen DoRA) und
        danach nebeneinander vergleichen. Alle bekommen dieselben Testfragen."""
        self.require(user)
        if not 2 <= len(variants or []) <= 6:
            raise FinetuneError("Für einen Vergleich 2 bis 6 Varianten angeben.")
        group = secrets.token_hex(4)
        base_name = (name or self.dataset(dataset_id)["name"]).strip()[:60]
        jobs = []
        for i, v in enumerate(variants):
            preset = v.get("preset") or "ausgewogen"
            method = v.get("method") or "lora"
            label = v.get("label") or f"{PRESETS.get(preset, {}).get('label', preset)} · " \
                                       f"{catalog.METHODS.get(method, {}).get('label', method)}"
            jobs.append(self.create_job(user, dataset_id, v.get("base_key") or base_key, preset,
                                        f"{base_name} – {label}", v.get("overrides") or {}, method=method,
                                        start_after=start_after, group_id=group, variant=label, night=night,
                                        device=v.get("device", device)))
        return {"group_id": group, "jobs": jobs}

    def compare_jobs(self, job_ids: list[str] | None = None, group_id: str = "") -> dict:
        """Läufe nebeneinander: Lernkurven, Punktzahl vorher/nachher, Dauer, Einstellungen."""
        if group_id:
            jobs = sorted((j for j in self.jobs() if j["params"].get("group_id") == group_id),
                          key=lambda j: j["created_at"])
        else:
            jobs = [self.job(j) for j in (job_ids or [])[:6]]
        if not jobs:
            raise FinetuneError("Keine Läufe zum Vergleichen gefunden.")
        rows = []
        for job in jobs:
            p, r, prog = job["params"], job["result"], job["progress"]
            ev = r.get("eval") or {}
            took = (job["finished_at"] or now()) - job["started_at"] if job.get("started_at") else 0
            graded = (self.judge.latest(job["id"]) or {}).get("result") or {}
            rows.append({"id": job["id"], "base_key": job["base_key"], "dataset_id": job["dataset_id"], "lora": p.get("method", "lora") == "lora",
                         "name": job["name"], "variant": p.get("variant") or job["name"],
                         "status": job["status"], "status_label": job["status_label"], "base": job["base_label"],
                         "method": catalog.METHODS.get(p.get("method", "lora"), {}).get("label", "LoRA"),
                         "preset": mischen.KINDS[p["merge"]["kind"]]["label"] if p.get("merge") else
                         PRESETS.get(p.get("preset"), {}).get("label", p.get("preset")), "merged": bool(p.get("merge")),
                         "epochs": p.get("epochs"), "rank": (r.get("merge") or {}).get("rank") or p.get("rank"), "learning_rate": p.get("learning_rate"),
                         "score_before": ev.get("before"), "score_after": ev.get("after"), "delta": ev.get("delta"),
                         "tools_before": (r.get("tool_bench") or {}).get("before"),
                         "tools_after": (r.get("tool_bench") or {}).get("after"),
                         "judge_before": graded.get("before"), "judge_after": graded.get("after"),
                         "val_loss": r.get("best_loss") or prog.get("val_loss"), "seconds": round(took),
                         "stopped_early": r.get("stopped_early", False), "train": prog.get("train") or [],
                         "val": prog.get("val") or [], "deployed": r.get("deployed", False),
                         "model": job["model_name"]})
        done = [r for r in rows if r["score_after"] is not None]
        best = max(done, key=lambda r: (r["score_after"], -(r["val_loss"] or 99))) if done else None
        return {"jobs": rows, "best": best["id"] if best else "", "group_id": group_id}

    def _job_out(self, row: dict) -> dict:
        out = dict(row)
        for key in ("params", "progress", "result"):
            out[key] = _loads(row.get(key), {})
            if not isinstance(out[key], dict):
                out[key] = {}
        for key in ("train", "val"):
            if key in out["progress"]:
                out["progress"][key] = _clean_series(out["progress"][key])
        model = catalog.BY_KEY.get(row["base_key"])
        out["base_label"] = model.label if model else row["base_key"]
        out["base_ollama"] = model.ollama if model else ""
        if row["status"] in ("wartet", "laeuft") and self._stop_requested(row["id"]):
            # abgebrochen – auch wenn das trainierende Gerät die Zeile noch einmal mit „läuft“ abgeglichen hat
            out.update(status="abgebrochen", phase="")
        if out["result"].get("klick_eval"):
            out["result"]["klick_eval"] = klicks.shown(out["result"]["klick_eval"], row["id"])
        out["status_label"] = STATUS_LABELS.get(out["status"], out["status"])
        out["rebuilding"] = row["status"] == "fertig" and bool(out["result"].get("rebuild"))
        out["gguf_text"] = modelfile.describe(out["result"].get("gguf"))
        out["phase_label"] = PHASE_LABELS.get(row["phase"], row["phase"])
        out["here"] = row["device"] in ("", self.node())
        out["running_here"] = self._running == row["id"]
        device = self.db.one("SELECT name, last_seen FROM ft_devices WHERE id = ?", (row["device"],)) if row["device"] \
            else None
        out["device_name"] = device["name"] if device else ""
        out["remote"] = self.is_remote(row["device"])
        target = out["params"].get("target") or ""
        if target and not row["device"]:
            named = self.db.one("SELECT name FROM ft_devices WHERE id = ?", (target,))
            out["target_name"] = "dieser Rechner" if target == self.node() else (named["name"] if named else target)
        ds_row = self.db.one("SELECT name, kind FROM ft_datasets WHERE id = ?", (row["dataset_id"],)) \
            if row["dataset_id"] else None
        out["dataset_name"] = ds_row["name"] if ds_row else "(gelöscht)"
        out["method_label"] = catalog.METHODS.get(out["params"].get("method", "lora"), {}).get("label", "LoRA")
        if row["status"] == "wartet":
            out["waiting"] = self.waiting_reason(out)
        out["dataset_kind"] = ds_row["kind"] if ds_row else ""
        out["model_label"] = out["result"].get("label") or ""
        copies, seen = [], set()
        trained_on = self.aliases(row["device"]) if row["device"] else set()
        order = {"ok": 0, "laeuft": 1, "fehler": 2}
        for key, c in sorted((out["result"].get("copies") or {}).items(),
                             key=lambda kv: order.get((kv[1] or {}).get("status", ""), 3)):
            if not isinstance(c, dict) or key in trained_on:
                continue
            machine = frozenset(self.aliases(key))
            if machine in seen:  # derselbe PC unter zwei Kennungen: nur einmal „Auch auf …“
                continue
            seen.add(machine)
            copies.append({"device": key, "name": c.get("name") or key, "status": c.get("status", ""),
                           "error": c.get("error", "")})
        out["copies"] = sorted(copies, key=lambda c: c["device"])
        # Beenden/Fortsetzen (seit 0.64): Zwischenstand, Wunsch zum Beenden, Lebenszeichen
        progress = out["progress"]
        out["checkpoint"] = int(progress.get("checkpoint") or 0)
        finish = self._finish_row(row["id"]) if out["status"] == "laeuft" else None
        out["finish_mode"] = finish["mode"] if finish else ""
        out["silent"] = round(now() - float(progress["beat"])) if out["status"] == "laeuft" and progress.get("beat") \
            else 0
        if out["status"] == "laeuft":
            out["can_finish"] = row["phase"] not in AFTER_TRAINING and not finish
        elif out["status"] in ("unterbrochen", "abgebrochen", "fehler"):
            out["has_checkpoint"] = self.has_checkpoint(out)
            out["can_finish"] = out["has_checkpoint"]
        else:
            out["can_finish"] = False
        return out

    # --- Trainingsberatung (seit 0.45) ------------------------------------------------------------------------------
    def _advice_context(self, job: dict) -> dict:
        model = catalog.BY_KEY.get(job["base_key"])
        flows = 0
        if job["dataset_id"]:
            flows = int(self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND "
                                    "extra != ''", (job["dataset_id"],)) or 0)
        tool_model = None
        if flows or (job["result"].get("tool_eval") or {}).get("count"):
            hw = self.device_hardware(job["device"])[0] if job["device"] else self.planning_hardware()[0]
            for key in ("qwen3-8b", "llama3.1-8b", "qwen3-4b", "llama3.2-3b"):
                candidate = catalog.BY_KEY.get(key)
                if candidate and candidate.key != job["base_key"] and \
                        catalog.fit(candidate, hw, "lora")["level"] != "zu_gross":
                    tool_model = {"key": candidate.key, "label": candidate.label}
                    break
        from .. import feedback

        checkable = 0
        if job["dataset_id"] and model and model.params_b <= REWARD_MAX_B and (job["params"].get("objective") or "sft") == "sft":
            rows = self.db.q("SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND split != 'test' "
                             "LIMIT 400", (job["dataset_id"],))
            checkable = len(belohnung.tasks([ds.to_chat(r, "") for r in rows]))
        return {"flows": flows, "checkable": checkable, "thumbs_down": len(feedback.thumbs_down(self.core, job["dataset_id"])) if job["dataset_id"] else 0,
                "supports_tools": catalog.supports_tools(model) if model else None,
                "tool_model": tool_model, "params_b": model.params_b if model else 0}

    def advice(self, job: dict) -> dict:
        try:
            return advisor.analyze(job, self._advice_context(job))
        except Exception:  # noqa: BLE001 – die Beratung darf die Trainingsseite nie blockieren
            log.exception("Feintuning: Beratung für %s", job.get("id"))
            return {"headline": "", "level": "", "tips": []}

    def job_detail(self, job_id: str) -> dict:
        """Ein Training für die Trainingsseite und den Chat – mit Beratung, wenn es fertig ist."""
        job = self.job(job_id)
        if job["status"] == "fertig" and not job["params"].get("merge"):  # the advice is about learning
            job["advice"] = self.advice(job)
        job["merge_with"] = self.merging.partners(job)
        job["trained_with"] = self.trained_with(job)
        job["judge"] = self.judge.latest(job["id"])
        return job

    def trained_with(self, job: dict) -> list[dict]:
        """Alle Datensätze, die in diesem Modell stecken: die der Trainings, auf denen es aufbaut (Weitertrainieren),
        und sein eigener – ältester zuerst (2026-12-08: der OSINT-Datensatz fehlte bei den Trainingsdaten)."""
        chain: list[dict] = []
        todo, seen = [job["id"]], set()
        while todo and len(chain) < 12:
            current = todo.pop(0)
            if not current or current in seen:
                continue
            seen.add(current)
            row = self.db.one("SELECT j.id, j.name, j.dataset_id, j.params, j.status, d.name AS dataset, d.kind, "
                              "d.sources FROM ft_jobs j LEFT JOIN ft_datasets d ON d.id = j.dataset_id WHERE j.id = ?",
                              (current,))
            if not row:
                continue
            params = _loads(row["params"], {})
            merged = params.get("merge") or {}
            todo += reversed(merged.get("sources") or [str(params.get("parent_id") or "")])
            if merged:
                continue  # made of the others, without examples of its own
            examples = int(self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND "
                                       "split = ''", (row["dataset_id"],)) or 0) if row["dataset_id"] else 0
            preset = (_loads(row["sources"], {}) or {}).get("vorlage") or {}
            chain.append({"job_id": row["id"], "job": row["name"], "dataset_id": row["dataset_id"] or "",
                          "dataset": row["dataset"] or "(gelöscht)", "kind": row["kind"] or "",
                          "kind_label": ds.KINDS.get(row["kind"] or "", ds.KINDS["frei"])["label"],
                          "preset": preset.get("key", "") if isinstance(preset, dict) else "",
                          "examples": examples, "own": row["id"] == job["id"]})
        return list(reversed(chain))

    async def apply_advice(self, user: dict, job_id: str, key: str) -> dict:
        """Einen Tipp der Beratung umsetzen: weitertrainieren, neu trainieren, Probelauf oder erneut bereitstellen.
        Gibt {"job": …} (neues Training) bzw. {"probe": …} zurück."""
        self.require(user)
        job = self.job_detail(job_id)
        tip = next((t for t in (job.get("advice") or {}).get("tips") or [] if t["key"] == key), None)
        if not tip or not tip.get("action"):
            raise FinetuneError("Diesen Tipp gibt es für dieses Training (nicht mehr).")
        action = tip["action"]
        kind = action.get("kind")
        if kind == "probe":
            return {"job": await self.reprobe(user, job["id"]), "done": "probelauf"}
        if kind == "deploy":
            return {"job": await self.deploy(user, job["id"]), "done": "bereitgestellt"}
        if kind not in ("weiter", "neu"):
            raise FinetuneError("Dieser Tipp lässt sich nur in der Oberfläche öffnen.")
        if not job["dataset_id"]:
            raise FinetuneError("Der Datensatz dieses Trainings wurde gelöscht.")
        params = job["params"]
        overrides = dict(action.get("overrides") or {})
        for flag in ("only_on_power",):
            if params.get(flag):
                overrides.setdefault(flag, params[flag])
        preset = params.get("preset") if params.get("preset") in PRESETS else "ausgewogen"
        base = action.get("base_key") or job["base_key"]
        method = params.get("method", "lora") if base == job["base_key"] else "lora"
        name = job["name"] if kind == "weiter" or base == job["base_key"] else \
            f"{job['name']} – {catalog.BY_KEY[base].label}"
        created = self.create_job(user, job["dataset_id"], base, preset, name, overrides, method=method,
                                  parent_id=job["id"] if kind == "weiter" else "")
        self.core.audit("finetune_advice", f"{job['name']}: {key}", user)
        return {"job": created, "done": "weitertrainieren" if kind == "weiter" else "neu"}

    def jobs(self, user: dict | None = None) -> list[dict]:
        return [self._job_out(r) for r in self.db.q("SELECT * FROM ft_jobs ORDER BY created_at DESC")]

    def job(self, job_id: str) -> dict:
        row = self.db.one("SELECT * FROM ft_jobs WHERE id = ?", (job_id,))
        if not row:
            row = self.db.one("SELECT * FROM ft_jobs WHERE lower(name) = lower(?) OR model_name = ? "
                              "ORDER BY created_at DESC", ((job_id or "").strip(), (job_id or "").strip()))
        if not row:
            raise FinetuneError("Training nicht gefunden.")
        return self._job_out(row)

    def cancel(self, user: dict, job_id: str) -> dict:
        self.require(user)
        job = self.job(job_id)
        if job["status"] not in ("wartet", "laeuft"):
            raise FinetuneError("Dieses Training läuft nicht.")
        self._cancel.add(job["id"])
        # Eigene Zeile, die mit allen Geräten abgeglichen wird: Das Gerät, das trainiert, hört auf, sobald sie ankommt –
        # sein nächster Fortschritt kann den Abbruch nicht mehr überschreiben (bis 0.47 lief es einfach weiter)
        self.db.x("INSERT INTO ft_stops(job_id, at, node) VALUES(?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
                  "at = excluded.at, node = excluded.node", (job["id"], now(), self.node()))
        proc = self._procs.get(job["id"])
        if proc and proc.returncode is None:
            proc.terminate()
        if self.is_remote(job["device"]) and job["status"] == "laeuft":
            try:
                asyncio.get_running_loop().create_task(self._cancel_remote(job["id"], job["device"]))
            except RuntimeError:
                pass
        self.db.x("UPDATE ft_jobs SET status = 'abgebrochen', phase = '', finished_at = ? WHERE id = ?",
                  (now(), job["id"]))
        self.core.audit("finetune_job_cancel", job["name"], user)
        return self.job(job["id"])

    async def _cancel_remote(self, job_id: str, device: str, dev: dict | None = None) -> None:
        try:
            dev = dev or await self.remote_device(device)
            await self._localai().client_for(dev["node"]).agent_call(
                "POST", f"/aegis/training/auftrag/{job_id}/abbrechen", {}, timeout=20)
        except Exception as exc:  # noqa: BLE001
            log.info("Abbrechen auf dem KI-Rechner: %s", exc)

    def restart(self, user: dict, job_id: str) -> dict:
        self.require(user)
        job = self.job(job_id)
        if job["status"] in ("wartet", "laeuft"):
            raise FinetuneError("Dieses Training läuft bereits.")
        return self._requeue(job)

    def _checkpoint_here(self, job_id: str) -> bool:
        try:
            return wache.can_resume(str(self.job_dir(job_id) / "adapters"))
        except FinetuneError:
            return False

    @staticmethod
    def _checkpoint_iteration(job: dict) -> int:
        """Bei welchem Schritt liegt der letzte Zwischenstand? Seit 0.64 meldet der Worker ihn (``checkpoint``), ältere
        Trainings kennen nur den zuletzt gemeldeten Schritt."""
        progress = job.get("progress") or {}
        if "checkpoint" in progress:
            return int(progress.get("checkpoint") or 0)
        return int(progress.get("iteration") or 0)

    def has_checkpoint(self, job: dict) -> bool:
        """Lässt sich dieses Training fortsetzen bzw. aus dem Zwischenstand fertigstellen?"""
        if self.is_remote(job["device"]):  # liegt auf dem KI-Rechner – der sagt es beim Start genau
            return bool(self._checkpoint_iteration(job)) or job["status"] in ("unterbrochen", "abgebrochen")
        return self._checkpoint_here(job["id"])

    def _requeue(self, job: dict, finish_only: bool = False, auto: str = "", count: bool = True) -> dict:
        """Wieder in die Warteschlange: fortsetzen ab dem letzten Zwischenstand (unterbrochen/abgebrochen – seit 0.64
        auch nach einem Hänger), nur fertigstellen (``finish_only``: vergleichen, verschmelzen, bereitstellen ohne
        weiteres Training) oder neu beginnen. ``auto``: Ægis setzt selbst fort (Grund für den Verlauf)."""
        params = job["params"]
        remote = self.is_remote(job["device"])
        if params.get("merge"):  # nothing was trained: merge once more
            auto, finish_only = "", True
            job["progress"].clear()
        resumable = job["status"] in ("unterbrochen", "abgebrochen") or bool(auto) or finish_only
        params["resume"] = resumable and not params.get("merge") and (remote or self._checkpoint_here(job["id"]))
        if remote:  # dort weitermachen, wo der Zwischenstand liegt (bzw. Ergebnis abholen)
            params["target"] = job["device"]
        elif params["resume"] and job["device"]:  # der Zwischenstand liegt auf genau diesem Rechner
            params["target"] = job["device"]
        params["resume_from"] = self._checkpoint_iteration(job) if params["resume"] else 0
        if params["resume_from"] >= int(params.get("iters") or 0) > 0 and not finish_only:
            params["resume_from"] = max(0, int(params["iters"]) - 1)
        if finish_only:
            params["finish_only"] = True
        else:
            params.pop("finish_only", None)
        params.pop("claim", None)
        progress = job["progress"]
        if auto:
            if count:  # since the last time it got further: that was no endless loop, count anew
                params["auto_resumes"] = 1 + (0 if self._got_further(job) else int(params.get("auto_resumes") or 0))
                params["auto_from"] = params["resume_from"]
            progress.setdefault("restarts", []).append({
                "at": now(), "iteration": int(progress.get("iteration") or 0),
                "from": params["resume_from"], "reason": auto[:200]})
            progress["restarts"] = progress["restarts"][-10:]
        progress.pop("beat", None)
        self.db.x("UPDATE ft_jobs SET status = 'wartet', phase = '', device = '', error = '', params = ?, progress = ?, "
                  "finished_at = NULL WHERE id = ?", (json.dumps(params), safe_dumps(progress), job["id"]))
        self.db.x("DELETE FROM ft_stops WHERE job_id = ?", (job["id"],))
        self.db.x("DELETE FROM ft_finish WHERE job_id = ?", (job["id"],))
        self._finish_done.pop(job["id"], None)
        self._cancel.discard(job["id"])
        return self.job(job["id"])

    def _got_further(self, job: dict) -> bool:
        """Has the training reached a later checkpoint since Ægis continued it the last time?"""
        last = job["params"].get("auto_from")
        return last is not None and self._checkpoint_iteration(job) > int(last)

    def _auto_resume(self, job_id: str, reason: str) -> bool:
        """Hängendes oder unterbrochenes Training selbst fortsetzen – höchstens ``wache.AUTO_RESUMES`` Mal. Danach
        bleibt es „unterbrochen“ mit Knöpfen zum Fortsetzen und Fertigstellen."""
        try:
            job = self.job(job_id)
        except FinetuneError:
            return False
        if self._stop_requested(job_id):
            return False
        if int(job["params"].get("auto_resumes") or 0) >= wache.AUTO_RESUMES and not self._got_further(job):
            return False
        if job["params"].get("finish_only"):
            return False
        log.info("Feintuning %s: %s – setze ab dem letzten Zwischenstand fort", job_id, reason)
        self._requeue(job, auto=reason)
        if job.get("created_by") and not job["params"].get("autopilot"):  # auch per Telegram Bescheid geben
            at = self._checkpoint_iteration(job)
            why = reason.rstrip(".")
            message = (f"Feintuning „{job['name']}“: {why} – Ægis setzt es ab Schritt {at} fort." if at
                       else f"Feintuning „{job['name']}“: {why} – Ægis setzt es neu an.")
            self.core.notify(job["created_by"], message, f"#/feintuning/training/{job_id}")
        return True

    # --- Vorzeitig beenden und trotzdem verschmelzen (seit 0.64) --------------------------------------------------
    def _finish_row(self, job_id: str) -> dict | None:
        row = self.db.one("SELECT mode, at FROM ft_finish WHERE job_id = ?", (job_id,))
        return dict(row) if row else None

    def finish(self, user: dict, job_id: str) -> dict:
        """„Jetzt beenden und verschmelzen“: Das Training hört nach dem laufenden Schritt auf, der beste bzw. letzte
        Stand wird verglichen, verschmolzen und bereitgestellt – wie bei einem regulären Ende. Hängt es, nimmt Ægis den
        letzten Zwischenstand. Ein unterbrochenes oder abgebrochenes Training wird aus seinem Zwischenstand fertig."""
        self.require(user)
        job = self.job(job_id)
        if job["status"] == "laeuft":
            if job["phase"] in AFTER_TRAINING:
                raise FinetuneError("Das Training ist schon vorbei – Ægis stellt es gerade fertig.")
            self.db.x("INSERT INTO ft_finish(job_id, mode, at, node) VALUES(?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
                      "mode = excluded.mode, at = excluded.at, node = excluded.node",
                      (job["id"], "beenden", now(), self.node()))
            self.core.audit("finetune_job_finish", job["name"], user)
            return self.job(job["id"])
        if job["status"] in ("unterbrochen", "abgebrochen", "fehler"):
            if not self.has_checkpoint(job):
                raise FinetuneError("Von diesem Training gibt es noch keinen Zwischenstand zum Verschmelzen – bitte neu "
                                    "starten.")
            self.core.audit("finetune_job_finish", job["name"], user)
            return self._requeue(job, finish_only=True)
        if job["status"] == "wartet":
            raise FinetuneError("Das Training hat noch nicht begonnen – „Abbrechen“ nimmt es aus der Warteschlange.")
        raise FinetuneError("Dieses Training ist schon fertig.")

    def resume_now(self, user: dict, job_id: str) -> dict:
        """„Ab Zwischenstand neu ansetzen“: Ein laufendes Training, das hängt, beendet Ægis sofort und setzt es ab dem
        letzten Zwischenstand fort (auf dem Gerät, das trainiert – auch vom iPhone aus). Ein unterbrochenes Training
        wird fortgesetzt."""
        self.require(user)
        job = self.job(job_id)
        if job["status"] == "laeuft":
            if job["phase"] in AFTER_TRAINING:
                raise FinetuneError("Das Training ist schon vorbei – Ægis stellt es gerade fertig.")
            self.db.x("INSERT INTO ft_finish(job_id, mode, at, node) VALUES(?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
                      "mode = excluded.mode, at = excluded.at, node = excluded.node",
                      (job["id"], "weiter", now(), self.node()))
            return self.job(job["id"])
        if job["status"] in ("wartet", "fertig"):
            raise FinetuneError("Dieses Training läuft gerade nicht." if job["status"] == "fertig"
                                else "Das Training wartet schon auf einen Rechner.")
        return self._requeue(job)

    async def delete_job(self, user: dict, job_id: str, remove_model: bool = True) -> dict:
        self.require(user)
        job = self.job(job_id)
        if job["status"] in ("wartet", "laeuft"):
            self.cancel(user, job["id"])
        removed = ""
        if self.is_remote(job["device"]):
            try:
                dev = await self.remote_device(job["device"])
                await self._localai().client_for(dev["node"]).agent_call(
                    "DELETE", f"/aegis/training/auftrag/{job['id']}", None, timeout=30)
            except Exception as exc:  # noqa: BLE001 – PC aus: Ordner bleibt dort, bis er neu installiert wird
                log.info("Training auf dem KI-Rechner nicht gelöscht: %s", exc)
        exemplar = job["params"].get("exemplar")
        if exemplar and job["result"].get("deployed"):  # eigenes Exemplar: nicht löschen, wieder frisch machen
            removed = await self._reset_exemplar(job)
        elif remove_model and job["result"].get("deployed"):
            try:
                await _maybe(bridge.remove_model(self.core, job["model_name"]))
                removed = job["model_name"]
            except Exception as exc:  # noqa: BLE001
                log.warning("Feintuning: Modell %s ließ sich nicht entfernen: %s", job["model_name"], exc)
        folder = self.job_dir(job["id"])
        if folder.exists():
            shutil.rmtree(folder)
        self.judge.forget(job["id"])
        self.db.x("DELETE FROM ft_jobs WHERE id = ?", (job["id"],))
        self.db.x("DELETE FROM ft_stops WHERE job_id = ?", (job["id"],))
        self.core.audit("finetune_job_delete", job["name"], user)
        return {"deleted": job["id"], "model_removed": removed}

    async def _reset_exemplar(self, job: dict) -> str:
        """Letztes Training eines Exemplars gelöscht → das Exemplar wird wieder frisch aus dem Basismodell."""
        exemplar = job["params"]["exemplar"]
        others = self.db.one("SELECT id FROM ft_jobs WHERE model_name = ? AND id != ? AND status = 'fertig' "
                             "ORDER BY finished_at DESC LIMIT 1", (exemplar, job["id"]))
        registry = bridge._localai("models")
        if others:  # ein anderes Training dieses Exemplars bleibt – Register zeigt darauf
            if registry is not None:
                registry.register_model(self.core, exemplar, "kopie", meta={"job_id": others["id"]})
            return ""
        model = catalog.BY_KEY.get(job["base_key"])
        try:
            if model:
                await _maybe(bridge.ollama(self.core).create_model(exemplar, model.ollama))
        except Exception as exc:  # noqa: BLE001 – Basismodell liegt hier nicht: bleibt, wie es ist
            log.info("Feintuning: Exemplar %s nicht zurückgesetzt: %s", exemplar, exc)
            return ""
        if registry is not None:
            registry.register_model(self.core, exemplar, "kopie", meta={"job_id": "", "dataset": "", "mode": ""})
        return ""

    async def deploy(self, user: dict | None, job_id: str) -> dict:
        if user is not None:
            self.require(user)
        job = self.job(job_id)
        if self.is_remote(job["device"]):
            result = await self._deploy_remote(job)
            if user is not None:
                self.core.audit("finetune_deploy", job["model_name"], user)
            return result
        try:
            await self._install_here(job)
        finally:
            if self._running != job["id"]:
                self._set(job["id"], phase="")
        if user is not None:
            self.core.audit("finetune_deploy", job["model_name"], user)
        return self.job(job["id"])

    def rebuild(self, user: dict, job_id: str, quant: str) -> dict:
        """Put a finished training into Ollama again with another compression (T14). Takes minutes, so it runs in the
        background: the phase shows on the job page, the end arrives as a notification."""
        self.require(user)
        job = self.job(job_id)
        if quant not in modelfile.QUANTS:
            raise FinetuneError(f"Komprimierung „{quant}“ gibt es nicht. Möglich: {', '.join(modelfile.QUANTS)}.")
        if job["status"] != "fertig":
            raise FinetuneError("Neu komprimieren geht erst, wenn das Training fertig ist.")
        if job["rebuilding"]:
            raise FinetuneError("Dieses Modell wird gerade schon neu gebaut.")
        if not self.is_remote(job["device"]) and self._running:
            raise FinetuneError("Auf diesem Rechner läuft gerade ein Training. Danach lässt sich das Modell neu komprimieren.")
        result = {**job["result"], "rebuild": {"by": self.node(), "quant": quant, "since": now()}}
        result.pop("rebuild_error", None)
        before = job["params"].get("quant") or "auto"
        self._set(job["id"], params={**job["params"], "quant": quant}, result=result, phase="verschmelzen")
        self._rebuild_tasks[job["id"]] = asyncio.get_running_loop().create_task(self._rebuild(job["id"], user, before))
        self.core.audit("finetune_rebuild", f"{job['model_name']} · {quant}", user)
        return self.job(job["id"])

    async def _rebuild(self, job_id: str, user: dict, before: str) -> None:
        error = ""
        try:
            await self.deploy(None, job_id)
        except Exception as exc:  # noqa: BLE001 – the old model stays; the page shows why
            log.warning("Feintuning %s: neu komprimieren: %s", job_id, exc)
            error = str(exc)[:300] or type(exc).__name__
        finally:
            self._rebuild_tasks.pop(job_id, None)
            self._paket_cache.pop(job_id, None)  # other devices get the new file from now on
        try:
            job = self.job(job_id)
        except FinetuneError:  # deleted meanwhile
            return
        result = {k: v for k, v in job["result"].items() if k != "rebuild"}
        params = dict(job["params"])
        if error:
            result["rebuild_error"] = error
            params["quant"] = before
        self._set(job_id, result=result, params=params, phase="")
        text = f"„{job['name']}“ ließ sich nicht neu komprimieren: {error[:160]}" if error else \
            f"„{job['name']}“ ist neu komprimiert: {self.job(job_id)['gguf_text'] or 'bereitgestellt'}."
        self.core.notify(user["id"], text, f"#/feintuning/training/{job_id}")

    async def _install_here(self, job: dict, record: bool = True) -> str:
        """Modell eines Trainings in das Ollama dieses Rechners legen. ``record``: Ergebnis des Trainings selbst
        (sonst eine Kopie eines Modells, das woanders trainiert wurde – siehe _spread_models).

        Seit 0.45: Verschmolzene Modelle bekommen die Chat-Vorlage des Basismodells (wichtig für Werkzeuge), danach
        folgt ein Probelauf. Nimmt Ollama den Adapter nicht an oder antwortet das Modell damit nicht brauchbar, stellt
        Ægis es von selbst verschmolzen bereit – der Adapter liegt ja noch hier."""
        model = catalog.BY_KEY.get(job["base_key"])
        folder = self.job_dir(job["id"])
        method = job["params"].get("method", "lora")
        mode = job["result"].get("deploy_mode") or job["params"].get("deploy") or \
            (catalog.deploy_mode(model, method) if model else "adapter")
        peft = folder / "peft"
        adapters = folder / "adapters"
        if not model or (mode == "adapter" and not (peft / "adapter_model.safetensors").exists()) or \
                (mode == "fused" and not (adapters / "adapters.safetensors").exists()):
            raise FinetuneError("Der Adapter dieses Trainings liegt nicht auf diesem Rechner. Bereitstellen geht nur "
                                "auf dem Gerät, das trainiert hat.")
        system = ""
        if job["dataset_id"]:
            try:
                system = self._job_system(job)
            except FinetuneError:
                pass
        client = bridge.ollama(self.core)
        can_fuse = (adapters / "adapters.safetensors").exists() and method in ("lora", "dora")
        fallback = ""
        if mode == "adapter" and can_fuse and (job["params"].get("quant") in gguf.BITS or
                                               not gguf.takes_adapters(await self._ollama_version(client))):
            mode = "fused"  # Ollama from 0.34.1 on takes no adapters any more (T14)
        info: dict = {}
        try:
            info = await self._create_here(job, model, mode, system, client, record)
        except FinetuneError as exc:
            if mode != "adapter" or not can_fuse or "fehlt in Ollama" in str(exc):
                raise
            fallback = f"Ollama hat den Adapter nicht angenommen ({str(exc).removeprefix('Bereitstellen in Ollama fehlgeschlagen: ')[:160]})."
        probe = None
        if record and not fallback:
            probe = await self._probe(job, client, record=True)
            if mode == "adapter" and can_fuse and probe.get("status") in ("fehler", "leer", "wirr"):
                fallback = f"Mit dem Adapter antwortete das Modell nicht brauchbar ({probe.get('note')})."
                try:
                    await _maybe(client.delete(job["model_name"]))
                except Exception:  # noqa: BLE001 – gibt es vielleicht gar nicht
                    pass
        if fallback:
            log.info("Feintuning %s: %s – stelle verschmolzen bereit", job["id"], fallback)
            mode = "fused"
            info = await self._create_here(job, model, mode, system, client, record)
            fallback += " Ægis hat es deshalb verschmolzen bereitgestellt."
            if record:
                probe = await self._probe(job, client, record=True)
        if record:
            await self._register_result(job, model, {"method": method, "mode": mode})
            result = self.job(job["id"])["result"]
            result.update(deployed=True, deployed_at=now(), deploy_error="", deploy_mode=mode,
                          deploy_fallback=fallback)
            result.pop("gguf", None)
            if info:
                result["gguf"] = gguf.public(info)
            if probe is not None:
                result["probe"] = probe
            self.db.x("UPDATE ft_jobs SET result = ? WHERE id = ?", (safe_dumps(result), job["id"]))
        return mode

    async def _create_here(self, job: dict, model: catalog.BaseModel, mode: str, system: str, client: Any,
                           record: bool) -> dict:
        """Create the model in this Ollama; returns what is known about its file (empty for an adapter)."""
        folder = self.job_dir(job["id"])
        method = job["params"].get("method", "lora")
        adapters, peft, fused = folder / "adapters", folder / "peft", folder / "fused"
        if mode == "fused":
            need = catalog.fused_disk_gb(model) * 2  # merged weights and the 16-bit file made from them
            free = shutil.disk_usage(folder).free / 1024 ** 3
            if free < need * 1.1:
                raise FinetuneError(f"Zum Verschmelzen fehlen {need * 1.1 - free:.0f} GB freier Speicherplatz "
                                    f"(nötig: ~{need:.0f} GB, nur während des Bereitstellens).")
            if record:
                self._set(job["id"], phase="verschmelzen")
            try:
                await self._worker(job["id"], "fuse", {"model": self.model_source(model, method),
                                                       "adapter_path": str(adapters), "out_path": str(fused)},
                                   lambda e: None, timeout=7200)
            finally:
                if record:
                    self._set(job["id"], phase="bereitstellen" if self._running == job["id"] else "")
        parameters: dict[str, Any] = {"temperature": 0.3}
        setup: dict[str, str] = {}
        info: dict = {}
        weights = fused
        try:
            if mode == "fused":
                old = gguf.takes_adapters(await self._ollama_version(client))
                try:
                    info = await self._build_file(job, model, fused, consume=not old, record=record)
                    weights = folder / "gguf"
                except (gguf.GgufError, OSError) as exc:
                    if not old:
                        raise FinetuneError(f"Die Modelldatei ließ sich nicht bauen: {exc}") from exc
                    log.info("Feintuning %s: GGUF: %s – Ollama wandelt selbst um", job["id"], exc)
                # The base model's own way to talk instead of a guessed one – that is where tool calls are written
                setup, stops = await prober.base_setup(client, model.ollama)
                setup = {**dict(model.setup), **setup}
                if stops:
                    parameters["stop"] = stops
            if mode == "fused":
                await _maybe(client.create_model(job["model_name"], model_dir=str(weights),
                                                 quantize=None if info else "q4_K_M", system=system,
                                                 parameters=parameters, **setup))
            else:
                await _maybe(client.create_model(job["model_name"], model.ollama, adapter_path=str(peft), system=system,
                                                 parameters=parameters))
        except FinetuneError:
            raise
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            if mode == "adapter" and ("not found" in text.lower() or "pull" in text.lower()):
                text = f"Das Basismodell {model.ollama} fehlt in Ollama. Bitte zuerst unter „Lokale Modelle“ laden."
            raise FinetuneError(f"Bereitstellen in Ollama fehlgeschlagen: {text}") from exc
        finally:
            if mode == "fused":  # Ollama has its own copy now
                shutil.rmtree(fused, ignore_errors=True)
                shutil.rmtree(folder / "gguf", ignore_errors=True)
        return info

    @staticmethod
    async def _ollama_version(client: Any) -> str:
        try:
            return str(await _maybe(client.version()) or "")
        except Exception:  # noqa: BLE001 – unknown: then Ollama itself says what it does not take
            return ""

    def _sample(self, job: dict) -> str:
        """Sample text for the importance matrix from the data of this training."""
        rows: list[dict] = []
        system = ""
        if job.get("dataset_id"):
            try:
                current, rows, _ = self._training_data(self.dataset(job["dataset_id"]),
                                                       job["params"].get("version_id") or "")
                system = current["system_prompt"]
            except FinetuneError:
                pass
        return modelfile.sample_text([r for r in rows if r.get("split") != "test"], system)

    async def _build_file(self, job: dict, model: catalog.BaseModel, weights: Path, consume: bool, record: bool) -> dict:
        def phase(name: str) -> None:
            if record:
                self._set(job["id"], phase=name)

        try:
            return await modelfile.build_here(
                self.root, model, weights, self.job_dir(job["id"]) / "gguf", python=self.python(), hw=self.hardware(),
                params=job["params"], sample=await asyncio.to_thread(self._sample, job), consume=consume,
                install=self._run_cmd, phase=phase)
        finally:
            phase("bereitstellen" if self._running == job["id"] else "")

    # --- Wo liegt das Modell? (2026-12-08: woanders trainieren und einfach zurückkopieren) ------------------
    @staticmethod
    def _files(folder: Path) -> list[dict]:
        if not folder.is_dir():
            return []
        return [{"name": f.name, "bytes": f.stat().st_size, "mtime": f.stat().st_mtime}
                for f in sorted(folder.iterdir()) if f.is_file() and not f.name.startswith(".")]

    @staticmethod
    def ollama_models_dir() -> str:
        custom = os.environ.get("OLLAMA_MODELS", "").strip()
        return custom or str(Path.home() / ".ollama" / "models")

    async def storage(self, job_id: str) -> dict:
        """Ablageorte eines Trainings auf dem Rechner, der es trainiert hat (Mac oder Windows-PC): der Adapter zum
        Mitnehmen und Zurückkopieren, Ollamas Modellordner, der Zwischenspeicher des Basismodells – plus was man
        woanders zum Weitertrainieren braucht."""
        job = self.job(job_id)
        model = catalog.BY_KEY.get(job["base_key"])
        method = job["params"].get("method", "lora")
        out: dict[str, Any] = {
            "id": job["id"], "name": job["name"], "method": method, "method_label": job["method_label"],
            "model_name": job["model_name"], "deployed": bool(job["result"].get("deployed")),
            "base_label": job["base_label"], "base_repo": model.hf_repo if model else "",
            "base_mlx": model.mlx_repo if model else "", "base_ollama": job["base_ollama"],
            "deploy_mode": job["result"].get("deploy_mode") or "", "places": [], "device_name": "", "system": "",
            "reachable": True, "dataset_id": job["dataset_id"], "dataset_name": job["dataset_name"]}
        if self.is_remote(job["device"]):
            dev = self._same(await self.remote_devices(), job["device"])
            out["device_name"] = (dev or {}).get("name") or job.get("device_name") or "KI-Rechner"
            known = job["result"].get("paths") or {}
            data: dict = {}
            if dev and dev.get("online"):
                try:
                    data = await self._localai().client_for(dev["node"]).agent_call(
                        "GET", f"/aegis/training/auftrag/{job['id']}/ablage", timeout=15)
                except Exception as exc:  # noqa: BLE001 – ältere KI-Rechner-Version oder gerade weg
                    log.info("Ablage von %s: %s", out["device_name"], exc)
            out["reachable"] = bool(data)
            out["system"] = data.get("system") or known.get("system") or "Windows"
            adapter = data.get("adapter") or known.get("adapter") or ""
            if adapter:
                out["places"].append({
                    "key": "adapter", "label": "Voll-Training: Modellordner" if method == "full" else
                    "Adapter (PEFT-Format)", "path": adapter, "exchange": True, "files": data.get("files") or [],
                    "what": "Hier liegt das Ergebnis des Trainings. Diese Dateien nehmen andere Programme (Unsloth, "
                            "Axolotl, LLaMA-Factory, PEFT) direkt an – und genau hierhin kopieren Sie ein woanders "
                            "weitertrainiertes Ergebnis zurück."})
            if data.get("ollama_models"):
                out["places"].append({"key": "ollama", "label": "Ollama-Modelle", "path": data["ollama_models"],
                                      "what": f"Das fertige Modell ollama:{job['model_name']} – Ollama legt es als "
                                              "Blob-Dateien ab. Zum Austauschen bitte den Adapter-Ordner nehmen."})
            if data.get("hf_home"):
                out["places"].append({"key": "hf", "label": "Basismodell (Zwischenspeicher)", "path": data["hf_home"],
                                      "what": "Von Hugging Face geladene Basismodelle – einmal je Modell."})
            return out
        folder = self.job_dir(job["id"])
        out["device_name"] = job.get("device_name") or "dieser Rechner"
        system = str((self.hardware() or {}).get("os") or "")
        out["system"] = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(system, system or sys.platform)
        exchange = folder / "peft"
        out["places"].append({
            "key": "peft", "label": "Adapter (PEFT-Format)", "path": str(exchange), "exchange": True,
            "files": self._files(exchange), "convertible": method == "lora" and not self._files(exchange),
            "what": "Das Format, das andere Programme (Unsloth, Axolotl, LLaMA-Factory, PEFT) annehmen. Woanders "
                    "weitertrainiert? Die zwei Dateien (adapter_model.safetensors, adapter_config.json) hierhin "
                    "zurückkopieren und „Aus dem Ordner übernehmen“ drücken."})
        out["places"].append({
            "key": "mlx", "label": "Adapter (MLX-Format, Mac)", "path": str(folder / "adapters"),
            "files": [f for f in self._files(folder / "adapters") if f["name"].endswith((".safetensors", ".json"))],
            "what": "So trainiert und verschmilzt Ægis auf dem Mac. Ein MLX-Adapter (adapters.safetensors) kann auch "
                    "direkt hierhin zurück."})
        out["places"].append({"key": "ollama", "label": "Ollama-Modelle", "path": self.ollama_models_dir(),
                              "what": f"Das fertige Modell ollama:{job['model_name']} – Ollama legt es als Blob-"
                                      "Dateien ab. Zum Austauschen bitte den Adapter-Ordner nehmen."})
        out["places"].append({"key": "hf", "label": "Basismodell (Zwischenspeicher)", "path": str(self.root / "hf"),
                              "what": "Von Hugging Face geladene Basismodelle – einmal je Modell."})
        return out

    async def prepare_exchange(self, user: dict, job_id: str) -> dict:
        """PEFT-Fassung eines Mac-Adapters anlegen (zum Mitnehmen in andere Trainingsprogramme)."""
        self.require(user)
        job = self.job(job_id)
        if self.is_remote(job["device"]):
            return await self.storage(job_id)  # auf dem PC liegt er schon im PEFT-Format
        try:
            source = await self.portable_adapter(job)
        except AdapterElsewhere as exc:
            raise FinetuneError(str(exc)) from exc
        peft = self.job_dir(job["id"]) / "peft"
        if source != peft:
            shutil.rmtree(peft, ignore_errors=True)
            shutil.copytree(source, peft)
            os.chmod(peft, 0o700)
        return await self.storage(job_id)

    async def from_folder(self, user: dict, job_id: str) -> dict:
        """„Aus dem Ordner übernehmen“: Ein woanders weitertrainierter Adapter liegt jetzt im Ablageordner – Ægis
        nimmt ihn (PEFT oder MLX, der neueste zählt), sichert den alten und stellt das Modell damit neu bereit."""
        self.require(user)
        job = self.job(job_id)
        if job["status"] in ("wartet", "laeuft"):
            raise FinetuneError("Das Training läuft noch – erst danach lässt sich ein eigener Adapter übernehmen.")
        if self.is_remote(job["device"]):  # der KI-Rechner nimmt den Ordner beim Bereitstellen so, wie er ist
            result = await self.deploy(user, job_id)
            self._note_folder(job_id, "Adapter aus dem Ordner auf dem PC übernommen.")
            return self.job(result["id"])
        folder = self.job_dir(job["id"])
        candidates = [(folder / "adapters" / "adapters.safetensors", "mlx"),
                      (folder / "peft" / "adapter_model.safetensors", "peft")]
        present = [(path.stat().st_mtime, kind, path) for path, kind in candidates if path.exists()]
        if not present:
            raise FinetuneError("Im Ablageordner liegt kein Adapter (adapter_model.safetensors bzw. "
                                "adapters.safetensors).")
        _, kind, newest = max(present)
        model = catalog.BY_KEY.get(job["base_key"])
        try:
            if kind == "peft":
                if not (newest.parent / "adapter_config.json").exists():
                    raise FinetuneError("Neben adapter_model.safetensors fehlt adapter_config.json.")
                mlx = folder / "adapters" / "adapters.safetensors"
                if mlx.exists():
                    shutil.copy2(mlx, mlx.with_name("adapters.vorher.safetensors"))
                await asyncio.to_thread(adapterfmt.peft_to_mlx, newest.parent, folder / "adapters")
                note = f"Adapter aus {newest.parent} übernommen (PEFT)."
            else:
                await asyncio.to_thread(adapterfmt.mlx_to_peft, folder / "adapters", folder / "peft",
                                        model.hf_repo if model else "")
                note = f"Adapter aus {newest.parent} übernommen (MLX)."
        except adapterfmt.AdapterError as exc:
            raise FinetuneError(f"Der Adapter im Ordner ist unbrauchbar: {exc}") from exc
        result = await self.deploy(user, job_id)
        self._note_folder(job_id, note)
        return self.job(result["id"])

    def _note_folder(self, job_id: str, note: str) -> None:
        result = self.job(job_id)["result"]
        result.update(from_folder=note, from_folder_at=now())
        self._set(job_id, result=result)

    def _probe_question(self, job: dict) -> list[dict]:
        """Frage für den Probelauf: eine Testfrage des Datensatzes (sonst ein Beispiel, sonst eine Begrüßung)."""
        row = None
        if job["dataset_id"]:
            row = self.db.one("SELECT prompt FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND extra = '' "
                              "ORDER BY split = 'test' DESC, id LIMIT 1", (job["dataset_id"],))
        return [{"role": "user", "content": (row["prompt"] if row else "") or "Hallo! Wer bist du?"}]

    async def _probe(self, job: dict, client: Any, record: bool = True) -> dict:
        """Probelauf im Ollama, in dem das neue Modell liegt (dieser Rechner oder der KI-Rechner)."""
        tool_case = None
        model = catalog.BY_KEY.get(job["base_key"])
        if model and job["dataset_id"] and catalog.supports_tools(model):
            try:
                cases = self._tool_cases(model, self.dataset(job["dataset_id"]), [
                    dict(r) for r in self.db.q("SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ? "
                                               "AND approved = 1 AND extra != '' ORDER BY id LIMIT 3",
                                               (job["dataset_id"],))], limit=1)
            except FinetuneError:
                cases = []
            if cases:
                tool_case = {**cases[0], "question": cases[0]["prompt"]}
        if record:
            self._set(job["id"], phase="probelauf")
        try:
            out = await prober.run(client, job["model_name"], self._probe_question(job), tool_case,
                                   timeout=self.probe_timeout)
        except Exception as exc:  # noqa: BLE001 – ein Probelauf darf das Bereitstellen nie scheitern lassen
            out = {"status": "fehler", "note": str(exc)[:240]}
        out["at"] = now()
        return out

    async def reprobe(self, user: dict, job_id: str) -> dict:
        """Probelauf wiederholen (Knopf „Probelauf wiederholen“, Chat)."""
        self.require(user)
        job = self.job(job_id)
        if not job["result"].get("deployed"):
            raise FinetuneError("Dieses Modell ist noch nicht bereitgestellt.")
        if self.is_remote(job["device"]):
            dev = self._same(await self.remote_devices(fresh=True), job["device"])
            if not dev or not dev["online"]:
                raise FinetuneError("Der KI-Rechner mit diesem Modell ist gerade nicht erreichbar.")
            client = self._localai().client_for(dev["node"])
        else:
            client = bridge.ollama(self.core)
        try:
            probe = await self._probe(job, client, record=False)
        finally:
            self._set(job["id"], phase="")
        result = self.job(job["id"])["result"]
        result["probe"] = probe
        self._set(job["id"], result=result)
        return self.job(job["id"])

    # --- Hintergrund: Aufträge übernehmen und ausführen -----------------------------------------------
    def recover(self) -> None:
        """Nach einem Neustart: Aufträge, die hier liefen, gelten als unterbrochen – und laufen seit 0.64 von selbst ab
        dem letzten Zwischenstand weiter (höchstens ``wache.AUTO_RESUMES`` Mal je Training)."""
        rows = self.db.q("SELECT id FROM ft_jobs WHERE status = 'laeuft' AND device = ?", (self.node(),))
        for row in rows:  # the examples are written again when it continues – don't leave them on the disk
            shutil.rmtree(self.job_dir(row["id"]) / "data", ignore_errors=True)
        self.db.x("UPDATE ft_jobs SET status = 'unterbrochen', phase = '', "
                  "error = 'Ægis wurde während des Trainings beendet.' WHERE status = 'laeuft' AND device = ?",
                  (self.node(),))
        for row in rows:
            try:
                self._auto_resume(row["id"], "Ægis wurde während des Trainings beendet")
            except Exception:  # noqa: BLE001 – ein kaputter Auftrag darf den Start nicht aufhalten
                log.exception("Feintuning: Fortsetzen nach dem Neustart")
        for row in self.db.q("SELECT id, result FROM ft_jobs WHERE status = 'fertig' AND result LIKE '%\"rebuild\"%'"):
            result = _loads(row["result"], {})
            if (result.get("rebuild") or {}).get("by") == self.node():  # a rebuild that a restart interrupted
                result.pop("rebuild")
                result["rebuild_error"] = "Ægis wurde beim Komprimieren beendet. Das bisherige Modell gilt weiter."
                self._set(row["id"], result=result, phase="")
        self.repair_values()

    def repair_values(self) -> int:
        """Gespeicherte NaN/Unendlich-Werte (bis 0.41: „500 Internal Server Error“ auf der Feintuning-Seite) bereinigen."""
        fixed = 0
        for row in self.db.q("SELECT id, progress, result FROM ft_jobs WHERE progress LIKE '%NaN%' OR "
                             "progress LIKE '%Infinity%' OR result LIKE '%NaN%' OR result LIKE '%Infinity%'"):
            if not any(_has_bad_number(row[key]) for key in ("progress", "result")):
                continue  # „NaN“ stand nur in einem Text (LIKE ignoriert Groß-/Kleinschreibung)
            progress, result = _loads(row["progress"], {}), _loads(row["result"], {})
            if isinstance(progress, dict):
                for key in ("train", "val"):
                    if key in progress:
                        progress[key] = _clean_series(progress[key])
            self._set(row["id"], progress=progress if isinstance(progress, dict) else {},
                      result=result if isinstance(result, dict) else {})
            fixed += 1
        if fixed:
            log.info("Feintuning: %s Training(s) mit ungültigen Verlustwerten bereinigt", fixed)
        return fixed

    async def loop(self) -> None:
        self.recover()
        await asyncio.sleep(3)
        self.modeltests.resume()
        self.judge.resume()
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Feintuning")
            await asyncio.sleep(5)

    async def tick(self) -> None:
        if not self.enabled():
            return
        try:
            await self.autopilot.tick()
        except Exception:  # noqa: BLE001 – der Autopilot darf einzelne Trainings nicht aufhalten
            log.exception("Feintuning-Autopilot")
        try:
            self.night.tick()
        except Exception:  # noqa: BLE001 – a report must never stop the trainings
            log.exception("Nachtbericht")
        try:
            await self._dispatch_remote()
        except Exception:  # noqa: BLE001 – ein KI-Rechner darf das Training auf dem Mac nicht aufhalten
            log.exception("Feintuning auf dem KI-Rechner")
        if self._spread_task is None or self._spread_task.done():
            self._spread_task = asyncio.get_running_loop().create_task(self._spread_safely())
        if now() - self._last_flush > 30:  # single edits of a dataset become a version once it has been quiet
            self._last_flush = now()
            await asyncio.to_thread(self.versions.flush)
        if self._sync_task is None or self._sync_task.done():
            self._sync_task = asyncio.get_running_loop().create_task(self._sync_trainings_safely())
        if self._share_task is None or self._share_task.done():
            self._share_task = asyncio.get_running_loop().create_task(self._share_trainings_safely())
        hw = self.hardware()
        if not self.capability(hw)["can_train"]:
            self.heartbeat()
            return
        await self.tools_status()
        self.heartbeat()
        if self._running:
            return
        if not (await self.tools_status())["ready"]:
            return
        row = self._next_job(self.node())
        if not row:
            return
        if self._claim(row, self.node()):
            self._running = row["id"]
            asyncio.get_running_loop().create_task(self._run(row["id"]))

    # --- Genau ein Gerät je Training (seit 0.48.0) ----------------------------------------------------------------
    def _stop_requested(self, job_id: str) -> bool:
        return job_id in self._cancel or bool(self.db.one("SELECT 1 AS x FROM ft_stops WHERE job_id = ?", (job_id,)))

    def _claim(self, row: dict, device: str) -> bool:
        """Wartenden Auftrag für ``device`` übernehmen und sich merken, wer ihn wann übernommen hat. Mac, PC und Pi
        sehen denselben Auftrag; bis der Abgleich (alle 15 s) die Übernahme verteilt hat, kann ein zweites Gerät ihn
        ebenfalls übernehmen – dann entscheidet :meth:`_check_claim`, wer weitermacht."""
        if self._stop_requested(row["id"]):
            return False
        params = _loads(row["params"], {})
        claim = {"by": self.node(), "device": device, "at": round(now(), 3)}
        params["claim"] = claim
        if self.is_remote(device):
            params["driver"] = self.node()
        self.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, phase = 'vorbereiten', started_at = ?, "
                  "error = '', params = ? WHERE id = ? AND status = 'wartet'",
                  (device, claim["at"], json.dumps(params), row["id"]))
        claimed = self.db.one("SELECT status, device FROM ft_jobs WHERE id = ?", (row["id"],))
        if claimed and claimed["status"] == "laeuft" and claimed["device"] == device:
            self._claims[row["id"]] = claim
            return True
        return False

    @staticmethod
    def _claim_key(claim: dict) -> tuple:
        return float(claim.get("at") or 0), str(claim.get("by") or ""), str(claim.get("device") or "")

    def _check_claim(self, job_id: str) -> str:
        """„ok“ (weitermachen), „stop“ (abgebrochen oder gelöscht) oder „lost“ (ein anderes Gerät hat denselben
        Auftrag früher übernommen – dann trainiert es, hier wird still aufgehört). Ist die eigene Übernahme die
        frühere, schreibt Ægis sie in die Zeile zurück, damit auch das andere Gerät es beim nächsten Abgleich sieht."""
        row = self.db.one("SELECT status, device, params FROM ft_jobs WHERE id = ?", (job_id,))
        if not row or self._stop_requested(job_id) or row["status"] == "abgebrochen":
            return "stop"
        mine = self._claims.get(job_id)
        if not mine:
            return "ok"
        params = _loads(row["params"], {})
        theirs = params.get("claim") if isinstance(params.get("claim"), dict) else None
        if theirs and theirs != mine and self._claim_key(theirs) < self._claim_key(mine):
            self._lost.add(job_id)
            return "lost"
        if theirs != mine or row["device"] != mine["device"] or row["status"] != "laeuft":
            params["claim"] = mine
            if self.is_remote(mine["device"]):
                params["driver"] = mine["by"]
            self.db.x("UPDATE ft_jobs SET params = ?, device = ?, status = 'laeuft' WHERE id = ?",
                      (json.dumps(params), mine["device"], job_id))
        return "ok"

    def _guard(self, job_id: str) -> None:
        """Zwischen zwei Schritten: abgebrochen → CancelledError, anderes Gerät war zuerst → _Lost."""
        if job_id not in self._claims and job_id not in self._cancel and job_id != self._running:
            return  # z. B. Bereitstellen eines fertigen Trainings von Hand
        state = self._check_claim(job_id)
        if state == "lost":
            raise _Lost(job_id)
        if state == "stop":
            self._cancel.add(job_id)
            raise asyncio.CancelledError

    def _winner(self, job_id: str) -> dict:
        row = self.db.one("SELECT params FROM ft_jobs WHERE id = ?", (job_id,))
        claim = _loads(row["params"], {}).get("claim") if row else None
        return claim if isinstance(claim, dict) else {}

    def _next_job(self, device: str | None = None) -> dict | None:
        """Nächster wartender Auftrag für dieses Gerät: „Trainiert auf“, Passung, Zeitplan („ab 23 Uhr“) und „nur am
        Netzteil“ beachten."""
        device = device or self.node()
        on_power = None
        hw: dict | None = None
        names = self.aliases(device) | {device}
        rows = [(self._params(row), row) for row in self.db.q("SELECT * FROM ft_jobs WHERE status = 'wartet' AND device IN ('', ?) AND "
                                                              "id NOT IN (SELECT job_id FROM ft_stops)", (device,))]
        for params, row in sorted(rows, key=lambda x: self.night.key(x[1], x[0])):
            if self.night.waits(params, self.is_remote(device)):
                continue  # overnight queue: not now
            if params.get("target") and params["target"] not in names:
                continue  # für einen anderen Rechner (derselbe PC unter anderer Kennung zählt mit)
            model = catalog.BY_KEY.get(row["base_key"])
            if not model or (self.is_remote(device) and not model.hf_repo):
                continue
            if params.get("merge") and not self.merging.ready(params):
                continue  # one of the adapters is on a computer that is switched off
            if params.get("parent_id") and not self.parent_ready(params["parent_id"], device):
                continue  # das Ergebnis des Vorgängers erreicht dieses Ægis nicht – ein anderes Gerät übernimmt
            if not params.get("target"):  # automatisch: nur auf Rechner, auf die das Training passt
                if hw is None:
                    hw = self.hardware() if device == self.node() else _loads(
                        (self.db.one("SELECT hardware FROM ft_devices WHERE id = ?", (device,)) or {}).get("hardware"), {})
                if catalog.fit(model, hw, params.get("method", "lora"))["level"] == "zu_gross":
                    continue
            if float(params.get("start_after") or 0) > now():
                continue
            if params.get("only_on_power") and not self.is_remote(device):  # ein PC hängt immer am Netz
                if on_power is None:
                    on_power = self.on_power()
                if not on_power:
                    continue
            return row
        return None

    @staticmethod
    def _params(row: dict) -> dict:
        params = _loads(row["params"], {})
        return params if isinstance(params, dict) else {}

    @staticmethod
    def on_power() -> bool:
        """Hängt der Mac am Netzteil? Ohne Akku (Mac mini/Studio) oder ohne pmset: ja."""
        if sys.platform != "darwin" or not shutil.which("pmset"):
            return True
        try:
            import subprocess

            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
        except (OSError, ValueError):
            return True
        return "Battery Power" not in out

    def waiting_reason(self, job: dict) -> str:
        params = job["params"]
        start = float(params.get("start_after") or 0)
        if start > now():
            return "geplant für " + time.strftime("%d.%m. %H:%M", time.localtime(start))
        later = self.night.waits(params, self.is_remote(params.get("target") or ""))
        if later:
            return later
        if params.get("only_on_power") and not self.on_power():
            return "wartet aufs Netzteil"
        if self._running and self._running != job["id"]:
            return "in der Warteschlange"
        target = params.get("target") or ""
        if target and target not in self.aliases(self.node()):
            dev = next((d for d in self.devices() if target in d["aliases"]), None)
            if dev and dev["tools"] != "bereit" and dev["remote"]:
                return f"wartet auf {dev['name']} – Ægis richtet dort das Training ein"
            if dev:
                return f"wartet auf {dev['name']}"
        return ""

    def _set(self, job_id: str, **fields: Any) -> None:
        for key in ("progress", "result", "params"):
            if key in fields and not isinstance(fields[key], str):
                fields[key] = safe_dumps(fields[key])
        self.db.x(f"UPDATE ft_jobs SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                  (*fields.values(), job_id))

    def _env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR", "USER", "LC_ALL")}
        env.update(HF_HOME=str(self.root / "hf"), HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false",
                   PYTHONUNBUFFERED="1", NO_COLOR="1", TERM="dumb")
        token = self.hf_token()
        if token:  # gesperrte Modelle (z. B. offizielle Llama-/Gemma-Gewichte) laden
            env["HF_TOKEN"] = token
        return env

    async def _worker(self, job_id: str, command: str, payload: dict, on_event, timeout: float | None = None,
                      watch: bool = False) -> dict:
        """Einen Schritt des Workers ausführen. ``watch`` (beim Training, seit 0.64): Wache über Hänger und über
        „Jetzt beenden“ – hängt der Worker, beendet Ægis ihn (:class:`_Stalled`), damit ab dem letzten Zwischenstand
        weitertrainiert bzw. mit ihm fertiggestellt werden kann."""
        self._guard(job_id)  # inzwischen abgebrochen? Dann gar nicht erst den nächsten Schritt starten
        folder = self.job_dir(job_id)
        path = folder / f"{command}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.chmod(path, 0o600)
        flag = folder / wache.FINISH_FILE
        halt = {"text": ""}
        params = self._params(self.db.one("SELECT params FROM ft_jobs WHERE id = ?", (job_id,)) or {"params": "{}"})
        if watch:
            (folder / PAUSE_FILE).unlink(missing_ok=True)
            flag.unlink(missing_ok=True)  # ein altes „Beenden“ darf ein neu gestartetes Training nicht sofort stoppen
        proc = await asyncio.create_subprocess_exec(self.python(), "-I", str(WORKER), command, str(path),
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                    cwd=str(folder), env=self._env(), limit=16 * 1024 * 1024)
        self._procs[job_id] = proc
        awake = None
        if sys.platform == "darwin" and shutil.which("caffeinate"):
            awake = await asyncio.create_subprocess_exec("caffeinate", "-i", "-w", str(proc.pid))
        tail: list[str] = []
        final: dict = {}
        guard = wache.Watch()
        started = time.time()
        state: dict[str, Any] = {"finish_at": 0.0, "checked": 0.0, "stalled": None}

        def stop(exc: _Stalled) -> None:
            state["stalled"] = exc
            if proc.returncode is None:
                proc.kill()

        def check() -> None:
            """Alle paar Sekunden: Beenden gewünscht (auch von einem anderen Gerät)? Hängt der Worker?"""
            moment = time.time()
            if moment - state["checked"] < min(1.0, 400 * wache.scale()):
                return
            state["checked"] = moment
            row = self._finish_row(job_id)
            if row and row["at"] > self._finish_done.get(job_id, 0):
                self._finish_done[job_id] = row["at"]
                if row["mode"] == "weiter":
                    stop(_Stalled("Auf Wunsch ab dem letzten Zwischenstand neu angesetzt.", kicked=True))
                    return
                flag.write_text(str(moment), encoding="utf-8")
                state["finish_at"] = moment
                log.info("Feintuning %s: wird auf Wunsch beendet", job_id)
            if not halt["text"] and self.night.power_lost(params):  # the MacBook was unplugged: the worker saves and stops (T17)
                halt["text"] = "Das MacBook hängt nicht mehr am Netzteil."
                self.night.pause(folder)
            if state["finish_at"]:  # Beenden hat Vorrang: nach der Frist mit dem letzten Zwischenstand fertigstellen
                if moment - state["finish_at"] > wache.finish_grace():
                    stop(_Stalled("Das Training hat auf „Beenden“ nicht mehr reagiert – Ægis nimmt den letzten "
                                  "Zwischenstand.", finish=True))
            elif guard.stalled(moment):
                stop(_Stalled(wache.stall_text(guard.silent(moment), int(self._last_iteration.get(job_id, 0)))))

        async def read() -> None:
            nonlocal final
            assert proc.stdout
            while True:
                try:
                    raw = await asyncio.wait_for(proc.stdout.readline(),
                                                 min(1.0, 200 * wache.scale()) if watch else 30)
                except asyncio.TimeoutError:
                    raw = None
                except ValueError:  # überlange Zeile: verworfen, weiterlesen
                    raw = None
                if raw is not None and not raw and proc.stdout.at_eof():
                    break
                if raw:
                    guard.beat()
                    line = ANSI.sub("", raw.decode(errors="replace")).rstrip()
                    if line.startswith(MARK):
                        event = _loads(line[len(MARK):], {})
                        kind = event.get("event")
                        if kind in ("done", "error", "paused"):
                            final = event
                        else:
                            if kind == "phase":
                                guard.phase = str(event.get("phase") or "")
                            elif kind in ("train", "checkpoint", "alive"):
                                guard.step()
                                self._last_iteration[job_id] = int(event.get("iteration") or 0)
                            on_event(event)
                    elif line.strip():
                        tail[:] = (tail + [line.strip()])[-25:]
                if timeout and time.time() - started > timeout:
                    proc.kill()
                    raise asyncio.TimeoutError
                if watch and state["stalled"] is None:
                    check()

        try:
            await read()
            await proc.wait()
        except asyncio.TimeoutError:
            if proc.returncode is None:
                proc.kill()
            raise FinetuneError("Der Schritt hat zu lange gedauert und wurde beendet.") from None
        finally:
            self._procs.pop(job_id, None)
            path.unlink(missing_ok=True)
            if watch:
                flag.unlink(missing_ok=True)
            if awake and awake.returncode is None:
                awake.terminate()
        if job_id in self._lost:
            raise _Lost(job_id)
        if job_id in self._cancel:
            raise asyncio.CancelledError
        if final.get("event") == "paused":
            raise _Stalled(halt["text"] or NIGHT_OVER, kicked=True, paused=True)
        if state["stalled"] is not None and final.get("event") != "done":
            raise state["stalled"]
        broken = watch and wache.crashed(proc.returncode, final, " ".join(tail[-6:]) + " " + str(final.get("message") or ""))
        if broken and self._checkpoint_here(job_id):
            raise _Stalled(broken)  # goes on from the checkpoint by itself (roadmap T5)
        if proc.returncode != 0 or final.get("event") == "error":
            message = final.get("message") or (tail[-1] if tail else f"Fehlercode {proc.returncode}")
            raise FinetuneError(self._explain(message, tail))
        return final

    async def _free_gpu(self) -> list[str]:
        """Modelle, die Ollama auf diesem Mac gerade im Speicher hält (z. B. vom Lokal-Modus), vor dem Training
        entladen – sonst teilen sie sich den Grafikspeicher mit dem Training. Beim nächsten Chat lädt Ollama neu."""
        freed: list[str] = []
        try:
            client = bridge.ollama(self.core)
            for item in await _maybe(client.ps()) or []:
                name = item.get("name") or item.get("model") or ""
                if name:
                    await _maybe(client.unload(name))
                    freed.append(name)
        except Exception as exc:  # noqa: BLE001 – ohne Ollama gibt es nichts freizugeben
            log.debug("Ollama-Speicher freigeben: %s", exc)
        return freed

    def _retry_smaller(self, job_id: str, error: str) -> bool:
        """Lief der Grafikspeicher trotzdem über, startet Ægis das Training einmal von selbst neu – mit Batch 1,
        Gradient-Checkpointing, kürzeren Beispielen und weniger Schichten – statt nur einen Fehler zu zeigen."""
        if not OOM_RE.search(error or ""):
            return False
        job = self.job(job_id)
        params = dict(job["params"])
        if params.get("auto_smaller") or job["status"] != "laeuft":
            return False
        before = (int(params.get("batch_size") or 1), int(params.get("max_seq_length") or 2048),
                  int(params.get("num_layers") or 16))
        params["grad_accumulation_steps"] = max(1, int(params.get("grad_accumulation_steps") or 1) * before[0])
        params.update(batch_size=1, grad_checkpoint=True, auto_smaller=True, resume=False, resume_from=0,
                      max_seq_length=min(before[1], max(1024, before[1] // 2)),
                      num_layers=8 if before[2] < 0 or before[2] > 8 else before[2])
        if params.get("parent_id"):
            params["num_layers"] = before[2]  # der Adapter des Vorgängers braucht dieselben Schichten
        model = catalog.BY_KEY.get(job["base_key"])
        if params.get("backend") == "cuda" and params.get("quantize") == "4bit" and model:
            # Auf dem PC lieber mehr Schichten auslagern als weniger lernen (seit T3)
            total = catalog.arch(model)[0]
            params.update(swap=min(total - 2, max(int(params.get("swap") or 0) + total // 4, total // 2)),
                          num_layers=before[2])
        params.pop("claim", None)
        self._claims.pop(job_id, None)
        params.setdefault("memory_reduced", [])
        params["memory_reduced"] = list(params["memory_reduced"]) + ["nach Speicherüberlauf neu gestartet"]
        self.db.x("UPDATE ft_jobs SET status = 'wartet', phase = '', device = '', error = '', started_at = NULL, "
                  "params = ? WHERE id = ?", (json.dumps(params), job_id))
        log.info("Feintuning %s: Speicher übergelaufen – neuer Versuch mit kleineren Einstellungen", job_id)
        return True

    @staticmethod
    def _explain(message: str, tail: list[str]) -> str:
        text = " ".join(tail[-5:]) + " " + message
        if OOM_RE.search(text):
            return ("Der Grafikspeicher hat nicht gereicht – auch mit den kleinsten Einstellungen. Bitte ein kleineres "
                    "Modell wählen; Spiele und speicherhungrige Anwendungen vorher schließen.")
        if re.search(r"(ConnectError|ConnectionError|Max retries|Name or service not known|offline mode)", text, re.I):
            return "Das Basismodell konnte nicht von Hugging Face geladen werden – bitte Internetverbindung prüfen."
        if "System role not supported" in text:
            return "Dieses Modell kennt keine System-Anweisung. Bitte erneut starten (Ægis setzt sie dann vor die Frage)."
        return message[:400]

    # --- Ausführen: gemeinsame Vorbereitung für Mac und KI-Rechner ------------------------------------------------
    def _prepare(self, job: dict, look: bool = False) -> dict:
        """Beispiele laden und aufteilen, Einstellungen im Format des Workers (mlx-lm-Namen, der CUDA-Worker liest
        dieselben). ``model``, ``data`` und ``adapter_path`` setzt der Aufrufer. ``look``: das Training läuft schon."""
        model = catalog.BY_KEY[job["base_key"]]
        current = self.dataset(job["dataset_id"]) if job["dataset_id"] else None
        if not current:
            raise FinetuneError("Der Datensatz dieses Trainings wurde gelöscht.")
        limit = int(job["params"].get("max_seq_length") or 2048)
        current, data, version = self._training_data(current, job["params"].get("version_id") or "")
        raw, _ = self._tool_rows(model, [r for r in data if r["split"] != "test"])
        rows, _ = ds.prepare(raw, current["system_prompt"], limit)
        # Testfragen: nur einfache Fragen – der Vergleich vorher/nachher läuft ohne Werkzeuge
        tests, _ = ds.prepare([{"prompt": r["prompt"], "response": r["response"]} for r in data
                               if r["split"] == "test" and not r["extra"]][:12], current["system_prompt"], limit)
        if len(rows) < MIN_EXAMPLES:
            raise FinetuneError(f"Zu wenige freigegebene Beispiele ({len(rows)}).")
        merge = model.family == "Gemma" and not model.vision  # Gemma 2 kennt keine System-Rolle
        params = job["params"]
        method = params.get("method", "lora")
        train, valid = ds.split(rows, batch_size=int(params.get("batch_size") or 1))
        focus = set(params.get("focus_ids") or [])
        if focus:  # Autopilot „Schwächen“: Trainingsbeispiele zu verfehlten Themen dreifach (nie die Testfragen)
            boost = [r for r in train if r.get("id") in focus]
            train = train + boost * 2
        system = current["system_prompt"]
        expand = bool(params.get("mask_prompt", True))  # Werkzeug-Abläufe: eine Zeile je Antwort des Modells
        chats = {name: [klicks.with_picture(row, e) for e in items for row in ds.to_chats(e, system, merge, expand)]
                 for name, items in (("train", train), ("valid", valid), ("test", [dict(t) for t in tests]))}
        iters = params["iters"]
        resume_from = int(params.get("resume_from") or 0) if params.get("resume") else 0
        remaining = max(1, iters - resume_from)
        lr = float(params["learning_rate"])
        args = {
            "model": None, "data": None, "adapter_path": None, "iters": remaining,
            "fine_tune_type": method, "batch_size": max(1, min(params["batch_size"], len(train))),
            "num_layers": params["num_layers"], "learning_rate": lr,
            "grad_accumulation_steps": params.get("grad_accumulation_steps", 1),
            "grad_checkpoint": bool(params.get("grad_checkpoint")), "max_seq_length": params["max_seq_length"],
            "mask_prompt": bool(params.get("mask_prompt", True)),
            "steps_per_report": max(1, min(50, iters // 60 or 1)),
            "steps_per_eval": int(params.get("eval_every") or max(10, iters // 20)),
            "save_every": max(25, iters // 10), "val_batches": -1 if len(valid) <= 50 else 25,
            "lora_parameters": {"rank": params["rank"], "scale": float(params.get("scale", 20.0)),
                                "dropout": float(params.get("dropout", 0.0))},
            "seed": int(params.get("seed", 7)), "optimizer": params.get("optimizer", "adam"),
        }
        if params.get("optimizer") == "adamw":
            args["optimizer_config"] = {"adamw": {"weight_decay": float(params.get("weight_decay", 0.01))}}

        def schedule(steps: int) -> dict | None:
            if params.get("schedule") != "cosinus" or steps <= 2:
                return None
            warm = min(int(params.get("warmup") or 0), steps // 2)
            return {"name": "cosine_decay", "arguments": [lr, max(1, steps - warm), lr * 0.1], "warmup": warm,
                    "warmup_init": lr * 0.01 if warm else 0.0}

        # The optimizer counts its own steps: on the Mac one per gathered group of small steps, on the PC every step
        gathered = 1 if params.get("backend") == "cuda" else max(1, int(args["grad_accumulation_steps"]))
        if schedule(remaining):
            args["lr_schedule"] = schedule(max(3, remaining // gathered))
        extra = {"targets": params.get("targets") if params.get("targets") in ("attention", "alle") else "",
                 "patience": int(params.get("patience") or 0), "keep_best": bool(params.get("keep_best", True)),
                 # Profi-Technik des PC-Trainings (seit 0.54, der Mac-Worker liest sie nicht): Packing (nicht bei
                 # Modellen mit Bildteil), gestückelte Verlustberechnung, NEFTune, LoRA+
                 "packing": bool(params.get("packing", True)) and not model.vision,
                 "loss_chunk": catalog.loss_chunk(model),
                 "neftune": float(params.get("neftune") or 0.0), "loraplus": float(params.get("loraplus") or 0.0),
                 "swap": int(params.get("swap") or 0), "bilder": any(c.get("bild") for c in chats["train"]),
                 # Continue exactly (roadmap T5): the whole plan, not only the rest (``args`` is for older workers)
                 "weiter": {"resume": bool(params.get("resume")), "offset": resume_from, "iters": iters,
                            "lr_schedule": schedule(max(3, iters // gathered)) if iters > 2 else None}}
        pairs: dict[str, list] = {}
        if is_preference(params):  # Präferenz-Paare aus Trainings- bzw. Prüfbeispielen, nie aus Testfragen
            seed = int(params.get("seed", 7))
            from .. import feedback

            if params["objective"] == "grpo":
                pairs["tasks_train"] = self._pairs(params, train, system, merge)
                pairs["tasks_valid"] = self._pairs(params, valid, system, merge, limit=belohnung.MAX_CHECK) or pairs["tasks_train"][:8]
                extra.update(objective="grpo", beta=float(params["beta"]), samples=int(params["samples"]), packing=False,
                             rows_at_once=int(params.get("rows_at_once") or 1), task_kinds=belohnung.summary(pairs["tasks_train"]))
        if is_preference(params) and params["objective"] != "grpo":
            downs = feedback.thumbs_down(self.core, current["id"]) if params["objective"] == "kto" else []
            pairs["pairs_train"] = self._pairs(params, train, system, merge, seed, downs=downs)
            pairs["pairs_valid"] = self._pairs(params, valid, system, merge, seed, limit=60) or \
                pairs["pairs_train"][:4]
            if not pairs["pairs_train"]:
                raise FinetuneError("Aus diesen Beispielen lassen sich keine Präferenz-Paare bilden.")
            numbers = vorzug.DEFAULTS[params["objective"]]
            extra.update(objective=params["objective"], beta=float(params.get("beta") or numbers["beta"]),
                         gamma=float(params.get("gamma") or 0.0), sft_weight=numbers["sft_weight"],
                         self_play=bool(params.get("self_play", True)), self_play_max=DPO_SELF_PLAY, packing=False,
                         pair_kinds=preference.summary(pairs["pairs_train"]))
        extra["pausen"] = self.night.plan(params)
        if not look:  # a running training has its texts already
            self.reading.add(job, pairs, extra)
        # Bewertet wird an Testfragen, die das Training nie gesehen hat – sonst an den Prüfbeispielen
        prompts = [dict(t) for t in tests] if len(tests) >= 3 else \
            [v for v in valid if not ds.is_flow(v) and not ds.extra_click(v.get("extra"))][:6]
        clicks = klicks.cases([r for r in data if r["split"] == "test"], system) or klicks.cases(valid, system) \
            if model.images else []
        if params.get("merge"):  # merged from several trainings (T13): questions from all their datasets, no examples needed
            prompts = self.merging.questions(job, prompts, limit) or prompts
            chats = {**{name: items[:1] for name, items in chats.items()}, "test": [ds.to_chat(p, p.get("system") or system, merge) for p in prompts]}
        messages = [ds.to_chat(p, p.get("system") or system, merge)["messages"][:-1] for p in prompts]
        tool_cases = self._tool_cases(model, current, valid, tests=[r for r in data if r["split"] == "test" and r["extra"]])
        return checks.attach({"clicks": clicks, "data_version": version or self._note_version(current["id"]),
                "tool_cases": tool_cases,
                # „expected“ nutzt nur der nachgestellte Worker der Oberflächentests – bewertet wird in Ægis selbst
                "tool_prompts": [{"messages": c["messages"], "tools": c["tools"], "expected": c["expected"]}
                                 for c in tool_cases],
                "model": model, "current": current, "rows": rows, "tests": tests, "params": params, "method": method,
                "train": train, "valid": valid, "chats": chats, "iters": iters, "resume_from": resume_from,
                "args": args, "extra": extra, "prompts": prompts, "messages": messages, "pairs": pairs,
                "eval_on": "test" if len(tests) >= 3 else "pruefung"})

    def _training_data(self, current: dict, version_id: str) -> tuple[dict, list[dict], dict | None]:
        """Approved examples a training uses: as they are now, or of a fixed version – then with its system prompt."""
        if not version_id:
            return current, self.db.q("SELECT id, prompt, response, extra, split FROM ft_examples WHERE dataset_id = ? AND "
                                      "approved = 1 ORDER BY id", (current["id"],)), None
        try:
            info, entries = self.versions.data(current["id"], version_id)
        except VersionError as exc:
            raise FinetuneError(str(exc)) from exc
        return {**current, "system_prompt": info["system_prompt"]}, training_rows(entries), \
            {"id": info["id"], "number": info["number"], "fixed": True}

    def _note_version(self, dataset_id: str) -> dict | None:
        """The version a training without a fixed one runs with (saved now if something changed since)."""
        try:
            saved = self.versions.capture(dataset_id)
        except Exception:  # noqa: BLE001 – never a reason not to train
            log.exception("Feintuning: Version vor dem Training")
            return None
        return {"id": saved["id"], "number": saved["number"], "fixed": False} if saved else None

    def _job_system(self, job: dict) -> str:
        """System prompt that belongs into the finished model: the one it was trained with."""
        version = job["params"].get("version_id")
        if version:
            text = self.db.val("SELECT system_prompt FROM ft_versions WHERE id = ?", (version,))
            if text is not None:
                return text
        return self.dataset(job["dataset_id"])["system_prompt"]

    def _tool_cases(self, model: Any, current: dict, valid: list[dict] | None = None, limit: int = 8,
                    tests: list[dict] | None = None) -> list[dict]:
        """Prüffälle für die Werkzeug-Bewertung: Werkzeug-Abläufe, die das Training nie sieht – als Testfrage markierte
        Abläufe, sonst die Abläufe unter den Prüfbeispielen. Je Fall der Verlauf bis vor die erste Antwort des Modells,
        die angebotenen Werkzeuge und die erwarteten Aufrufe."""
        if not catalog.supports_tools(model):
            return []
        pool = [dict(r) for r in (tests[:limit] if tests is not None else self.db.q(
            "SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND split = 'test' AND "
            "extra != '' ORDER BY id LIMIT ?", (current["id"], limit)))]
        if len(pool) < 3 and valid is not None:
            pool = [dict(v) for v in valid if ds.is_flow(v)]
        cases = []
        for example in pool[:limit]:
            found = toolcalls.prompt_of(ds.to_chat(example, current["system_prompt"]))
            if found and found[1]:
                cases.append({"prompt": example["prompt"], "messages": found[0], "tools": found[1],
                              "expected": found[2]})
        return cases

    def _evaluate_tools(self, result: dict, cases: list[dict], before: Any, after: Any) -> None:
        if cases and isinstance(before, list) and isinstance(after, list) and len(before) == len(after) == len(cases):
            result["tool_eval"] = toolcalls.evaluate(cases, [str(b) for b in before], [str(a) for a in after])

    @staticmethod
    def _tool_rows(model: Any, rows: list) -> tuple[list[dict], int]:
        """Werkzeug-Abläufe nur für Modelle, deren Chat-Vorlage Werkzeugaufrufe kennt (nicht Gemma) – sonst
        übersprungen. Gibt die Beispiele und die Zahl der übersprungenen Abläufe zurück."""
        rows = [dict(r) for r in rows]
        if not getattr(model, "images", False):  # click examples are worthless without the picture
            rows = [r for r in rows if not ds.extra_click(r.get("extra"))]
        if catalog.supports_tools(model):
            return rows, 0
        kept = [r for r in rows if not r.get("extra")]
        return kept, len(rows) - len(kept)

    def _progress_handler(self, job_id: str, progress: dict, resume_from: int, iters: int):
        def step_of(event: dict) -> int:
            """Step within the whole training. Workers since T5 say it themselves (``abs``)."""
            return int(event["abs"]) if event.get("abs") is not None else int(event.get("iteration") or 0) + resume_from

        def on_event(event: dict) -> None:
            kind = event.get("event")
            progress["beat"] = now()  # Lebenszeichen: die Oberfläche zeigt „seit … keine Rückmeldung“
            if kind == "phase":
                self._set(job_id, phase=event["phase"])
                return
            if kind == "checkpoint":  # Zwischenstand liegt auf der Platte – ab hier lässt sich fortsetzen/fertigstellen
                progress["checkpoint"] = step_of(event)
            elif kind == "resumed":  # wo genau es weitergeht – der Zwischenstand kann neuer sein, als Ægis wusste
                it = step_of(event)
                progress.update(iteration=it, checkpoint=it,
                                resumed={"iteration": it, "exact": bool(event.get("exact")), "at": now()})
                for name in ("train", "val"):
                    progress[name] = [pt for pt in progress.get(name) or [] if pt[0] <= it]
            elif kind == "note":
                progress["note"] = str(event.get("text") or "")[:200]
            elif kind == "kuehlen":  # too hot: the worker rests between two steps (T17)
                if event.get("on"):
                    progress["cooling"] = {k: event.get(k) for k in ("kind", "value")}
                else:
                    progress.pop("cooling", None)
                    progress["cooled"] = round(float(progress.get("cooled") or 0) + float(event.get("seconds") or 0))
            elif kind == "vorwissen":
                progress["vorwissen"] = lesestoff.progress(event, progress.get("vorwissen"))
            elif kind == "alive":
                pass
            elif kind == "download":
                progress["download"] = download_state(event)
            elif kind in ("train", "val"):
                it = step_of(event)
                loss = _loss(event.get("loss"))
                if loss is None:  # ungültiger Wert (kein Prüfsatz, Überlauf): nicht in die Kurve, nie gespeichert
                    if kind == "train":
                        progress["iteration"] = it
                        progress["bad_loss"] = int(progress.get("bad_loss") or 0) + 1
                    return
                point = [it, loss]
                series = progress[kind]
                if series and it < series[-1][0] and kind == "train":  # neu angesetzt: Kurve ab hier neu zeichnen
                    progress["train"] = [pt for pt in series if pt[0] < it]
                    progress["val"] = [pt for pt in progress.get("val") or [] if pt[0] < it]
                    series = progress[kind]
                series.append(point)
                if len(series) > 300:  # Kurve ausdünnen, Anfang und Ende behalten
                    del series[1:-1:2]
                acc = event.get("accuracy")
                if isinstance(acc, (int, float)) and acc == acc:  # Präferenztraining: Anteil richtig vorgezogen
                    progress["accuracy" if kind == "train" else "val_accuracy"] = round(float(acc), 3)
                    if kind == "val":
                        progress.setdefault("acc", []).append([it, round(float(acc), 3)])
                if isinstance(event.get("example"), dict):  # training with rewards (T9): what the attempts look like right now
                    old = progress.get("rewards") or {}
                    progress["rewards"] = {"groups": int(old.get("groups") or 0) + int(event.get("groups") or 0),
                                           "useful": int(old.get("useful") or 0) + int(event.get("useful") or 0), "example": event["example"]}
                if kind == "train":
                    progress.update(iteration=it, loss=point[1], tokens_per_sec=round(event.get("tokens_per_sec", 0)),
                                    peak_memory=round(event.get("peak_memory", 0), 2),
                                    trained_tokens=event.get("trained_tokens", 0))
                    if isinstance(event.get("fill"), (int, float)) and isinstance(progress.get("technik"), dict):
                        progress["technik"]["fill"] = event["fill"]  # Auslastung: echte Tokens je gerechnetem Platz
                    # Restzeit ab dem ersten Trainingsschritt – ein langer Download des Basismodells davor zählt nicht mit
                    first = progress.setdefault("train_from", [now(), it])
                    if it > first[1]:
                        rate = (now() - first[0]) / (it - first[1])
                    else:
                        rate = (now() - progress["started"]) / max(1, it - resume_from)
                    progress["eta"] = round(rate * (iters - it))
                else:
                    progress["val_loss"] = point[1]
            elif kind == "selbstpruefung":  # Präferenztraining: das Modell beantwortet Trainingsfragen selbst
                progress["selfplay"] = {k: int(event.get(k) or 0) for k in ("asked", "wrong", "total")}
            elif kind == "technik":  # was der PC-Worker an Profi-Technik nutzt (seit 0.54)
                progress["technik"] = {k: v for k, v in event.items() if k != "event"}
            elif kind == "best":
                if _loss(event.get("loss")) is None:
                    return
                progress["best"] = [step_of(event), _loss(event.get("loss"))]
            last = self._last_write.get(job_id, 0)
            if kind in ("val", "checkpoint", "kuehlen") or time.time() - last > 2:
                self._last_write[job_id] = time.time()
                if not self._still_running(job_id):
                    return  # abgebrochen oder ein anderes Gerät trainiert – Zeile nicht mehr anfassen
                self._set(job_id, progress=progress)

        return on_event

    def _still_running(self, job_id: str) -> bool:
        """Während des Trainings (bei jedem Speichern des Fortschritts): abgebrochen – auch auf einem anderen Gerät –
        oder anderswo zuerst übernommen? Dann den Worker hier beenden."""
        state = self._check_claim(job_id)
        if state == "ok":
            return True
        if state == "stop":
            self._cancel.add(job_id)
        proc = self._procs.get(job_id)
        if proc and proc.returncode is None:
            proc.terminate()
        return False

    @staticmethod
    def _evaluate(result: dict, prompts: list[dict], before: list[str], after: list[str]) -> None:
        result["compare"] = [{"prompt": p["prompt"], "expected": p["response"], "before": b, "after": a,
                              **({"dataset": p["dataset"]} if p.get("dataset") else {})}
                             for p, b, a in zip(prompts, before, after)]
        summary = evaluate.summarize(result["compare"])
        for item, row in zip(result["compare"], summary.pop("rows")):
            item.update(score_before=row["before"]["score"], score_after=row["after"]["score"],
                        missed=row["after"]["missed"], hit=row["after"]["hit"])
        result["eval"] = {**summary, "verdict": evaluate.verdict(summary)}
        Merging.score(result)

    def _start_progress(self, job: dict, prep: dict) -> dict:
        resume_from = prep["resume_from"]
        old = job["progress"]
        cut = (lambda series: [pt for pt in series or [] if pt and pt[0] <= resume_from])  # nach dem Zwischenstand: neu
        out = {"iteration": resume_from, "iters": prep["iters"],
               "train": cut(old.get("train")) if resume_from else [],
               "val": cut(old.get("val")) if resume_from else [], "started": now(), "beat": now(),
               "checkpoint": resume_from}
        if old.get("restarts"):
            out["restarts"] = list(old["restarts"])
        if resume_from and old.get("cooled"):
            out["cooled"] = old["cooled"]
        if resume_from and old.get("vorwissen"):
            out["vorwissen"] = old["vorwissen"]
        if resume_from and old.get("best") and old["best"][0] <= resume_from:
            out["best"] = old["best"]
        return out

    def _notify(self, job: dict, ok: bool, error: str = "") -> None:
        if not job.get("created_by") or (job.get("params") or {}).get("autopilot"):
            return  # Trainings des Autopiloten: Bescheid gibt der Autopilot am Ende
        text = f"Feintuning „{job['name']}“ ist fertig." if ok else \
            f"Feintuning „{job['name']}“ ist fehlgeschlagen: {error[:120]}"
        if ok:  # vorzeitig beendet (seit 0.64): sagen, bei welchem Schritt und dass trotzdem verschmolzen wurde
            try:
                result = self.job(job["id"]).get("result") or {}
            except FinetuneError:
                result = {}
            if result.get("finished_by_user") and result.get("finished_at_iteration"):
                text = (f"Feintuning „{job['name']}“ ist fertig – vorzeitig beendet bei Schritt "
                        f"{result['finished_at_iteration']} und verschmolzen.")
        self.core.notify(job["created_by"], text, f"#/feintuning/training/{job['id']}")

    # --- Ausführen auf diesem Mac (MLX) ----------------------------------------------------------------------------
    async def _run(self, job_id: str) -> None:
        job = self.job(job_id)
        folder = self.job_dir(job_id)
        data = folder / "data"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            os.chmod(folder, 0o700)
            data.mkdir(exist_ok=True)
            os.chmod(data, 0o700)
            prep = self._prepare(job)
            model, params, method = prep["model"], prep["params"], prep["method"]
            self._guard(job_id)
            parent_adapter = ""
            if params.get("parent_id"):
                parent_adapter = str(self.job_dir(params["parent_id"]) / "adapters" / "adapters.safetensors")
                if not Path(parent_adapter).exists():  # Vorgänger vom PC: Adapter holen und ins MLX-Format bringen
                    parent = self.job(params["parent_id"])
                    self._set(job_id, phase="adapter")
                    peft = await self.portable_adapter(parent)
                    await asyncio.to_thread(adapterfmt.peft_to_mlx, peft, folder / "parent")
                    parent_adapter = str(folder / "parent" / "adapters.safetensors")
            merged = None
            if params.get("merge"):
                self._set(job_id, phase="zusammenfuehren")
                source, merged = await self.merging.build(job)
                await asyncio.to_thread(adapterfmt.peft_to_mlx, source, folder / "adapters")
                shutil.rmtree(source, ignore_errors=True)
            for name, items in list(prep["chats"].items()) + list(prep["pairs"].items()):
                if not items:
                    continue
                path = data / f"{name}.jsonl"
                path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in items) + "\n", encoding="utf-8")
                os.chmod(path, 0o600)
            args = dict(prep["args"], model=self.model_source(model, method), data=str(data),
                        adapter_path=str(folder / "adapters"))
            # With an exact checkpoint the worker restores the weights itself (and needs the parent for DPO)
            if params.get("resume") and self._checkpoint_here(job_id) and \
                    not wache.has_state(str(folder / "adapters")):
                args["resume_adapter_file"] = str(folder / "adapters" / "adapters.safetensors")
            elif parent_adapter:
                args["resume_adapter_file"] = parent_adapter
            await self._free_gpu()
            progress = self._start_progress(job, prep)
            on_event = self._progress_handler(job_id, progress, prep["resume_from"], prep["iters"])
            if merged:
                trained = {}
            elif params.get("finish_only"):  # aus dem Zwischenstand fertigstellen – ohne weiteres Training (seit 0.64)
                trained = self._finish_from_checkpoint(job_id, folder / "adapters", prep, progress,
                                                       "Aus dem Zwischenstand fertiggestellt.", forced=False)
            else:
                try:
                    trained = await self._worker(job_id, "train", {"args": args, "extra": prep["extra"]}, on_event,
                                                 watch=True)
                except _Stalled as exc:
                    if exc.paused:
                        self.night.note_pause(job_id, str(exc))
                    if exc.kicked:  # „Ab Zwischenstand neu ansetzen“ von Hand
                        self._requeue(self.job(job_id), auto=str(exc), count=False)
                        return
                    if not exc.finish:  # hängt: ab dem letzten Zwischenstand weiter (bzw. von vorn, wenn es keinen gibt)
                        if self._auto_resume(job_id, str(exc)):
                            return
                        raise _Stalled(f"{exc} Ægis hat es schon {wache.AUTO_RESUMES}-mal neu angesetzt – bitte "
                                       "„Fortsetzen“ oder „Mit Zwischenstand fertigstellen“.") from exc
                    try:
                        trained = self._finish_from_checkpoint(job_id, folder / "adapters", prep, progress, str(exc))
                    except FinetuneError as empty:
                        self._set(job_id, status="abgebrochen", phase="", error=str(empty), finished_at=now())
                        return
            progress["eta"] = 0
            if trained.get("last_iteration") and trained.get("stopped_early"):
                progress["iteration"] = _absolute(trained, "last", prep["resume_from"])
            elif not trained.get("stopped_early"):
                progress["iteration"] = prep["iters"]
            self._set(job_id, progress=progress, phase="vergleich")
            result = self._base_result(prep, trained)
            if merged:
                self.merging.attach(result, job, merged)
            if "technik" not in result and isinstance(progress.get("technik"), dict):
                result["technik"] = progress["technik"]
            if trained.get("forced"):  # der Worker hing: Vergleich überspringen, gleich verschmelzen und bereitstellen
                result["compare_error"] = "übersprungen – das Training wurde aus dem Zwischenstand fertiggestellt."
            else:
                try:
                    out = await self._worker(job_id, "compare", {"model": args["model"],
                                                                 "adapter_path": args["adapter_path"],
                                                                 "prompts": prep["messages"], "max_tokens": 260,
                                                                 "tool_prompts": prep["tool_prompts"],
                                                                 "klicks": klicks.for_worker(prep["clicks"])},
                                             lambda e: None, timeout=3600)
                    out = checks.split(result, prep, out)  # fixed checks (tool benchmark) out of the lists first
                    self._evaluate(result, prep["prompts"], out.get("before", []), out.get("after", []))
                    self._evaluate_tools(result, prep["tool_cases"], out.get("tools_before"), out.get("tools_after"))
                    klicks.attach(result, prep["clicks"], out)
                except FinetuneError as exc:
                    result["compare_error"] = str(exc)
            mode = params.get("deploy") or catalog.deploy_mode(model, method)
            result["deploy_mode"] = mode
            if mode == "adapter":
                self._set(job_id, phase="export", result=result)
                exported = await self._worker(job_id, "export", {"adapter_path": args["adapter_path"],
                                                                 "out_path": str(folder / "peft"),
                                                                 "base_model": model.mlx_repo}, lambda e: None,
                                              timeout=600)
                result["adapter_mb"] = round(sum(f.stat().st_size for f in (folder / "peft").iterdir()) / 1024 ** 2, 1)
                result["targets"] = exported.get("targets", [])
            else:
                result["adapter_mb"] = round((folder / "adapters" / "adapters.safetensors").stat().st_size / 1024 ** 2, 1) \
                    if (folder / "adapters" / "adapters.safetensors").exists() else 0
            shutil.rmtree(data, ignore_errors=True)  # Beispiele nur so lange im Klartext wie nötig
            self._guard(job_id)
            if params.get("no_deploy"):  # Probelauf des Autopiloten: nur der Gewinner kommt später in Ollama
                result.update(deployed=False, deploy_skipped=True)
                self._set(job_id, result=result)
            else:
                self._set(job_id, phase="bereitstellen", result=result)
                try:
                    await self.deploy(None, job_id)
                except (FinetuneError, bridge.BridgeError) as exc:
                    result = self.job(job_id)["result"]
                    result.update(deployed=False, deploy_error=str(exc))
                    self._set(job_id, result=result)
            self._guard(job_id)
            self._set(job_id, status="fertig", phase="", finished_at=now())
            self._notify(job, True)
            if not params.get("autopilot"):  # there only the winner is judged, once it is chosen
                await self.judge.after_training(job_id)
        except _Lost:
            log.info("Feintuning %s: ein anderes Gerät hat dieses Training zuerst übernommen – hier beendet", job_id)
        except asyncio.CancelledError:
            self._set(job_id, status="abgebrochen", phase="", finished_at=now())
        except _Stalled as exc:  # hing mehrmals: unterbrochen lassen – Fortsetzen/Fertigstellen gehen weiter
            log.warning("Feintuning %s: %s", job_id, exc)
            self._set(job_id, status="unterbrochen", phase="", error=str(exc)[:500], finished_at=now())
            self._notify(job, False, str(exc))
        except Exception as exc:  # noqa: BLE001
            log.warning("Feintuning %s: %s", job_id, exc)
            if job_id in self._cancel or job_id in self._lost:
                if job_id in self._cancel:  # beim Abbrechen beendet – das ist kein Fehler
                    self._set(job_id, status="abgebrochen", phase="", finished_at=now())
            elif not self._retry_smaller(job_id, str(exc)):
                self._set(job_id, status="fehler", phase="", error=str(exc)[:500], finished_at=now())
                self._notify(job, False, str(exc))
        finally:
            shutil.rmtree(data, ignore_errors=True)
            self._cancel.discard(job_id)
            self._claims.pop(job_id, None)
            self._lost.discard(job_id)
            self._running = ""

    def _finish_from_checkpoint(self, job_id: str, folder: Path, prep: dict, progress: dict, note: str,
                                forced: bool = True) -> dict:
        """Der Worker ist beendet (hing nach „Beenden“) oder es soll nur fertiggestellt werden: bester bzw. letzter
        Zwischenstand wird das Ergebnis – danach wird ganz normal verschmolzen und bereitgestellt."""
        if not wache.has_checkpoint(str(folder)):
            raise FinetuneError("Es gibt noch keinen Zwischenstand zum Verschmelzen – das Training hatte noch keinen "
                                "abgelegt. Bitte fortsetzen oder neu starten.")
        used_best = wache.use_best(str(folder))
        best = progress.get("best") or [0, None]
        return {"stopped_early": True, "finished_by_user": True, "forced": forced, "note": note,
                "best_iteration": (int(best[0]) - prep["resume_from"]) if used_best and best[0] else 0,
                "best_abs": int(best[0] or 0) if used_best else 0, "last_abs": int(progress.get("checkpoint") or 0),
                "best_loss": best[1] if used_best else None,
                "last_iteration": max(0, int(progress.get("checkpoint") or 0) - prep["resume_from"])}

    @staticmethod
    def _base_result(prep: dict, trained: dict) -> dict:
        resume_from = prep["resume_from"]
        return {"examples": len(prep["rows"]), "train": len(prep["train"]), "valid": len(prep["valid"]),
                "stopped_early": bool(trained.get("stopped_early")), "method": prep["method"],
                "finished_by_user": bool(trained.get("finished_by_user")), "forced": bool(trained.get("forced")),
                "finished_at_iteration": _absolute(trained, "last", resume_from)
                if trained.get("finished_by_user") and trained.get("last_iteration") is not None else 0,
                "iters": prep["iters"], **({"finish_note": trained["note"]} if trained.get("note") else {}),
                "best_iteration": _absolute(trained, "best", resume_from),
                "best_loss": trained.get("best_loss"), "eval_on": prep["eval_on"],
                **({"data_version": prep["data_version"]} if prep.get("data_version") else {}),
                **({"technik": trained["technik"]} if isinstance(trained.get("technik"), dict) else {})}

    # --- Dasselbe Modell auf Mac und PC (seit 0.36.0) ---------------------------------------------------------------
    def _adapter_here(self, job_id: str) -> bool:
        try:
            folder = self.job_dir(job_id)
        except FinetuneError:
            return False
        return (folder / "adapters" / "adapters.safetensors").exists() or \
            (folder / "peft" / "adapter_model.safetensors").exists()

    def parent_ready(self, parent_id: str, device: str) -> bool:
        """Kann ``device`` auf dem Ergebnis von ``parent_id`` weitertrainieren? Auf demselben Gerät immer; LoRA wandert
        zwischen Mac und PC, wenn dieses Ægis den Adapter hat oder den PC erreicht, der ihn hat."""
        row = self.db.one("SELECT device, params, status FROM ft_jobs WHERE id = ?", (parent_id,))
        if not row:
            return False
        if row["device"] == device or device in self.aliases(row["device"]):
            return True
        if _loads(row["params"], {}).get("method", "lora") != "lora":
            return False  # DoRA und Voll-Training bleiben auf dem Rechner, der sie trainiert hat
        if self._adapter_here(parent_id):
            return True
        if self.is_remote(row["device"]):
            devices = self._remote_cache[1] if self._remote_cache else []
            dev = self._same(devices, row["device"])
            return bool(dev and dev["online"])
        return False

    async def portable_adapter(self, job: dict) -> Path:
        """Adapter eines fertigen LoRA-Trainings im PEFT-Format – von hier (MLX wird umgewandelt) oder vom KI-Rechner
        geholt, der es trainiert hat. Damit trainiert der andere Rechner weiter oder stellt dasselbe Modell bereit."""
        if job["params"].get("method", "lora") != "lora":
            raise AdapterElsewhere("Nur LoRA-Adapter lassen sich zwischen Mac und PC übertragen.")
        folder = self.job_dir(job["id"])
        peft = folder / "peft"
        mlx = folder / "adapters" / "adapters.safetensors"
        if mlx.exists() and (folder / "adapters" / "adapter_config.json").exists():
            portable = folder / "portable"
            target = portable / "adapter_model.safetensors"
            if not target.exists() or target.stat().st_mtime < mlx.stat().st_mtime:
                model = catalog.BY_KEY.get(job["base_key"])
                await asyncio.to_thread(adapterfmt.mlx_to_peft, folder / "adapters", portable,
                                        model.hf_repo if model else "")
            return portable
        if (peft / "adapter_model.safetensors").exists() and (peft / "adapter_config.json").exists():
            return peft
        if not self.is_remote(job["device"]):
            raise AdapterElsewhere("Der Adapter dieses Trainings liegt auf dem Rechner, der trainiert hat.")
        dev = self._same(await self.remote_devices(), job["device"])
        if not dev or not dev["online"]:
            raise AdapterElsewhere(f"{job.get('device_name') or 'Der KI-Rechner'} ist gerade nicht erreichbar.")
        try:
            data = await self._localai().client_for(dev["node"]).agent_call(
                "GET", f"/aegis/training/auftrag/{job['id']}/adapter", timeout=600)
        except Exception as exc:  # noqa: BLE001
            raise AdapterElsewhere(f"Adapter von {dev['name']} nicht abholbar: {exc}") from exc
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o700)
        try:
            await asyncio.to_thread(adapterfmt.unpack, data.get("files") or {}, peft)
        except (adapterfmt.AdapterError, ValueError) as exc:
            shutil.rmtree(peft, ignore_errors=True)
            raise FinetuneError(f"Der Adapter von {dev['name']} ist unbrauchbar: {exc}") from exc
        return peft

    @staticmethod
    def _copy_due(entry: dict | None) -> bool:
        if not entry:
            return True
        age = now() - float(entry.get("at") or 0)
        if entry.get("status") == "ok":
            return False
        if entry.get("status") == "laeuft":
            return age > 1800
        return age > 3600  # Fehler: stündlich neu versuchen

    def _note_copy(self, job_id: str, key: str, name: str, status: str | None, error: str = "") -> None:
        row = self.db.one("SELECT result FROM ft_jobs WHERE id = ?", (job_id,))
        if not row:
            return
        result = _loads(row["result"], {})
        copies = result.setdefault("copies", {})
        if status is None:
            copies.pop(key, None)
        else:
            copies[key] = {"name": str(name)[:80], "status": status, "at": now(), "error": str(error)[:300]}
        self.db.x("UPDATE ft_jobs SET result = ? WHERE id = ?", (safe_dumps(result), job_id))

    async def _spread_safely(self) -> None:
        try:
            await self._spread_models()
        except Exception:  # noqa: BLE001 – Verteilen darf nie das Training aufhalten
            log.exception("Feintuning: Modelle verteilen")

    async def _spread_models(self) -> None:
        """Fertige Modelle auf alle Rechner: vom Mac auf den PC (Auftrag „import“ an den KI-Rechner) und vom PC auf
        den Mac (Adapter abholen und in das Ollama des Macs legen). So kann man auf jedem Rechner jedes Modell nutzen,
        egal, wo es trainiert wurde. Abschaltbar mit der Einstellung ``finetune_spread``."""
        if self.core.get("finetune_spread") != "1":
            return
        if time.time() - self._last_spread < self.spread_every:
            return
        self._last_spread = time.time()
        # Nur das neueste Training je Modell – ein älteres Training desselben Exemplars würde das neue überschreiben
        jobs = [j for j in self._latest_trainings()[:40] if j["params"].get("method", "lora") != "full"]
        if not jobs:
            return
        # Der eigene (eingebaute) KI-Rechner ist dieses Gerät: dorthin holt „Trainings angleichen“ (sync_trainings),
        # das seit 0.61.0 auch Adapter über den Pi holt. Hier wird nur an andere KI-Rechner verteilt.
        devices = [d for d in await self.remote_devices() if d["online"] and not d["here"]]
        for job in jobs:
            copies = job["result"].get("copies") or {}
            wanted = job["model_name"].removesuffix(":latest")
            targets = []
            for dev in devices:
                same = self.aliases(dev["id"])
                if job["device"] in same or not self._copy_due(copies.get(dev["id"])):
                    continue  # dort trainiert – oder schon dort (unter welcher Kennung auch immer)
                if any(copies.get(k, {}).get("status") == "ok" for k in same if k != dev["id"]):
                    continue
                names = {str(n).removesuffix(":latest") for n in dev["node"].get("model_names") or []}
                # Ein Exemplar heißt überall gleich, auch untrainiert – dort zählt nur, ob DIESES Training ankam
                if wanted in names and not job["params"].get("exemplar"):
                    self._note_copy(job["id"], dev["id"], dev["name"], "ok")
                    continue
                if not dev["running"]:
                    targets.append(dev)
            if not targets:
                continue
            try:
                peft = await self.portable_adapter(job)
            except AdapterElsewhere:
                continue  # der Rechner, der trainiert hat, verteilt selbst
            except FinetuneError as exc:
                for dev in targets:
                    self._note_copy(job["id"], dev["id"], dev["name"], "fehler", str(exc))
                continue
            for dev in targets:
                await self._copy_to_rechner(job, dev, peft)

    async def _copy_to_rechner(self, job: dict, dev: dict, peft: Path) -> None:
        model = catalog.BY_KEY[job["base_key"]]
        method = job["params"].get("method", "lora")
        system = ""
        if job["dataset_id"]:
            try:
                system = self._job_system(job)
            except FinetuneError:
                pass
        spec = {"id": job["id"], "kind": "import", "name": job["name"], "driver": self.node_label(),
                "args": {"model": os.environ.get("AEGIS_FINETUNE_REMOTE_MODEL") or model.hf_repo,
                         "fine_tune_type": method},
                "files": await asyncio.to_thread(adapterfmt.pack, peft),
                "deploy": {"mode": job["result"].get("deploy_mode") or catalog.deploy_mode(model, method),
                           "model_name": job["model_name"], "base": model.ollama, "system": system,
                           "parameters": {"temperature": 0.3}, **modelfile.deploy_fields(model, job["params"])},
                "sample": await asyncio.to_thread(self._sample, job)}
        self._note_copy(job["id"], dev["id"], dev["name"], "laeuft")
        client = self._localai().client_for(dev["node"])
        try:
            state = await client.agent_call("POST", "/aegis/training/auftrag", spec, timeout=300)
            deadline = time.time() + 7200
            while state.get("status") == "laeuft" and time.time() < deadline:
                await asyncio.sleep(self.remote_poll)
                state = await client.agent_call("GET", f"/aegis/training/auftrag/{job['id']}?seit=999999999",
                                                timeout=20)
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "status", 0) == 409 and "trainiert gerade" in str(exc):
                self._note_copy(job["id"], dev["id"], dev["name"], None)  # PC beschäftigt: beim nächsten Mal
                return
            self._note_copy(job["id"], dev["id"], dev["name"], "fehler", str(exc))
            return
        remote = state.get("result") or {}
        if state.get("status") == "fertig" and remote.get("deployed", True):
            self._note_copy(job["id"], dev["id"], dev["name"], "ok")
            log.info("Feintuning: %s auch auf %s bereitgestellt", job["model_name"], dev["name"])
            self._localai().forget_nodes()
        else:
            self._note_copy(job["id"], dev["id"], dev["name"], "fehler",
                            state.get("error") or remote.get("deploy_error") or state.get("status", ""))

    async def _copy_here(self, job: dict, peft: Path) -> None:
        me = self.node()
        self._note_copy(job["id"], me, self.node_label(), "laeuft")
        try:
            model = catalog.BY_KEY[job["base_key"]]
            mode = job["result"].get("deploy_mode") or catalog.deploy_mode(model, job["params"].get("method", "lora"))
            folder = self.job_dir(job["id"])
            if mode == "fused" and not (folder / "adapters" / "adapters.safetensors").exists():
                await asyncio.to_thread(adapterfmt.peft_to_mlx, peft, folder / "adapters")
            await self._install_here(job, record=False)
        except Exception as exc:  # noqa: BLE001
            self._note_copy(job["id"], me, self.node_label(), "fehler", str(exc))
            return
        self._note_copy(job["id"], me, self.node_label(), "ok")
        log.info("Feintuning: %s auch auf diesem Rechner bereitgestellt", job["model_name"])
        local = self._localai()
        if local is not None:
            local.forget_nodes()

    # --- Trainings angleichen: jedes Gerät holt sich das neueste Training jedes Modells (2026-12-01) -------
    # „Es muss gewährleistet sein, dass auch die Trainingsdaten, während beide Geräte aktiv sind, übernommen werden. Das
    # kann gut und gerne im Hintergrund laufen, ohne dass der Nutzer etwas davon mitbekommt.“
    #
    # Seit 0.60.0 trainiert jedes Exemplar für sich, und das Ergebnis ersetzt das Exemplar in Ollama – aber nur auf dem
    # Rechner, der trainiert hat. Auf Mac und PC hieß „Vera“ danach dasselbe, war aber verschieden. Jetzt merkt sich jedes
    # Gerät (nur für sich, Einstellung ``ft_installed``), welches Training in seinen Modellen steckt, und holt das
    # neueste nach: den Adapter von dort, wo trainiert wurde – direkt oder über den Pi –, dann in das eigene Ollama
    # (verschmolzen über den eingebauten KI-Rechner, wenn dieses Ægis selbst nicht verschmelzen kann).
    def installed_map(self) -> dict[str, str]:
        data = _loads(self.core.get("ft_installed"), {})
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _note_installed(self, model_name: str, job_id: str) -> None:
        data = self.installed_map()
        if data.get(model_name) == job_id:
            return
        data[model_name] = job_id
        self.core.set("ft_installed", safe_dumps(data))

    def _latest_trainings(self) -> list[dict]:
        """Je Modellkennung das neueste fertige, bereitgestellte Training (ältere Trainings desselben Exemplars sind
        überholt und reisen nicht mehr)."""
        rows = self.db.q("SELECT * FROM ft_jobs WHERE status = 'fertig' AND model_name != '' ORDER BY finished_at DESC")
        out, seen = [], set()
        for row in rows:
            name = row["model_name"].removesuffix(":latest")
            if name in seen:
                continue
            job = self._job_out(row)
            if not job["result"].get("deployed"):  # seit 0.68.0 auch ohne Katalogeintrag: reist als fertiges Modell
                continue
            seen.add(name)
            out.append(job)
        return out

    def training_status(self) -> list[dict]:
        """Für Lokale KI, Chat und Telegram: Steckt das neueste Training jedes Modells auch auf diesem Gerät?"""
        me = self.node()
        mine = self.aliases(me) | {me}
        installed = self.installed_map()
        out = []
        for job in self._latest_trainings():
            name = job["model_name"]
            here = job["device"] in mine or installed.get(name) == job["id"] or \
                any(job["result"].get("copies", {}).get(k, {}).get("status") == "ok" for k in mine)
            state = self._sync_state.get(job["id"]) or {}
            shared = self._share_state.get(job["id"]) or {}
            out.append({"model": name, "job": job["id"], "name": job["name"], "dataset": job.get("dataset_name", ""),
                        "trained_on": job.get("device_name") or job["device"], "here": bool(here),
                        "status": "da" if here else state.get("status", "wartet"), "error": state.get("error", ""),
                        "progress": state.get("progress") if not here else None, "via": state.get("via", ""),
                        "on_pi": job["id"] in self._pi_seen, "upload": shared.get("status", ""),
                        "upload_progress": shared.get("progress"), "upload_error": shared.get("error", ""),
                        "method": job["params"].get("method", "lora"), "portable": True})
        return out

    async def _sync_trainings_safely(self) -> None:
        try:
            await self.sync_trainings()
        except Exception:  # noqa: BLE001 – darf nie ein Training aufhalten
            log.exception("Feintuning: Trainings angleichen")

    async def sync_trainings(self, force: bool = False, only: str = "") -> list[dict]:
        """Holt fehlende Trainings auf dieses Gerät (eins nach dem anderen, im Hintergrund). ``only``: nur dieses
        Modell, auch wenn es hier noch fehlt und „Modelle angleichen“ nur anbietet (Knopf „Holen“).

        Seit 0.68.0 zuerst als Trainingspaket vom Pi (das trainierende Gerät muss dafür nicht an sein), sonst direkt
        vom Gerät, das trainiert hat. Jede Trainingsart reist: LoRA als Adapter, DoRA/Voll/verschmolzen als fertiges
        Modell. Ein laufendes Training hier hält das Übernehmen nicht mehr auf."""
        if self.core.get("finetune_spread") != "1" and not force:
            return []
        if not force and time.time() - self._last_sync < self.spread_every:
            return []
        self._last_sync = time.time()
        local = self._localai()
        try:
            tags = await asyncio.wait_for(_maybe(bridge.ollama(self.core).tags()), timeout=15)
        except Exception:  # noqa: BLE001 – ohne eigenes Ollama gibt es hier nichts zu übernehmen
            return []
        names = {str(m.get("name") or "").removesuffix(":latest") for m in tags or []}
        from ..localai import angleich

        mirror = angleich.mode(self.core)
        me = self.node()
        mine = self.aliases(me) | {me}
        installed = self.installed_map()
        on_pi: dict[str, dict] | None = None
        done = []
        for job in self._latest_trainings():
            name = job["model_name"]
            if only and name.removesuffix(":latest") != only.removesuffix(":latest"):
                continue
            if job["device"] in mine:  # hier trainiert: steckt hier drin
                if installed.get(name) != job["id"] and name.removesuffix(":latest") in names:
                    self._note_installed(name, job["id"])
                continue
            if installed.get(name) == job["id"]:
                continue
            copies = job["result"].get("copies") or {}
            if any(copies.get(k, {}).get("status") == "ok" for k in mine):  # schon früher hierher verteilt
                self._note_installed(name, job["id"])
                continue
            present = name.removesuffix(":latest") in names
            if not present and mirror != "auto" and not only:
                continue  # neues trainiertes Modell: nur mit „Modelle angleichen: auto“ von selbst
            if name in angleich.removed(self.core) and not only:
                continue
            state = self._sync_state.get(job["id"]) or {}
            if state.get("status") == "fehler" and time.time() - state.get("at", 0) < 3600 and not only:
                self._tell_stuck(job, state)
                continue
            if state.get("status") == "wartet" and time.time() - state.get("at", 0) < 120 and not only:
                continue  # Basismodell wird gerade geladen
            if on_pi is None:
                on_pi = await self._pi_pakete()
            self._sync_state[job["id"]] = {"status": "laeuft", "at": time.time(), "error": "", "progress": 0,
                                           "first": state.get("first") or time.time(), "told": state.get("told")}
            self._note_copy(job["id"], me, self.node_label(), "laeuft")
            try:
                via = await self._take_training(job, on_pi.get(job["id"]))
            except FinetuneError as exc:
                model = catalog.BY_KEY.get(job["base_key"])
                if "fehlt in Ollama" not in str(exc) or model is None:
                    self._sync_failed(job, me, exc)
                    continue
                # Der Adapter braucht das Basismodell im eigenen Ollama – erst holen, dann noch einmal
                if mirror != "aus" and local is not None:
                    try:
                        await local.start_download("hier", model.ollama)
                    except Exception as err:  # noqa: BLE001
                        log.info("Trainings angleichen: Basismodell %s nicht geladen: %s", model.ollama, err)
                self._sync_state[job["id"]] = {**self._sync_state[job["id"]], "status": "wartet", "at": time.time(),
                                               "error": f"Wartet auf das Basismodell {model.ollama}."}
                self._note_copy(job["id"], me, self.node_label(), None)
                continue
            except Exception as exc:  # noqa: BLE001 – stündlich neu versuchen
                self._sync_failed(job, me, exc)
                continue
            self._note_installed(name, job["id"])
            self._note_copy(job["id"], me, self.node_label(), "ok")  # „Auch auf …“ in der Oberfläche
            self._sync_state[job["id"]] = {"status": "da", "at": time.time(), "error": "", "via": via}
            if local is not None:
                local.forget_nodes()
            done.append({"model": name, "job": job["id"], "via": via})
            log.info("Trainings angleichen: %s (%s) auf %s übernommen (%s)", name, job["id"], self.node_label(), via)
            if job.get("created_by"):
                where = "über den Pi" if via == "pi" else f"von {job.get('device_name') or 'dem Gerät, das trainiert hat'}"
                self.core.notify(job["created_by"], f"„{job['name']}“ ist jetzt auch auf {self.node_label()} auf dem "
                                 f"neuesten Stand ({name}, {where}).", f"#/feintuning/training/{job['id']}")
            break  # eins nach dem anderen
        return done

    def _sync_failed(self, job: dict, me: str, exc: Exception) -> None:
        state = self._sync_state.get(job["id"]) or {}
        self._sync_state[job["id"]] = {**state, "status": "fehler", "at": time.time(), "error": str(exc)[:300]}
        self._note_copy(job["id"], me, self.node_label(), "fehler", str(exc))
        log.info("Trainings angleichen: %s nicht übernommen: %s", job["model_name"], exc)
        self._tell_stuck(job, self._sync_state[job["id"]])

    def _tell_stuck(self, job: dict, state: dict) -> None:
        """Hängt ein Training seit Stunden fest, erfährt es der Nutzer einmal (Glocke, Mitteilung, Telegram) – statt
        dass das Modell stillschweigend veraltet bleibt."""
        if state.get("told") or not job.get("created_by") or time.time() - (state.get("first") or time.time()) < STUCK_TELL:
            return
        state["told"] = True
        self.core.notify(job["created_by"], f"„{job['name']}“ kommt nicht auf {self.node_label()}: "
                         f"{state.get('error') or 'unbekannter Fehler'} – Ægis versucht es stündlich weiter.",
                         f"#/feintuning/training/{job['id']}")

    async def _pi_pakete(self) -> dict[str, dict]:
        """Trainingspakete, die auf dem Pi bereitliegen (leer ohne Pi oder mit älterem Pi)."""
        if not self.core.sync.is_client():
            return {}
        try:
            state = await asyncio.to_thread(paket.pi_listing, self.core)
        except Exception as exc:  # noqa: BLE001 – Pi aus oder älter: dann eben direkt
            log.debug("Trainingspakete: Pi nicht abfragbar: %s", exc)
            return {}
        out = {str(p["job"]): p for p in state.get("pakete") or [] if isinstance(p, dict) and p.get("job")}
        self._pi_seen = set(out)
        return out

    def _progress(self, job_id: str, states: dict):
        def report(done: int, total: int) -> None:
            entry = states.get(job_id)
            if entry is not None and total:
                entry["progress"] = min(100, round(100 * done / total))
        return report

    async def _take_training(self, job: dict, manifest: dict | None = None) -> str:
        """Ein woanders trainiertes Modell hier bereitstellen. Gibt zurück, woher es kam: ``pi`` (Trainingspaket) oder
        ``geraet`` (direkt vom Gerät, das trainiert hat)."""
        folder = self.job_dir(job["id"]) / "paket"
        if manifest:
            got = await asyncio.to_thread(paket.download, self.core, manifest, folder,
                                          self._progress(job["id"], self._sync_state))
            await self._install_package(job, manifest, got)
            return "pi"
        model = catalog.BY_KEY.get(job["base_key"])
        method = job["params"].get("method", "lora")
        mode = job["result"].get("deploy_mode") or (catalog.deploy_mode(model, method) if model else "fused")
        if method == "lora" and mode == "adapter" and model:
            try:
                await self.portable_adapter(job)
            except AdapterElsewhere:
                await self._adapter_via_pi(job)
            await self._install_here(job, record=False)
            return "geraet"
        manifest, got = await self._relay_package(job)
        await self._install_package(job, manifest, got)
        return "geraet"

    async def _install_package(self, job: dict, manifest: dict, folder: Path) -> None:
        """Ein Trainingspaket in das eigene Ollama legen."""
        paket.check_manifest(manifest)
        if manifest["job"] != job["id"]:
            raise FinetuneError("Das Paket gehört zu einem anderen Training.")
        if manifest["art"] == "adapter":
            peft = self.job_dir(job["id"]) / "peft"
            peft.mkdir(parents=True, exist_ok=True)
            for name in paket.ADAPTER_FILES:
                shutil.copyfile(folder / name, peft / name)
            await self._install_here({**job, "result": {**job["result"], "deploy_mode": "adapter"}}, record=False)
            shutil.rmtree(folder, ignore_errors=True)
            return
        weights, adapters = folder / "gewichte", folder / "adapter"
        weights.mkdir(exist_ok=True)
        for name in manifest["files"]:
            source = folder / name
            target = (adapters if name.startswith("adapter-") else weights) / name
            target.parent.mkdir(exist_ok=True)
            if source.exists():
                source.replace(target)
            elif not target.exists():
                raise FinetuneError(f"Im Paket fehlt {name}.")
        client = bridge.ollama(self.core)
        try:
            await _maybe(client.create_model(job["model_name"], model_dir=str(weights),
                                             adapter_path=str(adapters) if adapters.is_dir() else None,
                                             system=str(manifest.get("system") or ""),
                                             parameters=manifest.get("parameters") or None,
                                             template=str(manifest.get("template") or ""),
                                             **{k: str(manifest[k]) for k in ("renderer", "parser") if manifest.get(k)}))
        except Exception as exc:  # noqa: BLE001
            raise FinetuneError(f"Ollama hat das Modell nicht angenommen: {str(exc)[:240]}") from exc
        shutil.rmtree(folder, ignore_errors=True)  # Ollama hat jetzt eine eigene Kopie

    # --- Trainingspaket bauen und auf den Pi legen (auf dem Gerät, das trainiert hat) --------------------------
    async def package(self, job: dict) -> tuple[dict, dict[str, Path]]:
        """Manifest und Dateien des Trainingspakets: LoRA im Adapter-Modus als Adapter, alles andere als fertiges
        Modell aus dem eigenen Ollama (Modelldatei, Vorlage, Systemanweisung, Parameter)."""
        cached = self._paket_cache.get(job["id"])
        if cached and all(Path(p).exists() for p in cached[1].values()):
            return cached
        model = catalog.BY_KEY.get(job["base_key"])
        method = job["params"].get("method", "lora")
        mode = job["result"].get("deploy_mode") or ""
        system = ""
        if job.get("dataset_id"):
            try:
                system = self._job_system(job)
            except FinetuneError:
                pass
        manifest: dict[str, Any] = {
            "v": paket.VERSION, "job": job["id"], "model_name": job["model_name"], "name": job["name"],
            "base_key": job["base_key"], "base_ollama": model.ollama if model else "", "method": method,
            "deploy_mode": mode, "finished_at": float(job.get("finished_at") or 0),
            "trained_on": job.get("device_name") or self.node_label(), "system": system, "template": "",
            "parameters": {}}
        files: dict[str, Path] = {}
        if method == "lora" and mode == "adapter" and model:
            try:
                peft = await self.portable_adapter(job)
                if all((peft / n).exists() for n in paket.ADAPTER_FILES):
                    files = {n: peft / n for n in paket.ADAPTER_FILES}
                    manifest["art"] = "adapter"
            except AdapterElsewhere:
                pass
        if not files:
            try:
                show = await _maybe(bridge.ollama(self.core).show(job["model_name"]))
            except Exception as exc:  # noqa: BLE001
                raise AdapterElsewhere(f"Das fertige Modell {job['model_name']} liegt nicht im Ollama dieses "
                                       f"Rechners ({str(exc)[:120]}).") from exc
            parsed = paket.parse_modelfile(str(show.get("modelfile") or ""))
            paths = [Path(p) for p in parsed["from"]]
            if not paths or not all(p.is_file() for p in paths):
                raise AdapterElsewhere(f"Die Modelldatei von {job['model_name']} ist auf diesem Rechner nicht lesbar.")
            files["model.gguf"] = paths[0]
            for i, extra in enumerate(paths[1:]):
                files[f"projector-{i}.gguf"] = extra
            for i, adapter in enumerate(parsed["adapters"]):
                if Path(adapter).is_file():
                    files[f"adapter-{i}.gguf"] = Path(adapter)
            manifest.update(gguf.chat_setup(show))
            manifest.update(art="modell", template=str(show.get("template") or ""),
                            parameters=paket.parse_parameters(str(show.get("parameters") or "")),
                            system=str(show.get("system") or parsed["system"] or system))
        infos = {}
        for name, path in files.items():
            digest = paket.blob_digest(path) or await asyncio.to_thread(paket.sha256_file, path)
            infos[name] = {"size": path.stat().st_size, "sha256": digest}
        manifest["files"] = infos
        try:
            paket.check_manifest(manifest)
        except paket.PaketError as exc:
            raise FinetuneError(str(exc)) from exc
        self._paket_cache[job["id"]] = (manifest, files)
        return manifest, files

    async def _share_trainings_safely(self) -> None:
        try:
            await self.share_trainings()
        except Exception:  # noqa: BLE001 – darf nie ein Training aufhalten
            log.exception("Feintuning: Trainingspakete ablegen")

    async def share_trainings(self, force: bool = False) -> list[str]:
        """Das neueste Training jedes Modells, das hier steckt, als Paket auf den Pi legen – damit jedes andere Gerät
        es holen kann, auch wenn dieses längst aus ist. Eins nach dem anderen, fortsetzbar."""
        if (self.core.get("finetune_spread") != "1" and not force) or not self.core.sync.is_client():
            return []
        if not force and (time.time() - self._last_share < self.share_every or time.time() < self._pi_full_until):
            return []
        self._last_share = time.time()
        try:
            state = await asyncio.to_thread(paket.pi_listing, self.core)
        except Exception as exc:  # noqa: BLE001 – Pi aus oder älter
            log.debug("Trainingspakete: Pi nicht abfragbar: %s", exc)
            return []
        on_pi = {str(p.get("job")) for p in state.get("pakete") or [] if isinstance(p, dict)}
        self._pi_seen = on_pi
        busy = {j for j, t in (state.get("teile") or {}).items() if isinstance(t, dict) and t.get("aktiv")}
        me = self.node()
        mine = self.aliases(me) | {me}
        installed = self.installed_map()
        shared = []
        for job in self._latest_trainings():
            if job["id"] in on_pi or (job["id"] in busy and job["id"] not in self._share_state):
                continue
            if not (job["device"] in mine or installed.get(job["model_name"]) == job["id"]):
                continue
            current = self._share_state.get(job["id"]) or {}
            if current.get("status") == "fehler" and time.time() - current.get("at", 0) < 3600 and not force:
                continue
            self._share_state[job["id"]] = {"status": "laeuft", "at": time.time(), "progress": 0, "error": ""}
            try:
                manifest, files = await self.package(job)
                await asyncio.to_thread(paket.upload, self.core, manifest, files,
                                        self._progress(job["id"], self._share_state))
            except Exception as exc:  # noqa: BLE001 – später noch einmal
                if isinstance(exc, paket.PaketError) and exc.status == 507:
                    self._pi_full_until = time.time() + 6 * 3600  # Pi voll: der direkte Weg bleibt
                self._share_state[job["id"]] = {"status": "fehler", "at": time.time(), "error": str(exc)[:300]}
                log.info("Trainingspaket %s nicht auf den Pi gelegt: %s", job["model_name"], exc)
                continue
            self._share_state[job["id"]] = {"status": "ok", "at": time.time(), "error": ""}
            self._pi_seen.add(job["id"])
            shared.append(job["id"])
            log.info("Trainingspaket %s (%s) liegt jetzt auf dem Pi", job["model_name"], job["id"])
            break
        return shared

    # --- Direkt vom Gerät, das trainiert hat (der Pi reicht nur weiter) -----------------------------------------
    def _relay_device_for(self, job: dict) -> str:
        """Welches Gerät am Pi hat den Adapter? Das, auf dem trainiert wurde – oder die Ægis-App auf dem PC, deren
        eingebauter KI-Rechner trainiert hat."""
        local = self._localai()
        worker = getattr(local, "worker", None)
        if worker is None or not self.core.sync.is_client():
            return ""
        names = self.aliases(job["device"]) | {job["device"]}
        agents = set()
        for row in self.db.q("SELECT hardware FROM ft_devices WHERE id IN (%s)" % ",".join("?" * len(names)),
                             tuple(names)):
            hw = _loads(row["hardware"], {})
            if isinstance(hw, dict) and hw.get("agent_id"):
                agents.add(str(hw["agent_id"]))
        for item in worker.verbund:
            if item.get("node") in names or (item.get("agent_id") and item["agent_id"] in agents):
                return str(item["device_id"])
        return ""

    def _unreachable(self, job: dict) -> AdapterElsewhere:
        return AdapterElsewhere(f"{job.get('device_name') or 'Das Gerät, das trainiert hat,'} ist gerade nicht "
                                "erreichbar, und auf dem Pi liegt noch kein Paket davon.")

    async def _adapter_via_pi(self, job: dict) -> Path:
        """Den Adapter über den Pi vom Gerät holen, das trainiert hat – in Stücken, damit auch große Adapter reisen."""
        import base64

        device_id = self._relay_device_for(job)
        if not device_id:
            raise self._unreachable(job)
        worker = self._localai().worker
        listing = await worker.relay(device_id, {"kind": "ft_adapter", "job": job["id"]}, timeout=900)
        files = listing.get("files") if isinstance(listing, dict) else None
        if not isinstance(files, dict) or not files:
            raise FinetuneError("Das andere Gerät hat keinen Adapter geschickt.")
        target = self.job_dir(job["id"]) / "peft"
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target.parent, 0o700)
        for name, size in files.items():
            if name not in ("adapter_model.safetensors", "adapter_config.json") or not isinstance(size, int) or \
                    size < 0 or size > ADAPTER_MAX_BYTES:
                raise FinetuneError(f"Unerwartete Datei im Adapter: {name}")
            part = target / (name + ".teil")
            with open(part, "wb") as out:
                offset = 0
                while offset < size:
                    piece = await worker.relay(device_id, {"kind": "ft_adapter", "job": job["id"], "file": name,
                                                           "offset": offset}, timeout=600)
                    data = base64.b64decode((piece or {}).get("data") or "")
                    if not data:
                        raise FinetuneError("Die Übertragung des Adapters ist abgebrochen.")
                    out.write(data)
                    offset += len(data)
            part.replace(target / name)
        return target

    async def _relay_package(self, job: dict) -> tuple[dict, Path]:
        """Das ganze Trainingspaket (auch ein fertiges DoRA-/Voll-Modell) stückweise vom Gerät holen, das trainiert
        hat – wenn es (noch) nicht auf dem Pi liegt. Setzt nach einem Abbruch fort."""
        import base64

        device_id = self._relay_device_for(job)
        if not device_id:
            raise self._unreachable(job)
        worker = self._localai().worker
        listing = await worker.relay(device_id, {"kind": "ft_adapter", "job": job["id"], "paket": "1"}, timeout=900)
        manifest = listing.get("manifest") if isinstance(listing, dict) else None
        if not isinstance(manifest, dict):
            raise AdapterElsewhere(f"{job.get('device_name') or 'Das andere Gerät'} läuft mit einer älteren "
                                   "Ægis-Version und gibt nur LoRA-Adapter ab – bitte dort aktualisieren.")
        try:
            paket.check_manifest(manifest)
        except paket.PaketError as exc:
            raise FinetuneError(str(exc)) from exc
        if manifest["job"] != job["id"]:
            raise FinetuneError("Das andere Gerät hat ein falsches Paket geschickt.")
        folder = self.job_dir(job["id"]) / "paket"
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder.parent, 0o700)
        total, done = paket.total_bytes(manifest), 0
        for name, info in manifest["files"].items():
            final = folder / name
            if final.exists() and final.stat().st_size == info["size"]:
                done += info["size"]
                continue
            part = folder / (name + ".teil")
            offset = part.stat().st_size if part.exists() else 0
            if offset > info["size"]:
                part.unlink()
                offset = 0
            done += offset
            with open(part, "ab") as out:
                while offset < info["size"]:
                    piece = await worker.relay(device_id, {"kind": "ft_adapter", "job": job["id"], "file": name,
                                                           "offset": offset, "paket": "1"}, timeout=600)
                    data = base64.b64decode((piece or {}).get("data") or "")
                    if not data:
                        raise FinetuneError("Die Übertragung des Modells ist abgebrochen.")
                    out.write(data)
                    offset += len(data)
                    done += len(data)
                    self._progress(job["id"], self._sync_state)(done, total)
            if await asyncio.to_thread(paket.sha256_file, part) != info["sha256"]:
                part.unlink(missing_ok=True)
                raise FinetuneError(f"{name} kam beschädigt an – Ægis holt es noch einmal.")
            part.replace(final)
        return manifest, folder

    async def adapter_piece(self, job_id: str, file: str = "", offset: int = 0, whole: bool = False) -> dict:
        """Gegenstück zu :meth:`_adapter_via_pi` und :meth:`_relay_package` – auf dem Gerät, das trainiert hat
        (Auftrag „ft_adapter“; ``whole``: das ganze Trainingspaket statt nur des LoRA-Adapters)."""
        import base64

        job = self.job(job_id)
        if whole:
            manifest, files = await self.package(job)
            if not file:
                return {"manifest": manifest, "files": {n: manifest["files"][n]["size"] for n in files}}
            if file not in files:
                raise FinetuneError("Unbekannte Datei.")
            with open(files[file], "rb") as handle:
                handle.seek(max(0, int(offset)))
                data = handle.read(ADAPTER_CHUNK)
            return {"data": base64.b64encode(data).decode(), "size": manifest["files"][file]["size"]}
        peft = await self.portable_adapter(job)
        names = ("adapter_model.safetensors", "adapter_config.json")
        if not file:
            return {"files": {n: (peft / n).stat().st_size for n in names if (peft / n).exists()}}
        if file not in names:
            raise FinetuneError("Unbekannte Datei.")
        with open(peft / file, "rb") as handle:
            handle.seek(max(0, int(offset)))
            data = handle.read(ADAPTER_CHUNK)
        return {"data": base64.b64encode(data).decode(), "size": (peft / file).stat().st_size}

    # --- Ausführen auf dem Ægis KI-Rechner (PC mit NVIDIA) ---------------------------------------------------------
    def _reconnect(self, devices: list[dict]) -> None:
        """A PC that was away for a long time (switched off, power cut, network) is back: follow its training again. If it
        kept running, the curve and the result arrive; if not, it continues from the last checkpoint."""
        online = {d["id"] for d in devices if d["online"]}
        for row in self.db.q("SELECT id, device, params, progress FROM ft_jobs WHERE status = 'unterbrochen' AND "
                             "device LIKE 'rechner:%'"):
            progress = _loads(row["progress"], {})
            if not progress.get("offline") or row["device"] not in online or self._stop_requested(row["id"]) or \
                    _loads(row["params"], {}).get("driver") != self.node():
                continue
            progress.pop("offline")
            log.info("Feintuning %s: der KI-Rechner ist wieder da – weiter", row["id"])
            self._set(row["id"], status="laeuft", error="", finished_at=None, progress=progress)

    async def _dispatch_remote(self) -> None:
        """Freie KI-Rechner bekommen wartende Trainings – gleichzeitig zum Training auf dem Mac. Läuft auf jedem
        Ægis, das den PC erreicht (Mac, Pi, Windows-App). Übernehmen zwei davon denselben Auftrag, bevor der Abgleich
        es ihnen zeigt, gilt die frühere Übernahme (:meth:`_check_claim`). Wer einen Auftrag gestartet hat, verfolgt
        ihn (auch nach einem Neustart weiter)."""
        if time.time() - self._last_remote < 8:
            return
        self._last_remote = time.time()
        devices = await self.remote_devices()
        if not devices:
            return
        by_id = {d["id"]: d for d in devices}
        me = self.node()
        self._reconnect(devices)
        for row in self.db.q("SELECT * FROM ft_jobs WHERE status = 'laeuft' AND device LIKE 'rechner:%'"):
            params = _loads(row["params"], {})
            if row["id"] not in self._remote and params.get("driver") == me and row["device"] in by_id:
                claim = params.get("claim") if isinstance(params.get("claim"), dict) else {}
                if claim.get("by") not in (None, me):
                    continue  # ein anderes Ægis hat den Auftrag übernommen und verfolgt ihn
                if self._stop_requested(row["id"]):
                    await self._cancel_remote(row["id"], row["device"], by_id[row["device"]])
                    continue
                if claim:
                    self._claims[row["id"]] = claim
                self._remote[row["id"]] = row["device"]
                asyncio.get_running_loop().create_task(self._run_remote(row["id"], by_id[row["device"]], attach=True))
        for dev in devices:
            if dev["running"] and dev["online"]:  # dort abgebrochen oder gelöscht, der PC trainiert aber noch?
                row = self.db.one("SELECT status FROM ft_jobs WHERE id = ?", (dev["running"],))
                # unbekannte Aufträge: evtl. vom Pi, noch nicht abgeglichen
                if row and (row["status"] == "abgebrochen" or self._stop_requested(dev["running"])):
                    await self._cancel_remote(dev["running"], dev["id"], dev)
            if dev["online"] and dev["can_train"] and not dev["tools_ready"] and not dev["running"]:
                await self._auto_tools_for(dev)
            if not (dev["online"] and dev["can_train"] and dev["tools_ready"]) or dev["running"] \
                    or dev["id"] in self._remote.values():
                continue
            row = self._next_job(dev["id"])
            if not row:
                continue
            if self._claim(row, dev["id"]):
                self._remote[row["id"]] = dev["id"]
                asyncio.get_running_loop().create_task(self._run_remote(row["id"], dev))

    async def _auto_tools_for(self, dev: dict) -> None:
        """Wartet ein Training auf diesen PC, richtet Ægis dort die Trainingswerkzeuge selbst ein – niemand muss
        vorher etwas installieren oder „Einrichten“ drücken. Nach einem Fehler erst nach 30 Minuten wieder."""
        if dev["tools_state"] == "laeuft" or time.time() - self._auto_tools.get(dev["id"], 0) < 1800:
            return
        if not self._next_job(dev["id"]):
            return
        self._auto_tools[dev["id"]] = time.time()
        try:
            await self._localai().client_for(dev["node"]).agent_call("POST", "/aegis/training/werkzeuge", {},
                                                                     timeout=30)
            self._remote_cache = None
            log.info("Feintuning: richte Trainingswerkzeuge auf %s ein (Training wartet)", dev["name"])
        except Exception as exc:  # noqa: BLE001
            log.warning("Feintuning: Werkzeuge auf %s ließen sich nicht einrichten: %s", dev["name"], exc)

    async def _run_remote(self, job_id: str, dev: dict, attach: bool = False) -> None:
        job = self.job(job_id)
        service = self._localai()
        try:
            client = service.client_for(dev["node"])
            prep = self._prepare(job, look=attach)
            model, params, method = prep["model"], prep["params"], prep["method"]
            hw = dev.get("hardware") or {}
            if not model.hf_repo:
                raise FinetuneError(f"{model.label} lässt sich auf dem KI-Rechner nicht trainieren.")
            args = dict(prep["args"], model=os.environ.get("AEGIS_FINETUNE_REMOTE_MODEL") or model.hf_repo)
            args.pop("data", None)
            args.pop("adapter_path", None)
            if prep["extra"]["bilder"] and not dev.get("pictures"):
                raise FinetuneError(f"{dev['name']} hat noch eine ältere Fassung, die nicht mit Bildern trainieren kann. Bitte "
                                    "dort zuerst Ægis aktualisieren (Einstellungen → Updates).")
            if prep["extra"].get("vorwissen") and not dev.get("reads"):
                raise FinetuneError(f"{dev['name']} hat noch eine ältere Fassung, die keine Wissensdatenbanken lesen kann. Bitte dort "
                                    "zuerst Ægis aktualisieren (Einstellungen → Updates).")
            objective = prep["extra"].get("objective") or "sft"
            if objective not in ("sft", *dev.get("objectives", ["dpo"])):
                raise FinetuneError(f"{dev['name']} hat noch eine ältere Fassung, die {OBJECTIVE_NAMES[objective]} nicht kennt. Bitte "
                                    "dort zuerst Ægis aktualisieren (Einstellungen → Updates).")
            extra = dict(prep["extra"], quantize=catalog.cuda_quantize(model, hw, method))
            system = prep["current"]["system_prompt"]
            spec = {"id": job_id, "name": job["name"], "driver": self.node_label(), "args": args, "extra": extra,
                    # Werkzeug-Abläufe mit ihren Werkzeugen (KI-Rechner ab 0.44.0), sonst wie bisher nur der Verlauf
                    "data": {**{k: [c if c.get("tools") or c.get("bild") else c["messages"] for c in v]
                                for k, v in prep["chats"].items()}, **prep["pairs"]},
                    "compare": {"prompts": prep["messages"], "max_tokens": 260, "tool_prompts": prep["tool_prompts"],
                                "klicks": klicks.for_worker(prep["clicks"])},
                    "deploy": {"mode": params.get("deploy") or catalog.deploy_mode(model, method),
                               "model_name": "" if params.get("no_deploy") else job["model_name"],
                               "base": model.ollama, "system": system,
                               "parameters": {"temperature": 0.3}, **modelfile.deploy_fields(model, params)}}
            if spec["deploy"]["model_name"]:
                spec["sample"] = await asyncio.to_thread(self._sample, job)
            if params.get("parent_id"):
                parent = self.job(params["parent_id"])
                if parent["device"] == dev["id"]:
                    spec["resume_job"] = parent["id"]
                elif not attach:  # Vorgänger vom Mac (oder einem anderen PC): Adapter mitschicken
                    self._set(job_id, phase="adapter")
                    peft = await self.portable_adapter(parent)
                    spec["resume_files"] = await asyncio.to_thread(adapterfmt.pack, peft)
            merged = None
            if params.get("merge"):
                if not dev.get("merges"):
                    raise FinetuneError(f"{dev['name']} hat noch eine ältere Fassung, die das Zusammenführen nicht kennt. Bitte dort "
                                        "zuerst Ægis aktualisieren (Einstellungen → Updates).")
                merged = job["progress"].get("merged")
                if not attach or not merged:
                    self._set(job_id, phase="zusammenfuehren")
                    source, merged = await self.merging.build(job)
                    spec["adapter_files"] = await asyncio.to_thread(self.merging.travel, source)
                    shutil.rmtree(source, ignore_errors=True)
            if params.get("resume"):
                spec["resume"] = True
            if params.get("finish_only"):  # nur aus dem Zwischenstand fertigstellen (seit 0.64)
                spec["finish_only"] = True
            progress = self._start_progress(job, prep)
            if merged:
                progress["merged"] = merged
                self._set(job_id, progress=progress)
            # ``attach``: alle Ereignisse dieses Laufs kommen noch einmal – die Kurve entsteht ab ``resume_from`` neu
            on_event = self._progress_handler(job_id, progress, prep["resume_from"], prep["iters"])
            try:
                if attach:  # only look: sending it again would start an interrupted training from the beginning
                    state = await self._attached(client, job_id, dev, spec)
                else:
                    state = await client.agent_call("POST", "/aegis/training/auftrag", spec, timeout=900 if merged else 180)
            except Exception as exc:  # noqa: BLE001
                status = getattr(exc, "status", 0)
                if status == 409 and not attach:  # der PC ist doch beschäftigt (z. B. vom Pi gestartet)
                    if self._check_claim(job_id) == "ok":  # nur zurückgeben, was dieses Ægis übernommen hat
                        params = self.job(job_id)["params"]
                        params.pop("claim", None)
                        self._set(job_id, status="wartet", device="", phase="", started_at=None, params=params)
                    return
                raise
            cursor, offline = 0, 0.0
            while True:
                for event in state.get("events") or []:
                    on_event(event)
                cursor = int(state.get("cursor") or cursor)
                if state.get("phase") and state.get("status") == "laeuft":
                    self._set(job_id, phase=state["phase"])
                if state.get("status") != "laeuft":
                    break
                check = self._check_claim(job_id)
                if check == "lost":  # ein anderes Ægis hat denselben Auftrag früher übernommen
                    winner = self._winner(job_id).get("device") or ""
                    if winner not in self.aliases(dev["id"]) | {dev["id"]}:  # es trainiert woanders: hier abbrechen
                        await self._cancel_remote(job_id, dev["id"], dev)
                    log.info("Feintuning %s: wird schon von %s verfolgt – hier beendet", job_id,
                             self._winner(job_id).get("by") or "einem anderen Gerät")
                    return
                if check == "stop" or job_id in self._cancel:  # abgebrochen – hier oder auf einem anderen Gerät
                    self._cancel.add(job_id)
                    await client.agent_call("POST", f"/aegis/training/auftrag/{job_id}/abbrechen", {}, timeout=20)
                await self._forward_finish(job_id, client)
                await asyncio.sleep(self.remote_poll)
                try:
                    state = await client.agent_call("GET", f"/aegis/training/auftrag/{job_id}?seit={cursor}",
                                                    timeout=20)
                    offline = 0.0
                except Exception as exc:  # noqa: BLE001
                    if getattr(exc, "status", 0) == 404:
                        raise FinetuneError("Der KI-Rechner kennt dieses Training nicht mehr.") from exc
                    offline = offline or time.time()
                    if time.time() - offline > REMOTE_OFFLINE:
                        progress["offline"] = now()  # :meth:`_reconnect` picks it up when the PC is back
                        self._set(job_id, status="unterbrochen", phase="", finished_at=now(), progress=progress,
                                  error=f"{dev['name']} ist seit {REMOTE_OFFLINE // 60} Minuten nicht erreichbar. "
                                        "Sobald der PC wieder da ist, macht Ægis von selbst weiter.")
                        return
                    state = {"status": "laeuft", "events": [], "cursor": cursor}
            current = self.db.one("SELECT status FROM ft_jobs WHERE id = ?", (job_id,))
            if not current:
                return  # inzwischen gelöscht
            if state["status"] == "abgebrochen" or job_id in self._cancel or self._stop_requested(job_id):
                self._set(job_id, status="abgebrochen", phase="", finished_at=now())
                return
            if current["status"] != "laeuft" or self._check_claim(job_id) != "ok":
                return  # inzwischen abgebrochen oder von einem anderen Gerät übernommen
            if state["status"] == "unterbrochen":  # hing dort (oder neu angesetzt): ab dem Zwischenstand weiter
                reason = state.get("error") or f"Das Training auf {dev['name']} wurde unterbrochen."
                if state.get("paused"):
                    self.night.note_pause(job_id, reason)
                if state.get("kicked"):
                    self._requeue(self.job(job_id), auto=reason, count=False)
                    return
                if self._auto_resume(job_id, reason):
                    return
                raise _Stalled(f"{reason} Ægis hat es schon {wache.AUTO_RESUMES}-mal neu angesetzt – bitte "
                               "„Fortsetzen“ oder „Mit Zwischenstand fertigstellen“.")
            if state["status"] != "fertig":
                if state["status"] == "abgebrochen":
                    self._set(job_id, status="abgebrochen", phase="", finished_at=now())
                    return
                raise FinetuneError(state.get("error") or f"Training auf {dev['name']}: {state['status']}")
            remote = state.get("result") or {}
            trained = {} if merged else remote.get("trained") or {}
            progress["eta"] = 0
            if trained.get("last_iteration") and trained.get("stopped_early"):
                progress["iteration"] = _absolute(trained, "last", prep["resume_from"])
            elif not trained.get("stopped_early"):
                progress["iteration"] = prep["iters"]
            result = self._base_result(prep, trained)
            if "technik" not in result and isinstance(progress.get("technik"), dict):
                result["technik"] = progress["technik"]
            if remote.get("paths"):
                result["paths"] = remote["paths"]
            result.update(device=dev["id"], device_name=dev["name"], quantized=bool(trained.get("quantized")),
                          adapter_mb=remote.get("adapter_mb", 0), targets=remote.get("targets") or [],
                          deploy_mode=remote.get("deploy_mode") or spec["deploy"]["mode"])
            if merged:
                self.merging.attach(result, job, merged)
            compare = remote.get("compare") or {}
            if compare:
                compare = checks.split(result, prep, compare)
                self._evaluate(result, prep["prompts"], compare.get("before", []), compare.get("after", []))
                self._evaluate_tools(result, prep["tool_cases"], compare.get("tools_before"), compare.get("tools_after"))
                klicks.attach(result, prep["clicks"], compare)
            elif remote.get("compare_error"):
                result["compare_error"] = remote["compare_error"]
            result.update(deployed=bool(remote.get("deployed")), deploy_error=remote.get("deploy_error", ""))
            if params.get("no_deploy"):
                result["deploy_skipped"] = True
            if remote.get("deploy_fallback"):
                result["deploy_fallback"] = remote["deploy_fallback"]
            if remote.get("gguf"):
                result["gguf"] = remote["gguf"]
            if result["deployed"]:
                result["deployed_at"] = now()
                await self._register_remote(job, model, method, result["deploy_mode"], dev)
                self._set(job_id, phase="probelauf", progress=progress)
                result["probe"] = await self._probe(job, client)
            self._set(job_id, progress=progress, result=result, status="fertig", phase="", finished_at=now())
            local = self._localai()
            if local is not None:
                local.forget_nodes()  # das neue Modell liegt jetzt auf dem PC
            self._notify(job, True)
            if not params.get("autopilot"):  # there only the winner is judged, once it is chosen
                await self.judge.after_training(job_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("Feintuning %s auf %s: %s", job_id, dev.get("name"), exc)
            if job_id in self._lost:
                return
            if job_id in self._cancel or self._stop_requested(job_id):
                self._set(job_id, status="abgebrochen", phase="", finished_at=now())
                return
            if isinstance(exc, _Stalled):
                self._set(job_id, status="unterbrochen", phase="", error=str(exc)[:500], finished_at=now())
                self._notify(job, False, str(exc))
                return
            if self._retry_smaller(job_id, str(exc)):
                return
            self._set(job_id, status="fehler", phase="", error=str(exc)[:500], finished_at=now())
            self._notify(job, False, str(exc))
        finally:
            self._remote.pop(job_id, None)
            self._cancel.discard(job_id)
            self._claims.pop(job_id, None)
            self._lost.discard(job_id)

    async def _attached(self, client: Any, job_id: str, dev: dict, spec: dict) -> dict:
        """What has become of a training that this Ægis lost sight of (restart, PC away)?"""
        try:
            return await client.agent_call("GET", f"/aegis/training/auftrag/{job_id}?seit=0", timeout=30)
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "status", 0) != 404:
                raise
        self.reading.add(self.job(job_id), spec["data"], spec["extra"])
        return await client.agent_call("POST", "/aegis/training/auftrag", spec, timeout=180)  # it never arrived there

    async def _forward_finish(self, job_id: str, client: Any) -> None:
        """„Jetzt beenden“ bzw. „Ab Zwischenstand neu ansetzen“ – auch vom iPhone über den Pi gedrückt – an den
        KI-Rechner weitergeben, der das Training gerade rechnet."""
        row = self._finish_row(job_id)
        if not row or row["at"] <= self._finish_done.get(job_id, 0):
            return
        action = "beenden" if row["mode"] == "beenden" else "neu-ansetzen"
        try:
            await client.agent_call("POST", f"/aegis/training/auftrag/{job_id}/{action}", {}, timeout=20)
            self._finish_done[job_id] = row["at"]
        except Exception as exc:  # noqa: BLE001 – beim nächsten Abfragen noch einmal
            log.info("Feintuning %s: %s an den KI-Rechner: %s", job_id, action, exc)
            if getattr(exc, "status", 0) == 404:  # ältere KI-Rechner-Version ohne Beenden
                self._finish_done[job_id] = row["at"]

    async def _register_remote(self, job: dict, model: catalog.BaseModel, method: str, mode: str, dev: dict) -> None:
        await self._register_result(job, model, {"method": method, "mode": mode, "device": dev["id"],
                                                 "device_name": dev["name"]})

    async def _deploy_remote(self, job: dict) -> dict:
        """„Bereitstellen“ für ein Training vom KI-Rechner: dort erneut in Ollama anlegen."""
        dev = self._same(await self.remote_devices(fresh=True), job["device"])
        if not dev or not dev["online"]:
            raise FinetuneError("Der KI-Rechner, der dieses Modell trainiert hat, ist gerade nicht erreichbar.")
        client = self._localai().client_for(dev["node"])
        model = catalog.BY_KEY[job["base_key"]]
        method = job["params"].get("method", "lora")
        system = ""
        if job["dataset_id"]:
            try:
                system = self._job_system(job)
            except FinetuneError:
                pass
        try:
            await client.agent_call("POST", f"/aegis/training/auftrag/{job['id']}/bereitstellen",
                                    {"model_name": job["model_name"], "base": model.ollama, "system": system,
                                     "mode": job["result"].get("deploy_mode") or catalog.deploy_mode(model, method),
                                     **modelfile.deploy_fields(model, job["params"]),
                                     "sample": await asyncio.to_thread(self._sample, job)}, timeout=60)
            self._set(job["id"], phase="bereitstellen")
            deadline = time.time() + 7200
            while time.time() < deadline:
                await asyncio.sleep(self.remote_poll)
                state = await client.agent_call("GET", f"/aegis/training/auftrag/{job['id']}?seit=999999999", timeout=20)
                if state.get("status") != "laeuft":
                    break
        finally:
            self._set(job["id"], phase="")
        remote = state.get("result") or {}
        if not remote.get("deployed"):
            raise FinetuneError(remote.get("deploy_error") or "Bereitstellen auf dem KI-Rechner fehlgeschlagen.")
        await self._register_remote(job, model, method, remote.get("deploy_mode", ""), dev)
        result = self.job(job["id"])["result"]
        result.update(deployed=True, deployed_at=now(), deploy_error="", deploy_mode=remote.get("deploy_mode", ""))
        if remote.get("deploy_fallback"):
            result["deploy_fallback"] = remote["deploy_fallback"]
        result.pop("gguf", None)
        if remote.get("gguf"):
            result["gguf"] = remote["gguf"]
        result["probe"] = await self._probe(job, client)
        self._set(job["id"], result=result)
        self._localai().forget_nodes()
        return self.job(job["id"])

    def model_source(self, model: catalog.BaseModel, method: str = "lora") -> str:
        """Woher das Training die Basisgewichte nimmt. Voll-Training braucht die unquantisierten Gewichte.
        Tests/Entwicklung: AEGIS_FINETUNE_MODEL_DIR/<key> (bzw. <key>-full)."""
        local = os.environ.get("AEGIS_FINETUNE_MODEL_DIR", "").strip()
        if local:
            for name in ([f"{model.key}-full"] if method == "full" else []) + [model.key]:
                if (Path(local) / name).is_dir():
                    return str(Path(local) / name)
        return model.full_repo if method == "full" and model.full_repo else model.mlx_repo
