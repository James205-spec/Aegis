"""Linke Spalte personalisieren (aegis/navigation.py): Shop, eigene Reihenfolge, neue Werkzeuge, Abgleich, Chat."""
from __future__ import annotations

import asyncio

from aegis import navigation
from aegis.agent.lean import TRIGGERS
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.sync import describe

from .conftest import EMPLOYEE, login_as, make_user


def _ids(data: dict) -> list[str]:
    return [item["id"] for item in data["items"]]


def test_default_layout_matches_old_sidebar(admin):
    data = admin.get("/api/navigation").json()
    assert data["custom"] is False and data["new_count"] == 0
    # Wie bisher: Start, Chat, AI Team, Akten, Wissen … Labor – Recherche & Co. nur, wenn eingeschaltet
    assert data["pinned"][:4] == ["start", "chat", "team", "wissen"]  # Akten und Projekte: Reiter unter AI Team
    assert "akten" not in data["pinned"] and "projekte" not in data["pinned"]
    assert "labor" in data["pinned"] and {"benutzer", "einstellungen", "protokoll"} <= set(data["pinned"])
    # Shop-Einträge sind da, aber nicht angeheftet
    shop = {item["id"]: item for item in data["items"]}
    assert shop["profil"]["pinned"] is False and shop["lokal"]["pinned"] is False
    assert shop["schluessel"]["admin"] is True
    assert all(item["category"] in data["categories"] for item in data["items"])


def test_employee_sees_no_admin_entries(admin):
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    data = other.get("/api/navigation").json()
    assert not any(item["admin"] for item in data["items"])
    assert "einstellungen" not in data["pinned"]
    # Admin-Einträge lassen sich auch nicht über die API anheften
    saved = other.put("/api/navigation", json={"pinned": ["chat", "einstellungen"]}).json()
    assert saved["pinned"] == ["chat"]


def test_save_order_and_remove(admin):
    saved = admin.put("/api/navigation", json={"pinned": ["chat", "profil", "start", "chat"]})
    assert saved.status_code == 200
    data = admin.get("/api/navigation").json()
    assert data["custom"] is True
    assert data["pinned"] == ["chat", "profil", "start"]  # doppelt nur einmal, Reihenfolge bleibt
    assert {item["id"] for item in data["items"] if item["pinned"]} == {"chat", "profil", "start"}
    assert admin.put("/api/navigation", json={"pinned": ["gibtsnicht"]}).status_code == 400
    # Zurücksetzen
    assert admin.delete("/api/navigation").json()["custom"] is False


def test_new_tool_lands_in_shop_not_in_sidebar(admin, core, monkeypatch):
    admin.put("/api/navigation", json={"pinned": ["chat", "wissen"]})
    extra = navigation.NavEntry("neu-werkzeug", "Neues Werkzeug", "spark", "#/neu", "Arbeiten", "Kam später dazu.")
    monkeypatch.setattr(navigation, "CATALOG", [*navigation.CATALOG, extra])
    monkeypatch.setitem(navigation.BY_ID, extra.id, extra)
    data = admin.get("/api/navigation").json()
    assert data["pinned"] == ["chat", "wissen"]  # eigene Spalte bleibt, wie sie war
    item = next(i for i in data["items"] if i["id"] == "neu-werkzeug")
    assert item["new"] is True and item["pinned"] is False and data["new_count"] == 1
    # Umsortieren im Shop lässt „Neu“ stehen
    again = admin.put("/api/navigation", json={"pinned": ["wissen", "chat"]}).json()
    assert again["new_count"] == 1
    admin.put("/api/navigation", json={"pinned": ["chat", "wissen"]})
    # Shop verlassen → nicht mehr neu, Spalte unverändert
    seen = admin.post("/api/navigation/gesehen").json()
    assert seen["new_count"] == 0 and seen["pinned"] == ["chat", "wissen"]
    # reinziehen
    assert admin.put("/api/navigation", json={"pinned": ["neu-werkzeug", "chat", "wissen"]}).json()["pinned"][0] == "neu-werkzeug"


