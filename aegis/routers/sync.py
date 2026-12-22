"""Abgleich Mac ↔ Pi: Kopplung, Änderungen austauschen, Status und Geräte (aegis/sync.py).

Pi-Seite (Gerät meldet sich mit ``Authorization: Aegis-Sync <id>:<geheimnis>`` an):
  POST /api/sync/pair                      Mac koppeln (Anmeldung mit einem Administrator-Konto des Pi)
  POST /api/sync/snapshot                  Gesamtstand verpacken (verschlüsselt), danach Dateien abholen
  GET  /api/sync/changes?db=&since=        Änderungen des Pi (und anderer Geräte) seit ``since``
  POST /api/sync/changes?db=               Änderungen des Mac übernehmen
  GET  /api/sync/inventory?db=&after=      alle bekannten Kennungen (für „Alles nachholen“)
  POST /api/sync/fetch?db=                 ausgewählte Zeilen nachliefern (für „Alles nachholen“)
  GET  /api/sync/server-update             Stand der automatischen Updates des Pi (POST …/pruefen, …/pause)
  GET  /api/sync/telegram-status           Stand des Telegram-Bots (läuft nur auf dem Pi)
  POST /api/sync/telegram-link             Einmal-Code zum Verknüpfen für ein Konto (per E-Mail)
  POST /api/sync/team-stop                 Auftrag des KI-Teams abbrechen/abschließen (läuft nur auf dem Pi)
  GET  /api/sync/anfragen?email=           laufende Telegram-Anfragen eines Kontos (für „Läuft gerade“ auf Mac/PC)
  POST /api/sync/verbrauch                 Verbrauch & Kosten, vom Pi gerechnet (Mac/PC schicken ihre Zeilen mit)
  GET  /api/sync/freigabe                  freigegebene Version („Build machen“), die Mac und PC selbst bauen
  GET  /api/sync/freigabe/quellstand       deren Quellstand (tar.gz, Prüfsumme steht in …/freigabe)
  POST /api/sync/geraete-update/meldung    Ergebnis eines Geräte-Updates an die Administratoren (auch Telegram)
  GET  /api/sync/trainingspakete           Trainingspakete auf dem Pi (fertig trainierte Modelle für alle Geräte)
  PUT  /api/sync/trainingspakete/{job}/{datei}?offset=&total=   ein Stück hochladen (fortsetzbar)
  POST /api/sync/trainingspakete/{job}     Paket abschließen (Pi prüft Größe und SHA-256 jeder Datei)
  GET  /api/sync/trainingspakete/{job}/{datei}?offset=          Datei laden (ab ``offset``)
Mac-Seite (Administrator in der Mac-App):
  GET  /api/sync                           Status, gekoppelte Geräte
  POST /api/sync/connect, GET …/connect    mit einem bestehenden Pi koppeln (Stand vom Pi übernehmen)
  POST /api/sync/now                       sofort abgleichen
  POST /api/sync/full, GET …/full          alles nachholen: Bestände vergleichen, Fehlendes in beide Richtungen
  POST /api/sync/disconnect                Kopplung lösen (die Daten bleiben)
  DELETE /api/sync/devices/{id}            Gerät auf dem Pi entkoppeln
"""
from __future__ import annotations

import json
import secrets
import shutil
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import __version__, geraete_update, selfupdate, sicherung, zustand
from ..core import Core
from ..db import now
from ..deps import client_ip, get_core, require_admin
from ..migration import OUTBOX_PREFIX, MigrationError, export_bundle
from ..security import verify_password
from ..sync import (BATCH_ROWS, FieldCipher, SyncError, apply_changes, device_name, export_changes, export_rows,
                    inventory)

router = APIRouter(prefix="/api/sync", tags=["abgleich"])

MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
SNAPSHOT_SECONDS = 3600
MAX_CHANGES_BYTES = 512 * 1024 * 1024
TELEGRAM_SETTINGS = {"telegram_enabled", "telegram_bot_token"}
_snapshot_lock = threading.Lock()


