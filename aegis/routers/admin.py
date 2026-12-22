"""Einstellungen, Modelle, Skills, Tools, Protokoll, Systemstatus."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..agent.tools import TOOLS
from ..agent.web import search_ready
from ..core import SETTINGS, Core
from ..db import now
from ..deps import client_ip, current_user, get_core, require_admin
from ..llm import (PROVIDER_LABELS, LLMError, chat_models, get_provider, local_mode, normalize_model, split_model,
                   suggest_models)
from ..osint import service as osint_service

router = APIRouter(prefix="/api", tags=["admin"])


def _mask(value: str) -> str:
    return "" if not value else "•" * 8 + value[-4:]


# --- Einstellungen -----------------------------------------------------------
@router.get("/settings")
def get_settings(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    items = []
    for key, spec in SETTINGS.items():
        if spec.group == "intern":
            continue
        value = core.get(key)
        items.append({
            "key": key, "group": spec.group, "label": spec.label, "help": spec.help, "kind": spec.kind,
            "secret": spec.secret, "options": list(spec.options),
            "value": "" if spec.secret else value,
            "is_set": bool(value), "hint": _mask(value) if spec.secret else "",
        })
    return {"items": items, "provider_labels": PROVIDER_LABELS, "encryption": core.db.cipher_info()}


MODEL_LISTS = ("mistral_models", "openai_models", "anthropic_models")
MODEL_FIELDS = {"llm_model": "llm_provider", "voice_model": "voice_provider"}  # Feld → Feld mit dem Anbieter
MODEL_FREE = ("osint_ai_model", "osint_scout_model", "osint_vision_model", "social_ai_model", "social_vision_model",
              "telegram_model")  # „anbieter:modell“ erlaubt


def _clean_model_setting(core: Core, key: str, value: str, values: dict) -> str:
    """Modellkennungen so speichern, wie der Anbieter sie erwartet (klein, ohne Leerzeichen, „-latest“ ergänzt)."""
    if key in MODEL_LISTS:
        provider = key.split("_")[0]
        parts = [normalize_model(provider, p) for p in value.replace("\n", ",").replace(";", ",").split(",")]
        return ", ".join(dict.fromkeys(p for p in parts if p))
    if key in MODEL_FIELDS:
        provider = str(values.get(MODEL_FIELDS[key]) or core.get(MODEL_FIELDS[key]))
        return normalize_model(provider, value)
    if key in MODEL_FREE and value:
        provider, model = split_model(core, value)
        prefixed = any(sep in value and value.split(sep)[0].strip().lower() in ("mistral", "mistral ai", "mistralai",
                       "openai", "anthropic", "claude", "custom", "eigener anbieter") for sep in (":", "/"))
        return f"{provider}:{model}" if prefixed else model
    return value


async def _model_warnings(core: Core, changed: list[str]) -> list[str]:
    """Fragt die Modellliste des Anbieters ab und meldet Kennungen, die er nicht führt – mit Vorschlägen.
    Gespeichert wird trotzdem: Ist der Anbieter gerade nicht erreichbar, soll das Speichern nicht scheitern."""
    import asyncio

    wanted: dict[str, list[tuple[str, str]]] = {}
    for key in changed:
        spec = SETTINGS[key]
        if key in MODEL_LISTS:
            for model in core.get_list(key):
                wanted.setdefault(key.split("_")[0], []).append((spec.label, model))
        elif key in MODEL_FIELDS and core.get(key):
            wanted.setdefault(core.get(MODEL_FIELDS[key]), []).append((spec.label, core.get(key)))
        elif key in MODEL_FREE and core.get(key):
            provider, model = split_model(core, core.get(key))
            wanted.setdefault(provider, []).append((spec.label, model))
    out: list[str] = []
    for provider_id, items in wanted.items():
        if provider_id not in ("mistral", "openai", "anthropic"):
            continue
        provider = get_provider(core, provider_id, raw=True)
        if not provider.configured:
            out += [f"{label}: „{model}“ gehört zu {provider.label} – dafür ist noch kein API-Key hinterlegt."
                    for label, model in items]
            continue
        try:
            available = await asyncio.wait_for(provider.list_models(), 8)
        except Exception:  # noqa: BLE001 – Anbieter nicht erreichbar oder Antwort unlesbar: Speichern geht vor
            continue
        for label, model in items:
            if available and model not in available:
                close = suggest_models(model, available)
                out.append(f"{label}: {provider.label} führt kein Modell „{model}“."
                           + (f" Meinten Sie {', '.join(close[:3])}?" if close else ""))
    return out


class SettingsError(ValueError):
    """Ungültiger Wert – Text ist für den Nutzer bestimmt."""


async def apply_settings(core: Core, admin: dict, values: dict, ip: str = "") -> dict:
    """Prüft und speichert Einstellungen – gemeinsam für die Oberfläche und den Chat (aegis/agent/control.py)."""
    changed = []
    for key, raw in values.items():
        spec = SETTINGS.get(key)
        if spec is None or spec.group == "intern":
            raise SettingsError(f"Unbekannte Einstellung: {key}")
        if raw is None:
            continue
        if spec.kind == "bool":
            value = "1" if raw in (True, "1", 1, "true") else "0"
        else:
            value = str(raw).strip()
        if spec.kind == "int" and value and not re.fullmatch(r"-?\d+", value):
            raise SettingsError(f"{spec.label}: Bitte eine ganze Zahl angeben.")
        if spec.kind == "select" and value not in spec.options:
            raise SettingsError(f"{spec.label}: Ungültige Auswahl.")
        if key in ("public_base_url", "custom_base_url", "search_base_url") and value and not re.match(r"^https?://", value):
            raise SettingsError(f"{spec.label}: Die Adresse muss mit http:// oder https:// beginnen.")
        if key in MODEL_LISTS or key in MODEL_FIELDS or key in MODEL_FREE:
            value = _clean_model_setting(core, key, value, values)
        if value != core.get(key):
            core.set(key, value, admin["id"])
            changed.append(key)
    if changed:
        # Werte geheimer Felder erscheinen nie im Protokoll
        core.audit("settings_changed", ", ".join(changed), admin, ip)
    if core.telegram is not None and any(k.startswith("telegram_") for k in changed):
        await core.telegram.restart(poll=core.config.background)
    return {"changed": changed, "warnings": await _model_warnings(core, changed)}


@router.put("/settings")
async def put_settings(values: dict[str, str | bool | int | float | None], request: Request,
                       admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await apply_settings(core, admin, values, client_ip(request))
    except SettingsError as exc:
        raise HTTPException(422, str(exc)) from exc


class ProviderRef(BaseModel):
    provider: str


@router.post("/settings/test-provider")
async def test_provider(body: ProviderRef, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Prüft den hinterlegten API-Key, indem die Modellliste des Anbieters abgerufen wird."""
    try:
        models = await get_provider(core, body.provider, raw=True).list_models()
    except LLMError as exc:
        return {"ok": False, "message": str(exc), "models": []}
    return {"ok": True, "message": f"Verbindung erfolgreich – {len(models)} Modelle verfügbar.", "models": models}


