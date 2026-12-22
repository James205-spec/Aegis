"""Preference training beyond DPO (roadmap T8): the losses of ORPO, SimPO and KTO, once for PyTorch and MLX.

Loaded by the two workers from the folder next to them, so standard library only; the few functions that differ between the
frameworks come in as ``ops`` (``torch_ops`` / ``mlx_ops``). All values are per row:

* ``pc``/``pr``  summed log probability of the preferred / the rejected answer, ``nc``/``nr`` their number of tokens,
* ``rc``/``rr``  the same sums before the training (the reference); only DPO and KTO need them.

What each one is good for:

=====  =====================================================  =============================================================
DPO    Rafailov et al. 2023, needs a reference                 sharpens a finished training
ORPO   Hong et al. 2024, no reference                          learns answers and preference in one go, also from the base model
SimPO  Meng et al. 2024, no reference, average per token       like DPO, but length does not count and the first pass is saved
KTO    Ethayarajh et al. 2024, single answers instead of pairs learns from plain thumbs up and thumbs down
=====  =====================================================  =============================================================
"""
from __future__ import annotations

from types import SimpleNamespace

OBJECTIVES = ("dpo", "orpo", "simpo", "kto")
NEEDS_REFERENCE = ("dpo", "kto")
DEFAULTS = {  # beta: strength; gamma: wanted distance; sft_weight: share of plain learning, so that nothing is unlearned
    "dpo": {"beta": 0.1, "sft_weight": 0.2},
    "orpo": {"beta": 0.1, "sft_weight": 1.0},
    "simpo": {"beta": 2.0, "gamma": 0.5, "sft_weight": 0.2},
    "kto": {"beta": 0.1, "sft_weight": 0.0},
}


def torch_ops() -> SimpleNamespace:
    import torch
    import torch.nn.functional as F

    return SimpleNamespace(logsigmoid=F.logsigmoid, sigmoid=torch.sigmoid, log=torch.log, expm1=torch.expm1,
                           atmost=lambda x, v: x.clamp(max=v), atleast=lambda x, v: x.clamp(min=v), where=torch.where,
                           number=lambda x: x.float())


def mlx_ops() -> SimpleNamespace:
    import mlx.core as mx
    import mlx.nn as nn

    return SimpleNamespace(logsigmoid=nn.log_sigmoid, sigmoid=mx.sigmoid, log=mx.log, expm1=mx.expm1,
                           atmost=mx.minimum, atleast=mx.maximum, where=mx.where, number=lambda x: x.astype(mx.float32))


def settings(extra: dict) -> dict:
    """Objective and its numbers from the job; missing ones get the values above."""
    objective = extra.get("objective") if extra.get("objective") in OBJECTIVES else "dpo"
    out = {"objective": objective, "gamma": 0.0, **DEFAULTS[objective]}
    for key in ("beta", "gamma", "sft_weight"):
        if extra.get(key) is not None:
            out[key] = float(extra[key])
    out["beta"] = out["beta"] or DEFAULTS[objective]["beta"]
    return out


def _log_odds(mean, ops):
    """log(p / (1 − p)) of the average token probability; just below certain, or the value is infinite."""
    mean = ops.atmost(mean, -1e-6)
    return mean - ops.log(-ops.expm1(mean))


def pair_terms(cfg: dict, ops, pc, pr, nc, nr, rc=None, rr=None):
    """(loss, preferred correctly 0/1, distance), each per pair."""
    nc, nr = ops.atleast(ops.number(nc), 1.0), ops.atleast(ops.number(nr), 1.0)
    good, bad = pc / nc, pr / nr
    plain = -good  # ordinary learning of the preferred answer
    if cfg["objective"] == "orpo":
        ratio = _log_odds(good, ops) - _log_odds(bad, ops)
        return cfg["sft_weight"] * plain - cfg["beta"] * ops.logsigmoid(ratio), ops.number(ratio > 0), good - bad
    if cfg["objective"] == "simpo":
        distance = good - bad
        loss = -ops.logsigmoid(cfg["beta"] * (distance - cfg["gamma"]))
        return loss + cfg["sft_weight"] * plain, ops.number(distance > 0), distance
    margin = (pc - rc) - (pr - rr)
    return -ops.logsigmoid(cfg["beta"] * margin) + cfg["sft_weight"] * plain, ops.number(margin > 0), margin


def thumb_terms(cfg: dict, ops, value, reference, up, drift):
    """KTO: single answers. ``up`` is 1 for thumbs up and 0 for thumbs down, ``drift`` how far the model has moved on
    answers that do not belong to the question (the zero point). (loss, right direction 0/1, gain in the right direction)."""
    gain = value - reference - drift
    signed = ops.where(up > 0.5, gain, -gain)
    return 1.0 - ops.sigmoid(cfg["beta"] * signed), ops.number(signed > 0), signed


def thumb_weights(ups: int, downs: int, most: float = 4.0) -> tuple[float, float]:
    """Both directions count the same in total; the rarer one weighs more, but at most ``most`` times."""
    if not ups or not downs:
        return 1.0, 1.0
    if ups >= downs:
        return 1.0, min(most, ups / downs)
    return min(most, downs / ups), 1.0
