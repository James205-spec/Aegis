"""Nachgestellte OSINT-Quellen für Tests und Oberflächentest – nach den dokumentierten Antwortformaten.

Alle Namen, Domains, Adressen und Listeneinträge sind erfunden. Domains enden auf .example (RFC 2606),
IP-Adressen stammen aus den Dokumentationsbereichen (RFC 5737), die AS-Nummer aus RFC 5398.
"""
from __future__ import annotations

import datetime
import ipaddress
import json
import math
import random
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from . import osint_webfixtures as web


def lei(base: str) -> str:
    """Erzeugt eine LEI mit gültiger Prüfziffer (ISO 17442)."""
    digits = "".join(str(int(ch, 36)) for ch in base + "00")
    return f"{base}{98 - int(digits) % 97:02d}"


LEI_NORDLICHT = lei("529900NORDLICHT001")
LEI_POLARSTERN = lei("529900POLARSTERN01")
LEI_POLAR_HOLDING = lei("222100POLARHOLD001")
LEI_KALTWASSER = lei("984500KALTWASSER01")

# --- DNS (Google JSON-API) ------------------------------------------------------------------
TYPE_NO = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "PTR": 12, "MX": 15, "TXT": 16, "AAAA": 28, "CAA": 257}


def _txt(*values: str) -> list[str]:
    return [f'"{v}"' for v in values]


DNS: dict[tuple[str, str], list[str]] = {
    ("nordlicht.example", "A"): ["203.0.113.10"],
    ("nordlicht.example", "MX"): ["10 mx1.mailhost.example.", "20 mx2.mailhost.example."],
    ("nordlicht.example", "NS"): ["ns1.dnshost.example.", "ns2.dnshost.example."],
    ("nordlicht.example", "TXT"): _txt("v=spf1 include:_spf.mailhost.example ~all", "google-site-verification=xyz123"),
    ("nordlicht.example", "SOA"): ["ns1.dnshost.example. hostmaster.nordlicht.example. 2026110101 7200 3600 1209600 300"],
    ("_dmarc.nordlicht.example", "TXT"): _txt("v=DMARC1; p=none; rua=mailto:dmarc@nordlicht.example"),
    ("_spf.mailhost.example", "TXT"): _txt("v=spf1 ip4:198.51.100.0/24 include:spf2.mailhost.example -all"),
    ("spf2.mailhost.example", "TXT"): _txt("v=spf1 ip4:198.51.100.128/25 -all"),
    ("polarstern-logistik.example", "A"): ["198.51.100.40"],
    ("polarstern-logistik.example", "NS"): ["ns.cheapdns.example."],
    ("polarstern-logistik.example", "SOA"): ["ns.cheapdns.example. admin.cheapdns.example. 1 7200 3600 1209600 300"],
    ("polarstern-logistik.example", "MX"): ["10 mail.polarstern-logistik.example."],
    # Verwechselbare Domains
    ("nord1icht.example", "NS"): ["ns1.parkdns.example."],
    ("nord1icht.example", "A"): ["198.51.100.66"],
    ("nord1icht.example", "MX"): ["10 mx.bulkmail.example."],
    ("nordlicht-rechnung.example", "NS"): ["ns1.parkdns.example."],
    ("nordlicht-rechnung.example", "MX"): ["10 mx.bulkmail.example."],
    ("nordllcht.example", "NS"): ["ns1.parkdns.example."],
    ("nordllcht.example", "A"): ["198.51.100.67"],
    ("nordlichtt.example", "NS"): ["ns1.parkdns.example."],
    ("nordlichd.example", "NS"): ["ns1.dnshost.example.", "ns2.dnshost.example."],
    ("nordlichd.example", "A"): ["203.0.113.10"],
    # IP-Adresse
    ("10.113.0.203.in-addr.arpa", "PTR"): ["web1.nordhost.example."],
    ("10.113.0.203.origin.asn.cymru.com", "TXT"): _txt("64500 | 203.0.113.0/24 | DE | ripencc | 2009-05-04"),
    ("40.100.51.198.origin.asn.cymru.com", "TXT"): _txt("64501 | 198.51.100.0/24 | NL | ripencc | 2018-02-01"),
    ("AS64500.asn.cymru.com", "TXT"): _txt("64500 | DE | ripencc | 2009-05-04 | NORDHOST-AS Nordhost Rechenzentrum GmbH, DE"),
    ("AS64501.asn.cymru.com", "TXT"): _txt("64501 | NL | ripencc | 2018-02-01 | CHEAPVPS-AS CheapVPS B.V., NL"),
}
AUTHENTICATED = {"nordlicht.example": False}


def dns_answer(name: str, rtype: str) -> dict:
    name = name.rstrip(".").lower() if not name.startswith("AS") else name
    records = DNS.get((name, rtype))
    exists = records is not None or any(n == name for n, _ in DNS)
    if not exists:
        return {"Status": 3, "TC": False, "RD": True, "RA": True, "AD": False, "CD": False,
                "Question": [{"name": name + ".", "type": TYPE_NO[rtype]}]}
    return {"Status": 0, "TC": False, "RD": True, "RA": True, "AD": AUTHENTICATED.get(name, False), "CD": False,
            "Question": [{"name": name + ".", "type": TYPE_NO[rtype]}],
            "Answer": [{"name": name + ".", "type": TYPE_NO[rtype], "TTL": 300, "data": r} for r in records or []]}


# --- RDAP --------------------------------------------------------------------------------
BOOTSTRAP_DNS = {"version": "1.0", "publication": "2026-11-01T00:00:00Z",
                 "services": [[["example"], ["http://rdap.registry.example/", "https://rdap.registry.example/"]],
                              [["com", "net"], ["https://rdap.verisign.com/com/v1/"]]]}
BOOTSTRAP_V4 = {"version": "1.0", "services": [[["203.0.113.0/24", "198.51.100.0/24"], ["https://rdap.db.ripe.net/"]]]}


def _vcard(fn: str, kind: str = "org", email: str = "") -> list:
    props = [["version", {}, "text", "4.0"], ["fn", {}, "text", fn], ["kind", {}, "text", kind]]
    if email:
        props.append(["email", {}, "text", email])
    return ["vcard", props]


