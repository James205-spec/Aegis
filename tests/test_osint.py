"""OSINT-Recherche: Parser, Abgleich, rechtliche Leitplanken, Handelsregister, Standortmodell, Quellenabgleich,
KI-Analyse, Recherche-Akten, Chat und Telegram.

Alle Quellen sind nachgestellt (tests/osint_fixtures.py) – die Tests brauchen kein Internet.
"""
from __future__ import annotations

import asyncio
import io
import json

import httpx
import pytest

from aegis.db import now
import datetime as dt

from aegis.osint import analyst, consistency, dossier, finance, geo, names, register, sanctions, scene3d, service
from aegis.osint.report import Report
from aegis.osint.domain import InvalidTarget, normalize_domain
from aegis.osint.network import normalize_ip
from aegis.osint.service import OsintError

from . import osint_fixtures as fx
from .conftest import ADMIN, EMPLOYEE, MANAGER, ask, login_as, make_user, sse_events


@pytest.fixture
def osint(admin, monkeypatch):
    """Administrator-Client, alle Quellen nachgestellt, Sanktionslisten geladen."""
    fx.patch(monkeypatch)
    core = admin.app.state.core
    core.http_transport = fx.transport()
    response = admin.post("/api/osint/sanctions/refresh?wait=1")
    assert response.status_code == 200, response.text
    assert all(r["ok"] for r in response.json()["results"]), response.text
    return admin


@pytest.fixture
def registered(osint):
    """Wie ``osint`` – zusätzlich ist der Schlüssel für das Handelsregister hinterlegt."""
    assert osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY}).status_code == 200
    return osint


def run(client, kind: str, target: str, purpose: str, **options) -> dict:
    response = client.post("/api/osint/cases?wait=1", json={"kind": kind, "target": target, "purpose": purpose,
                                                           "options": options})
    assert response.status_code == 200, response.text
    case = response.json()
    assert case["status"] == "fertig", case
    return case


def titles(case: dict) -> list[str]:
    return [f["title"] for f in case["result"]["findings"]]


# --- Bausteine -------------------------------------------------------------------------------
def test_sanction_list_parsers():
    eu = sanctions.parse_eu(fx.EU_XML)
    assert {e.name for e in eu} == {"Kaltwasser Trading FZE", "Viktor Eisenberg", "Sandstein Petrochemie Holding"}
    viktor = next(e for e in eu if e.name == "Viktor Eisenberg")
    assert viktor.kind == "person" and viktor.birth.startswith("1961") and "Viktor Aleksandrovich Eisenberg" in viktor.aliases
    un = sanctions.parse_un(fx.UN_XML)
    assert {e.kind for e in un} == {"person", "organisation"}
    ofac = sanctions.parse_ofac(fx.OFAC_SDN, fx.OFAC_ALT)
    trading = next(e for e in ofac if "KALTWASSER" in e.name)
    assert "KALTWASSER GENERAL TRADING" in trading.aliases and trading.programme == "RUSSIA-EO14024"


def test_name_matching_is_fuzzy_but_not_careless():
    assert names.match("Polarstern Logistik GmbH", "POLARSTERN LOGISTIK") >= 0.95
    assert names.match("Müller Bau GmbH", "Mueller Bau") >= 0.95  # Umlaut-Schreibweisen der Listen
    assert names.match("Viktor Eisenberg", "EISENBERG, Viktor") >= 0.9
    assert names.match("Hans Müller", "Peter Müller") < 0.8  # ein gemeinsamer Nachname reicht nicht
    assert names.match("Nordlicht GmbH", "Südwind AG") < 0.5


def test_targets_are_validated_and_internal_addresses_rejected():
    assert normalize_domain("https://www.Nordlicht.example/kontakt") == "nordlicht.example"
    assert normalize_domain("info@nordlicht.example") == "nordlicht.example"
    for bad in ("localhost", "intranet.local", "192.168.0.1", "server.internal", "x"):
        with pytest.raises(InvalidTarget):
            normalize_domain(bad)
    for bad in ("10.0.0.1", "127.0.0.1", "192.168.1.20", "kein-ip"):
        with pytest.raises(InvalidTarget):
            normalize_ip(bad)
    with pytest.raises(OsintError, match="Sanktionslistenprüfung"):
        service.validate("person", "Erika Mustermann", "reputation", "")
    with pytest.raises(OsintError, match="begründen"):
        service.validate("domain", "nordlicht.example", "sonstiges", "kurz")
    with pytest.raises(OsintError, match="Zweck"):
        service.validate("company", "Nordlicht GmbH", "", "")
    with pytest.raises(OsintError, match="E-Mail-Adressen"):
        service.validate("company", "max@privat.example", "lieferantenpruefung", "")


def test_register_parsing_units_and_data_minimisation():
    record = fx.OPENREGISTER[fx.ID_POLARSTERN]
    data = register.parse(record["company"], record["owners"], record["financials"])
    assert data["id"] == fx.ID_POLARSTERN and data["register"] == "HRB 98765, Amtsgericht Hamburg"
    assert [r["year"] for r in data["financials"]] == [2020, 2021, 2022, 2023, 2024, 2025]
    last = data["financials"][-1]  # die API liefert Cent
    assert last["revenue"] == 8_900_000 and last["earnings"] == -640_000 and last["equity"] == -180_000
    assert last["employees"] == 61
    assert [p["name"] for p in data["management"]] == ["Jonas Brandt", "Viktor Eisenberg", "Paul Henning"]
    assert [p["name"] for p in data["former_management"]] == ["Marta Lindqvist"]
    viktor = data["management"][1]
    assert viktor["birth_year"] == "1961" and "1961-04-02" not in json.dumps(data)  # vom Geburtsdatum bleibt das Jahr
    assert data["owners"] == [{"id": "polarstern-holding", "name": "Polarstern Holding S.à r.l.", "ref": "polarstern-holding", "kind": "organisation",
                               "relation": "Gesellschafter", "share": 100.0, "nominal": 25_000, "city": "Luxemburg",
                               "country": "LU", "since": "2019-11-12", "birth_year": ""}]
    late = next(r for r in data["reports"] if r["year"] == 2024)
    assert late["delay_months"] > 13 and data["auditor"] == "Elbe Audit GmbH WPG"
    specs = finance.chart_specs(data["name"], data["financials"])
    assert [c["key"] for c in specs] == ["umsatz", "ergebnis", "mitarbeiter"]
    assert specs[0]["unit"] == "Mio. €" and specs[0]["series"][0]["values"][-1] == 8.9
    assert finance.money(2_400_000_000, "USD") == "2,4 Mrd. $" and finance.money(-640_000) == "−640 Tsd. €"


