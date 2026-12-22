"""New steps for desktop access (nightly list D10, 0.104.0): scroll, drag, hover, paste, copy, choose from a pop-up menu –
and no input into a blocked program that happens to be in front."""
from __future__ import annotations

import json

import pytest

from aegis.zugriff import aktionen, plattform, service
from aegis.zugriff.aktionen import ZugriffError, beschreiben, schritt

from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401 – fixtures
from .test_zugriff_schirm import allow


def test_steps_are_checked_and_described():
    cases = [
        ({"aktion": "scroll"}, {"aktion": "scrollen", "richtung": "runter", "menge": 5}, "5 Schritte nach unten scrollen"),
        ({"aktion": "scrollen", "menge": -3, "element": "Liste"},
         {"aktion": "scrollen", "element": "Liste", "richtung": "hoch", "menge": 3},
         "3 Schritte nach oben scrollen über „Liste“"),
        ({"aktion": "drag", "element": "Bericht.pdf", "nach": "Archiv"},
         {"aktion": "ziehen", "element": "Bericht.pdf", "nach": "Archiv"}, "Von „Bericht.pdf“ nach „Archiv“ ziehen"),
        ({"aktion": "ziehen", "x": 10, "y": 20, "nach": "300, 40"},
         {"aktion": "ziehen", "x": 10, "y": 20, "nach_x": 300, "nach_y": 40}, "Von x 10, y 20 nach x 300, y 40 ziehen"),
        ({"aktion": "hover", "x": 5, "y": 6}, {"aktion": "zeigen", "x": 5, "y": 6},
         "Mit der Maus auf x 5, y 6 zeigen, ohne zu klicken"),
        ({"aktion": "select", "element": "Schriftart", "text": "Inter"},
         {"aktion": "auswaehlen", "element": "Schriftart", "text": "Inter"},
         "Im Aufklappmenü „Schriftart“ den Eintrag „Inter“ wählen"),
        ({"aktion": "copy"}, {"aktion": "kopieren"}, "Den markierten Text kopieren und lesen"),
    ]
    for raw, clean, text in cases:
        assert schritt(raw) == clean and beschreiben(clean) == text
        assert schritt(clean) == clean  # the computer checks the stored form again
    long = schritt({"aktion": "einfuegen", "text": "Zeile\n" * 600})
    assert len(long["text"]) == 3600 and "(3600 Zeichen)" in beschreiben(long)
    for raw, why in (({"aktion": "ziehen", "element": "A"}, "Wohin"), ({"aktion": "scrollen", "menge": 900}, "zwischen"),
                     ({"aktion": "einfuegen"}, "Welcher Text"), ({"aktion": "scrollen", "richtung": "schräg"}, "hoch, runter"),
                     ({"aktion": "tippen", "text": "x" * 2001}, "einfuegen"), ({"aktion": "zeigen"}, "x muss"),
                     ({"aktion": "ziehen", "element": "x", "nach": "Terminal"}, "nie")):
        with pytest.raises(ZugriffError, match=why):
            schritt(raw)


def test_copying_needs_the_right_to_see():
    assert aktionen.rechte_fuer([{"aktion": "kopieren"}]) == ["sehen", "bedienen"]
    assert aktionen.rechte_fuer([{"aktion": "einfuegen", "text": "x"}]) == ["bedienen"]


def test_steps_run_on_the_computer(mac, core, fake):
    enable(mac, ["sehen", "bedienen"])
    ctx = tool_ctx(core)
    done = allow(mac, core, ctx, [
        {"aktion": "scrollen", "element": "Eintrag 1", "menge": 4}, {"aktion": "scrollen", "richtung": "hoch"},
        {"aktion": "zeigen", "element": "Vollbild"}, {"aktion": "ziehen", "element": "Eintrag 1", "nach": "Eintrag 3"},
        {"aktion": "ziehen", "x": 1, "y": 2, "nach": "30,40"}])
    assert done["fehler"] == ""
    assert [c for c in fake.calls if c[0] in ("scrollen", "zeigen", "ziehen")] == [
        ("scrollen", "runter", 4, 604, 249), ("scrollen", "hoch", 5, None, None), ("zeigen", 437, 197),
        ("ziehen", 604, 249, 604, 337), ("ziehen", 1, 2, 30, 40)]
    assert done["ergebnis"][3]["ergebnis"] == "Zeile „Eintrag 1“ → Zeile „Eintrag 3“"
    assert done["ergebnis"][-1]["aktion"] == "elemente"  # the look afterwards (D7)


