"""Feintuning mit PyTorch auf einer NVIDIA-Grafikkarte – läuft auf dem Ægis KI-Rechner (Windows oder Linux).

Gegenstück zu ``mlx_worker.py`` auf dem Mac, mit demselben Auftragsformat und denselben Meldungen:

    python -I cuda_worker.py train   auftrag.json   (LoRA, DoRA oder Voll-Training)
    python -I cuda_worker.py compare auftrag.json   (Vorher/Nachher-Antworten)
    python -I cuda_worker.py fuse    auftrag.json   (Adapter fest ins Basismodell einrechnen)

Fortschritt als Zeilen ``@@AEGIS {json}`` auf stdout. Läuft NICHT in Ægis, sondern im Python der
Trainingswerkzeuge des KI-Rechners (torch, transformers, peft, optional bitsandbytes). Nur Standardbibliothek plus
diese Pakete, kein Import aus Ægis. Ohne Grafikkarte rechnet es auf dem Prozessor (langsam, aber für Tests mit einem
Mini-Modell genug).

Seit 0.54 mit der Technik der bekannten Trainingsprogramme (Unsloth, Axolotl, LLaMA-Factory): Packing ohne
Übersprechen, gestückelte Verlustberechnung (kein Riesen-Logits-Tensor), Mittel über alle gelernten Tokens beim
Sammeln, EOS-Prüfung, NEFTune und LoRA+ – jeweils mit Selbstprüfung beim Start und Rückfall auf den klassischen Weg.

Der LoRA-Adapter entsteht direkt im PEFT-Format (``adapter_model.safetensors`` + ``adapter_config.json``), das
Ollama als ADAPTER annimmt. Skalierung wie bei MLX: ``lora_alpha = scale × rank``.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import random
import re
import shutil
import sys
import time

MARK = "@@AEGIS "

# Welche Teile jeder gewählten Schicht trainiert werden (wie im MLX-Worker; „standard“ wie mlx-lm)
TARGETS = {
    "standard": ["q_proj", "v_proj"],
    "attention": ["q_proj", "k_proj", "v_proj", "o_proj"],
    "alle": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
}


def _finite(value):
    """NaN/Unendlich → None: gültiges JSON für Ægis (ein NaN legte vor 0.42 die Feintuning-Seite lahm)."""
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    return value


def emit(event: str, **data) -> None:
    data = {k: _finite(v) for k, v in data.items()}
    sys.stdout.write(MARK + json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class StopTraining(Exception):
    """Frühes Stoppen: Der Prüfwert wird seit mehreren Prüfungen nicht mehr besser."""


# Vorzeitig beenden (seit 0.64): Legt Ægis diese Datei in den Auftragsordner (Arbeitsordner dieses Workers), hört das
# Training nach dem laufenden Schritt auf und speichert seinen Stand – danach wird ganz normal verglichen, verschmolzen
# und bereitgestellt. Gleicher Name wie in aegis/rechner/wache.py (dieser Worker importiert nichts aus Ægis).
FINISH_FILE = "beenden"
CHECKPOINT_SECONDS = 10 * 60  # spätestens so oft ein Zwischenstand – hängt etwas, geht höchstens so viel verloren
ALIVE_SECONDS = 60            # Lebenszeichen zwischen den Fortschrittsmeldungen (Ægis erkennt daran Hänger)


def finish_requested() -> bool:
    return os.path.exists(FINISH_FILE)


class Finished(StopTraining):
    """Ægis hat „Jetzt beenden und verschmelzen“ gedrückt."""


class Paused(Exception):
    """Overnight queue (roadmap T17): the exact checkpoint is stored, Ægis continues later."""


def _breaks(extra: dict):
    """Rest when it is too hot, stop at the end of the night (roadmap T17)."""
    tool = _neighbour("pausen")
    return tool.Breaks(extra.get("pausen"), emit) if tool else None


# --- Reine Hilfsfunktionen (ohne torch, getestet in tests/test_rechner_training.py) ------------------------------
def target_pattern(total_layers: int, num_layers: int, targets: str = "standard") -> str:
    """Regulärer Ausdruck für PEFT ``target_modules``: nur die letzten ``num_layers`` Textschichten, nie den
    Bildteil (Gemma 3 hat im Bild-Encoder ebenfalls ``q_proj``)."""
    names = TARGETS.get(targets or "standard", TARGETS["standard"])
    count = total_layers if num_layers is None or num_layers < 0 else min(num_layers, total_layers)
    ids = "|".join(str(i) for i in range(total_layers - count, total_layers))
    return (r"^(?!.*(?:vision|visual|multi_modal|image)).*\.layers\.(?:" + ids + r")\.(?:self_attn|mlp)\.(?:"
            + "|".join(names) + r")$")


def lr_factor(step: int, total: int, schedule: dict | None, lr: float) -> float:
    """Lernrate als Faktor der Grundlernrate: lineares Aufwärmen, danach Kosinus bis ``end``.
    ``schedule`` hat das mlx-lm-Format: {"name": "cosine_decay", "arguments": [lr, schritte, ende], "warmup": n,
    "warmup_init": x}."""
    if not schedule or schedule.get("name") != "cosine_decay":
        return 1.0
    warm = int(schedule.get("warmup") or 0)
    init = float(schedule.get("warmup_init") or 0.0)
    args = schedule.get("arguments") or [lr, total, lr * 0.1]
    steps = max(1, int(args[1]))
    end = float(args[2]) if len(args) > 2 else 0.0
    if warm and step < warm:
        return (init + (lr - init) * step / warm) / lr
    t = min(1.0, (step - warm) / steps)
    return (end + (lr - end) * 0.5 * (1 + math.cos(math.pi * t))) / lr


def read_jsonl(path: str) -> list[dict]:
    """Zeilen ``{"messages": [...], "tools": [...]}`` – ``tools`` nur bei Werkzeug-Abläufen."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                row = json.loads(line)
                out.append({"messages": row["messages"], "tools": row.get("tools") or None,
                            **({"bild": row["bild"]} if row.get("bild") else {})})
    return out


def batches(n: int, size: int, seed: int):
    """Endlose Folge von Index-Listen: jede Runde neu gemischt."""
    rng = random.Random(seed)
    order: list[int] = []
    while True:
        if len(order) < size:
            fresh = list(range(n))
            rng.shuffle(fresh)
            order.extend(fresh)
        yield order[:size]
        del order[:size]


class Resume:
    """Where a training starts and how far it goes (roadmap T5).

    ``extra["weiter"]`` comes from Ægis: ``{"resume": bool, "offset": step Ægis knows, "iters": all steps, "lr_schedule":
    the whole schedule}``. With an exact checkpoint (``cuda_weiter.py``) the training goes on as if nothing had happened;
    without one (older version, damaged file) at least the step count, the schedule and the data position are kept.
    Without ``weiter`` (older Ægis) everything stays as before."""

    def __init__(self, out_dir: str, args: dict, extra: dict):
        self.tool, self.out_dir = _neighbour("cuda_weiter"), out_dir
        plan = dict(extra.get("weiter") or {})
        self.wanted = bool(plan.get("resume"))
        self.offset = int(plan.get("offset") or 0) if self.wanted else 0
        self.iters = max(1, int(plan.get("iters") if plan else 0) or int(args.get("iters", 100)))
        self.schedule = plan.get("lr_schedule") if plan else args.get("lr_schedule")
        self.state = self.tool.load(out_dir) if self.tool and self.wanted else None
        if self.state and int(self.state.get("iters") or 0) != self.iters:
            self.state = None  # other settings: the step count would mean something else
        self.start = int(self.state["iteration"]) if self.state else min(self.offset, self.iters - 1)
        self.exact, self.data, self.told = bool(self.state), "", False
        if not self.wanted and self.tool:
            self.tool.clear(out_dir)
        if self.wanted and not self.state and os.path.exists(os.path.join(out_dir, "adapter_model.safetensors")):
            args["resume_adapter"] = out_dir  # no exact checkpoint: at least the last adapter

    def at(self, it: int) -> dict:
        """Step for a report: relative to where Ægis thinks this run began, plus the absolute one."""
        return {"iteration": it - self.offset, "abs": it} if self.wanted else {"iteration": it}

    def restore(self, model, optimizer, scheduler) -> dict:
        """Put the checkpoint back; returns the best value so far."""
        fresh = {"loss": None, "iteration": 0, "bad": 0}
        if self.state and not self.tool.fits(self.state, model):
            self.state, self.exact = None, False
            self.start = min(self.offset, self.iters - 1)
        if self.state:
            self.tool.restore(self.state, model, optimizer, scheduler)
            return {**fresh, **(self.state.get("best") or {})}
        if self.start:
            for _ in range(self.start):  # the schedule goes on instead of warming up again
                scheduler.last_epoch += 1
            for group, base, factor in zip(optimizer.param_groups, scheduler.base_lrs, scheduler.lr_lambdas):
                group["lr"] = base * factor(self.start)
        return fresh

    def position(self, stream, accum: int, data: str) -> bool:
        """Skip the batches that were already used – if the data is still the same."""
        self.data = data
        same = not self.state or self.state.get("data") == data
        if same:
            for _ in range(self.start * accum):
                next(stream)
        self.exact = self.exact and same
        if self.wanted:
            emit("resumed", **self.at(self.start), exact=self.exact, data=same)
        return same

    def begin(self) -> dict:
        """Directly before the first step; returns the counters of the interrupted report window."""
        if not self.state:
            return {}
        self.tool.restore_random(self.state)
        window = dict(self.state.get("window") or {})
        self.state = None  # frees the memory
        return window

    def save(self, it: int, model, optimizer, scheduler, best: dict, window: dict) -> bool:
        if not self.tool:
            return False
        ok = self.tool.save(self.out_dir, model, optimizer, scheduler, iteration=it, iters=self.iters, best=dict(best),
                            data=self.data, window=dict(window))
        if not ok and not self.told:
            self.told = True
            emit("note", text="Zu wenig freier Speicherplatz für genaue Zwischenstände.")
        return ok

    def write(self, target: str, store) -> None:
        """Adapter files complete or not at all: write next to the target, then move."""
        if not self.tool:
            os.makedirs(target, exist_ok=True)
            return store(target)
        fresh = target.rstrip("/\\") + ".neu"
        shutil.rmtree(fresh, ignore_errors=True)
        os.makedirs(fresh)
        store(fresh)
        self.tool.replace_folder(fresh, target)

    def done(self) -> None:
        if self.tool:
            self.tool.clear(self.out_dir)


