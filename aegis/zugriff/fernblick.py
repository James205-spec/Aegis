"""Watch a live session from the phone (nightly list D18, 0.124.0): picture, last steps and a stop button.

The pictures are those of the live view (``live.py``): the computer hands them to the Pi, which keeps only the newest one in
memory. Whoever looks – the page ``#/live/<session>`` or Telegram – makes them come twice a second instead of every five
seconds. Only the owner of the session sees them, and nothing is stored.

Telegram gets a picture only after „Live zusehen“ or ``/live``: it leaves the house then. The message is changed in place, at
most every five seconds, and loses its buttons when the session ends.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import time
from typing import TYPE_CHECKING

from . import aktionen, live
from .aktionen import ZugriffError

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

log = logging.getLogger("aegis.zugriff")

KLEIN = 480
TAKT_TELEGRAM = 5.0
PAUSE_TELEGRAM = 60.0  # after an error of Telegram (too many requests)
KEIN_BILD = ("Zu dieser Live-Sitzung gibt es gerade kein Bild. Nötig ist das Recht „Bildschirm sehen“ und in Ægis auf dem "
             "Rechner: Einstellungen → Desktop-Zugriff → In der Live-Sitzung zusehen.")
_TG = "sitzung:"
_naechstes: dict[str, float] = {}


def _sitzung(core: "Core", user: dict, sitzung_id: str) -> dict:
    row = core.db.one("SELECT * FROM desktop_sitzungen WHERE id = ? AND user_id = ?", (sitzung_id, user["id"]))
    if not row:
        raise ZugriffError("Diese Live-Sitzung gibt es nicht.")
    return row


# --- Picture ------------------------------------------------------------------------------------------------------------
def _vom_pi(core: "Core", sid: str) -> None:
    """On another Mac or PC: fetch the newest picture from the Pi, at most twice a second."""
    from ..sync import SyncError

    state = live.BILDER.get(sid) or live.Bild()
    if time.monotonic() - state.wunsch < live.HUB_WUNSCH:
        return
    try:
        got = core.sync.remote("GET", f"/api/sync/desktop-bild?sitzung={sid}&nr={state.nr if state.jpeg else 0}", timeout=5)
    except SyncError as exc:
        log.info("Live-Bild vom Pi: %s", exc)
        return
    if not got.get("nr"):
        live.BILDER.pop(sid, None)
        return
    jpeg = base64.b64decode(got["jpeg"]) if got.get("jpeg") else b"" if got.get("verborgen") else state.jpeg
    live.BILDER[sid] = live.Bild(nr=int(got["nr"]), jpeg=jpeg, breite=int(got["breite"]), hoehe=int(got["hoehe"]),
                                 quelle=str(got["quelle"]), programm=str(got["programm"]), at=float(got["at"]),
                                 gesehen=time.monotonic() - float(got["alt"]), verborgen=bool(got["verborgen"]))


def fuer_geraet(sid: str, nr: int = 0) -> dict:
    """The answer of the Pi to another paired computer."""
    state = live.BILDER.get(sid)
    if state is None:
        return {"nr": 0}
    state.wunsch = time.monotonic()
    return {"nr": state.nr, "breite": state.breite, "hoehe": state.hoehe, "quelle": state.quelle, "programm": state.programm,
            "at": state.at, "alt": round(time.monotonic() - state.gesehen, 2), "verborgen": state.verborgen,
            "jpeg": base64.b64encode(state.jpeg).decode() if state.jpeg and state.nr != nr else ""}


def bild(core: "Core", user: dict, sitzung_id: str) -> live.Bild | None:
    """The newest picture for its owner; asking makes new ones come faster. ``None``: none, or too old to be „now“."""
    from . import service

    row = _sitzung(core, user, sitzung_id)
    if not service.sitzung_aktiv(row):
        return None
    if core.sync.is_client() and row["host"] != service.host():
        _vom_pi(core, row["id"])
    state = live.BILDER.get(row["id"])
    if state is None:
        return None
    state.wunsch = time.monotonic()
    return state if time.monotonic() - state.gesehen <= live.VERFALL else None


def klein(jpeg: bytes, kante: int = KLEIN) -> bytes:
    from PIL import Image

    image = Image.open(io.BytesIO(jpeg))
    image.draft("RGB", (kante, kante))  # decode only as finely as needed
    image.thumbnail((kante, kante))
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=70)
    return out.getvalue()


def stand(core: "Core", user: dict, sitzung_id: str) -> dict:
    """Everything the page shows: session, picture (without its bytes) and the last steps."""
    from . import service

    row = _sitzung(core, user, sitzung_id)
    state = bild(core, user, sitzung_id)
    steps: list[dict] = []
    for one in core.db.q("SELECT schritte, ergebnis, status FROM desktop_zugriffe WHERE user_id = ? AND host = ? AND "
                         "(id = ? OR decided_via = ?) ORDER BY created_at DESC LIMIT 4",
                         (user["id"], row["host"], row["zugriff_id"], service.VIA_SITZUNG + row["id"])):
        asked = [s for s in json.loads(one["schritte"] or "[]") if not s.get("nachher")]
        done = json.loads(one["ergebnis"] or "{}").get("schritte") or []
        running = one["status"] in ("erlaubt", "laeuft")
        steps = [{"text": aktionen.beschreiben(s), "ok": done[i]["ok"] if i < len(done) else None, "laeuft": running}
                 for i, s in enumerate(asked) if i < len(done) or running] + steps
        if len(steps) >= 8:
            break
    return {"sitzung": service.sitzung_out(core, row), "schritte": steps[-8:],
            "bild": {"nr": state.nr, "programm": state.programm, "verborgen": state.verborgen, "at": state.at,
                     "breite": state.breite, "hoehe": state.hoehe} if state else None}


# --- Telegram -----------------------------------------------------------------------------------------------------------
def _knoepfe(sid: str, sehen: bool = False) -> dict:
    rows = [[{"text": "Live zusehen", "callback_data": f"zs:sehen:{sid}"}]] if sehen else []
    return {"inline_keyboard": [*rows, [{"text": "Stopp", "callback_data": f"zs:stopp:{sid}"}]]}


def _sag(bot, chat, text: str) -> str:
    """The line in the chat's language (the bot knows it; a test double may not)."""
    return bot.say(chat, text) if hasattr(bot, "say") else text


