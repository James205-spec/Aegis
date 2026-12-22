"""IP-Adressen: Netzbetreiber (RDAP), autonomes System (Team Cymru über DNS), Reverse-DNS."""
from __future__ import annotations

import asyncio
import ipaddress

from . import dns, rdap
from .domain import InvalidTarget
from . import net
from .net import OsintHttp, SourceError
from .report import Report, german_date


def normalize_ip(value: str) -> str:
    text = (value or "").strip().strip("[]")
    try:
        address = ipaddress.ip_address(text)
    except ValueError as exc:
        raise InvalidTarget(f"„{value}“ ist keine gültige IP-Adresse.") from exc
    if not net.is_public_ip(str(address)):
        raise InvalidTarget("Interne, reservierte oder private Adressen werden nicht recherchiert.")
    return str(address)


def reverse_name(value: str) -> str:
    return ipaddress.ip_address(value).reverse_pointer


def cymru_origin_name(value: str) -> str:
    address = ipaddress.ip_address(value)
    if address.version == 4:
        return ".".join(reversed(value.split("."))) + ".origin.asn.cymru.com"
    nibbles = address.exploded.replace(":", "")
    return ".".join(reversed(nibbles)) + ".origin6.asn.cymru.com"


def _cymru_fields(record: str) -> list[str]:
    return [part.strip() for part in record.split("|")]


async def asn_info(http: OsintHttp, resolver: str, value: str) -> dict | None:
    """ASN, Präfix und Name des Netzbetreibers über den öffentlichen DNS-Dienst von Team Cymru."""
    origin = await dns.query(http, resolver, cymru_origin_name(value), "TXT")
    if not origin.records:
        return None
    fields = _cymru_fields(origin.records[0])
    if len(fields) < 3 or not fields[0].split()[0].isdigit():
        return None
    asn = fields[0].split()[0]
    out = {"asn": asn, "prefix": fields[1], "country": fields[2], "registry": fields[3] if len(fields) > 3 else "",
           "as_name": "", "url": origin.url}
    named = await dns.query(http, resolver, f"AS{asn}.asn.cymru.com", "TXT")
    if named.records:
        parts = _cymru_fields(named.records[0])
        if len(parts) >= 5:
            out["as_name"] = parts[4]
    return out


async def enrich_ips(http: OsintHttp, resolver: str, ips: list[str], report: Report) -> None:
    """Ordnet den Adressen einer Domain ihren Netzbetreiber zu (für den Beziehungsgraphen)."""
    public = [ip for ip in ips if net.is_public_ip(ip)][:3]
    results = await asyncio.gather(*(asn_info(http, resolver, ip) for ip in public), return_exceptions=True)
    hosting = []
    for ip, info in zip(public, results):
        if isinstance(info, dict):
            label = info["as_name"] or f"AS{info['asn']}"
            node = report.node(f"as:{info['asn']}", label, "network", f"AS{info['asn']} · {info['country']}")
            report.edge(f"ip:{ip}", node, "Netz")
            hosting.append({"ip": ip, **{k: v for k, v in info.items() if k != "url"}})
    if hosting:
        report.sections["hosting"] = hosting
        cite = report.cite("dns", f"Team Cymru: Netzbetreiber von {hosting[0]['ip']}",
                           dns.query_url(resolver, cymru_origin_name(hosting[0]["ip"]), "TXT"))
        names = sorted({h["as_name"] or f"AS{h['asn']}" for h in hosting})
        report.fact("Hosting", ", ".join(names), cite)


async def investigate(http: OsintHttp, value: str, report: Report, resolver: str = "google", progress=None) -> None:
    root = report.node(f"ip:{value}", value, "ip", "Untersuchte Adresse")

    async def network() -> None:
        try:
            info, url = await rdap.lookup_ip(http, value)
        except SourceError as exc:
            report.error("rdap", str(exc))
            return
        finally:
            if progress:
                progress("registration")
        if not info:
            report.add("info", "Netz", "Kein RDAP-Eintrag gefunden", cite=report.cite("rdap", f"RDAP {value}", url))
            return
        cite = report.cite("rdap", f"RDAP-Netzdaten {info['handle'] or value}", url)
        report.sections["network"] = info
        report.fact("Netz", info["name"] or info["handle"], cite)
        report.fact("Netzinhaber", info["holder"], cite)
        report.fact("Adressbereich", info["cidr"] or info["range"], cite)
        report.fact("Land (laut Registry)", info["country"], cite)
        report.fact("Missbrauch melden an", info["abuse_email"], cite)
        if info["registered"]:
            report.fact("Netz registriert", german_date(info["registered"]), cite)
        if info["holder"]:
            report.edge(report.node(f"org:{info['holder'].lower()}", info["holder"], "company"), root, "Netzinhaber")
        report.add("info", "Netz", f"Adresse gehört zum Netz {info['name'] or info['handle']}",
                   " · ".join(x for x in (info["holder"], info["cidr"] or info["range"], info["country"]) if x),
                   cite=cite)

    async def asn() -> None:
        try:
            info = await asn_info(http, resolver, value)
        except SourceError as exc:
            report.error("dns", str(exc))
            return
        finally:
            if progress:
                progress("asn")
        if not info:
            return
        cite = report.cite("dns", f"Team Cymru: Ursprung von {value}", info.pop("url"))
        report.sections["asn"] = info
        report.fact("Autonomes System", f"AS{info['asn']} {info['as_name']}".strip(), cite)
        report.edge(root, report.node(f"as:{info['asn']}", info["as_name"] or f"AS{info['asn']}", "network",
                                      f"AS{info['asn']}"), "angekündigt von")

    async def ptr() -> None:
        try:
            answer = await dns.query(http, resolver, reverse_name(value), "PTR")
        except SourceError as exc:
            report.error("dns", str(exc))
            return
        finally:
            if progress:
                progress("dns")
        cite = report.cite("dns", f"Reverse-DNS {value}", answer.url)
        report.sections["ptr"] = answer.records
        if answer.records:
            report.fact("Reverse-DNS", ", ".join(answer.records[:3]), cite)
            for name in answer.records[:3]:
                report.edge(root, report.node(f"domain:{name}", name, "subdomain"), "Reverse-DNS")
        else:
            report.add("info", "DNS", "Kein Reverse-DNS-Eintrag", "Für die Adresse ist kein Name hinterlegt.",
                       cite=cite)

    await asyncio.gather(network(), asn(), ptr())