class ModelRef(BaseModel):
    model: str = ""
    kind: str = "text"  # text | vision
    setting: str = ""   # optional: Einstellung, deren gespeicherter Wert geprüft wird


_PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGM8ISfHgA0wYRUdtBIA0MoBFD5jqJkAAAAASUVORK5CYII="


@router.post("/settings/test-model")
async def test_model(body: ModelRef, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Schickt eine winzige Anfrage an genau das Modell, das eine Einstellung meint – und zeigt die Antwort des
    Anbieters im Klartext. So ist sofort zu sehen, ob eine Kennung angenommen wird (und welche es stattdessen gibt)."""
    import base64

    from ..osint import ai

    wanted = body.model.strip()
    if body.setting in MODEL_FREE and not wanted:
        wanted = core.get(body.setting)
    target = ai.resolve(core, wanted, ai.VISION_DEFAULT if body.kind == "vision" else None)
    if target is None:
        return {"ok": False, "message": "Im Demo-Modus läuft kein Sprachmodell. Unter Einstellungen → KI-Anbieter einen "
                                        "Anbieter als Standard wählen oder die Kennung mit Anbieter eintragen, z. B. "
                                        "mistral:mistral-large-latest.", "suggestions": []}
    provider_id, model = target
    provider = get_provider(core, provider_id)
    out = {"ok": False, "provider": provider_id, "provider_label": provider.label, "model": model, "suggestions": []}
    if not provider.configured:
        return {**out, "message": f"„{model}“ gehört zu {provider.label} – dafür ist noch kein API-Key hinterlegt "
                                  "(Einstellungen → Schlüssel & Zugänge)."}
    content: str | list = "Antworte nur mit dem Wort OK."
    if body.kind == "vision":
        content = [{"type": "text", "text": "Welche Farbe hat dieses Bild? Antworte mit einem Wort."},
                   ai.image_part(provider_id, base64.b64decode(_PIXEL), "image/png")]
    try:
        result = await provider.chat(model, [{"role": "user", "content": content}], temperature=0.1)
    except LLMError as exc:
        try:
            out["suggestions"] = suggest_models(model, await provider.list_models())
        except Exception:  # noqa: BLE001
            pass
        return {**out, "message": str(exc)}
    return {**out, "ok": True, "message": f"{provider.label} hat „{model}“ angenommen"
                                          + (" und das Testbild gelesen." if body.kind == "vision" else ".")
                                          + (f" Antwort: {result.text.strip()[:60]}" if result.text.strip() else "")}


@router.get("/models")
async def models(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Modellauswahl im Chat. Im Lokal-Modus (oder wenn lokale Modelle bekannt sind) kurz frisch auf die Rechner
    schauen, damit neue oder umbenannte Exemplare sofort wählbar sind – höchstens 2,5 Sekunden."""
    from ..localai.service import local_ai

    service = local_ai(core)
    if local_mode(core) or service.known_names() or core.db.val("SELECT count(*) FROM local_hosts"):
        await service.warm_names()
    return chat_models(core)


# --- Skills ------------------------------------------------------------------
class SkillBody(BaseModel):
    name: str
    description: str
    instructions: str = ""
    icon: str = "spark"
    enabled: bool = True
    kind: str = ""  # "" = Anleitung, "server" = Server-Befehle (server_skills.py); "terminal" nur mitgeliefert
    config: dict | None = None
    extra: dict | None = None  # Skill-Editor: Eingaben, Ablauf, Ressourcen, Konnektoren, Wallets, Rechte (skill_editor.py)


def _skill_fields(core: Core, admin: dict, body: SkillBody, existing: dict | None = None) -> tuple[str, str]:
    """Art und Konfiguration prüfen. Anleitungen brauchen Text, Server-Skills einen Server und Befehle."""
    from ..agent import server_skills
    from ..terminal.sessions import TerminalError

    kind = existing["kind"] if existing else body.kind
    if kind not in ("", server_skills.SERVER, server_skills.TERMINAL) or (not existing and kind == server_skills.TERMINAL):
        raise HTTPException(422, "Unbekannte Art von Skill.")
    if not body.name.strip() or not body.description.strip() or (not kind and not body.instructions.strip()):
        raise HTTPException(422, "Name, Beschreibung und Anleitung sind Pflichtfelder.")
    if not kind:
        return "", ""
    try:
        config = server_skills.validate_config(core, admin, kind, body.config)
    except TerminalError as exc:
        raise HTTPException(422, str(exc)) from exc
    return kind, json.dumps(config, ensure_ascii=False)


def _slug(name: str) -> str:
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
    return re.sub(r"[^a-z0-9]+", "-", name.lower().translate(table)).strip("-")[:40] or "skill"


@router.get("/skills")
def list_skills(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    from ..agent.server_skills import skill_out

    from ..agent.skill_editor import extra_of, may_use

    rows = core.db.q("SELECT * FROM skills ORDER BY name COLLATE NOCASE")
    if user["role"] != "admin":
        return [{**{k: r[k] for k in ("id", "slug", "name", "description", "icon", "enabled", "kind", "builtin",
                                      "updated_at")},
                 "extra": {k: v for k, v in extra_of(r).items() if k in ("color", "category", "inputs", "triggers")}}
                for r in rows if r["enabled"] and may_use(r, user)]
    return [skill_out(core, r, True) for r in rows]


def _extra_json(core: Core, body: SkillBody, existing: dict | None) -> str:
    from ..agent.skill_editor import clean_extra

    if body.extra is None:
        return existing["extra"] if existing else ""
    return json.dumps(clean_extra(core, body.extra), ensure_ascii=False)


@router.get("/skills/{skill_id}")
def get_skill(skill_id: int, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent.server_skills import skill_out

    row = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not row:
        raise HTTPException(404, "Skill nicht gefunden.")
    return skill_out(core, row, True)


@router.get("/skills/{skill_id}/versionen")
def skill_versions(skill_id: int, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent.skill_editor import versions

    return versions(core, skill_id)


@router.post("/skills/{skill_id}/versionen/{version_id}")
def restore_skill(skill_id: int, version_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent.server_skills import skill_out
    from ..agent.skill_editor import SkillEditError, restore

    row = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not row:
        raise HTTPException(404, "Skill nicht gefunden.")
    try:
        return skill_out(core, restore(core, row, version_id, admin), True)
    except SkillEditError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/skills/{skill_id}/export")
def export_skill(skill_id: int, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent.skill_editor import export_zip

    row = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not row or row.get("kind"):
        raise HTTPException(404, "Nur Anleitungs-Skills lassen sich exportieren.")
    return Response(export_zip(row), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{row["slug"]}.zip"'})


def _insert_skill(core: Core, admin: dict, name: str, description: str, instructions: str, icon: str, enabled: bool,
                  kind: str = "", config: str = "", extra: str = "") -> int:
    slug = base = _slug(name)
    n = 2
    while core.db.one("SELECT id FROM skills WHERE slug = ?", (slug,)):
        slug, n = f"{base}-{n}", n + 1
    return core.db.x(
        "INSERT INTO skills(slug, name, description, instructions, icon, enabled, builtin, created_at, kind, config, "
        "extra, updated_at) VALUES(?,?,?,?,?,?,0,?,?,?,?,?)",
        (slug, name, description, instructions, icon, int(enabled), now(), kind, config, extra, now()))


@router.post("/skills/import")
async def import_skill(file: UploadFile = File(...), admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent.server_skills import skill_out
    from ..agent.skill_editor import SkillEditError, clean_extra, parse_import

    data = await file.read(25 * 1024 * 1024 + 1)
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "Die Datei ist zu groß (höchstens 25 MB).")
    try:
        fields = parse_import(file.filename or "", data)
    except SkillEditError as exc:
        raise HTTPException(422, str(exc)) from exc
    extra = json.dumps(clean_extra(core, fields["extra"]), ensure_ascii=False)
    skill_id = _insert_skill(core, admin, fields["name"], fields["description"], fields["instructions"], fields["icon"],
                             False, extra=extra)
    core.audit("skill_importiert", f"{fields['name']} aus {file.filename}", admin)
    return skill_out(core, core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,)), True)


@router.post("/skills/{skill_id}/kopie")
def copy_skill(skill_id: int, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Eigene Kopie – auch von mitgelieferten Skills, um sie frei umzubauen."""
    from ..agent.server_skills import skill_out

    row = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not row or row.get("kind") == "terminal":
        raise HTTPException(404, "Skill nicht gefunden.")
    new_id = _insert_skill(core, admin, f"{row['name']} (Kopie)", row["description"], row["instructions"], row["icon"],
                           False, row.get("kind") or "", row.get("config") or "", row.get("extra") or "")
    core.audit("skill_created", f"{row['name']} (Kopie)", admin)
    return skill_out(core, core.db.one("SELECT * FROM skills WHERE id = ?", (new_id,)), True)


@router.post("/skills")
def add_skill(body: SkillBody, request: Request, admin: dict = Depends(require_admin),
              core: Core = Depends(get_core)):
    from ..agent.server_skills import skill_out

    kind, config = _skill_fields(core, admin, body)
    skill_id = _insert_skill(core, admin, body.name.strip()[:80], body.description.strip()[:1000],
                             body.instructions.strip()[:200_000], body.icon, body.enabled, kind, config,
                             _extra_json(core, body, None))
    core.audit("skill_created", body.name.strip() + (f" (Server-Skill: {config})" if kind else ""), admin, client_ip(request))
    return skill_out(core, core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,)), True)


@router.put("/skills/{skill_id}")
def edit_skill(skill_id: int, body: SkillBody, request: Request, admin: dict = Depends(require_admin),
               core: Core = Depends(get_core)):
    from ..agent.server_skills import skill_out

    existing = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not existing:
        raise HTTPException(404, "Skill nicht gefunden.")
    kind, config = _skill_fields(core, admin, body, existing)
    from ..agent.skill_editor import snapshot

    snapshot(core, existing, admin)
    core.db.x("UPDATE skills SET name = ?, description = ?, instructions = ?, icon = ?, enabled = ?, config = ?, extra = ?, "
              "updated_at = ? WHERE id = ?",
              (body.name.strip()[:80], body.description.strip()[:1000], body.instructions.strip()[:200_000], body.icon,
               int(body.enabled), config, _extra_json(core, body, existing), now(), skill_id))
    core.audit("skill_updated", body.name.strip() + (f" (Server-Skill: {config})" if kind else "")
               + ("" if existing["enabled"] == int(body.enabled) else (" – eingeschaltet" if body.enabled else " – ausgeschaltet")),
               admin, client_ip(request))
    return skill_out(core, core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,)), True)


class SkillTryBody(BaseModel):
    steps: list[int] | None = None
    values: dict | None = None


@router.post("/skills/{skill_id}/probelauf")
async def try_skill(skill_id: int, body: SkillTryBody, admin: dict = Depends(require_admin),
                    core: Core = Depends(get_core)):
    """Server-Skill einmal von Hand ausführen (Knopf „Jetzt testen“) – genauso, wie es der Agent täte."""
    from ..agent import server_skills
    from ..terminal.sessions import TerminalError

    skill = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not skill or skill.get("kind") != server_skills.SERVER:
        raise HTTPException(404, "Server-Skill nicht gefunden.")
    try:
        return await server_skills.run_skill(core, admin, skill, body.steps, body.values, "probelauf")
    except TerminalError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/skills/{skill_id}")
def delete_skill(skill_id: int, request: Request, admin: dict = Depends(require_admin),
                 core: Core = Depends(get_core)):
    skill = core.db.one("SELECT * FROM skills WHERE id = ?", (skill_id,))
    if not skill:
        raise HTTPException(404, "Skill nicht gefunden.")
    if skill["builtin"]:
        raise HTTPException(409, "Mitgelieferte Skills können nur deaktiviert, nicht gelöscht werden.")
    core.db.x("DELETE FROM skills WHERE id = ?", (skill_id,))
    core.audit("skill_deleted", skill["name"], admin, client_ip(request))
    return {"ok": True}


# --- Tools -------------------------------------------------------------------
@router.get("/tools")
def list_tools(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    disabled = core.disabled_tools()
    notes = {
        "send_email": "" if core.get("smtp_host") else "Benötigt SMTP-Zugangsdaten (Einstellungen → E-Mail).",
        "send_telegram_message": "" if core.telegram is not None and core.telegram.running
        else "Benötigt einen aktiven Telegram-Bot (Einstellungen → Telegram).",
        "web_search": search_ready(core),
        "create_skill": "" if user["role"] == "admin" else "Steht nur Administratoren zur Verfügung.",
    }
    if not osint_service.allowed(core, user):
        notes.update({t.name: "Recherche ist für Ihre Rolle nicht freigegeben (Einstellungen → OSINT)."
                      for t in TOOLS if t.name.startswith("osint_")})
    return [{"name": t.name, "label": t.label, "description": t.description, "category": t.category,
             "enabled": t.name not in disabled, "note": notes.get(t.name, "")} for t in TOOLS]


class ToolToggle(BaseModel):
    name: str
    enabled: bool


@router.put("/tools")
def toggle_tool(body: ToolToggle, request: Request, admin: dict = Depends(require_admin),
                core: Core = Depends(get_core)):
    if body.name not in {t.name for t in TOOLS}:
        raise HTTPException(404, "Tool nicht gefunden.")
    disabled = core.disabled_tools()
    (disabled.discard if body.enabled else disabled.add)(body.name)
    core.set("disabled_tools", json.dumps(sorted(disabled)), admin["id"])
    core.audit("tool_toggled", f"{body.name}: {'an' if body.enabled else 'aus'}", admin, client_ip(request))
    return {"ok": True}


# --- Protokoll & Status ------------------------------------------------------
@router.get("/audit")
def audit(limit: int = 200, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return core.db.q("SELECT id, ts, actor, action, detail, ip FROM audit_log ORDER BY id DESC LIMIT ?",
                     (max(1, min(limit, 1000)),))


@router.get("/telegram/status")
def telegram_status(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    if core.sync is not None and core.sync.is_client():
        # Gekoppeltes Gerät: Der Bot läuft auf dem Pi – dessen Stand zeigen (sonst hieße es hier „nicht eingerichtet“)
        from ..sync import SyncError

        try:
            return {**core.sync.remote("GET", "/api/sync/telegram-status"), "ort": "pi"}
        except SyncError as exc:
            return {"enabled": False, "running": False, "username": "", "ort": "pi",
                    "error": f"Der Telegram-Bot läuft auf dem Pi. {exc}"}
    status = core.telegram.status() if core.telegram is not None else {"enabled": False, "running": False,
                                                                        "username": "", "error": ""}
    return status


@router.get("/files/{file_id}")
def download_file(file_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    from fastapi.responses import Response
    from urllib.parse import quote

    row = core.db.one("SELECT * FROM files WHERE id = ?", (file_id,))
    if not row or (row["user_id"] != user["id"] and user["role"] != "admin"):
        raise HTTPException(404, "Datei nicht gefunden.")
    return Response(bytes(row["content"]), media_type=row["mime"], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row['name'])}",
        "X-Content-Type-Options": "nosniff",
    })


# --- Systemprompt (nur Administratoren) --------------------------------------------------------------------------
class PromptBody(BaseModel):
    variant: str = "voll"
    text: str | None = None


@router.get("/systemprompt")
def get_systemprompt(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent import systemprompt

    return systemprompt.overview(core, admin)


@router.post("/systemprompt/vorschau")
def preview_systemprompt(body: PromptBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    from ..agent import systemprompt

    try:
        return systemprompt.preview(core, admin, body.variant, body.text)
    except systemprompt.PromptError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/systemprompt")
def put_systemprompt(body: PromptBody, request: Request, admin: dict = Depends(require_admin),
                     core: Core = Depends(get_core)):
    from ..agent import systemprompt

    try:
        result = systemprompt.save(core, admin, body.variant, body.text, client_ip(request))
    except systemprompt.PromptError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {**result, **systemprompt.overview(core, admin)}


class BlockBody(BaseModel):
    id: str
    text: str | None = None


@router.put("/systemprompt/baustein")
def put_prompt_block(body: BlockBody, request: Request, admin: dict = Depends(require_admin),
                     core: Core = Depends(get_core)):
    from ..agent import systemprompt

    try:
        changed = systemprompt.save_block(core, admin, body.id, body.text, client_ip(request))
    except systemprompt.PromptError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"changed": changed, **systemprompt.overview(core, admin)}


class ToolDescBody(BaseModel):
    name: str
    text: str | None = None


@router.put("/systemprompt/werkzeug")
def put_tool_description(body: ToolDescBody, request: Request, admin: dict = Depends(require_admin),
                         core: Core = Depends(get_core)):
    from ..agent import systemprompt

    try:
        changed = systemprompt.save_tool(core, admin, body.name, body.text, client_ip(request))
    except systemprompt.PromptError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"changed": changed, "tools": systemprompt.tools_overview(core, admin)}


@router.get("/systemprompt/werkzeuge")
def get_prompt_tools(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Eigene Abfrage: Die Werkzeugliste ist groß und wird erst geladen, wenn jemand den Reiter öffnet."""
    from ..agent import systemprompt

    return {"tools": systemprompt.tools_overview(core, admin)}
