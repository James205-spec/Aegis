"""Skill-Editor (2026-12-10): große Anleitungen, Eingaben, Ablauf, Ressourcen, Konnektoren, Rechte, Fassungen, Import/Export."""
from __future__ import annotations

import asyncio
import io
import json
import zipfile

from aegis.agent.skills import active_skills
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

from . import tresor_fixtures as fx
from .conftest import ADMIN, EMPLOYEE, make_user

LONG = "\n".join(f"{n}. Prüfe Position {n} der Preisliste und vergleiche mit dem Angebot." for n in range(1, 2500))


def _skill(admin, **extra):
    body = {"name": "Angebot prüfen", "description": "Eingehende Angebote gegen unsere Preisliste prüfen.",
            "instructions": LONG, "icon": "scale", "enabled": True,
            "extra": {"color": "#22C55E", "category": "Einkauf", "triggers": ["Prüf das Angebot von Polarstern"],
                      "inputs": [{"name": "Lieferant", "label": "Lieferant", "type": "text", "required": True},
                                 {"name": "frist", "label": "Antwortfrist", "type": "datum", "default": "in 7 Tagen"},
                                 {"name": "ton", "label": "Ton", "type": "auswahl", "options": ["freundlich", "streng"]}],
                      "steps": [{"title": "Angebot lesen", "text": "read_document"}, {"title": "Abweichungen markieren"}],
                      "tools": ["search_knowledge", "calculate", "gibt_es_nicht"],
                      "resources": [{"name": "Preisliste 2026", "content": "Palette Kühlware: 41,50 €\n" * 3000},
                                    {"name": "Musterantwort", "content": "Sehr geehrte Damen und Herren …"}],
                      "output": "Tabelle mit Position, Angebot, Liste, Abweichung.", **extra}}
    response = admin.post("/api/skills", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_big_skill_with_inputs_steps_and_resources(admin, core):
    made = _skill(admin)
    assert len(LONG) > 100_000
    extra = made["extra"]
    assert extra["inputs"][0]["name"] == "lieferant" and extra["inputs"][2]["options"] == ["freundlich", "streng"]
    assert extra["tools"] == ["search_knowledge", "calculate"] and extra["color"] == "#22c55e"
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user)
    loaded = asyncio.run(TOOLS_BY_NAME["load_skill"].handler(ctx, slug="angebot-pruefen"))
    assert loaded["anleitung"] == LONG
    assert loaded["eingaben"][0] == {"name": "lieferant", "bedeutung": "Lieferant", "typ": "Text", "pflicht": True}
    assert loaded["ablauf"] == ["1. Angebot lesen: read_document", "2. Abweichungen markieren"]
    assert [r["name"] for r in loaded["ressourcen"]] == ["Preisliste 2026", "Musterantwort"]
    assert "Preisliste" not in json.dumps(loaded.get("anleitung", ""))[:10]  # Ressourcen nicht mitgeladen
    one = asyncio.run(TOOLS_BY_NAME["load_skill"].handler(ctx, slug="/angebot-pruefen", ressource="musterantwort"))
    assert one["inhalt"].startswith("Sehr geehrte")


def test_access_hides_skill_for_employees_and_telegram(admin, core):
    _skill(admin, access={"everyone": False, "telegram": False})
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE role = 'mitarbeiter'")
    boss = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    assert "angebot-pruefen" in {s["slug"] for s in active_skills(core, boss)}
    assert "angebot-pruefen" not in {s["slug"] for s in active_skills(core, boss, "telegram")}
    assert "angebot-pruefen" not in {s["slug"] for s in active_skills(core, employee)}
    denied = asyncio.run(TOOLS_BY_NAME["load_skill"].handler(ToolContext(core=core, user=employee), slug="angebot-pruefen"))
    assert "fehler" in denied


