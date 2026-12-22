"""Second look at the best hits: a small local model reads question and passage together (roadmap R1).

The vector search compares question and passage only by their fingerprints. A reranker such as Qwen3-Reranker reads both
texts at once and answers one thing: does this passage answer the question, yes or no? The probability of "yes" is then
added to the search score. Runs only on own computers (Ollama), never through an API – also for databases that are
indexed through one. If no computer with the model is reachable or it takes too long, the normal order stays.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from ..llm import LLMError

if TYPE_CHECKING:
    from ..core import Core

log = logging.getLogger("aegis.rag")

SETTING = "local_rerank_model"
CANDIDATES = 10      # that many passages are read again
WEIGHT = 2.0         # share of the model's answer (0…1) next to the search score, measured with messen.py
TIME_LIMIT = 12.0    # seconds; a cold model has to be loaded first


def chosen_model(core: "Core") -> str:
    return (core.get(SETTING) or "").strip()


async def apply(core: "Core", model: str, query: str, ranked: list[dict]) -> tuple[str, str]:
    """Re-sorts ``ranked`` in place (entries with ``total`` and ``row``). Returns (model used, note)."""
    from ..localai.service import local_ai

    best = ranked[:CANDIDATES]
    try:
        scores = await asyncio.wait_for(local_ai(core).rerank(model, query, [item["row"]["text"] for item in best]),
                                        TIME_LIMIT)
    except (LLMError, asyncio.TimeoutError) as exc:
        reason = str(exc) or "zu langsam"
        log.info("Nachsortieren übersprungen: %s", reason)
        return "", f"Nachsortieren mit {model} übersprungen ({reason}) – die Reihenfolge kommt aus der normalen Suche."
    for item, score in zip(best, scores):
        item["total"] += WEIGHT * score
    best.sort(key=lambda item: -item["total"])
    ranked[:CANDIDATES] = best
    return model, ""
