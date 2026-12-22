"""Ablage auf dem Rechner: Warteschlange der Dateien, die Ægis auf den Geräten des Nutzers ablegt."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import drops as service
from ..core import Core
from ..deps import current_user, get_core

router = APIRouter(prefix="/api/drops", tags=["ablage"])


class Delivered(BaseModel):
    path: str = Field("", max_length=500)
    device: str = Field("", max_length=60)


def _wrap(fn, *args):
    try:
        return fn(*args)
    except service.DropError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("")
def list_drops(pending: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    folder = service.local_folder(core)
    return {
        "local": folder is not None,
        "folder": service.display_path(folder) if folder is not None else "",
        "folder_name": service.DEFAULT_FOLDER_NAME,
        "drops": service.listing(core, user["id"], pending_only=pending),
    }


@router.post("/{drop_id}/delivered")
def delivered(drop_id: str, body: Delivered, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return _wrap(service.mark_delivered, core, user["id"], drop_id, body.path, body.device)


@router.post("/{drop_id}/dismiss")
def dismiss(drop_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return _wrap(service.dismiss, core, user["id"], drop_id)
