"""Schlüssel & Zugänge: Übersicht aller API-Schlüssel mit Status und Prüfung (aegis/apikeys.py).

Gespeichert wird weiter über ``PUT /api/settings`` – mit derselben Prüfung, Verschlüsselung und demselben Protokoll."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import apikeys
from ..core import Core
from ..deps import client_ip, get_core, require_admin

router = APIRouter(prefix="/api/keys", tags=["keys"])


def _sync(core: Core) -> dict:
    """Wohin Änderungen an Schlüsseln wandern – Schlüssel reisen im Abgleich Mac ↔ Pi mit (Tabelle settings)."""
    info = core.sync.overview()
    if info.get("client"):
        return {"role": "client", "server_name": info["client"].get("server_name") or "Pi",
                "last_ok": info["client"].get("last_ok")}
    if info.get("role") == "server":
        return {"role": "server", "devices": sum(1 for d in core.sync.devices() if not d["revoked"])}
    return {"role": "aus"}


@router.get("")
def overview(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return {**apikeys.overview(core), "sync": _sync(core)}


@router.post("/check-all")
async def check_all(request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Prüft alle hinterlegten Schlüssel gleichzeitig. Fehlende werden übersprungen."""
    todo = [s.setting for s in apikeys.specs() if s.test and apikeys.status(core, s)["state"] != "fehlt"]
    results = await asyncio.gather(*(apikeys.check(core, key) for key in todo))
    core.audit("keys_checked", f"{len(todo)} Schlüssel geprüft", admin, client_ip(request))
    return {"results": results, **apikeys.overview(core), "sync": _sync(core)}


@router.post("/{key}/check")
async def check_one(key: str, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    if apikeys.get_spec(key) is None:
        raise HTTPException(404, "Unbekannter Schlüssel.")
    result = await apikeys.check(core, key)
    core.audit("key_checked", f"{result['name']}: {result['state']}", admin, client_ip(request))
    return result
