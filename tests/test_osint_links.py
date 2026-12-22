"""Links für Menschen im OSINT-Bericht (0.65.0): aus Schnittstellen-Adressen werden Seiten zum Nachsehen."""
from __future__ import annotations

from aegis.osint import links
from aegis.reports import icons


def test_api_addresses_become_pages_people_can_open():
    h = links.human
    assert h({"source": "dns", "url": "https://dns.google/resolve?name=a.example&type=TXT"}) == \
        "https://dns.google/query?name=a.example&rr_type=TXT"
    assert h({"source": "gleif", "title": "GLEIF-Suche „Nordlicht GmbH“",
              "url": "https://api.gleif.org/api/v1/lei-records?filter%5Bfulltext%5D=Nordlicht"}).startswith(
        "https://search.gleif.org/#/search/simpleSearch=Nordlicht%20GmbH")
    assert "arbeitsagentur.de/jobsuche/suche" in h({"source": "jobs", "url": "https://rest.arbeitsagentur.de/jobboerse/"
                                                    "jobsuche-service/pc/v4/jobs?arbeitgeber=Nordlicht"})
    assert h({"source": "openregister", "title": "Registerauszug Polarstern GmbH (HRB 1)",
              "url": "https://api.openregister.de/v1/company/x"}) == "https://www.northdata.de/Polarstern+GmbH"
    assert h({"source": "openregister", "title": "Registerauskunft Person Hanna W",
              "url": "https://api.openregister.de/v1/person/1"}) == "", "Personen nie über Firmendatenbanken"
    assert h({"source": "news", "url": "https://api.gdeltproject.org/api/v2/doc/doc?query=x"}) == ""
    assert h({"source": "orthophoto", "url": "https://service.gdi-sh.de/WMS_SH_DOP20col_OpenGBD"}) == ""
    assert h({"source": "websearch", "url": "websearch://brave/?q=%22Jorinde Haverkamp%22"}).startswith(
        "https://duckduckgo.com/?q=")
    assert h({"source": "web", "url": "https://kreis.example/organigramm.pdf"}) == "https://kreis.example/organigramm.pdf"


def test_follow_up_for_people_has_no_people_search_or_networks():
    case = {"kind": "personcheck", "target": "Jorinde Haverkamp", "result": {"sections": {"scout": {
        "facts": [{"url": "https://club.example/vorstand", "title": "Vorstand", "kind_label": "Verein",
                   "relation_label": "Bezug wahrscheinlich"}],
        "area": {"authorities": [{"name": "Kreis", "host": "kreis.example", "named": True, "kind": "Rathaus", "km": 1.3}]}}}}}
    urls = [i["url"] for i in links.follow_up(case)]
    assert "https://club.example/vorstand" in urls and "https://kreis.example/" in urls
    assert not any(x in u for u in urls for x in ("northdata", "linkedin", "facebook", "xing", "instagram"))


def test_every_icon_draws():
    from io import BytesIO

    from reportlab.pdfgen import canvas

    c = canvas.Canvas(BytesIO())
    for i, name in enumerate(icons.ICONS):
        icons.draw(c, name, 10 + (i % 10) * 30, 10 + (i // 10) * 30, 24, icons.colors.black)
    c.save()
    assert icons.icon_for("Sanktionen") == "shield" and icons.icon_for("unbekannt") == "info"
