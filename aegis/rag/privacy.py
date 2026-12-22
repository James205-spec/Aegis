"""Chat mit „nur lokal“ indexierten Wissensdatenbanken (2026-11-28).

Eine Datenbank, die nur lokal indexiert wird, soll ihren Inhalt auch im Chat nicht an eine Cloud-API geben. Vor jeder
Antwort über eine API wägt Ægis darum ab – ohne Sprachmodell, in Millisekunden:

1. Geht es in der Frage um diese Datenbank (Person, Stichwort, Name, selbst ausgewählt, „in allen Datenbanken“) oder
   findet die lokale Vorab-Suche dort passende Stellen, antwortet dieses eine Mal das **lokale Modell** – mit allen
   Datenbanken. Sichtbar über der Antwort („lokal beantwortet – betrifft …“).
2. Sonst bleibt die Antwort bei der API, und die lokalen Datenbanken sind für diesen Lauf **ausgeblendet**: Suche,
   Lesen und Tabellen liefern nichts daraus (``store.CLOUD_GUARD``).
3. Gibt es kein lokales Modell (oder steht „Chat mit lokalen Datenbanken“ auf „ausblenden“), gilt immer Fall 2 – mit
   einem Hinweis, wie die Antwort aus der lokalen Datenbank möglich wird.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .store import CLOUD_GUARD, is_local

MIN_SCORE = 0.42      # Vektorähnlichkeit, ab der eine Stelle als passend gilt
# Qwen3-Embedding bekommt die Frage mit Anweisung (store.query_text): alle Werte liegen etwas höher. Mit dem Messtest
# geprüft: Fragen ohne Bezug (Wetter, Witz, Gedicht) kommen auf höchstens 0,46, passende Stellen im Mittel auf 0,55.
MIN_SCORE_QWEN = 0.47
MIN_KEYWORD_SCORE = 0.25  # mit Stichworttreffer reicht weniger


@dataclass
class Decision:
    local_kbs: list[dict] = field(default_factory=list)   # betroffene „nur lokal“-Datenbanken in der Auswahl
    switch: bool = False                                    # diese Antwort rechnet das lokale Modell
    reason: str = ""
    hidden: list[str] = field(default_factory=list)         # für diese Antwort ausgeblendet
    hint: str = ""

    def as_meta(self) -> dict[str, Any]:
        return {"switched": self.switch, "kbs": [kb["name"] for kb in self.local_kbs], "reason": self.reason,
                "hidden": self.hidden, "hint": self.hint}


def cloud(core, provider_id: str) -> bool:
    """Geht eine Antwort mit diesem Anbieter an eine API außer Haus?"""
    from urllib.parse import urlparse

    from ..llm import CLOUD
    from ..localai.ollama import OllamaError, check_url

    if provider_id not in CLOUD:
        return False
    if provider_id != "custom":
        return True
    parsed = urlparse(core.get("custom_base_url") or "")
    if not parsed.hostname:
        return True
    try:  # eigener Endpunkt im eigenen Netz (z. B. http://192.168.1.5:11434/v1) ist keine API außer Haus
        check_url(f"{parsed.scheme or 'http'}://{parsed.netloc}")
        return False
    except OllamaError:
        return True


def local_chat_model(core) -> str:
    """Das lokale Chat-Modell, das übernehmen kann (gewählt oder zuletzt gesehen) – leer, wenn es keins gibt."""
    from ..localai.catalog import is_helper
    from ..localai.service import local_ai

    chosen = core.get("local_model")
    if chosen and not is_helper(chosen):
        return chosen
    names = sorted(n for n in local_ai(core).known_names() if n and not is_helper(n))
    return names[0] if names else ""


async def decide(core, user: dict, text: str, route) -> Decision:
    """Abwägen für eine Antwort über eine API (siehe Modulbeschreibung). Verändert ``route`` nicht."""
    by_id = {kb["id"]: kb for kb in core.kb.list_for(user)}
    local = [by_id[k] for k in route.kb_ids if k in by_id and is_local(by_id[k])]
    decision = Decision(local_kbs=local)
    if not local:
        return decision
    ids = {kb["id"] for kb in local}
    limits = {kb["id"]: MIN_SCORE_QWEN if "qwen3-embedding" in kb["embed_model"] else MIN_SCORE for kb in local}
    focused = {u["id"] for u in route.used if u.get("focus")}
    reason = ""
    if route.manual:
        reason = "selbst ausgewählt"
    elif route.everything:
        reason = "alle Datenbanken gewünscht"
    elif ids & focused:
        reason = next(u["why"] for u in route.used if u["id"] in ids & focused)
    else:  # allgemeine Datenbank: kurz lokal nachsehen, ob dort etwas zur Frage steht (Vektoren lokal gerechnet)
        token = CLOUD_GUARD.set(False)
        try:
            found = await core.kb.search(user, text, list(ids), 3, rerank=False)
        except Exception:  # noqa: BLE001 – Abwägen darf keine Antwort verhindern
            found = {"hits": []}
        finally:
            CLOUD_GUARD.reset(token)
        good = [h for h in found["hits"] if (h["score"] or 0) >= limits[h["kb_id"]]
                or (h["keyword"] and (h["score"] is None or h["score"] >= MIN_KEYWORD_SCORE))]
        if good:
            reason = f"passende Stellen in „{good[0]['kb_name']}“"
    model = local_chat_model(core) if core.get("local_kb_chat") != "ausblenden" else ""
    names = ", ".join(f"„{kb['name']}“" for kb in local)
    if reason and model:
        decision.switch, decision.reason = True, reason
        return decision
    decision.hidden = [kb["name"] for kb in local]
    decision.reason = reason or "nichts Passendes darin"
    if reason:  # betroffen, aber niemand kann lokal antworten
        decision.hint = (f"{names} wird nur lokal indexiert und geht nicht an eine API. "
                         + ("Für Antworten daraus unter Lokale KI ein Chat-Modell laden oder in den Lokal-Modus "
                            "wechseln." if not model else
                            "„Chat mit lokalen Datenbanken“ steht auf „ausblenden“ – im Lokal-Modus antwortet "
                            "Ægis daraus."))
    return decision
