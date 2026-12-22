"""Nachrecherche: Was die Firmenprüfung findet, wird weiterverfolgt – wer steht dahinter, wo sind die Beteiligten
sonst noch tätig, wer sitzt an derselben Anschrift?

Eine einzelne Firma sagt wenig. Auffällig wird es oft erst eine Ebene weiter:
- **Eigentümerkette:** Gehört die Firma einer anderen Gesellschaft, liest Ægis auch deren Registerauszug – bis zu
  den natürlichen Personen dahinter (durchgerechnete Anteile). Jeder neue Name läuft gegen die Sanktionslisten.
- **Beteiligte Personen:** Für Geschäftsführung und wesentliche Gesellschafter fragt Ægis das Register nach deren
  weiteren Funktionen und Beteiligungen. Viele Mandate, kurze Amtszeiten oder frühere Firmen mit Insolvenz sind
  Hinweise, die im Auszug der geprüften Firma nicht stehen.
- **Gleiche Anschrift:** Firmen, die laut Register an derselben Anschrift sitzen (Büroservice, Firmengeflecht).

Rechtlicher Rahmen: ausschließlich Handelsregisterdaten über die dokumentierte OpenRegister-API – also Angaben, die
Personen in ihrer geschäftlichen Rolle veröffentlichen müssen. Keine Privatanschriften, vom Geburtsdatum bleibt nur
das Jahr (zur Unterscheidung gleichnamiger Personen), nichts aus sozialen Netzwerken. Die Tiefe legt ein
Administrator fest (``osint_followup``), weil jeder weitere Auszug Abfragepunkte kostet.
"""
from __future__ import annotations

import logging
from typing import Any

from . import finance, names, register, sanctions
from .net import OsintHttp, SourceError
from .report import Report, german_date

log = logging.getLogger("aegis.osint")

DEPTHS = {"aus": "Aus", "normal": "Normal", "gruendlich": "Gründlich"}
# (Eigentümer-Auszüge, Ebenen, Personen, weitere Firmen der Personen im Detail, gleiche Anschrift)
LIMITS = {"normal": {"owners": 2, "levels": 1, "people": 2, "others": 0, "address": True},
          "gruendlich": {"owners": 5, "levels": 2, "people": 4, "others": 4, "address": True}}
CHILD_CHECKS = {"aus": 0, "normal": 2, "gruendlich": 4}  # Firmenprüfungen nach einer Personenprüfung


def depth(core) -> str:
    value = core.get("osint_followup")
    return value if value in DEPTHS else "normal"


def child_checks(core) -> int:
    return CHILD_CHECKS[depth(core)]


def _street_key(street: str) -> str:
    tokens = [t + "asse" if t.endswith("str") else t for t in names.tokens(street or "", keep_legal=True)]
    return " ".join(tokens)


def _share(value) -> str:
    return f"{round(float(value), 1):g} %".replace(".", ",") if value is not None else "Anteil unbekannt"


async def _fetch(http: OsintHttp, key: str, company_id: str, cache: dict, report: Report) -> dict | None:
    if company_id not in cache:
        cache[company_id] = await register.fetch(http, key, company_id, with_financials=False)
    return cache[company_id]


