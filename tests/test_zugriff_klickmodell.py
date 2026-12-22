"""Nightly list D13: a small local model finds the place to click; the big model only plans."""
from __future__ import annotations

import base64
import io
from json import dumps
import time

import httpx
import pytest
from PIL import Image

from aegis.finetune import klicks
from aegis.zugriff import klickmodell, service
from aegis.zugriff.klickmodell import folgen

from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401
from .test_zugriff_schirm import allow

ALLE = ["sehen", "programme", "bedienen"]
GUT = {"model": "aegis-klick:latest", "label": "Klick 2B", "job_id": "j1", "device": "", "hits": 82.0, "traps": 20, "traps_clicked": 1}


class Ollama:
    """Answers like Ollama on this computer; ``antwort`` is what the click model says."""

    def __init__(self):
        self.antwort = {"point_2d": [500, 500], "label": ""}
        self.installiert = ["aegis-klick:latest"]
        self.fragen: list[dict] = []
        self.vorher = lambda: None

    def get(self, url, **kw):
        assert url == "http://127.0.0.1:11434/api/tags"
        return httpx.Response(200, json={"models": [{"name": n} for n in self.installiert]})

    def post(self, url, json=None, **kw):  # noqa: A002
        self.vorher()
        if url.endswith("/api/chat"):
            self.fragen.append(json)
        text = self.antwort if isinstance(self.antwort, str) else dumps(self.antwort, ensure_ascii=False)
        return httpx.Response(200, json={"message": {"content": text}}, request=httpx.Request("POST", url))


@pytest.fixture
def ollama(monkeypatch, mac, fake):  # noqa: F811
    enable(mac, ALLE)
    server = Ollama()
    monkeypatch.setattr(klickmodell.httpx, "get", server.get)
    monkeypatch.setattr(klickmodell.httpx, "post", server.post)
    monkeypatch.setattr(klicks, "models", lambda db: [GUT])
    klickmodell.vergessen()
    yield server
    klickmodell.vergessen()


def _klick(mac, core, name="Zahnrad", **more):  # noqa: F811
    return allow(mac, core, tool_ctx(core), [{"aktion": "klicken", "element": name} | more])


def test_a_name_nobody_reports_is_found_on_the_picture(mac, core, fake, ollama):  # noqa: F811
    done = _klick(mac, core)
    assert done["fehler"] == ""
    assert ("klicken", 720, 450, False, False) in fake.calls  # the middle of 1440 × 900 points
    entry = done["ergebnis"][0]
    assert "vom Klick-Modell „Klick 2B“ am Bild gefunden" in entry["ergebnis"]
    assert entry["klickmodell"] == "Klick 2B" and entry["klickmodell_ms"] >= 0
    asked = ollama.fragen[0]
    assert asked["model"] == GUT["model"] and asked["options"]["temperature"] == 0 and asked["stream"] is False
    assert asked["messages"][-1]["content"] == "Klick auf „Zahnrad“"
    picture = Image.open(io.BytesIO(base64.b64decode(asked["messages"][-1]["images"][0])))
    assert picture.size == klicks.fitted(1440, 900)


def test_the_list_of_controls_comes_first(mac, core, fake, ollama):  # noqa: F811
    done = _klick(mac, core, "Vollbild")
    assert done["fehler"] == "" and not ollama.fragen and "Klick-Modell" not in done["ergebnis"][0]["ergebnis"]


def test_second_monitor(mac, core, fake, ollama):  # noqa: F811
    fake.zweiter_schirm()
    fake.front = "Mail"
    ollama.antwort = {"point_2d": [350, 400], "label": ""}
    assert _klick(mac, core)["fehler"] == ""
    # 1920 × 1080 points with the corner at -1920, -120, whatever the size of the picture
    x, y = next(c for c in fake.calls if c[0] == "klicken")[1:3]
    assert abs(x - (-1920 + 672)) <= 2 and abs(y - (-120 + 432)) <= 2


@pytest.mark.parametrize("antwort", [
    {"point_2d": None, "reason": "fehlt"}, {"point_2d": None, "reason": "gesperrt"}, "Ich sehe einen Knopf.",
    {"point_2d": [10, 990], "label": ""}])  # the last one: beside the front window
def test_no_answer_or_beside_the_window_goes_back_to_the_big_model(mac, core, fake, ollama, antwort):  # noqa: F811
    ollama.antwort = antwort
    done = _klick(mac, core)
    assert "gibt es kein Element „Zahnrad“" in done["fehler"] and len(ollama.fragen) == 1
    assert not [c for c in fake.calls if c[0] == "klicken"]


def test_ollama_down_is_like_no_model(mac, core, fake, ollama, monkeypatch):  # noqa: F811
    def down(*a, **kw):
        raise httpx.ConnectError("zu")
    monkeypatch.setattr(klickmodell.httpx, "post", down)
    assert "gibt es kein Element" in _klick(mac, core)["fehler"]
    monkeypatch.setattr(klickmodell.httpx, "get", down)
    klickmodell.vergessen()
    assert klickmodell.modell(core) is None and klickmodell.stand(core) == {"art": "woanders", "name": "Klick 2B"}


@pytest.mark.parametrize("change, state", [({"hits": 41.0}, "schwach"), ({"hits": None}, "schwach"),
                                           ({"traps_clicked": 5}, "schwach"), ({"model": "anders"}, "woanders")])