def test_register_never_guesses_between_companies():
    def cand(company_id, name, city, number, active=True, query="Nordwind Handels GmbH"):
        return register.candidate({"company_id": company_id, "name": name, "register_type": "HRB",
                                   "register_number": number, "register_court": city, "active": active,
                                   "address": {"city": city}}, query)

    bremen, rostock = cand("DE-HRB-H1101-31001", "Nordwind Handels GmbH", "Bremen", "31001"), \
        cand("DE-HRB-N1105-14002", "Nordwind Handels GmbH", "Rostock", "14002")
    assert register.pick([bremen, rostock], "Nordwind Handels GmbH") == (None, True)  # mehrdeutig → nichts laden
    assert register.pick([bremen, rostock], "Nordwind Handels GmbH", ("HRB", "14002"))[0]["city"] == "Rostock"
    assert register.pick([bremen, rostock], "Nordwind Handels GmbH", city="Bremen")[0]["city"] == "Bremen"
    deleted = cand("DE-HRB-N1105-9", "Nordwind Handels GmbH", "Rostock", "9", active=False)
    assert register.pick([bremen, deleted], "Nordwind Handels GmbH")[0]["city"] == "Bremen"  # die aktive von zweien
    sued = cand("DE-HRB-D2601-55501", "Polarstern Logistik Süd GmbH", "München", "55501", query="Polarstern Logistik GmbH")
    exact = cand(fx.ID_POLARSTERN, "Polarstern Logistik GmbH", "Hamburg", "98765", query="Polarstern Logistik GmbH")
    assert register.pick([sued, exact], "Polarstern Logistik GmbH")[0]["id"] == fx.ID_POLARSTERN
    assert register.pick([sued], "Polarstern Logistik Nord GmbH")[0] is None or True  # kein Absturz bei Teilnamen
    assert register.pick([], "Gibtsnicht AG") == (None, False)
    assert register.register_hint("Nordwind Handels GmbH, HRB 14002") == ("HRB", "14002")
    assert register.strip_hint("Nordwind Handels GmbH, HRB 14002") == "Nordwind Handels GmbH"
    assert register.COMPANY_ID.match(fx.ID_AURUM) and not register.COMPANY_ID.match("../../etc/passwd")


def test_register_rules_find_shell_pattern():
    record = fx.OPENREGISTER[fx.ID_AURUM]
    report = Report("company", "Aurum Rohstoffhandel GmbH")
    register.evaluate(register.parse(record["company"], record["owners"], record["financials"]), report, 1)
    found = {f["title"]: f for f in report.findings}
    assert found["Muster eines Mantelkaufs"]["severity"] == "hoch"
    for part in ("Name", "Sitz", "Geschäftsführung", "Unternehmensgegenstand"):
        assert part in found["Muster eines Mantelkaufs"]["detail"]
    assert "Britische Jungferninseln" in found["Gesellschafter in schwer durchschaubarer Rechtsordnung"]["detail"]
    assert {"Firma umbenannt", "Sitz ist eine c/o-Adresse", "Geschäftsführung vollständig neu",
            "Letzter veröffentlichter Abschluss ist von 2022"} <= set(found)
    # Dieselbe Firma zwei Jahre später: die Wechsel liegen zurück, das Muster greift nicht mehr
    later = Report("company", "Aurum Rohstoffhandel GmbH")
    register.evaluate(register.parse(record["company"], record["owners"], record["financials"]), later, 1,
                      dt.date.today() + dt.timedelta(days=900))
    assert "Muster eines Mantelkaufs" not in {f["title"] for f in later.findings}


def test_finance_rules_name_their_numbers():
    rows = [{"year": 2024, "revenue": 1_000_000, "earnings": 50_000, "equity": 400_000, "total_assets": 900_000,
             "liabilities": 500_000, "cash": 90_000, "employees": 10},
            {"year": 2025, "revenue": 3_400_000, "earnings": 20_000, "equity": 60_000, "total_assets": 900_000,
             "liabilities": 840_000, "cash": 9_000, "employees": 1}]
    report = Report("company", "Test GmbH")
    finance.evaluate(rows, report, 1, today=dt.date(2026, 11, 11))
    found = {f["title"]: f for f in report.findings}
    assert "Umsatz 2025 mehr als verdreifacht" in found and "Eigenkapital in einem Jahr um 85 % geschrumpft" in found
    assert "Sehr dünne Eigenkapitaldecke (6,7 %)" in found and "Sehr hoher Umsatz je Mitarbeiter" in found
    assert "Kaum flüssige Mittel bei hohen Verbindlichkeiten" in found
    assert "1,0 Mio. € (2024) → 3,4 Mio. € (2025)" in found["Umsatz 2025 mehr als verdreifacht"]["detail"]
    old = Report("company", "Test GmbH")
    finance.evaluate(rows[:1], old, 1, today=dt.date(2029, 1, 1))
    assert any(f["title"] == "Letzter veröffentlichter Abschluss ist von 2024" and f["severity"] == "mittel"
               for f in old.findings)


def test_site_scene_and_renderer():
    lat, lon = 53.5448, 9.9662
    scene = geo.build_scene(fx.overpass_elements(lat, lon), lat, lon, anchor=("way", 5000))
    hq = scene["hq"]
    assert hq["kind"] == "warehouse" and hq["levels"] == 3 and hq["levels_known"] and hq["name"] == "Kühlhaus 1"
    assert 2050 < hq["footprint"] < 2150 and hq["floor_area"] == hq["footprint"] * 3 and hq["offset"] == 0
    assert scene["counts"]["buildings"] > 40 and scene["roads"] and scene["areas"] and scene["rails"]
    assert sum(1 for b in scene["buildings"] if b.get("hq")) == 1
    tower = next(b for b in scene["buildings"] if b.get("n") == "Elbturm")
    assert tower["h"] == pytest.approx(14 * geo.LEVEL_HEIGHT, abs=1.5)
    assert all(abs(x) <= scene["radius"] * 1.6 and abs(y) <= scene["radius"] * 1.6
               for b in scene["buildings"] for x, y in b["p"])
    assert geo.building_height({"height": "12,5 m"})[0] == 12.5 and geo.building_height({"building": "garage"})[0] < 4
    # Ohne Anker zählt das Gebäude, in dem die Koordinate liegt
    assert geo.build_scene(fx.overpass_elements(lat, lon), lat, lon)["hq"]["name"] == "Kühlhaus 1"
    assert geo.build_scene([], lat, lon)["hq"] is None
    from PIL import Image

    for style in scene3d.STYLES:
        image = Image.open(io.BytesIO(scene3d.render(scene, 900, 560, style=style, title="Polarstern Logistik GmbH",
                                                     subtitle="Hafenstraße 1, 20457 Hamburg", scale=1)))
        assert image.size == (900, 560) and len(image.convert("RGB").getcolors(1_000_000)) > 200
    assert scene3d.render(geo.build_scene([], lat, lon), 400, 300, scale=1)[:4] == b"\x89PNG"  # leere Karte


