"""Projekte des Coding-Agents: virtueller Projektordner (oder freigegebener Ordner), Vorschau im Chat, Localhost in
Ægis, Anheften auf der Startseite, Auto-Modus mit Tests, Fragen per Telegram und ein ausführlicher Arbeitsbericht.

Projekte mit freigegebenem oder virtuellem Ordner, eigenem Testserver, Auto-Modus, Tests und Rückfragen per Telegram.
"""
from __future__ import annotations

import asyncio
import io
import json
import time
import zipfile

import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.team import code, live, mission, projects, questions
from aegis.team.service import team

from .test_team import tg  # noqa: F401 – Fixture
from .test_team_plus import admin_user, run, seeded  # noqa: F401 – Fixture
from .test_telegram import update


def make(core, name="Wetter-App", **kwargs) -> dict:
    return projects.create(core, admin_user(core), name, kwargs.pop("description", "Kleine Wetter-Web-App"), **kwargs)


# --- Anlegen, Ordner, Hochladen ---------------------------------------------------------------------------------------
def test_create_project_lists_pins_and_rejects_duplicates(admin, core):
    created = admin.post("/api/team/projekte", json={"name": "Wetter-App", "description": "Zeigt das Wetter"}).json()
    assert created["agent"]["name"] == "Kai" and created["files"] == 1  # PROJEKT.md
    assert admin.post("/api/team/projekte", json={"name": "wetter-app"}).status_code == 400
    detail = admin.get(f"/api/team/projekte/{created['id']}").json()
    assert "# Wetter-App" in detail["notes"] and detail["file_list"][0]["path"] == "PROJEKT.md"
    assert admin.get("/api/team/projekte", params={"angeheftet": True}).json() == []
    pinned = admin.patch(f"/api/team/projekte/{created['id']}", json={"pinned": True, "goal": "Schön und schnell"}).json()
    assert pinned["pinned"] and pinned["goal"] == "Schön und schnell"
    assert [p["name"] for p in admin.get("/api/team/projekte", params={"angeheftet": True}).json()] == ["Wetter-App"]
    assert admin.delete(f"/api/team/projekte/{created['id']}").json()["ok"]
    assert admin.get(f"/api/team/projekte/{created['id']}").status_code == 404
    assert code.listing(core, code.workspace_for_project(created["id"])) == []


def test_shared_folder_is_read_and_written_back(admin, core, tmp_path):
    folder = tmp_path / "MeineApp"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "app.js").write_text("console.log('hi')")
    (folder / "node_modules" / "x").mkdir(parents=True)
    (folder / "node_modules" / "x" / "index.js").write_text("ignoriert")
    (folder / ".env").write_text("GEHEIM=1")
    project = make(core, "Ordner-App", folder=str(folder))
    ws = code.workspace_for_project(project["id"])
    assert {f["path"] for f in code.listing(core, ws)} == {"src/app.js", "PROJEKT.md"}
    code.write(core, ws, "index.html", "<h1>neu</h1>")
    result = projects.sync_out(core, projects.row(core, project["id"]))
    assert "index.html" in result["dateien"] and (folder / "index.html").read_text() == "<h1>neu</h1>"
    assert (folder / ".env").read_text() == "GEHEIM=1"  # nichts gelöscht, nichts überschrieben, was nicht dazugehört
    (folder / "src" / "app.js").write_text("console.log('von Robin')")
    admin.post(f"/api/team/projekte/{project['id']}/ordner/einlesen")
    assert code.read_text(core, ws, "src/app.js") == "console.log('von Robin')"


@pytest.mark.parametrize("bad", ["/etc", "/", "relativ/pfad", "/gibt/es/nicht"])
def test_shared_folder_rejects_system_and_missing_paths(admin, core, bad):
    with pytest.raises(projects.ProjectError):
        make(core, "Böse", folder=bad)


def test_only_admins_share_folders(core, tmp_path):
    user = {"id": 999, "role": "user", "name": "Nutzer"}
    with pytest.raises(projects.ProjectError, match="Administratoren"):
        projects.check_folder(core, user, str(tmp_path))


