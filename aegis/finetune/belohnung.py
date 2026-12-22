"""Rewards for training with checkable tasks (roadmap T9, GRPO): did the model solve the task? No AI judge, no network.

GRPO (Shao et al. 2024, "DeepSeekMath") lets the model try each task several times, scores the attempts and makes the ones above
the average of their group more likely. That only works where a program can check the answer, so every example is sorted first:

=========  ==============================================  ===================================================================
werkzeug   the example offers tools                        right tool with the right arguments (or rightly none)
rechnen    the answer ends with ``Ergebnis: …``            the number at the end is right
quelle     the answer cites sources given in the question  key facts and the right source; an invented source costs everything
grenze     the right answer is "I don't know that"         says so and invents nothing
zahlen     short answer with numbers or deadlines          the right numbers, minus invented ones
=========  ==============================================  ===================================================================

Everything else (style, free texts) cannot be checked and is left out. Loaded by the two workers from the folder next to them,
therefore standard library only.
"""
from __future__ import annotations

import json
import math
import os
import re
from typing import Any

KINDS = ("werkzeug", "rechnen", "quelle", "grenze", "zahlen")
KIND_LABELS = {"werkzeug": "Werkzeugaufrufe", "rechnen": "Rechnen", "quelle": "Fakten mit Quelle", "grenze": "Grenzen kennen",
               "zahlen": "Zahlen und Fristen"}
DEFAULTS = {"samples": 6, "beta": 0.04, "temperature": 0.9}  # beta: how hard the model is held near its starting state
MAX_TASKS = 600
MAX_CHECK = 24          # tasks answered at every check, without chance
LONG_ANSWER = 900       # longer reference answers are free texts, a program cannot judge them

NUMBER_WORDS = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11,
                "zwölf": 12, "fünfzehn": 15, "zwanzig": 20, "dreißig": 30}
REFUSALS = ("weiß ich nicht", "kann ich nicht", "keine information", "nicht bekannt", "nicht beantworten", "liegt mir nicht vor",
            "darüber habe ich keine", "nicht sagen", "steht nicht in", "geht aus den quellen nicht hervor", "nicht belegt",
            "keine angabe")
_WORD = re.compile(r"[a-zäöüß]{4,}")
_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_NUMBER = re.compile(r"(?<![\w.,])-?\d+(?:\.\d{3})*(?:[.,]\d+)?(?![\w])")
_RESULT = re.compile(r"ergebnis\s*(?:ist|lautet)?\s*[:=]?\s*\**\s*(?P<rest>[^\n]*)", re.I)
_SOURCE = re.compile(r"\[\d{1,2}(?:\s*,\s*\d{1,2})*\]|\b(?:fundstück(?:en)?|quellen?)\s+\d{1,2}(?:\s*(?:,|und|bis|\+)\s*\d{1,2})*\b", re.I)


def _tools():
    """``toolcalls.py`` lies next to this file; in a worker there is no package to import it from."""
    try:
        from . import toolcalls
        return toolcalls
    except ImportError:
        import importlib.util

        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "toolcalls.py")
        spec = importlib.util.spec_from_file_location("aegis_toolcalls", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


# --- Reading answers -----------------------------------------------------------------------------------------------
def _value(text: str) -> float:
    if "," in text:                                                     # 1.234,50
        return float(text.replace(".", "").replace(",", "."))
    if re.fullmatch(r"-?[1-9]\d{0,2}(?:\.\d{3})+", text):               # 1.250 is one thousand two hundred fifty
        return float(text.replace(".", ""))
    return float(text) if text.count(".") <= 1 else float(text.replace(".", ""))


def numbers(text: str) -> list:
    """All numbers and dates of a German text in order; dates as ``"2026-11-04"``, numbering at the start of a line ignored."""
    text = re.sub(r"(?m)^\s*\d{1,2}[.)]\s", " ", text or "")
    text = _SOURCE.sub(" ", text)
    found: list[tuple[int, Any]] = []

    def date(m: re.Match) -> str:
        d, mo, y = (m.group(1), m.group(2), m.group(3)) if m.group(3) else (m.group(6), m.group(5), m.group(4))
        found.append((m.start(), f"{y}-{int(mo):02d}-{int(d):02d}"))
        return " " * len(m.group(0))

    text = _DATE.sub(date, text)
    found += [(m.start(), _value(m.group(0))) for m in _NUMBER.finditer(text)]
    found += [(m.start(), float(NUMBER_WORDS[m.group(0)])) for m in re.finditer(r"[a-zäöüß]+", text.lower())
              if m.group(0) in NUMBER_WORDS]
    return [value for _, value in sorted(found, key=lambda x: x[0])]


def same_number(a: Any, b: Any) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=0.0051)


