"""Nightly list D15: push-to-talk – the key, waiting while the owner speaks, and „Stopp“ by voice."""
from __future__ import annotations

import threading
import time

import pytest

from aegis.zugriff import plattform, service, sprechtaste
from aegis.zugriff.aktionen import ZugriffError
from aegis.zugriff.waechter import GRUND, WAECHTER

from .conftest import standalone_core  # noqa: F401
from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401
from .test_zugriff_livebild import wait

ALLE = ["sehen", "programme", "bedienen"]


@pytest.fixture
def key(monkeypatch, tmp_path):
    """The key of this computer: down while the file exists."""
    path = tmp_path / "taste"
    monkeypatch.setenv("AEGIS_ZUGRIFF_TASTE", str(path))
    monkeypatch.setattr(sprechtaste, "HALTEN", 0.05)
    yield path
    if sprechtaste._TASTE:
        sprechtaste._TASTE.beenden()
        sprechtaste._TASTE._faden.join(2)
        sprechtaste._TASTE = None
    WAECHTER.weiter()


def on(client, **more):
    res = client.put("/api/zugriff/dieser-rechner", json={"aktiv": True, "rechte": ALLE, "sprechtaste": True} | more)
    assert res.status_code == 200, res.text


@pytest.mark.parametrize("text", ["Stopp!", "stop", "Ægis, halt.", "Nein, hör auf!", "Stopp, stopp, stopp", "Bitte sofort abbrechen"])
def test_stop_words(text):
    assert sprechtaste.ist_stopp(text)


@pytest.mark.parametrize("text", ["", "ja", "nein", "Halte den Termin am Freitag fest", "Stopp die Zeit für den Lauf",
                                  "Wann soll ich das Abo stoppen", "bitte jetzt"])
def test_other_sentences_are_messages(text):
    assert not sprechtaste.ist_stopp(text)


def test_off_by_default_and_only_for_the_owner(mac, core, fake, key, monkeypatch):  # noqa: F811
    enable(mac, ALLE)
    assert mac.get("/api/zugriff/sprechtaste").json() == {"an": False, "nr": 0, "gedrueckt": False}
    assert sprechtaste._TASTE is None
    on(mac)
    assert mac.get("/api/zugriff/sprechtaste").json()["an"]
    assert service.load_local(core)["sprechtaste"]
    enable(mac, ALLE)  # other switches leave it as it is
    assert service.load_local(core)["sprechtaste"]
    owner = service.load_local(core)["owner_id"]
    with monkeypatch.context() as other:
        other.setattr(service, "load_local", lambda c, _real=service.load_local: _real(c) | {"owner_id": owner + 999})
        assert not mac.get("/api/zugriff/sprechtaste").json()["an"]  # somebody else is signed in: hears nothing
    on(mac, sprechtaste=False)
    assert not mac.get("/api/zugriff/sprechtaste").json()["an"] and sprechtaste._TASTE is None


def test_the_page_hears_key_down_and_up(mac, fake, key):  # noqa: F811
    on(mac)
    nr = mac.get("/api/zugriff/sprechtaste").json()["nr"]
    threading.Timer(0.2, key.touch).start()
    start = time.monotonic()
    down = mac.get(f"/api/zugriff/sprechtaste?nr={nr}&warten=10").json()
    assert down == {"an": True, "nr": nr + 1, "gedrueckt": True} and time.monotonic() - start < 3
    assert WAECHTER.sichtbar  # the frame shows that Ægis listens
    key.unlink()
    assert mac.get(f"/api/zugriff/sprechtaste?nr={nr + 1}&warten=10").json() == {"an": True, "nr": nr + 2, "gedrueckt": False}


