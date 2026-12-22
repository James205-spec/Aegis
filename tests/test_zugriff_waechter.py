"""Stop at once on the computer itself (nightly list D9, 0.101.0): Esc twice or moving the mouse ends the session and the
running request – and Ægis' own clicks never count as the user's."""
from __future__ import annotations

import threading
import time

import pytest

from aegis.zugriff import plattform, service, waechter
from aegis.zugriff.waechter import ESC, MAUS, Anzeige, Erkennung, Waechter

from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401 – fixtures
from .test_zugriff_live import start_live


def play(e: Erkennung, readings) -> str:
    """Feed (time, Esc down?, pointer) and return the first stop."""
    for t, esc, pos in readings:
        if found := e.pruefen(t, esc, pos):
            return found
    return ""


def tap(*times: float):
    return [(t + d, d == 0, (0.0, 0.0)) for t in times for d in (0, 0.05)]


def test_esc_twice_quickly_stops_once_or_slowly_does_not():
    assert play(Erkennung(), tap(1.0, 1.4)) == ESC
    assert play(Erkennung(), tap(1.0)) == "" and play(Erkennung(), tap(1.0, 2.0)) == ""
    assert play(Erkennung(), tap(1.0, 2.0, 2.3)) == ESC  # counted from the last press
    # holding Esc down is one press, however long
    assert play(Erkennung(), [(i * 0.02, True, None) for i in range(100)]) == ""


def move(start: float, per_step: float, steps: int, x0: float = 0.0):
    return [(start + i * 0.016, False, (x0 + i * per_step, 0.0)) for i in range(steps)]


def test_mouse_counts_only_while_acting_and_after_it_lay_still():
    e = Erkennung()
    assert play(e, move(0, 10, 50)) == ""  # not watching the mouse
    e.maus_an(1.0)
    still = [(1.0 + i * 0.016, False, (500.0, 0.0)) for i in range(40)]
    assert play(e, still) == "" and play(e, move(1.7, 10, 10, 500.0)) == MAUS
    # the hand that pressed „Erlauben“ is still moving: no stop …
    e = Erkennung()
    e.maus_an(0.0)
    assert play(e, move(0, 5, 60)) == ""
    # … but whoever keeps using the mouse is working at the computer: stop after two seconds
    assert play(e, move(1.0, 5, 120, 300.0)) == MAUS
    # a knock against the desk is not a movement
    e = Erkennung()
    e.maus_an(0.0)
    assert play(e, [(i * 0.016, False, (100.0 + (i % 2), 0.0)) for i in range(30)] +
                [(1 + i * 0.2, False, (100.0 + 5 * i, 0.0)) for i in range(20)]) == ""


def test_own_clicks_and_own_esc_do_not_count():
    e = Erkennung()
    e.maus_an(0.0)
    play(e, [(i * 0.016, False, (0.0, 0.0)) for i in range(40)])
    e.vergessen()  # Ægis clicked somewhere else
    assert play(e, [(1.0 + i * 0.016, False, (900.0, 500.0)) for i in range(40)]) == ""
    e.vergessen()  # Ægis pressed Esc; it is still down at the next reading, then the user presses once
    assert play(e, [(2.0, True, None), (2.05, False, None), (2.2, True, None), (2.25, False, None)]) == ""


class Hand(Anzeige):
    """A computer whose keys and mouse the test moves."""

    def __init__(self):
        self.taste, self.pos, self.offen, self.texte = False, (0.0, 0.0), 0, []

    def oeffnen(self, text): self.offen += 1; self.texte.append(text)
    def schliessen(self): self.offen -= 1
    def esc(self): return self.taste
    def zeiger(self): return self.pos

    def zweimal_esc(self):
        for down in (True, False, True, False):
            self.taste = down
            time.sleep(0.05)


@pytest.fixture
def hand(monkeypatch):
    found = Hand()
    watch = Waechter(lambda: found)
    for module in (service, plattform, waechter):
        monkeypatch.setattr(module, "WAECHTER", watch)
    yield found
    for reason in ("sitzung", "anfrage"):
        watch.aus(reason)