RDAP_DOMAINS = {
    "nordlicht.example": {
        "objectClassName": "domain", "ldhName": "nordlicht.example", "status": ["active"],
        "events": [{"eventAction": "registration", "eventDate": "2011-03-14T09:12:00Z"},
                   {"eventAction": "expiration", "eventDate": "2027-03-14T09:12:00Z"},
                   {"eventAction": "last changed", "eventDate": "2026-02-02T10:00:00Z"}],
        "nameservers": [{"objectClassName": "nameserver", "ldhName": "ns1.dnshost.example"},
                        {"objectClassName": "nameserver", "ldhName": "ns2.dnshost.example"}],
        "secureDNS": {"delegationSigned": False},
        "entities": [
            {"objectClassName": "entity", "roles": ["registrar"], "vcardArray": _vcard("Beispiel Registrar AG"),
             "publicIds": [{"type": "IANA Registrar ID", "identifier": "9999"}],
             "entities": [{"objectClassName": "entity", "roles": ["abuse"],
                           "vcardArray": _vcard("Abuse", "group", "abuse@registrar.example")}]},
            {"objectClassName": "entity", "roles": ["registrant"],
             "vcardArray": _vcard("REDACTED FOR PRIVACY", "individual", "max.privat@mail.example")},
        ],
    },
    "polarstern-logistik.example": {
        "objectClassName": "domain", "ldhName": "polarstern-logistik.example", "status": ["active"],
        "events": [{"eventAction": "registration", "eventDate": "2026-09-01T08:00:00Z"},
                   {"eventAction": "expiration", "eventDate": "2027-09-01T08:00:00Z"}],
        "entities": [{"objectClassName": "entity", "roles": ["registrar"], "vcardArray": _vcard("Billig-Domains Ltd")}],
    },
}
RDAP_IP = {
    "203.0.113.10": {
        "objectClassName": "ip network", "handle": "203.0.113.0 - 203.0.113.255", "name": "NORDHOST-HAM-1",
        "startAddress": "203.0.113.0", "endAddress": "203.0.113.255", "type": "ASSIGNED PA", "country": "DE",
        "cidr0_cidrs": [{"v4prefix": "203.0.113.0", "length": 24}],
        "events": [{"eventAction": "registration", "eventDate": "2009-05-04T10:00:00Z"}],
        "entities": [
            {"objectClassName": "entity", "roles": ["registrant"], "vcardArray": _vcard("Nordhost Rechenzentrum GmbH")},
            {"objectClassName": "entity", "roles": ["abuse"],
             "vcardArray": _vcard("Abuse-Team", "group", "abuse@nordhost.example")},
            {"objectClassName": "entity", "roles": ["technical"],
             "vcardArray": _vcard("Erika Technikerin", "individual", "erika@nordhost.example")},
        ],
    },
}

# --- Zertifikatstransparenz (crt.sh) -----------------------------------------------------------
CRT = {
    "nordlicht.example": [
        {"issuer_name": "C=US, O=Let's Encrypt, CN=R11", "common_name": "nordlicht.example",
         "name_value": "nordlicht.example\nwww.nordlicht.example", "not_before": "2026-09-20T00:00:00",
         "not_after": "2026-12-19T23:59:59"},
        {"issuer_name": "C=US, O=Let's Encrypt, CN=R10", "common_name": "shop.nordlicht.example",
         "name_value": "shop.nordlicht.example", "not_before": "2026-10-02T00:00:00", "not_after": "2026-12-31T23:59:59"},
        {"issuer_name": "C=GB, O=Sectigo Limited, CN=Sectigo RSA Domain Validation Secure Server CA",
         "common_name": "vpn.nordlicht.example", "name_value": "vpn.nordlicht.example\nremote.nordlicht.example",
         "not_before": "2026-03-01T00:00:00", "not_after": "2027-03-01T23:59:59"},
        {"issuer_name": "C=US, O=Let's Encrypt, CN=R11", "common_name": "jenkins-dev.nordlicht.example",
         "name_value": "jenkins-dev.nordlicht.example\nstaging.nordlicht.example",
         "not_before": "2026-08-10T00:00:00", "not_after": "2026-11-08T23:59:59"},
        {"issuer_name": "C=US, O=Let's Encrypt, CN=R3", "common_name": "mail.nordlicht.example",
         "name_value": "mail.nordlicht.example\nautodiscover.nordlicht.example",
         "not_before": "2019-01-05T00:00:00", "not_after": "2019-04-05T23:59:59"},
        {"issuer_name": "C=US, O=Let's Encrypt, CN=R11", "common_name": "*.intranet.nordlicht.example",
         "name_value": "*.intranet.nordlicht.example", "not_before": "2026-07-01T00:00:00",
         "not_after": "2026-09-29T23:59:59"},
    ],
    "polarstern-logistik.example": [
        {"issuer_name": "C=US, O=Let's Encrypt, CN=R11", "common_name": "polarstern-logistik.example",
         "name_value": "polarstern-logistik.example", "not_before": "2026-09-02T00:00:00",
         "not_after": "2026-12-01T23:59:59"},
    ],
}

# --- Website ---------------------------------------------------------------------------------
HOMEPAGE = ("<!doctype html><html lang=de><head><title>Nordlicht GmbH – Möbel aus dem Norden</title>"
            '<meta name="generator" content="WordPress 6.4.2"></head><body><h1>Nordlicht</h1></body></html>')


