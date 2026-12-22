"""iPhone widget of the Claude app (aegis/iphone_widget.py): access only through ``tailscale serve`` with an allowed
Tailscale login (no key in the widget), brain picture, running tasks, preview, chat tool, Telegram and sync."""
from __future__ import annotations

import asyncio
import io

from fastapi.testclient import TestClient
from PIL import Image

from aegis import iphone_widget as iw
from aegis import progress
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.sync import describe

from .conftest import EMPLOYEE, login_as, make_user

LOGIN = "robin@gmail.com"


def _core(client):
    return client.app.state.core


def _admin(core):
    return dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))


def _tailnet(app, login: str | None = LOGIN, host: str = "127.0.0.1") -> TestClient:
    """A request as ``tailscale serve`` delivers it: from loopback, with the login of the tailnet user."""
    headers = {"Tailscale-User-Login": login} if login else {}
    return TestClient(app, client=(host, 41000), headers=headers)


def _brain(training=None):
    return {"neuronen": 420, "modell": "Ministral 8B", "trainings": 2, "training": training,
            "bereiche": [{"key": "code", "label": "Code", "examples": 300, "trained": 300},
                         {"key": "osint", "label": "OSINT", "examples": 900, "trained": 0}]}


def _png(data: bytes) -> Image.Image:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return Image.open(io.BytesIO(data))


def test_no_access_without_allowed_tailscale_login(admin):
    app = admin.app
    assert _tailnet(app, None).get("/api/widget/daten").status_code == 401
    assert _tailnet(app).get("/api/widget/daten").status_code == 401  # login known to Tailscale, not allowed yet
    assert _tailnet(app).get("/api/widget/gehirn.png").status_code == 401


def test_header_from_outside_is_not_trusted(admin):
    """Only ``tailscale serve`` on this machine (loopback) may vouch for a login – anyone else could send the header."""
    iw.allow(_core(admin), _admin(_core(admin)), LOGIN)
    assert _tailnet(admin.app, host="192.168.1.20").get("/api/widget/daten").status_code == 401
    assert _tailnet(admin.app, host="100.101.102.103").get("/api/widget/daten").status_code == 401
    assert _tailnet(admin.app).get("/api/widget/daten").status_code == 200


def test_allow_this_device_from_the_page(admin):
    phone = TestClient(admin.app, client=("127.0.0.1", 41000), headers={"Tailscale-User-Login": LOGIN},
                       cookies=admin.cookies)
    info = phone.get("/api/widget/zugang").json()
    assert info["login"] == LOGIN and info["freigaben"] == []
    res = phone.post("/api/widget/zugang", json={}).json()  # no login given: the one of this device
    assert res["login"] == LOGIN and res["neu"] is True
    assert [a["login"] for a in res["freigaben"]] == [LOGIN]
    assert phone.post("/api/widget/zugang", json={"login": LOGIN.upper()}).json()["neu"] is False
    # the admin's browser outside the tailnet sees no login of its own
    assert admin.get("/api/widget/zugang").json()["login"] == ""
    assert admin.post("/api/widget/zugang", json={"login": "kein login!"}).status_code == 400
    assert _core(admin).db.val("SELECT count(*) FROM audit_log WHERE action = 'iphone_widget'") == 1


def test_widget_data_brain_and_tasks(admin, monkeypatch):
    core = _core(admin)
    iw.allow(core, _admin(core), LOGIN)
    phone = _tailnet(admin.app)
    idle = phone.get("/api/widget/daten").json()
    assert idle["anzahl"] == 0 and idle["aufgaben"] == []
    assert idle["gehirn"]["neuronen"] >= 60 and "bild_stand" in idle

    monkeypatch.setitem(progress.SOURCES, "test", progress.Source(
        "test", "Feintuning", lambda c, u: [{"titel": "Training OSINT v3", "prozent": 62.4, "stand": "Schritt 624",
                                             "link": "#/feintuning"}]))
    busy = phone.get("/api/widget/daten").json()
    assert busy["anzahl"] == 1
    task = busy["aufgaben"][0]
    assert task["titel"] == "Training OSINT v3" and task["prozent"] == 62.4 and task["gruppe_key"] == "test"
    last = core.db.val("SELECT last_used_at FROM widget_access")
    assert last > 0