async def owner_chain(core, http: OsintHttp, key: str, report: Report, reg: dict, limits: dict, cache: dict,
                      section: dict) -> None:
    """Gesellschaften unter den Eigentümern auflösen – bis zu den natürlichen Personen dahinter."""
    root = report.root
    queue = [(o, 1, (o["share"] or 0) / 100 if o["share"] is not None else None, root)
             for o in reg["owners"] if o["kind"] == "organisation"]
    people: dict[str, dict] = {}
    for owner in reg["owners"]:
        if owner["kind"] == "person" and owner["share"] is not None:
            people[names.key(owner["name"])] = {"name": owner["name"], "share": owner["share"], "via": []}
    fetched = 0
    while queue:
        owner, level, weight, parent = queue.pop(0)
        entry = {"name": owner["name"], "share": owner["share"], "level": level, "country": owner["country"],
                 "id": owner["ref"] if register.COMPANY_ID.match(owner["ref"] or "") else "", "resolved": False}
        section["owners"].append(entry)
        if not entry["id"] or fetched >= limits["owners"] or level > limits["levels"] or entry["id"] == reg["id"]:
            if not entry["id"]:
                entry["note"] = "kein deutscher Registereintrag – nicht weiter auflösbar"
            continue
        data = await _fetch(http, key, entry["id"], cache, report)
        fetched += 1
        if not data:
            continue
        cite = report.cite("openregister", f"Registerauszug {data['name']} ({data['register']})", data["url"])
        entry.update(resolved=True, name=data["name"], register=data["register"], status=data["status"],
                     status_label=data["status_label"], city=data["city"], source=cite,
                     management=[p["name"] for p in data["management"][:6]],
                     owners=[{"name": o["name"], "share": o["share"], "kind": o["kind"], "country": o["country"]}
                             for o in data["owners"][:10]],
                     open_insolvency=any(i["open"] for i in data["insolvencies"]))
        node = report.node_for(owner["name"]) or report.node_for(data["name"]) or report.node(
            f"rego:{entry['id'].lower()}", data["name"], "company", f"Gesellschafterin, {data['city']}")
        if parent:
            report.edge(node, parent, f"hält {_share(owner['share'])}")
        if entry["open_insolvency"]:
            report.add("hoch", "Eigentümer", f"Insolvenzverfahren bei der Gesellschafterin {data['name']}",
                       f"{data['name']} hält {_share(owner['share'])} an der geprüften Firma und steht selbst in "
                       "einem offenen Insolvenzverfahren." if level == 1 else
                       f"{data['name']} hält {_share(owner['share'])} an einer Gesellschafterin und steht selbst in "
                       "einem offenen Insolvenzverfahren.",
                       "Klären, wer über die Anteile verfügt (Insolvenzverwalter) und ob die Finanzierung der Firma "
                       "davon abhängt.", cite)
        elif data["status"] in ("inactive", "liquidation"):
            report.add("mittel", "Eigentümer", f"Gesellschafterin {data['name']} ist {data['status_label']}",
                       f"Sie hält laut Register {_share(owner['share'])}. Eine gelöschte oder abgewickelte "
                       "Gesellschafterin deutet auf eine veraltete Gesellschafterliste oder einen laufenden Umbau hin.",
                       "Aktuelle Gesellschafterliste anfordern.", cite)
        for person in data["management"][:4]:
            if person["kind"] == "person":
                report.edge(report.node_for(person["name"]) or report.node(
                    f"regp:{person['id']}", person["name"], "person", f"{person['role']} bei {data['name']}"), node,
                    person["role"] or "Vertretung")
        for inner in data["owners"][:10]:
            inner_weight = weight * inner["share"] / 100 if weight is not None and inner["share"] is not None else None
            inner_node = report.node_for(inner["name"]) or report.node(
                f"rego:{(inner['ref'] or inner['name']).lower()}", inner["name"],
                "company" if inner["kind"] == "organisation" else "person", f"hinter {data['name']}")
            report.edge(inner_node, node, f"hält {_share(inner['share'])}")
            if inner["kind"] == "organisation":
                queue.append((inner, level + 1, inner_weight, node))
            elif inner_weight is not None:
                slot = people.setdefault(names.key(inner["name"]), {"name": inner["name"], "share": 0.0, "via": []})
                slot["share"] = round(slot["share"] + inner_weight * 100, 2)
                slot["via"].append(data["name"])
    section["ultimate"] = sorted(people.values(), key=lambda p: -p["share"])[:8]
    resolved = [o for o in section["owners"] if o["resolved"]]
    behind = [p for p in section["ultimate"] if p["via"] and p["share"] >= 25]
    if behind:
        report.fact("Personen hinter der Firma", ", ".join(f"{p['name']} (durchgerechnet {_share(p['share'])})"
                                                           for p in behind[:4]), resolved[0]["source"])
        report.add("info", "Eigentümer", "Natürliche Personen hinter den Gesellschaftern",
                   "; ".join(f"{p['name']} hält durchgerechnet {_share(p['share'])} (über {', '.join(p['via'][:2])})"
                             for p in behind[:5]) + ".",
                   "Diese Personen sind die wirtschaftlich Berechtigten im Sinne des Geldwäschegesetzes (ab 25 %) – "
                   "mit dem Transparenzregister abgleichen.", [o["source"] for o in resolved[:3]])
    elif resolved and not any(p["via"] for p in section["ultimate"]):
        open_ends = [o["name"] for o in section["owners"] if not o["resolved"]]
        if open_ends:
            report.add("info", "Eigentümer", "Eigentümerkette endet bei Gesellschaften",
                       "Nicht weiter auflösbar: " + ", ".join(open_ends[:4]) + ".",
                       "Wirtschaftlich Berechtigte beim Geschäftspartner erfragen.", [o["source"] for o in resolved[:2]])
    # Neue Namen aus der Kette gegen die Sanktionslisten
    checked = {n.lower() for n in (report.sections.get("sanctions") or {}).get("checked") or []}
    fresh = [(o["name"], "organisation", "Gesellschafterin (Kette)") for o in resolved if o["name"].lower() not in checked]
    fresh += [(i["name"], "organisation" if i["kind"] == "organisation" else "person", "hinter den Gesellschaftern")
              for o in resolved for i in o.get("owners") or [] if i["name"].lower() not in checked]
    _screen(core, report, fresh)


