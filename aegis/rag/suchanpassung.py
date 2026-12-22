"""What a knowledge base has learned from its own questions (roadmap T7, docs/search-training.md) – pure computation.

Two small parts sit behind the embedding model, which itself stays as it is:

1. **Adapter** – turns the fingerprint of the question a little, so that it points to where the right passages are in *this*
   database: ``q' = q + U·(V·q)``, normalised, with rank 32. Trained with the contrastive loss embedding models are trained
   with (right passage against all others). Because only the question is changed, nothing has to be indexed again, and it works
   behind every model, including those that only exist as an API.
2. **Small reranker** – a linear model over a handful of features of question and passage (similarity, keywords, title,
   closeness of the words …) that sorts the best candidates. Trained on pairs "right passage above wrong one".

Both start at "changes nothing" and are pulled back to it, so a few dozen questions suffice without learning them by heart.
"""
from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

RANK = 32
TAU = 0.05
MAX_NEGATIVES = 4000     # passages used as counter-examples; the most similar ones first
FEATURES = ("aehnlichkeit", "stichwort", "titel", "naehe", "genau", "laenge")
START = np.array([1.0, 2.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)  # the normal order of the search


def norm(x: np.ndarray) -> np.ndarray:
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9)


@dataclass
class Tuning:
    """Learned part of one knowledge base. ``engine``: provider and embedding model it belongs to."""
    engine: tuple[str, str]
    u: np.ndarray | None = None          # d × r
    v: np.ndarray | None = None          # d × r
    weights: np.ndarray | None = None    # per feature
    report: dict = field(default_factory=dict)

    def question(self, q: np.ndarray) -> np.ndarray:
        if self.u is None or self.v is None or self.u.shape[0] != q.shape[-1]:
            return q
        return norm(q + (q @ self.v) @ self.u.T).astype(np.float32)

    def resort(self, features: np.ndarray, totals: np.ndarray) -> np.ndarray:
        """New totals for the candidates of this database. Same mean and spread as before: the order inside the database
        changes, its standing next to other databases does not."""
        if self.weights is None or len(totals) < 2:
            return totals
        learned = features @ self.weights
        spread = float(learned.std())
        if spread < 1e-6:
            return totals
        return (learned - learned.mean()) / spread * float(totals.std()) + float(totals.mean())

    def dump(self) -> bytes:
        parts = {k: getattr(self, k).astype(np.float32) for k in ("u", "v", "weights") if getattr(self, k) is not None}
        buffer = io.BytesIO()
        np.savez_compressed(buffer, **parts)
        return buffer.getvalue()

    @classmethod
    def load(cls, engine: tuple[str, str], data: bytes, report: dict | None = None) -> "Tuning":
        with np.load(io.BytesIO(data), allow_pickle=False) as z:
            return cls(engine, *(z[k] if k in z.files else None for k in ("u", "v", "weights")), report or {})


# --- Adapter -------------------------------------------------------------------------------------------------------------
def _negatives(questions: np.ndarray, passages: np.ndarray, right: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """In a large database: all right passages plus the ones most similar to the questions."""
    if len(passages) <= MAX_NEGATIVES:
        return passages, right
    needed = np.unique(right)
    hardest = np.argsort(-(passages @ questions.T).max(axis=1))
    keep = np.concatenate([needed, hardest[~np.isin(hardest, needed)][:MAX_NEGATIVES - len(needed)]])
    place = {int(old): new for new, old in enumerate(keep)}
    return passages[keep], np.array([place[int(r)] for r in right])


def train_adapter(questions: np.ndarray, right: np.ndarray, passages: np.ndarray, strength: float = 0.01, steps: int = 80,
                  rate: float = 0.003, on_step: Callable[[int, int], None] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Questions (m × d) and the row of the right passage in ``passages`` (n × d) → U, V. ``strength`` pulls towards
    "changes nothing"."""
    passages, right = _negatives(questions, passages, right)
    m, d = questions.shape
    a = np.zeros((d, d), np.float32)
    first, second = np.zeros_like(a), np.zeros_like(a)
    rows = np.arange(m)
    for step in range(1, steps + 1):
        turned = questions + questions @ a.T
        length = np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-9)
        q = turned / length
        scores = q @ passages.T / TAU
        scores -= scores.max(axis=1, keepdims=True)
        share = np.exp(scores)
        share /= share.sum(axis=1, keepdims=True)
        share[rows, right] -= 1.0
        to_q = share @ passages / (TAU * m)
        grad = ((to_q - (to_q * q).sum(axis=1, keepdims=True) * q) / length).T @ questions + strength * a
        first = 0.9 * first + 0.1 * grad
        second = 0.999 * second + 0.001 * grad * grad
        a -= rate * (first / (1 - 0.9 ** step)) / (np.sqrt(second / (1 - 0.999 ** step)) + 1e-8)
        if on_step:
            on_step(step, steps)
    left, size, rightv = np.linalg.svd(a, full_matrices=False)
    r = min(RANK, len(size))
    return (left[:, :r] * size[:r]).astype(np.float32), rightv[:r].T.astype(np.float32)


# --- Small reranker ------------------------------------------------------------------------------------------------------
def train_weights(groups: list[tuple[np.ndarray, np.ndarray]], strength: float = 0.02, steps: int = 300,
                  rate: float = 0.03) -> np.ndarray:
    """``groups``: per question the features of its candidates (k × f) and which of them are right (k, bool)."""
    w = START.copy()
    pairs = [(f[good][:, None, :] - f[~good][None, :, :]).reshape(-1, f.shape[1]) for f, good in groups
             if good.any() and not good.all()]
    if not pairs:
        return w
    share = np.concatenate([np.full(len(p), 1.0 / len(p)) for p in pairs]) / len(pairs)
    diff = np.concatenate(pairs).astype(np.float32)
    first, second = np.zeros_like(w), np.zeros_like(w)
    for step in range(1, steps + 1):
        wrong = 1.0 / (1.0 + np.exp(np.clip(diff @ w, -30, 30)))
        grad = -(diff * (wrong * share)[:, None]).sum(axis=0) + strength * (w - START)
        first = 0.9 * first + 0.1 * grad
        second = 0.999 * second + 0.001 * grad * grad
        w = w - rate * (first / (1 - 0.9 ** step)) / (np.sqrt(second / (1 - 0.999 ** step)) + 1e-8)
    return w.astype(np.float32)
