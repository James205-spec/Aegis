"""KI-Ermittler: eigener Suchplan, Teil-Agenten, Suchradius – geprüft an einer Beamtin ohne Registereintrag und an
den Stellenanzeigen einer Firma. Quellen und Sprachmodell nachgestellt (``osint_scoutfixtures``)."""
from __future__ import annotations

import json

from aegis.agent import tools as agent_tools
from aegis.osint import scout
from aegis.osint import service as osint_service

from . import osint_fixtures as fx
from . import osint_scoutfixtures as sfx
from .test_osint import osint, registered, run  # noqa: F401 – Fixtures


def check(client, **extra) -> dict:
    options = {"mode": "tief", "legitimate": True, "location": sfx.LOCATION, **extra}
    response = client.post("/api/osint/cases?wait=1", json={
        "kind": "personcheck", "target": sfx.NAME, "purpose": "geschaeftspartner",
        "note": "Bauvoranfrage Hofstelle, Termin im Fachdienst am 4.12.", "options": options})
    assert response.status_code == 200, response.text
    case = response.json()
    assert case["status"] == "fertig", case
    return case


def with_ai(client) -> None:
    assert client.put("/api/settings", json={"custom_base_url": fx.LLM_BASE,
                                             "osint_ai_model": f"custom:{fx.LLM_MODEL}"}).status_code == 200


# --- Bausteine -----------------------------------------------------------------------------------------------
def test_area_keeps_radius_and_ranks_by_role():
    elements = sfx.area_elements(*sfx.CENTER)
    area = scout.parse_area(elements, sfx.LOCATION, 25, "Lehrerin am Gymnasium")
    names = [a["name"] for a in area["authorities"]]
    assert "Rathaus Fernstadt" not in names  # 100 km weg
    assert names[0] == "Gymnasium Treenburg" and area["authorities"][0]["preferred"]
    assert {p["name"] for p in area["places"]} == {"Treenburg", "Süderholm", "Nordwik"}
    court = next(a for a in area["authorities"] if a["name"] == "Amtsgericht Treenburg")
    assert court["host"] == "" and names.index("Amtsgericht Treenburg") > names.index("Finanzamt Treenburg")
    officials = scout.parse_area(elements, sfx.LOCATION, 25, "Oberregierungsrätin im Kreis")
    assert officials["authorities"][0]["name"] in ("Kreisverwaltung Treeneland", "Finanzamt Treenburg")


def test_locate_quote_keeps_findings_but_only_with_page_wording():
    page = ("Kreisverwaltung Treeneland\nFachdienst 63 Bauaufsicht. Leitung: Oberregierungsrätin Jorinde Haver-\n"
            "kamp, Zimmer 12.\nDer Bauausschuss tagte am 12.09.2026. Frau Haverkamp berichtete über den Stand der "
            "Genehmigungsverfahren im Kreis.")
    assert scout.locate_quote("Leitung: Oberregierungsrätin Jorinde Haverkamp", page)  # Silbentrennung
    assert scout.locate_quote("„Frau Haverkamp berichtete … Genehmigungsverfahren“", page) == (
        "Frau Haverkamp berichtete über den Stand der Genehmigungsverfahren im Kreis.")  # Auslassung, Wortlaut der Seite
    assert "Frau Haverkamp berichtete" in scout.locate_quote(
        "Haverkamp berichtete im Bauausschuss über den Stand der Genehmigungsverfahren", page)  # umformuliert
    assert scout.locate_quote("Jorinde Haverkamp ist Vorsitzende des Segelclubs", page) == ""  # steht nicht da
    assert scout.locate_quote("zu kurz", page) == ""


def test_reversed_name_counts_as_mention():
    sc = scout.Scout.__new__(scout.Scout)
    sc.person, sc.name = True, "Jorinde Haverkamp"
    assert sc.mentions_subject("Anwesend: Haverkamp, Jorinde (Fachdienst 63)")
    assert not sc.mentions_subject("Anwesend: Haverkamp, Uwe")


def test_redact_classify_and_pdf_text():
    text = scout.redact("Leitung: Frau X, Telefon 04621 87-301, E-Mail x@kreis.example, Zimmer 12.")
    assert "87-301" not in text and "@" not in text and "Zimmer 12" in text
    assert scout.classify("Für Fragen zur Stellenausschreibung (m/w/d) wenden Sie sich an …") == "stelle"
    assert scout.classify("Jorinde Haverkamp berichtet", "Niederschrift Bauausschuss") == "veroeffentlichung"
    assert scout.classify("2. Vorsitzende im Verein: Jorinde Haverkamp") == "ehrenamt"
    assert scout.classify("Leiterin des Fachdienstes Bauaufsicht ist Jorinde Haverkamp") == "rolle"
    assert "Fachdienst 63 Bauaufsicht" in scout.pdf_text(sfx.organigram_pdf())
    assert scout.pdf_text(b"kein pdf") == ""


