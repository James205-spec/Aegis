"""Büro-Tools und Skills des Agenten."""
from __future__ import annotations

import asyncio
import datetime as dt
import io

import httpx
import pytest

from aegis.agent import tools
from aegis.agent.tools import ToolContext, safe_eval

from .conftest import EMPLOYEE, MANAGER, make_kb, make_user


@pytest.fixture
def ctx(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    return ToolContext(core=core, user=user)


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("expression, expected", [
    ("2 + 3 * 4", 14), ("(1250 * 1.19) - 3 * 49.90", 1337.8), ("2^10", 1024), ("round(10 / 3, 2)", 3.33),
    ("1.234,50 + 0,50", 1235), ("200 * 19%", 38), ("sqrt(144) + max(1, 2)", 14),
])
def test_calculator(expression, expected):
    assert safe_eval(expression) == pytest.approx(expected)


@pytest.mark.parametrize("expression", [
    "__import__('os').system('id')", "open('/etc/passwd')", "().__class__", "x + 1", "9 ** 9 ** 9", "lambda: 1",
])
def test_calculator_rejects_code(expression):
    with pytest.raises((ValueError, SyntaxError)):
        safe_eval(expression)


def test_calculate_tool_reports_errors(ctx):
    assert run(tools.calculate(ctx, "19 * 3")) == {"ausdruck": "19 * 3", "ergebnis": 57}
    assert "fehler" in run(tools.calculate(ctx, "1 / 0"))
    assert "fehler" in run(tools.calculate(ctx, "import os"))


def test_date_calculate(ctx):
    out = run(tools.date_calculate(ctx, start="2026-11-10", add_workdays=10))
    assert out["start_wochentag"] == "Dienstag" and out["ergebnis"] == "2026-11-24"
    out = run(tools.date_calculate(ctx, start="2026-11-10", end="2026-11-17"))
    assert out["tage"] == 7 and out["arbeitstage"] == 5
    out = run(tools.date_calculate(ctx, start="24.12.2026", add_days=8))
    assert out["ergebnis"] == "2027-01-01" and out["ergebnis_wochentag"] == "Freitag"
    assert "fehler" in run(tools.date_calculate(ctx, start="irgendwann"))


def test_todo_tools_resolve_colleagues_by_name(admin, ctx):
    make_user(admin, EMPLOYEE)
    make_user(admin, MANAGER, "manager")
    created = run(tools.create_todo(ctx, "Vertrag prüfen", assignee="Max", due_date="15.12.2026", priority="hoch"))
    assert created["zugewiesen_an"] == "Max Mitarbeiter" and created["faellig"] == "2026-12-15"
    assert "fehler" in run(tools.create_todo(ctx, "x", assignee="Unbekannte Person"))
    listed = run(tools.list_todos(ctx, scope="alle"))
    assert [t["titel"] for t in listed["todos"]] == ["Vertrag prüfen"]
    updated = run(tools.update_todo(ctx, created["id"], status="erledigt", comment="Passt so"))
    assert updated["status"] == "erledigt"
    assert run(tools.list_todos(ctx, scope="alle"))["todos"] == []  # erledigte nur mit status-Filter
    names = [c["name"] for c in run(tools.list_colleagues(ctx))["kollegen"]]
    assert names == ["Ada Admin", "Lea Leitung", "Max Mitarbeiter"]


def test_notes_are_private_memory(admin, core, ctx):
    make_user(admin, EMPLOYEE)
    run(tools.save_note(ctx, "Lieblingslieferant", "Holz Meier in Bremen"))
    assert run(tools.search_notes(ctx, "meier"))["notizen"][0]["titel"] == "Lieblingslieferant"
    other = ToolContext(core=core, user=core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],)))
    assert run(tools.search_notes(other, ""))["notizen"] == []