def website(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "nordlicht.example" and request.url.scheme == "http":
        return httpx.Response(301, headers={"Location": "https://nordlicht.example/"})
    if host == "nordlicht.example" and path == "/":
        return httpx.Response(200, html=HOMEPAGE, headers={
            "Server": "nginx/1.18.0", "Strict-Transport-Security": "max-age=31536000",
            "X-Content-Type-Options": "nosniff", "Set-Cookie": "PHPSESSID=abc; path=/; HttpOnly"})
    if host == "polarstern-logistik.example" and path == "/":
        if request.url.scheme == "http":
            return httpx.Response(200, html="<title>Polarstern Logistik</title>")
        return httpx.Response(200, html="<html><title>Polarstern Logistik – Ihr Partner im Hafen</title></html>",
                              headers={"Server": "Apache"})
    return httpx.Response(404, text="Not Found")


# --- Archiv ----------------------------------------------------------------------------------
def wayback(domain: str) -> list:
    if domain == "nordlicht.example":
        rows = [[f"{year}{month:02d}15120000", "200"] for year in range(2012, 2027) for month in (1, 4, 7, 10)
                if not (year == 2026 and month > 10)]
        return [["timestamp", "statuscode"], *rows]
    if domain == "polarstern-logistik.example":
        return [["timestamp", "statuscode"], ["20260915101010", "200"]]
    return []


# --- GLEIF -----------------------------------------------------------------------------------
def _lei_record(code: str, name: str, city: str, country: str, register: str = "", reg_id: str = "",
                status: str = "ACTIVE", lei_status: str = "ISSUED", created: str = "", other: list | None = None,
                street: str = "Hafenstraße 1", postal: str = "20457") -> dict:
    return {"type": "lei-records", "id": code, "attributes": {
        "lei": code,
        "entity": {"legalName": {"name": name, "language": "de"}, "otherNames": [{"name": n} for n in other or []],
                   "legalAddress": {"addressLines": [street], "city": city, "country": country,
                                    "postalCode": postal},
                   "headquartersAddress": {"addressLines": [street], "city": city, "country": country},
                   "registeredAt": {"id": reg_id or "RA000000"}, "registeredAs": register, "jurisdiction": country,
                   "legalForm": {"id": "2HBR"}, "status": status, "creationDate": created},
        "registration": {"initialRegistrationDate": "2018-03-01T00:00:00Z", "lastUpdateDate": "2026-03-01T00:00:00Z",
                         "status": lei_status, "nextRenewalDate": "2027-03-01T00:00:00Z",
                         "corroborationLevel": "FULLY_CORROBORATED"}}}


GLEIF_RECORDS = {
    LEI_NORDLICHT: _lei_record(LEI_NORDLICHT, "Nordlicht GmbH", "Kiel", "DE", "HRB 12345", "RA000239",
                               created="2010-06-01T00:00:00Z", street="Werftweg 12", postal="24103"),
    LEI_POLARSTERN: _lei_record(LEI_POLARSTERN, "Polarstern Logistik GmbH", "Hamburg", "DE", "HRB 98765", "RA000237",
                                created="2019-11-12T00:00:00Z"),
    LEI_POLAR_HOLDING: _lei_record(LEI_POLAR_HOLDING, "Polarstern Holding S.à r.l.", "Luxemburg", "LU", "B 123456",
                                   "RA000432"),
    LEI_KALTWASSER: _lei_record(LEI_KALTWASSER, "Kaltwasser Trading FZE", "Dubai", "AE", "", "RA000999",
                                lei_status="LAPSED"),
}
RELATIONS = {
    (LEI_POLARSTERN, "direct-parent"): LEI_POLAR_HOLDING,
    (LEI_POLARSTERN, "ultimate-parent"): LEI_KALTWASSER,
    (LEI_POLAR_HOLDING, "direct-children"): [LEI_POLARSTERN],
}


def gleif(request: httpx.Request) -> httpx.Response:
    path = request.url.path.removeprefix("/api/v1/lei-records")
    if path in ("", "/"):
        query = parse_qs(request.url.query.decode())
        text = (query.get("filter[fulltext]") or [""])[0].lower()
        hits = [r for r in GLEIF_RECORDS.values()
                if any(word in r["attributes"]["entity"]["legalName"]["name"].lower() for word in text.split()
                       if len(word) > 3 and word not in ("gmbh",))]
        return httpx.Response(200, json={"meta": {"pagination": {"total": len(hits)}}, "data": hits})
    parts = path.strip("/").split("/")
    if len(parts) == 1:
        record = GLEIF_RECORDS.get(parts[0])
        return httpx.Response(200, json={"data": record}) if record else httpx.Response(404, json={"errors": []})
    relation = RELATIONS.get((parts[0], parts[1]))
    if relation is None:
        return httpx.Response(404, json={"errors": [{"status": "404", "title": "Not Found"}]})
    if isinstance(relation, list):
        return httpx.Response(200, json={"meta": {"pagination": {"total": len(relation)}},
                                         "data": [GLEIF_RECORDS[r] for r in relation]})
    return httpx.Response(200, json={"data": GLEIF_RECORDS[relation]})


# --- VIES ------------------------------------------------------------------------------------
def vies(request: httpx.Request) -> httpx.Response:
    parts = request.url.path.split("/")
    number = parts[-1]
    valid = number in ("813456789", "811234567")
    return httpx.Response(200, json={"isValid": valid, "requestDate": "2026-11-11T08:00:00.000Z",
                                     "userError": "VALID" if valid else "INVALID", "name": "---", "address": "---",
                                     "vatNumber": number})


# --- GDELT -----------------------------------------------------------------------------------
ARTICLES = {
    "polarstern logistik": [
        {"url": "https://hafenblatt.example/2026/10/razzia-polarstern", "title":
            "Razzia bei Hamburger Logistikfirma Polarstern – Ermittlungen wegen Zollbetrug",
         "seendate": "20261021T081500Z", "domain": "hafenblatt.example", "language": "German", "sourcecountry": "Germany"},
        {"url": "https://logistik-heute.example/polarstern-neue-halle", "title":
            "Polarstern Logistik eröffnet neue Lagerhalle in Wilhelmsburg",
         "seendate": "20260912T101500Z", "domain": "logistik-heute.example", "language": "German",
         "sourcecountry": "Germany"},
        {"url": "https://shipping-news.example/polarstern-expands", "title": "Polarstern Logistik expands Baltic routes",
         "seendate": "20260802T060000Z", "domain": "shipping-news.example", "language": "English",
         "sourcecountry": "United Kingdom"},
    ],
    "nordlicht": [
        {"url": "https://moebelmarkt.example/nordlicht-award", "title": "Nordlicht gewinnt Designpreis für Eichenregal",
         "seendate": "20261005T120000Z", "domain": "moebelmarkt.example", "language": "German", "sourcecountry": "Germany"},
    ],
}


def gdelt(request: httpx.Request) -> httpx.Response:
    query = parse_qs(request.url.query.decode())
    text = unquote((query.get("query") or [""])[0]).lower()
    mode = (query.get("mode") or [""])[0]
    key = next((k for k in ARTICLES if k in text), None)
    if mode == "timelinevolraw":
        if not key:
            return httpx.Response(200, json={"timeline": []})
        data = [{"date": f"2026{m:02d}01T000000Z", "value": v} for m, v in
                zip(range(1, 12), (0, 1, 0, 2, 1, 1, 0, 3, 4, 9, 2) if "polarstern" in key else (1,) * 11)]
        return httpx.Response(200, json={"timeline": [{"series": "Article Count", "data": data}]})
    articles = ARTICLES.get(key, [])
    if "(" in text:  # Suche nach Negativmeldungen
        articles = [a for a in articles if any(w in a["title"].lower() for w in ("razzia", "betrug", "insolvenz"))]
    return httpx.Response(200, json={"articles": articles} if articles else {})


# --- OpenRegister (Handelsregister-API) --------------------------------------------------------------
OPENREGISTER_KEY = "test-or-key"
OPENREGISTER_EMPTY = "test-or-key-leer"  # Schlüssel ohne Guthaben → 402
ID_POLARSTERN = "DE-HRB-K1101-98765"
ID_POLARSTERN_SUED = "DE-HRB-D2601-55501"
ID_NORDLICHT = "DE-HRB-X1517-12345"
ID_NORDWIND_BREMEN = "DE-HRB-H1101-31001"
ID_NORDWIND_ROSTOCK = "DE-HRB-N1105-14002"
ID_AURUM = "DE-HRB-F1103-77120"


def ago(days: int) -> str:
    """Datum relativ zu heute – die Regeln zu „kürzlich“ sollen in jedem Jahr greifen."""
    return (datetime.date.today() - datetime.timedelta(days=days)).isoformat()


_POLAR = ((2020, 6_100_000, 210_000, 48, 520_000), (2021, 9_800_000, 480_000, 63, 1_000_000),
          (2022, 12_400_000, 520_000, 74, 1_420_000), (2023, 13_100_000, 150_000, 78, 1_390_000),
          (2024, 12_900_000, -310_000, 72, 460_000), (2025, 8_900_000, -640_000, 61, -180_000))
_NORD = ((2017, 3_400_000, 160_000, 22, 900_000), (2018, 3_900_000, 210_000, 25, 1_050_000),
         (2019, 4_600_000, 260_000, 29, 1_300_000), (2020, 4_200_000, 90_000, 28, 1_390_000),
         (2021, 5_300_000, 340_000, 33, 1_700_000), (2022, 6_200_000, 410_000, 38, 2_080_000),
         (2023, 6_900_000, 450_000, 41, 2_500_000), (2024, 7_800_000, 530_000, 45, 3_000_000),
         (2025, 8_600_000, 610_000, 49, 3_550_000))
_AURUM = ((2019, 410_000, 22_000, 4, 96_000), (2020, 380_000, 9_000, 4, 105_000), (2021, 290_000, -14_000, 3, 91_000),
          (2022, 120_000, -31_000, 1, 60_000))


def _indicators(rows: tuple, cash_share: float = 0.06) -> list[dict]:
    """Kennzahlen wie in der API: je Stichtag, Beträge in Euro-Cent."""
    out = []
    for year, revenue, earnings, staff, equity in rows:
        debt = revenue * 0.4
        out.append({"date": f"{year}-12-31", "report_id": f"r{year}", "revenue": revenue * 100,
                    "net_income": earnings * 100, "equity": equity * 100, "employees": staff,
                    "balance_sheet_total": round((max(equity, 0) + debt) * 100), "liabilities": round(debt * 100),
                    "cash": round(revenue * cash_share * 100)})
    return out


def _reports(rows: tuple, auditors: dict | None = None, late: dict | None = None) -> list[dict]:
    return [{"id": f"r{year}", "name": f"Jahresabschluss zum 31.12.{year}", "report_end_date": f"{year}-12-31",
             "published_at": (late or {}).get(year, f"{year + 1}-09-15"), "consolidated": False,
             "auditor": {"name": (auditors or {}).get(year, "")} if (auditors or {}).get(year) else None}
            for year, *_ in rows]


def _rep(name: str, since: str, until: str | None = None, role: str = "DIRECTOR", label: str = "Geschäftsführer",
         city: str = "", born: str = "", kind: str = "natural_person") -> dict:
    entry = {"id": re.sub(r"\W+", "-", name.lower()), "name": name, "type": kind, "role": role,
             "role_detail": {"label_de": label}, "start_date": since, "end_date": until}
    if kind == "natural_person":
        first, _, last = name.rpartition(" ")
        entry["natural_person"] = {"first_name": first, "last_name": last, "city": city, "date_of_birth": born}
    return entry


def _address(street: str, postal: str, city: str, since: str, extra: str = "") -> dict:
    return {"street": street, "postal_code": postal, "city": city, "country": "DE", "extra": extra, "start_date": since,
            "formatted_value": ", ".join(p for p in (extra, street, f"{postal} {city}") if p)}


def _company(company_id: str, name: str, court: str, number: str, address: dict, founded: str, purpose: str,
             capital: int = 25_000, legal_form: str = "gmbh", status: str = "active", **more) -> dict:
    record = {
        "id": company_id, "status": status, "legal_form": legal_form, "incorporated_at": founded, "terminated_at": None,
        "register": {"company_id": company_id, "register_type": "HRB", "register_number": number,
                     "register_court": court},
        "name": {"name": name, "legal_form": legal_form, "start_date": founded},
        "names": [{"name": name, "legal_form": legal_form, "start_date": founded}],
        "address": address, "addresses": [address],
        "purpose": {"purpose": purpose, "start_date": founded}, "purposes": [{"purpose": purpose, "start_date": founded}],
        "capital": {"amount": capital, "currency": "EUR", "start_date": founded},
        "capitals": [{"amount": capital, "currency": "EUR", "start_date": founded}],
        "representation": [], "indicators": [], "documents": [], "insolvencies": [], "lei": None,
        "contact": {"website_url": None, "vat_id": None}, "industry_codes": {"WZ2025": []},
    }
    record.update(more)
    return record


_AURUM_SEAT = _address("Gartenweg 3", "10117", "Berlin", ago(110), "c/o Büroservice Kranich")
OPENREGISTER: dict[str, dict] = {
    ID_POLARSTERN: {
        "company": _company(
            ID_POLARSTERN, "Polarstern Logistik GmbH", "Hamburg", "98765",
            _address("Hafenstraße 1", "20457", "Hamburg", "2019-11-12"), "2019-11-12",
            "Kühllogistik, Lagerhaltung und Umschlag von Lebensmitteln sowie alle damit verbundenen Geschäfte.",
            lei=LEI_POLARSTERN, indicators=_indicators(_POLAR, 0.004),
            contact={"website_url": "https://www.polarstern-logistik.example", "vat_id": "DE813456789"},
            industry_codes={"WZ2025": [{"code": "52.10", "label_de": "Lagerei", "primary": True}]},
            representation=[
                _rep("Jonas Brandt", ago(89), city="Hamburg", born="1980-02-11"),
                _rep("Viktor Eisenberg", "2025-05-15", city="Hamburg", born="1961-04-02"),
                _rep("Marta Lindqvist", "2019-11-12", ago(96), city="Lübeck", born="1975-09-30"),
                _rep("Paul Henning", "2021-03-01", role="PROKURA", label="Prokurist", city="Hamburg",
                     born="1988-06-06")],
            documents=[{"id": "d1", "type": "shareholder_list", "date": "2024-02-02"}]),
        "owners": {"owners": [{"id": "polarstern-holding", "name": "Polarstern Holding S.à r.l.", "type": "legal_person",
                               "percentage_share": 100, "nominal_share": 25_000, "start": "2019-11-12",
                               "legal_person": {"name": "Polarstern Holding S.à r.l.", "city": "Luxemburg",
                                                "country": "LU"}}]},
        "financials": {"indicators": _indicators(_POLAR, 0.004),
                       "reports": _reports(_POLAR, {2020: "Hanse Revision GmbH WPG", 2021: "Hanse Revision GmbH WPG",
                                                    2022: "Hanse Revision GmbH WPG", 2023: "Nordprüf AG WPG",
                                                    2024: "Elbe Audit GmbH WPG", 2025: "Elbe Audit GmbH WPG"},
                                           {2024: "2026-03-20", 2025: "2026-10-05"})},
    },
    ID_POLARSTERN_SUED: {
        "company": _company(
            ID_POLARSTERN_SUED, "Polarstern Logistik Süd GmbH", "München", "55501",
            _address("Isarkai 4", "80469", "München", "2015-04-20"), "2015-04-20",
            "Spedition und Lagerhaltung im süddeutschen Raum.",
            representation=[_rep("Theresa Aigner", "2015-04-20", city="München", born="1972-01-19")]),
        "owners": {"owners": [{"id": "theresa-aigner", "name": "Theresa Aigner", "type": "natural_person",
                               "percentage_share": 100, "nominal_share": 25_000, "start": "2015-04-20",
                               "natural_person": {"city": "München", "date_of_birth": "1972-01-19"}}]},
    },
    ID_NORDLICHT: {
        "company": _company(
            ID_NORDLICHT, "Nordlicht GmbH", "Kiel", "12345", _address("Werftweg 12", "24103", "Kiel", "2010-06-01"),
            "2010-06-01", "Entwurf, Herstellung und Vertrieb von Möbeln.", capital=50_000, lei=LEI_NORDLICHT,
            indicators=_indicators(_NORD),
            contact={"website_url": "https://nordlicht.example", "vat_id": "DE811234567"},
            industry_codes={"WZ2025": [{"code": "31.00", "label_de": "Herstellung von Möbeln", "primary": True}]},
            representation=[_rep("Ida Svensson", "2010-06-01", city="Kiel", born="1978-03-08")]),
        "owners": {"owners": [
            {"id": "ida-svensson", "name": "Ida Svensson", "type": "natural_person", "percentage_share": 60,
             "nominal_share": 30_000, "start": "2010-06-01",
             "natural_person": {"city": "Kiel", "date_of_birth": "1978-03-08"}},
            {"id": "henrik-svensson", "name": "Henrik Svensson", "type": "natural_person", "percentage_share": 40,
             "nominal_share": 20_000, "start": "2010-06-01",
             "natural_person": {"city": "Kiel", "date_of_birth": "1976-11-21"}}]},
        "financials": {"indicators": _indicators(_NORD),
                       "reports": _reports(_NORD, {year: "Förde Treuhand GmbH WPG" for year, *_ in _NORD})},
    },
    ID_NORDWIND_BREMEN: {
        "company": _company(
            ID_NORDWIND_BREMEN, "Nordwind Handels GmbH", "Bremen", "31001",
            _address("Überseetor 20", "28217", "Bremen", "2012-02-14"), "2012-02-14", "Großhandel mit Baustoffen.",
            representation=[_rep("Carsten Ohlsen", "2012-02-14", city="Bremen", born="1969-07-07")]),
    },
    ID_NORDWIND_ROSTOCK: {
        "company": _company(
            ID_NORDWIND_ROSTOCK, "Nordwind Handels GmbH", "Rostock", "14002",
            _address("Am Strande 5", "18055", "Rostock", "2018-08-01"), "2018-08-01",
            "Handel mit Booten und Bootszubehör.",
            representation=[_rep("Svea Petersen", "2018-08-01", city="Rostock", born="1984-12-01")]),
    },
    # Alter Firmenmantel: nach 18 Jahren fast gleichzeitig neuer Name, neuer Sitz, neuer Zweck, neue Leitung
    ID_AURUM: {
        "company": _company(
            ID_AURUM, "Aurum Rohstoffhandel GmbH", "Berlin (Charlottenburg)", "77120", _AURUM_SEAT, "2008-03-03",
            "Handel mit Edelmetallen und Rohstoffen aller Art.", indicators=_indicators(_AURUM),
            names=[{"name": "Schneider Haustechnik GmbH", "start_date": "2008-03-03"},
                   {"name": "Aurum Rohstoffhandel GmbH", "start_date": ago(120)}],
            addresses=[_address("Lindenallee 8", "14050", "Berlin", "2008-03-03"), _AURUM_SEAT],
            purposes=[{"purpose": "Installation von Heizungs- und Sanitäranlagen.", "start_date": "2008-03-03"},
                      {"purpose": "Handel mit Edelmetallen und Rohstoffen aller Art.", "start_date": ago(120)}],
            representation=[_rep("Rafael Mertens", ago(125), city="Berlin", born="1990-05-05"),
                            _rep("Klaus Schneider", "2008-03-03", ago(125), city="Berlin", born="1958-10-10")]),
        "owners": {"owners": [{"id": "aurum-global", "name": "Aurum Global Holdings Ltd.", "type": "legal_person",
                               "percentage_share": 100, "nominal_share": 25_000, "start": ago(130),
                               "legal_person": {"name": "Aurum Global Holdings Ltd.", "city": "Road Town",
                                                "country": "VG"}}]},
        "financials": {"indicators": _indicators(_AURUM), "reports": _reports(_AURUM)},
    },
}


def openregister(request: httpx.Request) -> httpx.Response:
    key = request.headers.get("authorization", "")
    if key == f"Bearer {OPENREGISTER_EMPTY}":
        return httpx.Response(402, json={"message": "Insufficient credits"})
    if key != f"Bearer {OPENREGISTER_KEY}" or "key=" in str(request.url):
        return httpx.Response(401, json={"message": "Invalid API key"})
    path = request.url.path.removeprefix("/v1")
    from . import osint_personfixtures as person_fx

    special = person_fx.openregister(request, path)
    if special is not None:
        return special
    if path == "/autocomplete/company":
        text = (parse_qs(request.url.query.decode()).get("query") or [""])[0].lower()
        words = [w for w in re.split(r"\W+", text) if len(w) > 3 and w not in ("gmbh", "handels")]
        results = []
        for record in OPENREGISTER.values():
            company = record["company"]
            if words and any(w in company["name"]["name"].lower() for w in words):
                results.append({"company_id": company["id"], "name": company["name"]["name"], "country": "DE",
                                "legal_form": company["legal_form"], "active": company["status"] == "active",
                                **{k: company["register"][k] for k in ("register_type", "register_number",
                                                                       "register_court")},
                                "address": {"city": company["address"]["city"],
                                            "formatted_value": company["address"]["formatted_value"]},
                                "purpose": company["purpose"]["purpose"]})
        return httpx.Response(200, json={"results": results})
    parts = path.strip("/").split("/")
    record = OPENREGISTER.get(unquote(parts[1])) if len(parts) >= 2 and parts[0] == "company" else None
    if record is None:
        return httpx.Response(404, json={"message": "Company not found"})
    if len(parts) == 2:
        return httpx.Response(200, json=record["company"])
    answer = record.get(parts[2]) if parts[2] in ("owners", "financials") else None
    return httpx.Response(200, json=answer) if answer else httpx.Response(404, json={"message": "Not found"})


# --- Sprachmodell für die KI-Analyse (OpenAI-kompatibler Endpunkt) ----------------------------------------
LLM_BASE = "https://llm.example/v1"
LLM_MODEL = "analyst-test"
LLM_CALLS: list[dict] = []  # Tests sehen hier nach, was an das Modell ging


def _sse(text: str) -> httpx.Response:
    chunks = [{"choices": [{"index": 0, "delta": {"content": part}}]} for part in (text[:40], text[40:]) if part]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"Content-Type": "text/event-stream"})


