"""OSINT – Personenbilder: Fotos mit Namensbezug, Rückwärtssuche nur nach demselben Foto, Fundstellen zurück in die
Akte. Alle Quellen nachgestellt (tests/osint_personfixtures.py)."""
from __future__ import annotations

import json

from aegis.osint import maps, personimages, service, webintel
from aegis.osint.report import Report

from . import osint_personfixtures as pfx
from . import osint_webfixtures as web
from .test_osint import osint, registered  # noqa: F401 – Fixtures
from .test_osint_person import DORF, cand, check


def _page(html: str, url: str = "https://firma.example/team") -> dict:
    return {"kind": "team", "url": url, "parsed": webintel.parse_html(html)}


# --- Zuordnung: nur, wenn die Seite selbst den Bezug herstellt ----------------------------------------------------
def test_images_belong_to_a_person_only_by_caption_card_or_filename():
    html = ("<h1>Unser Team</h1>"
            "<div><img src='/a.jpg'><h3>Hanna Wendelmoor</h3><p>Geschäftsführerin</p></div>"
            "<div><img src='/b.jpg'><h3>Jens Wendelmoor</h3><p>Werkstatt</p></div>"
            "<figure><img src='/c.jpg' alt='Hanna Wendelmoor beim Hoffest'></figure>"
            "<img src='/fotos/hanna-wendelmoor-2024.jpg'>"
            "<img src='/fotos/wendelmoor-logo.jpg'>"  # nur der Nachname – kein Personenbild
            "<img src='/fotos/hof.jpg' alt='Unser Hof'>")
    found = {i["url"].rsplit("/", 1)[-1]: i for i in personimages.person_images(_page(html), pfx.NAME)}
    assert found["a.jpg"]["kind"] == "beim_namen" and "Hanna Wendelmoor" in found["a.jpg"]["context"]
    assert found["c.jpg"]["kind"] == "namensbezug"
    assert found["hanna-wendelmoor-2024.jpg"]["kind"] == "dateiname"
    assert "b.jpg" not in found and "wendelmoor-logo.jpg" not in found and "hof.jpg" not in found


def test_name_above_the_picture_counts_only_without_another_name_after_it():
    # Layout „Name, dann Bild“ – das Bild gehört zur Person davor
    single = "<p>Ihre Ansprechpartnerin</p><h3>Hanna Wendelmoor</h3><img src='/a.jpg'><p>Telefon 04621 1234</p>"
    assert [i["kind"] for i in personimages.person_images(_page(single), pfx.NAME)] == ["beim_namen"]
    # Raster „Bild, Name“: Das Bild nach Hannas Karte gehört zu Jens, obwohl Hannas Name davor steht
    grid = "<img src='/a.jpg'><h3>Hanna Wendelmoor</h3><img src='/b.jpg'><h3>Jens Wendelmoor</h3>"
    assert [i["url"][-5:] for i in personimages.person_images(_page(grid), pfx.NAME)] == ["a.jpg"]


def test_preview_image_only_when_the_title_names_the_person():
    head = "<meta property='og:image' content='/vorschau.jpg'>"
    about = f"<html><head><title>Hanna Wendelmoor im Porträt</title>{head}</head><body><p>Text</p></body></html>"
    other = f"<html><head><title>Erntefest 2026</title>{head}</head><body><p>Hanna Wendelmoor war dabei.</p></body></html>"
    assert [i["kind"] for i in personimages.person_images(_page(about, "https://zeitung.example/a"), pfx.NAME)] == \
        ["seitenbild"]
    assert personimages.person_images(_page(other, "https://zeitung.example/b"), pfx.NAME) == []


def test_reverse_detection_keeps_only_the_same_photo():
    result = personimages.parse_detection({"responses": [{"webDetection": pfx.PERSON_DETECTION}]},
                                          {"wendelmoor-landtechnik.example"})
    hosts = {p["host"]: p for p in result["pages"]}
    assert set(hosts) == {"agrar-netzwerk-nord.example", "frisuren-inspiration.example", "shz.de",
                          "wendelmoor-landtechnik.example"}
    assert hosts["frisuren-inspiration.example"]["match"] == "Ausschnitt" and hosts["shz.de"]["match"] == "voll"
    assert hosts["agrar-netzwerk-nord.example"]["title"] == "Hanna Wendelmoor – Agrarnetzwerk Nord"  # ohne HTML
    assert hosts["wendelmoor-landtechnik.example"]["kind"] == "own"
    assert result["social"] == 1 and result["ignored_similar"] == 2
    flat = json.dumps(result)
    assert "linkedin" not in flat and "fremde-person" not in flat and "Wendelmoor-Schulz" not in flat
    assert "nur-aehnlich" not in flat  # Seite ohne Bildübereinstimmung


