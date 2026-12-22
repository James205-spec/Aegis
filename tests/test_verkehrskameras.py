"""Werkzeug „Verkehrskameras“ (2026-12-12): öffentliche Verkehrskameras um eine Adresse (Umkreis erweiterbar) oder in
einer ganzen Stadt bzw. einem Dorf, als 3D-Ansicht mit Karte, jede Kamera mit Livebild zum Öffnen. Alle Quellen sind
nachgestellt (tests/kamera_fixtures.py): Windy, Autobahn GmbH, TfL, Fintraffic, OpenStreetMap, Kartenkacheln."""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

import httpx
from PIL import Image

from aegis.core import DEFAULT_CAMERA_PICKS, OLD_CAMERA_PICKS
from aegis import verkehrskameras as vk
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.osint.sources import SOURCES_BY_ID
from aegis.sync import describe

from . import kamera_fixtures as kfx
from . import osint_fixtures as fx
from .conftest import EMPLOYEE, login_as, make_user
from .test_osint import osint  # noqa: F401 – Fixture

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"
ADDRESS = "Jungfernstieg 1, Hamburg"


def _core(client):
    return client.app.state.core


def _admin(core):
    return dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))


def _search(client, **body) -> dict:
    body.setdefault("auch_webcams", False)  # die meisten Tests prüfen nur Verkehrskameras; Standard ist seit 0.81.0 „alle“
    response = client.post("/api/verkehrskameras", json=body)
    assert response.status_code == 200, response.text
    return response.json()["current"]


def _with_key(client):
    assert client.put("/api/settings", json={"windy_webcams_api_key": kfx.WINDY_KEY}).status_code == 200
    return client


def test_inputs():
    assert vk.radius_m(2) == 2000 and vk.radius_m("0,5") == 500 and vk.radius_m("") == vk.DEFAULT_RADIUS_M
    assert vk.radius_m(0.01) == vk.MIN_RADIUS_M and vk.radius_m(900) == vk.MAX_RADIUS_M
    assert vk.mode_of("Stadt") == "ort" and vk.mode_of("dorf") == "ort" and vk.mode_of("") == "umkreis"
    assert vk.km_text(450) == "450 m" and vk.km_text(2500) == "2,5 km" and vk.km_text(10000) == "10 km"
    for bad in ("", "a", "x" * 161, "robin@example.org", "https://maps.example/x"):
        try:
            vk.clean(bad)
        except vk.KameraError:
            continue
        raise AssertionError(bad)


def test_sources_are_listed_with_hosts():
    for source in ("windy", "autobahn", "tfl", "digitraffic"):
        spec = SOURCES_BY_ID[source]
        assert spec.group == "Verkehrskameras" and spec.hosts
    assert SOURCES_BY_ID["windy"].key_setting == "windy_webcams_api_key"


def test_radius_search_without_windy_key(osint):  # noqa: F811
    result = _search(osint, ort=ADDRESS, radius_km=2)
    states = {s["id"]: s for s in result["sources"]}
    assert states["windy"]["state"] == "ohne_schluessel" and "Schlüssel" in states["windy"]["note"]
    assert states["tfl"]["state"] == "kein_gebiet" and states["digitraffic"]["state"] == "kein_gebiet"
    # Autobahn GmbH: Kameras stehen in der Liste, aber ohne Bild (wie seit 2022) → als Standort, mit Hinweis
    assert states["autobahn"]["state"] == "ok" and states["autobahn"]["count"] == 0
    assert "2022" in states["autobahn"]["note"]
    # OpenStreetMap: nur der Verkehrs-Webcam-Link, nicht die Hafen-Webcam
    titles = [c["title"] for c in result["cameras"]]
    assert titles == ["Verkehrskamera Steintorplatz"]
    assert result["area"]["mode"] == "umkreis" and result["radius_m"] == 2000


def test_radius_search_with_windy(osint):  # noqa: F811
    _with_key(osint)
    result = _search(osint, ort=ADDRESS, radius_km=1)
    cams = result["cameras"]
    assert [c["n"] for c in cams] == list(range(1, len(cams) + 1))
    assert all(c["dist_m"] <= 1000 for c in cams) and cams == sorted(cams, key=lambda c: c["dist_m"])
    assert {c["source"] for c in cams} == {"windy", "osm"}
    assert "Hamburg: Binnenalster" not in [c["title"] for c in cams]  # keine Verkehrskamera
    assert all("image" not in c and "video" not in c for c in cams)  # Bildadressen bleiben auf dem Server
    site = result["site"]
    assert len(site["pins"]) == len(cams) and site["radius"] == 1000 and site["hq"] is None
    assert site["buildings"] == [] or isinstance(site["buildings"], list)
    assert site["ground"]["image"] == f"/api/verkehrskameras/{result['id']}/karte.jpg"
    # Umkreis erweitern: mehr Kameras, gleiche Adresse
    wider = _search(osint, ort=ADDRESS, radius_km=10)
    assert len(wider["cameras"]) > len(cams) and wider["id"] != result["id"]
    assert any(c["title"] == "A7 Elbtunnel Nord (Othmarschen)" for c in wider["cameras"])
    # andere Webcams dazu
    others = _search(osint, ort=ADDRESS, radius_km=1, auch_webcams=True)
    kinds = {c["title"]: c["kind"] for c in others["cameras"]}
    assert kinds["Hamburg: Binnenalster"] == "webcam" and kinds["Hamburg: Lombardsbrücke"] == "verkehr"


