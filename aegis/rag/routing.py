"""Datenbank-Routing: Welche Wissensdatenbanken passen zu dieser Chat-Nachricht?

Hat der Nutzer eine Datenbank über eine Person angelegt (Chats, Fotos, Notizen) und fragt danach nach einer anderen
Person, darf Ægis die beiden nicht vermischen. Deshalb wählt Ægis vor jeder Antwort die passenden Datenbanken aus:

- **Allgemeine Datenbanken** (Firmenwissen, Handbücher) stehen immer zur Verfügung.
- **Datenbanken über Personen** – mit eingetragenen Personen, verknüpften WhatsApp-Kontakten oder einem Namen, der
  zu einem Kontakt passt – kommen nur dazu, wenn es im Gespräch um diese Person geht.
- **Themen-Datenbanken** mit „nur bei passenden Stichwörtern“ kommen nur dazu, wenn ein Stichwort fällt.
- Nennt die Frage keine Person, bleibt die zuletzt besprochene im Blick („Was hat sie dazu gesagt?“).
- Wählt der Nutzer Datenbanken selbst aus (Knopf unter dem Eingabefeld), gilt seine Auswahl.

Das Erkennen ist bewusst ohne Sprachmodell gebaut: Es läuft vor jeder Antwort in Millisekunden, ist nachvollziehbar
(die Oberfläche zeigt „erkannt: Mama“) und funktioniert auch im Demo-Modus und auf dem Pi.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

SCOPES = ("auto", "immer", "passend")
SCOPE_LABELS = {"auto": "Automatisch", "immer": "Immer durchsuchen", "passend": "Nur wenn Person oder Stichwort vorkommt"}
MAX_TERMS = 30
MAX_TERM = 60

# Wörter, die allein keine Person bezeichnen (Teil von „Oma Hilde“ ja, „Oma“ allein nur, wenn der Kontakt so heißt)
_GENERIC = {
    "oma", "opa", "tante", "onkel", "herr", "frau", "familie", "gruppe", "chat", "papa", "mama", "mutter", "vater",
    "bruder", "schwester", "cousin", "cousine", "dr", "prof", "von", "van", "der", "die", "das", "und", "mit", "team",
    "kollege", "kollegin", "chef", "chefin", "schatz", "freund", "freundin", "privat", "arbeit", "neu", "alt",
}
_ALL_RE = re.compile(r"\b(?:in\s+)?(?:allen\s+(?:wissens)?datenbanken|gesamte[nms]?\s+wissen|ueberall\s+suchen|"
                     r"alle\s+(?:wissens)?datenbanken)\b")


def norm(text: str) -> str:
    """Kleinschreibung, Umlaute ausgeschrieben, Akzente weg – „Müller“, „Mueller“ und „MÜLLER“ sind gleich."""
    text = (text or "").casefold()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", norm(text))


def clean_terms(values: Any) -> list[str]:
    """Personen- oder Stichwortliste aufräumen: Text oder Liste, ohne Doppelte, begrenzt."""
    if isinstance(values, str):
        values = re.split(r"[,;\n]", values)
    out: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        term = re.sub(r"\s+", " ", str(value)).strip(" .,;:")[:MAX_TERM]
        key = " ".join(tokens(term))
        if term and key and key not in seen:
            seen.add(key)
            out.append(term)
        if len(out) >= MAX_TERMS:
            break
    return out


def load_terms(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def _token_hit(word: str, name_token: str) -> bool:
    """„Mamas“, „Hildes“, „Lukas'“ zählen als Erwähnung von Mama, Hilde, Lukas."""
    return word == name_token or word == name_token + "s"


def _find_phrase(words: list[str], phrase: list[str], prefix: bool = False) -> bool:
    if not phrase:
        return False
    n = len(phrase)
    for i in range(len(words) - n + 1):
        ok = True
        for j, part in enumerate(phrase):
            word = words[i + j]
            last = j == n - 1
            if last and prefix and len(part) >= 5 and word.startswith(part):
                continue
            if not (_token_hit(word, part) if last else word == part):
                ok = False
                break
        if ok:
            return True
    return False