# --- Personenprüfung ohne KI: fester Suchplan --------------------------------------------------------------------
def test_civil_servant_found_without_register_and_within_radius(osint):  # noqa: F811
    sfx.SEARCHES.clear()
    case = check(osint, role="Oberregierungsrätin, Kreisverwaltung")
    section = case["result"]["sections"]["scout"]
    assert section["planned_by"] == "regel" and section["model"] == ""
    area = section["area"]
    assert area["radius_km"] == 25 and area["center_name"] == "Treenburg"
    kreis = next(a for a in area["authorities"] if a["host"] == sfx.KREIS)
    assert kreis["checked"] and kreis["named"]
    assert not any(a["name"] == "Rathaus Fernstadt" for a in area["authorities"])
    facts = section["facts"]
    hosts = {f["host"] for f in facts}
    assert sfx.KREIS in hosts and sfx.CLUB in hosts and sfx.RATSINFO in hosts
    lead = next(f for f in facts if "Oberregierungsrätin" in f["quote"])
    assert lead["relation"] == "sicher" and lead["kind"] == "rolle"
    assert sfx.PHONE not in json.dumps(case["result"]) and sfx.MAIL not in json.dumps(case["result"])
    assert "[Telefon entfernt]" in lead["quote"]
    assert any(f["pdf"] and "Fachdienst 63" in f["quote"] for f in facts), "Organigramm als PDF gelesen"
    assert any(f["kind"] == "stelle" for f in facts)
    # Namensvetterin in München: außerhalb des Suchradius verworfen
    assert "muenchen-blatt.example" not in hosts and section["stats"]["dropped_radius"] >= 1
    # Soziale Netzwerke und Telefonbücher nie abgerufen
    logged = [r["url"] for r in osint.app.state.core.db.q("SELECT url FROM osint_requests WHERE case_id = ?",
                                                          (case["id"],))]
    assert not [u for u in logged if "linkedin" in u or "telefonbuch" in u]
    assert any("api.openalex.org" in u for u in logged)
    science = section["science"]
    assert science["found"] and science["near"] and science["institution"] == "Fachhochschule Treenburg"
    # Zweite Runde: Websites mit Treffern gründlich lesen
    assert section["stats"]["rounds"] == 2 and any(t["round"] == 2 and t["origin"] == "spur" for t in section["tasks"])
    assert all(t["state"] == "fertig" for t in section["tasks"])
    assert all(sfx.NAME.split()[1] in q for q in sfx.SEARCHES if "haverkamp" in q.lower())
    titles = [f["title"] for f in case["result"]["findings"]]
    assert any("weitere Fundstellen über die selbstständige Suche" in t for t in titles)
    steps = [s["id"] for s in (case.get("progress") or {}).get("steps", [])]  # nach dem Ende leer – Liste im Plan prüfen
    assert "scout" in [s[0] for s in osint_service.PERSON_DEEP_STEPS] and steps == []
    markdown = osint_service.report_markdown(case)
    assert "## KI-Ermittler: selbstständige Suche" in markdown and "Kreisverwaltung Treeneland" in markdown


def test_scout_can_be_switched_off(osint):  # noqa: F811
    assert osint.put("/api/settings", json={"osint_scout": "0"}).status_code == 200
    case = check(osint)
    assert "scout" not in case["result"]["sections"]


def test_role_option_is_stored_and_quick_mode_skips_scout(osint):  # noqa: F811
    case = check(osint, mode="schnell", role="  Lehrerin   am Gymnasium ")
    assert case["options"]["role"] == "Lehrerin am Gymnasium"
    assert "scout" not in case["result"]["sections"]


