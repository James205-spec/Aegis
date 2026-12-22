"""RDAP – der von ICANN vorgeschriebene, maschinenlesbare Nachfolger von WHOIS.

Der zuständige Server wird über das offizielle IANA-Verzeichnis ermittelt (keine Vermittler). Aus den
Antworten übernimmt Ægis nur Angaben über Organisationen (Registrar, Netzbetreiber, Missbrauchs-Postfach);
Namen, Anschriften, E-Mail-Adressen und Telefonnummern natürlicher Personen werden verworfen.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import quote

from .net import OsintHttp, SourceError

BOOTSTRAP = {"dns": "https://data.iana.org/rdap/dns.json", "ipv4": "https://data.iana.org/rdap/ipv4.json",
             "ipv6": "https://data.iana.org/rdap/ipv6.json", "asn": "https://data.iana.org/rdap/asn.json"}
REDACTED = ("redacted", "privacy", "withheld", "not disclosed", "data protected", "gdpr")


async def _services(http: OsintHttp, kind: str) -> list:
    data = await http.json("rdap", BOOTSTRAP[kind])
    if not isinstance(data, dict) or not isinstance(data.get("services"), list):
        raise SourceError("Das RDAP-Verzeichnis der IANA hat eine unerwartete Antwort geliefert.")
    return data["services"]


def _pick(urls: list[str]) -> str:
    https = [u for u in urls if u.startswith("https://")]
    if not https:
        raise SourceError("Für dieses Ziel ist kein verschlüsselter RDAP-Dienst eingetragen.")
    return https[0] if https[0].endswith("/") else https[0] + "/"


async def server_for_domain(http: OsintHttp, domain: str) -> str | None:
    tld = domain.rsplit(".", 1)[-1].lower()
    for entry in await _services(http, "dns"):
        if len(entry) >= 2 and tld in [t.lower() for t in entry[0]]:
            return _pick(entry[1])
    return None


async def server_for_ip(http: OsintHttp, value: str) -> str | None:
    address = ipaddress.ip_address(value)
    best, best_len = None, -1
    for entry in await _services(http, "ipv4" if address.version == 4 else "ipv6"):
        for prefix in entry[0]:
            try:
                network = ipaddress.ip_network(prefix, strict=False)
            except ValueError:
                continue
            if address in network and network.prefixlen > best_len:
                best, best_len = entry[1], network.prefixlen
    return _pick(best) if best else None


def _vcard(entity: dict) -> dict:
    out: dict = {}
    card = entity.get("vcardArray")
    if not (isinstance(card, list) and len(card) == 2 and isinstance(card[1], list)):
        return out
    for prop in card[1]:
        if isinstance(prop, list) and len(prop) >= 4:
            name, value = str(prop[0]).lower(), prop[3]
            if name in ("fn", "kind", "org", "email", "adr") and name not in out:
                out[name] = value
    return out


def _is_redacted(text: str) -> bool:
    return not text or any(word in text.lower() for word in REDACTED)


def _walk(entities: list | None):
    for entity in entities or []:
        if isinstance(entity, dict):
            yield entity
            yield from _walk(entity.get("entities"))


def organisations(data: dict) -> dict:
    """Registrar, Netzbetreiber und Missbrauchs-Postfach – nur Organisationen, nie Privatpersonen."""
    out: dict = {"registrar": "", "registrant_org": "", "abuse_email": "", "registrar_iana_id": ""}
    for entity in _walk(data.get("entities")):
        roles = [str(r).lower() for r in entity.get("roles") or []]
        card = _vcard(entity)
        name = card.get("fn") if isinstance(card.get("fn"), str) else ""
        if "registrar" in roles and not out["registrar"] and name:
            out["registrar"] = name
            for public_id in entity.get("publicIds") or []:
                if "iana" in str(public_id.get("type", "")).lower():
                    out["registrar_iana_id"] = str(public_id.get("identifier", ""))
        if "registrant" in roles and not out["registrant_org"] and card.get("kind") == "org" \
                and not _is_redacted(name):
            out["registrant_org"] = name
        if "abuse" in roles and not out["abuse_email"] and isinstance(card.get("email"), str) \
                and not _is_redacted(card["email"]):
            out["abuse_email"] = card["email"]
    return out


def events(data: dict) -> dict:
    return {str(e.get("eventAction", "")).lower(): e.get("eventDate", "") for e in data.get("events") or []
            if isinstance(e, dict)}


def parse_domain(data: dict) -> dict:
    happened = events(data)
    return {
        "name": str(data.get("ldhName") or "").lower(),
        "registered": happened.get("registration", ""),
        "expires": happened.get("expiration", ""),
        "changed": happened.get("last changed", ""),
        "status": [str(s).lower() for s in data.get("status") or []],
        "nameservers": sorted(str(n.get("ldhName", "")).lower().rstrip(".") for n in data.get("nameservers") or []
                              if isinstance(n, dict) and n.get("ldhName")),
        "dnssec": bool((data.get("secureDNS") or {}).get("delegationSigned")),
        **organisations(data),
    }


def parse_network(data: dict) -> dict:
    orgs = organisations(data)
    holder = ""
    for entity in _walk(data.get("entities")):
        roles = [str(r).lower() for r in entity.get("roles") or []]
        card = _vcard(entity)
        name = card.get("fn") if isinstance(card.get("fn"), str) else ""
        if "registrant" in roles and card.get("kind") in ("org", None) and not _is_redacted(name):
            holder = name
            break
    start, end = data.get("startAddress", ""), data.get("endAddress", "")
    cidr = ""
    for item in data.get("cidr0_cidrs") or []:
        prefix = item.get("v4prefix") or item.get("v6prefix")
        if prefix:
            cidr = f"{prefix}/{item.get('length')}"
            break
    return {"handle": data.get("handle", ""), "name": data.get("name", ""), "holder": holder,
            "country": data.get("country", ""), "range": f"{start} – {end}" if start else "", "cidr": cidr,
            "type": data.get("type", ""), "abuse_email": orgs["abuse_email"], "registered": events(data).get("registration", "")}


async def lookup_domain(http: OsintHttp, domain: str) -> tuple[dict | None, str]:
    """Liefert (Registrierungsdaten oder None, Abfrage-URL). Probiert bei Subdomains die Elterndomain."""
    server = await server_for_domain(http, domain)
    if not server:
        raise SourceError(f"Für die Endung .{domain.rsplit('.', 1)[-1]} ist im IANA-Verzeichnis kein RDAP-Dienst "
                          "eingetragen.")
    labels = domain.split(".")
    url = ""
    while len(labels) >= 2:
        url = f"{server}domain/{quote('.'.join(labels))}"
        data = await http.json("rdap", url, headers={"Accept": "application/rdap+json"}, allow_any_public=True,
                               max_redirects=2, ok=(200, 404))
        if isinstance(data, dict) and data.get("objectClassName") == "domain":
            return parse_domain(data), url
        labels = labels[1:]
    return None, url


async def lookup_ip(http: OsintHttp, value: str) -> tuple[dict | None, str]:
    server = await server_for_ip(http, value)
    if not server:
        raise SourceError("Für diese Adresse ist im IANA-Verzeichnis kein RDAP-Dienst eingetragen.")
    url = f"{server}ip/{value}"
    data = await http.json("rdap", url, headers={"Accept": "application/rdap+json"}, allow_any_public=True,
                           max_redirects=3, ok=(200, 404))
    if isinstance(data, dict) and data.get("objectClassName") == "ip network":
        return parse_network(data), url
    return None, url
