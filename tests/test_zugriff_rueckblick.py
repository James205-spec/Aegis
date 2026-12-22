"""Accessibility first (nightly list D7, 0.93.0): after steps that change the screen the computer looks at the controls
of the front window once more and reports only what changed – a screenshot only when the window reports nothing."""
from __future__ import annotations

import json

import pytest

from aegis.zugriff import aktionen, elemente, plattform, service

from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401 – fixtures

LOOK = {"aktion": "elemente", "nachher": True}


def E(rolle, name, x, y, zusatz=""):  # noqa: N802 – short helper for element dicts
    return elemente.element(rolle, name, x, y, zusatz)


class Screen(plattform.FakeSteuerung):
    """A fake Mac whose controls the test sets (raw accessibility items in screen points)."""

    def __init__(self):
        super().__init__("mac")
        self.items: list[dict] = []
        self.programm = "TextEdit"

    def elemente(self):
        self.calls.append(("elemente",))
        return {"programm": self.programm, "titel": "Brief", "items": list(self.items)}


def raw(rolle, name, x, y, zusatz=""):
    return {"rolle": rolle, "name": name, "x": x - 20, "y": y - 10, "b": 40, "h": 20, "zusatz": zusatz}


@pytest.fixture(autouse=True)
def forget():
    service._GESEHEN.clear()
    yield
    service._GESEHEN.clear()


def test_the_look_is_added_only_after_acting_steps_and_only_with_sight():
    acting = aktionen.schritte([{"aktion": "oeffnen", "programm": "Rechner"}, {"aktion": "tippen", "text": "1+1="}])
    assert aktionen.mit_rueckblick(acting, ["sehen", "programme", "bedienen"])[-1] == LOOK
    assert aktionen.mit_rueckblick(acting, ["programme", "bedienen"]) == acting  # no right to see: nothing added
    looking = aktionen.schritte([{"aktion": "bildschirm"}, {"aktion": "fenster"}])
    assert aktionen.mit_rueckblick(looking, ["sehen"]) == looking  # nothing changed on screen
    own = aktionen.schritte([{"aktion": "klicken", "element": "OK"}, {"aktion": "elemente"}, {"aktion": "warten"}])
    assert aktionen.mit_rueckblick(own, ["sehen", "bedienen"]) == own  # the model already looks itself
    assert aktionen.beschreiben(LOOK).startswith("Danach: melden, was sich an Knöpfen und Feldern geändert hat")
    assert aktionen.rechte_fuer([LOOK]) == ["sehen"]


def test_the_look_survives_the_second_check_on_the_computer_and_may_be_the_13th_step():
    twelve = [{"aktion": "tasten", "tasten": "Tab"}] * 12
    steps = aktionen.mit_rueckblick(aktionen.schritte(twelve), ["sehen", "bedienen"])
    again = aktionen.schritte(json.loads(json.dumps(steps)))
    assert len(again) == 13 and again[-1] == LOOK
    with pytest.raises(aktionen.ZugriffError):
        aktionen.schritte(twelve + [{"aktion": "elemente"}])  # a 13th own step is still too many


def test_change_list():
    before = [E("Knopf", "Sichern", 100, 50), E("Textfeld", "Name", 200, 80, "Inhalt „Brief“"),
              E("Schalter", "Autosave", 300, 50, "aus"), E("Knopf", "Abbrechen", 160, 50)]
    after = [E("Knopf", "Sichern", 100, 50), E("Textfeld", "Name", 200, 80, "Inhalt „Brief an Mia“"),
             E("Schalter", "Autosave", 340, 50, "an"), E("Knopf", "Ersetzen", 400, 300)]
    diff = elemente.aenderungen(before, after)
    assert [e["name"] for e in diff["neu"]] == ["Ersetzen"] and [e["name"] for e in diff["weg"]] == ["Abbrechen"]
    assert [(o["zusatz"], e["zusatz"]) for o, e in diff["geaendert"]] == [
        ("Inhalt „Brief“", "Inhalt „Brief an Mia“"), ("aus", "an")]
    assert diff["gleich"] == 1
    text = elemente.aenderungen_text({"programm": "TextEdit", "titel": "Brief"}, diff)
    assert "1 neu, 1 weg, 2 geändert, 0 verschoben, 1 gleich" in text
    assert "+ Knopf „Ersetzen“ bei x 400, y 300" in text and "- Knopf „Abbrechen“" in text
    assert "~ Schalter „Autosave“: aus → an" in text
    moved = elemente.aenderungen([E("Knopf", "OK", 10, 10)], [E("Knopf", "OK", 10, 60)])
    assert [e["y"] for e in moved["verschoben"]] == [60]
    same = elemente.aenderungen_text(None, elemente.aenderungen(before, before))
    assert same.startswith("Keine Änderung an den Bedienelementen (4 gleich)")


