"""Domain-Profil: Registrierung, DNS und E-Mail-Sicherheit, Zertifikate, Website, Archiv-Historie."""
from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
import re
from urllib.parse import quote, urlparse

from . import breaches, dns, rdap
from .net import OsintHttp, SourceDisabled, SourceError
from .report import Report, days_between, german_date, iso_date

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
BLOCKED_TLDS = {"local", "localhost", "internal", "intranet", "lan", "home", "corp", "arpa", "invalid", "test",
                "localdomain", "private"}
SENSITIVE = ("dev", "test", "staging", "stage", "intern", "intranet", "vpn", "admin", "backup", "jenkins", "gitlab",
             "git", "jira", "confluence", "grafana", "kibana", "db", "sql", "ftp", "remote", "citrix", "owa",
             "legacy", "old", "beta", "uat", "qa", "sandbox")
# Wer eine Domain für diese Zwecke prüft, prüft einen Dritten – junge Domains sind dann ein Warnsignal.
THIRD_PARTY_PURPOSES = {"lieferantenpruefung", "markenschutz", "sonstiges", "reputation"}


class InvalidTarget(ValueError):
    pass


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text.strip("[]"))
    except ValueError:
        return False
    return True


def normalize_domain(value: str) -> str:
    """Bereinigt Eingaben wie „https://www.Firma.de/kontakt“ oder „info@firma.de“ zu „firma.de“."""
    text = (value or "").strip().lower()
    if "@" in text and "://" not in text:
        text = text.rsplit("@", 1)[1]
    if "://" in text:
        text = urlparse(text).hostname or ""
    text = text.split("/", 1)[0].split("?", 1)[0].split(":", 1)[0].strip().strip(".")
    if text.startswith("www."):
        text = text[4:]
    if _is_ip(text):
        raise InvalidTarget("Das ist eine IP-Adresse – bitte die IP-Recherche verwenden.")
    try:
        ascii_name = text.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise InvalidTarget(f"„{value}“ ist kein gültiger Domainname.") from exc
    labels = ascii_name.split(".")
    if len(ascii_name) > 253 or len(labels) < 2 or not all(_LABEL.match(label) for label in labels):
        raise InvalidTarget(f"„{value}“ ist kein gültiger Domainname.")
    if labels[-1] in BLOCKED_TLDS or not re.match(r"^([a-z]{2,63}|xn--[a-z0-9-]+)$", labels[-1]):
        raise InvalidTarget("Interne oder reservierte Namen werden nicht recherchiert.")
    return ascii_name


def unicode_name(domain: str) -> str:
    try:
        return domain.encode("ascii").decode("idna")
    except UnicodeError:
        return domain


