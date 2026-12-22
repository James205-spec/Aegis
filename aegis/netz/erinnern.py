"""Recalling: which entries of the knowledge graph fit a chat message, and the block the model gets to read.

Works without a language model in milliseconds: names and aliases first, then rare words shared with stored facts ("Who was
the one with the bakery?"), then the names from the previous questions, so that "and where does she live?" still works.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import TYPE_CHECKING

from ..rag.routing import _GENERIC, _find_phrase, _token_hit, tokens
from ..rag.wortsuche import STOP, WEAK, query_terms, stem
from . import store

if TYPE_CHECKING:
    from ..core import Core

FULL = (5, 8)       # nodes and facts per node for a model behind an API
SMALL = (2, 5)      # … for a local model, which reads every word slowly
MIN_FACT_SCORE = 1.6
# Words that stand in the facts of anybody: "lives in" must not bring back someone else who also lives somewhere
_EVERYDAY = {stem(w) for w in (
    "wohnt wohnen lebt leben arbeitet arbeiten arbeit heißt heißen kommt kommen geht gehen macht machen mag mögen kennt kennen "
    "möchte trinkt isst fährt spielt liebt hilft plant sucht braucht findet gibt neu neue neuer neues alt gern gerne immer oft "
    "heute gestern morgen woche monat jahr mein meine freund freundin kollege kollegin bruder schwester vater mutter mama papa "
    "lives live works work likes knows new friend colleague brother sister mother father").split()}


def _name_score(node: dict, words: list[str]) -> int:
    """3 = name or alias mentioned in full, 2 = one part of a person's name, 0 = not mentioned."""
    best = 0
    for name in store.names_of(node):
        phrase = tokens(name)
        if len(phrase) == 1 and (phrase[0] in STOP or len(phrase[0]) < 2):
            continue
        if _find_phrase(words, phrase, prefix=node["kind"] != "person"):
            return 3
        if node["kind"] == "person" and len(phrase) > 1 and any(
                len(p) >= 3 and p not in _GENERIC and any(_token_hit(w, p) for w in words) for p in phrase):
            best = 2
    return best


def mentioned(core: "Core", user_id: int, text: str, limit: int = 10) -> list[dict]:
    """Nodes whose name occurs in the text, best match first."""
    words = tokens(text)
    hits = [(score, n) for n in store.nodes(core, user_id) if n["kind"] != "ich" and (score := _name_score(n, words))]
    hits.sort(key=lambda h: (-h[0], -(h[1]["last_seen"] or 0)))
    return [n for _, n in hits[:limit]]


def _stems(text: str) -> set[str]:
    return {stem(t) for t in query_terms(text) if t not in STOP and t not in WEAK and len(t) > 2} - _EVERYDAY


def find(core: "Core", user: dict, text: str, recent: str = "", *, private: bool = True, limit: int = 5) -> list[dict]:
    """The entries that fit, each with ``why`` (name | angabe | gespraech), its facts and its links."""
    uid = user["id"]
    nodes = [n for n in store.nodes(core, uid) if private or not n["privat"]]
    if not nodes:
        return []
    facts: dict[str, list[dict]] = {}
    for fact in store.facts(core, uid):
        if private or not fact["privat"]:
            facts.setdefault(fact["node_id"], []).append(fact)
    words, asked = tokens(text), _stems(text)
    bags = {n["id"]: _stems(" ".join([*store.names_of(n), n["summary"], *(f["text"] for f in facts.get(n["id"], []))]))
            for n in nodes}
    spread = Counter(s for bag in bags.values() for s in bag & asked)
    rare = max(2, len(nodes) // 12)
    scored: list[tuple[float, dict, str]] = []
    before = tokens(recent)
    for n in nodes:
        name = _name_score(n, words) if n["kind"] != "ich" else 0
        shared = [s for s in bags[n["id"]] & asked if spread[s] <= rare]
        weight = sum(math.log(1 + (len(nodes) + 1) / (spread[s] + 0.5)) for s in shared)
        if name:
            scored.append((10 * name + weight, n, "name"))
        elif shared and (weight >= MIN_FACT_SCORE or len(nodes) < 8):
            scored.append((min(weight, 9), n, "angabe"))
        elif before and n["kind"] != "ich" and _name_score(n, before) == 3:
            scored.append((0.5, n, "gespraech"))
    scored.sort(key=lambda s: (-s[0], -(s[1]["last_seen"] or 0)))
    names = {n["id"]: "Nutzer" if n["kind"] == "ich" else n["name"] for n in nodes}
    links = [e for e in store.edges(core, uid) if (private or not e["privat"]) and e["a"] in names and e["b"] in names]
    out = []
    for _, n, why in scored[:limit]:
        own = facts.get(n["id"], [])
        own.sort(key=lambda f: (-len(_stems(f["text"]) & asked), -f["created_at"]))
        out.append({**n, "why": why, "facts": own,
                    "links": [(names[e["a"]], e["label"], names[e["b"]]) for e in links if n["id"] in (e["a"], e["b"])]})
    return out


def _plain(text: str) -> str:
    return text.replace("<", "‹").replace(">", "›")


def as_text(found: list[dict], facts: int = 8) -> str:
    lines = []
    for n in found:
        kind = store.KINDS[n["kind"]] if n["kind"] != "ich" else "der Nutzer selbst"
        also = f", auch {', '.join(n['aliases'][:4])}" if n["aliases"] else ""
        lines.append(f"{n['name']} ({kind}{also})" + (f": {n['summary']}" if n["summary"] else ""))
        lines += [f"- {f['text']}" for f in n["facts"][:facts]]
        if n["links"]:
            lines.append("- Verbindungen: " + "; ".join(f"{a} – {label or 'gehört zu'} – {b}" for a, label, b in n["links"][:10]))
    return _plain("\n".join(lines))


def recall(core: "Core", user: dict, text: str, recent: str = "", *, private: bool = True, small: bool = False) -> dict | None:
    """The prompt block for one message plus what the chat shows ("Remembered: …"). ``None`` when nothing fits."""
    from ..agent import bausteine

    limit, per_node = SMALL if small else FULL
    found = find(core, user, text, recent, private=private, limit=limit)
    if not found:
        return None
    section = "\n".join([bausteine.block(core, "wissensnetz", nutzer=user["name"]), "", "<gedaechtnis>",
                         as_text(found, per_node), "</gedaechtnis>"])
    return {"section": section, "nodes": [{"id": "ich" if n["kind"] == "ich" else "k:" + n["id"], "name": n["name"],
                                           "kind": n["kind"], "why": n["why"],
                                           "facts": min(len(n["facts"]), per_node)} for n in found]}