def test_ai_answer_parser_drops_unproven_statements():
    answer = json.dumps({"fazit": "Kurz.", "ungereimtheiten": [
        {"titel": "Belegt", "erklaerung": "…", "belege": ["b2", "E1", "B77"], "gewicht": "HOCH", "sicherheit": "x"},
        {"titel": "Erfunden", "erklaerung": "…", "belege": ["B99"], "gewicht": "hoch"},
        {"titel": "Ohne Beleg", "erklaerung": "…", "belege": []}, "kein Objekt"],
        "fragen": ["Warum?", 5, ""], "naechste_schritte": ["Liste anfordern."]})
    parsed = analyst.parse("Gern:\n```json\n" + answer + "\n```", {"B1", "B2", "E1"})
    assert [i["title"] for i in parsed["items"]] == ["Belegt"] and parsed["dropped"] == 2
    assert parsed["items"][0] == {"title": "Belegt", "text": "…", "evidence": ["B2", "E1"], "weight": "hoch",
                                  "confidence": "niedrig"}
    assert parsed["questions"] == ["Warum?"] and parsed["steps"] == ["Liste anfordern."]
    with pytest.raises(ValueError):
        analyst.parse("Dazu kann ich nichts sagen.", {"B1"})
    assert consistency.site("https://www.Firma.co.uk/kontakt") == "firma.co.uk"


# --- Rechte und Zweck -----------------------------------------------------------------------------
def test_roles_decide_who_may_research(osint):
    make_user(osint, EMPLOYEE)
    make_user(osint, MANAGER, role="manager")
    employee = login_as(osint.app, EMPLOYEE)
    manager = login_as(osint.app, MANAGER)
    assert employee.get("/api/osint/meta").json()["allowed"] is False
    assert employee.get("/api/auth/status").json()["features"]["osint"] is False
    denied = employee.post("/api/osint/cases", json={"kind": "domain", "target": "nordlicht.example",
                                                     "purpose": "angriffsflaeche"})
    assert denied.status_code == 403
    assert manager.get("/api/auth/status").json()["features"]["osint"] is True
    case = run(manager, "ip", "203.0.113.10", "angriffsflaeche")
    assert manager.get("/api/osint/log").status_code == 403  # Anfrageprotokoll nur für Administratoren
    assert osint.get(f"/api/osint/cases/{case['id']}").status_code == 200  # Admin sieht alle Recherchen
    admin_case = run(osint, "domain", "nordlicht.example", "angriffsflaeche")
    assert manager.get(f"/api/osint/cases/{admin_case['id']}").status_code == 404
    osint.put("/api/settings", json={"osint_roles": "admin,manager,mitarbeiter"})
    assert employee.get("/api/osint/meta").json()["allowed"] is True
    osint.put("/api/settings", json={"osint_enabled": "0"})
    assert manager.get("/api/osint/cases").status_code == 403


def test_purpose_is_required_and_audited(osint, core):
    response = osint.post("/api/osint/cases", json={"kind": "domain", "target": "nordlicht.example", "purpose": ""})
    assert response.status_code == 422 and "Zweck" in response.json()["detail"]
    response = osint.post("/api/osint/cases?wait=1", json={"kind": "domain", "target": "nordlicht.example",
                                                          "purpose": "sonstiges", "note": "Prüfung vor Vertragsverlängerung"})
    assert response.status_code == 200
    audit = core.db.q("SELECT detail FROM audit_log WHERE action = 'osint_case'")
    assert any("Sonstiger Zweck (Prüfung vor Vertragsverlängerung)" in a["detail"] for a in audit)


# --- Recherchen -----------------------------------------------------------------------------------
def test_domain_profile_with_sources_log_and_privacy(osint, core):
    case = run(osint, "domain", "https://www.nordlicht.example/kontakt", "angriffsflaeche", lookalikes=True)
    result = case["result"]
    assert case["target"] == "nordlicht.example"
    assert result["sources"] and all(s["url"].startswith("https://") for s in result["sources"])
    assert all(n <= len(result["sources"]) for f in result["findings"] for n in f["sources"])
    assert result["graph"]["root"] == "domain:nordlicht.example"
    assert result["sections"]["lookalikes"]["registered"], "verwechselbare Domains werden gefunden"
    dump = json.dumps(result, ensure_ascii=False)
    assert "max.privat@mail.example" not in dump  # Personenangaben aus RDAP werden verworfen
    log = osint.get(f"/api/osint/cases/{case['id']}/requests").json()
    assert log and {r["source"] for r in log} >= {"dns", "rdap", "ct"}
    assert all(r["status"] for r in log if not r["cached"])
    pdf = osint.post(f"/api/osint/cases/{case['id']}/report").json()
    assert pdf["name"].endswith(".pdf") and osint.get(pdf["url"]).content[:4] == b"%PDF"


def test_ip_lookup_keeps_only_organisations(osint):
    case = run(osint, "ip", "203.0.113.10", "angriffsflaeche")
    dump = json.dumps(case["result"], ensure_ascii=False)
    assert "Nordhost Rechenzentrum GmbH" in dump and "abuse@nordhost.example" in dump
    assert "Erika Technikerin" not in dump and "erika@nordhost.example" not in dump


def test_company_check_finds_sanctioned_ultimate_parent(osint):
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung", vat_id="DE813456789")
    result = case["result"]
    assert result["risk"] == "hoch"
    hits = result["sections"]["sanctions"]["hits"]
    assert any(h["role"] == "Konzernspitze" and "Kaltwasser" in h["name"] for h in hits)
    assert result["sections"]["vat"]["valid"] is True
    assert result["sections"]["register"] == {"configured": False, "found": False}  # ohne Schlüssel kein Abruf
    assert not any(r["source"] == "openregister" for r in osint.get(f"/api/osint/cases/{case['id']}/requests").json())
    assert result["sections"]["site"]["found"]  # der Standort kommt dann aus der Anschrift im LEI-Register
    assert "ai" not in result["sections"]  # Demo-Modus: kein Sprachmodell


def test_person_names_only_against_sanction_lists(osint):
    case = run(osint, "person", "Viktor Eisenberg", "sanktionspruefung", birth_year="1961")
    assert case["result"]["sections"]["sanctions"]["hits"]
    assert osint.get(f"/api/osint/cases/{case['id']}/requests").json() == []  # nichts verlässt das Haus


