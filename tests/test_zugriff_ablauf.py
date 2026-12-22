"""Nightly list D16: recorded workflows – save what ran, repeat it without the model, with the same approval."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent import zugriff_tools
from aegis.zugriff import ablauf, aktionen, service
from aegis.zugriff.aktionen import ZugriffError

from .conftest import standalone_core  # noqa: F401
from .test_zugriff import callback, enable, fake, mac, request, tg, tool_ctx  # noqa: F401

ALLE = ("sehen", "programme", "bedienen")
STEPS = [{"aktion": "oeffnen", "programm": "Notizen"}, {"aktion": "bildschirm", "bereich": "fenster"},
         {"aktion": "klicken", "x": 40, "y": 70}, {"aktion": "klicken", "element": "Vollbild"},
         {"aktion": "tippen", "text": "Wochenbericht"}]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(ablauf, "GEDULD", 0.6)
    monkeypatch.setattr(zugriff_tools, "WARTEN", 0)


def run(client, core, asked: dict, **more) -> dict:
    client.post(f"/api/zugriff/{asked['zugriff_id'] if 'zugriff_id' in asked else asked['id']}/entscheiden",
                json={"erlauben": True} | more)
    service.execute_ready(core)
    return client.get(f"/api/zugriff/{asked.get('zugriff_id') or asked['id']}").json()


@pytest.fixture
def recorded(mac, core, fake):  # noqa: F811
    """A request that has run – ready to be saved."""
    enable(mac, ALLE)
    done = run(mac, core, request(tool_ctx(core), schritte=STEPS))
    assert done["status"] == "erledigt", done["fehler"]
    fake.calls.clear()
    return done


def save(client, done: dict, name: str = "Wochenbericht", **more) -> dict:
    res = client.post("/api/zugriff/ablaeufe", json={"name": name, "zugriff_id": done["id"]} | more)
    assert res.status_code == 200, res.text
    return res.json()


def test_proposal_leaves_out_looks_and_keeps_the_place(mac, recorded):  # noqa: F811
    rows = mac.get(f"/api/zugriff/{recorded['id']}/ablauf").json()["schritte"]
    assert [r["empfohlen"] for r in rows] == [True, False, True, True, True]
    click = rows[2]["schritt"]
    assert click == {"aktion": "klicken", "x": 40, "y": 70, "in": "Notizen", "rahmen": [561, 381]}  # from the window corner
    assert rows[2]["text"] == "Klick bei x 40, y 70 im Fenster – nur in „Notizen“"
    assert rows[4]["schritt"] == {"aktion": "tippen", "text": "Wochenbericht", "in": "Notizen"}


def test_save_repeat_needs_a_new_permission(mac, core, fake, recorded):  # noqa: F811
    saved = save(mac, recorded)
    assert saved["schritte"][0] == "Programm „Notizen“ öffnen" and len(saved["schritte"]) == 4
    asked = mac.post(f"/api/zugriff/ablaeufe/{saved['id']}/starten", json={}).json()
    assert asked["status"] == "wartet" and asked["schritte"][0]["text"] == "Gespeicherten Ablauf „Wochenbericht“ wiederholen"
    service.execute_ready(core)
    assert not [c for c in fake.calls if c[0] in ("klicken", "tippen", "oeffnen")]  # nothing without „Erlauben“
    fake.running.append("Zusatz")
    done = run(mac, core, asked)
    assert done["status"] == "erledigt", done["fehler"]
    acting = [c for c in fake.calls if c[0] in ("klicken", "tippen", "oeffnen")]
    assert [c[0] for c in acting] == ["oeffnen", "klicken", "klicken", "tippen"]
    assert acting[1][1:3] == (380 + 40, 180 + 70)  # corner of the window plus the recorded point
    listed = mac.get("/api/zugriff").json()["ablaeufe"][0]
    assert listed["anzahl"] == 1 and listed["zuletzt"]


def test_stops_when_something_else_is_in_front(mac, core, fake, recorded, monkeypatch):  # noqa: F811
    saved = save(mac, recorded, auswahl=[2, 4])  # without „oeffnen“
    fake.front = "Mail"
    done = run(mac, core, mac.post(f"/api/zugriff/ablaeufe/{saved['id']}/starten", json={}).json())
    assert done["status"] == "fehler" and "Vorne ist „Mail“, aufgenommen wurde der Schritt in „Notizen“" in done["fehler"]
    assert not [c for c in fake.calls if c[0] in ("klicken", "tippen")]


def test_stops_when_the_window_has_another_size(mac, core, fake, recorded, monkeypatch):  # noqa: F811
    saved = save(mac, recorded)
    monkeypatch.setattr(type(fake), "rahmen", lambda self: (0.0, 0.0, 900.0, 600.0))
    done = run(mac, core, mac.post(f"/api/zugriff/ablaeufe/{saved['id']}/starten", json={}).json())
    assert "Das Fenster ist jetzt 900 × 600 groß, bei der Aufnahme 561 × 381" in done["fehler"]
    assert not [c for c in fake.calls if c[0] in ("klicken", "tippen")]


def test_waits_for_an_element_that_appears_later(mac, core, fake, recorded, monkeypatch):  # noqa: F811
    saved = save(mac, recorded, auswahl=[0, 3])
    real, tries = type(fake)._fenster_inhalt, []

    def late(self):
        tries.append(1)
        found = real(self)
        return found | {"items": [i for i in found["items"] if i["name"] != "Vollbild"]} if len(tries) < 3 else found

    monkeypatch.setattr(type(fake), "_fenster_inhalt", late)
    monkeypatch.setattr(ablauf, "GEDULD", 5)
    done = run(mac, core, mac.post(f"/api/zugriff/ablaeufe/{saved['id']}/starten", json={}).json())
    assert done["status"] == "erledigt", done["fehler"]


def test_a_live_session_is_recorded_as_a_whole(mac, core, fake):  # noqa: F811
    enable(mac, ALLE)
    ctx = tool_ctx(core)
    run(mac, core, request(ctx, schritte=[{"aktion": "oeffnen", "programm": "Notizen"}]), sitzung=True)
    request(ctx, schritte=[{"aktion": "klicken", "element": "Vollbild"}])
    service.execute_ready(core)
    request(ctx, schritte=[{"aktion": "tippen", "text": "Hallo"}, {"aktion": "klicken", "element": "Gibt es nicht"}])
    service.execute_ready(core)
    out = asyncio.run(zugriff_tools.desktop_ablauf(ctx, action="speichern", name="„Notiz“"))
    assert out["gespeichert"] == "Notiz"
    steps = json.loads(core.db.val("SELECT schritte FROM desktop_ablaeufe"))
    assert [s["aktion"] for s in steps] == ["oeffnen", "klicken", "tippen"]  # the failed one is left out
    assert steps[1]["ruhe"] and steps[2]["ruhe"] and "ruhe" not in steps[0]
    again = asyncio.run(zugriff_tools.desktop_ablauf(ctx, action="starten", name="notiz"))
    assert again["erlaubt"] and again["durch"] == "die Live-Sitzung"  # same rule as every request in the session


def test_chat_tool_names_rename_delete(mac, core, fake, recorded):  # noqa: F811
    save(mac, recorded)
    save(mac, recorded, "Tagesbericht")
    ctx = tool_ctx(core)
    call = lambda **kw: asyncio.run(zugriff_tools.desktop_ablauf(ctx, **kw))  # noqa: E731
    assert [a["name"] for a in call()["ablaeufe"]] == ["Tagesbericht", "Wochenbericht"]
    assert "Welcher Ablauf? „Tagesbericht“, „Wochenbericht“" in call(action="starten", name="bericht")["fehler"]
    asked = call(action="starten", name="wochen")
    assert asked["wartet_auf_erlaubnis"] and ctx.zugriffe[-1]["id"] == asked["zugriff_id"]
    assert call(action="umbenennen", name="Tagesbericht", neuer_name="Montag")["umbenannt"] == "Montag"
    assert "gibt es schon" in call(action="umbenennen", name="Montag", neuer_name="wochenbericht")["fehler"]
    assert call(action="loeschen", name="Montag") == {"geloescht": "Montag"}
    assert "gibt es nicht" in call(action="starten", name="Montag")["fehler"]


def test_replacing_only_when_asked(mac, recorded):  # noqa: F811
    first = save(mac, recorded)
    res = mac.post("/api/zugriff/ablaeufe", json={"name": "wochenbericht", "zugriff_id": recorded["id"]})
    assert res.status_code == 422 and "gibt es schon" in res.json()["detail"]
    assert save(mac, recorded, ersetzen=True, auswahl=[0])["id"] == first["id"]
    assert len(mac.get("/api/zugriff/ablaeufe").json()["ablaeufe"]) == 1
    looks = mac.post("/api/zugriff/ablaeufe", json={"name": "Nur sehen", "zugriff_id": recorded["id"], "auswahl": [1]})
    assert looks.status_code == 422


def test_the_model_cannot_pass_a_workflow_as_steps(mac, core, fake):  # noqa: F811
    enable(mac, ALLE)
    many = [{"aktion": "ablauf", "name": "x"}] + [{"aktion": "tasten", "tasten": "tab"}] * 30
    assert "desktop_ablauf" in request(tool_ctx(core), schritte=many)["fehler"]
    assert len(aktionen.schritte(many)) == 31
    with pytest.raises(ZugriffError):
        aktionen.schritte(many * 2)
    with pytest.raises(ZugriffError):  # the block list counts for recorded steps too
        aktionen.schritte([{"aktion": "ablauf", "name": "x"}, {"aktion": "oeffnen", "programm": "Terminal"}])


def test_an_older_version_refuses_the_request(monkeypatch):
    """Before D16 ``in`` and ``rahmen`` were dropped – such a computer must not run the steps without their checks."""
    monkeypatch.delitem(aktionen.AKTIONEN, "ablauf")
    with pytest.raises(ZugriffError, match="Unbekannter Schritt"):
        aktionen.schritte([{"aktion": "ablauf", "name": "x"}, {"aktion": "tippen", "text": "a", "in": "Notizen"}])


def test_only_the_own_workflows(mac, core, recorded):  # noqa: F811
    saved = save(mac, recorded)
    core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES('b@x.example','B','x','user',0)")
    other = core.db.one("SELECT * FROM users WHERE email = 'b@x.example'")
    assert ablauf.liste(core, other) == []
    for call in (lambda: ablauf.starten(core, other, saved["id"]), lambda: ablauf.loeschen(core, other, saved["id"]),
                 lambda: ablauf.vorschlag(core, other, recorded["id"])):
        with pytest.raises(ZugriffError):
            call()


def test_telegram_starts_by_name_without_the_model(tg, fake):  # noqa: F811
    core, _, robin = tg
    steps = json.dumps([{"aktion": "oeffnen", "programm": "Notizen"}])
    host = core.db.val("SELECT host FROM desktop_geraete") or service.host()
    core.db.x("INSERT INTO desktop_ablaeufe(id, user_id, host, name, schritte, created_at, updated_at) VALUES(?,?,?,?,?,0,0)",
              ("a1", robin["id"], host, "Notizen auf", steps))

    async def go():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update({"update_id": 90, "message": {"message_id": 5, "chat": {"id": 555, "type": "private"},
                                           "from": {"id": 555, "first_name": "Robin"}, "text": "/ablauf notizen"}})
        for _ in range(50):
            if core.db.val("SELECT count(*) FROM desktop_zugriffe"):
                break
            await asyncio.sleep(0.05)
        await core.telegram.stop()

    asyncio.run(go())
    row = core.db.one("SELECT * FROM desktop_zugriffe")
    assert row["status"] == "wartet" and row["channel"] == "telegram" and "Notizen auf" in row["schritte"]
    assert "Notizen auf – 1 Schritt auf" in service.telegram_overview(core, robin)
