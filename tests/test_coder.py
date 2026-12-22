"""Kai mit kleinen, schwachen lokalen Modellen: keine erfundene Arbeit, Dateien aus der Antwort, Runden bis zum Zeitbudget.

Der Coding-Agent darf nichts behaupten, was nicht im Projektordner liegt, auch nicht mit einem kleinen, schwachen Modell.
„In der Akte möchte ich auch gerne sehen, was Kai gemacht hat. Und zwar das HTML als Voransicht.“
"""
from __future__ import annotations

import json
import time

from aegis.agent import runner
from aegis.agent.runner import create_conversation
from aegis.llm.base import ChatResult, Provider
from aegis.team import code, coder, mission, projects
from aegis.team.service import team

from .test_team_plus import admin_user, run, seeded  # noqa: F401 – Fixture

PAGE = ("<!doctype html>\n<html lang=\"de\"><head><meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>Café Möwe</title>\n"
        "<link rel=\"stylesheet\" href=\"style.css\"></head>\n<body>\n"
        + "\n".join(f"<section><h2>Abschnitt {n}</h2><p>Frischer Kaffee und Kuchen, jeden Tag.</p></section>"
                    for n in range(1, 45))
        + "\n<script src=\"app.js\"></script>\n</body></html>")


# --- Dateien aus der Antwort -----------------------------------------------------------------------------------------
def test_extracts_named_blocks_comment_names_headings_and_text_tool_calls():
    text = (
        "Hier ist die Seite:\n\n```html index.html\n<!doctype html>\n<html><body>Hallo</body></html>\n```\n\n"
        "**style.css**\n```css\nbody { color: red; }\nh1 { margin: 0; }\n```\n\n"
        "```javascript\n// app.js\nconsole.log('los');\nconsole.log('weiter');\n```\n\n"
        "Starte es so:\n```bash\npython -m http.server\n```\n\n"
        '{"name": "code_datei_schreiben", "arguments": {"pfad": "tests/test_rechner.py", "inhalt": "def test_x():\\n'
        '    assert 1 + 1 == 2\\n"}}')
    files = {f["path"]: f for f in coder.extract_files(text)}
    assert set(files) == {"index.html", "style.css", "app.js", "tests/test_rechner.py"}
    assert files["app.js"]["content"].startswith("console.log")  # Namenszeile entfernt
    assert files["tests/test_rechner.py"]["how"] == "werkzeug-text"


def test_unnamed_blocks_get_sensible_names_and_follow_html_links():
    text = ("```html\n" + PAGE + "\n```\n\n```css\nbody { font: 16px system-ui; }\n.x { color: blue; }\n```\n\n"
            "```js\ndocument.title = 'x';\nconsole.log(1);\n```")
    names = {f["path"] for f in coder.extract_files(text)}
    assert names == {"index.html", "style.css", "app.js"}  # app.js, weil index.html sie so einbindet
    unclosed = "Fertig:\n```html\n<!doctype html>\n<html>\n<body>\n<h1>Hi</h1>\n</body>"  # Modell hört einfach auf
    assert [f["path"] for f in coder.extract_files(unclosed)] == ["index.html"]


def test_rescue_writes_files_but_never_replaces_a_full_file_with_an_excerpt(core):
    ws = code.workspace_for_conversation("c1")
    code.write(core, ws, "index.html", PAGE)
    excerpt = "```html index.html\n<!doctype html>\n<html><body>\n<!-- ... Rest wie vorher -->\n</body></html>\n```"
    result = coder.rescue(core, ws, excerpt + "\n\n```css style.css\nbody{margin:0}\nh1{color:red}\n```")
    assert [s["pfad"] for s in result["saved"]] == ["style.css"]
    assert result["skipped"][0]["pfad"] == "index.html" and code.read_text(core, ws, "index.html") == PAGE


