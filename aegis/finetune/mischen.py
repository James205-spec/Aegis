"""Merge several finished LoRA trainings of the same base model into one adapter (roadmap T13).

Every training changes the weights of the base model by ``delta = scale · B·A``. Merging works on these changes, module by
module:

* ``linear``  weighted average. Exact: the factors are only put next to each other.
* ``slerp``   for two trainings: turn from one change towards the other instead of cutting the corner, so the result does not
              get weaker when the two point in different directions. Exact as well.
* ``ties``    keep only the largest changes of each training, let the trainings vote on the direction of every weight and
              average only those that agree (TIES, Yadav et al. 2023). Good for trainings on different subjects.
* ``dare``    drop a random part of the changes and scale up the rest before averaging (DARE, Yu et al. 2023).

``ties`` and ``dare`` leave a full matrix. It becomes a LoRA adapter again through a truncated SVD; ``kept`` in the report says
how much of the change survived that. The result is an ordinary PEFT adapter, so comparing, fusing, compressing and deploying
work like after any training. Only Python and numpy: this also runs on the Pi.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Callable

import numpy as np

from .adapters import _LAYER, AdapterError, read_safetensors, write_safetensors

KINDS = {
    "linear": {"label": "Durchschnitt", "text": "Mittelt die Änderungen aller Trainings. Einfach und genau."},
    "slerp": {"label": "SLERP", "text": "Dreht von einem Training zum anderen, statt abzukürzen. Nur für genau zwei."},
    "ties": {"label": "TIES", "text": "Behält je Training die stärksten Änderungen und lässt über die Richtung abstimmen. "
                                      "Gut für Trainings zu verschiedenen Themen."},
    "dare": {"label": "DARE", "text": "Lässt zufällig einen Teil der Änderungen weg und verstärkt den Rest. "
                                      "Hilft, wenn Trainings sich gegenseitig stören."},
}
MAX_SOURCES = 6
MAX_RANK = 64          # larger adapters gain little and make the way to the PC long
DENSITY = 0.5          # share of the changes that ``ties`` and ``dare`` keep
SAMPLE = 400_000       # weights looked at to find the size from which a change counts as large
CHUNK = 1024           # rows computed at once, so that the full matrices of all trainings never exist together
_SIDES = {"lora_A": 0, "lora_B": 1}


class Source:
    """One adapter: per module ``(down, up)`` with ``delta = up @ down`` (the scale already sits in ``down``)."""

    def __init__(self, folder: Path):
        cfg = json.loads((Path(folder) / "adapter_config.json").read_text(encoding="utf-8"))
        if cfg.get("use_dora"):
            raise AdapterError("DoRA-Trainings lassen sich nicht zusammenführen, nur LoRA.")
        self.rank = int(cfg.get("r", 8))
        self.base = str(cfg.get("base_model_name_or_path") or "")
        scale = float(cfg.get("lora_alpha", self.rank)) / self.rank
        weights, _ = read_safetensors(Path(folder) / "adapter_model.safetensors")
        found: dict[str, list] = {}
        for name, value in weights.items():
            parts = name.removesuffix(".weight").removesuffix(".default").rsplit(".", 1)
            if len(parts) == 2 and parts[1] in _SIDES and _LAYER.search(parts[0]) and value.ndim == 2:
                found.setdefault(parts[0], [None, None])[_SIDES[parts[1]]] = value
        # Both sides are needed; the part in front of ``layers.N`` differs between machines and does not matter
        self.modules = {_stem(k): (down * scale, up) for k, (down, up) in found.items() if down is not None and up is not None}
        self.names = {_stem(k): k for k in found}
        if not self.modules:
            raise AdapterError("Im Adapter wurden keine LoRA-Gewichte gefunden.")


def _stem(name: str) -> str:
    match = _LAYER.search(name)
    return f"layers.{match.group(1)}.{match.group(2)}"


def shares(weights: list[float] | None, count: int) -> list[float]:
    """Weights of the trainings, adding up to 1."""
    values = [float(w) for w in (weights or [1.0] * count)]
    if len(values) != count or not all(math.isfinite(v) and v >= 0 for v in values) or not sum(values) > 0:
        raise AdapterError("Bitte für jedes Training einen Anteil über 0 angeben.")
    return [v / sum(values) for v in values]


def _inner(a: tuple, b: tuple) -> float:
    """Inner product of two changes without building the full matrices."""
    return float(np.sum((a[1].T @ b[1]) * (a[0] @ b[0].T)))


def _factors(u: np.ndarray, s: np.ndarray, vt: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    root = np.sqrt(s)
    return (root[:, None] * vt).astype(np.float32), (u * root).astype(np.float32)


def _shorten(down: np.ndarray, up: np.ndarray, rank: int) -> tuple[np.ndarray, np.ndarray, float, float]:
    """The best ``rank`` for a change that already is a product: factors, energy kept, energy before."""
    qu, ru = np.linalg.qr(up)
    qd, rd = np.linalg.qr(down.T)
    u, s, vt = np.linalg.svd(ru @ rd.T, full_matrices=False)
    down, up = _factors(qu @ u[:, :rank], s[:rank], vt[:rank] @ qd.T)
    return down, up, float(np.sum(s[:rank] ** 2)), float(np.sum(s ** 2))


def _low_rank(rows: Callable[[int, int], np.ndarray], shape: tuple[int, int], start: np.ndarray, rank: int,
              rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Truncated SVD of a full matrix (randomised, two rounds of refinement). ``start``: directions of the sources – the
    result lies close to them, so few extra random ones are enough."""
    full = np.empty(shape, dtype=np.float32)
    for i in range(0, shape[0], CHUNK):
        full[i:i + CHUNK] = rows(i, min(shape[0], i + CHUNK))
    energy = float(np.vdot(full, full))
    extra = rng.standard_normal((shape[1], max(8, rank + 8 - start.shape[1])), dtype=np.float32)
    basis = np.linalg.qr(np.concatenate([start, extra], axis=1))[0]
    for _ in range(2):
        basis = np.linalg.qr(full.T @ np.linalg.qr(full @ basis)[0])[0]
    left = np.linalg.qr(full @ basis)[0]
    u, s, vt = np.linalg.svd(left.T @ full, full_matrices=False)
    down, up = _factors(left @ u[:, :rank], s[:rank], vt[:rank])
    return down, up, float(np.sum(s[:rank] ** 2)), energy