# --- Mit KI: Hauptmodell plant, Teil-Agenten in eigenen Sitzungen, Nachlegen, Fazit --------------------------------
def test_ai_plans_agents_checks_quotes_and_follows_leads(osint):  # noqa: F811
    with_ai(osint)
    sfx.LLM_CALLS.clear()
    case = check(osint, role="Beamtin im Kreis")
    section = case["result"]["sections"]["scout"]
    assert section["planned_by"] == "ki" and fx.LLM_MODEL in section["model"]
    assert "Kreisverwaltung" in section["plan_note"]
    kinds = [t["kind"] for t in section["tasks"]]
    assert "facebook" not in kinds and not any("Bauaufsicht Treenburg Leitung" in q for t in section["tasks"]
                                              for q in t["queries"])
    assert "wissenschaft" in kinds  # vom festen Plan ergänzt
    follow = next(t for t in section["tasks"] if t["title"] == "Ratsinformationssystem des Kreises")
    assert follow["round"] == 2 and follow["origin"] == "ki" and follow["found"] >= 1
    assert {"plan", "agent", "review", "summary"} <= set(sfx.LLM_CALLS)
    facts = section["facts"]
    lead = next(f for f in facts if f["by"] == "ki" and f["kind"] == "rolle")
    assert lead["text"].startswith("Leitet den Fachdienst Bauaufsicht") and "[Telefon entfernt]" in lead["quote"]
    assert not any("seit 2019" in f["quote"] for f in facts) and section["stats"]["dropped_unverified"] >= 1
    assert any(f["kind"] == "stelle" and f["by"] == "ki" for f in facts)
    # Ungenau zitiert, aber auf der Seite vorhanden: festgehalten – mit dem Wortlaut der Seite, nicht des Modells
    minutes = next(f for f in facts if f["text"] == "Berichtet im Bauausschuss über die Bauaufsicht")
    assert minutes["by"] == "ki" and minutes["quote"].startswith("Bauausschuss 12.09.2026: Bericht der Fachdienstleiterin")
    assert not any(f["url"] == minutes["url"] and f["by"] == "regel" and f["quote"] in minutes["quote"] for f in facts)
    summary = section["summary"]
    assert summary["by"] == "ki" and summary["text"].startswith("Jorinde Haverkamp leitet")
    assert [p["text"] for p in summary["points"]] == ["Leitung des Fachdienstes Bauaufsicht"]  # F99 verworfen


def test_chat_output_carries_scout_findings(osint):  # noqa: F811
    case = check(osint)
    result = case["result"]
    numbers = {s["n"]: 100 + s["n"] for s in result["sources"]}
    out = agent_tools._scout_output(result["sections"]["scout"], numbers)
    assert out["suchradius"] == "25 km um Treenburg" and out["modell"].startswith("ohne KI")
    assert any(f["seite"] == sfx.KREIS and f["quelle"] and f["quelle"] > 100 for f in out["funde"])
    assert any("Kreisverwaltung Treeneland" in s for s in out["oeffentliche_stellen_geprueft"])
    assert out["wissenschaft"]["einrichtung"] == "Fachhochschule Treenburg"


# --- Firmenprüfung: Stellenanzeigen der Bundesagentur ---------------------------------------------------------------
def test_company_job_ads_from_federal_agency(osint):  # noqa: F811
    sfx.JOB_QUERIES.clear()
    case = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung", domain="nordlicht.example")
    section = case["result"]["sections"]["scout"]
    jobs = section["jobs"]
    assert jobs["total"] == 3 and dict(jobs["cities"]) == {"Hamburg": 2, "Leipzig": 1}
    assert all(i["url"].startswith("https://www.arbeitsagentur.de/jobsuche/jobdetail/") for i in jobs["items"])
    assert sfx.JOB_QUERIES and sfx.JOB_QUERIES[0].get("arbeitgeber") == "Nordlicht GmbH"
    finding = next(f for f in case["result"]["findings"] if f["area"] == "Stellenanzeigen")
    assert "3 Stellenangebote" in finding["title"] and finding["sources"]
    assert any(s["source"] == "jobs" for s in case["result"]["sources"])
    assert section["area"] and section["area"]["radius_km"] == 25
    assert any(t["kind"] == "stellen" for t in section["tasks"])


def test_new_sources_are_listed_and_switchable(osint):  # noqa: F811
    sources = {s["id"]: s for s in osint.get("/api/osint/sources").json()}
    assert sources["jobs"]["enabled"] and sources["openalex"]["enabled"]
    disabled = ["jobs", "openalex"]
    assert osint.put("/api/osint/sources", json={"disabled": disabled}).status_code == 200
    sfx.JOB_QUERIES.clear()
    case = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung", domain="nordlicht.example")
    assert not sfx.JOB_QUERIES and not (case["result"]["sections"]["scout"].get("jobs") or {}).get("items")


def test_pdf_reports_contain_scout_section(osint):  # noqa: F811
    import io

    from pypdf import PdfReader

    from aegis.osint import pdf

    core = osint.app.state.core
    person_case = check(osint)
    full = osint_service.get_case(core, person_case["id"], None)
    raw = pdf.case_pdf(full, osint_service.legal_note(full))
    text = "".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
    assert "Erkenntnisse" in text and "Kreisverwaltung Treeneland" in text and sfx.PHONE not in text
    assert "Wie gesucht wurde" in text and "DAS WICHTIGSTE IN KÜRZE" in text.split("Seite 1 von")[0]
    from .test_osint import _pdf_links

    links = _pdf_links(raw)
    assert f"https://{sfx.CLUB}/vorstand" in links, "jeder Fund verlinkt seine Seite"
    assert not any(u.startswith("websearch://") for u in links)
    company = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung", domain="nordlicht.example")
    raw = pdf.case_pdf(osint_service.get_case(core, company["id"], None), "Hinweis")
    text = "".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
    assert "Stellenanzeigen" in text and "Wie gesucht wurde" in text