def test_reminder_is_stored_and_past_is_rejected(ctx, core):
    future = (dt.datetime.now() + dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    out = run(tools.create_reminder(ctx, "Steuerberater anrufen", future))
    assert out["zeitpunkt"] == future
    assert core.db.val("SELECT count(*) FROM reminders WHERE sent = 0") == 1
    assert "fehler" in run(tools.create_reminder(ctx, "x", "2001-01-01 10:00"))
    assert "fehler" in run(tools.create_reminder(ctx, "x", "bald"))


def test_create_file_word_and_excel(admin, ctx):
    from docx import Document
    from openpyxl import load_workbook

    out = run(tools.create_file(ctx, "Protokoll", "# Protokoll\n\n- Punkt **eins**\n- Punkt zwei\n\nFazit.", "docx"))
    assert out["datei"] == "Protokoll.docx" and ctx.files[0]["url"].startswith("/api/files/")
    response = admin.get(ctx.files[0]["url"])
    assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    doc = Document(io.BytesIO(response.content))
    assert [p.text for p in doc.paragraphs] == ["Protokoll", "Punkt eins", "Punkt zwei", "Fazit."]

    run(tools.create_file(ctx, "Preise.xlsx", "| Artikel | Preis |\n|---|---|\n| Stuhl | 349,50 |", "xlsx"))
    sheet = load_workbook(io.BytesIO(admin.get(ctx.files[1]["url"]).content)).active
    assert [[c.value for c in row] for row in sheet.iter_rows()] == [["Artikel", "Preis"], ["Stuhl", 349.5]]
    assert "fehler" in run(tools.create_file(ctx, "x", "y", "exe"))


def test_generated_files_are_private(admin, ctx):
    from .conftest import login_as

    make_user(admin, EMPLOYEE)
    run(tools.create_file(ctx, "Geheim", "Inhalt", "txt"))
    assert login_as(admin.app, EMPLOYEE).get(ctx.files[0]["url"]).status_code == 404


@pytest.mark.parametrize("url", ["http://localhost:8000/api/settings", "http://127.0.0.1/", "http://10.0.0.5/intern",
                                 "http://169.254.169.254/latest/meta-data", "http://[::1]/", "file:///etc/passwd"])
def test_fetch_webpage_blocks_internal_addresses(ctx, url):
    out = run(tools.fetch_webpage(ctx, url))
    assert "fehler" in out


def test_fetch_webpage_extracts_text_and_checks_redirect_targets(ctx, core, monkeypatch):
    monkeypatch.setattr(tools, "is_public_host", lambda host: host == "beispiel.de")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/weiter":
            return httpx.Response(302, headers={"location": "http://intern.local/geheim"})
        return httpx.Response(200, headers={"content-type": "text/html"}, content=(
            "<html><head><title>Öffnungszeiten</title><style>p{}</style></head>"
            "<body><h1>Service</h1><p>Montag bis Freitag 8–17 Uhr</p></body></html>").encode())

    core.http_transport = httpx.MockTransport(handler)
    out = run(tools.fetch_webpage(ctx, "beispiel.de/zeiten"))
    assert out["titel"] == "Öffnungszeiten" and "Montag bis Freitag 8–17 Uhr" in out["text"]
    assert "fehler" in run(tools.fetch_webpage(ctx, "https://beispiel.de/weiter"))  # Weiterleitung ins interne Netz


def test_knowledge_tools_number_sources_consistently(admin, ctx):
    make_kb(admin)
    first = run(tools.search_knowledge(ctx, "Urlaub Tage"))
    second = run(tools.search_knowledge(ctx, "Urlaubsanträge Teamleitung"))
    assert first["treffer"][0]["quelle"] == 1 and first["treffer"][0]["stelle"] == "Seite 2"
    numbers = [s["n"] for s in ctx.sources]
    assert numbers == list(range(1, len(numbers) + 1))  # fortlaufend, ohne Doppelte
    assert {h["quelle"] for h in second["treffer"]} <= set(numbers)

    listing = run(tools.list_knowledge_bases(ctx))
    assert listing["wissensdatenbanken"][0]["dokumente"][0] == {"name": "Mitarbeiterhandbuch.pdf", "seiten": 3}
    read = run(tools.read_document(ctx, "mitarbeiterhandbuch", page_from=3, page_to=3))
    assert read["inhalt"][0]["stelle"] == "Seite 3" and "Verpflegungspauschale" in read["inhalt"][0]["text"]
    assert ctx.sources[read["inhalt"][0]["quelle"] - 1]["url"].endswith("?seite=3")
    assert "fehler" in run(tools.read_document(ctx, "gibt-es-nicht.pdf"))


def test_skills_can_be_loaded_and_managed(admin, ctx):
    skills = admin.get("/api/skills").json()
    assert {"protokoll", "email", "recherche", "wochenplan"} <= {s["slug"] for s in skills}
    assert "Ergebnisprotokoll" in run(tools.load_skill(ctx, "protokoll"))["anleitung"]

    created = admin.post("/api/skills", json={"name": "Reklamation bearbeiten", "description": "Kundenreklamationen",
                                              "instructions": "Immer zuerst die Bestellnummer erfragen."}).json()
    assert created["slug"] == "reklamation-bearbeiten" and created["builtin"] == 0
    assert "Bestellnummer" in run(tools.load_skill(ctx, "reklamation-bearbeiten"))["anleitung"]
    admin.put(f"/api/skills/{created['id']}", json={**created, "enabled": False})
    assert "fehler" in run(tools.load_skill(ctx, "reklamation-bearbeiten"))
    assert admin.delete(f"/api/skills/{created['id']}").status_code == 200
    builtin = next(s for s in skills if s["slug"] == "protokoll")
    assert admin.delete(f"/api/skills/{builtin['id']}").status_code == 409


def test_email_tool_validates_recipient(ctx):
    assert "fehler" in run(tools.send_email(ctx, "kein-empfaenger", "Betreff", "Text"))