# --- Registrierung (RDAP) -----------------------------------------------------------
async def registration(http: OsintHttp, domain: str, report: Report, purpose: str) -> None:
    info, url = await rdap.lookup_domain(http, domain)
    if info is None:
        report.add("info", "Registrierung", "Keine Registrierungsdaten gefunden",
                   "Die Registry kennt die Domain nicht – sie ist vermutlich nicht registriert.",
                   cite=report.cite("rdap", f"RDAP-Abfrage {domain}", url))
        return
    cite = report.cite("rdap", f"RDAP-Registrierungsdaten {info['name'] or domain}", url)
    report.sections["registration"] = info
    report.fact("Registriert seit", german_date(info["registered"]), cite)
    report.fact("Läuft ab", german_date(info["expires"]), cite)
    report.fact("Registrar", info["registrar"], cite)
    if info["registrant_org"]:
        report.fact("Inhaber (Organisation)", info["registrant_org"], cite)
    root = f"domain:{domain}"
    if info["registrar"]:
        report.edge(root, report.node(f"org:{info['registrar'].lower()}", info["registrar"], "registrar"),
                    "registriert bei")
    if info["registrant_org"]:
        report.edge(report.node(f"org:{info['registrant_org'].lower()}", info["registrant_org"], "company"), root,
                    "Inhaber")

    age = days_between(info["registered"]) if info["registered"] else None
    if age is not None:
        if age < 90:
            third = purpose in THIRD_PARTY_PURPOSES
            report.add("mittel" if third else "info", "Registrierung", f"Sehr junge Domain ({age} Tage)",
                       f"Registriert am {german_date(info['registered'])}. Neu angelegte Domains sind ein typisches "
                       "Merkmal von Fake-Shops, Phishing und Rechnungsbetrug." if third else
                       f"Registriert am {german_date(info['registered'])}.",
                       "Identität des Gegenübers über einen zweiten Weg bestätigen (Rückruf über bekannte Nummer)."
                       if third else "", cite)
        elif age < 365 and purpose in THIRD_PARTY_PURPOSES:
            report.add("info", "Registrierung", "Domain jünger als ein Jahr",
                       f"Registriert am {german_date(info['registered'])}.", cite=cite)
    if info["expires"]:
        left = -(days_between(info["expires"]) or 0)
        if left < 0:
            report.add("hoch", "Registrierung", "Die Registrierung ist abgelaufen",
                       f"Ablaufdatum {german_date(info['expires'])}.", "Sofort beim Registrar verlängern.", cite)
        elif left < 30:
            report.add("hoch", "Registrierung", f"Domain läuft in {left} Tagen ab",
                       f"Ablaufdatum {german_date(info['expires'])}. Läuft sie aus, können Fremde sie registrieren "
                       "und E-Mails sowie Website übernehmen.", "Verlängerung und automatische Verlängerung prüfen.",
                       cite)
        elif left < 90:
            report.add("mittel", "Registrierung", f"Domain läuft in {left} Tagen ab",
                       f"Ablaufdatum {german_date(info['expires'])}.", "Automatische Verlängerung prüfen.", cite)
    status = info["status"]
    if any(s in status for s in ("redemption period", "pending delete")):
        report.add("hoch", "Registrierung", "Domain steht vor der Löschung", ", ".join(status), cite=cite)
    elif status and not any("transfer prohibited" in s for s in status):
        report.add("niedrig", "Registrierung", "Keine Transfersperre",
                   "Der Status enthält kein „client transfer prohibited“. Die Domain ließe sich leichter zu einem "
                   "anderen Registrar umziehen (Domain-Diebstahl).", "Transfersperre beim Registrar aktivieren.", cite)


# --- Zertifikatstransparenz -----------------------------------------------------------
def _issuer(name: str) -> str:
    match = re.search(r"O=([^,]+)", name or "")
    return (match.group(1) if match else (name or "")).strip().strip('"')


def _ct_rows_crtsh(data: list) -> list[dict]:
    rows = []
    for item in data[:6000]:
        names = {n.strip().lower().lstrip("*.") for n in str(item.get("name_value", "")).split("\n") if n.strip()}
        names.add(str(item.get("common_name", "")).strip().lower().lstrip("*."))
        rows.append({"names": names, "wildcard": "*." in str(item.get("name_value", "")),
                     "issuer": _issuer(item.get("issuer_name", "")),
                     "not_before": iso_date(item.get("not_before")), "not_after": iso_date(item.get("not_after"))})
    return rows


def _ct_rows_certspotter(data: list) -> list[dict]:
    rows = []
    for item in data[:6000]:
        issuer = item.get("issuer") or {}
        names = {str(n).lower().lstrip("*.") for n in item.get("dns_names") or []}
        rows.append({"names": names, "wildcard": any(str(n).startswith("*.") for n in item.get("dns_names") or []),
                     "issuer": issuer.get("friendly_name") or _issuer(issuer.get("name", "")),
                     "not_before": iso_date(item.get("not_before")), "not_after": iso_date(item.get("not_after"))})
    return rows