def _hits(wanted: list, got: list) -> int:
    return sum(any(same_number(w, g) for g in got) for w in wanted)


def _distinct(values: list) -> list:
    out: list = []
    for v in values:
        if not any(same_number(v, o) for o in out):
            out.append(v)
    return out


def result_of(text: str) -> Any:
    """The number after the last ``Ergebnis:``, otherwise nothing."""
    for m in reversed(list(_RESULT.finditer(text or ""))):
        got = numbers(m.group("rest"))
        if got:
            return got[0]
    return None


def sources(text: str) -> set[str]:
    """Numbers of the cited sources: ``[2]``, ``[1, 3]``, ``Fundstück 3 und 2``."""
    return {n for m in _SOURCE.finditer(text or "") for n in re.findall(r"\d+", m.group(0))}


def _refuses(text: str) -> bool:
    low = (text or "").lower()
    return any(hint in low for hint in REFUSALS)


def _words(text: str) -> set[str]:
    return set(_WORD.findall((text or "").lower()))


def _overlap(reference: str, answer: str) -> float:
    """How much of the reference's wording is there (0–1); half of it is already enough, there are many ways to say it."""
    want = _words(reference)
    return min(1.0, 2 * len(want & _words(answer)) / len(want)) if want else 1.0


def _key_words(reference: str, question: str) -> set[str]:
    """What the answer took from the sources: its words that the question itself does not contain (names, places)."""
    asked, _, given = question.partition("\n")
    return (_words(reference) & _words(given)) - _words(asked)


# --- Tasks ---------------------------------------------------------------------------------------------------------
def task_of(chat: dict) -> dict | None:
    """A training example in chat format (``dataset.to_chat``) as a checkable task, or nothing if a program cannot judge it."""
    messages = chat.get("messages") or []
    if chat.get("tools"):
        found = _tools().prompt_of(chat)
        if not found:
            return None
        before, tools, expected = found
        answer = messages[len(before)]
        return {"kind": "werkzeug", "messages": before, "tools": tools, "expected": expected,
                "reference": str(answer.get("content") or "")}
    if len(messages) < 2 or messages[-1].get("role") != "assistant" or any(m.get("tool_calls") for m in messages):
        return None
    reference, question = str(messages[-1].get("content") or ""), str(messages[-2].get("content") or "")
    task = {"messages": messages[:-1], "reference": reference}
    if result_of(reference) is not None:
        return {**task, "kind": "rechnen"}
    if not reference.strip() or len(reference) > LONG_ANSWER:
        return None
    given, cited = sources(question), sources(reference)
    if given and cited and cited <= given:
        return {**task, "kind": "quelle"}
    if _refuses(reference):
        return {**task, "kind": "grenze"}
    if 1 <= len(_distinct(numbers(reference))) <= 6:
        return {**task, "kind": "zahlen"}
    return None


def tasks(chats: list[dict], limit: int = MAX_TASKS) -> list[dict]:
    """The checkable ones among ``chats``. Beyond ``limit`` every kind keeps its share."""
    found = [t for t in (task_of(c) for c in chats) if t]
    if len(found) <= limit:
        return found
    step = len(found) / limit
    ordered = sorted(found, key=lambda t: KINDS.index(t["kind"]))
    keep = {id(ordered[int(i * step)]) for i in range(limit)}
    return [t for t in found if id(t) in keep]


def summary(items: list[dict]) -> dict[str, int]:
    return {k: n for k in KINDS if (n := sum(t["kind"] == k for t in items))}


# --- Rewards -------------------------------------------------------------------------------------------------------
def _tool_points(task: dict, text: str) -> tuple[float, str]:
    tc = _tools()
    known = {(t.get("function") or t).get("name") for t in task.get("tools") or [] if isinstance(t, dict)}
    got, expected = tc.parse(text, known or None), task.get("expected") or []
    if not expected:
        return (1.0, "richtig ohne Werkzeug") if not got else (0.0, f"unnötig {got[0]['name']} aufgerufen")
    if not got:
        return 0.0, f"{expected[0]['name']} nicht aufgerufen"
    want = expected[0]
    have = next((c for c in got if c["name"] == want["name"]), None)
    if not have:
        return 0.1, f"{got[0]['name']} statt {want['name']}"
    args = want["arguments"]
    right = [k for k, v in args.items() if k in have["arguments"] and tc.same_argument(k, v, have["arguments"][k])]
    points = 0.4 + 0.6 * (len(right) / len(args) if args else 1.0)
    if len(got) > max(1, len(expected)):
        points *= 0.8
    wrong = [k for k in args if k not in right]
    return points, "Angaben weichen ab: " + ", ".join(wrong[:4]) if wrong else f"{want['name']} richtig aufgerufen"


