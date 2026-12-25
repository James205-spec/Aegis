"""Knowledge graph: the picture for the page and the widget, and everything a user can change in it (own entries only)."""
from __future__ import annotations

import datetime as dt
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import current_user, get_core
from ..netz import aufnahmen, graph, merken, store, whatsapp

router = APIRouter(prefix="/api/netz", tags=["netz"])


class NodeBody(BaseModel):
    name: str = Field(max_length=200)
    kind: str
    fact: str = Field("", max_length=600)
    link: str = ""
    label: str = Field("", max_length=100)


class NodePatch(BaseModel):
    name: str | None = Field(None, max_length=200)
    kind: str | None = None
    aliases: list[str] | None = None
    summary: str | None = Field(None, max_length=600)
    private: bool | None = None


class FactBody(BaseModel):
    text: str = Field(max_length=600)


class LinkBody(BaseModel):
    a: str
    b: str
    label: str = Field("", max_length=100)


class MergeBody(BaseModel):
    keep: str
    other: str


class PrefsBody(BaseModel):
    auto: bool | None = None
    whatsapp: bool | None = None  # read the imported WhatsApp chats too
    aufnahmen: bool | None = None  # read recordings


@contextmanager
def _errors(core: Core, user: dict):
    try:
        yield
    except store.NetzError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    finally:
        graph.touch(core, user["id"])


def _status(core: Core, user: dict) -> dict:
    prefs = store.prefs(core, user["id"])
    waiting = merken.open_count(core, user["id"])
    return {"counts": store.counts(core, user["id"]), "auto": prefs["auto"], "older": merken.older_count(core, user["id"]),
            "catching_up": {"total": prefs["nachholen"], "left": waiting} if prefs["nachholen"] and waiting else None,
            "waiting": merken.waiting(core), "here": not core.sync.is_client(), "whatsapp": whatsapp.status(core, user),
            "aufnahmen": aufnahmen.status(core, user)}


def _ref(core: Core, user: dict, node_id: str) -> str:
    """The id in the memory table for an id from the picture."""
    if node_id == "ich":
        return store.myself(core, user["id"])["id"]
    return node_id.removeprefix("k:")