# --- Laden ---------------------------------------------------------------------------------------------------------
_NEIGHBOURS: dict = {}


def _neighbour(name: str):
    """Load ``<name>.py`` next to this worker – without putting the folder into ``sys.path`` (it also holds e.g.
    ``evaluate.py`` and ``dataset.py``, which would shadow packages of the same name). ``None`` if it is missing."""
    import importlib.util

    if name not in _NEIGHBOURS:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
        spec = importlib.util.spec_from_file_location(f"aegis_{name}", path) if os.path.exists(path) else None
        module = None
        if spec is not None and spec.loader is not None:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        _NEIGHBOURS[name] = module
    return _NEIGHBOURS[name]


def _hf_laden():
    return _neighbour("hf_laden")


def ensure_model(repo: str) -> str:
    """Basismodell vorher laden – mit Größe, Tempo und Restzeit, Stillstand wird erkannt und neu angesetzt
    (``hf_laden.py``). Lokale Ordner bleiben, wie sie sind."""
    if os.path.isdir(repo):
        return repo
    emit("phase", phase="download")
    loader = _hf_laden()
    if loader is not None:
        return loader.ensure(repo, lambda **state: emit("download", **state))
    from huggingface_hub import snapshot_download

    patterns = ["*.json", "*.safetensors", "*.model", "*.txt", "*.jinja", "*.tiktoken", "tokenizer*"]
    try:
        from tqdm.auto import tqdm as base_tqdm

        class Bar(base_tqdm):  # type: ignore[misc,valid-type]
            def __init__(self, *a, **kw):
                kw["disable"] = False
                super().__init__(*a, **kw)

            def update(self, n=1):
                result = super().update(n)
                if self.unit != "B":  # nur der Dateizähler, nicht die Byte-Balken neuerer Versionen
                    emit("download", done=int(self.n), total=int(self.total or 0), repo=repo)
                return result

        return snapshot_download(repo, allow_patterns=patterns, tqdm_class=Bar)
    except TypeError:
        return snapshot_download(repo, allow_patterns=patterns)


def device_and_dtype():
    import torch

    if torch.cuda.is_available():
        return "cuda", (torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16)
    return "cpu", torch.float32


def load_base(path: str, quantize: str = "", for_training: bool = True, swap: int = 0):
    """Basismodell und Tokenizer. ``quantize="4bit"`` = QLoRA mit bitsandbytes (nur mit Grafikkarte). ``swap`` (seit
    T3): so viele Schichten bleiben im Arbeitsspeicher des PCs und kommen nur zum Rechnen auf die Karte."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device, dtype = device_and_dtype()
    tokenizer = AutoTokenizer.from_pretrained(path)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    kwargs: dict = {"torch_dtype": dtype, "low_cpu_mem_usage": True}
    # AEGIS_QLORA_CPU: only for tests – bitsandbytes ≥ 0.46 also computes 4 bit on the processor
    quantized = quantize == "4bit" and (device == "cuda" or os.environ.get("AEGIS_QLORA_CPU") == "1")
    if quantized:
        from transformers import BitsAndBytesConfig

        kwargs["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                           bnb_4bit_compute_dtype=dtype, bnb_4bit_use_double_quant=True)
        kwargs["device_map"] = {"": 0 if device == "cuda" else "cpu"}

    def load():
        try:
            return AutoModelForCausalLM.from_pretrained(path, **kwargs)
        except ValueError:  # Gemma 3 mit Bildteil ist kein reines Sprachmodell
            from transformers import AutoModelForImageTextToText

            return AutoModelForImageTextToText.from_pretrained(path, **kwargs)

    big = _neighbour("cuda_gross") if swap and quantized else None
    if big is not None:
        from transformers import AutoConfig

        config = AutoConfig.from_pretrained(path)
        config = getattr(config, "text_config", None) or config
        swapper = big.Swapper(big.swapped_layers(int(config.num_hidden_layers), swap), device)
        with big.stashing(swapper):
            model = load()
        swapper.attach(model)
        model.aegis_swapper = swapper
        emit("swap", layers=len(swapper.home), total=int(config.num_hidden_layers), bytes=swapper.bytes)
    else:
        model = load()
    if not quantized:
        model.to(device)
    model.config.use_cache = not for_training
    return model, tokenizer, device, quantized


def layer_count(model) -> int:
    config = model.config
    for cfg in (config, getattr(config, "text_config", None)):
        if cfg is not None and getattr(cfg, "num_hidden_layers", None):
            return int(cfg.num_hidden_layers)
    return 0


def encode(tokenizer, row: dict | list, max_len: int, mask_prompt: bool, pictures=None) -> tuple[list[int], list[int]]:
    """Token-IDs und Ziele: Mit ``mask_prompt`` zählt nur die letzte Nachricht (die Antwort oder der
    Werkzeugaufruf) zum Verlust. Werkzeug-Beschreibungen gehen wie bei mlx-lm über ``tools`` in die Chat-Vorlage."""
    messages = row["messages"] if isinstance(row, dict) else row
    tools = row.get("tools") if isinstance(row, dict) else None
    kwargs = {"tools": tools} if tools else {}
    bild = row.get("bild") if isinstance(row, dict) and pictures is not None else None
    if bild:  # screen of a click example (T16)
        messages = pictures.place(messages)
    full = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=False, **kwargs)
    if isinstance(full, dict):
        full = full["input_ids"]
    labels = list(full)
    if mask_prompt:
        prompt = tokenizer.apply_chat_template(messages[:-1], tokenize=True,
                                               add_generation_prompt=messages[-1].get("role") == "assistant", **kwargs)
        if isinstance(prompt, dict):
            prompt = prompt["input_ids"]
        cut = min(len(prompt), len(full))
        labels[:cut] = [-100] * cut
    if bild:
        return pictures.expand(list(full), labels, bild)
    return list(full)[:max_len], labels[:max_len]


def collate(items: list[tuple[list[int], list[int]]], pad_id: int, device: str):
    import torch

    width = max(len(ids) for ids, _ in items)
    ids = torch.full((len(items), width), pad_id, dtype=torch.long)
    labels = torch.full((len(items), width), -100, dtype=torch.long)
    mask = torch.zeros((len(items), width), dtype=torch.long)
    for row, (a, b) in enumerate(items):
        ids[row, :len(a)] = torch.tensor(a)
        labels[row, :len(b)] = torch.tensor(b)
        mask[row, :len(a)] = 1
    return ids.to(device), labels.to(device), mask.to(device)


# --- Training ------------------------------------------------------------------------------------------------------
def _checkpointing_on(model) -> None:
    """Gradient Checkpointing ohne die reentrante Variante (die braucht Eingaben mit Gradienten, sonst bleibt der
    Verlust ohne grad_fn). Ausnahme: ausgelagerte Schichten – die brauchen genau die reentrante (``cuda_gross``)."""
    reentrant = getattr(model, "aegis_swapper", None) is not None
    try:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": reentrant})
    except TypeError:  # ältere transformers
        model.gradient_checkpointing_enable()


def prepare_for_training(model, quantized: bool, grad_ckpt: bool):
    """Modell für LoRA/DoRA vorbereiten.

    Befund auf dem PC (RTX 5080, peft 0.22, transformers 4.57): Im 4-Bit-Weg (QLoRA) schaltet
    ``prepare_model_for_kbit_training`` reentrantes Checkpointing ein, hängt aber den Haken nicht an, der den Eingaben
    Gradienten gibt. Der Verlust hatte dann keinen grad_fn („element 0 of tensors does not require grad“). Außerdem
    hebt es Einbettung und Ausgabekopf auf 32 Bit (bei Qwen3 32B 6 GB). Deshalb friert Ægis selbst ein (seit T3,
    ``cuda_gross.freeze_for_lora``) und ruft bei Checkpointing immer ``enable_input_require_grads()``."""
    if quantized:
        big = _neighbour("cuda_gross")
        big.freeze_for_lora(model)
    grad_ckpt = grad_ckpt or getattr(model, "aegis_swapper", None) is not None
    if grad_ckpt:
        _checkpointing_on(model)
        model.enable_input_require_grads()
    return model


def swap_info(model) -> dict:
    """How many layers live in the PC's main memory (0 = none, then nothing is reported)."""
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    swapper = getattr(base, "aegis_swapper", None)
    return {"swap": len(swapper.home), "swap_total": layer_count(base)} if swapper is not None else {}


def lending(model):
    """Swapped layers have to be reachable while peft adds an adapter (``cuda_gross.Swapper.lending``)."""
    swapper = getattr(model, "aegis_swapper", None)
    return swapper.lending() if swapper is not None else contextlib.nullcontext()


def check_loss(loss) -> None:
    """Vor dem ersten backward(): ein Verlust ohne Gradient heißt, es würde nichts gelernt – klar abbrechen."""
    if not getattr(loss, "requires_grad", False) or getattr(loss, "grad_fn", None) is None:
        raise SystemExit("Training abgebrochen: Der Verlust hängt an keinem trainierbaren Gewicht (kein Gradient). "
                         "Meist liegt das an Gradient-Checkpointing mit 4 Bit – bitte ohne Gradient-Checkpointing oder "
                         "ohne 4 Bit erneut starten.")


