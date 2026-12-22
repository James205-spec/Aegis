"""OSINT-Recherche: Fälle anlegen und abrufen, Berichte, Datei-Metadaten, Sanktionslisten, Quellen, Protokoll."""
from __future__ import annotations

import asyncio
import re
import secrets

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..core import Core
from ..db import now
from ..deps import client_ip, current_user, get_core, require_admin
from ..osint import dossier, maps, metadata, person, sanctions, service
from ..osint.net import OsintHttp, SourceError
from ..osint import pdf as osint_pdf
from ..osint.dossier import DossierError
from ..osint.service import OsintError

router = APIRouter(prefix="/api/osint", tags=["osint"])


def osint_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not service.allowed(core, user):
        raise HTTPException(403, "Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.")
    return user


def _fail(exc: OsintError) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("/meta")
def meta(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {
        "allowed": service.allowed(core, user), "enabled": core.get_bool("osint_enabled"),
        "roles": service.allowed_roles(core), "purposes": service.PURPOSES, "kinds": service.KINDS,
        "retention_days": core.get_int("osint_retention_days", 90), "legal_note": service.LEGAL_NOTE,
        "sources": service.sources_overview(core), "sanctions": sanctions.status(core),
        "dossier_retention_days": dossier.retention_days(core), "register": "openregister" not in service.disabled_sources(core),
        "ai": bool(service.analyst.target_model(core)),
        "person_purposes": list(service.PERSON_PURPOSES), "person_modes": person.MODES,
        "legal_note_person": service.LEGAL_NOTE_PERSON, "person_omitted": [{"title": t, "text": x} for t, x in person.OMITTED],
        "websearch": not service.disabled_sources(core) & {"websearch"},
        "deep": _deep_meta(core),
    }


def _deep_meta(core: Core) -> dict:
    """Tiefenrecherche mit lokaler KI: startklar? Welches Modell, welche Dauern?"""
    from ..localai.research import DURATIONS, research

    return {"ready": not research(core).ready(), "reason": research(core).ready(),
            "model": core.get("local_model") or "", "durations": list(DURATIONS)}


class CaseBody(BaseModel):
    kind: str
    target: str
    purpose: str
    note: str = ""
    options: dict = {}


def _num(value, low: float, high: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


def _person_options(core: Core, user: dict, raw: dict) -> dict:
    """Personenprüfung: Modus, Standort (Koordinate + Umkreis oder Ort als Text), Referenzbild (nur Metadaten),
    Geburtsjahr, Firma und Websites, auf denen die Person öffentlich steht."""
    from ..localai.research import seed_urls

    out: dict = {"mode": raw.get("mode") if raw.get("mode") in person.MODES else "beides",
                 "legitimate": bool(raw.get("legitimate"))}
    loc = raw.get("location")
    if isinstance(loc, dict) and loc:
        lat, lon = _num(loc.get("lat"), -90, 90), _num(loc.get("lon"), -180, 180)
        if lat is None or lon is None:
            raise HTTPException(422, "Der Standort ist ungültig – bitte einen Ort aus der Liste wählen.")
        out["location"] = {"lat": round(lat, 6), "lon": round(lon, 6),
                           "radius_km": _num(loc.get("radius_km"), 1, 200) or 10,
                           **{k: str(loc.get(k) or "")[:200 if k == "label" else 80]
                              for k in ("label", "name", "county", "state", "country")}}
    token = str(raw.get("image_token") or "")
    if token:
        stored = service._person_images(core).get(token)
        if not stored or stored["user_id"] != user["id"]:
            raise HTTPException(422, "Das Bild ist abgelaufen – bitte erneut hochladen.")
        out["image"] = dict(stored["info"])
    birth = str(raw.get("birth_year") or "").strip()
    if birth:
        if not re.fullmatch(r"(19|20)\d{2}", birth):
            raise HTTPException(422, "Geburtsjahr bitte vierstellig angeben.")
        out["birth_year"] = birth
    company = " ".join(str(raw.get("company") or "").split())[:160]
    if company:
        if len(company) < 3 or "@" in company:
            raise HTTPException(422, "Bitte den Firmennamen mit mindestens drei Zeichen angeben.")
        out["company"] = company
    role = " ".join(str(raw.get("role") or "").split())[:160]
    if role:
        out["role"] = role  # Beruf bzw. Behörde (z. B. „Beamtin im Landratsamt“) – lenkt den KI-Ermittler
    city = " ".join(str(raw.get("city") or "").split())[:120]
    if city and not out.get("location"):
        out["city"] = city  # Ort als Text: die Prüfung sucht ihn selbst auf der Karte
    sites = seed_urls(raw.get("websites") or [])
    if raw.get("domain"):
        sites = seed_urls([*sites, str(raw["domain"])])
    if sites:
        out["websites"] = sites
    return out


def _options(kind: str, raw: dict) -> dict:
    """Nur bekannte Optionen übernehmen."""
    allowed = {"domain": ("lookalikes",), "company": ("country", "vat_id", "domain", "lei", "register_id", "city"),
               "person": ("birth_year", "country", "subject"), "ip": ()}.get(kind, ())
    out = {}
    for key in allowed:
        value = raw.get(key)
        if value in (None, "", False):
            continue
        out[key] = bool(value) if key == "lookalikes" else str(value).strip()[:120]
    if out.get("birth_year") and not re.fullmatch(r"(19|20)\d{2}", out["birth_year"]):
        raise HTTPException(422, "Geburtsjahr bitte vierstellig angeben.")
    if out.get("register_id") and not service.register.COMPANY_ID.match(out["register_id"]):
        raise HTTPException(422, "Die Registerkennung ist ungültig.")
    if out.get("country") and not re.fullmatch(r"[A-Za-z]{2}", out["country"]):
        raise HTTPException(422, "Land bitte als zweistelligen Ländercode angeben, z. B. DE.")
    return out


def _deep_option(core: Core, user: dict, kind: str, raw: dict) -> dict:
    """„Danach Tiefenrecherche mit lokaler KI“: Dauer (und optional eine Leitfrage) – vorher prüfen, ob es geht."""
    from ..localai.research import DEEP_KINDS, MAX_MINUTES, research

    try:
        minutes = int(raw.get("deep_minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    if minutes <= 0 or kind not in DEEP_KINDS:
        return {}
    reason = research(core).ready()
    if reason:
        raise HTTPException(409, f"Tiefenrecherche nicht möglich: {reason}")
    out = {"deep_minutes": max(5, min(minutes, MAX_MINUTES))}
    question = " ".join(str(raw.get("deep_question") or "").split())[:2000]
    if question:
        out["deep_question"] = question
    return out


@router.post("/cases")
async def create_case(body: CaseBody, request: Request, wait: bool = False, user: dict = Depends(osint_user),
                      core: Core = Depends(get_core)):
    if body.kind == "file":
        raise HTTPException(422, "Dateien bitte über /api/osint/file hochladen.")
    options = _person_options(core, user, body.options or {}) if body.kind == "personcheck" \
        else _options(body.kind, body.options or {})
    deep = _deep_option(core, user, body.kind, body.options or {})
    if deep:
        options.update(deep)
    parent = (body.options or {}).get("parent")
    if parent and body.kind != "personcheck":
        # Folgeprüfung zu einer Spur: nur an eine eigene (bzw. einsehbare) Recherche hängen, Ziel vom Server
        try:
            origin = service.get_case(core, str(parent)[:40], user)
        except OsintError:
            raise HTTPException(404, "Die Ausgangsrecherche wurde nicht gefunden.") from None
        options.update(parent=origin["id"], parent_target=origin["target"])
    try:
        case = service.create_case(core, user, body.kind, body.target, body.purpose, body.note, options)
    except OsintError as exc:
        raise _fail(exc) from exc
    if wait:
        return await service.run_case(core, case["id"], options, children="wait")
    task = asyncio.create_task(service.run_case(core, case["id"], options))
    tasks: set = request.app.state.tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return case


@router.get("/companies")
async def find_companies(q: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Firmen gleichen oder ähnlichen Namens im Handelsregister – zur eindeutigen Auswahl vor der Recherche."""
    try:
        return await service.find_companies(core, user, q)
    except OsintError as exc:
        raise _fail(exc) from exc


@router.get("/places")
async def find_places(q: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Ortssuche für die Standortangabe der Personenprüfung (OpenStreetMap/Nominatim)."""
    if "osm" in service.disabled_sources(core):
        raise HTTPException(422, "Die Quelle OpenStreetMap ist abgeschaltet (Einstellungen → OSINT).")
    async with OsintHttp(core.http_transport, service.disabled_sources(core)) as http:
        try:
            found = await maps.places(http, q, 5)
        except SourceError as exc:
            raise HTTPException(502, str(exc)) from exc
        finally:
            if http.requests:
                sanctions.log_requests(core, None, user["id"], http.log())
    return found


@router.get("/map.png")
async def map_preview(lat: float, lon: float, radius: float = 10, user: dict = Depends(osint_user),
                      core: Core = Depends(get_core)):
    """Kleine Kartenansicht mit Umkreis – zur Kontrolle, ob der Standort stimmt."""
    if not (-85 <= lat <= 85 and -180 <= lon <= 180):
        raise HTTPException(422, "Ungültige Koordinate.")
    async with OsintHttp(core.http_transport, service.disabled_sources(core)) as http:
        png = await maps.render(http, {"lat": lat, "lon": lon}, radius,
                                [{"lat": lat, "lon": lon, "kind": "ziel"}])
        if [r for r in http.requests if not r.cached]:
            sanctions.log_requests(core, None, user["id"], http.log())
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/person-image")
async def person_image(file: UploadFile = File(...), user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Referenzbild für die Personenprüfung: nur Metadaten (Aufnahmeort, -datum, Kamera), keine Gesichtserkennung."""
    data = await file.read(25 * 1024 * 1024 + 1)
    try:
        return await asyncio.to_thread(service.person_image, core, user, (file.filename or "bild.jpg")[:120], data)
    except OsintError as exc:
        raise _fail(exc) from exc


async def _person_map(core: Core, case: dict) -> bytes | None:
    """Karte einer Personenprüfung: angegebener Standort, Wohnorte der Kandidaten laut Register, Aufnahmeort."""
    section = ((case.get("result") or {}).get("sections") or {}).get("person") or {}
    location = section.get("location") or (case.get("options") or {}).get("location")
    markers = maps.static_markers(location, section.get("candidates") or [],
                                  (section.get("image") or {}).get("gps"))
    if not markers:
        return None
    center = location or markers[0]
    async with OsintHttp(core.http_transport, service.disabled_sources(core)) as http:
        try:
            return await maps.render(http, center, (location or {}).get("radius_km") or 0, markers, 720, 380)
        except maps.MapError:
            return None


@router.get("/cases/{case_id}/map.png")
async def case_map(case_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        case = service.get_case(core, case_id, user)
    except OsintError as exc:
        raise _fail(exc) from exc
    png = await _person_map(core, case)
    if not png:
        raise HTTPException(404, "Zu dieser Prüfung gibt es keine Orte.")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/cases/{case_id}/candidates/{number}/dossier")
def candidate_dossier(case_id: str, number: int, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Legt aus einem Kandidaten der Personenprüfung eine eigene Personen-Akte an."""
    try:
        case = service.get_case(core, case_id, user)
        return service.candidate_dossier(core, user, case, number)
    except OsintError as exc:
        raise _fail(exc) from exc
    except DossierError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/cases")
def list_cases(user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    return service.list_cases(core, user)


@router.get("/cases/{case_id}")
def get_case(case_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        return service.get_case(core, case_id, user)
    except OsintError as exc:
        raise _fail(exc) from exc


@router.delete("/cases/{case_id}")
def delete_case(case_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        service.delete_case(core, case_id, user)
    except OsintError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.get("/cases/{case_id}/requests")
def case_requests(case_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        service.get_case(core, case_id, user)
    except OsintError as exc:
        raise _fail(exc) from exc
    return service.requests_for(core, case_id)


@router.get("/cases/{case_id}/site.png")
async def case_site(case_id: str, style: str = "sensor", user: dict = Depends(osint_user),
                    core: Core = Depends(get_core)):
    """3D-Ansicht des Firmensitzes (aus OpenStreetMap-Gebäudedaten) als Bild."""
    try:
        png = await asyncio.to_thread(service.site_image, core, case_id, user, style)
    except OsintError as exc:
        raise _fail(exc) from exc
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


def _store_file(core: Core, user: dict, name: str, mime: str, data: bytes) -> dict:
    file_id = secrets.token_urlsafe(12)
    core.db.x("INSERT INTO files(id, user_id, name, mime, content, created_at) VALUES(?,?,?,?,?,?)",
              (file_id, user["id"], name, mime, data, now()))
    return {"id": file_id, "name": name, "mime": mime, "size": len(data), "url": f"/api/files/{file_id}"}


@router.post("/cases/{case_id}/report")
async def case_report(case_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        case = service.get_case(core, case_id, user)
    except OsintError as exc:
        raise _fail(exc) from exc
    if case["status"] == "laeuft":
        raise HTTPException(409, "Die Recherche läuft noch.")
    map_png = await _person_map(core, case) if case["kind"] == "personcheck" else None
    pdf = await asyncio.to_thread(osint_pdf.case_pdf, case, service.legal_note(case), map_png)
    stem = re.sub(r"[^\w\-. äöüÄÖÜß]", "_", case["target"])[:60] or "Bericht"
    return _store_file(core, user, f"OSINT-Bericht {stem}.pdf", "application/pdf", pdf)


def _upload_name(file: UploadFile) -> str:
    name = (file.filename or "datei").replace("\\", "/").rsplit("/", 1)[-1][:200]
    if not metadata.supported(name):
        raise HTTPException(415, f"Metadaten lassen sich für {metadata.SUPPORTED_TEXT} prüfen.")
    return name


def _media_stream(core: Core, file: UploadFile):
    """Videos/Audio: Die Upload-Datei liegt bereits als Temp-Datei vor und wird nur stückweise gelesen."""
    stream = file.file
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    if size > core.config.max_media_mb * 1024 * 1024:
        raise HTTPException(413, f"Die Datei ist größer als {core.config.max_media_mb} MB.")
    return stream


async def _read_upload(core: Core, file: UploadFile) -> tuple[str, bytes]:
    name = _upload_name(file)
    limit = core.config.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Die Datei ist größer als {core.config.max_upload_mb} MB.")
    return name, data


@router.post("/file")
async def inspect_file(file: UploadFile = File(...), user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    if metadata.streamable(file.filename or ""):
        name, data = _upload_name(file), _media_stream(core, file)
    else:
        name, data = await _read_upload(core, file)
    try:
        return await service.investigate_file(core, user, name, data)
    except OsintError as exc:
        raise _fail(exc) from exc


@router.post("/file/clean")
async def clean_file(file: UploadFile = File(...), user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    name = _upload_name(file)
    if not metadata.cleanable(name):
        raise HTTPException(422, "Für dieses Format gibt es keine bereinigte Kopie. Bitte beim Export die Metadaten "
                                 "weglassen (z. B. „Ort entfernen“ in der Fotos-App).")
    name, data = await _read_upload(core, file)
    try:
        if metadata.ext_of(name) in metadata.CLEANABLE_IMAGES:
            out_name, cleaned = await asyncio.to_thread(metadata.clean_image, name, data)
        else:
            out_name, cleaned = name, await asyncio.to_thread(metadata.clean, name, data)
    except (metadata.MetadataError, Exception) as exc:  # noqa: BLE001
        raise HTTPException(422, str(exc) if isinstance(exc, metadata.MetadataError)
                            else "Die Datei ließ sich nicht bereinigen.") from exc
    stem, _, ext = out_name.rpartition(".")
    core.audit("osint_file_cleaned", name, user)
    from ..rag.extract import mime_for
    return _store_file(core, user, f"{stem or out_name} (bereinigt).{ext}", mime_for(out_name), cleaned)


# --- Recherche-Akten --------------------------------------------------------------------
def _dfail(exc: DossierError) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


class DossierBody(BaseModel):
    title: str
    description: str = ""
    case_id: str | None = None


class DossierPatch(BaseModel):
    title: str | None = None
    description: str | None = None


class ItemBody(BaseModel):
    kind: str = "notiz"
    title: str = ""
    content: str = ""
    url: str = ""
    case_id: str | None = None


class ItemPatch(BaseModel):
    title: str | None = None
    content: str | None = None
    url: str | None = None


def _add_case(core: Core, dossier_id: str, user: dict, case_id: str) -> dict:
    try:
        case = service.get_case(core, case_id, user)
    except OsintError as exc:
        raise _fail(exc) from exc
    try:
        return dossier.add_case(core, dossier_id, user, case)
    except DossierError as exc:
        raise _dfail(exc) from exc


@router.get("/dossiers")
def list_dossiers(user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    return dossier.list_for(core, user)


@router.post("/dossiers")
def create_dossier(body: DossierBody, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        created = dossier.create(core, user, body.title, body.description)
    except DossierError as exc:
        raise _dfail(exc) from exc
    if body.case_id:
        _add_case(core, created["id"], user, body.case_id)
        created = dossier.get(core, created["id"], user)
    return created


@router.get("/dossiers/{dossier_id}")
def get_dossier(dossier_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        out = dossier.get(core, dossier_id, user)
    except DossierError as exc:
        raise _dfail(exc) from exc
    out["conversations"] = core.db.q(
        "SELECT id, title, updated_at, (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS messages "
        "FROM conversations c WHERE dossier_id = ? AND user_id = ? ORDER BY updated_at DESC", (dossier_id, user["id"]))
    return out


@router.patch("/dossiers/{dossier_id}")
def patch_dossier(dossier_id: str, body: DossierPatch, user: dict = Depends(osint_user),
                  core: Core = Depends(get_core)):
    try:
        return dossier.update(core, dossier_id, user, body.title, body.description)
    except DossierError as exc:
        raise _dfail(exc) from exc


@router.delete("/dossiers/{dossier_id}")
def delete_dossier(dossier_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        dossier.delete(core, dossier_id, user)
    except DossierError as exc:
        raise _dfail(exc) from exc
    return {"ok": True}


@router.post("/dossiers/{dossier_id}/items")
def add_dossier_item(dossier_id: str, body: ItemBody, user: dict = Depends(osint_user),
                     core: Core = Depends(get_core)):
    if body.kind == "recherche":
        if not body.case_id:
            raise HTTPException(422, "Welche Recherche soll in die Akte?")
        return _add_case(core, dossier_id, user, body.case_id)
    try:
        return dossier.add_item(core, dossier_id, user, body.kind, body.title, body.content, body.url)
    except DossierError as exc:
        raise _dfail(exc) from exc


@router.patch("/dossiers/{dossier_id}/items/{item_id}")
def patch_dossier_item(dossier_id: str, item_id: int, body: ItemPatch, user: dict = Depends(osint_user),
                       core: Core = Depends(get_core)):
    try:
        return dossier.update_item(core, dossier_id, item_id, user, body.title, body.content, body.url)
    except DossierError as exc:
        raise _dfail(exc) from exc


@router.delete("/dossiers/{dossier_id}/items/{item_id}")
def delete_dossier_item(dossier_id: str, item_id: int, user: dict = Depends(osint_user),
                        core: Core = Depends(get_core)):
    try:
        dossier.delete_item(core, dossier_id, item_id, user)
    except DossierError as exc:
        raise _dfail(exc) from exc
    return {"ok": True}


@router.post("/dossiers/{dossier_id}/files")
async def add_dossier_files(dossier_id: str, files: list[UploadFile] = File(...), note: str = Form(""),
                            user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Fotos, Videos, Dokumente oder Audio in die Akte legen – mehrere auf einmal."""
    try:
        dossier.get(core, dossier_id, user)  # Zugriff prüfen, bevor große Dateien gelesen werden
    except DossierError as exc:
        raise _dfail(exc) from exc
    if len(files) > 20:
        raise HTTPException(422, "Bitte höchstens 20 Dateien auf einmal hochladen.")
    limit = core.config.max_upload_mb * 1024 * 1024
    items, errors = [], []
    for upload in files:
        name = upload.filename or "datei"
        data = await upload.read(limit + 1)
        try:
            items.append(await dossier.add_file(core, dossier_id, user, name, data, note=note))
        except DossierError as exc:
            errors.append({"name": name, "error": str(exc)})
    if not items and errors:
        raise HTTPException(422, "; ".join(e["error"] for e in errors))
    return {"items": items, "errors": errors}


def _byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not match or not size or match.groups() == ("", ""):
        return None
    start, end = match.groups()
    if start == "":  # die letzten N Bytes
        first, last = max(0, size - int(end)), size - 1
    else:
        first, last = int(start), min(int(end), size - 1) if end else size - 1
    return (first, last) if first <= last < size else None


@router.get("/dossiers/{dossier_id}/files/{file_id}")
def dossier_file(dossier_id: str, file_id: str, request: Request, preview: bool = False, download: bool = False,
                 user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Liefert eine Datei der Akte – nur für die Eigentümerin der Akte bzw. Administratoren."""
    try:
        row = dossier.get_file(core, dossier_id, file_id, user)
    except DossierError as exc:
        raise _dfail(exc) from exc
    if preview and row["preview"]:
        data, mime, name = bytes(row["preview"]), "image/jpeg", row["name"].rsplit(".", 1)[0] + ".jpg"
    else:
        data, mime, name = bytes(row["content"]), row["mime"], row["name"]
    inline = mime in dossier.INLINE_MIME and not download
    headers = {"Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name)}",
               "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
               "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; media-src 'self'",
               "Accept-Ranges": "bytes"}
    span = _byte_range(request.headers.get("range"), len(data))
    if span:  # Safari spielt Videos nur mit Range-Anfragen ab
        first, last = span
        headers["Content-Range"] = f"bytes {first}-{last}/{len(data)}"
        return Response(data[first:last + 1], status_code=206, media_type=mime, headers=headers)
    return Response(data, media_type=mime, headers=headers)


@router.post("/dossiers/{dossier_id}/chat")
def dossier_chat(dossier_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    """Öffnet das Gespräch zur Akte: Ægis kennt dort ihren Inhalt und kann sie ergänzen."""
    try:
        return dossier.conversation_for(core, dossier_id, user)
    except DossierError as exc:
        raise _dfail(exc) from exc


@router.post("/dossiers/{dossier_id}/report")
async def dossier_report(dossier_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    try:
        item = dossier.get(core, dossier_id, user)
    except DossierError as exc:
        raise _dfail(exc) from exc
    def preview(file_id: str) -> bytes | None:
        row = core.db.one("SELECT preview, mime, content FROM osint_dossier_files WHERE id = ? AND dossier_id = ?",
                          (file_id, item["id"]))
        if not row:
            return None
        if row["preview"]:
            return bytes(row["preview"])
        return bytes(row["content"]) if row["mime"] in ("image/jpeg", "image/png") else None

    pdf = await asyncio.to_thread(osint_pdf.dossier_pdf, item, service.LEGAL_NOTE, core.base_url(), preview)
    stem = re.sub(r"[^\w\-. äöüÄÖÜß]", "_", item["title"])[:60] or "Akte"
    return _store_file(core, user, f"Akte {stem}.pdf", "application/pdf", pdf)


# --- Verwaltung ------------------------------------------------------------------------
@router.get("/sanctions")
def sanction_status(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    return sanctions.status(core)


@router.post("/sanctions/refresh")
async def sanction_refresh(request: Request, wait: bool = False, admin: dict = Depends(require_admin),
                           core: Core = Depends(get_core)):
    core.audit("osint_sanctions_refresh", "", admin, client_ip(request))
    if wait:
        return {"results": await sanctions.refresh(core, user_id=admin["id"]), "status": sanctions.status(core)}
    task = asyncio.create_task(sanctions.refresh(core, user_id=admin["id"]))
    tasks: set = request.app.state.tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"started": True, "status": sanctions.status(core)}


class SourcesBody(BaseModel):
    disabled: list[str]


@router.get("/sources")
def get_sources(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return service.sources_overview(core)


@router.put("/sources")
def put_sources(body: SourcesBody, request: Request, admin: dict = Depends(require_admin),
                core: Core = Depends(get_core)):
    service.set_disabled_sources(core, set(body.disabled), admin)
    core.audit("osint_sources_changed", "abgeschaltet: " + (", ".join(sorted(body.disabled)) or "keine"), admin,
               client_ip(request))
    return service.sources_overview(core)


@router.get("/log")
def request_log(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    service.purge_expired(core)
    return service.requests_for(core)


# --- Tiefenrecherche mit lokaler KI (gehört immer zu einer Recherche) -------------------------------------------
def _research_fail(exc) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/tiefenrecherche")
def deep_list(user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import research

    service = research(core)
    return {"items": service.list(user), "running": service.running, **_deep_meta(core)}


class DeepBody(BaseModel):
    question: str = Field(default="", max_length=2000)
    minutes: int = Field(default=60, ge=5, le=720)


@router.post("/cases/{case_id}/tiefenrecherche")
def deep_start(case_id: str, body: DeepBody, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import ResearchError, research

    try:
        return research(core).start(user, case_id, body.question, body.minutes)
    except ResearchError as exc:
        raise _research_fail(exc) from exc


@router.get("/tiefenrecherche/{research_id}")
def deep_get(research_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import ResearchError, research

    try:
        return research(core).get(research_id, user)
    except ResearchError as exc:
        raise _research_fail(exc) from exc


class DeepStopBody(BaseModel):
    cancel: bool = False


@router.post("/tiefenrecherche/{research_id}/stopp")
def deep_stop(research_id: str, body: DeepStopBody, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import ResearchError, research

    try:
        return research(core).stop(research_id, user, cancel=body.cancel)
    except ResearchError as exc:
        raise _research_fail(exc) from exc


@router.delete("/tiefenrecherche/{research_id}")
def deep_delete(research_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import ResearchError, research

    try:
        research(core).delete(research_id, user)
    except ResearchError as exc:
        raise _research_fail(exc) from exc
    return {"ok": True}


@router.get("/tiefenrecherche/{research_id}/bericht.md")
def deep_markdown(research_id: str, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import ResearchError, research

    try:
        text = research(core).report_markdown(research_id, user)
    except ResearchError as exc:
        raise _research_fail(exc) from exc
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="tiefenrecherche-{research_id}.md"'})


class DeepKbBody(BaseModel):
    kb_id: str = Field(max_length=60)


@router.post("/tiefenrecherche/{research_id}/ablegen")
def deep_to_kb(research_id: str, body: DeepKbBody, user: dict = Depends(osint_user), core: Core = Depends(get_core)):
    from ..localai.research import ResearchError, research

    try:
        return research(core).save_to_kb(research_id, user, body.kb_id)
    except ResearchError as exc:
        raise _research_fail(exc) from exc