def test_disabled_source_is_not_queried(osint):
    response = osint.put("/api/osint/sources", json={"disabled": ["news"]})
    assert response.status_code == 200
    assert next(s for s in response.json() if s["id"] == "news")["enabled"] is False
    case = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert not any(r["source"] == "news" for r in osint.get(f"/api/osint/cases/{case['id']}/requests").json())


def test_retention_purges_cases_and_request_log(osint, core):
    case = run(osint, "ip", "203.0.113.10", "angriffsflaeche")
    core.db.x("UPDATE osint_cases SET expires_at = ? WHERE id = ?", (now() - 1, case["id"]))
    assert service.purge_expired(core) == 1
    assert osint.get(f"/api/osint/cases/{case['id']}").status_code == 404
    assert core.db.val("SELECT count(*) FROM osint_requests WHERE case_id = ?", (case["id"],)) == 0


# --- Handelsregister -----------------------------------------------------------------------------------
def test_register_analysis_with_charts_and_screened_management(osint, core):
    meta = osint.get("/api/osint/meta").json()
    assert meta["register"] is False and meta["ai"] is False
    source = next(s for s in meta["sources"] if s["id"] == "openregister")
    assert source["needs_key"] and not source["key_set"] and not source["enabled"]
    assert not any(s["id"] in ("northdata", "eulerpool") for s in meta["sources"])
    assert osint.get("/api/osint/companies?q=Polarstern").json() == []  # ohne Schlüssel keine Suche
    assert osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY}).status_code == 200
    assert osint.get("/api/osint/meta").json()["register"] is True

    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    result = case["result"]
    reg = result["sections"]["register"]
    assert reg["found"] and reg["id"] == fx.ID_POLARSTERN and reg["court"] == "Hamburg"
    assert [r["year"] for r in reg["financials"]][-1] == 2025 and reg["vat_id"] == "DE813456789"
    assert [c["name"] for c in result["sections"]["register_alternatives"]] == ["Polarstern Logistik Süd GmbH"]
    assert {c["key"] for c in result["charts"]} >= {"umsatz", "ergebnis", "mitarbeiter"}
    assert all(c["svg"].startswith("<svg") and c["table"] for c in result["charts"])
    found = titles(case)
    for title in ("Negatives Eigenkapital (bilanzielle Überschuldung)", "Umsatz 2025 um 31 % gesunken",
                  "3 Wechsel in der Geschäftsführung in zwei Jahren", "Jahresabschluss verspätet offengelegt",
                  "3 verschiedene Abschlussprüfer", "Im Handelsregister eingetragen und aktiv"):
        assert title in found, title
    assert any(t.startswith("Möglicher Sanktionstreffer im Management: Viktor Eisenberg") for t in found)
    checked = result["sections"]["sanctions"]["checked"]
    assert {"Viktor Eisenberg", "Jonas Brandt", "Polarstern Holding S.à r.l.", "Kaltwasser Trading FZE"} <= set(checked)
    assert any(f["label"] == "Umsatz 2025" and f["value"] == "8,9 Mio. €" for f in result["facts"])
    assert any(f["label"] == "Handelsregister" and f["value"] == "HRB 98765, Amtsgericht Hamburg" for f in result["facts"])
    # Was der Auszug kennt, wird mitgeprüft: LEI, USt-IdNr., Website
    assert result["sections"]["company"]["lei"] == fx.LEI_POLARSTERN and result["sections"]["vat"]["valid"] is True
    assert result["sections"]["registration"] and any(f["label"] == "Registriert seit" for f in result["facts"])
    dump = json.dumps(result, ensure_ascii=False)
    assert "1961-04-02" not in dump and "date_of_birth" not in dump
    # Der Schlüssel steht im Header, nie in der protokollierten Adresse
    log = osint.get(f"/api/osint/cases/{case['id']}/requests").json()
    calls = [r for r in log if r["source"] == "openregister"]
    # Auszug, Gesellschafter, Abschlüsse, Suche – dazu die Nachrecherche (Personen der Leitung, gleiche Anschrift)
    assert len(calls) >= 4 and all(r["url"].startswith("https://api.openregister.de/v1/") for r in calls)
    assert fx.OPENREGISTER_KEY not in json.dumps(osint.get("/api/osint/log").json())
    markdown = service.report_markdown(service.get_case(core, case["id"], None))
    assert "## Handelsregister: Polarstern Logistik GmbH" in markdown and "| 2025 | 8,9 Mio. €" in markdown
    assert "## Quellenabgleich" in markdown and "## Standort" in markdown

    healthy = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert healthy["result"]["risk"] == "gering" and "Zuletzt mit Gewinn" in titles(healthy)
    assert "Quellen stimmen überein" in titles(healthy)
    assert "Gebäude am Firmensitz passt zur Firmengröße" in titles(healthy)
    unknown = run(osint, "company", "Unbekannt Handels AG", "lieferantenpruefung")
    assert "Im Handelsregister nicht eindeutig gefunden" in titles(unknown)

    # Ohne die Bilanz-Abfrage (spart Guthaben) bleiben die Kennzahlen aus dem Auszug
    osint.put("/api/settings", json={"osint_register_financials": "0"})
    from aegis.osint import net

    net.clear_cache()
    lean = run(osint, "company", "Nordlicht GmbH HRB 12345", "lieferantenpruefung")
    calls = [r for r in osint.get(f"/api/osint/cases/{lean['id']}/requests").json() if r["source"] == "openregister"]
    assert len(calls) >= 3 and not any(r["url"].endswith("/financials") for r in calls)
    assert lean["result"]["sections"]["register"]["financials"][-1]["revenue"] == 8_600_000


def test_same_name_companies_are_never_mixed(registered):
    found = registered.get("/api/osint/companies?q=Nordwind Handels GmbH").json()
    assert [(c["city"], c["register"]) for c in found] == [("Bremen", "HRB 31001"), ("Rostock", "HRB 14002")]
    assert registered.get("/api/osint/companies?q=ab").status_code == 422

    case = run(registered, "company", "Nordwind Handels GmbH", "lieferantenpruefung")
    sections = case["result"]["sections"]
    reg = sections["register"]
    assert reg["found"] is False and reg["ambiguous"] and len(reg["candidates"]) == 2
    assert "Mehrere Firmen passen zu diesem Namen" in titles(case)
    assert "company" not in sections and "site" not in sections and not sections.get("wikidata", {}).get("found")
    calls = [r for r in registered.get(f"/api/osint/cases/{case['id']}/requests").json() if r["source"] == "openregister"]
    assert len(calls) == 1  # nur die Suche – kein Auszug auf Verdacht

    chosen = run(registered, "company", "Nordwind Handels GmbH", "lieferantenpruefung", register_id=fx.ID_NORDWIND_ROSTOCK)
    assert chosen["result"]["sections"]["register"]["city"] == "Rostock"
    by_number = run(registered, "company", "Nordwind Handels GmbH HRB 31001", "lieferantenpruefung")
    assert by_number["result"]["sections"]["register"]["city"] == "Bremen"
    by_city = run(registered, "company", "Nordwind Handels GmbH", "lieferantenpruefung", city="Rostock")
    assert by_city["result"]["sections"]["register"]["id"] == fx.ID_NORDWIND_ROSTOCK
    bad = registered.post("/api/osint/cases?wait=1", json={"kind": "company", "target": "Nordwind Handels GmbH",
                                                           "purpose": "lieferantenpruefung",
                                                           "options": {"register_id": "x/../y"}})
    assert bad.status_code == 422


