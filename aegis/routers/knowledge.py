"""Wissensdatenbanken: anlegen, Dokumente hochladen, indexieren, durchsuchen, Quellen anzeigen."""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..core import Core
from ..deps import client_ip, current_user, get_core, require_admin
from ..rag import routing
from ..rag.store import FILE_TYPES, ORIGIN_AEGIS, SEARCH_MODES, KnowledgeError
from ..security import ROLES

router = APIRouter(prefix="/api/kb", tags=["wissen"])

# Nur diese Typen werden direkt im Browser angezeigt; alles andere wird heruntergeladen.
_INLINE = {"application/pdf", "image/png", "image/jpeg", "image/webp", "text/plain"}


class KBCreate(BaseModel):
    name: str
    description: str = ""
    roles: list[str] = ["admin", "manager", "mitarbeiter"]
    icon: str = "book"
    persons: list[str] = []       # Datenbank über Personen: nur nutzen, wenn es um sie geht
    keywords: list[str] = []      # Stichwörter/Themen für die Auswahl im Chat
    scope: str = "auto"           # auto | immer | passend
    auto_file: bool = True        # von Ægis erstellte Dokumente hier ablegen
    contact_ids: list[str] = []   # eigene WhatsApp-Kontakte verknüpfen
    indexing: str | None = None   # api | lokal (leer: Einstellung „Neue Datenbanken indexieren“)
    embed_model: str | None = None  # lokales Embedding-Modell (z. B. qwen3-embedding:0.6b)


class IndexingBody(BaseModel):
    indexing: str
    embed_model: str | None = None


class KBUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    roles: list[str] | None = None
    icon: str | None = None
    persons: list[str] | None = None
    keywords: list[str] | None = None
    scope: str | None = None
    auto_file: bool | None = None
    contact_ids: list[str] | None = None


class ContactLinks(BaseModel):
    contact_ids: list[str] = []


class KBLinks(BaseModel):
    kb_ids: list[str] = []


class RouteBody(BaseModel):
    text: str
    conversation_id: str | None = None


class SearchBody(BaseModel):
    query: str
    top_k: int = 6
    mode: str = "hybrid"          # hybrid | stichwort | exakt
    types: list[str] = []         # pdf, word, excel, text, web, bild
    archive: str | None = None    # nur Dokumente aus diesem ZIP-Archiv


class GlobalSearchBody(SearchBody):
    kb_ids: list[str] = []        # leer: alle freigegebenen Wissensdatenbanken
    top_k: int = 10
    origin: str | None = None     # "aegis": nur von Ægis erstellte Dokumente


def _roles(roles: list[str]) -> list[str]:
    cleaned = [r for r in ROLES if r in roles]
    if "admin" not in cleaned:
        cleaned.insert(0, "admin")  # Administratoren haben immer Zugriff
    return cleaned


def _kb(core: Core, kb_id: str, user: dict) -> dict:
    try:
        return core.kb.require(kb_id, user)
    except KnowledgeError as exc:
        raise HTTPException(404, str(exc)) from exc


def _check_query(body: SearchBody) -> None:
    if not body.query.strip():
        raise HTTPException(422, "Bitte einen Suchbegriff eingeben.")
    if body.mode not in SEARCH_MODES:
        raise HTTPException(422, "Unbekannter Suchmodus.")


def _with_links(core: Core, user: dict, kb: dict) -> dict:
    kb["contacts"] = routing.linked_contacts(core, user, kb["id"])
    kb["scope_label"] = routing.SCOPE_LABELS.get(kb["scope"], "")
    return kb


def _set_links(core: Core, user: dict, kb_id: str, contact_ids: list[str]) -> None:
    from ..social import store as social_store

    if contact_ids and not social_store.allowed(core, user):
        raise HTTPException(403, "Der WhatsApp-Agent ist für Sie nicht freigegeben.")
    try:
        routing.set_contacts(core, user, kb_id, contact_ids)
    except routing.LinkError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("")
