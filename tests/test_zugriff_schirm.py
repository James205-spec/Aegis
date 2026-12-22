"""Screenshots inside the process (nightly list D8, 0.98.0): size, mapping of picture points to click points, picture of
the front window only – and the fallback when the system hands out nothing."""
from __future__ import annotations

import ctypes
import io

import pytest
from PIL import Image

from aegis.zugriff import aktionen, elemente, plattform, schirm, service
from aegis.zugriff.schirm import Abbild

from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401 – fixtures


def allow(client, core, ctx, steps) -> dict:
    out = request(ctx, geraet="mac", schritte=steps)
    client.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True})
    service.execute_ready(core)
    return client.get(f"/api/zugriff/{out['zugriff_id']}").json()


def test_picture_is_small_and_every_point_maps_back_to_the_screen():
    # Retina: 2880 × 1800 pixels for 1440 × 900 points – never more than one pixel per point
    data, info = schirm.als_jpeg(Image.new("RGB", (2880, 1800)), (0, 0, 1440, 900))
    assert (info["breite"], info["hoehe"], info["faktor"]) == (1440, 900, 1.0)
    assert Image.open(io.BytesIO(data)).format == "JPEG"
    # 4K without scaling: 1600 wide, clicks × 2.4
    _, info = schirm.als_jpeg(Image.new("RGB", (3840, 2160)), (0, 0, 3840, 2160))
    assert info["breite"] == 1600 and Abbild.aus(info).punkt(800, 450) == (1920, 1080)
    # Upright monitor: the longest edge counts
    _, info = schirm.als_jpeg(Image.new("RGB", (1440, 2560)), (0, 0, 1440, 2560))
    assert (info["breite"], info["hoehe"]) == (900, 1600)
    # A window: its corner is the origin of the picture
    view = Abbild.aus(schirm.als_jpeg(Image.new("RGB", (500, 300)), (700, 200, 500, 300))[1])
    assert view.punkt(10, 20) == (710, 220) and view.bild(710, 220) == (10, 20)


def test_window_frame_is_cut_to_the_screen():
    screen = (0, 0, 1440, 900)
    assert schirm.zuschneiden((-8, -8, 1456, 916), screen) == screen  # maximised window sticks out
    assert schirm.zuschneiden((1200, 100, 600, 400), screen) == (1200, 100, 240, 400)
    assert schirm.zuschneiden((-32000, -32000, 160, 28), screen) is None  # minimised


def test_picture_of_the_front_window_moves_the_click_points(mac, core, fake):
    enable(mac, ["sehen", "bedienen"])
    ctx = tool_ctx(core)
    done = allow(mac, core, ctx, [{"aktion": "bildschirm", "bereich": "Fenster"}, {"aktion": "elemente"},
                                  {"aktion": "klicken", "x": 17, "y": 17}])
    assert done["fehler"] == "" and done["schritte"][0]["text"] == "Bildschirmfoto nur vom vorderen Fenster machen"
    assert done["ergebnis"][0]["ergebnis"] == "Bildschirmfoto des vorderen Fensters 561 × 381"
    listed = {e["name"]: (e["x"], e["y"]) for e in done["ergebnis"][1]["liste"]}
    assert listed["Schließen"] == (17, 17)  # in points of the window picture …
    assert listed["Ablage"] == (-265, -165)  # … the menu bar lies above it and stays usable
    assert ("klicken", 397, 197, False, False) in fake.calls  # window at 380, 180
    # The mapping is remembered for the next request
    done = allow(mac, core, ctx, [{"aktion": "klicken", "x": -265, "y": -165}])
    assert fake.calls[-2] == ("klicken", 115, 15, False, False) and done["fehler"] == ""


def test_another_scale_in_between_does_not_look_like_moved_controls(mac, core, fake):
    enable(mac, ["sehen", "bedienen"])
    ctx = tool_ctx(core)
    allow(mac, core, ctx, [{"aktion": "elemente"}])
    done = allow(mac, core, ctx, [{"aktion": "bildschirm", "bereich": "fenster"},
                                  {"aktion": "klicken", "element": "Vollbild"}])
    text = done["ergebnis"][-1]["ergebnis"]
    assert "0 verschoben" in text and "1 geändert" in text
    old = [{"rolle": "Knopf", "name": "A", "x": 100, "y": 50}]
    assert elemente.umrechnen(old, Abbild(2.0), Abbild(1.0, 150, 0))[0] == {"rolle": "Knopf", "name": "A", "x": 50, "y": 100}