def test_without_own_layout_new_default_tools_appear(admin, monkeypatch):
    extra = navigation.NavEntry("neu-standard", "Neu mit Standard", "spark", "#/neu", "Arbeiten", "…")
    monkeypatch.setattr(navigation, "CATALOG", [*navigation.CATALOG, extra])
    monkeypatch.setitem(navigation.BY_ID, extra.id, extra)
    monkeypatch.setattr(navigation, "DEFAULT_PINNED", [*navigation.DEFAULT_PINNED, extra.id])
    data = admin.get("/api/navigation").json()
    assert "neu-standard" in data["pinned"] and data["new_count"] == 0


def test_switched_off_feature_keeps_its_place(admin):
    admin.put("/api/settings", json={"osint_enabled": True})
    assert "recherche" in _ids(admin.get("/api/navigation").json())
    admin.put("/api/navigation", json={"pinned": ["recherche", "chat"]})
    admin.put("/api/settings", json={"osint_enabled": False})
    data = admin.get("/api/navigation").json()
    assert "recherche" not in _ids(data) and data["pinned"] == ["chat"]
    admin.put("/api/navigation", json={"pinned": ["chat", "wissen"]})  # speichern, während Recherche aus ist
    admin.put("/api/settings", json={"osint_enabled": True})
    assert admin.get("/api/navigation").json()["pinned"] == ["chat", "wissen", "recherche"]


def test_feature_switched_on_later_counts_as_new(admin):
    admin.put("/api/settings", json={"social_enabled": False})
    admin.put("/api/navigation", json={"pinned": ["chat", "wissen"]})  # erste eigene Spalte, WhatsApp noch aus
    admin.put("/api/settings", json={"social_enabled": True})
    data = admin.get("/api/navigation").json()
    assert data["pinned"] == ["chat", "wissen"]
    assert {i["id"] for i in data["items"] if i["new"]} >= {"whatsapp", "entwuerfe", "befinden"}


def test_layout_is_per_user(admin):
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    admin.put("/api/navigation", json={"pinned": ["chat"]})
    assert other.get("/api/navigation").json()["custom"] is False


def test_nav_prefs_sync_between_devices(core):
    # Gleicht sich wie alle Tabellen zwischen Mac, PC und Pi ab (eigene Spalte auf jedem Gerät gleich)
    info = describe(core.db, "main")["nav_prefs"]
    assert info.kind == "ref" and info.pk_ref == "users"  # reist mit dem Nutzer (gid über die Nutzer-ID)


def test_auth_status_features_unchanged(admin):
    feats = admin.get("/api/auth/status").json()["features"]
    assert set(feats) == {"osint", "push", "whatsapp", "mail", "radar", "finetune", "lokal", "trading", "weihnachten", "aufnahmen"}


def test_chat_tool_adjusts_sidebar(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user)
    run = lambda **args: asyncio.run(TOOLS_BY_NAME["seitenleiste"].handler(ctx, **args))  # noqa: E731
    shown = run()
    assert "Chat" in shown["in_der_spalte"] and "Profil & Gedächtnis" in shown["im_shop"]
    assert run(action="hinzufuegen", bereich="profil", position=1)["in_der_spalte"][0] == "Profil & Gedächtnis"
    out = run(action="entfernen", bereich="ki radar" if "radar" in navigation.layout(core, user)["pinned"] else "skills")
    assert out["ok"] is True
    assert run(action="verschieben", bereich="Wissen", position=2)["in_der_spalte"][1] == "Wissen"
    assert "fehler" in run(action="hinzufuegen", bereich="Raumschiff")
    assert run(action="zuruecksetzen")["in_der_spalte"][0] == "Start"
    # Lokaler Chat lädt das Werkzeug, wenn von der Seitenleiste die Rede ist
    import re
    assert re.search(TRIGGERS["Persönlich"], "nimm whatsapp aus der linken spalte")


def test_find_matches_names_loosely(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    assert navigation.find(core, user, "Schlüssel").id == "schluessel"
    assert navigation.find(core, user, "einstellungen").id == "einstellungen"
    assert navigation.find(core, user, "labor").id == "labor"
    assert navigation.find(core, user, "") is None