# --- Profi-Technik (0.54): wie Unsloth, Axolotl und LLaMA-Factory --------------------------------------------------
# Endmarken der gängigen Chat-Vorlagen: Fehlt so eine Marke am Ende der Antwort, lernt das Modell nie aufzuhören.
END_MARKS = ("<|im_end|>", "<|eot_id|>", "<|eom_id|>", "<end_of_turn>", "</s>", "<|end|>", "<|endoftext|>")


def end_ids(tokenizer) -> set[int]:
    """Token-IDs, mit denen eine Antwort endet (EOS und die Endmarke der Chat-Vorlage)."""
    out = set()
    if tokenizer.eos_token_id is not None:
        out.add(int(tokenizer.eos_token_id))
    unk = getattr(tokenizer, "unk_token_id", None)
    vocab = tokenizer.get_vocab() if hasattr(tokenizer, "get_vocab") else {}
    for mark in END_MARKS:
        if mark in vocab and vocab[mark] != unk:
            out.add(int(vocab[mark]))
    return out


def trainable(labels: list[int]) -> int:
    """Wie viele Tokens zum Verlust zählen (das erste Token sagt niemand voraus)."""
    return sum(1 for x in labels[1:] if x != -100)


def ensure_end(ids: list[int], labels: list[int], ends: set[int], eos: int | None, max_len: int,
               truncated: bool) -> tuple[list[int], list[int], bool]:
    """Endet die gelernte Antwort mit einer Endmarke? Sonst EOS anhängen (Unsloth prüft das ebenso – manche Vorlagen
    lassen es weg, das Modell redet dann endlos weiter). Gekürzte Beispiele bleiben ohne: Ihre Antwort ist ja nicht
    zu Ende."""
    tail = [ids[i] for i in range(len(ids)) if labels[i] != -100][-3:]
    if truncated or not tail or eos is None or any(t in ends for t in tail):
        return ids, labels, False
    if len(ids) >= max_len:
        ids, labels = ids[:max_len - 1], labels[:max_len - 1]
    return ids + [int(eos)], labels + [int(eos)], True


