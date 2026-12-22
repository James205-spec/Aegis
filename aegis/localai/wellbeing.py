"""Befinden mit dem lokalen Modell: eine behutsame Einschätzung in eigenen Worten – nur im Lokal-Modus.

Der Bereich „Befinden“ rechnet grundsätzlich ohne KI-Anbieter (feste Wortlisten, aegis/social/wellbeing.py). Läuft
Ægis im Lokal-Modus, kann zusätzlich das Modell auf dem eigenen Rechner die Zahlen in ein paar Sätze fassen. Es sieht
nur die verdichteten Werte (Wochenwerte, Arbeitsstunden, eigene Selbsteinschätzungen) – keine Nachrichten. Ohne
Lokal-Modus gibt es diese Einschätzung nicht: Sie geht nie an einen Cloud-Anbieter.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from ..llm.base import LLMError
from ..llm.ollama import LocalProvider
from .service import active

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

SYSTEM = """Du schreibst für eine einzelne Person eine kurze, freundliche Einordnung ihrer Selbstbeobachtung.
Grundlage sind nur Zahlen: wie ihre eigenen Nachrichten je Woche klangen (Wert 0–100 im Vergleich zu ihrem eigenen
üblichen Bereich), ihre Arbeitsstunden und ihre eigenen Stimmungsangaben.

Regeln
- Deutsch, Sie-Form, 4 bis 6 Sätze, ruhig und wertschätzend, ohne Fachbegriffe.
- Keine Diagnose, keine Krankheitsbegriffe, keine Vermutungen über Ursachen. Beschreibe Beobachtungen
  („In den letzten drei Wochen …“) und sage, dass Zahlen nur einen Ausschnitt zeigen.
- Schließe mit genau einer kleinen, konkreten Anregung für die nächste Woche (z. B. ein früheres Arbeitsende an
  einem Tag, eine Nachricht an einen Menschen, der guttut).
- Ist "krise_aktiv" wahr, nenne am Ende behutsam die TelefonSeelsorge (0800 111 0 111, rund um die Uhr, kostenlos).
- Keine Aufzählungszeichen, keine Überschriften."""


def available(core: "Core") -> dict:
    return {"active": active(core), "model": core.get("local_model") if active(core) else ""}


def facts(data: dict) -> dict:
    """Nur die verdichteten Werte – keine Nachrichten, keine Namen."""
    weeks = [{"woche": w.get("label") or w.get("key"), "wert": w.get("index"), "einordnung": w.get("state"),
              "arbeitsstunden": w.get("hours")} for w in (data.get("weeks") or [])[-8:]]
    marks = [{"tag": m.get("day"), "stimmung_1_bis_5": m.get("mood")} for m in (data.get("checkins") or [])[-14:]]
    return {"wochen": weeks, "aktuell": (data.get("current") or {}).get("label"),
            "wochen_unter_ueblich": (data.get("current") or {}).get("weeks_low"),
            "arbeit_und_stimmung": (data.get("compare") or {}).get("text"), "eigene_stimmungsangaben": marks,
            "krise_aktiv": bool((data.get("crisis") or {}).get("active"))}


async def reflect(core: "Core", data: dict) -> dict:
    if not active(core):
        raise LLMError("Die Einschätzung mit einem Sprachmodell gibt es nur im Lokal-Modus – das Modell läuft dann auf "
                       "Ihrem eigenen Rechner und nichts verlässt das Haus.")
    if data.get("empty"):
        raise LLMError("Für eine Einschätzung braucht Ægis zuerst eigene Nachrichten (WhatsApp-Import).")
    provider = LocalProvider(core)
    payload = json.dumps(facts(data), ensure_ascii=False)
    result = await provider.chat(core.get("local_model"), [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Die Werte der Person:\n{payload}\n\nBitte schreibe die Einordnung."},
    ], None, None, 0.4)
    from ..llm.thinking import strip

    text = strip(result.text)
    if not text:
        raise LLMError("Das lokale Modell hat keine Antwort geschrieben.")
    return {"text": text, "model": core.get("local_model")}
