"""„Adresse in 3D“ (2026-12-09): Das 3D-Modell auf der Startseite entsteht aus einer beliebigen Adresse statt aus der
letzten Firmenprüfung. Geprüft: Zerlegen der Adresse, Bauen mit Karte, Gebäuden und Luftbild (nachgestellte Quellen aus
tests/osint_fixtures.py und tests/osint_sitefixtures.py), Fehlerfälle, Liste der letzten Adressen, Bild, Rechte,
Chat-Werkzeug, Telegram, Abgleich und die Oberfläche."""
from __future__ import annotations

import asyncio
import io
from pathlib import Path

import httpx
from PIL import Image

from aegis import adresse3d, dashboard
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.sync import describe

from . import osint_fixtures as fx
from .conftest import EMPLOYEE, login_as, make_user
from .test_osint import osint  # noqa: F401 – Fixture

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"
HAMBURG = "Hafenstraße 1, 20457 Hamburg"


def _core(client):
    return client.app.state.core


def _admin(core):
    return dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))


def test_split_address():
    assert adresse3d.split("Hafenstraße 1, 20457 Hamburg") == ("Hafenstraße 1", "20457", "Hamburg", "")
    assert adresse3d.split("Werftweg 12a, Kiel, Deutschland") == ("Werftweg 12a", "", "Kiel", "Deutschland")
    assert adresse3d.split("Marienplatz München") == ("", "", "", "")  # frei gesucht
    for bad in ("", "ab", "x" * 201, "robin@example.org", "https://maps.example/x"):
        try:
            adresse3d.clean(bad)
        except adresse3d.AdresseError:
            continue
        raise AssertionError(bad)


def test_build_model_from_address_with_aerial(osint):  # noqa: F811
    response = osint.post("/api/start/adresse3d", json={"address": HAMBURG})
    assert response.status_code == 200, response.text
    out = response.json()
    now = out["data"]["current"]
    assert now["address"] == HAMBURG and now["title"] == "Hafenstraße 1"
    site = now["site"]
    assert site["found"] and site["buildings"] and site["hq"]  # Gebäude an der Adresse hervorgehoben
    assert site["ground"]["image"].startswith("data:image/jpeg;base64,")  # Hamburger Luftbild als Boden
    assert site["ground"]["state"] == "Hamburg" and site["pins"] == [] and "cite" not in site
    # dasselbe liefert das Startseiten-Widget, ohne Firmenprüfung
    data = osint.get("/api/start/daten?w=firmensitz_3d").json()["firmensitz_3d"]
    assert data["current"]["id"] == out["id"] and data["recent"] == []
    assert not _core(osint).db.val("SELECT COUNT(*) FROM osint_cases")
    # Anfragen stehen im OSINT-Protokoll
    assert _core(osint).db.val("SELECT COUNT(*) FROM osint_requests WHERE source = 'osm'") >= 2


def test_address_outside_germany_and_unknown(osint):  # noqa: F811
    unknown = osint.post("/api/start/adresse3d", json={"address": "Nirgendwostraße 99, 99999 Atlantis"})
    assert unknown.status_code == 422 and "nicht finden" in unknown.json()["detail"]
    bad = osint.post("/api/start/adresse3d", json={"address": "a"})
    assert bad.status_code == 422