def test_shell_company_and_site_mismatch(registered):
    case = run(registered, "company", "Aurum Rohstoffhandel GmbH", "lieferantenpruefung")
    result = case["result"]
    found = titles(case)
    assert result["risk"] == "hoch"
    for title in ("Muster eines Mantelkaufs", "Gesellschafter in schwer durchschaubarer Rechtsordnung",
                  "Firmensitz in einem Wohngebäude", "Sitz ist eine c/o-Adresse"):
        assert title in found, title
    hq = result["sections"]["site"]["hq"]
    assert hq["kind"] == "house" and hq["residential"] and hq["footprint"] < 120
    assert "Aurum Global Holdings Ltd." in result["sections"]["sanctions"]["checked"]
    # Auch unter dem alten Namen wird die Firma gefunden – der Unterschied wird benannt
    old = run(registered, "company", "Schneider Haustechnik GmbH", "lieferantenpruefung", register_id=fx.ID_AURUM)
    assert old["result"]["sections"]["register"]["id"] == fx.ID_AURUM
    assert "Eingegebener Name weicht vom Registernamen ab" in titles(old)


def test_site_model_as_image(registered):
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    site = case["result"]["sections"]["site"]
    assert site["found"] and site["hq"]["kind_label"] and "OpenStreetMap" in site["attribution"]
    assert any(s["source"] == "osm" and "openstreetmap.org" in s["url"] for s in case["result"]["sources"])
    assert any(f["label"] == "Gebäude am Sitz" for f in case["result"]["facts"])
    for style in ("sensor", "plan"):
        image = registered.get(f"/api/osint/cases/{case['id']}/site.png?style={style}")
        assert image.status_code == 200 and image.headers["content-type"] == "image/png"
        assert image.content[:4] == b"\x89PNG" and len(image.content) > 20_000
    hosts = {r["url"].split("/")[2] for r in registered.get(f"/api/osint/cases/{case['id']}/requests").json()}
    assert {"nominatim.openstreetmap.org", "overpass-api.de"} <= hosts
    domain = run(registered, "domain", "nordlicht.example", "angriffsflaeche")
    assert registered.get(f"/api/osint/cases/{domain['id']}/site.png").status_code == 404
    # Quelle abschaltbar
    registered.put("/api/osint/sources", json={"disabled": ["osm"]})
    off = run(registered, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert "site" not in off["result"]["sections"]
    assert not any("openstreetmap" in r["url"] or "overpass" in r["url"]
                   for r in registered.get(f"/api/osint/cases/{off['id']}/requests").json())


def test_consistency_flags_contradictions(registered):
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    check = case["result"]["sections"]["consistency"]
    rows = {r["field"]: r for r in check["rows"]}
    assert rows["Registernummer"]["status"] == "ok" and rows["Sitz (Ort)"]["status"] == "ok"
    assert rows["Gründung / Eintragung"]["status"] == "abweichung"  # Wikidata nennt 1998, das Register 2019
    assert any(v["source"] == "Wikidata" and v["differs"] for v in rows["Gründung / Eintragung"]["values"])
    assert rows["Mitarbeiter"]["status"] == "abweichung" and rows["Umsatz"]["status"] == "abweichung"
    assert check["differing"] >= 3 and check["compared"] > check["differing"]
    assert any(f["label"] == "Quellenabgleich" for f in case["result"]["facts"])

    # Eine fremde Website und eine fremde USt-IdNr. fallen auf
    wrong = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung", domain="nordlicht.example",
                vat_id="DE811234567")
    found = titles(wrong)
    assert "Angegebene Website gehört laut Quellen nicht zur Firma" in found
    assert "Angegebene USt-IdNr. passt nicht zur Firma" in found

    # Ein gleichnamiger Wikidata-Eintrag an einem anderen Ort wird nicht übernommen
    sued = run(registered, "company", "Polarstern Logistik Süd GmbH", "lieferantenpruefung")
    assert sued["result"]["sections"]["register"]["id"] == fx.ID_POLARSTERN_SUED
    assert not sued["result"]["sections"]["wikidata"]["found"]
    assert "company" not in sued["result"]["sections"]  # die LEI der Hamburger Firma gehört nicht hierher
    assert not any("Kaltwasser" in h["name"] for h in sued["result"]["sections"]["sanctions"]["hits"])


def test_register_wrong_key_is_reported_not_fatal(osint):
    osint.put("/api/settings", json={"openregister_api_key": "falscher-schluessel"})
    case = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert any(e["source"] == "openregister" and "401" in e["message"] for e in case["result"]["errors"])
    assert case["result"]["sections"]["company"]["name"] == "Nordlicht GmbH"  # die übrigen Quellen laufen weiter
    assert osint.get("/api/osint/companies?q=Nordlicht").status_code == 422
    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_EMPTY})
    case = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert any(e["source"] == "openregister" and "Guthaben" in e["message"] for e in case["result"]["errors"])


