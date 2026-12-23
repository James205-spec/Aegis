"""Überblick: Verbrauch & Kosten (aegis/usage.py), Leitstand „Läuft gerade“ (aegis/progress.py) und die
Überall-Suche (aegis/search.py)."""
from __future__ import annotations

import re

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from .. import adresse3d, dashboard, farbwelt, progress, search, sprache, usage, winter
from ..core import Core
from ..deps import current_user, get_core, require

router = APIRouter(prefix="/api", tags=["ueberblick"])
_MONTH = re.compile(r"^\d{4}-\d{2}$")


# --- Verbrauch & Kosten -----------------------------------------------------------------------------------------------
class UsageBody(BaseModel):
    budget_eur: float | None = None
    action: str | None = None
    prices: dict[str, list[float]] | None = None


@router.get("/verbrauch")
def get_usage(monat: str = "", tage: int = Query(30, ge=7, le=90), user: dict = Depends(require("admin")),
              core: Core = Depends(get_core)):
    if monat and not _MONTH.match(monat):
        raise HTTPException(400, "Monat im Format JJJJ-MM angeben.")
    return usage.shared_summary(core, monat or None, tage)


@router.put("/verbrauch")
def put_usage(body: UsageBody, user: dict = Depends(require("admin")), core: Core = Depends(get_core)):
    try:
        return usage.set_budget(core, user, body.budget_eur, body.action, body.prices)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# --- Leitstand „Läuft gerade“ -----------------------------------------------------------------------------------------
@router.get("/laeuft")
def running(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    groups = [g for g in progress.collect(core, user) if g["items"]]
    return {"groups": groups, "count": sum(len(g["items"]) for g in groups)}


# --- Überall-Suche ----------------------------------------------------------------------------------------------------
@router.get("/suche")
async def find(q: str = Query("", max_length=200), gruppen: str = "", user: dict = Depends(current_user),
               core: Core = Depends(get_core)):
    groups = [g for g in gruppen.split(",") if g] or None
    return await search.asearch(core, user, q, groups)


# --- Startseite zum Selbstgestalten ---------------------------------------------------------------------------------
class StartBody(BaseModel):
    items: list[dict] | None = None
    preset: str | None = None


@router.get("/start/layout")
def start_layout(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return dashboard.layout(core, user)


@router.put("/start/layout")
def start_save(body: StartBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        if body.preset:
            return dashboard.apply_preset(core, user, body.preset)
        return dashboard.save(core, user, body.items or [])
    except dashboard.DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/start/layout")
def start_reset(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return dashboard.reset(core, user)


class LookBody(BaseModel):
    variant: str | None = None
    color: str | None = None
    icon: str | None = None


@router.put("/start/darstellung/{item}")
def start_look(item: str, body: LookBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return dashboard.set_look(core, user, item, body.variant, body.color, body.icon)
    except dashboard.DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc


# --- Farbwelt der Oberfläche (aegis/farbwelt.py) --------------------------------------------------------------------
class FarbweltBody(BaseModel):
    farbwelt: str


@router.get("/farbwelt")
def farbwelt_get(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return farbwelt.listing(core, user)


@router.put("/farbwelt")
def farbwelt_put(body: FarbweltBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        farbwelt.set_world(core, user, body.farbwelt)
    except farbwelt.FarbweltError as exc:
        raise HTTPException(400, str(exc)) from exc
    return farbwelt.listing(core, user)


# --- Winter look (aegis/winter.py) ----------------------------------------------------------------------------------
class WinterBody(BaseModel):
    mode: str


@router.put("/winter")
def winter_put(body: WinterBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        winter.set_mode(core, user, body.mode)
    except winter.WinterError as exc:
        raise HTTPException(400, str(exc)) from exc
    return winter.status(core, user)


# --- Interface language (aegis/sprache.py, nightly list L1) --------------------------------------------------------
class SpracheBody(BaseModel):
    sprache: str = ""


@router.get("/sprache")
def sprache_get(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return sprache.listing(core, user)


@router.put("/sprache")
def sprache_put(body: SpracheBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        sprache.set_language(core, user, body.sprache)
    except sprache.SpracheError as exc:
        raise HTTPException(400, str(exc)) from exc
    return sprache.listing(core, user)


@router.get("/start/daten")
def start_data(w: str = Query("", max_length=600), user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return dashboard.data(core, user, [k for k in w.split(",") if k][:40])


# --- „Adresse in 3D“ (aegis/adresse3d.py) -------------------------------------------------------------------------
class AdresseBody(BaseModel):
    address: str = ""


@router.post("/start/adresse3d")
async def adresse_build(body: AdresseBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Beliebige Adresse → 3D-Modell (OpenStreetMap-Gebäude, in Deutschland auf dem Luftbild). Antwortet mit den neuen
    Widget-Daten, damit die Startseite das Modell sofort zeigt."""
    try:
        out = await adresse3d.build(core, user, body.address)
    except adresse3d.AdresseError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "note": out["note"], "id": out["model"]["id"], "data": adresse3d.widget_data(core, user)}


@router.put("/start/adresse3d/{model_id}")
def adresse_select(model_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        adresse3d.select(core, user, model_id)
    except adresse3d.AdresseError as exc:
        raise HTTPException(404, str(exc)) from exc
    return adresse3d.widget_data(core, user)


@router.delete("/start/adresse3d/{model_id}")
def adresse_remove(model_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        adresse3d.remove(core, user, model_id)
    except adresse3d.AdresseError as exc:
        raise HTTPException(404, str(exc)) from exc
    return adresse3d.widget_data(core, user)


@router.get("/start/adresse3d/{model_id}/site.png")
async def adresse_image(model_id: str, style: str = "", user: dict = Depends(current_user),
                        core: Core = Depends(get_core)):
    try:
        png = await asyncio.to_thread(adresse3d.image, core, user, model_id, style)
    except adresse3d.AdresseError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})
