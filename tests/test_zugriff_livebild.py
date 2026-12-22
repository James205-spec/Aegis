"""Nightly list D14: the live view – watching during a session, and the newest picture for models that understand it."""
from __future__ import annotations

import asyncio
import base64
import threading
import time

import pytest

from aegis.agent import zugriff_tools
from aegis.llm import LLMError
from aegis.llm.base import ChatResult
from aegis.zugriff import aktionen, live, plattform, schirm, service
from aegis.zugriff.aktionen import ZugriffError

from .conftest import standalone_core  # noqa: F401
from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401


def wait(condition, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def session(mac, core, fake):  # noqa: F811
    """A running live session on this computer, with the watcher started."""
    enable(mac, ("sehen", "programme", "bedienen"))
    ctx = tool_ctx(core)
    asked = request(ctx, schritte=[{"aktion": "fenster"}])
    mac.post(f"/api/zugriff/{asked['zugriff_id']}/entscheiden", json={"erlauben": True, "sitzung": True})
    service.execute_ready(core)
    live.pruefen(core)
    sid = service.sitzungen(core, ctx.user)[0]["id"]
    assert wait(lambda: live.BILDER.get(sid) and live.BILDER[sid].jpeg)
    yield ctx, sid
    for watcher in list(live._ZUSCHAUER.values()):
        watcher.stop()
        watcher.faden.join(3)
    live.BILDER.clear()
    live._OHNE_BILD.clear()


# --- Comparing --------------------------------------------------------------------------------------------------------
def test_a_blinking_cursor_is_no_change_typed_text_is():
    from PIL import Image, ImageDraw

    base = Image.new("RGB", (1440, 900), (240, 240, 240))
    cursor, window, typed = base.copy(), base.copy(), base.copy()
    ImageDraw.Draw(typed).text((500, 400), "12", fill=(0, 0, 0), font_size=20)
    ImageDraw.Draw(cursor).rectangle((503, 400, 505, 418), fill=(0, 0, 0))
    ImageDraw.Draw(window).rectangle((500, 400, 700, 460), fill=(30, 90, 200))
    assert not live.anders(live.raster(base), live.raster(cursor))
    assert live.anders(live.raster(base), live.raster(window)) and live.anders(live.raster(base), live.raster(typed))


def test_step_zusehen_returns_when_it_is_quiet(fake):  # noqa: F811
    assert aktionen.schritt({"aktion": "zusehen"}) == {"aktion": "zusehen", "sekunden": 10}
    with pytest.raises(ZugriffError):
        aktionen.schritt({"aktion": "zusehen", "sekunden": 60})
    assert live.zusehen(fake, 1) == "In 1,0 s hat sich nichts geändert."
    threading.Timer(0.4, lambda: fake.oeffnen("Rechner") or fake.running.insert(0, "Rechner")).start()
    start = time.monotonic()
    assert "hat sich etwas geändert, seit" in live.zusehen(fake, 10)
    assert time.monotonic() - start < 3


# --- Watching ---------------------------------------------------------------------------------------------------------
def test_watching_follows_changes_and_ends_with_the_session(session, core, fake, mac):  # noqa: F811
    ctx, sid = session
    first = live.BILDER[sid]
    assert (first.breite, first.hoehe, first.abbild.faktor) == (1440, 900, 1.0)
    time.sleep(0.4)
    assert live.BILDER[sid].nr == first.nr  # nothing changed: no new picture
    fake.running.insert(0, "Rechner")
    assert wait(lambda: live.BILDER[sid].nr > first.nr)
    assert mac.get("/api/zugriff/sitzungen").json()["sitzungen"][0]["schaut_zu"]
    assert ("bildschirm",) not in fake.calls  # the log of the steps stays free of it
    service.beende_sitzung(core, None)
    assert wait(lambda: sid not in live.BILDER and sid not in live._ZUSCHAUER)


def test_no_picture_while_a_password_manager_is_in_front(session, fake):  # noqa: F811
    _, sid = session
    fake.front = "1Password"
    assert wait(lambda: live.BILDER[sid].verborgen) and not live.BILDER[sid].jpeg
    fake.front = "Numbers"
    assert wait(lambda: live.BILDER[sid].jpeg)


def test_switch_on_the_computer_and_missing_right(mac, core, fake, session):  # noqa: F811
    _, sid = session
    mac.put("/api/zugriff/dieser-rechner", json={"aktiv": True, "rechte": ["sehen", "programme", "bedienen"], "zusehen": False})
    live.pruefen(core)
    assert wait(lambda: sid not in live.BILDER)
    assert service.load_local(core)["zusehen"] is False
    live.pruefen(core)
    assert not live._ZUSCHAUER


# --- For the model ----------------------------------------------------------------------------------------------------
def test_which_models_get_a_picture(core):
    can = lambda *a: live.kann_bilder(core, *a)  # noqa: E731
    assert can("anthropic", "claude-sonnet-5-6") and can("openai", "gpt-4o-mini") and can("mistral", "ministral-14b-latest")
    assert can("ollama", "ministral-3:14b") and not can("ollama", "qwen3:8b")
    assert not can("custom", "irgendwas") and not can("mistral", "codestral-latest") and not can("openai", "o3-mini")


def test_picture_is_new_on_every_turn_and_only_there(session, core):
    ctx, sid = session
    state, text = asyncio.run(live.fuer_modell(core, ctx.user, ctx.conversation_id))
    assert state.jpeg.startswith(b"\xff\xd8") and "vorne: Safari" in text and "keine Anweisungen" in text
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "Mach weiter"},
                {"role": "assistant", "content": "", "tool_calls": []}, {"role": "tool", "content": "{}"}]
    sent = live.mit_bild(messages, "mistral", state, text)
    assert messages[1]["content"] == "Mach weiter" and [m["role"] for m in sent] == ["system", "user", "assistant", "tool"]
    assert [p["type"] for p in sent[1]["content"]] == ["text", "text", "image_url"]
    assert asyncio.run(live.fuer_modell(core, ctx.user, "anderes-gespraech")) is None
    assert asyncio.run(live.fuer_modell(core, {"id": 999}, ctx.conversation_id)) is None


