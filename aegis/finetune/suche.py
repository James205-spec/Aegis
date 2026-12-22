"""Hyper-parameter search of the autopilot (roadmap T18): Bayesian optimization with a time budget, standard library only.

A Gaussian process learns from the trial runs so far how many points learning rate, rank and length are worth, and how sure that
is. The next trial goes where the expected improvement per second is highest (like Optuna's GP sampler). Trials that are still
running count with their predicted score, so Mac and PC never compute the same corner twice.

``x``: {"factor": learning rate ÷ planned one, "rank": LoRA rank, "length": share of the planned steps}.
"""
from __future__ import annotations

import math
import random
from typing import Any

FACTORS = (1 / 8, 8.0)     # learning rate, compared with the planned one
SHORTEST = 0.1             # share of the main training
ENOUGH = 0.5               # below so many expected points another trial is not worth it
FIRST = 3                  # trials with fixed settings before the model decides
SAME = 1.0                 # closer than this (points) counts as equal: then the planned settings win
SCALES = {"factor": (0.15, 0.3, 0.6), "rank": (0.5, 1.0, 3.0), "length": (0.35, 0.8, 3.0)}


def value(score: float | None, loss: float | None, first_loss: float | None) -> float | None:
    """Points of a trial. The test questions decide; the validation loss tells settings with equal scores apart."""
    gain = 100 * (1 - loss / first_loss) if loss is not None and first_loss else 0.0
    if score is None:
        return gain if loss is not None else None
    return score + max(-5.0, min(5.0, gain / 10))


def _solve(a: list[list[float]], b: list[float]) -> tuple[list[list[float]], list[float]]:
    """Cholesky factor of ``a`` and the solution of ``a·x = b``."""
    n = len(a)
    low = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            rest = a[i][j] - sum(low[i][k] * low[j][k] for k in range(j))
            low[i][j] = math.sqrt(max(rest, 1e-10)) if i == j else rest / low[j][j]
    y = _forward(low, b)
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (y[i] - sum(low[k][i] * x[k] for k in range(i + 1, n))) / low[i][i]
    return low, x


def _forward(low: list[list[float]], b: list[float]) -> list[float]:
    out: list[float] = []
    for i, row in enumerate(low):
        out.append((b[i] - sum(row[k] * out[k] for k in range(i))) / row[i])
    return out


class Model:
    """Gaussian process with a Matérn 5/2 kernel; length scales by marginal likelihood."""

    def __init__(self, points: list[tuple[float, ...]], values: list[float], noise: float):
        self.points = points
        self.mean = sum(values) / len(values)
        rest = [v - self.mean for v in values]
        spread = sum(r * r for r in rest) / len(rest)
        self.signal = max(spread, 4 * noise * noise, 4.0)
        best = None
        for a in SCALES["factor"]:
            for b in SCALES["rank"]:
                for c in SCALES["length"]:
                    scales = (a, b, c)
                    matrix = [[self._kernel(p, q, scales) + (noise * noise if i == j else 0.0) for j, q in enumerate(points)]
                              for i, p in enumerate(points)]
                    low, alpha = _solve(matrix, rest)
                    # evidence, plus a mild prior: rank and length matter less than the learning rate until shown otherwise
                    fit = -0.5 * sum(r * x for r, x in zip(rest, alpha)) - sum(math.log(low[i][i]) for i in range(len(low))) \
                        + 0.15 * (math.log(b) + math.log(c))
                    if best is None or fit > best[0]:
                        best = (fit, scales, low, alpha)
        _, self.scales, self.low, self.alpha = best

    def _kernel(self, p: tuple[float, ...], q: tuple[float, ...], scales: tuple[float, ...]) -> float:
        r = math.sqrt(5 * sum(((a - b) / s) ** 2 for a, b, s in zip(p, q, scales)))
        return self.signal * (1 + r + r * r / 3) * math.exp(-r)

    def at(self, p: tuple[float, ...]) -> tuple[float, float]:
        """Expected value and its standard deviation."""
        k = [self._kernel(p, q, self.scales) for q in self.points]
        v = _forward(self.low, k)
        return self.mean + sum(a * b for a, b in zip(k, self.alpha)), math.sqrt(max(1e-9, self.signal - sum(x * x for x in v)))


