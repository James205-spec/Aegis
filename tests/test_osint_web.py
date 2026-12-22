"""OSINT – Website der Firma: Impressum, Social-Media-Profile, Bilder (Metadaten, KI-Bildanalyse, Rückwärtssuche)
und EU-Ausschreibungen (TED). Alle Quellen sind nachgestellt (tests/osint_webfixtures.py)."""
from __future__ import annotations

import base64
import io
import json

from aegis.osint import images, service, tenders, webintel

from . import osint_fixtures as fx
from . import osint_webfixtures as web
from .test_osint import osint, registered, run, titles  # noqa: F401 – Fixtures


def finding(case: dict, title: str) -> dict:
    return next(f for f in case["result"]["findings"] if f["title"].startswith(title))


# --- Bausteine -----------------------------------------------------------------------------------------
def test_imprint_parser_reads_the_usual_layouts():
    block = webintel.parse_imprint(
        "Impressum\nAngaben gemäß § 5 DDG\nPolarstern Logistik GmbH\nHafenstraße 1\n20457 Hamburg\n"
        "Vertreten durch die Geschäftsführer: Jonas Brandt und Viktor Eisenberg\nTelefon: +49 40 123456-0\n"
        "E-Mail: info [at] polarstern-logistik.example\nRegistergericht: Amtsgericht Hamburg\nRegisternummer: HRB 98765\n"
        "Umsatzsteuer-Identifikationsnummer gemäß § 27 a UStG: DE 813 456 789")
    assert block["name"] == "Polarstern Logistik GmbH"
    assert (block["street"], block["postal_code"], block["city"]) == ("Hafenstraße 1", "20457", "Hamburg")
    assert (block["register_type"], block["register_number"], block["register_court"]) == ("HRB", "98765", "Hamburg")
    assert block["vat_id"] == "DE813456789" and block["email"] == "info@polarstern-logistik.example"
    assert block["management"] == ["Jonas Brandt", "Viktor Eisenberg"] and block["phone"].startswith("+49 40")

    inline = webintel.parse_imprint("Nordlicht GmbH · Werftweg 12 · 24103 Kiel · Inhaberin Ida Svensson · AG Kiel HRB 12345")
    assert (inline["street"], inline["postal_code"], inline["city"]) == ("Werftweg 12", "24103", "Kiel")
    assert inline["management"] == ["Ida Svensson"] and inline["register_court"] == "Kiel"

    shell = webintel.parse_imprint("Impressum\nAurum Rohstoffhandel GmbH\nc/o Büroservice Kranich\nGartenweg 3\n10117 Berlin\n"
                                   "Handelsregister: HRB 77120 B, Amtsgericht Berlin (Charlottenburg)")
    assert shell["co"] == "c/o Büroservice Kranich" and shell["register_court"] == "Berlin (Charlottenburg)"
    box = webintel.parse_imprint("Muster AG\nPostfach 1234\n80001 München")
    assert box["po_box"] and box["postal_code"] == "80001"


def test_social_links_placeholders_and_names():
    links = [("https://www.linkedin.com/company/polarstern-logistik/", "LinkedIn"),
             ("https://www.linkedin.com/in/jonas-brandt-hh", "Jonas"), ("https://facebook.com/yourpage", "Facebook"),
             ("https://twitter.com/intent/tweet?text=x", "Teilen"), ("https://www.youtube.com/@polarstern", "YouTube"),
             ("https://www.kununu.com/de/polarstern-logistik", "kununu"), ("/impressum", "Impressum")]
    found = webintel.extract_social(links)
    assert {(p["platform"], p["kind"]) for p in found} == {("linkedin", "company"), ("linkedin", "person"),
                                                           ("facebook", "company"), ("youtube", "company"),
                                                           ("kununu", "company")}
    assert next(p for p in found if p["platform"] == "facebook")["placeholder"]
    assert webintel.handle_fits("polarstern-logistik", "Polarstern Logistik GmbH", "polarstern-logistik.example")
    assert not webintel.handle_fits("goldline-trading-ltd", "Aurum Rohstoffhandel GmbH", "aurum.example")
    assert webintel.handle_fits("UC1234567890abcdefghijkl", "Nordlicht GmbH", "nordlicht.example")  # reine Kennung