def test_whole_city_and_village(osint):  # noqa: F811
    _with_key(osint)
    city = _search(osint, ort="Hamburg", modus="ort")
    area = city["area"]
    assert area["mode"] == "ort" and area["name"] == "Hamburg" and city["radius_m"] > 15000
    s, w, n, e = area["bbox"]
    assert all(s <= c["lat"] <= n and w <= c["lon"] <= e for c in city["cameras"])
    assert len(city["cameras"]) >= 12 and "Hamburg: Flughafen Vorfeld" not in [c["title"] for c in city["cameras"]]
    village = _search(osint, ort="Dörpstedt", modus="ort")
    assert village["cameras"] == [] and village["area"]["name"] == "Dörpstedt"
    assert "Umkreis erweitern" in vk.as_text(village)


def test_london_and_helsinki(osint):  # noqa: F811
    london = _search(osint, ort="London", modus="ort")
    tfl = [c for c in london["cameras"] if c["source"] == "tfl"]
    assert len(tfl) == 4 and all(c["has_image"] and c["has_video"] for c in tfl)
    helsinki = _search(osint, ort="Helsinki", modus="ort")
    fi = [c for c in helsinki["cameras"] if c["source"] == "digitraffic"]
    assert [c["title"] for c in fi] == ["kt51 Helsinki Lauttasaari"]  # Espoo und Kaivoksela liegen außerhalb


def test_open_camera_image_and_video(osint):  # noqa: F811
    _with_key(osint)
    result = _search(osint, ort=ADDRESS, radius_km=1)
    windy = next(c for c in result["cameras"] if c["source"] == "windy")
    image = osint.get(f"/api/verkehrskameras/{result['id']}/kamera/{windy['id']}/bild")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert image.headers["cache-control"] == "no-store"
    assert Image.open(io.BytesIO(image.content)).size == (640, 360)
    osm = next(c for c in result["cameras"] if c["source"] == "osm")
    assert osint.get(f"/api/verkehrskameras/{result['id']}/kamera/{osm['id']}/bild").status_code == 200
    london = _search(osint, ort="London", modus="ort")
    cam = london["cameras"][0]
    video = osint.get(f"/api/verkehrskameras/{london['id']}/kamera/{cam['id']}/video")
    assert video.status_code == 200 and video.headers["content-type"] == "video/mp4"
    # fremde Kamera-ID oder Suche → kein Abruf
    assert osint.get(f"/api/verkehrskameras/{result['id']}/kamera/osm:node/1/bild").status_code == 502
    assert osint.get(f"/api/verkehrskameras/unbekannt/kamera/{cam['id']}/bild").status_code == 502
    ground = osint.get(f"/api/verkehrskameras/{result['id']}/karte.jpg")
    assert ground.status_code == 200 and Image.open(io.BytesIO(ground.content)).size == (vk.GROUND_PX, vk.GROUND_PX)


def test_image_hosts_are_checked():
    assert vk._host_ok("tfl", "https://s3-eu-west-1.amazonaws.com/jamcams.tfl.gov.uk/1.jpg") == (True, False)
    assert vk._host_ok("tfl", "https://s3-eu-west-1.amazonaws.com/anderer-eimer/1.jpg")[0] is False
    assert vk._host_ok("windy", "https://images-webcams.windy.com/1/2.jpg")[0]
    assert not vk._host_ok("windy", "https://windy.com.evil.example/x.jpg")[0]
    assert not vk._host_ok("digitraffic", "https://intern.example/x.jpg")[0]
    assert vk._host_ok("osm", "file:///etc/passwd") == (False, False)


def test_unknown_place_recent_select_remove(osint, monkeypatch):  # noqa: F811
    core = _core(osint)
    unknown = osint.post("/api/verkehrskameras", json={"ort": "Atlantis"})
    assert unknown.status_code == 422 and "nicht finden" in unknown.json()["detail"]
    first = _search(osint, ort=ADDRESS, radius_km=1)
    second = _search(osint, ort="Hamburg", modus="ort")
    again = _search(osint, ort="jungfernstieg 1, hamburg", radius_km=1)
    assert again["id"] == first["id"] and core.db.val("SELECT COUNT(*) FROM traffic_cams") == 2
    data = osint.get("/api/verkehrskameras").json()
    assert data["current"]["id"] == first["id"] and [r["id"] for r in data["recent"]] == [first["id"], second["id"]]
    assert osint.put(f"/api/verkehrskameras/{second['id']}").json()["current"]["id"] == second["id"]
    left = osint.delete(f"/api/verkehrskameras/{second['id']}").json()
    assert left["current"]["id"] == first["id"]
    assert osint.get(f"/api/verkehrskameras/{second['id']}").status_code == 404
    monkeypatch.setattr(vk, "KEEP", 1)
    _search(osint, ort="London", modus="ort")
    assert core.db.val("SELECT COUNT(*) FROM traffic_cams") == 1
    assert "traffic_cams" in describe(core.db, "main")  # gleicht sich auf alle Geräte ab


