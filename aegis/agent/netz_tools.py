"""Chat tool for the knowledge graph (aegis/netz): look up, remember, connect and forget people, places, topics, companies."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..netz import aufnahmen, erinnern, graph, merken, store, whatsapp
from ..rag.store import CLOUD_GUARD
from .tools import _STR, Tool, _obj

if TYPE_CHECKING:
    from .tools import ToolContext

_BOOL = {"type": "boolean"}
_OPEN = (*store.CHOICES, "ich", "datenbank", "akte", "projekt", "notiz", "merksatz", "ki", "aufnahme")  # safe to name to an API
ACTIONS = ("suchen", "zeigen", "merken", "verbinden", "vergessen", "stand", "automatik", "whatsapp", "aufnahmen")


def _one(ctx: "ToolContext", name: str, private: bool) -> dict:
    """The entry a name means – or an error that names the candidates."""
    if store.key_of(name) in ("ich", "mich", "nutzer", "du", store.key_of(ctx.user["name"])):
        return store.myself(ctx.core, ctx.user["id"])
    hits = [n for n in store.find(ctx.core, ctx.user["id"], name) if private or not n["privat"]]
    if not hits:
        raise store.NetzError(f"Zu „{name}“ steht nichts im Wissensnetz.", 404)
    if len(hits) > 1:
        raise store.NetzError("Das passt auf mehrere Einträge: " + ", ".join(n["name"] for n in hits[:6]) + ". Welcher ist gemeint?")
    return hits[0]


def _details(ctx: "ToolContext", node: dict, private: bool) -> dict:
    facts = [f for f in store.facts(ctx.core, ctx.user["id"], node["id"]) if private or not f["privat"]]
    shown = "ich" if node["kind"] == "ich" else "k:" + node["id"]
    linked: dict[str, list[str]] = {}
    data = {n["id"]: n for n in graph.build(ctx.core, ctx.user)["nodes"]}
    hidden = set() if private else {e[k] for e in store.edges(ctx.core, ctx.user["id"], node["id"]) if e["privat"] for k in ("a", "b")}
    for n in graph.around(ctx.core, ctx.user, shown):
        full = data.get(n["id"], {})
        if n["kind"] == "aegis" or (not private and (n["kind"] not in _OPEN or full.get("private") or full.get("ref") in hidden)):
            continue
        linked.setdefault(n["kind"], []).append(n["name"] + (f" ({n['label']})" if n["label"] else ""))
    return {"name": node["name"], "art": store.KINDS[node["kind"]], "auch": node["aliases"], "kurz": node["summary"],
            "angaben": [f["text"] for f in facts], "verbunden_mit": {k: v[:12] for k, v in linked.items()},
            "link": f"{ctx.core.base_url()}/#/netz?k={shown}"}


async def wissensnetz(ctx: "ToolContext", aktion: str = "suchen", name: str = "", art: str = "", angabe: str = "",
                      mit: str = "", beziehung: str = "", dauerhaft: bool = False, an: bool | None = None, alle: bool = False) -> dict:
    core, user, uid = ctx.core, ctx.user, ctx.user["id"]
    private = not CLOUD_GUARD.get()  # an answer over an API never sees what is marked "local AI only"
    from .runner import resolve_model
    from ..rag.privacy import cloud

    # Told to a local model although the standard is an API: stays with local models, like the conversation itself
    secret = private and cloud(core, resolve_model(core, None, None)[0])
    name, angabe, mit = (name or "").strip(), (angabe or "").strip(), (mit or "").strip()
    try:
        if aktion == "suchen":
            wanted = angabe or name
            if not wanted:
                return {"fehler": "Bitte einen Namen oder ein Stichwort angeben."}
            found = erinnern.find(core, user, wanted, private=private, limit=8)
            return {"treffer": [_details(ctx, n, private) for n in found],
                    "hinweis": "" if found else "Dazu steht nichts im Wissensnetz. search_conversations durchsucht alte Gespräche."}
        if aktion == "zeigen":
            return _details(ctx, _one(ctx, name, private), private)
        if aktion == "merken":
            if angabe and merken._SECRET.search(angabe):
                return {"fehler": "Passwörter, Konto- und Kartennummern gehören nicht ins Wissensnetz, sondern in den Tresor."}
            if store.key_of(name) in ("ich", "mich", "nutzer", store.key_of(user["name"])):
                node = store.myself(core, uid)
            else:
                known = store.nodes(core, uid, blocked=True)
                hit = store.resolve([n for n in known if n["status"] == "aktiv"], name)
                node = store.upsert(core, uid, name, art or (hit["kind"] if hit else "thema"), private=secret, origin="chat",
                                    conversation_id=ctx.conversation_id, known=known)
            if angabe:
                store.add_fact(core, uid, node["id"], angabe, private=secret, origin="chat", conversation_id=ctx.conversation_id)
            if mit:
                store.link(core, uid, node["id"], _one(ctx, mit, private)["id"], beziehung, private=secret, origin="chat")
            graph.touch(core, uid)
            return {"gemerkt": node["name"], "art": store.KINDS[node["kind"]], "angabe": angabe,
                    "link": f"{core.base_url()}/#/netz?k={'ich' if node['kind'] == 'ich' else 'k:' + node['id']}"}
        if aktion == "verbinden":
            a, b = _one(ctx, name, private), _one(ctx, mit, private)
            store.link(core, uid, a["id"], b["id"], beziehung, private=secret, origin="chat")
            graph.touch(core, uid)
            return {"verbunden": f"{a['name']} – {beziehung or 'gehört zu'} – {b['name']}"}
        if aktion == "vergessen":
            node = _one(ctx, name, private)
            if angabe:
                fact = next((f for f in store.facts(core, uid, node["id"]) if (private or not f["privat"])
                             and (store.key_of(angabe) in store.key_of(f["text"]) or store._same_fact(f["text"], angabe))), None)
                if not fact:
                    return {"fehler": f"Diese Angabe steht nicht bei {node['name']}."}
                store.delete_fact(core, uid, fact["id"])
                graph.touch(core, uid)
                return {"vergessen": fact["text"]}
            if node["kind"] == "ich":
                return {"fehler": "Bitte sagen, welche Angabe über Sie gelöscht werden soll."}
            store.forget(core, uid, node["id"], block=bool(dauerhaft))
            graph.touch(core, uid)
            return {"vergessen": node["name"], "hinweis": "Ægis merkt sich dazu auch künftig nichts." if dauerhaft else ""}
        if aktion == "automatik":
            if an is None:
                return {"fehler": "Bitte an=true oder an=false angeben."}
            return {"automatisch_merken": store.set_auto(core, uid, bool(an))["auto"]}
        if aktion == "whatsapp":
            if an is not None:
                whatsapp.set_on(core, user, bool(an))
            state = whatsapp.status(core, user)
            if state is None:
                return {"hinweis": "Es sind keine WhatsApp-Chats eingelesen."}
            return {"chats_fuers_netz_lesen": state["on"], "nachrichten": state["messages"], "noch_zu_lesen": state["left"],
                    **({"geschaetzte_kosten_euro": state["cost"]} if "cost" in state else {})}
        if aktion == "aufnahmen":
            if an is not None:
                aufnahmen.set_on(core, user, bool(an))
            if alle:
                aufnahmen.read_older(core, user)
            state = aufnahmen.status(core, user)
            if state is None:
                return {"hinweis": "Es gibt noch keine Aufnahmen."}
            return {"aufnahmen_fuers_netz_lesen": state["on"], "aufnahmen": state["total"], "gelesen": state["read"], "noch_zu_lesen": state["left"],
                    "aeltere_ungelesen": state["older"], **({} if state["model"] else {"hinweis": "Dafür fehlt ein Sprachmodell (Einstellungen → Aufnahmen)."})}
        if aktion == "stand":
            c = store.counts(core, uid)
            return {"eintraege": c["nodes"], "arten": {store.KINDS[k]: n for k, n in c["kinds"].items() if k != "ich"},
                    "angaben": c["facts"], "verbindungen": c["edges"], "automatisch_merken": store.prefs(core, uid)["auto"],
                    "noch_zu_lesen": merken.open_count(core, uid), "link": f"{core.base_url()}/#/netz"}
        return {"fehler": "Unbekannte Aktion. Möglich: " + ", ".join(ACTIONS)}
    except store.NetzError as exc:
        return {"fehler": str(exc)}


NETZ_TOOLS = [
    Tool("wissensnetz", "Wissensnetz",
         "Das Gedächtnis über Personen, Orte, Themen, Ereignisse und Firmen aus den Gesprächen des Nutzers, mit Verbindungen "
         "untereinander und zu Datenbanken, Chats, Aufnahmen und Akten. aktion=suchen findet Einträge zu einem Namen oder Stichwort "
         "(„Wer war das mit der Bäckerei?“), zeigen liefert alles zu einem Eintrag, merken legt einen Eintrag an oder ergänzt "
         "eine Angabe, verbinden verknüpft zwei Einträge (name, mit, beziehung), vergessen löscht einen Eintrag oder mit "
         "angabe nur diese Angabe, stand zeigt den Umfang, automatik schaltet das automatische Merken an oder aus, whatsapp zeigt, ob die WhatsApp-Chats "
         "fürs Netz gelesen werden, und schaltet das mit an=true/false, aufnahmen dasselbe für die Tonaufnahmen (mit alle=true auch die älteren "
         "als 30 Tage). Keine "
         "Passwörter, Gesundheits- oder Bankdaten merken.",
         _obj({"aktion": {"type": "string", "enum": list(ACTIONS), "default": "suchen"},
               "name": {**_STR, "description": "Name des Eintrags; „ich“ für den Nutzer selbst"},
               "art": {"type": "string", "enum": list(store.CHOICES), "description": "Nur bei merken"},
               "angabe": {**_STR, "description": "Suchbegriff bzw. ein vollständiger Satz zum Merken oder Vergessen"},
               "mit": {**_STR, "description": "Zweiter Eintrag für verbinden"},
               "beziehung": {**_STR, "description": "Beziehung in ein bis drei Wörtern, z. B. Bruder, wohnt in"},
               "dauerhaft": {**_BOOL, "description": "Bei vergessen: auch künftig nicht wieder merken"},
               "alle": {**_BOOL, "description": "Bei aufnahmen: auch die älter als 30 Tage lesen"},
               "an": {**_BOOL, "description": "Bei automatik, whatsapp und aufnahmen: true = an, false = aus"}}, ["aktion"]),
         wissensnetz, "Gedächtnis"),
]