def llm(request: httpx.Request) -> httpx.Response:
    """Antwortet wie ein Analyst – aus dem, was im Auftrag steht. Eine Aussage ist absichtlich unbelegt."""
    if not request.url.path.endswith("/chat/completions"):
        return httpx.Response(404, json={"error": "not found"})
    body = json.loads(request.content)
    LLM_CALLS.append(body)
    from . import social_fixtures  # WhatsApp-Agent: eigene Prompts (Einschätzung, Profil, Entwürfe, Bilder)

    from . import osint_scoutfixtures

    special = social_fixtures.llm_answer(body)
    if special is None:
        special = osint_scoutfixtures.llm_answer(body)
    if special is None:
        special = web.llm_answer(body)
    if special is not None:
        return _sse(osint_scoutfixtures.in_english(body, special))
    if body.get("model") == "kaputt":
        return _sse("Dazu kann ich leider nichts sagen.")
    if body.get("model") == "gesperrt":
        return httpx.Response(401, json={"error": {"message": "Unauthorized"}})
    system = body["messages"][0]["content"] if body.get("messages") else ""
    if "Analyst für Geschäftspartnerprüfungen" not in system:
        return _sse("Verstanden.")
    data = json.loads(body["messages"][-1]["content"])
    findings = data.get("befunde") or []

    def ids(*words: str) -> list[str]:
        return [f["id"] for f in findings if any(w in f["titel"].lower() for w in words)]

    items = []
    lead, sales = ids("wechsel in der geschäftsführung", "geschäftsführung vollständig neu"), ids("umsatz ")
    if lead and sales:
        items.append({"titel": "Führungswechsel fällt mit dem Umsatzeinbruch zusammen",
                      "erklaerung": "Die Geschäftsführung wurde ausgetauscht, während der Umsatz deutlich zurückging. "
                                    "Das spricht für eine Krise, die intern bereits bekannt war.",
                      "belege": lead[:1] + sales[:1], "gewicht": "hoch", "sicherheit": "mittel"})
    books = ids("eigenkapital", "verspätet", "abschlussprüfer")
    if len(books) >= 2:
        items.append({"titel": "Bilanz, Prüferwechsel und späte Offenlegung ergeben ein Bild",
                      "erklaerung": "Überschuldung, wechselnde Abschlussprüfer und eine verspätete Offenlegung treten "
                                    "gemeinsam auf. Zusammen deuten sie darauf hin, dass die Zahlen umstritten waren.",
                      "belege": books, "gewicht": "mittel", "sicherheit": "mittel"})
    shell = ids("mantelkauf", "c/o", "schwer durchschaubar", "wohngebäude")
    if len(shell) >= 2:
        items.append({"titel": "Alter Firmenmantel mit neuem Geschäft und verdeckten Eigentümern",
                      "erklaerung": "Name, Sitz, Zweck und Leitung wurden fast gleichzeitig ausgetauscht; der neue "
                                    "Gesellschafter sitzt in einer Rechtsordnung ohne öffentliches Eigentümerregister.",
                      "belege": shell, "gewicht": "hoch", "sicherheit": "hoch"})
    mismatch = ids("weicht", "jünger als", "widerspr")
    if mismatch:
        items.append({"titel": "Öffentliche Selbstdarstellung passt nicht zum Register",
                      "erklaerung": "Gründungsjahr, Umsatz und Mitarbeiterzahl in frei bearbeitbaren Quellen liegen "
                                    "deutlich über den Registerangaben.",
                      "belege": mismatch[:2], "gewicht": "niedrig", "sicherheit": "mittel"})
    items.append({"titel": "Angebliche Steuerschulden", "erklaerung": "Das Unternehmen soll Steuerschulden haben.",
                  "belege": ["B999"], "gewicht": "hoch", "sicherheit": "niedrig"})  # unbelegt → muss verworfen werden
    answer = {"fazit": (f"Bei {data.get('ziel')} greifen mehrere Auffälligkeiten ineinander. " if len(items) > 1 else
                        f"Bei {data.get('ziel')} zeigen die Quellen ein stimmiges Bild. ")
                       + f"Ausgewertet wurden {len(findings)} Befunde und {len(data.get('eckdaten') or [])} Eckdaten.",
              "ungereimtheiten": items,
              "fragen": ["Was war der Grund für den Wechsel in der Geschäftsführung?",
                         "Liegt ein aktueller, geprüfter Jahresabschluss vor?"] if len(items) > 1 else [],
              "naechste_schritte": ["Aktuelle Gesellschafterliste und wirtschaftlich Berechtigte anfordern."]}
    return _sse("Hier ist die Analyse:\n```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```")


