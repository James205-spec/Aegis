"""Ægis als App auf dem Handy: Manifest, Symbole, Service Worker, Teilen-Ziel, Caching-Regeln."""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image

from aegis import app as app_module


WEB = Path(app_module.__file__).parent / "web"


def _manifest(client) -> dict:
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    return response.json()


def test_manifest_makes_aegis_installable(client):
    manifest = _manifest(client)
    assert manifest["short_name"] == "Ægis"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"].startswith("/") and manifest["scope"] == "/"
    assert manifest["lang"] == "de"
    assert re.fullmatch(r"#[0-9a-f]{6}", manifest["theme_color"])
    sizes = {(icon["sizes"], icon.get("purpose", "any")) for icon in manifest["icons"]}
    assert ("192x192", "any") in sizes and ("512x512", "any") in sizes and ("512x512", "maskable") in sizes


def test_every_icon_and_screenshot_exists_with_declared_size(client):
    manifest = _manifest(client)
    images = manifest["icons"] + manifest["screenshots"] + [i for s in manifest["shortcuts"] for i in s["icons"]]
    for image in images:
        response = client.get(image["src"])
        assert response.status_code == 200, image["src"]
        if image["sizes"] != "any":
            path = WEB / image["src"].removeprefix("/static/")
            width, height = (int(v) for v in image["sizes"].split("x"))
            assert Image.open(path).size == (width, height), image["src"]
    # iPhone: Symbol ohne Transparenz (iOS füllt sie schwarz)
    apple = Image.open(WEB / "img/icons/apple-touch-icon.png").convert("RGBA")
    assert apple.size == (180, 180) and apple.getextrema()[3][0] == 255


def test_maskable_icon_fills_the_whole_square():
    icon = Image.open(WEB / "img/icons/maskable-512.png").convert("RGBA")
    corners = [icon.getpixel(p) for p in ((0, 0), (511, 0), (0, 511), (511, 511))]
    assert all(pixel[3] == 255 for pixel in corners), "maskable braucht einen deckenden Hintergrund bis in die Ecken"


def test_shortcuts_and_share_target(client):
    manifest = _manifest(client)
    assert {s["url"] for s in manifest["shortcuts"]} >= {"/#/chat", "/#/aufgaben"}
    share = manifest["share_target"]
    assert share["action"] == "/teilen" and share["method"] == "POST" and share["enctype"] == "multipart/form-data"
    accepted = share["params"]["files"][0]["accept"]
    assert "application/pdf" in accepted and ".docx" in accepted and ".xlsx" in accepted


def test_index_links_manifest_and_apple_tags(client):
    html = client.get("/").text
    assert '<link rel="manifest" href="/manifest.webmanifest">' in html
    assert 'name="theme-color"' in html
    assert 'rel="apple-touch-icon"' in html
    assert 'apple-mobile-web-app-capable' in html
    assert "viewport-fit=cover" in html


