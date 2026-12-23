"""AI Team, Ausbau: Coding-Agent Kai mit eigenem Code-Arbeitsplatz (schreiben, ausführen, Vorschau, ZIP),
Zusammenarbeit (Vera gibt an Kai ab), Notizbuch je Mitarbeiter, Ægis prüft bei jedem Auftrag, wer im Team ihn
übernehmen kann, und Fortschritt über alles per Telegram (/status).

Ægis gibt Aufträge an passende KI-Mitarbeiter ab, und die Mitarbeiter arbeiten zusammen und liefern einen gemeinsamen Bericht.
"""
from __future__ import annotations

import asyncio
import io
import json
import time
import zipfile

import pytest

from aegis import progress
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.team import code, intent, mission
from aegis.team.presets import OLD_VERA_AVATAR, OLD_VERA_INSTRUCTIONS
from aegis.team.service import team

from .conftest import ask
from .test_team import tg  # noqa: F401 – Fixture
from .test_telegram import update


def run(coro):
    return asyncio.run(coro)


BOSS = {"role": "admin"}


def admin_user(core) -> dict:
    return core.db.one("SELECT * FROM users WHERE role = 'admin'")


@pytest.fixture(autouse=True)
def seeded(request):
    """Vera und Kai legt der erste Takt des KI-Teams an."""
    if "admin" in request.fixturenames:
        request.getfixturevalue("admin")
    for name in ("core", "tg"):
        if name in request.fixturenames:
            value = request.getfixturevalue(name)
            team(value[0] if isinstance(value, tuple) else value).seed()


# --- Code-Arbeitsplatz ------------------------------------------------------------------------------------------------
def test_workspace_writes_runs_and_collects_produced_files(admin, core):
    ws = code.workspace_for_task("probe")
    code.write(core, ws, "main.py", "import sys\nname = sys.stdin.read().strip() or 'Welt'\nprint(f'Hallo {name}')\n"
                                    "open('ergebnis.txt', 'w').write('42')\n")
    code.write(core, ws, "daten/info.json", '{"ok": true}')
    assert [f["path"] for f in code.listing(core, ws)] == ["daten/info.json", "main.py"]
    result = run(code.run(core, ws, stdin="Robin", user=BOSS))
    assert result["ok"] and result["datei"] == "main.py" and "Hallo Robin" in result["ausgabe"]
    assert result["neue_dateien"] == ["ergebnis.txt"] and code.read_text(core, ws, "ergebnis.txt") == "42"
    # Fehler kommen zurück, statt den Agenten abstürzen zu lassen
    code.write(core, ws, "kaputt.py", "raise ValueError('absichtlich')\n")
    broken = run(code.run(core, ws, "kaputt.py", user=BOSS))
    assert not broken["ok"] and "absichtlich" in broken["fehler"]
    # Zeitlimit
    code.write(core, ws, "endlos.py", "while True: pass\n")
    slow = run(code.run(core, ws, "endlos.py", timeout=1, user=BOSS))
    assert slow["zeitlimit_ueberschritten"] and not slow["ok"]
    # keine Schlüssel von Ægis in der Umgebung
    code.write(core, ws, "env.py", "import os; print(sorted(k for k in os.environ if 'KEY' in k or 'AEGIS' in k))\n")
    assert run(code.run(core, ws, "env.py", user=BOSS))["ausgabe"].strip() == "[]"
    names = zipfile.ZipFile(io.BytesIO(code.zip_bytes(core, ws))).namelist()
    assert {"main.py", "daten/info.json", "ergebnis.txt"} <= set(names)
    # in der Datenbank verschlüsselt mit ihr – kein Klartext auf der Platte außerhalb
    assert core.db.val("SELECT count(*) FROM team_code WHERE workspace = ?", (ws,)) == len(code.listing(core, ws))


@pytest.mark.parametrize("bad", ["../geheim.txt", "/etc/passwd", "a/../../b.py", ".env", "", "x" * 300])
def test_workspace_rejects_unsafe_paths(core, bad):
    with pytest.raises(code.CodeError):
        code.write(core, "t-probe", bad, "x")


def test_code_execution_can_be_switched_off(admin, core):
    ws = code.workspace_for_task("aus")
    code.write(core, ws, "main.py", "print(1)")
    core.set("team_code_exec", "0")
    with pytest.raises(code.CodeError, match="abgeschaltet"):
        run(code.run(core, ws, user=BOSS))