def test_ted_notice_matching_never_mixes_companies():
    item = web.TED["polarstern"][2]  # gleichnamiger Bieter in Wien
    vienna = tenders.notice(item, "Polarstern Logistik GmbH", "DE813456789", "Hamburg", "20457")
    assert vienna["role"] == "Bieter" and not vienna["matched_by"]
    hamburg = tenders.notice(web.TED["polarstern"][1], "Polarstern Logistik GmbH", "DE813456789", "Hamburg", "20457")
    assert hamburg["matched_by"] == "USt-IdNr." and hamburg["value"] == 38_500_000 and hamburg["date"] == "2025-07-22"
    assert hamburg["title"] == "Einlagerung der Notfallreserve Lebensmittel" and hamburg["url"].endswith("480210-2025")
    by_name = tenders.notice(web.TED["nordlicht"][0], "Nordlicht GmbH", "", "Kiel", "24103")
    assert by_name["matched_by"] == "Name und Postleitzahl"
    assert 'organisation-identifier-tenderer = "DE1"' in tenders.query_for("Nordlicht GmbH", "DE1")


def test_web_detection_keeps_only_where_not_who():
    result = images.parse_web_detection({"responses": [{"webDetection": web.WEB_DETECTION["team.jpg"]}]},
                                        {"polarstern-logistik.example"})
    assert result["stock"] == ["shutterstock.com", "istockphoto.com"]
    assert result["elsewhere"] == ["coolcargo-logistics.example"]
    assert "Max Mustermann" not in json.dumps(result)  # Personen werden nicht benannt


# --- Firmenprüfung mit Website ---------------------------------------------------------------------------
def test_company_check_reads_imprint_profiles_images_and_tenders(registered):
    web.TED_CALLS.clear()
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    s = case["result"]["sections"]
    imp = s["imprint"]
    assert imp["found"] and imp["register_number"] == "98765" and imp["method"] == "Regeln"
    assert imp["management"] == ["Jonas Brandt", "Marta Lindqvist"]
    assert "Marta Lindqvist" in finding(case, "Impressum nennt ausgeschiedene Geschäftsführer")["detail"]
    assert {p["label"] for p in s["social"]["profiles"]} == {"LinkedIn", "Instagram", "kununu"}
    assert s["social"]["person_profiles"] == 1 and "jonas-brandt" not in json.dumps(s["social"])
    assert {p["kind"] for p in s["webpages"]} >= {"home", "imprint", "team", "about", "contact"}
    # Bilder: drei Fotos, das Symbolbild (24 px) fällt weg; Vorschaubilder ohne Metadaten
    assert len(s["images"]["items"]) == 3 and s["images"]["vision"] is None and s["images"]["reverse"] is None
    lager = next(i for i in s["images"]["items"] if i["url"].endswith("hafen-lager.jpg"))
    assert lager["gps"] and 590 < lager["gps_km"] < 640 and lager["exif"]["Kamera"].startswith("Canon")
    assert "km vom Sitz" in finding(case, "Fotos wurden weit entfernt")["detail"]
    from PIL import Image
    thumb = Image.open(io.BytesIO(base64.b64decode(lager["thumb"].split(",", 1)[1])))
    assert max(thumb.size) <= 420 and not thumb.getexif().get_ifd(0x8825)
    # TED: Zuschlag vor der Gründung, Volumen über dem Umsatz, gleichnamiger Bieter in Wien nicht zugeordnet
    ted = s["tenders"]
    assert ted["awards"] == 2 and ted["unassigned_count"] == 1 and ted["award_value"] == 39_700_000
    assert finding(case, "Zuschlag vor Gründung der Firma")["severity"] == "hoch"
    assert finding(case, "Auftragsvolumen weit über dem Umsatz")["severity"] == "mittel"
    assert "Großauftrag im ersten Jahr nach Gründung" not in titles(case)
    body = web.TED_CALLS[-1]
    assert "DE813456789" in body["query"] and "publication-number" in body["fields"]
    # Quellenabgleich kennt Impressum und TED
    rows = {r["field"]: r for r in s["consistency"]["rows"]}
    assert any(c["source"] == "Impressum" for c in rows["Registernummer"]["values"])
    assert rows["Vertretung"]["status"] == "abweichung"
    assert any(c["source"] == "Ausschreibungen (TED)" for c in rows["Sitz (Ort)"]["values"])
    # Soziale Netzwerke werden nie abgerufen
    hosts = {r["url"].split("/")[2] for r in registered.get(f"/api/osint/cases/{case['id']}/requests").json()}
    assert not hosts & {"www.linkedin.com", "linkedin.com", "www.instagram.com", "www.kununu.com", "facebook.com"}
    assert {"api.ted.europa.eu", "polarstern-logistik.example"} <= hosts