def test_recent_select_remove_and_image(osint):  # noqa: F811
    core = _core(osint)
    first = osint.post("/api/start/adresse3d", json={"address": HAMBURG}).json()
    second = osint.post("/api/start/adresse3d", json={"address": "Werftweg 12, 24103 Kiel"}).json()
    data = second["data"]
    assert data["current"]["id"] == second["id"] and [r["id"] for r in data["recent"]] == [first["id"]]
    assert "site" not in data["recent"][0]  # die Liste trägt keine Szenen mit
    # dieselbe Adresse noch einmal → kein zweiter Eintrag
    again = osint.post("/api/start/adresse3d", json={"address": "hafenstraße 1, 20457 hamburg"}).json()
    assert again["id"] == first["id"] and core.db.val("SELECT COUNT(*) FROM start_sites") == 2
    chosen = osint.put(f"/api/start/adresse3d/{second['id']}").json()
    assert chosen["current"]["id"] == second["id"]
    png = osint.get(f"/api/start/adresse3d/{second['id']}/site.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(png.content)).size == (1200, 760)
    assert osint.get(f"/api/start/adresse3d/{second['id']}/site.png?style=plan").status_code == 200
    left = osint.delete(f"/api/start/adresse3d/{second['id']}").json()
    assert left["current"]["id"] == first["id"] and left["recent"] == []
    assert osint.delete(f"/api/start/adresse3d/{second['id']}").status_code == 404
    assert osint.get("/api/start/adresse3d/unbekannt/site.png").status_code == 404


def test_keeps_only_latest_models(osint, monkeypatch):  # noqa: F811
    monkeypatch.setattr(adresse3d, "KEEP", 2)
    for address in (HAMBURG, "Werftweg 12, 24103 Kiel", "Gartenweg 3, 10117 Berlin"):
        assert osint.post("/api/start/adresse3d", json={"address": address}).status_code == 200
    rows = [r["address"] for r in _core(osint).db.q("SELECT address FROM start_sites ORDER BY created_at")]
    assert rows == ["Werftweg 12, 24103 Kiel", "Gartenweg 3, 10117 Berlin"]


def test_models_are_private_and_need_osint_role(osint):  # noqa: F811
    core = _core(osint)
    mine = osint.post("/api/start/adresse3d", json={"address": HAMBURG}).json()
    make_user(osint, EMPLOYEE)
    other = login_as(osint.app, EMPLOYEE)
    # Mitarbeiter dürfen standardmäßig keine OSINT-Quellen abfragen
    assert other.post("/api/start/adresse3d", json={"address": HAMBURG}).status_code == 422
    assert other.get(f"/api/start/adresse3d/{mine['id']}/site.png").status_code == 404
    assert other.put(f"/api/start/adresse3d/{mine['id']}").status_code == 404
    core.set("osint_roles", "admin,mitarbeiter")
    built = other.post("/api/start/adresse3d", json={"address": "Werftweg 12, 24103 Kiel"}).json()
    assert built["data"]["recent"] == []  # sieht nur die eigenen Modelle
    core.set("osint_disabled_sources", '["osm"]')
    core.__dict__.pop("_sanction_index", None)
    off = osint.post("/api/start/adresse3d", json={"address": HAMBURG})
    assert off.status_code == 422 and "abgeschaltet" in off.json()["detail"]


def test_widget_in_catalog_and_synced(osint):  # noqa: F811
    widget = next(w for w in osint.get("/api/start/layout").json()["catalog"] if w["id"] == "firmensitz_3d")
    assert widget["title"] == "Adresse in 3D" and "Adresse" in widget["description"]
    assert dashboard.find_widget("adresse in 3d").id == "firmensitz_3d"
    assert dashboard.find_widget("firmensitz").id == "firmensitz_3d"  # alter Name findet es weiterhin
    assert "start_sites" in describe(_core(osint).db, "main")  # gleicht sich auf alle Geräte ab


def test_chat_tool_builds_model_and_puts_it_on_start_page(osint):  # noqa: F811
    core = _core(osint)
    user = _admin(core)
    assert not any(i["widget"] == "firmensitz_3d" for i in dashboard.layout(core, user)["items"])
    ctx = ToolContext(core=core, user=user, conversation_id="")
    out = asyncio.run(TOOLS_BY_NAME["startseite"].handler(ctx, action="adresse", adresse=HAMBURG))
    assert out["ok"] and out["bild_angehaengt"] and out["auf_startseite"], out
    assert "3D-Modell von Hafenstraße 1" in out["modell"] and "Luftbild" in out["modell"]
    assert any(i["widget"] == "firmensitz_3d" for i in dashboard.layout(core, user)["items"])
    assert ctx.files and ctx.files[0]["name"].startswith("3D-Modell") and ctx.files[0]["mime"] == "image/png"
    missing = asyncio.run(TOOLS_BY_NAME["startseite"].handler(ctx, action="adresse", adresse=""))
    assert "fehler" in missing


from .test_team import tg  # noqa: E402,F401 – Fixture
from .test_telegram import update  # noqa: E402


def test_telegram_builds_model(tg, monkeypatch):  # noqa: F811
    core, fake = tg
    fx.patch(monkeypatch)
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
        await core.telegram.handle_update(update("/startseite adresse"))
        await core.telegram.handle_update(update(f"/startseite adresse {HAMBURG}"))
        await core.telegram.handle_update(update("/startseite adresse Nirgendwostraße 99, 99999 Atlantis"))

    asyncio.run(scenario())
    texts = [m["text"] for m in fake.sent]
    assert any("Welche Adresse?" in t for t in texts)
    assert any(t.startswith("Ægis: 3D-Modell von Hafenstraße 1") for t in texts)
    assert any("nicht finden" in t for t in texts)
    assert photos == ["3D-Modell.png"]


def test_frontend_widget_has_address_field():
    js = (WEB / "js" / "widgets.js").read_text()
    assert "post('/start/adresse3d'" in js and "wg-addr" in js and "aegis:widget-data" in js
    assert "Noch keine Firmenprüfung" not in js  # kommt nicht mehr aus einer Akte
    assert "actionSheet(" in js  # zuletzt gebaute Adressen über das Aktionsblatt, kein confirm/alert
    start = (WEB / "js" / "views" / "start.js").read_text()
    assert "aegis:widget-data" in start and "removeEventListener('aegis:widget-data'" in start
    css = (WEB / "css" / "start-grid.css").read_text()
    assert ".wg-addr-row" in css and ".wg-site-empty" in css