def test_preview_is_signed_sandboxed_and_files_need_login(admin, core, client):
    ws = code.workspace_for_task("vorschau")
    code.write(core, ws, "index.html", "<h1>Übersicht</h1>")
    url = code.preview_url(core, ws, "index.html")
    response = client.get(url)
    assert response.status_code == 200 and "Übersicht" in response.text
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["content-type"].startswith("text/html")
    forged = url.replace(url.split("/")[-2], "0" * 32)
    assert client.get(forged).status_code == 403
    expired = int(time.time()) - 10
    assert client.get(f"/api/team/code/view/{ws}/{expired}/{code.sign(core, ws, expired)}/index.html").status_code == 403
    # Dateiliste und ZIP nur für den Auftraggeber bzw. Admins
    core.db.x("INSERT INTO team_tasks(id, user_id, agent_id, kind, target, status, created_at) VALUES(?,?,?,?,?,?,?)",
              ("vorschau", admin_user(core)["id"], "kai", "code", "Probe", "fertig", time.time()))
    listed = admin.get(f"/api/team/code/{ws}").json()
    assert listed["files"][0]["path"] == "index.html" and listed["preview_url"]
    assert admin.get(f"/api/team/code/{ws}/datei", params={"path": "index.html"}).text == "<h1>Übersicht</h1>"
    assert admin.get(f"/api/team/code/{ws}/zip").headers["content-type"] == "application/zip"


def test_code_tools_in_chat_conversation(admin, core):
    conv = admin.post("/api/conversations", json={}).json()
    ctx = ToolContext(core=core, user=admin_user(core), conversation_id=conv["id"])

    def call(tool, **kwargs):
        return run(TOOLS_BY_NAME[tool].handler(ctx, **kwargs))

    written = call("code_datei_schreiben", pfad="index.html", inhalt="<p>Hallo</p>")
    assert written["ok"] and "/api/team/code/view/c-" in written["vorschau"]
    call("code_datei_schreiben", pfad="main.py", inhalt="print(sum(range(5)))")
    assert call("code_ausfuehren")["ausgabe"].strip() == "10"
    assert "1  print" in call("code_datei_lesen", pfad="main.py")["inhalt"]
    listed = call("code_dateien")
    assert {f["pfad"] for f in listed["dateien"]} == {"index.html", "main.py"} and "python" in listed["ausfuehrbar_mit"]
    assert call("code_datei_loeschen", pfad="main.py")["ok"]
    assert call("code_datei_schreiben", pfad="../raus.txt", inhalt="x")["ok"] is False


# --- Kai, Vera, Upgrade ----------------------------------------------------------------------------------------------
def test_kai_is_seeded_and_old_vera_is_upgraded(admin, core):
    svc = team(core)
    kai = svc.agent("kai")
    assert kai["name"] == "Kai" and kai["avatar"]["character"] == "coder"
    assert {"code_datei_schreiben", "code_ausfuehren", "team_notiz", "team_kollege"} <= set(kai["tools"])
    assert svc.agent("vera")["avatar"]["character"] == "hacker"
    # ein Vera-Stand von vorher bekommt beim Upgrade das neue Aussehen und die neuen Regeln
    core.db.x("UPDATE team_agents SET avatar = ?, instructions = ?, tools = ? WHERE id = 'vera'",
              (json.dumps(OLD_VERA_AVATAR), OLD_VERA_INSTRUCTIONS, json.dumps(["osint_pruefen"])))
    core.set("team_upgrade", "0")
    svc.upgrade()
    vera = svc.agent("vera")
    assert vera["avatar"]["character"] == "hacker" and "Tiefenrecherche" in vera["instructions"]
    assert {"team_notiz", "team_notizen", "team_kollege"} <= set(vera["tools"])
    # eigene Anpassungen bleiben
    core.db.x("UPDATE team_agents SET instructions = 'Meine eigene Anweisung' WHERE id = 'vera'")
    core.set("team_upgrade", "0")
    svc.upgrade()
    assert svc.agent("vera")["instructions"] == "Meine eigene Anweisung"


