"""Läuft NICHT im Ægis-Prozess, sondern mit dem Python der Feintuning-Werkzeuge (eigene Umgebung mit mlx-lm).

    python -I mlx_worker.py train   auftrag.json
    python -I mlx_worker.py compare auftrag.json
    python -I mlx_worker.py export  auftrag.json   (Adapter → PEFT für Ollama)
    python -I mlx_worker.py fuse    auftrag.json   (Adapter + Basismodell → eigenständiges Modell)

Gibt Fortschritt als Zeilen ``@@AEGIS {json}`` auf stdout aus; alles andere (Ausgaben von mlx-lm) ignoriert Ægis
bis auf die letzten Zeilen bei einem Fehler. Nur Standardbibliothek + mlx/mlx-lm, kein Import aus Ægis.
"""
from __future__ import annotations

import json
import os
import sys
import time
import types

MARK = "@@AEGIS "


def _finite(value):
    """NaN/Unendlich → None: gültiges JSON für Ægis (ein NaN legte vor 0.42 die Feintuning-Seite lahm)."""
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    return value


def emit(event: str, **data) -> None:
    data = {k: _finite(v) for k, v in data.items()}
    sys.stdout.write(MARK + json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _hf_laden():
    return _neighbour("hf_laden")


def _neighbour(name: str):
    """``<name>.py`` neben diesem Worker laden – ohne den Ordner in ``sys.path`` zu legen (dort liegen z. B.
    ``evaluate.py`` und ``dataset.py``, die gleichnamige Pakete verdecken würden). ``None``, wenn sie fehlt."""
    import importlib.util

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"aegis_{name}", path) if os.path.exists(path) else None
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


class StopTraining(Exception):
    """Frühes Stoppen: Der Prüfwert wird seit mehreren Prüfungen nicht mehr besser."""


# Vorzeitig beenden (seit 0.64): Legt Ægis diese Datei in den Auftragsordner (Arbeitsordner dieses Workers), hört das
# Training bei der nächsten Fortschrittsmeldung auf und speichert seinen Stand – danach vergleicht, verschmilzt und
# stellt Ægis wie gewohnt bereit. Gleicher Name wie in aegis/rechner/wache.py (kein Import aus Ægis).
FINISH_FILE = "beenden"
CHECKPOINT_SECONDS = 10 * 60  # spätestens so oft ein Zwischenstand (zusätzlich zu save_every von mlx-lm)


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


# --- Continue exactly (roadmap T5) -----------------------------------------------------------------------------------
STATE_FOLDER = "weiter"  # same name as in cuda_weiter.py and aegis/rechner/wache.py


def _put(path: str, store) -> None:
    """Write a file completely or not at all: next to the target first, then one rename (survives a power cut)."""
    fresh = os.path.join(os.path.dirname(path), "neu-" + os.path.basename(path))
    store(fresh)
    try:
        with open(fresh, "rb+") as fh:
            os.fsync(fh.fileno())
    except OSError:
        pass
    os.replace(fresh, path)