def test_versions_and_restore(admin, core):
    made = _skill(admin)
    for text in ("Fassung zwei", "Fassung drei"):
        body = {**{k: made[k] for k in ("name", "description", "icon", "enabled")}, "instructions": text, "extra": made["extra"]}
        assert admin.put(f"/api/skills/{made['id']}", json=body).status_code == 200
    versions = admin.get(f"/api/skills/{made['id']}/versionen").json()
    assert len(versions) == 2 and versions[-1]["chars"] == len(LONG)
    back = admin.post(f"/api/skills/{made['id']}/versionen/{versions[-1]['id']}").json()
    assert back["instructions"] == LONG and len(back["extra"]["resources"]) == 2


def test_export_import_roundtrip_and_agent_skills_zip(admin, core):
    made = _skill(admin)
    data = admin.get(f"/api/skills/{made['id']}/export").content
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "angebot-pruefen/SKILL.md" in names and "angebot-pruefen/resources/preisliste-2026.md" in names
    back = admin.post("/api/skills/import", files={"file": ("angebot.zip", data, "application/zip")}).json()
    assert back["name"] == "Angebot prüfen" and back["instructions"].strip() == LONG and not back["enabled"]
    assert [r["name"] for r in back["extra"]["resources"]] == ["Preisliste 2026", "Musterantwort"]
    assert back["extra"]["inputs"][0]["name"] == "lieferant" and back["slug"] == "angebot-pruefen-2"
    md = b"---\nname: pdf-tools\ndescription: Work with PDFs.\n---\n\n# PDF Tools\n\nUse pypdf.\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("pdf/SKILL.md", md)
        z.writestr("pdf/reference.md", "# Reference\n\nMore.")
        z.writestr("pdf/scripts/fill.py", "print(1)")
    foreign = admin.post("/api/skills/import", files={"file": ("pdf.zip", buf.getvalue(), "application/zip")}).json()
    assert foreign["name"] == "PDF Tools" and foreign["description"] == "Work with PDFs."
    assert sorted(r["name"] for r in foreign["extra"]["resources"]) == ["Reference", "fill"]


def test_copy_builtin_and_skill_with_connector(admin, core):
    builtin = next(s for s in admin.get("/api/skills").json() if s["slug"] == "email")
    copy = admin.post(f"/api/skills/{builtin['id']}/kopie").json()
    assert copy["builtin"] == 0 and copy["name"] == "E-Mail verfassen (Kopie)"
    core.http_transport = fx.transport()
    admin.post("/api/tresor/entsperren", json={"password": ADMIN["password"]})
    slack = admin.post("/api/tresor/konnektoren", json={"type": "slack", "name": "Slack",
                                                        "values": {"token": "xoxb-test-1234567890"}}).json()
    made = _skill(admin, connectors=[slack["id"], "unbekannt"])
    assert made["extra"]["connectors"] == [slack["id"]]
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    loaded = asyncio.run(TOOLS_BY_NAME["load_skill"].handler(ToolContext(core=core, user=user), slug="angebot-pruefen"))
    assert loaded["konnektoren"][0]["konnektor"] == "Slack" and "xoxb" not in json.dumps(loaded)


def test_skeleton_rules_do_not_hit_skill_cards():
    """Die Platzhalter (.sk) und die Skills-Seite (.sk-*) teilen sich den Namensraum: Platzhalter-Regeln nur mit .sk."""
    import re
    from pathlib import Path

    native = (Path(__file__).parent.parent / "aegis/web/css/native.css").read_text(encoding="utf-8")
    loose = [m for m in re.findall(r"(?m)^([^{}\n]*\.sk-[\w-]+[^{}\n]*)\{", native) if not re.search(r"\.sk\.sk-", m)]
    assert not loose, loose


def test_phone_page_never_pans_sideways():
    """2026-12-10: Auf dem Handy nie Querscrollen."""
    from pathlib import Path

    native = (Path(__file__).parent.parent / "aegis/web/css/native.css").read_text(encoding="utf-8")
    phone = native.split("@media (max-width: 820px)", 1)[1]
    assert "overflow-x: hidden" in phone.split(".main {", 1)[1].split("}", 1)[0]
    skills = (Path(__file__).parent.parent / "aegis/web/css/skills.css").read_text(encoding="utf-8")
    assert "min-width: 0" in skills.split(".sk-filter { flex-wrap: nowrap", 1)[1].split("}", 1)[0]