def test_upload_folder_and_zip(admin, core):
    project = make(core)
    files = [("files", ("index.html", b"<p>Hallo</p>", "text/html")),
             ("files", ("app.js", b"console.log(1)", "text/javascript")),
             ("files", (".DS_Store", b"x", "application/octet-stream"))]
    paths = {"paths": ["MeinOrdner/index.html", "MeinOrdner/js/app.js", "MeinOrdner/.DS_Store"]}
    result = admin.post(f"/api/team/projekte/{project['id']}/hochladen", files=files, data=paths).json()
    assert result["uebernommen"] == 2 and result["uebersprungen"] == 1
    ws = code.workspace_for_project(project["id"])
    assert {"index.html", "js/app.js"} <= {f["path"] for f in code.listing(core, ws)}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("repo/README.md", "# Repo")
        archive.writestr("repo/node_modules/a.js", "x")
    zipped = admin.post(f"/api/team/projekte/{project['id']}/hochladen",
                        files=[("files", ("repo.zip", buffer.getvalue(), "application/zip"))]).json()
    assert zipped["uebernommen"] == 1 and code.read_text(core, ws, "README.md") == "# Repo"


def test_save_chat_workspace_as_project(admin, core):
    conv = admin.post("/api/conversations", json={}).json()
    ws = code.workspace_for_conversation(conv["id"])
    code.write(core, ws, "index.html", "<h1>Aus dem Chat</h1>")
    project = admin.post("/api/team/projekte/aus-arbeitsplatz",
                         json={"workspace": ws, "name": "Chat-Seite"}).json()
    assert project["preview"] == "index.html" and project["preview_url"]
    assert code.read_text(core, project["workspace"], "index.html") == "<h1>Aus dem Chat</h1>"


# --- Tests im Projekt ---------------------------------------------------------------------------------------------------
def test_project_tests_run_and_are_counted(admin, core):
    project = make(core)
    ws = code.workspace_for_project(project["id"])
    code.write(core, ws, "rechner.py", "def plus(a, b):\n    return a + b\n")
    code.write(core, ws, "tests/__init__.py", "")
    code.write(core, ws, "tests/test_rechner.py", "import unittest\nfrom rechner import plus\n\n"
                                                  "class T(unittest.TestCase):\n"
                                                  "    def test_plus(self):\n        self.assertEqual(plus(2, 3), 5)\n"
                                                  "    def test_falsch(self):\n        self.assertEqual(plus(2, 2), 5)\n")
    result = admin.post(f"/api/team/projekte/{project['id']}/tests").json()
    assert result["bestanden"] == 1 and result["fehlgeschlagen"] == 1 and not result["ok"]
    assert admin.get(f"/api/team/projekte/{project['id']}").json()["last_tests"]["fehlgeschlagen"] == 1


# --- Localhost ---------------------------------------------------------------------------------------------------------
def test_static_localhost_is_signed_sandboxed_and_rewritten(admin, core, client):
    project = make(core)
    ws = code.workspace_for_project(project["id"])
    code.write(core, ws, "index.html", '<html><head></head><body><img src="/bild.svg"><a href="/seite/">x</a></body>')
    code.write(core, ws, "seite/index.html", "<p>Unterseite</p>")
    status = admin.get(f"/api/team/projekte/{project['id']}/live").json()
    assert status["mode"] == "static" and status["allowed"]
    page = client.get(status["url"])  # ohne Anmeldung – die signierte Adresse ist der Zugang
    assert page.status_code == 200 and "sandbox" in page.headers["content-security-policy"]
    assert f'src="{status["url"]}bild.svg"' in page.text and "window.fetch" in page.text
    assert "Unterseite" in client.get(status["url"] + "seite/").text
    forged = status["url"].replace(status["url"].split("/")[-2], "0" * 32)
    assert client.get(forged).status_code == 403
    expired = int(time.time()) - 5
    assert client.get(f"/api/team/live/{project['id']}/{expired}/{live.sign(core, project['id'], expired)}/").status_code == 403