def test_stock_photo_of_a_person_is_a_finding():
    data = {"responses": [{"webDetection": {"pagesWithMatchingImages": [
        {"url": "https://www.shutterstock.com/de/image-photo/business-woman-123", "pageTitle": "Business woman",
         "fullMatchingImages": [{"url": "https://www.shutterstock.com/image.jpg"}]}]}}]}
    hits = personimages.parse_detection(data, set())["pages"]
    assert hits[0]["kind"] == "stock"
    report = Report("personcheck", pfx.NAME)
    person = {"n": 1, "name": pfx.NAME, "images": [{"id": "B1", "kind": "beim_namen", "kind_label": "Steht beim Namen",
                                                    "host": "firma.example", "source": 3}],
              "image_trail": [{**hits[0], "image": "B1", "named": False, "opened": False, "anchors": []}],
              "findings": [], "facts": []}
    personimages.evaluate(report, person, False)
    assert person["findings"][0]["title"] == "Foto zur Person stammt von einer Bildagentur"
    assert person["findings"][0]["severity"] == "mittel" and "shutterstock.com" in person["findings"][0]["detail"]


def test_wikimedia_commons_url():
    assert personimages.commons_url("Hanna Wendelmoor 2019.jpg") == \
        "https://commons.wikimedia.org/wiki/Special:FilePath/Hanna_Wendelmoor_2019.jpg?width=800"


# --- Ablauf in der Personenprüfung --------------------------------------------------------------------------------
def test_deep_check_attaches_photos_and_follows_the_reverse_search(registered):
    assert registered.put("/api/settings", json={"google_vision_api_key": web.GOOGLE_KEY}).status_code == 200
    pfx.VISION_PROBES.clear()
    case = check(registered, location=DORF)
    first = cand(case)
    images = {i["id"]: i for i in first["images"]}
    kinds = {i["kind"] for i in first["images"]}
    assert {"namensbezug", "arbeitsort", "beim_namen"} <= kinds
    # Teamfoto, Pressefoto (Bildunterschrift nennt den Namen) und Teamkarte auf der gefundenen Seite
    team = next(i for i in first["images"] if i["url"] == pfx.TEAM_PHOTO)
    assert team["confidence"] == "selbst" and team["kind"] == "namensbezug"
    press = next(i for i in first["images"] if i["host"] == "shz.de")
    assert press["kind"] == "namensbezug" and press["confidence"] == "presse"
    card = next(i for i in first["images"] if i["host"] == "agrar-netzwerk-nord.example")
    assert card["kind"] == "beim_namen" and card["confidence"] == "hinweis" and card["url"].endswith("p-0193.jpg")
    assert not any(i["url"].endswith(("p-0194.jpg", "p-0201.jpg")) for i in first["images"])  # Gesa, Jens
    assert first["portrait"] == team["id"] and images[first["portrait"]]["thumb"].startswith("data:image/jpeg")
    assert all("_probe" not in i for i in first["images"])
    # Rückwärtssuche: neue Seite mit vollem Namen wird Erwähnung und Spur, Wohnort und Firma stützen die Zuordnung
    info = first["image_search"]
    assert info["reverse"] and info["named"] == 1 and info["social"] == 1 and info["ignored_similar"] == 2
    trail = {t["host"]: t for t in first["image_trail"]}
    assert trail["agrar-netzwerk-nord.example"]["named"]
    assert set(trail["agrar-netzwerk-nord.example"]["anchors"]) == {"Dörpstedt", "Wendelmoor Landtechnik GmbH"}
    assert trail["frisuren-inspiration.example"]["opened"] and not trail["frisuren-inspiration.example"]["named"]
    mention = next(m for m in first["mentions"] if m["host"] == "agrar-netzwerk-nord.example")
    assert mention["confidence"] == "hinweis" and "Hanna Wendelmoor" in mention["snippet"]
    assert mention["via"].startswith("Rückwärtssuche")
    # Schon bekannte Fundstellen werden nicht doppelt geöffnet, sondern bestätigt
    article = next(a for a in first["press"] if "innovationspreis" in a["url"])
    assert article.get("photo") == team["id"]
    section = case["result"]["sections"]["person"]
    assert any(lead["kind"] == "domain" and lead["target"] == "agrar-netzwerk-nord.example" for lead in section["leads"])
    titles = [f["title"] for f in case["result"]["findings"]]
    assert "Rückwärtssuche fand 1 weitere Seite(n) über die Person" in titles
    assert "Dasselbe Foto auf 1 Seite(n) ohne Namensnennung" in titles
    # Nie abgerufen: soziale Netzwerke, „ähnliche“ Bilder; der Schlüssel taucht nirgends auf
    requests = registered.get(f"/api/osint/cases/{case['id']}/requests").json()
    urls = " ".join(r["url"] for r in requests)
    assert "linkedin" not in urls and "fremde-person" not in urls and "nur-aehnlich" not in urls
    assert any(r["source"] == "reverse_image" for r in requests)
    flat = json.dumps(case["result"])
    assert web.GOOGLE_KEY not in flat and "linkedin.com/in" not in flat and "Wendelmoor-Schulz" not in flat
    # Gesucht wurden nur Personenbilder – nicht die Werkstatt
    assert pfx.PORTRAIT_SIZE in pfx.VISION_PROBES and team["reverse"]["pages"]
    assert not any("reverse" in i for i in first["images"] if i["kind"] == "arbeitsort")
    # Ohne Ort: die Münchner Namensvetterin bekommt keine Bilder der Dorf-Person
    assert not any(i["url"] == pfx.TEAM_PHOTO for i in cand(case, 2)["images"])