async def certificates(http: OsintHttp, domain: str, report: Report) -> None:
    url = f"https://crt.sh/?q={quote('%.' + domain)}&output=json"
    try:
        data = await http.json("ct", url, timeout=40)
        rows = _ct_rows_crtsh(data if isinstance(data, list) else [])
        cite = report.cite("ct", f"Zertifikatstransparenz-Log (crt.sh) für {domain}",
                           f"https://crt.sh/?q={quote('%.' + domain)}")
    except SourceError as first:
        if isinstance(first, SourceDisabled):
            raise
        url = f"https://api.certspotter.com/v1/issuances?domain={quote(domain)}&include_subdomains=true" \
              "&expand=dns_names&expand=issuer"
        try:
            data = await http.json("ct", url, timeout=30)
        except SourceError:
            raise first from None
        rows = _ct_rows_certspotter(data if isinstance(data, list) else [])
        cite = report.cite("ct", f"Zertifikatstransparenz (Cert Spotter) für {domain}", url)
    today = dt.date.today().isoformat()
    subdomains = sorted({n for r in rows for n in r["names"] if n.endswith("." + domain) and n != domain})
    apex = [r for r in rows if domain in r["names"]]
    valid = [r for r in rows if r["not_after"] >= today]
    issuers: dict[str, int] = {}
    for row in valid or rows:
        if row["issuer"]:
            issuers[row["issuer"]] = issuers.get(row["issuer"], 0) + 1
    first_seen = min((r["not_before"] for r in rows if r["not_before"]), default="")
    latest = max((r["not_after"] for r in apex if r["not_after"]), default="")
    report.sections["certificates"] = {
        "total": len(rows), "valid": len(valid), "subdomains": subdomains[:300], "subdomain_count": len(subdomains),
        "issuers": sorted(issuers.items(), key=lambda kv: -kv[1])[:6], "first_seen": first_seen,
        "latest_expiry": latest, "wildcard": any(r["wildcard"] for r in valid),
    }
    if not rows:
        report.add("info", "Zertifikate", "Keine Zertifikate in den Transparenz-Logs",
                   "Für die Domain wurde nie ein öffentliches TLS-Zertifikat ausgestellt.", cite=cite)
        return
    report.fact("Zertifikate (CT)", f"{len(rows)} insgesamt, {len(valid)} gültig", cite)
    report.fact("Subdomains (CT)", len(subdomains), cite)
    root = f"domain:{domain}"
    for issuer in list(issuers)[:2]:
        report.edge(root, report.node(f"ca:{issuer.lower()}", issuer, "ca"), "Zertifikate von")
    for name in subdomains[:10]:
        report.edge(root, report.node(f"domain:{name}", name, "subdomain"), "Subdomain")
    sensitive = [n for n in subdomains if any(re.search(rf"(^|[.-]){word}\d*([.-]|$)", n[: -len(domain) - 1])
                                              for word in SENSITIVE)]
    if sensitive:
        report.add("niedrig", "Zertifikate", f"{len(sensitive)} interne Systeme durch Zertifikate öffentlich bekannt",
                   "Zum Beispiel: " + ", ".join(sensitive[:6]) + ". Jedes öffentliche Zertifikat steht dauerhaft im "
                   "Transparenz-Log – Angreifer werten diese Logs gezielt aus.",
                   "Prüfen, ob diese Systeme aus dem Internet erreichbar sein müssen. Für rein interne Dienste eine "
                   "interne Zertifizierungsstelle oder ein Wildcard-Zertifikat verwenden.", cite)
    if latest:
        left = -(days_between(latest) or 0)
        if 0 <= left < 14:
            report.add("mittel", "Zertifikate", f"Neuestes Zertifikat läuft in {left} Tagen ab",
                       f"Laut Transparenz-Log gültig bis {german_date(latest)}.",
                       "Automatische Verlängerung prüfen.", cite)


# --- Website ---------------------------------------------------------------------------
SECURITY_HEADERS = (
    ("strict-transport-security", "mittel", "HSTS fehlt",
     "Browser dürfen die Seite auch unverschlüsselt aufrufen (Angriffe im WLAN möglich).",
     "Strict-Transport-Security: max-age=31536000; includeSubDomains setzen."),
    ("content-security-policy", "niedrig", "Content-Security-Policy fehlt",
     "Ohne CSP richten eingeschleuste Skripte (XSS) mehr Schaden an.", "Eine Content-Security-Policy definieren."),
    ("x-content-type-options", "niedrig", "X-Content-Type-Options fehlt",
     "Browser könnten Dateien als ausführbaren Inhalt deuten.", "X-Content-Type-Options: nosniff setzen."),
    ("referrer-policy", "info", "Referrer-Policy fehlt",
     "Vollständige Adressen können an fremde Seiten weitergegeben werden.",
     "Referrer-Policy: strict-origin-when-cross-origin setzen."),
)


def parse_security_txt(text: str) -> dict:
    fields: dict[str, list[str]] = {}
    for line in text.splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            key, value = line.split(":", 1)
            fields.setdefault(key.strip().lower(), []).append(value.strip())
    return {"contact": fields.get("contact", []), "expires": (fields.get("expires") or [""])[0],
            "policy": (fields.get("policy") or [""])[0], "languages": (fields.get("preferred-languages") or [""])[0]}


