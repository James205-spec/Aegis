"""Steckbrief eines Unternehmens aus Wikidata (offene Daten unter CC0, offizielle MediaWiki-API).

Wikidata ergänzt die Register um Gründung, Hauptsitz, Branche, Website, Konzernzugehörigkeit (Mutter, Eigentümer,
Töchter), Leitung und – falls gepflegt – Mitarbeiterzahl und Umsatz. Es werden nur Organisationen ausgewertet;
Einträge zu Personen (Q5) werden verworfen. Die Angaben sind gemeinschaftlich gepflegt und deshalb als Hinweis zu
verstehen, nicht als amtliche Auskunft.
"""
from __future__ import annotations

from . import names
from .net import OsintHttp
from .report import Report

API = "https://www.wikidata.org/w/api.php"
MIN_MATCH = 0.8
# Eigenschaften, an denen man eine Organisation erkennt
ORG_PROPS = ("P946", "P1278", "P159", "P452", "P1128", "P2139", "P749", "P169", "P1454", "P355", "P127", "P414")
ITEM_PROPS = {"P159": "hq", "P17": "country", "P452": "industry", "P169": "ceo", "P749": "parent", "P127": "owner",
              "P355": "subsidiaries", "P112": "founders", "P1454": "legal_form", "P414": "exchange"}
CURRENCIES = {"Q4916": "EUR", "Q4917": "USD", "Q25224": "GBP", "Q25344": "CHF", "Q8146": "JPY", "Q39099": "CNY"}


def _value(snak: dict):
    value = (snak.get("datavalue") or {}).get("value")
    if isinstance(value, dict):
        if "id" in value:
            return value["id"]
        if "time" in value:
            return value["time"]
        if "amount" in value:
            return value
        if "text" in value:
            return value["text"]
    return value


def _year(claim: dict) -> str:
    for snak in (claim.get("qualifiers") or {}).get("P585", []):
        time = _value(snak)
        if isinstance(time, str):
            return time.lstrip("+")[:4]
    return ""


def _claims(entity: dict, prop: str) -> list[dict]:
    claims = [c for c in (entity.get("claims") or {}).get(prop, []) if c.get("rank") != "deprecated"]
    preferred = [c for c in claims if c.get("rank") == "preferred"]
    return preferred or claims


def _first(entity: dict, prop: str):
    for claim in _claims(entity, prop):
        value = _value(claim.get("mainsnak") or {})
        if value not in (None, ""):
            return value
    return None


def _all(entity: dict, prop: str, limit: int = 10) -> list:
    out = []
    for claim in _claims(entity, prop):
        if (claim.get("qualifiers") or {}).get("P582"):  # beendete Beziehung (Enddatum) überspringen
            continue
        value = _value(claim.get("mainsnak") or {})
        if value and value not in out:
            out.append(value)
    return out[:limit]


def _latest_quantity(entity: dict, prop: str) -> dict | None:
    best = None
    for claim in (entity.get("claims") or {}).get(prop, []):
        value = _value(claim.get("mainsnak") or {})
        if not isinstance(value, dict) or "amount" not in value:
            continue
        year = _year(claim)
        candidate = {"value": float(value["amount"]), "year": year,
                     "currency": CURRENCIES.get(str(value.get("unit", "")).rsplit("/", 1)[-1], "")}
        if best is None or candidate["year"] > best["year"] or claim.get("rank") == "preferred":
            best = candidate
    return best


def _label(entity: dict) -> str:
    labels = entity.get("labels") or {}
    return (labels.get("de") or labels.get("en") or next(iter(labels.values()), {})).get("value", "")


def _is_org(entity: dict) -> bool:
    if "Q5" in _all(entity, "P31", 20):
        return False
    return any(prop in (entity.get("claims") or {}) for prop in ORG_PROPS)


def pick(entities: dict, order: list[str], name: str) -> dict | None:
    best, best_score = None, 0.0
    for rank, qid in enumerate(order):
        entity = entities.get(qid) or {}
        if not entity or not _is_org(entity):
            continue
        aliases = [a.get("value", "") for lang in ("de", "en") for a in (entity.get("aliases") or {}).get(lang, [])]
        score = max([names.match(name, label) for label in [_label(entity), *aliases] if label] or [0])
        score -= rank * 0.005  # bei Gleichstand gewinnt der bessere Suchtreffer
        if score > best_score:
            best, best_score = entity, score
    return best if best_score >= MIN_MATCH else None


