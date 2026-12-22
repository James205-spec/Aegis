"""Nightly list D17: several monitors and Retina – pictures, clicks and controls with the right coordinates everywhere."""
from __future__ import annotations

import subprocess

import pytest
from PIL import Image

from aegis.zugriff import aktionen, elemente, live, plattform, schirm
from aegis.zugriff.aktionen import ZugriffError
from aegis.zugriff.schirm import Abbild, Schirm

from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401
from .test_zugriff_schirm import allow

ALLE = ["sehen", "programme", "bedienen"]


@pytest.fixture
def two(mac, fake):  # noqa: F811
    """A second monitor to the left of the main one; the window of Mail is there."""
    enable(mac, ALLE)
    fake.zweiter_schirm()
    return fake


def test_numbering_union_and_the_monitor_of_a_window():
    screens = schirm.ordnen([((1440.0, 0.0, 1920.0, 1080.0), 1.0), ((-1200.0, -300.0, 1200.0, 1920.0), 1.5),
                             ((0.0, 0.0, 1440.0, 900.0), 2.0)])
    assert [(s.nr, s.rect[0]) for s in screens] == [(1, 0.0), (2, -1200.0), (3, 1440.0)]  # main first, then left to right
    assert schirm.gesamt(screens) == (-1200.0, -300.0, 4560.0, 1920.0)
    assert schirm.bei(screens, (-700.0, 100.0, 800.0, 500.0)).nr == 2  # 700 of its 800 points are there
    assert schirm.bei(screens, (-32000.0, -32000.0, 160.0, 28.0)).nr == 1 and schirm.bei(screens, None).nr == 1


def test_picture_follows_the_front_window_and_clicks_land_there(mac, core, two):  # noqa: F811
    two.front = "Mail"
    done = allow(mac, core, tool_ctx(core), [{"aktion": "bildschirm"}, {"aktion": "elemente"}, {"aktion": "klicken", "x": 100, "y": 50}])
    assert done["fehler"] == "" and done["ergebnis"][0]["ergebnis"] == "Bildschirmfoto von Bildschirm 2 von 2 1600 × 900"
    # 1920 points in 1600 pixels: factor 1.2, corner at -1920, -120
    assert ("klicken", -1800, -60, False, False) in two.calls
    listed = {e["name"]: (e["x"], e["y"]) for e in done["ergebnis"][1]["liste"]}
    assert listed["Schließen"] == (round((380 + 17) / 1.2), round((180 + 17) / 1.2))
    assert "Ablage" not in listed  # the menu bar of the main monitor is not in this picture


def test_controls_left_of_the_main_monitor_are_listed_without_a_picture(mac, core, two):  # noqa: F811
    two.front = "Mail"
    done = allow(mac, core, tool_ctx(core), [{"aktion": "elemente"}, {"aktion": "klicken", "element": "Vollbild"}])
    listed = {e["name"]: (e["x"], e["y"]) for e in done["ergebnis"][0]["liste"]}
    assert listed["Schließen"] == (-1920 + 397, -120 + 197) and listed["Ablage"] == (115, 15)
    assert ("klicken", -1920 + 437, -120 + 197, False, False) in two.calls


def test_window_monitor_by_number_and_all(mac, core, two):  # noqa: F811
    two.front = "Mail"
    done = allow(mac, core, tool_ctx(core), [
        {"aktion": "bildschirm", "bereich": "fenster"}, {"aktion": "klicken", "x": 1, "y": 1},
        {"aktion": "bildschirm", "nummer": 1}, {"aktion": "klicken", "x": 1, "y": 1},
        {"aktion": "bildschirm", "bereich": "alle"}, {"aktion": "klicken", "x": 0, "y": 0}])
    assert [r["ergebnis"] for r in done["ergebnis"][:5:2]] == [
        "Bildschirmfoto des vorderen Fensters 561 × 381", "Bildschirmfoto von Bildschirm 1 von 2 1440 × 900",
        "Bildschirmfoto aller Bildschirme 1600 × 514"]
    assert [c[1:3] for c in two.calls if c[0] == "klicken"] == [(-1539, 61), (1, 1), (-1920, -120)]
    failed = allow(mac, core, tool_ctx(core), [{"aktion": "bildschirm", "nummer": 3}])
    assert "Einen Bildschirm 3 gibt es hier nicht – angeschlossen: 2." in failed["fehler"]