async def website(http: OsintHttp, domain: str, report: Report) -> None:
    response, start_url = None, ""
    errors = []
    for candidate in (f"https://{domain}/", f"https://www.{domain}/"):
        try:
            response = await http.get("web", candidate, allow_any_public=True, max_redirects=4,
                                      ok=tuple(range(200, 500)), timeout=15)
            start_url = candidate
            break
        except SourceDisabled:
            raise
        except SourceError as exc:
            errors.append(str(exc))
    if response is None:
        report.add("mittel", "Website", "Website per HTTPS nicht erreichbar",
                   "Weder die Domain noch www. antworten verschlüsselt. " + (errors[0] if errors else ""),
                   "Prüfen, ob ein gültiges Zertifikat eingerichtet ist.")
        report.sections["web"] = {"reachable": False}
        return
    final = str(response.url)
    cite = report.cite("web", f"Website {urlparse(final).hostname}", final)
    headers = {k.lower(): v for k, v in response.headers.items()}
    body = response.text[:400_000] if "html" in headers.get("content-type", "") else ""
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
    generator = re.search(r'(?is)<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', body)
    section = {"reachable": True, "url": final, "status": response.status_code,
               "title": re.sub(r"\s+", " ", title.group(1)).strip()[:160] if title else "",
               "server": headers.get("server", ""), "powered_by": headers.get("x-powered-by", ""),
               "generator": generator.group(1).strip()[:80] if generator else "",
               "headers": {k: headers.get(k, "") for k in ("strict-transport-security", "content-security-policy",
                                                            "x-frame-options", "x-content-type-options",
                                                            "referrer-policy", "permissions-policy")}}
    report.fact("Website", section["title"] or final, cite)
    if response.status_code >= 400:
        report.add("info", "Website", f"Startseite antwortet mit Status {response.status_code}", final, cite=cite)
    for header, severity, title_text, detail, advice in SECURITY_HEADERS:
        if not headers.get(header):
            report.add(severity, "Website", title_text, detail, advice, cite)
    if not headers.get("x-frame-options") and "frame-ancestors" not in headers.get("content-security-policy", ""):
        report.add("niedrig", "Website", "Schutz vor Einbettung fehlt (Clickjacking)",
                   "Weder X-Frame-Options noch frame-ancestors sind gesetzt.",
                   "X-Frame-Options: SAMEORIGIN oder CSP frame-ancestors 'self' setzen.", cite)
    versioned = [v for v in (section["server"], section["powered_by"], section["generator"]) if re.search(r"\d+\.\d+", v)]
    if versioned:
        report.add("niedrig", "Website", "Software-Versionen öffentlich sichtbar", ", ".join(versioned),
                   "Versionsangaben in Server-Header und Generator-Tag entfernen – sie erleichtern gezielte Angriffe.",
                   cite)
    cookies = response.headers.get_list("set-cookie") if hasattr(response.headers, "get_list") else []
    insecure = [c.split("=", 1)[0] for c in cookies if "secure" not in c.lower()]
    if insecure:
        report.add("niedrig", "Website", "Cookies ohne Secure-Merkmal", ", ".join(insecure[:5]),
                   "Cookies mit Secure (und möglichst HttpOnly, SameSite) setzen.", cite)

    try:  # Leitet die unverschlüsselte Adresse auf HTTPS um?
        plain = await http.get("web", f"http://{urlparse(start_url).hostname}/", allow_any_public=True,
                               ok=tuple(range(200, 600)), timeout=10)
        location = plain.headers.get("location", "")
        section["http_redirects_to_https"] = plain.status_code in (301, 302, 307, 308) and location.startswith("https://")
        if not section["http_redirects_to_https"]:
            report.add("mittel", "Website", "Keine Weiterleitung von HTTP auf HTTPS",
                       f"http://{urlparse(start_url).hostname}/ antwortet mit Status {plain.status_code}.",
                       "Alle unverschlüsselten Aufrufe dauerhaft (301) auf HTTPS umleiten.", cite)
    except SourceError:
        section["http_redirects_to_https"] = None

    sec_url = f"https://{urlparse(final).hostname}/.well-known/security.txt"
    try:
        sec = await http.get("web", sec_url, allow_any_public=True, ok=tuple(range(200, 600)), timeout=10)
        found = sec.status_code == 200 and "contact:" in sec.text[:20000].lower()
    except SourceError:
        found, sec = False, None
    if found and sec is not None:
        info = parse_security_txt(sec.text[:20000])
        section["security_txt"] = info
        sec_cite = report.cite("web", "security.txt", sec_url)
        expires = iso_date(info["expires"])
        if expires and expires < dt.date.today().isoformat():
            report.add("niedrig", "Website", "security.txt ist abgelaufen", f"Expires: {info['expires']}",
                       "Datum in security.txt erneuern.", sec_cite)
        else:
            report.add("ok", "Website", "security.txt vorhanden", "Kontakt für Sicherheitsmeldungen: "
                       + ", ".join(info["contact"][:2]), cite=sec_cite)
    else:
        section["security_txt"] = None
        report.add("info", "Website", "Keine security.txt",
                   "Wer eine Sicherheitslücke findet, weiß nicht, wem er sie melden soll.",
                   "Eine security.txt nach RFC 9116 unter /.well-known/ veröffentlichen.", cite)
    report.sections["web"] = section


