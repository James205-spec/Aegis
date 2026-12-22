"""Öffentliche Aufträge aus TED (Tenders Electronic Daily, Supplement zum Amtsblatt der EU).

Abgefragt wird die offene Such-API von TED (ohne Schlüssel). Gesucht wird nach der USt-IdNr. (eindeutig) und nach
dem Firmennamen als Bieter bzw. Zuschlagsempfänger oder als Auftraggeber.

Gegen Verwechslungen: Ein Treffer über den Namen zählt nur, wenn auch der Ort oder die Postleitzahl des Bieters zum
Firmensitz passt – oder die USt-IdNr. übereinstimmt. Alle anderen Treffer stehen als „nicht zugeordnet“ im Bericht
und fließen in keine Regel ein.

Regeln: Zuschlag vor der Gründung, Zuschlag nach Insolvenz oder Löschung, Auftragsvolumen weit über dem Umsatz,
sehr junge Firma mit großem Auftrag, abweichende Anschrift in den Bekanntmachungen.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from . import names
from .net import OsintHttp
from .report import Report

API = "https://api.ted.europa.eu/v3/notices/search"
NOTICE_URL = "https://ted.europa.eu/de/notice/-/detail/{}"
FIELDS = ["publication-number", "notice-title", "publication-date", "notice-type", "buyer-name", "buyer-country",
          "buyer-city", "organisation-name-tenderer", "organisation-city-tenderer", "organisation-post-code-tenderer",
          "organisation-identifier-tenderer", "organisation-country-tenderer", "total-value", "total-value-cur",
          "result-value-notice", "result-value-cur-notice", "classification-cpv"]
LANGS = ("deu", "eng", "fra")
AWARD_TYPES = ("can-standard", "can-social", "can-desg", "can-tran", "can-modif", "veat", "result", "award")
MAX_NOTICES = 50


def _text(value: Any) -> str:
    """TED liefert Felder als Text, Liste oder mehrsprachiges Objekt ({"deu": [...], "eng": [...]})."""
    if value is None:
        return ""
    if isinstance(value, dict):
        for lang in LANGS:
            if value.get(lang):
                return _text(value[lang])
        return _text(next(iter(value.values()), ""))
    if isinstance(value, list):
        return _text(value[0]) if value else ""
    return " ".join(str(value).split())


def _list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        for lang in LANGS:
            if value.get(lang):
                return _list(value[lang])
        return _list(next(iter(value.values()), []))
    if isinstance(value, list):
        out = []
        for item in value:
            out += _list(item) if isinstance(item, (list, dict)) else [" ".join(str(item).split())]
        return out
    return [" ".join(str(value).split())]


def _number(value: Any) -> float | None:
    raw = _text(value)
    try:
        return float(raw.replace(",", ".")) if raw else None
    except ValueError:
        return None


def _date(value: Any) -> str:
    match = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", _text(value))
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}" if match else ""


def query_for(name: str, vat_id: str = "") -> str:
    """Suchausdruck in der Experten-Syntax von TED."""
    core = " ".join(names.tokens(name)) or name
    core = core.replace('"', "")
    parts = [f'organisation-name-tenderer ~ "{core}"', f'buyer-name ~ "{core}"']
    if vat_id:
        parts.insert(0, f'organisation-identifier-tenderer = "{vat_id}"')
    return " OR ".join(parts)


def notice(item: dict, name: str, vat_id: str, city: str, postal_code: str) -> dict:
    """Ein Treffer – mit der Entscheidung, ob er sicher zur geprüften Firma gehört."""
    number = _text(item.get("publication-number"))
    tenderers = _list(item.get("organisation-name-tenderer"))
    cities = _list(item.get("organisation-city-tenderer"))
    postcodes = _list(item.get("organisation-post-code-tenderer"))
    ids = [re.sub(r"[\s.\-]", "", i).upper() for i in _list(item.get("organisation-identifier-tenderer"))]
    buyers = _list(item.get("buyer-name"))
    best, index = 0.0, -1
    for i, tenderer in enumerate(tenderers):
        score = names.match(name, tenderer)
        if score > best:
            best, index = score, i
    role, matched_by, where = "", "", {}
    vat = re.sub(r"[\s.\-]", "", vat_id or "").upper()

    def at(values: list[str]) -> str:
        return values[index] if 0 <= index < len(values) else (values[0] if len(values) == 1 else "")

    if vat and vat in ids:
        role, matched_by = "Bieter", "USt-IdNr."
        index = ids.index(vat) if index < 0 else index
        where = {"city": at(cities), "postal_code": at(postcodes)}
    elif best >= 0.86:
        role = "Bieter"
        where = {"city": at(cities), "postal_code": at(postcodes)}
        if postal_code and where["postal_code"] and where["postal_code"].replace(" ", "") == postal_code:
            matched_by = "Name und Postleitzahl"
        elif city and where["city"] and names.key(where["city"]).split(" ")[0] == names.key(city).split(" ")[0]:
            matched_by = "Name und Ort"
    if not role:
        buyer_score = max((names.match(name, b) for b in buyers), default=0)
        if buyer_score >= 0.86:
            role = "Auftraggeber"
            buyer_city = _text(item.get("buyer-city"))
            where = {"city": buyer_city}
            if city and buyer_city and names.key(buyer_city).split(" ")[0] == names.key(city).split(" ")[0]:
                matched_by = "Name und Ort"
    value = _number(item.get("result-value-notice")) or _number(item.get("total-value"))
    currency = _text(item.get("result-value-cur-notice")) or _text(item.get("total-value-cur")) or "EUR"
    kind = _text(item.get("notice-type")).lower()
    return {"number": number, "title": _text(item.get("notice-title"))[:220], "date": _date(item.get("publication-date")),
            "type": kind, "award": any(t in kind for t in AWARD_TYPES), "buyer": (buyers or [""])[0][:160],
            "buyer_country": _text(item.get("buyer-country")), "role": role, "matched_by": matched_by,
            "tenderer": tenderers[index][:160] if 0 <= index < len(tenderers) else "",
            "city": where.get("city", ""), "postal_code": where.get("postal_code", ""),
            "value": round(value) if value else None, "currency": currency[:3],
            "cpv": _list(item.get("classification-cpv"))[:3], "url": NOTICE_URL.format(number) if number else ""}


async def search(http: OsintHttp, name: str, vat_id: str = "") -> tuple[list[dict], int, str]:
    query = query_for(name, vat_id)
    body = {"query": query, "fields": FIELDS, "limit": MAX_NOTICES, "page": 1, "scope": "ALL",
            "paginationMode": "PAGE_NUMBER", "onlyLatestVersions": True}
    data = await http.post_json("ted", API, body, timeout=30)
    notices = (data or {}).get("notices") or []
    return [n for n in notices if isinstance(n, dict)], int((data or {}).get("totalNoticeCount") or len(notices)), query


def _money(value: float | None, currency: str = "EUR") -> str:
    if value is None:
        return "–"
    unit = "€" if currency == "EUR" else currency
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".replace(".", ",") + f" Mio. {unit}"
    return f"{value:,.0f}".replace(",", ".") + f" {unit}"


async def investigate(http: OsintHttp, report: Report, name: str, register: dict | None = None,
                      vat_id: str = "", city: str = "", postal_code: str = "") -> dict:
    reg = register or {}
    vat_id = vat_id or reg.get("vat_id", "")
    city = city or reg.get("city", "")
    postal_code = postal_code or reg.get("postal_code", "")
    raw, total, query = await search(http, name, vat_id)
    items = [notice(n, name, vat_id, city, postal_code) for n in raw]
    assigned = [i for i in items if i["role"] and i["matched_by"]]
    unassigned = [i for i in items if i["role"] and not i["matched_by"]]
    assigned.sort(key=lambda i: i["date"], reverse=True)
    cite = report.cite("ted", f"TED-Suche „{name}“", "https://ted.europa.eu/de/search/result?search-scope=ALL&"
                                                      f"FT={names.key(name).replace(' ', '+')}")
    awards = [i for i in assigned if i["role"] == "Bieter" and i["award"]]
    tenders_as_buyer = [i for i in assigned if i["role"] == "Auftraggeber"]
    section = {"found": bool(assigned), "total": total, "query": query, "items": assigned[:30],
               "unassigned": unassigned[:10], "unassigned_count": len(unassigned), "cite": cite,
               "awards": len(awards), "as_buyer": len(tenders_as_buyer),
               "award_value": sum(i["value"] or 0 for i in awards if i["currency"] == "EUR")}
    report.sections["tenders"] = section
    if awards:
        first = min(i["date"] for i in awards if i["date"]) if any(i["date"] for i in awards) else ""
        report.fact("Öffentliche Aufträge (EU)", f"{len(awards)} Zuschläge" + (f" seit {first[:4]}" if first else "")
                    + (f", zusammen {_money(section['award_value'])}" if section["award_value"] else ""), cite)
    evaluate(report, section, reg, cite)
    return section


def evaluate(report: Report, section: dict, reg: dict, cite: int, today: dt.date | None = None) -> None:
    today = today or dt.date.today()
    awards = [i for i in section["items"] if i["role"] == "Bieter" and i["award"]]
    founded = reg.get("incorporated") or ""
    if founded:
        early = [i for i in awards if i["date"] and i["date"] < founded]
        if early:
            report.add("hoch", "Ausschreibungen", "Zuschlag vor Gründung der Firma",
                       f"{len(early)} Zuschlag/Zuschläge datieren vor der Eintragung am {founded}: "
                       + "; ".join(f"{i['date']} – {i['title'][:80]}" for i in early[:3]),
                       "Klären, ob ein Vorgänger den Auftrag hatte (Umfirmierung, Mantelkauf) oder Unterlagen fehlerhaft sind.",
                       cite)
    ended = reg.get("terminated") or ""
    status = (reg.get("status") or "").lower()
    insolvency = [d for d in (x.get("opened") for x in reg.get("insolvencies") or []) if d]
    cutoff = min([d for d in [ended, *insolvency] if d], default="")
    if cutoff:
        late = [i for i in awards if i["date"] and i["date"] > cutoff]
        if late:
            report.add("hoch", "Ausschreibungen", "Zuschlag nach Insolvenz oder Löschung",
                       f"Nach dem {cutoff} ({status or 'Insolvenz'}) wurden noch {len(late)} Aufträge vergeben.",
                       "Mit dem Auftraggeber klären, wer den Auftrag ausführt.", cite)
    revenue_rows = [r for r in reg.get("financials") or [] if r.get("revenue")]
    if awards and revenue_rows:
        latest = max(revenue_rows, key=lambda r: r.get("year") or 0)
        recent = [i for i in awards if i["value"] and i["currency"] == "EUR" and i["date"] >= f"{today.year - 2}"]
        volume = sum(i["value"] for i in recent)
        if latest["revenue"] and volume > 3 * latest["revenue"]:
            report.add("mittel", "Ausschreibungen", "Auftragsvolumen weit über dem Umsatz",
                       f"Zuschläge seit {today.year - 2}: {_money(volume)} – der letzte bekannte Jahresumsatz "
                       f"({latest.get('year')}) liegt bei {_money(latest['revenue'])}.",
                       "Leistungsfähigkeit prüfen: Wer erbringt die Leistung (Nachunternehmer, Konzern)?", cite)
    if founded and awards:
        try:
            age_days = (today - dt.date.fromisoformat(founded)).days
        except ValueError:
            age_days = None
        big = [i for i in awards if i["value"] and i["value"] >= 500_000 and i["date"]
               and 0 <= (dt.date.fromisoformat(i["date"]) - dt.date.fromisoformat(founded)).days < 365]
        if big and age_days is not None:
            report.add("mittel", "Ausschreibungen", "Großauftrag im ersten Jahr nach Gründung",
                       "; ".join(f"{_money(i['value'])} am {i['date']} ({i['buyer'][:60]})" for i in big[:3]),
                       "Referenzen und Eignungsnachweise aus dem Vergabeverfahren erfragen.", cite)
    postal = reg.get("postal_code") or ""
    moved = [i for i in awards if i["matched_by"] == "USt-IdNr." and i["postal_code"] and postal
             and i["postal_code"].replace(" ", "") != postal]
    if moved:
        report.add("niedrig", "Ausschreibungen", "In Vergabebekanntmachungen abweichende Anschrift",
                   "; ".join(f"{i['date']}: {i['postal_code']} {i['city']}" for i in moved[:3])
                   + f" – laut Register {postal} {reg.get('city', '')}.", "Frühere Sitze oder Niederlassungen klären.", cite)
    if awards:
        report.add("ok", "Ausschreibungen", f"{len(awards)} öffentliche Aufträge in der EU erhalten",
                   "; ".join(f"{i['date']}: {i['buyer'][:60]} ({_money(i['value'], i['currency'])})" for i in awards[:3])
                   + ". Öffentliche Auftraggeber prüfen Eignung und Ausschlussgründe.", cite=cite)
    elif section["unassigned_count"]:
        report.add("info", "Ausschreibungen", "Ausschreibungen mit ähnlichem Namen, aber anderem Ort",
                   f"{section['unassigned_count']} Bekanntmachung(en) nennen einen ähnlichen Namen, Ort und "
                   "Postleitzahl passen aber nicht zum Sitz – bewusst nicht zugeordnet.",
                   "Bei Bedarf von Hand prüfen, ob eine Niederlassung gemeint ist.", cite)