def test_private_and_needs_osint_role(osint):  # noqa: F811
    core = _core(osint)
    mine = _search(osint, ort=ADDRESS, radius_km=1)
    make_user(osint, EMPLOYEE)
    other = login_as(osint.app, EMPLOYEE)
    assert other.post("/api/verkehrskameras", json={"ort": ADDRESS}).status_code == 422
    assert other.get(f"/api/verkehrskameras/{mine['id']}").status_code == 404
    assert other.get(f"/api/verkehrskameras/{mine['id']}/karte.jpg").status_code == 404
    core.set("osint_roles", "admin,mitarbeiter")
    assert other.get("/api/verkehrskameras").json()["recent"] == []
    core.set("osint_disabled_sources", '["osm"]')
    off = osint.post("/api/verkehrskameras", json={"ort": ADDRESS})
    assert off.status_code == 422 and "abgeschaltet" in off.json()["detail"]


def test_source_failure_does_not_stop_search(osint, monkeypatch):  # noqa: F811
    _with_key(osint)

    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.windy.com":
            return httpx.Response(503)
        return fx.handler(request)

    _core(osint).http_transport = httpx.MockTransport(broken)
    result = _search(osint, ort=ADDRESS, radius_km=2)
    windy = next(s for s in result["sources"] if s["id"] == "windy")
    assert windy["state"] == "fehler" and "503" in windy["error"]
    assert [c["title"] for c in result["cameras"]] == ["Verkehrskamera Steintorplatz"]
    assert "Windy Webcams: nicht erreichbar" in vk.as_text(result)


def test_chat_tool_lists_cameras_and_attaches_images(osint):  # noqa: F811
    _with_key(osint)
    core = _core(osint)
    ctx = ToolContext(core=core, user=_admin(core), conversation_id="")
    out = asyncio.run(TOOLS_BY_NAME["verkehrskameras"].handler(ctx, ort=ADDRESS, umkreis_km=1))
    assert out["ok"] and out["anzahl"] >= 4 and out["bilder_angehaengt"] == 3, out
    assert "öffentliche Kameras im Umkreis von 1 km um Jungfernstieg 1, Hamburg" in out["kameras"]
    assert "#/verkehrskameras?suche=" in out["link"]
    assert len(ctx.files) == 3 and all(f["mime"] == "image/jpeg" for f in ctx.files)
    city = asyncio.run(TOOLS_BY_NAME["verkehrskameras"].handler(ctx, ort="Hamburg", modus="ort", bilder=0))
    assert "im ganzen Ort Hamburg" in city["kameras"] and city["bilder_angehaengt"] == 0
    missing = asyncio.run(TOOLS_BY_NAME["verkehrskameras"].handler(ctx, ort=""))
    assert "fehler" in missing


from .test_team import tg  # noqa: E402,F401 – Fixture
from .test_telegram import update  # noqa: E402


def test_telegram_cameras(tg, monkeypatch):  # noqa: F811
    core, fake = tg
    fx.patch(monkeypatch)
    core.set("windy_webcams_api_key", kfx.WINDY_KEY)
    photos: list[str] = []

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.telegram.org":
            if request.url.path.endswith("/sendPhoto"):
                photos.append(request.content.split(b'filename="')[1].split(b'"')[0].decode())
            return fake(request)
        return fx.handler(request)

    core.http_transport = httpx.MockTransport(route)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/startseite kameras"))
        await core.telegram.handle_update(update(f"/startseite kameras {ADDRESS} 1 km"))
        await core.telegram.handle_update(update("/startseite kameras ganz Hamburg"))
        await core.telegram.handle_update(update("/startseite kameras Atlantis"))

    asyncio.run(scenario())
    texts = [m["text"] for m in fake.sent]
    assert any("Wo? Beispiele" in t for t in texts)
    assert any(t.startswith("Ægis: ") and "Umkreis von 1 km um Jungfernstieg 1, Hamburg" in t for t in texts)
    assert any("im ganzen Ort Hamburg" in t and "#/verkehrskameras?suche=" in t for t in texts)
    assert any("nicht finden" in t for t in texts)
    assert photos[:3] == ["Kamera 1.jpg", "Kamera 2.jpg", "Kamera 3.jpg"] and len(photos) == 6


