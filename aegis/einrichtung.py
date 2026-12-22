"""Guided first start (nightly list S2): from the new administrator account to the first answer in three steps.

The page is ``#/einrichten``. This module knows what is still missing (``state``) and turns one choice – an API key, a
model on this computer or the demo mode – into all the settings that belong to it (``choose``). Everything it sets can be
changed later in the settings.

``setup_code_ok`` guards the very first account: whoever opens a fresh Ægis first becomes its administrator. The Docker
installer (deploy/docker.sh) therefore sets ``AEGIS_SETUP_CODE`` and prints a link that contains the code.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import apikeys
from .core import DEFAULT_MODEL, SETTINGS
from .localai import catalog
from .localai.ollama import OllamaError
from .localai.service import LocalAIError, local_ai

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.einrichtung")

OPEN, DONE = "offen", "fertig"
# Without a model that computes embeddings: word statistics on this device, free and offline
OFFLINE_SEARCH = {"embed_provider": "lokal", "embed_model": "hash-384"}
NO_VOICE = {"stt_provider": "aus", "tts_provider": "aus"}
# What belongs to a provider besides its key. Voice needs a provider that can do it.
PROVIDERS: dict[str, dict[str, str]] = {
    "mistral": {"llm_model": DEFAULT_MODEL, "embed_provider": "mistral", "embed_model": "mistral-embed",
                "stt_provider": "mistral", "tts_provider": "mistral", "voice_provider": "mistral"},
    "openai": {"embed_provider": "openai", "embed_model": "text-embedding-3-small", "stt_provider": "openai",
               "tts_provider": "openai", "voice_provider": "chat"},
    "anthropic": {**OFFLINE_SEARCH, **NO_VOICE, "voice_provider": "chat"},
}
# Where Ollama answers: on this computer, on the computer around the container, in its own container (deploy/docker.sh)
OLLAMA_HERE = "http://127.0.0.1:11434"
OLLAMA_AROUND = ("http://ollama:11434", "http://host.docker.internal:11434")

MAX_WRONG, LOCK_SECONDS = 10, 15 * 60
_wrong: list[float] = []


class SetupError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def setup_code_ok(core: "Core", given: str) -> bool:
    """True without a code in the configuration. Ten wrong tries lock the door for 15 minutes, for everybody."""
    wanted = core.config.setup_code
    if not wanted:
        return True
    _wrong[:] = [at for at in _wrong if time.time() - at < LOCK_SECONDS]
    if len(_wrong) >= MAX_WRONG:
        raise SetupError("Zu viele falsche Einrichtungs-Codes. Bitte in 15 Minuten noch einmal.", 429)
    clean = "".join(c for c in given.upper() if c.isalnum())
    if hmac.compare_digest(clean.encode(), "".join(c for c in wanted.upper() if c.isalnum()).encode()):
        return True
    _wrong.append(time.time())
    return False


def in_container() -> bool:
    return Path("/.dockerenv").exists()


# --- State --------------------------------------------------------------------------------------------------------------
def current(core: "Core") -> dict:
    """Which AI answers right now: ``art`` is lokal, schluessel, demo or empty."""
    if core.get("ai_mode") == "lokal" and core.get("local_model"):
        return {"art": "lokal", "name": core.get("local_model")}
    provider = core.get("llm_provider")
    if provider == "demo":
        return {"art": "demo", "name": ""}
    spec = apikeys.get_spec(f"{provider}_api_key")
    if spec and apikeys.status(core, spec)["state"] not in ("fehlt", "fehler"):
        return {"art": "schluessel", "anbieter": provider, "name": spec.name, "modell": core.get("llm_model")}
    return {"art": "", "name": ""}


async def _find_ollama(core: "Core") -> str:
    """Address of a running Ollama: the one from the settings, else the first of the usual places. "" = none."""
    service = local_ai(core)
    places = list(dict.fromkeys([core.get("ollama_url"), OLLAMA_HERE, *(OLLAMA_AROUND if in_container() else ())]))

    async def answers(url: str) -> bool:
        try:
            await asyncio.wait_for(service.client(url).version(), 2.5)
            return True
        except (OllamaError, asyncio.TimeoutError, OSError):
            return False

    found = await asyncio.gather(*(answers(url) for url in places))
    return next((url for url, ok in zip(places, found) if ok), "")


async def state(core: "Core") -> dict:
    service = local_ai(core)
    url = await _find_ollama(core)
    if url and url != core.get("ollama_url"):
        core.set("ollama_url", url)  # only an address from the fixed list above
        service.forget_nodes()
    nodes = await service.nodes(fresh=True)
    here = next((n for n in nodes if n["id"] == "hier"), None)
    hardware = (here or {}).get("hardware") or {}
    best = catalog.recommend(hardware) if hardware.get("ram_gb") else None
    ready = [m for n in nodes if n["online"] for m in n["model_names"] if not catalog.is_helper(m)]
    waiting = _waiting(core)
    return {
        "offen": core.get("einrichtung") != DONE,
        "firma": "" if core.get("company_name") == SETTINGS["company_name"].default else core.get("company_name"),
        "ki": current(core),
        "anbieter": [{"id": key, "name": spec.name, "url": spec.get_url, "kosten": spec.cost, "schritte": list(spec.steps),
                      "gesetzt": bool(core.get(spec.setting))}
                     for key in PROVIDERS if (spec := apikeys.get_spec(f"{key}_api_key"))],
        "lokal": {
            "ollama": bool(ready) or bool(here and here["online"]), "installiert": sorted(set(ready)),
            "empfehlung": {k: best.get(k) for k in ("tag", "name", "size_gb", "speed_tps")} if best else None,
            "ram": hardware.get("ram_gb"), "laedt": waiting,
        },
    }


# --- Choices ------------------------------------------------------------------------------------------------------------
async def choose(core: "Core", user: dict, kind: str, *, provider: str = "", key: str = "", model: str = "", ip: str = "") -> dict:
    waiting = _tasks.pop(id(core), None)
    if waiting:
        waiting.cancel()  # the newest choice counts; the download itself goes on
    if kind == "schluessel":
        note = await _with_key(core, user, provider, key.strip(), ip)
    elif kind == "lokal":
        note = await _on_this_computer(core, user, model.strip())
    elif kind == "demo":
        note = await _demo(core, user, ip)
    else:
        raise SetupError("Unbekannte Auswahl.")
    return {**await state(core), "hinweis": note}


async def _apply(core: "Core", user: dict, values: dict[str, str], ip: str) -> None:
    from .routers.admin import apply_settings  # the same checks and audit log as the settings page

    await apply_settings(core, user, values, ip)


async def _with_key(core: "Core", user: dict, provider: str, key: str, ip: str) -> str:
    if provider not in PROVIDERS:
        raise SetupError("Unbekannter Anbieter.")
    setting = f"{provider}_api_key"
    before = core.get(setting)
    if not key and not before:
        raise SetupError("Bitte den Schlüssel einfügen.")
    if key:
        core.set(setting, key, user["id"])
    result = await apikeys.check(core, setting)
    if result["ok"] is False:
        core.set(setting, before, user["id"])  # a wrong key never replaces a working one
        raise SetupError(result["message"])
    models = core.get_list(f"{provider}_models")
    await _apply(core, user, {"llm_provider": provider, "llm_model": models[0] if models else "", "telegram_model": "",
                              **PROVIDERS[provider]}, ip)
    if core.get("ai_mode") == "lokal":
        await local_ai(core).set_mode("standard", user=user)
    core.audit("einrichtung_ki", result["name"], user, ip)
    return "" if result["ok"] else result["message"]  # service unreachable: saved, but say so


async def _demo(core: "Core", user: dict, ip: str) -> str:
    await _apply(core, user, {"llm_provider": "demo", **OFFLINE_SEARCH, **NO_VOICE}, ip)
    if core.get("ai_mode") == "lokal":
        await local_ai(core).set_mode("standard", user=user)
    core.audit("einrichtung_ki", "Demo-Modus", user, ip)
    return ""


async def _on_this_computer(core: "Core", user: dict, model: str) -> str:
    service = local_ai(core)
    if not model:
        raise SetupError("Bitte ein Modell auswählen.")
    nodes = await service.nodes(fresh=True)
    try:
        if any(model in n["model_names"] for n in nodes):
            await _activate(core, user, model)
            return ""
        if model not in catalog.BY_TAG:
            raise SetupError("Dieses Modell kennt Ægis nicht. Andere Modelle gibt es unter Lokale KI.")
        await service.start_download("hier", model, user)
    except LocalAIError as exc:
        raise SetupError(str(exc), exc.status if exc.status >= 400 else 422) from exc
    _tasks[id(core)] = asyncio.create_task(_when_loaded(core, user, model), name="aegis-einrichtung")
    return ""


async def _activate(core: "Core", user: dict, model: str) -> None:
    await local_ai(core).set_mode("lokal", model, user)
    # Search and voice must not point to a provider without a key; with a key they stay as they are
    values: dict[str, str] = {}
    if core.get("embed_provider") in PROVIDERS and not core.get(f"{core.get('embed_provider')}_api_key"):
        values |= OFFLINE_SEARCH
    for part in ("stt_provider", "tts_provider"):
        if core.get(part) in PROVIDERS and not core.get(f"{core.get(part)}_api_key"):
            values[part] = "aus"
    if values:
        await _apply(core, user, values, "")
    core.audit("einrichtung_ki", f"Lokal: {model}", user)


_tasks: dict[int, asyncio.Task] = {}


def _waiting(core: "Core") -> dict | None:
    """The download the guide started: it switches to the model by itself once that is there, page open or not."""
    rows = [d for d in local_ai(core).download_list() if d.get("node") == "hier" and not d.get("as_name")]
    task = _tasks.get(id(core))
    if not rows or not task:
        return None
    row: dict[str, Any] = max(rows, key=lambda d: d.get("started") or 0)
    # Between the end of the download and the switch to the model the guide still has to wait
    status = "laedt" if row["status"] == "fertig" and not task.done() else row["status"]
    return {"modell": row["model"], "status": status, "geladen": row.get("completed") or 0, "gesamt": row.get("total") or 0,
            "fehler": row.get("error") or ""}


async def _when_loaded(core: "Core", user: dict, model: str) -> None:
    service = local_ai(core)
    try:
        while True:
            await asyncio.sleep(1)
            row = next((d for d in service.download_list() if d.get("node") == "hier" and d["model"] == model), None)
            if row is None or row["status"] == "laedt":
                if row is None:
                    return
                continue
            if row["status"] == "fertig":
                service.forget_nodes()
                await _activate(core, user, model)
            return
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 – the page shows that the AI is still missing, the log says why
        log.exception("Switching to %s after the download", model)