def _date(value) -> str:
    if not isinstance(value, str):
        return ""
    text = value.lstrip("+")
    year, month, day = text[:4], text[5:7], text[8:10]
    if month in ("", "00"):
        return year
    return f"{day}.{month}.{year}" if day not in ("", "00") else f"{month}/{year}"


# Kennungen von Firmenprofilen in sozialen Netzwerken (nur Organisationen – Personeneinträge lädt Ægis nicht)
SOCIAL_PROPS = {"P4264": "linkedin", "P2013": "facebook", "P2003": "instagram", "P2002": "x", "P2397": "youtube",
                "P7085": "tiktok", "P2037": "github", "P6619": "xing", "P4033": "mastodon"}


def parse(entity: dict, labels: dict[str, str]) -> dict:
    qid = entity["id"]
    sitelinks = entity.get("sitelinks") or {}
    wiki = (sitelinks.get("dewiki") or sitelinks.get("enwiki") or {}).get("url", "")
    items = {key: [labels.get(q, "") for q in _all(entity, prop) if labels.get(q)] for prop, key in ITEM_PROPS.items()}
    description = entity.get("descriptions") or {}
    return {
        "id": qid, "name": _label(entity), "url": f"https://www.wikidata.org/wiki/{qid}", "wikipedia": wiki,
        "description": (description.get("de") or description.get("en") or {}).get("value", "")[:200],
        "inception": _date(_first(entity, "P571")), "website": str(_first(entity, "P856") or "")[:200],
        "isin": str(_first(entity, "P946") or ""), "lei": str(_first(entity, "P1278") or ""),
        "employees": _latest_quantity(entity, "P1128"), "revenue": _latest_quantity(entity, "P2139"),
        "hq": (items["hq"] or [""])[0], "country": (items["country"] or [""])[0],
        "industry": items["industry"][:4], "ceo": items["ceo"][:2], "parent": items["parent"][:3],
        "owner": items["owner"][:4], "subsidiaries": items["subsidiaries"][:10], "founders": items["founders"][:3],
        "legal_form": (items["legal_form"] or [""])[0], "exchange": items["exchange"][:3],
        "social": {platform: str(_first(entity, prop))[:120] for prop, platform in SOCIAL_PROPS.items()
                   if _first(entity, prop)},
    }


async def fetch(http: OsintHttp, name: str) -> dict | None:
    found = await http.json("wikidata", API, {"action": "wbsearchentities", "search": name[:200], "language": "de",
                                              "uselang": "de", "type": "item", "limit": "7", "format": "json"})
    order = [hit["id"] for hit in (found or {}).get("search", []) if str(hit.get("id", "")).startswith("Q")]
    if not order:
        return None
    data = await http.json("wikidata", API, {"action": "wbgetentities", "ids": "|".join(order),
                                             "props": "labels|aliases|descriptions|claims|sitelinks/urls",
                                             "languages": "de|en", "sitefilter": "dewiki|enwiki", "format": "json"})
    entity = pick((data or {}).get("entities") or {}, order, name)
    if not entity:
        return None
    refs = []
    for prop in ITEM_PROPS:
        refs += [q for q in _all(entity, prop) if isinstance(q, str) and q.startswith("Q") and q not in refs]
    labels: dict[str, str] = {}
    if refs:
        named = await http.json("wikidata", API, {"action": "wbgetentities", "ids": "|".join(refs[:50]),
                                                  "props": "labels", "languages": "de|en", "format": "json"})
        labels = {qid: _label(e) for qid, e in ((named or {}).get("entities") or {}).items()}
    return parse(entity, labels)