@dataclass
class Entity:
    """Etwas, das im Text erwähnt werden kann und auf Datenbanken zeigt: eine Person, ein Stichwort, ein DB-Name."""
    key: str
    label: str
    kind: str  # person | thema | name
    phrases: list[list[str]] = field(default_factory=list)
    kb_ids: set[str] = field(default_factory=set)
    contact_id: str | None = None

    def add_phrase(self, text: str) -> None:
        phrase = tokens(text)
        if phrase and phrase not in self.phrases:
            self.phrases.append(phrase)

    def match(self, words: list[str]) -> int:
        """0 = nicht erwähnt, 1 = über einen einzelnen Namensteil, 2 = vollständig."""
        best = 0
        for phrase in self.phrases:
            if _find_phrase(words, phrase, prefix=self.kind == "thema"):
                return 2
            if self.kind == "person" and len(phrase) > 1:
                for part in phrase:
                    if len(part) >= 3 and part not in _GENERIC and any(_token_hit(w, part) for w in words):
                        best = 1
        return best


@dataclass
class Route:
    """Ergebnis: welche Datenbanken Ægis für diese Nachricht nutzt – und warum."""
    kb_ids: list[str]
    names: dict[str, str]
    manual: bool = False
    everything: bool = False
    sticky: bool = False
    focus: list[dict] = field(default_factory=list)       # Personen, um die es geht
    topics: list[dict] = field(default_factory=list)      # erkannte Stichwörter/Datenbanknamen
    used: list[dict] = field(default_factory=list)        # genutzte Datenbanken mit Grund
    excluded: list[dict] = field(default_factory=list)    # bewusst weggelassene Datenbanken mit Grund
    ambiguous: list[str] = field(default_factory=list)
    file_kb: str | None = None                            # hierhin legt Ægis erstellte Dokumente ab
    focus_contact_id: str | None = None                   # genau ein WhatsApp-Kontakt im Blick

    def as_meta(self) -> dict:
        return {
            "kb_ids": self.kb_ids, "manual": self.manual, "everything": self.everything, "sticky": self.sticky,
            "focus": self.focus, "topics": self.topics, "used": self.used, "excluded": self.excluded,
            "ambiguous": self.ambiguous,
            "file_kb": {"id": self.file_kb, "name": self.names.get(self.file_kb, "")} if self.file_kb else None,
        }

    def prompt(self, social: bool = False, files: bool = True) -> str:
        """Abschnitt für den Systemprompt. ``files``: der Hinweis zur Ablage erstellter Dateien (nur nötig, wenn das
        Modell create_file hat)."""
        lines = ["## Datenbank-Auswahl für diese Nachricht"]
        if self.manual:
            lines.append("Der Nutzer hat die Wissensdatenbanken selbst ausgewählt: "
                         + (", ".join(f"„{u['name']}“" for u in self.used) or "keine") + ".")
            return "\n".join(lines)
        if self.everything:
            lines.append("Der Nutzer möchte in allen Wissensdatenbanken suchen. Nenne bei jeder Aussage, aus welcher "
                         "Datenbank sie stammt, und vermische keine Personen.")
            return "\n".join(lines)
        if self.focus:
            names = ", ".join(f["name"] for f in self.focus)
            lines.append(f"Es geht um: {names}" + (" (aus dem bisherigen Gespräch)." if self.sticky else "."))
        if self.used:
            lines.append("Nutze nur diese Wissensdatenbanken: " + "; ".join(
                f"„{u['name']}“ ({u['why']})" for u in self.used) + ".")
        else:
            lines.append("Für diese Nachricht passt keine Wissensdatenbank – suche nicht im Firmenwissen.")
        if self.excluded:
            lines.append("Bewusst NICHT verwenden (gehören zu anderen Personen oder Themen): " + "; ".join(
                f"„{e['name']}“ ({e['why']})" for e in self.excluded) + ".")
            lines.append("Übertrage nichts aus diesen Datenbanken und nichts aus früheren Antworten über andere "
                         "Personen auf die Person, um die es jetzt geht. Fehlt etwas, sag das offen.")
        if self.ambiguous:
            lines.append("Mehrdeutig: " + ", ".join(self.ambiguous) + " – frag kurz nach, wer gemeint ist, wenn es "
                         "aus dem Zusammenhang nicht klar wird.")
        no_db = [f["name"] for f in self.focus if not f["kb_ids"]]
        if no_db and social:
            lines.append("Für " + ", ".join(no_db) + " gibt es keine eigene Wissensdatenbank – nutze dafür die "
                         "WhatsApp-Tools (whatsapp_contact, whatsapp_search mit contact).")
        if self.file_kb and files:
            lines.append(f"Dokumente, die du mit create_file erstellst, legt Ægis automatisch in der Datenbank "
                         f"„{self.names.get(self.file_kb, '')}“ ab (Ordner „Von Ægis“), damit der Nutzer sie "
                         "wiederfindet. Erwähne das in einem kurzen Satz.")
        return "\n".join(lines)