def _screen(core, report: Report, entries: list[tuple[str, str, str]]) -> None:
    section = report.sections.get("sanctions") or {}
    if core is None or not section.get("lists") or not entries:
        return
    seen: set[str] = set()
    hits = []
    for name, kind, role in entries:
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        section.setdefault("checked", []).append(name)
        hits += [{**hit, "query": name, "role": role} for hit in sanctions.screen(core, name, kind)]
    if not hits:
        return
    section["hits"] = list(section.get("hits") or []) + hits
    report.findings = [f for f in report.findings if not (f["area"] == "Sanktionen" and f["severity"] == "ok")]
    for hit in hits[:4]:
        node = report.node(f"sanction:{hit['list']}:{hit['ref']}", hit["name"], "sanction",
                           f"{hit['list_label']} {hit['ref']}")
        report.edge(node, report.node_for(hit["query"]) or report.root or node, f"Treffer {round(hit['score'] * 100)} %")
    report.add("hoch", "Sanktionen", "Möglicher Sanktionstreffer in der Eigentümerkette",
               "; ".join(f"{h['role']} „{h['query']}“ ↔ {h['name']} ({h['list_label']} {h['ref']}, "
                         f"{round(h['score'] * 100)} %)" for h in hits[:4]),
               "Identität manuell prüfen. Bestätigt sich der Treffer: keine Gelder bereitstellen und die Deutsche "
               "Bundesbank informieren – auch mittelbar kontrollierte Firmen sind erfasst.")
    report.forced_risk = "hoch"


async def _person_id(http: OsintHttp, key: str, entry: dict) -> str:
    """Kennung der Person im Register: aus dem Auszug – sonst über die Personensuche, nur bei eindeutiger Zuordnung."""
    from . import person

    if person.UUID_RE.match(entry.get("ref") or ""):
        return entry["ref"]
    hits, _url = await person.search_people(http, key, entry["name"], 1)
    same = [h for h in hits if person.person_match(entry["name"], h["name"]) >= 0.93
            and ((entry.get("birth_year") and h["birth_year"] == entry["birth_year"])
                 or (entry.get("city") and names.key(h["city"]) == names.key(entry["city"])))]
    return same[0]["id"] if len(same) == 1 else ""