def pack_rows(lengths: list[int], capacity: int) -> list[list[int]]:
    """Beispiele ohne Auffüllen in möglichst wenige, gleich lange Zeilen legen: so wenige Zeilen, wie der Platz
    verlangt, darin jeweils das nächstlängste Beispiel in die kürzeste Zeile (jede Zeile höchstens ``capacity``
    Tokens). Gerechnet wird bis zur längsten Zeile – je gleichmäßiger, desto weniger Leerlauf. Ergebnis: Index-Listen
    je Zeile. Ein Beispiel, das allein schon zu lang ist, bekommt eine eigene Zeile."""
    if not lengths:
        return []
    order = sorted(range(len(lengths)), key=lambda k: -lengths[k])
    capacity = max(capacity, max(lengths))
    k = max(1, -(-sum(lengths) // capacity))
    while True:
        rows: list[list[int]] = [[] for _ in range(k)]
        load = [0] * k
        for i in order:
            r = min(range(k), key=lambda j: load[j])
            rows[r].append(i)
            load[r] += lengths[i]
        if max(load) <= capacity or k >= len(lengths):
            return [row for row in rows if row]
        k += 1


def grouped_batches(lengths: list[int], size: int, seed: int):
    """Ohne Packing: ähnlich lange Beispiele zusammen (wie ``group_by_length`` bei Hugging Face) – weniger
    Auffüllen. Gruppiert wird nur innerhalb großer, gemischter Blöcke, damit die Reihenfolge zufällig bleibt."""
    rng = random.Random(seed)
    n = len(lengths)
    while True:
        order = list(range(n))
        rng.shuffle(order)
        block = max(size * 16, size)
        out = []
        for start in range(0, n, block):
            part = sorted(order[start:start + block], key=lambda k: -lengths[k])
            out += [part[k:k + size] for k in range(0, len(part), size)]
        rng.shuffle(out)
        yield from out


def neftune_scale(alpha: float, length: int, hidden: int) -> float:
    """NEFTune (Jain u. a. 2023, in Axolotl und LLaMA-Factory): gleichverteiltes Rauschen ±alpha/√(Länge·Breite) auf
    die Eingabe-Einbettungen – nur beim Training. Macht Antworten im Schnitt ausführlicher und weniger auswendig."""
    return alpha / math.sqrt(max(1, length * hidden))


def supports_packing() -> bool:
    """Packing ohne Übersprechen braucht transformers ≥ 4.53: Aus ``position_ids`` (bei jedem Beispiel wieder ab 0)
    baut es eine Maske, in der jedes Beispiel nur sich selbst sieht – auch mit SDPA, nicht nur mit Flash-Attention."""
    try:
        from transformers import masking_utils
    except Exception:  # noqa: BLE001
        return False
    return hasattr(masking_utils, "find_packed_sequence_indices")


def collate_packed(items: list[tuple[list[int], list[int]]], capacity: int, pad_id: int, device: str):
    """Mehrere Beispiele je Zeile, ohne Auffüllen dazwischen. ``position_ids`` beginnen je Beispiel bei 0; das erste
    Ziel jedes Beispiels wird ausgeblendet, damit nie ein Beispiel das nächste „vorhersagt“."""
    import torch

    rows = pack_rows([len(a) for a, _ in items], capacity)
    width = max(sum(len(items[i][0]) for i in row) for row in rows)
    ids = torch.full((len(rows), width), pad_id, dtype=torch.long)
    labels = torch.full((len(rows), width), -100, dtype=torch.long)
    pos = torch.zeros((len(rows), width), dtype=torch.long)
    for r, row in enumerate(rows):
        at = 0
        for i in row:
            a, b = items[i]
            n = len(a)
            ids[r, at:at + n] = torch.tensor(a)
            lab = list(b)
            lab[0] = -100
            labels[r, at:at + n] = torch.tensor(lab)
            pos[r, at:at + n] = torch.arange(n)
            at += n
        if at < width:
            pos[r, at:] = torch.arange(width - at)
    return ids.to(device), labels.to(device), pos.to(device), len(rows) * width


def step_packs(chunks: list[list], capacity: int, rows: int) -> list[list]:
    """The examples of one step, laid out again for packing (roadmap T20): with long examples a step is split into many small
    batches so that the longest one fits. Short ones then travel together – as many as ``rows`` rows of ``capacity`` tokens, the
    memory that was planned. The loss is a mean over all learned tokens of the step, so the gradient stays the same."""
    items = [item for chunk in chunks for item in chunk]
    lines = pack_rows([len(a) for a, _ in items], capacity)
    return [[items[i] for line in lines[k:k + rows] for i in line] for k in range(0, len(lines), rows)]


def _pass_module():
    """Ersetzt den Ausgabekopf: Das Modell gibt die letzten Zustände zurück, den Kopf rechnet ``LossComputer``
    stückweise (torch wird erst im Worker geladen, darum hier gebaut)."""
    import torch

    class PassThrough(torch.nn.Module):
        def forward(self, hidden):  # noqa: D401
            return hidden

    return PassThrough()


def _ce_sum(h, y, weight, bias, cap):
    import torch.nn.functional as F

    logits = F.linear(h, weight, bias).float()
    if cap:
        import torch

        logits = torch.tanh(logits / cap) * cap
    return F.cross_entropy(logits, y, reduction="sum")


def _ce_none(h, y, weight, bias, cap):
    import torch.nn.functional as F

    logits = F.linear(h, weight, bias).float()
    if cap:
        import torch

        logits = torch.tanh(logits / cap) * cap
    return F.cross_entropy(logits, y, reduction="none")


class LossComputer:
    """Verlust als Summe über die gelernten Tokens, dazu deren Zahl.

    - **Gestückelte Verlustberechnung** (wie Unsloth und Liger): Statt Wahrscheinlichkeiten für alle Tokens × den
      ganzen Wortschatz auf einmal (bei Gemma 262.144 Wörter – mehrere GB) rechnet Ægis den Ausgabekopf nur für die
      Tokens, die zählen, und in Stücken mit Neuberechnung beim Rückwärtsschritt. Ergebnis gleich, Speicher klein.
    - **Summe statt Mittelwert**: Beim Sammeln über mehrere Teil-Batches teilt der Trainingsschritt durch die Zahl
      aller gelernten Tokens – so wie seit Ende 2024 in Unsloth und transformers korrigiert. Vorher zählten kurze
      Antworten mehr als lange."""

    def __init__(self, model, chunk: int):
        self.chunk = int(chunk or 0)
        self.owner = self.head = None
        self.cap = None
        self._caps: list = []
        if self.chunk > 0:
            self._swap(model)

    @property
    def chunked(self) -> bool:
        return self.head is not None

    def _swap(self, model) -> None:
        import torch

        base = model.get_base_model() if hasattr(model, "get_base_model") else model
        for owner in (base, getattr(base, "language_model", None)):
            if owner is not None and isinstance(getattr(owner, "lm_head", None), torch.nn.Linear):
                self.owner, self.head = owner, owner.lm_head
                break
        if self.head is None:
            return
        for cfg in (getattr(base, "config", None), getattr(getattr(base, "config", None), "text_config", None)):
            if cfg is not None and getattr(cfg, "final_logit_softcapping", None):
                self.cap = float(cfg.final_logit_softcapping)  # Gemma 2: tanh-Kappung der Ausgabe
                self._caps.append(cfg)
                cfg.final_logit_softcapping = None
        self.owner.lm_head = _pass_module()

    def restore(self) -> None:
        if self.head is not None:
            self.owner.lm_head = self.head
            for cfg in self._caps:
                cfg.final_logit_softcapping = self.cap
            self.head = None

    def __call__(self, model, ids, labels, mask=None, pos=None, more: dict | None = None):
        import torch
        from torch.utils.checkpoint import checkpoint

        kwargs = {"input_ids": ids, **(more or {})}
        if mask is not None:
            kwargs["attention_mask"] = mask
        if pos is not None:
            kwargs["position_ids"] = pos
        target = labels[:, 1:]
        keep = target != -100
        count = int(keep.sum())
        if self.head is None:
            out = model(**kwargs, labels=labels)
            return out.loss * count, count
        hidden = model(**kwargs).logits[:, :-1, :]
        h, y = hidden[keep], target[keep]
        if not count:
            return hidden.sum() * 0.0, 0
        weight, bias = self.head.weight, self.head.bias
        total = torch.zeros((), device=h.device, dtype=torch.float32)
        for start in range(0, count, self.chunk):
            total = total + checkpoint(_ce_sum, h[start:start + self.chunk], y[start:start + self.chunk], weight,
                                       bias, self.cap, use_reentrant=False)
        return total, count

    def tokens(self, model, ids, labels, mask=None):
        """Log probability of every learned token (one after the other) and the row it belongs to."""
        import torch
        import torch.nn.functional as F
        from torch.utils.checkpoint import checkpoint

        kwargs = {"input_ids": ids}
        if mask is not None:
            kwargs["attention_mask"] = mask
        target = labels[:, 1:]
        keep = target != -100
        rows = keep.nonzero(as_tuple=True)[0]
        if self.head is None:
            logits = model(**kwargs).logits[:, :-1, :]
            nll = F.cross_entropy(logits[keep].float(), target[keep], reduction="none")
        else:
            hidden = model(**kwargs).logits[:, :-1, :]
            h, y = hidden[keep], target[keep]
            parts = [checkpoint(_ce_none, h[s:s + self.chunk], y[s:s + self.chunk], self.head.weight, self.head.bias,
                                self.cap, use_reentrant=False) for s in range(0, y.numel(), self.chunk)]
            nll = torch.cat(parts) if parts else h.sum(-1) * 0.0
        return -nll.float(), rows

    def per_row(self, model, ids, labels, mask=None):
        """Log-Wahrscheinlichkeit der gelernten Tokens je Zeile (Summe) und deren Zahl – für das Präferenztraining."""
        import torch

        logp, rows = self.tokens(model, ids, labels, mask)
        out = torch.zeros(ids.size(0), device=ids.device, dtype=torch.float32).index_add(0, rows, logp)
        return out, (labels[:, 1:] != -100).sum(1)

    @contextlib.contextmanager
    def writing(self):
        """The model writes answers itself in here: the output head is back in its place for that long."""
        if self.head is None:
            yield
            return
        empty, self.owner.lm_head = self.owner.lm_head, self.head
        for cfg in self._caps:
            cfg.final_logit_softcapping = self.cap
        try:
            yield
        finally:
            self.owner.lm_head = empty
            for cfg in self._caps:
                cfg.final_logit_softcapping = None


# --- Präferenztraining (DPO seit 0.55; ORPO, SimPO, KTO seit T8) -----------------------------------------------------------------------------
_WORD = re.compile(r"[\wäöüß]+", re.I)
_NUM_WORDS = {"zwei": "2", "drei": "3", "vier": "4", "fünf": "5", "sechs": "6", "sieben": "7", "acht": "8",
              "neun": "9", "zehn": "10", "elf": "11", "zwölf": "12", "zwanzig": "20", "dreißig": "30"}


def quick_score(answer: str, reference: str) -> float:
    """Grobe Punktzahl 0–1 ohne Ægis-Pakete: Zahlen der Musterantwort getroffen (60 %) und Inhaltswörter (F1, 40 %).
    Reicht, um eigene Fehler des Modells zu erkennen (Selbstprüfung)."""
    def toks(text: str) -> list[str]:
        return [_NUM_WORDS.get(w, w) for w in _WORD.findall((text or "").lower()) if len(w) > 3 or w.isdigit()
                or w in _NUM_WORDS]

    a, r = toks(answer), toks(reference)
    if not a or not r:
        return 0.0
    pool, common = list(r), 0
    for w in a:
        if w in pool:
            pool.remove(w)
            common += 1
    f1 = 0.0 if not common else 2 * (common / len(a)) * (common / len(r)) / ((common / len(a)) + (common / len(r)))
    facts = {w for w in r if w.isdigit()}
    if not facts:
        return f1
    return 0.6 * len(facts & set(a)) / len(facts) + 0.4 * f1


def read_pairs(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def encode_pair(tokenizer, pair: dict, max_len: int):
    """(gewählt, abgelehnt) als (ids, labels) – gelernt bzw. verglichen wird nur die Antwort. ``None``, wenn eine
    Seite keine Antwort-Tokens innerhalb der Länge hat."""
    msgs = pair["messages"]
    prompt = tokenizer.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True)
    prompt = prompt["input_ids"] if isinstance(prompt, dict) else list(prompt)
    out = []
    for text in (pair["chosen"], pair["rejected"]):
        full = tokenizer.apply_chat_template(msgs + [{"role": "assistant", "content": text}], tokenize=True,
                                             add_generation_prompt=False)
        full = list(full["input_ids"] if isinstance(full, dict) else full)[:max_len]
        cut = min(len(prompt), len(full))
        labels = [-100] * cut + full[cut:]
        if not trainable(labels):
            return None
        out.append((full, labels))
    return out


def self_play(model, tokenizer, device, rows: list[dict], limit: int, threshold: float = 0.5) -> list[dict]:
    """Das Modell beantwortet Trainingsfragen selbst; wo es die Musterantwort verfehlt, entsteht ein Paar
    (Musterantwort gewählt, eigene Antwort abgelehnt). Läuft vor dem Training mit dem Ausgangsstand."""
    import torch

    model.eval()
    asked = wrong = 0
    pairs = []
    candidates = [r for r in rows if isinstance(r, dict) and not r.get("tools") and r["messages"]
                  and r["messages"][-1].get("role") == "assistant" and not r["messages"][-1].get("tool_calls")]
    random.Random(11).shuffle(candidates)
    for row in candidates[:max(0, limit)]:
        msgs, reference = row["messages"][:-1], str(row["messages"][-1].get("content") or "")
        ids = tokenizer.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt")
        ids = (ids["input_ids"] if isinstance(ids, dict) else ids).to(device)
        with torch.no_grad():
            result = model.generate(ids, attention_mask=torch.ones_like(ids), do_sample=False, use_cache=True,
                                    max_new_tokens=min(320, max(48, len(tokenizer(reference)["input_ids"]) * 2)),
                                    pad_token_id=tokenizer.pad_token_id)
        answer = tokenizer.decode(result[0][ids.shape[1]:], skip_special_tokens=True).strip()
        asked += 1
        if answer and quick_score(answer, reference) < threshold and answer.strip() != reference.strip():
            wrong += 1
            pairs.append({"messages": msgs, "chosen": reference, "rejected": answer, "kind": "eigener_fehler"})
        emit("selbstpruefung", asked=asked, wrong=wrong, total=min(limit, len(candidates)))
    model.train()
    return pairs


def as_thumbs(own: list[dict], rows: list[dict]) -> list[dict]:
    """The model's own wrong answers as thumbs down for KTO, each with an answer that belongs to another question."""
    others = [r["chosen"] for r in rows if r.get("up")] or [p["chosen"] for p in own]
    return [{"messages": p["messages"], "chosen": p["rejected"], "rejected": others[i % len(others)], "up": False,
             "kind": p["kind"]} for i, p in enumerate(own)]


def train_preference(job: dict) -> None:
    """Präferenztraining (DPO, ORPO, SimPO, KTO; Formeln in ``vorzug.py``): gelernt wird, die Musterantwort der abgelehnten
    vorzuziehen, plus ein Anteil normales Lernen der Musterantwort, damit nichts verlernt wird. Referenz (DPO, KTO) ist der
    Ausgangsstand, also der Vorgänger. Bei KTO steht in jedem Paar vorn die bewertete Antwort und hinten eine, die zu einer
    anderen Frage gehört (der Nullpunkt)."""
    import torch

    args = dict(job["args"])
    extra = dict(job.get("extra") or {})
    method = args.get("fine_tune_type") or "lora"
    if method == "full":
        raise SystemExit("Präferenztraining gibt es für LoRA und DoRA, nicht für Voll-Training.")
    seed = int(args.get("seed", 7))
    random.seed(seed)
    torch.manual_seed(seed)
    out_dir = args["adapter_path"]
    os.makedirs(out_dir, exist_ok=True)
    started = time.time()
    again = Resume(out_dir, args, extra)
    model, tokenizer, device, quantized, grad_ckpt = setup_model(args, extra, method)
    max_len = int(args.get("max_seq_length", 2048))
    vorzug = _neighbour("vorzug")
    if vorzug is None:
        raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (vorzug.py). Bitte aktualisieren.")
    cfg, ops = vorzug.settings(extra), vorzug.torch_ops()
    objective, beta, thumbs = cfg["objective"], cfg["beta"], cfg["objective"] == "kto"

    emit("phase", phase="daten")
    raw_train = read_pairs(os.path.join(args["data"], "pairs_train.jsonl"))
    raw_valid = read_pairs(os.path.join(args["data"], "pairs_valid.jsonl"))
    own = []
    if extra.get("self_play", True):
        emit("phase", phase="selbstpruefung")
        own = self_play(model, tokenizer, device, read_jsonl(os.path.join(args["data"], "train.jsonl")),
                        int(extra.get("self_play_max") or 40))
        own = as_thumbs(own, raw_train) if thumbs else own
    kinds: dict[str, int] = {}
    train_pairs, valid_pairs = [], []
    ups: dict[str, list] = {"train": [], "valid": []}
    for target, items in ((train_pairs, own + raw_train), (valid_pairs, raw_valid)):
        for pair in items:
            encoded = encode_pair(tokenizer, pair, max_len)
            if encoded:
                target.append(encoded)
                ups["train" if target is train_pairs else "valid"].append(1.0 if pair.get("up", True) else 0.0)
                if target is train_pairs:
                    kinds[pair.get("kind", "?")] = kinds.get(pair.get("kind", "?"), 0) + 1
    if not train_pairs:
        raise SystemExit("Keine Präferenz-Paare – das Modell beantwortet alle geprüften Fragen schon richtig.")

    loss_fn = LossComputer(model, int(extra.get("loss_chunk") or 0))
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0
    batch = max(1, min(int(args.get("batch_size", 1)), 4))
    weights = vorzug.thumb_weights(int(sum(ups["train"])), int(len(train_pairs) - sum(ups["train"])))

    def rows_of(items):
        ids, labels, mask = collate(items, pad, device)
        return loss_fn.per_row(model, ids, labels, mask)

    def logps(chunk):
        values, counts = rows_of([c for c, _ in chunk] + [r for _, r in chunk])
        n = len(chunk)
        return values[:n], values[n:], counts[:n], counts[n:]

    refs: dict[str, list] = {"train": [], "valid": []}
    if objective in vorzug.NEEDS_REFERENCE:
        emit("phase", phase="referenz")  # Referenz: der Ausgangsstand, einmal vorab (spart ein zweites Modell)
        model.eval()
        with torch.no_grad():
            for name, items in (("train", train_pairs), ("valid", valid_pairs)):
                for i in range(0, len(items), batch):
                    c, r, _, _ = logps(items[i:i + batch])
                    refs[name] += list(zip(c.tolist(), r.tolist()))
    model.train()

    def step_terms(items, name: str, idx):
        rc, rr = (torch.tensor([refs[name][i][side] for i in idx], device=device) if refs[name] else None
                  for side in (0, 1))
        if thumbs:
            with torch.no_grad():  # how far the model has drifted on answers that do not belong to the question
                drift = (rows_of([r for _, r in items])[0] - rr).mean().clamp(min=0)
            up = torch.tensor([ups[name][i] for i in idx], device=device)
            loss, right, margin = vorzug.thumb_terms(cfg, ops, rows_of([c for c, _ in items])[0], rc, up, drift)
            loss = loss * torch.where(up > 0.5, weights[0], weights[1])
        else:
            pc, pr, nc, nr = logps(items)
            loss, right, margin = vorzug.pair_terms(cfg, ops, pc, pr, nc, nr, rc, rr)
        return loss.mean(), right.mean(), margin.mean()

    def validate():
        if not valid_pairs:
            return float("nan"), None
        model.eval()
        total = acc = 0.0
        n = 0
        with torch.no_grad():
            for i in range(0, len(valid_pairs), batch):
                items = valid_pairs[i:i + batch]
                loss, right, _ = step_terms(items, "valid", range(i, i + len(items)))
                total += float(loss) * len(items)
                acc += float(right) * len(items)
                n += len(items)
        model.train()
        return total / max(1, n), acc / max(1, n)

    def step(idx, first: bool, share: int):
        items = [train_pairs[i] for i in idx]
        loss, right, margin = step_terms(items, "train", idx)
        if first:
            check_loss(loss)
        (loss / share).backward()
        return float(loss), float(right), float(margin), sum(len(c[0]) + len(r[0]) for c, r in items)

    learn(args, extra, again, model, loss_fn, started=started, device=device, quantized=quantized, count=len(train_pairs),
          batch=batch, step=step, validate=validate if valid_pairs else None,
          finger=lambda accum: again.tool.fingerprint(train_pairs, batch, accum, seed) if again.tool else "",
          technik={"objective": objective, "beta": beta, "pairs": len(train_pairs),
                   "thumbs_up": int(sum(ups["train"])) if thumbs else 0, "pair_kinds": kinds, "self_play_wrong": len(own)})


def learn(args: dict, extra: dict, again: Resume, model, loss_fn: LossComputer, *, started: float, device: str, quantized: bool,
          count: int, batch: int, step, validate, finger, technik: dict, news=None, keep_start: bool = False) -> None:
    """The steps of a preference or reward training, with checks, checkpoints and the best state.

    ``step(idx, first, share)`` works on the rows ``idx``, calls ``backward()`` for its ``share`` and returns loss, hit rate,
    distance and tokens; ``validate()`` returns loss and hit rate. ``news()`` adds fields to a report. ``keep_start``: if nothing
    was better than the state before the training, that state stays."""
    import torch

    out_dir = args["adapter_path"]
    lr = float(args.get("learning_rate", 1e-5))
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=lr)
    iters, schedule = again.iters, again.schedule
    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda s: lr_factor(s, iters, schedule, lr))
    accum = max(1, int(args.get("grad_accumulation_steps", 1)))
    report = max(1, int(args.get("steps_per_report", 10)))
    every = max(1, int(args.get("steps_per_eval", 50)))
    patience = int(extra.get("patience") or 0)
    keep_best = bool(extra.get("keep_best", True))
    best = again.restore(model, optimizer, scheduler)
    best_dir = os.path.join(out_dir, "best")

    def save(target: str) -> None:
        again.write(target, lambda folder: save_adapter(model, folder))

    emit("phase", phase="training", examples=count)
    emit("technik", chunked_loss=loss_fn.chunked, packing=False, token_norm=False, neftune=0.0, loraplus=0.0,
         **technik, **swap_info(model))
    value = acc = None
    if validate and not again.start:
        value, acc = validate()
        emit("val", iteration=0, loss=value, accuracy=acc, elapsed=time.time() - started)
        if keep_start and keep_best and value == value:
            best.update(loss=value, iteration=0, accuracy=acc)
            save(best_dir)
    stream = batches(count, batch, int(args.get("seed", 7)))
    again.position(stream, accum, finger(accum))
    window = {"loss": 0.0, "acc": 0.0, "margin": 0.0, "n": 0, "tokens": 0}
    window.update(again.begin(), start=time.time())
    stopped = by_user = False
    last_acc, breaks = None, _breaks(extra)
    save_every = max(1, int(args.get("save_every", 100)))
    last_save = time.time()
    it_done = [again.start]
    try:
        for it in range(again.start + 1, iters + 1):
            for _ in range(accum):
                loss, right, margin, tokens = step(next(stream), it == again.start + 1, accum)
                window["loss"] += loss
                window["acc"] += right
                window["margin"] += margin
                window["n"] += 1
                window["tokens"] += tokens
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad(set_to_none=True)
            if it % report == 0 or it == iters:
                n = max(1, window["n"])
                last_acc = window["acc"] / n
                emit("train", **again.at(it), loss=window["loss"] / n, lr=scheduler.get_last_lr()[0],
                     tokens_per_sec=window["tokens"] / max(1e-6, time.time() - window["start"]),
                     trained_tokens=0, peak_memory=torch.cuda.max_memory_allocated() / 1024 ** 3 if device == "cuda"
                     else 0.0, elapsed=time.time() - started, accuracy=last_acc, margin=window["margin"] / n,
                     **(news() if news else {}))
                window.update(loss=0.0, acc=0.0, margin=0.0, n=0, tokens=0, start=time.time())
            it_done[0] = it
            if finish_requested():
                raise Finished()
            if validate and (it % every == 0 or it == iters):
                value, acc = validate()
                emit("val", **again.at(it), loss=value, accuracy=acc, elapsed=time.time() - started)
                if value != value:  # NaN counts neither as better nor as worse
                    pass
                elif best["loss"] is None or value < best["loss"] - 1e-4:
                    best.update(loss=value, iteration=it, bad=0, accuracy=acc)
                    if keep_best:
                        save(best_dir)
                        emit("best", **again.at(it), loss=value)
                else:
                    best["bad"] += 1
                    if patience and best["bad"] >= patience:
                        raise StopTraining()
            pausing = bool(breaks) and it != iters and breaks.between()
            if pausing or (it % save_every == 0 or time.time() - last_save > CHECKPOINT_SECONDS) and it != iters:
                save(out_dir)
                again.save(it, model, optimizer, scheduler, best, {k: v for k, v in window.items() if k != "start"})
                last_save = time.time()
                emit("checkpoint", **again.at(it))
            if pausing:
                raise Paused()
    except StopTraining as exc:
        stopped = True
        by_user = isinstance(exc, Finished)
    chunked = loss_fn.chunked
    loss_fn.restore()
    used_best = keep_best and os.path.isdir(best_dir)
    if used_best:
        for name in os.listdir(best_dir):
            os.replace(os.path.join(best_dir, name), os.path.join(out_dir, name))
    else:
        save(out_dir)
    shutil.rmtree(best_dir, ignore_errors=True)
    _tidy_adapter_config(out_dir, args["model"])
    again.done()
    emit("done", adapter_path=out_dir, elapsed=time.time() - started, stopped_early=stopped,
         best_iteration=again.at(best["iteration"])["iteration"] if used_best else 0,
         best_loss=best["loss"] if used_best else None,
         device=device, quantized=quantized, finished_by_user=by_user, last_iteration=again.at(it_done[0])["iteration"],
         last_abs=it_done[0], best_abs=best["iteration"] if used_best else 0,
         technik={"chunked_loss": chunked, **technik, **({"kept_start": True} if used_best and not best["iteration"] else {}),
                  "accuracy": best.get("accuracy") if used_best else (acc if validate else last_acc)})