def test_vision_and_reverse_search_expose_stock_team_photos(registered):
    assert registered.put("/api/settings", json={
        "custom_base_url": fx.LLM_BASE, "custom_label": "Testmodell", "osint_vision_model": "custom:pixel-test",
        "google_vision_api_key": web.GOOGLE_KEY, "osint_reverse_max": "4"}).status_code == 200
    web.VISION_CALLS.clear()
    fx.LLM_CALLS.clear()
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    items = {i["url"].rsplit("/", 1)[-1]: i for i in case["result"]["sections"]["images"]["items"]}
    assert items["team.jpg"]["vision"]["kind"] == "team" and items["team.jpg"]["vision"]["people"] == 5
    assert items["zertifikat.png"]["vision"]["seals"] == ["ISO 9001:2015", "TÜV"]
    assert items["team.jpg"]["stock"] == ["shutterstock.com", "istockphoto.com"]
    assert items["team.jpg"]["reverse"]["elsewhere"] == ["coolcargo-logistics.example"]
    people = finding(case, "Personenfotos der Website stammen von Bildagenturen")
    assert people["severity"] == "mittel" and "shutterstock.com" in people["detail"]
    assert "coolcargo-logistics.example" in finding(case, "Fotos der Website erscheinen auch auf fremden")["detail"]
    assert "ISO 9001:2015" in finding(case, "Website zeigt Siegel und Zertifikate")["title"]
    # Rückwärtssuche: Schlüssel im Header, Logos/Grafiken/Zertifikate werden nicht gesucht
    assert len(web.VISION_CALLS) == 2
    assert "Max Mustermann" not in json.dumps(case["result"]) and web.GOOGLE_KEY not in json.dumps(case["result"])
    log = json.dumps(registered.get(f"/api/osint/cases/{case['id']}/requests").json())
    assert web.GOOGLE_KEY not in log
    # Das Bildmodell bekam die Bilder im OpenAI-Format und die Regel gegen das Erkennen von Personen
    vision_calls = [c for c in fx.LLM_CALLS if "Fotos von der Website" in c["messages"][0]["content"]]
    assert len(vision_calls) == 3 and vision_calls[0]["model"] == "pixel-test"
    part = vision_calls[0]["messages"][-1]["content"][1]
    assert part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "Identifiziere keine Personen" in vision_calls[0]["messages"][0]["content"]


def test_shell_site_with_template_links_and_stock_photos(registered):
    case = run(registered, "company", "Aurum Rohstoffhandel GmbH", "lieferantenpruefung", domain="aurum.example")
    s = case["result"]["sections"]
    assert finding(case, "Platzhalter statt echter Profil-Links")["severity"] == "mittel"
    assert "goldline-trading-ltd" in finding(case, "Verlinkte Profile tragen einen fremden Namen")["detail"]
    assert finding(case, "Impressum mit c/o-Anschrift")
    stock = finding(case, "Fotos der Website stammen von Bildagenturen")  # Getty laut Metadaten, ohne Bildanalyse
    assert "getty images" in stock["detail"].lower()
    assert s["imprint"]["register_court"] == "Berlin (Charlottenburg)"


