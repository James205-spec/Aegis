"""Continue a PC training exactly where it stopped (roadmap T5) – after a crash, a reboot or a power cut.

Loaded by ``cuda_worker.py`` (see ``_neighbour``); only torch and the standard library. Until now a continued training
started from the adapter weights alone: the optimizer had forgotten its moments, the learning rate began a new warm-up and
the examples were shuffled anew. A checkpoint now holds everything the next step depends on:

- the trained weights in full precision, the optimizer and the learning-rate schedule,
- the state of all random generators (dropout, NEFTune),
- the position in the data (how many batches have been used) and what the data looked like,
- the best validated value so far.

It is one file, ``<adapter>/weiter/stand.pt``, written next to the old one and then swapped in with a single rename, so a
power cut while writing leaves the previous checkpoint intact. It contains numbers only, no examples in clear text, and
disappears when the training is finished.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil

FOLDER = "weiter"   # same name as in aegis/rechner/wache.py and mlx_worker.py
FILE = "stand.pt"
VERSION = 1


def path_of(adapter: str) -> str:
    return os.path.join(adapter, FOLDER, FILE)


def clear(adapter: str) -> None:
    shutil.rmtree(os.path.join(adapter, FOLDER), ignore_errors=True)


def fingerprint(*parts) -> str:
    """Same data, same settings? Only then the position in the data means anything."""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def flush(path: str) -> None:
    """Make sure a file really is on the disk (a rename may otherwise survive a power cut without its content)."""
    try:
        fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def replace_folder(source: str, target: str) -> None:
    """Move every file of ``source`` into ``target``, each one complete or not at all."""
    os.makedirs(target, exist_ok=True)
    for name in sorted(os.listdir(source)):
        flush(os.path.join(source, name))
        os.replace(os.path.join(source, name), os.path.join(target, name))
    shutil.rmtree(source, ignore_errors=True)


def _trained(model) -> dict:
    return {name: param for name, param in model.named_parameters() if param.requires_grad}


def size_of(model) -> int:
    """Bytes of a checkpoint: weights plus two moments per weight."""
    return 3 * sum(p.numel() * p.element_size() for p in _trained(model).values())


def save(adapter: str, model, optimizer, scheduler, **more) -> bool:
    """``False`` if there is no room on the disk (the training goes on, only without an exact checkpoint)."""
    import torch

    folder = os.path.join(adapter, FOLDER)
    os.makedirs(folder, exist_ok=True)
    if shutil.disk_usage(folder).free < size_of(model) * 1.2 + 1e9:
        return False
    state = {"version": VERSION, "weights": {n: p.detach().cpu() for n, p in _trained(model).items()},
             "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(),
             "random": random.getstate(), "torch": torch.get_rng_state(),
             "cuda": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else [], **more}
    target, fresh = path_of(adapter), path_of(adapter) + ".neu"
    torch.save(state, fresh)
    flush(fresh)
    os.replace(fresh, target)
    return True


def load(adapter: str) -> dict | None:
    """The last checkpoint – ``None`` if there is none or it can't be read."""
    import torch

    target = path_of(adapter)
    if not os.path.exists(target):
        return None
    try:
        state = torch.load(target, map_location="cpu", weights_only=True)
    except Exception:  # noqa: BLE001 – damaged file: Ægis falls back to the adapter weights
        return None
    return state if isinstance(state, dict) and state.get("version") == VERSION else None


def fits(state: dict, model) -> bool:
    """Does the checkpoint belong to a model of this shape (same layers, rank and method)?"""
    mine, saved = _trained(model), state.get("weights") or {}
    return set(mine) == set(saved) and all(mine[n].shape == saved[n].shape for n in mine)


def restore(state: dict, model, optimizer, scheduler) -> None:
    import torch

    with torch.no_grad():
        for name, param in _trained(model).items():
            param.copy_(state["weights"][name].to(param.device, param.dtype))
    optimizer.load_state_dict(state["optimizer"])
    scheduler.load_state_dict(state["scheduler"])


def restore_random(state: dict) -> None:
    """Last thing before the first step – building the model has used the generators, too."""
    import torch

    version, numbers, gauss = state["random"]
    random.setstate((version, tuple(numbers), gauss))
    torch.set_rng_state(state["torch"])
    if state.get("cuda") and torch.cuda.is_available() and len(state["cuda"]) == torch.cuda.device_count():
        torch.cuda.set_rng_state_all(state["cuda"])