def save_adapter(model, folder: str) -> None:
    """Without ``save_embedding_layers`` peft asks huggingface.co at every checkpoint whether the vocabulary has grown, and
    waits for minutes when the PC is offline. Ægis never trains the embeddings."""
    extra = {"save_embedding_layers": False} if hasattr(model, "peft_config") else {}
    model.save_pretrained(folder, safe_serialization=True, **extra)


def setup_model(args: dict, extra: dict, method: str):
    """Basismodell laden und für LoRA/DoRA bzw. Voll-Training vorbereiten (auch mit dem Adapter des Vorgängers)."""
    path = ensure_model(args["model"])
    emit("phase", phase="laden")
    model, tokenizer, device, quantized = load_base(path, "" if method == "full" else extra.get("quantize", ""),
                                                   swap=int(extra.get("swap") or 0))
    total_layers = layer_count(model) or 1
    pattern = target_pattern(total_layers, int(args.get("num_layers", 16)), extra.get("targets") or "standard")
    grad_ckpt = bool(args.get("grad_checkpoint"))

    if method == "full":
        layer_re = re.compile(pattern.rsplit(r"\.(?:self_attn|mlp)", 1)[0] + r"\.")
        for name, param in model.named_parameters():
            param.requires_grad = bool(layer_re.match(name))
        if grad_ckpt:
            _checkpointing_on(model)
            model.enable_input_require_grads()
    else:
        from peft import LoraConfig, PeftModel, get_peft_model

        model = prepare_for_training(model, quantized, grad_ckpt)
        lora = args.get("lora_parameters") or {}
        rank = int(lora.get("rank", 8))
        resume = args.get("resume_adapter") or ""
        with lending(model):
            if resume and os.path.isdir(resume) and not _portable(resume):
                model = PeftModel.from_pretrained(model, resume, is_trainable=True)
            else:
                config = LoraConfig(r=rank, lora_alpha=float(lora.get("scale", 20.0)) * rank,
                                    lora_dropout=float(lora.get("dropout", 0.0)), target_modules=pattern, bias="none",
                                    task_type="CAUSAL_LM", use_dora=method == "dora")
                model = get_peft_model(model, config)
                if resume and os.path.isdir(resume):  # vom Mac übertragen: nach Schicht und Modul einsetzen
                    load_portable(model, resume)
    return model, tokenizer, device, quantized, grad_ckpt