# --- Sanktionslisten ---------------------------------------------------------------------------
EU_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<export xmlns="http://eu.europa.ec/fpi/fsd/export" generationDate="2026-11-10T09:00:00.000+01:00">
  <sanctionEntity designationDetails="" unitedNationId="" euReferenceNumber="EU.9001.77" logicalId="900177">
    <regulation regulationType="regulation" publicationDate="2025-02-24" programme="RUS" logicalId="1"/>
    <subjectType code="enterprise" classificationCode="E"/>
    <nameAlias firstName="" middleName="" lastName="" wholeName="Kaltwasser Trading FZE" function="" logicalId="11"/>
    <nameAlias wholeName="Kaltwasser General Trading" logicalId="12"/>
  </sanctionEntity>
  <sanctionEntity euReferenceNumber="EU.9002.11" logicalId="900211">
    <regulation publicationDate="2024-06-24" programme="BLR"/>
    <subjectType code="person" classificationCode="P"/>
    <nameAlias firstName="Viktor" lastName="Eisenberg" wholeName="Viktor Eisenberg" gender="M"/>
    <nameAlias wholeName="Viktor Aleksandrovich Eisenberg"/>
    <citizenship countryIso2Code="XX" countryDescription="Beispielland"/>
    <birthdate birthdate="1961-04-02" year="1961"/>
  </sanctionEntity>
  <sanctionEntity euReferenceNumber="EU.9003.42" logicalId="900342">
    <regulation publicationDate="2023-03-15" programme="SYR"/>
    <subjectType code="enterprise" classificationCode="E"/>
    <nameAlias wholeName="Sandstein Petrochemie Holding"/>
  </sanctionEntity>