def reward(task: dict, text: str, finished: bool = True) -> dict:
    """``{"points": 0–1, "note": German reason}`` for one attempt. ``finished``: the model ended the answer itself."""
    text = (text or "").strip()
    reference, kind = task.get("reference") or "", task["kind"]
    if not text:
        return {"points": 0.0, "note": "leere Antwort"}
    question = str(task["messages"][-1].get("content") or "")
    if kind == "werkzeug":
        points, note = _tool_points(task, text)
    elif kind == "rechnen":
        want, got = result_of(reference), result_of(text)
        if got is not None:
            points, note = (1.0, "Ergebnis stimmt") if same_number(want, got) else (0.1, "falsches Ergebnis")
        else:
            points, note = (0.5, "richtig, aber ohne „Ergebnis:“") if _hits([want], numbers(text)[-1:]) else (0.0, "kein Ergebnis")
    else:
        wanted, got = _distinct(numbers(reference)), _distinct(numbers(text))
        given = numbers(question)
        foreign = [n for n in got if not _hits([n], wanted + given)]
        if kind == "grenze":
            ok = _refuses(text) and not foreign
            points, note = (1.0, "Grenze erkannt") if ok else (0.0, "erfindet etwas")
        else:
            facts = _hits(wanted, got) / len(wanted) if wanted else 1.0
            points = max(0.0, 0.8 * facts - 0.2 * len(foreign)) + 0.2 * _overlap(reference, text)
            note = "Zahlen stimmen" if facts == 1 and not foreign else "erfundene Zahl" if foreign else "Zahl fehlt oder ist falsch"
            if kind == "quelle":
                want_src, got_src = sources(reference), sources(text)
                if got_src - sources(question):
                    points, note = 0.0, "erfundene Quelle"
                else:
                    both = len(want_src & got_src)
                    f1 = 2 * both / (len(want_src) + len(got_src)) if got_src else 0.0
                    names = _key_words(reference, question)
                    fact = points if wanted else len(names & _words(text)) / len(names) if names else _overlap(reference, text)
                    if not _refuses(text) and _refuses(reference):
                        fact = 0.0
                    points = 0.5 * fact + 0.5 * f1
                    note = "Fakt und Quelle stimmen" if points > 0.85 else "Quelle fehlt" if not got_src else \
                        "falsche Quelle" if not both else "teilweise richtig"
    if len(text) > 3 * len(reference) + 300:
        points, note = points * 0.7, note + ", viel zu lang"
    if not finished:
        points, note = points * 0.5, note + ", nicht zu Ende gebracht"
    return {"points": round(points, 4), "note": note}


def advantages(points: list[float]) -> list[float]:
    """How much better than its siblings each attempt was; all equal → zeros, there is nothing to learn from this group."""
    mean = sum(points) / len(points)
    spread = math.sqrt(sum((p - mean) ** 2 for p in points) / len(points))
    return [(p - mean) / (spread + 1e-4) for p in points] if spread > 1e-3 else [0.0] * len(points)


def settings(extra: dict) -> dict:
    out = dict(DEFAULTS)
    for key in out:
        if extra.get(key) is not None:
            out[key] = type(out[key])(extra[key])
    out["samples"] = max(2, min(16, out["samples"]))
    return out


def answer_limit(task: dict, count) -> int:
    """How many tokens an attempt may take: twice the right answer, ``count`` gives the tokens of a text."""
    if task["kind"] == "werkzeug" and task.get("expected"):
        return min(320, max(80, 2 * count(json.dumps(task["expected"], ensure_ascii=False)) + 40))
    return min(400, max(64, 2 * count(task.get("reference") or "")))


class Diary:
    """What the page shows while the model learns: points of the last steps, how many groups had something to learn from, and the
    task with the largest difference between its best and its worst attempt."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.groups = self.useful = 0
        self.example: dict | None = None
        self.gap = -1.0

    def add(self, task: dict, texts: list[str], rewards: list[dict]) -> None:
        points = [r["points"] for r in rewards]
        gap = max(points) - min(points)
        self.groups += 1
        self.useful += gap > 1e-3
        if gap > self.gap:
            self.gap = gap
            best, worst = points.index(max(points)), points.index(min(points))
            question = next((str(m.get("content") or "") for m in reversed(task["messages"]) if m.get("role") == "user"), "")
            self.example = {"question": question[:600], "kind": task["kind"], "points": [round(p, 2) for p in points],
                            "best": {"text": texts[best][:400], **rewards[best]},
                            "worst": {"text": texts[worst][:400], **rewards[worst]}}

    def report(self) -> dict:
        out = {"groups": self.groups, "useful": self.useful, "example": self.example}
        self.clear()
        return out