def train(job: dict) -> None:
    import torch

    args = dict(job["args"])
    extra = dict(job.get("extra") or {})
    if (extra.get("objective") or "sft") != "sft":
        if extra["objective"] != "grpo":
            return train_preference(job)
        rewards = _neighbour("cuda_belohnung")
        if rewards is None:
            raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (cuda_belohnung.py). Bitte aktualisieren.")
        return rewards.train(sys.modules[__name__], job)
    method = args.get("fine_tune_type") or "lora"
    seed = int(args.get("seed", 7))
    random.seed(seed)
    torch.manual_seed(seed)
    out_dir = args["adapter_path"]
    os.makedirs(out_dir, exist_ok=True)
    started = time.time()
    again = Resume(out_dir, args, extra)
    model, tokenizer, device, quantized, grad_ckpt = setup_model(args, extra, method)

    emit("phase", phase="daten")
    max_len = int(args.get("max_seq_length", 2048))
    mask_prompt = bool(args.get("mask_prompt", True))
    ends, eos = end_ids(tokenizer), tokenizer.eos_token_id
    notes = {"eos_added": 0, "truncated": 0, "skipped": 0}
    pictures = _neighbour("cuda_bild").Pictures(ensure_model(args["model"]), tokenizer) if extra.get("bilder") else None

    def load(name: str) -> list[tuple[list[int], list[int]]]:
        out = []
        for row in read_jsonl(os.path.join(args["data"], f"{name}.jsonl")):
            ids, labels = encode(tokenizer, row, 10 ** 9, mask_prompt, pictures)
            truncated = len(ids) > max_len
            if getattr(ids, "bild", None) is not None:  # never cut through a picture; the answer already ends with its mark
                if truncated or not trainable(labels):
                    notes["skipped"] += 1
                else:
                    out.append((ids, labels))
                continue
            ids, labels = ids[:max_len], labels[:max_len]
            ids, labels, added = ensure_end(ids, labels, ends, eos, max_len, truncated)
            if not trainable(labels):  # nichts zu lernen (z. B. die Frage füllt schon alles) – gäbe NaN
                notes["skipped"] += 1
                continue
            notes["truncated"] += int(truncated)
            notes["eos_added"] += int(added)
            out.append((ids, labels))
        return out

    train_set, valid_set = load("train"), load("valid")
    if not train_set:
        raise SystemExit("Keine Trainingsbeispiele gefunden." if not notes["skipped"] else
                         "Kein Beispiel hat eine Antwort innerhalb der höchsten Länge – bitte längere Beispiele "
                         "erlauben oder kürzere Fragen verwenden.")
    if pictures is not None and not any(getattr(ids, "bild", None) is not None for ids, _ in train_set):
        raise SystemExit("Die Bildschirme der Beispiele fehlen. Ohne Bilder lernt das Modell keine Klickziele.")
    reading = pool = None
    if extra.get("vorwissen"):  # raw text first, then the examples (T15)
        tool = _neighbour("vorwissen")
        if tool is None:
            raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (vorwissen.py). Bitte aktualisieren.")
        reading = tool.Reading(extra["vorwissen"], args["data"], lambda t: list(tokenizer(t, add_special_tokens=False)["input_ids"]),
                               eos, max_len, again.iters)
        reading = reading if reading.steps else None
    pool = train_set + ([(b, b) for b in reading.blocks] if reading else [])
    emit("phase", phase="lesen" if reading and again.start < reading.steps else "training", examples=len(train_set))

    lr = float(args.get("learning_rate", 1e-5))
    decay = float(((args.get("optimizer_config") or {}).get("adamw") or {}).get("weight_decay", 0.0)) \
        if args.get("optimizer") == "adamw" else 0.0
    named = [(n, p) for n, p in model.named_parameters() if p.requires_grad]
    params = [p for _, p in named]
    loraplus = float(extra.get("loraplus") or 0.0) if method != "full" else 0.0
    if loraplus > 1:  # LoRA+ (Hayou u. a. 2024): die B-Matrizen lernen schneller als die A-Matrizen
        fast = [p for n, p in named if "lora_B" in n]
        slow = [p for n, p in named if "lora_B" not in n]
        groups = [{"params": slow, "lr": lr}, {"params": fast, "lr": lr * loraplus}] if fast else [{"params": params}]
    else:
        groups = [{"params": params}]
    optimizer = torch.optim.AdamW(groups, lr=lr, weight_decay=decay)
    iters, schedule = again.iters, again.schedule
    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda s: lr_factor(s, iters, schedule, lr))
    batch = max(1, int(args.get("batch_size", 1)))
    accum = max(1, int(args.get("grad_accumulation_steps", 1)))
    report = max(1, int(args.get("steps_per_report", 10)))
    every = max(1, int(args.get("steps_per_eval", 50)))
    save_every = max(1, int(args.get("save_every", 100)))
    val_batches = int(args.get("val_batches", -1))
    patience = int(extra.get("patience") or 0)
    keep_best = bool(extra.get("keep_best", True))
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0
    best = again.restore(model, optimizer, scheduler)
    best_dir = os.path.join(out_dir, "best")

    loss_fn = LossComputer(model, int(extra.get("loss_chunk") or 0))
    packing = bool(extra.get("packing")) and supports_packing() and pictures is None
    tech = {**({"bilder": sum(getattr(a, "bild", None) is not None for a, _ in train_set)} if pictures else {}), "chunked_loss": loss_fn.chunked, "packing": packing, "token_norm": True,
            "neftune": float(extra.get("neftune") or 0.0), "loraplus": loraplus if loraplus > 1 else 0.0, **swap_info(model), **notes}

    def seen(chunk) -> dict:
        return pictures.inputs(chunk, device) if pictures is not None else {}

    def forward(chunk):
        """(Verlustsumme, gelernte Tokens, echte Tokens, berechnete Plätze)"""
        real = sum(len(a) for a, _ in chunk)
        if packing:
            ids, labels, pos, computed = collate_packed(chunk, max_len, pad, device)
            total, count = loss_fn(model, ids, labels, pos=pos)
        else:
            ids, labels, mask = collate(chunk, pad, device)
            computed = ids.numel()
            total, count = loss_fn(model, ids, labels, mask=mask, more=seen(chunk))
        return total, count, real, computed

    def self_check() -> None:
        """Einmal vor dem Training: Liefern gestückelte Verlustberechnung und Packing dasselbe wie der klassische
        Weg? Wenn nicht (unbekanntes Modell, alte Bibliothek), schaltet Ægis die Technik ab statt falsch zu lernen."""
        nonlocal packing
        sample = sorted(train_set, key=lambda item: len(item[0]))[:2]
        model.eval()
        with torch.no_grad():
            if loss_fn.chunked:
                ids, labels, mask = collate(sample[:1], pad, device)
                more = seen(sample[:1])
                fast, n = loss_fn(model, ids, labels, mask=mask, more=more)
                head = loss_fn.owner.lm_head
                loss_fn.owner.lm_head = loss_fn.head
                for cfg in loss_fn._caps:  # noqa: SLF001
                    cfg.final_logit_softcapping = loss_fn.cap
                plain = float(model(input_ids=ids, attention_mask=mask, labels=labels, **more).loss) * n
                loss_fn.owner.lm_head = head
                for cfg in loss_fn._caps:  # noqa: SLF001
                    cfg.final_logit_softcapping = None
                if not math.isfinite(float(fast)) or abs(float(fast) - plain) > 0.02 * max(1.0, abs(plain)):
                    loss_fn.restore()
                    tech.update(chunked_loss=False, chunked_note=f"abgeschaltet (Abweichung {float(fast):.3f} statt "
                                                                 f"{plain:.3f})")
            if packing and len(sample) == 2:
                ids, labels, mask = collate(sample, pad, device)
                padded, _ = loss_fn(model, ids, labels, mask=mask)
                ids, labels, pos, _ = collate_packed(sample, max_len, pad, device)
                packed, _ = loss_fn(model, ids, labels, pos=pos)
                if not math.isfinite(float(packed)) or \
                        abs(float(packed) - float(padded)) > 0.02 * max(1.0, abs(float(padded))):
                    packing = False
                    tech.update(packing=False, packing_note=f"abgeschaltet (Abweichung {float(packed):.3f} statt "
                                                            f"{float(padded):.3f})")
        model.train()

    if loss_fn.chunked or packing:
        self_check()

    neft_hook = None
    if tech["neftune"] > 0:
        embeddings = model.get_input_embeddings()

        def noise(module, _inputs, output):
            if module.training:
                mag = neftune_scale(tech["neftune"], output.size(1), output.size(2))
                output = output + torch.zeros_like(output).uniform_(-mag, mag)
            return output

        neft_hook = embeddings.register_forward_hook(noise)

    def save(target: str) -> None:
        def store(folder: str) -> None:
            if method == "full":
                torch.save({n: p.detach().cpu() for n, p in model.named_parameters() if p.requires_grad},
                           os.path.join(folder, "trainable.pt"))
            else:
                save_adapter(model, folder)

        again.write(target, store)

    def validate() -> float:
        if not valid_set:
            return float("nan")
        model.eval()
        total, count = 0.0, 0
        with torch.no_grad():
            chunks = [valid_set[i:i + batch] for i in range(0, len(valid_set), batch)]
            for chunk in chunks if val_batches < 0 else chunks[:val_batches]:
                s, n, _, _ = forward(chunk)
                total += float(s)
                count += n
        model.train()
        return total / count if count else float("nan")

    def knows() -> float:
        """How surprising are texts from the knowledge bases that are never trained?"""
        model.eval()
        total, count = 0.0, 0
        with torch.no_grad():
            for block in reading.check:
                s, n, _, _ = forward([(block, block)])
                total, count = total + float(s), count + n
        model.train()
        return total / max(1, count)

    emit("technik", **tech)
    model.train()
    if reading and reading.check and not again.start:
        reading.report(emit, "start", knows())
    if valid_set and not again.start:  # ohne Prüfbeispiele gibt es keinen Ausgangswert (früher: NaN)
        emit("val", iteration=0, loss=validate(), elapsed=time.time() - started)
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    lengths = [len(a) for a, _ in train_set]
    stream = batches(len(train_set), batch, seed) if packing or batch == 1 else grouped_batches(lengths, batch, seed)
    if reading:
        stream = reading.before(stream, len(train_set), reading.steps * accum, batch, seed)
    again.position(stream, accum, again.tool.fingerprint(pool, batch, accum, seed, packing) if again.tool else "")
    window_sum, window_count, window_tokens, window_start, trained_tokens = 0.0, 0, 0, time.time(), 0
    real_all, computed_all, plain_all = 0, 0, 0
    kept = again.begin()
    if kept:
        window_sum, window_count = kept["sum"], kept["count"]
        trained_tokens, real_all, computed_all, plain_all = (kept[k] for k in ("trained", "real", "computed", "plain"))
    stopped = by_user = False
    last_save = last_alive = time.time()
    last_kept, breaks = -1, _breaks(extra)

    def keep(it: int) -> None:
        nonlocal last_kept
        exact = again.save(it, model, optimizer, scheduler, best, {
            "sum": window_sum, "count": window_count, "trained": trained_tokens, "real": real_all,
            "computed": computed_all, "plain": plain_all})
        if method != "full" or not exact:  # full training: the exact checkpoint already holds all weights
            save(out_dir)
        last_kept = it
        emit("checkpoint", **again.at(it))

    it_done = [again.start]

    def gather() -> list:
        chunks = [[pool[i] for i in next(stream)] for _ in range(accum)]
        if pictures is not None:  # drawn in the side thread while the card computes the step before
            for chunk in chunks:
                pictures.prepare(chunk)
        return chunks

    try:
        upcoming = gather()
        for it in range(again.start + 1, iters + 1):
            micro, upcoming = upcoming, gather() if it < iters else []
            step_tokens = max(1, sum(trainable(b) for chunk in micro for _, b in chunk))
            for chunk in step_packs(micro, max_len, batch) if packing and accum > 1 else micro:
                total, count, real, computed = forward(chunk)
                loss = total / step_tokens  # Mittel über alle gelernten Tokens des Schritts, nicht je Teil-Batch
                if it == again.start + 1:
                    check_loss(loss)
                loss.backward()
                window_sum += float(total)
                window_count += count
                window_tokens += real
                trained_tokens += real
                real_all += real
                computed_all += computed
                plain_all += len(chunk) * max(len(a) for a, _ in chunk)
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad(set_to_none=True)
            if it % report == 0 or it == iters:
                took = max(1e-6, time.time() - window_start)
                peak = torch.cuda.max_memory_allocated() / 1024 ** 3 if device == "cuda" else 0.0
                emit("train", **again.at(it), loss=window_sum / max(1, window_count), lr=scheduler.get_last_lr()[0],
                     tokens_per_sec=window_tokens / took, trained_tokens=trained_tokens, peak_memory=peak,
                     elapsed=time.time() - started, fill=round(real_all / max(1, computed_all), 3))
                window_sum, window_count, window_tokens, window_start = 0.0, 0, 0, time.time()
            it_done[0] = it
            if finish_requested():
                raise Finished()
            if reading and it == reading.steps:
                if reading.check:
                    reading.report(emit, "gelesen", knows())
                emit("phase", phase="training")
            if valid_set and (it % every == 0 or it == iters):
                value = validate()
                emit("val", **again.at(it), loss=value, elapsed=time.time() - started)
                if value != value or (reading and it <= reading.steps):  # NaN (overflow), or still reading: does not count
                    pass
                elif best["loss"] is None or value < best["loss"] - 1e-4:
                    best.update(loss=value, iteration=it, bad=0)
                    if keep_best:
                        save(best_dir)
                        emit("best", **again.at(it), loss=value)
                        if reading and reading.check:
                            best["texts"] = knows()
                else:
                    best["bad"] += 1
                    if patience and best["bad"] >= patience:
                        raise StopTraining()
            moment = time.time()
            if (it % save_every == 0 or moment - last_save > CHECKPOINT_SECONDS) and it != iters:
                keep(it)
                last_save = last_alive = time.time()
            elif it % report == 0:
                last_alive = moment
            elif moment - last_alive > ALIVE_SECONDS:
                emit("alive", **again.at(it))
                last_alive = moment
            if breaks and it != iters and breaks.between():
                if last_kept != it:
                    keep(it)
                raise Paused()
    except StopTraining as exc:
        stopped = True
        by_user = isinstance(exc, Finished)
        if by_user:
            emit("phase", phase="beenden")
    if neft_hook is not None:
        neft_hook.remove()
    used_best = keep_best and os.path.isdir(best_dir)
    if reading and reading.check and (not used_best or best.get("texts") is not None):
        reading.report(emit, "ergebnis", best["texts"] if used_best else knows())
    loss_fn.restore()  # der echte Ausgabekopf gehört zum gespeicherten Modell

    if method == "full":
        if used_best:
            state = torch.load(os.path.join(best_dir, "trainable.pt"), weights_only=True)
            model.load_state_dict(state, strict=False)
        if grad_ckpt:
            model.gradient_checkpointing_disable()
        model.config.use_cache = True
        model.save_pretrained(out_dir, safe_serialization=True)
        tokenizer.save_pretrained(out_dir)
    elif used_best:
        for name in os.listdir(best_dir):  # der beste geprüfte Stand wird das Ergebnis (gegen Überanpassung)
            os.replace(os.path.join(best_dir, name), os.path.join(out_dir, name))
    else:
        save(out_dir)
    shutil.rmtree(best_dir, ignore_errors=True)
    _tidy_adapter_config(out_dir, args["model"])
    again.done()
    tech.update(fill=round(real_all / max(1, computed_all), 3), fill_plain=round(real_all / max(1, plain_all), 3))
    emit("done", adapter_path=out_dir, elapsed=time.time() - started, stopped_early=stopped,
         best_iteration=again.at(best["iteration"])["iteration"] if used_best else 0,
         best_loss=best["loss"] if used_best else None,
         device=device, quantized=quantized, technik=tech, finished_by_user=by_user,
         last_iteration=again.at(it_done[0])["iteration"], last_abs=it_done[0],
         best_abs=best["iteration"] if used_best else 0)


