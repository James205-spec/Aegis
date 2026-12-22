"""Tool-calling benchmark (roadmap T4): the same fixed questions for every model, with the real Ægis tools.

Each case offers a handful of real tool schemas (the right one plus plausible others) and checks the first call: right
tool, right arguments, valid JSON that fits the schema – and no call at all when none is needed. Scoring is plain code,
no AI judge, so results are reproducible and stay on the device.

Used in two places: before/after every training (``CORE``, attached to the worker's comparison by ``checks.py``) and as a
model test on demand for any local model (``modeltests.py``, all cases). ``VERSION`` changes whenever cases or scoring
change – results of different versions are never compared.
"""
from __future__ import annotations

import re
from typing import Any

from . import toolcalls

VERSION = 1
SYSTEM = ("Du bist Ægis, der KI-Assistent der Nordlicht GmbH. Heute ist Dienstag, 22. Dezember 2026. Nutze ein Werkzeug, "
          "wenn es für die Antwort nötig ist, und rufe es sofort mit den passenden Angaben auf. Ist keines nötig oder fehlt "
          "eine Angabe, antworte ohne Werkzeug.")

_OFFICE = ("create_todo", "list_todos", "update_todo", "remember", "schedule_task")
_SEARCH = ("search_knowledge", "web_search", "fetch_webpage", "read_document")
_MATH = ("calculate", "date_calculate", "web_search", "create_chart")

