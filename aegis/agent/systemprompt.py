"""Systemprompt einsehen und ändern (nur Administratoren) – gemeinsam für Einstellungen → Systemprompt und den Chat.

Geändert wird nur die Vorlage (der feste Teil). Was je Nachricht wechselt, hängt Ægis weiter selbst an, damit Wissen,
Skills und Gedächtnis nicht verloren gehen, wenn jemand die Vorlage umschreibt.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from ..core import Core
from ..llm import estimate_tokens
from . import bausteine
from .lean import SLIM, load_tool, short_prompt
from .runner import (MAX_PROMPT_CHARS, PLACEHOLDERS, PROMPT_VARIANTS, custom_template, default_template,
                     system_prompt)
from .skills import active_skills
from .tools import TOOLS, TOOLS_BY_NAME, ToolContext, tools_for

log = logging.getLogger("aegis.agent")

AUTOMATIC = [
    "Die Werkzeuge mit ihren Beschreibungen (eigene Liste neben dem Prompt, siehe „Werkzeuge“)",
    "Wissensdatenbanken, die Ægis für die jeweilige Nachricht ausgewählt hat",
    "Skills (erprobte Anleitungen), die eingeschaltet sind",
    "Was Ægis sich über die Person gemerkt hat (Gedächtnis)",
    "„Zusätzliche Anweisungen für Ægis“ unter Modelle & Anbieter",
    "Je nach Gespräch: Recherche-Akte, WhatsApp-Kontakte, Ablage-Regeln, Sprachmodus",
]


class PromptError(ValueError):
    """Text ist für den Nutzer bestimmt."""


def _variant(variant: str | None) -> str:
    key = (variant or "voll").strip().lower()
    if key not in PROMPT_VARIANTS:
        raise PromptError(f"Unbekannte Variante „{variant}“. Möglich: {', '.join(PROMPT_VARIANTS)}.")
    return key


def preview(core: Core, user: dict, variant: str, template: str | None = None, channel: str = "web") -> dict:
    """Der vollständige Systemprompt, wie ihn das Modell für ``user`` bekäme – mit Beispiel-Wissensdatenbanken."""
    variant = _variant(variant)
    if template is not None and len(template) > MAX_PROMPT_CHARS:
        raise PromptError(f"Der Systemprompt darf höchstens {MAX_PROMPT_CHARS:,} Zeichen lang sein.".replace(",", "."))
    schemas: list[dict] = []
    if variant == "kurz":
        text = short_prompt(core, user, channel, template)
    else:
        kbs = [kb for kb in core.kb.list_for(user)][:3]
        text = system_prompt(core, user, channel, kbs, active_skills(core), None, compact=variant == "kompakt",
                             template=template)
        schemas = request_tools(core, user, channel, local=variant == "kompakt")
    tools_text = json.dumps(schemas, ensure_ascii=False, indent=2) if schemas else ""
    return {"variant": variant, "text": text, "tokens": estimate_tokens(text), "chars": len(text),
            "tools": schemas, "tools_tokens": estimate_tokens(json.dumps(schemas, ensure_ascii=False)) if schemas else 0,
            "tools_text": tools_text,
            "tools_note": "" if variant != "kompakt" else (
                "Lokale Modelle bekommen je Nachricht nur die passenden Werkzeuge aus dieser Liste (gekürzte "
                "Beschreibungen, wo es sie gibt) und dazu „werkzeuge_laden“, um weitere Bereiche nachzuladen.")}


def request_tools(core: Core, user: dict, channel: str = "web", local: bool = False) -> list[dict]:
    """Die Werkzeugliste, wie Ægis sie dem Modell schickt – mit den Beschreibungen des Admins."""
    from .lean import schema as lean_schema

    own = bausteine.tool_overrides(core)
    ctx = ToolContext(core=core, user=user, channel=channel)
    tools = tools_for(ctx)
    if not active_skills(core):
        tools = [t for t in tools if t.name != "load_skill"]
    if local and not core.get_bool("local_allow_web"):
        tools = [t for t in tools if t.category != "Web"]
    return [bausteine.tool_schema(core, lean_schema(t) if local else t.schema(), own) for t in tools]


def _params(schema: dict) -> list[dict]:
    required = set(schema.get("required") or [])
    out = []
    for name, spec in (schema.get("properties") or {}).items():
        kind = spec.get("type", "")
        if kind == "array" and isinstance(spec.get("items"), dict):
            kind = f"Liste ({spec['items'].get('type', '')})"
        out.append({"name": name, "type": kind, "description": spec.get("description", ""),
                    "required": name in required, "enum": spec.get("enum") or spec.get("items", {}).get("enum") or []})
    return out


def tools_overview(core: Core, user: dict) -> list[dict]:
    own = bausteine.tool_overrides(core)
    disabled = core.disabled_tools()
    ctx = ToolContext(core=core, user=user)
    usable = {t.name for t in tools_for(ctx)}
    rows = []
    for tool in TOOLS:
        custom = own.get(tool.name, "")
        rows.append({
            "name": tool.name, "label": tool.label, "category": tool.category, "default": tool.description,
            "custom": custom, "customized": bool(custom), "description": custom or tool.description,
            "local_default": SLIM[tool.name]["description"] if tool.name in SLIM else "",
            "params": _params(tool.parameters), "disabled": tool.name in disabled,
            "usable": tool.name in usable,
            "tokens": estimate_tokens(json.dumps(bausteine.tool_schema(core, tool.schema(), own), ensure_ascii=False)),
        })
    return rows


def blocks_overview(core: Core) -> list[dict]:
    own = bausteine.block_overrides(core)
    return [{"id": b.id, "label": b.label, "when": b.when, "default": b.default, "custom": own.get(b.id, ""),
             "customized": b.id in own, "text": own.get(b.id) or b.default, "editable": True,
             "placeholders": [{"key": f"{{{k}}}", "help": v} for k, v in b.placeholders.items()]}
            for b in bausteine.BLOCKS.values()]


def computed_sections(core: Core, user: dict) -> list[dict]:
    """Abschnitte, die Ægis je Nachricht aus Daten berechnet – nur zum Ansehen, mit einem echten Beispiel."""
    from .runner import _CHANNELS, _delegation

    out = []

    def add(section_id: str, label: str, when: str, make) -> None:
        try:
            example = make() or ""
        except Exception:  # noqa: BLE001 – ein Beispiel darf die Seite nie verhindern
            log.exception("Beispiel für %s", section_id)
            example = ""
        out.append({"id": section_id, "label": label, "when": when, "example": example, "editable": False})

    add("kanal", "Kanal ({kanal})", "Setzt Ægis für den Platzhalter {kanal} ein – je nachdem, woher die Nachricht kommt.",
        lambda: "\n".join(["- Weboberfläche.", *(f"- {v}" for v in _CHANNELS.values())]))

    def routing() -> str:
        from ..rag import routing as kb_routing

        if not core.kb.list_for(user):
            return "(Es gibt noch keine Wissensdatenbank – dann fehlt dieser Abschnitt.)"
        return kb_routing.route(core, user, "Was steht im Handbuch zum Urlaub?").prompt(social=True)
    add("datenbanken", "Datenbank-Auswahl für diese Nachricht",
        "Bei jeder Nachricht, sobald es Wissensdatenbanken gibt: welche Ægis nutzen soll und welche nicht. Beispiel "
        "für „Was steht im Handbuch zum Urlaub?“.", routing)
    add("team", "KI-Team-Liste mit Hinweis",
        "Wenn es KI-Mitarbeiter gibt: der Baustein „KI-Team – Aufträge abgeben“ plus die Liste der Mitarbeiter und, "
        "wenn einer passt, ein Hinweis. Beispiel für „Recherchiere die Firma Polarstern GmbH“.",
        lambda: _delegation(core, "Recherchiere die Firma Polarstern GmbH")
        or "(Kein KI-Mitarbeiter eingeschaltet – dann fehlt dieser Abschnitt.)")

    def persona() -> str:
        from ..team.service import team

        agents = team(core).list_agents(enabled_only=True)
        if not agents:
            return "(Kein KI-Mitarbeiter eingeschaltet.)"
        return team(core).persona_prompt(agents[0], "web") + "\n\n## Regeln von Ægis\n\n…"
    add("mitarbeiter", "Rolle eines KI-Mitarbeiters",
        "Wenn ein KI-Mitarbeiter antwortet: Seine Rolle (unter KI-Team bearbeitbar) ersetzt den ersten Absatz der "
        "Grundanweisung, darunter folgen die Regeln von Ægis.", persona)

    def loader() -> str:
        tool = load_tool(tools_for(ToolContext(core=core, user=user)), [TOOLS_BY_NAME["search_knowledge"]],
                         active_skills(core))
        return json.dumps(tool.schema(), ensure_ascii=False, indent=2) if tool else ""
    add("werkzeuge_laden", "Werkzeug „werkzeuge_laden“ (lokale Modelle)",
        "Lokale Modelle bekommen nur die nötigsten Werkzeuge und dieses Werkzeug mit dem Katalog der übrigen Bereiche.",
        loader)
    add("uhrzeit", "Uhrzeit in der Frage (lokale Modelle)",
        "Bei lokalen Modellen hängt Ægis die Uhrzeit an die Frage statt an den Prompt – so muss Ollama den Prompt "
        "nicht jedes Mal neu einlesen.", lambda: f"(Jetzt: {dt.datetime.now().strftime('%H:%M')} Uhr)")
    return out



def overview(core: Core, user: dict) -> dict:
    variants = []
    for key, (setting, label, help_) in PROMPT_VARIANTS.items():
        custom = custom_template(core, key)
        default = default_template(key)
        active = custom or default
        row = core.db.one("SELECT s.updated_at, u.name FROM settings s LEFT JOIN users u ON u.id = s.updated_by "
                          "WHERE s.key = ?", (setting,)) if custom else None
        variants.append({
            "id": key, "label": label, "help": help_, "default": default, "custom": custom,
            "customized": bool(custom), "template": active, "tokens": estimate_tokens(active),
            "updated_at": row["updated_at"] if row else None, "updated_by": row["name"] if row else None,
        })
    return {"variants": variants, "placeholders": [{"key": f"{{{k}}}", "help": v} for k, v in PLACEHOLDERS.items()],
            "automatic": AUTOMATIC, "max_chars": MAX_PROMPT_CHARS,
            "active_variant": "kompakt" if core.get("ai_mode") == "lokal" else "voll",
            "blocks": blocks_overview(core), "computed": computed_sections(core, user),
            "tools_count": len(TOOLS), "tools_customized": len(bausteine.tool_overrides(core))}


def save_block(core: Core, admin: dict, block_id: str, text: str | None, ip: str = "") -> bool:
    if admin.get("role") != "admin":
        raise PromptError("Nur Administratoren können den Systemprompt ändern.")
    try:
        return bausteine.save_block(core, admin, block_id, text, ip)
    except bausteine.BlockError as exc:
        raise PromptError(str(exc)) from exc


def save_tool(core: Core, admin: dict, name: str, text: str | None, ip: str = "") -> bool:
    if admin.get("role") != "admin":
        raise PromptError("Nur Administratoren können den Systemprompt ändern.")
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        raise PromptError(f"Unbekanntes Werkzeug „{name}“.")
    try:
        return bausteine.save_tool(core, admin, name, tool.description, text, ip)
    except bausteine.BlockError as exc:
        raise PromptError(str(exc)) from exc


def save(core: Core, admin: dict, variant: str, text: str | None, ip: str = "") -> dict:
    """Speichert die Vorlage. Leer oder gleich der eingebauten = zurück auf Standard (spätere Verbesserungen greifen)."""
    if admin.get("role") != "admin":
        raise PromptError("Nur Administratoren können den Systemprompt ändern.")
    variant = _variant(variant)
    text = (text or "").replace("\r\n", "\n").strip()
    if len(text) > MAX_PROMPT_CHARS:
        raise PromptError(f"Der Systemprompt darf höchstens {MAX_PROMPT_CHARS:,} Zeichen lang sein.".replace(",", "."))
    if text == default_template(variant).strip():
        text = ""
    setting = PROMPT_VARIANTS[variant][0]
    changed = text != core.get(setting).strip()
    if changed:
        core.set(setting, text, admin["id"])
        label = PROMPT_VARIANTS[variant][1]
        core.audit("systemprompt_changed", f"{label}: " + ("auf Standard zurückgesetzt" if not text
                                                            else f"angepasst ({len(text)} Zeichen)"), admin, ip)
    return {"changed": changed, "customized": bool(text), "variant": variant}