def test_review_finds_hard_problems_a_small_model_can_fix(core):
    ws = code.workspace_for_conversation("c2")
    assert coder.review(core, ws) == ["Es gibt noch keine einzige Datei im Projektordner."]
    code.write(core, ws, "index.html", "<html><body><h1>TODO</h1><script src=\"app.js\"></script></body></html>")
    code.write(core, ws, "rechner.py", "def plus(a, b)\n    return a + b\n")
    notes = " | ".join(coder.review(core, ws))
    for expected in ("sehr knapp", "viewport", "kein Design", "<title>", "app.js, aber die Datei fehlt",
                     "Platzhalter", "rechner.py: Syntaxfehler"):
        assert expected in notes, expected
    assert "keine Tests" not in notes  # Tests sind nur im Auto-Modus Pflicht
    assert "keine Tests" in " | ".join(coder.review(core, ws, require_tests=True))


# --- Ein absichtlich schlechtes Modell durch den echten Agentenlauf --------------------------------------------------
class WeakModel(Provider):
    """Wie ein sehr kleines lokales Modell: ruft nie ein Werkzeug auf, behauptet zuerst Arbeit, liefert Code nur als
    Codeblock oder als JSON im Text und schreibt im Bericht Dateien auf, die es gar nicht gibt."""
    id = "ollama"
    configured = True

    def __init__(self, never_writes: bool = False):
        super().__init__()
        self.never_writes = never_writes
        self.calls: list[dict] = []
        self.improve = 0

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **_) -> ChatResult:
        last = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        self.calls.append({"last": last, "tools": [t["name"] for t in tools or []],
                           "system": messages[0]["content"]})
        claim = "Ich habe die Datei index.html erstellt und alles ist fertig."
        if self.never_writes:
            text = claim
        elif "Arbeitsbericht" in last and "Du bist fertig" in last:
            text = ("## Kurzfazit\nIch habe eine riesige App mit Server gebaut.\n\n## Dateien\n- index.html\n- app.js\n"
                    "- server.py\n\n## Getestet\nAlle 40 Tests grün.")
        elif "Selbstkontrolle" in last:
            text = "FERTIG"
        elif "Achtung: Im Projektordner ist nichts angekommen" in last and "Prüfrunde" not in last:
            if self.improve:
                text = "Alles ist bereits perfekt."
            else:
                text = "Hier die Seite:\n```html index.html\n<h1>Café</h1>\n<p>Kaffee</p>\n<p>Kuchen</p>\n```"
        elif "Prüfrunde" in last:
            self.improve += 1
            if self.improve == 1:
                text = "```html\n" + PAGE + "\n```\n\nDie Seite ist jetzt vollständig."
            elif self.improve == 2:
                text = ('{"name": "code_datei_schreiben", "arguments": {"pfad": "style.css", "inhalt": '
                        '"body { font: 16px system-ui; margin: 0; }\\nsection { padding: 12px; }\\n"}}')
            elif self.improve == 3:
                text = ("```js app.js\ndocument.querySelectorAll('h2').forEach((h) => h.addEventListener('click', "
                        "() => h.classList.toggle('offen')));\nconsole.log('bereit');\n```")
            else:
                text = "Alles ist bereits perfekt, ich habe alles verbessert."
        else:
            text = claim
        if on_delta:
            await on_delta(text)
        return ChatResult(text=text)


def _setup(core, monkeypatch, model: WeakModel):
    monkeypatch.setattr(runner, "get_provider", lambda core_, provider_id: model)
    svc = team(core)

    async def always_ready(agent):
        return True, ""

    monkeypatch.setattr(svc, "ready", always_ready)
    return svc