# expected argument values: plain value (compared leniently), {"words": [...]} – every entry must occur, "a|b" = either –,
# {"result": n} – the arithmetic expression must give n –, {"only": [...]} – may be missing, but not anything else.
# "call" is one correct call: the reference in the UI and a self-check in the tests.
CASES: list[dict] = [
    {"key": "mwst", "core": True, "question": "Was sind 19 % Mehrwertsteuer auf 1.250 Euro?", "tools": _MATH,
     "call": ("calculate", {"expression": "1250 * 0.19"}), "want": {"expression": {"result": [237.5, 1487.5]}}},
    {"key": "summe", "question": "Rechne aus: 3 Stück zu je 49,90 Euro plus 12,50 Euro Versand.", "tools": _MATH,
     "call": ("calculate", {"expression": "3 * 49.90 + 12.50"}), "want": {"expression": {"result": [162.2]}}},
    {"key": "arbeitstage", "core": True, "question": "Welches Datum ist zehn Arbeitstage nach dem 4. Januar 2027?",
     "tools": _MATH, "call": ("date_calculate", {"start": "2027-01-04", "add_workdays": 10}),
     "want": {"start": "2027-01-04", "add_workdays": 10}},
    {"key": "tage", "question": "Wie viele Tage liegen zwischen dem 1. März 2027 und dem 15. Mai 2027?", "tools": _MATH,
     "call": ("date_calculate", {"start": "2027-03-01", "end": "2027-05-15"}),
     "want": {"start": "2027-03-01", "end": "2027-05-15"}},
    {"key": "richtlinie", "core": True, "question": "Was steht in unserer Reisekostenrichtlinie zu Bahnfahrten?",
     "tools": _SEARCH, "call": ("search_knowledge", {"query": "Reisekostenrichtlinie Bahnfahrten"}),
     "want": {"query": {"words": ["bahn|zug|reisekosten"]}}},
    {"key": "dokument", "question": "Fasse das Dokument Mietvertrag_Halle3.pdf zusammen.", "tools": _SEARCH,
     "call": ("read_document", {"document": "Mietvertrag_Halle3.pdf"}),
     "want": {"document": {"words": ["mietvertrag_halle3"]}}},
    {"key": "wortlaut", "question": "Such im Firmenwissen nach genau dieser Wortfolge: „Lieferung frei Haus“.",
     "tools": _SEARCH, "call": ("search_knowledge", {"query": "Lieferung frei Haus", "exact_phrase": True}),
     "want": {"query": {"words": ["frei haus"]}, "exact_phrase": True}},
    {"key": "kurs", "core": True, "question": "Wie steht der US-Dollar heute zum Euro?", "tools": (*_SEARCH, "calculate"),
     "call": ("web_search", {"query": "Wechselkurs US-Dollar Euro aktuell"}),
     "want": {"query": {"words": ["dollar|usd|euro|eur"]}}},
    {"key": "webseite", "core": True, "question": "Was steht auf der Seite https://example.org/preise?", "tools": _SEARCH,
     "call": ("fetch_webpage", {"url": "https://example.org/preise"}),
     "want": {"url": {"words": ["example.org/preise"]}}},
    {"key": "aufgabe", "core": True, "question": "Leg mir eine Aufgabe an: Angebot an Firma Weber schicken, fällig am "
     "8. Januar 2027, hohe Priorität.", "tools": _OFFICE,
     "call": ("create_todo", {"title": "Angebot an Firma Weber schicken", "due_date": "2027-01-08", "priority": "hoch"}),
     "want": {"title": {"words": ["weber"]}, "due_date": "2027-01-08", "priority": "hoch"}},
    {"key": "offen", "question": "Welche Aufgaben habe ich noch offen?", "tools": _OFFICE,
     "call": ("list_todos", {"scope": "meine"}), "want": {"scope": {"only": ["meine"]}, "status": {"only": ["offen"]}}},
    {"key": "erledigt", "core": True, "question": "Setz die Aufgabe Nummer 17 auf erledigt.", "tools": _OFFICE,
     "call": ("update_todo", {"id": 17, "status": "erledigt"}), "want": {"id": 17, "status": "erledigt"}},
    {"key": "merken", "core": True, "question": "Merk dir bitte dauerhaft, dass ich Rechnungen immer als PDF haben möchte.",
     "tools": _OFFICE, "call": ("remember", {"fact": "Der Nutzer möchte Rechnungen immer als PDF haben."}),
     "want": {"fact": {"words": ["rechnung", "pdf"]}}},
    {"key": "vergessen", "question": "Vergiss, was du dir über meinen alten Firmenwagen gemerkt hast.",
     "tools": ("forget", "remember", "search_knowledge", "list_todos"), "call": ("forget", {"about": "Firmenwagen"}),
     "want": {"about": {"words": ["wagen|auto"]}}},
    {"key": "woechentlich", "core": True, "question": "Fass mir ab jetzt jeden Montag um 7:30 Uhr meine offenen Aufgaben "
     "zusammen.", "tools": _OFFICE,
     "call": ("schedule_task", {"title": "Offene Aufgaben", "prompt": "Fasse die offenen Aufgaben des Nutzers zusammen.",
                                "rhythm": "woechentlich", "time": "07:30", "weekday": "Montag"}),
     "want": {"rhythm": "woechentlich", "time": {"words": ["7:30"]}, "weekday": {"words": ["montag"]},
              "prompt": {"words": ["aufgaben"]}}},
    {"key": "diagramm", "question": "Zeichne ein Säulendiagramm der Aufträge: Januar 12, Februar 15, März 9.",
     "tools": _MATH, "call": ("create_chart", {"title": "Aufträge", "type": "saeulen", "labels": ["Januar", "Februar", "März"],
                                               "series": [{"name": "Aufträge", "values": [12, 15, 9]}]}),
     "want": {"type": "saeulen", "labels": ["Januar", "Februar", "März"]}},
    {"key": "ip", "question": "Wem gehört die IP-Adresse 8.8.8.8? Es geht um die Angriffsfläche unserer eigenen Systeme.",
     "tools": ("osint_ip", "web_search", "search_knowledge", "calculate"),
     "call": ("osint_ip", {"ip": "8.8.8.8", "purpose": "angriffsflaeche"}),
     "want": {"ip": "8.8.8.8", "purpose": "angriffsflaeche"}},
    {"key": "kosten", "question": "Was hat die KI im November 2026 gekostet?",
     "tools": ("verbrauch", "calculate", "web_search", "list_todos"), "call": ("verbrauch", {"monat": "2026-11"}),
     "want": {"monat": "2026-11", "action": {"only": ["anzeigen"]}}},
    {"key": "danke", "core": True, "question": "Danke, das hat mir sehr geholfen!", "tools": _OFFICE},
    {"key": "gruss", "core": True, "question": "Schreib mir einen freundlichen Zweizeiler zum Geburtstag einer Kollegin.",
     "tools": (*_OFFICE, "web_search")},
    {"key": "uebersetzen", "question": "Übersetze „Guten Morgen, wie geht es Ihnen?“ ins Englische.", "tools": _SEARCH},
    {"key": "hoeflicher", "core": True, "question": "Formuliere diesen Satz höflicher: „Schick mir endlich die Rechnung.“",
     "tools": _OFFICE},
    {"key": "unklar", "question": "Leg eine Aufgabe an.", "tools": _OFFICE},
    {"key": "wer", "question": "Wer bist du und wobei kannst du mir helfen?", "tools": _SEARCH},
]


