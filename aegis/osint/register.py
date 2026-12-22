"""Handelsregister, Bundesanzeiger und Insolvenzbekanntmachungen über die OpenRegister-API.

Warum diese Quelle: Jede Firma hat dort eine eindeutige Kennung aus Registergericht und Registernummer
(z. B. ``DE-HRB-F1103-267645``). Ægis ordnet deshalb nie über den Namen allein zu – passen mehrere Firmen, wird
nichts geladen, sondern nachgefragt. So lassen sich gleichnamige Firmen nicht vermischen.

Rechtlicher Rahmen:
- Abgefragt wird ausschließlich die dokumentierte API (https://docs.openregister.de) mit dem Schlüssel, den ein
  Administrator in den Einstellungen hinterlegt. Der Schlüssel geht im Header ``Authorization: Bearer …`` mit.
- Die Inhalte stammen aus öffentlichen Registern (Handelsregister, Bundesanzeiger, Insolvenzbekanntmachungen).
- Von Personen übernimmt Ægis nur, was im Register zur Vertretung bzw. Beteiligung steht: Name, Funktion, Wohnort,
  Amtsbeginn/-ende. Vom Geburtsdatum bleibt nur das Jahr – ausschließlich, um Namensgleichheiten beim
  Sanktionsabgleich auszuschließen. Es wird nirgends angezeigt.
- Antworten werden zwölf Stunden zwischengespeichert; eine Wiederholung kostet in dieser Zeit kein Guthaben.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import re
from typing import Any
from urllib.parse import quote

from . import finance, names
from .net import OsintHttp
from .report import Report, german_date

API = "https://api.openregister.de/v1"
KEY_SETTING = "openregister_api_key"
DOCS = "https://docs.openregister.de"
COMPANY_ID = re.compile(r"^[A-Z]{2}-[A-Za-z]{2,4}-[A-Za-z0-9]{2,10}-[A-Za-z0-9]{1,12}$")
REGISTER_NO = re.compile(r"\b(HRB|HRA|PR|GnR|VR)\s*(\d{1,7})\s*([A-Z]{1,2})?\b", re.I)
STRONG_MATCH = 0.9

LEGAL_FORMS = {"ag": "AG", "eg": "eG", "ek": "e. K.", "ev": "e. V.", "ewiv": "EWIV", "foreign": "ausländische Rechtsform",
               "foundation": "Stiftung", "gbr": "GbR", "ggmbh": "gGmbH", "gmbh": "GmbH", "kg": "KG", "kgaa": "KGaA",
               "llp": "LLP", "municipal": "kommunaler Betrieb", "ohg": "OHG", "se": "SE", "ug": "UG (haftungsbeschränkt)",
               "unknown": ""}
STATUS = {"active": "aktiv", "inactive": "gelöscht/inaktiv", "liquidation": "in Liquidation"}
INSOLVENCY = {"preliminary": "vorläufiges Verfahren", "opened": "Verfahren eröffnet",
              "rejected_no_assets": "mangels Masse abgewiesen", "mass_insufficient": "Masseunzulänglichkeit",
              "plan_supervised": "Insolvenzplan in Überwachung", "lifted": "aufgehoben", "discontinued": "eingestellt",
              "discharge_pending": "Restschuldbefreiung offen", "discharge_granted": "Restschuldbefreiung erteilt",
              "discharge_denied": "Restschuldbefreiung versagt", "discharge_revoked": "Restschuldbefreiung widerrufen",
              "unknown": "Status unbekannt"}
INSOLVENCY_OPEN = {"preliminary", "opened", "mass_insufficient", "plan_supervised", "rejected_no_assets"}
MANAGING = {"DIRECTOR", "PERSONAL_LIABLE_DIRECTOR", "LIQUIDATOR", "OWNER", "PARTNER"}
# Länder, in denen Eigentümer kaum nachvollziehbar sind (kein öffentliches Register der wirtschaftlich Berechtigten)
OPAQUE = {"VG": "Britische Jungferninseln", "KY": "Kaimaninseln", "PA": "Panama", "SC": "Seychellen", "BZ": "Belize",
          "MH": "Marshallinseln", "BS": "Bahamas", "VU": "Vanuatu", "WS": "Samoa", "AI": "Anguilla", "BM": "Bermuda",
          "JE": "Jersey", "GG": "Guernsey", "IM": "Isle of Man", "MU": "Mauritius", "LI": "Liechtenstein",
          "AE": "Vereinigte Arabische Emirate", "HK": "Hongkong", "CY": "Zypern", "MT": "Malta", "GI": "Gibraltar",
          "KN": "St. Kitts und Nevis", "TC": "Turks- und Caicosinseln", "CW": "Curaçao"}
INDICATORS = {"revenue": "revenue", "net_income": "earnings", "equity": "equity", "balance_sheet_total": "total_assets",
              "liabilities": "liabilities", "cash": "cash"}


def configured(core) -> bool:
    return bool(core.get(KEY_SETTING))


def _date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _months_ago(value: Any, today: dt.date) -> float | None:
    date = _date(value)
    return None if date is None else (today - date).days / 30.44


def register_hint(text: str) -> tuple[str, str] | None:
    """„Polarstern GmbH HRB 98765“ → ("HRB", "98765")."""
    match = REGISTER_NO.search(text or "")
    return (match.group(1).upper().replace("GNR", "GnR"), match.group(2)) if match else None


def strip_hint(text: str) -> str:
    return " ".join(REGISTER_NO.sub(" ", text or "").replace(",", " ").split())


def candidate(item: dict, query: str = "") -> dict:
    address = item.get("address") or {}
    return {
        "id": str(item.get("company_id") or ""), "name": str(item.get("name") or "")[:160],
        "legal_form": LEGAL_FORMS.get(str(item.get("legal_form") or ""), ""),
        "register": f"{item.get('register_type') or ''} {item.get('register_number') or ''}".strip(),
        "register_type": str(item.get("register_type") or ""), "register_number": str(item.get("register_number") or ""),
        "court": str(item.get("register_court") or ""), "active": bool(item.get("active", True)),
        "city": str(address.get("city") or ""), "address": str(address.get("formatted_value") or ""),
        "purpose": str(item.get("purpose") or "")[:200],
        "match": names.match(query, str(item.get("name") or "")) if query else 0.0,
    }


def pick(candidates: list[dict], query: str, hint: tuple[str, str] | None = None, city: str = "") -> tuple[dict | None, bool]:
    """Wählt nur bei eindeutiger Zuordnung. Rückgabe: (Treffer, mehrdeutig)."""
    pool = [c for c in candidates if c["id"]]
    if hint:
        exact = [c for c in pool if c["register_type"].upper() == hint[0].upper()
                 and c["register_number"].lstrip("0") == hint[1].lstrip("0")]
        if len(exact) == 1:
            return exact[0], False
        pool = exact or pool
    strong = [c for c in pool if c["match"] >= STRONG_MATCH]
    if city:
        local = [c for c in strong if names.key(c["city"]) == names.key(city)]
        strong = local or strong
    if not strong:
        return None, False
    full = names.tokens(query, keep_legal=True)
    same = [c for c in strong if names.tokens(c["name"], keep_legal=True) == full]
    for group in (same, strong):
        active = [c for c in group if c["active"]]
        if len(active) == 1:
            return active[0], False
        if len(group) == 1:
            return group[0], False
        if group:
            return None, True
    return None, True


async def search(http: OsintHttp, key: str, query: str) -> list[dict]:
    """Namenssuche (ein Guthabenpunkt). Liefert Kandidaten mit Gericht, Nummer und Anschrift."""
    clean = strip_hint(query)
    data = await http.json("openregister", f"{API}/autocomplete/company", {"query": clean},
                           headers={"Authorization": f"Bearer {key}"}, ok=(200, 404))
    items = (data or {}).get("results") if isinstance(data, dict) else None
    found = [candidate(item, clean) for item in items or [] if isinstance(item, dict)]
    return sorted(found, key=lambda c: (-c["match"], not c["active"]))[:12]


def _person(entry: dict) -> dict:
    natural = entry.get("natural_person") or {}
    legal = entry.get("legal_person") or {}
    detail = entry.get("role_detail") or {}
    return {
        "id": str(entry.get("id") or entry.get("name") or "").lower(), "name": str(entry.get("name") or "").strip()[:120],
        "ref": str(entry.get("id") or ""),  # Kennung wie geliefert: Firmenkennung bzw. UUID der Person
        "kind": "organisation" if entry.get("type") == "legal_person" else "person",
        "role": str(detail.get("label_de") or entry.get("role") or "")[:80], "code": str(entry.get("role") or ""),
        "since": str(entry.get("start_date") or "")[:10], "until": str(entry.get("end_date") or "")[:10],
        "city": str(natural.get("city") or legal.get("city") or "")[:80],
        "country": str(legal.get("country") or natural.get("country") or "")[:2],
        "birth_year": str(natural.get("date_of_birth") or "")[:4],
    }


def _owner(entry: dict) -> dict:
    natural = entry.get("natural_person") or {}
    legal = entry.get("legal_person") or {}
    share = entry.get("percentage_share")
    return {
        "id": str(entry.get("id") or ""), "name": str(entry.get("name") or "").strip()[:120],
        "ref": str(entry.get("id") or ""),
        "kind": "organisation" if entry.get("type") == "legal_person" else "person",
        "relation": str((entry.get("role_detail") or {}).get("label_de") or "Gesellschafter")[:60],
        "share": round(float(share), 2) if isinstance(share, (int, float)) else None,
        "nominal": entry.get("nominal_share") if isinstance(entry.get("nominal_share"), (int, float)) else None,
        "city": str(natural.get("city") or legal.get("city") or "")[:80],
        "country": str(legal.get("country") or natural.get("country") or "")[:2].upper(),
        "since": str(entry.get("start") or "")[:10],
        "birth_year": str(natural.get("date_of_birth") or "")[:4],
    }


def _rows(indicators: list[dict]) -> list[dict]:
    """Kennzahlen je Geschäftsjahr; die API liefert Euro-Cent."""
    years: dict[int, dict] = {}
    for item in indicators or []:
        date = _date(item.get("date"))
        if date is None:
            continue
        row = years.setdefault(date.year, {"year": date.year, "date": date.isoformat(),
                                           "short_year": bool(item.get("short_year")), "employees": None,
                                           **{target: None for target in INDICATORS.values()}})
        for source, target in INDICATORS.items():
            if isinstance(item.get(source), (int, float)) and row[target] is None:
                row[target] = round(item[source] / 100, 2)
        if isinstance(item.get("employees"), (int, float)) and row["employees"] is None:
            row["employees"] = int(item["employees"])
    rows = [years[y] for y in sorted(years)]
    return [r for r in rows if any(r[k] is not None for k in (*INDICATORS.values(), "employees"))][-10:]


def parse(detail: dict, owners: Any = None, financials: Any = None) -> dict:
    """Reduziert die Antworten auf das, was die Prüfung braucht."""
    register = detail.get("register") or {}
    name = detail.get("name") or {}
    address = detail.get("address") or {}
    capital = detail.get("capital") or {}
    contact = detail.get("contact") or {}
    codes = ((detail.get("industry_codes") or {}).get("WZ2025") or [])
    primary = next((c for c in codes if c.get("primary")), codes[0] if codes else None)
    people = [_person(p) for p in detail.get("representation") or [] if p.get("name")]
    fin = financials if isinstance(financials, dict) else {}
    indicators = list(fin.get("indicators") or []) + list(detail.get("indicators") or [])
    reports = []
    for item in fin.get("reports") or []:
        end, published = _date(item.get("report_end_date")), _date(item.get("published_at"))
        if end is None:
            continue
        auditor = item.get("auditor") or {}
        reports.append({"year": end.year, "end": end.isoformat(), "published": published.isoformat() if published else "",
                        "consolidated": bool(item.get("consolidated")), "auditor": str(auditor.get("name") or "")[:120],
                        "delay_months": round((published - end).days / 30.44, 1) if published else None})
    reports.sort(key=lambda r: (r["end"], r["published"]))
    own = owners if isinstance(owners, dict) else {}
    estimates = {k: {"value": round(v["value"] / (1 if k == "employees" else 100)), "confidence": v.get("confidence", ""),
                     "year": str(v.get("date") or "")[:4]}
                 for k, v in ((fin.get("estimates") or detail.get("estimates") or {}).items())
                 if isinstance(v, dict) and isinstance(v.get("value"), (int, float))}
    court = str(register.get("register_court") or "")
    number = f"{register.get('register_type') or ''} {register.get('register_number') or ''}".strip()
    return {
        "id": str(detail.get("id") or register.get("company_id") or ""),
        "name": str(name.get("name") or "")[:160],
        "legal_form": str(detail.get("legal_form") or ""),
        "legal_form_label": LEGAL_FORMS.get(str(detail.get("legal_form") or ""), ""),
        "status": str(detail.get("status") or ""), "status_label": STATUS.get(str(detail.get("status") or ""), ""),
        "court": court, "register_type": str(register.get("register_type") or ""),
        "register_number": str(register.get("register_number") or ""),
        "register": f"{number}, Amtsgericht {court}" if court else number,
        "address": str(address.get("formatted_value") or ""), "street": str(address.get("street") or ""),
        "postal_code": str(address.get("postal_code") or ""), "city": str(address.get("city") or ""),
        "country": str(address.get("country") or ""), "care_of": str(address.get("extra") or ""),
        "incorporated": str(detail.get("incorporated_at") or "")[:10],
        "terminated": str(detail.get("terminated_at") or "")[:10],
        "purpose": str((detail.get("purpose") or {}).get("purpose") or "")[:700],
        "capital": capital.get("amount") if isinstance(capital.get("amount"), (int, float)) else None,
        "currency": str(capital.get("currency") or "EUR"),
        "lei": str(detail.get("lei") or ""), "website": str(contact.get("website_url") or ""),
        "vat_id": str(contact.get("vat_id") or ""),
        "industry": f"{primary['code']} {primary['label_de']}" if primary else "",
        "names": [{"name": str(n.get("name") or ""), "since": str(n.get("start_date") or "")[:10]}
                  for n in detail.get("names") or [] if n.get("name")][-8:],
        "addresses": [{"address": str(a.get("formatted_value") or ""), "city": str(a.get("city") or ""),
                       "since": str(a.get("start_date") or "")[:10]} for a in detail.get("addresses") or []][-8:],
        "capitals": [{"amount": c.get("amount"), "since": str(c.get("start_date") or "")[:10]}
                     for c in detail.get("capitals") or [] if isinstance(c.get("amount"), (int, float))][-8:],
        "purposes": [str(p.get("start_date") or "")[:10] for p in detail.get("purposes") or []][-8:],
        "management": [p for p in people if not p["until"]][:20],
        "former_management": sorted([p for p in people if p["until"]], key=lambda p: p["until"], reverse=True)[:20],
        "representation_rule": str(detail.get("representation_rule") or "")[:300],
        "owners": [_owner(o) for o in own.get("owners") or [] if o.get("name")][:30],
        "owners_known": bool(own.get("owners")), "owners_best_available": bool(own.get("best_available")),
        "financials": _rows(indicators), "reports": reports[-10:],
        "auditor": next((r["auditor"] for r in reversed(reports) if r["auditor"]), ""),
        "estimates": estimates,
        "insolvencies": [{"status": str(i.get("current_status") or ""),
                          "status_label": INSOLVENCY.get(str(i.get("current_status") or ""), ""),
                          "court": str(i.get("court") or ""), "case_number": str(i.get("case_number") or ""),
                          "opened": str(i.get("opened_at") or "")[:10], "closed": str(i.get("closed_at") or "")[:10],
                          "open": str(i.get("current_status") or "") in INSOLVENCY_OPEN and not i.get("closed_at")}
                         for i in detail.get("insolvencies") or []][:6],
        "merged_into": str((detail.get("merged_into") or {}).get("name") or ""),
        "acquisitions": [str(a.get("name") or "") for a in detail.get("acquisitions") or [] if a.get("name")][:8],
        "profit_transfer": str((detail.get("profit_transfer_agreement") or {}).get("name") or ""),
        "documents": [{"type": str(d.get("type") or ""), "date": str(d.get("date") or "")[:10]}
                      for d in detail.get("documents") or []][:12],
        "url": f"{API}/company/{quote(str(detail.get('id') or ''))}",
    }


async def fetch(http: OsintHttp, key: str, company_id: str, with_financials: bool = True) -> dict | None:
    headers = {"Authorization": f"Bearer {key}"}
    base = f"{API}/company/{quote(company_id)}"

    async def get(url: str) -> Any:
        return await http.json("openregister", url, headers=headers, ok=(200, 404))

    detail = await get(base)
    if not isinstance(detail, dict) or not detail.get("id"):
        return None
    form = str(detail.get("legal_form") or "")
    owners_url = f"{base}/owners" + ("?best_available=true" if form in ("ag", "se", "kgaa") else "")
    jobs = [get(owners_url)] + ([get(f"{base}/financials")] if with_financials else [])
    answers = await asyncio.gather(*jobs, return_exceptions=True)
    owners = answers[0] if not isinstance(answers[0], BaseException) else None
    financials = answers[1] if len(answers) > 1 and not isinstance(answers[1], BaseException) else None
    return parse(detail, owners, financials)


def _within(dates: list[dt.date], days: int) -> bool:
    return bool(dates) and (max(dates) - min(dates)).days <= days


def evaluate(data: dict, report: Report, cite: int, today: dt.date | None = None) -> None:
    """Befunde, Eckdaten und Graph aus dem Registerauszug."""
    today = today or dt.date.today()
    report.sections["register"] = {"configured": True, "found": True, **data}
    report.fact("Firma laut Register", data["name"], cite)
    report.fact("Handelsregister", data["register"], cite)
    if data["address"]:
        report.fact("Sitz laut Register", data["address"], cite)
    if data["incorporated"]:
        report.fact("Eingetragen seit", german_date(data["incorporated"]), cite)
    if data["capital"] is not None:
        report.fact("Stamm-/Grundkapital", finance.money(data["capital"], data["currency"]), cite)
    if data["industry"]:
        report.fact("Branche (WZ)", data["industry"], cite)
    if data["management"]:
        report.fact("Vertretung", ", ".join(f"{p['name']} ({p['role']})" for p in data["management"][:4]), cite)
    if data["owners"]:
        report.fact("Gesellschafter", ", ".join(
            f"{o['name']}" + (f" {finance.de(o['share'], 1)} %" if o["share"] is not None else "")
            for o in data["owners"][:4]) + (f" und {len(data['owners']) - 4} weitere" if len(data["owners"]) > 4 else ""),
                    cite)

    root = report.root or report.node(f"reg:{data['id']}", data["name"], "company", data["address"])
    for person in data["management"][:8]:
        node = report.node_for(person["name"]) or report.node(
            f"regp:{person['id']}", person["name"], "company" if person["kind"] == "organisation" else "person",
            person["role"])
        report.edge(node, root, person["role"] or "Vertretung")
    for owner in data["owners"][:8]:
        node = report.node_for(owner["name"]) or report.node(
            f"rego:{(owner['id'] or owner['name']).lower()}", owner["name"],
            "company" if owner["kind"] == "organisation" else "person",
            f"{owner['relation']}" + (f", {finance.de(owner['share'], 1)} %" if owner["share"] is not None else ""))
        report.edge(node, root, f"hält {finance.de(owner['share'], 1)} %" if owner["share"] is not None else "beteiligt")

    # --- Bestand der Gesellschaft ---
    if data["status"] == "liquidation":
        report.add("hoch", "Register", "Gesellschaft ist in Liquidation",
                   "Das Register führt die Firma als aufgelöst; sie wird abgewickelt.",
                   "Keine neuen Verpflichtungen eingehen; offene Forderungen sofort anmelden.", cite)
    elif data["status"] == "inactive" or data["terminated"]:
        report.add("hoch", "Register", "Gesellschaft ist im Register gelöscht",
                   f"Status „{data['status_label'] or 'inaktiv'}“"
                   + (f", beendet am {german_date(data['terminated'])}" if data["terminated"] else "") + ".",
                   "Wer unter diesem Namen auftritt, handelt nicht mehr für eine eingetragene Gesellschaft – "
                   "Identität des Ansprechpartners prüfen.", cite)
    else:
        report.add("ok", "Register", "Im Handelsregister eingetragen und aktiv",
                   f"{data['name']}, {data['register']}"
                   + (f", eingetragen seit {german_date(data['incorporated'])}" if data["incorporated"] else "") + ".",
                   cite=cite)
    if data["merged_into"]:
        report.add("hoch", "Register", f"Verschmolzen auf {data['merged_into']}",
                   "Die Gesellschaft besteht als eigener Rechtsträger nicht mehr.",
                   "Verträge mit dem aufnehmenden Rechtsträger führen.", cite)
    for case in data["insolvencies"]:
        label = f"{case['status_label'] or case['status']} – {case['court']} {case['case_number']}".strip()
        if case["open"]:
            report.add("hoch", "Insolvenz", "Insolvenzverfahren", label
                       + (f", eröffnet {german_date(case['opened'])}" if case["opened"] else "") + ".",
                       "Lieferungen nur gegen Vorkasse; Forderungen beim Insolvenzverwalter anmelden.", cite)
        else:
            report.add("mittel", "Insolvenz", "Früheres Insolvenzverfahren", label
                       + (f", beendet {german_date(case['closed'])}" if case["closed"] else "") + ".",
                       "Aktuelle Bonität gesondert prüfen.", cite)
    if not data["insolvencies"]:
        report.add("ok", "Insolvenz", "Kein Insolvenzverfahren bekannt",
                   "In den Insolvenzbekanntmachungen ist zu dieser Registernummer nichts verzeichnet.", cite=cite)

    # --- Alter und Unruhe im Register ---
    age = _months_ago(data["incorporated"], today)
    if age is not None and age < 12:
        report.add("mittel" if age < 6 else "niedrig", "Register", "Sehr junges Unternehmen",
                   f"Eingetragen am {german_date(data['incorporated'])} – vor {max(1, round(age))} Monaten. "
                   "Es gibt noch keinen veröffentlichten Jahresabschluss.",
                   "Referenzen einholen; bei größeren Aufträgen Vorkasse oder Sicherheiten vereinbaren.", cite)
    moves = [a for a in data["addresses"][1:] if (_months_ago(a["since"], today) or 999) <= 36]
    if len(moves) >= 2:
        report.add("mittel" if len(moves) >= 3 else "niedrig", "Register",
                   f"{len(moves)} Sitz- oder Adresswechsel in drei Jahren",
                   " → ".join(f"{a['address'] or a['city']} (ab {german_date(a['since'])})" for a in data["addresses"][-4:]),
                   "Häufige Umzüge erschweren die Zustellung und können auf Ausweichen vor Gläubigern hindeuten – "
                   "Grund erfragen.", cite)
    renames = [n for n in data["names"][1:] if (_months_ago(n["since"], today) or 999) <= 36]
    if renames:
        report.add("mittel" if len(renames) >= 2 else "niedrig", "Register",
                   "Firma mehrfach umbenannt" if len(renames) >= 2 else "Firma umbenannt",
                   " → ".join(f"{n['name']} (ab {german_date(n['since'])})" for n in data["names"][-4:]),
                   "Auch unter den früheren Namen nach Presse, Bewertungen und Verfahren suchen.", cite)
    if data["care_of"] or re.search(r"\bc/o\b", data["address"], re.I):
        report.add("niedrig", "Register", "Sitz ist eine c/o-Adresse",
                   f"{data['address']}" + (f" ({data['care_of']})" if data["care_of"] else "")
                   + ". Die Firma hat dort vermutlich keine eigenen Räume.",
                   "Tatsächlichen Betriebsort und einen Ansprechpartner vor Ort erfragen.", cite)

    # --- Vertretung ---
    managers = [p for p in data["management"] if p["code"] in MANAGING]
    if not managers and data["status"] == "active":
        report.add("mittel", "Vertretung", "Keine aktuelle Geschäftsführung im Register",
                   "Im Auszug steht niemand, der die Gesellschaft vertreten darf.",
                   "Vertretungsnachweis verlangen, bevor Verträge geschlossen werden.", cite)
    changes = [p for p in data["management"] if p["code"] in MANAGING and (_months_ago(p["since"], today) or 999) <= 24]
    changes += [p for p in data["former_management"] if p["code"] in MANAGING
                and (_months_ago(p["until"], today) or 999) <= 24]
    if len(changes) >= 3:
        report.add("mittel", "Vertretung", f"{len(changes)} Wechsel in der Geschäftsführung in zwei Jahren",
                   "; ".join(f"{p['name']} ({'bis ' + german_date(p['until']) if p['until'] else 'seit ' + german_date(p['since'])})"
                             for p in changes[:6]),
                   "Häufige Wechsel an der Spitze sind ein Warnsignal für Streit oder wirtschaftliche Schieflage.", cite)
    fresh = [p for p in managers if (_months_ago(p["since"], today) or 999) <= 6]
    if managers and len(fresh) == len(managers) and (age or 0) > 24:
        report.add("niedrig", "Vertretung", "Geschäftsführung vollständig neu",
                   "Alle Vertretungsberechtigten sind seit weniger als sechs Monaten im Amt: "
                   + ", ".join(f"{p['name']} (seit {german_date(p['since'])})" for p in fresh[:4]) + ".",
                   "Bei Zahlungs- oder Kontoänderungen in dieser Phase besonders sorgfältig rückfragen.", cite)
    short = [p for p in data["former_management"] if p["code"] in MANAGING and _date(p["since"]) and _date(p["until"])
             and (_date(p["until"]) - _date(p["since"])).days < 183]
    if short:
        report.add("niedrig", "Vertretung", "Geschäftsführer nach wenigen Monaten wieder ausgeschieden",
                   ", ".join(f"{p['name']} ({german_date(p['since'])} – {german_date(p['until'])})" for p in short[:3]),
                   cite=cite)

    # --- Mantel-Muster: Name, Sitz, Geschäftsführung und Zweck fast gleichzeitig neu ---
    if (age or 0) > 36:
        recent = {
            "Name": [d for d in (_date(n["since"]) for n in data["names"][1:]) if d and (today - d).days <= 730],
            "Sitz": [d for d in (_date(a["since"]) for a in data["addresses"][1:]) if d and (today - d).days <= 730],
            "Geschäftsführung": [d for d in (_date(p["since"]) for p in managers) if d and (today - d).days <= 730],
            "Unternehmensgegenstand": [d for d in (_date(p) for p in data["purposes"][1:]) if d and (today - d).days <= 730],
        }
        hit = {k: max(v) for k, v in recent.items() if v}
        if len(hit) >= 3 and _within(list(hit.values()), 150):
            changed = ", ".join(f"{k} ({german_date(v.isoformat())})" for k, v in hit.items())
            report.add("hoch", "Register", "Muster eines Mantelkaufs",
                       f"Die seit {german_date(data['incorporated'])} bestehende Gesellschaft hat innerhalb weniger "
                       f"Monate gewechselt: {changed}. So werden alte Firmenmäntel übernommen, um Alter und Bonität "
                       "vorzutäuschen.",
                       "Das Alter der Firma nicht als Vertrauensbeweis werten. Neue Inhaber, tatsächliches Geschäft "
                       "und Referenzen prüfen; Vorkasse oder Sicherheiten verlangen.", cite)

    # --- Kapital ---
    amounts = [c["amount"] for c in data["capitals"]]
    if len(amounts) >= 2 and amounts[-1] < amounts[-2]:
        report.add("niedrig", "Kapital", "Kapital herabgesetzt",
                   f"{finance.money(amounts[-2], data['currency'])} → {finance.money(amounts[-1], data['currency'])} "
                   f"(ab {german_date(data['capitals'][-1]['since'])}).", cite=cite)
    if data["legal_form"] == "ug" and data["capital"] is not None and data["capital"] < 1000:
        report.add("niedrig", "Kapital", "Haftungskapital unter 1.000 €",
                   f"UG (haftungsbeschränkt) mit {finance.money(data['capital'], data['currency'])} Stammkapital.",
                   "Bei Aufträgen über Kleinbeträge hinaus Sicherheiten oder persönliche Bürgschaft erwägen.", cite)

    # --- Eigentümer ---
    owners = data["owners"]
    if owners:
        shares = [o["share"] for o in owners if o["share"] is not None]
        if shares and len(shares) == len(owners) and abs(sum(shares) - 100) > 1.5:
            report.add("niedrig", "Eigentümer", f"Anteile ergeben {finance.de(sum(shares), 1)} % statt 100 %",
                       "Die Gesellschafterliste ist unvollständig oder nicht aktuell.",
                       "Aktuelle Gesellschafterliste anfordern.", cite)
        opaque = [o for o in owners if o["kind"] == "organisation" and o["country"] in OPAQUE]
        if opaque:
            report.add("mittel", "Eigentümer", "Gesellschafter in schwer durchschaubarer Rechtsordnung",
                       "; ".join(f"{o['name']} ({OPAQUE[o['country']]}"
                                 + (f", {finance.de(o['share'], 1)} %" if o["share"] is not None else "") + ")"
                                 for o in opaque[:4]) + ". Wer dahintersteht, ist dort nicht öffentlich einsehbar.",
                       "Wirtschaftlich Berechtigte erfragen und im Transparenzregister abgleichen.", cite)
        foreign = [o for o in owners if o["kind"] == "organisation" and o["country"] and o["country"] != "DE"
                   and o["country"] not in OPAQUE]
        if foreign:
            report.add("info", "Eigentümer", "Ausländische Gesellschafter",
                       ", ".join(f"{o['name']} ({o['country']})" for o in foreign[:4]), cite=cite)
        if data["owners_best_available"]:
            report.add("info", "Eigentümer", "Aktionärsangaben können veraltet sein",
                       "Bei Aktiengesellschaften steht der Aktionärskreis nicht im Handelsregister; gezeigt wird der "
                       "beste verfügbare Stand.", cite=cite)
    elif data["status"] == "active" and data["legal_form"] in ("gmbh", "ug", "ggmbh"):
        report.add("info", "Eigentümer", "Keine Gesellschafterliste abrufbar",
                   "Für diese Gesellschaft liegt keine ausgewertete Gesellschafterliste vor.",
                   "Liste beim Unternehmen oder im Registerportal anfordern.", cite)
    if data["profit_transfer"]:
        report.add("info", "Eigentümer", "Ergebnisabführungsvertrag",
                   f"Gewinne und Verluste gehen an {data['profit_transfer']}. Die eigene Bilanz sagt deshalb wenig "
                   "über die Tragfähigkeit – maßgeblich ist die Obergesellschaft.", cite=cite)

    # --- Offenlegung ---
    late = [r for r in data["reports"] if r["delay_months"] is not None and r["delay_months"] > 13]
    if late:
        report.add("mittel" if len(late) >= 2 else "niedrig", "Offenlegung",
                   "Jahresabschluss verspätet offengelegt" + (f" ({len(late)}-mal)" if len(late) > 1 else ""),
                   "; ".join(f"Abschluss {r['year']} erst nach {finance.de(r['delay_months'])} Monaten "
                             f"({german_date(r['published'])})" for r in late[-3:])
                   + ". Die Frist beträgt zwölf Monate (§ 325 HGB).",
                   "Verspätete Offenlegung ist ein Frühwarnzeichen – aktuelle Zahlen direkt anfordern.", cite)
    auditors = list(dict.fromkeys(r["auditor"] for r in data["reports"] if r["auditor"]))
    if len(auditors) >= 3:
        report.add("niedrig", "Offenlegung", f"{len(auditors)} verschiedene Abschlussprüfer",
                   ", ".join(auditors[-4:]) + ". Häufige Prüferwechsel können auf Meinungsverschiedenheiten über die "
                   "Bilanzierung hindeuten.", cite=cite)
    if any(r.get("short_year") for r in data["financials"][-2:]):
        report.add("info", "Offenlegung", "Rumpfgeschäftsjahr",
                   "Eines der letzten Geschäftsjahre war verkürzt – Jahreszahlen sind nicht direkt vergleichbar.",
                   cite=cite)
    if not data["financials"] and (age or 0) > 30 and data["legal_form"] in ("gmbh", "ug", "ag", "se", "kgaa", "ggmbh") \
            and data["status"] == "active":
        report.add("niedrig", "Offenlegung", "Keine veröffentlichten Bilanzkennzahlen",
                   "Trotz Offenlegungspflicht liegen keine ausgewerteten Abschlüsse vor.",
                   "Abschluss im Unternehmensregister suchen oder beim Unternehmen anfordern.", cite)
    finance.evaluate(data["financials"], report, cite, "EUR", "Bundesanzeiger", today)


def not_found(report: Report, name: str, candidates: list[dict], ambiguous: bool, cite: int | None) -> None:
    report.sections["register"] = {"configured": True, "found": False, "ambiguous": ambiguous,
                                   "candidates": candidates[:8], "query": name}
    if ambiguous:
        report.add("info", "Register", "Mehrere Firmen passen zu diesem Namen",
                   "Damit nichts vermischt wird, hat Ægis keine davon ausgewertet: "
                   + "; ".join(f"{c['name']} ({c['register']}, {c['court']}"
                               + ("" if c["active"] else ", gelöscht") + ")" for c in candidates[:5]) + ".",
                   "In der Liste die richtige Firma auswählen oder die Registernummer mit angeben, z. B. "
                   "„Name GmbH HRB 12345“.", cite)
    else:
        report.add("info", "Register", "Im Handelsregister nicht eindeutig gefunden",
                   f"Für „{name}“ gibt es keinen ausreichend ähnlichen Eintrag."
                   + (" Ähnlich: " + "; ".join(f"{c['name']} ({c['register']}, {c['court']})" for c in candidates[:3])
                      + "." if candidates else " Ausländische Firmen und nicht eingetragene Unternehmen fehlen dort."),
                   "Schreibweise und Rechtsform prüfen oder die Registernummer mit angeben.", cite)


async def investigate(http: OsintHttp, key: str, name: str, report: Report, company_id: str = "", city: str = "",
                      with_financials: bool = True) -> dict | None:
    """Sucht die Firma eindeutig, lädt den Auszug und bewertet ihn. Liefert den reduzierten Datensatz."""
    cite = None
    if not company_id:
        found = await search(http, key, name)
        cite = report.cite("openregister", f"Handelsregister-Suche „{strip_hint(name)}“",
                           f"{API}/autocomplete/company?query={quote(strip_hint(name))}")
        chosen, ambiguous = pick(found, strip_hint(name), register_hint(name), city)
        if chosen is None:
            not_found(report, strip_hint(name), found, ambiguous, cite)
            return None
        company_id = chosen["id"]
        others = [c for c in found if c["id"] != company_id and c["match"] >= 0.8]
        if others:
            report.sections["register_alternatives"] = others[:6]
    data = await fetch(http, key, company_id, with_financials)
    if data is None:
        not_found(report, name, [], False, cite)
        return None
    cite = report.cite("openregister", f"Registerauszug {data['name']} ({data['register']})", data["url"])
    evaluate(data, report, cite)
    report.charts += finance.chart_specs(data["name"], data["financials"], "EUR")
    return data