def test_short_press_shortcut_and_second_page(monkeypatch):
    monkeypatch.setattr(sprechtaste, "HALTEN", 0.15)
    state = {"down": False, "typed": 0}
    key = sprechtaste.Sprechtaste(lambda: state["down"], anschlaege=lambda: state["typed"])
    try:
        state["down"] = True
        time.sleep(0.06)
        state["down"] = False
        time.sleep(0.25)
        assert key.nr == 0  # too short
        state["down"] = True
        time.sleep(0.06)
        state["typed"] = 1  # ⌘C
        time.sleep(0.3)
        assert key.nr == 0
        state["down"] = False
        time.sleep(0.06)
        assert key.warten(0, 0, "app") == {"nr": 0, "gedrueckt": False}
        state["down"] = True
        assert wait(lambda: key.gedrueckt)
        assert key.warten(0, 0.1, "tab") == {"nr": 0, "gedrueckt": False}  # the app listens already
        assert key.warten(0, 0.1, "app") == {"nr": 1, "gedrueckt": True}
    finally:
        key.beenden()
        WAECHTER.weiter()


def test_steps_wait_while_the_owner_speaks(mac, core, fake, key, monkeypatch):  # noqa: F811
    on(mac)
    assert mac.get("/api/zugriff/sprechtaste").json()["an"]
    asked = request(tool_ctx(core), schritte=[{"aktion": "oeffnen", "programm": "Rechner"}])
    key.touch()
    assert wait(lambda: sprechtaste._TASTE.gedrueckt)
    mac.post(f"/api/zugriff/{asked['zugriff_id']}/entscheiden", json={"erlauben": True})
    worker = threading.Thread(target=service.execute_ready, args=(core,))
    worker.start()
    time.sleep(0.5)
    assert worker.is_alive() and "Rechner" not in fake.running
    key.unlink()
    assert wait(lambda: not sprechtaste._TASTE.gedrueckt)
    time.sleep(0.2)
    assert worker.is_alive()  # still being understood
    assert mac.post("/api/zugriff/gesprochen", json={"text": "Und danach bitte die Notizen"}).json() == {"stopp": False, "beendet": 0}
    worker.join(5)
    assert not worker.is_alive() and "Rechner" in fake.running


def test_stop_by_voice_ends_steps_and_session(mac, core, fake, key):  # noqa: F811
    on(mac)
    ctx = tool_ctx(core)
    asked = request(ctx, schritte=[{"aktion": "warten", "sekunden": 8}, {"aktion": "oeffnen", "programm": "Rechner"}])
    mac.post(f"/api/zugriff/{asked['zugriff_id']}/entscheiden", json={"erlauben": True, "sitzung": True})
    worker = threading.Thread(target=service.execute_ready, args=(core,))
    worker.start()
    time.sleep(0.4)
    start = time.monotonic()
    assert mac.post("/api/zugriff/gesprochen", json={"text": "Ægis, stopp!"}).json() == {"stopp": True, "beendet": 1}
    worker.join(5)
    assert not worker.is_alive() and time.monotonic() - start < 3 and "Rechner" not in fake.running
    session = core.db.one("SELECT * FROM desktop_sitzungen ORDER BY started_at DESC")
    assert session["ended_via"] == "sprache"
    assert GRUND["sprache"] in core.db.val("SELECT ergebnis FROM desktop_zugriffe WHERE id = ?", (asked["zugriff_id"],))


def test_spoken_yes_allows_nothing(mac, core, fake, key):  # noqa: F811
    on(mac)
    asked = request(tool_ctx(core), schritte=[{"aktion": "oeffnen", "programm": "Rechner"}])
    assert mac.post("/api/zugriff/gesprochen", json={"text": "Ja, erlauben"}).json() == {"stopp": False, "beendet": 0}
    service.execute_ready(core)
    assert core.db.val("SELECT status FROM desktop_zugriffe WHERE id = ?", (asked["zugriff_id"],)) == "wartet"
    assert "Rechner" not in fake.running


def test_a_pause_never_lasts_for_ever():
    WAECHTER.gestoppt = ""
    WAECHTER.pausieren(0.2)
    start = time.monotonic()
    plattform.nicht_gestoppt()
    assert 0.15 < time.monotonic() - start < 1
    WAECHTER.stoppen("sprache", melden=False)
    WAECHTER.pausieren(5)
    start = time.monotonic()
    with pytest.raises(ZugriffError):
        plattform.nicht_gestoppt()
    assert time.monotonic() - start < 1
    WAECHTER.weiter()
    WAECHTER.gestoppt = ""
    WAECHTER._halt.clear()
