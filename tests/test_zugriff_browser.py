"""Nightly list D11: web pages through the DevTools protocol – with a real Chromium where there is one."""
from __future__ import annotations

import http.server
import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from aegis.zugriff import aktionen, browser, plattform, service
from aegis.zugriff.aktionen import ZugriffError

CHROMIUM = next((p for p in ("/opt/pw-browsers/chromium", shutil.which("chromium") or "", shutil.which("google-chrome") or "")
                 if p and Path(p).exists()), "")
needs_browser = pytest.mark.skipif(not CHROMIUM, reason="no Chromium on this computer")

PAGE = """<!doctype html><title>Bestellung</title><meta charset=utf-8>
<body style="margin:20px;font:16px sans-serif">
<h1>Bestellung aufgeben</h1>
<label>Name <input id=n></label><label>Kennwort <input id=p type=password value=geheim123></label>
<label for=l>Lieferland</label><select id=l><option>Deutschland<option>Österreich<option>Schweiz</select>
<label><input type=checkbox id=c> Newsletter</label>
<textarea aria-label="Bemerkung" id=t></textarea>
<button onclick="document.title='Danke '+n.value; o.textContent='Bestellt: '+n.value+', '+l.value">Bestellen</button>
<button disabled>Löschen</button><button onclick="alert('Sind Sie sicher?')">Hinweis</button>
<button onclick="o.textContent = confirm('Wirklich leeren?') ? 'geleert' : 'behalten'">Leeren</button>
<a href="/zweite">Weiter zur zweiten Seite</a> <a href="/zweite" target=_blank>Neuer Reiter</a>
<p id=o>noch nichts</p><div id=quelle draggable=true style="width:80px;height:40px;background:#8cf"
 ondragstart="event.dataTransfer.setData('text','Kiste')">Kiste</div>
<div id=ziel style="width:200px;height:60px;border:1px solid" ondragover="event.preventDefault()"
 ondrop="event.preventDefault();this.textContent=event.dataTransfer.getData('text')+' angekommen'">Ablage</div>
<iframe srcdoc="<button onclick=&quot;parent.o.textContent='Rahmen'&quot;>Im Rahmen</button>" height=60></iframe>
<div id=s></div><script>s.attachShadow({mode:'open'}).innerHTML='<button onclick="document.getElementById(`o`).textContent=`Schatten`">Schattenknopf</button>'</script>
<div style="height:3000px"></div><button onclick="o.textContent='ganz unten'">Impressum</button>"""


@pytest.fixture(scope="module")
def site():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = PAGE if self.path == "/" else "<!doctype html><meta charset=utf-8><title>Zweite</title><h1>Zweite Seite</h1><a href='/'>Zurück</a>"
            if self.path == "/langsam":
                time.sleep(0.6)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(scope="module")