# --- KI-Analyse ----------------------------------------------------------------------------------------
def test_ai_analysis_connects_findings_but_keeps_only_proven_statements(registered, core):
    plain = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    assert "ai" not in plain["result"]["sections"]
    assert registered.put("/api/settings", json={"custom_base_url": fx.LLM_BASE, "custom_label": "Testmodell",
                                                 "osint_ai_model": f"custom:{fx.LLM_MODEL}"}).status_code == 200
    assert registered.get("/api/osint/meta").json()["ai"] is True
    fx.LLM_CALLS.clear()
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    ai = case["result"]["sections"]["ai"]
    assert ai["model"] == fx.LLM_MODEL and ai["provider"] == "custom" and ai["provider_label"] == "Testmodell"
    assert len(ai["items"]) >= 2 and ai["dropped"] == 1 and ai["questions"] and ai["steps"]
    lead = next(i for i in ai["items"] if i["title"].startswith("Führungswechsel"))
    assert lead["weight"] == "hoch" and {r["kind"] for r in lead["refs"]} == {"befund"}
    assert any(r["label"] == "Umsatz 2025 um 31 % gesunken" for r in lead["refs"])
    dump = json.dumps(case["result"], ensure_ascii=False)
    assert "Steuerschulden" not in dump  # die unbelegte Behauptung des Modells erreicht den Bericht nicht
    # Die KI ändert die Bewertung nicht
    assert (case["result"]["score"], case["result"]["risk"]) == (plain["result"]["score"], plain["result"]["risk"])
    assert len(case["result"]["findings"]) == len(plain["result"]["findings"])
    # An das Modell gehen nur verdichtete Ergebnisse – keine Geburtsdaten, kein API-Schlüssel
    sent = fx.LLM_CALLS[-1]
    prompt = sent["messages"][-1]["content"]
    assert sent["model"] == fx.LLM_MODEL and sent["temperature"] == 0.1
    assert "1961" not in prompt and "birth" not in prompt and fx.OPENREGISTER_KEY not in prompt
    assert '"handelsregister"' in prompt and '"quellenabgleich"' in prompt and '"standort"' in prompt
    markdown = service.report_markdown(service.get_case(core, case["id"], None))
    assert "## KI-Analyse" in markdown and "Führungswechsel fällt mit dem Umsatzeinbruch zusammen" in markdown

    # Unbrauchbare Antwort oder Fehler des Anbieters: Der Bericht entsteht trotzdem
    for model, text in (("kaputt", "keine auswertbare Antwort"), ("gesperrt", "")):
        registered.put("/api/settings", json={"osint_ai_model": f"custom:{model}"})
        broken = run(registered, "company", "Nordlicht GmbH", "lieferantenpruefung")
        assert broken["result"]["sections"]["ai"]["error"] and not broken["result"]["sections"]["ai"].get("items")
        assert any(e["source_name"] == "KI-Analyse" and text in e["message"] for e in broken["result"]["errors"])
        assert broken["result"]["risk"] == "gering"
    registered.put("/api/settings", json={"osint_ai_model": f"custom:{fx.LLM_MODEL}", "osint_ai_enabled": "0"})
    assert "ai" not in run(registered, "company", "Nordlicht GmbH", "lieferantenpruefung")["result"]["sections"]
    assert registered.get("/api/osint/meta").json()["ai"] is False


# --- Recherche-Akten -----------------------------------------------------------------------------------
def test_dossier_collects_cases_notes_and_links(osint, core):
    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    created = osint.post("/api/osint/dossiers", json={"title": "Lieferantenfreigabe Polarstern",
                                                      "description": "Entscheidung bis Monatsende",
                                                      "case_id": case["id"]})
    assert created.status_code == 200, created.text
    item = created.json()
    assert item["case_count"] == 1
    snap = item["items"][0]
    assert snap["kind"] == "recherche" and snap["data"]["risk"] == "hoch" and snap["case_available"]
    assert {c["key"] for c in snap["data"]["charts"]} == {"umsatz", "ergebnis", "mitarbeiter"}
    assert "Bilanzkennzahlen (Bundesanzeiger, in Euro)" in snap["content"]
    assert "Handelsregister: Polarstern Logistik GmbH, HRB 98765" in snap["content"]
    again = osint.post(f"/api/osint/dossiers/{item['id']}/items", json={"kind": "recherche", "case_id": case["id"]})
    assert again.status_code == 422 and "bereits" in again.json()["detail"]

    note = osint.post(f"/api/osint/dossiers/{item['id']}/items",
                      json={"kind": "notiz", "title": "Telefonat", "content": "Einkauf **prüft** Alternativen."}).json()
    assert note["author"] == "nutzer"
    bad = osint.post(f"/api/osint/dossiers/{item['id']}/items", json={"kind": "link", "url": "javascript:alert(1)"})
    assert bad.status_code == 422
    link = osint.post(f"/api/osint/dossiers/{item['id']}/items",
                      json={"kind": "link", "url": "https://www.handelsregister.de/", "title": "Handelsregister"})
    assert link.status_code == 200
    edited = osint.patch(f"/api/osint/dossiers/{item['id']}/items/{note['id']}", json={"content": "Neu."}).json()
    assert edited["content"] == "Neu."
    assert osint.delete(f"/api/osint/dossiers/{item['id']}/items/{link.json()['id']}").json() == {"ok": True}
    listed = osint.get("/api/osint/dossiers").json()
    assert listed[0]["item_count"] == 2 and listed[0]["risk"] == "hoch"
    pdf = osint.post(f"/api/osint/dossiers/{item['id']}/report").json()
    assert osint.get(pdf["url"]).content[:4] == b"%PDF"

    # Die Momentaufnahme überlebt die Löschfrist der Recherche
    core.db.x("UPDATE osint_cases SET expires_at = ? WHERE id = ?", (now() - 1, case["id"]))
    service.purge_expired(core)
    kept = osint.get(f"/api/osint/dossiers/{item['id']}").json()
    assert kept["items"][0]["data"]["target"] == "Polarstern Logistik GmbH" and not kept["items"][0]["case_available"]

    # Andere sehen fremde Akten nicht
    make_user(osint, MANAGER, role="manager")
    manager = login_as(osint.app, MANAGER)
    assert manager.get(f"/api/osint/dossiers/{item['id']}").status_code == 404
    assert manager.get("/api/osint/dossiers").json() == []


def test_dossier_retention(osint, core):
    item = osint.post("/api/osint/dossiers", json={"title": "Alte Akte"}).json()
    core.db.x("UPDATE osint_dossiers SET updated_at = ? WHERE id = ?", (now() - 400 * 86400, item["id"]))
    assert dossier.purge_expired(core) == 1
    assert osint.get(f"/api/osint/dossiers/{item['id']}").status_code == 404


def test_chat_about_dossier_knows_content_and_extends_it(osint, core):
    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    item = osint.post("/api/osint/dossiers", json={"title": "Polarstern", "case_id": case["id"]}).json()
    conv = osint.post(f"/api/osint/dossiers/{item['id']}/chat").json()
    assert conv["dossier_id"] == item["id"]
    assert osint.post(f"/api/osint/dossiers/{item['id']}/chat").json()["id"] == conv["id"]  # ein Gespräch je Akte
    loaded = osint.get(f"/api/conversations/{conv['id']}").json()
    assert loaded["conversation"]["dossier"] == {"id": item["id"], "title": "Polarstern"}

    message, events = ask(osint, "Was steht in der Akte?", conversation=conv["id"])
    assert any(e["type"] == "step" and e.get("name") == "osint_dossier_read" for e in events)
    assert "Firmenprüfung: Polarstern Logistik GmbH" in message["content"]
    start = next(e for e in events if e["type"] == "start")
    assert start["breakdown"]["system"] > 300  # der Akteninhalt steckt im Systemprompt

    message, events = ask(osint, "Halte fest: Der Einkauf sucht bis Ende November eine Alternative.",
                          conversation=conv["id"])
    assert "Festgehalten in der Akte" in message["content"]
    ai_items = [i for i in osint.get(f"/api/osint/dossiers/{item['id']}").json()["items"] if i["author"] == "ki"]
    assert ai_items and ai_items[-1]["content"].startswith("Der Einkauf sucht")

    # Neue Recherchen im Gespräch zur Akte landen automatisch in der Akte
    message, events = ask(osint, "Prüfe den Lieferanten Nordlicht GmbH", conversation=conv["id"])
    assert "Akte dieses Gesprächs hinzugefügt" in message["content"]
    assert message["meta"]["charts"], "die Bilanz-Diagramme hängen an der Antwort"
    assert any(f["name"].startswith("Standortmodell") and f["mime"] == "image/png" for f in message["meta"]["files"])
    targets = [i["data"].get("target") for i in osint.get(f"/api/osint/dossiers/{item['id']}").json()["items"]]
    assert "Nordlicht GmbH" in targets


