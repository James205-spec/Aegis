"""Glas 2.0, neue linke Spalte und lebendigere KI-Mitarbeiter (0.82.0).

Neue linke Spalte, Maskottchen, einfachere Arbeit mit den Agenten, Konnektoren je Mitarbeiter, mehr Glas.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.team import avatars
from aegis.team.presets import ROLES
from aegis.team.service import team

from .conftest import ADMIN

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def seeded(request):
    if "admin" in request.fixturenames:
        request.getfixturevalue("admin")
        team(request.getfixturevalue("core")).seed()


def connector(admin, kind: str, name: str, values: dict) -> dict:
    assert admin.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200
    response = admin.post("/api/tresor/konnektoren", json={"type": kind, "name": name, "values": values})
    assert response.status_code == 200, response.text
    return response.json()


# --- Maskottchen ------------------------------------------------------------------------------------------------------
def test_mascot_avatars_are_validated_and_offered():
    clean = avatars.clean({"mascot": "wolke", "background": "minze", "badge": "radar", "hair": "egal"})
    assert clean == {"mascot": "wolke", "background": "minze", "badge": "radar"}
    assert avatars.clean({"mascot": "qualle", "background": "gibtsnicht"})["background"] == "ozean"
    with pytest.raises(avatars.AvatarError):
        avatars.clean({"mascot": "drache"})
    assert set(avatars.options()["mascot"]) == set(avatars.MASCOTS)
    # Jede Vorlage hat ein passendes Maskottchen, jeder Charakter eine Entsprechung
    assert all(role["mascot"] in avatars.MASCOTS for role in ROLES.values())
    assert set(avatars.CHARACTER_MASCOT) == set(avatars.CHARACTERS)


def test_mascots_in_the_ui_match_the_server():
    js = (WEB / "js" / "mascots.js").read_text()
    for name in avatars.MASCOTS:
        assert re.search(rf"\b{name}: \{{ label:", js), f"{name} fehlt in mascots.js"
        assert re.search(rf"\b{name}: '", js), f"{name} hat keine Körperform"
    for character, mascot in avatars.CHARACTER_MASCOT.items():
        assert f"{character}: '{mascot}'" in js
    for background in avatars.BACKGROUNDS:
        assert f"{background}: ['#" in js, f"Farbe {background} fehlt"


def test_agent_with_mascot_is_saved_and_listed_light(admin, core):
    made = admin.post("/api/team/agents", json={"name": "Wolle", "preset": "assistenz",
                                                "avatar": {"mascot": "tropfen", "background": "koralle"}})
    assert made.status_code == 200, made.text
    assert made.json()["avatar"] == {"mascot": "tropfen", "background": "koralle", "badge": ""}
    light = admin.get("/api/team/kurz").json()["agents"]
    assert {"Vera", "Kai", "Wolle"} <= {a["name"] for a in light}
    wolle = next(a for a in light if a["name"] == "Wolle")
    assert set(wolle) == {"id", "name", "role", "avatar", "status"} and wolle["status"] == "bereit"
    meta = admin.get("/api/team/meta").json()
    assert "tropfen" in meta["avatar"]["mascot"] and meta["roles"]["coding"]["connectors"][0] == "github"


# --- Konnektoren je Mitarbeiter --------------------------------------------------------------------------------------
def test_connectors_are_assigned_shown_and_cleaned(admin, core):
    gmail = connector(admin, "gmail", "Gmail", {"email": "robin@nordlicht.example", "app_password": "abcd efgh ijkl mnop"})
    github = connector(admin, "github", "GitHub", {"token": "ghp_geheim"})
    theo = admin.post("/api/team/agents", json={"name": "Theo", "preset": "assistenz"}).json()
    assert theo["connectors"] == []
    saved = admin.put(f"/api/team/agents/{theo['id']}", json={"settings": {"connectors": [gmail["id"], "gibtsnicht", gmail["id"]]}})
    assert saved.status_code == 200, saved.text
    out = saved.json()
    assert out["settings"]["connectors"] == [gmail["id"]]  # Unbekanntes und Doppeltes fallen weg
    assert out["connectors"][0] | {"id": gmail["id"], "name": "Gmail", "type": "gmail", "icon": "gmail", "service": "Gmail"} == out["connectors"][0]
    assert "ghp_geheim" not in str(out) and "abcd efgh" not in str(out)
    # Andere Einstellungen bleiben beim Zuteilen erhalten
    assert out["settings"]["telegram_reports"] is not None
    meta = admin.get("/api/team/meta").json()["connectors"]
    assert {c["name"] for c in meta["connected"]} == {"Gmail", "GitHub"} and any(c["type"] == "slack" for c in meta["catalog"])
    # Im Systemprompt steht, welche Dienste ihm gehören – ohne Zugangsdaten
    prompt = team(core).persona_prompt(team(core).agent(theo["id"]))
    assert "## Deine Konnektoren" in prompt and "- Gmail (Gmail)" in prompt and "GitHub" not in prompt
    # Entfernt man den Konnektor, verschwindet er auch beim Mitarbeiter
    assert admin.delete(f"/api/tresor/konnektoren/{gmail['id']}").status_code == 200
    assert admin.get(f"/api/team/agents/{theo['id']}").json()["connectors"] == []
    assert github


def test_member_only_sees_and_uses_his_connectors(admin, core):
    gmail = connector(admin, "gmail", "Gmail", {"email": "robin@nordlicht.example", "app_password": "abcd efgh ijkl mnop"})
    connector(admin, "github", "GitHub", {"token": "ghp_geheim"})
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    tool = TOOLS_BY_NAME["konnektor"]
    everyone = run(tool.handler(ToolContext(core, user), aktion="liste"))
    assert {k["konnektor"] for k in everyone["konnektoren"]} == {"Gmail", "GitHub"}
    own = ToolContext(core, user, agent_connectors=[gmail["id"]])
    listed = run(tool.handler(own, aktion="liste"))
    assert [k["konnektor"] for k in listed["konnektoren"]] == ["Gmail"]
    refused = run(tool.handler(own, aktion="ausfuehren", konnektor="GitHub", befehl="repos"))
    assert "nicht zugeteilt" in refused["fehler"] and refused["verfuegbar"] == ["Gmail"]
    # Ohne zugeteilte Konnektoren hat das Werkzeug für ihn nichts – es erscheint dann gar nicht
    assert tool.available(ToolContext(core, user, agent_connectors=[])) is False


def test_runner_gives_member_the_connector_tool_and_only_his_connectors(admin, core, monkeypatch):
    from aegis.agent import runner

    gmail = connector(admin, "gmail", "Gmail", {"email": "robin@nordlicht.example", "app_password": "abcd efgh ijkl mnop"})
    theo = admin.post("/api/team/agents", json={"name": "Theo", "preset": "assistenz"}).json()
    assert "konnektor" not in theo["tools"]
    admin.put(f"/api/team/agents/{theo['id']}", json={"settings": {"connectors": [gmail["id"]]}})
    seen = {}
    original = runner.tools_for

    def spy(ctx):
        tools = original(ctx)
        seen["connectors"] = ctx.agent_connectors
        seen["names"] = [t.name for t in tools]
        return tools

    monkeypatch.setattr(runner, "tools_for", spy)
    conv = admin.post(f"/api/team/agents/{theo['id']}/chat").json()["conversation_id"]
    response = admin.post(f"/api/conversations/{conv}/messages", json={"text": "Was steht heute im Posteingang?"})
    assert response.status_code == 200
    assert seen["connectors"] == [gmail["id"]] and "konnektor" in seen["names"]
    # Ægis selbst bleibt wie bisher (alle erlaubten Konnektoren)
    plain = admin.post("/api/conversations").json()["id"]
    admin.post(f"/api/conversations/{plain}/messages", json={"text": "Hallo"})
    assert seen["connectors"] is None


def test_chat_tool_assigns_connectors(admin, core):
    gmail = connector(admin, "gmail", "Gmail", {"email": "robin@nordlicht.example", "app_password": "abcd efgh ijkl mnop"})
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    tool = TOOLS_BY_NAME["team_mitarbeiter"]
    ctx = ToolContext(core, user)
    made = run(tool.handler(ctx, aktion="anlegen", name="Lotte", vorlage="assistenz", konnektoren=["gmail"]))
    assert made["ok"], made
    lotte = team(core).find_agent("Lotte")
    assert lotte["settings"]["connectors"] == [gmail["id"]]
    missing = run(tool.handler(ctx, aktion="ändern", name="Lotte", konnektoren=["Notion"]))
    assert not missing["ok"] and "Notion" in missing["fehler"] and missing["verbunden"] == ["Gmail"]
    cleared = run(tool.handler(ctx, aktion="ändern", name="Lotte", konnektoren=["keine"]))
    assert cleared["ok"] and team(core).find_agent("Lotte")["settings"]["connectors"] == []
    listed = run(tool.handler(ctx, aktion="liste"))
    assert next(m for m in listed["mitarbeiter"] if m["name"] == "Lotte")["konnektoren"] == []


# --- „Frag dein Team“ -------------------------------------------------------------------------------------------------
def test_ask_the_team_routes_to_the_right_member(admin, core):
    hit = admin.post("/api/team/zuordnen", json={"text": "Vera, schau dir bitte die Polarstern GmbH an"}).json()
    assert hit["agent"]["name"] == "Vera" and "angesprochen" in hit["reason"]
    none = admin.post("/api/team/zuordnen", json={"text": "Wie spät ist es?"}).json()
    assert none["agent"] is None and "Ægis" in none["reason"]


# --- Glas, Spalte, Tempo (Regeln im Code) -----------------------------------------------------------------------------
def test_glass_stylesheet_is_loaded_last_and_keeps_scrolling_cheap():
    html = (WEB / "index.html").read_text()
    links = re.findall(r'href="/static/css/([^"]+)\.css"', html)
    # Only the high-contrast rules (zugang.css) stand behind it: they have to win against the glass
    assert links[-2:] == ["glas", "zugang"], "glas.css muss nach allen anderen Stilen kommen"
    css = (WEB / "css" / "glas.css").read_text()
    # Karten im Inhalt ohne Hintergrund-Unschärfe (das kostet beim Scrollen), mit niedriger Spezifität (:where)
    assert re.search(r":where\(\.main\) \.glass:where\(:not\([^)]*\.popover[^)]*\.modal[^)]*\)\)\s*\{\s*-webkit-backdrop-filter: none; backdrop-filter: none;", css)
    # Bewegung der Maskottchen: nur transform/opacity, Blinzeln in Stufen, anhalten ohne Fokus und bei reduzierter Bewegung
    for name, body in re.findall(r"@keyframes (mz-[a-z]+) \{(.*?)\}\s*\n", css):
        assert not re.search(r"\b(width|height|top|left|right|bottom|margin|filter|box-shadow)\s*:", body), name
    assert "mz-blink 5.2s steps(1)" in css
    assert "html.ruhig .av-mascot .mz" in css and "prefers-reduced-motion: reduce" in css
    assert "will-change: transform" in css  # Schweben = eine Ebene, die der Grafikchip verschiebt


def test_sidebar_has_search_rail_team_strip_and_no_overlapping_footer():
    js = (WEB / "js" / "app.js").read_text()
    for needle in ("side-search search-btn", "rail-btn", "side-team", "side-scroll", "/team/kurz", "nav-fold"):
        assert needle in js, needle
    css = (WEB / "css" / "glas.css").read_text()
    # Fußzeile steht im Rechner-Layout fest unten statt über dem Verlauf zu kleben
    assert re.search(r"\.sidebar > footer \{\s*position: static;", css)
    # app.css setzt `.sidebar > :not(.conversations) { flex-shrink: 0 }` – der Scrollbereich muss das überstimmen,
    # sonst schiebt er auf kleinen Fenstern Profil und Abmelden aus dem Bild
    assert re.search(r"\.sidebar > \.side-scroll \{ flex: 1 1 auto; min-height: 0;", css)
    assert ".layout.schmal" in css and "grid-template-columns: 74px" in css
    # Die Team-Leiste fragt keine Rechner und zählt keine Akten
    from aegis.team.service import TeamService
    import inspect

    source = inspect.getsource(TeamService.roster_light)
    assert "team_akten" not in source and "compute" not in source and "nodes" not in source