</export>"""

UN_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST dateGenerated="2026-11-09T10:00:00Z">
  <INDIVIDUALS>
    <INDIVIDUAL><DATAID>6900001</DATAID><FIRST_NAME>OREN</FIRST_NAME><SECOND_NAME>MALVEK</SECOND_NAME>
      <UN_LIST_TYPE>Beispiel</UN_LIST_TYPE><REFERENCE_NUMBER>QDi.999</REFERENCE_NUMBER><LISTED_ON>2019-07-01</LISTED_ON>
      <NATIONALITY><VALUE>Beispielland</VALUE></NATIONALITY>
      <INDIVIDUAL_ALIAS><QUALITY>Good</QUALITY><ALIAS_NAME>Oren Malvic</ALIAS_NAME></INDIVIDUAL_ALIAS>
      <INDIVIDUAL_DATE_OF_BIRTH><TYPE_OF_DATE>EXACT</TYPE_OF_DATE><DATE>1970-01-01</DATE></INDIVIDUAL_DATE_OF_BIRTH>
    </INDIVIDUAL>
  </INDIVIDUALS>
  <ENTITIES>
    <ENTITY><DATAID>6900002</DATAID><FIRST_NAME>NEBELHORN SHIPPING COMPANY</FIRST_NAME>
      <UN_LIST_TYPE>Beispiel</UN_LIST_TYPE><REFERENCE_NUMBER>KPe.999</REFERENCE_NUMBER><LISTED_ON>2017-08-05</LISTED_ON>
      <ENTITY_ALIAS><QUALITY>a.k.a.</QUALITY><ALIAS_NAME>Nebelhorn Maritime</ALIAS_NAME></ENTITY_ALIAS>
    </ENTITY>
  </ENTITIES>
</CONSOLIDATED_LIST>"""

OFAC_SDN = (b'99901,"KALTWASSER TRADING FZE","-0- ","RUSSIA-EO14024","-0- ","-0- ","-0- ","-0- ","-0- ","-0- ","-0- ",'
            b'"Website kaltwasser.example; Organization Established Date 2014."\n'
            b'99902,"EISENBERG, Viktor","individual","BELARUS-EO14038","-0- ","-0- ","-0- ","-0- ","-0- ","-0- ","-0- ",'
            b'"DOB 02 Apr 1961; nationality Beispielland; Gender Male."\n')
OFAC_ALT = b'99901,1,"aka","KALTWASSER GENERAL TRADING","-0- "\n'


# --- Have I Been Pwned (öffentliche Breach-Liste) ------------------------------------------------------
HIBP = {
    "polarstern-logistik.example": [{
        "Name": "PolarsternShop", "Title": "Polarstern Kundenportal", "Domain": "polarstern-logistik.example",
        "BreachDate": f"{datetime.date.today().year - 1}-03-14", "AddedDate": "2025-04-01T10:00:00Z",
        "PwnCount": 48213, "Description": "<a href='javascript:alert(1)'>Details</a>",
        "DataClasses": ["Email addresses", "Passwords", "Names", "Phone numbers"], "IsVerified": True,
        "IsFabricated": False, "IsSensitive": False, "IsSpamList": False, "IsMalware": False}],
}