def test_frontend_page_follows_ui_rules():
    js = (WEB / "js" / "views" / "verkehrskameras.js").read_text()
    assert "page-head" in js and "h('h1'" in js and "class: 'back'" in js and "clear(main" in js
    assert "siteViewer(" in js and "modal(" in js and "actionSheet(" in js and "onLongPress(" in js
    assert "alert(" not in js and "confirm(" not in js and "prompt(" not in js
    app = (WEB / "js" / "app.js").read_text()
    assert "renderVerkehrskameras" in app and "'verkehrskameras'" in app
    widgets = (WEB / "js" / "widgets.js").read_text()
    assert "#/verkehrskameras" in widgets  # erreichbar aus „Adresse in 3D“ auf der Startseite


# --- 0.80.0: mehr Anbieter und mehr Wege, die Kameras anzuzeigen --------------------------------------------------
NEW_SOURCES = ("hamburg_cams", "trafikverket", "lta", "hk_td", "caltrans", "nyc_dot", "tfnsw")


def _keys(client):
    assert client.put("/api/settings", json={"trafikverket_api_key": kfx.TRAFIKVERKET_KEY,
                                             "tfnsw_api_key": kfx.TFNSW_KEY}).status_code == 200
    return client


def test_new_sources_are_registered():
    for source in NEW_SOURCES:
        spec = SOURCES_BY_ID[source]
        assert spec.group == "Verkehrskameras" and spec.hosts and source in vk.FETCHERS and source in vk.REGIONS
        assert source in vk.SOURCE_NAMES
    assert SOURCES_BY_ID["trafikverket"].key_setting == "trafikverket_api_key"
    assert SOURCES_BY_ID["tfnsw"].key_setting == "tfnsw_api_key"
    from aegis.apikeys import REGISTRY
    assert {"trafikverket_api_key", "tfnsw_api_key"} <= set(REGISTRY)


def test_utm32_conversion():
    lat, lon = vk.utm32_to_wgs84(561196.932, 5938913.932)  # A7 AS Stellingen laut Hamburger WFS
    assert abs(lat - 53.5955) < 0.0005 and abs(lon - 9.9247) < 0.0005
    assert vk.utm32_to_wgs84(500000, 5_000_000)[1] == 9.0


def test_world_cities_with_official_sources(osint):  # noqa: F811
    _keys(osint)
    expected = {"Stockholm": ("trafikverket", 3), "Singapur": ("lta", 3), "Hongkong": ("hk_td", 2),
                "Los Angeles": ("caltrans", 3), "New York": ("nyc_dot", 2), "Sydney": ("tfnsw", 2)}
    for city, (source, count) in expected.items():
        result = _search(osint, ort=city, modus="ort")
        cams = [c for c in result["cameras"] if c["source"] == source]
        assert len(cams) == count, (city, [c["title"] for c in result["cameras"]])
        assert all(c["has_image"] for c in cams)
        states = {s["id"]: s for s in result["sources"]}
        assert states[source]["state"] == "ok" and states[source]["count"] == count
        # Quellen anderer Länder werden gar nicht erst gefragt
        assert all(states[s]["state"] == "kein_gebiet" for s in NEW_SOURCES if s != source)
        image = osint.get(f"/api/verkehrskameras/{result['id']}/kamera/{cams[0]['id']}/bild")
        assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg", (city, image.text)
    # New York: die Kamera außer Betrieb fehlt; Göteborg liegt außerhalb von Stockholm
    ny = _search(osint, ort="New York", modus="ort")
    assert "BQE @ Atlantic Ave" not in [c["title"] for c in ny["cameras"]]
    la = _search(osint, ort="Los Angeles", modus="ort")
    assert "I-10 : Eastbound at La Brea Ave" in [c["title"] for c in la["cameras"]]  # Bezirk 4 (503) stört nicht


def test_keys_needed_only_where_the_source_has_cameras(osint):  # noqa: F811
    stockholm = _search(osint, ort="Stockholm", modus="ort")
    state = next(s for s in stockholm["sources"] if s["id"] == "trafikverket")
    assert state["state"] == "ohne_schluessel" and "Trafikverket (Schweden)" in state["note"]
    hamburg = _search(osint, ort=ADDRESS, radius_km=2)
    tv = next(s for s in hamburg["sources"] if s["id"] == "trafikverket")
    assert tv["state"] == "kein_gebiet" and tv["note"] == "Nur Schweden."
    assert "Trafikverket" not in vk.as_text(hamburg)  # kein Hinweis auf Schlüssel, die hier nichts bringen


def test_hamburg_locations_without_images(osint):  # noqa: F811
    result = _search(osint, ort="Hafenstraße 1, Hamburg", radius_km=2)
    hh = [c for c in result["cameras"] if c["source"] == "hamburg_cams"]
    assert [c["title"] for c in hh] == ["Große Elbstraße / Fischmarkt"]
    assert hh[0]["kind"] == "standort" and hh[0]["has_image"] is False
    state = next(s for s in result["sources"] if s["id"] == "hamburg_cams")
    assert "nur die Standorte" in state["note"]
    image = osint.get(f"/api/verkehrskameras/{result['id']}/kamera/{hh[0]['id']}/bild")
    assert image.status_code == 502 and "nur den Standort" in image.json()["detail"]
    city = _search(osint, ort="Hamburg", modus="ort")
    titles = {c["title"] for c in city["cameras"] if c["source"] == "hamburg_cams"}
    assert titles == {"A7 AS Stellingen", "Altenwerder Damm / Köhlbrandbrücke", "Große Elbstraße / Fischmarkt"}
    long_note = next(c for c in city["cameras"] if c["title"].startswith("Altenwerder"))
    assert long_note["subtitle"] == "Verkehrsleitzentrale Hamburg"