def _fail(exc: SyncError | MigrationError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _device(request: Request, core: Core) -> tuple[dict, FieldCipher]:
    if core.sync.is_client():
        raise HTTPException(404, "Dieses Ægis ist selbst mit einem Server gekoppelt.")
    try:
        return core.sync.device_for(request.headers.get("authorization", ""), client_ip(request))
    except SyncError as exc:
        raise _fail(exc) from exc


async def _restart_telegram(core: Core, settings: set[str]) -> None:
    if settings & TELEGRAM_SETTINGS and core.config.background and core.telegram is not None \
            and not core.sync.is_client():
        await core.telegram.stop()
        await core.telegram.start()


# --- Pi: Kopplung ------------------------------------------------------------------------
class PairBody(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=500)
    name: str = Field(default="Mac-App", max_length=80)


@router.post("/pair")
def pair(body: PairBody, request: Request, core: Core = Depends(get_core)):
    """Koppelt ein Gerät. Nur mit Konto und Passwort eines Administrators – das Gerät bekommt eine vollständige
    Kopie aller Daten. Fehlversuche sperren wie bei der Anmeldung."""
    if core.config.desktop_token or core.sync.is_client():
        raise HTTPException(404, "Nicht gefunden.")
    email, ip = body.email.strip().lower(), client_ip(request)
    since = now() - LOCK_SECONDS
    core.db.x("DELETE FROM login_attempts WHERE ts < ?", (since,))
    for key in (f"mail:{email}", f"ip:{ip}:{email}"):
        if core.db.val("SELECT count(*) FROM login_attempts WHERE key = ? AND ts >= ?", (key, since)) >= MAX_ATTEMPTS:
            raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.")
    user = core.db.one("SELECT * FROM users WHERE email = ?", (email,))
    if not verify_password(user["password_hash"] if user else None, body.password) or not user["active"]:
        core.db.x("INSERT INTO login_attempts(key, ts) VALUES(?,?)", (f"mail:{email}", now()))
        core.audit("sync_pair_failed", email, None, ip)
        raise HTTPException(401, "E-Mail-Adresse oder Passwort ist falsch.")
    if user["role"] != "admin":
        raise HTTPException(403, "Koppeln dürfen nur Administratoren – das Gerät erhält alle Daten.")
    core.db.x("DELETE FROM login_attempts WHERE key = ?", (f"mail:{email}",))
    creds = core.sync.create_device(body.name.strip() or "Mac-App", user=user)
    core.audit("sync_device_added", f"Gerät „{body.name}“ gekoppelt", user, ip)
    return creds


@router.post("/snapshot")
def snapshot(request: Request, core: Core = Depends(get_core)):
    """Verpackt den Gesamtstand für ein frisch gekoppeltes Gerät – wie beim Umzug: jede Datenbank AES-256-
    verschlüsselt mit einem Einmal-Schlüssel, der nur im mit dem Gerätegeheimnis versiegelten Umschlag steht."""
    device, cipher = _device(request, core)
    state = request.app.state
    with _snapshot_lock:
        _drop_snapshot(state)
        seqs = core.sync.seqs()  # vor dem Verpacken: was währenddessen geändert wird, kommt beim Abgleich nach
        work = core.config.data_dir / f"{OUTBOX_PREFIX}{secrets.token_hex(6)}"
        try:
            bundle = export_bundle(core, work)
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            raise
        manifest = {**bundle.manifest, "seqs": seqs}
        token = secrets.token_urlsafe(24)
        state.sync_snapshot = {"token": token, "device": device["id"], "dir": work,
                               "files": [path for _, path in bundle.files], "created": time.monotonic()}
    core.audit("sync_snapshot", f"Gesamtstand für „{device['name']}“ verpackt", ip=client_ip(request))
    return {"token": token, "manifest": cipher.seal(json.dumps(manifest), "snapshot")}


def _drop_snapshot(state) -> None:
    current = getattr(state, "sync_snapshot", None)
    if current:
        shutil.rmtree(current["dir"], ignore_errors=True)
    state.sync_snapshot = None


def _snapshot_for(request: Request, core: Core, token: str) -> dict:
    device, _ = _device(request, core)
    current = getattr(request.app.state, "sync_snapshot", None)
    if not current or not secrets.compare_digest(current["token"], token) or current["device"] != device["id"]:
        raise HTTPException(404, "Dieser Stand ist nicht mehr verfügbar. Bitte erneut koppeln.")
    if time.monotonic() - current["created"] > SNAPSHOT_SECONDS:
        _drop_snapshot(request.app.state)
        raise HTTPException(404, "Dieser Stand ist abgelaufen. Bitte erneut koppeln.")
    return current


@router.get("/snapshot/{token}/files/{index}")
def snapshot_file(token: str, index: int, request: Request, core: Core = Depends(get_core)):
    current = _snapshot_for(request, core, token)
    if not 0 <= index < len(current["files"]):
        raise HTTPException(404, "Unbekannte Datei.")
    path: Path = current["files"][index]
    return FileResponse(path, media_type="application/octet-stream")


@router.delete("/snapshot/{token}")
def snapshot_done(token: str, request: Request, core: Core = Depends(get_core)):
    _snapshot_for(request, core, token)
    with _snapshot_lock:
        _drop_snapshot(request.app.state)
    return {"ok": True}


# --- Pi: Änderungen austauschen ------------------------------------------------------------
@router.get("/changes")
def changes_out(db: str, request: Request, since: int = 0, core: Core = Depends(get_core)):
    device, cipher = _device(request, core)
    try:
        database, kind = core.sync.database(db)
        # „version“: Geräte holen nach einem Update des Pi einmal alles nach (SyncService._note_hub_version)
        return {**export_changes(database, kind, max(0, since), exclude_src=device["id"], keys=core.keys,
                                 cipher=cipher), "version": __version__}
    except SyncError as exc:
        raise _fail(exc) from exc


@router.post("/changes")
async def changes_in(db: str, request: Request, core: Core = Depends(get_core)):
    device, cipher = _device(request, core)
    if int(request.headers.get("content-length") or 0) > MAX_CHANGES_BYTES:
        raise HTTPException(413, "Zu viele Änderungen auf einmal.")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Unlesbare Änderungen.") from exc

    def work():
        database, kind = core.sync.database(db)
        result = apply_changes(database, kind, body.get("changes") if isinstance(body, dict) else None,
                               src=device["id"], keys=core.keys, cipher=cipher, db_name=db)
        core.sync.after_apply(kind, db, result)
        return result

    try:
        result = await run_in_threadpool(work)
    except SyncError as exc:
        raise _fail(exc) from exc
    await _restart_telegram(core, result.settings)
    return result.as_dict()


@router.get("/inventory")
def inventory_out(db: str, request: Request, after: str = "", limit: int = 20000, core: Core = Depends(get_core)):
    """Welche Zeilen der Pi kennt – das Gerät vergleicht mit seinen eigenen und liefert Fehlendes nach."""
    _device(request, core)
    try:
        database, _ = core.sync.database(db)
        return inventory(database, after[:200], limit)
    except SyncError as exc:
        raise _fail(exc) from exc


class FetchBody(BaseModel):
    gids: list[str] = Field(default_factory=list, max_length=BATCH_ROWS)


@router.post("/fetch")
def fetch_rows(db: str, body: FetchBody, request: Request, core: Core = Depends(get_core)):
    """Gezielt nachliefern, was dem Gerät fehlt (z. B. früher unterwegs verlorene Zeilen)."""
    _, cipher = _device(request, core)
    try:
        database, kind = core.sync.database(db)
        return {"changes": export_rows(database, kind, body.gids, keys=core.keys, cipher=cipher)}
    except SyncError as exc:
        raise _fail(exc) from exc


# --- Mac: Status und Kopplung ---------------------------------------------------------------
@router.get("")
def overview(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    data = core.sync.overview()
    data["devices"] = core.sync.devices() if not data.get("client") else []
    data["device_name"] = device_name()
    data["mode"] = "desktop" if core.config.desktop_token else "server"
    return data


class ConnectBody(BaseModel):
    address: str = Field(max_length=300)
    email: str = Field(max_length=200)
    password: str = Field(max_length=500)


@router.post("/connect")
def connect(body: ConnectBody, core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    if core.sync.is_client():
        raise HTTPException(409, "Dieses Gerät ist schon gekoppelt. Bitte zuerst trennen.")
    if core.sync.devices():
        raise HTTPException(409, "Dieses Ægis ist selbst Server für andere Geräte und lässt sich nicht koppeln.")
    try:
        return core.sync.start_connect(body.address, body.email, body.password, device_name())
    except (SyncError, MigrationError) as exc:
        raise _fail(exc) from exc


@router.get("/connect")
def connect_status(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    return core.sync.job()


@router.post("/now")
async def sync_now(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    if not core.sync.is_client():
        raise HTTPException(409, "Dieses Gerät ist mit keinem Server gekoppelt.")
    try:
        result = await run_in_threadpool(core.sync.sync_once)
    except SyncError as exc:
        raise _fail(exc) from exc
    await core.sync._client_housekeeping()
    return {**result, "status": core.sync.overview()}


@router.post("/full")
def full_check(request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    """Alles nachholen: läuft im Hintergrund, Stand über ``GET /api/sync/full``."""
    try:
        job = core.sync.start_full_check()
    except SyncError as exc:
        raise _fail(exc) from exc
    core.audit("sync_full_requested", "Alles nachholen gestartet", admin, client_ip(request))
    return job


@router.get("/full")
def full_status(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    return core.sync.full_status()


@router.post("/disconnect")
def disconnect(request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    client = core.sync.client()
    core.sync.disconnect()
    if client:
        core.audit("sync_disconnected", f"Kopplung mit {client['url']} gelöst", admin, client_ip(request))
    return core.sync.overview()


@router.delete("/devices/{device_id}")
def revoke(device_id: str, request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    core.sync.revoke(device_id)
    core.audit("sync_device_removed", device_id, admin, client_ip(request))
    return {"ok": True, "devices": core.sync.devices()}


# --- Telegram verknüpfen – für gekoppelte Geräte (der Bot läuft nur auf dem Pi) -------------------------------------
class TelegramLinkBody(BaseModel):
    email: str = Field(min_length=3, max_length=320)


@router.get("/telegram-status")
def telegram_status_for_device(request: Request, core: Core = Depends(get_core)):
    _device(request, core)
    if core.telegram is None:
        return {"enabled": False, "running": False, "username": "", "error": ""}
    return core.telegram.status()


@router.get("/anfragen")
def anfragen_for_device(request: Request, email: str = "", core: Core = Depends(get_core)):
    """Woran Ægis gerade für Telegram-Nachrichten dieses Kontos arbeitet – Mac und PC zeigen es im Leitstand."""
    from .. import anfragen

    _device(request, core)
    if not email.strip():
        return {"items": []}
    return {"items": anfragen.items_for(core, email=email.strip())}


class ScreenBody(BaseModel):
    """Live view of a desktop session (aegis/zugriff/live.py) – kept in memory only."""
    sitzung: str = Field(max_length=80)
    nr: int = Field(ge=0)
    jpeg: str = Field(default="", max_length=6_000_000)
    breite: int = Field(default=0, ge=0, le=20000)
    hoehe: int = Field(default=0, ge=0, le=20000)
    faktor: float = Field(default=1.0, gt=0, le=20)
    x0: float = 0.0
    y0: float = 0.0
    quelle: str = Field(default="", max_length=20)
    programm: str = Field(default="", max_length=300)
    verborgen: bool = False
    at: float = 0.0


@router.post("/desktop-bild")
def screen_for_device(body: ScreenBody, request: Request, core: Core = Depends(get_core)):
    from ..zugriff import live

    _device(request, core)
    try:
        return live.annehmen(core, body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, "Das ist kein Bild.") from exc


@router.get("/desktop-bild")
def screen_from_pi(request: Request, sitzung: str, nr: int = 0, core: Core = Depends(get_core)):
    """The newest picture of a live session for another paired computer (nightly list D18)."""
    from ..zugriff import fernblick

    _device(request, core)
    return fernblick.fuer_geraet(sitzung, nr)


class UsageRowsBody(BaseModel):
    month: str = Field(default="", max_length=7)
    days: int = Field(default=30, ge=7, le=90)
    rows: list[dict] = Field(default_factory=list, max_length=20000)


def _usage_row(raw: dict, hub_node: str) -> dict | None:
    """Eine mitgeschickte Zeile prüfen: nur Zeilen des Geräts selbst (Kennung beginnt mit seinem Knoten)."""
    try:
        row = {"id": str(raw["id"])[:300], "day": str(raw["day"])[:10], "node": str(raw["node"])[:40],
               "provider": str(raw["provider"])[:40], "model": str(raw.get("model") or "?")[:120],
               "area": str(raw.get("area") or "chat")[:20], "calls": max(0, int(raw.get("calls") or 0)),
               "tokens_in": max(0, int(raw.get("tokens_in") or 0)), "tokens_out": max(0, int(raw.get("tokens_out") or 0)),
               "estimated": max(0, int(raw.get("estimated") or 0)), "updated_at": float(raw.get("updated_at") or 0)}
    except (KeyError, TypeError, ValueError):
        return None
    if not row["node"] or row["node"] == hub_node or not row["id"].startswith(row["node"] + "|"):
        return None
    if len(row["day"]) != 10 or row["day"][4] != "-":
        return None
    return row


@router.post("/verbrauch")
def usage_for_device(body: UsageRowsBody, request: Request, core: Core = Depends(get_core)):
    """Verbrauch & Kosten für Mac und PC – vom Pi gerechnet, damit alle Geräte dieselben Beträge zeigen. Die frischen
    Zeilen des fragenden Geräts kommen mit (der Abgleich bringt sie sonst erst Sekunden später)."""
    from .. import usage

    _device(request, core)
    month = body.month if len(body.month) == 7 and body.month[4] == "-" else None
    hub_node = core.sync.node()
    rows = [r for r in (_usage_row(raw, hub_node) for raw in body.rows if isinstance(raw, dict)) if r]
    return usage.summary(core, month, body.days, extra_rows=rows)


@router.post("/telegram-link")
def telegram_link_for_device(body: TelegramLinkBody, request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    user = core.db.one("SELECT * FROM users WHERE email = ? AND active = 1", (body.email.strip(),))
    if not user:
        raise HTTPException(404, "Dieses Konto gibt es auf dem Pi (noch) nicht.")
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    core.db.x("DELETE FROM telegram_links WHERE user_id = ? OR expires_at < ?", (user["id"], now()))
    core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES(?,?,?)", (code, user["id"], now() + 900))
    core.audit("telegram_link_code", f"über {device.get('name', 'Gerät')}", user, client_ip(request))
    bot = core.telegram.username if core.telegram is not None else ""
    return {"code": code, "bot_username": bot, "expires_in": 900, "running": bool(getattr(core.telegram, "running", False))}


class TeamStopBody(BaseModel):
    task_id: str = Field(max_length=40)
    mode: str = Field(default="abbrechen", pattern="^(abbrechen|abschliessen)$")
    email: str = Field(default="", max_length=200)


@router.post("/team-stop")
def team_stop_for_device(body: TeamStopBody, request: Request, core: Core = Depends(get_core)):
    """Mac/PC: „Abbrechen“ bzw. „Jetzt abschließen“ für einen Auftrag des KI-Teams – die Aufträge laufen hier auf dem
    Pi, also muss er sie auch beenden (sonst rechnet er weiter, obwohl der Mac „abgebrochen“ zeigt)."""
    from ..team.service import team

    device, _ = _device(request, core)
    user = core.db.one("SELECT * FROM users WHERE email = ? AND active = 1", (body.email.strip(),))
    row = core.db.one("SELECT user_id, status FROM team_tasks WHERE id = ?", (body.task_id,))
    if not user or not row or (user["role"] != "admin" and row["user_id"] != user["id"]):
        raise HTTPException(404, "Auftrag nicht gefunden.")
    svc = team(core)
    if row["status"] in ("wartet", "laeuft"):
        svc.request_stop(body.task_id, body.mode)
        svc.apply_stop(body.task_id, body.mode)
        core.audit("team_task_stop", f"{body.task_id} {body.mode} über {device.get('name', 'Gerät')}", user,
                   client_ip(request))
    return svc.task(body.task_id)


# --- Automatische Updates des Pi – für gekoppelte Mac-Apps (aegis/selfupdate.py) ------------------------------------
class PauseBody(BaseModel):
    pausiert: bool


def _update_fail(exc: selfupdate.SelfUpdateError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/server-update")
def server_update_for_device(request: Request, core: Core = Depends(get_core)):
    _device(request, core)
    return selfupdate.summary(core)


@router.post("/server-update/pruefen")
def server_update_check_for_device(request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    try:
        selfupdate.request_check(core)
    except selfupdate.SelfUpdateError as exc:
        raise _update_fail(exc) from exc
    core.audit("server_update_requested", f"von {device.get('name', 'Mac-App')}", None, client_ip(request))
    return selfupdate.summary(core)


@router.post("/server-update/pause")
def server_update_pause_for_device(body: PauseBody, request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    try:
        selfupdate.set_paused(core, body.pausiert)
    except selfupdate.SelfUpdateError as exc:
        raise _update_fail(exc) from exc
    core.audit("server_update_paused" if body.pausiert else "server_update_resumed",
               f"von {device.get('name', 'Mac-App')}", None, client_ip(request))
    return selfupdate.summary(core)


# --- Backups of the server for a paired Mac or PC (aegis/sicherung.py) -----------------------------------------------
class BackupStartBody(BaseModel):
    art: str


@router.get("/sicherung")
def backups_for_device(request: Request, core: Core = Depends(get_core)):
    _device(request, core)
    return sicherung.summary(core)


@router.post("/sicherung/start")
def backup_start_for_device(body: BackupStartBody, request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    if body.art not in ("sicherung", "probe"):
        raise HTTPException(400, "Unbekannte Aktion.")
    try:
        sicherung.backups(core).start(body.art)
    except sicherung.BackupError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    core.audit("backup_started", f"{body.art}, von {device.get('name', 'Mac-App')}", None, client_ip(request))
    return sicherung.summary(core)


# --- Health page of the server for a paired Mac or PC (aegis/zustand.py) ---------------------------------------------
class RepairBody(BaseModel):
    punkt: str = Field(max_length=120)


@router.get("/zustand")
async def health_for_device(request: Request, core: Core = Depends(get_core)):
    _device(request, core)
    return await zustand.local(core)


@router.post("/zustand/beheben")
async def health_repair_for_device(body: RepairBody, request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    core.audit("health_repair", f"{body.punkt}, von {device.get('name', 'Mac-App')}", None, client_ip(request))
    try:
        return await zustand.repair(core, body.punkt)
    except zustand.HealthError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


# --- Stand des Pi für Mac und PC (aegis/geraete_update.py) ------------------------------------------------------------
class DeviceUpdateNote(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)
    dringend: bool = False


@router.get("/freigabe")
def release_for_device(request: Request, core: Core = Depends(get_core)):
    _device(request, core)
    return {"version_pi": __version__, "freigabe": geraete_update.release_info()}


@router.get("/freigabe/quellstand")
def release_source_for_device(request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    archive = geraete_update.release_archive()
    if archive is None:
        raise HTTPException(404, "Der Pi hat keinen Quellstand bereitliegen – es gibt nichts zu verteilen.")
    info = geraete_update.release_info() or {}
    core.audit("release_download", f"Stand {info.get('stand', '')} von {device.get('name', 'Gerät')}", None,
               client_ip(request))
    return FileResponse(archive, media_type="application/gzip", filename=f"aegis-{info.get('stand') or 'stand'}.tar.gz")


@router.post("/geraete-update/meldung")
def device_update_note(body: DeviceUpdateNote, request: Request, core: Core = Depends(get_core)):
    device, _ = _device(request, core)
    text = " ".join(body.text.split())
    for row in core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
        # Mitteilung geht hier auch an Telegram – der Bot läuft nur auf dem Pi
        core.notify(row["id"], text, "/#/einstellungen/server", push=True, title="Ægis-Update", urgent=body.dringend)
    core.audit("device_update_note", f"{device.get('name', 'Gerät')}: {text[:120]}", None, client_ip(request))
    return {"ok": True}


# --- Pi: Trainingspakete (fertig trainierte Modelle für alle Geräte, seit 0.68.0) ---------------------------------
def _paket_fail(exc) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/trainingspakete")
def trainingspakete(request: Request, core: Core = Depends(get_core)):
    from ..finetune import paket

    _device(request, core)
    return paket.listing(core)


@router.put("/trainingspakete/{job_id}/{name}")
async def trainingspaket_stueck(job_id: str, name: str, request: Request, offset: int = 0, total: int = 0,
                                core: Core = Depends(get_core)):
    from ..finetune import paket

    _device(request, core)
    if int(request.headers.get("content-length") or 0) > 2 * paket.CHUNK:
        raise HTTPException(413, "Stück zu groß.")
    data = await request.body()
    if len(data) > 2 * paket.CHUNK:
        raise HTTPException(413, "Stück zu groß.")
    try:
        size = await run_in_threadpool(paket.write_piece, core, job_id, name, offset, total, iter([data]))
    except paket.PaketError as exc:
        raise _paket_fail(exc) from exc
    return {"ok": True, "stand": size}


@router.post("/trainingspakete/{job_id}")
async def trainingspaket_fertig(job_id: str, request: Request, core: Core = Depends(get_core)):
    from ..finetune import paket

    device, _ = _device(request, core)
    try:
        manifest = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Ungültiges Manifest.") from exc
    try:
        result = await run_in_threadpool(paket.finish, core, job_id, manifest)
    except paket.PaketError as exc:
        raise _paket_fail(exc) from exc
    if not result.get("schon_da"):
        core.audit("trainingspaket", f"{manifest.get('model_name', '')} ({job_id}) von {device.get('name', 'Gerät')}")
    return result


@router.get("/trainingspakete/{job_id}/{name}")
def trainingspaket_laden(job_id: str, name: str, request: Request, offset: int = 0, core: Core = Depends(get_core)):
    from ..finetune import paket

    _device(request, core)
    try:
        path = paket.file_path(core, job_id, name)
    except paket.PaketError as exc:
        raise _paket_fail(exc) from exc
    size = path.stat().st_size
    return StreamingResponse(paket.read_from(path, offset), media_type="application/octet-stream",
                             headers={"Content-Length": str(max(0, size - max(0, offset)))})
