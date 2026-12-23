"""Winter look (aegis/winter.py): dates, the user's choice, chat tool, Telegram, and the rules for speed in the interface."""
from __future__ import annotations

import asyncio
import re
from datetime import date

import pytest

from aegis import winter
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

from .test_darstellung import WEB, _admin, _core
from .test_team import tg  # noqa: F401 – fixture
from .test_telegram import update


@pytest.mark.parametrize("day, running", [
    (date(2026, 12, 23), False), (date(2026, 12, 24), True), (date(2026, 12, 31), True), (date(2027, 1, 1), False),
    (date(2027, 11, 30), False), (date(2027, 12, 1), True), (date(2027, 12, 31), True), (date(2028, 1, 1), False), (date(2031, 12, 1), True)])
def test_period(day, running):
    assert winter.active(day) is running


def test_next_period():
    assert winter.upcoming(date(2026, 12, 23)) == (date(2026, 12, 24), date(2026, 12, 31))
    assert winter.upcoming(date(2026, 12, 31)) == (date(2026, 12, 24), date(2026, 12, 31))
    assert winter.upcoming(date(2027, 1, 1)) == (date(2027, 12, 1), date(2027, 12, 31))


def test_choice_per_user(admin, monkeypatch):
    monkeypatch.delenv("AEGIS_WINTER", raising=False)
    seen = admin.get("/api/auth/status").json()["winter"]
    first, last = winter.upcoming()
    assert seen == {"mode": "an", "from": first.isoformat(), "until": last.isoformat()}  # nobody has to switch it on
    assert admin.put("/api/winter", json={"mode": "ruhig"}).json()["mode"] == "ruhig"
    admin.put("/api/farbwelt", json={"farbwelt": "glut"})  # one table, two choices: neither overwrites the other
    status = admin.get("/api/auth/status").json()
    assert status["winter"]["mode"] == "ruhig" and status["farbwelt"] == "glut"
    assert admin.put("/api/winter", json={"mode": "sommer"}).status_code == 400
    monkeypatch.setenv("AEGIS_WINTER", "aus")
    assert admin.get("/api/auth/status").json()["winter"] is None


def test_chat_tool(admin):
    core = _core(admin)
    ctx = ToolContext(core=core, user=_admin(core), conversation_id="")
    run = lambda **kw: asyncio.run(TOOLS_BY_NAME["startseite"].handler(ctx, action="winter", **kw))  # noqa: E731
    assert "mit Schneefall" in run()["winter"]
    assert run(winter_modus="ohne Schnee")["aktuell"] == "ruhig"
    assert "fehler" in run(winter_modus="Regen")


def test_text_says_whether_it_runs(admin):
    core = _core(admin)
    user = _admin(core)
    assert "kommt von selbst, vom 24. bis 31. Dezember 2026" in winter.as_text(core, user, date(2026, 12, 23))
    assert "läuft gerade" in winter.as_text(core, user, date(2026, 12, 24))
    winter.set_mode(core, user, "aus")
    assert "31. Dezember" not in winter.as_text(core, user, date(2026, 12, 24))


def test_telegram(tg):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        for text in ("/startseite winter", "/startseite winter ohne schnee", "/startseite winter nebel"):
            await core.telegram.handle_update(update(text))

    asyncio.run(scenario())
    shown, chosen, bad = fake.texts[-3:]
    assert "mit Schneefall" in shown and "nur mit Farben" in chosen and "gibt es" in bad
    assert winter.get(core, dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))) == "ruhig"


def test_old_database_gets_the_column(admin):
    core = _core(admin)
    core.db.x("ALTER TABLE ui_prefs DROP COLUMN winter")
    core._migrate()
    assert winter.get(core, _admin(core)) == "an"


def test_no_blur_behind_the_snow():
    """docs/ui-performance.md: nothing may move behind a surface that blurs its background."""
    css = (WEB / "css" / "winter.css").read_text(encoding="utf-8")
    rule = re.search(r":root\[data-schnee\] :is\(([^)]*)\) \{[^}]*backdrop-filter: none", css).group(1)
    blurred = set()
    for path in (WEB / "css").glob("*.css"):
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)):
            if re.search(r"(?<!-webkit-)backdrop-filter: (?!none)", body):
                blurred.update(s.strip() for s in selector.split(","))
    covered = {s.strip() for s in rule.split(",")} | {".overlay"}  # behind an open window the snow stands still
    extra = {s for s in blurred if not any(s.endswith(c) or c in s for c in covered)}
    assert not extra, f"blurs its background while it snows: {extra}"


def test_english(admin):
    from aegis import servertext

    text = winter.as_text(_core(admin), _admin(_core(admin)), date(2026, 12, 24))
    assert servertext.translate_message(text, "en").split("\n")[:2] == [
        "Winter look with snowfall", "It is running right now, December 24 to 31, 2026."]
