"""Darstellung der Startseite und Farbwelt (2026-12-08): Diagrammarten, Farben und Symbole je Widget, das neue Widget
„Kennzahlen mit Verlauf“, Farbwelten je Nutzer (API, Anmeldestatus, Chat, Telegram, Abgleich) und die Oberfläche
(alle Symbole und Farben vorhanden, Werkzeuge im Gestalten-Modus liegen nicht über Titel und Symbol)."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

from aegis import dashboard, farbwelt
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.sync import describe

from .conftest import EMPLOYEE, login_as, make_user

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"


def _core(client):
    return client.app.state.core


def _admin(core):
    return dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))


# --- Diagrammarten, Farben, Symbole ---------------------------------------------------------------------------------
def test_catalog_lists_variants_colors_icons(admin):
    data = admin.get("/api/start/layout").json()
    by_id = {w["id"]: w for w in data["catalog"]}
    assert [v["key"] for v in by_id["radar_trend"]["variants"]] == ["saeulen", "flaeche", "linie", "punkte", "radial"]
    assert [v["key"] for v in by_id["aufgaben_status"]["variants"]][:3] == ["ring", "halbring", "kuchen"]
    assert by_id["kosten_verlauf"]["variants"][-1] == {"key": "kumuliert", "label": "Aufsummiert"}
    assert by_id["ki_gehirn"]["variants"] == []  # 3D und Listen haben keine Diagrammarten
    assert {c["key"] for c in data["colors"]} == set(dashboard.WIDGET_COLORS)
    assert "rocket" in data["icons"] and len(data["icons"]) >= 30


def test_look_is_saved_and_cleaned(admin):
    items = [
        {"widget": "radar_trend", "size": "s", "variant": "radial", "color": "glut", "icon": "rocket"},
        {"widget": "aufgaben_status", "size": "s", "variant": "ring", "color": "auto"},  # Standardwerte entfallen
        {"widget": "akten_verlauf", "size": "m", "variant": "kuchen", "color": "lila", "icon": "<script>"},
        {"widget": "ki_gehirn", "size": "m", "variant": "radial", "color": "glut", "icon": "planet"},
    ]
    saved = admin.put("/api/start/layout", json={"items": items}).json()["items"]
    assert {k: saved[0][k] for k in ("variant", "color", "icon")} == {"variant": "radial", "color": "glut", "icon": "rocket"}
    assert "variant" not in saved[1] and "color" not in saved[1]
    assert not {"variant", "color", "icon"} & set(saved[2])  # unbekannte Werte fliegen raus
    assert "variant" not in saved[3] and "color" not in saved[3] and saved[3]["icon"] == "planet"
    again = admin.get("/api/start/layout").json()["items"]
    assert again[0]["variant"] == "radial"


def test_set_look_api_and_errors(admin):
    admin.put("/api/start/layout", json={"preset": "zahlen"})
    data = admin.put("/api/start/darstellung/radar_trend", json={"variant": "Fläche", "color": "Polarlicht"}).json()
    hit = next(i for i in data["items"] if i["widget"] == "radar_trend")
    assert hit["variant"] == "flaeche" and hit["color"] == "polar"
    data = admin.put(f"/api/start/darstellung/{hit['id']}", json={"variant": "saeulen", "icon": "flame"}).json()
    hit = next(i for i in data["items"] if i["widget"] == "radar_trend")
    assert "variant" not in hit and hit["icon"] == "flame" and hit["color"] == "polar"
    assert admin.put("/api/start/darstellung/radar_trend", json={"variant": "torte"}).status_code == 400
    assert admin.put("/api/start/darstellung/begruessung", json={"color": "glut"}).status_code == 400
    assert admin.put("/api/start/darstellung/ki_gehirn", json={"icon": "cpu"}).status_code == 400  # nicht auf der Seite


def test_kennzahlen_widget(admin):
    core = _core(admin)
    user = _admin(core)
    assert dashboard.BY_ID["kennzahlen"].since == 2
    # wer den Katalog vor dem Widget gespeichert hat, sieht es als „Neu“ – aber nicht auf der Startseite
    admin.put("/api/start/layout", json={"preset": "klassisch"})
    core.db.x("UPDATE start_layouts SET known = 1")
    data = admin.get("/api/start/layout").json()
    assert next(w for w in data["catalog"] if w["id"] == "kennzahlen")["new"]
    assert "kennzahlen" not in [i["widget"] for i in data["items"]]
    metrics = dashboard.data(core, user, ["kennzahlen"])["kennzahlen"]["metrics"]
    keys = [m["key"] for m in metrics]
    assert keys[:2] == ["nachrichten", "akten"] and "kosten" in keys
    nachrichten = metrics[0]
    assert len(nachrichten["values"]) == 14 and nachrichten["sub"] == "letzte 7 Tage"
    assert next(m for m in metrics if m["key"] == "akten")["sub"] == "letzte 4 Wochen"
    assert next(m for m in metrics if m["key"] == "kosten")["money"] is True
    # Mitarbeiter: keine Kosten
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    assert "kosten" not in [m["key"] for m in other.get("/api/start/daten?w=kennzahlen").json()["kennzahlen"]["metrics"]]


# --- Farbwelt -------------------------------------------------------------------------------------------------------
def test_farbwelt_api_and_status(admin):
    assert admin.get("/api/farbwelt").json()["current"] == "aegis"
    assert admin.get("/api/auth/status").json()["farbwelt"] == "aegis"
    data = admin.put("/api/farbwelt", json={"farbwelt": "Polarlicht"}).json()
    assert data["current"] == "polar" and sum(w["current"] for w in data["worlds"]) == 1
    assert admin.get("/api/auth/status").json()["farbwelt"] == "polar"
    assert admin.put("/api/farbwelt", json={"farbwelt": "neon"}).status_code == 400
    # je Nutzer: Mitarbeiter behält den Standard
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    assert other.get("/api/farbwelt").json()["current"] == "aegis"
    assert "ui_prefs" in describe(_core(admin).db, "main")  # gleicht sich auf alle Geräte ab


def test_chat_tool_darstellung_and_farbwelt(admin):
    core = _core(admin)
    user = _admin(core)
    ctx = ToolContext(core=core, user=user, conversation_id="")
    run = lambda **kw: asyncio.run(TOOLS_BY_NAME["startseite"].handler(ctx, **kw))  # noqa: E731
    run(action="vorlage", vorlage="zahlen")
    options = run(action="darstellung", widget="Aufgaben-Stand")
    assert "Halbring" in options["diagrammarten"] and "Smaragd" in options["farben"]
    assert run(action="darstellung", widget="Aufgaben-Stand", diagrammart="Halbring", farbe="Smaragd")["ok"]
    hit = next(i for i in dashboard.layout(core, user)["items"] if i["widget"] == "aufgaben_status")
    assert hit["variant"] == "halbring" and hit["color"] == "smaragd"
    assert "fehler" in run(action="darstellung", widget="Aufgaben-Stand", diagrammart="Torte")
    shown = run(action="farbwelt", farbwelt_name="Glut")
    assert shown["aktuell"] == "glut" and "● Glut" in shown["farbwelten"]
    assert farbwelt.get(core, user) == "glut"
    assert "fehler" in run(action="farbwelt", farbwelt_name="Neon")
    catalog = run(action="katalog")
    assert "Radial" in next(w for w in catalog["widgets"] if w["kennung"] == "radar_trend")["diagrammarten"]


from .test_team import tg  # noqa: E402,F401 – Fixture
from .test_telegram import update  # noqa: E402


def test_telegram_farbwelt(tg):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/startseite farbwelt"))
        await core.telegram.handle_update(update("/startseite farbwelt amethyst"))
        await core.telegram.handle_update(update("/startseite farbwelt neon"))

    asyncio.run(scenario())
    listing, chosen, bad = fake.texts[-3:]
    assert "● Ægis" in listing and "● Amethyst" in chosen and "gibt es nicht" in bad
    user = dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    assert farbwelt.get(core, user) == "amethyst"


# --- Oberfläche -----------------------------------------------------------------------------------------------------
def _ui_icons() -> set[str]:
    ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
    block = ui[ui.index("const ICONS = {"):ui.index("\n};", ui.index("const ICONS = {"))]
    return set(re.findall(r"^\s+'?([a-z0-9-]+)'?: '", block, re.M))


def test_every_icon_and_variant_preview_exists():
    icons = _ui_icons()
    assert set(dashboard.WIDGET_ICONS) <= icons, set(dashboard.WIDGET_ICONS) - icons
    variants = {k for w in dashboard.CATALOG for k, _ in w.variants}
    assert {f"v-{k}" for k in variants} <= icons, {f"v-{k}" for k in variants} - icons
    assert {w.icon for w in dashboard.CATALOG} <= icons | {"grid"}
    assert {"palette", "resize", "grid"} <= icons


def test_every_color_has_values():
    farben = (WEB / "js" / "farben.js").read_text(encoding="utf-8")
    worlds = farben[farben.index("export const FARBWELTEN"):farben.index("export const WIDGET_PALETTES")]
    palettes = farben[farben.index("export const WIDGET_PALETTES"):]
    for key in farbwelt.WORLDS:
        assert re.search(rf"^\s+{key}: {{", worlds, re.M), key
    for key in dashboard.WIDGET_COLORS:
        if key != "auto":
            assert re.search(rf"^\s+{key}: \[", palettes, re.M), key
    # hell und dunkel getrennt, Akzent und Verlauf je Farbwelt
    assert worlds.count("vars: W(") == len(farbwelt.WORLDS) - 1


def test_edit_tools_do_not_cover_the_title():
    """Regression „Icons stecken ineinander“: Werkzeuge im Gestalten-Modus schweben nicht mehr über dem Kopf."""
    css = (WEB / "css" / "start-grid.css").read_text(encoding="utf-8")
    rule = re.search(r"\.start\.editing \.sg-tools \{([^}]*)\}", css).group(1)
    assert "absolute" not in rule and "var(--chart-surface)" in rule  # in der Zeile, deckend
    assert ".sg-head h2 .sg-title" in css and "text-overflow: ellipsis" in css
    start = (WEB / "js" / "views" / "start.js").read_text(encoding="utf-8")
    assert start.index("class: 'sg-tools'") < start.index("class: 'sg-head'")  # Werkzeugzeile vor dem Kopf


def test_axis_labels_never_overlap_logic_present():
    widgets = (WEB / "js" / "widgets.js").read_text(encoding="utf-8")
    assert "function xLabels(" in widgets and "leftEdge" in widgets
    for name in ("barChart(", "lineChart(", "donut("):
        assert name not in widgets, f"alte Diagrammfunktion {name} noch in Gebrauch"