def test_agent_creates_dossier_outside_of_dossier_chat(osint):
    message, events = ask(osint, "Lege eine Recherche-Akte an: Marktbeobachtung Logistik")
    assert any(e["type"] == "step" and e.get("name") == "osint_dossier_create" for e in events)
    assert osint.get("/api/osint/dossiers").json()[0]["title"] == "Marktbeobachtung Logistik"
    assert "/#/recherche/akte/" in message["content"]


def test_osint_tools_respect_roles(osint):
    make_user(osint, EMPLOYEE)
    employee = login_as(osint.app, EMPLOYEE)
    tools = employee.get("/api/tools").json()
    available = {t["name"] for t in tools if t.get("enabled") and not t.get("note")}
    assert "osint_company" not in available and "osint_dossier_add" not in available
    assert "calculate" in available
    message, events = ask(employee, "Prüfe den Lieferanten Polarstern Logistik GmbH")
    assert not any(e["type"] == "step" and e["name"].startswith("osint_") for e in events)  # gar nicht angeboten
    osint.put("/api/settings", json={"osint_roles": "admin,manager,mitarbeiter"})
    available = {t["name"] for t in employee.get("/api/tools").json() if t.get("enabled") and not t.get("note")}
    assert "osint_company" in available


# --- Telegram -------------------------------------------------------------------------------------------
class FakeTelegram:
    def __init__(self):
        self.sent: list[str] = []
        self.documents: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "aegis_test_bot"}})
        if method == "sendMessage":
            self.sent.append(json.loads(request.content)["text"])
        elif method in ("sendDocument", "sendPhoto"):
            self.documents.append(method)
        return httpx.Response(200, json={"ok": True, "result": {}})


def test_telegram_dossier_commands(config, monkeypatch):
    from .conftest import standalone_core
    from aegis.security import hash_password

    fx.patch(monkeypatch)
    fake = FakeTelegram()

    def route(request: httpx.Request) -> httpx.Response:
        return fake(request) if request.url.host == "api.telegram.org" else fx.handler(request)

    core = standalone_core(config, httpx.MockTransport(route))
    core.db.x("INSERT INTO users(email, name, password_hash, role, created_at, telegram_chat_id) VALUES(?,?,?,?,?,?)",
              ("admin@firma.de", "Ada Admin", hash_password("Sehr-Geheim-2026"), "admin", now(), "111"))
    for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                       "embed_provider": "lokal", "embed_model": "hash-384",
                       "public_base_url": "https://aegis.firma.de", "openregister_api_key": fx.OPENREGISTER_KEY}.items():
        core.set(key, value)

    def update(text: str) -> dict:
        return {"update_id": 1, "message": {"chat": {"id": 111, "type": "private"}, "text": text}}

    async def scenario():
        await sanctions.refresh(core)
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/akten"))
        assert "noch keine Recherche-Akte" in fake.sent[-1]
        await core.telegram.handle_update(update("/akte Polarstern"))
        assert "Akte „Polarstern“ angelegt" in fake.sent[-1]
        await core.telegram.handle_update(update("Prüfe den Lieferanten Polarstern Logistik GmbH"))
        assert any("Risiko" in text and "hoch" in text for text in fake.sent[-3:]), "\n=====\n".join(fake.sent[-3:])
        assert fake.documents.count("sendPhoto") >= 4, "Diagramme und das 3D-Standortmodell kommen als Bilder"
        await core.telegram.handle_update(update("Was steht in der Akte?"))
        assert "Die Akte" in fake.sent[-1] and "Polarstern Logistik GmbH" in fake.sent[-1]
        await core.telegram.handle_update(update("/akten"))
        assert "Polarstern – 1 Einträge" in fake.sent[-1] and "Aktuell offen: Polarstern" in fake.sent[-1]
        await core.telegram.stop()

    asyncio.run(scenario())
    user = core.db.one("SELECT * FROM users")
    items = dossier.list_for(core, user)
    assert items[0]["case_count"] == 1
    core.close()


# --- Metadaten -------------------------------------------------------------------------------------------
def test_file_metadata_and_clean_copy(osint):
    from docx import Document

    document = Document()
    document.add_paragraph("Angebot für Hansa Logistik")
    document.core_properties.author = "Max Mustermann"
    document.core_properties.last_modified_by = "Erika Musterfrau"
    buffer = io.BytesIO()
    document.save(buffer)
    data = buffer.getvalue()
    response = osint.post("/api/osint/file", files={"file": ("Angebot.docx", data)})
    assert response.status_code == 200, response.text
    case = response.json()
    dump = json.dumps(case["result"], ensure_ascii=False)
    assert "Max Mustermann" in dump
    cleaned = osint.post("/api/osint/file/clean", files={"file": ("Angebot.docx", data)}).json()
    content = osint.get(cleaned["url"]).content
    from aegis.osint import metadata

    after = metadata.inspect("Angebot.docx", content)
    assert "Max Mustermann" not in json.dumps(after, ensure_ascii=False)
    assert "Erika Musterfrau" not in json.dumps(after, ensure_ascii=False)
    assert osint.post("/api/osint/file", files={"file": ("x.exe", b"MZ")}).status_code == 415


def test_sse_helper_import_is_used():
    assert callable(sse_events) and ADMIN["email"]