def test_localhost_runs_a_real_server_and_proxies_it(admin, core):
    project = make(core, "Server-App")
    ws = code.workspace_for_project(project["id"])
    code.write(core, ws, "server.py", (
        "import json, os\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        if self.path.startswith('/api'):\n"
        "            body, kind = json.dumps({'ok': True, 'pfad': self.path}).encode(), 'application/json'\n"
        "        else:\n"
        "            body, kind = b'<html><head></head><body><script src=\"/app.js\"></script>Live!</body></html>', 'text/html'\n"
        "        self.send_response(200); self.send_header('Content-Type', kind); self.end_headers(); self.wfile.write(body)\n"
        "    def do_POST(self):\n"
        "        n = int(self.headers.get('Content-Length', 0)); data = self.rfile.read(n)\n"
        "        self.send_response(201); self.send_header('Content-Type', 'application/json'); self.end_headers()\n"
        "        self.wfile.write(data)\n"
        "    def log_message(self, *a):\n        pass\n\n"
        "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n"))
    assert live.detect(core, projects.row(core, project["id"]))["command"] == "python server.py"
    started = admin.post(f"/api/team/projekte/{project['id']}/live/start").json()
    try:
        assert started["running"], started
        url = started["url"]
        page = admin.get(url)
        assert "Live!" in page.text and f'src="{url}app.js"' in page.text
        api = admin.get(url + "api/wetter?ort=Berlin").json()
        assert api == {"ok": True, "pfad": "/api/wetter?ort=Berlin"}
        posted = admin.post(url + "api/eintrag", content=b'{"a":1}', headers={"Origin": "null",
                                                                            "Content-Type": "application/json"})
        assert posted.status_code == 201 and posted.json() == {"a": 1}
        assert posted.headers["access-control-allow-origin"] == "*"
        assert admin.options(url + "api/eintrag", headers={"Access-Control-Request-Headers": "content-type"}
                             ).status_code == 204
    finally:
        stopped = admin.post(f"/api/team/projekte/{project['id']}/live/stop").json()
    assert not stopped["running"] and live.running(project["id"]) is None


def test_localhost_can_be_switched_off(admin, core):
    project = make(core)
    code.write(core, code.workspace_for_project(project["id"]), "server.py", "import http.server")
    core.set("team_live_servers", "0")
    assert admin.post(f"/api/team/projekte/{project['id']}/live/start").status_code == 400


# --- Aufgaben, Auto-Modus ----------------------------------------------------------------------------------------------
def test_project_task_links_conversation_and_workspace(admin, core, monkeypatch):
    from aegis.agent import runner

    project = make(core)
    seen = {}

    async def fake_run_agent(core_, user, conv_id, prompt, channel="", **_):
        seen.setdefault("prompt", prompt)  # erste Runde: Bauen
        ws = code.workspace_for(core_, conv_id)
        seen["ws"] = ws
        code.write(core_, ws, "index.html", "<h1>Wetter</h1>")
        return {"content": "## Kurzfazit\nStartseite gebaut.\n\n## Dateien\n- index.html", "meta": {}}

    async def always_ready(agent):
        return True, ""

    monkeypatch.setattr(runner, "run_agent", fake_run_agent)
    svc = team(core)
    monkeypatch.setattr(svc, "ready", always_ready)
    task = admin.post(f"/api/team/projekte/{project['id']}/aufgabe", json={"instruction": "Baue eine Startseite"}).json()
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    assert seen["ws"] == f"p-{project['id']}" and "Neue Aufgabe im Projekt „Wetter-App“" in seen["prompt"]
    assert "PROJEKT.md" in seen["prompt"] and "team_frage" in seen["prompt"]
    detail = admin.get(f"/api/team/projekte/{project['id']}").json()
    assert detail["history"][0]["ok"] and detail["history"][0]["title"] == "Baue eine Startseite"
    assert detail["preview"] == "index.html" and detail["tasks"][0]["status"] == "fertig"
    akte = admin.get(f"/api/team/akten/{detail['history'][0]['akte_id']}").json()
    assert "## Auftrag" in akte["markdown"] and "Baue eine Startseite" in akte["markdown"]
    assert akte["data"]["work"]["requester"]["kind"] == "user"
    assert akte["data"]["work"]["project"]["name"] == "Wetter-App"


def test_auto_mode_starts_rounds_and_pauses_after_failures(admin, core, monkeypatch):
    project = make(core)
    svc = team(core)
    admin.patch(f"/api/team/projekte/{project['id']}", json={"auto": True, "goal": "Beste Wetter-App"})
    run(projects.auto_tick(svc))
    first = projects.active_task(core, project["id"])
    state = json.loads(first["state"])
    assert state["auto"] and first["budget_minutes"] == 0 and "Auto-Modus" in first["instruction"]  # ohne Zeitbudget
    assert "Beste Wetter-App" in first["instruction"]
    run(projects.auto_tick(svc))  # eine Runde zur Zeit
    assert len(projects.tasks_of(core, project["id"])) == 1
    pushed = []
    monkeypatch.setattr(core.telegram, "push", lambda uid, text: pushed.append(text))
    for round_no in range(3):
        row = projects.active_task(core, project["id"])
        svc.save_state(row["id"], status="fehler", error="Kaputt", finished_at=time.time())
        projects.record_result(core, svc.task_row(row["id"]), None)
        projects.save_state(core, project["id"], last_round_at=0)  # Pause überspringen
        run(projects.auto_tick(svc))
    info = admin.get(f"/api/team/projekte/{project['id']}").json()
    assert not info["auto"] and "pausiert" in info["paused"] and info["rounds"] == 3
    assert pushed and "Auto-Modus pausiert" in pushed[0] and "Kai:" in pushed[0]
    assert len(info["history"]) == 3 and not info["history"][0]["ok"]
    # wieder einschalten setzt die Fehlschläge zurück
    again = admin.patch(f"/api/team/projekte/{project['id']}", json={"auto": True}).json()
    assert again["auto"] and not again["paused"]


