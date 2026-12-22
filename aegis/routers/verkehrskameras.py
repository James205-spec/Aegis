"""Werkzeug „Verkehrskameras“ (aegis/verkehrskameras.py): suchen, frühere Suchen, Karte als Boden, Livebild."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from .. import verkehrskameras as vk
from ..core import Core
from ..deps import current_user, get_core

router = APIRouter(prefix="/api/verkehrskameras", tags=["verkehrskameras"])


class SearchBody(BaseModel):
    ort: str = ""
    modus: str = "umkreis"
    radius_km: float | str | None = None
    auch_webcams: bool = True  # 0.81.0: alle öffentlichen Webcams, nicht nur Verkehr


@router.get("")
def overview(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return vk.overview(core, user)


@router.get("/merkliste")
def favorites(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"favorites": vk.favorites(core, user)}


@router.delete("/merkliste/{fav_id}")
def unfavorite(fav_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"favorites": vk.unfavorite(core, user, fav_id)}


@router.get("/merkliste/{fav_id}/bild")
async def fav_image(fav_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        data, kind = await vk.fav_snapshot(core, user, fav_id)
    except vk.KameraError as exc:
        raise HTTPException(502, str(exc)) from exc
    return Response(data, media_type=kind, headers={"Cache-Control": "no-store"})


@router.get("/merkliste/{fav_id}/video")
async def fav_video(fav_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        data, kind = await vk.fav_snapshot(core, user, fav_id, video=True)
    except vk.KameraError as exc:
        raise HTTPException(502, str(exc)) from exc
    return Response(data, media_type=kind, headers={"Cache-Control": "no-store"})


@router.post("")
async def search(body: SearchBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        result = await vk.search(core, user, body.ort, body.modus, body.radius_km, body.auch_webcams)
    except vk.KameraError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"current": result, "recent": vk.recent(core, user)}


@router.get("/{search_id}")
def get_search(search_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return vk.get(core, user, search_id)
    except vk.KameraError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.put("/{search_id}")
def select(search_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return {"current": vk.select(core, user, search_id), "recent": vk.recent(core, user)}
    except vk.KameraError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete("/{search_id}")
def remove(search_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        vk.remove(core, user, search_id)
    except vk.KameraError as exc:
        raise HTTPException(404, str(exc)) from exc
    return vk.overview(core, user)


@router.get("/{search_id}/karte.jpg")
def ground(search_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        data = vk.ground_image(core, user, search_id)
    except vk.KameraError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/{search_id}/kamera/{cam_id:path}/bild")
async def image(search_id: str, cam_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Aktuelles Bild der Kamera – abgeholt von Ægis, damit die Oberfläche nichts von fremden Servern lädt."""
    try:
        data, kind = await vk.snapshot(core, user, search_id, cam_id)
    except vk.KameraError as exc:
        raise HTTPException(502, str(exc)) from exc
    return Response(data, media_type=kind, headers={"Cache-Control": "no-store"})


@router.get("/{search_id}/kamera/{cam_id:path}/video")
async def video(search_id: str, cam_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        data, kind = await vk.snapshot(core, user, search_id, cam_id, video=True)
    except vk.KameraError as exc:
        raise HTTPException(502, str(exc)) from exc
    return Response(data, media_type=kind, headers={"Cache-Control": "no-store"})


@router.post("/{search_id}/kamera/{cam_id:path}/merken")
def favorite(search_id: str, cam_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Kamera auf die Merkliste (Startseiten-Widget „Lieblingskameras“, Kamerawand)."""
    try:
        return {"favorites": vk.favorite(core, user, search_id, cam_id)}
    except vk.KameraError as exc:
        raise HTTPException(422, str(exc)) from exc
