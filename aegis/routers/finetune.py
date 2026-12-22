"""Feintuning lokaler Modelle: Datensätze, Beispiele, Trainingsaufträge, Werkzeuge."""
from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..core import Core
from ..deps import current_user, get_core
from ..finetune import FinetuneError
from ..finetune.dataset import DatasetError, parse_jsonl
from ..finetune.autopilot import GOALS as AUTOPILOT_GOALS
from ..finetune.autopilot import STAGE_LABELS as AUTOPILOT_STAGES
from ..finetune.autopilot import STAGES as AUTOPILOT_ORDER
from ..finetune.autopilot import AutopilotError

router = APIRouter(prefix="/api/finetune", tags=["finetune"])


def ft_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not core.finetune.allowed(user):
        raise HTTPException(403, "Feintuning ist für Ihre Rolle nicht freigegeben.")
    return user


def _fail(exc: Exception) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("/meta")
async def meta(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return await core.finetune.meta(user)


@router.get("/teachers")
async def teachers(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return {"teachers": await core.finetune.teacher_options(user)}


# --- Werkzeuge -----------------------------------------------------------------------------------
@router.post("/tools")
async def setup_tools(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.setup_tools(user)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/tools")
async def tools(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return {"status": await core.finetune.tools_status(refresh=True), "job": core.finetune.tools_job}


@router.delete("/tools")
async def remove_tools(weights: bool = True, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.remove_tools(user, weights=weights)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/rechner/{device}/tools")
async def setup_remote_tools(device: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Trainingswerkzeuge auf einem Ægis KI-Rechner (PC mit NVIDIA) einrichten."""
    try:
        return await core.finetune.setup_remote_tools(user, device)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.delete("/weights")
def delete_weights(repo: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    if user.get("role") != "admin":
        raise HTTPException(403, "Trainingsgewichte löschen Administratoren.")
    try:
        core.finetune.delete_weights(repo)
    except FinetuneError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


# --- Datensätze ----------------------------------------------------------------------------------
class DatasetBody(BaseModel):
    name: str | None = None
    kind: str = "richtlinien"
    description: str | None = None
    system_prompt: str | None = None
    traits: dict | None = None
    sources: dict | None = None
    teacher: str | None = None
    per_passage: int | None = None
    style: str | None = None
    sensitive: bool | None = None


@router.post("/datasets")
def create_dataset(body: DatasetBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.create_dataset(
            user, body.name or "", body.kind, body.description or "", body.system_prompt, body.traits, body.sources,
            body.teacher or "", body.per_passage or 4, body.style or "", True if body.sensitive is None else body.sensitive)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.dataset(dataset_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.patch("/datasets/{dataset_id}")
def update_dataset(dataset_id: str, body: DatasetBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        fields = body.model_dump(exclude={"kind"})
        return core.finetune.update_dataset(user, dataset_id, **fields)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.delete("/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        core.finetune.delete_dataset(user, dataset_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


class GenerateBody(BaseModel):
    replace: bool = False
    target: int = 60


@router.post("/datasets/{dataset_id}/generate")
async def generate(dataset_id: str, body: GenerateBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.generate(user, dataset_id, replace=body.replace, target=body.target)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/datasets/{dataset_id}/examples")
def examples(dataset_id: str, q: str = "", offset: int = 0, limit: int = 100, filter: str = "", ids: str = "",
             user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        id_list = [int(i) for i in ids.split(",") if i.strip().isdigit()] if ids else None
        return core.finetune.examples(dataset_id, q, offset, limit, filter=filter, ids=id_list)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class BulkBody(BaseModel):
    ids: list[int]
    action: str


@router.post("/datasets/{dataset_id}/bulk")
def bulk(dataset_id: str, body: BulkBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.bulk(user, dataset_id, body.ids, body.action)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class ImportBody(BaseModel):
    text: str
    filename: str = ""
    options: dict | None = None  # Werkzeug-Zuordnung, Filter, Länge, Testfragen (wie beim Hugging-Face-Import)


@router.post("/datasets/{dataset_id}/import")
def import_examples(dataset_id: str, body: ImportBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    if len(body.text) > 20_000_000:
        raise HTTPException(413, "Die Datei ist zu groß (höchstens 20 MB).")
    try:
        return core.finetune.import_examples(user, dataset_id, body.text, body.filename, body.options)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/datasets/{dataset_id}/import-file")
async def import_file(dataset_id: str, file: UploadFile = File(...), options: str = Form(""),
                      user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Datei als Upload – auch Parquet und .jsonl.gz, die sich nicht als Text schicken lassen."""
    data = await file.read(200_000_001)
    if len(data) > 200_000_000:
        raise HTTPException(413, "Die Datei ist zu groß (höchstens 200 MB).")
    try:
        opts = json.loads(options) if options.strip() else None
    except ValueError as exc:
        raise HTTPException(422, "Die Einstellungen sind kein gültiges JSON.") from exc
    try:
        return await asyncio.to_thread(core.finetune.import_file, user, dataset_id, data, file.filename or "",
                                       opts if isinstance(opts, dict) else None)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class SourcesBody(BaseModel):
    conversation_ids: list[str] | None = None
    contact_ids: list[str] | None = None
    whatsapp: bool = False


@router.post("/datasets/{dataset_id}/sources")
def add_from_sources(dataset_id: str, body: SourcesBody, user: dict = Depends(ft_user),
                     core: Core = Depends(get_core)):
    try:
        return core.finetune.add_from_sources(user, dataset_id, body.conversation_ids, body.contact_ids, body.whatsapp)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/source-options")
def source_options(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return core.finetune.source_options(user)


@router.get("/datasets/{dataset_id}/quality")
def quality(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.quality(dataset_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class FixBody(BaseModel):
    kinds: list[str]


@router.post("/datasets/{dataset_id}/quality/fix")
def fix_quality(dataset_id: str, body: FixBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.fix_quality(user, dataset_id, body.kinds)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/datasets/{dataset_id}/prepare")
def prepare_dataset(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.prepare_dataset(user, dataset_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class AugmentBody(BaseModel):
    paraphrases: int = 2
    refusals: int = 8
    contact: str = ""


@router.post("/datasets/{dataset_id}/augment")
async def augment(dataset_id: str, body: AugmentBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.augment(user, dataset_id, body.paraphrases, body.refusals, body.contact)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/presets")
def preset_list(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return {"presets": core.finetune.preset_list()}


class PresetBody(BaseModel):
    name: str = ""
    assistant: str = ""
    size: str = ""


@router.post("/presets/{key}")
def create_from_preset(key: str, body: PresetBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.create_from_preset(user, key, body.name, body.assistant, body.size or None)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class GrowBody(BaseModel):
    count: int = 500


@router.post("/datasets/{dataset_id}/mehr")
def grow_preset(dataset_id: str, body: GrowBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """„Mehr erzeugen“: weitere Beispiele aus der Vorlage, aus der der Datensatz stammt (neue erfundene Welt)."""
    try:
        return core.finetune.grow_preset(user, dataset_id, body.count)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class WebBody(BaseModel):
    urls: list[str] | str
    mode: str = "seiten"
    max_pages: int = 20
    faq: bool = True
    texts: bool = True
    target: int = 40


@router.post("/datasets/{dataset_id}/web")
async def start_web(dataset_id: str, body: WebBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.start_web(user, dataset_id, body.urls, body.mode, body.max_pages, body.faq, body.texts,
                                       body.target)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/hub/search")
async def hub_search(q: str = "", de: bool = False, limit: int = 20, user: dict = Depends(ft_user),
                     core: Core = Depends(get_core)):
    try:
        return await core.finetune.hub_search(user, q, de, limit)
    except FinetuneError as exc:
        raise HTTPException(502 if "erreichbar" in str(exc) else 422, str(exc)) from exc


@router.get("/hub/preview")
async def hub_preview(dataset: str, config: str = "", split: str = "", user: dict = Depends(ft_user),
                      core: Core = Depends(get_core)):
    try:
        return await core.finetune.hub_preview(user, dataset, config, split)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class HubPreviewBody(BaseModel):
    dataset: str
    config: str = ""
    split: str = ""
    spalten: dict | None = None  # Spalten von Hand: {"art": "chat", "verlauf": "…", "werkzeuge": "…"}
    options: dict | None = None


@router.post("/hub/preview")
async def hub_preview_post(body: HubPreviewBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.hub_preview(user, body.dataset, body.config, body.split, body.spalten,
                                               body.options)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/hub/empfehlungen")
def hub_tips(user: dict = Depends(ft_user)):
    from ..finetune import hub

    return {"items": hub.EMPFEHLUNGEN, "gruppen": hub.GRUPPEN}


class HubImportBody(BaseModel):
    dataset: str
    config: str = ""
    split: str = ""
    limit: int = 500
    offset: int = 0
    dataset_id: str = ""
    name: str = ""
    spalten: dict | None = None
    options: dict | None = None


@router.post("/hub/import")
async def hub_import(body: HubImportBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.start_hub_import(user, body.dataset, body.config, body.split, body.limit,
                                                    body.offset, body.dataset_id, body.name, body.spalten,
                                                    body.options)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class RenameBody(BaseModel):
    model: str
    label: str
    name: str = ""


@router.post("/models/rename")
async def rename_model(body: RenameBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.rename_model(user, body.model, body.label, body.name or None)
    except FinetuneError as exc:
        raise HTTPException(403 if "Nur Admins" in str(exc) else 422, str(exc)) from exc


class ExampleBody(BaseModel):
    prompt: str | None = None
    response: str | None = None
    approved: bool | None = None
    split: str | None = None
    steps: list[dict] | None = None
    image_text: list[str] | None = None


class ExamplesBody(BaseModel):
    items: list[dict] = []
    jsonl: str = ""


@router.post("/datasets/{dataset_id}/examples")
def add_examples(dataset_id: str, body: ExamplesBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        items: list[dict[str, Any]] = list(body.items)
        if body.jsonl.strip():
            items += parse_jsonl(body.jsonl)
        return {"added": core.finetune.add_examples(user, dataset_id, items)}
    except (FinetuneError, DatasetError) as exc:
        raise _fail(exc) from exc


@router.get("/datasets/{dataset_id}/export")
def export(dataset_id: str, bilder: bool = False, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        current = core.finetune.dataset(dataset_id)
        data = core.finetune.export_jsonl(dataset_id, images=bilder)
    except FinetuneError as exc:
        raise _fail(exc) from exc
    core.audit("finetune_dataset_export", current["name"], user)
    name = f"{current['name']}{' (mit Bildern)' if bilder else ''}.jsonl".replace('"', "")
    return Response(data, media_type="application/x-ndjson",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.patch("/examples/{example_id}")
def update_example(example_id: int, body: ExampleBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.update_example(user, example_id, **body.model_dump())
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/examples/{example_id}/image")
def example_image(example_id: int, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        data, mime = core.finetune.example_image(example_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc
    return Response(data, media_type=mime, headers={"Cache-Control": "private, no-store"})


@router.post("/examples/{example_id}/image")
async def replace_example_image(example_id: int, file: UploadFile = File(...), user: dict = Depends(ft_user),
                                core: Core = Depends(get_core)):
    data = await file.read(25 * 1024 * 1024 + 1)
    try:
        return core.finetune.replace_example_image(user, example_id, file.filename or "foto.jpg", data)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.delete("/examples/{example_id}")
def delete_example(example_id: int, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    core.finetune.delete_example(user, example_id)
    return {"ok": True}


# --- Training ------------------------------------------------------------------------------------
class JobBody(BaseModel):
    dataset_id: str
    base_model: str
    preset: str = "ausgewogen"
    name: str = ""
    overrides: dict | None = None
    method: str = "lora"
    parent_id: str = ""
    start_after: float | None = None
    device: str = ""  # „Trainiert auf“: leer = automatisch (der erste freie Rechner, auf den es passt)
    request_id: str = ""  # je Klick auf „Training starten“: kommt er zweimal an, entsteht nur ein Training
    exemplar: str = ""  # eigenes Exemplar aus Lokale KI: das Training gehört nur ihm (2026-11-30)
    night: bool = False  # into the overnight queue (roadmap T17)


@router.post("/plan")
def plan(body: JobBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.plan(body.dataset_id, body.base_model, body.preset, body.overrides, method=body.method,
                                  parent_id=body.parent_id, device=core.finetune.resolve_device(body.device), user=user)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs")
def create_job(body: JobBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.create_job(user, body.dataset_id, body.base_model, body.preset, body.name, body.overrides,
                                        method=body.method, parent_id=body.parent_id, start_after=body.start_after,
                                        device=core.finetune.resolve_device(body.device), request_id=body.request_id,
                                        exemplar=body.exemplar, night=body.night)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class VariantsBody(BaseModel):
    dataset_id: str
    base_model: str
    variants: list[dict]
    name: str = ""
    start_after: float | None = None
    device: str = ""
    night: bool = False


@router.post("/variants")
def create_variants(body: VariantsBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.create_variants(user, body.dataset_id, body.base_model, body.variants, body.name,
                                             body.start_after, device=core.finetune.resolve_device(body.device), night=body.night)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/compare")
def compare(ids: str = "", group: str = "", user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.compare_jobs([i for i in ids.split(",") if i], group_id=group)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/night")
def night(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Overnight queue (roadmap T17): window, order, forecast per computer and the reports of the last nights."""
    keys = ("finetune_night_start", "finetune_night_end", "finetune_heat_limit")
    return {**core.finetune.night.overview(), "settings": {k: core.get(k) for k in keys}, "is_admin": user["role"] == "admin"}


class NightOrder(BaseModel):
    jobs: list[str]


@router.put("/night/order")
def night_order(body: NightOrder, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    core.finetune.night.arrange(user, body.jobs)
    return {"ok": True}


class NightBody(BaseModel):
    night: bool


@router.post("/night/{job_id}")
def night_put(job_id: str, body: NightBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        core.finetune.night.put(user, job_id, body.night)
        return core.finetune.job_detail(job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


class MergeBody(BaseModel):
    trainings: list[str]
    shares: list[float] | None = None
    kinds: list[str] = []
    name: str = ""
    density: float | None = None
    strength: float | None = None
    device: str = ""


@router.get("/merge")
def merge_candidates(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Finished trainings that can be merged, by base model (roadmap T13)."""
    return {"groups": core.finetune.merging.candidates()}


@router.post("/merge/plan")
def merge_plan(body: MergeBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.merging.plan(body.trainings)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/merge")
def merge(body: MergeBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.merging.create(user, body.trainings, body.kinds, body.shares, body.name, body.density, body.strength,
                                            core.finetune.resolve_device(body.device))
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return {**core.finetune.job_detail(job_id), "is_admin": user.get("role") == "admin"}
    except FinetuneError as exc:
        raise _fail(exc) from exc


class AdviceBody(BaseModel):
    key: str


@router.post("/jobs/{job_id}/advice")
async def apply_advice(job_id: str, body: AdviceBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Einen Tipp der Trainingsberatung umsetzen (weitertrainieren, neu trainieren, Probelauf, bereitstellen)."""
    try:
        return await core.finetune.apply_advice(user, job_id, body.key)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/probe")
async def probe(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Probelauf des bereitgestellten Modells wiederholen."""
    try:
        return core.finetune.job_detail((await core.finetune.reprobe(user, job_id))["id"])
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.cancel(user, job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/restart")
def restart(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.restart(user, job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/beenden")
def finish(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Jetzt beenden und trotzdem verschmelzen – auch aus dem Zwischenstand eines unterbrochenen Trainings."""
    try:
        return core.finetune.finish(user, job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/neu-ansetzen")
def resume_now(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Hängendes Training sofort beenden und ab dem letzten Zwischenstand fortsetzen."""
    try:
        return core.finetune.resume_now(user, job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.get("/jobs/{job_id}/klick/{index}")
def click_image(job_id: str, index: int, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        data = core.finetune.click_image(job_id, index)
    except FinetuneError as exc:
        raise _fail(exc) from exc
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/jobs/{job_id}/ablage")
async def storage(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Wo das Modell auf dem Mac bzw. Windows-PC liegt – zum Mitnehmen und Zurückkopieren."""
    try:
        return await core.finetune.storage(job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/ablage/peft")
async def storage_peft(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.prepare_exchange(user, job_id)
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/aus-ordner")
async def from_folder(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Woanders weitertrainierten Adapter aus dem Ablageordner übernehmen und neu bereitstellen."""
    try:
        job = await core.finetune.from_folder(user, job_id)
        return core.finetune.job_detail(job["id"])
    except FinetuneError as exc:
        raise _fail(exc) from exc
    except Exception as exc:  # noqa: BLE001 – Lokal-Modus fehlt oder Ollama aus
        raise HTTPException(422, str(exc)) from exc


class RebuildBody(BaseModel):
    quant: str = "auto"


@router.post("/jobs/{job_id}/komprimierung")
async def rebuild(job_id: str, body: RebuildBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    """Build the model file of a finished training again with another compression (runs in the background)."""
    try:
        return core.finetune.job_detail(core.finetune.rebuild(user, job_id, body.quant)["id"])
    except FinetuneError as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/deploy")
async def deploy(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        job = await core.finetune.deploy(user, job_id)
        return core.finetune.job_detail(job["id"])
    except FinetuneError as exc:
        raise _fail(exc) from exc
    except Exception as exc:  # noqa: BLE001 – Lokal-Modus fehlt oder Ollama aus
        raise HTTPException(422, str(exc)) from exc


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, remove_model: bool = True, user: dict = Depends(ft_user),
                     core: Core = Depends(get_core)):
    try:
        return await core.finetune.delete_job(user, job_id, remove_model=remove_model)
    except FinetuneError as exc:
        raise _fail(exc) from exc


# --- Autopilot (seit 0.55) -------------------------------------------------------------------------
class AutopilotBody(BaseModel):
    dataset_id: str
    base_model: str = ""
    goal: str = "ausgewogen"
    minutes: int = 0
    name: str = ""
    preference: bool = True
    search: bool = True


def _ap_fail(exc: Exception) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("/autopilot")
def autopilot_runs(dataset_id: str = "", user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return {"runs": core.finetune.autopilot.runs(user, dataset_id), "goals": AUTOPILOT_GOALS,
            "stages": [{"key": k, "label": AUTOPILOT_STAGES[k]} for k in AUTOPILOT_ORDER]}


@router.post("/autopilot")
def autopilot_start(body: AutopilotBody, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.autopilot.start(user, body.dataset_id, body.base_model, body.goal, body.minutes, body.name,
                                             preference=body.preference, search=body.search)
    except (AutopilotError, FinetuneError) as exc:
        raise _ap_fail(exc) from exc


@router.get("/autopilot/{run_id}")
def autopilot_get(run_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.autopilot.get(run_id)
    except AutopilotError as exc:
        raise _ap_fail(exc) from exc


@router.post("/autopilot/{run_id}/stop")
def autopilot_stop(run_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.autopilot.stop(user, run_id)
    except AutopilotError as exc:
        raise _ap_fail(exc) from exc


@router.delete("/autopilot/{run_id}")
def autopilot_delete(run_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        core.finetune.autopilot.delete(user, run_id)
    except AutopilotError as exc:
        raise _ap_fail(exc) from exc
    return {"ok": True}