def _zeile(core: "Core", row: dict, state: live.Bild | None) -> str:
    from . import service

    data = service.sitzung_out(core, row)
    if not data["aktiv"]:
        return f"**Ægis** · Live-Sitzung auf „{data['geraet']}“ ist beendet."
    left = max(1, round((row["ends_at"] - time.time()) / 60))
    what = "" if state is None else " · Passwörter vorne, deshalb kein neues Bild" if state.verborgen else \
        f" · vorne: {state.programm}" if state.programm else ""
    return f"**Ægis** · live auf „{data['geraet']}“ · noch {left} Min.{what}"


async def einladen(core: "Core", bot, chat: str, sitzung_id: str) -> None:
    """After „Erlauben + Live-Sitzung“ in Telegram: buttons to watch and to stop."""
    from ..telegram import markdown_to_html

    row = core.db.one("SELECT * FROM desktop_sitzungen WHERE id = ?", (sitzung_id,))
    if row:
        await bot.api("sendMessage", chat_id=chat, parse_mode="HTML",
                      text=markdown_to_html(_sag(bot, chat, _zeile(core, row, None))),
                      reply_markup=_knoepfe(sitzung_id, "sehen" in (row["rechte"] or "")))


async def zeigen(core: "Core", bot, chat: str, user: dict, sitzung_id: str) -> str:
    """Send the picture as a message that keeps changing. Returns why not, if not."""
    from ..telegram import markdown_to_html

    row, state = _sitzung(core, user, sitzung_id), bild(core, user, sitzung_id)
    if state is None or not state.jpeg:
        return KEIN_BILD
    sent = await bot.api("sendPhoto", http_timeout=20, files={"photo": ("live.jpg", state.jpeg, "image/jpeg")}, chat_id=chat,
                         caption=markdown_to_html(_sag(bot, chat, _zeile(core, row, state))), parse_mode="HTML",
                         reply_markup=json.dumps(_knoepfe(sitzung_id)))
    core.db.x("INSERT OR REPLACE INTO desktop_zugriff_tg(zugriff_id, chat_id, message_id, gemeldet) VALUES(?,?,?,?)",
              (_TG + sitzung_id, chat, sent.get("message_id") if isinstance(sent, dict) else None, str(state.nr)))
    _naechstes[sitzung_id] = time.monotonic() + TAKT_TELEGRAM
    return ""


