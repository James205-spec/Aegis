"""OSINT – Standortbilder: Straßenfotos (Mapillary, Panoramax), amtliches Luftbild der Länder und KI-Abgleich mit den
Firmenangaben. Alle Quellen sind nachgestellt (tests/osint_sitefixtures.py)."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import io
import json

import httpx
import numpy as np
from pypdf import PdfReader

from aegis.osint import pdf as osint_pdf
from aegis.osint import service, siteview
from aegis.osint.net import OsintHttp

from . import osint_fixtures as fx
from . import osint_sitefixtures as site_fx
from .test_osint import osint, registered, run, titles  # noqa: F401 – Fixtures

TODAY = dt.date(2026, 11, 12)


def finding(case: dict, title: str) -> dict:
    return next(f for f in case["result"]["findings"] if f["title"].startswith(title))


def vision_on(client) -> None:
    assert client.put("/api/settings", json={
        "custom_base_url": fx.LLM_BASE, "custom_label": "Testmodell", "osint_vision_model": "custom:pixel-test",
        "mapillary_access_token": site_fx.MAPILLARY_TOKEN}).status_code == 200


def decode(uri: str):
    from PIL import Image

    assert uri.startswith("data:image/jpeg;base64,")
    return Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))


# --- Bausteine -----------------------------------------------------------------------------------------
def test_state_from_nominatim_label():
    assert siteview.state_of("Hafenstraße 1, Altona, Hamburg, 20457, Deutschland") == "Hamburg"
    assert siteview.state_of("Werftweg 12, Kiel, Schleswig-Holstein, 24103, Deutschland") == "Schleswig-Holstein"
    assert siteview.state_of("Marienplatz 1, München, Freistaat Bayern, 80331, Deutschland") == "Bayern"
    assert siteview.state_of("Rue de Rivoli 1, Paris, Île-de-France, 75001, France") == ""
    assert siteview.state_of("Gartenweg 3, 10117 Berlin, Deutschland") == "Berlin"  # Stadtstaat in der PLZ-Zeile
    assert siteview.state_of("Werftweg 12, 24103 Kiel, Deutschland") == ""  # dann lieber kein Luftbild als ein falsches


def test_layer_choice_skips_infrared_and_metadata_and_prefers_newest():
    layer = siteview.pick_layer(site_fx.CAPABILITIES.encode())
    assert layer == {"layer": "dop20_rgb", "title": "DOP20 farbig 2024", "version": "1.3.0", "crs": "EPSG:4326"}
    only_utm = site_fx.CAPABILITIES.replace("<CRS>EPSG:4326</CRS><CRS>EPSG:3857</CRS>", "")
    assert siteview.pick_layer(only_utm.encode()) is None  # ohne nutzbare Projektion lieber kein Bild
    assert siteview.pick_layer(b"<html>Wartung</html>") is None
    assert siteview.pick_layer(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>') is None


def test_getmap_axis_order_per_version():
    base = {"layer": "dop", "title": "", "crs": "EPSG:4326"}
    new = siteview.getmap_params({**base, "version": "1.3.0"}, 53.5, 10.0)
    south, west, north, east = (float(v) for v in new["BBOX"].split(","))
    assert new["CRS"] == "EPSG:4326" and south < 53.5 < north and west < 10.0 < east
    old = siteview.getmap_params({**base, "version": "1.1.1"}, 53.5, 10.0)
    west, south, east, north = (float(v) for v in old["BBOX"].split(","))
    assert old["SRS"] == "EPSG:4326" and south < 53.5 < north and west < 10.0 < east
    merc = siteview.getmap_params({**base, "version": "1.3.0", "crs": "EPSG:3857"}, 53.5, 10.0)
    x1, y1, x2, y2 = (float(v) for v in merc["BBOX"].split(","))
    assert 1_100_000 < x1 < x2 < 1_120_000 and 7_060_000 < y1 < y2 < 7_090_000
    # Ausschnitt rund 220 m – genug für Gebäude und Hof, zu wenig für eine Umgebungsüberwachung
    assert abs((north - south) * 110_574 - 2 * siteview.ORTHO_HALF) < 1


def test_custom_services_setting():
    parsed = siteview.parse_services("# Kommentar\nBaden-Württemberg: https://luftbild.example/wms | bw_dop | CC BY 4.0 | "
                                     "© LGL BW\nHamburg: http://unsicher.example/wms\nAtlantis: https://x.example\n"
                                     "Bremen: https://geo.example/dop")
    assert parsed == {"Baden-Württemberg": ("https://luftbild.example/wms", "bw_dop", "CC BY 4.0", "© LGL BW"),
                      "Bremen": ("https://geo.example/dop", "", "laut Dienstbeschreibung", "Bremen")}


def test_photo_choice_near_facing_recent_and_not_twice_from_one_spot():
    def shot(dx, dy, angle, day, pano=False):
        lat, lon = site_fx._offset(53.5, 10.0, dx, dy)
        return {"provider": "Mapillary", "source": "mapillary", "id": f"{dx}/{dy}", "lat": lat, "lon": lon,
                "angle": angle, "pano": pano, "captured": day, "author": "", "license": "", "image_url": "", "url": ""}

    photos = [shot(0, -30, 0, "2025-06-01"), shot(1, -31, 4, "2025-06-01"), shot(0, -30, 180, "2025-06-02"),
              shot(40, 0, 270, "2016-03-01"), shot(500, 0, 270, "2025-01-01"), shot(-20, 20, None, "2024-01-01", True)]
    picked = siteview.choose(photos, 53.5, 10.0, today=TODAY)
    assert [p["id"] for p in picked][0] == "0/-30" and picked[0]["facing"] and picked[0]["toward"] == "Norden"
    assert "1/-31" not in [p["id"] for p in picked] and "500/0" not in [p["id"] for p in picked]
    assert len(picked) == 3 and picked[-1]["age"] > 10  # das alte Foto zuletzt


def test_company_sign_must_be_read_verbatim():
    good = siteview.parse_assessment({"gebaeude": "lager", "passt": "passt", "schilder": ["POLARSTERN LOGISTIK"]},
                                     "Polarstern Logistik GmbH")
    assert good["company_sign"] == "POLARSTERN LOGISTIK" and good["building_label"] == "Lager/Logistik"
    other = siteview.parse_assessment({"gebaeude": "Schloss", "passt": "ja klar", "schilder": ["Bäckerei Krume"]},
                                      "Polarstern Logistik GmbH")
    assert other["company_sign"] == "" and other["building"] == "sonstiges" and other["fits"] == "unklar"


def test_overlay_marks_building_and_strips_metadata():
    raw = site_fx.aerial(53.5448, 9.9662)
    scene = {"buildings": [{"p": [[-31, -17], [31, -17], [31, 17], [-31, 17]], "h": 9, "k": "warehouse", "hq": True}]}
    drawn = siteview.draw_overlay(raw, scene)
    from PIL import Image

    image = Image.open(io.BytesIO(drawn))
    w, _ = image.size
    left_edge = image.getpixel((round((-31 + 110) / 220 * w), w // 2))
    assert left_edge[0] > 200 and left_edge[1] < 120  # rote Umrandung des Firmengebäudes
    assert not image.info.get("exif")


def test_custom_wms_override_uses_given_layer():
    async def go():
        async with OsintHttp(fx.transport()) as http:
            scene = {"lat": 53.5448, "lon": 9.9662, "buildings": []}
            return await siteview.orthophoto(http, scene, "Baden-Württemberg", {
                "Baden-Württemberg": ("https://geodienste.hamburg.de/eigener", "dop20_rgb", "CC BY 4.0", "© Test")}), http

    result, http = asyncio.run(go())
    assert result["layer"] == "dop20_rgb" and result["credit"] == "© Test" and result["license"] == "CC BY 4.0"
    assert any("REQUEST=GetMap" in r["url"] and "LAYERS=dop20_rgb" in r["url"] for r in http.log())
    assert decode(result["image"]).size == (768, 768)


def test_no_service_for_state_without_free_imagery():
    async def go():
        async with OsintHttp(fx.transport()) as http:
            return await siteview.orthophoto(http, {"lat": 48.78, "lon": 9.18, "buildings": []}, "Baden-Württemberg", {})

    assert asyncio.run(go()) is None


# --- Ganze Firmenprüfung ---------------------------------------------------------------------------------
def test_logistics_company_with_warehouse_photos_and_aerial(registered):
    vision_on(registered)
    site_fx.CALLS.clear()
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    view = case["result"]["sections"]["siteview"]
    assert view["state"] == "Hamburg" and view["ortho"]["layer"] == "dop20_rgb"
    assert view["ortho"]["license"].startswith("Datenlizenz Deutschland") and view["ortho"]["credit"].endswith("LGV")
    assert decode(view["ortho"]["image"]).size == (768, 768)
    photos = view["photos"]
    assert view["photos_found"] == 6 and len(photos) == 4  # ein Doppel und ein zu weit entferntes Foto fallen weg
    assert photos[0]["facing"] and photos[0]["captured"] == "2024-07-01" and photos[0]["distance"] <= 45
    assert all(p["provider"] == "Mapillary" and p["license"] == "CC BY-SA 4.0" and p["author"] == "hafenfoto"
               for p in photos)
    assert all("image_url" not in p and "_probe" not in p and p["url"].startswith("https://www.mapillary.com/app/")
               for p in photos)
    assert not decode(photos[0]["thumb"]).info.get("exif")
    check = view["assessment"]
    assert check["building"] == "lager" and check["fits"] == "passt" and check["company_sign"] == "POLARSTERN LOGISTIK"
    assert finding(case, "Firmenschild am Standort zu sehen")["severity"] == "ok"
    assert finding(case, "Standortbilder passen zur angegebenen Tätigkeit")["severity"] == "ok"
    labels = {f["label"]: f["value"] for f in case["result"]["facts"]}
    assert labels["Straßenfotos am Sitz"].startswith("4, neuestes vom 01.07.2024")
    # Der Schlüssel geht im Header mit, nie in der Adresse oder im Protokoll
    assert not any("testtoken" in call for call in site_fx.CALLS)
    assert "testtoken" not in json.dumps(case["result"])
    # Das Bildmodell bekommt Luftbild und Straßenfotos – und die Regel, keine Personen zu beschreiben
    calls = [c for c in fx.LLM_CALLS if "Bilder eines Firmenstandorts" in str(c["messages"][0]["content"])]
    assert calls and calls[-1]["model"] == "pixel-test"
    parts = calls[-1]["messages"][-1]["content"]
    assert sum(1 for p in parts if p.get("type") == "image_url") == 4  # Luftbild + drei Straßenfotos
    assert "Identifiziere keine Personen" in calls[-1]["messages"][0]["content"]
    assert "Bild 1: Luftbild" in parts[0]["text"] and "Lagerhalle" in parts[0]["text"]
    progress = [s["id"] for s in service._progress(registered.app.state.core).get(case["id"], {}).get("steps", [])]
    assert not progress or "siteview" in progress


def test_shell_company_in_residential_house(registered):
    vision_on(registered)
    case = run(registered, "company", "Aurum Rohstoffhandel GmbH", "lieferantenpruefung")
    view = case["result"]["sections"]["siteview"]
    assert view["ortho"]["state"] == "Berlin" and view["ortho"]["credit"] == "© Geoportal Berlin"
    assert [p["provider"] for p in view["photos"]] == ["Panoramax"]
    assert view["photos"][0]["url"].startswith("https://api.panoramax.xyz/#focus=pic&pic=")
    hit = finding(case, "Standortbilder passen nicht zur angegebenen Tätigkeit")
    assert hit["severity"] == "mittel" and "Einfamilienhaus" in hit["detail"] and "2023" in hit["detail"]
    assert view["assessment"]["company_sign"] == ""  # „Büroservice Kranich“ ist nicht die Firma
    assert "Firmenschild am Standort zu sehen" not in titles(case)


def test_without_key_and_vision_only_open_sources(registered):
    site_fx.CALLS.clear()
    fx.LLM_CALLS.clear()
    case = run(registered, "company", "Nordlicht GmbH", "lieferantenpruefung")
    view = case["result"]["sections"]["siteview"]
    assert not any("graph.mapillary.com" in c for c in site_fx.CALLS)  # ohne Schlüssel keine Mapillary-Anfrage
    assert [p["provider"] for p in view["photos"]] == ["Panoramax"]
    assert view["ortho"]["state"] == "Schleswig-Holstein" and view["assessment"] is None
    assert not [c for c in fx.LLM_CALLS if "Bilder eines Firmenstandorts" in str(c["messages"][0]["content"])]


def test_sources_can_be_switched_off(registered):
    vision_on(registered)
    assert registered.put("/api/osint/sources", json={"disabled": ["mapillary", "panoramax", "orthophoto"]}
                          ).status_code == 200
    site_fx.CALLS.clear()
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    assert "siteview" not in case["result"]["sections"] and not site_fx.CALLS
    assert registered.put("/api/osint/sources", json={"disabled": ["orthophoto"]}).status_code == 200
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    view = case["result"]["sections"]["siteview"]
    assert view["ortho"] is None and len(view["photos"]) == 4
    listed = registered.get("/api/osint/sources").json()
    sources = {s["id"]: s for s in (listed["sources"] if isinstance(listed, dict) else listed)}
    assert sources["mapillary"]["needs_key"] and sources["orthophoto"]["group"] == "Unternehmen"


def test_report_pdf_and_markdown_show_site_images(registered):
    vision_on(registered)
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    pdf = osint_pdf.case_pdf(case, service.legal_note(case))
    text = " ".join(" ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages).split())
    assert "Firmensitz in 3D" in text and "amtlichen Luftbild" in text and "Lager/Logistik" in text
    assert "ABGLEICH OPENSTREETMAP" in text and "Grundriss" in text and "Foto 1" in text
    assert "keine Live- oder Verkehrskameras" in text and "Standorte der Straßenfotos" in text
    markdown = service.report_markdown(case)
    assert "## Standortbilder" in markdown and "Luftbild: Hamburg" in markdown and "Firmenschild" in markdown


def test_chat_tool_reports_site_images_in_the_3d_model(registered):
    from aegis.agent import tools

    vision_on(registered)
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    core = registered.app.state.core
    user = core.db.one("SELECT * FROM users WHERE role = 'admin' LIMIT 1")
    ctx = tools.ToolContext(core=core, user=user)
    out = tools._osint_output(ctx, case)
    view = out["standortbilder"]
    assert view["gebaeude_laut_bildern"] == "Lager/Logistik" and view["firmenschild"] == "POLARSTERN LOGISTIK"
    assert len(view["strassenfotos"]) == 4 and "Live-Kameras" in view["hinweis"]
    assert view["nutzung_karte_vs_bilder"] == "stimmt überein" and view["grundriss_karte_vs_luftbild"]
    assert "Kamerapunkte" in view["bild"]
    # Kein flaches Luftbild mehr – das 3D-Modell zeigt die Gebäude auf dem Luftbild
    names = [f["name"] for f in ctx.files]
    assert any(n.startswith("Standortmodell") for n in names) and not any(n.startswith("Luftbild") for n in names)


def test_unreachable_wms_only_drops_the_aerial(registered, monkeypatch):
    vision_on(registered)
    original = site_fx.wms

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="Wartung")

    monkeypatch.setattr(site_fx, "wms", broken)
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    view = case["result"]["sections"]["siteview"]
    assert view["ortho"] is None and "503" in view["ortho_note"] and len(view["photos"]) == 4
    assert any(e["source"] == "orthophoto" for e in case["result"]["errors"])
    monkeypatch.setattr(site_fx, "wms", original)


def test_aerial_becomes_ground_of_3d_model_with_photo_pins(registered):
    vision_on(registered)
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    sections = case["result"]["sections"]
    site, view = sections["site"], sections["siteview"]
    ground = site["ground"]
    assert ground["half"] == site["radius"] and ground["state"] == "Hamburg" and ground["credit"].endswith("LGV")
    assert decode(ground["image"]).size == (1024, 1024)
    assert "ground" not in view["ortho"] and "ground_half" not in view["ortho"]
    pins = site["pins"]
    assert [p["n"] for p in pins] == [1, 2, 3, 4] == [p["n"] for p in view["photos"]]
    assert all(abs(p["x"]) <= 80 and abs(p["y"]) <= 80 for p in pins)
    assert pins[0]["facing"] and pins[0]["angle"] is not None and pins[0]["provider"] == "Mapillary"
    # Abgleich: Nutzung und Grundriss laut Karte gegen Luftbild und Fotos
    assert view["osm_match"] is True and view["assessment"]["footprint"] == "passt"
    row = next(r for r in sections["consistency"]["rows"] if r["field"] == "Gebäude am Sitz")
    assert row["status"] == "ok" and [v["source"] for v in row["values"]] == [
        "OpenStreetMap", "Luftbild und Straßenfotos (KI)"]
    # Das 3D-Bild im Luftbild-Stil lässt sich abrufen
    reply = registered.get(f"/api/osint/cases/{case['id']}/site.png?style=luftbild")
    assert reply.status_code == 200 and reply.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_footprint_differences_between_map_and_aerial(registered, monkeypatch):
    from . import osint_webfixtures as web_fx

    vision_on(registered)
    case = run(registered, "company", "Aurum Rohstoffhandel GmbH", "lieferantenpruefung")
    hit = finding(case, "Karte und Luftbild weichen ab: Gebäude im Luftbild größer")
    assert hit["severity"] == "info" and "Anbau" in hit["detail"]
    monkeypatch.setitem(web_fx.SITE_ANSWERS, "Polarstern Logistik", {
        **web_fx.SITE_ANSWERS["Polarstern Logistik"], "gebaeude": "unbebaut", "grundriss": "kein_gebaeude",
        "grundriss_hinweis": "An der roten Kontur ist nur eine Brachfläche zu sehen."})
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    assert finding(case, "An der Anschrift steht laut Luftbild kein fertiges Gebäude")["severity"] == "mittel"
    assert "Gebäude laut OpenStreetMap ist im Luftbild nicht zu sehen" not in titles(case)  # kein Doppelbefund
    view = case["result"]["sections"]["siteview"]
    assert view["osm_match"] is False
    row = next(r for r in case["result"]["sections"]["consistency"]["rows"] if r["field"] == "Gebäude am Sitz")
    assert row["status"] == "abweichung" and row["values"][1]["differs"]
    monkeypatch.setitem(web_fx.SITE_ANSWERS, "Polarstern Logistik", {
        **web_fx.SITE_ANSWERS["Polarstern Logistik"], "gebaeude": "buero", "grundriss": "kein_gebaeude",
        "grundriss_hinweis": "Die rote Kontur liegt auf einem Parkplatz; das Bürohaus steht daneben."})
    case = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung")
    hit = finding(case, "Gebäude laut OpenStreetMap ist im Luftbild nicht zu sehen")
    assert hit["severity"] == "mittel" and "Parkplatz" in hit["detail"]


def test_3d_render_drapes_aerial_and_draws_pins():
    from PIL import Image

    from aegis.osint import scene3d

    ground = "data:image/jpeg;base64," + base64.b64encode(site_fx.aerial(53.54, 9.98)).decode()
    scene = {"radius": 210, "address": "Testweg 1", "hq": {"x": 0, "y": 0, "height": 12, "kind_label": "Lagerhalle"},
             "buildings": [{"p": [[-30, -20], [30, -20], [30, 20], [-30, 20]], "h": 12, "k": "warehouse", "hq": True}],
             "areas": [], "roads": [], "ground": {"image": ground, "half": 210, "credit": "© Test", "license": "CC0"},
             "pins": [{"n": 1, "x": 0, "y": -60, "angle": 0, "captured": "2024-07-01", "provider": "Mapillary",
                       "facing": True}]}
    plain = Image.open(io.BytesIO(scene3d.render(scene, 600, 380, style="sensor", scale=1))).convert("RGB")
    draped = Image.open(io.BytesIO(scene3d.render(scene, 600, 380, style="luftbild", scale=1))).convert("RGB")
    assert plain.size == draped.size == (600, 380)
    pixels = [tuple(c) for c in np.asarray(draped).astype(int).reshape(-1, 3).tolist()]
    before = [tuple(c) for c in np.asarray(plain).astype(int).reshape(-1, 3).tolist()]

    def near(color, ref, tol=40):
        return all(abs(a - b) <= tol for a, b in zip(color, ref))

    assert sum(1 for c in pixels if near(c, scene3d.PIN)) > 30  # Kamerapunkt mit Blickkegel
    assert len(set(pixels[::7])) > len(set(before[::7]))  # Luftbild statt Flächenfarbe
    # Ohne Boden fällt der Luftbild-Stil auf eine normale Darstellung zurück
    bare = {k: v for k, v in scene.items() if k not in ("ground", "pins")}
    assert scene3d.render(bare, 300, 200, style="luftbild", scale=1)[:4] == b"\x89PNG"