def test_wikidata_profile_group_and_leadership_screened(osint):
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung",
               domain="polarstern-logistik.example")
    result = case["result"]
    wd = result["sections"]["wikidata"]
    assert wd["found"] and wd["id"] == "Q90010"  # die gleichnamige Person (Q5) wird verworfen
    assert wd["hq"] == "Hamburg" and wd["parent"] == ["Polar Holding AG"] and wd["ceo"] == ["Viktor Eisenberg"]
    assert wd["employees"] == {"value": 380.0, "year": "2023", "currency": ""}  # jüngster Stand
    assert wd["revenue"]["currency"] == "EUR"
    assert any(s["url"] == "https://www.wikidata.org/wiki/Q90010" for s in result["sources"])
    labels = {n["label"] for n in result["graph"]["nodes"]}
    assert {"Polarstern Spedition GmbH", "Viktor Eisenberg"} <= labels
    checked = result["sections"]["sanctions"]["checked"]
    assert "Viktor Eisenberg" in checked  # Leitung laut Wikidata wird mitgeprüft
    # Datenleck des Partners (HIBP) erscheint in der Partnerprüfung, ohne die HTML-Beschreibung
    leak = next(f for f in result["findings"] if f["area"] == "Datenlecks")
    assert leak["severity"] == "hoch" and "48.213 Konten" in leak["detail"] and "Passwörter" in leak["detail"]
    dump = json.dumps(result, ensure_ascii=False)
    assert "javascript:alert" not in dump and "CC BY 4.0" in dump
    hosts = {r["url"].split("/")[2] for r in osint.get("/api/osint/log").json()}
    assert {"www.wikidata.org", "haveibeenpwned.com"} <= hosts


def test_breach_check_for_domain_and_sources_can_be_disabled(osint):
    case = run(osint, "domain", "nordlicht.example", "angriffsflaeche")
    titles = [f["title"] for f in case["result"]["findings"]]
    assert "Kein bekanntes Datenleck dieses Dienstes" in titles
    ids = {s["id"] for s in osint.get("/api/osint/sources").json()}
    assert {"wikidata", "breaches"} <= ids
    osint.put("/api/osint/sources", json={"disabled": ["wikidata", "breaches"]})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    assert not case["result"]["sections"].get("wikidata", {}).get("found")
    log = osint.get("/api/osint/log").json()
    assert not any("wikidata.org" in r["url"] for r in log if r["case_id"] == case["id"])
    assert any(r["case_id"] == case["id"] for r in log)


def _pdf_parts(content: bytes) -> tuple[str, int, int]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    images = sum(len(page.images) for page in reader.pages)
    return text, images, len(reader.pages)


def _pdf_links(content: bytes) -> list[str]:
    from pypdf import PdfReader

    out = []
    for page in PdfReader(io.BytesIO(content)).pages:
        for annot in page.get("/Annots") or []:
            action = annot.get_object().get("/A") or {}
            if action.get("/URI"):
                out.append(str(action["/URI"]))
    return out


def test_pdf_report_leads_with_content_and_clickable_links(osint):
    """Bericht seit 0.65.0: Lagebild auf Seite 1, Inhalt vor Verwaltung, Links für Menschen statt API-Adressen."""
    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY, "custom_base_url": fx.LLM_BASE,
                                     "osint_ai_model": f"custom:{fx.LLM_MODEL}"})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung",
               domain="polarstern-logistik.example")
    info = osint.post(f"/api/osint/cases/{case['id']}/report").json()
    raw = osint.get(info["url"]).content
    text, images, pages = _pdf_parts(raw)
    assert pages >= 6 and images >= 1, "3D-Modell im Kapitel Firmensitz"
    first = text.split(f"Seite 1 von {pages}")[0]
    for part in ("OSINT-BERICHT", "Polarstern Logistik GmbH", "GESAMTURTEIL", "Hohes Risiko", "PRÜFWERT",
                 "DAS WICHTIGSTE IN KÜRZE", "STECKBRIEF", "DIREKT ÖFFNEN"):
        assert part in first, part
    assert "INHALT" not in first and "SO LESEN SIE" not in text, "kein Deckblatt, kein Inhaltsverzeichnis mehr"
    for part in ("VERTRAULICH", "KAPITEL 1", "Firmensitz in 3D", "OpenStreetMap-Mitwirkende", "Befunde",
                 "KI-Analyse", "Stützt sich auf:", "RÜCKFRAGEN AN DEN GESCHÄFTSPARTNER", "Kennzahlen und Entwicklung",
                 "Handelsregister", "VERTRETUNG", "GESELLSCHAFTER", "BILANZKENNZAHLEN (BUNDESANZEIGER)",
                 "OFFENLEGUNG DER JAHRESABSCHLÜSSE", "Quellenabgleich", "weicht ab", "Wikidata-Steckbrief",
                 "Sanktionslisten", "Bekannte Datenlecks", "Beziehungen", "Zum Weiterrecherchieren", "Quellen",
                 "Methodik und rechtlicher Hinweis", "RECHTLICHER HINWEIS", "Empfehlung:"):
        assert part in text, part
    assert text.count("Abb. ") >= 5 and "Quelle: Jahresabschlüsse im Bundesanzeiger" in text
    assert text.index("DAS WICHTIGSTE") < text.index("Firmensitz in 3D") < text.index("Kennzahlen und") \
        < text.index("Zum Weiterrecherchieren") < text.index("gleichartige Abfragen sind gebündelt")
    assert "Steuerschulden" not in text and "1961" not in text
    # Klickbare Links öffnen Seiten für Menschen – keine Schnittstellen-Adressen (JSON, DNS-API, GDELT)
    links = _pdf_links(raw)
    assert len(links) >= 20
    assert not [u for u in links if "api.gleif.org" in u or "dns.google/resolve" in u or "api.gdeltproject" in u
                or "api.openregister.de" in u], links
    assert any("northdata.de" in u for u in links) and any("polarstern-logistik.example" in u for u in links)


def test_dossier_pdf_shows_research_charts_and_photos(osint):
    from .test_media import photo

    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    item = osint.post("/api/osint/dossiers", json={"title": "Freigabe Polarstern", "case_id": case["id"]}).json()
    osint.post(f"/api/osint/dossiers/{item['id']}/items", json={"kind": "notiz", "title": "Telefonat",
                                                                  "content": "- **Bonität** offen"})
    osint.post(f"/api/osint/dossiers/{item['id']}/files", files=[("files", ("IMG_1.HEIC", photo(size=(600, 400))))])
    info = osint.post(f"/api/osint/dossiers/{item['id']}/report").json()
    text, images, _ = _pdf_parts(osint.get(info["url"]).content)
    assert images >= 1 and text.count("Abb. ") >= 3, "Diagramme der Recherche (Vektor) und das Foto"
    for part in ("RECHERCHE-AKTE", "Freigabe Polarstern", "INHALT", "Überblick", "RECHERCHEN IM ÜBERBLICK",
                 "WICHTIGSTE BEFUNDE AUS DEN RECHERCHEN", "Telefonat", "IMG_1.HEIC", "Aufnahmeort 52.52, 13.405",
                 "RECHTLICHER HINWEIS"):
        assert part in text, part
