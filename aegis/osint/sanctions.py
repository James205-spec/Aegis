"""Sanktionslisten: amtliche Listen laden (EU, UN, OFAC) und Namen lokal abgleichen.

Die Listen werden als Ganzes heruntergeladen und verschlüsselt in der Hauptdatenbank abgelegt. Beim
Abgleich verlässt kein Name das Haus. Treffer sind Hinweise, die ein Mensch prüfen muss (Geburtsdatum,
Staatsangehörigkeit, Anschrift) – Ægis entscheidet nicht über Geschäftsbeziehungen.
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from ..core import Core
from ..db import now
from . import names
from .net import OsintHttp, SourceError
from .sources import SANCTION_SOURCES, SOURCES_BY_ID

LISTS = {
    "sanctions_eu": {"label": "EU", "urls": ["https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/"
                                             "content?token=dG9rZW4tMjAxNw"],
                     "info": "https://data.europa.eu/data/datasets/consolidated-list-of-persons-groups-and-entities-"
                             "subject-to-eu-financial-sanctions"},
    "sanctions_un": {"label": "UN", "urls": ["https://scsanctions.un.org/resources/xml/en/consolidated.xml"],
                     "info": "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list"},
    "sanctions_ofac": {"label": "OFAC", "urls": ["https://www.treasury.gov/ofac/downloads/sdn.csv",
                                                 "https://www.treasury.gov/ofac/downloads/alt.csv"],
                       "info": "https://sanctionssearch.ofac.treas.gov/"},
}
KIND_LABEL = {"person": "Person", "organisation": "Organisation", "schiff": "Schiff", "flugzeug": "Luftfahrzeug"}


@dataclass
class Entry:
    list: str
    ref: str
    kind: str
    name: str
    aliases: list[str]
    programme: str = ""
    countries: str = ""
    birth: str = ""
    listed_on: str = ""
    url: str = ""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local(child.tag) == name]


def _text(element: ET.Element | None, name: str) -> str:
    if element is None:
        return ""
    for child in element:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


# --- Parser -------------------------------------------------------------------------
def parse_eu(data: bytes) -> list[Entry]:
    """Konsolidierte EU-Liste im XML-Format 1.1 (Elemente sanctionEntity/nameAlias/…)."""
    out = []
    for _, element in ET.iterparse(io.BytesIO(data), events=("end",)):
        if _local(element.tag) != "sanctionEntity":
            continue
        aliases = []
        for alias in _children(element, "nameAlias"):
            whole = alias.get("wholeName") or " ".join(p for p in (alias.get("firstName"), alias.get("middleName"),
                                                                   alias.get("lastName")) if p)
            if whole and whole.strip() and whole.strip() not in aliases:
                aliases.append(whole.strip())
        if not aliases:
            element.clear()
            continue
        subject = next((c.get("code", "") for c in _children(element, "subjectType")), "")
        regulation = next(iter(_children(element, "regulation")), None)
        countries = sorted({c.get("countryDescription") or c.get("countryIso2Code") or ""
                            for c in _children(element, "citizenship")} - {""})
        births = sorted({b.get("year") or (b.get("birthdate") or "")[:4] for b in _children(element, "birthdate")} - {""})
        out.append(Entry("sanctions_eu", element.get("euReferenceNumber") or element.get("logicalId") or "",
                         "person" if subject == "person" else "organisation", aliases[0], aliases[1:30],
                         (regulation.get("programme") if regulation is not None else "") or "",
                         ", ".join(countries), ", ".join(births),
                         (regulation.get("publicationDate") if regulation is not None else "") or "",
                         LISTS["sanctions_eu"]["info"]))
        element.clear()
    return out


def parse_un(data: bytes) -> list[Entry]:
    root = ET.fromstring(data)
    out = []
    for group, kind in (("INDIVIDUALS", "person"), ("ENTITIES", "organisation")):
        for container in root.iter():
            if _local(container.tag) != group:
                continue
            for item in container:
                name = " ".join(p for p in (_text(item, "FIRST_NAME"), _text(item, "SECOND_NAME"),
                                            _text(item, "THIRD_NAME"), _text(item, "FOURTH_NAME")) if p)
                if not name:
                    continue
                aliases = []
                for alias in item:
                    if _local(alias.tag) in ("INDIVIDUAL_ALIAS", "ENTITY_ALIAS"):
                        value = _text(alias, "ALIAS_NAME")
                        if value and value not in aliases and value != name:
                            aliases.append(value)
                countries = [(_text(n, "VALUE")) for n in item if _local(n.tag) == "NATIONALITY"]
                births = sorted({(_text(b, "YEAR") or _text(b, "DATE")[:4]) for b in item
                                 if _local(b.tag) == "INDIVIDUAL_DATE_OF_BIRTH"} - {""})
                out.append(Entry("sanctions_un", _text(item, "REFERENCE_NUMBER") or _text(item, "DATAID"), kind, name,
                                 aliases[:30], _text(item, "UN_LIST_TYPE"), ", ".join(c for c in countries if c),
                                 ", ".join(births), _text(item, "LISTED_ON"), LISTS["sanctions_un"]["info"]))
    return out


def _null(value: str) -> str:
    value = (value or "").strip()
    return "" if value in ("-0-", "-0- ") else value


def parse_ofac(sdn: bytes, alt: bytes | None = None) -> list[Entry]:
    """SDN.CSV (ohne Kopfzeile: ent_num, SDN_Name, SDN_Type, Program, …, Remarks) und ALT.CSV (Aliasnamen)."""
    aliases: dict[str, list[str]] = {}
    if alt:
        for row in csv.reader(io.StringIO(alt.decode("utf-8", "replace"))):
            if len(row) >= 4 and row[0].strip().isdigit() and _null(row[3]):
                aliases.setdefault(row[0].strip(), []).append(_null(row[3]))
    out = []
    for row in csv.reader(io.StringIO(sdn.decode("utf-8", "replace"))):
        if len(row) < 12 or not row[0].strip().isdigit():
            continue
        ent, name, kind, program, remarks = row[0].strip(), _null(row[1]), _null(row[2]).lower(), _null(row[3]), _null(row[11])
        births = sorted(set(re.findall(r"DOB (?:\d{1,2} )?(?:[A-Za-z]{3} )?(\d{4})", remarks)))
        nationality = re.findall(r"(?:nationality|Citizen) ([A-Z][a-zA-Z ]+?)[;.]", remarks)
        out.append(Entry("sanctions_ofac", ent, {"individual": "person", "vessel": "schiff", "aircraft": "flugzeug"}.get(
            kind, "organisation"), name, aliases.get(ent, [])[:30], program, ", ".join(dict.fromkeys(nationality)),
            ", ".join(births), "", f"https://sanctionssearch.ofac.treas.gov/Details.aspx?id={ent}"))
    return out


# --- Speichern und laden ---------------------------------------------------------------
def store(core: Core, list_id: str, entries: list[Entry], source_date: str = "") -> int:
    with core.db.tx():
        core.db.x("DELETE FROM sanction_entries WHERE list = ?", (list_id,))
        core.db.many(
            "INSERT INTO sanction_entries(list, ref, kind, name, aliases, programme, countries, birth, listed_on, url) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            [(e.list, e.ref, e.kind, e.name, json.dumps(e.aliases, ensure_ascii=False), e.programme, e.countries,
              e.birth, e.listed_on, e.url) for e in entries])
        core.db.x("INSERT INTO sanction_lists(list, entries, fetched_at, source_date, error) VALUES(?,?,?,?,'') "
                  "ON CONFLICT(list) DO UPDATE SET entries = excluded.entries, fetched_at = excluded.fetched_at, "
                  "source_date = excluded.source_date, error = ''", (list_id, len(entries), now(), source_date))
    core.__dict__.pop("_sanction_index", None)
    return len(entries)


def status(core: Core) -> list[dict]:
    rows = {r["list"]: r for r in core.db.q("SELECT * FROM sanction_lists")}
    out = []
    for list_id in SANCTION_SOURCES:
        row = rows.get(list_id) or {}
        out.append({"id": list_id, "name": SOURCES_BY_ID[list_id].name, "label": LISTS[list_id]["label"],
                    "entries": row.get("entries") or 0, "fetched_at": row.get("fetched_at"),
                    "error": row.get("error") or "", "info": LISTS[list_id]["info"]})
    return out


async def refresh(core: Core, lists: list[str] | None = None, user_id: int | None = None) -> list[dict]:
    """Lädt die Listen neu. Eine fehlgeschlagene Liste behält ihren bisherigen Stand."""
    disabled = core_disabled(core)
    results = []
    async with OsintHttp(core.http_transport, disabled) as http:
        for list_id in lists or list(SANCTION_SOURCES):
            if list_id in disabled:
                results.append({"id": list_id, "ok": False, "message": "Quelle ist abgeschaltet."})
                continue
            try:
                bodies = []
                for url in LISTS[list_id]["urls"]:
                    response = await http.get(list_id, url, timeout=180, max_redirects=3)
                    bodies.append(response.content)
                if list_id == "sanctions_eu":
                    entries = parse_eu(bodies[0])
                elif list_id == "sanctions_un":
                    entries = parse_un(bodies[0])
                else:
                    entries = parse_ofac(bodies[0], bodies[1] if len(bodies) > 1 else None)
                if not entries:
                    raise SourceError("Die Liste enthielt keine Einträge – Format geändert?")
                count = store(core, list_id, entries)
                results.append({"id": list_id, "ok": True, "entries": count})
            except (SourceError, ET.ParseError, UnicodeError) as exc:
                message = str(exc) if isinstance(exc, SourceError) else "Die Liste ließ sich nicht lesen."
                core.db.x("INSERT INTO sanction_lists(list, entries, fetched_at, source_date, error) "
                          "VALUES(?, 0, NULL, '', ?) ON CONFLICT(list) DO UPDATE SET error = excluded.error",
                          (list_id, message))
                results.append({"id": list_id, "ok": False, "message": message})
        log_requests(core, None, user_id, http.log())
    return results


def core_disabled(core: Core) -> set[str]:
    try:
        return set(json.loads(core.get("osint_disabled_sources") or "[]"))
    except ValueError:
        return set()


def log_requests(core: Core, case_id: str | None, user_id: int | None, requests: list[dict]) -> None:
    core.db.many("INSERT INTO osint_requests(case_id, user_id, ts, source, url, status, ms, error, cached) "
                 "VALUES(?,?,?,?,?,?,?,?,?)",
                 [(case_id, user_id, r["ts"], r["source"], r["url"][:600], r["status"], r["ms"], r["error"],
                   int(r["cached"])) for r in requests])


# --- Abgleich --------------------------------------------------------------------------
def _index(core: Core) -> dict:
    marker = core.db.val("SELECT group_concat(list || ':' || COALESCE(fetched_at, 0)) FROM sanction_lists") or ""
    cached = core.__dict__.get("_sanction_index")
    if cached and cached["marker"] == marker:
        return cached
    entries, prefixes = [], {}
    disabled = core_disabled(core)
    for row in core.db.q("SELECT * FROM sanction_entries"):
        if row["list"] in disabled:
            continue
        all_names = [row["name"], *json.loads(row["aliases"] or "[]")]
        position = len(entries)
        entries.append({**row, "names": all_names})
        for name in all_names:
            for token in names.tokens(name):
                if len(token) >= 3:
                    prefixes.setdefault(token[:3], set()).add(position)
    index = {"marker": marker, "entries": entries, "prefixes": prefixes, "disabled": disabled}
    core.__dict__["_sanction_index"] = index
    return index


def loaded(core: Core) -> int:
    disabled = core_disabled(core)
    return sum(r["entries"] or 0 for r in core.db.q("SELECT list, entries FROM sanction_lists") if r["list"] not in disabled)


def screen(core: Core, name: str, kind: str | None = None, birth_year: str | None = None,
           country: str | None = None, threshold: float | None = None, limit: int = 10) -> list[dict]:
    """Gleicht einen Namen mit allen geladenen Listen ab. Liefert mögliche Treffer, beste zuerst."""
    threshold = threshold if threshold is not None else max(0.7, min(core.get_int("osint_match_threshold", 88), 100)) / 100
    index = _index(core)
    query_tokens = [t for t in names.tokens(name) if len(t) >= 3]
    candidates: set[int] = set()
    for token in query_tokens:
        candidates |= index["prefixes"].get(token[:3], set())
    hits = []
    for position in candidates:
        entry = index["entries"][position]
        if kind in ("person", "organisation") and entry["kind"] != kind and not (
                kind == "organisation" and entry["kind"] in ("schiff", "flugzeug")):
            continue
        best, matched = 0.0, ""
        for candidate in entry["names"]:
            score = names.match(name, candidate)
            if score > best:
                best, matched = score, candidate
        if best < threshold:
            continue
        notes = []
        if birth_year and entry["birth"]:
            if str(birth_year) in entry["birth"]:
                notes.append("Geburtsjahr stimmt überein")
            else:
                best -= 0.08
                notes.append(f"Geburtsjahr weicht ab (Liste: {entry['birth']})")
        if country and entry["countries"]:
            if country.lower() in entry["countries"].lower():
                notes.append("Land stimmt überein")
        if best < threshold:
            continue
        hits.append({"list": entry["list"], "list_label": LISTS[entry["list"]]["label"],
                     "list_name": SOURCES_BY_ID[entry["list"]].name, "ref": entry["ref"], "name": entry["name"],
                     "matched": matched, "score": round(best, 3),
                     "strength": "stark" if best >= 0.95 else "möglich", "kind": entry["kind"],
                     "kind_label": KIND_LABEL.get(entry["kind"], entry["kind"]), "programme": entry["programme"],
                     "countries": entry["countries"], "birth": entry["birth"], "listed_on": entry["listed_on"],
                     "url": entry["url"], "notes": notes})
    hits.sort(key=lambda h: -h["score"])
    return hits[:limit]


async def refresh_if_stale(core: Core, max_age: float = 86400) -> None:
    """Hält einmal geladene Listen aktuell (täglich). Nie geladene Listen lädt nur ein Administrator."""
    stale = [r["list"] for r in core.db.q("SELECT list, fetched_at FROM sanction_lists WHERE entries > 0")
             if (r["fetched_at"] or 0) < now() - max_age and r["list"] not in core_disabled(core)]
    if stale:
        await refresh(core, stale)