class Resume:
    """Checkpoint with everything the next step depends on: trained weights, optimizer (moments, step for the learning-
    rate schedule), random state (dropout), position in the data and the best value so far. One file
    ``<adapter>/weiter/stand.safetensors``, numbers only, no examples; removed when the training is finished.

    ``extra["weiter"]`` comes from Ægis: ``{"resume", "offset", "iters", "lr_schedule"}``. Without an exact checkpoint the
    training goes on from the last adapter with the right step count, schedule and data position."""

    def __init__(self, out_dir: str, args: dict, extra: dict):
        import shutil

        plan = dict(extra.get("weiter") or {})
        self.folder = os.path.join(out_dir, STATE_FOLDER)
        self.path = os.path.join(self.folder, "stand.safetensors")
        self.out_dir = out_dir
        self.wanted = bool(plan.get("resume"))
        self.offset = int(plan.get("offset") or 0) if self.wanted else 0
        self.iters = max(1, int(plan.get("iters") or 0) or int(args.get("iters") or 100))
        self.schedule = plan.get("lr_schedule") if plan else args.get("lr_schedule")
        self.weights: dict = {}
        self.info: dict = {}
        self.data, self.told = "", False
        if self.wanted:
            self._load()
        else:
            shutil.rmtree(self.folder, ignore_errors=True)
        if self.info and int(self.info.get("iters") or 0) != self.iters:
            self.weights, self.info = {}, {}
        self.exact = bool(self.info)
        self.start = int(self.info["iteration"]) if self.info else min(self.offset, self.iters - 1)
        last = os.path.join(out_dir, "adapters.safetensors")
        if self.wanted and not self.info and os.path.exists(last):
            args["resume_adapter_file"] = last
        args["lr_schedule"] = self.schedule

    def _load(self) -> None:
        import mlx.core as mx

        if not os.path.exists(self.path):
            return
        try:
            self.weights, meta = mx.load(self.path, return_metadata=True)
            self.info = json.loads(meta["aegis"])
        except Exception:  # noqa: BLE001 – damaged file: go on from the adapter
            self.weights, self.info = {}, {}

    def at(self, it: int) -> dict:
        return {"iteration": it - self.offset, "abs": it} if self.wanted else {"iteration": it}

    def restore(self, model, optimizer, accum: int = 1) -> None:
        """Directly before the first step."""
        import mlx.core as mx
        from mlx.utils import tree_flatten, tree_unflatten

        if self.info:
            mine = dict(tree_flatten(model.trainable_parameters()))
            saved = {k[2:]: v for k, v in self.weights.items() if k.startswith("p.")}
            if set(mine) != set(saved) or any(mine[k].shape != saved[k].shape for k in mine):
                self.weights, self.info, self.exact = {}, {}, False
                self.start = min(self.offset, self.iters - 1)
        if self.info:
            model.load_weights(list(saved.items()), strict=False)
            optimizer.state = tree_unflatten([(k[2:], v) for k, v in self.weights.items() if k.startswith("o.")])
            high, low = (int(x) for x in self.weights["random"].tolist())
            mx.random.seed(high << 32 | low)  # the generator's key is exactly these two halves of the seed
            mx.eval(model.parameters(), optimizer.state)
        elif self.start:  # the schedule goes on instead of warming up again
            optimizer.state["step"] = mx.array(self.start // max(1, accum), mx.uint64)
        self.weights = {}

    def check(self, data: str) -> int:
        """Batches to skip: all that were used already, if the data is still the same."""
        self.data = data
        same = not self.info or self.info.get("data") == data
        self.exact = self.exact and same
        if self.wanted:
            emit("resumed", **self.at(self.start), exact=self.exact, data=same)
        return self.start if same else 0

    def save(self, it: int, model, optimizer, best: dict, **more) -> bool:
        import shutil

        import mlx.core as mx
        from mlx.utils import tree_flatten

        out = {f"p.{k}": v for k, v in tree_flatten(model.trainable_parameters())}
        size = sum(v.nbytes for v in out.values()) * 3
        os.makedirs(self.folder, exist_ok=True)
        if shutil.disk_usage(self.folder).free < size * 1.2 + 1e9:
            if not self.told:
                self.told = True
                emit("note", text="Zu wenig freier Speicherplatz für genaue Zwischenstände.")
            return False
        out.update({f"o.{k}": v for k, v in tree_flatten(optimizer.state)})
        out["random"] = mx.random.state[0]
        info = json.dumps({"iteration": it, "iters": self.iters, "best": best, "data": self.data, **more})
        _put(self.path, lambda path: mx.save_safetensors(path, out, metadata={"aegis": info}))
        return True

    def done(self) -> None:
        import shutil

        shutil.rmtree(self.folder, ignore_errors=True)


def fingerprint(*parts) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def steady_batches(original, seed: int, skip: int):
    """The batches of mlx-lm in an order that depends only on ``seed`` and the round, starting after ``skip`` batches.
    Validation always sees the same batches, so its values can be compared with each other."""
    import numpy as np

    def one_round(number: int, args: tuple, kwargs: dict):
        stream = iter(original(*args, **{**kwargs, "loop": False}))
        np.random.seed((seed * 1009 + number) % 2 ** 32)
        try:
            first = next(stream)  # mlx-lm shuffles here
        except StopIteration:
            return
        yield first
        yield from stream

    def batches(*args, loop=False, **kwargs):
        if not loop:
            yield from one_round(0, args, kwargs)
            return
        data = kwargs.get("dataset", args[0] if args else [])
        size = int(kwargs.get("batch_size", args[1] if len(args) > 1 else 1))
        per_round = max(1, len(data) // max(1, size))
        number, left = skip // per_round, skip % per_round
        while True:
            for batch in one_round(number + 1, args, kwargs):
                if left:
                    left -= 1
                    continue
                yield batch
            number += 1

    return batches


TARGETS = {
    "attention": ["self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj", "self_attn.o_proj"],
    "alle": ["self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj", "self_attn.o_proj",
             "mlp.gate_proj", "mlp.up_proj", "mlp.down_proj"],
}


def train(job: dict) -> None:
    from mlx_lm import lora
    from mlx_lm.tuner.callbacks import TrainingCallback

    extra = dict(job.get("extra") or {})
    if (extra.get("objective") or "sft") != "sft":
        if extra["objective"] != "grpo":
            return train_preference(job)
        rewards = _neighbour("mlx_belohnung")
        if rewards is None:
            raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (mlx_belohnung.py). Bitte aktualisieren.")
        return rewards.train(sys.modules[__name__], job)
    args = dict(lora.CONFIG_DEFAULTS)
    args.update(job["args"])
    args["train"] = True
    again = Resume(args["adapter_path"], args, extra)
    args["iters"] = again.iters - again.start
    accum = max(1, int(args.get("grad_accumulation_steps") or 1))
    targets = extra.get("targets") or ""
    if targets in TARGETS and args.get("lora_parameters") is not None:
        args["lora_parameters"] = dict(args["lora_parameters"], keys=TARGETS[targets])
    args = types.SimpleNamespace(**args)
    started = time.time()
    patience = int(extra.get("patience") or 0)
    keep_best = bool(extra.get("keep_best", True))
    best = {"loss": None, "iteration": 0, "bad": 0, **(again.info.get("best") or {})}
    holder: dict = {}

    def store(name: str) -> None:
        from mlx.utils import tree_flatten
        import mlx.core as mx

        weights = dict(tree_flatten(holder["model"].trainable_parameters()))
        _put(os.path.join(args.adapter_path, name), lambda path: mx.save_safetensors(path, weights))

    save_every = max(1, int(getattr(args, "save_every", 100) or 100))
    args.save_every = 10 ** 9  # Ægis stores checkpoints itself (below): complete or not at all, and with the optimizer
    marks = {"saved": time.time(), "checkpoint": again.start, "iteration": again.start,
             "tokens": int(again.info.get("tokens") or 0)}

    def save_now(it: int, tokens: int) -> None:
        store("adapters.safetensors")
        if holder.get("optimizer") is not None:
            again.save(it, holder["model"], holder["optimizer"], best, tokens=tokens)
        marks.update(saved=time.time(), checkpoint=it)
        emit("checkpoint", **again.at(it))

    breaks = _breaks(extra)

    class Report(TrainingCallback):
        def on_train_loss_report(self, info: dict) -> None:
            rel = int(info.get("iteration") or 0)
            it, tokens = rel + again.start, marks["tokens"] + int(info.get("trained_tokens", 0))
            marks["iteration"] = it
            emit("train", **again.at(it), loss=float(info.get("train_loss", 0)),
                 lr=float(info.get("learning_rate", 0)), tokens_per_sec=float(info.get("tokens_per_second", 0)),
                 trained_tokens=tokens, peak_memory=float(info.get("peak_memory", 0)), elapsed=time.time() - started)
            due = it - marks["checkpoint"] >= save_every or time.time() - marks["saved"] > CHECKPOINT_SECONDS
            whole = it < again.iters and rel % accum == 0 and "model" in holder  # not in the middle of a gathered step
            pausing = whole and bool(breaks) and breaks.between()
            if whole and (due or pausing):
                save_now(it, tokens)
            if pausing:
                raise Paused()
            if finish_requested():
                raise Finished()

        def on_val_loss_report(self, info: dict) -> None:
            loss = float(info.get("val_loss", 0))
            rel = int(info.get("iteration") or 0)
            it = rel + again.start
            if rel <= 0 and again.start:  # measured before the interruption already
                return
            emit("val", **again.at(it), loss=loss, elapsed=time.time() - started)
            if it <= 0 or loss != loss or (reading and it <= reading.steps):  # still reading (T15), Ausgangswert vor dem ersten Schritt bzw. ungültiger Wert (NaN)
                return
            if best["loss"] is None or loss < best["loss"] - 1e-4:
                best.update(loss=loss, iteration=it, bad=0)
                if keep_best and "model" in holder:
                    store("best_adapters.safetensors")
                    emit("best", **again.at(it), loss=loss)
                    if reading and reading.check:
                        best["texts"] = _surprise(holder["model"], reading.check)
            else:
                best["bad"] += 1
                if patience and best["bad"] >= patience:
                    raise StopTraining()

    args.model = ensure_model(args.model)
    emit("phase", phase="laden")
    model, tokenizer = lora.load(args.model, tokenizer_config={"trust_remote_code": False})
    holder["model"] = model
    layers = len(getattr(model, "layers", []) or getattr(getattr(model, "model", None), "layers", []) or [])
    if layers and args.num_layers > layers:
        args.num_layers = layers  # „Gründlich“ (alle bzw. 16 Schichten) auch bei kleinen Modellen
    if args.num_layers < 0 and layers:
        args.num_layers = layers
    emit("phase", phase="daten")
    train_set, valid_set, _ = lora.load_dataset(args, tokenizer)
    reading = _reading(extra, args, tokenizer, again.iters)
    emit("phase", phase="lesen" if reading and again.start < reading.steps else "training", examples=len(train_set))
    stopped = by_user = False
    original, tuner_batches = lora.train, _mlx_batches()

    def steady_train(*a, **kw):
        """mlx-lm builds model and optimizer itself – this is the moment to put the checkpoint back."""
        holder["optimizer"] = optimizer = kw.get("optimizer")
        again.restore(model, optimizer, accum)
        marks.update(checkpoint=again.start, iteration=again.start)
        rows = [str(train_set[i]) for i in range(len(train_set))] + (reading.blocks if reading else [])
        skip = again.check(fingerprint(rows, args.batch_size, args.max_seq_length, args.seed))
        kw["args"].iters = args.iters = again.iters - again.start
        if tuner_batches is not None:
            kw["iterate_batches"] = steady_batches(tuner_batches, int(args.seed or 0), max(0, skip - reading.steps) if reading else skip)
            if reading:
                kw["iterate_batches"] = _read_first(kw["iterate_batches"], reading, model, int(args.batch_size), int(args.seed or 0),
                                                    skip, again.start)
        return original(*a, **kw)

    if reading and tuner_batches is None:
        reading = None
        emit("note", text="Diese Fassung von mlx-lm kann nicht vorab lesen. Bitte die Trainingswerkzeuge aktualisieren.")
    lora.train = steady_train
    try:
        lora.train_model(args, model, train_set, valid_set, Report())
    except StopTraining as exc:
        stopped = True
        by_user = isinstance(exc, Finished)
    finally:
        lora.train = original
    final = os.path.join(args.adapter_path, "adapters.safetensors")
    best_file = os.path.join(args.adapter_path, "best_adapters.safetensors")
    used_best = False
    if keep_best and os.path.exists(best_file):
        # Der beste geprüfte Stand wird das Ergebnis – nicht zwingend der letzte (Überanpassung)
        os.replace(best_file, final)
        used_best = True
    elif stopped:
        from mlx.utils import tree_flatten
        import mlx.core as mx

        mx.save_safetensors(final, dict(tree_flatten(model.trainable_parameters())))
    if reading and reading.check and (not used_best or best.get("texts") is not None):
        reading.report(emit, "ergebnis", best["texts"] if used_best else _surprise(model, reading.check))
    again.done()
    emit("done", adapter_path=args.adapter_path, elapsed=time.time() - started, stopped_early=stopped,
         best_iteration=again.at(best["iteration"])["iteration"] if used_best else 0,
         best_loss=best["loss"] if used_best else None, finished_by_user=by_user,
         last_iteration=again.at(marks["iteration"])["iteration"], last_abs=marks["iteration"],
         best_abs=best["iteration"] if used_best else 0)


def _reading(extra: dict, args, tokenizer, iters: int):
    """Raw text that is read before the examples (roadmap T15), or ``None``."""
    if not extra.get("vorwissen"):
        return None
    tool = _neighbour("vorwissen")
    if tool is None:
        raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (vorwissen.py). Bitte aktualisieren.")
    plain = getattr(tokenizer, "_tokenizer", tokenizer)
    reading = tool.Reading(extra["vorwissen"], args.data, lambda t: list(plain.encode(t, add_special_tokens=False)),
                           plain.eos_token_id, args.max_seq_length, iters)
    return reading if reading.steps else None


def _surprise(model, blocks: list[list[int]]) -> float:
    """Mean loss on texts that are never trained."""
    import mlx.core as mx
    import mlx.nn as nn

    was = model.training
    model.eval()
    total = count = 0
    for block in blocks:
        ids = mx.array([block])
        logits = model(ids[:, :-1])
        logits = getattr(logits, "logits", logits)
        total += nn.losses.cross_entropy(logits.astype(mx.float32), ids[:, 1:], reduction="sum").item()
        count += len(block) - 1
    model.train(was)
    return total / max(1, count)


def _read_first(lessons, reading, model, size: int, seed: int, skip: int, start: int):
    """Batches of raw text up to ``reading.steps``, then the examples. The switch happens between two training steps, so the
    model can be asked right there how well it knows the texts."""
    import mlx.core as mx
    import numpy as np

    def batches(*args, loop=False, **kwargs):
        if loop and start < reading.steps:
            if reading.check and not start:
                reading.report(emit, "start", _surprise(model, reading.check))
            stream = reading.batches(size, seed, min(skip, reading.steps))
            for _ in range(start, reading.steps):
                blocks = [reading.blocks[i] for i in next(stream)]
                rows = np.zeros((size, max(len(b) for b in blocks)), np.int32)
                for row, block in zip(rows, blocks):
                    row[:len(block)] = block
                yield mx.array(rows), mx.array([[0, len(b)] for b in blocks])
            if reading.check:
                reading.report(emit, "gelesen", _surprise(model, reading.check))
            emit("phase", phase="training")
        yield from lessons(*args, loop=loop, **kwargs)

    return batches


def _mlx_batches():
    """The batch function of mlx-lm, if this version lets us pass our own."""
    import inspect

    try:
        from mlx_lm.tuner import trainer

        return trainer.iterate_batches if "iterate_batches" in inspect.signature(trainer.train).parameters else None
    except (ImportError, AttributeError, ValueError):
        return None


# --- Präferenztraining (DPO, seit 0.55) -----------------------------------------------------------------------------
_NUM_WORDS = {"zwei": "2", "drei": "3", "vier": "4", "fünf": "5", "sechs": "6", "sieben": "7", "acht": "8",
              "neun": "9", "zehn": "10", "elf": "11", "zwölf": "12", "zwanzig": "20", "dreißig": "30"}


def quick_score(answer: str, reference: str) -> float:
    """Wie im PC-Worker: Zahlen der Musterantwort (60 %) und Inhaltswörter (F1, 40 %), 0–1."""
    import re

    def toks(text: str) -> list[str]:
        return [_NUM_WORDS.get(w, w) for w in re.findall(r"[\wäöüß]+", (text or "").lower())
                if len(w) > 3 or w.isdigit() or w in _NUM_WORDS]

    a, r = toks(answer), toks(reference)
    if not a or not r:
        return 0.0
    pool, common = list(r), 0
    for w in a:
        if w in pool:
            pool.remove(w)
            common += 1
    f1 = 0.0 if not common else 2 * common / (len(a) + len(r))
    facts = {w for w in r if w.isdigit()}
    return f1 if not facts else 0.6 * len(facts & set(a)) / len(facts) + 0.4 * f1


def _read(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def as_thumbs(own: list[dict], rows: list[dict]) -> list[dict]:
    """The model's own wrong answers as thumbs down for KTO, each with an answer that belongs to another question."""
    others = [r["chosen"] for r in rows if r.get("up")] or [p["chosen"] for p in own]
    return [{"messages": p["messages"], "chosen": p["rejected"], "rejected": others[i % len(others)], "up": False,
             "kind": p["kind"]} for i, p in enumerate(own)]


def load_lora(args: dict, extra: dict):
    """Base model with trainable LoRA or DoRA matrices, with the adapter of the previous training if there is one."""
    from mlx_lm import lora
    from mlx_lm.tuner.utils import linear_to_lora_layers

    lora_params = dict(args.get("lora_parameters") or {"rank": 8, "scale": 20.0, "dropout": 0.0})
    if (extra.get("targets") or "") in TARGETS:
        lora_params["keys"] = TARGETS[extra["targets"]]

    path = ensure_model(args["model"])
    emit("phase", phase="laden")
    model, tokenizer = lora.load(path, tokenizer_config={"trust_remote_code": False})
    layers = len(getattr(model, "layers", []) or [])
    num_layers = int(args.get("num_layers") or 16)
    num_layers = layers if num_layers < 0 or num_layers > layers else num_layers
    model.freeze()
    linear_to_lora_layers(model, num_layers, lora_params, use_dora=args.get("fine_tune_type") == "dora")
    if args.get("resume_adapter_file"):
        model.load_weights(args["resume_adapter_file"], strict=False)
    return model, tokenizer, num_layers, lora_params


def train_preference(job: dict) -> None:
    """Präferenztraining auf dem Mac (DPO, ORPO, SimPO, KTO; Formeln in ``vorzug.py``): gelernt wird, die Musterantwort der
    abgelehnten vorzuziehen, plus ein Anteil normales Lernen der Musterantwort. Referenz (DPO, KTO) ist der Ausgangsstand,
    also der Adapter des Vorgängers. Eigene Schleife mit mlx – mlx-lm selbst kennt das nicht. Bei KTO steht in jedem Paar
    vorn die bewertete Antwort und hinten eine, die zu einer anderen Frage gehört (der Nullpunkt)."""
    import random

    import mlx.core as mx
    import mlx.nn as nn
    from mlx_lm import generate, lora
    from mlx_lm.sample_utils import make_sampler

    extra = dict(job.get("extra") or {})
    args = dict(lora.CONFIG_DEFAULTS)
    args.update(job["args"])
    method = args.get("fine_tune_type") or "lora"
    if method == "full":
        raise SystemExit("Präferenztraining gibt es für LoRA und DoRA, nicht für Voll-Training.")
    started = time.time()
    vorzug = _neighbour("vorzug")
    if vorzug is None:
        raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (vorzug.py). Bitte aktualisieren.")
    cfg, ops = vorzug.settings(extra), vorzug.mlx_ops()
    objective, beta, thumbs = cfg["objective"], cfg["beta"], cfg["objective"] == "kto"
    max_len = int(args.get("max_seq_length") or 2048)
    seed = int(args.get("seed") or 7)
    mx.random.seed(seed)
    out_dir = args["adapter_path"]
    os.makedirs(out_dir, exist_ok=True)
    again = Resume(out_dir, args, extra)

    model, tokenizer, num_layers, lora_params = load_lora(args, extra)

    emit("phase", phase="daten")
    raw_train = _read(os.path.join(args["data"], "pairs_train.jsonl"))
    raw_valid = _read(os.path.join(args["data"], "pairs_valid.jsonl"))
    own: list[dict] = []
    if extra.get("self_play", True):
        emit("phase", phase="selbstpruefung")
        model.eval()
        rows = [r for r in _read(os.path.join(args["data"], "train.jsonl"))
                if not r.get("tools") and r["messages"] and r["messages"][-1].get("role") == "assistant"
                and not r["messages"][-1].get("tool_calls")]
        random.Random(11).shuffle(rows)
        limit = min(int(extra.get("self_play_max") or 40), len(rows))
        sampler = make_sampler(temp=0.0)
        for i, row in enumerate(rows[:limit]):
            msgs, reference = row["messages"][:-1], str(row["messages"][-1].get("content") or "")
            prompt = tokenizer.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
            answer = generate(model, tokenizer, prompt=prompt, sampler=sampler,
                              max_tokens=min(320, max(48, len(tokenizer.encode(reference)) * 2))).strip()
            if answer and quick_score(answer, reference) < 0.5 and answer != reference.strip():
                own.append({"messages": msgs, "chosen": reference, "rejected": answer, "kind": "eigener_fehler"})
            emit("selbstpruefung", asked=i + 1, wrong=len(own), total=limit)
        own = as_thumbs(own, raw_train) if thumbs else own

    def encode(pair: dict):
        prompt = list(tokenizer.apply_chat_template(pair["messages"], add_generation_prompt=True, tokenize=True))
        out = []
        for text in (pair["chosen"], pair["rejected"]):
            full = list(tokenizer.apply_chat_template(pair["messages"] + [{"role": "assistant", "content": text}],
                                                      tokenize=True))[:max_len]
            cut = min(len(prompt), len(full))
            if len(full) - cut < 1 or len(full) < 2:
                return None
            out.append((full, cut))
        return out

    kinds: dict[str, int] = {}
    train_pairs, valid_pairs = [], []
    ups: dict[str, list] = {"train": [], "valid": []}
    for target, items in ((train_pairs, own + raw_train), (valid_pairs, raw_valid)):
        for pair in items:
            enc = encode(pair)
            if enc:
                target.append(enc)
                ups["train" if target is train_pairs else "valid"].append(1.0 if pair.get("up", True) else 0.0)
                if target is train_pairs:
                    kinds[pair.get("kind", "?")] = kinds.get(pair.get("kind", "?"), 0) + 1
    if not train_pairs:
        raise SystemExit("Keine Präferenz-Paare – das Modell beantwortet alle geprüften Fragen schon richtig.")

    def arrays(items):
        """Erst alle vorderen, dann alle hinteren Antworten in einer Batch: Eingaben, Ziele, Maske der Antwort-Tokens."""
        seqs = [c for c, _ in items] + [r for _, r in items]
        width = max(len(ids) for ids, _ in seqs)
        inp, tgt, msk = [], [], []
        for ids, cut in seqs:
            padded = ids + [0] * (width - len(ids))
            inp.append(padded[:-1])
            tgt.append(padded[1:])
            msk.append([1.0 if cut - 1 <= j < len(ids) - 1 else 0.0 for j in range(width - 1)])
        return mx.array(inp), mx.array(tgt), mx.array(msk)

    def logps(mdl, inp, tgt, msk):
        logits = mdl(inp).astype(mx.float32)
        nll = nn.losses.cross_entropy(logits, tgt, reduction="none")
        return -(nll * msk).sum(axis=1), msk.sum(axis=1)

    weights = vorzug.thumb_weights(int(sum(ups["train"])), int(len(train_pairs) - sum(ups["train"])))

    def terms(mdl, inp, tgt, msk, rc, rr, up):
        n = up.shape[0]
        if thumbs:
            strange, _ = logps(mdl, inp[n:], tgt[n:], msk[n:])  # drift on answers that do not belong to the question
            drift = mx.stop_gradient(mx.maximum((strange - rr).mean(), 0.0))
            values, _ = logps(mdl, inp[:n], tgt[:n], msk[:n])
            loss, right, margin = vorzug.thumb_terms(cfg, ops, values, rc, up, drift)
            loss = loss * mx.where(up > 0.5, weights[0], weights[1])
        else:
            values, counts = logps(mdl, inp, tgt, msk)
            loss, right, margin = vorzug.pair_terms(cfg, ops, values[:n], values[n:], counts[:n], counts[n:], rc, rr)
        return loss.mean(), right.mean(), margin.mean()

    batch = max(1, min(int(args.get("batch_size") or 1), 4))
    refs: dict[str, list] = {"train": [], "valid": []}
    if objective in vorzug.NEEDS_REFERENCE:
        emit("phase", phase="referenz")
    model.eval()
    for name, items in (("train", train_pairs), ("valid", valid_pairs)):
        if objective not in vorzug.NEEDS_REFERENCE:
            refs[name] = [(0.0, 0.0)] * len(items)  # not used by these losses
            continue
        for i in range(0, len(items), batch):
            chunk = items[i:i + batch]
            values, _ = logps(model, *arrays(chunk))
            mx.eval(values)
            refs[name] += list(zip(values[:len(chunk)].tolist(), values[len(chunk):].tolist()))

    def ref_arrays(name, idx):
        rows = [refs[name][i] for i in idx]
        return mx.array([r[0] for r in rows]), mx.array([r[1] for r in rows]), mx.array([ups[name][i] for i in idx])

    def validate():
        if not valid_pairs:
            return float("nan"), None
        model.eval()
        total = acc = 0.0
        for i in range(0, len(valid_pairs), batch):
            chunk = valid_pairs[i:i + batch]
            loss, right, _ = terms(model, *arrays(chunk), *ref_arrays("valid", range(i, i + len(chunk))))
            total += float(loss) * len(chunk)
            acc += float(right) * len(chunk)
        model.train()
        return total / len(valid_pairs), acc / len(valid_pairs)

    gradient = nn.value_and_grad(model, terms)

    def step(idx):
        chunk = [train_pairs[i] for i in idx]
        (loss, right, margin), grads = gradient(model, *arrays(chunk), *ref_arrays("train", idx))
        return grads, loss, right, margin, sum(len(c[0]) + len(r[0]) for c, r in chunk)

    learn(args, extra, again, model, started=started, num_layers=num_layers, lora_params=lora_params, count=len(train_pairs), batch=batch,
          step=step, validate=validate if valid_pairs else None, data=fingerprint(train_pairs, batch, seed),
          technik={"objective": objective, "beta": beta, "pairs": len(train_pairs),
                   "thumbs_up": int(sum(ups["train"])) if thumbs else 0, "pair_kinds": kinds, "self_play_wrong": len(own)})


def learn(args: dict, extra: dict, again: Resume, model, *, started: float, num_layers: int, lora_params: dict, count: int,
          batch: int, step, validate, data: str, technik: dict, news=None, keep_start: bool = False) -> None:
    """The steps of a preference or reward training, with checks, checkpoints and the best state (like ``learn`` in
    ``cuda_worker.py``). ``step(idx)`` returns gradients, loss, hit rate, distance and tokens."""
    import random

    import mlx.core as mx
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from mlx_lm.tuner.utils import build_schedule

    out_dir, method = args["adapter_path"], args.get("fine_tune_type") or "lora"

    def save(name: str) -> None:
        weights = dict(tree_flatten(model.trainable_parameters()))
        _put(os.path.join(out_dir, name), lambda path: mx.save_safetensors(path, weights))

    config = {k: v for k, v in args.items() if isinstance(v, (str, int, float, bool, list, dict, type(None)))}
    config.update(num_layers=num_layers, lora_parameters=lora_params, fine_tune_type=method)
    with open(os.path.join(out_dir, "adapter_config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)

    iters = again.iters
    lr = build_schedule(args["lr_schedule"]) if args.get("lr_schedule") else float(args.get("learning_rate") or 1e-5)
    # Rewards are noisy: like on the PC with bias correction (without it the first steps are three times as large) and a limit
    steady = {"bias_correction": True} if technik.get("objective") == "grpo" else {}
    optimizer = optim.Adam(learning_rate=lr, **steady)
    report = max(1, int(args.get("steps_per_report") or 10))
    every = max(1, int(args.get("steps_per_eval") or 50))
    patience = int(extra.get("patience") or 0)
    keep_best = bool(extra.get("keep_best", True))
    best = {"loss": None, "iteration": 0, "bad": 0, "accuracy": None, **(again.info.get("best") or {})}
    emit("phase", phase="training", examples=count)
    emit("technik", chunked_loss=False, packing=False, token_norm=False, neftune=0.0, loraplus=0.0, **technik)
    value = acc = None
    if validate and not again.start:
        value, acc = validate()
        emit("val", iteration=0, loss=value, accuracy=acc, elapsed=time.time() - started)
        if keep_start and keep_best and value == value:
            best.update(loss=value, iteration=0, accuracy=acc)
            save("best_adapters.safetensors")
    model.train()
    rng = random.Random(int(args.get("seed") or 7))
    order: list[int] = []

    def pick() -> list[int]:
        if len(order) < batch:
            fresh = list(range(count))
            rng.shuffle(fresh)
            order.extend(fresh)
        chosen = order[:batch]
        del order[:batch]
        return chosen

    again.restore(model, optimizer)
    for _ in range(again.check(data)):
        pick()
    window = {"loss": 0.0, "acc": 0.0, "margin": 0.0, "n": 0, "tokens": 0, "start": time.time()}
    window.update(again.info.get("window") or {})
    stopped = by_user = False
    last_acc = None
    save_every = max(1, int(args.get("save_every") or 100))
    last_save = [time.time()]
    it_done = [again.start]
    breaks = _breaks(extra)
    try:
        for it in range(again.start + 1, iters + 1):
            idx = pick()
            grads, loss, right, margin, tokens = step(idx)
            if steady:
                grads, _ = optim.clip_grad_norm(grads, 1.0)
            optimizer.update(model, grads)
            mx.eval(model.parameters(), optimizer.state)
            window["loss"] += float(loss)
            window["acc"] += float(right)
            window["margin"] += float(margin)
            window["n"] += 1
            window["tokens"] += tokens
            if it % report == 0 or it == iters:
                n = max(1, window["n"])
                last_acc = window["acc"] / n
                emit("train", **again.at(it), loss=window["loss"] / n, lr=float(optimizer.learning_rate),
                     tokens_per_sec=window["tokens"] / max(1e-6, time.time() - window["start"]), trained_tokens=0,
                     peak_memory=mx.get_peak_memory() / 1e9 if hasattr(mx, "get_peak_memory") else 0.0,
                     elapsed=time.time() - started, accuracy=last_acc, margin=window["margin"] / n,
                     **(news() if news else {}))
                window.update(loss=0.0, acc=0.0, margin=0.0, n=0, tokens=0, start=time.time())
            it_done[0] = it
            if finish_requested():
                raise Finished()
            if validate and (it % every == 0 or it == iters):
                value, acc = validate()
                emit("val", **again.at(it), loss=value, accuracy=acc, elapsed=time.time() - started)
                if value != value:
                    pass
                elif best["loss"] is None or value < best["loss"] - 1e-4:
                    best.update(loss=value, iteration=it, bad=0, accuracy=acc)
                    if keep_best:
                        save("best_adapters.safetensors")
                        emit("best", **again.at(it), loss=value)
                else:
                    best["bad"] += 1
                    if patience and best["bad"] >= patience:
                        raise StopTraining()
            pausing = bool(breaks) and it != iters and breaks.between()
            if pausing or (it % save_every == 0 or time.time() - last_save[0] > CHECKPOINT_SECONDS) and it != iters:
                save("adapters.safetensors")
                again.save(it, model, optimizer, best, window={k: v for k, v in window.items() if k != "start"})
                last_save[0] = time.time()
                emit("checkpoint", **again.at(it))
            if pausing:
                raise Paused()
    except StopTraining as exc:
        stopped = True
        by_user = isinstance(exc, Finished)
    final = os.path.join(out_dir, "adapters.safetensors")
    best_file = os.path.join(out_dir, "best_adapters.safetensors")
    used_best = keep_best and os.path.exists(best_file)
    if used_best:
        os.replace(best_file, final)
    else:
        save("adapters.safetensors")
    again.done()
    emit("done", adapter_path=out_dir, elapsed=time.time() - started, stopped_early=stopped,
         best_iteration=again.at(best["iteration"])["iteration"] if used_best else 0,
         best_loss=best["loss"] if used_best else None, finished_by_user=by_user,
         last_iteration=again.at(it_done[0])["iteration"], last_abs=it_done[0],
         best_abs=best["iteration"] if used_best else 0,
         technik={"chunked_loss": False, **technik, **({"kept_start": True} if used_best and not best["iteration"] else {}),
                  "accuracy": best["accuracy"] if used_best else (acc if validate else last_acc)})


def compare(job: dict) -> None:
    """Dieselben Fragen an das Basismodell und an das feingetunte Modell – für den Vorher/Nachher-Vergleich.
    ``tool_prompts`` (seit 0.45): Werkzeug-Prüffälle [{messages, tools}] – die Chat-Vorlage bekommt die Werkzeuge,
    zurück kommt der rohe Text (Ægis liest die Aufrufe daraus selbst, siehe toolcalls.py)."""
    from mlx_lm import generate, load
    from mlx_lm.sample_utils import make_sampler

    sampler = make_sampler(temp=0.2)
    tool_prompts = job.get("tool_prompts") or []

    def render(tokenizer, messages, tools=None) -> str:
        if tools:
            try:
                return tokenizer.apply_chat_template(messages, tools=tools, add_generation_prompt=True, tokenize=False)
            except Exception:  # noqa: BLE001 – Vorlage ohne Werkzeuge: als normale Frage
                pass
        return tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)

    def answers(model, tokenizer, label: str) -> tuple[list[str], list[str]]:
        out, tools_out = [], []
        for i, messages in enumerate(job["prompts"]):
            text = generate(model, tokenizer, prompt=render(tokenizer, messages),
                            max_tokens=job.get("max_tokens", 220), sampler=sampler)
            out.append(text.strip())
            emit("compare", which=label, index=i)
        for i, case in enumerate(tool_prompts):
            text = generate(model, tokenizer, prompt=render(tokenizer, case["messages"], case.get("tools")),
                            max_tokens=200, sampler=sampler)
            tools_out.append(text.strip())
            emit("compare", which=label, index=len(job["prompts"]) + i)
        return out, tools_out

    model, tokenizer = load(job["model"])
    before, tools_before = answers(model, tokenizer, "vorher")
    del model
    model, tokenizer = load(job["model"], adapter_path=job["adapter_path"])
    after, tools_after = answers(model, tokenizer, "nachher")
    emit("done", before=before, after=after, tools_before=tools_before, tools_after=tools_after)


def export(job: dict) -> None:
    """MLX-Adapter → PEFT-Format, das Ollama als ADAPTER annimmt.

    MLX speichert ``…q_proj.lora_a`` (Eingang × Rang) und ``lora_b`` (Rang × Ausgang) und rechnet
    y = x + scale·(x·A)·B. PEFT erwartet ``base_model.model.…q_proj.lora_A.weight`` (Rang × Eingang),
    ``lora_B.weight`` (Ausgang × Rang) und skaliert mit lora_alpha / r – also alpha = scale · r.
    """
    import mlx.core as mx

    src = job["adapter_path"]
    with open(os.path.join(src, "adapter_config.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    params = cfg.get("lora_parameters") or {}
    rank = int(params.get("rank", 8))
    scale = float(params.get("scale", 20.0))
    weights = mx.load(os.path.join(src, "adapters.safetensors"))
    out: dict = {}
    targets: set[str] = set()
    for name, value in weights.items():
        if name.endswith(".lora_a"):
            stem, kind = name[: -len(".lora_a")], "lora_A"
        elif name.endswith(".lora_b"):
            stem, kind = name[: -len(".lora_b")], "lora_B"
        else:
            continue
        if not stem.startswith("model."):
            stem = "model." + stem
        targets.add(stem.rsplit(".", 1)[-1])
        out[f"base_model.model.{stem}.{kind}.weight"] = mx.transpose(value).astype(mx.float16)
    if not out:
        raise SystemExit("Im Adapter wurden keine LoRA-Gewichte gefunden.")
    dest = job["out_path"]
    os.makedirs(dest, exist_ok=True)
    mx.save_safetensors(os.path.join(dest, "adapter_model.safetensors"), out, metadata={"format": "pt"})
    peft = {"peft_type": "LORA", "task_type": "CAUSAL_LM", "r": rank, "lora_alpha": scale * rank,
            "lora_dropout": float(params.get("dropout", 0.0)), "bias": "none", "target_modules": sorted(targets),
            "base_model_name_or_path": job.get("base_model", ""), "fan_in_fan_out": False}
    with open(os.path.join(dest, "adapter_config.json"), "w", encoding="utf-8") as fh:
        json.dump(peft, fh, indent=2)
    emit("done", out_path=dest, tensors=len(out), targets=sorted(targets))


def fuse(job: dict) -> None:
    """Adapter (LoRA, DoRA oder Voll-Training) fest ins Basismodell einrechnen und als normale safetensors speichern.

    Ollama importiert solche Ordner als eigenständiges Modell und quantisiert sie dabei wieder auf 4 Bit – der Weg für
    Familien, deren Adapter Ollama nicht annimmt (Qwen, Gemma 3), sowie für DoRA und Voll-Training."""
    from mlx.utils import tree_unflatten
    from mlx_lm.utils import dequantize_model, load, save

    emit("phase", phase="verschmelzen")
    model, tokenizer, config = load(job["model"], adapter_path=job["adapter_path"], return_config=True)
    fused = [(n, m.fuse(dequantize=True)) for n, m in model.named_modules() if hasattr(m, "fuse")]
    if fused:
        model.update_modules(tree_unflatten(fused))
    model = dequantize_model(model)
    config.pop("quantization", None)
    config.pop("quantization_config", None)
    dest = job["out_path"]
    save(dest, job["model"], model, tokenizer, config, donate_model=True)  # each weight file frees its memory
    size = sum(os.path.getsize(os.path.join(root, f)) for root, _, files in os.walk(dest) for f in files)
    emit("done", out_path=dest, bytes=size, layers=len(fused))


def main() -> None:
    command, path = sys.argv[1], sys.argv[2]
    with open(path, encoding="utf-8") as fh:
        job = json.load(fh)
    try:
        {"train": train, "compare": compare, "export": export, "fuse": fuse}[command](job)
    except Paused:
        emit("paused")
    except Exception as exc:  # noqa: BLE001 – Ægis zeigt die Meldung an
        emit("error", message=f"{type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