def test_service_worker_is_served_from_root_with_version_and_precache(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["service-worker-allowed"] == "/"
    assert response.headers["cache-control"] == "no-cache"
    source = response.text
    assert "__AEGIS_VERSION__" not in source and "__AEGIS_PRECACHE__" not in source
    version, precache = app_module.web_assets()
    assert f"const VERSION = {json.dumps(version)};" in source
    listed = json.loads(re.search(r"const PRECACHE = (\[.*?\]);", source).group(1))
    assert listed == precache
    assert "/" in listed and "/static/js/app.js" in listed and "/static/js/pwa.js" in listed and "/static/css/app.css" in listed
    for url in listed:
        assert client.get(url).status_code == 200, url
    # Die Vorlage selbst und große Installationsbilder gehören nicht in den Offline-Speicher
    assert "/static/sw.js" not in listed
    assert not any(url.startswith(("/static/img/icons/", "/static/img/screens/")) for url in listed)


def test_service_worker_never_caches_company_data():
    source = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "url.pathname.startsWith('/api/')" in source
    api_rule = source.index("url.pathname.startsWith('/api/')")
    assert api_rule < source.index("event.respondWith(shell(request))"), "API-Anfragen müssen vor jedem Cache-Zweig aussteigen"
    assert "request.method !== 'GET'" in source


def test_version_changes_when_any_web_file_changes(tmp_path, monkeypatch):
    web = tmp_path / "web"
    (web / "js").mkdir(parents=True)
    (web / "js" / "a.js").write_text("eins")
    (web / "sw.js").write_text("vorlage")
    monkeypatch.setattr(app_module, "WEB_DIR", web)
    monkeypatch.setattr(app_module, "_assets_cache", {})
    first, precache = app_module.web_assets()
    assert precache == ["/", "/manifest.webmanifest", "/static/js/a.js"]
    (web / "js" / "a.js").write_text("zwei")
    second, _ = app_module.web_assets()
    assert first != second


def test_static_files_are_revalidated_and_api_is_never_cached(admin):
    assert admin.get("/static/js/app.js").headers["cache-control"] == "no-cache"
    assert admin.get("/api/me").headers["cache-control"] == "no-store"


def test_share_target_fallback_takes_text_without_side_effects(admin, core):
    before = core.db.val("SELECT count(*) FROM conversations")
    response = admin.post("/teilen", data={"title": "Angebot", "text": "Bitte zusammenfassen", "url": "https://example.com/a"},
                          files={"dateien": ("x.pdf", b"%PDF-1.4", "application/pdf")},
                          headers={"Origin": "https://fremd.example"}, follow_redirects=False)
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/#/chat?text=")
    assert "Angebot" in location and "zusammenfassen" in location and "example.com" in location
    assert core.db.val("SELECT count(*) FROM conversations") == before


def test_share_target_without_text_opens_empty_chat(client):
    response = client.post("/teilen", data={}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/#/chat"


def test_foreign_origin_is_still_blocked_everywhere_else(admin):
    response = admin.post("/api/auth/logout", headers={"Origin": "https://boese.example"})
    assert response.status_code == 403


def test_forwarded_host_counts_only_from_a_local_proxy():
    from starlette.requests import Request

    def request(client_host: str, forwarded: str | None) -> Request:
        headers = [(b"host", b"127.0.0.1:8000")]
        if forwarded:
            headers.append((b"x-forwarded-host", forwarded.encode()))
        return Request({"type": "http", "method": "POST", "path": "/api/x", "headers": headers, "client": (client_host, 5000)})

    assert app_module.same_origin(request("127.0.0.1", "pi.tailnet.ts.net"), "https://pi.tailnet.ts.net")
    assert app_module.same_origin(request("::1", "raspberrypi.local"), "https://raspberrypi.local")
    assert not app_module.same_origin(request("192.168.1.20", "pi.tailnet.ts.net"), "https://pi.tailnet.ts.net")
    assert not app_module.same_origin(request("127.0.0.1", None), "https://pi.tailnet.ts.net")
    assert not app_module.same_origin(request("127.0.0.1", "raspberrypi.local"), "https://boese.example")
    assert app_module.same_origin(request("192.168.1.20", None), "http://127.0.0.1:8000")


def test_frontend_modules_reference_existing_exports():
    pwa = (WEB / "js" / "pwa.js").read_text(encoding="utf-8")
    exported = set(re.findall(r"export (?:async )?(?:function|const) (\w+)", pwa))
    for module in ("app.js", "views/chat.js", "views/profile.js"):
        source = (WEB / "js" / module).read_text(encoding="utf-8")
        match = re.search(r"import \{([^}]+)\} from '\.{1,2}/pwa\.js'", source)
        assert match, module
        names = {name.strip() for name in match.group(1).split(",") if name.strip()}
        assert names <= exported, f"{module}: {names - exported}"
