"""OSINT – Querverbindungen: Die Werkzeuge der Firmenprüfung speisen sich gegenseitig (tests/osint_trailfixtures.py)."""
from __future__ import annotations

import json

import httpx

from aegis.osint import service, trails, webintel

from . import osint_trailfixtures as tfx
from . import osint_webfixtures as web
from .test_osint import osint, registered, run  # noqa: F401 – Fixtures


def finding(case: dict, title: str) -> dict:
    return next(f for f in case["result"]["findings"] if f["title"].startswith(title))


# --- Bausteine -----------------------------------------------------------------------------------------
def test_structured_data_and_charset_rescue_the_address():
    page = webintel.parse_html(tfx.SITES["kranich-kuehltransporte.example"]["/"][0])
    found = webintel.structured([{"kind": "home", "url": "https://kranich-kuehltransporte.example/", "parsed": page}])
    assert found[0]["name"] == "Kranich Kühltransporte GmbH"
    assert (found[0]["street"], found[0]["postal_code"], found[0]["city"]) == ("Hafenkante 7", "28217", "Bremen")
    assert found[0]["phone"] == "+49 421 555 4040" and round(found[0]["lat"], 2) == 53.10
    # JSON-LD wird nicht als sichtbarer Text gelesen
    assert "schema.org" not in page.text()
    # Zeichensatz nur im <meta>: „Überseestraße“ bleibt lesbar
    html, _ = tfx.SITES["kranich-kuehltransporte.example"]["/rechtliches"]
    response = httpx.Response(200, content=html.encode("latin-1"), headers={"Content-Type": "text/html"})
    assert "Überseestraße" in webintel.decode(response) and "Geschäftsführerin" in webintel.decode(response)


def test_imprint_parser_accepts_country_after_city():
    block = webintel.parse_imprint("Muster GmbH\nMusterweg 4\n80331 München, Deutschland\nHRB 1")
    assert (block["street"], block["postal_code"], block["city"]) == ("Musterweg 4", "80331", "München")


def test_phone_and_identity_helpers():
    assert trails.phone_key("+49 (0)421 555-4040") == trails.phone_key("0421 5554040") == "4215554040"
    assert "4215554040" in trails.phones_in("Tel. +49 421 555 4040 · Fax 0421 555 4041")
    assert trails.short_name("Möwe Express UG (haftungsbeschränkt)") == "Möwe Express"

    class Fake:
        def get(self, _key):
            return ""

    from aegis.osint.report import Report

    reg = {"name": "Kranich Kühltransporte GmbH", "register_number": "40400", "street": "Hafenkante 7",
           "postal_code": "28217", "management": [{"name": "Lena Kranich", "kind": "person"}], "owners": []}
    tracker = trails.Trails(Fake(), None, Report("company", "Kranich"), reg["name"], reg, "normal")
    assert tracker.identity({"found": True, "name": "Kranich Kühltransporte GmbH", "register_number": "40400"})[0] == "gleich"
    assert tracker.identity({"found": True, "name": "Kranich Kühlmöbel GmbH", "register_number": "77777",
                             "postal_code": "80802"})[0] == "fremd"
    related = tracker.identity({"found": True, "name": "Kranich Holding GmbH", "street": "Hafenkante 7",
                                "postal_code": "28217", "management": ["Lena Kranich"]})
    assert related[0] == "verbunden" and "gleiche Anschrift" in related[1] and "Lena Kranich" in related[1]
    # Gleicher Name, aber andere Registernummer: eine andere Firma (z. B. ein Nachahmer)
    assert tracker.identity({"found": True, "name": "Kranich Kühltransporte GmbH", "register_number": "12121"})[0] == "fremd"
    assert "kranich-kuehltransporte.de" in tracker._guesses()