def wait_for(check, seconds: float = 3.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_frame_shows_while_there_is_a_reason(hand):
    watch = service.WAECHTER
    watch.an("sitzung")
    assert wait_for(lambda: hand.offen == 1)
    with watch.anfrage(True):
        assert hand.offen == 1  # one frame for both
    assert not wait_for(lambda: hand.offen == 0, 0.2)  # the session still runs
    watch.aus("sitzung")
    assert wait_for(lambda: hand.offen == 0) and not watch.sichtbar
    with watch.anfrage(False):  # only looking: no frame
        assert not wait_for(lambda: hand.offen, 0.1)


def test_esc_ends_session_and_the_running_request(mac, core, fake, hand):
    enable(mac, ["sehen", "programme", "bedienen"])
    ctx = tool_ctx(core)
    start_live(mac, core, ctx)
    thread = threading.Thread(target=lambda: (time.sleep(0.3), hand.zweimal_esc()))
    created = service.create(core, ctx.user, "mac", [{"aktion": "warten", "sekunden": 8}, {"aktion": "tippen", "text": "x"}],
                             "", ctx.conversation_id, "web")
    assert created["status"] == "erlaubt"
    thread.start()
    started = time.monotonic()
    service.execute_ready(core)
    thread.join()
    assert time.monotonic() - started < 3  # not eight seconds
    done = service.get(core, ctx.user, created["id"])
    assert done["status"] == "fehler" and "Gestoppt – Sie haben am Rechner zweimal Esc gedrückt." in done["fehler"]
    assert ("tippen", "x") not in fake.calls
    assert wait_for(lambda: core.db.val("SELECT ended_via FROM desktop_sitzungen") == "esc")
    assert "steuert diesen Mac" in hand.texte[0]
    # From now on Ægis asks again
    assert request(ctx, geraet="mac", schritte=[{"aktion": "fenster"}])["wartet_auf_erlaubnis"]


def test_mouse_stops_a_single_request_unless_switched_off(mac, core, fake, hand):
    enable(mac, ["sehen", "bedienen"])
    ctx = tool_ctx(core)
    steps = [{"aktion": "tippen", "text": "a"}, {"aktion": "warten", "sekunden": 2}, {"aktion": "tippen", "text": "b"}]

    def go() -> dict:
        out = request(ctx, geraet="mac", schritte=steps)
        mac.post(f"/api/zugriff/{out['zugriff_id']}/entscheiden", json={"erlauben": True})

        def shove():
            time.sleep(0.8)
            for i in range(12):
                hand.pos = (hand.pos[0] + 12, 0.0)
                time.sleep(0.03)
        thread = threading.Thread(target=shove)
        thread.start()
        service.execute_ready(core)
        thread.join()
        return mac.get(f"/api/zugriff/{out['zugriff_id']}").json()

    stopped = go()
    assert "die Maus bewegt" in stopped["fehler"] and ("tippen", "b") not in fake.calls
    answer = mac.put("/api/zugriff/dieser-rechner", json={"aktiv": True, "rechte": ["sehen", "bedienen"], "maus_stopp": False})
    assert answer.json()["maus_stopp"] is False
    assert enable(mac, ["sehen", "bedienen"])["maus_stopp"] is False  # saving rights leaves it as it is
    assert go()["status"] == "erledigt" and ("tippen", "b") in fake.calls


def test_a_long_text_is_interrupted(monkeypatch):
    watch = Waechter(Hand)
    monkeypatch.setattr(plattform, "WAECHTER", watch)
    typed = []
    ctl = plattform.MacSteuerung()
    monkeypatch.setattr(ctl, "_mit_rechten", lambda op, args, what: (typed.append(args["text"]), watch.stoppen(ESC)
                                                                     if len(typed) == 2 else None))
    with pytest.raises(plattform.Gestoppt):
        ctl.tippen("x" * 500)
    assert typed == ["x" * 60] * 2