@router.get("")
def picture(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {**graph.build(core, user), "status": _status(core, user)}


@router.get("/widget")
def widget(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return graph.widget(core, user)


@router.get("/status")
def status(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return _status(core, user)


@router.get("/knoten/{node_id}")
def details(node_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """One remembered entry with its facts and the conversations it comes from."""
    uid = user["id"]
    try:
        n = store.node(core, uid, _ref(core, user, node_id))
    except store.NetzError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    titles = {r["id"]: r["title"] for r in core.db.q("SELECT c.id, c.title FROM conversations c WHERE c.user_id = ? AND c.id IN "
                                                     "(SELECT conversation_id FROM netz_fakten WHERE node_id = ?)", (uid, n["id"]))}
    chats = {whatsapp.PREFIX + r["id"]: {"name": r["name"] or r["title"],
                                         "href": f"#/whatsapp/kontakt/{r['contact_id']}" if r["contact_id"] else "#/whatsapp/kontakte"}
             for r in core.db.q("SELECT c.id, c.title, c.contact_id, k.name FROM social_chats c LEFT JOIN social_contacts k ON "
                                "k.id = c.contact_id WHERE c.user_id = ?", (uid,))}
    recs = {r["id"]: r["title"] for r in core.db.q("SELECT id, title FROM recordings WHERE user_id = ? AND status = 'fertig'", (uid,))}

    def recording(origin: str) -> dict | None:
        rec_id, _, at = origin.removeprefix(aufnahmen.PREFIX).partition(":")
        if not origin.startswith(aufnahmen.PREFIX) or rec_id not in recs:
            return None
        return {"name": recs[rec_id], "href": f"#/aufnahmen/{rec_id}" + (f"?t={at}" if at else "")}
    facts = [{"id": f["id"], "text": f["text"], "private": f["privat"], "origin": f["origin"],
              "date": dt.date.fromtimestamp(f["created_at"]).isoformat(),
              "chat": {"id": f["conversation_id"], "title": titles[f["conversation_id"]]} if f["conversation_id"] in titles else None,
              "whatsapp": chats.get(f["conversation_id"]), "aufnahme": recording(f["conversation_id"])}
             for f in reversed(store.facts(core, uid, n["id"]))]
    return {"id": "ich" if n["kind"] == "ich" else "k:" + n["id"], "kind": n["kind"], "name": n["name"], "aliases": n["aliases"],
            "summary": n["summary"], "private": n["privat"], "facts": facts, "mentions": n["mentions"],
            "since": dt.date.fromtimestamp(n["created_at"]).isoformat(),
            "last": dt.date.fromtimestamp(n["last_seen"]).isoformat() if n["last_seen"] else None}


@router.post("/knoten")
def add_node(body: NodeBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    uid = user["id"]
    with _errors(core, user), core.db.tx():
        n = store.upsert(core, uid, body.name, body.kind, origin="nutzer")
        if body.fact.strip():
            store.add_fact(core, uid, n["id"], body.fact, origin="nutzer")
        if body.link:
            store.link(core, uid, n["id"], _ref(core, user, body.link), body.label, origin="nutzer")
    return {"id": "k:" + n["id"]}


@router.patch("/knoten/{node_id}")
def change_node(node_id: str, body: NodePatch, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        store.update(core, user["id"], _ref(core, user, node_id), **body.model_dump(exclude_unset=True))
    return details(node_id, user, core)


@router.delete("/knoten/{node_id}")
def delete_node(node_id: str, block: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        if node_id == "ich":
            raise store.NetzError("Ihr eigener Eintrag bleibt im Netz. Einzelne Angaben lassen sich löschen.")
        store.forget(core, user["id"], _ref(core, user, node_id), block=block)
    return {"ok": True}


@router.post("/knoten/{node_id}/fakten")
def add_fact(node_id: str, body: FactBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        ref = _ref(core, user, node_id)
        store.node(core, user["id"], ref)
        store.add_fact(core, user["id"], ref, body.text, origin="nutzer")
    return details(node_id, user, core)


@router.patch("/fakten/{fact_id}")
def change_fact(fact_id: str, body: FactBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        store.edit_fact(core, user["id"], fact_id, body.text)
    return {"ok": True}


@router.delete("/fakten/{fact_id}")
def delete_fact(fact_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        store.delete_fact(core, user["id"], fact_id)
    return {"ok": True}


@router.post("/verbindungen")
def add_link(body: LinkBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        row = store.link(core, user["id"], _ref(core, user, body.a), _ref(core, user, body.b), body.label, origin="nutzer")
    return {"id": row["id"]}


@router.delete("/verbindungen/{edge_id}")
def delete_link(edge_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        store.unlink(core, user["id"], edge_id)
    return {"ok": True}


@router.post("/zusammenfuehren")
def merge(body: MergeBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        n = store.merge(core, user["id"], _ref(core, user, body.keep), _ref(core, user, body.other))
    return {"id": "ich" if n["kind"] == "ich" else "k:" + n["id"]}


@router.put("/einstellungen")
def set_prefs(body: PrefsBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        if body.auto is not None:
            store.set_auto(core, user["id"], body.auto)
        if body.whatsapp is not None:
            whatsapp.set_on(core, user, body.whatsapp)
            core.audit("netz_whatsapp", "an" if body.whatsapp else "aus", user)
        if body.aufnahmen is not None:
            aufnahmen.set_on(core, user, body.aufnahmen)
            core.audit("netz_aufnahmen", "an" if body.aufnahmen else "aus", user)
    return _status(core, user)


@router.post("/aufnahmen")
def read_older_recordings(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Read the recordings that are older than 30 days too."""
    with _errors(core, user):
        aufnahmen.read_older(core, user)
    return _status(core, user)


@router.delete("/aufnahmen")
def forget_recordings(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Takes back everything learned from recordings; the recordings themselves stay."""
    with _errors(core, user):
        aufnahmen.forget_all(core, user["id"])
    core.audit("netz_aufnahmen", "gelöscht", user)
    return _status(core, user)


@router.post("/nachholen")
def catch_up(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        merken.catch_up(core, user["id"])
    return _status(core, user)


@router.delete("/whatsapp")
def forget_whatsapp(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Takes back everything learned from WhatsApp chats; the chats themselves stay."""
    with _errors(core, user):
        whatsapp.forget_all(core, user["id"])
    core.audit("netz_whatsapp", "gelöscht", user)
    return _status(core, user)


@router.delete("")
def clear(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors(core, user):
        count = store.clear(core, user["id"])
    core.audit("netz_cleared", f"{count} Einträge", user)
    return {"deleted": count}