# --- Fragen per Telegram ------------------------------------------------------------------------------------------------
def test_question_via_telegram_reply_flows_into_next_round(tg):  # noqa: F811
    core, fake = tg
    user = admin_user(core)
    project = projects.create(core, user, "Wetter-App", "Wetter")
    kai = team(core).agent("kai")

    async def scenario():
        await core.telegram.start(poll=False)
        asked = await questions.ask(core, user["id"], kai, "Soll die App Celsius oder Fahrenheit zeigen?",
                                    project_id=project["id"])
        assert asked["via_telegram"]
        text = fake.texts[-1]
        assert text.startswith("**Kai (Projekt „Wetter-App“) fragt:**") or "Kai (Projekt „Wetter-App“) fragt" in text
        message_id = core.db.val("SELECT telegram_message_id FROM team_questions WHERE id = ?", (asked["id"],))
        await core.telegram.handle_update(update("Celsius bitte", reply_to_message={"message_id": message_id}))
        return asked

    asked = run(scenario())
    assert "Kai" in fake.texts[-1] and "Danke" in fake.texts[-1]
    row = core.db.one("SELECT * FROM team_questions WHERE id = ?", (asked["id"],))
    assert row["answer"] == "Celsius bitte"
    prompt = projects.task_prompt(core, projects.row(core, project["id"]), "", auto=True)
    assert "Celsius bitte" in prompt and "Fahrenheit" in prompt
    questions.mark_used(core, project["id"])
    assert "Celsius bitte" not in projects.task_prompt(core, projects.row(core, project["id"]), "", auto=True)


def test_questions_answered_in_aegis_and_limited(admin, core):
    kai = team(core).agent("kai")
    user = admin_user(core)
    first = run(questions.ask(core, user["id"], kai, "Welche Farbe soll der Kopf haben?"))
    assert not first["via_telegram"]
    assert [q["id"] for q in admin.get("/api/team/fragen").json()] == [first["id"]]
    answered = admin.post(f"/api/team/fragen/{first['id']}/antwort", json={"text": "Blau"}).json()
    assert answered["answer"] == "Blau" and admin.get("/api/team/fragen").json() == []
    for i in range(5):
        run(questions.ask(core, user["id"], kai, f"Offene Frage Nummer {i}?"))
    with pytest.raises(Exception, match="fünf Fragen"):
        run(questions.ask(core, user["id"], kai, "Noch eine Frage?"))


# --- Werkzeuge im Chat --------------------------------------------------------------------------------------------------
def test_chat_tools_projects_preview_and_question(admin, core):
    conv = admin.post("/api/conversations", json={}).json()
    core.db.x("UPDATE conversations SET agent_id = 'kai' WHERE id = ?", (conv["id"],))
    ctx = ToolContext(core=core, user=admin_user(core), conversation_id=conv["id"])

    def call(tool, **kwargs):
        return run(TOOLS_BY_NAME[tool].handler(ctx, **kwargs))

    written = call("code_datei_schreiben", pfad="index.html", inhalt="<h1>Hallo</h1>")
    assert written["ok"] and ctx.previews[0]["path"] == "index.html" and ctx.previews[0]["project"] is None
    created = call("projekte", aktion="anlegen", name="Notiz-App", beschreibung="Notizen im Browser")
    assert created["ok"]
    assert call("projekt_arbeiten", name="Notiz")["projekt"] == "Notiz-App"
    call("code_datei_schreiben", pfad="index.html", inhalt="<h1>Notizen</h1>")
    project = projects.find(core, admin_user(core), "Notiz-App")
    assert code.read_text(core, code.workspace_for_project(project["id"]), "index.html") == "<h1>Notizen</h1>"
    assert ctx.previews[-1]["project"]["name"] == "Notiz-App"
    server = call("projekt_server", aktion="status", name="Notiz-App")
    assert server["art"] == "static" and "/api/team/live/" in server["adresse"]
    asked = call("team_frage", frage="Sollen Notizen Farben bekommen?")
    assert asked["ok"] and questions.open_for(core, project_id=project["id"])[0]["agent"] == "Kai"
    pinned = call("projekte", aktion="anheften", name="Notiz-App", anheften=True)
    assert pinned["angeheftet"]
    listed = call("projekte", aktion="liste")
    assert listed["projekte"][0]["name"] == "Notiz-App"