def test_notebook_keeps_knowledge_thoughts_and_notes_in_own_database(admin, core):
    svc = team(core)
    vera = svc.agent("vera")
    svc.add_note(vera, "wissen", "Handelsregister Kiel", "Abrufe über handelsregister.de, Az. HRB …", admin_user(core))
    svc.add_note(vera, "wissen", "Handelsregister Kiel", "Neuer Stand: Abruf kostenlos.", admin_user(core))
    svc.add_note(vera, "gedanke", "Spur Nordwind", "Zweite Firma unter derselben Adresse prüfen.", admin_user(core))
    notes = svc.notes(svc.agent("vera"))
    assert sorted(n["kind"] for n in notes) == ["gedanke", "wissen"]  # Wissen gleichen Titels ersetzt
    assert "kostenlos" in next(n for n in notes if n["kind"] == "wissen")["text"]
    kb = core.kb.get(svc.agent("vera")["kb_id"])
    assert kb and "Vera" in kb["name"]
    api = admin.get("/api/team/agents/vera/notes", params={"art": "gedanke"}).json()
    assert [n["title"] for n in api["notes"]] == ["Spur Nordwind"] and api["counts"]["wissen"] == 1
    added = admin.post("/api/team/agents/kai/notes", json={"kind": "mitschrift", "title": "Projekt A", "text": "Fertig."})
    assert added.status_code == 200
    assert admin.get("/api/team/agents/kai/notes", params={"q": "projekt"}).json()["notes"][0]["kind"] == "mitschrift"
    assert admin.post("/api/team/agents/kai/notes", json={"kind": "quatsch", "title": "x", "text": "y"}).status_code == 400


# --- Ægis prüft, wer übernimmt ---------------------------------------------------------------------------------------
def test_aegis_checks_who_can_take_an_order(admin, core):
    svc = team(core)
    assert svc.match_agent("Programmier mir ein Python-Skript, das CSV-Dateien zusammenführt")["agent"]["name"] == "Kai"
    found = svc.match_agent("Finde die Firma Nordwind AG, du hast zwei Stunden")
    assert found["agent"]["name"] == "Vera" and found["mission"].kind == "firma"
    assert svc.match_agent("Kai, schau dir mal mein Projekt an")["score"] == 10
    assert svc.match_agent("Wie wird das Wetter morgen?") is None
    roster = svc.roster_prompt()
    assert "Bevor du einen Auftrag selbst erledigst" in roster and "- Kai (Coding-Agent)" in roster
    from aegis.agent.runner import _delegation

    hint = _delegation(core, "Bau mir eine Webseite mit HTML für mein Café")
    assert "Kai" in hint and "team_auftrag" in hint and "fortschritt" in hint


def test_quick_search_and_hints_are_understood():
    assert intent.wants_quick("Prüf die Firma Nordwind AG, eine kurze Suche reicht")
    assert intent.wants_quick("nur kurz checken bitte") and not intent.wants_quick("Recherchiere gründlich")
    found = intent.parse_mission("Finde Hanna Wendelmoor aus Dörpstedt, kurze Suche reicht")
    assert found.quick and found.target == "Hanna Wendelmoor" and found.hints["ort"] == "Dörpstedt"
    hints = intent.parse_hints("Sie arbeitet in Kiel, steht auf www.hofgut-wendelmoor.de und linkedin.com/in/hw")
    assert hints["ort"] == "Kiel" and hints["websites"] == ["www.hofgut-wendelmoor.de", "linkedin.com/in/hw"]
    assert intent.parse_hints("Nein, keine") == {}


def test_osint_order_with_hints_and_quick_flag(admin, core):
    core.set("osint_enabled", "1")
    ctx = ToolContext(core=core, user=admin_user(core))
    started = run(TOOLS_BY_NAME["team_auftrag"].handler(
        ctx, art="person", ziel="Hanna Wendelmoor", anlass="Pachtvertrag", ort="Dörpstedt",
        websites=["hofgut-wendelmoor.de"], kurz=True))
    assert started["gestartet"] and started["kurz"] and started["mitarbeiter"] == "Vera"
    state = json.loads(core.db.val("SELECT state FROM team_tasks WHERE id = ?", (started["auftrag"],)))
    assert state["quick"] and state["hints"]["websites"] == ["https://hofgut-wendelmoor.de"]
    opts = mission.case_options("person", state["hints"])
    assert opts["city"] == "Dörpstedt" and opts["domain"] == "hofgut-wendelmoor.de"