def test_imprint_settles_ambiguous_names(registered):
    case = run(registered, "company", "Nordwind Handels GmbH", "lieferantenpruefung", domain="nordwind-bremen.example")
    reg = case["result"]["sections"]["register"]
    assert reg["found"] and reg["city"] == "Bremen" and reg["identified_by"] == "Impressum"
    assert finding(case, "Firma über das Impressum eindeutig zugeordnet")["severity"] == "ok"
    # Ohne KI bleibt die Anschrift im Fließtext ungelesen
    assert not case["result"]["sections"]["imprint"]["postal_code"]


def test_ai_reads_free_text_imprint_but_only_what_is_written(registered):
    assert registered.put("/api/settings", json={"custom_base_url": fx.LLM_BASE,
                                                 "osint_ai_model": f"custom:{fx.LLM_MODEL}"}).status_code == 200
    case = run(registered, "company", "Nordwind Handels GmbH", "lieferantenpruefung", domain="nordwind-bremen.example")
    imp = case["result"]["sections"]["imprint"]
    assert (imp["street"], imp["postal_code"], imp["city"]) == ("Überseetor 20", "28217", "Bremen")
    assert imp["method"] == "Regeln und KI" and "Anschrift" in imp["ai_fields"]
    assert imp["vat_id"] == "" and imp["management"] == ["Carsten Ohlsen"]  # Erfundenes wird verworfen
    assert "DE999999999" not in json.dumps(case["result"]) and "Erika Erfunden" not in json.dumps(case["result"])


def test_location_from_imprint_without_register_key(osint):
    case = run(osint, "company", "Nordlicht GmbH", "lieferantenpruefung", domain="nordlicht.example")
    site = case["result"]["sections"]["site"]
    assert site["found"] and site["address_source"] == "Impressum" and site["address"].startswith("Werftweg 12")
    assert case["result"]["sections"]["tenders"]["awards"] == 1  # über Name und Postleitzahl aus dem Impressum
    assert "Bilder der Website" in [f["label"] for f in case["result"]["facts"]]
    werkstatt = case["result"]["sections"]["images"]["items"][0]
    assert werkstatt["gps_km"] < 2 and "Fotos wurden weit entfernt" not in " ".join(titles(case))


def test_fake_site_with_foreign_register_number(registered):
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung",
               domain="polarstern-logistik-shop.example")
    hit = finding(case, "Impressum nennt eine andere Registernummer")
    assert hit["severity"] == "hoch" and "HRB 12121" in hit["detail"]
    assert case["result"]["sections"]["register"]["register_number"] == "98765"


def test_domain_profile_includes_imprint_and_switches(registered):
    case = run(registered, "domain", "nordlicht.example", "lieferantenpruefung")
    assert case["result"]["sections"]["imprint"]["name"] == "Nordlicht GmbH"
    assert {p["label"] for p in case["result"]["sections"]["social"]["profiles"]} == {"LinkedIn", "Instagram"}
    # Quellen einzeln abschaltbar: ohne TED und Website keine Anfragen dorthin
    assert registered.put("/api/osint/sources", json={"disabled": ["ted", "web"]}).status_code == 200
    web.TED_CALLS.clear()
    case = run(registered, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert not web.TED_CALLS and "tenders" not in case["result"]["sections"]
    assert "imprint" not in case["result"]["sections"] and "images" not in case["result"]["sections"]
    sources = {s["id"]: s for s in registered.get("/api/osint/sources").json()}
    assert sources["reverse_image"]["needs_key"] and not sources["reverse_image"]["key_set"]


def test_report_outputs_cover_new_sections(registered, core):
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    markdown = service.report_markdown(service.get_case(core, case["id"], None))
    for heading in ("## Impressum", "## Social Media", "## Bilder der Website", "## EU-Ausschreibungen (TED)"):
        assert heading in markdown, heading
    stored = registered.post(f"/api/osint/cases/{case['id']}/report")
    assert stored.status_code == 200, stored.text
    pdf = registered.get(stored.json()["url"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    from pypdf import PdfReader
    text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf.content)).pages)
    for heading in ("Impressum", "Social Media", "Bilder der Website", "EU-Ausschreibungen"):
        assert heading in text, heading