async def befehl(core: "Core", bot, chat: str, user: dict) -> None:
    """``/live``"""
    from . import service

    running = service.sitzungen(core, user)
    if not running:
        await bot.send_text(chat, "**Ægis** · Gerade läuft keine Live-Sitzung. Sie beginnt mit dem Knopf „Erlauben + "
                                  f"{service.SITZUNG_DAUER // 60} Min. Live-Sitzung“ unter einer Zugriffsanfrage.")
    for session in running:
        if why := await zeigen(core, bot, chat, user, session["id"]):
            await bot.send_text(chat, f"**Ægis** · {why}")
            await einladen(core, bot, chat, session["id"])


async def knopf(core: "Core", bot, chat: str, user: dict, was: str, sitzung_id: str) -> str:
    """A press on „Live zusehen“ or „Stopp“ – the sender was checked by ``service.telegram_callback``."""
    from . import service

    row = _sitzung(core, user, sitzung_id)
    if not service.sitzung_aktiv(row):
        return "Diese Live-Sitzung ist schon beendet."
    if was == "stopp":
        service.beende_sitzung(core, user, sitzung_id, "telegram")
        await telegram_tick(core)
        return "Gestoppt – die Live-Sitzung ist beendet."
    return await zeigen(core, bot, chat, user, sitzung_id) or "Das Bild erneuert sich von selbst."


async def telegram_tick(core: "Core") -> None:
    """Renew the pictures in Telegram; close the messages of sessions that ended."""
    from ..telegram import TelegramError, markdown_to_html

    from . import service

    bot = core.telegram
    if bot is None or not getattr(bot, "running", False):
        return
    for tg in core.db.q("SELECT * FROM desktop_zugriff_tg WHERE zugriff_id LIKE 'sitzung:%'"):
        sid = tg["zugriff_id"][len(_TG):]
        row = core.db.one("SELECT * FROM desktop_sitzungen WHERE id = ?", (sid,))
        user = core.user_by_id(row["user_id"]) if row else None
        where = {"chat_id": tg["chat_id"], "message_id": tg["message_id"]}
        try:
            if not row or not service.sitzung_aktiv(row) or not user or str(user.get("telegram_chat_id")) != str(tg["chat_id"]):
                core.db.x("DELETE FROM desktop_zugriff_tg WHERE zugriff_id = ?", (tg["zugriff_id"],))
                _naechstes.pop(sid, None)
                if row:
                    await bot.api("editMessageCaption", **where, parse_mode="HTML",
                                  caption=markdown_to_html(_sag(bot, tg["chat_id"], _zeile(core, row, None))))
                continue
            if time.monotonic() < _naechstes.get(sid, 0):
                continue
            _naechstes[sid] = time.monotonic() + TAKT_TELEGRAM
            state = bild(core, user, sid)
            if state is None or str(state.nr) == tg["gemeldet"]:
                continue
            caption = markdown_to_html(_sag(bot, tg["chat_id"], _zeile(core, row, state)))
            if state.jpeg:
                await bot.api("editMessageMedia", http_timeout=20, files={"live": ("live.jpg", state.jpeg, "image/jpeg")}, **where,
                              media=json.dumps({"type": "photo", "media": "attach://live", "caption": caption,
                                                "parse_mode": "HTML"}), reply_markup=json.dumps(_knoepfe(sid)))
            else:
                await bot.api("editMessageCaption", **where, caption=caption, parse_mode="HTML", reply_markup=_knoepfe(sid))
            core.db.x("UPDATE desktop_zugriff_tg SET gemeldet = ? WHERE zugriff_id = ?", (str(state.nr), tg["zugriff_id"]))
        except TelegramError as exc:
            log.info("Live-Bild in Telegram: %s", exc)
            if "not found" in str(exc).lower():  # the user deleted the message: that means „enough“
                core.db.x("DELETE FROM desktop_zugriff_tg WHERE zugriff_id = ?", (tg["zugriff_id"],))
            _naechstes[sid] = time.monotonic() + PAUSE_TELEGRAM