def test_weak_model_task_gets_real_files_rounds_and_an_honest_report(admin, core, monkeypatch):
    model = WeakModel()
    svc = _setup(core, monkeypatch, model)
    user = admin_user(core)
    task = svc.create_task(user, "kai", "code", "", 30, instruction="Baue eine Webseite für das Café Möwe")
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    row = svc.task_row(task["id"])
    assert row["status"] == "fertig", row["error"]
    state = json.loads(row["state"])
    ws = state["workspace"]
    assert {f["path"] for f in code.listing(core, ws)} == {"index.html", "style.css", "app.js"}
    assert code.read_text(core, ws, "index.html").startswith("<!doctype html>")  # Runde 2 hat ausgebaut
    # Kai bekam seine Code-Werkzeuge, obwohl lokal nur „passende“ Werkzeuge mitgehen, und die Regeln für Codeblöcke
    assert "code_datei_schreiben" in model.calls[0]["tools"] and "```html index.html" in model.calls[0]["system"]
    # erst behauptet, dann nachgefordert, dann geliefert
    assert any("Achtung: Im Projektordner ist nichts angekommen" in c["last"] for c in model.calls)
    worked = [r for r in state["rounds"] if coder.changed(r["diff"])]
    assert len(worked) >= 4 and state["rounds"][0]["runde"] == "Bauen"
    akte = svc.akte_out(core.db.one("SELECT * FROM team_akten WHERE id = ?", (row["akte_id"],)), full=True)
    md = akte["markdown"]
    files_part = md.split("## Dateien", 1)[1].split("\n## ", 1)[0]
    assert "server.py" not in files_part and "`index.html` – neu" in files_part  # Dateien aus dem echten Ordner
    assert "## Von Ægis nachgeprüft" in md and "Tests: keine gefunden" in md
    # gerettete Dateien stehen als Arbeitsschritte im Bericht, die Vorschau ist in Akte und Übersicht
    assert any("aus der Antwort gespeichert" in (s.get("result") or "") for s in state["work_log"])
    assert akte["code"]["preview"] == "index.html" and akte["code"]["preview_url"]
    assert svc.list_akten(user)[0]["preview_url"]  # Übersicht: Karte mit Vorschau


def test_model_that_never_writes_fails_honestly(admin, core, monkeypatch):
    model = WeakModel(never_writes=True)
    svc = _setup(core, monkeypatch, model)
    user = admin_user(core)
    task = svc.create_task(user, "kai", "code", "", 30, instruction="Baue ein kleines Spiel in HTML")
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    row = svc.task_row(task["id"])
    assert row["status"] == "fehler" and "keine Datei" in row["error"] and not row["akte_id"]
    nudges = [c for c in model.calls if "Achtung: Im Projektordner ist nichts angekommen" in c["last"]]
    assert len(nudges) >= 2


def test_chat_marks_claimed_but_missing_work(admin, core, monkeypatch):
    model = WeakModel(never_writes=True)
    _setup(core, monkeypatch, model)
    user = admin_user(core)
    conv = create_conversation(core, user["id"], "web", "Kai")
    core.db.x("UPDATE conversations SET agent_id = 'kai' WHERE id = ?", (conv["id"],))
    message = run(runner.run_agent(core, user, conv["id"], "Bau mir eine HTML-Seite für mein Café"))
    assert message["content"].startswith("**Hinweis von Ægis:** In diesem Schritt wurde keine Datei")
    assert sum("Achtung" in c["last"] for c in model.calls) == 2  # zweimal nachgefordert, dann ehrlich


def test_chat_saves_code_blocks_and_shows_the_preview(admin, core, monkeypatch):
    class BlockModel(WeakModel):
        async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **_):
            return ChatResult(text="Gern!\n```html index.html\n" + PAGE + "\n```")

    _setup(core, monkeypatch, BlockModel())
    user = admin_user(core)
    conv = create_conversation(core, user["id"], "web", "Kai")
    core.db.x("UPDATE conversations SET agent_id = 'kai' WHERE id = ?", (conv["id"],))
    message = run(runner.run_agent(core, user, conv["id"], "Bau mir eine HTML-Seite für mein Café"))
    ws = code.workspace_for(core, conv["id"])
    assert code.read_text(core, ws, "index.html").strip() == PAGE
    assert message["meta"]["previews"][0]["path"] == "index.html"
    assert any(s.get("rescued") for s in message["meta"]["steps"])
    assert "Ægis hat aus der Antwort im Projektordner gespeichert: index.html" in message["content"]


def test_project_auto_round_also_runs_in_rounds(admin, core, monkeypatch):
    model = WeakModel()
    svc = _setup(core, monkeypatch, model)
    user = admin_user(core)
    project = projects.create(core, user, "Café-Seite", "Webseite fürs Café")
    task = projects.give_task(core, user, project["id"], "Baue die Startseite", minutes=20)
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    assert svc.task_row(task["id"])["status"] == "fertig"
    assert "index.html" in {f["path"] for f in code.listing(core, f"p-{project['id']}")}