# --- Arbeitsbericht ----------------------------------------------------------------------------------------------------
def test_work_report_lists_steps_colleagues_and_results(admin, core, monkeypatch):
    from aegis.agent import runner

    async def fake_run_agent(core_, user, conv_id, prompt, channel="", **_):
        agent_id = core_.db.val("SELECT agent_id FROM conversations WHERE id = ?", (conv_id,))
        steps = [{"kind": "tool", "name": "code_datei_schreiben", "label": "Code: Datei schreiben",
                  "args": {"pfad": "index.html", "inhalt": "x" * 3000}, "ok": True, "ms": 120},
                 {"kind": "note", "text": "Erst die Struktur, dann das Aussehen."},
                 {"kind": "tool", "name": "code_tests", "label": "Code: Tests", "args": {}, "ok": False, "ms": 2400}]
        core_.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                   (conv_id, "assistant", "…", json.dumps({"steps": steps}), time.time()))
        if agent_id == "kai":
            code.write(core_, code.workspace_for_conversation(conv_id), "index.html", "<h1>Übersicht</h1>")
            return {"content": "## Kurzfazit\nÜbersicht gebaut.\n\n## Was ich gemacht habe\n- Tabelle", "meta": {}}
        return {"content": "## Kurzfazit\nGeprüft.", "meta": {}}

    async def always_ready(agent):
        return True, ""

    monkeypatch.setattr(runner, "run_agent", fake_run_agent)
    svc = team(core)
    monkeypatch.setattr(svc, "ready", always_ready)
    user = admin_user(core)
    parent = svc.create_task(user, "vera", "frei", "Nordwind", 30, instruction="Nordwind prüfen")
    svc.save_state(parent["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission.delegate(svc, parent["id"], svc.agent("kai"), "Baue eine HTML-Übersicht der Funde\n\nDaten:\n{}",
                         kind="code", what="HTML-Übersicht bauen"))
    run(mission._free(svc, svc.task_row(parent["id"])))  # noqa: SLF001
    row = svc.task_row(parent["id"])
    akte = admin.get(f"/api/team/akten/{row['akte_id']}").json()
    md = akte["markdown"]
    assert "## Zusammenarbeit" in md and "### Kai" in md and "**Auftrag von Vera:** Baue eine HTML-Übersicht" in md
    assert "**Ergebnis von Kai:**" in md and "Übersicht gebaut." in md and "Daten:" not in md
    assert "## Arbeitsschritte" in md and "✓ **Code: Datei schreiben** – index.html (3 KB)" in md and "✗" in md
    work = akte["data"]["work"]
    assert work["colleagues"][0]["agent"] == "Kai" and work["colleagues"][0]["answer"].startswith("## Kurzfazit") \
        or "Übersicht gebaut" in work["colleagues"][0]["answer"]
    assert work["tool_counts"]["Code: Datei schreiben"] == 1
    kai_akte = core.db.one("SELECT data FROM team_akten WHERE agent_id = 'kai'")
    assert json.loads(kai_akte["data"])["work"]["requester"]["name"] == "Vera"


def test_result_returns_to_chat_with_preview(admin, core, monkeypatch):
    from aegis.agent import runner

    async def fake_run_agent(core_, user, conv_id, prompt, channel="", **_):
        code.write(core_, code.workspace_for(core_, conv_id), "index.html", "<h1>Fertig</h1>")
        return {"content": "## Kurzfazit\nSeite gebaut.", "meta": {}}

    monkeypatch.setattr(runner, "run_agent", fake_run_agent)
    svc = team(core)
    user = admin_user(core)
    conv = admin.post("/api/conversations", json={}).json()
    task = svc.create_task(user, "kai", "code", "Landingpage", 30, instruction="Baue eine Landingpage")
    svc.update_state(task["id"], origin_conversation=conv["id"], request="Baue eine Landingpage", requested_by="Ada")
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    messages = admin.get(f"/api/conversations/{conv['id']}").json()["messages"]
    last = messages[-1]
    assert last["content"].startswith("**Kai:** Fertig") and last["meta"]["previews"][0]["path"] == "index.html"
    assert last["meta"]["akte"]["id"]