# --- Archiv ----------------------------------------------------------------------------
async def archive(http: OsintHttp, domain: str, report: Report, purpose: str) -> None:
    url = (f"https://web.archive.org/cdx/search/cdx?url={quote(domain)}&output=json&fl=timestamp,statuscode"
           "&collapse=timestamp:6&limit=3000")
    data = await http.json("archive", url, timeout=40)
    rows = [r for r in (data or [])[1:] if isinstance(r, list) and r and str(r[0]).isdigit()]
    cite = report.cite("archive", f"Internet Archive: Aufnahmen von {domain}",
                       f"https://web.archive.org/web/*/{domain}")
    if not rows:
        report.sections["archive"] = {"snapshots": 0}
        report.add("info" if purpose not in THIRD_PARTY_PURPOSES else "niedrig", "Archiv",
                   "Die Website wurde nie archiviert",
                   "Das Internet Archive kennt keine Aufnahme – die Seite ist neu oder kaum verlinkt.", cite=cite)
        return
    stamps = sorted(str(r[0]) for r in rows)
    first, last = stamps[0], stamps[-1]
    years: dict[str, int] = {}
    for stamp in stamps:
        years[stamp[:4]] = years.get(stamp[:4], 0) + 1
    first_iso = f"{first[:4]}-{first[4:6]}-{first[6:8] or '01'}"
    report.sections["archive"] = {"snapshots": len(stamps), "first": first_iso,
                                  "last": f"{last[:4]}-{last[4:6]}-{last[6:8] or '01'}", "years": years}
    report.fact("Erste Archivaufnahme", german_date(first_iso), cite)
    report.timeline = {"title": f"Archivierte Monate je Jahr ({domain})", "unit": "Monate",
                       "points": [{"label": y, "value": n} for y, n in sorted(years.items())]}
    age = days_between(first_iso)
    if age is not None and age < 180 and purpose in THIRD_PARTY_PURPOSES:
        report.add("mittel", "Archiv", "Website erst seit kurzem online",
                   f"Erste Aufnahme im Internet Archive: {german_date(first_iso)}.",
                   "Bei Geschäftspartnern ohne Vorgeschichte Referenzen und Registerauszug anfordern.", cite)


# --- Gesamtablauf ----------------------------------------------------------------------
async def investigate(http: OsintHttp, domain: str, report: Report, purpose: str, resolver: str = "google",
                      progress=None) -> None:
    async def guarded(name: str, source: str, coro) -> None:
        try:
            await coro
        except SourceDisabled as exc:
            report.error(source, str(exc))
        except SourceError as exc:
            report.error(source, str(exc))
        finally:
            if progress:
                progress(name)

    report.node(f"domain:{domain}", unicode_name(domain), "domain", "Untersuchte Domain")
    await asyncio.gather(
        guarded("dns", "dns", dns.profile(http, resolver, domain, report)),
        guarded("registration", "rdap", registration(http, domain, report, purpose)),
        guarded("certificates", "ct", certificates(http, domain, report)),
        guarded("web", "web", website(http, domain, report)),
        guarded("archive", "archive", archive(http, domain, report, purpose)),
        guarded("breaches", "breaches", breaches.investigate(http, domain, report)),
    )
