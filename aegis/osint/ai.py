"""Gemeinsame Helfer für die KI-Schritte der Recherche (Impressum lesen, Bilder beschreiben).

Alle KI-Schritte laufen über den Anbieter, den ein Administrator eingerichtet hat (Standard: Mistral). Im
Demo-Modus oder ohne Schlüssel entfallen sie – die regelbasierten Prüfungen laufen immer.
"""
from __future__ import annotations

import base64
import json
import re

PROVIDERS = ("mistral", "openai", "anthropic", "custom")
VISION_DEFAULT = {"mistral": "mistral-medium-latest"}


def resolve(core, wanted: str, defaults: dict[str, str] | None = None) -> tuple[str, str] | None:
    """(Anbieter, Modell) aus einer Einstellung wie „mistral:mistral-medium-latest“ oder nur „mistral-large-latest“ –
    oder ``None`` im Demo-Modus. Steht kein Anbieter davor, entscheidet die Kennung (siehe ``llm.split_model``)."""
    from ..llm import split_model

    wanted = (wanted or "").strip()
    provider, model = split_model(core, wanted)
    if not wanted and defaults and provider in defaults:
        model = defaults[provider]
    if provider not in PROVIDERS or not model:
        return None
    return provider, model


def _ready(core, target: tuple[str, str] | None) -> tuple[str, str] | None:
    """Nur Anbieter mit hinterlegtem Schlüssel – sonst entfällt der Schritt still (kein Fehler im Bericht)."""
    if target is None:
        return None
    from ..llm import get_provider

    try:
        return target if get_provider(core, target[0]).configured else None
    except Exception:  # noqa: BLE001 – unbekannter Anbieter
        return None


def text_model(core) -> tuple[str, str] | None:
    """Sprachmodell für Textaufgaben der Recherche – dasselbe wie für die KI-Analyse."""
    if not core.get_bool("osint_ai_enabled"):
        return None
    return _ready(core, resolve(core, core.get("osint_ai_model")))


def vision_model(core) -> tuple[str, str] | None:
    if not core.get_bool("osint_vision_enabled"):
        return None
    return _ready(core, resolve(core, core.get("osint_vision_model"), VISION_DEFAULT))


def json_from(text: str):
    """Liest das JSON-Objekt aus einer Modellantwort (auch in ```json-Blöcken oder mit Text drumherum)."""
    raw = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.S)
    if fenced:
        raw = fenced.group(1)
    elif not raw.startswith("{"):
        start, end = raw.find("{"), raw.rfind("}")
        raw = raw[start:end + 1] if 0 <= start < end else raw
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("kein JSON-Objekt")
    return data


def image_part(provider_id: str, data: bytes, mime: str) -> dict:
    """Bild als Nachrichtenteil im Format des jeweiligen Anbieters."""
    encoded = base64.b64encode(data).decode()
    if provider_id == "anthropic":
        return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": encoded}}
    uri = f"data:{mime};base64,{encoded}"
    if provider_id == "mistral":
        return {"type": "image_url", "image_url": uri}
    return {"type": "image_url", "image_url": {"url": uri}}


async def ask(core, target: tuple[str, str], messages: list[dict], temperature: float = 0.1) -> tuple[str, str]:
    """Fragt das Modell. Liefert (Antworttext, Anzeigename des Anbieters). Wirft LLMError bei Fehlern."""
    from ..llm import LLMError, get_provider

    provider = get_provider(core, target[0])
    if not provider.configured:
        raise LLMError(f"Für {provider.label} ist kein API-Schlüssel hinterlegt.")
    result = await provider.chat(target[1], messages, temperature=temperature)
    return result.text or "", provider.label