def _number(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def _money(item: dict) -> str:
    value, unit = item["value"], item.get("currency") or ""
    text = f"{value / 1e9:.1f} Mrd.".replace(".", ",", 1) if value >= 1e9 else \
        f"{value / 1e6:.1f} Mio.".replace(".", ",", 1) if value >= 1e6 else _number(value)
    return f"{text} {unit}".strip()


def plausible(data: dict, expected: dict) -> bool:
    """Passt der Wikidata-Eintrag zur Firma aus dem Handelsregister? Verglichen wird, was beide kennen: LEI, Website,
    Sitz und Gründungsjahr. Nur wenn nichts davon übereinstimmt, aber etwas widerspricht, wird er verworfen."""
    from .consistency import _same_city, site

    checks = []
    if data.get("lei") and expected.get("lei"):
        checks.append(data["lei"].upper() == expected["lei"].upper())
    if site(data.get("website") or "") and site(expected.get("website") or ""):
        checks.append(site(data["website"]) == site(expected["website"]))
    if data.get("hq") and expected.get("city"):
        checks.append(_same_city(data["hq"], expected["city"]))
    return not checks or any(checks)


def evaluate(data: dict, report: Report, register: dict | None = None) -> None:
    report.sections["wikidata"] = {"found": True, **data}
    cite = report.cite("wikidata", f"Wikidata: {data['name']} ({data['id']})", data["url"])
    labels = {f["label"] for f in report.facts}
    if data["inception"] and "Gegründet" not in labels:
        report.fact("Gegründet", data["inception"], cite)
    if data["hq"] and "Sitz" not in labels:
        report.fact("Hauptsitz (Wikidata)", ", ".join(v for v in (data["hq"], data["country"]) if v), cite)
    if data["industry"] and "Branche" not in labels:
        report.fact("Branche", ", ".join(data["industry"][:2]), cite)
    if data["employees"] and "Mitarbeiter" not in labels:
        year = f" ({data['employees']['year']})" if data["employees"]["year"] else ""
        report.fact("Mitarbeiter", _number(data["employees"]["value"]) + year, cite)
    root = report.root or report.node(f"wd:{data['id']}", data["name"], "company", "Wikidata")
    for parent in data["parent"] + [o for o in data["owner"] if o not in data["parent"]]:
        node = report.node_for(parent) or report.node(f"wd:{parent.lower()}", parent, "company", "laut Wikidata")
        report.edge(node, root, "Mutter/Eigentümer (Wikidata)")
    for child in data["subsidiaries"][:8]:
        node = report.node_for(child) or report.node(f"wd:{child.lower()}", child, "company", "Tochter laut Wikidata")
        report.edge(root, node, "Tochter (Wikidata)")
    for person in data["ceo"]:
        node = report.node_for(person) or report.node(f"person:{person.lower()}", person, "person", "Leitung")
        report.edge(node, root, "leitet (Wikidata)")
    details = [data["description"]] if data["description"] else []
    if data["parent"] or data["owner"]:
        owners = ", ".join(dict.fromkeys(data["parent"] + data["owner"]))
        details.append(f"gehört zu {owners}")
    if data["subsidiaries"]:
        details.append(f"{len(data['subsidiaries'])} Tochtergesellschaften verzeichnet")
    if data["revenue"]:
        revenue, year = _money(data["revenue"]), data["revenue"]["year"]
        details.append(f"Umsatz {revenue} ({year})" if year else f"Umsatz {revenue}")
    report.add("info", "Unternehmen", f"Wikidata-Eintrag {data['name']}",
               ("; ".join(details) or "Eintrag ohne weitere Angaben") + ". Gemeinschaftlich gepflegt – als Hinweis "
               "verstehen und wichtige Angaben im Register prüfen.", cite=cite)
    if register and data["lei"] and register.get("lei") and data["lei"] != register["lei"]:
        report.add("niedrig", "Unternehmen", "LEI bei Wikidata weicht vom Register ab",
                   f"Wikidata nennt {data['lei']}, das LEI-Register {register['lei']} – vermutlich ein anderer "
                   "Rechtsträger desselben Konzerns.", "Rechtsträger anhand von Sitz und Registernummer prüfen.", cite)


async def investigate(http: OsintHttp, name: str, report: Report, register: dict | None = None,
                      expected: dict | None = None) -> dict | None:
    """``register``: LEI-Datensatz · ``expected``: Auszug aus dem Handelsregister zur Plausibilitätsprüfung."""
    data = await fetch(http, name)
    if not data:
        report.sections["wikidata"] = {"found": False}
        return None
    if expected and not plausible(data, expected):
        report.sections["wikidata"] = {"found": False, "discarded": data["name"], "url": data["url"]}
        report.add("info", "Abgleich", "Gleichnamiger Wikidata-Eintrag nicht übernommen",
                   f"„{data['name']}“ ({data['hq'] or 'Sitz unbekannt'}) passt weder nach Sitz noch nach LEI oder "
                   f"Website zur geprüften Firma in {expected.get('city') or '?'} – vermutlich eine andere Firma "
                   "gleichen Namens.", cite=report.cite("wikidata", f"Wikidata: {data['name']} ({data['id']})",
                                                        data["url"]))
        return None
    evaluate(data, report, register)
    return data