def _running(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("AEGIS_ZUGRIFF_FAKE", "windows")
    mp.setenv("AEGIS_ZUGRIFF_BROWSER", CHROMIUM)
    web = browser.BrowserSteuerung(tmp_path_factory.mktemp("daten") / "browser", "windows")
    yield web
    web.schliessen()
    mp.undo()


@pytest.fixture
def web(_running, site):
    assert _running.oeffne_seite(site + "/")["titel"] == "Bestellung"
    return _running


def out(web) -> str:
    return web._js("() => document.getElementById('o').textContent")


@needs_browser
def test_reads_names_and_states_but_never_a_password(web):
    raw = web.elemente()
    items = {i["name"]: i for i in raw["items"]}
    assert items["Name"]["rolle"] == "edit" and items["Lieferland"]["zusatz"] == "Deutschland"
    assert items["Newsletter"]["zusatz"] == "aus" and items["Löschen"]["zusatz"] == "nicht verfügbar"
    assert items["Kennwort"]["zusatz"] == "ausgefüllt" and "geheim123" not in json.dumps(raw)
    assert "Im Rahmen" in items and "Schattenknopf" in items
    assert "Impressum" not in items and "sichtbar: 0–" in raw["titel"]


@needs_browser
def test_fills_the_form_by_name(web):
    web.klicken_element("Name")
    web.tippen("Frau Lindner")
    assert web.auswaehlen("Lieferland", "Schweiz") == "Schweiz"
    web.klicken_element("Newsletter")
    web.klicken_element("Bemerkung")
    web.einfuegen("Zeile 1\nZeile 2")
    assert web._js("() => [c.checked, t.value]") == [True, "Zeile 1\nZeile 2"]
    web.klicken_element("Bestellen")
    assert out(web) == "Bestellt: Frau Lindner, Schweiz" and web.vorne()["titel"] == "Danke Frau Lindner"
    with pytest.raises(ZugriffError, match="Österreich"):
        web.auswaehlen("Lieferland", "Frankreich")


@needs_browser
def test_finds_what_is_scrolled_out_of_view(web):
    web.klicken_element("Impressum")
    assert out(web) == "ganz unten"
    web.scrollen("hoch", 50)
    assert web._js("() => scrollY") == 0


@needs_browser
def test_frame_shadow_and_drag(web):
    web.klicken_element("Im Rahmen")
    assert out(web) == "Rahmen"
    web.klicken_element("Schattenknopf")
    assert out(web) == "Schatten"
    a, b = (web._js(f"() => {{ const r = {i}.getBoundingClientRect(); return [r.x + 20, r.y + 20]; }}")
            for i in ("quelle", "ziel"))
    web.ziehen(*a, *b)
    assert web._js("() => ziel.textContent") == "Kiste angekommen"


@needs_browser
def test_keys_copy_and_history(web):
    web.klicken_element("Name")
    web.tippen("abc")
    web.tasten(["ctrl", "a"])
    assert web.kopieren() == "abc"
    web.tasten(["backspace"])
    web.tasten(["shift", "x"])
    assert web._js("() => n.value") == "X"
    web.klicken_element("Kennwort")
    web.tasten(["ctrl", "a"])
    with pytest.raises(ZugriffError, match="nichts markiert"):
        web.kopieren()
    web.klicken_element("Weiter zur zweiten Seite")
    assert web.vorne()["titel"] == "Zweite"
    web.tasten(["alt", "left"])
    assert web.seite()["titel"] == "Bestellung"


@needs_browser
def test_messages_of_the_page_do_not_block(web):
    web.klicken_element("Hinweis")
    raw = web.elemente()
    assert [i["name"] for i in raw["items"]] == ["Sind Sie sicher?", "OK"]
    with pytest.raises(ZugriffError, match="Sind Sie sicher"):
        web.seite()
    web.klicken_element("OK")
    web.klicken_element("Leeren")
    web.klicken_element("Abbrechen")
    assert out(web) == "behalten"


@needs_browser
def test_new_tab_picture_and_errors(web, site):
    image, rect = web.aufnahme()
    assert image.width >= rect[2] > 600 and rect[:2] == (0, 0)
    web.klicken_element("Neuer Reiter")
    assert web.seite()["titel"] == "Zweite"
    with pytest.raises(ZugriffError, match="nicht öffnen"):
        web.oeffne_seite("http://127.0.0.1:9/")
    web._js("(u) => { document.body.innerHTML = `<a href='${u}'>Langsam</a>`; }", site + "/langsam")
    web.klicken_element("Langsam")  # answers after 0.6 s; until then the old page still says „complete“
    assert web.seite()["text"].startswith("Zweite Seite")
    start = time.monotonic()
    assert web.oeffne_seite(site + "/langsam")["titel"] == "Zweite"
    assert 0.5 < time.monotonic() - start < 5


@needs_browser
def test_a_restart_of_aegis_finds_the_open_browser(web):
    other = browser.BrowserSteuerung(web.ordner, "windows")
    assert other.oeffne_seite("")["titel"] == "Bestellung" and other.aktiv
    other._trennen()


# --- Steps and safety -------------------------------------------------------------------------------------------------
def test_only_web_addresses_and_the_right_rights():
    assert aktionen.schritt({"aktion": "browser", "ziel": "example.org/a"}) == {"aktion": "browser", "ziel": "https://example.org/a"}
    assert aktionen.schritt({"aktion": "browser"}) == {"aktion": "browser"}
    for bad in ("file:///etc/passwd", "chrome://settings", "javascript:alert(1)", "~/Dokumente/a.html"):
        with pytest.raises(ZugriffError):
            aktionen.schritt({"aktion": "browser", "ziel": bad})
    steps = aktionen.schritte([{"aktion": "browser", "ziel": "https://example.org"}, {"aktion": "seite"}])
    assert aktionen.rechte_fuer(steps) == ["sehen", "programme"]
    assert "ohne Ihre Anmeldungen" in aktionen.beschreiben(steps[0])


def test_no_browser_on_this_computer(monkeypatch, tmp_path):
    monkeypatch.setenv("AEGIS_ZUGRIFF_BROWSER", str(tmp_path / "gibtsnicht"))
    with pytest.raises(ZugriffError, match="weder Chrome noch Edge"):
        browser.BrowserSteuerung(tmp_path / "browser").oeffne_seite("https://example.org")


def test_which_control_gets_the_step(monkeypatch, tmp_path):
    native = plattform.FakeSteuerung("mac")
    web = browser.BrowserSteuerung(tmp_path / "browser", "mac")

    class C:
        class config:
            data_dir = tmp_path

    monkeypatch.setattr(browser, "_instance", web)
    pick = lambda step, quelle="": service._steuerung_fuer(step, {"quelle": quelle}, native, web)  # noqa: E731
    assert pick({"aktion": "klicken", "element": "OK"}) is native
    web.aktiv, web.benutzt = True, time.monotonic()
    assert service._browser(C, native) is web and web.aktiv  # Safari in front: the chat may be there
    assert pick({"aktion": "klicken", "element": "OK"}) is web
    assert pick({"aktion": "klicken", "x": 1, "y": 1}) is native  # a point of a picture of the whole screen
    assert pick({"aktion": "klicken", "x": 1, "y": 1}, "browser") is web
    assert pick({"aktion": "bildschirm"}) is native and pick({"aktion": "bildschirm", "bereich": "fenster"}) is web
    assert pick({"aktion": "oeffnen", "programm": "Mail"}) is native
    native.front = "Numbers"  # the owner turned to another program: the page is not „vorne“ any more
    assert not service._browser(C, native).aktiv


@needs_browser
def test_one_request_with_desktop_and_web_page(monkeypatch, tmp_path, site):
    """Element clicks on the page count in points of the page, also when the last picture showed the desktop."""
    monkeypatch.setenv("AEGIS_ZUGRIFF_FAKE", "mac")
    monkeypatch.setenv("AEGIS_ZUGRIFF_BROWSER", CHROMIUM)
    native = plattform.FakeSteuerung("mac")
    monkeypatch.setattr(plattform, "_instance", native)

    class C:
        class config:
            data_dir = tmp_path

    cfg = {"faktor": 2.0, "x0": 100.0, "y0": 50.0, "quelle": ""}
    row = {"decided_via": "chat", "user_id": 1}
    go = lambda *steps: service._schritte_ausfuehren(C, row, cfg, aktionen.schritte(list(steps)))  # noqa: E731
    try:
        done = go({"aktion": "browser", "ziel": site}, {"aktion": "klicken", "element": "Bestellen"}, {"aktion": "seite"},
                  {"aktion": "klicken", "x": 10, "y": 10}, {"aktion": "elemente"})
        assert not done["fehler"] and [s.get("web", False) for s in done["schritte"]] == [True, True, True, False, True]
        x, y = map(int, __import__("re").search(r"bei x (\d+), y (\d+)", done["schritte"][1]["ergebnis"]).groups())
        assert "Bestellt: , Deutschland" in done["schritte"][2]["ergebnis"]
        assert ("klicken", 120, 70, False, False) in native.calls and cfg["quelle"] == "browser"
        assert {"rolle": "Knopf", "name": "Bestellen", "x": x, "y": y} in done["schritte"][4]["liste"]
        done = go({"aktion": "klicken", "x": x, "y": y}, {"aktion": "beenden", "programm": "Browser"})
        assert not done["fehler"] and len([c for c in native.calls if c[0] == "klicken"]) == 1
        assert "Es ist noch keine Webseite offen" in go({"aktion": "browser"})["schritte"][0]["ergebnis"]
    finally:
        browser.fuer(tmp_path).schliessen()


def test_never_into_its_own_window():
    native = plattform.FakeSteuerung("mac")
    for name in ("Ægis", "Aegis", "aegis.exe"):
        native.front = name
        with pytest.raises(ZugriffError, match="Ægis selbst"):
            service._kein_gesperrtes_ziel(native)
    native.front = "Aegisub"
    service._kein_gesperrtes_ziel(native)