def test_one_monitor_stays_as_it_was(mac, core, fake):  # noqa: F811
    enable(mac, ALLE)
    done = allow(mac, core, tool_ctx(core), [{"aktion": "bildschirm"}])
    assert done["ergebnis"][0]["ergebnis"] == "Bildschirmfoto 1440 × 900"
    assert mac.get("/api/zugriff").json()["dieser_rechner"]["bildschirme"] == [
        {"nr": 1, "x": 0, "y": 0, "breite": 1440, "hoehe": 900, "faktor": 2.0}]


def test_steps_name_the_monitor():
    assert aktionen.beschreiben(aktionen.schritt({"aktion": "bildschirm", "nummer": 2})) == "Bildschirmfoto von Bildschirm 2 machen"
    assert aktionen.schritt({"aktion": "bildschirm", "bereich": "alle"}) == {"aktion": "bildschirm", "bereich": "alle"}
    with pytest.raises(ZugriffError):
        aktionen.schritt({"aktion": "bildschirm", "nummer": 99})


def test_live_view_looks_at_the_monitor_with_the_front_window(two):
    _, rect, _ = live.blick(two)
    assert rect == (0.0, 0.0, 1440.0, 900.0)
    two.front = "Mail"
    _, rect, _ = live.blick(two)
    assert rect == (-1920.0, -120.0, 1920.0, 1080.0)


def test_live_picture_after_a_step_shows_the_new_monitor(two):
    """0.120.0 kept the old monitor for up to 0.7 s: the model saw the main monitor while Mail opened on the other one."""
    watcher = live.Zuschauer("s1", lambda: True)
    live.BILDER["s1"] = live.Bild()
    try:
        watcher._einmal()
        assert live.BILDER["s1"].abbild.x0 == 0
        two.front = "Mail"
        watcher._einmal()
        assert live.BILDER["s1"].abbild.x0 == -1920 and live.BILDER["s1"].programm == "Mail"
    finally:
        live.BILDER.clear()


def test_elements_outside_every_monitor_are_left_out():
    raw = [{"rolle": "Button", "name": name, "x": x, "y": 10, "b": 40, "h": 20}
           for name, x in (("Links", -500), ("Mitte", 500), ("Weg", -32000))]
    names = lambda **kw: sorted(e["name"] for e in elemente.aufbereiten(raw, **kw))  # noqa: E731
    assert names() == ["Mitte"]  # a web page: negative is scrolled out of sight
    assert names(grenze=(-1920.0, 0.0, 3360.0, 1080.0)) == ["Links", "Mitte"]
    assert names(abbild=Abbild(), breite=1440, hoehe=900, grenze=(-1920.0, 0.0, 3360.0, 1080.0)) == ["Mitte"]


def test_mac_window_on_the_second_monitor_and_fallback(monkeypatch):
    screens = [Schirm(1, (0.0, 0.0, 1440.0, 900.0), 2.0), Schirm(2, (1440.0, -180.0, 1920.0, 1080.0), 1.0)]
    asked, seen = [], []
    monkeypatch.setattr(schirm, "mac_schirme", lambda: screens)
    monkeypatch.setattr(schirm, "mac_bild", lambda rect: (asked.append(rect), Image.new("RGB", (round(rect[2]), round(rect[3]))))[1])
    ctl = plattform.MacSteuerung()
    monkeypatch.setattr(ctl, "_op", lambda op, *a, **k: "[1600, 100, 800, 500]" if op == "fensterrahmen" else "")
    assert ctl.bildschirm()[1]["x0"] == 1440.0
    info = ctl.bildschirm("fenster")[1]
    assert (info["x0"], info["y0"], info["breite"]) == (1600.0, 100.0, 800) and asked[-1] == (1600.0, 100.0, 800.0, 500.0)
    # Without a picture from CoreGraphics: ``screencapture`` of the same monitor, with its corner

    def runner(cmd, timeout=20.0, env=None):
        seen.append(cmd)
        Image.effect_noise((1920, 1080), 60).save(cmd[-1], "PNG")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(schirm, "mac_bild", lambda rect: None)
    monkeypatch.setattr(plattform, "_runner", runner)
    info = ctl.bildschirm()[1]
    assert seen[0][2:4] == ["-D", "2"] and (info["x0"], info["y0"]) == (1440.0, -180.0)
    assert Abbild.aus(info).punkt(0, 0) == (1440, -180)


def test_windows_counts_real_pixels_on_every_monitor():
    """The frame, the helper and the clicks all ask Windows for „per monitor“ – the rest is checked under Wine."""
    assert "SetThreadDpiAwarenessContext([System.IntPtr](-4))" in plattform._PS_VORSPANN
