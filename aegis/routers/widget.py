"""iPhone widget (Claude app): brain picture and running tasks over Tailscale – see aegis/iphone_widget.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from .. import iphone_widget as iw
from ..core import Core
from ..deps import current_user, get_core, optional_user

router = APIRouter(prefix="/api/widget", tags=["iphone-widget"])


def widget_user(request: Request, core: Core = Depends(get_core), user: dict | None = Depends(optional_user)) -> dict:
    """Signed in to Ægis (preview) – or a request through ``tailscale serve`` from an allowed Tailscale login."""
    if user is not None:
        return user
    found = iw.user_for_login(core, iw.tailscale_login(request))
    if found is None:
        raise HTTPException(401, "Dieses Gerät ist für das iPhone-Widget nicht freigegeben (Ægis → Profil → "
                                 "iPhone-Widget).")
    return found


@router.get("/daten")
def data(user: dict = Depends(widget_user), core: Core = Depends(get_core)):
    out = iw.summary(core, user)
    brain = out["gehirn"]
    # changes whenever the brain looks different – the widget puts it into the picture's address
    out["bild_stand"] = (f"{brain['neuronen']}-{brain['trainings']}-"
                         f"{round((brain.get('training') or {}).get('progress') or 0)}-{int(out['zeit'] // 900)}")
    return out


@router.get("/gehirn.png")
async def brain_png(b: int = Query(342, ge=40, le=400), h: int = Query(162, ge=40, le=600),
                    s: int = Query(3, ge=1, le=3), user: dict = Depends(widget_user), core: Core = Depends(get_core)):
    summary = await asyncio.to_thread(iw.summary, core, user)
    png = await asyncio.to_thread(iw.render_brain, summary["gehirn"], b, h, s, None, summary["zeit"])
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/bild")
async def picture(groesse: str = "medium", s: int = Query(3, ge=1, le=3), tz: str = Query("", max_length=60),
                  user: dict = Depends(widget_user), core: Core = Depends(get_core)):
    try:
        png, summary = await asyncio.to_thread(iw.picture, core, user, groesse, s, tz)
    except iw.WidgetError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": "no-store", "X-Aegis-Laeuft": str(summary["anzahl"])})


class AccessBody(BaseModel):
    login: str = ""


@router.get("/zugang")
def access(request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"login": iw.tailscale_login(request), "freigaben": iw.access_list(core, user), "adresse": core.base_url()}


@router.post("/zugang")
def allow(body: AccessBody, request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        result = iw.allow(core, user, body.login or iw.tailscale_login(request))
    except iw.WidgetError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {**result, "freigaben": iw.access_list(core, user)}


@router.delete("/zugang/{access_id}")
def revoke(access_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not iw.revoke(core, user, access_id):
        raise HTTPException(404, "Diese Freigabe gibt es nicht.")
    return {"ok": True, "freigaben": iw.access_list(core, user)}