def hibp(request: httpx.Request) -> httpx.Response:
    if not request.headers.get("user-agent"):
        return httpx.Response(403, text="User-Agent fehlt")
    if request.headers.get("hibp-api-key"):
        return httpx.Response(400, text="Für die Breach-Liste wird kein Schlüssel gesendet")
    domain = parse_qs(request.url.query.decode()).get("Domain", [""])[0]
    return httpx.Response(200, json=HIBP.get(domain, []))


# --- Wikidata ------------------------------------------------------------------------------------------
def _claim(prop: str, value, rank: str = "normal", qualifiers: dict | None = None) -> dict:
    if isinstance(value, str) and value.startswith("Q"):
        datavalue = {"value": {"entity-type": "item", "id": value}, "type": "wikibase-entityid"}
    elif isinstance(value, dict):
        datavalue = {"value": value, "type": "quantity" if "amount" in value else "time"}
    else:
        datavalue = {"value": value, "type": "string"}
    return {"mainsnak": {"snaktype": "value", "property": prop, "datavalue": datavalue}, "rank": rank,
            **({"qualifiers": qualifiers} if qualifiers else {})}


def _when(year: int) -> dict:
    return {"P585": [{"datavalue": {"value": {"time": f"+{year}-00-00T00:00:00Z"}}}]}


WD_LABELS = {"Q90001": "Hamburg", "Q183": "Deutschland", "Q90002": "Logistik", "Q90003": "Viktor Eisenberg",
             "Q90004": "Polar Holding AG", "Q90005": "Polarstern Spedition GmbH", "Q90006": "Polarstern Lager GmbH"}
WIKIDATA = {
    "Q90010": {"id": "Q90010", "labels": {"de": {"language": "de", "value": "Polarstern Logistik GmbH"}},
               "aliases": {"de": [{"value": "Polarstern Logistik"}]},
               "descriptions": {"de": {"value": "deutsches Logistikunternehmen"}},
               "sitelinks": {"dewiki": {"url": "https://de.wikipedia.org/wiki/Polarstern_Logistik"}},
               "claims": {"P31": [_claim("P31", "Q4830453")],
                          "P571": [_claim("P571", {"time": "+1998-05-12T00:00:00Z"})],
                          "P159": [_claim("P159", "Q90001")], "P17": [_claim("P17", "Q183")],
                          "P452": [_claim("P452", "Q90002")], "P169": [_claim("P169", "Q90003")],
                          "P749": [_claim("P749", "Q90004")],
                          "P355": [_claim("P355", "Q90005"), _claim("P355", "Q90006")],
                          "P856": [_claim("P856", "https://polarstern-logistik.example")],
                          "P1128": [_claim("P1128", {"amount": "+410", "unit": "1"}, qualifiers=_when(2021)),
                                    _claim("P1128", {"amount": "+380", "unit": "1"}, qualifiers=_when(2023))],
                          "P2139": [_claim("P2139", {"amount": "+86000000",
                                                     "unit": "http://www.wikidata.org/entity/Q4916"},
                                           qualifiers=_when(2023))]}},
    # Gleichnamige Person: muss verworfen werden
    "Q90011": {"id": "Q90011", "labels": {"de": {"value": "Polarstern Logistik"}},
               "claims": {"P31": [_claim("P31", "Q5")], "P169": [_claim("P169", "Q90003")]}},
}


def wikidata(request: httpx.Request) -> httpx.Response:
    query = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
    if query.get("action") == "wbsearchentities":
        term = query.get("search", "").lower()
        hits = [{"id": "Q90011"}, {"id": "Q90010"}] if "polarstern" in term else []
        return httpx.Response(200, json={"search": hits})
    if query.get("action") == "wbgetentities":
        ids = query.get("ids", "").split("|")
        if query.get("props") == "labels":
            return httpx.Response(200, json={"entities": {q: {"id": q, "labels": {"de": {"value": WD_LABELS[q]}}}
                                                          for q in ids if q in WD_LABELS}})
        return httpx.Response(200, json={"entities": {q: WIKIDATA[q] for q in ids if q in WIKIDATA}})
    return httpx.Response(400, json={"error": "unbekannte Aktion"})


# --- OpenStreetMap: Nominatim und Overpass --------------------------------------------------------------
PLACES = {
    "hafenstraße 1": (53.54480, 9.96620, "Hafenstraße 1, 20457 Hamburg, Deutschland", "warehouse"),
    "werftweg 12": (54.32330, 10.13940, "Werftweg 12, Kiel, Schleswig-Holstein, 24103, Deutschland", "industrial"),
    "gartenweg 3": (52.51630, 13.38890, "Gartenweg 3, 10117 Berlin, Deutschland", "house"),
}


def nominatim(request: httpx.Request) -> httpx.Response:
    if "aegis" not in request.headers.get("user-agent", "").lower():
        return httpx.Response(403, text="Nominatim verlangt einen aussagekräftigen User-Agent")
    query = parse_qs(request.url.query.decode())
    text = " ".join((query.get(k) or [""])[0] for k in ("street", "q")).lower()
    hit = next((place for key, place in PLACES.items() if key in text), None)
    if hit is None:
        return httpx.Response(200, json=[])
    return httpx.Response(200, json=[{"lat": str(hit[0]), "lon": str(hit[1]), "category": "building",
                                      "type": hit[3], "addresstype": "building", "osm_type": "way",
                                      "osm_id": 5000, "display_name": hit[2]}])


def _way(way_id: int, lat: float, lon: float, ring: list[tuple[float, float]], tags: dict) -> dict:
    """Ein OSM-Weg; ``ring`` in Metern östlich/nördlich des Mittelpunkts."""
    kx, ky = 111_320 * math.cos(math.radians(lat)), 110_574
    return {"type": "way", "id": way_id, "tags": tags,
            "geometry": [{"lat": lat + y / ky, "lon": lon + x / kx} for x, y in ring]}


def _box(x: float, y: float, w: float, d: float, closed: bool = True) -> list[tuple[float, float]]:
    ring = [(x - w / 2, y - d / 2), (x + w / 2, y - d / 2), (x + w / 2, y + d / 2), (x - w / 2, y + d / 2)]
    return ring + ring[:1] if closed else ring