def test_without_key_photos_are_still_attached(registered):
    assert registered.put("/api/settings", json={"google_vision_api_key": ""}).status_code == 200
    first = cand(check(registered, location=DORF))
    assert any(i["kind"] == "namensbezug" for i in first["images"]) and first["portrait"]
    assert first["image_search"]["reverse"] is False and first["image_trail"] == []


def test_markdown_and_pdf_show_the_photos(registered):
    assert registered.put("/api/settings", json={"google_vision_api_key": web.GOOGLE_KEY}).status_code == 200
    case = check(registered, location=DORF)
    markdown = service.report_markdown(case)
    assert "### Bilder der Person" in markdown and "agrar-netzwerk-nord.example" in markdown
    assert "Rückwärtssuche:" in markdown and "nicht geöffnet" in markdown and "Porträt der Akte" in markdown
    pdf = registered.post(f"/api/osint/cases/{case['id']}/report")
    assert pdf.status_code == 200
    data = registered.get(pdf.json()["url"]).content
    maps._TILE_CACHE.clear()  # Kartenkacheln nicht in andere Tests mitnehmen (test_places_and_maps zählt Abrufe)
    assert data[:5] == b"%PDF-" and len(data) > 20_000


def test_chat_and_telegram_tool_reports_photos_and_reverse_search(registered):
    import asyncio

    from aegis.agent import tools
    from aegis.agent.tools import ToolContext
    from aegis.db import now

    assert registered.put("/api/settings", json={"google_vision_api_key": web.GOOGLE_KEY}).status_code == 200
    core = registered.app.state.core
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    core.db.x("INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
              ("konv-bilder", user["id"], "Test", now(), now()))
    ctx = ToolContext(core=core, user=user, conversation_id="konv-bilder")
    out = asyncio.run(tools.osint_person(ctx, pfx.NAME, "Pachtvertrag Hofstelle", ort="Dörpstedt",
                                         berechtigtes_interesse=True))
    first = out["kandidaten"][0]
    assert first["bilder"][0]["bezug"] == "Bildunterschrift nennt den Namen" and isinstance(first["bilder"][0]["quelle"], int)
    found = first["rueckwaertssuche"]["mit_vollem_namen"]
    assert found[0]["seite"] == "agrar-netzwerk-nord.example" and "Dörpstedt" in found[0]["nennt_auch"]
    assert "kein Gesichtsabgleich" in first["rueckwaertssuche"]["hinweis"]
    assert any("agrar-netzwerk-nord.example" in s for s in out["spuren"])