async def people(http: OsintHttp, key: str, report: Report, reg: dict, limits: dict, cache: dict, section: dict) -> None:
    """Weitere Funktionen und Beteiligungen der Geschäftsführung und der wesentlichen Gesellschafter."""
    from . import person

    wanted: list[dict] = []
    for entry in [p for p in reg["management"] if p["kind"] == "person" and p["code"] in register.MANAGING] + \
            [{**o, "role": f"{o['relation']} {_share(o['share'])}", "code": "OWNER"} for o in reg["owners"]
             if o["kind"] == "person" and (o["share"] or 0) >= 25]:
        if not any(names.key(w["name"]) == names.key(entry["name"]) for w in wanted):
            wanted.append(entry)
    detail_budget = limits["others"]
    for entry in wanted[:limits["people"]]:
        item: dict[str, Any] = {"name": entry["name"], "role": entry["role"], "city": entry.get("city") or "",
                                "found": False, "others": []}
        section["people"].append(item)
        ident = await _person_id(http, key, entry)
        if not ident:
            item["note"] = "im Register nicht eindeutig zuzuordnen – nicht weiterverfolgt"
            continue
        data = await person.fetch_person(http, key, ident)
        cite = report.cite("openregister", f"Registerauskunft Person {entry['name']}", f"{register.API}/person/{ident}")
        item.update(found=True, source=cite)
        rows = [{"company_id": p["company_id"], "company": p["company"], "role": p["role"], "active": p["active"],
                 "since": p["since"], "until": p["until"]} for p in data["positions"]]
        rows += [{"company_id": h["company_id"], "company": h["company"], "active": h["active"], "since": h["since"],
                  "until": h["until"], "role": h["relation"] + (f" {h['share']:g} %" if h["share"] is not None else "")}
                 for h in data["holdings"]]
        seen: set[str] = set()
        for row in rows:
            ident_c = row["company_id"] or names.key(row["company"])
            if row["company_id"] == reg["id"] or names.key(row["company"]) == names.key(reg["name"]) or ident_c in seen:
                continue
            seen.add(ident_c)
            item["others"].append(row)
        item["others"].sort(key=lambda r: (not r["active"], r["until"] or "9999"), reverse=False)
        active = [r for r in item["others"] if r["active"]]
        item.update(active=len(active), ended=len(item["others"]) - len(active))
        node = report.node_for(entry["name"])
        for row in item["others"][:5]:
            other = report.node_for(row["company"]) or report.node(
                f"reg:{(row['company_id'] or names.key(row['company'])).lower()}", row["company"], "company",
                "weitere Firma" if row["active"] else "frühere Firma")
            if node:
                report.edge(node, other, row["role"] + ("" if row["active"] else f" (bis {row['until'][:4]})"))
        if len(active) >= 5:
            report.add("niedrig", "Vertretung", f"{entry['name']} hat {len(active)} weitere aktive Funktionen",
                       ", ".join(f"{r['company']} ({r['role']})" for r in active[:6])
                       + (f" und {len(active) - 6} weitere" if len(active) > 6 else "") + ".",
                       "Viele Mandate können auf einen Berufsgeschäftsführer oder ein Firmengeflecht hindeuten – "
                       "klären, wer das Tagesgeschäft tatsächlich führt.", cite)
        short = [r for r in item["others"] if r["until"] and r["since"] and r["role"] and
                 (register._date(r["until"]) and register._date(r["since"])) and
                 (register._date(r["until"]) - register._date(r["since"])).days <= 400]
        if len(short) >= 3:
            report.add("niedrig", "Vertretung", f"{entry['name']}: {len(short)} Funktionen nach kurzer Zeit beendet",
                       ", ".join(f"{r['company']} ({r['since'][:4]}–{r['until'][:4]})" for r in short[:5]) + ".",
                       "Kurze Amtszeiten in Serie sind ein Muster bei Firmenbestattungen – Hintergrund erfragen.", cite)
        # Gründlich: die anderen Firmen im Detail (Insolvenz, Löschung) – zuerst die zuletzt beendeten
        ordered = sorted([r for r in item["others"] if register.COMPANY_ID.match(r["company_id"] or "")],
                         key=lambda r: (r["active"], r["until"] or ""), reverse=False)
        ordered = [r for r in ordered if not r["active"]][::-1] + [r for r in ordered if r["active"]]
        troubled = []
        for row in ordered:
            if detail_budget <= 0:
                break
            detail_budget -= 1
            data_c = await _fetch(http, key, row["company_id"], cache, report)
            if not data_c:
                continue
            c_cite = report.cite("openregister", f"Registerauszug {data_c['name']} ({data_c['register']})", data_c["url"])
            row.update(status=data_c["status"], status_label=data_c["status_label"], city=data_c["city"], source=c_cite,
                       insolvency=bool(data_c["insolvencies"]),
                       open_insolvency=any(i["open"] for i in data_c["insolvencies"]))
            if data_c["insolvencies"]:
                case = data_c["insolvencies"][0]
                troubled.append((row, f"{data_c['name']} – {case['status_label'] or 'Insolvenzverfahren'}"
                                      + (f" ({german_date(case['opened'])})" if case["opened"] else ""), c_cite))
        if troubled:
            severe = any(row.get("open_insolvency") and row["active"] for row, _t, _c in troubled)
            report.add("mittel" if severe or len(troubled) >= 2 else "niedrig", "Vertretung",
                       f"{entry['name']}: Insolvenz bei weiteren Firmen" if len(troubled) > 1
                       else f"{entry['name']}: Insolvenz bei einer weiteren Firma",
                       "; ".join(f"{text} – dort {row['role']}" if row["active"]
                                 else f"{text} – dort {row['role']} bis {german_date(row['until'])}"
                                 for row, text, _c in troubled[:4]) + ".", "Rolle der Person in diesen Verfahren erfragen; Zahlungsziele vorsichtig wählen.",
                       [c for _r, _t, c in troubled[:3]])