def overpass_elements(lat: float, lon: float, hq_tags: dict | None = None,
                      hq_size: tuple[float, float] = (62, 34)) -> list[dict]:
    """Ein erfundenes Hafenviertel: Lagerhalle als Firmensitz, Blockbebauung, Straßen, Hafenbecken, Park."""
    rng = random.Random(7)
    hq = hq_tags or {"building": "warehouse", "building:levels": "3", "name": "Kühlhaus 1", "addr:street":
                     "Hafenstraße", "addr:housenumber": "1"}
    out = [_way(5000, lat, lon, _box(0, 0, *hq_size), hq)]
    way_id = 5001
    kinds = (("office", 5, 9), ("commercial", 3, 6), ("apartments", 4, 7), ("warehouse", 1, 3), ("industrial", 1, 2),
             ("retail", 1, 2), ("yes", 2, 5))
    for gx in range(-4, 5):
        for gy in range(-4, 5):
            x, y = gx * 52 + rng.uniform(-5, 5), gy * 46 + rng.uniform(-4, 4)
            if (abs(gx) <= 1 and abs(gy) <= 0) or y < -150 or (gx >= 2 and gy >= 2):
                continue  # Platz für den Sitz, das Hafenbecken und den Park
            kind, low, high = rng.choice(kinds)
            tags = {"building": kind}
            if rng.random() < 0.7:
                tags["building:levels"] = str(rng.randint(low, high))
            if rng.random() < 0.12:
                tags["height"] = f"{rng.randint(18, 46)} m"
            out.append(_way(way_id, lat, lon, _box(x, y, rng.uniform(20, 38), rng.uniform(16, 30)), tags))
            way_id += 1
    out.append(_way(way_id, lat, lon, _box(-70, 96, 30, 30), {"building": "office", "building:levels": "14",
                                                               "name": "Elbturm"}))
    for index, gy in enumerate((-23, 23, 69, 115, -69, -115)):
        out.append(_way(6000 + index, lat, lon, [(-230, gy), (230, gy)], {"highway": "residential" if index else
                                                                           "secondary", "name": "Hafenstraße"}))
    for index, gx in enumerate((-78, -26, 26, 78, 130, -130)):
        out.append(_way(6100 + index, lat, lon, [(gx, -140), (gx, 230)], {"highway": "residential"}))
    out.append(_way(6200, lat, lon, _box(0, -200, 520, 90), {"natural": "water", "name": "Hafenbecken"}))
    out.append(_way(6201, lat, lon, _box(150, 145, 120, 120), {"leisure": "park"}))
    out.append(_way(6202, lat, lon, [(-230, -148), (230, -152)], {"railway": "rail"}))
    return out


# Gebäude am Sitz je Standort: (Tags, Grundriss in Metern). Tests können Einträge austauschen.
OVERPASS_HQ: dict[tuple[float, float], tuple[dict, tuple[float, float]]] = {
    (54.3233, 10.1394): ({"building": "industrial", "building:levels": "2", "name": "Nordlicht Möbelwerk"}, (70, 40)),
    (52.5163, 13.3889): ({"building": "house", "building:levels": "2"}, (11, 9)),
}


def overpass(request: httpx.Request) -> httpx.Response:
    data = (parse_qs(request.url.query.decode()).get("data") or [""])[0]
    match = re.search(r"around:\d+,(-?[\d.]+),(-?[\d.]+)", data)
    if not match:
        return httpx.Response(400, text="bad query")
    lat, lon = float(match.group(1)), float(match.group(2))
    tags, size = OVERPASS_HQ.get((round(lat, 4), round(lon, 4)), (None, (62, 34)))
    return httpx.Response(200, json={"version": 0.6, "generator": "Overpass API (Test)",
                                     "elements": overpass_elements(lat, lon, tags, size)})


# --- Verteiler -------------------------------------------------------------------------------
def handler(request: httpx.Request) -> httpx.Response:
    from . import osint_personfixtures as person_fx

    from . import osint_sitefixtures as site_fx
    from . import osint_trailfixtures as trail_fx

    from . import osint_scoutfixtures as scout_fx

    from . import kamera_fixtures as kamera_fx

    special = kamera_fx.handle(request) or scout_fx.handle(request) or trail_fx.handle(request) or \
        person_fx.handle(request) or site_fx.handle(request)
    if special is not None:
        return special
    host, path = request.url.host, request.url.path
    query = parse_qs(request.url.query.decode())
    if host in ("dns.google", "cloudflare-dns.com"):
        return httpx.Response(200, json=dns_answer(query["name"][0], query["type"][0]))
    if host == "data.iana.org":
        if path.endswith("dns.json"):
            return httpx.Response(200, json=BOOTSTRAP_DNS)
        if path.endswith("ipv4.json"):
            return httpx.Response(200, json=BOOTSTRAP_V4)
        return httpx.Response(200, json={"services": []})
    if host == "rdap.registry.example":
        name = path.rsplit("/", 1)[-1]
        data = RDAP_DOMAINS.get(name)
        return httpx.Response(200, json=data) if data else httpx.Response(404, json={"errorCode": 404})
    if host == "rdap.db.ripe.net":
        data = RDAP_IP.get(path.rsplit("/", 1)[-1])
        return httpx.Response(200, json=data) if data else httpx.Response(404, json={"errorCode": 404})
    if host == "crt.sh":
        name = unquote(query.get("q", [""])[0]).lstrip("%.")
        return httpx.Response(200, json=CRT.get(name, []))
    if host == "web.archive.org":
        return httpx.Response(200, json=wayback(query.get("url", [""])[0]))
    if host == "api.gleif.org":
        return gleif(request)
    if host == "ec.europa.eu":
        return vies(request)
    if host == "api.gdeltproject.org":
        return gdelt(request)
    if host == "webgate.ec.europa.eu":
        return httpx.Response(200, content=EU_XML, headers={"Content-Type": "application/xml"})
    if host == "scsanctions.un.org":
        return httpx.Response(200, content=UN_XML, headers={"Content-Type": "application/xml"})
    if host == "www.treasury.gov":
        target = "SDN.CSV" if path.endswith("sdn.csv") else "ALT.CSV"
        return httpx.Response(302, headers={
            "Location": f"https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/{target}"})
    if host == "sanctionslistservice.ofac.treas.gov":
        return httpx.Response(200, content=OFAC_SDN if path.endswith("SDN.CSV") else OFAC_ALT)
    if host == "api.openregister.de":
        return openregister(request)
    if host in ("llm.example", "api.mistral.ai"):  # der Oberflächentest zeigt die Analyse mit dem Mistral-Anbieter
        return llm(request)
    if host == "nominatim.openstreetmap.org":
        return nominatim(request)
    if host == "overpass-api.de":
        return overpass(request)
    if host == "haveibeenpwned.com":
        return hibp(request)
    if host == "www.wikidata.org":
        return wikidata(request)
    if host.endswith("openregister.de"):
        return httpx.Response(599, text="Abgerufen wird nur die dokumentierte API, nicht die Website.")
    if host == "api.ted.europa.eu":
        return web.ted(request)
    if host == "vision.googleapis.com":
        return web.google_vision(request)
    if host.endswith(".example"):
        return web.website(request) or website(request)
    return httpx.Response(599, text=f"Unerwarteter Host im Test: {host}")


def transport() -> httpx.MockTransport:
    return httpx.MockTransport(handler)


TEST_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]


def is_public_ip_for_tests(value: str) -> bool:
    """Wie im Betrieb – nur die Dokumentationsnetze gelten in Tests als „öffentlich“."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return address.is_global or any(address in net for net in TEST_NETS)


def patch(monkeypatch) -> None:
    """Für pytest: Fixtures statt Internet, erfundene Hosts gelten als öffentlich."""
    from aegis.osint import net

    net.clear_cache()
    monkeypatch.setattr(net, "is_public_ip", is_public_ip_for_tests)
    monkeypatch.setattr(net, "resolve_public", lambda host: host.endswith(".example") or host in (
        "rdap.db.ripe.net", "rdap.verisign.com", "shz.de", "www.shz.de", "scontent-fra5-1.xx.fbcdn.net",
        "panoramax.openstreetmap.fr"))


__all__ = ["handler", "transport", "patch", "LEI_NORDLICHT", "LEI_POLARSTERN", "OPENREGISTER_KEY", "json"]