def test_brain_picture_sizes(admin):
    core = _core(admin)
    iw.allow(core, _admin(core), LOGIN)
    phone = _tailnet(admin.app)
    res = phone.get("/api/widget/gehirn.png?b=342&h=162&s=2")
    assert res.status_code == 200 and res.headers["content-type"] == "image/png"
    assert _png(res.content).size == (684, 324)
    assert phone.get("/api/widget/gehirn.png?b=5000").status_code == 422


def test_full_picture_idle_and_busy():
    for tasks in ([], [{"titel": "Vera: Personenprüfung Max Mustermann mit sehr langem Titel, der gekürzt wird",
                        "prozent": None, "stand": "läuft seit 4 Min.", "gruppe": "KI-Team", "gruppe_key": "team"}] * 7):
        data = {"zeit": 1_765_800_000, "gehirn": _brain({"name": "OSINT", "progress": 40}), "aufgaben": tasks,
                "anzahl": len(tasks)}
        for family, size in iw.SIZES.items():
            img = _png(iw.render(data, family, 2, "Europe/Berlin", yaw=0.5))
            assert img.size == (size[0] * 2, size[1] * 2)
    # the brain glows: the picture is not just the dark background
    img = _png(iw.render_brain(_brain(), 200, 200, 1, yaw=0.5)).convert("L")
    assert img.getextrema()[1] > 180


def test_same_brain_for_same_data():
    a = iw.render_brain(_brain(), 160, 160, 1, yaw=0.5)
    assert a == iw.render_brain(_brain(), 160, 160, 1, yaw=0.5)
    assert a != iw.render_brain(_brain(), 160, 160, 1, yaw=1.5)


def test_revoke_and_other_users(admin):
    core = _core(admin)
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    res = admin.post("/api/widget/zugang", json={"login": LOGIN}).json()
    assert other.post("/api/widget/zugang", json={"login": LOGIN}).status_code == 400  # belongs to someone else
    assert other.delete(f"/api/widget/zugang/{res['freigaben'][0]['id']}").status_code == 404
    assert _tailnet(admin.app).get("/api/widget/daten").status_code == 200
    assert admin.delete(f"/api/widget/zugang/{res['freigaben'][0]['id']}").json()["freigaben"] == []
    assert _tailnet(admin.app).get("/api/widget/daten").status_code == 401
    # a deactivated user loses the widget too
    iw.allow(core, _admin(core), LOGIN)
    core.db.x("UPDATE users SET active = 0 WHERE role = 'admin'")
    assert _tailnet(admin.app).get("/api/widget/daten").status_code == 401


def test_preview_with_session(admin):
    res = admin.get("/api/widget/bild?groesse=large&s=1")
    assert res.status_code == 200 and res.headers["x-aegis-laeuft"] == "0"
    assert _png(res.content).size == iw.SIZES["large"]
    assert admin.get("/api/widget/bild?groesse=riesig").status_code == 400


def test_chat_tool(admin):
    core = _core(admin)
    tool = TOOLS_BY_NAME["iphone_widget"]
    ctx = ToolContext(core=core, user=_admin(core), conversation_id="")
    out = asyncio.run(tool.handler(ctx, action="freigeben", login=LOGIN))
    assert out["ok"] and out["freigegeben"] == LOGIN
    out = asyncio.run(tool.handler(ctx))
    assert out["bild_angehaengt"] and out["freigaben"] == [LOGIN] and "KI-Gehirn" in out["widget"]
    assert out["link"].endswith("/#/profil/widget")
    assert asyncio.run(tool.handler(ctx, action="entfernen", login=LOGIN))["ok"]


from .test_team import tg  # noqa: E402,F401 – fixture
from .test_telegram import update  # noqa: E402


def test_telegram_command(tg):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/widget"))

    asyncio.run(scenario())
    assert "KI-Gehirn" in fake.texts[-1] and "/#/profil/widget" in fake.texts[-1]


def test_access_syncs_to_the_pi(admin):
    """Allowed on the Mac, the Pi knows the login too (normal table sync)."""
    assert "widget_access" in describe(_core(admin).db, "main")