async def same_address(http: OsintHttp, key: str, report: Report, reg: dict, section: dict) -> None:
    """Firmen, die laut Register an derselben Anschrift sitzen."""
    street = _street_key(reg["street"])
    if not street or not reg["postal_code"] or not any(ch.isdigit() for ch in reg["street"]):
        return
    body = {"filters": [{"field": "zip", "value": reg["postal_code"]},
                        {"field": "address", "keywords": [reg["street"]]}, {"field": "active", "value": "true"}],
            "pagination": {"page": 1, "per_page": 50}}
    data = await http.post_json("openregister", f"{register.API}/search/company", body,
                                headers={"Authorization": f"Bearer {key}"}, ok=(200, 404))
    found = []
    for item in (data or {}).get("results") or [] if isinstance(data, dict) else []:
        address = item.get("address") or {}
        if not isinstance(item, dict) or item.get("company_id") == reg["id"]:
            continue
        if _street_key(str(address.get("street") or "")) != street or str(address.get("postal_code") or "") != reg["postal_code"]:
            continue  # die Suche filtert grob – gezählt wird nur die exakt gleiche Anschrift
        found.append({"id": str(item["company_id"]), "name": str(item.get("name") or "")[:160],
                      "legal_form": register.LEGAL_FORMS.get(str(item.get("legal_form") or ""), ""),
                      "purpose": str(item.get("purpose") or "")[:140]})
    cite = report.cite("openregister", f"Firmen an der Anschrift {reg['street']}, {reg['postal_code']} {reg['city']}",
                       f"{register.API}/search/company?zip={reg['postal_code']}")
    section["address"] = {"street": reg["street"], "postal_code": reg["postal_code"], "city": reg["city"],
                          "companies": found[:30], "count": len(found), "source": cite}
    if len(found) >= 8:
        report.add("niedrig", "Standort", f"{len(found)} weitere Firmen an derselben Anschrift",
                   f"An {reg['street']}, {reg['postal_code']} {reg['city']} sind unter anderem eingetragen: "
                   + ", ".join(c["name"] for c in found[:6]) + ". So viele Firmen an einer Anschrift sprechen für "
                   "einen Büroservice, ein Gründerzentrum oder ein Firmengeflecht.",
                   "Tatsächlichen Betriebsort erfragen; mit dem 3D-Modell und den Standortbildern abgleichen.", cite)
    elif found:
        report.add("info", "Standort", "1 weitere Firma an derselben Anschrift" if len(found) == 1
                   else f"{len(found)} weitere Firmen an derselben Anschrift",
                   ", ".join(c["name"] for c in found[:6]) + ".", cite=cite)


