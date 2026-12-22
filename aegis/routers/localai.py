"""Lokale KI: Modus, Rechner, Modelle, Downloads, Hardware-Scanner (aegis/localai).

  GET    /api/lokal                        Überblick (Modus, Rechner, Modelle, Downloads, Katalog mit Passung)
  GET    /api/lokal/matrix                 Übersicht Modelle × Hardware
  POST   /api/lokal/modus                  Standard/Lokal umschalten (Administratoren)
  POST   /api/lokal/modell                 Modell für den Lokal-Modus wählen
  POST   /api/lokal/einstellungen          Websuche, Mitrechnen, Ollama-Adresse, Kontextfenster
  POST   /api/lokal/download, …/abbrechen  Modell herunterladen bzw. Download abbrechen
  POST   /api/lokal/loeschen               Modell komplett löschen
  POST   /api/lokal/messen                 Tempo messen
  GET    /api/lokal/angleichen             was auf diesem Gerät fehlt, das andere Geräte haben (Modelle angleichen)
  POST   /api/lokal/angleichen             fehlendes Modell holen ({model}) oder alle ({alle: true}); PUT …/modus
  POST   /api/lokal/scan                   Hardware dieses Rechners neu scannen
  POST   /api/lokal/rechner                weiteren Rechner hinzufügen (offenes Ollama, liefert Scanner-Befehl)
  POST   /api/lokal/rechner/koppeln        Ægis KI-Rechner koppeln (Adresse + Code vom PC)
  POST   /api/lokal/rechner/{id}/aktualisieren  Hardware eines KI-Rechners neu abfragen
  POST   /api/lokal/rechner/{id}/code      neuer Scanner-Code;  PUT …/hardware  von Hand;  DELETE …  entfernen
  GET    /api/lokal/scanner/{code}         Scanner-Skript (für den anderen Rechner, nur mit gültigem Code)
  POST   /api/lokal/scanner/{code}         Ergebnis des Scanners
  POST   /api/lokal/knoten/poll            gekoppelter Mac fragt nach Arbeit (Geräte-Anmeldung wie beim Abgleich)
  POST   /api/lokal/knoten/jobs/{id}       Mac liefert Text/Ergebnis zu einem Auftrag
  POST   /api/lokal/knoten/auftrag         gekoppeltes Gerät gibt einem anderen Gerät einen Auftrag (Antwort als Strom)
  GET    /api/lokal/dieser-pc              eingebauter KI-Rechner der Windows-App (an/aus, Autostart, Status)
  PUT    /api/lokal/dieser-pc              ein-/ausschalten;  POST …/aktion {aktion: ollama-starten|ollama-installieren|code}
  GET    /api/lokal/ordner                 Modellordner: Ollama-Ordner, Eingang für neue Modelle, installierte Dateien
  POST   /api/lokal/ordner/oeffnen         Ordner im Explorer/Finder öffnen ({was: eingang|ollama|modell, model})
  POST   /api/lokal/ordner/uebernehmen     Datei aus dem Eingang zu einem Ollama-Modell machen ({key, label})
  POST   /api/lokal/ordner/vergessen       Fehler vergessen (Datei wieder als neu zeigen);  POST …/auto {on}
  PUT    /api/lokal/ordner/datei?name=…    .gguf-Datei per Drag & Drop in den Eingang legen (Rohdaten, gestreamt)
  POST   /api/lokal/ordner/ollama          Ollama auf diesem Rechner installieren oder starten ({aktion})
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import current_user, get_core, require_admin
from ..localai import hardware
from ..localai.ollama import OllamaError, check_url
from ..localai.ordner import FolderError, folder
from ..localai.service import LocalAIError, local_ai
from .sync import _device

router = APIRouter(prefix="/api/lokal", tags=["lokale-ki"])
MAX_SCAN_BYTES = 64 * 1024


def _fail(exc: LocalAIError | OllamaError) -> HTTPException:
    return HTTPException(getattr(exc, "status", 400), str(exc))


def _base(request: Request, core: Core) -> str:
    return core.base_url() or str(request.base_url).rstrip("/")


@router.get("")
async def overview(frisch: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    data = await local_ai(core).overview(fresh=frisch)
    data["admin"] = user["role"] == "admin"
    if user["role"] != "admin":  # Adressen und Downloads der Rechner sehen nur Administratoren
        for node in data["nodes"]:
            node.pop("url", None)
    data["agents"] = _agent_models(core)
    data["settings"] = {"ollama_url": core.get("ollama_url"), "context": core.get_int("local_context", 16384),
                        "think": core.get("local_think"), "fallback": core.get_bool("local_fallback"),
                        "keep_alive": core.get("local_keep_alive") or "immer", "preload": core.get_bool("local_preload"),
                        "routing": core.get_bool("local_routing")}
    return data


def _agent_models(core: Core) -> list[dict]:
    """Welcher KI-Mitarbeiter rechnet mit welchem eigenen lokalen Modell (für die Liste der installierten Modelle)."""
    try:
        from ..team.service import team

        svc = team(core)
        return [{"name": a["name"], "model": a["local_model"]} for a in svc.list_agents() if a.get("local_model")]
    except Exception:  # noqa: BLE001 – Lokale KI funktioniert auch ohne KI-Team
        return []


@router.get("/matrix")
async def matrix(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    return await local_ai(core).matrix()


class ModeBody(BaseModel):
    mode: str = Field(max_length=20)
    model: str = Field(default="", max_length=120)
    node: str = Field(default="", max_length=80)


@router.post("/modus")
async def set_mode(body: ModeBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).set_mode(body.mode, body.model, user, node=body.node or None)
    except LocalAIError as exc:
        raise _fail(exc) from exc


class ModelBody(BaseModel):
    model: str = Field(max_length=120)
    node: str = Field(default="", max_length=80)
    label: str = Field(default="", max_length=80)  # Download: eigenes Exemplar mit diesem Namen


class CopyBody(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    label: str = Field(max_length=80)
    node: str = Field(default="", max_length=80)
    with_training: bool = False  # Standard: frisch aus dem Basismodell, ohne Feintuning (2026-11-30)


class RenameBody(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    label: str = Field(default="", max_length=80)


@router.post("/modell")
async def choose(body: ModelBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).choose(body.model.strip(), user, node=body.node.strip() or None)
    except LocalAIError as exc:
        raise _fail(exc) from exc


class SettingsBody(BaseModel):
    allow_web: bool | None = None
    share: bool | None = None
    ollama_url: str | None = Field(default=None, max_length=200)
    context: int | None = Field(default=None, ge=2048, le=262144)
    think: str | None = Field(default=None, pattern="^(auto|aus|an)$")
    fallback: bool | None = None
    keep_alive: str | None = Field(default=None, pattern="^(30m|2h|24h|immer)$")
    preload: bool | None = None
    routing: bool | None = None


@router.post("/einstellungen")
async def settings(body: SettingsBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    if body.allow_web is not None:
        core.set("local_allow_web", "1" if body.allow_web else "0", user["id"])
    if body.share is not None:
        core.set("local_share", "1" if body.share else "0", user["id"])
    if body.context is not None:
        core.set("local_context", str(body.context), user["id"])
    if body.think is not None:
        core.set("local_think", body.think, user["id"])
    if body.fallback is not None:
        local_ai(core).set_fallback(body.fallback, user)
    if body.keep_alive is not None:
        core.set("local_keep_alive", body.keep_alive, user["id"])
    if body.preload is not None:
        core.set("local_preload", "1" if body.preload else "0", user["id"])
    if body.routing is not None:
        core.set("local_routing", "1" if body.routing else "0", user["id"])
    if body.ollama_url is not None:
        try:
            core.set("ollama_url", check_url(body.ollama_url), user["id"])
        except OllamaError as exc:
            raise _fail(exc) from exc
    local_ai(core).forget_nodes()
    core.audit("lokal_einstellungen", ", ".join(k for k, v in body.model_dump().items() if v is not None), user)
    return {"ok": True}


class PreloadBody(BaseModel):
    model: str = Field(default="", max_length=120)


@router.post("/vorladen")
async def preload(body: PreloadBody, _: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Lokales Modell schon in den (Grafik-)Speicher holen – der Chat ruft das beim Öffnen und beim Wechsel des Modells
    auf, damit die erste Antwort ohne Ladezeit beginnt. Liegt es dort schon, passiert nichts."""
    if not core.get_bool("local_preload"):
        return {"ok": False, "off": True, "message": "Vorladen ist unter Lokale KI → Einrichten ausgeschaltet."}
    return await local_ai(core).preload(body.model.strip())


class RouteTestBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    model: str = Field(default="", max_length=120)


@router.get("/routing")
async def routing_overview(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Modell-Routing: wofür sich jedes lokale Modell nach seinen Trainingsdaten eignet."""
    from ..localai import routing

    return {"enabled": core.get_bool("local_routing"), "models": await routing.overview(core),
            "min_score": routing.MIN_SCORE, "margin": routing.MARGIN}


@router.post("/routing/testen")
async def routing_test(body: RouteTestBody, _: dict = Depends(current_user), core: Core = Depends(get_core)):
    from ..localai import routing

    return await routing.explain(core, body.text, body.model.strip())


@router.post("/download")
async def download(body: ModelBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).start_download(body.node, body.model, user, label=body.label)
    except (LocalAIError, Exception) as exc:  # LLMError: Mac nicht erreichbar
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(getattr(exc, "status", 400), str(exc)) from exc


@router.post("/kopie")
async def copy_model(body: CopyBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Dasselbe Modell noch einmal – als eigenes Exemplar mit eigenem Namen (z. B. eins je KI-Mitarbeiter)."""
    try:
        return await local_ai(core).copy_model(body.model.strip(), body.label, body.node.strip(), user,
                                               with_training=body.with_training)
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.post("/umbenennen")
def rename_model(body: RenameBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return local_ai(core).rename_model(body.model, body.label, user)
    except LocalAIError as exc:
        raise _fail(exc) from exc


# --- Modelle angleichen: alle Geräte haben dieselben Modelle (2026-12-01) ---------------------------------------
class MirrorBody(BaseModel):
    model: str = Field(default="", max_length=160)
    alle: bool = False


class MirrorModeBody(BaseModel):
    modus: str = Field(pattern="^(auto|fragen|aus)$")


@router.get("/angleichen")
async def mirror_plan(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    service = local_ai(core)
    plan = await service.angleich.plan()
    trainings = core.finetune.training_status() if core.finetune is not None else []
    return {**plan, "status": service.angleich.status(), "trainings": [t for t in trainings if not t["here"]]}


@router.post("/angleichen")
async def mirror_fetch(body: MirrorBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    service = local_ai(core)
    try:
        if body.alle or not body.model.strip():
            return await service.angleich.fetch_all(user)
        return await service.angleich.fetch(body.model.strip(), user)
    except (LocalAIError, ValueError, OllamaError) as exc:
        raise HTTPException(getattr(exc, "status", 400), str(exc)) from exc


@router.put("/angleichen/modus")
async def mirror_mode(body: MirrorModeBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    core.set("local_mirror", body.modus, user["id"])
    core.audit("lokal_angleichen_modus", body.modus, user)
    service = local_ai(core)
    if body.modus == "auto":
        import asyncio

        asyncio.get_running_loop().create_task(service.angleich.tick())
    return await mirror_plan(user, core)


@router.post("/download/abbrechen")
async def cancel(body: ModelBody, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).cancel_download(body.node, body.model)
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.post("/loeschen")
async def delete(body: ModelBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).delete_model(body.node, body.model.strip(), user)
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.post("/messen")
async def measure(body: ModelBody, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).measure(body.node, body.model)
    except (LocalAIError, Exception) as exc:  # noqa: BLE001
        raise HTTPException(getattr(exc, "status", 502), str(exc)) from exc


@router.post("/scan")
async def rescan(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    info = hardware.cached(core, refresh=True)
    local_ai(core).forget_nodes()
    return info


class HostBody(BaseModel):
    name: str = Field(max_length=60)
    url: str = Field(max_length=200)


def _commands(base: str, code: str) -> dict:
    url = f"{base}/api/lokal/scanner/{code}"
    return {"url": url, "python": f"python3 -c \"import urllib.request as u;exec(u.urlopen('{url}').read())\"",
            "curl": f"curl -fsSL {url} | python3 -"}


@router.post("/rechner")
async def add_host(body: HostBody, request: Request, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        host = local_ai(core).add_host(body.name, body.url, user)
    except LocalAIError as exc:
        raise _fail(exc) from exc
    return {**host, "commands": _commands(_base(request, core), host["code"])}


class PairBody(BaseModel):
    url: str = Field(max_length=200)
    code: str = Field(max_length=20)
    name: str = Field(default="", max_length=60)


@router.post("/rechner/koppeln")
async def pair_host(body: PairBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).pair_host(body.url, body.code, body.name, user)
    except LocalAIError as exc:
        raise _fail(exc) from exc


class OwnRechnerBody(BaseModel):
    enabled: bool | None = None
    autostart: bool | None = None


class OwnActionBody(BaseModel):
    aktion: str = Field(pattern="^(ollama-starten|ollama-installieren|code)$")


@router.get("/dieser-pc")
async def own_rechner(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await local_ai(core).own_rechner()


@router.put("/dieser-pc")
async def set_own_rechner(body: OwnRechnerBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).set_own_rechner(body.enabled, body.autostart, user)
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.post("/dieser-pc/aktion")
async def own_rechner_action(body: OwnActionBody, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).own_rechner_action(body.aktion)
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.post("/rechner/{node_id}/aktualisieren")
async def refresh_host(node_id: str, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await local_ai(core).refresh_host(node_id)
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.post("/rechner/{node_id}/code")
async def new_code(node_id: str, request: Request, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        code = local_ai(core).scan_code(node_id)
    except LocalAIError as exc:
        raise _fail(exc) from exc
    return {**code, "commands": _commands(_base(request, core), code["code"])}


class HardwareBody(BaseModel):
    ram_gb: float = Field(gt=0, le=4096)
    chip: str = Field(default="", max_length=80)
    gpu: str = Field(default="", max_length=80)
    vram_gb: float = Field(default=0, ge=0, le=1024)


@router.put("/rechner/{node_id}/hardware")
async def host_hardware(node_id: str, body: HardwareBody, _: dict = Depends(require_admin),
                        core: Core = Depends(get_core)):
    service = local_ai(core)
    try:
        name = next((n["name"] for n in await service.nodes() if n["id"] == node_id), "Rechner")
        return service.set_host_hardware(node_id, hardware.manual(name, body.ram_gb, body.gpu, body.vram_gb, body.chip))
    except LocalAIError as exc:
        raise _fail(exc) from exc


@router.delete("/rechner/{node_id}")
async def remove_host(node_id: str, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        local_ai(core).remove_host(node_id, user)
    except LocalAIError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


def _valid_code(core: Core, code: str) -> bool:
    import hashlib

    from ..db import now

    digest = hashlib.sha256((code or "").encode()).hexdigest()
    return bool(core.db.one("SELECT id FROM local_hosts WHERE scan_code = ? AND scan_until > ?", (digest, now())))


@router.get("/scanner/{code}", response_class=PlainTextResponse)
def scanner_script(code: str, request: Request, core: Core = Depends(get_core)):
    """Das Scanner-Skript für den anderen Rechner – dieselbe Datei wie aegis/localai/hardware.py."""
    if not _valid_code(core, code):
        raise HTTPException(404, "Der Scanner-Code ist ungültig oder abgelaufen.")
    source = Path(hardware.__file__).read_text(encoding="utf-8")
    target = f"{_base(request, core)}/api/lokal/scanner/{code}"
    return PlainTextResponse(source.replace('if __name__ == "__main__":  # pragma: no cover\n    import sys\n\n'
                                            '    main(sys.argv[1] if len(sys.argv) > 1 else "")',
                                            f'if __name__ == "__main__":  # pragma: no cover\n    main({target!r})'),
                             media_type="text/x-python; charset=utf-8")


@router.post("/scanner/{code}")
async def scanner_result(code: str, request: Request, core: Core = Depends(get_core)):
    body = await request.body()
    if len(body) > MAX_SCAN_BYTES:
        raise HTTPException(413, "Zu groß.")
    try:
        import json

        info = json.loads(body or b"{}")
        if not isinstance(info, dict):
            raise ValueError
    except ValueError as exc:
        raise HTTPException(400, "Ungültige Daten.") from exc
    try:
        return local_ai(core).accept_scan(code, info)
    except LocalAIError as exc:
        raise _fail(exc) from exc


# --- Pi: gekoppelte Macs rechnen mit -------------------------------------------------------------------------
class PollBody(BaseModel):
    report: dict = Field(default_factory=dict)
    wait: float = Field(default=25.0, ge=0, le=30)


@router.post("/knoten/poll")
async def poll(body: PollBody, request: Request, core: Core = Depends(get_core)):
    device, _cipher = _device(request, core)
    hub = local_ai(core).hub
    job = await hub.poll(device, body.report, body.wait)
    return {"job": job, "verbund": hub.verbund(device["id"])}


class ForwardBody(BaseModel):
    device_id: str = Field(min_length=1, max_length=80)
    job: dict


@router.post("/knoten/auftrag")
async def forward(body: ForwardBody, request: Request, core: Core = Depends(get_core)):
    """Ein gekoppeltes Gerät (z. B. der Mac) lässt ein anderes (z. B. den PC) rechnen – über den Pi, ohne offenen Port
    auf den Geräten. Zeilenweise JSON: ``{"delta"}``/``{"event"}`` laufend, am Ende ``{"done", "result"}``."""
    import asyncio
    import json

    from fastapi.responses import StreamingResponse

    from ..llm.base import LLMError

    device, _cipher = _device(request, core)
    if body.device_id == device["id"]:
        raise HTTPException(400, "Ein Gerät gibt sich selbst keine Aufträge.")
    kind = str(body.job.get("kind") or "")
    if kind not in ("chat", "agent", "pull", "cancel", "delete", "measure", "copy", "embed", "rerank", "preload",
                    "ft_adapter"):
        raise HTTPException(400, "Unbekannter Auftrag.")
    hub = local_ai(core).hub
    if not hub.online(body.device_id):
        raise HTTPException(409, "Das gewählte Gerät ist gerade nicht erreichbar – es muss an sein und Ægis geöffnet "
                                 "haben.")
    queue: asyncio.Queue = asyncio.Queue()

    async def on_delta(text: str) -> None:
        await queue.put({"delta": text})

    async def on_event(event: dict) -> None:
        await queue.put({"event": event})

    async def run() -> None:
        try:
            result = await hub.forward(body.device_id, body.job, on_delta, on_event)
            await queue.put({"done": True, "result": result})
        except LLMError as exc:
            await queue.put({"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            await queue.put({"error": f"Fehler auf dem Pi: {exc.__class__.__name__}"})

    async def stream():
        task = asyncio.create_task(run())
        try:
            while True:
                item = await queue.get()
                yield json.dumps(item, ensure_ascii=False, default=str) + "\n"
                if item.get("done") or item.get("error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@router.post("/knoten/jobs/{job_id}")
async def job_result(job_id: str, request: Request, core: Core = Depends(get_core)):
    device, _cipher = _device(request, core)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Ungültige Daten.")
    if not await local_ai(core).hub.deliver(device, job_id, body):
        raise HTTPException(404, "Diesen Auftrag gibt es nicht (mehr).")
    return {"ok": True}


# --- Modellordner (2026-12-15) --------------------------------------------------------------------------------
def _folder_fail(exc: FolderError | OSError) -> HTTPException:
    return HTTPException(getattr(exc, "status", 500), str(exc) if isinstance(exc, FolderError) else
                         f"Dateifehler: {exc.__class__.__name__}")


@router.get("/ordner")
async def model_folder(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    data = await folder(local_ai(core)).overview()
    data["admin"] = user["role"] == "admin"
    return data


class OpenBody(BaseModel):
    was: str = Field(pattern="^(eingang|ollama|modell)$")
    model: str = Field(default="", max_length=160)


@router.post("/ordner/oeffnen")
async def open_folder(body: OpenBody, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return folder(local_ai(core)).open(body.was, body.model)
    except (FolderError, OSError) as exc:
        raise _folder_fail(exc) from exc


class TakeBody(BaseModel):
    key: str = Field(max_length=400)
    label: str = Field(default="", max_length=80)


@router.post("/ordner/uebernehmen")
async def take_over(body: TakeBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await folder(local_ai(core)).take(body.key, body.label, user)
    except (FolderError, OSError) as exc:
        raise _folder_fail(exc) from exc


@router.post("/ordner/vergessen")
async def forget_entry(body: TakeBody, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    folder(local_ai(core)).forget(body.key)
    return {"ok": True}


class AutoBody(BaseModel):
    on: bool


@router.post("/ordner/auto")
async def inbox_auto(body: AutoBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    core.set("local_inbox_auto", "1" if body.on else "0", user["id"])
    return {"auto": body.on}


@router.put("/ordner/datei")
async def upload_model(name: str, request: Request, _: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Eine .gguf-Datei aus dem Browser in den Eingang – gestreamt in eine .part-Datei, erst am Ende umbenannt (der
    Eingang übernimmt keine halbe Datei)."""
    import shutil

    box = folder(local_ai(core))
    try:
        final, part = box.upload_target(name)
    except (FolderError, OSError) as exc:
        raise _folder_fail(exc) from exc
    expected = int(request.headers.get("content-length") or 0)
    if expected and expected > shutil.disk_usage(final.parent).free - 2 * 1024 ** 3:
        raise HTTPException(507, "Auf dem Rechner ist nicht genug Speicherplatz frei.")
    written = 0
    try:
        with open(part, "wb") as handle:
            async for chunk in request.stream():
                handle.write(chunk)
                written += len(chunk)
        if written < 4 or open(part, "rb").read(4) != b"GGUF":
            raise FolderError("Das ist keine GGUF-Datei.")
        part.replace(final)
    except BaseException as exc:
        part.unlink(missing_ok=True)
        if isinstance(exc, (FolderError, OSError)):
            raise _folder_fail(exc) from exc
        raise
    return {"file": final.name, "size": written}


class OllamaBody(BaseModel):
    aktion: str = Field(pattern="^(installieren|starten)$")


@router.post("/ordner/ollama")
async def ollama_runtime(body: OllamaBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    box = folder(local_ai(core))
    try:
        result = box.install_ollama() if body.aktion == "installieren" else box.start_ollama()
    except (FolderError, OSError) as exc:
        raise _folder_fail(exc) from exc
    core.audit("lokal_ollama", body.aktion, user)
    return result