def _contacts(core, user: dict) -> list[dict]:
    from ..social import store as social_store

    if not social_store.allowed(core, user):
        return []
    rows = core.db.q("SELECT id, name, aliases FROM social_contacts WHERE user_id = ?", (user["id"],))
    for row in rows:
        row["aliases"] = load_terms(row["aliases"])
    return rows


def contact_links(core, user: dict) -> dict[str, set[str]]:
    """kb_id → verknüpfte Kontakte dieses Nutzers (Kontakte sind privat, jede Verknüpfung auch)."""
    links: dict[str, set[str]] = {}
    for row in core.db.q("SELECT kb_id, contact_id FROM kb_contacts WHERE user_id = ?", (user["id"],)):
        links.setdefault(row["kb_id"], set()).add(row["contact_id"])
    return links


def build(core, user: dict, kbs: list[dict]) -> tuple[list[Entity], dict[str, set[str]]]:
    """Alle erkennbaren Personen/Stichwörter und je Datenbank die zugehörigen Personen-Schlüssel."""
    contacts = _contacts(core, user)
    links = contact_links(core, user)
    people: dict[str, Entity] = {}
    by_phrase: dict[str, str] = {}
    entities: list[Entity] = []
    persons_of: dict[str, set[str]] = {kb["id"]: set() for kb in kbs}

    for c in contacts:
        entity = Entity(f"c:{c['id']}", c["name"], "person", contact_id=c["id"])
        for name in [c["name"], *c["aliases"]]:
            entity.add_phrase(name)
        people[entity.key] = entity
        for phrase in entity.phrases:
            by_phrase.setdefault(" ".join(phrase), entity.key)

    def person(name: str) -> Entity:
        key = " ".join(tokens(name))
        if key in by_phrase:
            return people[by_phrase[key]]
        entity = people.setdefault(f"p:{key}", Entity(f"p:{key}", name, "person"))
        entity.add_phrase(name)
        by_phrase[key] = entity.key
        return entity

    for kb in kbs:
        kb_id = kb["id"]
        for contact_id in links.get(kb_id, set()):
            if f"c:{contact_id}" in people:
                people[f"c:{contact_id}"].kb_ids.add(kb_id)
                persons_of[kb_id].add(f"c:{contact_id}")
        for name in load_terms(kb.get("persons")):
            entity = person(name)
            entity.kb_ids.add(kb_id)
            persons_of[kb_id].add(entity.key)
        # Heißt die Datenbank wie ein Kontakt („Mama“, „Lukas Becker“), gehört sie automatisch zu ihm
        if kb.get("scope", "auto") == "auto" and not persons_of[kb_id]:
            key = by_phrase.get(" ".join(tokens(kb["name"])))
            if key and key.startswith("c:"):
                people[key].kb_ids.add(kb_id)
                persons_of[kb_id].add(key)
        name_entity = Entity(f"n:{kb_id}", kb["name"], "name", kb_ids={kb_id})
        name_entity.add_phrase(kb["name"])
        entities.append(name_entity)
        for word in load_terms(kb.get("keywords")):
            topic = Entity(f"t:{kb_id}:{' '.join(tokens(word))}", word, "thema", kb_ids={kb_id})
            topic.add_phrase(word)
            entities.append(topic)
    entities.extend(people.values())
    return entities, persons_of


def _scope(kb: dict, persons: set[str]) -> str:
    scope = kb.get("scope") or "auto"
    if scope == "auto":
        return "passend" if persons else "immer"
    return scope


def _detect(entities: list[Entity], words: list[str]) -> tuple[list[Entity], list[Entity], list[str]]:
    """Erwähnte Personen und Themen. Ein einzelner Namensteil zählt nur, wenn er eindeutig ist."""
    strong, weak = [], []
    for entity in entities:
        score = entity.match(words)
        if score == 2:
            strong.append(entity)
        elif score == 1:
            weak.append(entity)
    persons = [e for e in strong if e.kind == "person"]
    ambiguous: list[str] = []
    weak_persons = [e for e in weak if e.kind == "person" and e not in persons]
    if weak_persons:
        # „Lukas“ bei zwei Kontakten Lukas Becker und Lukas Schmidt: beide im Blick, Ægis fragt nach
        covered = {p for e in persons for phrase in e.phrases for p in phrase}
        extra = [e for e in weak_persons if not any(p in covered for phrase in e.phrases for p in phrase)]
        if len(extra) > 1:
            ambiguous = [e.label for e in extra]
        persons += extra
    topics = [e for e in strong if e.kind in ("thema", "name")]
    return persons, topics, ambiguous


