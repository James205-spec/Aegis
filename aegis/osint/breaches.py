"""Bekannte Datenlecks eines Online-Dienstes – über die öffentliche Liste von Have I Been Pwned.

Abgefragt wird nur, ob der Dienst unter dieser Domain selbst gehackt wurde und welche Datenarten dabei
abgeflossen sind (öffentliche Breach-Liste, ohne Schlüssel). Einzelne E-Mail-Adressen werden nicht geprüft –
das erlaubt HIBP nur dem verifizierten Domaininhaber. Die Daten stehen unter CC BY 4.0 und werden mit Quelle
„Have I Been Pwned“ und Link ausgewiesen.
"""
from __future__ import annotations

import datetime as dt

from .net import OsintHttp
from .report import Report

API = "https://haveibeenpwned.com/api/v3/breaches"
ATTRIBUTION = "Have I Been Pwned (haveibeenpwned.com), CC BY 4.0"
DATA_CLASSES = {
    "Email addresses": "E-Mail-Adressen", "Passwords": "Passwörter", "Usernames": "Benutzernamen",
    "Names": "Namen", "Phone numbers": "Telefonnummern", "Physical addresses": "Postanschriften",
    "IP addresses": "IP-Adressen", "Dates of birth": "Geburtsdaten", "Genders": "Geschlecht",
    "Credit cards": "Kreditkarten", "Partial credit card data": "Teile von Kreditkartendaten",
    "Bank account numbers": "Kontonummern", "Purchases": "Käufe", "Geographic locations": "Standorte",
    "Job titles": "Berufsbezeichnungen", "Employers": "Arbeitgeber", "Security questions and answers":
    "Sicherheitsfragen", "Password hints": "Passwort-Hinweise", "Auth tokens": "Anmelde-Token",
    "Government issued IDs": "Ausweisnummern", "Passport numbers": "Passnummern", "Social media profiles":
    "Social-Media-Profile", "Device information": "Geräteinformationen", "Website activity": "Website-Aktivität",
}
SENSITIVE = {"Passwords", "Credit cards", "Partial credit card data", "Bank account numbers", "Auth tokens",
             "Government issued IDs", "Passport numbers", "Security questions and answers"}


def parse(items) -> list[dict]:
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not item.get("Name"):
            continue
        out.append({
            "name": str(item["Name"])[:80], "title": str(item.get("Title") or item["Name"])[:120],
            "domain": str(item.get("Domain") or "")[:120], "date": str(item.get("BreachDate") or "")[:10],
            "added": str(item.get("AddedDate") or "")[:10], "count": int(item.get("PwnCount") or 0),
            "data": [str(c) for c in (item.get("DataClasses") or [])][:20],
            "data_de": [DATA_CLASSES.get(str(c), str(c)) for c in (item.get("DataClasses") or [])][:20],
            "verified": bool(item.get("IsVerified", True)), "fabricated": bool(item.get("IsFabricated")),
            "spam": bool(item.get("IsSpamList")), "malware": bool(item.get("IsMalware")),
            "url": f"https://haveibeenpwned.com/PwnedWebsites#{item['Name']}",
        })  # Die HTML-Beschreibung wird bewusst nicht übernommen
    return sorted(out, key=lambda b: b["date"], reverse=True)


def _de(classes: list[str]) -> str:
    return ", ".join(DATA_CLASSES.get(c, c) for c in classes[:6]) + (" …" if len(classes) > 6 else "")


def _count(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f} Mio.".replace(".", ",")
    return f"{value:,}".replace(",", ".")


async def investigate(http: OsintHttp, domain: str, report: Report) -> list[dict]:
    data = await http.json("breaches", API, {"Domain": domain}, ok=(200, 404))
    found = parse(data)
    report.sections["breaches"] = {"domain": domain, "items": found, "attribution": ATTRIBUTION,
                                   "url": "https://haveibeenpwned.com/PwnedWebsites"}
    if not found:
        report.add("ok", "Datenlecks", "Kein bekanntes Datenleck dieses Dienstes",
                   f"Have I Been Pwned führt keinen Einbruch bei {domain}. Geprüft wird der Dienst selbst, nicht "
                   "einzelne E-Mail-Adressen.", cite=report.cite("breaches", f"HIBP: {domain}",
                                                                  f"https://haveibeenpwned.com/PwnedWebsites"))
        return found
    recent_limit = (dt.date.today() - dt.timedelta(days=3 * 365)).isoformat()
    for breach in found[:5]:
        cite = report.cite("breaches", f"Have I Been Pwned: {breach['title']}", breach["url"])
        sensitive = [c for c in breach["data"] if c in SENSITIVE]
        recent = breach["date"] >= recent_limit
        severity = "hoch" if recent and sensitive else "mittel" if recent or sensitive else "niedrig"
        note = " Laut HIBP nicht verifiziert." if not breach["verified"] else ""
        note += " Laut HIBP vermutlich gefälscht." if breach["fabricated"] else ""
        report.add(severity, "Datenlecks", f"Datenleck bei {breach['title']} ({breach['date'][:4]})",
                   f"{_count(breach['count'])} Konten betroffen, abgeflossen: {_de(breach['data'])}.{note}",
                   "Bei diesem Dienst genutzte Passwörter ändern und Mehr-Faktor-Anmeldung einschalten; mit gezielten "
                   "Phishing-Mails unter Bezug auf den Dienst rechnen." if sensitive else
                   "Mit gezielten Phishing-Mails unter Bezug auf den Dienst rechnen.", cite)
    report.fact("Bekannte Datenlecks", str(len(found)))
    return found