def test_lta_image_address_is_fetched_fresh(osint, monkeypatch):  # noqa: F811
    result = _search(osint, ort="Singapur", modus="ort")
    cam = result["cameras"][0]
    seen: list[str] = []
    original = _core(osint).http_transport

    def spy(request: httpx.Request) -> httpx.Response:
        if request.url.host == "images.data.gov.sg":
            seen.append(request.url.path)
        return original.handle_request(request)

    _core(osint).http_transport = httpx.MockTransport(spy)
    import time as _time
    later = _time.time() + 120
    monkeypatch.setattr(_time, "time", lambda: later)  # zwei Minuten später: neue Bildadresse
    from aegis.osint import net
    net._CACHE.clear()
    vk._SNAPS.clear()
    assert osint.get(f"/api/verkehrskameras/{result['id']}/kamera/{cam['id']}/bild").status_code == 200
    assert seen and seen[-1].endswith(f"-{int(later // 60)}.jpg")


def test_image_hosts_of_new_sources():
    assert vk._host_ok("trafikverket", "https://api.trafikinfo.trafikverket.se/v1/Images/x.Jpeg") == (True, False)
    assert vk._host_ok("caltrans", "https://cwwp2.dot.ca.gov/data/d7/cctv/image/a/a.jpg") == (True, False)
    assert vk._host_ok("caltrans", "https://www.dot.ca.gov/cwwp2/data/d2/cctv/image/v/v.jpg") == (True, True)
    assert vk._host_ok("tfnsw", "https://webcams.transport.nsw.gov.au/livetraffic-webcams/cameras/a.jpeg")[0]
    assert not vk._host_ok("nyc_dot", "https://nyctmc.org.evil.example/a.jpg")[0]
    assert not vk._host_ok("hk_td", "http://192.168.0.1/a.jpg")[0]
    assert not vk._host_ok("hamburg_cams", "https://intern.example/a.jpg")[0]


def test_favourites_wall_and_widget(osint, monkeypatch):  # noqa: F811
    _with_key(osint)
    core = _core(osint)
    result = _search(osint, ort=ADDRESS, radius_km=1)
    cams = [c for c in result["cameras"] if c["has_image"]][:3]
    for cam in cams:
        response = osint.post(f"/api/verkehrskameras/{result['id']}/kamera/{cam['id']}/merken")
        assert response.status_code == 200, response.text
    favs = osint.get("/api/verkehrskameras/merkliste").json()["favorites"]
    assert [f["id"] for f in favs] == [c["id"] for c in reversed(cams)]  # neueste zuerst
    assert all("image" not in f and f["label"] == "Hamburg" and f["has_image"] for f in favs)
    # doppelt merken legt nichts doppelt an
    osint.post(f"/api/verkehrskameras/{result['id']}/kamera/{cams[0]['id']}/merken")
    assert core.db.val("SELECT COUNT(*) FROM traffic_cam_favs") == 3
    assert osint.get("/api/verkehrskameras").json()["favorites"][0]["id"] == cams[-1]["id"]  # Reihenfolge bleibt
    # Livebild der Merkliste – auch, wenn die Suche längst gelöscht ist
    osint.delete(f"/api/verkehrskameras/{result['id']}")
    image = osint.get(f"/api/verkehrskameras/merkliste/{favs[0]['fav']}/bild")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert osint.get("/api/verkehrskameras/merkliste/unbekannt/bild").status_code == 502
    # Startseiten-Widget „Lieblingskameras“
    data = osint.get("/api/start/daten", params={"w": "lieblingskameras"}).json()
    assert data["lieblingskameras"]["count"] == 3 and len(data["lieblingskameras"]["favorites"]) == 3
    left = osint.delete(f"/api/verkehrskameras/merkliste/{favs[0]['fav']}").json()["favorites"]
    assert len(left) == 2
    # Merkliste voll
    monkeypatch.setattr(vk, "MAX_FAVS", 2)
    again = _search(osint, ort=ADDRESS, radius_km=1)
    other = next(c for c in again["cameras"] if c["id"] not in {f["id"] for f in left})
    full = osint.post(f"/api/verkehrskameras/{again['id']}/kamera/{other['id']}/merken")
    assert full.status_code == 422 and "voll" in full.json()["detail"]
    assert "traffic_cam_favs" in describe(core.db, "main")  # gleicht sich auf alle Geräte ab