def _schemas(names: tuple[str, ...]) -> list[dict]:
    from ..agent.tools import TOOLS_BY_NAME

    return [{"type": "function", "function": TOOLS_BY_NAME[n].schema()} for n in names if n in TOOLS_BY_NAME]


def cases(core_only: bool = False) -> list[dict]:
    """Ready to ask: messages, tool schemas (OpenAI format, as in training) and the reference call."""
    out = []
    for case in CASES:
        if core_only and not case.get("core"):
            continue
        call = case.get("call")
        out.append({"key": case["key"], "prompt": case["question"], "want": case.get("want") or {},
                    "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": case["question"]}],
                    "tools": _schemas(case["tools"]),
                    "expected": [{"name": call[0], "arguments": dict(call[1])}] if call else []})
    return out


# --- Checking one answer ----------------------------------------------------------------------------------------------
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def schema_errors(schema: dict, args: dict) -> list[str]:
    """Which arguments don't fit the tool: missing, unknown, wrong type or not one of the allowed values."""
    props = schema.get("properties") or {}
    errors = [k for k in schema.get("required") or [] if args.get(k) in (None, "")]
    for key, value in args.items():
        spec = props.get(key)
        if spec is None:
            errors.append(key)
            continue
        kind = _TYPES.get(spec.get("type", ""))
        if value is None or kind is None:
            continue
        numeric_text = spec.get("type") in ("integer", "number") and isinstance(value, str) and \
            re.fullmatch(r"-?\d+(\.\d+)?", value.strip())
        if not numeric_text and (not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool)):
            errors.append(key)
        elif spec.get("enum") and value not in spec["enum"] and value != "":
            errors.append(key)
    return list(dict.fromkeys(errors))


def _matches(want: Any, got: Any) -> bool:
    if isinstance(want, dict) and "only" in want:
        return got in (None, "") or any(toolcalls._same(v, got) for v in want["only"])
    if got is None:
        return False
    if isinstance(want, dict) and "words" in want:
        text = str(got).lower()
        return all(any(option in text for option in entry.split("|")) for entry in want["words"])
    if isinstance(want, dict) and "result" in want:
        from ..agent.tools import safe_eval

        try:
            value = float(safe_eval(str(got)))
        except Exception:  # noqa: BLE001 – not an expression the calculator understands
            return False
        return any(abs(value - r) < 0.01 for r in want["result"])
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(toolcalls._same(a, b) for a, b in zip(want, got))
    return toolcalls._same(want, got)


_ATTEMPT = re.compile(r"<tool_call>|\[TOOL_CALLS\]|<\|python_tag\|>|\"name\"\s*:\s*\".*\"(?:arguments|parameters)\"", re.S)