def _portable(folder: str) -> bool:
    try:
        with open(os.path.join(folder, "adapter_config.json"), encoding="utf-8") as fh:
            return bool(json.load(fh).get("aegis_portable"))
    except (OSError, ValueError):
        return False


_LORA_FILE = re.compile(r"layers\.(\d+)\.(.+)\.(lora_[AB])\.weight$")
_LORA_PARAM = re.compile(r"layers\.(\d+)\.(.+)\.(lora_[AB])\.default\.weight$")


def load_portable(model, folder: str) -> int:
    """Einen übertragenen LoRA-Adapter (z. B. vom Mac) in das frisch angelegte PEFT-Modell laden – zugeordnet nach
    Schicht und Modul, damit unterschiedliche Namen der Modellhülle (Text- oder Bild-Text-Modell) keine Rolle spielen."""
    import torch
    from safetensors.torch import load_file

    wanted = {}
    for name, tensor in load_file(os.path.join(folder, "adapter_model.safetensors")).items():
        match = _LORA_FILE.search(name)
        if match:
            wanted[(int(match.group(1)), match.group(2), match.group(3))] = tensor
    loaded = 0
    for name, param in model.named_parameters():
        match = _LORA_PARAM.search(name)
        if not match:
            continue
        source = wanted.get((int(match.group(1)), match.group(2), match.group(3)))
        if source is None:
            continue
        if tuple(source.shape) != tuple(param.shape):
            raise SystemExit(f"Der übertragene Adapter passt nicht zu diesem Modell ({name}: {tuple(source.shape)} statt "
                             f"{tuple(param.shape)}). Rang und Schichten müssen gleich sein.")
        with torch.no_grad():
            param.copy_(source.to(device=param.device, dtype=param.dtype))
        loaded += 1
    if not loaded:
        raise SystemExit("Der übertragene Adapter passt nicht zu diesem Modell (keine passenden Schichten).")
    print(f"Übertragener Adapter geladen: {loaded} Gewichte", file=sys.stderr)
    return loaded