def test_only_a_proven_model_on_this_computer_is_used(core, ollama, monkeypatch, change, state):
    monkeypatch.setattr(klicks, "models", lambda db: [GUT | change])
    klickmodell.vergessen()
    assert klickmodell.modell(core) is None and klickmodell.stand(core)["art"] == state


def test_best_usable_model_wins(core, ollama, monkeypatch):
    monkeypatch.setattr(klicks, "models", lambda db: [GUT | {"model": "auf-dem-pc", "hits": 95.0}, GUT])
    klickmodell.vergessen()
    assert klickmodell.modell(core).name == GUT["model"]


def test_never_a_model_on_another_machine(core, ollama):
    core.set("ollama_url", "http://192.168.1.20:11434")
    klickmodell.vergessen()
    assert klickmodell.modell(core) is None and klickmodell.stand(core)["art"] == "woanders"


# --- safety -----------------------------------------------------------------------------------------------------------
def _knopf(fake, name, **more):  # noqa: F811
    before = fake._fenster_inhalt
    fake._fenster_inhalt = lambda: (d := before()) | {"items": [*d["items"], {
        "rolle": "AXButton", "name": name, "x": 700, "y": 430, "b": 60, "h": 40} | more]}


def test_veto_for_a_button_with_consequences(mac, core, fake, ollama):  # noqa: F811
    _knopf(fake, "Jetzt kaufen")
    done = _klick(mac, core, "Weiter")
    assert "„Jetzt kaufen“" in done["fehler"] and "nur, wenn der Schritt es genau so nennt" in done["fehler"]
    assert not [c for c in fake.calls if c[0] == "klicken"]


def test_veto_by_what_the_model_read(mac, core, fake, ollama):  # noqa: F811
    ollama.antwort = {"point_2d": [500, 500], "label": "Endgültig löschen"}
    assert "Endgültig löschen" in _klick(mac, core, "Weiter")["fehler"]
    assert not [c for c in fake.calls if c[0] == "klicken"]


def test_veto_for_greyed_out_and_blocked(mac, core, fake, ollama):  # noqa: F811
    _knopf(fake, "Fertigstellen", zusatz="nicht verfügbar")
    assert "ausgegraut" in _klick(mac, core, "Haken oben")["fehler"]
    _knopf(fake, "Terminal", b=30, h=30, x=705, y=435)
    assert "klickt Ægis nie" in _klick(mac, core, "Schwarzes Symbol")["fehler"]
    assert not [c for c in fake.calls if c[0] == "klicken"]


def test_consequences_are_recognised_without_false_friends():
    assert folgen("Senden") == {"senden"} and folgen("Zahlungspflichtig bestellen") == {"bezahlen"}
    assert folgen("Absender") == folgen("Zahlenformat") == folgen("Ordner öffnen") == folgen("Weiter") == set()


def test_window_changed_while_the_model_was_looking(mac, core, fake, ollama):  # noqa: F811
    ollama.vorher = lambda: fake._nach_vorn("Mail")
    assert "hat sich das vordere Fenster geändert" in _klick(mac, core)["fehler"]
    assert not [c for c in fake.calls if c[0] == "klicken"]


def test_no_picture_without_the_right_with_the_switch_off_or_of_passwords(mac, core, fake, ollama):  # noqa: F811
    fake.front = "1Password"
    assert _klick(mac, core)["fehler"] and not ollama.fragen
    fake.front = "Safari"
    body = {"aktiv": True, "rechte": ALLE, "klickmodell": False}
    assert mac.put("/api/zugriff/dieser-rechner", json=body).json()["klickmodell"] is False
    assert _klick(mac, core)["fehler"] and not ollama.fragen
    mac.put("/api/zugriff/dieser-rechner", json={"aktiv": True, "rechte": ["programme", "bedienen"], "klickmodell": True})
    assert _klick(mac, core)["fehler"] and not ollama.fragen


def test_stop_does_not_wait_for_the_model(mac, core, fake, ollama):  # noqa: F811
    def slow():
        service.WAECHTER.stoppen("esc", melden=False)
        time.sleep(3)
    ollama.vorher = slow
    start = time.monotonic()
    done = _klick(mac, core)
    assert time.monotonic() - start < 2 and "Gestoppt" in done["fehler"]
    assert not [c for c in fake.calls if c[0] == "klicken"]
    with service.WAECHTER.anfrage(False):
        pass


def test_settings_say_which_model_and_a_window_without_controls_says_how(mac, core, fake, ollama):  # noqa: F811
    here = mac.get("/api/zugriff").json()["dieser_rechner"]
    assert here["klickmodell"] is True and here["klickmodell_stand"] == {"art": "bereit", "name": "Klick 2B", "treffer": 82}
    fake._fenster_inhalt = lambda: {"programm": "Spiel", "titel": "", "items": []}
    done = allow(mac, core, tool_ctx(core), [{"aktion": "tippen", "text": "a"}])
    assert "Klicken geht trotzdem per Beschriftung" in done["ergebnis"][-1]["ergebnis"]


def test_model_is_loaded_when_a_live_session_starts(core, ollama, monkeypatch):
    seen = []
    monkeypatch.setattr(klickmodell.httpx, "post", lambda url, json=None, **kw: seen.append((url, json)))
    klickmodell.vorladen(core)
    end = time.monotonic() + 3
    while not seen and time.monotonic() < end:
        time.sleep(0.02)
    assert seen[0][0].endswith("/api/generate") and seen[0][1]["model"] == GUT["model"]
