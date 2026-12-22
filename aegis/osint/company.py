"""Firmenprüfung: Rechtsträger im LEI-Register (GLEIF) mit Konzernbeziehungen, USt-IdNr. über VIES."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import quote, urlencode

from . import names
from .domain import InvalidTarget
from .net import OsintHttp, SourceError
from .report import Report, german_date

GLEIF = "https://api.gleif.org/api/v1"
VIES = "https://ec.europa.eu/taxation_customs/vies/rest-api/ms"
LEI = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")
VAT = re.compile(r"^([A-Z]{2})([0-9A-Z+*.]{2,12})$")
EU_VAT_COUNTRIES = {"AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "ES", "FI", "FR", "HR", "HU", "IE", "IT",
                    "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK", "XI"}
LEI_STATUS = {"ISSUED": "gültig", "LAPSED": "nicht verlängert", "RETIRED": "stillgelegt", "ANNULLED": "annulliert",
              "MERGED": "verschmolzen", "DUPLICATE": "Dublette", "PENDING_TRANSFER": "Übertragung läuft",
              "PENDING_ARCHIVAL": "wird archiviert"}


def lei_valid(value: str) -> bool:
    """Prüfziffer nach ISO 17442 (Modulo 97 wie bei der IBAN)."""
    value = value.strip().upper()
    if not LEI.match(value):
        return False
    digits = "".join(str(int(ch, 36)) for ch in value)
    return int(digits) % 97 == 1


def normalize_vat(value: str) -> tuple[str, str]:
    text = re.sub(r"[\s.\-]", "", (value or "").upper())
    match = VAT.match(text)
    if not match:
        raise InvalidTarget("Die USt-IdNr. bitte mit Länderkennung angeben, z. B. DE123456789.")
    country, number = match.groups()
    country = "EL" if country == "GR" else country
    if country not in EU_VAT_COUNTRIES:
        raise InvalidTarget(f"{country} ist kein EU-Mitgliedstaat – VIES prüft nur EU-Nummern.")
    return country, number


def _address(block: dict | None) -> str:
    if not block:
        return ""
    lines = [l for l in block.get("addressLines") or [] if l]
    city = " ".join(p for p in (block.get("postalCode"), block.get("city")) if p)
    return ", ".join(p for p in (*lines, city, block.get("country")) if p)


def parse_lei(item: dict) -> dict:
    attributes = item.get("attributes") or {}
    entity = attributes.get("entity") or {}
    registration = attributes.get("registration") or {}
    legal_form = entity.get("legalForm") or {}
    registered_at = entity.get("registeredAt") or {}
    return {
        "lei": attributes.get("lei") or item.get("id", ""),
        "name": (entity.get("legalName") or {}).get("name", ""),
        "other_names": [n.get("name", "") for n in entity.get("otherNames") or [] if n.get("name")][:6],
        "address": _address(entity.get("legalAddress")),
        "headquarters": _address(entity.get("headquartersAddress")),
        "country": (entity.get("legalAddress") or {}).get("country", ""),
        "city": (entity.get("legalAddress") or {}).get("city", ""),
        "jurisdiction": entity.get("jurisdiction", ""),
        "legal_form": legal_form.get("other") or legal_form.get("id") or "",
        "register_id": registered_at.get("id") or registered_at.get("other") or "",
        "register_number": entity.get("registeredAs") or "",
        "status": entity.get("status", ""),
        "created": entity.get("creationDate", ""),
        "lei_status": registration.get("status", ""),
        "lei_status_label": LEI_STATUS.get(registration.get("status", ""), registration.get("status", "")),
        "initial_registration": registration.get("initialRegistrationDate", ""),
        "last_update": registration.get("lastUpdateDate", ""),
        "next_renewal": registration.get("nextRenewalDate", ""),
        "corroboration": registration.get("corroborationLevel", ""),
        "bic": attributes.get("bic") or [],
    }


async def gleif_search(http: OsintHttp, name: str, country: str = "") -> tuple[list[dict], str]:
    params = {"filter[fulltext]": name, "page[size]": 10}
    if country:
        params["filter[entity.legalAddress.country]"] = country.upper()
    url = f"{GLEIF}/lei-records?{urlencode(params)}"
    data = await http.json("gleif", url, headers={"Accept": "application/vnd.api+json"})
    records = [parse_lei(item) for item in (data or {}).get("data") or []]
    for record in records:
        record["match"] = max([names.match(name, record["name"]), *(names.match(name, n) for n in record["other_names"])])
    records.sort(key=lambda r: (-r["match"], r["status"] != "ACTIVE"))
    return records, url


async def gleif_record(http: OsintHttp, lei: str) -> tuple[dict | None, str]:
    url = f"{GLEIF}/lei-records/{lei}"
    data = await http.json("gleif", url, headers={"Accept": "application/vnd.api+json"}, ok=(200, 404))
    item = (data or {}).get("data") if isinstance(data, dict) else None
    return (parse_lei(item) if isinstance(item, dict) else None), url


async def gleif_relation(http: OsintHttp, lei: str, relation: str) -> list[dict]:
    """direct-parent, ultimate-parent oder direct-children. 404 heißt: keine Beziehung gemeldet."""
    url = f"{GLEIF}/lei-records/{lei}/{relation}" + ("?page%5Bsize%5D=10" if relation == "direct-children" else "")
    data = await http.json("gleif", url, headers={"Accept": "application/vnd.api+json"}, ok=(200, 404))
    if not isinstance(data, dict) or not data.get("data"):
        return []
    items = data["data"] if isinstance(data["data"], list) else [data["data"]]
    out = [parse_lei(i) for i in items if isinstance(i, dict) and i.get("type") == "lei-records"]
    if relation == "direct-children":
        total = ((data.get("meta") or {}).get("pagination") or {}).get("total")
        for item in out:
            item["children_total"] = total
    return out


async def vies_check(http: OsintHttp, vat_id: str, report: Report, company_name: str = "") -> None:
    country, number = normalize_vat(vat_id)
    url = f"{VIES}/{country}/vat/{quote(number)}"
    data = await http.json("vies", url, timeout=30)
    if not isinstance(data, dict):
        raise SourceError("VIES hat eine unerwartete Antwort geliefert.")
    cite = report.cite("vies", f"VIES-Prüfung {country}{number}", url)
    error = str(data.get("userError", ""))
    valid = bool(data.get("isValid"))
    name = (data.get("name") or "").strip()
    address = (data.get("address") or "").strip()
    report.sections["vat"] = {"vat_id": f"{country}{number}", "valid": valid, "status": error,
                              "name": "" if name == "---" else name, "address": "" if address == "---" else address,
                              "checked_at": data.get("requestDate", "")}
    if error and error not in ("VALID", "INVALID"):
        report.error("vies", f"Der Mitgliedstaat hat nicht geantwortet ({error}). Später erneut prüfen.")
        return
    report.fact("USt-IdNr.", f"{country}{number} – {'gültig' if valid else 'ungültig'}", cite)
    if not valid:
        report.add("hoch", "Steuern", "USt-IdNr. ist ungültig",
                   f"VIES meldet {country}{number} als nicht gültig.",
                   "Ohne gültige USt-IdNr. sind steuerfreie innergemeinschaftliche Lieferungen und der Vorsteuerabzug "
                   "gefährdet. Nummer beim Geschäftspartner erfragen; für eine qualifizierte Bestätigung das "
                   "Bundeszentralamt für Steuern nutzen.", cite)
        return
    report.add("ok", "Steuern", "USt-IdNr. ist gültig", f"{country}{number} laut VIES gültig.", cite=cite)
    if company_name and report.sections["vat"]["name"]:
        score = names.match(company_name, report.sections["vat"]["name"])
        if score < 0.75:
            report.add("mittel", "Steuern", "Name zur USt-IdNr. weicht ab",
                       f"VIES nennt „{report.sections['vat']['name']}“, geprüft wurde „{company_name}“.",
                       "Klären, ob die Nummer wirklich zu diesem Unternehmen gehört.", cite)


def same_entity(record: dict, expected: dict) -> bool:
    """Gehört der LEI-Datensatz zur Firma aus dem Handelsregister? Maßgeblich ist die Registernummer."""
    theirs = re.sub(r"\D", "", record.get("register_number") or "").lstrip("0")
    ours = re.sub(r"\D", "", expected.get("register_number") or "").lstrip("0")
    if theirs and ours:
        return theirs == ours
    city = names.key(expected.get("city") or "")
    return record["match"] >= 0.9 and (not city or not record.get("city") or names.key(record["city"]) == city
                                       or city.split()[0] in names.key(record["city"]))


async def investigate(http: OsintHttp, name: str, report: Report, country: str = "", lei: str = "",
                      progress=None, expected: dict | None = None) -> dict | None:
    """Sucht den Rechtsträger und seine Konzernbeziehungen. Liefert den gefundenen Datensatz.
    ``expected``: der Registerauszug – dann zählt ein Namenstreffer nur, wenn Registernummer bzw. Sitz passen."""
    alternatives: list[dict] = []
    if lei:
        record, url = await gleif_record(http, lei.upper())
    else:
        found, url = await gleif_search(http, name, country)
        if expected:
            record = next((r for r in found if r["match"] >= 0.72 and same_entity(r, expected)), None)
        else:
            record = found[0] if found and found[0]["match"] >= 0.8 else None
        alternatives = [r for r in found if r is not record][:5]
    search_cite = report.cite("gleif", f"GLEIF-Suche „{lei or name}“", url)
    if progress:
        progress("gleif")
    if alternatives:
        report.sections["alternatives"] = [{"lei": r["lei"], "name": r["name"], "address": r["address"],
                                            "status": r["status"], "match": r["match"]} for r in alternatives]
    if record is None:
        report.add("info", "Register", "Kein Eintrag im LEI-Register",
                   "Viele kleinere Unternehmen haben keine LEI – das allein ist kein Warnsignal. Eine LEI brauchen vor "
                   "allem Firmen, die mit Wertpapieren handeln."
                   + (" Ähnlich benannte Einträge mit anderer Registernummer wurden nicht übernommen."
                      if expected and alternatives else ""),
                   "" if expected else "Handelsregister manuell prüfen (Links unten).", search_cite)
        return None
    cite = report.cite("gleif", f"LEI-Datensatz {record['name']} ({record['lei']})",
                       f"https://search.gleif.org/#/record/{record['lei']}")
    report.sections["company"] = record
    report.fact("LEI", record["lei"], cite)
    if not expected:  # mit Registerauszug stehen Name, Sitz und Nummer schon aus erster Hand im Bericht
        report.fact("Rechtsträger", record["name"], cite)
        report.fact("Sitz", record["address"], cite)
        if record["register_number"]:
            report.fact("Register", f"{record['register_number']} ({record['register_id']})".replace(" ()", ""), cite)
        if record["created"]:
            report.fact("Gegründet (laut LEI)", german_date(record["created"]), cite)
    root = report.root or report.node(f"lei:{record['lei']}", record["name"], "company", record["address"])

    if record["status"] and record["status"] != "ACTIVE":
        report.add("hoch", "Register", "Rechtsträger ist laut LEI-Register nicht mehr aktiv",
                   f"Status: {record['status']}. Das Unternehmen wurde möglicherweise aufgelöst oder verschmolzen.",
                   "Aktuellen Handelsregisterauszug anfordern.", cite)
    lei_status = record["lei_status"]
    if lei_status in ("RETIRED", "ANNULLED", "DUPLICATE"):
        report.add("mittel", "Register", f"LEI ist {record['lei_status_label']}",
                   "Der Datensatz wird nicht mehr gepflegt.", cite=cite)
    elif lei_status == "LAPSED":
        report.add("niedrig", "Register", "LEI wurde nicht verlängert",
                   f"Letzte Aktualisierung {german_date(record['last_update'])}. Die Stammdaten können veraltet sein.",
                   cite=cite)
    elif lei_status == "ISSUED":
        report.add("ok", "Register", "Eintrag im LEI-Register ist gültig und aktuell",
                   f"{record['name']}, {record['address']}. Nächste Verlängerung {german_date(record['next_renewal'])}.",
                   cite=cite)
    if record["corroboration"] and record["corroboration"] != "FULLY_CORROBORATED":
        report.add("info", "Register", "Stammdaten nicht vollständig bestätigt",
                   f"Bestätigungsgrad laut GLEIF: {record['corroboration']}.", cite=cite)

    parents, ultimate, children = await asyncio.gather(
        gleif_relation(http, record["lei"], "direct-parent"),
        gleif_relation(http, record["lei"], "ultimate-parent"),
        gleif_relation(http, record["lei"], "direct-children"), return_exceptions=True)
    relations = {"parent": None, "ultimate_parent": None, "children": [], "children_total": 0}
    for label, value, key, edge in (("Muttergesellschaft", parents, "parent", "Mutter von"),
                                    ("Konzernspitze", ultimate, "ultimate_parent", "Konzernspitze von")):
        if isinstance(value, list) and value:
            parent = value[0]
            relations[key] = {"lei": parent["lei"], "name": parent["name"], "country": parent["country"],
                              "address": parent["address"]}
            # Steht die Mutter schon als Gesellschafter aus dem Handelsregister im Graphen, kein zweiter Knoten
            node = report.node_for(parent["name"]) or report.node(f"lei:{parent['lei']}", parent["name"], "company",
                                                                  parent["address"])
            report.edge(node, root, edge)
            report.fact(label, f"{parent['name']} ({parent['country']})",
                        report.cite("gleif", f"{label}: {parent['name']}", f"https://search.gleif.org/#/record/{parent['lei']}"))
    if isinstance(children, list) and children:
        relations["children"] = [{"lei": c["lei"], "name": c["name"], "country": c["country"]} for c in children]
        relations["children_total"] = children[0].get("children_total") or len(children)
        for child in children[:6]:
            report.edge(root, report.node(f"lei:{child['lei']}", child["name"], "company", child["address"]),
                        "Mutter von")
    report.sections["relations"] = relations
    foreign = [r for r in (relations["parent"], relations["ultimate_parent"]) if r and r["country"]
               and record["country"] and r["country"] != record["country"]]
    if foreign:
        report.add("info", "Register", "Konzernmutter sitzt im Ausland",
                   ", ".join(f"{r['name']} ({r['country']})" for r in foreign),
                   "Bei Lieferketten- und Sanktionsprüfungen die Konzernmutter mitprüfen – Ægis hat sie in den "
                   "Sanktionsabgleich einbezogen.")
    return record