def test_runner_reports_the_full_list_first_and_then_only_changes(monkeypatch):
    ctl = Screen()
    monkeypatch.setattr(plattform, "_instance", ctl)
    ctl.items = [raw("AXButton", "Sichern", 100, 50), raw("AXButton", "Abbrechen", 160, 50)]
    row = {"schritte": json.dumps([{"aktion": "tasten", "tasten": ["cmd", "s"]}, LOOK]), "decided_via": "chat",
           "user_id": 1}
    first = service._run_steps(None, row, {})["schritte"][-1]
    assert "Bedienelemente (Mitte" in first["ergebnis"] and "Knopf „Sichern“" in first["ergebnis"]

    ctl.items = [raw("AXButton", "Sichern", 100, 50), raw("AXButton", "Ersetzen", 400, 300)]
    second = service._run_steps(None, row, {})["schritte"][-1]
    assert "Geändert seit dem letzten Blick" in second["ergebnis"]
    assert "+ Knopf „Ersetzen“" in second["ergebnis"] and "- Knopf „Abbrechen“" in second["ergebnis"]
    assert "Knopf „Sichern“ bei" not in second["ergebnis"]  # unchanged elements are only counted
    assert second["aenderungen"]["neu"] == 1 and second["aenderungen"]["gleich"] == 1

    ctl.programm = "Rechner"  # another program in front: the full list again
    third = service._run_steps(None, row, {})["schritte"][-1]
    assert "Bedienelemente (Mitte" in third["ergebnis"]

    # another user on the same computer never gets someone else's last look as the base
    other = service._run_steps(None, row | {"user_id": 2}, {})["schritte"][-1]
    assert "Bedienelemente (Mitte" in other["ergebnis"]


def test_an_empty_tree_falls_back_to_a_screenshot(mac, core, fake):
    ctl = Screen()
    plattform.set_steuerung(ctl)
    try:
        row = {"schritte": json.dumps([{"aktion": "klicken", "x": 10, "y": 10}, LOOK]), "decided_via": "chat",
               "user_id": core.db.val("SELECT id FROM users WHERE role = 'admin'")}
        result = service._run_steps(core, row, {})
        last = result["schritte"][-1]
        assert last["ok"] and last["ergebnis"].startswith("Das Fenster meldet keine Bedienelemente")
        assert "Bildschirmfoto" in last["ergebnis"] and len(result["dateien"]) == 1
        assert [c[0] for c in ctl.calls] == ["klicken", "elemente", "bildschirm"]
    finally:
        plattform.set_steuerung(fake)


def test_requests_get_the_look_only_where_the_rights_allow_it(mac, core, fake):
    ctx = tool_ctx(core)
    enable(mac, ["sehen", "programme", "bedienen"])
    out = request(ctx, geraet="mac", schritte=[{"aktion": "oeffnen", "programm": "Rechner"}])
    assert out["schritte"][-1].startswith("Danach: melden")
    enable(mac, ["programme", "bedienen"])
    out = request(ctx, geraet="mac", schritte=[{"aktion": "oeffnen", "programm": "Notizen"}])
    assert len(out["schritte"]) == 1  # without the right to see, no look is added – and nothing fails