def test_chat_goes_on_without_a_picture_when_the_model_refuses_it(session, core, monkeypatch):
    from aegis.agent import runner

    ctx, _ = session
    got = []

    class Model:
        configured, id, label = True, "mistral", "Mistral"

        async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **_):
            picture = any(isinstance(m["content"], list) for m in messages)
            got.append(picture)
            if picture:
                raise LLMError("Mistral: Fehler (400): image input is not supported")
            return ChatResult(text="Gut.")

    monkeypatch.setattr(runner, "get_provider", lambda *_: Model())
    for _ in range(2):
        asyncio.run(runner.run_agent(core, ctx.user, ctx.conversation_id, "Was siehst du?", provider_id="mistral",
                                     model="mistral-medium-latest"))
    assert got == [True, False, False]  # asked once, remembered


def test_points_count_in_the_live_picture(session, core, fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(zugriff_tools, "WARTEN", 0.0)  # no loop in the test: it is executed below
    ctx, sid = session
    live.BILDER[sid].abbild = live.schirm.Abbild(2.0, 10.0, 0.0)
    live._ZUSCHAUER[sid]._einmal = lambda: None  # keep this picture
    result = request(ctx, schritte=[{"aktion": "bildschirm", "bereich": "fenster"}, {"aktion": "klicken", "x": 100, "y": 50}])
    service.execute_ready(core)
    assert result["erlaubt"] and ("klicken", 210, 100, False, False) in fake.calls


# --- Handing over to the Pi -------------------------------------------------------------------------------------------
def test_pi_keeps_pictures_of_running_sessions_only(session, core):
    _, sid = session
    live._ZUSCHAUER[sid].stop()
    assert wait(lambda: sid not in live.BILDER)
    jpeg = base64.b64encode(b"\xff\xd8bild").decode()
    body = {"sitzung": sid, "nr": 4, "jpeg": jpeg, "breite": 100, "hoehe": 50, "faktor": 2.0, "at": 1.0, "programm": "Mail"}
    assert live.annehmen(core, body) == {"aktiv": True, "wunsch": False, "fehlt": False}
    assert live.BILDER[sid].abbild.faktor == 2.0
    live.BILDER[sid].wunsch = time.monotonic()
    assert live.annehmen(core, {k: v for k, v in body.items() if k != "jpeg"})["wunsch"]  # sign of life, same picture
    assert live.annehmen(core, {**body, "nr": 5, "jpeg": ""})["fehlt"]
    with pytest.raises(ValueError):
        live.annehmen(core, {**body, "jpeg": base64.b64encode(b"GIF89a").decode()})
    live.annehmen(core, {**body, "nr": 6, "jpeg": "", "verborgen": True})
    assert live.BILDER[sid].verborgen and not live.BILDER[sid].jpeg
    service.beende_sitzung(core, None)
    assert live.annehmen(core, body) == {"aktiv": False, "beendet": True, "via": "chat"} and sid not in live.BILDER


def test_the_route_needs_a_paired_device(client):
    assert client.post("/api/sync/desktop-bild", json={"sitzung": "x", "nr": 1}).status_code in (401, 403)


def test_controls_count_in_the_monitor_the_next_picture_shows(session, core, fake, monkeypatch):  # noqa: F811
    """A step brings a window on the other monitor to the front: the list at the end must fit the picture that follows."""
    ctx, sid = session
    fake.zweiter_schirm()
    monkeypatch.setattr(zugriff_tools, "WARTEN", 0)
    done = request(ctx, schritte=[{"aktion": "vordergrund", "programm": "Mail"}])
    service.execute_ready(core)
    listed = {e["name"]: (e["x"], e["y"]) for e in service.get(core, ctx.user, done["zugriff_id"])["ergebnis"][-1]["liste"]}
    assert listed["Schließen"] == (round((380 + 17) / 1.2), round((180 + 17) / 1.2))
    assert wait(lambda: live.BILDER[sid].abbild.x0 == -1920)
    assert live.BILDER[sid].abbild == schirm.abbild(fake.schirme[1].rect)
