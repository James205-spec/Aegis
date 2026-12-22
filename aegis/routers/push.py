"""Mitteilungen je Gerät ein- und ausschalten (Web-Push)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import current_user, get_core
from ..push import PushError

router = APIRouter(prefix="/api/push", tags=["push"])


class Subscription(BaseModel):
    subscription: dict
    label: str = Field("", max_length=80)


class Unsubscribe(BaseModel):
    endpoint: str = Field("", max_length=1000)


@router.get("")
def status(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"enabled": core.push.enabled(), "public_key": core.push.public_key(),
            "devices": core.push.devices(user["id"])}


@router.post("/subscribe")
def subscribe(body: Subscription, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not core.push.enabled():
        raise HTTPException(409, "Mitteilungen sind in den Einstellungen ausgeschaltet.")
    try:
        device = core.push.subscribe(user["id"], body.subscription, body.label)
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc
    core.audit("push_subscribed", device["label"], user)
    return device


@router.post("/unsubscribe")
def unsubscribe(body: Unsubscribe, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"ok": core.push.unsubscribe(user["id"], endpoint=body.endpoint)}


@router.delete("/devices/{device_id}")
def remove_device(device_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not core.push.unsubscribe(user["id"], device_id=device_id):
        raise HTTPException(404, "Gerät nicht gefunden.")
    return {"ok": True}


@router.post("/test")
def test(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Probe-Mitteilung an alle Geräte des Nutzers. Wartet auf die Antwort der Push-Dienste."""
    if not core.push.enabled():
        raise HTTPException(409, "Mitteilungen sind in den Einstellungen ausgeschaltet.")
    futures = core.push.send(user["id"], "So sehen Mitteilungen von Ægis aus. Alles eingerichtet.",
                             "#/profil", title="Ægis: Probe-Mitteilung")
    results = []
    for future in futures:
        try:
            results.append(future.result(timeout=20))
        except Exception:  # noqa: BLE001
            results.append(0)
    return {"sent": sum(1 for s in results if s in (200, 201, 202)), "devices": len(futures),
            "failed": sum(1 for s in results if s not in (200, 201, 202))}