def route(core, user: dict, text: str, conversation_id: str | None = None,
          kb_ids: list[str] | None = None, remember: bool = True) -> Route:
    """Wählt die Wissensdatenbanken für eine Nachricht. ``kb_ids``: Auswahl des Nutzers (hat Vorrang)."""
    kbs = core.kb.list_for(user)
    names = {kb["id"]: kb["name"] for kb in kbs}
    by_id = {kb["id"]: kb for kb in kbs}
    entities, persons_of = build(core, user, kbs)
    people = {e.key: e for e in entities if e.kind == "person"}
    words = tokens(text)
    persons, topics, ambiguous = _detect(entities, words)
    person_kbs = {k for p in persons for k in p.kb_ids}
    topics = [t for t in topics if not (t.kind == "name" and t.kb_ids <= person_kbs)]  # „Mama“ nicht doppelt

    conv = core.db.one("SELECT social_contact_id, kb_focus FROM conversations WHERE id = ?",
                       (conversation_id,)) if conversation_id else None
    sticky = False
    found_now = bool(persons or topics)
    if not persons and conv:
        # Keine Person genannt („Und was wünscht sie sich?“): die zuletzt besprochene bleibt im Blick
        saved = _load_focus(conv.get("kb_focus"))
        persons = [people[k] for k in saved.get("persons", []) if k in people]
        if not persons and conv.get("social_contact_id") and f"c:{conv['social_contact_id']}" in people:
            persons = [people[f"c:{conv['social_contact_id']}"]]  # Gespräch „Über Mama“
        if not topics:
            topics = [e for e in entities if e.key in set(saved.get("topics", []))]
        sticky = bool(persons or (topics and not found_now))
    if conv is not None and remember and found_now:
        core.db.x("UPDATE conversations SET kb_focus = ? WHERE id = ?",
                  (json.dumps({"persons": [p.key for p in persons], "topics": [t.key for t in topics]}),
                   conversation_id))

    focus = [{"name": p.label, "contact_id": p.contact_id, "kb_ids": sorted(k for k in p.kb_ids if k in names),
              "kb_names": [names[k] for k in sorted(p.kb_ids) if k in names]} for p in persons]
    topic_out = [{"name": t.label, "kb_id": next(iter(t.kb_ids)), "kind": t.kind} for t in topics]
    result = Route(kb_ids=[], names=names, sticky=sticky, focus=focus, topics=topic_out, ambiguous=ambiguous)
    contact_ids = [p.contact_id for p in persons if p.contact_id]
    result.focus_contact_id = contact_ids[0] if len(contact_ids) == 1 else None

    if kb_ids:
        chosen = [k for k in kb_ids if k in names]
        result.manual = True
        result.kb_ids = chosen
        result.used = [{"id": k, "name": names[k], "why": "von dir ausgewählt"} for k in chosen]
        result.excluded = [{"id": k, "name": names[k], "why": "nicht ausgewählt"} for k in names if k not in chosen]
        result.file_kb = _file_target(core, user, by_id, chosen if len(chosen) == 1 else [])
        return result
    if _ALL_RE.search(" ".join(words)):
        result.everything = True
        result.kb_ids = list(names)
        result.used = [{"id": k, "name": names[k], "why": "alle Datenbanken gewünscht"} for k in names]
        return result

    focus_kbs: dict[str, str] = {}
    for p in persons:
        for kb_id in sorted(p.kb_ids):
            if kb_id in names:
                focus_kbs.setdefault(kb_id, f"gehört zu {p.label}")
    for t in topics:
        for kb_id in t.kb_ids:
            focus_kbs.setdefault(kb_id, f"Name „{t.label}“ erwähnt" if t.kind == "name" else f"Stichwort „{t.label}“")

    used: list[dict] = []
    excluded: list[dict] = []
    for kb in kbs:
        kb_id = kb["id"]
        owners = [people[k].label for k in persons_of.get(kb_id, set()) if k in people]
        if kb_id in focus_kbs:
            used.append({"id": kb_id, "name": kb["name"], "why": focus_kbs[kb_id], "focus": True})
        elif _scope(kb, persons_of.get(kb_id, set())) == "immer":
            used.append({"id": kb_id, "name": kb["name"], "why": "allgemeine Datenbank", "focus": False})
        elif owners:
            excluded.append({"id": kb_id, "name": kb["name"], "why": f"gehört zu {', '.join(sorted(owners))}"})
        else:
            excluded.append({"id": kb_id, "name": kb["name"], "why": "nur bei passenden Stichwörtern"})
    result.used, result.excluded = used, excluded
    result.kb_ids = [u["id"] for u in used]
    focused = [u["id"] for u in used if u["focus"]]
    result.file_kb = _file_target(core, user, by_id, focused)
    return result