# --- Zusammenarbeit: Vera gibt an Kai ab -----------------------------------------------------------------------------
def test_handoff_to_coder_returns_files_and_is_recorded(admin, core, monkeypatch):
    from aegis.agent import runner

    prompts = []

    async def fake_run_agent(core_, user, conv_id, prompt, channel="", **_):
        agent_id = core_.db.val("SELECT agent_id FROM conversations WHERE id = ?", (conv_id,))
        assert agent_id == "kai"
        prompts.append(prompt)
        code.write(core_, code.workspace_for_conversation(conv_id), "index.html", "<h1>Nordwind AG</h1>")
        return {"content": "## Kurzfazit\nÜbersicht gebaut.\n\n## Dateien\n- index.html", "meta": {}}

    async def always_ready(agent):
        return True, ""

    monkeypatch.setattr(runner, "run_agent", fake_run_agent)
    svc = team(core)
    monkeypatch.setattr(svc, "ready", always_ready)
    user = admin_user(core)
    parent = svc.create_task(user, "vera", "frei", "", 30, instruction="Nordwind prüfen")
    result = run(mission.delegate(svc, parent["id"], svc.agent("kai"), "Baue eine HTML-Übersicht", kind="code"))
    assert result["status"] == "fertig" and [f["path"] for f in result["files"]] == ["index.html"]
    assert result["akte_id"]  # Kai legt eine eigene Akte ab
    assert "Auftrag von deiner Kollegin/deinem Kollegen Vera" in prompts[0]
    handoffs = svc.task(parent["id"])["handoffs"]
    assert handoffs[0]["agent"] == "Kai" and handoffs[0]["status"] == "fertig" and handoffs[0]["files"] == ["index.html"]
    akte = admin.get(f"/api/team/akten/{result['akte_id']}").json()
    assert akte["code"]["files"][0]["path"] == "index.html" and akte["code"]["preview_url"]
    child = core.db.one("SELECT * FROM team_tasks WHERE id = ?", (result["task_id"],))
    assert json.loads(child["state"])["parent"] == parent["id"]
    # nicht an sich selbst, nicht beliebig tief
    with pytest.raises(Exception, match="selbst"):
        run(mission.delegate(svc, parent["id"], svc.agent("vera"), "x"))


# --- Telegram -------------------------------------------------------------------------------------------------------
def test_telegram_status_reports_everything_running(tg):  # noqa: F811
    core, fake = tg
    svc = team(core)
    user = admin_user(core)
    task = svc.create_task(user, "vera", "firma", "Nordwind AG", 60)
    svc.save_state(task["id"], status="laeuft", phase="standard", started_at=time.time())

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/status"))

    run(scenario())
    text = fake.texts[-1]
    assert text.startswith("Ægis: Was gerade läuft") and "Vera" in text and "Nordwind AG" in text
    groups = progress.collect(core, user, "training")
    assert [g["key"] for g in groups] == ["training"]


def test_progress_registry_is_extensible(admin, core):
    progress.register("probe", "Probe", lambda c, u: [{"titel": "Etwas", "prozent": 50, "stand": "halb"}], ("probe",))
    try:
        text = progress.as_text(progress.collect(core, admin_user(core), "probe"))
        assert "Etwas – ▓▓▓▓▓░░░░░ 50 %" in text and "halb" in text
        assert run(TOOLS_BY_NAME["fortschritt"].handler(ToolContext(core=core, user=admin_user(core)), "probe"))[
            "laufend"][0]["bereich"] == "Probe"
    finally:
        progress.SOURCES.pop("probe")


def test_telegram_quick_search_stays_with_aegis_and_orders_go_to_vera(tg):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Prüf kurz die Firma Nordwind AG, eine kurze Suche reicht"))
        await core.telegram.handle_update(update("Finde die Firma Polarstern Logistik GmbH, du hast zwei Stunden"))

    run(scenario())
    tasks = core.db.q("SELECT * FROM team_tasks")
    assert [t["target"] for t in tasks] == ["Polarstern Logistik GmbH"]
    vera_texts = [t for t in fake.texts if t.startswith("Vera:")]
    assert vera_texts and "erst die standardprüfung" in vera_texts[-1].lower()
    assert not any(ch in "".join(fake.texts) for ch in "🕵👁⏸🗂🤝🚀✅")
