"""Werkzeugaufrufe bewerten: Hat das Modell das richtige Werkzeug mit den richtigen Angaben aufgerufen?

Gebraucht für den Vorher/Nachher-Vergleich von Datensätzen mit Werkzeug-Abläufen (Vorlage „Deutsch und Werkzeuge“
und eigene Abläufe). Die Worker liefern den rohen Text, den das Modell erzeugt – je Modellfamilie anders verpackt:

- Qwen: ``<tool_call>{"name": "calculate", "arguments": {...}}</tool_call>``
- Llama 3.1/3.2: ``{"name": "calculate", "parameters": {...}}`` (manchmal mit ``<|python_tag|>`` davor)
- Mistral: ``[TOOL_CALLS] [{"name": "calculate", "arguments": {...}}]``

``parse`` sucht deshalb einfach jedes JSON-Objekt (oder jede Liste davon) mit einem ``name`` und Argumenten. So
bleibt die Bewertung unabhängig von Sondertokens, die ein Worker beim Dekodieren weglässt oder behält.
Alles ohne KI-Richter – die Bewertung ist reproduzierbar und verlässt das Gerät nicht.
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re
from typing import Any

_DECODER = json.JSONDecoder()
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg,
        ast.UAdd: operator.pos}
_FUNCS = {"round": lambda x, n=0: round(x, int(n)), "min": min, "max": max, "sqrt": math.sqrt, "abs": abs}


def _call(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    fn = value.get("function") if isinstance(value.get("function"), dict) else value
    name = fn.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    args = fn.get("arguments", fn.get("parameters", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            return None
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return None
    if "arguments" not in fn and "parameters" not in fn and len(fn) > 1:
        return None  # irgendein JSON mit „name“ (z. B. ein Kontakt), kein Werkzeugaufruf
    return {"name": name.strip(), "arguments": args}


def parse(text: str, known: set[str] | None = None) -> list[dict]:
    """Alle Werkzeugaufrufe in einem Modelltext, in der Reihenfolge ihres Auftretens. ``known``: nur Namen
    angebotener Werkzeuge zählen (ein Modell, das ein Beispiel-JSON zitiert, ruft damit nichts auf)."""
    text = str(text or "")
    calls: list[dict] = []
    i = 0
    while i < len(text):
        if text[i] not in "{[":
            i += 1
            continue
        try:
            value, end = _DECODER.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        items = value if isinstance(value, list) else [value]
        found = [c for c in (_call(v) for v in items) if c]
        if known is not None:
            found = [c for c in found if c["name"] in known]
        calls += found
        i = end if found else i + 1
    return calls


def _norm(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 6)
    if isinstance(value, str):
        text = value.strip().lower()
        try:
            return round(float(text.replace(",", ".")), 6) if re.fullmatch(r"-?\d+(?:[.,]\d+)?", text) else text
        except ValueError:
            return text
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in value.items()}
    return str(value)


def _same(expected: Any, got: Any) -> bool:
    a, b = _norm(expected), _norm(got)
    if a == b:
        return True
    if isinstance(a, str) and isinstance(b, str) and len(a) > 12:  # längere Texte (Betreff, Suchbegriff): ähnlich genügt
        wa, wb = set(re.findall(r"\w+", a)), set(re.findall(r"\w+", b))
        return bool(wa) and len(wa & wb) / len(wa) >= 0.6
    return False


def same_argument(name: str, expected: Any, got: Any) -> bool:
    """Wie ``_same``; beim Taschenrechner zählt, was herauskommt (``1250*1.19`` ist dieselbe Rechnung wie ``1.19 * 1250``)."""
    if name == "expression":
        a, b = _value_of(expected), _value_of(got)
        if a is not None and b is not None:
            return abs(a - b) <= max(0.0051, abs(a) * 1e-6)
    return _same(expected, got)


def _value_of(expression: Any) -> float | None:
    """Ergebnis eines Ausdrucks aus Zahlen, + - * / ^, Klammern und round/min/max/sqrt/abs – oder nichts."""
    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Pow, ast.BitXor)):
            base, power = walk(node.left), walk(node.right)
            if abs(power) > 20 or abs(base) > 1e6:
                raise ValueError
            return base ** power
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            return _FUNCS[node.func.id](*[walk(a) for a in node.args])
        raise ValueError

    text = str(expression or "").strip()
    if not text or len(text) > 300:
        return None
    try:
        value = float(walk(ast.parse(text, mode="eval")))
    except (ValueError, SyntaxError, TypeError, ZeroDivisionError, OverflowError, MemoryError, RecursionError):
        return None
    return value if math.isfinite(value) else None


def describe(calls: list[dict]) -> str:
    if not calls:
        return "kein Werkzeug"
    parts = []
    for c in calls[:3]:
        args = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)[:40]}" for k, v in list(c["arguments"].items())[:4])
        parts.append(f"{c['name']}({args})")
    return " · ".join(parts)


def score(expected: list[dict], got: list[dict]) -> dict:
    """Ein Prüffall: 1 = richtig, 0.5 = richtiges Werkzeug mit abweichenden Angaben, 0 = falsch."""
    if not expected:
        if not got:
            return {"points": 1.0, "verdict": "richtig", "note": "richtig ohne Werkzeug geantwortet"}
        return {"points": 0.0, "verdict": "falsch", "note": f"unnötig {got[0]['name']} aufgerufen"}
    if not got:
        return {"points": 0.0, "verdict": "falsch", "note": f"{expected[0]['name']} nicht aufgerufen"}
    want, have = expected[0], got[0]
    if want["name"] != have["name"]:
        return {"points": 0.0, "verdict": "falsch", "note": f"{have['name']} statt {want['name']}"}
    wrong = [k for k, v in want["arguments"].items() if k not in have["arguments"] or not same_argument(k, v, have["arguments"][k])]
    if wrong:
        return {"points": 0.5, "verdict": "teilweise", "note": "Angaben weichen ab: " + ", ".join(wrong[:4])}
    return {"points": 1.0, "verdict": "richtig", "note": f"{want['name']} mit den richtigen Angaben"}


def prompt_of(chat: dict) -> tuple[list[dict], list[dict], list[dict]] | None:
    """Aus einem Werkzeug-Ablauf im Chat-Format (``dataset.to_chat``): Verlauf bis vor die erste Antwort des Modells,
    die angebotenen Werkzeuge und die erwarteten Aufrufe (leer = ohne Werkzeug antworten bzw. nachfragen)."""
    messages = chat.get("messages") or []
    for i, m in enumerate(messages):
        if m.get("role") == "assistant" and i > 0:
            expected = [c for c in (_call(tc) for tc in m.get("tool_calls") or []) if c]
            return messages[:i], list(chat.get("tools") or []), expected
    return None


def evaluate(cases: list[dict], before: list[str], after: list[str]) -> dict:
    """``cases``: [{prompt, expected, tools}] – Ergebnis für die Trainingsseite: Punkte vorher/nachher je Fall."""
    rows = []
    for case, b, a in zip(cases, before, after):
        known = {t.get("function", t).get("name") for t in case.get("tools") or [] if isinstance(t, dict)}
        got_b, got_a = parse(b, known or None), parse(a, known or None)
        sb, sa = score(case["expected"], got_b), score(case["expected"], got_a)
        rows.append({"prompt": case["prompt"], "expected": describe(case["expected"]),
                     "before": describe(got_b), "after": describe(got_a),
                     "verdict_before": sb["verdict"], "verdict_after": sa["verdict"],
                     "note_before": sb["note"], "note_after": sa["note"],
                     "points_before": sb["points"], "points_after": sa["points"]})
    count = len(rows)

    def total(key: str) -> int:
        return round(100 * sum(r[key] for r in rows) / count) if count else 0

    out = {"count": count, "before": total("points_before"), "after": total("points_after"),
           "right_before": sum(r["verdict_before"] == "richtig" for r in rows),
           "right_after": sum(r["verdict_after"] == "richtig" for r in rows), "rows": rows}
    out["delta"] = out["after"] - out["before"]
    if not count:
        out["verdict"] = ""
    elif out["after"] >= 80:
        out["verdict"] = "Ruft die Werkzeuge zuverlässig richtig auf."
    elif out["delta"] >= 15:
        out["verdict"] = "Deutlich besser mit Werkzeugen – aber noch nicht in jedem Fall richtig."
    elif out["delta"] <= -10:
        out["verdict"] = "Mit Werkzeugen schlechter als vorher."
    else:
        out["verdict"] = "Bei den Werkzeugen kaum verändert."
    return out