def _file_target(core, user: dict, by_id: dict[str, dict], candidates: list[str]) -> str | None:
    """Genau eine passende Datenbank, die Ablage erlaubt – sonst legt Ægis nichts automatisch ab."""
    allowed = [k for k in candidates if k in by_id and can_file(user, by_id[k])]
    return allowed[0] if len(allowed) == 1 else None


def can_file(user: dict, kb: dict) -> bool:
    """Darf Ægis im Auftrag dieses Nutzers Dokumente in diese Datenbank legen?"""
    if not kb.get("auto_file", 1):
        return False
    return user.get("role") == "admin" or user.get("role") in kb.get("roles", [])


def _load_focus(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# --- Kontakte an Datenbanken knüpfen ------------------------------------------------------------
class LinkError(Exception):
    pass


def linked_contacts(core, user: dict, kb_id: str) -> list[dict]:
    """Die eigenen WhatsApp-Kontakte des Nutzers, die an diese Datenbank geknüpft sind."""
    return core.db.q("SELECT c.id, c.name FROM kb_contacts k JOIN social_contacts c ON c.id = k.contact_id "
                     "WHERE k.kb_id = ? AND k.user_id = ? ORDER BY c.name COLLATE NOCASE", (kb_id, user["id"]))


def set_contacts(core, user: dict, kb_id: str, contact_ids: list[str]) -> list[dict]:
    """Ersetzt die Kontakt-Verknüpfungen des Nutzers für eine Datenbank. Nur eigene Kontakte."""
    from ..db import now

    own = {r["id"] for r in core.db.q("SELECT id FROM social_contacts WHERE user_id = ?", (user["id"],))}
    wanted = list(dict.fromkeys(c for c in contact_ids if c))
    unknown = [c for c in wanted if c not in own]
    if unknown:
        raise LinkError("Kontakt nicht gefunden.")
    with core.db.tx():
        current = {r["contact_id"] for r in core.db.q(
            "SELECT contact_id FROM kb_contacts WHERE kb_id = ? AND user_id = ?", (kb_id, user["id"]))}
        for contact_id in current - set(wanted):
            core.db.x("DELETE FROM kb_contacts WHERE id = ?", (f"{kb_id}:{contact_id}",))
        for contact_id in wanted:
            if contact_id not in current:
                core.db.x("INSERT OR IGNORE INTO kb_contacts(id, kb_id, contact_id, user_id, created_at) "
                          "VALUES(?,?,?,?,?)", (f"{kb_id}:{contact_id}", kb_id, contact_id, user["id"], now()))
    return linked_contacts(core, user, kb_id)


def link_contact(core, user: dict, kb_id: str, contact_id: str, linked: bool = True) -> list[dict]:
    current = [c["id"] for c in linked_contacts(core, user, kb_id)]
    wanted = [c for c in current if c != contact_id] + ([contact_id] if linked else [])
    return set_contacts(core, user, kb_id, wanted)


def contact_kbs(core, user: dict, contact_id: str) -> list[dict]:
    """Für die Kontaktseite: alle Datenbanken des Nutzers, ob verknüpft und ob sie automatisch passt (Name)."""
    row = core.db.one("SELECT name, aliases FROM social_contacts WHERE id = ? AND user_id = ?", (contact_id, user["id"]))
    if not row:
        raise LinkError("Kontakt nicht gefunden.")
    linked = {r["kb_id"] for r in core.db.q("SELECT kb_id FROM kb_contacts WHERE contact_id = ? AND user_id = ?",
                                             (contact_id, user["id"]))}
    names = {" ".join(tokens(n)) for n in [row["name"], *load_terms(row["aliases"])]}
    out = []
    for kb in core.kb.list_for(user):
        persons = {" ".join(tokens(p)) for p in kb["persons"]}
        automatic = kb["scope"] == "auto" and not persons and " ".join(tokens(kb["name"])) in names
        out.append({"id": kb["id"], "name": kb["name"], "documents": kb["documents"], "linked": kb["id"] in linked,
                    "by_name": automatic or bool(persons & names)})
    return out