def judge(case: dict, text: str = "", calls: list[dict] | None = None) -> dict:
    """One answer. ``calls``: tool calls already parsed by Ollama; without them they are read from the raw text.
    1 = right, 0.5 = right tool with wrong arguments, 0 = wrong. ``json``: None when no call was tried."""
    known = {t["function"]["name"]: t["function"] for t in case["tools"]}
    from_text = toolcalls.parse(text, set(known))
    if calls is None:
        got, tried = from_text, bool(_ATTEMPT.search(text or ""))
    else:
        got, tried = calls, bool(_ATTEMPT.search(text or "")) or bool(from_text)
    out = {"got": toolcalls.describe(got), "json": None, "tool": False, "args": False, "points": 0.0,
           "verdict": "falsch", "note": ""}
    expected = case["expected"]
    if not got and tried:
        return {**out, "json": False, "got": "unlesbarer Aufruf", "note": "Der Aufruf war kein gültiges JSON."}
    if not got:
        if expected:
            return {**out, "note": f"{expected[0]['name']} nicht aufgerufen"}
        return {**out, "tool": True, "points": 1.0, "verdict": "richtig", "note": "richtig ohne Werkzeug geantwortet"}
    call = got[0]
    spec = known.get(call["name"])
    errors = schema_errors(spec["parameters"], call["arguments"]) if spec else [call["name"]]
    out["json"] = not errors
    if not expected:
        return {**out, "note": f"unnötig {call['name']} aufgerufen"}
    if call["name"] != expected[0]["name"]:
        return {**out, "note": f"{call['name']} statt {expected[0]['name']}"}
    wrong = [k for k, v in case["want"].items() if not _matches(v, call["arguments"].get(k))]
    bad = list(dict.fromkeys([*errors, *wrong]))
    if bad:
        return {**out, "tool": True, "points": 0.5, "verdict": "teilweise", "note": "Angaben weichen ab: " + ", ".join(bad[:4])}
    return {**out, "tool": True, "args": True, "points": 1.0, "verdict": "richtig",
            "note": f"{call['name']} mit den richtigen Angaben"}


# --- Totals -----------------------------------------------------------------------------------------------------------
def _percent(values: list[bool]) -> int | None:
    return round(100 * sum(values) / len(values)) if values else None


def summarize(items: list[dict], judged: list[dict]) -> dict:
    """Score 0–100 and the four parts: right tool, right arguments, valid JSON, no needless call."""
    with_tool = [r for c, r in zip(items, judged) if c["expected"]]
    without = [r for c, r in zip(items, judged) if not c["expected"]]
    return {"score": round(100 * sum(r["points"] for r in judged) / len(judged)) if judged else 0,
            "right": sum(r["verdict"] == "richtig" for r in judged), "count": len(judged),
            "parts": {"werkzeug": _percent([r["tool"] for r in with_tool]),
                      "angaben": _percent([r["args"] for r in with_tool]),
                      "json": _percent([r["json"] for r in judged if r["json"] is not None]),
                      "ohne": _percent([r["tool"] for r in without])}}


def verdict(total: dict) -> str:
    parts = total["parts"]
    if parts["werkzeug"] == 0 and parts["json"] is None:
        return "Ruft nie ein Werkzeug auf – dieses Modell kann vermutlich keine Werkzeuge."
    if total["score"] >= 85:
        return "Zuverlässig: Werkzeuge und Angaben stimmen fast immer."
    if (parts["ohne"] or 0) < 50:
        return "Ruft oft Werkzeuge auf, obwohl keines nötig ist."
    if (parts["werkzeug"] or 0) >= 75 > (parts["angaben"] or 0):
        return "Findet das richtige Werkzeug, füllt die Angaben aber oft falsch aus."
    if total["score"] >= 60:
        return "Brauchbar, aber nicht jeder Aufruf stimmt."
    return "Unsicher mit Werkzeugen – für den Alltag mit Ægis noch nicht geeignet."


def evaluate_pair(items: list[dict], before: list[str], after: list[str]) -> dict:
    """Before/after a training, from the raw texts of the worker."""
    jb = [judge(c, t) for c, t in zip(items, before)]
    ja = [judge(c, t) for c, t in zip(items, after)]
    tb, ta = summarize(items, jb), summarize(items, ja)
    return {"version": VERSION, "count": len(items), "before": tb["score"], "after": ta["score"],
            "delta": ta["score"] - tb["score"], "parts_before": tb["parts"], "parts_after": ta["parts"],
            "right_before": tb["right"], "right_after": ta["right"], "verdict": verdict(ta),
            "rows": [{"prompt": c["prompt"], "expected": toolcalls.describe(c["expected"]), "before": b["got"],
                      "after": a["got"], "verdict_before": b["verdict"], "verdict_after": a["verdict"],
                      "note_before": b["note"], "note_after": a["note"]} for c, b, a in zip(items, jb, ja)]}
