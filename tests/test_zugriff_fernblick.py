"""Nightly list D18: watch a live session from the phone or in Telegram, and stop it there."""
from __future__ import annotations

import asyncio
import base64
import io
import threading
import time

import pytest
from PIL import Image

from aegis.agent import tools as _tools  # noqa: F401 – first, else a circular import
from aegis.telegram import HELP
from aegis.zugriff import fernblick, live, service
from aegis.zugriff.waechter import GRUND

from .conftest import standalone_core  # noqa: F401
from .test_zugriff import callback, enable, fake, mac, request, tg, tool_ctx  # noqa: F401
from .test_zugriff_livebild import session, wait  # noqa: F401


def test_page_shows_picture_steps_and_stop(session, mac, core, fake, monkeypatch):  # noqa: F811
    ctx, sid = session
    data = mac.get(f"/api/zugriff/sitzungen/{sid}/live").json()
    assert data["sitzung"]["aktiv"] and data["bild"]["breite"] == 1440 and data["bild"]["programm"]
    assert [s["text"] for s in data["schritte"]] == ["Offene Programme und Fenster auflisten"] and data["schritte"][0]["ok"]
    res = mac.get(f"/api/zugriff/sitzungen/{sid}/bild")
    assert res.headers["content-type"] == "image/jpeg" and res.headers["cache-control"] == "no-store"
    assert Image.open(io.BytesIO(res.content)).size == (1440, 900)
    assert Image.open(io.BytesIO(mac.get(f"/api/zugriff/sitzungen/{sid}/bild?klein=true").content)).size == (480, 300)
    assert time.monotonic() - live.BILDER[sid].wunsch < 5  # asking makes the computer send faster
    items = service.progress_items(core, ctx.user)
    assert items[0]["link"] == f"#/live/{sid}" and items[0]["titel"].startswith("Live-Sitzung auf")
    assert mac.post(f"/api/zugriff/sitzungen/{sid}/beenden").json()["beendet"] == 1
    assert mac.get(f"/api/zugriff/sitzungen/{sid}/bild").status_code == 404
    assert not mac.get(f"/api/zugriff/sitzungen/{sid}/live").json()["sitzung"]["aktiv"]


def test_nobody_else_sees_it(session, core):  # noqa: F811
    _, sid = session
    for call in (fernblick.bild, fernblick.stand):
        with pytest.raises(service.ZugriffError):
            call(core, {"id": 999, "role": "admin"}, sid)


def test_routes_for_devices_need_pairing(client):
    assert client.get("/api/sync/desktop-bild?sitzung=x").status_code in (401, 403)


def test_another_computer_gets_the_picture_from_the_pi(session, core, monkeypatch):  # noqa: F811
    """The Mac watches a session on the PC: picture over the Pi, the same one is not sent twice."""
    ctx, sid = session
    live._ZUSCHAUER[sid].stop()
    assert wait(lambda: sid not in live.BILDER)
    jpeg, asked = b"\xff\xd8bild", []

    def remote(method, path, payload=None, timeout=None):
        asked.append(path)
        return {"nr": 7, "breite": 10, "hoehe": 5, "quelle": "", "programm": "Excel", "at": 1.0, "alt": 0.5, "verborgen": False,
                "jpeg": base64.b64encode(jpeg).decode() if path.endswith("nr=0") else ""}
    monkeypatch.setattr(core.sync, "is_client", lambda: True)
    monkeypatch.setattr(core.sync, "remote", remote)
    core.db.x("UPDATE desktop_sitzungen SET host = 'der-pc' WHERE id = ?", (sid,))
    assert fernblick.bild(core, ctx.user, sid).jpeg == jpeg
    fernblick.bild(core, ctx.user, sid)
    assert len(asked) == 1  # at most twice a second
    live.BILDER[sid].wunsch -= 1
    assert fernblick.bild(core, ctx.user, sid).jpeg == jpeg and asked[1].endswith("nr=7")


def test_stop_on_the_phone_reaches_the_computer_with_the_next_picture(session, mac, core, fake):  # noqa: F811
    """The Pi answers „ended“ to the picture – the computer stops in the middle of a step, not with the next sync."""
    ctx, sid = session
    watcher = live._ZUSCHAUER[sid]
    from aegis.agent import zugriff_tools

    zugriff_tools.WARTEN, before = 0, zugriff_tools.WARTEN
    try:
        asked = request(ctx, schritte=[{"aktion": "warten", "sekunden": 8}, {"aktion": "tippen", "text": "zu spät"}])
    finally:
        zugriff_tools.WARTEN = before
    worker = threading.Thread(target=service.execute_ready, args=(core,))
    worker.start()
    assert wait(lambda: live.laeuft_gerade(sid))
    start = time.monotonic()
    watcher.senden = lambda body: {"aktiv": False, "beendet": True, "via": "chat"}
    watcher._gesendet = (0, 0.0)
    worker.join(6)
    assert not worker.is_alive() and time.monotonic() - start < 4
    row = core.db.one("SELECT * FROM desktop_sitzungen WHERE id = ?", (sid,))
    assert row["ended_at"] and row["ended_via"] == "chat"
    assert GRUND["fern"] in core.db.val("SELECT ergebnis FROM desktop_zugriffe WHERE id = ?", (asked["zugriff_id"],))
    assert not [c for c in fake.calls if c[0] == "tippen"]
    with service.WAECHTER.anfrage(False):  # the next request starts afresh (and so does the next test)
        assert not service.WAECHTER.gestoppt