def test_favourites_are_private(osint):  # noqa: F811
    _with_key(osint)
    result = _search(osint, ort=ADDRESS, radius_km=1)
    cam = result["cameras"][0]
    fav = osint.post(f"/api/verkehrskameras/{result['id']}/kamera/{cam['id']}/merken").json()["favorites"][0]
    make_user(osint, EMPLOYEE)
    other = login_as(osint.app, EMPLOYEE)
    _core(osint).set("osint_roles", "admin,mitarbeiter")
    assert other.get("/api/verkehrskameras/merkliste").json()["favorites"] == []
    assert other.get(f"/api/verkehrskameras/merkliste/{fav['fav']}/bild").status_code == 502
    other.delete(f"/api/verkehrskameras/merkliste/{fav['fav']}")
    assert len(osint.get("/api/verkehrskameras/merkliste").json()["favorites"]) == 1


def test_chat_tool_favourites(osint):  # noqa: F811
    _with_key(osint)
    core = _core(osint)
    ctx = ToolContext(core=core, user=_admin(core), conversation_id="")
    tool = TOOLS_BY_NAME["verkehrskameras"].handler
    empty = asyncio.run(tool(ctx, aktion="merkliste"))
    assert empty["anzahl"] == 0 and "Noch keine Kamera gemerkt" in empty["merkliste"]
    assert "fehler" in asyncio.run(tool(ctx, aktion="merken", nummer=1))  # noch keine Suche
    asyncio.run(tool(ctx, ort=ADDRESS, umkreis_km=1, bilder=0))
    saved = asyncio.run(tool(ctx, aktion="merken", nummer=2))
    assert saved["ok"] and saved["gemerkt"] and "1 gemerkte Kamera" in saved["merkliste"]
    assert "keine Kamera Nr. 99" in asyncio.run(tool(ctx, aktion="merken", nummer=99))["fehler"]
    listed = asyncio.run(tool(ctx, aktion="merkliste", bilder=2))
    assert listed["anzahl"] == 1 and listed["bilder_angehaengt"] == 1 and "ansicht=merkliste" in listed["link"]
    assert ctx.files[-1]["name"].startswith("Gemerkt ")


def test_telegram_favourites(tg, monkeypatch):  # noqa: F811
    core, fake = tg
    fx.patch(monkeypatch)
    core.set("windy_webcams_api_key", kfx.WINDY_KEY)
    photos: list[str] = []

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.telegram.org":
            if request.url.path.endswith("/sendPhoto"):
                photos.append(request.content.split(b'filename="')[1].split(b'"')[0].decode())
            return fake(request)
        return fx.handler(request)

    core.http_transport = httpx.MockTransport(route)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/startseite kameras gemerkt"))
        await core.telegram.handle_update(update(f"/startseite kameras {ADDRESS} 1 km"))
        await core.telegram.handle_update(update("/startseite kameras merke 2"))
        await core.telegram.handle_update(update("/startseite kameras gemerkt"))

    asyncio.run(scenario())
    texts = [m["text"] for m in fake.sent]
    assert any("Noch keine Kamera gemerkt" in t for t in texts)
    assert any(t.startswith("Ægis: „") and "ist gemerkt (1 auf der Merkliste)" in t for t in texts)
    assert any("1 gemerkte Kamera" in t and "ansicht=merkliste" in t for t in texts)
    assert len(photos) == 4  # 3 aus der Suche, 1 aus der Merkliste


def test_frontend_wall_slideshow_and_widget():
    js = (WEB / "js" / "views" / "verkehrskameras.js").read_text()
    assert "cameraWall(" in js and "toggleSlides" in js and "Diashow" in js and "/merken" in js
    assert "'merkliste'" in js and "'wand'" in js and "onLongPress(tile" in js
    tiles = (WEB / "js" / "kamerabild.js").read_text()
    assert "IntersectionObserver" in tiles and "/bild?t=" in tiles and "PARALLEL = 3" in tiles
    for text in (js, tiles):
        assert "alert(" not in text and "confirm(" not in text and "prompt(" not in text
    widgets = (WEB / "js" / "widgets.js").read_text()
    assert "lieblingskameras: { render: favCams" in widgets and "liveTile(" in widgets
    from aegis import dashboard
    widget = dashboard.BY_ID["lieblingskameras"]
    assert widget.feature == "osint" and widget.since == 3 <= dashboard.CATALOG_VERSION
    assert "lieblingskameras" in dashboard.PROVIDERS


# --- Quick picks -----------------------------------------------------------------------------------------------------
PICKS = "München\nGroßraum München | Marienplatz, München | 25 km\nMittlerer Ring | Petuelring, München | 5 km\nFreising"


def test_quick_picks_default_to_large_cities(osint):  # noqa: F811
    core = _core(osint)
    assert core.get("verkehrskameras_schnellwahl") == DEFAULT_CAMERA_PICKS
    assert [p["label"] for p in vk.quick_picks(core)][:3] == ["Berlin", "Hamburg", "München"]


