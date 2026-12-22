"""Measure how well the knowledge search finds the right passage (roadmap R1, docs/knowledge-search.md).

Two uses: the bundled test set (``messset.py``, an invented company) checks every change to the search, and the page
"Suchqualität" of a knowledge base runs the same measurement on that database's own test questions.

Command line, always in a throw-away data directory:

    python -m aegis.rag.messen                                              # simple vectors, no AI
    python -m aegis.rag.messen --modell qwen3-embedding:0.6b                # real embedding model via Ollama
    python -m aegis.rag.messen --modell … --nachsortieren qwen3-reranker:0.6b

Recall@k = share of the questions whose right passage is among the first k hits, MRR = mean of 1/rank.
"""
from __future__ import annotations

import argparse
import asyncio
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import messset

KS = (1, 3, 6)
DEPTH = 10  # a passage further down than this counts as not found
# The bundled documents are spread over three databases, because most installations have several.
SPLIT = {"Personal": ("Urlaub", "Arbeitszeit", "Krank", "Reisekosten", "Dienstwagen", "Onboarding", "Weiterbildung",
                      "Betrieb", "Feste", "Datenschutz"),
         "Verträge und Verkauf": ("Mietvertrag", "Preisliste", "Garantie", "Zahlung", "Liefer", "Reklamation",
                                  "Angebot", "Warranty", "Export"),
         "Büro und Technik": ("",)}


@dataclass(frozen=True)
class Case:
    question: str
    matches: Callable[[dict], bool]
    kind: str = ""
    id: int = 0


def rank_of(hits: Iterable[dict], case: Case) -> int:
    """Position of the first right hit, starting at 1. 0 = not found."""
    return next((i for i, hit in enumerate(hits, 1) if case.matches(hit)), 0)


def metrics(ranks: list[int]) -> dict:
    n = len(ranks)
    found = [r for r in ranks if r]
    out = {f"recall_{k}": round(sum(r <= k for r in found) / n, 4) if n else 0.0 for k in KS}
    return {**out, "mrr": round(sum(1 / r for r in found) / n, 4) if n else 0.0, "n": n}


async def measure(store, user: dict, cases: list[Case], kb_ids: list[str] | None = None, **options) -> dict:
    """Runs every question through the real search. ``options`` go to ``KnowledgeStore.search``."""
    started, ranks, notes = time.perf_counter(), [], []
    for case in cases:
        found = await store.search(user, case.question, kb_ids, DEPTH, **options)
        ranks.append(rank_of(found["hits"], case))
        notes += found["notes"]
    kinds = sorted({c.kind for c in cases if c.kind})
    return {**metrics(ranks), "ranks": ranks, "notes": list(dict.fromkeys(notes)),
            "ms": round((time.perf_counter() - started) * 1000 / max(1, len(cases))),
            "kinds": {k: metrics([r for r, c in zip(ranks, cases) if c.kind == k]) for k in kinds}}


def bundled_cases(check: bool = False) -> list[Case]:
    """``check``: the control questions the weights were not set with."""
    def matcher(document: str, text: str) -> Callable[[dict], bool]:
        return lambda hit: hit["title"] == document and text in hit["text"]

    source = messset.CHECK_QUESTIONS if check else messset.QUESTIONS
    return [Case(q, matcher(doc, text), kind) for q, doc, text, kind in source]


async def bundled_store(folder: Path, provider: str = "lokal", model: str = "hash-384", url: str = ""):
    """A fresh Ægis core with the bundled documents, spread over three knowledge bases."""
    from ..config import Config
    from ..core import Core
    from .store import KnowledgeStore

    core = Core(Config(data_dir=folder, background=False, demo_delay=0.0))
    core.kb = KnowledgeStore(core)
    core.set("embed_provider", provider)
    core.set("embed_model", model)
    if url:
        core.set("ollama_url", url)
    user = {"id": None, "name": "Messung", "role": "admin"}
    ids = {name: core.kb.create(name, "", ["admin"], None, indexing="api")["id"] for name in SPLIT}
    jobs = []
    for title, text in messset.DOCUMENTS.items():
        target = next(kb for kb, starts in SPLIT.items() if title.startswith(starts))
        jobs.append((ids[target], core.kb.add_document(ids[target], title, "text/plain", text.encode(), None)))
    for kb_id, doc_id in jobs:
        await core.kb.ingest(kb_id, doc_id)
    broken = [d for kb_id in ids.values() for d in core.kb.documents(kb_id) if d["status"] != "indexiert"]
    if broken:
        raise RuntimeError(f"{broken[0]['filename']}: {broken[0]['error']}")
    return core, user


def table(rows: list[tuple[str, dict]]) -> str:
    lines = [f"{'':34}{'R@1':>7}{'R@3':>7}{'R@6':>7}{'MRR':>7}{'ms':>7}"]
    for name, m in rows:
        cells = "".join(f"{m[key] * 100:6.1f}%" for key in ("recall_1", "recall_3", "recall_6"))
        lines.append(f"{name:34}{cells}{m['mrr']:7.3f}" + (f"{m['ms']:7}" if "ms" in m else ""))
    return "\n".join(lines)


async def _main(args: argparse.Namespace) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        provider = "lokal" if args.modell == "hash-384" else "ollama"
        core, user = await bundled_store(Path(tmp), provider, args.modell, args.url)
        cases = bundled_cases()
        result = await measure(core.kb, user, cases)
        rows = [("Stichwort", await measure(core.kb, user, cases, mode="stichwort")), ("Intelligent", result)]
        if args.nachsortieren:
            result = await measure(core.kb, user, cases, rerank=args.nachsortieren)
            rows.append(("Intelligent, nachsortiert", result))
        rows.append(("Kontrollfragen", await measure(core.kb, user, bundled_cases(check=True),
                                                    rerank=args.nachsortieren or False)))
        print(table(rows))
        print(table([(f"  {messset.KINDS[k]} ({m['n']})", m) for k, m in result["kinds"].items()]))
        for note in result["notes"]:
            print("!", note)
        if args.fehler:
            for case, rank in zip(cases, result["ranks"]):
                if rank != 1:
                    print(f"  {rank or '–':>2}  {case.question}")
        core.kb.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m aegis.rag.messen", description="Misst die Wissenssuche.")
    parser.add_argument("--modell", default="hash-384", help="Embedding-Modell in Ollama")
    parser.add_argument("--nachsortieren", default="", help="Modell zum Nachsortieren in Ollama")
    parser.add_argument("--url", default="", help="Adresse von Ollama")
    parser.add_argument("--fehler", action="store_true", help="Fragen zeigen, deren Stelle nicht auf Platz 1 steht")
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
