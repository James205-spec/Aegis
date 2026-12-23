"""Startseite zum Selbstgestalten (aegis/dashboard.py): Katalog, Rechte, Speichern und Bereinigen, Vorlagen,
Daten der Widgets (KI-Gehirn nach Bereichen und Training, Aufgaben, Aktivität, Akten, Radar), Chat-Werkzeug,
Telegram und Abgleich."""
from __future__ import annotations

import asyncio
import json
import re
import secrets
from datetime import date, timedelta

from aegis import dashboard
from aegis.agent.lean import TRIGGERS
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.sync import describe

from .conftest import EMPLOYEE, login_as, make_user


DEFAULT = [pair for pair in dashboard.DEFAULT if pair[0] != "adventskalender"]  # only there in December, see tests/test_weihnachten.py


def _core(client):
    return client.app.state.core


def _admin(core):
    return dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))


def _widgets(data):
    return [i["widget"] for i in data["items"]]


# --- Katalog, Layout, Rechte ----------------------------------------------------------------------------------------
def test_default_layout_and_catalog(admin):
    data = admin.get("/api/start/layout").json()
    assert data["custom"] is False
    assert _widgets(data) == [w for w, _ in DEFAULT]
    assert {"3D-Ansichten", "Diagramme", "Arbeiten"} == {w["category"] for w in data["catalog"]}
    ids = {w["id"] for w in data["catalog"]}
    assert {"ki_gehirn", "team_orbit", "kosten_3d", "wissen_galaxie", "netz_3d", "kosten_verlauf"} <= ids
    assert data["sizes"]["l"] == {"cols": 2, "rows": 3, "label": "Groß"}
    assert {p["key"] for p in data["presets"]} == {"klassisch", "kommandozentrale", "zahlen"}
    assert data["new_count"] == 0  # wer nie etwas geändert hat, kennt den ganzen Katalog


def test_employee_sees_no_admin_widgets(admin):
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    data = other.get("/api/start/layout").json()
    ids = {w["id"] for w in data["catalog"]}
    assert "kosten_3d" not in ids and "netz_3d" not in ids and "kosten_verlauf" not in ids
    assert "ki_gehirn" in ids
    # auch per Speichern oder Datenabfrage nicht zu bekommen
    saved = other.put("/api/start/layout", json={"items": [{"widget": "kosten_3d", "size": "m"},
                                                          {"widget": "ki_gehirn", "size": "m"}]}).json()
    assert _widgets(saved) == ["ki_gehirn"]
    assert "kosten_3d" not in other.get("/api/start/daten?w=kosten_3d,ki_gehirn").json()
    assert admin.get("/api/verbrauch").status_code == 200


def test_feature_widgets_follow_switches(admin):
    core = _core(admin)
    core.set("osint_enabled", "0")
    core.set("radar_enabled", "0")
    ids = {w["id"] for w in admin.get("/api/start/layout").json()["catalog"]}
    assert "firmensitz_3d" not in ids and "radar_trend" not in ids
    core.set("osint_enabled", "1")
    core.set("radar_enabled", "1")
    ids = {w["id"] for w in admin.get("/api/start/layout").json()["catalog"]}
    assert "firmensitz_3d" in ids and "radar_trend" in ids


def test_save_cleans_layout(admin):
    items = [{"id": "abcd1234", "widget": "ki_gehirn", "size": "xl"},
             {"id": "abcd1234", "widget": "team_orbit", "size": "riesig"},   # doppelte Kennung, falsche Größe
             {"id": "<script>", "widget": "aktivitaet", "size": "w"},       # ungültige Kennung
             {"widget": "gibtsnicht", "size": "m"}]
    data = admin.put("/api/start/layout", json={"items": items}).json()
    assert data["custom"] is True
    assert _widgets(data) == ["ki_gehirn", "team_orbit", "aktivitaet"]
    assert [i["size"] for i in data["items"]] == ["xl", "m", "w"]
    ids = [i["id"] for i in data["items"]]
    assert ids[0] == "abcd1234" and len(set(ids)) == 3 and all(len(i) >= 4 for i in ids)
    # bleibt gespeichert
    assert _widgets(admin.get("/api/start/layout").json()) == ["ki_gehirn", "team_orbit", "aktivitaet"]
    core = _core(admin)
    assert dashboard._clean(core, _admin(core), ["quatsch", {"widget": "akten"}])[0]["size"] == "m"  # noqa: SLF001
    too_many = [{"widget": "akten", "size": "m"}] * (dashboard.MAX_WIDGETS + 1)
    response = admin.put("/api/start/layout", json={"items": too_many})
    assert response.status_code == 400 and "Höchstens" in response.json()["detail"]


