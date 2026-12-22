"""LLM-Anbieter: Mistral (Standard), OpenAI, Anthropic, eigene Endpunkte, Demo."""
from __future__ import annotations

from ..core import Core
from .anthropic import AnthropicProvider
from .base import ChatResult, LLMError, Provider, ToolCall, estimate_tokens
from .local import DemoProvider, LocalEmbedder
from .ollama import LocalProvider, redirect
from .openai_compat import MistralProvider, OpenAICompatProvider, OpenAIProvider

__all__ = [
    "ChatResult", "LLMError", "Provider", "ToolCall", "estimate_tokens", "get_provider",
    "chat_models", "context_window", "PROVIDER_LABELS", "split_model", "normalize_model", "suggest_models",
]

PROVIDER_LABELS = {
    "mistral": "Mistral AI",
    "openai": "OpenAI",
    "anthropic": "Anthropic (Claude)",
    "custom": "Eigener Anbieter",
    "demo": "Demo-Modus",
    "lokal": "Lokal (offline)",
    "ollama": "Lokal (eigener Rechner)",
}
CLOUD = ("mistral", "openai", "anthropic", "custom")

# Näherungswerte; unter Einstellungen → KI je Modell überschreibbar.
_CONTEXT_WINDOWS = [
    ("mistral-small", 128_000), ("mistral-medium", 128_000), ("mistral-large", 128_000),
    ("magistral", 128_000), ("voxtral", 32_000), ("codestral", 256_000), ("open-mistral-nemo", 128_000), ("pixtral", 128_000),
    ("ministral-14b", 256_000), ("ministral-8b-2512", 256_000), ("ministral-3b-2512", 256_000), ("ministral", 128_000),
    ("gpt-5", 400_000), ("gpt-4.1", 1_000_000), ("gpt-4o", 128_000), ("o3", 200_000), ("o4", 200_000),
    ("claude", 200_000), ("aegis-demo", 128_000),
]


def get_provider(core: Core, provider_id: str, *, raw: bool = False) -> Provider:
    """Der Anbieter zu einer Kennung. Im Lokal-Modus bekommt, wer einen Cloud-Anbieter verlangt, das lokale Modell
    (aegis/llm/ollama.py) – außer ``raw`` (nur für das Prüfen hinterlegter Schlüssel, ohne Firmendaten)."""
    provider = _provider(core, provider_id)
    if raw:
        return provider
    if provider_id not in CLOUD or not local_mode(core):
        return in_language(_metered(core, provider_id, provider) if provider_id in CLOUD else provider)
    if provider_id == "custom" and _private(core.get("custom_base_url")):
        return in_language(_metered(core, provider_id, provider))  # eigener Endpunkt im eigenen Netz ist schon lokal
    return in_language(redirect(core, provider))  # lokale Antworten verbucht aegis/localai/service.py


def in_language(provider: Provider) -> Provider:
    """Answers in the user's language (nightly list L4f): when the request, the Telegram chat or a background job runs
    in another language than German, every chat call gets one closing line in its system message. The prompts
    themselves stay German – the models read them fine, and fine-tuned local models were trained on them."""
    from .. import servertext

    chat = provider.chat

    async def chat_in_language(model, messages, tools=None, on_delta=None, temperature=0.3, **extra):
        return await chat(model, servertext.with_language_note(messages), tools, on_delta, temperature, **extra)

    provider.chat = chat_in_language  # type: ignore[method-assign]
    return provider


def _metered(core: Core, provider_id: str, provider: Provider) -> Provider:
    """Verbrauch & Kosten (aegis/usage.py): jeden Chat- und Embedding-Aufruf mit seinen Tokens verbuchen. Ersetzt nur
    die Methoden dieses Objekts – ``isinstance`` und Sonderfunktionen (OCR) bleiben unberührt."""
    from .. import usage

    chat, embed = provider.chat, provider.embed

    async def metered_chat(model, messages, tools=None, on_delta=None, temperature=0.3, **extra):
        result = await chat(model, messages, tools, on_delta, temperature, **extra)
        usage.record(core, provider_id, normalize_model(provider_id, model), messages, result.text,
                     result.prompt_tokens, result.completion_tokens)
        return result

    async def metered_embed(model, texts):
        vectors = await embed(model, texts)
        usage.record(core, provider_id, model, None, "", sum(estimate_tokens(t) for t in texts), 0, kind="embed")
        return vectors

    provider.chat = metered_chat  # type: ignore[method-assign]
    provider.embed = metered_embed  # type: ignore[method-assign]
    return provider


def local_mode(core: Core) -> bool:
    from ..localai.service import active

    return active(core)


