"""Demo mode (no AI provider): a handful of sentence patterns instead of a model, enough to try the graph offline."""
from __future__ import annotations

import re

_NAME = r"[A-ZÄÖÜ][\wäöüß-]+(?: [A-ZÄÖÜ][\wäöüß-]+)?"
_PERSON = re.compile(rf"\b(?i:mein(?:e|em|en|er)?|my) ((?i:[a-zäöüß]+)) ({_NAME})")
_LIVES = re.compile(rf"({_NAME}) (?:wohnt|lebt|lives) in ({_NAME})")
_WORKS = re.compile(rf"({_NAME}) (?:arbeitet|works) (?:bei|für|at|for)(?: der| dem)? ({_NAME}(?: (?:GmbH|AG|KG|Ltd))?)")
_TOPIC = re.compile(rf"\b(?i:thema|projekt|topic|project) [„\"“]?({_NAME})")


def extract(text: str) -> dict:
    nodes: dict[str, dict] = {}
    links: list[dict] = []

    def node(name: str, kind: str, fact: str = "") -> None:
        item = nodes.setdefault(name, {"name": name, "art": kind, "fakten": []})
        if fact and fact not in item["fakten"]:
            item["fakten"].append(fact)

    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        fact = sentence.strip()[:200]
        for relation, name in _PERSON.findall(sentence):
            node(name, "person", fact)
            links.append({"von": "ich", "zu": name, "was": relation.capitalize()})
        for name, place in _LIVES.findall(sentence):
            node(name, "person", fact)
            node(place, "ort")
            links.append({"von": name, "zu": place, "was": "wohnt in"})
        for name, company in _WORKS.findall(sentence):
            node(name, "person", fact)
            node(company, "firma")
            links.append({"von": name, "zu": company, "was": "arbeitet bei"})
        for name in _TOPIC.findall(sentence):
            node(name, "thema", fact)
    return {"eintraege": list(nodes.values()), "verbindungen": links}