def test_only_known_areas_are_accepted():
    assert aktionen.schritt({"aktion": "screenshot", "bereich": "/etc"}) == {"aktion": "bildschirm"}
    assert aktionen.schritt({"aktion": "bildschirm", "bereich": "window"}) == {"aktion": "bildschirm", "bereich": "fenster"}


class FakeLib:
    """CoreGraphics and CoreFoundation, as far as ``schirm.mac_bild`` uses them: a 4 × 2 picture with padded rows."""

    def __init__(self, allowed: bool = True, image: int = 7):
        self.allowed, self.image, self.freed, self.asked = allowed, image, [], None
        row = bytes((30, 20, 10, 255)) * 4 + bytes(8)  # B, G, R, X
        self.raw = ctypes.create_string_buffer(row * 2, len(row) * 2)

    def CGMainDisplayID(self): return 1
    def CGDisplayBounds(self, _): return schirm._CGRect(0, 0, 1440, 900)
    def CGPreflightScreenCaptureAccess(self): return self.allowed
    def CGWindowListCreateImage(self, rect, *flags):
        self.asked = ((rect.x, rect.y, rect.b, rect.h), flags)
        return self.image
    def CGImageGetWidth(self, _): return 4
    def CGImageGetHeight(self, _): return 2
    def CGImageGetBytesPerRow(self, _): return 24
    def CGImageGetBitsPerPixel(self, _): return 32
    def CGImageGetDataProvider(self, _): return 8
    def CGDataProviderCopyData(self, _): return 9
    def CGImageRelease(self, ref): self.freed.append(ref)
    def CFRelease(self, ref): self.freed.append(ref)
    def CFDataGetLength(self, _): return len(self.raw)
    def CFDataGetBytePtr(self, _): return ctypes.addressof(self.raw)


def test_mac_picture_comes_from_coregraphics_and_is_released(monkeypatch):
    lib = FakeLib()
    monkeypatch.setattr(schirm, "_cg", (lib, lib))
    image = schirm.mac_bild((10, 20, 4, 2))
    assert image.size == (4, 2) and image.getpixel((3, 1)) == (10, 20, 30)
    assert lib.asked == ((10, 20, 4, 2), (1, 0, 16)) and lib.freed == [9, 7]


@pytest.mark.parametrize("lib", [FakeLib(allowed=False), FakeLib(image=0)])
def test_mac_falls_back_to_screencapture(monkeypatch, lib):
    monkeypatch.setattr(schirm, "_cg", (lib, lib))
    monkeypatch.setenv("AEGIS_ZUGRIFF_HELFER", "aus")
    seen = []

    def runner(cmd, timeout=20.0, env=None):
        import subprocess
        seen.append(cmd[0])
        if cmd[0].endswith("screencapture"):
            Image.effect_noise((2880, 1800), 60).save(cmd[-1], "PNG")
        return subprocess.CompletedProcess(cmd, 0, "1440", "")
    monkeypatch.setattr(plattform, "_runner", runner)
    _, info = plattform.MacSteuerung().bildschirm()
    assert info["breite"] == 1440 and info["faktor"] == 1.0
    assert seen == ["/usr/sbin/screencapture", "/usr/bin/osascript"]


def test_windows_picture_of_window_and_screen(monkeypatch):
    asked = []
    monkeypatch.setattr(schirm, "windows_schirme", lambda: [schirm.Schirm(1, (0.0, 0.0, 1600.0, 900.0))])
    monkeypatch.setattr(schirm, "windows_fenster", lambda: (1000.0, 100.0, 800.0, 500.0))
    monkeypatch.setattr(schirm, "windows_bild", lambda rect: (asked.append(rect), Image.new(
        "RGB", (round(rect[2]), round(rect[3]))))[1])
    ctl = plattform.WindowsSteuerung()
    monkeypatch.setattr(ctl, "_user32", lambda: None)
    assert ctl.bildschirm()[1]["breite"] == 1600
    _, info = ctl.bildschirm("fenster")
    assert asked == [(0.0, 0.0, 1600.0, 900.0), (1000.0, 100.0, 600.0, 500.0)] and info["x0"] == 1000.0

    def locked(rect):
        raise OSError("screen grab failed")
    monkeypatch.setattr(schirm, "windows_bild", locked)
    with pytest.raises(aktionen.ZugriffError, match="gesperrt"):
        ctl.bildschirm()