def _private(url: str) -> bool:
    from ..localai.ollama import OllamaError, check_url

    try:
        return bool(url) and bool(check_url(url))
    except OllamaError:
        return False


def _provider(core: Core, provider_id: str) -> Provider:
    transport = core.http_transport
    if provider_id == "mistral":
        return MistralProvider(core.get("mistral_api_key"), transport=transport)
    if provider_id == "openai":
        return OpenAIProvider(core.get("openai_api_key"), transport=transport)
    if provider_id == "anthropic":
        return AnthropicProvider(core.get("anthropic_api_key"), transport=transport)
    if provider_id == "custom":
        return OpenAICompatProvider(core.get("custom_api_key"), core.get("custom_base_url"),
                                    transport=transport, label=core.get("custom_label") or None)
    if provider_id == "demo":
        return DemoProvider(core.config.demo_delay)
    if provider_id == "lokal":
        return LocalEmbedder()
    if provider_id == "ollama":
        return LocalProvider(core)
    raise LLMError(f"Unbekannter Anbieter: {provider_id}")


def chat_models(core: Core, *, with_local: bool = True) -> list[dict]:
    """Alle Modelle, die im Chat zur Auswahl stehen (nur konfigurierte Anbieter).

    Im API-Modus stehen die lokalen Modelle (auch eigene Exemplare mit ihren Anzeigenamen) unter den Cloud-Modellen –
    so lässt sich unten im Chat jedes umbenannte Modell direkt wählen (2026-11-27). ``with_local=False``: nur
    die Cloud (z. B. Lehrer-Auswahl im Feintuning, die lokale Modelle selbst aufführt)."""
    if local_mode(core):  # Lokal-Modus: nur lokale Modelle
        return local_models(core)
    default = (core.get("llm_provider"), normalize_model(core.get("llm_provider"), core.get("llm_model")))
    models: list[dict] = []
    for pid in ("mistral", "openai", "anthropic", "custom"):
        provider = get_provider(core, pid)
        if not provider.configured:
            continue
        for model in dict.fromkeys(normalize_model(pid, m) for m in core.get_list(f"{pid}_models")):
            models.append({"provider": pid, "provider_label": provider.label, "model": model})
    if default[0] == "demo":
        models.append({"provider": "demo", "provider_label": PROVIDER_LABELS["demo"], "model": "aegis-demo"})
    elif default[1] and not any((m["provider"], m["model"]) == default for m in models):
        provider = get_provider(core, default[0])
        if provider.configured:  # Standardmodell steht nicht in der Liste des Anbieters – trotzdem anbieten
            models.insert(0, {"provider": default[0], "provider_label": provider.label, "model": default[1]})
    for m in models:
        m["default"] = (m["provider"], m["model"]) == default or (m["provider"] == "demo" == default[0])
        m["context_window"] = context_window(core, m["model"])
        m["group"] = m["provider_label"]
    if with_local:
        models += [{**m, "default": False} for m in local_models(core, chosen_only_if_known=True)]
    return models


def local_models(core: Core, *, chosen_only_if_known: bool = False) -> list[dict]:
    """Die lokalen Modelle für die Auswahl im Chat – ohne Netz: was Ægis zuletzt auf den Rechnern gesehen hat (bleibt
    auch nach Kopieren, Umbenennen und Löschen aktuell), vor dem ersten Blick das Register. Eigene Exemplare stehen
    mit ihrem Anzeigenamen da (z. B. „Kai-Coder“ statt kai-coder:8b), sortiert nach Namen, das gewählte zuerst."""
    from ..localai.catalog import is_helper
    from ..localai.models import labels
    from ..localai.service import local_ai

    chosen = core.get("local_model")
    known = {n for n in local_ai(core).known_names() if n and not is_helper(n)}
    if chosen and (known or not chosen_only_if_known):
        known.add(chosen)
    shown = labels(core)
    window = core.get_int("local_context", 16384)
    out = [{"provider": "ollama", "provider_label": PROVIDER_LABELS["ollama"], "model": name, "default": name == chosen,
            "label": shown.get(name, ""), "context_window": window, "local": True, "group": "Lokal"}
           for name in known]
    return sorted(out, key=lambda m: (not m["default"], (m["label"] or m["model"]).lower()))


def context_window(core: Core, model: str) -> int:
    for line in core.get("context_windows").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == model and value.strip().isdigit():
            return int(value.strip())
    for prefix, size in _CONTEXT_WINDOWS:
        if model.startswith(prefix):
            return size
    return 128_000


