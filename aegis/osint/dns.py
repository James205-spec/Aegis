"""DNS über HTTPS und die Auswertung der E-Mail-Sicherheit (SPF, DMARC, MTA-STS, TLS-RPT, DNSSEC, CAA)."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from urllib.parse import urlencode

from .net import OsintHttp, SourceError
from .report import Report

RESOLVERS = {"google": "https://dns.google/resolve", "cloudflare": "https://cloudflare-dns.com/dns-query"}
TYPES = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "PTR": 12, "MX": 15, "TXT": 16, "AAAA": 28, "CAA": 257}
SPF_LOOKUP_LIMIT = 10


@dataclass
class Answer:
    name: str
    rtype: str
    status: int = 0
    authenticated: bool = False
    records: list[str] = field(default_factory=list)
    url: str = ""

    @property
    def nxdomain(self) -> bool:
        return self.status == 3


def txt_value(data: str) -> str:
    """TXT-Daten kommen als eine oder mehrere Zeichenketten in Anführungszeichen – zusammensetzen."""
    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', data)
    return "".join(p.replace('\\"', '"') for p in parts) if parts else data.strip()


def query_url(resolver: str, name: str, rtype: str) -> str:
    return f"{RESOLVERS.get(resolver, RESOLVERS['google'])}?{urlencode({'name': name, 'type': rtype})}"


async def query(http: OsintHttp, resolver: str, name: str, rtype: str) -> Answer:
    url = query_url(resolver, name, rtype)
    data = await http.json("dns", url, headers={"Accept": "application/dns-json"})
    if not isinstance(data, dict) or "Status" not in data:
        raise SourceError("Der DNS-Dienst hat eine unerwartete Antwort geliefert.")
    wanted = TYPES[rtype]
    records = []
    for item in data.get("Answer") or []:
        if item.get("type") != wanted:
            continue
        value = str(item.get("data", "")).strip()
        records.append(txt_value(value) if rtype == "TXT" else value.rstrip(".") if rtype in ("NS", "CNAME", "PTR")
                       else value)
    return Answer(name, rtype, int(data.get("Status", 0)), bool(data.get("AD")), records, url)


async def resolve_many(http: OsintHttp, resolver: str, name: str, types: list[str]) -> dict[str, Answer]:
    results = await asyncio.gather(*(query(http, resolver, name, t) for t in types), return_exceptions=True)
    out = {}
    for rtype, result in zip(types, results):
        if isinstance(result, Exception):
            if not isinstance(result, SourceError):
                raise result
            out[rtype] = Answer(name, rtype, status=-1)
        else:
            out[rtype] = result
    return out


# --- SPF ------------------------------------------------------------------------
def parse_spf(record: str) -> dict:
    terms = record.split()[1:]
    lookups, includes, all_q, redirect = 0, [], None, None
    for term in terms:
        qualifier = term[0] if term[:1] in "+-~?" else "+"
        body = term[1:] if term[:1] in "+-~?" else term
        name = body.split(":", 1)[0].split("/", 1)[0].lower()
        if name == "all":
            all_q = qualifier
        elif name in ("include", "a", "mx", "ptr", "exists"):
            lookups += 1
            if name == "include" and ":" in body:
                includes.append(body.split(":", 1)[1])
        elif body.lower().startswith("redirect="):
            lookups += 1
            redirect = body.split("=", 1)[1]
    return {"record": record, "all": all_q, "lookups": lookups, "includes": includes, "redirect": redirect,
            "ptr": any(t.lstrip("+-~?").lower().startswith("ptr") for t in terms)}


async def spf_lookups(http: OsintHttp, resolver: str, spf: dict, budget: int = 12) -> tuple[int, list[str]]:
    """Zählt DNS-Abfragen über alle include-/redirect-Ketten (RFC 7208: höchstens zehn)."""
    total, seen, problems = spf["lookups"], set(), []
    queue = list(spf["includes"]) + ([spf["redirect"]] if spf["redirect"] else [])
    while queue and budget > 0 and total <= SPF_LOOKUP_LIMIT + 5:
        name = queue.pop(0).lower().rstrip(".")
        if name in seen or "%{" in name:
            continue
        seen.add(name)
        budget -= 1
        try:
            answer = await query(http, resolver, name, "TXT")
        except SourceError:
            continue
        records = [r for r in answer.records if r.lower().startswith("v=spf1")]
        if not records:
            problems.append(f"{name} enthält keinen SPF-Eintrag")
            continue
        nested = parse_spf(records[0])
        total += nested["lookups"]
        queue += nested["includes"] + ([nested["redirect"]] if nested["redirect"] else [])
    return total, problems


def parse_tags(record: str) -> dict[str, str]:
    tags = {}
    for part in record.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            tags[key.strip().lower()] = value.strip()
    return tags


# --- Gesamtprofil ---------------------------------------------------------------
async def profile(http: OsintHttp, resolver: str, domain: str, report: Report) -> dict:
    base = await resolve_many(http, resolver, domain, ["A", "AAAA", "MX", "NS", "TXT", "CAA", "SOA"])
    if all(a.status == -1 for a in base.values()):
        raise SourceError("Der DNS-Dienst ist nicht erreichbar.")
    if base["SOA"].nxdomain or base["NS"].nxdomain:
        report.add("info", "DNS", "Die Domain existiert im DNS nicht",
                   "Für den Namen gibt es keine Einträge (NXDOMAIN). Möglicherweise ist er nicht registriert.",
                   cite=report.cite("dns", f"DNS-Abfrage {domain} (SOA)", base["SOA"].url))
        return {"exists": False}
    extra = await resolve_many(http, resolver, f"_dmarc.{domain}", ["TXT"])
    sts = await resolve_many(http, resolver, f"_mta-sts.{domain}", ["TXT"])
    tlsrpt = await resolve_many(http, resolver, f"_smtp._tls.{domain}", ["TXT"])

    dns_cite = report.cite("dns", f"DNS-Abfrage {domain} (A)", base["A"].url)
    mx = []
    for record in base["MX"].records:
        parts = record.split()
        if len(parts) == 2 and parts[0].isdigit():
            mx.append({"pref": int(parts[0]), "host": parts[1].rstrip(".")})
    mx.sort(key=lambda m: m["pref"])
    null_mx = len(mx) == 1 and mx[0]["host"] in ("", ".")
    receives_mail = bool(mx) and not null_mx
    section = {"exists": True, "a": base["A"].records, "aaaa": base["AAAA"].records, "mx": mx,
               "ns": sorted(base["NS"].records), "txt": base["TXT"].records, "caa": base["CAA"].records,
               "soa": (base["SOA"].records or [""])[0], "dnssec": base["SOA"].authenticated or base["A"].authenticated}

    root = report.node(f"domain:{domain}", domain, "domain", "Untersuchte Domain")
    for ip in section["a"] + section["aaaa"]:
        if re.fullmatch(r"[0-9a-fA-F:.]+", ip):
            report.edge(root, report.node(f"ip:{ip}", ip, "ip"), "zeigt auf")
    for item in mx[:4]:
        if item["host"] not in ("", "."):
            report.edge(root, report.node(f"host:{item['host']}", item["host"], "mail"), "E-Mail über")
    for ns in section["ns"][:4]:
        report.edge(root, report.node(f"host:{ns}", ns, "ns"), "Nameserver")

    if not section["a"] and not section["aaaa"]:
        report.add("info", "DNS", "Die Domain zeigt auf keinen Webserver",
                   "Es gibt weder A- noch AAAA-Einträge für den Namen selbst.", cite=dns_cite)
    if len(section["ns"]) == 1:
        report.add("mittel", "DNS", "Nur ein Nameserver eingetragen",
                   f"Einziger Nameserver: {section['ns'][0]}. Fällt er aus, ist die Domain nicht erreichbar.",
                   "Mindestens zwei Nameserver in getrennten Netzen eintragen.", dns_cite)
    soa_cite = report.cite("dns", f"DNS-Abfrage {domain} (SOA, DNSSEC-Prüfung)", base["SOA"].url)
    if section["dnssec"]:
        report.add("ok", "DNS", "DNSSEC ist aktiv", "Die Antworten sind kryptografisch signiert und wurden "
                   "vom Resolver bestätigt.", cite=soa_cite)
    else:
        report.add("niedrig", "DNS", "DNSSEC ist nicht aktiv",
                   "DNS-Antworten für die Domain sind nicht signiert und könnten unterwegs gefälscht werden.",
                   "DNSSEC beim Domain-Anbieter einschalten.", soa_cite)
    caa_cite = report.cite("dns", f"DNS-Abfrage {domain} (CAA)", base["CAA"].url)
    if section["caa"]:
        cas = sorted({m.group(1) for r in section["caa"] for m in [re.search(r'issue(?:wild)?\s+"?([^";\s]*)', r)] if m
                      and m.group(1)})
        report.add("ok", "DNS", "CAA legt die erlaubten Zertifizierungsstellen fest",
                   "Erlaubt: " + (", ".join(cas) if cas else "keine (Ausstellung gesperrt)"), cite=caa_cite)
    else:
        report.add("niedrig", "DNS", "Kein CAA-Eintrag",
                   "Jede Zertifizierungsstelle darf Zertifikate für die Domain ausstellen.",
                   "Mit einem CAA-Eintrag nur die genutzten Zertifizierungsstellen erlauben, z. B. "
                   "0 issue \"letsencrypt.org\".", caa_cite)

    report.sections["dns"] = section
    report.sections["mail"] = await _mail(http, resolver, domain, report, base, extra, sts, tlsrpt, receives_mail,
                                          null_mx)
    return section


async def _mail(http: OsintHttp, resolver: str, domain: str, report: Report, base: dict, dmarc_answer: dict,
                sts: dict, tlsrpt: dict, receives_mail: bool, null_mx: bool) -> dict:
    txt_cite = report.cite("dns", f"DNS-Abfrage {domain} (TXT, SPF)", base["TXT"].url)
    dmarc_cite = report.cite("dns", f"DNS-Abfrage _dmarc.{domain} (DMARC)", dmarc_answer["TXT"].url)
    spf_records = [r for r in base["TXT"].records if r.lower().startswith("v=spf1")]
    out: dict = {"receives_mail": receives_mail, "null_mx": null_mx, "spf": None, "dmarc": None,
                 "mta_sts": any(r.lower().startswith("v=stsv1") for r in sts["TXT"].records),
                 "tls_rpt": any(r.lower().startswith("v=tlsrptv1") for r in tlsrpt["TXT"].records)}
    sends_mail = receives_mail or bool(spf_records)

    if len(spf_records) > 1:
        report.add("hoch", "E-Mail", "Mehrere SPF-Einträge",
                   "Es gibt mehr als einen v=spf1-Eintrag. Empfänger werten SPF dann als Fehler (permerror).",
                   "Die Einträge zu einem einzigen zusammenführen.", txt_cite)
    if spf_records:
        spf = parse_spf(spf_records[0])
        total, problems = await spf_lookups(http, resolver, spf)
        spf["lookups_total"] = total
        out["spf"] = spf
        qualifier = spf["all"]
        if qualifier == "+":
            report.add("hoch", "E-Mail", "SPF erlaubt jedem Server, im Namen der Domain zu senden",
                       f"Der Eintrag endet mit +all: {spf['record']}", "+all durch -all oder ~all ersetzen.", txt_cite)
        elif qualifier == "?":
            report.add("mittel", "E-Mail", "SPF ist neutral (?all)",
                       "Fremde Server werden weder abgelehnt noch markiert.", "?all durch -all ersetzen.", txt_cite)
        elif qualifier is None and not spf["redirect"]:
            report.add("mittel", "E-Mail", "SPF ohne abschließende all-Regel",
                       f"Eintrag: {spf['record']}", "Den Eintrag mit -all abschließen.", txt_cite)
        elif qualifier == "~":
            report.add("info", "E-Mail", "SPF markiert fremde Server nur (~all)",
                       f"Eintrag: {spf['record']}. In Verbindung mit einer strengen DMARC-Richtlinie üblich.",
                       cite=txt_cite)
        else:
            report.add("ok", "E-Mail", "SPF ist streng eingestellt", f"Eintrag: {spf['record']}", cite=txt_cite)
        if total > SPF_LOOKUP_LIMIT:
            report.add("mittel", "E-Mail", f"SPF braucht {total} DNS-Abfragen (erlaubt sind 10)",
                       "Empfänger brechen die Prüfung dann ab – E-Mails können als Spam enden.",
                       "Nicht mehr genutzte include-Einträge entfernen oder zusammenfassen.", txt_cite)
        if spf["ptr"]:
            report.add("niedrig", "E-Mail", "SPF nutzt den veralteten ptr-Mechanismus",
                       "RFC 7208 rät davon ab.", "ptr durch ip4/ip6 oder include ersetzen.", txt_cite)
        for problem in problems[:3]:
            report.add("niedrig", "E-Mail", "SPF verweist auf einen Eintrag ohne SPF", problem, cite=txt_cite)
    elif sends_mail or not null_mx:
        report.add("mittel", "E-Mail", "Kein SPF-Eintrag",
                   "Es ist nicht festgelegt, welche Server E-Mails für die Domain senden dürfen. Absender lassen "
                   "sich leichter fälschen (Phishing, CEO-Betrug).",
                   "Einen SPF-Eintrag anlegen; für Domains ohne E-Mail-Versand: v=spf1 -all.", txt_cite)

    dmarc_records = [r for r in dmarc_answer["TXT"].records if r.lower().startswith("v=dmarc1")]
    if dmarc_records:
        tags = parse_tags(dmarc_records[0])
        policy = tags.get("p", "").lower()
        out["dmarc"] = {"record": dmarc_records[0], "policy": policy, "subdomain_policy": tags.get("sp", ""),
                        "pct": tags.get("pct", "100"), "rua": tags.get("rua", ""), "adkim": tags.get("adkim", "r"),
                        "aspf": tags.get("aspf", "r")}
        if policy == "reject":
            report.add("ok", "E-Mail", "DMARC weist gefälschte E-Mails ab (p=reject)", dmarc_records[0],
                       cite=dmarc_cite)
        elif policy == "quarantine":
            report.add("ok", "E-Mail", "DMARC schiebt gefälschte E-Mails in den Spam (p=quarantine)",
                       dmarc_records[0], "Nach einer Beobachtungszeit auf p=reject umstellen.", dmarc_cite)
        else:
            report.add("niedrig", "E-Mail", "DMARC beobachtet nur (p=none)",
                       "Gefälschte E-Mails werden zugestellt; die Richtlinie liefert lediglich Berichte.",
                       "Berichte auswerten und dann auf p=quarantine oder p=reject umstellen.", dmarc_cite)
        try:
            pct = int(out["dmarc"]["pct"])
        except ValueError:
            pct = 100
        if pct < 100 and policy in ("reject", "quarantine"):
            report.add("niedrig", "E-Mail", f"DMARC gilt nur für {pct} % der E-Mails",
                       "Der Rest wird behandelt, als gäbe es keine Richtlinie.", "pct=100 setzen.", dmarc_cite)
        if not out["dmarc"]["rua"]:
            report.add("info", "E-Mail", "DMARC ohne Berichtsadresse (rua)",
                       "Missbrauch der Domain bleibt so unbemerkt.", "rua=mailto:… ergänzen.", dmarc_cite)
    elif sends_mail or not null_mx:
        report.add("mittel", "E-Mail", "Keine DMARC-Richtlinie",
                   "Empfänger wissen nicht, wie sie mit gefälschten Absendern dieser Domain umgehen sollen.",
                   "Unter _dmarc einen Eintrag anlegen, z. B. v=DMARC1; p=quarantine; rua=mailto:dmarc@…",
                   dmarc_cite)

    if receives_mail:
        sts_cite = report.cite("dns", f"DNS-Abfrage _mta-sts.{domain} (MTA-STS)", sts["TXT"].url)
        if not out["mta_sts"]:
            report.add("niedrig", "E-Mail", "Kein MTA-STS",
                       "Eingehende E-Mails dürfen auf eine unverschlüsselte Zustellung zurückfallen.",
                       "MTA-STS (RFC 8461) einrichten, ergänzt um TLS-RPT für Berichte.", sts_cite)
        else:
            report.add("ok", "E-Mail", "MTA-STS ist eingerichtet", "Zustellung nur verschlüsselt.", cite=sts_cite)
    else:
        report.add("info", "E-Mail", "Die Domain empfängt keine E-Mails",
                   "Kein MX-Eintrag" + (" (Null-MX nach RFC 7505)" if null_mx else "") + ".",
                   "" if null_mx else "Für Domains ohne E-Mail: Null-MX, v=spf1 -all und DMARC p=reject setzen.",
                   report.cite("dns", f"DNS-Abfrage {domain} (MX)", base["MX"].url))
    return out