def test_existing_installation_keeps_its_previous_quick_picks(osint):  # noqa: F811
    """Until 0.152 the list came from the default; whoever used it keeps it, a choice of their own stays untouched."""
    core = _core(osint)
    core.db.x("DELETE FROM settings WHERE key IN ('camera_picks_migrated', 'verkehrskameras_schnellwahl')")
    core._migrate_camera_picks()
    assert core.get("verkehrskameras_schnellwahl") == OLD_CAMERA_PICKS and len(vk.quick_picks(core)) == 13
    core.set("verkehrskameras_schnellwahl", "Kiel")
    core._migrate_camera_picks()  # runs only once
    assert core.get("verkehrskameras_schnellwahl") == "Kiel"
    core.db.x("DELETE FROM settings WHERE key = 'camera_picks_migrated'")
    core._migrate_camera_picks()
    assert core.get("verkehrskameras_schnellwahl") == "Kiel"


def test_quick_picks_with_places_and_areas(osint):  # noqa: F811
    core = _core(osint)
    core.set("verkehrskameras_schnellwahl", PICKS)
    picks = vk.quick_picks(core)
    labels = [p["label"] for p in picks]
    assert labels == ["München", "Großraum München", "Mittlerer Ring", "Freising"]
    assert picks[0] == {"label": "München", "label_raw": "München", "ort": "München", "modus": "ort", "radius_km": None}
    assert picks[1] == {"label": "Großraum München", "label_raw": "Großraum München", "ort": "Marienplatz, München", "modus": "umkreis",
                        "radius_km": 25.0}
    assert vk.pick_for(core, "  großraum   münchen ")["radius_km"] == 25.0 and vk.pick_for(core, "Kiel") is None
    assert osint.get("/api/verkehrskameras").json()["quick"] == picks
    core.set("verkehrskameras_schnellwahl", "Kiel\nKieler Förde | Kiellinie, Kiel | 3 km\n\n" + "x" * 80)
    assert [(p["label"], p["modus"], p["radius_km"]) for p in vk.quick_picks(core)] == [
        ("Kiel", "ort", None), ("Kieler Förde", "umkreis", 3.0)]


def test_munich_city_and_region(osint):  # noqa: F811
    _with_key(osint)
    city = _search(osint, ort="München", modus="ort")
    titles = [c["title"] for c in city["cameras"]]
    assert "München: Mittlerer Ring / Petueltunnel" in titles and "Verkehrskamera Stachus (Karlsplatz)" in titles
    assert "München: Marienplatz" not in titles  # keine Verkehrskamera – erst mit „andere Webcams“
    assert "A8 Kreuz München-Süd (Brunnthal)" not in titles  # außerhalb der Stadtgrenze
    region = _search(osint, ort="Marienplatz, München", radius_km=25)
    names = {c["title"] for c in region["cameras"]}
    assert {"A8 Kreuz München-Süd (Brunnthal)", "A96 Lindauer Autobahn bei Germering", "A99 Kreuz München-Nord"} <= names
    assert "Flughafen München: Zufahrt A92" not in names  # 28 km entfernt
    airport = _search(osint, ort="Flughafen München", radius_km=5)
    assert [c["title"] for c in airport["cameras"]] == ["Flughafen München: Zufahrt A92"]
    with_webcams = _search(osint, ort="München", modus="ort", auch_webcams=True)
    kinds = {c["title"]: c["kind"] for c in with_webcams["cameras"]}
    assert kinds["München: Marienplatz"] == "webcam" and kinds["München: Donnersberger Brücke"] == "verkehr"
    # München ohne Windy-Schlüssel: nur OpenStreetMap, Hinweis auf den Schlüssel
    osint.put("/api/settings", json={"windy_webcams_api_key": ""})
    bare = _search(osint, ort="München", modus="ort")
    assert [c["title"] for c in bare["cameras"]] == ["Verkehrskamera Stachus (Karlsplatz)"]
    assert "Windy Webcams" in vk.as_text(bare) and "Schlüssel" in vk.as_text(bare)


def test_chat_and_telegram_know_the_quick_picks(osint):  # noqa: F811
    _with_key(osint)
    core = _core(osint)
    core.set("verkehrskameras_schnellwahl", PICKS)
    ctx = ToolContext(core=core, user=_admin(core), conversation_id="")
    out = asyncio.run(TOOLS_BY_NAME["verkehrskameras"].handler(ctx, ort="Großraum München", bilder=0))
    assert out["ok"] and "Umkreis von 25 km um Marienplatz, München" in out["kameras"], out
    missing = asyncio.run(TOOLS_BY_NAME["verkehrskameras"].handler(ctx, ort=""))
    assert "Großraum München" in missing["schnellwahl"]