# --- Profilbilder für PDF ------------------------------------------------------------------------------------------------
PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_avatar_png_is_stored_for_reports(admin, core):
    assert admin.get("/api/team/bilder").json() == {}
    assert admin.put("/api/team/agents/kai/bild", json={"png": "data:image/png;base64," + PNG, "hash": "abc"}).json()["ok"]
    assert admin.get("/api/team/bilder").json() == {"kai": "abc"}
    assert admin.get("/api/team/agents/kai/bild").content.startswith(b"\x89PNG")
    assert admin.put("/api/team/agents/kai/bild", json={"png": "bm9wZQ==", "hash": "x"}).status_code == 400
    assert admin.put("/api/team/agents/niemand/bild", json={"png": PNG, "hash": "x"}).status_code == 404


def test_tick_runs_projects_without_crashing(admin, core):
    make(core)
    asyncio.run(live.reap())


def test_work_report_pdf_has_team_chapters_and_avatars(admin, core, monkeypatch):
    """Das PDF zeigt Team-Grafik mit Profilbildern, Arbeitsschritte, Tests und Dateien."""
    from pypdf import PdfReader

    from aegis.agent import runner

    admin.put("/api/team/agents/kai/bild", json={"png": PNG, "hash": "k"})

    async def fake_run_agent(core_, user, conv_id, prompt, channel="", **_):
        steps = [{"kind": "tool", "name": "code_datei_schreiben", "label": "Code: Datei schreiben",
                  "args": {"pfad": "index.html", "inhalt": "<h1>x</h1>"}, "ok": True, "ms": 50}]
        core_.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                   (conv_id, "assistant", "…", json.dumps({"steps": steps}), time.time()))
        code.write(core_, code.workspace_for(core_, conv_id), "index.html", "<h1>x</h1>")
        return {"content": "## Kurzfazit\nGebaut.\n\n## Was ich gemacht habe\n- `index.html` angelegt\n\n```html\n<h1>x</h1>\n```",
                "meta": {}}

    monkeypatch.setattr(runner, "run_agent", fake_run_agent)
    svc = team(core)
    task = svc.create_task(admin_user(core), "kai", "code", "Startseite", 30, instruction="Baue eine Startseite")
    svc.update_state(task["id"], tests={"ok": True, "bestanden": 3, "fehlgeschlagen": 0, "laeufe": []})
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    avatars, agents = mission.pdf_people(core, {"data": {"work": {"colleagues": []}}}, svc.agent("kai"))
    assert avatars["kai"].startswith(b"\x89PNG") and agents["kai"]["name"] == "Kai"
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    akte_id = svc.task_row(task["id"])["akte_id"]
    pdf = admin.get(f"/api/team/akten/{akte_id}/pdf").content
    reader = PdfReader(io.BytesIO(pdf))
    text = "\n".join(page.extract_text() for page in reader.pages)
    for part in ("Team und Auftrag", "Arbeitsschritte", "Dateien", "Tests grün", "beauftragt", "Ergebnis"):
        assert part in text, part
    assert "index.html" in text and "`" not in text
    assert any("/Image" in str(page.get("/Resources", {}).get("/XObject", {})) or page.images for page in reader.pages)


def test_status_reports_projects_in_auto_mode(admin, core):
    """Telegram /status und das Chat-Werkzeug fortschritt kennen auch die Projekte."""
    from aegis import progress

    project = make(core)
    admin.patch(f"/api/team/projekte/{project['id']}", json={"auto": True})
    run(questions.ask(core, admin_user(core)["id"], team(core).agent("kai"), "Welche Farbe?", project_id=project["id"]))
    groups = progress.collect(core, admin_user(core), "projekt")
    item = next(g for g in groups if g["key"] == "projekte")["items"][0]
    assert item["titel"] == "Projekt Wetter-App" and "Auto-Modus" in item["stand"] and "1 offene Frage" in item["stand"]
    assert "Projekt Wetter-App" in progress.as_text(groups)