def test_presets_add_remove_reset(admin):
    core = _core(admin)
    user = _admin(core)
    data = admin.put("/api/start/layout", json={"preset": "kommandozentrale"}).json()
    assert _widgets(data)[:3] == ["begruessung", "ki_gehirn", "team_orbit"] and "netz_3d" in _widgets(data)
    assert admin.put("/api/start/layout", json={"preset": "gibtsnicht"}).status_code == 400
    data = dashboard.add(core, user, "radar_trend", "w", position=1)
    assert _widgets(data)[1] == "radar_trend" and data["items"][1]["size"] == "w"
    data = dashboard.add(core, user, "aufgaben_status", "riesig")  # unbekannte Größe → Standard
    assert data["items"][-1]["size"] == "s"
    data = dashboard.remove(core, user, "netz_3d")
    assert "netz_3d" not in _widgets(data)
    data = admin.delete("/api/start/layout").json()
    assert data["custom"] is False and _widgets(data) == [w for w, _ in DEFAULT]


def test_new_widgets_are_marked_not_added(admin, monkeypatch):
    core = _core(admin)
    admin.put("/api/start/layout", json={"preset": "klassisch"})
    newer = dashboard.Widget("test_neu", "Test-Widget", "Diagramme", "chart", "Neu dazu", ("m",), "m",
                             since=dashboard.CATALOG_VERSION + 1)
    monkeypatch.setattr(dashboard, "CATALOG", dashboard.CATALOG + [newer])
    monkeypatch.setitem(dashboard.BY_ID, "test_neu", newer)
    data = dashboard.layout(core, _admin(core))
    assert data["new_count"] == 1 and next(w for w in data["catalog"] if w["id"] == "test_neu")["new"]
    assert "test_neu" not in _widgets(data)  # nie ungefragt auf der Startseite


def test_find_widget():
    assert dashboard.find_widget("KI-Gehirn").id == "ki_gehirn"
    assert dashboard.find_widget("gehirn").id == "ki_gehirn"
    assert dashboard.find_widget("kosten 3d").id == "kosten_3d"
    assert dashboard.find_widget("team_orbit").id == "team_orbit"
    assert dashboard.find_widget("") is None and dashboard.find_widget("xyzzy") is None


# --- Daten der Widgets ----------------------------------------------------------------------------------------------
def _dataset(core, kind, rows, finished=False, running=None):
    ds = secrets.token_hex(5)
    t = now()
    core.db.x("INSERT INTO ft_datasets(id, name, kind, created_at, updated_at) VALUES(?,?,?,?,?)",
              (ds, f"Satz {ds}", kind, t, t))
    core.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)",
                 [(ds, p, r, extra, t) for p, r, extra in rows])
    if finished:
        core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, created_at, finished_at) "
                  "VALUES(?,?,?,?,?,?,?)", (secrets.token_hex(5), ds, "fertig", "qwen3-8b", "fertig", t - 10, t))
    if running is not None:
        core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, progress, params, created_at) "
                  "VALUES(?,?,?,?,?,?,?,?)", (secrets.token_hex(5), ds, "Läuft gerade", "qwen3-8b", "laeuft",
                                              json.dumps({"iteration": running[0]}), json.dumps({"iters": running[1]}), t))
    return ds


def test_brain_classifies_areas_and_grows_with_training(admin):
    core = _core(admin)
    user = _admin(core)
    empty = dashboard.data(core, user, ["ki_gehirn"])["ki_gehirn"]
    assert empty["training"] is None and all(a["examples"] == 0 for a in empty["areas"])
    _dataset(core, "charakter", [("Wie grüßt du?", "Moin und herzlich willkommen!", "")] * 12
             + [("Code bitte", "```python\nprint(1)\n```", "")] * 5, finished=True)
    _dataset(core, "frei", [("Wetter?", "Ich frage nach.", json.dumps({"tools": ["wetter"]}))] * 7,
             running=(150, 600))
    _dataset(core, "richtlinien", [("Darf ich?", "Nur mit Einwilligung.", "")] * 4)
    core.set("local_model", "qwen3:8b")
    brain = dashboard.data(core, user, ["ki_gehirn"])["ki_gehirn"]
    areas = {a["key"]: a for a in brain["areas"]}
    assert areas["sprache"]["examples"] == 12 and areas["sprache"]["trained"] == 12
    assert areas["code"]["examples"] == 5 and areas["code"]["trained"] == 5
    assert areas["werkzeuge"]["examples"] == 7 and areas["werkzeuge"]["trained"] == 0
    assert areas["regeln"]["examples"] == 4
    assert brain["training"] == {"name": "Läuft gerade", "progress": 25.0}
    assert brain["params_b"] == 8.0 and brain["trainings"] == 1 and brain["model"] == "qwen3:8b"
    assert brain["neurons"] > empty["neurons"]  # größeres Basismodell und Gelerntes → mehr Neuronen
    before = brain["neurons"]
    _dataset(core, "wissen", [("Wann liefert Polarstern?", "Dienstags.", "")] * 400, finished=True)
    assert dashboard.data(core, user, ["ki_gehirn"])["ki_gehirn"]["neurons"] > before


