"""Ablaufsteuerung einer Recherche: Zweck und Ziel prüfen, Module ausführen, Ergebnis speichern und protokollieren."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import secrets
import time

from ..agent import charts as chart_service
from .. import usage
from ..core import Core
from ..db import now
from ..security import ROLES
from . import (analyst, company, consistency, dig, domain, finance, geo, images, lookalike, metadata, network, news,
               person, register, sanctions, scout, siteview, tenders, trails, webintel, wikidata)
from .domain import InvalidTarget
from .net import OsintHttp, SourceDisabled, SourceError
from .report import SEVERITY_LABEL, Report, german_date, summary_line
from .sources import SANCTION_SOURCES, SOURCES, SOURCES_BY_ID

log = logging.getLogger("aegis.osint")

PURPOSES = {
    "lieferantenpruefung": "Lieferanten- und Partnerprüfung",
    "angriffsflaeche": "Eigene IT-Angriffsfläche",
    "markenschutz": "Marken- und Phishing-Schutz",
    "sanktionspruefung": "Sanktionslistenprüfung (Compliance)",
    "geschaeftspartner": "Geschäftspartner- und Vertragspartnerprüfung",
    "reputation": "Presse und Reputation",
    "datenleck": "Datenleck-Prüfung eigener Dateien",
    "sonstiges": "Sonstiger Zweck",
}
KINDS = {"domain": "Domain-Profil", "ip": "IP-Adresse", "company": "Firmenprüfung",
         "personcheck": "Personenprüfung", "person": "Sanktionsprüfung", "file": "Datei-Metadaten"}
PERSON_PURPOSES = ("geschaeftspartner", "lieferantenpruefung", "sanktionspruefung", "sonstiges")
STEPS = {
    "domain": [("dns", "DNS und E-Mail"), ("registration", "Registrierung"), ("certificates", "Zertifikate"),
               ("web", "Website"), ("archive", "Archiv"), ("breaches", "Datenlecks")],
    "ip": [("registration", "Netzbetreiber"), ("asn", "Autonomes System"), ("dns", "Reverse-DNS")],
    "company": [("gleif", "LEI-Register"), ("wikidata", "Wikidata"), ("sanctions", "Sanktionslisten"),
                ("news", "Presse"), ("check", "Quellenabgleich")],
    "person": [("sanctions", "Sanktionslisten")],
    "personcheck": [("register", "Handelsregister: Personensuche"), ("location", "Wohnorte mit dem Standort abgleichen"),
                    ("profiles", "Funktionen und Beteiligungen"), ("sanctions", "Sanktionslisten"),
                    ("public", "Wikidata, Presse und Lokalzeitungen")],
    "file": [("file", "Metadaten")],
}
FOLLOWUP_STEP = ("followup", "Firmen der Person prüfen")
PERSON_DEEP_STEPS = [("companies", "Firmen der Person im Detail"), ("websites", "Impressum, Über uns und Team"),
                     ("surname", "Nachname in Firmen der Umgebung"), ("websearch", "Erwähnungen im Netz und Zeitungsarchiv"),
                     ("scout", "KI-Ermittler: Suchplan und Teil-Agenten"),
                     ("images", "Personenbilder und Rückwärtssuche"), ("check", "Zusammenhänge prüfen")]
SCOUT_STEP = ("scout", "KI-Ermittler: Suchplan und Teil-Agenten")
LEGAL_NOTE = ("Dieser Bericht beruht ausschließlich auf öffentlich zugänglichen Quellen, die über dokumentierte "
              "Schnittstellen abgerufen wurden. Es wurden keine Zugangssperren umgangen, keine Systeme aktiv getestet "
              "und keine Profile über Privatpersonen erstellt. Befunde sind Hinweise, keine Tatsachenfeststellungen; "
              "Treffer in Sanktionslisten und Negativmeldungen müssen von einem Menschen geprüft werden.")


LEGAL_NOTE_PERSON = ("Diese Personenprüfung beruht ausschließlich auf öffentlichen, verlässlichen Quellen: Handelsregister "
                     "und Bekanntmachungen (OpenRegister), Seiten, die die Person oder ihre Firma selbst veröffentlicht "
                     "(Impressum, Über uns), Presse und Wikidata. Zweck und Anlass sind mit dem Namen der prüfenden Person "
                     "protokolliert (Art. 5, Art. 6 Abs. 1 lit. f DSGVO). Jede Angabe trägt Quelle und Sicherheitsstufe. "
                     "Familienstand und Verwandtschaft erscheinen nur, wenn eine Quelle sie ausdrücklich nennt; gleicher "
                     "Nachname ist ein unbestätigter Hinweis. Keine Gesichtserkennung, kein Abruf sozialer Netzwerke, keine "
                     "Personensuchmaschinen, keine Privatanschriften. Die betroffene Person hat Auskunfts- und "
                     "Widerspruchsrechte (Art. 14, 15, 21 DSGVO). Befunde sind Hinweise, keine Tatsachenfeststellungen.")


class OsintError(Exception):
    """Fehler, die dem Nutzer angezeigt werden (Rechte, Zweck, Eingabe)."""


# --- Zugang -----------------------------------------------------------------------
def allowed_roles(core: Core) -> list[str]:
    return [r for r in core.get("osint_roles").split(",") if r in ROLES] or ["admin"]


def allowed(core: Core, user: dict) -> bool:
    return core.get_bool("osint_enabled") and user.get("role") in allowed_roles(core)


def disabled_sources(core: Core) -> set[str]:
    """Abgeschaltete Quellen – und solche, für die noch kein API-Schlüssel hinterlegt ist."""
    return sanctions.core_disabled(core) | {s.id for s in SOURCES if s.key_setting and not core.get(s.key_setting)}


def set_disabled_sources(core: Core, disabled: set[str], user: dict) -> None:
    disabled = {d for d in disabled if d in SOURCES_BY_ID}
    core.set("osint_disabled_sources", json.dumps(sorted(disabled)), user["id"])
    core.__dict__.pop("_sanction_index", None)


def validate(kind: str, target: str, purpose: str, note: str) -> str:
    """Prüft Art, Ziel und Zweck. Liefert das bereinigte Ziel."""
    if kind not in KINDS:
        raise OsintError("Unbekannte Recherche-Art.")
    if purpose not in PURPOSES:
        raise OsintError("Bitte einen Zweck auswählen – ohne Zweck keine Recherche (Art. 5 DSGVO).")
    if purpose == "sonstiges" and len(note.strip()) < 10:
        raise OsintError("Bei „Sonstiger Zweck“ bitte kurz begründen, wofür die Recherche nötig ist.")
    if kind == "person" and purpose != "sanktionspruefung":
        raise OsintError("Namen von Personen werden nur für die Sanktionslistenprüfung abgeglichen.")
    if kind == "personcheck":
        if purpose not in PERSON_PURPOSES:
            raise OsintError("Eine Personenprüfung ist nur für die Geschäftspartner-, Lieferanten- oder Sanktionsprüfung "
                             "zulässig – oder mit begründetem sonstigem Zweck.")
        if len((note or "").strip()) < 10:
            raise OsintError("Bitte den Anlass der Personenprüfung kurz beschreiben (z. B. „Pachtvertrag Hofstelle, "
                             "Verhandlung am 20.11.“) – er wird protokolliert.")
    if kind == "personcheck":
        text = " ".join((target or "").split())
        if len(text) < 5 or len(text) > 120 or len(text.split()) < 2:
            raise OsintError("Bitte Vor- und Nachnamen angeben.")
        if "@" in text or any(ch.isdigit() for ch in text):
            raise OsintError("Bitte nur den Namen angeben – keine E-Mail-Adressen, Nummern oder Anschriften.")
        return text
    if kind == "file":
        return target.strip()[:200]
    if purpose == "datenleck":
        raise OsintError("Der Zweck „Datenleck-Prüfung“ gilt nur für eigene Dateien.")
    try:
        if kind == "domain":
            return domain.normalize_domain(target)
        if kind == "ip":
            return network.normalize_ip(target)
    except InvalidTarget as exc:
        raise OsintError(str(exc)) from exc
    text = " ".join((target or "").split())
    if len(text) < 2 or len(text) > 160:
        raise OsintError("Bitte einen Namen mit 2 bis 160 Zeichen angeben.")
    if "@" in text or text.replace(" ", "").replace("+", "").isdigit():
        raise OsintError("E-Mail-Adressen und Telefonnummern werden nicht recherchiert.")
    return text


# --- Fälle ---------------------------------------------------------------------------
def _progress(core: Core) -> dict:
    return core.__dict__.setdefault("_osint_progress", {})


def create_case(core: Core, user: dict, kind: str, target: str, purpose: str, note: str = "",
                options: dict | None = None, channel: str = "web") -> dict:
    if not allowed(core, user):
        raise OsintError("Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.")
    clean = validate(kind, target, purpose, note or "")
    options = options or {}
    case_id = secrets.token_urlsafe(9)
    days = max(1, min(core.get_int("osint_retention_days", 90), 3650))
    created = now()
    core.db.x("INSERT INTO osint_cases(id, user_id, kind, target, purpose, purpose_note, options, status, channel, "
              "created_at, expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (case_id, user["id"], kind, clean, purpose, (note or "").strip()[:500],
               json.dumps(options, ensure_ascii=False), "laeuft", channel, created, created + days * 86400))
    steps = list(STEPS[kind])
    off = disabled_sources(core)
    if kind == "personcheck":
        if not options.get("legitimate"):
            raise OsintError("Bitte bestätigen, dass ein berechtigtes Interesse an der Prüfung besteht.")
        if options.get("image"):
            steps.insert(2, ("image", "Bild: Metadaten abgleichen"))
        if options.get("mode", "beides") != "schnell":
            steps += [s for s in PERSON_DEEP_STEPS if (s[0] != "websearch" or "websearch" not in off)
                      and (s[0] != "scout" or core.get_bool("osint_scout"))]
        if "openregister" not in off and dig.child_checks(core):
            steps.append(FOLLOWUP_STEP)
    if kind == "domain" and "web" not in off:
        steps.insert(4, ("imprint", "Impressum und Profile"))
    if kind == "domain" and options.get("lookalikes"):
        steps.append(("lookalikes", "Phishing-Domains"))
    if kind == "company":
        if "openregister" not in off:
            steps.insert(0, ("register", "Handelsregister"))
        if options.get("domain") and "web" not in off:
            steps.insert(0, ("web", "Website und Impressum"))
        extra = [("vat", "USt-IdNr.")] if options.get("vat_id") else []
        extra += [("domain", "Website und Domain")] if options.get("domain") else []
        extra += [("tenders", "EU-Ausschreibungen")] if "ted" not in off else []
        extra += [("site", "Standort in 3D")] if "osm" not in off else []
        extra += [("siteview", "Straßenfotos und Luftbild")] if "osm" not in off and \
            not {"mapillary", "panoramax", "orthophoto"} <= off else []
        extra += [("images", "Bilder der Website")] if options.get("domain") and "web" not in off else []
        if "openregister" not in off and dig.depth(core) != "aus":
            extra.append(("dig", "Nachrecherche: Beteiligte und Geflecht"))
        extra.append(("trails", "Querverbindungen: Funde gegenseitig weiterverfolgen"))
        if core.get_bool("osint_scout"):
            extra.append(SCOUT_STEP)
        steps[-1:-1] = extra  # vor dem Quellenabgleich
    if kind in ("company", "domain") and analyst.target_model(core):
        steps.append(("ai", "KI-Analyse"))
    _progress(core)[case_id] = {"steps": [{"id": s, "label": l, "state": "läuft"} for s, l in steps]}
    core.audit("osint_case", f"{KINDS[kind]}: {clean} · Zweck: {PURPOSES[purpose]}"
               + (f" ({note.strip()[:120]})" if note and note.strip() else ""), user)
    return get_case(core, case_id, user)


def _add_step(core: Core, case_id: str, step: str, label: str, before: str = "check") -> None:
    """Schritt, der sich erst während der Recherche ergibt (z. B. Website aus dem Registerauszug)."""
    steps = _progress(core).get(case_id, {}).get("steps")
    if steps is None or any(item["id"] == step for item in steps):
        return
    index = next((i for i, item in enumerate(steps) if item["id"] == before), len(steps))
    steps.insert(index, {"id": step, "label": label, "state": "läuft"})


def _scout_progress(core: Core, case_id: str):
    """Live-Stand des KI-Ermittlers: welche Teil-Agenten laufen, was sie gerade tun, wie viele Funde."""
    def update(snapshot: dict) -> None:
        entry = _progress(core).get(case_id)
        if entry is None:
            return
        entry["agents"] = snapshot.get("agents") or []
        for item in entry.get("steps", []):
            if item["id"] == "scout" and snapshot.get("label"):
                item["label"] = snapshot["label"]
    return update


def _mark(core: Core, case_id: str):
    def done(step: str) -> None:
        for item in _progress(core).get(case_id, {}).get("steps", []):
            if item["id"] == step:
                item["state"] = "fertig"
    return done


def _screen(core: Core, report: Report, entries: list[tuple[str, str]], kind: str | None,
            birth_year: str | None = None, country: str | None = None) -> list[dict]:
    """Gleicht Namen lokal mit den Sanktionslisten ab und trägt das Ergebnis in den Bericht ein."""
    active = [s for s in SANCTION_SOURCES if s not in disabled_sources(core)]
    status = {s["id"]: s for s in sanctions.status(core)}
    loaded = [s for s in active if status[s]["entries"]]
    if not loaded:
        report.add("info", "Sanktionen", "Sanktionslisten sind noch nicht geladen",
                   "Ohne geladene Listen ist kein Abgleich möglich.",
                   "Administrator: Einstellungen → OSINT → „Listen aktualisieren“.")
        report.sections["sanctions"] = {"lists": [], "hits": [], "checked": [n for n, _ in entries]}
        return []
    hits = []
    for name, role in entries:
        for hit in sanctions.screen(core, name, kind, birth_year, country):
            hits.append({**hit, "query": name, "role": role})
    stand = ", ".join(f"{status[s]['label']} ({german_date(dt.date.fromtimestamp(status[s]['fetched_at']).isoformat())})"
                      for s in loaded)
    report.sections["sanctions"] = {"lists": [status[s] for s in loaded], "hits": hits,
                                    "checked": [n for n, _ in entries]}
    cites = {s: report.cite(s, f"{SOURCES_BY_ID[s].name} (lokaler Abgleich)", sanctions.LISTS[s]["info"])
             for s in loaded}
    if hits:
        strong = [h for h in hits if h["strength"] == "stark"]
        for hit in hits[:6]:
            node = report.node(f"sanction:{hit['list']}:{hit['ref']}", hit["name"], "sanction",
                               f"{hit['list_label']} {hit['ref']}")
            report.edge(node, report.node_for(hit["query"]) or report.root or node,
                        f"Treffer {round(hit['score'] * 100)} %")
        report.add("hoch", "Sanktionen",
                   f"{len(hits)} mögliche Treffer in Sanktionslisten" + (f", davon {len(strong)} stark" if strong else ""),
                   "; ".join(f"{h['role']} „{h['query']}“ ↔ {h['name']} ({h['list_label']} {h['ref']}, "
                             f"{round(h['score'] * 100)} %" + (f", Programm {h['programme']}" if h["programme"] else "")
                             + ")" for h in hits[:4]),
                   "Vor jeder weiteren Lieferung oder Zahlung manuell prüfen (Geburtsdatum, Anschrift, Register). "
                   "Bestätigt sich der Treffer: keine Gelder oder wirtschaftlichen Ressourcen bereitstellen und die "
                   "Deutsche Bundesbank (Servicezentrum Finanzsanktionen) informieren.",
                   [cites[h["list"]] for h in hits[:3] if h["list"] in cites])
        report.forced_risk = "hoch"
    else:
        report.add("ok", "Sanktionen", "Kein Treffer in den Sanktionslisten",
                   f"Geprüft: {', '.join(n for n, _ in entries)}. Listenstand: {stand}.", cite=list(cites.values()))
    missing = [SOURCES_BY_ID[s].name for s in active if s not in loaded]
    if missing:
        report.error(active[0], "Nicht geladen: " + ", ".join(missing))
    return hits


def _screen_people_finding(report: Report, hits: list[dict]) -> None:
    for hit in hits[:4]:
        node = report.node(f"sanction:{hit['list']}:{hit['ref']}", hit["name"], "sanction",
                           f"{hit['list_label']} {hit['ref']}")
        report.edge(node, report.node_for(hit["query"]) or report.root or node, f"Treffer {round(hit['score'] * 100)} %")
    people: dict[str, list[dict]] = {}
    for hit in hits:
        people.setdefault(hit["query"], []).append(hit)
    report.add("hoch", "Sanktionen", "Möglicher Sanktionstreffer im Management: " + ", ".join(people),
               "; ".join(f"{items[0]['role']} „{name}“ ↔ " + ", ".join(
                   f"{h['name']} ({h['list_label']} {h['ref']}, {round(h['score'] * 100)} %)" for h in items[:3])
                         for name, items in people.items()),
               "Identität manuell prüfen (Geburtsdatum, Wohnsitz, Lebenslauf). Bestätigt sich der Treffer: "
               "keine Gelder bereitstellen und die Deutsche Bundesbank informieren.")
    report.forced_risk = "hoch"


async def _run(core: Core, case: dict, report: Report, http: OsintHttp, options: dict) -> None:
    resolver = core.get("osint_dns_resolver") or "google"
    mark = _mark(core, case["id"])
    kind, target, purpose = case["kind"], case["target"], case["purpose"]
    if kind == "domain":
        await domain.investigate(http, target, report, purpose, resolver, mark)
        if http.enabled("web"):
            try:
                data = await webintel.investigate(core, http, target, report)
                webintel.social(report, data, "", None)
            except SourceError as exc:
                report.error("web", str(exc))
            mark("imprint")
            imp = report.sections.get("imprint") or {}
            if imp.get("found") and imp.get("name"):
                # Querverbindungen auch beim Domain-Profil: das Impressum nennt die Firma → Websuche, E-Mail-Domain, Spuren
                tracker = trails.Trails(core, http, report, imp["name"], None, trails.depth(core))
                tracker.own_hosts.add(domain.normalize_domain(target))
                tracker.seed()
                try:
                    await tracker.run(1)
                except Exception:  # noqa: BLE001 – Zugabe
                    log.exception("Querverbindungen fehlgeschlagen")
                hint = webintel.imprint_hint(imp)[0]
                tracker.lead("company", f"{imp['name']} {hint}".strip(),
                             "Firma laut Impressum – Handelsregister, Sanktionslisten und Standort prüfen")
                tracker.finish()
        if options.get("lookalikes"):
            try:
                await lookalike.investigate(http, target, report, resolver, mark)
            except SourceError as exc:
                report.error("dns", str(exc))
                mark("lookalikes")
        ips = (report.sections.get("dns") or {}).get("a", [])
        if ips:
            try:
                await network.enrich_ips(http, resolver, ips, report)
            except SourceError:
                pass
    elif kind == "ip":
        await network.investigate(http, target, report, resolver, mark)
    elif kind == "person":
        report.node(f"name:{target.lower()}", target, "person", "Geprüfter Name")
        _screen(core, report, [(target, "Name")], options.get("subject") if options.get("subject") in
                ("person", "organisation") else None, options.get("birth_year"), options.get("country"))
        mark("sanctions")
    elif kind == "company":
        await _company(core, case, report, http, options, resolver, mark)
    elif kind == "personcheck":
        started = time.monotonic()

        async def publish() -> None:
            _interim(core, case, report, http, started)

        probe = _person_images(core).get(options.get("image", {}).get("token", "")) if options.get("image") else None
        await person.investigate(core, case, report, http, options, mark, publish, (probe or {}).get("probe"),
                                 _scout_progress(core, case["id"]))
        section = report.sections["person"]
        section["company_checks"] = person.company_followups(section["candidates"], dig.child_checks(core)) \
            if http.enabled("openregister") else []
        section["leads"] = person.leads(section)
    if kind in ("company", "domain"):
        await analyst.analyse(core, report, case)
        mark("ai")


async def _company(core: Core, case: dict, report: Report, http: OsintHttp, options: dict, resolver: str, mark) -> None:
    """Firmenprüfung: erst die Firma eindeutig festlegen (Handelsregister), dann jede weitere Quelle daran messen."""
    target, purpose = case["target"], case["purpose"]
    query = register.strip_hint(target) or target
    off = disabled_sources(core)
    options = dict(options)

    # --- Website und Impressum zuerst: Das Impressum nennt Registergericht und -nummer und legt die Firma fest ---
    web = None
    if options.get("domain") and "web" not in off:
        web = await _website(core, http, report, options["domain"])
        mark("web")
    imp = report.sections.get("imprint") or {}
    lookup, city = target, options.get("city", "")
    hint = webintel.imprint_hint(imp)
    if hint[0] and not options.get("register_id") and not register.register_hint(target):
        lookup, city = f"{target} {hint[0]}", city or imp.get("city", "")

    reg = None
    if "openregister" in off:
        report.sections["register"] = {"configured": register.configured(core), "found": False}
    else:
        try:
            reg = await register.investigate(http, core.get(register.KEY_SETTING), lookup, report,
                                             options.get("register_id", ""), city,
                                             core.get_bool("osint_register_financials"))
            if reg and lookup != target and reg["register_number"].lstrip("0") == imp.get("register_number", "").lstrip("0"):
                report.sections["register"]["identified_by"] = "Impressum"
                report.add("ok", "Handelsregister", "Firma über das Impressum eindeutig zugeordnet",
                           f"Das Impressum von {web['host'] if web else options.get('domain')} nennt "
                           f"{hint[0]}" + (f" ({imp['register_court']})" if imp.get("register_court") else "")
                           + f" – das ist {reg['name']}, {reg['city']}.", cite=imp.get("cite"))
        except SourceError as exc:
            report.error("openregister", str(exc))
            report.sections.setdefault("register", {"configured": True, "found": False})
        mark("register")
    ambiguous = bool((report.sections.get("register") or {}).get("ambiguous"))

    record = None
    try:
        if ambiguous:  # ohne eindeutige Firma auch im LEI-Register nichts raten
            report.sections["alternatives"] = []
        else:
            record = await company.investigate(http, reg["name"] if reg else query, report,
                                               options.get("country", ""), options.get("lei", "") or
                                               (reg or {}).get("lei", ""), None, reg)
    except SourceError as exc:
        report.error("gleif", str(exc))
    mark("gleif")
    if report.root is None:
        report.node(f"name:{query.lower()}", (reg or record or {}).get("name") or query, "company", "Geprüfter Name")
    name = (reg or record or {}).get("name") or query

    wd = None
    if not ambiguous:
        try:
            wd = await wikidata.investigate(http, name, report, record, reg)
        except SourceDisabled:
            pass
        except SourceError as exc:
            report.error("wikidata", str(exc))
    mark("wikidata")

    # --- Sanktionslisten: Firma, frühere Namen, Konzern, Gesellschafter – und die Personen aus dem Register ---
    names_to_check = [(query, "Firma")]
    if reg:
        names_to_check += [(reg["name"], "Firma laut Handelsregister")]
        names_to_check += [(n["name"], "Früherer Name") for n in reg["names"][-4:-1]]
        names_to_check += [(o["name"], "Gesellschafter") for o in reg["owners"] if o["kind"] == "organisation"][:8]
        names_to_check += [(p["name"], p["role"] or "Vertretung") for p in reg["management"]
                           if p["kind"] == "organisation"][:4]
    if record:
        names_to_check += [(record["name"], "Firma laut LEI-Register")] + [(n, "Weiterer Name") for n in
                                                                          record["other_names"][:3]]
        for key, role in (("parent", "Muttergesellschaft"), ("ultimate_parent", "Konzernspitze")):
            relation = (report.sections.get("relations") or {}).get(key)
            if relation:
                names_to_check.append((relation["name"], role))
    if wd:
        names_to_check += [(n, "Mutter/Eigentümer laut Wikidata") for n in (wd["parent"] + wd["owner"])[:4]]
    seen, organisations = set(), []
    for label, role in names_to_check:
        if label and label.lower() not in seen:
            seen.add(label.lower())
            organisations.append((label, role))
    hits = _screen(core, report, organisations, "organisation")
    people = [(p["name"], p["role"] or "Vertretung", p["birth_year"]) for p in (reg or {}).get("management", [])
              if p["kind"] == "person"][:12]
    people += [(o["name"], "Gesellschafter", o["birth_year"]) for o in (reg or {}).get("owners", [])
               if o["kind"] == "person"][:10]
    known = {n.lower() for n, _r, _y in people}
    people += [(n, "Leitung laut Wikidata", "") for n in (wd or {}).get("ceo", []) if n.lower() not in known]
    unique, seen_people = [], set()
    for entry in people:
        if entry[0].lower() not in seen_people:
            seen_people.add(entry[0].lower())
            unique.append(entry)
    people = unique
    if people and report.sections.get("sanctions", {}).get("lists"):  # Personen nur gegen die Sanktionslisten
        section = report.sections["sanctions"]
        section["checked"] = list(section.get("checked") or []) + [n for n, _r, _y in people]
        person_hits = [{**hit, "query": label, "role": role} for label, role, year in people
                       for hit in sanctions.screen(core, label, "person", year or None)]
        if person_hits:
            report.findings = [f for f in report.findings
                               if not (f["area"] == "Sanktionen" and f["severity"] == "ok")]
            section["hits"] = list(section.get("hits") or []) + person_hits
            _screen_people_finding(report, person_hits)
        elif not hits:
            for finding in report.findings:
                if finding["area"] == "Sanktionen" and finding["severity"] == "ok":
                    finding["detail"] = finding["detail"].replace(
                        ". Listenstand", f" sowie die Personen aus Register und Wikidata: "
                                         f"{', '.join(n for n, _r, _y in people)}. Listenstand", 1)
    mark("sanctions")

    # --- Was der Registerauszug kennt, wird mitgeprüft: USt-IdNr. und Website ---
    if reg and reg.get("vat_id") and not options.get("vat_id"):
        options.update(vat_id=reg["vat_id"], vat_from_register=True)
        _add_step(core, case["id"], "vat", "USt-IdNr.")
    if reg and reg.get("website") and not options.get("domain") and consistency.site(reg["website"]):
        options.update(domain=consistency.site(reg["website"]), domain_from_register=True)
        _add_step(core, case["id"], "domain", "Website und Domain")
        if "web" not in off:
            _add_step(core, case["id"], "web", "Website und Impressum", "domain")
            _add_step(core, case["id"], "images", "Bilder der Website")
            web = await _website(core, http, report, options["domain"])
            mark("web")
            imp = report.sections.get("imprint") or {}
    # --- Keine Website bekannt: selbst suchen (Wikidata, Websuche, naheliegende Domains) – das Impressum entscheidet ---
    tracker = trails.Trails(core, http, report, name, reg, trails.depth(core))
    if not web and not options.get("domain") and "web" not in off and not ambiguous:
        _add_step(core, case["id"], "findsite", "Website der Firma suchen", "trails")
        try:
            found_host = await tracker.find_website(wd, (reg or {}).get("city") or options.get("city", ""))
        except SourceError as exc:
            report.error("web", str(exc))
            found_host = ""
        mark("findsite")
        if found_host:
            options.update(domain=found_host, domain_found_by=tracker.section["website"]["origin"])
            for step_id, label in (("web", "Website und Impressum"), ("domain", "Website und Domain"),
                                   ("images", "Bilder der Website")):
                _add_step(core, case["id"], step_id, label)
            web = await _website(core, http, report, found_host)
            mark("web")
            imp = report.sections.get("imprint") or {}
            tracker._learn_from_report()
    if web:
        webintel.social(report, web, name, wd)
    tasks = []

    async def press() -> None:
        try:
            await news.investigate(http, name, report)
        except SourceError as exc:
            report.error("news", str(exc))
        mark("news")

    tasks.append(press())
    if options.get("vat_id"):
        async def vat() -> None:
            try:
                await company.vies_check(http, options["vat_id"], report, name)
            except (SourceError, InvalidTarget) as exc:
                report.error("vies", str(exc))
            mark("vat")
        tasks.append(vat())
    if options.get("domain"):
        async def site() -> None:
            try:
                host = domain.normalize_domain(options["domain"])
                partial = Report("domain", host)
                partial.nodes, partial.edges, partial.sources = report.nodes, report.edges, report.sources
                await domain.investigate(http, host, partial, purpose, resolver)
                _partner_view(report, partial)
                if report.root and f"domain:{host}" in report.nodes:
                    report.edge(report.root, f"domain:{host}", "Website")
            except InvalidTarget as exc:
                report.error("web", str(exc))
            mark("domain")
        tasks.append(site())
    if "ted" not in off and not ambiguous:
        async def procurement() -> None:
            try:
                await tenders.investigate(http, report, name, reg, options.get("vat_id", "") or imp.get("vat_id", ""),
                                          (reg or {}).get("city") or imp.get("city", ""),
                                          (reg or {}).get("postal_code") or imp.get("postal_code", ""))
            except SourceError as exc:
                report.error("ted", str(exc))
            mark("tenders")
        tasks.append(procurement())
    if "osm" not in off:
        async def location() -> None:
            # Standort immer festlegen: Registeranschrift, sonst Impressum, sonst LEI-Register. Lässt sich eine
            # Anschrift nicht verorten, kommt die nächste Quelle dran – das Modell soll nie an einer Schreibweise scheitern.
            tries: list[tuple[str, tuple]] = []
            if reg and reg.get("city"):
                tries.append(("Handelsregister", (reg["street"], reg["postal_code"], reg["city"],
                                                  reg["country"] if len(reg["country"]) == 2 else "", reg["address"])))
            if imp.get("city") and (imp.get("postal_code") or imp.get("street")):
                tries.append((imp.get("address_from") or "Impressum", (imp.get("street", ""), imp.get("postal_code", ""), imp["city"], "",
                                            ", ".join(x for x in (imp.get("street"), f"{imp.get('postal_code', '')} "
                                                                                      f"{imp['city']}".strip()) if x))))
            if record and (record.get("headquarters") or record.get("address")):
                tries.append(("LEI-Register", ("", "", "", "", record.get("headquarters") or record["address"])))
            if ambiguous:  # mehrere gleichnamige Firmen: nur die Anschrift der eigenen Website ist eindeutig
                tries = [t for t in tries if t[0] in ("Impressum", imp.get("address_from"))]
            source = ""
            for label, args in tries:
                try:
                    scene = await geo.investigate(http, report, name, *args)
                except SourceError as exc:
                    report.error("osm", str(exc))
                    break
                if scene and not scene.get("coarse"):
                    source = label
                    break
                source = label if scene else source
                if scene and label == tries[-1][0]:
                    break
                if label != tries[-1][0]:  # nächste Quelle versuchen; der Hinweis „nicht gefunden“ entfällt, wenn sie trifft
                    report.findings = [f for f in report.findings if not (f["area"] == "Standort" and f["title"] in (
                        "Anschrift in OpenStreetMap nicht gefunden", "Anschrift nur bis zum Ort verortet"))]
            if not tries and not ambiguous:
                report.sections["site"] = {"found": False, "address": "", "reason": "keine"}
            if report.sections.get("site") and source:
                report.sections["site"]["address_source"] = source
            mark("site")
        tasks.append(location())
    await asyncio.gather(*tasks)
    mark("site")
    mark("tenders")
    # --- Querverbindungen, Runde 1+: Impressum, Register und Website speisen Websuche und Domain-Prüfung ---
    tracker._learn_from_report()
    tracker.seed()
    try:
        await tracker.run(max(1, tracker.limits["rounds"] - 1))
    except Exception:  # noqa: BLE001 – Zugabe, darf den Bericht nie verhindern
        log.exception("Querverbindungen fehlgeschlagen")
    if not (report.sections.get("site") or {}).get("found") and "osm" not in off:
        # Anschrift erst über eine weitere Website der Firma gefunden → damit Standort und 3D-Modell bauen
        for cand in trails.location_candidates(tracker.section):
            try:
                scene = await geo.investigate(http, report, name, cand["street"], cand["postal_code"], cand["city"], "",
                                              f"{cand['street']}, {cand['postal_code']} {cand['city']}")
            except SourceError as exc:
                report.error("osm", str(exc))
                break
            if scene:
                report.sections["site"]["address_source"] = cand["from"]
                report.findings = [f for f in report.findings if not (f["area"] == "Standort" and f["title"] in (
                    "Anschrift in OpenStreetMap nicht gefunden", "Anschrift nur bis zum Ort verortet"))]
                tracker.step("website", cand["from"], f"{cand['street']}, {cand['postal_code']} {cand['city']}",
                             "Standort und 3D-Modell aus dieser Anschrift gebaut", "ok", cand.get("cite"))
                break
    if report.sections.get("site", {}).get("found") and not {"mapillary", "panoramax", "orthophoto"} <= off:
        rows = (reg or {}).get("financials") or []
        staff = (rows[-1] if rows else {}).get("employees") or ((wd or {}).get("employees") or {}).get("value")
        try:
            await siteview.investigate(core, http, report, (reg or {}).get("name") or name, {
                "purpose": (reg or {}).get("purpose", ""), "employees": staff,
                "industry": ", ".join((wd or {}).get("industry") or [])})
        except SourceError as exc:
            report.error("orthophoto", str(exc))
    mark("siteview")
    if web and web.get("reachable"):
        try:
            await images.investigate(core, http, web["pages"], report, name, web["host"],
                                     core.get("google_vision_api_key") if "reverse_image" not in off else "",
                                     max(0, min(core.get_int("osint_reverse_max", 6), 16)))
        except SourceDisabled:
            pass
        except SourceError as exc:
            report.error("web", str(exc))
    mark("images")
    # --- Querverbindungen, letzte Runde: Fundstellen der Rückwärtssuche und was die erste Runde aufgeworfen hat ---
    tracker.seed()
    try:
        await tracker.run(1)
    except Exception:  # noqa: BLE001
        log.exception("Querverbindungen fehlgeschlagen")
    tracker.finish()
    mark("trails")
    if "openregister" not in off and not options.get("no_dig"):
        try:
            await dig.investigate(core, http, report, reg, dig.depth(core))
        except Exception:  # noqa: BLE001 – die Nachrecherche ist Zugabe und darf den Bericht nie verhindern
            log.exception("Nachrecherche fehlgeschlagen")
            report.errors.append({"source": "openregister", "source_name": "Nachrecherche",
                                  "message": "Die Nachrecherche ist fehlgeschlagen."})
    mark("dig")
    if core.get_bool("osint_scout") and not ambiguous:
        site = report.sections.get("site") or {}
        hq_city = (((reg or {}).get("city") or imp.get("city") or options.get("city", "") or "").strip()
                   .split("\n")[0].strip())  # nur die erste Zeile – Impressen ohne Umbruch liefern sonst den Rest mit
        loc = None
        if site.get("found") and site.get("lat") is not None:
            loc = {"lat": site["lat"], "lon": site["lon"],
                   "radius_km": float(max(2, min(core.get_int("osint_scout_radius_km", 25), 100))),
                   "name": hq_city, "label": site.get("address") or site.get("label") or ""}
        known = [f"{f['label']}: {f['value']}" for f in report.facts[:12]]
        subject = {"kind": "company", "name": name, "location": loc,
                   "city": hq_city,
                   "own_hosts": [web["host"]] if web and web.get("host") else [], "known": known}
        try:
            await scout.investigate(core, http, report, subject, _scout_progress(core, case["id"]))
        except Exception:  # noqa: BLE001 – der KI-Ermittler ist Zugabe und darf den Bericht nie verhindern
            log.exception("KI-Ermittler fehlgeschlagen")
    mark("scout")
    consistency.check(report, query, options)
    mark("check")
    report.sections["links"] = news.manual_links(name, (record or {}).get("country", options.get("country", "")))


async def _website(core: Core, http: OsintHttp, report: Report, host: str) -> dict | None:
    try:
        return await webintel.investigate(core, http, domain.normalize_domain(host), report)
    except (SourceError, InvalidTarget) as exc:
        report.error("web", str(exc))
        return None


def _partner_view(report: Report, partial: Report) -> None:
    """Bei der Prüfung eines Geschäftspartners zählen Alter, Erreichbarkeit und Fälschbarkeit der Domain –
    nicht die Härtung seiner IT. Technische Detailbefunde bleiben in den Abschnitten sichtbar."""
    for finding in partial.findings:
        if finding["area"] in ("Registrierung", "Archiv") and finding["title"] != "Keine Transfersperre":
            report.findings.append(finding)
        elif finding["area"] == "Datenlecks" and finding["severity"] != "ok":
            report.findings.append({**finding, "advice": "Mit Phishing-Mails im Namen des Partners rechnen und "
                                                         "Zahlungsänderungen telefonisch bestätigen."})
        elif finding["area"] == "E-Mail" and finding["title"] in ("Kein SPF-Eintrag", "Keine DMARC-Richtlinie"):
            report.findings.append({**finding, "severity": "niedrig", "title": finding["title"] + " beim Partner",
                                    "advice": "Absender dieser Domain lassen sich leicht fälschen: Änderungen von "
                                              "Bankverbindungen per E-Mail immer telefonisch rückbestätigen."})
        elif finding["area"] == "Website" and finding["title"].startswith("Website per HTTPS nicht erreichbar"):
            report.findings.append(finding)
    report.facts += [f for f in partial.facts if f["label"] in ("Registriert seit", "Registrar", "Website",
                                                               "Erste Archivaufnahme")]
    for key, value in partial.sections.items():
        report.sections.setdefault(key, value)
    report.errors += partial.errors
    if report.timeline is None:
        report.timeline = partial.timeline


def _spawn_company_checks(core: Core, case: dict, user: dict | None, report: Report) -> list[str]:
    """Legt zu den Firmen einer geprüften Person eigene Firmenprüfungen an (noch ohne sie auszuführen)."""
    planned = (report.sections.get("person") or {}).get("company_checks") or []
    out: list[str] = []
    if not planned or user is None:
        return out
    for item in planned:
        try:
            child = create_case(core, user, "company", item["name"], case["purpose"],
                                f"Folgeprüfung zur Personenprüfung „{case['target']}“: {item['reason']}"[:480],
                                {"register_id": item["company_id"], "parent": case["id"], "parent_target": case["target"]},
                                case.get("channel") or "web")
        except OsintError as exc:
            item["error"] = str(exc)
            continue
        item["case_id"] = child["id"]
        out.append(child["id"])
    return out


async def _run_children(core: Core, parent_id: str, children: list[str]) -> None:
    for child_id in children:
        try:
            await run_case(core, child_id)
        except Exception:  # noqa: BLE001
            log.exception("Folgeprüfung %s zu %s fehlgeschlagen", child_id, parent_id)


@usage.in_area("osint")
async def run_case(core: Core, case_id: str, options: dict | None = None, children: str = "background") -> dict:
    """``children``: Folgeprüfungen (Firmen einer Person) im Hintergrund starten, abwarten („wait“) oder weglassen."""
    case = core.db.one("SELECT * FROM osint_cases WHERE id = ?", (case_id,))
    if not case:
        raise OsintError("Recherche nicht gefunden.")
    options = options if options is not None else json.loads(case["options"] or "{}")
    user = core.user_by_id(case["user_id"])
    started = time.monotonic()
    report = Report(case["kind"], case["target"])
    status = "fertig"
    cancelled: asyncio.CancelledError | None = None
    async with OsintHttp(core.http_transport, disabled_sources(core)) as http:
        try:
            await _run(core, case, report, http, options)
        except asyncio.CancelledError as exc:
            # Abgebrochen (z. B. Auftrag des KI-Teams): sofort aufhören, aber das bisher Gefundene behalten
            cancelled, status = exc, "abgebrochen"
            report.errors.append({"source": "", "source_name": "Ægis",
                                  "message": "Vorzeitig beendet – das Ergebnis zeigt den Stand bis dahin."})
        except Exception:  # noqa: BLE001 – ein Fehler in einem Modul darf den Fall nicht hängen lassen
            log.exception("OSINT-Recherche %s fehlgeschlagen", case_id)
            status = "fehler"
            report.errors.append({"source": "", "source_name": "Ægis", "message": "Interner Fehler bei der Recherche."})
        requests = http.log()
    if cancelled is not None:
        _finish(core, case, user, report, requests, status, started)
        raise cancelled
    spawned = _spawn_company_checks(core, case, user, report) if status == "fertig" and children != "none" else []
    _mark(core, case_id)("followup")
    result = _finish(core, case, user, report, requests, status, started)
    if spawned and children == "wait":
        await _run_children(core, case_id, spawned)
        return get_case(core, case_id, user)
    if spawned:
        tasks: set = core.__dict__.setdefault("_osint_tasks", set())
        task = asyncio.create_task(_run_children(core, case_id, spawned))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return get_case(core, case_id, user)
    return result


def _person_images(core: Core) -> dict:
    """Hochgeladene Referenzbilder (nur im Speicher, eine Stunde) – Metadaten und eine kleine Vorschau."""
    store = core.__dict__.setdefault("_osint_person_images", {})
    for token in [t for t, item in store.items() if item["ts"] < time.time() - 3600]:
        store.pop(token, None)
    return store


def person_image(core: Core, user: dict, name: str, data: bytes) -> dict:
    """Liest Metadaten eines Referenzbildes. Das Bild selbst wird nicht gespeichert – nur eine Vorschau ohne
    Metadaten im Ergebnis. Keine Gesichtserkennung."""
    import base64
    import io

    from PIL import Image, UnidentifiedImageError

    from ..media import register_heif

    if not allowed(core, user):
        raise OsintError("Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.")
    if not data or len(data) > 25 * 1024 * 1024:
        raise OsintError("Bitte ein Foto bis 25 MB auswählen.")
    register_heif()
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise OsintError("Die Datei ist kein lesbares Bild.") from exc
    try:
        meta = metadata.inspect(name if "." in name else f"{name}.jpg", data)
    except Exception:  # noqa: BLE001 – ohne Metadaten geht es trotzdem
        meta = {}
    fields = (meta or {}).get("fields") or {}
    pick = lambda *keys: next((str(fields[k])[:80] for k in keys if fields.get(k)), "")  # noqa: E731
    token = secrets.token_urlsafe(12)
    thumb = "data:image/jpeg;base64," + base64.b64encode(images._jpeg(image, 360, 72)).decode()
    info = {"token": token, "name": name[:120], "thumb": thumb, "taken": pick("Aufgenommen am", "Erstellt am"),
            "camera": pick("Kamera-Modell", "Kamera", "Gerät"), "software": pick("Software", "Bearbeitet mit"),
            "gps": (meta or {}).get("gps"), "width": image.width, "height": image.height}
    _person_images(core)[token] = {"ts": time.time(), "info": info, "probe": images._jpeg(image, 1024, 82),
                                   "user_id": user["id"]}
    return info


def candidate_dossier(core: Core, user: dict, case: dict, number: int, author: str = "nutzer") -> dict:
    """Personen-Akte aus einem Kandidaten: eigene Recherche-Akte mit dem Profil als Eintrag."""
    from . import dossier

    if case["kind"] != "personcheck":
        raise OsintError("Nur Personenprüfungen haben Kandidaten.")
    if case["status"] == "laeuft" and (case.get("result") or {}).get("phase") != "schnell":
        raise OsintError("Die Prüfung läuft noch – bitte warten, bis die Kandidaten feststehen.")
    section = ((case.get("result") or {}).get("sections") or {}).get("person") or {}
    cand = next((c for c in section.get("candidates") or [] if c["n"] == number), None)
    if cand is None:
        raise OsintError("Kandidat nicht gefunden.")
    title = f"Personen-Akte: {cand['name']}" + (f" ({cand['city']})" if cand["city"] else "")
    item = dossier.create(core, user, title, f"Kandidat {number} der Personenprüfung vom "
                          f"{dt.datetime.fromtimestamp(case['created_at']).strftime('%d.%m.%Y')} · Zweck: "
                          f"{case['purpose_label']} ({case['purpose_note']}) · Übereinstimmung {cand['match']} %")
    title_, content, data = dossier.snapshot(case, number)
    dossier.add_item(core, item["id"], user, "recherche", title_, content, data=data, author=author, case_id=case["id"])
    return dossier.get(core, item["id"], user)


def _interim(core: Core, case: dict, report: Report, http: OsintHttp, started: float) -> None:
    """Zwischenergebnis der schnellen Prüfung speichern – die tiefe Recherche läuft weiter."""
    result = report.to_dict()
    result["charts"] = render_charts(report)
    result["duration_ms"] = round((time.monotonic() - started) * 1000)
    result["request_count"] = sum(1 for r in http.requests if not r.cached)
    result["summary"] = summary_line(result)
    result["phase"] = "schnell"
    core.db.x("UPDATE osint_cases SET result = ?, summary = ? WHERE id = ?",
              (json.dumps(result, ensure_ascii=False, default=str), result["summary"], case["id"]))


def render_charts(report: Report) -> list[dict]:
    """Diagramme mit demselben Layout wie im Chat: SVG für die Oberfläche, Tabelle als Alternative."""
    specs = list(report.charts)
    if report.timeline and report.timeline.get("points"):
        points = report.timeline["points"][-24:]
        specs.append({"key": "zeitreihe", "title": report.timeline["title"], "type": "saeulen",
                      "labels": [p["label"] for p in points],
                      "series": [{"name": report.timeline.get("unit") or "Anzahl", "values": [p["value"] for p in points]}],
                      "unit": ""})
    out = []
    for raw in specs:
        try:
            spec = chart_service.normalize(raw["title"], raw["type"], raw["labels"], raw["series"], raw.get("unit", ""))
            scene = chart_service.layout(spec)
        except chart_service.ChartError as exc:
            log.warning("Diagramm %s: %s", raw.get("key"), exc)
            continue
        out.append({"key": raw.get("key", ""), "spec": spec, "svg": chart_service.to_svg(scene, spec["title"]),
                    "table": chart_service.table_rows(spec)})
    return out


def _finish(core: Core, case: dict, user: dict | None, report: Report, requests: list[dict], status: str,
            started: float) -> dict:
    result = report.to_dict()
    result["charts"] = render_charts(report)
    result["duration_ms"] = round((time.monotonic() - started) * 1000)
    result["request_count"] = sum(1 for r in requests if not r["cached"])
    result["summary"] = summary_line(result)
    if not report.sections and report.errors and status == "fertig":
        status = "fehler"
    core.db.x("UPDATE osint_cases SET status = ?, score = ?, risk = ?, summary = ?, result = ?, finished_at = ? "
              "WHERE id = ?", (status, result["score"], result["risk"], result["summary"],
                               json.dumps(result, ensure_ascii=False, default=str), now(), case["id"]))
    if requests:
        sanctions.log_requests(core, case["id"], case.get("user_id") or (user or {}).get("id"), requests)
    _progress(core).pop(case["id"], None)
    if status == "fertig":
        _start_deep(core, case)
    return get_case(core, case["id"], user)


def known_websites(options: dict) -> list[str]:
    """Websites, die der Auftraggeber kennt: ``websites`` (Liste) und ``domain`` (bei Personen: wo die Person
    öffentlich steht)."""
    found = options.get("websites") or []
    if isinstance(found, str):
        found = [found]
    domain_hint = options.get("domain") or []
    found = [*found, *([domain_hint] if isinstance(domain_hint, str) else domain_hint)]
    return [str(item).strip() for item in found if str(item or "").strip()][:8]


def _start_deep(core: Core, case: dict) -> None:
    """„Danach Tiefenrecherche mit lokaler KI“: startet sie, sobald die Standardprüfung fertig ist."""
    options = case.get("options") or {}
    if isinstance(options, str):
        options = json.loads(options or "{}")
    minutes = int(options.get("deep_minutes") or 0)
    owner = core.user_by_id(case.get("user_id") or "") if case.get("user_id") else None
    if not minutes or not owner:
        return
    from ..localai.research import ResearchError, research

    try:
        research(core).start(owner, case["id"], options.get("deep_question") or "", minutes,
                             channel=case.get("channel") or "web", seeds=known_websites(options))
    except ResearchError as exc:
        log.info("Tiefenrecherche zu %s nicht gestartet: %s", case["id"], exc)
        core.db.x("UPDATE osint_cases SET options = ? WHERE id = ?",
                  (json.dumps({**options, "deep_error": str(exc)[:300]}, ensure_ascii=False), case["id"]))


async def investigate_file(core: Core, user: dict, name: str, data, channel: str = "web") -> dict:
    """data: Bytes oder – bei Videos/Audio – ein Dateiobjekt, das nur stückweise gelesen wird."""
    if not metadata.supported(name):
        raise OsintError(f"Metadaten lassen sich für {metadata.SUPPORTED_TEXT} prüfen.")
    try:
        meta = await asyncio.to_thread(metadata.inspect, name, data)
    except metadata.MetadataError as exc:
        meta = {"error": str(exc)}
    return investigate_metadata(core, user, name, meta, channel)


def investigate_metadata(core: Core, user: dict, name: str, meta: dict, channel: str = "web") -> dict:
    """Bewertet bereits gelesene Metadaten (z. B. eines Chat-Anhangs) als eigene Recherche."""
    case = create_case(core, user, "file", name, "datenleck", channel=channel)
    started = time.monotonic()
    report = Report("file", name)
    status = "fertig"
    if meta.get("error"):
        report.errors.append({"source": "", "source_name": "Datei", "message": meta["error"]})
        status = "fehler"
    else:
        metadata.evaluate(name, meta, report)
    _mark(core, case["id"])("file")
    return _finish(core, case, user, report, [], status, started)


async def find_companies(core: Core, user: dict, query: str) -> list[dict]:
    """Kandidaten aus dem Handelsregister zu einem Namen – damit vor der Recherche die richtige Firma feststeht."""
    if not allowed(core, user):
        raise OsintError("Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.")
    text = " ".join((query or "").split())
    if len(text) < 3 or len(text) > 160 or "@" in text:
        raise OsintError("Bitte mindestens drei Zeichen des Firmennamens angeben.")
    if "openregister" in disabled_sources(core):
        return []
    async with OsintHttp(core.http_transport, disabled_sources(core)) as http:
        try:
            found = await register.search(http, core.get(register.KEY_SETTING), text)
        except SourceError as exc:
            raise OsintError(str(exc)) from exc
        finally:
            if http.requests:
                sanctions.log_requests(core, None, user["id"], http.log())
    return found


def site_image(core: Core, case_id: str, user: dict | None, style: str = "sensor") -> bytes:
    """3D-Ansicht des Firmensitzes einer Recherche als PNG."""
    from . import scene3d

    case = get_case(core, case_id, user)
    scene = ((case.get("result") or {}).get("sections") or {}).get("site") or {}
    if not scene.get("found"):
        raise OsintError("Standortmodell nicht gefunden – zu dieser Recherche gibt es keines.")
    return scene3d.render(scene, style=style if style in scene3d.STYLES else "sensor", title=scene.get("name") or "",
                          subtitle=scene.get("address") or "")


def case_out(row: dict, include_result: bool = True, progress: dict | None = None) -> dict:
    out = {"id": row["id"], "kind": row["kind"], "kind_label": KINDS.get(row["kind"], row["kind"]),
           "target": row["target"], "purpose": row["purpose"], "purpose_label": PURPOSES.get(row["purpose"], ""),
           "purpose_note": row["purpose_note"], "status": row["status"], "score": row["score"], "risk": row["risk"],
           "summary": row["summary"], "channel": row["channel"], "created_at": row["created_at"],
           "finished_at": row["finished_at"], "expires_at": row["expires_at"], "user_name": row.get("user_name", ""),
           "options": json.loads(row.get("options") or "{}")}
    if include_result:
        out["result"] = json.loads(row["result"] or "{}")
    if progress:
        out["progress"] = progress
    return out


def _linked(core: Core, case: dict) -> list[dict]:
    """Verknüpfte Recherchen: die Firmenprüfungen zu einer Person – bzw. die Personenprüfung, aus der eine entstand."""
    ids = [c["case_id"] for c in (((case.get("result") or {}).get("sections") or {}).get("person") or {}).get(
        "company_checks") or [] if c.get("case_id")]
    # auch von Hand gestartete Folgeprüfungen („Spuren“): sie tragen die Ausgangsrecherche in ihren Optionen
    marker = json.dumps({"parent": case["id"]}, ensure_ascii=False)[1:-1]
    for row in core.db.q("SELECT id FROM osint_cases WHERE options LIKE ? ORDER BY created_at LIMIT 30",
                         (f"%{marker}%",)):
        if row["id"] not in ids:
            ids.append(row["id"])
    relation = {i: "folge" for i in ids}
    parent = (case.get("options") or {}).get("parent")
    if parent:
        ids.append(parent)
        relation[parent] = "ausgang"
    if not ids:
        return []
    rows = core.db.q(f"SELECT id, kind, target, status, score, risk, summary FROM osint_cases WHERE id IN "
                     f"({','.join('?' * len(ids))})", ids)
    by_id = {r["id"]: r for r in rows}
    return [{**by_id[i], "kind_label": KINDS.get(by_id[i]["kind"], ""), "relation": relation[i],
             "running": by_id[i]["status"] == "laeuft"} for i in ids if i in by_id]


def get_case(core: Core, case_id: str, user: dict | None, deep: bool = True) -> dict:
    """deep: auch die Tiefenrecherchen mit lokaler KI zu dieser Recherche (Stand, Plan, Bericht)."""
    row = core.db.one("SELECT c.*, u.name AS user_name FROM osint_cases c LEFT JOIN users u ON u.id = c.user_id "
                      "WHERE c.id = ?", (case_id,))
    if not row or (user is not None and user.get("role") != "admin" and row["user_id"] != user["id"]):
        raise OsintError("Recherche nicht gefunden.")
    out = case_out(row, progress=_progress(core).get(case_id))
    out["linked"] = _linked(core, out)
    if deep:
        from ..localai.research import research

        out["deep"] = research(core).for_case(case_id)
    return out


def list_cases(core: Core, user: dict, limit: int = 100) -> list[dict]:
    purge_expired(core)
    if user.get("role") == "admin":
        rows = core.db.q("SELECT c.*, u.name AS user_name FROM osint_cases c LEFT JOIN users u ON u.id = c.user_id "
                         "ORDER BY c.created_at DESC LIMIT ?", (limit,))
    else:
        rows = core.db.q("SELECT c.*, u.name AS user_name FROM osint_cases c LEFT JOIN users u ON u.id = c.user_id "
                         "WHERE c.user_id = ? ORDER BY c.created_at DESC LIMIT ?", (user["id"], limit))
    return [case_out(r, include_result=False) for r in rows]


def delete_case(core: Core, case_id: str, user: dict) -> None:
    case = get_case(core, case_id, user, deep=False)
    from ..localai.research import research

    research(core).drop_case(case_id)
    core.db.x("DELETE FROM osint_cases WHERE id = ?", (case_id,))
    core.audit("osint_case_deleted", f"{case['kind_label']}: {case['target']}", user)


def purge_expired(core: Core) -> int:
    """Speicherbegrenzung: abgelaufene Recherchen und ihr Anfrageprotokoll löschen."""
    expired = [r["id"] for r in core.db.q("SELECT id FROM osint_cases WHERE expires_at < ?", (now(),))]
    if expired:
        marks = ",".join("?" * len(expired))
        core.db.x(f"DELETE FROM osint_requests WHERE case_id IN ({marks})", expired)
        core.db.x(f"DELETE FROM osint_cases WHERE id IN ({marks})", expired)
    days = max(1, core.get_int("osint_retention_days", 90))
    core.db.x("DELETE FROM osint_requests WHERE ts < ?", (now() - days * 86400,))
    from .dossier import purge_expired as purge_dossiers

    purge_dossiers(core)
    return len(expired)


def requests_for(core: Core, case_id: str | None = None, limit: int = 300) -> list[dict]:
    if case_id:
        return core.db.q("SELECT * FROM osint_requests WHERE case_id = ? ORDER BY id", (case_id,))
    return core.db.q("SELECT r.*, u.name AS user_name, c.target, c.kind, c.purpose FROM osint_requests r "
                     "LEFT JOIN users u ON u.id = r.user_id LEFT JOIN osint_cases c ON c.id = r.case_id "
                     "ORDER BY r.id DESC LIMIT ?", (limit,))


def sources_overview(core: Core) -> list[dict]:
    from .sources import source_out

    switched_off = sanctions.core_disabled(core)
    return [source_out(source, source.id not in switched_off,
                       not source.key_setting or bool(core.get(source.key_setting))) for source in SOURCES]


# --- Bericht -------------------------------------------------------------------------
def _cell(text) -> str:
    return str(text if text is not None else "").replace("|", "/").replace("\n", " ").strip()


def _register_markdown(reg: dict) -> list[str]:
    def money(value):
        return finance.money(value, "EUR")
    lines = [f"## Handelsregister: {reg['name']}", "",
             " · ".join(p for p in (reg["register"], reg["legal_form_label"], reg["status_label"], reg["address"]) if p), ""]
    rows = reg.get("financials") or []
    if rows:
        lines += ["| Geschäftsjahr | Umsatz | Jahresergebnis | Eigenkapital | Bilanzsumme | Mitarbeiter |",
                  "|---|---|---|---|---|---|"]
        lines += [f"| {r['year']} | {money(r['revenue'])} | {money(r['earnings'])} | {money(r['equity'])} | "
                  f"{money(r['total_assets'])} | {finance.de(r['employees']) if r['employees'] is not None else '–'} |"
                  for r in rows]
        lines.append("")
    if reg.get("management"):
        lines += ["**Vertretung:** " + ", ".join(
            f"{p['name']} ({p['role']}{', seit ' + german_date(p['since']) if p['since'] else ''})"
            for p in reg["management"][:10]), ""]
    if reg.get("owners"):
        lines += ["**Gesellschafter:** " + ", ".join(
            o["name"] + (f" ({finance.de(o['share'], 1)} %)" if o["share"] is not None else "")
            for o in reg["owners"][:12]), ""]
    return lines


def _consistency_markdown(section: dict) -> list[str]:
    label = {"ok": "stimmt überein", "abweichung": "**weicht ab**", "einzeln": "nur eine Quelle"}
    lines = ["## Quellenabgleich", "", "| Merkmal | Werte je Quelle | Urteil |", "|---|---|---|"]
    lines += [f"| {_cell(r['field'])} | " + "; ".join(f"{_cell(c['source'])}: {_cell(c['value'])}" for c in r["values"])
              + f" | {label.get(r['status'], r['status'])} |" for r in section["rows"]]
    return lines + [""]


def _ai_markdown(ai: dict) -> list[str]:
    lines = [f"## KI-Analyse ({ai.get('provider_label') or ai.get('provider')}, Modell {ai.get('model')})", "",
             "*Einschätzung eines Sprachmodells auf Grundlage dieser Recherche – Hinweise, keine Tatsachen. Die "
             "Risikobewertung oben bleibt davon unberührt.*", ""]
    if ai.get("summary"):
        lines += [ai["summary"], ""]
    for item in ai.get("items") or []:
        lines += [f"- **{item['title']}** ({item['weight']}, Sicherheit {item['confidence']}) – {item['text']} "
                  f"Belege: {', '.join(item['evidence'])}"]
    if ai.get("questions"):
        lines += ["", "**Rückfragen an den Geschäftspartner:**"] + [f"- {q}" for q in ai["questions"]]
    if ai.get("steps"):
        lines += ["", "**Nächste Schritte:**"] + [f"- {q}" for q in ai["steps"]]
    return lines + [""]


def _web_markdown(sections: dict) -> list[str]:
    """Impressum, Social Media, Bilder der Website und EU-Ausschreibungen."""
    lines: list[str] = []
    imp = sections.get("imprint") or {}
    if imp.get("found"):
        address = ", ".join(x for x in (imp.get("co"), imp.get("street"),
                                        f"{imp.get('postal_code', '')} {imp.get('city', '')}".strip()) if x)
        rows = [("Firma", imp.get("name")), ("Anschrift", address),
                ("Register", f"{imp.get('register_type') or 'HRB'} {imp['register_number']}"
                 + (f", {imp['register_court']}" if imp.get("register_court") else "") if imp.get("register_number") else ""),
                ("USt-IdNr.", imp.get("vat_id")), ("Vertretung", ", ".join(imp.get("management") or [])),
                ("Kontakt", " · ".join(x for x in (imp.get("phone"), imp.get("email")) if x)),
                ("Gelesen mit", imp.get("method", "") + (f" ({imp['ai_model']})" if imp.get("ai_model") else ""))]
        lines += ["## Impressum", "", f"Quelle: {imp.get('url')}", "", "| Angabe | Wert |", "|---|---|"]
        lines += [f"| {k} | {_cell(v)} |" for k, v in rows if v] + [""]
        if imp.get("address_from"):
            lines += [f"Das Impressum nennt keine Anschrift – sie stammt aus: {imp['address_from']}.", ""]
    elif imp.get("reachable") and "found" in imp:
        lines += ["## Impressum", "", "Auf der Website wurde kein Impressum gefunden.", ""]
    social = sections.get("social") or {}
    if social.get("profiles") or social.get("placeholders"):
        lines += ["## Social Media", "", "| Netzwerk | Profil | Passt zum Namen | Adresse |", "|---|---|---|---|"]
        lines += [f"| {p['label']} | {_cell(p['handle'])} | {'ja' if p.get('fits', True) else 'nein'} | {p['url']} |"
                  for p in social.get("profiles") or []]
        lines += [f"| {p['label']} | Platzhalter | – | {p['url']} |" for p in social.get("placeholders") or []]
        if social.get("person_profiles"):
            lines.append(f"\n{social['person_profiles']} verlinkte Personenprofile wurden nicht ausgewertet.")
        lines.append("")
    pictures = (sections.get("images") or {}).get("items") or []
    if pictures:
        lines += ["## Bilder der Website", "", "| Bild | Seite | Inhalt | Metadaten | Fundstellen |", "|---|---|---|---|---|"]
        for img in pictures:
            vision = img.get("vision") or {}
            content = " – ".join(x for x in (vision.get("kind_label"), vision.get("description")) if x) or img.get("alt") or "–"
            meta = ", ".join(f"{k}: {v}" for k, v in (img.get("exif") or {}).items())
            if img.get("gps"):
                meta += (", " if meta else "") + f"GPS {img['gps']['lat']:.4f}, {img['gps']['lon']:.4f}" \
                        + (f" ({img['gps_km']:.0f} km vom Sitz)" if img.get("gps_km") is not None else "")
            rev = img.get("reverse") or {}
            found = ", ".join((img.get("stock") or []) + rev.get("elsewhere", [])[:3]) or ("keine" if rev and not rev.get("error") else "–")
            lines.append(f"| [{img['id']}]({img['url']}) | {img['page_kind']} | {_cell(content)} | {_cell(meta or '–')} | {_cell(found)} |")
        lines.append("")
    trails_md = sections.get("trails") or {}
    if trails_md.get("steps"):
        lines += ["## Querverbindungen", "", "Funde einer Quelle stoßen die nächste an "
                  f"({trails_md.get('rounds') or 1} Runden):", ""]
        lines += [f"{st['n']}. **{_cell(st['source'])}** → {_cell(st['found'])} – {_cell(st['outcome'])}"
                  for st in trails_md["steps"][:24]]
        sites = [x for x in trails_md.get("sites") or [] if x.get("relation") not in ("offline", "verzeichnis")]
        if sites:
            lines += ["", "| Domain | Impressum nennt | Zuordnung | Gefunden über |", "|---|---|---|---|"]
            lines += [f"| {x['host']} | {_cell(', '.join(v for v in (x.get('name'), x.get('address'), x.get('register')) if v) or '–')}"
                      f" | {x.get('relation_label', '')} | {_cell(x.get('why', ''))} |" for x in sites[:12]]
        if trails_md.get("leads"):
            lines += ["", "Spuren zum Weiterprüfen: " + "; ".join(f"{_cell(l['target'])} ({_cell(l['reason'])})"
                                                                 for l in trails_md["leads"][:8])]
        lines.append("")
    ted = sections.get("tenders") or {}
    if ted.get("items") or ted.get("unassigned_count") or "found" in ted:
        lines += ["## EU-Ausschreibungen (TED)", ""]
        if ted.get("items"):
            lines += ["| Datum | Rolle | Auftraggeber | Gegenstand | Wert | Zuordnung |", "|---|---|---|---|---|---|"]
            lines += [f"| {i['date']} | {i['role']} | {_cell(i['buyer'])} | [{_cell(i['title'][:90])}]({i['url']}) | "
                      f"{tenders._money(i['value'], i['currency'])} | {i['matched_by']} |" for i in ted["items"]]
        else:
            lines.append("Keine zugeordneten Bekanntmachungen.")
        if ted.get("unassigned_count"):
            lines.append(f"\n{ted['unassigned_count']} Bekanntmachung(en) mit ähnlichem Namen, aber anderem Ort – nicht "
                         "zugeordnet.")
        lines.append("")
    return lines


def report_markdown(case: dict) -> str:
    result = case.get("result") or {}
    created = dt.datetime.fromtimestamp(case["created_at"]).strftime("%d.%m.%Y %H:%M")
    lines = [f"# OSINT-Bericht: {case['target']}", "",
             f"**Art:** {case['kind_label']} · **Zweck:** {case['purpose_label']}"
             + (f" ({case['purpose_note']})" if case.get("purpose_note") else ""),
             f"**Erstellt:** {created} von {case.get('user_name') or 'Ægis'} · **Fall:** {case['id']} · "
             f"**Löschung:** {dt.datetime.fromtimestamp(case['expires_at']).strftime('%d.%m.%Y')}", "",
             "## Ergebnis", "",
             f"Risiko **{result.get('risk', '–')}** – {result.get('score', '–')} von 100 Punkten. "
             f"{result.get('summary', '')}", ""]
    persons = (result.get("sections") or {}).get("person") or {}
    if persons:
        loc = persons.get("location") or {}
        lines += [f"**Modus:** {persons.get('mode_label', '')}" + (f" · **Standort:** {loc.get('label') or loc.get('name')} "
                                                                    f"(Umkreis {loc.get('radius_km', 10):g} km)" if loc else
                                                                    " · ohne Standort"), ""]
        for cand in persons.get("candidates") or []:
            lines += [person.candidate_markdown(case, cand, result.get("sources") or []), ""]
        lines += ["## Bewusst weggelassen", ""] + [f"- **{o['title']}** – {o['text']}" for o in persons.get("omitted") or []]
        lines.append("")
    facts = result.get("facts") or []
    if facts:
        lines += ["## Eckdaten", "", "| Merkmal | Wert | Quelle |", "|---|---|---|"]
        lines += [f"| {_cell(f['label'])} | {_cell(f['value'])} | {'[' + str(f['source']) + ']' if f.get('source') else ''} |"
                  for f in facts]
        lines.append("")
    findings = [f for f in result.get("findings") or [] if f["severity"] != "ok"]
    good = [f for f in result.get("findings") or [] if f["severity"] == "ok"]
    if findings:
        lines += ["## Befunde", "", "| Schwere | Bereich | Befund | Empfehlung | Quelle |", "|---|---|---|---|---|"]
        for f in findings:
            title = f"**{_cell(f['title'])}**" + (f" – {_cell(f['detail'])}" if f.get("detail") else "")
            lines.append(f"| {SEVERITY_LABEL[f['severity']]} | {_cell(f['area'])} | {title} | {_cell(f['advice'])} | "
                         + " ".join(f"[{n}]" for n in f["sources"]) + " |")
        lines.append("")
    if good:
        lines += ["## In Ordnung", ""] + [f"- **{f['title']}** – {f['detail']}" for f in good] + [""]
    sections = result.get("sections") or {}
    lines += scout_markdown(sections.get("scout"))
    hits = (sections.get("sanctions") or {}).get("hits") or []
    if hits:
        lines += ["## Sanktionslisten: mögliche Treffer", "", "| Geprüfter Name | Listeneintrag | Liste | Ähnlichkeit | "
                  "Programm | Hinweise |", "|---|---|---|---|---|---|"]
        lines += [f"| {_cell(h['query'])} | {_cell(h['name'])} ({_cell(h['kind_label'])}) | {h['list_label']} "
                  f"{_cell(h['ref'])} | {round(h['score'] * 100)} % | {_cell(h['programme'])} | "
                  f"{_cell(', '.join(h['notes']))} |" for h in hits]
        lines.append("")
    looks = (sections.get("lookalikes") or {}).get("registered") or []
    if looks:
        lines += ["## Verwechselbare Domains", "", "| Domain | Art | Website | E-Mail | Einschätzung |",
                  "|---|---|---|---|---|"]
        lines += [f"| {_cell(r['display'])} | {_cell(r['type'])} | {'ja' if r['a'] else 'nein'} | "
                  f"{'ja' if r['mx'] else 'nein'} | {SEVERITY_LABEL[r['risk']]} |" for r in looks[:40]]
        lines.append("")
    reg = sections.get("register") or {}
    if reg.get("found"):
        lines += _register_markdown(reg)
    if (sections.get("consistency") or {}).get("rows"):
        lines += _consistency_markdown(sections["consistency"])
    site = sections.get("site") or {}
    if site.get("found") and site.get("hq"):
        hq = site["hq"]
        lines += ["## Standort", "", f"{site['address']} – {hq['kind_label']}, "
                  f"{'' if hq['levels_known'] else 'etwa '}{hq['levels']} Geschosse, rund {hq['footprint']} m² "
                  f"Grundfläche. Karte: {site['map_url']} ({site['attribution']})", ""]
    view = sections.get("siteview") or {}
    if view.get("ortho") or view.get("photos"):
        lines += ["## Standortbilder", ""]
        if view.get("ortho"):
            o = view["ortho"]
            lines.append(f"- Luftbild: {o['state']}, {o['credit']} ({o['license']}), {o['size_m']} × {o['size_m']} m")
        for p in view.get("photos") or []:
            lines.append(f"- Straßenfoto {p['provider']} vom {p['captured'] or '–'}, {p['distance']} m entfernt"
                         f"{', Blick aufs Gebäude' if p['facing'] else ''}: {p['url']}")
        check = view.get("assessment") or {}
        if check and not check.get("error"):
            lines.append(f"- KI-Abgleich ({check.get('model')}): {check['building_label']} – {check['fits_label']}. "
                         f"{check.get('reason', '')}" + (f" Firmenschild: „{check['company_sign']}“."
                                                         if check.get("company_sign") else ""))
        lines.append("")
    lines += _web_markdown(sections)
    ai = sections.get("ai") or {}
    if ai and not ai.get("error"):
        lines += _ai_markdown(ai)
    articles = (sections.get("news") or {}).get("articles") or []
    if articles:
        lines += ["## Presse", ""] + [f"- {a['date']} · {a['domain']}: {a['title']}"
                                      + (f" (**{', '.join(a['flags'])}**)" if a["flags"] else "") for a in articles[:15]]
        lines.append("")
    subs = (sections.get("certificates") or {}).get("subdomains") or []
    if subs:
        lines += ["## Öffentlich bekannte Subdomains (Zertifikatstransparenz)", "", ", ".join(subs[:80]), ""]
    sources = result.get("sources") or []
    if sources:
        lines += ["## Quellen", ""]
        lines += [f"{s['n']}. {s['title']} ({s['source_name']}) – {s['url']} – abgerufen "
                  f"{dt.datetime.fromtimestamp(s['retrieved_at']).strftime('%d.%m.%Y %H:%M')}" for s in sources]
        lines.append("")
    errors = result.get("errors") or []
    if errors:
        lines += ["## Nicht oder nur teilweise verfügbare Quellen", ""]
        lines += [f"- {e['source_name']}: {e['message']}" for e in errors] + [""]
    lines += deep_markdown(case)
    lines += ["## Rechtlicher Hinweis", "", legal_note(case)]
    return "\n".join(lines)


def scout_markdown(section: dict | None) -> list[str]:
    """KI-Ermittler im Bericht: Fazit, Suchradius, Teil-Agenten und belegte Funde."""
    if not section:
        return []
    stats = section.get("stats") or {}
    area = section.get("area") or {}
    lines = ["## KI-Ermittler: selbstständige Suche", "",
             f"{stats.get('agents', 0)} Teil-Agenten in {stats.get('rounds', 0)} Runde(n), {stats.get('queries', 0)} "
             f"Suchanfragen, {stats.get('pages', 0)} Seiten gelesen, {stats.get('facts', 0)} belegte Funde · Plan: "
             + (f"KI ({section['model']})" if section.get("planned_by") == "ki" else "fester Suchplan")
             + (f" · Suchradius {area['radius_km']:g} km um {area.get('center_name')}" if area.get("radius_km") else ""),
             ""]
    summary = section.get("summary") or {}
    if summary.get("text"):
        lines += [summary["text"], ""]
    facts = {f["id"]: f for f in section.get("facts") or []}
    for point in summary.get("points") or []:
        refs = " ".join(f"[{facts[r]['source']}]" for r in point["facts"] if r in facts)
        lines.append(f"- {point['text']} {refs}".rstrip())
    if summary.get("points"):
        lines.append("")
    if facts:
        lines += ["| Art | Fundstelle | Bezug | Quelle |", "|---|---|---|---|"]
        lines += [f"| {_cell(f['kind_label'])} | {_cell((f['text'] + ' – ') if f['text'] else '')}„{_cell(f['quote'][:220])}“ "
                  f"({_cell(f['host'])}) | {f['relation_label']} | [{f['source']}] |" for f in list(facts.values())[:30]]
        lines.append("")
    jobs = section.get("jobs") or {}
    if jobs.get("items"):
        lines += [f"**Stellenanzeigen:** {jobs['total']} in der Jobbörse der Bundesagentur – "
                  + ", ".join(f"{p} ({n})" for p, n in jobs["professions"][:4]) + "; Orte: "
                  + ", ".join(f"{c} ({n})" for c, n in jobs["cities"][:5]) + f" [{jobs['source']}]", ""]
    checked = [a for a in area.get("authorities") or [] if a.get("checked")]
    if checked:
        lines += ["**Öffentliche Stellen im Umkreis durchsucht:** " + ", ".join(
            f"{a['name']} ({a['km']:g} km{', nennt den Namen' if a.get('named') else ''})" for a in checked[:12]), ""]
    dropped = [f"{stats[k]} {label}" for k, label in (("dropped_radius", "außerhalb des Suchradius"),
                                                      ("dropped_blocked", "gesperrte Seiten (soziale Netzwerke u. ä.)"),
                                                      ("dropped_unverified", "unbelegte KI-Angaben"))
               if stats.get(k)]
    if dropped:
        lines += ["Verworfen: " + ", ".join(dropped) + ".", ""]
    return lines


def deep_reports(case: dict) -> list[dict]:
    """Tiefenrecherchen einer Recherche mit Inhalt (neueste zuerst) – für Bericht und PDF: fertige Berichte und,
    solange eine läuft oder falls sie scheiterte, der Zwischenstand mit allen bisherigen Funden. Verworfene nie."""
    out = []
    for item in case.get("deep") or []:
        if item.get("status") == "abgebrochen":
            continue
        if item.get("report") and item.get("status") == "fertig":
            out.append(item)
        elif item.get("report") or item.get("draft"):
            out.append({**item, "report": item.get("report") or item["draft"], "interim": True})
    return out


def deep_markdown(case: dict) -> list[str]:
    lines: list[str] = []
    for item in deep_reports(case):
        report = item["report"].strip().splitlines()
        body = report[1:] if report and report[0].startswith("# ") else report
        # Überschriften eine Ebene tiefer, damit sie unter „Tiefenrecherche“ hängen
        body = ["#" + line if line.startswith("## ") else line for line in body]
        label = " (Zwischenstand)" if item.get("interim") else ""
        lines += [f"## Tiefenrecherche mit lokaler KI{label}: {item['question']}", ""] + body + [""]
    return lines


def legal_note(case: dict) -> str:
    return LEGAL_NOTE_PERSON if case.get("kind") == "personcheck" else LEGAL_NOTE
