"""Art, Wichtigkeit und Thema eines Eintrags.

* Art: ``modell`` (neue Modellkennung oder neues Modell-Repo), ``repo``, ``release``, ``beitrag`` (Blog,
  Changelog, Hacker News), ``post`` (X, Instagram, Bluesky).
* Wichtigkeit: ``hoch`` löst sofort eine Mitteilung aus. Neue Modellkennungen sind immer wichtig – außer es ist
  nur ein datierter Schnappschuss eines schon bekannten Modells. Texte werden wichtig, wenn sie nach einer
  Modell-Ankündigung klingen oder ein eigenes Stichwort enthalten.
* Thema: Dieselbe Neuigkeit taucht oft an mehreren Stellen auf (OpenRouter, Anbieter-API, Hugging Face). Das Thema
  fasst sie zusammen; gemeldet wird nur die erste Sichtung.
"""
from __future__ import annotations

import re

from .catalog import PROVIDER_NAMES

KIND_OF = {"models": "modell", "hf": "modell", "github_org": "repo", "github_search": "repo", "release": "release",
           "feed": "beitrag", "page": "beitrag", "hn": "beitrag", "x": "post", "instagram": "post", "bluesky": "post"}
KIND_LABELS = {"modell": "Modell", "repo": "Repo", "release": "Release", "beitrag": "Beitrag", "post": "Post"}
LEVELS = ["niedrig", "normal", "hoch"]

_DATE_SUFFIX = re.compile(r"[-_@](20\d{2}-?\d{2}-?\d{2}|\d{4}|\d{6}|\d{8}|latest|exp|experimental)$")
_MODEL_NAME = (r"(gpt|o\d\b|claude|opus|sonnet|haiku|gemini|gemma|llama|mistral|magistral|codestral|"
               r"voxtral|pixtral|ministral|devstral|grok|deepseek|qwen|kimi|glm|phi-?\d|flux|sora|veo|imagen|"
               r"stable diffusion|nova|command|granite|whisper|dall[- ]?e|codex|model\b|modell)")
_ANNOUNCE = (r"(introduc\w+|announc\w+|releas\w+|launch\w+|unveil\w+|meet\b|now available|is here|available today|"
             r"general availability|generally available|new model|rolling out|open[- ]sourc\w+|stellt .* vor|"
             r"veröffentlich\w+|vorgestellt|ab sofort|ist da\b)")
# Modellname mit Versionsnummer in einer Überschrift („Claude Opus 5“, „Gemini 3.5 Flash“) – bei Quellen der Labore
TITLE_MODEL = re.compile(
    r"\b(gpt|chatgpt|claude|opus|sonnet|haiku|gemini|gemma|llama|grok|deepseek|qwen|mistral|magistral|codestral|voxtral|"
    r"devstral|ministral|kimi|glm|phi|flux|sora|veo|imagen|nova|granite)\b[- ]?(?:[a-z]+[- ]){0,2}v?\d+(?:\.\d+)?\b", re.I)
ANNOUNCEMENT = re.compile(rf"(?:{_ANNOUNCE}.{{0,80}}{_MODEL_NAME})|(?:{_MODEL_NAME}.{{0,80}}{_ANNOUNCE})", re.I | re.S)


def words(setting: str) -> list[str]:
    return [w.strip().lower() for w in (setting or "").replace(",", "\n").splitlines() if w.strip()]


def contains(text: str, terms: list[str]) -> str:
    low = text.lower()
    return next((t for t in terms if t in low), "")


def model_topic(ident: str) -> str:
    """„openai/gpt-5.5“, „gpt-5.5-2026-11-01“ und „GPT-5.5“ ergeben dasselbe Thema."""
    name = ident.strip().lower().rsplit("/", 1)[-1]
    for _ in range(3):
        stripped = _DATE_SUFFIX.sub("", name)
        if stripped == name:
            break
        name = stripped
    return "m:" + re.sub(r"[^a-z0-9]+", "-", name).strip("-")


def is_snapshot(ident: str) -> bool:
    """Trägt die Kennung ein Datum oder „latest“ – also vermutlich nur ein Schnappschuss?"""
    return bool(_DATE_SUFFIX.search(ident.strip().lower().rsplit("/", 1)[-1]))


def provider_of(ident: str, fallback: str = "") -> str:
    if "/" in ident:
        return PROVIDER_NAMES.get(ident.split("/", 1)[0].lower(), fallback or ident.split("/", 1)[0])
    low = ident.lower()
    for prefix, name in (("gpt", "OpenAI"), ("o1", "OpenAI"), ("o3", "OpenAI"), ("o4", "OpenAI"), ("claude", "Anthropic"),
                         ("gemini", "Google"), ("gemma", "Google"), ("mistral", "Mistral"), ("grok", "xAI"),
                         ("deepseek", "DeepSeek"), ("llama", "Meta"), ("qwen", "Alibaba")):
        if low.startswith(prefix):
            return fallback or name
    return fallback


def bump(priority: str, to: str = "hoch") -> str:
    """Hebt die Wichtigkeit an – Quellen mit „niedrig“ (Presse) kommen höchstens auf „normal“."""
    if priority == "niedrig":
        return "normal"
    return to if LEVELS.index(to) > LEVELS.index(priority) else priority


def classify(source: dict, entry, keywords: list[str], known_topic: bool) -> dict:
    """Liefert kind, priority, topic, provider und einen Grund (``why``) für die Einstufung."""
    kind = entry.kind or KIND_OF.get(source["kind"], "beitrag")
    priority = source.get("priority") or "normal"
    text = f"{entry.title}\n{entry.summary}"
    why = ""
    if kind == "modell":
        topic = model_topic(entry.ext_id)
        provider = provider_of(entry.ext_id, source.get("provider") or "")
        if source["kind"] == "models":
            priority = "hoch"
            if known_topic and is_snapshot(entry.ext_id):
                priority, why = "normal", "Schnappschuss eines bekannten Modells"
    else:
        topic = "u:" + (entry.url or entry.ext_id)
        provider = entry.provider or source.get("provider") or ""
        if kind == "release":
            pass  # Versionshinweise von Werkzeugen sprechen ständig von „release“ und „model“ – nur Stichwörter zählen
        elif ANNOUNCEMENT.search(text):
            priority, why = bump(priority), "klingt nach einer Modell-Ankündigung"
        elif priority != "niedrig" and source["kind"] != "hn" and TITLE_MODEL.search(entry.title):
            priority, why = "hoch", "Modellname mit Versionsnummer im Titel"
    hit = contains(text, keywords)
    if hit:
        priority, why = "hoch", f"Stichwort „{hit}“"
    return {"kind": kind, "priority": priority, "topic": topic[:300], "provider": provider, "why": why}
