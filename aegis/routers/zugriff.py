"""Desktop-Zugriff: Freigabe dieses Rechners, Rechnerliste, Anfragen erlauben oder ablehnen, Protokoll.

Erlauben geht ausschließlich hier (Knopf im Chat) oder über den Telegram-Knopf – das Sprachmodell hat dafür kein
Werkzeug. Die Freigabe eines Rechners lässt sich nur auf dem Rechner selbst ändern (Ægis-App auf Mac oder PC)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import current_user, get_core
from ..zugriff import ablauf, fernblick, messung, service, sprechtaste
from ..zugriff.aktionen import ZugriffError

router = APIRouter(prefix="/api/zugriff", tags=["zugriff"])


def _fail(exc: ZugriffError) -> HTTPException:
    return HTTPException(404 if "gibt es nicht" in str(exc) else 422, str(exc))


class ThisDevice(BaseModel):
    aktiv: bool
    rechte: list[str] | None = None
    maus_stopp: bool | None = None  # moving the mouse stops Ægis (nightly list D9); None = leave as it is
    zusehen: bool | None = None  # live view during a session (nightly list D14)
    sprechtaste: bool | None = None  # push-to-talk (nightly list D15)
    klickmodell: bool | None = None  # a small local model finds places without a name (nightly list D13)


class Decision(BaseModel):
    erlauben: bool
    sitzung: bool = False  # zugleich Live-Sitzung starten (15 Minuten ohne neue Karte in diesem Chat)


@router.get("")
def overview(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"dieser_rechner": service.this_device(core, user), "geraete": service.devices(core, user),
            "verlauf": service.history(core, user, 30), "telegram": core.get_bool("zugriff_telegram"),
            "sitzungen": service.sitzungen(core, user, nur_aktive=False)[:10],
            "tempo": messung.zeiten(core, user), "ablaeufe": ablauf.liste(core, user),
            "telegram_verknuepft": bool(user.get("telegram_chat_id"))}


@router.put("/dieser-rechner")
def set_this_device(body: ThisDevice, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return service.set_this_device(core, user, body.aktiv, body.rechte, body.maus_stopp, body.zusehen,
                                       body.sprechtaste, body.klickmodell)
    except ZugriffError as exc:
        raise _fail(exc) from exc


class Spoken(BaseModel):
    text: str = Field(default="", max_length=8000)


@router.get("/sprechtaste")
async def talk_key(nr: int = 0, warten: float = 0, seite: str = "", user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Push-to-talk: answers as soon as the key on this computer goes down or up. Only for its owner."""
    key = await asyncio.to_thread(sprechtaste.pruefen, core, user["id"])
    if key is None or service.load_local(core)["owner_id"] != user["id"]:
        return {"an": False, "nr": 0, "gedrueckt": False}
    return {"an": True, **await asyncio.to_thread(key.warten, nr, min(20.0, max(0.0, warten)), seite[:40])}


@router.post("/gesprochen")
async def spoken(body: Spoken, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """What was said. „Stopp“ ends steps and live sessions, anything else becomes a chat message in the page."""
    return await asyncio.to_thread(sprechtaste.gesprochen, core, user, body.text)


@router.post("/messen")
async def measure(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Measure this computer (nightly list D12) – only looks, only here, only its owner. Nothing is stored."""
    try:
        return {"messung": await asyncio.to_thread(service.messen, core, user)}
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.get("/sitzungen")
def sessions(conversation_id: str = "", user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Laufende Live-Sitzungen – für das Band „Live-Sitzung läuft“ im Chat."""
    return {"sitzungen": service.sitzungen(core, user, conversation_id)}


@router.post("/sitzungen/beenden")
async def end_all(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    via = "rechner" if service.local_device(core) else "chat"
    return {"beendet": await asyncio.to_thread(service.beende_sitzung, core, user, "", via)}


@router.post("/sitzungen/{sitzung_id}/beenden")
async def end_one(sitzung_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    count = await asyncio.to_thread(service.beende_sitzung, core, user, sitzung_id, "chat")
    return {"beendet": count, "sitzungen": service.sitzungen(core, user)}


@router.get("/sitzungen/{sitzung_id}/live")
def live_state(sitzung_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Watch a live session (nightly list D18): what is in front, the last steps, number of the newest picture."""
    try:
        return fernblick.stand(core, user, sitzung_id)
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.get("/sitzungen/{sitzung_id}/bild")
def live_picture(sitzung_id: str, klein: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        state = fernblick.bild(core, user, sitzung_id)
    except ZugriffError as exc:
        raise _fail(exc) from exc
    if state is None or not state.jpeg:
        raise HTTPException(404, "Gerade gibt es kein Bild.")
    return Response(fernblick.klein(state.jpeg) if klein else state.jpeg, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


class SaveWorkflow(BaseModel):
    name: str = Field(default="", max_length=200)
    zugriff_id: str = ""
    auswahl: list[int] | None = Field(default=None, max_length=400)
    ersetzen: bool = False


class RenameWorkflow(BaseModel):
    name: str = Field(max_length=200)


class StartWorkflow(BaseModel):
    conversation_id: str = Field(default="", max_length=60)


@router.get("/ablaeufe")
def workflows(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Recorded workflows (nightly list D16)."""
    return {"ablaeufe": ablauf.liste(core, user)}


@router.get("/{zugriff_id}/ablauf")
def workflow_steps(zugriff_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """What could be saved from this request – in a live session from all requests up to it."""
    try:
        return ablauf.vorschlag(core, user, zugriff_id)
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.post("/ablaeufe")
async def save_workflow(body: SaveWorkflow, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return await asyncio.to_thread(ablauf.speichern, core, user, body.name, body.zugriff_id, "", body.auswahl,
                                       body.ersetzen)
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.post("/ablaeufe/{ablauf_id}/starten")
async def start_workflow(ablauf_id: str, body: StartWorkflow, user: dict = Depends(current_user),
                         core: Core = Depends(get_core)):
    """Repeat: an ordinary request that waits for „Erlauben“."""
    if body.conversation_id and not core.db.one("SELECT id FROM conversations WHERE id = ? AND user_id = ?",
                                                (body.conversation_id, user["id"])):
        raise HTTPException(404, "Dieses Gespräch gibt es nicht.")
    try:
        return await asyncio.to_thread(ablauf.starten, core, user, ablauf_id, body.conversation_id)
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.put("/ablaeufe/{ablauf_id}")
def rename_workflow(ablauf_id: str, body: RenameWorkflow, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    try:
        return ablauf.umbenennen(core, user, ablauf_id, body.name)
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.delete("/ablaeufe/{ablauf_id}")
def delete_workflow(ablauf_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        ablauf.loeschen(core, user, ablauf_id)
    except ZugriffError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.get("/{zugriff_id}")
def one(zugriff_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return service.get(core, user, zugriff_id)
    except ZugriffError as exc:
        raise _fail(exc) from exc


@router.post("/{zugriff_id}/entscheiden")
async def decide(zugriff_id: str, body: Decision, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        result = await asyncio.to_thread(service.decide, core, user, zugriff_id, body.erlauben, "chat",
                                         body.sitzung)
    except ZugriffError as exc:
        raise _fail(exc) from exc
    return result