def leads(report: Report, reg: dict, section: dict) -> list[dict]:
    """Spuren für den nächsten Schritt – mit Grund."""
    out: list[dict] = []

    def add(kind: str, target: str, reason: str, **extra) -> None:
        if target and not any(o["kind"] == kind and names.key(o["target"]) == names.key(target) for o in out):
            out.append({"kind": kind, "target": target, "reason": reason, **extra})

    for owner in section["owners"]:
        if owner.get("id"):
            add("company", owner["name"], f"hält {_share(owner['share'])}"
                + (" – Auszug bereits gelesen" if owner["resolved"] else ""), register_id=owner["id"])
    for item in section["people"]:
        for row in item["others"][:4]:
            if register.COMPANY_ID.match(row["company_id"] or ""):
                add("company", row["company"], f"{item['name']} ist dort {row['role']}"
                    + ("" if row["active"] else " gewesen"), register_id=row["company_id"])
    for entry in reg["management"][:4]:
        if entry["kind"] == "person" and entry["code"] in register.MANAGING:
            add("personcheck", entry["name"], f"{entry['role']} – Wohnort, Presse und weitere Firmen prüfen",
                company=reg["name"])
    for owner in reg["owners"][:4]:
        if owner["kind"] == "person" and (owner["share"] or 0) >= 25:
            add("personcheck", owner["name"], f"hält {_share(owner['share'])}", company=reg["name"])
    for neighbour in (section.get("address") or {}).get("companies", [])[:3]:
        add("company", neighbour["name"], "sitzt an derselben Anschrift", register_id=neighbour["id"])
    if reg.get("website"):
        from .consistency import site

        add("domain", site(reg["website"]), "Website laut Register – Domain-Profil mit Phishing-Domains")
    return out[:14]


async def investigate(core, http: OsintHttp, report: Report, reg: dict | None, level: str) -> dict | None:
    """Führt die Nachrecherche aus und legt sie unter ``sections["dig"]`` ab. Fehler brechen den Bericht nicht ab."""
    if not reg or level not in LIMITS or not http.enabled("openregister"):
        return None
    key = core.get(register.KEY_SETTING)
    limits = LIMITS[level]
    section: dict[str, Any] = {"level": level, "level_label": DEPTHS[level], "owners": [], "people": [], "ultimate": [],
                               "address": None, "leads": []}
    report.sections["dig"] = section
    cache: dict[str, dict | None] = {reg["id"]: reg}
    steps = [lambda: owner_chain(core, http, key, report, reg, limits, cache, section),
             lambda: people(http, key, report, reg, limits, cache, section)]
    if limits["address"]:
        steps.append(lambda: same_address(http, key, report, reg, section))
    for step in steps:
        try:
            await step()
        except SourceError as exc:
            report.error("openregister", f"Nachrecherche: {exc}")
            if "Guthaben" in str(exc) or "Anfragelimit" in str(exc):
                break
    section["leads"] = leads(report, reg, section)
    counts = (len([o for o in section["owners"] if o["resolved"]]), len([p for p in section["people"] if p["found"]]))
    if any(counts):
        read = "1 Gesellschafter-Auszug gelesen" if counts[0] == 1 else f"{counts[0]} Gesellschafter-Auszüge gelesen"
        followed = "1 Person weiterverfolgt" if counts[1] == 1 else f"{counts[1]} Personen weiterverfolgt"
        report.fact("Nachrecherche", f"{read}, {followed}")
    return section
