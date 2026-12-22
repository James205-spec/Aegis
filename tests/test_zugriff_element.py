"""Click by element name (nightly list D6, 0.90.0): the target computer finds the button in the accessibility tree and
clicks its centre – no screenshot and no coordinates from the model."""
from __future__ import annotations

import json

import pytest

from aegis.zugriff import aktionen, elemente, plattform
from aegis.zugriff.aktionen import ZugriffError


def _items(*specs):
    return [{"rolle": r, "name": n, "x": x, "y": y, "b": b, "h": h, **({"zusatz": z} if z else {})}
            for r, n, x, y, b, h, z in specs]


def test_steps_accept_a_name_instead_of_coordinates():
    step = aktionen.schritt({"aktion": "klicken", "element": " „Speichern“ "})
    assert step == {"aktion": "klicken", "element": "Speichern"}
    assert aktionen.beschreiben(step) == "Klick auf „Speichern“ im vorderen Fenster"
    both = aktionen.schritt({"aktion": "click", "knopf": "OK", "rolle": "Knopf", "nummer": "2", "doppelt": True})
    assert both == {"aktion": "klicken", "element": "OK", "rolle": "Knopf", "nummer": 2, "doppelt": True}
    assert aktionen.beschreiben(both) == "Doppelklick auf Knopf „OK“ (Treffer 2) im vorderen Fenster"
    assert aktionen.rechte_fuer([step]) == ["bedienen"]  # the same right as a click by coordinates
    # coordinates still work, and win when both are given (they come from a list the model has seen)
    assert aktionen.schritt({"aktion": "klicken", "x": 10, "y": 20, "element": "OK"}) == \
        {"aktion": "klicken", "x": 10, "y": 20}
    with pytest.raises(ZugriffError):
        aktionen.schritt({"aktion": "klicken", "element": "x" * 121})
    with pytest.raises(ZugriffError):
        aktionen.schritt({"aktion": "klicken", "element": "OK", "nummer": 99})
    with pytest.raises(ZugriffError):
        aktionen.schritt({"aktion": "klicken"})  # neither a name nor coordinates


def test_blocked_programs_cannot_be_clicked_by_name():
    for name in ("Terminal", "Windows PowerShell", "Eingabeaufforderung", "Skript-Editor"):
        with pytest.raises(ZugriffError, match="nie"):
            aktionen.schritt({"aktion": "klicken", "element": name})


def test_lookup_prefers_exact_names_and_clickable_roles():
    roh = _items(("AXStaticText", "Speichern", 10, 10, 80, 20, ""),
                 ("AXButton", "Speichern", 200, 300, 90, 30, ""),
                 ("AXButton", "Speichern unter …", 200, 340, 120, 30, ""),
                 ("AXMenuItem", "Alles speichern", 0, 0, 100, 20, ""))
    hit = elemente.finden(roh, "speichern")
    assert hit["rolle_text"] == "Knopf" and (hit["mx"], hit["my"]) == (245, 315)
    assert elemente.finden(roh, "Speichern unter...")["name"] == "Speichern unter …"  # „...“ = „…“
    assert elemente.finden(roh, "alles")["rolle_text"] == "Menüeintrag"  # contained in the name
    assert elemente.finden(roh, "Speichern", rolle_="Text")["rolle_text"] == "Text"
    assert elemente.finden(roh, "Speichern", rolle_="button")["rolle_text"] == "Knopf"  # English role names too
    with pytest.raises(ValueError, match="kein Element"):
        elemente.finden(roh, "Drucken")


def test_ambiguous_names_are_not_guessed():
    roh = _items(("AXButton", "OK", 100, 100, 60, 24, ""), ("AXButton", "OK", 400, 100, 60, 24, ""),
                 ("AXButton", "Abbrechen", 300, 100, 80, 24, ""))
    with pytest.raises(ValueError, match="passt auf 2 Elemente: 1. Knopf „OK“; 2. Knopf „OK“"):
        elemente.finden(roh, "OK")
    assert elemente.finden(roh, "OK", nummer=2)["mx"] == 430
    with pytest.raises(ValueError, match="nur 2 Treffer"):
        elemente.finden(roh, "OK", nummer=3)


def test_greyed_out_buttons_are_not_clicked():
    roh = _items(("Button", "Senden", 10, 10, 80, 30, "nicht verfügbar"))
    with pytest.raises(ValueError, match="nicht verfügbar"):
        elemente.finden(roh, "Senden")
    # an enabled one with the same name wins over the greyed-out one
    roh += _items(("Button", "Senden", 10, 60, 80, 30, ""))
    assert elemente.finden(roh, "Senden")["my"] == 75


@pytest.mark.parametrize("system", ["mac", "windows"])
def test_fake_computer_clicks_the_centre_of_the_named_element(system):
    ctl = plattform.FakeSteuerung(system)
    items = {i["name"]: i for i in ctl.elemente()["items"]}
    ctl.calls.clear()

    def centre(name):
        raw = items[name]
        return round(raw["x"] + raw["b"] / 2), round(raw["y"] + raw["h"] / 2)

    hit = ctl.klicken_element("Schließen")
    assert ctl.calls == [("elemente",), ("klicken", *centre("Schließen"), False, False)]  # one read, one click
    assert hit["name"] == "Schließen" and hit["rolle_text"] == "Knopf"
    ctl.klicken_element("eintrag", nummer=3, doppelt=True)
    assert ctl.calls[-1] == ("klicken", *centre("Eintrag 3"), True, False)


def test_a_partial_name_never_reaches_a_blocked_program():
    class Dock(plattform.FakeSteuerung):
        def elemente(self):
            return {"programm": "Dock", "items": _items(("AXDockItem", "Terminal", 500, 860, 50, 50, ""))}

    ctl = Dock("mac")
    with pytest.raises(ZugriffError, match="nie"):
        ctl.klicken_element("Term")
    assert not [c for c in ctl.calls if c[0] == "klicken"]


def test_service_clicks_by_name_and_reports_screenshot_points(monkeypatch):
    from aegis.zugriff import service

    ctl = plattform.FakeSteuerung("mac")
    monkeypatch.setattr(plattform, "_instance", ctl)
    row = {"schritte": json.dumps([{"aktion": "klicken", "element": "Vollbild"},
                                   {"aktion": "klicken", "element": "Drucken"}]),
           "decided_via": "chat", "user_id": 1}
    result = service._run_steps(None, row, {"faktor": 2.0})
    first, second = result["schritte"]
    assert first["ok"] and first["element"] == "Vollbild"
    clicked = [c for c in ctl.calls if c[0] == "klicken"]
    assert len(clicked) == 1
    _, x, y, *_ = clicked[0]
    # the click goes to screen points, the report speaks in points of the screenshot (factor 2)
    assert first["ergebnis"] == f"Knopf „Vollbild“ bei x {round(x / 2)}, y {round(y / 2)} geklickt"
    assert not second["ok"] and "kein Element „Drucken“" in second["ergebnis"]
    assert result["fehler"].startswith("Schritt 2")


def test_the_tool_offers_the_name():
    from aegis.agent.zugriff_tools import ZUGRIFF_TOOLS

    tool = ZUGRIFF_TOOLS[0]
    step = tool.parameters["properties"]["schritte"]["items"]["properties"]
    assert "element" in step and "nummer" in step
    assert "element: Speichern" in tool.description