def _threshold(part: tuple, density: float, rng: np.random.Generator) -> float:
    """Size from which a change belongs to the largest ``density`` – from a sample of the weights."""
    down, up = part
    if up.shape[0] * down.shape[1] <= SAMPLE:
        return float(np.quantile(np.abs(up @ down), 1 - density))
    rows = rng.integers(0, up.shape[0], SAMPLE)
    cols = rng.integers(0, down.shape[1], len(rows))
    values = np.abs(np.einsum("ij,ij->i", up[rows], down[:, cols].T))
    return float(np.quantile(values, 1 - density))


def _merge_module(parts: list[tuple | None], weights: list[float], kind: str, density: float, rank: int,
                  rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, float, float]:
    used = [(p, w) for p, w in zip(parts, weights) if p is not None and w > 0]
    if len(used) == 1 or kind in ("linear", "slerp"):
        factor = [w for _, w in used]
        if kind == "slerp" and len(used) == 2:
            factor = _slerp(used[0][0], used[1][0], factor[1])
        down = np.concatenate([p[0] * f for (p, _), f in zip(used, factor)])
        up = np.concatenate([p[1] for p, _ in used], axis=1)
        if down.shape[0] <= rank:
            energy = max(0.0, _inner((down, up), (down, up)))
            return down, up, energy, energy
        return _shorten(down, up, rank)
    shape = (used[0][0][1].shape[0], used[0][0][0].shape[1])
    limits = [_threshold(p, density, rng) for p, _ in used] if kind == "ties" else []

    def rows(start: int, end: int) -> np.ndarray:
        deltas = [(p[1][start:end] @ p[0]) for p, _ in used]
        if kind == "dare":
            return sum(np.where(rng.random(d.shape, dtype=np.float32) < density, d * (w / density), 0).astype(np.float32)
                       for d, (_, w) in zip(deltas, used))
        kept = [np.where(np.abs(d) >= limit, d, 0) * w for d, limit, (_, w) in zip(deltas, limits, used)]
        direction = np.sign(sum(kept))
        total = np.zeros_like(kept[0])
        voices = np.zeros_like(kept[0])
        for d, (_, w) in zip(kept, used):
            agree = (np.sign(d) == direction) & (d != 0)
            total += np.where(agree, d, 0)
            voices += agree * np.float32(w)
        return total / np.maximum(voices, 1e-9)

    start = np.linalg.qr(np.concatenate([p[0] for p, _ in used]).T)[0].astype(np.float32)
    return _low_rank(rows, shape, start, rank, rng)


def _slerp(a: tuple, b: tuple, t: float) -> list[float]:
    """Factors of two changes on the arc between them (average for almost the same direction)."""
    size = math.sqrt(max(0.0, _inner(a, a)) * max(0.0, _inner(b, b)))
    cos = max(-1.0, min(1.0, _inner(a, b) / size)) if size > 0 else 1.0
    if abs(cos) > 0.9995:
        return [1 - t, t]
    angle = math.acos(cos)
    return [math.sin((1 - t) * angle) / math.sin(angle), math.sin(t * angle) / math.sin(angle)]