def portable_model(model, folder: str):
    """PEFT-Modell für einen übertragenen Adapter, gebaut aus dessen Rang, Skalierung, Modulen und Schichten."""
    from peft import LoraConfig, get_peft_model

    with open(os.path.join(folder, "adapter_config.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    config = LoraConfig(r=int(cfg.get("r", 8)), lora_alpha=float(cfg.get("lora_alpha", 16)), lora_dropout=0.0,
                        target_modules=list(cfg.get("target_modules") or []), bias="none", task_type="CAUSAL_LM",
                        layers_to_transform=list(cfg.get("layers_to_transform") or []) or None)
    model = get_peft_model(model, config)
    load_portable(model, folder)
    return model


def _tidy_adapter_config(folder: str, repo: str) -> None:
    """Im Adapter steht sonst der Cache-Pfad dieses PCs als Basismodell."""
    path = os.path.join(folder, "adapter_config.json")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg["base_model_name_or_path"] = repo if not os.path.isdir(repo) else os.path.basename(repo.rstrip("/\\"))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)


# --- Vorher/Nachher ------------------------------------------------------------------------------------------------
def encode_prompt(tokenizer, messages, tools=None, **more):
    """Question (with the offered tools) as the model gets it, up to where its answer begins; shape 1 × tokens."""
    ids = None
    if tools:
        try:
            ids = tokenizer.apply_chat_template(messages, tools=tools, add_generation_prompt=True,
                                                return_tensors="pt", **more)
        except Exception:  # noqa: BLE001 – Vorlage ohne Werkzeuge: als normale Frage
            ids = None
    if ids is None:
        ids = tokenizer.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt", **more)
    return ids["input_ids"] if isinstance(ids, dict) else ids


def compare(job: dict) -> None:
    import torch

    path = ensure_model(job["model"])
    method = job.get("method") or "lora"
    max_tokens = int(job.get("max_tokens", 220))
    tool_prompts = job.get("tool_prompts") or []
    klicks = job.get("klicks") or []  # screens with an instruction: where does the model click? (T16)
    clicked: dict[str, list[str]] = {}

    def click(model, tokenizer, device, label: str) -> None:
        pictures = _neighbour("cuda_bild").Pictures(path, tokenizer)
        clicked[label] = []
        for i, case in enumerate(klicks):
            text = tokenizer.apply_chat_template(pictures.place(case["messages"]), tokenize=True, add_generation_prompt=True)
            ids, _ = pictures.expand(list(text["input_ids"] if isinstance(text, dict) else text), None, case["bild"])
            row = torch.tensor([ids], device=device)
            with torch.no_grad():
                result = model.generate(row, attention_mask=torch.ones_like(row), max_new_tokens=60, do_sample=False,
                                        pad_token_id=tokenizer.pad_token_id, **pictures.inputs([(ids, None)], device))
            clicked[label].append(tokenizer.decode(result[0][len(ids):], skip_special_tokens=True).strip())
            emit("compare", which=label, index=len(job["prompts"]) + len(tool_prompts) + i)

    def generate(model, tokenizer, device, ids, limit: int) -> str:
        ids = ids.to(device)
        with torch.no_grad():
            result = model.generate(ids, attention_mask=torch.ones_like(ids), max_new_tokens=limit,
                                    do_sample=False, repetition_penalty=1.1, pad_token_id=tokenizer.pad_token_id)
        return tokenizer.decode(result[0][ids.shape[1]:], skip_special_tokens=True).strip()

    swap = int(job.get("swap") or 0)

    def together(model, tokenizer, device, prompts: list, limit: int) -> list[str]:
        """Swapped layers travel to the card once per word – so answer all questions at the same time."""
        width = max(p.shape[1] for p in prompts)
        ids = torch.full((len(prompts), width), tokenizer.pad_token_id, dtype=torch.long)
        mask = torch.zeros_like(ids)
        for row, p in enumerate(prompts):  # padded on the left: every answer starts at the same place
            ids[row, width - p.shape[1]:] = p[0]
            mask[row, width - p.shape[1]:] = 1
        with torch.no_grad():
            result = model.generate(ids.to(device), attention_mask=mask.to(device), max_new_tokens=limit,
                                    do_sample=False, repetition_penalty=1.1, pad_token_id=tokenizer.pad_token_id)
        return [tokenizer.decode(r[width:], skip_special_tokens=True).strip() for r in result]

    def answers(model, tokenizer, device, label: str) -> tuple[list[str], list[str]]:
        out, tools_out = [], []
        if klicks:
            click(model, tokenizer, device, label)
        if swap:
            total = len(job["prompts"]) + len(tool_prompts)
            for target, prompts, limit in (
                    (out, [encode_prompt(tokenizer, m) for m in job["prompts"]], min(max_tokens, 160)),
                    (tools_out, [encode_prompt(tokenizer, c["messages"], c.get("tools")) for c in tool_prompts], 120)):
                for start in range(0, len(prompts), 8):
                    target += together(model, tokenizer, device, prompts[start:start + 8], limit)
                    emit("compare", which=label, index=min(total, len(out) + len(tools_out)) - 1)
            return out, tools_out
        for i, messages in enumerate(job["prompts"]):
            out.append(generate(model, tokenizer, device, encode_prompt(tokenizer, messages), max_tokens))
            emit("compare", which=label, index=i)
        for i, case in enumerate(tool_prompts):  # Werkzeug-Prüffälle (seit 0.45): roher Text mit den Aufrufen
            tools_out.append(generate(model, tokenizer, device,
                                      encode_prompt(tokenizer, case["messages"], case.get("tools")), 200))
            emit("compare", which=label, index=len(job["prompts"]) + i)
        return out, tools_out

    emit("phase", phase="vergleich")
    model, tokenizer, device, _ = load_base(path, "" if method == "full" else job.get("quantize", ""), False, swap)
    model.eval()
    if method == "full":
        before, tools_before = answers(model, tokenizer, device, "vorher")
        del model
        if device == "cuda":
            torch.cuda.empty_cache()
        model, tokenizer, device, _ = load_base(job["adapter_path"], "", False)
        model.eval()
        after, tools_after = answers(model, tokenizer, device, "nachher")
    else:
        from peft import PeftModel

        with lending(model):
            model = PeftModel.from_pretrained(model, job["adapter_path"])
        model.eval()
        with model.disable_adapter():
            before, tools_before = answers(model, tokenizer, device, "vorher")
        after, tools_after = answers(model, tokenizer, device, "nachher")
    emit("done", before=before, after=after, tools_before=tools_before, tools_after=tools_after,
         klicks_before=clicked.get("vorher", []), klicks_after=clicked.get("nachher", []))


# --- Verschmelzen --------------------------------------------------------------------------------------------------
def fuse(job: dict) -> None:
    """LoRA/DoRA fest ins Basismodell einrechnen und als normale safetensors speichern (unquantisiert, Ollama
    quantisiert beim Import wieder auf 4 Bit).

    Seit T3 Datei für Datei (``cuda_gross.fuse``): Das Modell muss dafür nicht in die Grafikkarte passen – ein 14B-Modell
    hat in 16 Bit 30 GB. Nur wenn Basismodell und Adapter so nicht zusammenfinden, wird wie früher ganz geladen."""
    import torch

    emit("phase", phase="verschmelzen")
    path = ensure_model(job["model"])
    dest = job["out_path"]
    big = _neighbour("cuda_gross")
    if big is not None and os.path.isfile(os.path.join(job["adapter_path"], "adapter_model.safetensors")):
        try:
            info = big.fuse(path, job["adapter_path"], dest, lambda n, total: emit("fuse", done=n, total=total))
            size = sum(os.path.getsize(os.path.join(root, f)) for root, _, files in os.walk(dest) for f in files)
            emit("done", out_path=dest, bytes=size, streamed=True, **info)
            return
        except ValueError as exc:
            print(f"Merging file by file not possible ({exc}) – loading the model instead", file=sys.stderr)
            shutil.rmtree(dest, ignore_errors=True)
    from peft import PeftModel

    model, tokenizer, device, _ = load_base(path, "", False)
    if _portable(job["adapter_path"]):  # vom Mac übertragen: nach Schicht und Modul einsetzen
        model = portable_model(model, job["adapter_path"])
    else:
        model = PeftModel.from_pretrained(model, job["adapter_path"])
    model = model.merge_and_unload()
    model.config.use_cache = True
    if device == "cuda":
        model.to(torch.float16 if not torch.cuda.is_bf16_supported() else torch.bfloat16)
    model.save_pretrained(dest, safe_serialization=True)
    tokenizer.save_pretrained(dest)
    size = sum(os.path.getsize(os.path.join(root, f)) for root, _, files in os.walk(dest) for f in files)
    emit("done", out_path=dest, bytes=size)


def main() -> None:
    # Mit -I gilt PYTHONIOENCODING nicht – unter Windows wäre stdout sonst cp1252 und Umlaute brächen den Lauf ab
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    command, path = sys.argv[1], sys.argv[2]
    with open(path, encoding="utf-8") as fh:
        job = json.load(fh)
    try:
        {"train": train, "compare": compare, "fuse": fuse}[command](job)
    except SystemExit as exc:
        if exc.code not in (0, None):
            emit("error", message=str(exc.code))
        raise
    except Paused:
        emit("paused")
    except Exception as exc:  # noqa: BLE001 – der KI-Rechner zeigt die Meldung an
        emit("error", message=f"{type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