# --- Ohne Zeitbudget: Kai findet ein Ende, „Jetzt abschließen“ und „Abbrechen“ greifen sofort -----------------------
class HangingModel(WeakModel):
    """Liefert beim Bauen eine knappe Seite und hängt dann (oder schon beim Bauen) – wie ein Modell, das kein Ende findet."""

    def __init__(self, hang_in_build: bool = False):
        super().__init__()
        self.hang_in_build = hang_in_build
        self.hanging = None

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **_) -> ChatResult:
        import asyncio

        last = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        self.calls.append({"last": last})
        if self.hang_in_build or "Prüfrunde" in last:
            self.hanging.set()
            await asyncio.sleep(3600)
        return ChatResult(text="```html index.html\n<h1>Café</h1>\n<p>Kaffee</p>\n```")


def _run_and_stop(core, monkeypatch, model: HangingModel, cancel: bool):
    import asyncio

    svc = _setup(core, monkeypatch, model)
    user = admin_user(core)
    task = svc.create_task(user, "kai", "code", "", None, instruction="Baue eine Webseite für das Café Möwe")
    assert task["budget_minutes"] == 0 and task["deadline"] is None  # kein Zeitbudget beim Programmieren
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())

    async def scenario():
        model.hanging = asyncio.Event()
        job = asyncio.create_task(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
        await asyncio.wait_for(model.hanging.wait(), 10)
        svc.stop_task(user, task["id"], cancel=cancel)
        await asyncio.wait_for(job, 10)  # endet sofort, wartet nicht auf das hängende Modell

    run(scenario())
    return svc, svc.task_row(task["id"])


def test_finish_now_stops_the_round_and_delivers_what_is_there(admin, core, monkeypatch):
    svc, row = _run_and_stop(core, monkeypatch, HangingModel(), cancel=False)
    assert row["status"] == "fertig" and row["akte_id"]
    akte = svc.akte_out(core.db.one("SELECT * FROM team_akten WHERE id = ?", (row["akte_id"],)), full=True)
    assert "Auf Wunsch vorzeitig abgeschlossen" in akte["markdown"] and akte["code"]["preview"] == "index.html"
    assert json.loads(row["state"])["early"]


def test_cancel_stops_immediately_without_an_akte(admin, core, monkeypatch):
    svc, row = _run_and_stop(core, monkeypatch, HangingModel(hang_in_build=True), cancel=True)
    assert row["status"] == "abgebrochen" and not row["akte_id"]


def test_kai_finishes_on_his_own_after_the_self_check(admin, core, monkeypatch):
    class GoodModel(WeakModel):
        async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **_):
            last = next(m["content"] for m in reversed(messages) if m["role"] == "user")
            self.calls.append({"last": last})
            if "Selbstkontrolle" in last:
                return ChatResult(text="FERTIG")
            if "Du bist fertig" in last:
                return ChatResult(text="## Kurzfazit\nCafé-Seite gebaut.")
            return ChatResult(text="```html index.html\n" + PAGE + "\n```\n```css style.css\nbody{margin:0}\nh2{color:#0f4c75}\n```"
                              "\n```js app.js\nconsole.log('ok');\nconsole.log('bereit');\n```")

    model = GoodModel()
    svc = _setup(core, monkeypatch, model)
    user = admin_user(core)
    task = svc.create_task(user, "kai", "code", "", None, instruction="Baue eine Webseite für das Café Möwe")
    svc.save_state(task["id"], status="laeuft", phase="arbeit", started_at=time.time())
    run(mission._free(svc, svc.task_row(task["id"])))  # noqa: SLF001
    row = svc.task_row(task["id"])
    assert row["status"] == "fertig"
    kinds = [("Selbst" if "Selbstkontrolle" in c["last"] else "Prüf" if "Prüfrunde" in c["last"] else
              "Bericht" if "Du bist fertig" in c["last"] else "Bauen") for c in model.calls]
    assert kinds == ["Bauen", "Selbst", "Bericht"]  # nichts zu beanstanden: kurz prüfen, fertig – keine Endlosschleife