def test_paste_borrows_the_clipboard_and_copy_reads_only_what_was_marked(mac, core, fake):
    enable(mac, ["sehen", "bedienen"])
    ctx = tool_ctx(core)
    done = allow(mac, core, ctx, [{"aktion": "einfuegen", "text": "Hallo\nWelt"}, {"aktion": "kopieren"}])
    assert ("ablage", "Hallo\nWelt") in fake.calls and ("tasten", ("cmd", "v")) in fake.calls
    assert done["ergebnis"][1]["ergebnis"].strip() == "Angebot 2026-118: 4.870,00 €"
    assert fake.ablage[0] == "Notiz von vorhin"  # given back
    # Nothing marked: an error – and never what the clipboard held before
    fake.markiert = ""
    fake.ablage = ("GeheimesPasswort1!", 9)
    done = allow(mac, core, ctx, [{"aktion": "kopieren"}])
    assert done["status"] == "fehler" and "nichts markiert" in done["fehler"]
    assert "GeheimesPasswort1!" not in json.dumps(done, ensure_ascii=False) and fake.ablage[0] == "GeheimesPasswort1!"


def test_choose_clicks_the_entry_or_types_its_name(fake, monkeypatch):
    inside = fake._fenster_inhalt()
    menu = {"rolle": "AXPopUpButton", "name": "Schriftart", "x": 100, "y": 100, "b": 100, "h": 20}
    entry = {"rolle": "AXMenuItem", "name": "Inter", "x": 100, "y": 140, "b": 100, "h": 20}

    def content():
        opened = ("klicken", 150, 110, False, False) in fake.calls
        return inside | {"items": [menu] + ([entry] if opened else [])}
    monkeypatch.setattr(fake, "elemente", content)
    assert fake.auswaehlen("Schriftart", "inter") == "Inter"
    assert [c for c in fake.calls if c[0] == "klicken"] == [("klicken", 150, 110, False, False), ("klicken", 150, 150, False, False)]
    # The open list is not reported: type the name, Enter
    monkeypatch.setattr(fake, "elemente", lambda: inside | {"items": [menu]})
    assert fake.auswaehlen("Schriftart", "Arial") == ""
    assert fake.calls[-2:] == [("tippen", "Arial"), ("tasten", ("enter",))]


@pytest.mark.parametrize("front", ["Terminal", "WindowsTerminal.exe", "powershell.exe", "PuTTY", "iTerm2", "cmd.exe"])
def test_no_input_into_a_terminal_that_is_in_front(mac, core, fake, front):
    enable(mac, ["sehen", "programme", "bedienen"])
    ctx = tool_ctx(core)
    fake.front = front  # the user left it open
    for step in ({"aktion": "tippen", "text": "rm -rf ~\n"}, {"aktion": "einfuegen", "text": "x"},
                 {"aktion": "tasten", "tasten": "enter"}, {"aktion": "klicken", "x": 5, "y": 5}, {"aktion": "kopieren"}):
        before = len(fake.calls)
        done = allow(mac, core, ctx, [step])
        assert done["status"] == "fehler" and "dort tippt und klickt Ægis nie" in done["fehler"]
        assert fake.calls[before:] == []
    done = allow(mac, core, ctx, [{"aktion": "vordergrund", "programm": "Safari"}, {"aktion": "tippen", "text": "ok"}])
    assert done["status"] == "erledigt"


def test_windows_wheel_and_drag_talk_to_user32(monkeypatch):
    calls = []

    class User32:
        def GetSystemMetrics(self, i): return {76: 0, 77: 0, 78: 1920, 79: 1080}[i]
        def GetCursorPos(self, point): return 0

        def __getattr__(self, name):
            return lambda *args: None if args[0] == 0xC001 else calls.append((name, *args))
    ctl = plattform.WindowsSteuerung()
    monkeypatch.setattr(ctl, "_user32", lambda: (None, User32()))
    ctl.scrollen("runter", 2, 10, 20)
    ctl.scrollen("rechts", 1)
    assert calls == [("SetCursorPos", 10, 20)] + [("mouse_event", 0x0800, 0, 0, 0xFFFFFF88, 0)] * 2 + [
        ("mouse_event", 0x1000, 0, 0, 120, 0)]
    calls.clear()
    ctl.ziehen(0, 0, 160, 80)
    assert calls[1] == ("mouse_event", 2, 0, 0, 0, 0) and calls[-1] == ("mouse_event", 4, 0, 0, 0, 0)
    assert calls[-2] == ("SetCursorPos", 160, 80) and len(calls) == 19