def test_task_activity_akten_radar_data(admin):
    core = _core(admin)
    user = _admin(core)
    t = now()
    today = date.today()
    for title, status, due in (("A", "offen", 2), ("B", "offen", -1), ("C", "in_arbeit", None), ("D", "erledigt", None)):
        core.db.x("INSERT INTO todos(title, status, priority, creator_id, assignee_id, due_date, created_at, updated_at) "
                  "VALUES(?,?,?,?,?,?,?,?)", (title, status, "normal", user["id"], user["id"],
                                              (today + timedelta(days=due)).isoformat() if due is not None else None, t, t))
    conv = admin.post("/api/conversations").json()["id"]
    for _ in range(3):
        core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)", (conv, "user", "Hi", t))
    core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)", (conv, "assistant", "Ho", t))
    core.db.x("INSERT INTO team_akten(id, user_id, title, created_at) VALUES(?,?,?,?)", ("akte1", user["id"], "Akte", t))
    core.db.x("INSERT INTO radar_sources(slug, kind, name, target, created_at) VALUES(?,?,?,?,?)",
              ("t", "rss", "T", "https://example.org/feed", t))
    src = core.db.val("SELECT id FROM radar_sources WHERE slug = 't'")
    for n, prio in enumerate(("hoch", "normal", "kritisch")):
        core.db.x("INSERT INTO radar_items(source_id, ext_id, kind, priority, title, found_at) VALUES(?,?,?,?,?,?)",
                  (src, f"x{n}", "modell", prio, "M", t))
    data = admin.get("/api/start/daten?w=aufgaben_status,aktivitaet,akten_verlauf,radar_trend,meine_aufgaben").json()
    tasks = data["aufgaben_status"]
    assert tasks["counts"] == {"offen": 2, "in_arbeit": 1, "erledigt": 1}
    assert [o["title"] for o in tasks["open"]][:2] == ["B", "A"]  # Fälliges zuerst
    assert data["meine_aufgaben"] == tasks
    days = data["aktivitaet"]["days"]
    assert len(days) == 112 and days[-1] == {"day": today.isoformat(), "count": 3}  # nur eigene Fragen
    assert len(data["akten_verlauf"]["weeks"]) == 12 and data["akten_verlauf"]["weeks"][-1]["count"] == 1
    assert data["radar_trend"]["days"][-1] == {"day": today.isoformat(), "all": 3, "important": 2}


def test_data_errors_stay_in_their_widget(admin, monkeypatch):
    def boom(core, user):
        raise RuntimeError("kaputt")

    monkeypatch.setitem(dashboard.PROVIDERS, "aktivitaet", boom)
    data = admin.get("/api/start/daten?w=aktivitaet,aufgaben_status").json()
    assert "error" in data["aktivitaet"] and "counts" in data["aufgaben_status"]


def test_other_widget_data(admin):
    core = _core(admin)
    data = admin.get("/api/start/daten?w=team_orbit,kosten_3d,wissen_galaxie,netz_3d,firmensitz_3d,leitstand").json()
    assert "agents" in data["team_orbit"]
    assert set(data["kosten_3d"]) >= {"series", "landscape", "providers", "total_eur"}
    assert len(data["kosten_3d"]["landscape"]["days"]) == 14
    assert "bases" in data["wissen_galaxie"]
    assert data["netz_3d"]["hub"] == (core.get("company_name") or "Ægis")
    assert data["firmensitz_3d"] == {"current": None, "recent": []}
    assert data["leitstand"]["count"] == 0
    assert admin.get("/api/start/daten?w=" + ",".join(["x"] * 50)).status_code == 200