def test_telegram_quick_pick(tg, monkeypatch):  # noqa: F811
    core, fake = tg
    fx.patch(monkeypatch)
    core.set("windy_webcams_api_key", kfx.WINDY_KEY)
    core.set("verkehrskameras_schnellwahl", PICKS)

    def route(request: httpx.Request) -> httpx.Response:
        return fake(request) if request.url.host == "api.telegram.org" else fx.handler(request)

    core.http_transport = httpx.MockTransport(route)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/startseite kameras"))
        await core.telegram.handle_update(update("/startseite kameras Mittlerer Ring"))

    asyncio.run(scenario())
    texts = [m["text"] for m in fake.sent]
    assert any("Schnellwahl: München, Großraum München, Mittlerer Ring" in t for t in texts)
    assert any("Umkreis von 5 km um Petuelring, München" in t for t in texts)


def test_frontend_quick_picks_and_more_webcams():
    js = (WEB / "js" / "views" / "verkehrskameras.js").read_text()
    catalog = json.loads((WEB / "i18n" / "de.json").read_text(encoding="utf-8"))
    assert "vk-quick" in js and "data.quick" in js
    # Since L3f the page takes its texts from the catalog
    assert "cams.auchAndereWebcamsZeigen" in js and catalog["cams.auchAndereWebcamsZeigen"] == "Auch andere Webcams zeigen"



# --- 0.81.0: alle öffentlichen Kameras ---------------------------------------
def test_default_is_all_public_webcams(osint):  # noqa: F811
    _with_key(osint)
    response = osint.post("/api/verkehrskameras", json={"ort": "München", "modus": "ort"})
    result = response.json()["current"]
    assert result["others"] is True
    kinds = {c["title"]: c["kind"] for c in result["cameras"]}
    assert kinds["München: Marienplatz"] == "webcam" and kinds["München: Olympiaturm – Blick auf die Alpen"] == "webcam"
    only = _search(osint, ort="München", modus="ort", auch_webcams=False)
    assert len(result["cameras"]) > len(only["cameras"])


def test_autobahn_cameras_appear_as_locations(osint):  # noqa: F811
    city = _search(osint, ort="Hamburg", modus="ort")
    autobahn = [c for c in city["cameras"] if c["source"] == "autobahn"]
    assert autobahn and all(c["kind"] == "standort" and not c["has_image"] for c in autobahn)
    state = next(s for s in city["sources"] if s["id"] == "autobahn")
    assert state["count"] == len(autobahn) and "nur Standort" in state["note"]


def test_windy_pages_are_fetched_up_to_the_maximum(osint, monkeypatch):  # noqa: F811
    _with_key(osint)
    many = [(1720000000 + i, f"München: Webcam {i:04d}", (i % 40) * 150 - 3000, (i // 40) * 150 - 3000, "city")
            for i in range(1700)]
    monkeypatch.setattr(kfx, "MUNICH_CAMS", kfx.MUNICH_CAMS + many)
    offsets: list[int] = []
    original = _core(osint).http_transport

    def spy(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.windy.com" and request.url.path.endswith("/webcams"):
            offsets.append(int(dict(request.url.params).get("offset", 0)))
        return original.handle_request(request)

    _core(osint).http_transport = httpx.MockTransport(spy)
    from aegis.osint import net
    net._CACHE.clear()
    result = _search(osint, ort="Marienplatz, München", radius_km=10, auch_webcams=True)
    windy = [c for c in result["cameras"] if c["source"] == "windy"]
    assert len(windy) == vk.WINDY_MAX and sorted(offsets) == list(range(0, vk.WINDY_MAX, vk.WINDY_PAGE))
    assert len(result["cameras"]) <= vk.MAX_CAMERAS


def test_dedupe_is_fast_and_correct():
    import time as _time
    cams = [{"id": f"x:{i}", "title": f"Kamera {i % 700}", "lat": 48.1 + (i % 700) * 0.001, "lon": 11.5} for i in range(1400)]
    started = _time.perf_counter()
    out = vk._dedupe(cams)
    assert len(out) == 700 and _time.perf_counter() - started < 1.0


def test_windy_image_address_reused_while_valid(osint, monkeypatch):  # noqa: F811
    _with_key(osint)
    result = _search(osint, ort=ADDRESS, radius_km=1)
    cam = next(c for c in result["cameras"] if c["source"] == "windy")
    calls: list[str] = []
    original = _core(osint).http_transport

    def spy(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.windy.com":
            calls.append(request.url.path)
        return original.handle_request(request)

    _core(osint).http_transport = httpx.MockTransport(spy)
    vk._SNAPS.clear()
    vk._FRESH.clear()
    url = f"/api/verkehrskameras/{result['id']}/kamera/{cam['id']}/bild"
    assert osint.get(url).status_code == 200 and calls == []  # Adresse aus der Suche gilt noch
    import time as _time
    later = _time.time() + vk.WINDY_URL_TTL + 5
    monkeypatch.setattr(_time, "time", lambda: later)
    vk._SNAPS.clear()
    assert osint.get(url).status_code == 200 and len(calls) == 1  # abgelaufen: einmal frisch holen …
    vk._SNAPS.clear()
    assert osint.get(url).status_code == 200 and len(calls) == 1  # … und dann wiederverwenden
