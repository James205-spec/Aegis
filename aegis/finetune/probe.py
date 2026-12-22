"""Probelauf nach dem Bereitstellen – und die Chat-Vorlage des Basismodells für verschmolzene Modelle.

Bis 0.44 endete das Feintuning mit „bereitgestellt“, sobald Ollama das Modell angelegt hatte. Ob es danach auch
antwortet, zeigte sich erst im Chat – und gerade das ließ sich ohne echten Mac nie prüfen: Nimmt Ollama den Adapter
an? Erkennt es bei einem verschmolzenen Qwen die Werkzeug-Vorlage? Seit 0.45 stellt Ægis dem neuen Modell direkt
nach dem Anlegen eine Frage (und bei Werkzeug-Datensätzen eine Werkzeug-Frage) und wertet die Antwort aus.

``base_template``: Verschmolzene Modelle (Qwen, Gemma 3, DoRA, Voll-Training) legt Ollama aus Safetensors an und rät
die Chat-Vorlage aus der Tokenizer-Datei. Liegt das Basismodell schon in Ollama, übernimmt Ægis stattdessen dessen
geprüfte Vorlage samt Stopp-Zeichen – darin steckt auch die Werkzeug-Schreibweise, die Ollama zum Erkennen der
Aufrufe braucht.
"""
from __future__ import annotations

import inspect
import re
import shlex
from typing import Any

from ..rechner import gguf
from . import toolcalls


async def _maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def degenerate(text: str) -> str:
    """Grund, warum eine Antwort unbrauchbar ist (leer, Endlosschleife, Zeichensalat) – sonst ``""``."""
    text = (text or "").strip()
    if not text:
        return "leere Antwort"
    if re.search(r"(.)\1{29,}", text):
        return "dasselbe Zeichen in Endlosschleife"
    words = re.findall(r"\w+", text.lower())
    if len(words) >= 16 and len(set(words)) / len(words) < 0.2:
        return "wiederholt sich immer wieder"
    letters = sum(ch.isalpha() for ch in text)
    if len(text) >= 20 and letters / len(text) < 0.4:
        return "kaum lesbarer Text (Zeichensalat)"
    return ""


def _stops(parameters: str) -> list[str]:
    out = []
    for line in (parameters or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0] == "stop":
            try:
                value = shlex.split(parts[1])
            except ValueError:
                value = [parts[1].strip().strip('"')]
            out += [v for v in value if v]
    return list(dict.fromkeys(out))


async def base_setup(client: Any, base: str) -> tuple[dict, list[str]]:
    """Template, renderer and parser (``rechner.gguf.chat_setup``) and stop words of a model that is already in Ollama –
    ({}, []) if it is missing: then Ollama goes by the template inside the model file."""
    show = getattr(client, "show", None)
    if not base or show is None:
        return {}, []
    try:
        data = await _maybe(show(base))
    except Exception:  # noqa: BLE001 – Basismodell nicht in Ollama
        return {}, []
    if not isinstance(data, dict):
        return {}, []
    return gguf.chat_setup(data), _stops(str(data.get("parameters") or ""))


async def base_template(client: Any, base: str) -> tuple[str, list[str]]:
    """Chat-Vorlage und Stopp-Zeichen eines Modells, das schon in Ollama liegt – oder ("", []), wenn es fehlt."""
    setup, stops = await base_setup(client, base)
    return str(setup.get("template") or ""), stops


async def run(client: Any, name: str, messages: list[dict], tool_case: dict | None = None,
              timeout: float = 300.0) -> dict:
    """Probelauf gegen das Ollama, in dem das Modell liegt. ``tool_case``: {messages, tools, expected} aus einem
    Werkzeug-Ablauf des Datensatzes. Ergebnis: {status: ok|leer|wirr|fehler|nicht_geprueft, note, answer, seconds,
    tools: {status: ok|kein_aufruf|falsch|nicht_unterstuetzt|fehler, note}}."""
    chat = getattr(client, "chat_once", None)
    if chat is None:
        return {"status": "nicht_geprueft", "note": "Diese Ollama-Anbindung kann keinen Probelauf."}
    out: dict[str, Any] = {"question": next((m.get("content", "") for m in reversed(messages)
                                             if m.get("role") == "user"), "")[:300]}
    try:
        reply = await _maybe(chat(name, messages, max_tokens=160, timeout=timeout))
        text = str(reply.get("content") or "").strip()
        problem = degenerate(text)
        out.update(answer=text[:500], seconds=reply.get("seconds", 0),
                   status="ok" if not problem else ("leer" if problem == "leere Antwort" else "wirr"),
                   note="antwortet" if not problem else problem)
    except Exception as exc:  # noqa: BLE001
        out.update(status="fehler", note=str(exc)[:240], answer="")
    if tool_case and out["status"] in ("ok", "wirr"):
        try:
            reply = await _maybe(chat(name, tool_case["messages"], tools=tool_case["tools"], max_tokens=200,
                                      timeout=timeout))
            calls = [c for c in (toolcalls._call(tc) for tc in reply.get("tool_calls") or []) if c]
            if not calls:  # manche Vorlagen geben den Aufruf als Text zurück
                calls = toolcalls.parse(reply.get("content") or "")
            expected = tool_case.get("expected") or []
            verdict = toolcalls.score(expected, calls)
            out["tools"] = {"status": "ok" if verdict["verdict"] != "falsch" else
                            ("kein_aufruf" if expected and not calls else "falsch"),
                            "note": verdict["note"], "question": tool_case.get("question", "")[:300],
                            "call": toolcalls.describe(calls)}
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            out["tools"] = {"status": "nicht_unterstuetzt" if "does not support tools" in text.lower() else "fehler",
                            "note": text[:240], "question": tool_case.get("question", "")[:300]}
    return out