# --- Ablauf -------------------------------------------------------------------------------------------
def test_company_without_website_tools_feed_each_other(registered):
    assert registered.put("/api/settings", json={"google_vision_api_key": web.GOOGLE_KEY}).status_code == 200
    tfx.SEARCHES.clear()
    case = run(registered, "company", "Kranich Kühltransporte GmbH", "lieferantenpruefung")
    s = case["result"]["sections"]
    t = s["trails"]
    # 1. Website gefunden: Websuche → Impressum nennt HRB 40400; die fremde Firma und das Verzeichnis nicht übernommen
    assert t["website"]["host"] == "kranich-kuehltransporte.example" and t["website"]["origin"] == "websuche"
    assert "Registernummer" in t["website"]["reason"]
    foreign = next(x for x in t["sites"] if x["host"] == "kranich-kuehl.example")
    assert foreign["relation"] == "fremd" and foreign["name"] == "Kranich Kühlmöbel GmbH"
    assert not any("northdata" in x["host"] or "linkedin" in x["host"] for x in t["sites"])
    # 2. Impressum über die Kontaktseite gefunden, trotz ISO-8859-1; Anschrift aus den strukturierten Daten
    imp = s["imprint"]
    assert imp["found"] and imp["register_number"] == "40400" and imp["management"] == ["Lena Kranich"]
    assert imp["url"].endswith("/rechtliches") and imp["address_from"] == "Strukturierte Daten der Website"
    assert (imp["street"], imp["postal_code"]) == ("Hafenkante 7", "28217")
    assert "Anschrift" in finding(case, "Impressum unvollständig")["title"]  # das Impressum selbst nennt keine
    # 3. Standort und 3D-Modell stehen
    assert s["site"]["found"] and "Hafenkante 7" in s["site"]["label"]
    # 4. E-Mail-Domain im Impressum → Kranich Holding an derselben Anschrift mit derselben Geschäftsführerin
    holding = next(x for x in t["sites"] if x["host"] == "kranich-logistik-mail.example")
    assert holding["relation"] == "verbunden" and "gleiche Anschrift" in holding["reason"]
    assert finding(case, "E-Mail-Domain im Impressum gehört einer anderen Firma")["severity"] == "niedrig"
    # 5. Telefonnummer und Anschrift in einem Branchenportal → Möwe Express UG; Telefonbücher nie abgerufen
    moewe = [m for m in t["mentions"] if m["host"] == "branchen-nord.example"]
    assert moewe and "Möwe Express UG (haftungsbeschränkt)" in moewe[0]["others"]
    assert {"Telefonnummer", "Anschrift"} <= {m["anchor"] for m in moewe}
    # 6. Rückwärtssuche des Lkw-Fotos → Eisvogel Transporte, verbunden über die Geschäftsführerin
    eisvogel = next(x for x in t["sites"] if x["host"] == "eisvogel-transporte.example")
    assert eisvogel["relation"] == "verbunden" and "Lena Kranich" in eisvogel["reason"]
    assert finding(case, "Foto der Website auch bei Eisvogel Transporte GmbH")["severity"] == "niedrig"
    # 7. Presse über die Websuche, Spuren zum Weiterprüfen, Graph
    assert any(m["host"] == "weser-bote.example" for m in t["mentions"])
    leads = {lead["target"] for lead in t["leads"]}
    assert {"Kranich Holding GmbH HRB 40100", "Eisvogel Transporte GmbH HRB 50500",
            "Möwe Express UG (haftungsbeschränkt)"} <= leads
    assert not any("Kühlmöbel" in lead for lead in leads)  # Websuche-Treffer einer fremden Firma ist keine Spur
    labels = {n["label"] for n in case["result"]["graph"]["nodes"]}
    assert {"Kranich Holding GmbH", "Eisvogel Transporte GmbH"} <= labels
    assert t["rounds"] == 2 and t["summary"]["sites"] >= 5
    # Ablauf: Website zuerst, dann die Anker; Telefonbuch und soziale Netzwerke nie abgerufen
    assert tfx.SEARCHES[0] == '"Kranich Kühltransporte" Impressum Bremen'
    assert {'"+49 421 555 4040"', '"Hafenkante 7" "28217"'} <= set(tfx.SEARCHES)
    hosts = {r["url"].split("/")[2] for r in registered.get(f"/api/osint/cases/{case['id']}/requests").json()}
    assert not hosts & {"www.dasoertliche.de", "dasoertliche.de", "www.linkedin.com", "www.northdata.de"}
    assert "kranich-kuehltransporte.example" in hosts
    # Fortschritt kennt die neuen Schritte, Telegram/Chat bekommen die Querverbindungen als Text
    text = service.report_markdown(case)
    assert "Querverbindungen" in text and "Eisvogel Transporte GmbH" in text
    assert "Hafenkante 7" in json.dumps(case["result"]["facts"], ensure_ascii=False)


def test_trails_respect_switched_off_websearch(registered):
    assert registered.put("/api/settings", json={"search_provider": "aus"}).status_code == 200
    tfx.SEARCHES.clear()
    case = run(registered, "company", "Kranich Kühltransporte GmbH", "lieferantenpruefung")
    t = case["result"]["sections"]["trails"]
    assert not tfx.SEARCHES and t["searches"] == 0 and "ausgeschaltet" in t["search"]
    assert t["website"] is None  # die geratenen .de-Domains gibt es im Test nicht


def test_pdf_contains_trails(registered):
    assert registered.put("/api/settings", json={"google_vision_api_key": web.GOOGLE_KEY}).status_code == 200
    case = run(registered, "company", "Kranich Kühltransporte GmbH", "lieferantenpruefung")
    info = registered.post(f"/api/osint/cases/{case['id']}/report").json()
    response = registered.get(info["url"])
    assert response.status_code == 200 and response.content[:4] == b"%PDF"
    from pypdf import PdfReader
    import io

    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages)
    assert "Querverbindungen" in text and "Eisvogel" in text, text[:3000]


def test_domain_profile_hands_the_company_from_the_imprint_on(registered):
    case = run(registered, "domain", "kranich-kuehltransporte.example", "lieferantenpruefung")
    t = case["result"]["sections"]["trails"]
    assert any(lead["kind"] == "company" and lead["target"] == "Kranich Kühltransporte GmbH HRB 40400" for lead in t["leads"])
    holding = next(x for x in t["sites"] if x["host"] == "kranich-logistik-mail.example")
    assert holding["name"] == "Kranich Holding GmbH"