# --- Chat, Telegram, Abgleich ---------------------------------------------------------------------------------------
def test_chat_tool_startseite(admin):
    core = _core(admin)
    user = _admin(core)
    tool = TOOLS_BY_NAME["startseite"]
    ctx = ToolContext(core=core, user=user, conversation_id="")
    run = lambda **kw: asyncio.run(tool.handler(ctx, **kw))  # noqa: E731
    assert "Deine Startseite (Standard)" in run()["startseite"]
    added = run(action="hinzufuegen", widget="Kosten-Landschaft", groesse="Groß")
    assert added["ok"] and "Kosten-Landschaft (3D) – Groß" in added["startseite"]
    assert _widgets(dashboard.layout(core, user))[1] == "kosten_3d"
    resized = run(action="groesse", widget="kosten landschaft", groesse="Riesig")
    assert "Kosten-Landschaft (3D) – Riesig" in resized["startseite"]
    assert "fehler" in run(action="groesse", widget="Aufgaben-Stand", groesse="Riesig")
    assert "nicht auf der Startseite" in run(action="entfernen", widget="Akten pro Woche")["fehler"]
    assert run(action="vorlage", vorlage="Kommandozentrale")["ok"]
    assert "netz_3d" in _widgets(dashboard.layout(core, user))
    catalog = run(action="katalog")
    assert any(w["kennung"] == "ki_gehirn" for w in catalog["widgets"]) and "gestalten=1" in catalog["link"]
    assert "fehler" in run(action="hinzufuegen", widget="xyzzy")
    assert run(action="zuruecksetzen")["ok"] and not dashboard.layout(core, user)["custom"]
    assert re.search(TRIGGERS["Persönlich"], "setz das ki-gehirn auf meine startseite")


def test_start_layout_table_is_synced(admin):
    assert "start_layouts" in describe(_core(admin).db, "main")


from .test_team import tg  # noqa: E402,F401 – Fixture
from .test_telegram import update  # noqa: E402


def test_telegram_startseite(tg):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/startseite"))
        await core.telegram.handle_update(update("/startseite vorlage zahlen"))
        await core.telegram.handle_update(update("/startseite vorlage gibtsnicht"))

    asyncio.run(scenario())
    show, preset, bad = fake.texts[-3:]
    assert "Deine Startseite (Standard)" in show and "KI-Gehirn (3D)" in show
    assert "Kosten je Tag" in preset and "(Standard)" not in preset
    assert "gibt es nicht" in bad
    user = dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    assert dashboard.layout(core, user)["custom"] is True


# --- AI radar widget (0.152.5) ------------------------------------------------------------------------------------
def _on_page(client) -> list[str]:
    return [i["widget"] for i in client.get("/api/start/layout").json()["items"]]


def test_radar_widget_survives_saving_while_the_radar_is_off(admin):
    admin.put("/api/start/layout", json={"items": [{"id": "aaaa1", "widget": "begruessung", "size": "w"},
                                                   {"id": "bbbb2", "widget": "radar_trend", "size": "w", "color": "glut"}]})
    admin.put("/api/settings", json={"radar_enabled": False})
    assert _on_page(admin) == ["begruessung"]
    items = admin.get("/api/start/layout").json()["items"]
    admin.put("/api/start/layout", json={"items": items + [{"id": "cccc3", "widget": "akten", "size": "m"}]})
    admin.put("/api/settings", json={"radar_enabled": True})
    items = admin.get("/api/start/layout").json()["items"]
    assert [i["widget"] for i in items] == ["begruessung", "akten", "radar_trend"]
    assert items[2]["size"] == "w" and items[2]["color"] == "glut"


def test_radar_widget_comes_back_once(admin):
    core = admin.app.state.core
    admin.put("/api/start/layout", json={"items": [{"id": "aaaa1", "widget": "begruessung", "size": "w"}]})
    assert _on_page(admin) == ["begruessung"]  # a page saved with this version stays as it is
    core.db.x("UPDATE start_layouts SET known = 3")  # … one from before gets the lost widget back
    first = admin.get("/api/start/layout").json()["items"]
    assert [i["widget"] for i in first] == ["begruessung", "radar_trend", "wissensnetz"]
    assert admin.get("/api/start/layout").json()["items"] == first  # same id every time: the page doesn't jump
    admin.put("/api/start/layout", json={"items": first[:1]})
    assert _on_page(admin) == ["begruessung"]  # taken off again: stays away
    core.db.x("UPDATE start_layouts SET known = 3, layout = '[]'")
    assert _on_page(admin) == []


def test_knowledge_net_comes_onto_existing_pages_once(admin):
    core = admin.app.state.core
    admin.put("/api/start/layout", json={"items": [{"id": "aaaa1", "widget": "begruessung", "size": "w"}]})
    core.db.x("UPDATE start_layouts SET known = 4")
    items = admin.get("/api/start/layout").json()["items"]
    assert [i["widget"] for i in items] == ["begruessung", "wissensnetz"]
    admin.put("/api/start/layout", json={"items": items[:1]})
    assert _on_page(admin) == ["begruessung"]


def test_radar_widget_is_on_the_standard_page(admin):
    assert "radar_trend" in _on_page(admin)