class Search:
    """``trials``: [{"x": …, "y": points or None while it runs}]."""

    def __init__(self, ranks: list[int], rank: int, longest: float, trials: list[dict], tests: int = 6, seed: int = 7):
        self.ranks, self.rank = sorted(set(ranks) | {rank}), rank
        self.longest = max(SHORTEST, min(1.0, longest))
        self.trials = trials
        self.noise = max(1.0, 10 / math.sqrt(max(1, tests)))  # a handful of questions says less than many
        self.random = random.Random(seed * 1000 + len(trials))
        self.done = [t for t in trials if t["y"] is not None]
        self.model = self._fit() if self.done else None

    def _fit(self) -> Model:
        points, values = [self.place(t["x"]) for t in self.done], [t["y"] for t in self.done]
        model = Model(points, values, self.noise)
        busy = [self.place(t["x"]) for t in self.trials if t["y"] is None]
        return Model(points + busy, values + [model.at(p)[0] for p in busy], self.noise) if busy else model

    def place(self, x: dict) -> tuple[float, float, float]:
        span = math.log(FACTORS[1] / FACTORS[0])
        steps = max(1, len(self.ranks) - 1)
        near = min(range(len(self.ranks)), key=lambda i: abs(math.log(self.ranks[i] / x["rank"])))
        wide = math.log(self.longest / SHORTEST) or 1.0
        return math.log(x["factor"] / FACTORS[0]) / span, near / steps, math.log(max(SHORTEST, x["length"]) / SHORTEST) / wide

    def _near_rank(self, by: int) -> int:
        return self.ranks[max(0, min(len(self.ranks) - 1, self.ranks.index(self.rank) + by))]

    def first(self, n: int) -> dict:
        middle = math.sqrt(self.longest * max(SHORTEST, self.longest / 3))
        return [{"factor": 1.0, "rank": self.rank, "length": self.longest},
                {"factor": 3.0, "rank": self.rank, "length": middle},
                {"factor": 1 / 3, "rank": self._near_rank(1), "length": self.longest}][n]

    def top(self) -> float:
        """Best expected value among the finished trials (one lucky run does not count as such)."""
        return max(self.model.at(self.place(t["x"]))[0] for t in self.done)

    def suggest(self, cost: Any = None) -> tuple[dict, float]:
        """Next settings and the points they are expected to gain. ``cost(x)``: seconds of such a trial."""
        if len(self.trials) < FIRST or not self.model:
            return self.first(min(len(self.trials), FIRST - 1)), math.inf
        top = self.top()
        anchors = sorted(self.done, key=lambda t: -t["y"])[:3]
        low, high = math.log(FACTORS[0]), math.log(FACTORS[1])
        short, long = math.log(SHORTEST), math.log(self.longest)
        best, gain = None, 0.0
        for n in range(360):
            if n % 3 and anchors:  # around the best ones
                x = anchors[n % len(anchors)]["x"]
                factor = math.log(x["factor"]) + self.random.gauss(0, 0.45)
                length = math.log(x["length"]) + self.random.gauss(0, 0.4)
                rank = x["rank"] if self.random.random() < 0.6 else self.random.choice(self.ranks)
            else:
                factor, length, rank = self.random.uniform(low, high), self.random.uniform(short, long), self.random.choice(self.ranks)
            x = {"factor": math.exp(max(low, min(high, factor))), "rank": rank, "length": math.exp(max(short, min(long, length)))}
            if any(self.close(x, t["x"]) for t in self.trials):
                continue
            mean, sd = self.model.at(self.place(x))
            z = (mean - top) / sd
            ei = (mean - top) * 0.5 * math.erfc(-z / math.sqrt(2)) + sd * math.exp(-z * z / 2) / math.sqrt(2 * math.pi)
            worth = ei / math.sqrt(max(1.0, cost(x))) if cost else ei
            if best is None or worth > best[0]:
                best, gain = (worth, x), ei
        return (best[1], gain) if best else (self.first(0), 0.0)

    def close(self, a: dict, b: dict) -> bool:
        p, q = self.place(a), self.place(b)
        return a["rank"] == b["rank"] and abs(p[0] - q[0]) < 0.03 and abs(p[2] - q[2]) < 0.08

    def winner(self) -> dict:
        """The trial that is expected to be best; among equals the one closest to the planned settings."""
        rated = [(self.model.at(self.place(t["x"]))[0], t) for t in self.done if not t.get("cut")] or \
            [(t["y"], t) for t in self.done]
        top = max(v for v, _ in rated)
        return min((t for v, t in rated if v >= top - SAME), key=lambda t: (abs(math.log(t["x"]["factor"])), t["x"]["rank"] != self.rank,
                                                                         -t["x"]["length"]))

    def influence(self, x: dict) -> dict[str, float]:
        """How many points each setting decides, seen from ``x``: best minus worst value along it."""
        def along(options: list[dict]) -> float:
            values = [self.model.at(self.place({**x, **o}))[0] for o in options]
            return round(max(values) - min(values), 1)
        steps = [i / 12 for i in range(13)]
        return {"factor": along([{"factor": FACTORS[0] * (FACTORS[1] / FACTORS[0]) ** s} for s in steps]),
                "rank": along([{"rank": r} for r in self.ranks]),
                "length": along([{"length": SHORTEST * (self.longest / SHORTEST) ** s} for s in steps])}


def hopeless(curve: list, iters: int, others: list[tuple[list, int]]) -> bool:
    """Stop a trial early? After 40 % its validation loss is clearly above the median of the finished ones at the same point."""
    points = [p for p in curve or [] if len(p) > 1 and isinstance(p[1], (int, float))]
    if not points or not iters or points[-1][0] < 0.4 * iters or len(others) < FIRST:
        return False
    share, values = points[-1][0] / iters, []
    for other, total in others:
        near = [p for p in other or [] if len(p) > 1 and total and p[0] / total <= share + 0.02]
        if near:
            values.append(min(p[1] for p in near))
    if len(values) < FIRST:
        return False
    return min(p[1] for p in points) > 1.15 * sorted(values)[len(values) // 2]