def list_kbs(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return [_with_links(core, user, kb) for kb in core.kb.list_for(user)]


@router.get("/embeddings")
async def embeddings(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Lokale Embedding-Modelle: was liegt wo, welches Qwen3-Embedding passt (für „nur lokal indexieren“)."""
    from ..localai.service import local_ai

    return await local_ai(core).embedding_overview()


@router.post("/route")
def preview_route(body: RouteBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Probe: Welche Datenbanken würde Ægis für diese Frage nehmen? Ändert nichts am Gespräch."""
    if body.conversation_id and not core.db.val("SELECT 1 FROM conversations WHERE id = ? AND user_id = ?",
                                                (body.conversation_id, user["id"])):
        raise HTTPException(404, "Gespräch nicht gefunden.")
    return routing.route(core, user, body.text, body.conversation_id, remember=False).as_meta()


@router.get("/contact/{contact_id}")
def contact_databases(contact_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Für die Kontaktseite im WhatsApp-Agenten: an welche Datenbanken dieser Kontakt geknüpft ist."""
    try:
        return {"databases": routing.contact_kbs(core, user, contact_id)}
    except routing.LinkError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.put("/contact/{contact_id}")
def set_contact_databases(contact_id: str, body: KBLinks, user: dict = Depends(current_user),
                          core: Core = Depends(get_core)):
    try:
        current = {kb["id"] for kb in routing.contact_kbs(core, user, contact_id) if kb["linked"]}
    except routing.LinkError as exc:
        raise HTTPException(404, str(exc)) from exc
    allowed = {kb["id"] for kb in core.kb.list_for(user)}
    wanted = {k for k in body.kb_ids if k in allowed}
    for kb_id in current ^ wanted:
        routing.link_contact(core, user, kb_id, contact_id, kb_id in wanted)
    return {"databases": routing.contact_kbs(core, user, contact_id)}


@router.get("/created")
def created_documents(q: str = "", user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Von Ægis erstellte und abgelegte Dokumente über alle Datenbanken – neueste zuerst."""
    docs = core.kb.find_documents(user, q, None, None, 100, origin=ORIGIN_AEGIS)
    return {"documents": sorted(docs, key=lambda d: -(d.get("created_at") or 0))}


@router.get("/search/options")
def search_options(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Was die Suchmaske anbietet: Modi, Dateiarten und die freigegebenen Datenbanken."""
    return {
        "modes": [{"id": "hybrid", "label": "Intelligent", "help": "Findet auch sinngemäß passende Stellen."},
                  {"id": "stichwort", "label": "Stichwort", "help": "Nur Stellen, die die Wörter enthalten."},
                  {"id": "exakt", "label": "Genauer Wortlaut", "help": "Genau diese Wortfolge."}],
        "types": [{"id": key, "label": label} for key, (label, _exts) in FILE_TYPES.items()],
        "databases": [{"id": kb["id"], "name": kb["name"], "documents": kb["documents"]}
                      for kb in core.kb.list_for(user)],
    }


@router.post("/search")
async def search_all(body: GlobalSearchBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Suche über alle (oder ausgewählte) freigegebenen Wissensdatenbanken – Textstellen und Dateinamen."""
    _check_query(body)
    allowed = {kb["id"] for kb in core.kb.list_for(user)}
    kb_ids = [k for k in body.kb_ids if k in allowed]
    if body.kb_ids and not kb_ids:
        raise HTTPException(404, "Wissensdatenbank nicht gefunden.")
    origin = ORIGIN_AEGIS if body.origin == ORIGIN_AEGIS else None
    found = await core.kb.search(user, body.query, kb_ids or None, max(1, min(body.top_k, 50)),
                                 mode=body.mode, types=body.types, archive_name=body.archive, origin=origin)
    found["documents"] = core.kb.find_documents(user, body.query, kb_ids or None, body.types, origin=origin)
    return found


@router.post("")
def create_kb(body: KBCreate, request: Request, admin: dict = Depends(require_admin),
              core: Core = Depends(get_core)):
    try:
        kb = core.kb.create(body.name, body.description, _roles(body.roles), admin["id"], body.icon,
                            indexing=body.indexing or None, embed_model=body.embed_model or None)
        kb = core.kb.update(kb["id"], persons=body.persons, keywords=body.keywords, scope=body.scope,
                            auto_file=body.auto_file)
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.contact_ids:
        _set_links(core, admin, kb["id"], body.contact_ids)
    core.audit("kb_created", kb["name"], admin, client_ip(request))
    return _with_links(core, admin, kb)


@router.patch("/{kb_id}")
def update_kb(kb_id: str, body: KBUpdate, request: Request, admin: dict = Depends(require_admin),
              core: Core = Depends(get_core)):
    _kb(core, kb_id, admin)
    try:
        kb = core.kb.update(kb_id, name=body.name, description=body.description, icon=body.icon,
                            roles=_roles(body.roles) if body.roles is not None else None,
                            persons=body.persons, keywords=body.keywords, scope=body.scope, auto_file=body.auto_file)
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.contact_ids is not None:
        _set_links(core, admin, kb_id, body.contact_ids)
    core.audit("kb_updated", kb["name"], admin, client_ip(request))
    return _with_links(core, admin, kb)


@router.put("/{kb_id}/indexierung")
async def set_indexing(kb_id: str, body: IndexingBody, request: Request, admin: dict = Depends(require_admin),
                       core: Core = Depends(get_core)):
    """Lokal oder per API indexieren – beim Wechsel liest Ægis alle Dokumente neu ein."""
    _kb(core, kb_id, admin)
    try:
        result = core.kb.set_indexing(kb_id, body.indexing, body.embed_model, admin)
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {**result, "kb": _with_links(core, admin, result["kb"])}


@router.put("/{kb_id}/contacts")
def set_kb_contacts(kb_id: str, body: ContactLinks, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    """Eigene WhatsApp-Kontakte an eine Datenbank knüpfen – darf jeder, der die Datenbank nutzen kann."""
    _kb(core, kb_id, user)
    _set_links(core, user, kb_id, body.contact_ids)
    return _with_links(core, user, core.kb.get(kb_id))


@router.delete("/{kb_id}")
def delete_kb(kb_id: str, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    kb = _kb(core, kb_id, admin)
    core.kb.delete(kb_id)
    core.audit("kb_deleted", kb["name"], admin, client_ip(request))
    return {"ok": True}


@router.get("/{kb_id}/documents")
def list_documents(kb_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    kb = _kb(core, kb_id, user)
    return {"kb": _with_links(core, user, kb), "documents": core.kb.documents(kb_id)}


@router.post("/{kb_id}/documents")
async def upload_documents(kb_id: str, request: Request, files: list[UploadFile] = File(...),
                           admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Dateien hochladen. ZIP-Archive werden entpackt; jede lesbare Datei darin wird ein eigenes Dokument."""
    kb = _kb(core, kb_id, admin)
    limit = core.config.max_upload_mb * 1024 * 1024
    results = []
    for upload in files:
        name = (upload.filename or "datei").replace("\\", "/").rsplit("/", 1)[-1][:200]
        data = await upload.read(limit + 1)
        if len(data) > limit:
            results.append({"filename": name, "ok": False,
                            "error": f"Datei ist größer als {core.config.max_upload_mb} MB."})
            continue
        added = await asyncio.to_thread(core.kb.add_upload, kb_id, name, data, admin["id"])
        for item in added:
            if item["ok"]:
                core.kb.schedule(kb_id, item["id"])
        ok = [item for item in added if item["ok"]]
        if ok and added[0].get("archive"):
            core.audit("archive_uploaded", f"{name} ({len(ok)} Dateien) → {kb['name']}", admin, client_ip(request))
        elif ok:
            core.audit("document_uploaded", f"{ok[0]['filename']} → {kb['name']}", admin, client_ip(request))
        results.extend(added)
    return {"results": results}


@router.delete("/{kb_id}/archives")
def delete_archive(kb_id: str, name: str, request: Request, admin: dict = Depends(require_admin),
                   core: Core = Depends(get_core)):
    """Alle Dokumente aus einem hochgeladenen ZIP-Archiv auf einmal entfernen."""
    kb = _kb(core, kb_id, admin)
    count = core.kb.delete_archive(kb_id, name)
    if not count:
        raise HTTPException(404, "Archiv nicht gefunden.")
    core.audit("archive_deleted", f"{name} ({count} Dateien) aus {kb['name']}", admin, client_ip(request))
    return {"deleted": count}


@router.delete("/{kb_id}/documents/{doc_id}")
def delete_document(kb_id: str, doc_id: int, request: Request, admin: dict = Depends(require_admin),
                    core: Core = Depends(get_core)):
    kb = _kb(core, kb_id, admin)
    doc = core.kb.document(kb_id, doc_id)
    if not doc:
        raise HTTPException(404, "Dokument nicht gefunden.")
    core.kb.delete_document(kb_id, doc_id)
    core.audit("document_deleted", f"{doc['filename']} aus {kb['name']}", admin, client_ip(request))
    return {"ok": True}


@router.post("/{kb_id}/documents/{doc_id}/reindex")
async def reindex_document(kb_id: str, doc_id: int, admin: dict = Depends(require_admin),
                           core: Core = Depends(get_core)):
    _kb(core, kb_id, admin)
    if not core.kb.document(kb_id, doc_id):
        raise HTTPException(404, "Dokument nicht gefunden.")
    core.kb.schedule(kb_id, doc_id)
    return {"ok": True}


@router.post("/{kb_id}/reindex")
async def reindex_kb(kb_id: str, request: Request, admin: dict = Depends(require_admin),
                     core: Core = Depends(get_core)):
    kb = _kb(core, kb_id, admin)
    count = core.kb.reindex(kb_id)
    core.audit("kb_reindexed", f"{kb['name']} ({count} Dokumente)", admin, client_ip(request))
    return {"documents": count}


@router.get("/{kb_id}/documents/{doc_id}")
def document_detail(kb_id: str, doc_id: int, page: int | None = None, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    """Quellenansicht: Dokumentdaten und die Textabschnitte einer Seite."""
    kb = _kb(core, kb_id, user)
    doc = core.kb.document(kb_id, doc_id)
    if not doc:
        raise HTTPException(404, "Dokument nicht gefunden.")
    return {"kb": {"id": kb["id"], "name": kb["name"]}, "document": doc,
            "chunks": core.kb.chunks(kb_id, doc_id, page),
            "file_url": f"/api/kb/{kb_id}/documents/{doc_id}/file"}


@router.get("/{kb_id}/documents/{doc_id}/file")
def document_file(kb_id: str, doc_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Liefert die (entschlüsselte) Originaldatei – nur für berechtigte, angemeldete Nutzer."""
    _kb(core, kb_id, user)
    found = core.kb.file(kb_id, doc_id)
    if not found:
        raise HTTPException(404, "Dokument nicht gefunden.")
    info, data = found
    disposition = "inline" if info["mime"] in _INLINE else "attachment"
    return Response(data, media_type=info["mime"], headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(info['filename'])}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    })


@router.get("/{kb_id}/documents/{doc_id}/find")
def find_in_document(kb_id: str, doc_id: int, q: str, user: dict = Depends(current_user),
                     core: Core = Depends(get_core)):
    """Im Dokument suchen: alle Fundstellen mit Seite bzw. Abschnitt."""
    _kb(core, kb_id, user)
    doc = core.kb.document(kb_id, doc_id)
    if not doc:
        raise HTTPException(404, "Dokument nicht gefunden.")
    if not q.strip():
        raise HTTPException(422, "Bitte einen Suchbegriff eingeben.")
    matches = core.kb.find_in_document(kb_id, doc_id, q)
    return {"matches": matches, "pages": sorted({m["page"] for m in matches}),
            "terms": core.kb.highlight_terms(q, "stichwort") or q.split()}


@router.post("/{kb_id}/search")
async def search_kb(kb_id: str, body: SearchBody, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    _kb(core, kb_id, user)
    _check_query(body)
    found = await core.kb.search(user, body.query, [kb_id], max(1, min(body.top_k, 50)),
                                 mode=body.mode, types=body.types, archive_name=body.archive)
    found["documents"] = core.kb.find_documents(user, body.query, [kb_id], body.types)
    return found