def merge(folders: list[Path], dest: Path, kind: str = "linear", weights: list[float] | None = None, density: float = DENSITY,
          strength: float = 1.0, rank: int = 0, seed: int = 7, on_step: Callable[[int, int], None] | None = None) -> dict:
    """Merge the PEFT adapters in ``folders`` into ``dest``. Returns what happened, for the page of the training."""
    if kind not in KINDS:
        raise AdapterError(f"Verfahren „{kind}“ gibt es nicht. Möglich: {', '.join(KINDS)}.")
    if not 2 <= len(folders) <= MAX_SOURCES:
        raise AdapterError(f"Zusammenführen geht mit 2 bis {MAX_SOURCES} Trainings.")
    if kind == "slerp" and len(folders) != 2:
        raise AdapterError("SLERP geht nur mit genau zwei Trainings.")
    part = shares(weights, len(folders))
    density, strength = min(1.0, max(0.05, float(density))), min(2.0, max(0.1, float(strength)))
    sources = [Source(f) for f in folders]
    stems = sorted({s for src in sources for s in src.modules}, key=lambda s: (int(s.split(".")[1]), s))
    for stem in stems:
        if len({(src.modules[stem][1].shape[0], src.modules[stem][0].shape[1]) for src in sources if stem in src.modules}) > 1:
            raise AdapterError("Diese Trainings gehören zu verschiedenen Basismodellen.")
    total = sum(src.rank for src in sources)
    rank = min(int(rank) or min(MAX_RANK, total if kind in ("linear", "slerp") else 2 * total), 256)
    out: dict[str, np.ndarray] = {}
    kept = energy = 0.0
    dots = np.zeros((len(sources), len(sources)))
    for i, stem in enumerate(stems):
        parts = [src.modules.get(stem) for src in sources]
        for a, first in enumerate(parts):
            for b in range(a, len(parts)):
                if first is not None and parts[b] is not None:
                    dots[a, b] += _inner(first, parts[b])
        down, up, stays, before = _merge_module(parts, part, kind, density, rank, np.random.default_rng([seed, i]))
        if not (np.isfinite(down).all() and np.isfinite(up).all()):
            raise AdapterError("Ein Adapter enthält ungültige Werte.")
        kept, energy = kept + stays, energy + before
        name = next(src.names[stem] for src in sources if stem in src.names)
        short = rank - down.shape[0]  # one rank for all modules: fill up with nothing
        out[f"{name}.lora_A.weight"] = np.pad(down * np.float32(strength), ((0, max(0, short)), (0, 0)))
        out[f"{name}.lora_B.weight"] = np.pad(up, ((0, 0), (0, max(0, short))))
        if on_step:
            on_step(i + 1, len(stems))
    _complete(out, stems)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    write_safetensors(dest / "adapter_model.safetensors", out, {"format": "pt"})
    layers = sorted({int(s.split(".")[1]) for s in stems})
    config = {"peft_type": "LORA", "task_type": "CAUSAL_LM", "r": rank, "lora_alpha": rank, "lora_dropout": 0.0, "bias": "none",
              "target_modules": sorted({s.rsplit(".", 1)[-1] for s in stems}), "layers_to_transform": layers,
              "base_model_name_or_path": next((s.base for s in sources if s.base), ""), "fan_in_fan_out": False,
              "use_dora": False, "aegis_portable": True, "aegis_merged": kind}
    (dest / "adapter_config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    sizes = np.sqrt(np.diag(dots))
    alike = [float(dots[a, b] / (sizes[a] * sizes[b])) for a in range(len(sources)) for b in range(a + 1, len(sources))
             if sizes[a] > 0 and sizes[b] > 0]
    return {"kind": kind, "weights": [round(w, 4) for w in part], "rank": rank, "modules": len(stems),
            "kept": round(kept / energy, 4) if energy > 0 else 1.0, "alike": round(sum(alike) / len(alike), 3) if alike else 0.0,
            "strength": strength, **({"density": density} if kind in ("ties", "dare") else {})}


def _complete(out: dict[str, np.ndarray], stems: list[str]) -> None:
    """Trainings of different depth: give every layer the same modules (without effect), as the workers expect."""
    shapes = {_stem(k.rsplit(".lora_", 1)[0]).split(".", 2)[2]: (k.rsplit(".lora_", 1)[0], out[k].shape,
                                                                 out[k.replace(".lora_A.", ".lora_B.")].shape)
              for k in list(out) if ".lora_A." in k}
    have = set(stems)
    for layer in sorted({s.split(".")[1] for s in stems}):
        for module, (name, down, up) in shapes.items():
            if f"layers.{layer}.{module}" not in have:
                full = _LAYER.sub(lambda m: m.group(0).replace(f"layers.{m.group(1)}.", f"layers.{layer}.", 1), name)
                out[f"{full}.lora_A.weight"] = np.zeros(down, dtype=np.float32)
                out[f"{full}.lora_B.weight"] = np.zeros(up, dtype=np.float32)


def suggest(count: int, same_data: bool) -> str:
    """Which recipe fits: variants of one dataset pull in the same direction, different subjects need a vote."""
    return "ties" if not same_data else "slerp" if count == 2 else "linear"