def test_a_session_the_pi_does_not_know_yet_goes_on(core):
    assert live.annehmen(core, {"sitzung": "gerade-erst", "nr": 1}) == {"aktiv": False}  # no „beendet“


def _session(core, user, rechte='["sehen","bedienen"]') -> str:
    t = time.time()
    core.db.x("INSERT INTO desktop_sitzungen(id, user_id, host, conversation_id, rechte, zugriff_id, decided_via, started_at, "
              "ends_at) VALUES('s1',?,?,'c1',?,'z1','telegram',?,?)", (user["id"], service.host(), rechte, t, t + 900))
    return "s1"


def _picture(nr: int, **more) -> live.Bild:
    out = io.BytesIO()
    Image.new("RGB", (160, 100), (nr * 20, 30, 60)).save(out, "JPEG")
    return live.Bild(**({"nr": nr, "jpeg": out.getvalue(), "breite": 160, "hoehe": 100, "programm": "Mail",
                         "gesehen": time.monotonic()} | more))


def test_telegram_picture_is_renewed_and_closed(tg, fake, monkeypatch):  # noqa: F811
    core, api, robin = tg
    sid = _session(core, robin)
    methods = []
    monkeypatch.setattr(fernblick, "_naechstes", {})

    async def go():
        await core.telegram.start(poll=False)
        real = core.telegram.api

        async def recorded(method, **kw):
            methods.append((method, kw))
            return await real(method, **kw)
        monkeypatch.setattr(core.telegram, "api", recorded)
        press = lambda data, **kw: core.telegram.handle_update(callback(data, **kw))  # noqa: E731
        await press(f"zs:sehen:{sid}")
        assert methods[-1][0] == "answerCallbackQuery" and "gerade kein Bild" in methods[-1][1]["text"]
        live.BILDER[sid] = _picture(1)
        await press(f"zs:sehen:{sid}", chat=777)  # another account
        await press(f"zs:stopp:{sid}", chat=555, sender=999)
        assert not [m for m, _ in methods if m == "sendPhoto"] and service.sitzungen(core, robin)
        await press(f"zs:sehen:{sid}")
        photo = next(kw for m, kw in methods if m == "sendPhoto")
        assert "live auf" in photo["caption"] and "vorne: Mail" in photo["caption"] and f"zs:stopp:{sid}" in photo["reply_markup"]
        await fernblick.telegram_tick(core)
        live.BILDER[sid] = _picture(2)
        await fernblick.telegram_tick(core)
        assert not [m for m, _ in methods if m == "editMessageMedia"]  # at most every five seconds
        fernblick._naechstes.clear()
        await fernblick.telegram_tick(core)
        fernblick._naechstes.clear()
        await fernblick.telegram_tick(core)  # same picture: nothing to do
        assert len([m for m, _ in methods if m == "editMessageMedia"]) == 1
        live.BILDER[sid] = _picture(3, jpeg=b"", verborgen=True)
        fernblick._naechstes.clear()
        await fernblick.telegram_tick(core)
        assert methods[-1][0] == "editMessageCaption" and "Passwörter vorne" in methods[-1][1]["caption"]
        await press(f"zs:stopp:{sid}")
        ended = [kw for m, kw in methods if m == "editMessageCaption"][-1]
        assert "ist beendet" in ended["caption"] and "reply_markup" not in ended
        assert not service.sitzungen(core, robin) and not core.db.q("SELECT * FROM desktop_zugriff_tg")
        await core.telegram.stop()

    try:
        asyncio.run(go())
    finally:
        live.BILDER.clear()


def test_live_command_without_a_session_and_help(tg, fake):  # noqa: F811
    core, api, robin = tg

    async def go():
        await core.telegram.start(poll=False)
        await fernblick.befehl(core, core.telegram, "555", robin)
        assert "Gerade läuft keine Live-Sitzung" in api.of("sendMessage")[-1]["text"]
        await core.telegram.stop()

    asyncio.run(go())
    assert "/live" in HELP and len(HELP) <= 4000