# --- Modellkennungen ---------------------------------------------------------------------------------------
# Woran sich erkennen lässt, zu welchem Anbieter eine Kennung gehört – wenn kein Anbieter davorsteht.
_FAMILIES = {
    "mistral": ("mistral-", "magistral-", "pixtral-", "ministral-", "codestral", "devstral", "open-mistral",
                "open-mixtral", "voxtral-"),
    "openai": ("gpt-", "o1", "o3", "o4", "chatgpt-"),
    "anthropic": ("claude-",),
}
# Kurzformen, die Mistral nur mit „-latest“ annimmt
_MISTRAL_ALIASES = ("mistral-large", "mistral-medium", "mistral-small", "mistral-tiny", "magistral-medium",
                    "magistral-small", "pixtral-large", "pixtral-12b", "codestral", "devstral-medium", "devstral-small",
                    "ministral-3b", "ministral-8b", "ministral-14b", "mistral-ocr", "voxtral-small", "voxtral-mini")
_PREFIXES = {"ollama": "ollama", "lokal": "ollama", "mistral": "mistral", "mistral ai": "mistral", "mistralai": "mistral", "openai": "openai",
             "anthropic": "anthropic", "claude": "anthropic", "custom": "custom", "eigener anbieter": "custom"}
KNOWN = ("mistral", "openai", "anthropic", "custom")


def normalize_model(provider_id: str, model: str) -> str:
    """Bringt eine von Hand eingetragene Kennung in die Form, die der Anbieter erwartet: ohne Anführungszeichen und
    Leerzeichen, klein geschrieben („Mistral Large“ → „mistral-large-latest“). Eigene Endpunkte bleiben unberührt –
    dort sind Groß-/Kleinschreibung und Doppelpunkte Teil der Kennung (z. B. „llama3:8b“)."""
    text = " ".join((model or "").strip().strip("\"'„“”‚‘’`").split())
    if provider_id not in ("mistral", "openai", "anthropic") or not text:
        return text
    text = text.lower().replace(" ", "-").replace("_", "-")
    if provider_id == "mistral" and text in _MISTRAL_ALIASES:
        text += "-latest"
    return text


def _family(model: str) -> str:
    low = (model or "").strip().lower().replace(" ", "-")
    return next((pid for pid, heads in _FAMILIES.items() if low.startswith(heads)), "")


def split_model(core: Core, wanted: str, fallback_model: str = "") -> tuple[str, str]:
    """(Anbieter, Modell) aus einer Eingabe wie „mistral-large-latest“, „mistral:magistral-medium-latest“,
    „Mistral: Mistral Large“ oder „custom:mein-modell“.

    Ohne Anbieter davor entscheidet die Kennung: Ein Mistral-Modell geht an Mistral – auch wenn der Standard-Anbieter
    des Chats ein anderer ist (früher ging es an den Standard-Anbieter, der es ablehnte). Bei eigenen Endpunkten
    als Standard bleibt alles dort, denn die führen oft Modelle mit denselben Namen."""
    default = core.get("llm_provider")
    text = (wanted or "").strip()
    if not text:
        return default, normalize_model(default, fallback_model or core.get("llm_model"))
    for separator in (":", "/"):
        head, found, tail = text.partition(separator)
        provider = _PREFIXES.get(head.strip().lower())
        if found and provider and tail.strip():
            return provider, normalize_model(provider, tail)
    if default == "custom":
        return default, normalize_model(default, text)
    for pid in ((default,) if default in KNOWN else ()) + tuple(p for p in KNOWN if p != default):
        if normalize_model(pid, text) in [normalize_model(pid, m) for m in core.get_list(f"{pid}_models")]:
            return pid, normalize_model(pid, text)  # steht in der Modellliste dieses Anbieters
    family = _family(text)
    if family and default != "custom" and family != default:
        return family, normalize_model(family, text)
    return default, normalize_model(default, text)


def suggest_models(wanted: str, available: list[str], limit: int = 5) -> list[str]:
    """Die ähnlichsten verfügbaren Kennungen zu einer abgelehnten Eingabe."""
    import difflib

    low = (wanted or "").lower().replace(" ", "-")
    pool = sorted(set(available))
    stem = low.removesuffix("-latest")
    hits = sorted((m for m in pool if m.startswith(stem) or stem.startswith(m.removesuffix("-latest"))),
                  key=lambda m: (not m.endswith("-latest"), len(m)))  # gleiche Modellreihe zuerst, „-latest“ vorn
    hits += [m for m in difflib.get_close_matches(low, pool, n=limit, cutoff=0.55) if m not in hits]
    return hits[:limit]
