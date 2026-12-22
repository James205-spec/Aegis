"""KI-Aufträge laufen weiter, wenn man den Chat oder das Fenster verlässt.

- Eine Chat-Antwort läuft auf dem Server zu Ende, auch wenn der Browser die Verbindung trennt. Wer zurückkommt,
  sieht „läuft noch“ und schließt sich über ``/live`` wieder an: erst alles Bisherige, dann live der Rest.
- Die Windows-App beendet sich beim Schließen des Fensters erst, wenn nichts mehr arbeitet.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from aegis import windows_app
from aegis.agent import live, runner
from aegis.app import create_app
from aegis.db import now
from aegis.llm.base import ChatResult, Provider
from aegis.selfupdate import background_work

from .conftest import ADMIN
from .test_rechner import free_port


# --- Laufende Antwort im Arbeitsspeicher ----------------------------------------------------------------------------
def test_live_run_replays_history_then_follows():
    async def scenario():
        run = live.LiveRun("c1", 1)
        run.publish({"type": "start", "model": "m"})
        run.publish({"type": "delta", "text": "Die "})
        run.publish({"type": "delta", "text": "Antwort "})
        late = run.watch()  # kommt erst jetzt dazu (z. B. nach einem Wechsel in einen anderen Bereich)
        run.publish({"type": "delta", "text": "geht weiter"})
        run.publish({"type": "done", "message": {"id": 7}})
        run.finish()
        seen = []
        while (event := await late.get()) is not None:
            seen.append(event)
        # Bisheriger Text in einem Stück, danach live der Rest
        assert seen == [{"type": "start", "model": "m"}, {"type": "delta", "text": "Die Antwort "},
                        {"type": "delta", "text": "geht weiter"}, {"type": "done", "message": {"id": 7}}]
        after = run.watch()  # schon fertig: Verlauf und sofort das Ende
        assert (await after.get())["type"] == "start"
        assert not run.watchers

    asyncio.run(scenario())


def test_live_registry_only_removes_its_own_run():
    registry: dict = {}
    first = live.start(registry, "c1", 1)
    second = live.start(registry, "c1", 1)  # neue Frage im selben Chat
    live.end(registry, first)
    assert registry["c1"] is second and first.finished
    live.end(registry, second)
    assert registry == {}


# --- Echter Server: Verbindung trennen, wiederkommen, weiterlesen ----------------------------------------------------
class GatedProvider(Provider):
    """Schreibt den Anfang, wartet dann auf das Tor – wie ein Modell, das noch lange braucht."""
    id = "demo"
    configured = True

    def __init__(self, started: threading.Event, gate: threading.Event):
        super().__init__()
        self.started, self.gate = started, gate

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3) -> ChatResult:
        for word in ("Die ", "Antwort ", "beginnt"):
            await on_delta(word)
        self.started.set()
        while not self.gate.is_set():
            await asyncio.sleep(0.05)
        for word in (" und ", "geht ", "weiter."):
            await on_delta(word)
        return ChatResult(text="Die Antwort beginnt und geht weiter.")


def _events(lines) -> list[dict]:
    return [json.loads(line[6:]) for line in lines if line.startswith("data: ")]


@pytest.fixture
def server(config, monkeypatch):
    started, gate = threading.Event(), threading.Event()
    monkeypatch.setattr(runner, "get_provider", lambda core_, provider_id: GatedProvider(started, gate))
    app = create_app(config)
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    client = httpx.Client(base_url=base, headers={"Origin": base}, timeout=20)
    assert client.post("/api/auth/setup", json=ADMIN).status_code == 200
    assert client.put("/api/settings", json={"llm_provider": "demo", "embed_provider": "lokal",
                                             "embed_model": "hash-384"}).status_code == 200
    yield SimpleNamespace(client=client, app=app, started=started, gate=gate)
    gate.set()
    client.close()
    srv.should_exit = True
    thread.join(10)


def test_answer_keeps_running_after_leaving_and_reattaches(server):
    client = server.client
    conv = client.post("/api/conversations").json()["id"]
    # Frage stellen, die ersten Wörter lesen – dann den Chat verlassen (Verbindung zu)
    with client.stream("POST", f"/api/conversations/{conv}/messages", json={"text": "Erzähl mir etwas"}) as response:
        assert response.status_code == 200
        assert server.started.wait(10)
        lines = []
        for line in response.iter_lines():
            lines.append(line)
            if "beginnt" in line:
                break
    assert any(e["type"] == "delta" for e in _events(lines))

    # Zurück im Chat: Frage ist gespeichert, Ægis arbeitet noch
    data = client.get(f"/api/conversations/{conv}").json()
    assert data["running"] is True
    assert [m["role"] for m in data["messages"]] == ["user"]
    listed = next(c for c in client.get("/api/conversations").json() if c["id"] == conv)
    assert listed["running"] is True
    # Senden geht erst wieder, wenn die Antwort fertig ist
    assert client.post(f"/api/conversations/{conv}/messages", json={"text": "Noch was"}).status_code == 409

    with client.stream("GET", f"/api/conversations/{conv}/live") as response:
        assert response.status_code == 200
        events = []
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
                if events[-1]["type"] == "delta" and "beginnt" in events[-1]["text"]:
                    server.gate.set()  # alles Bisherige ist da – jetzt schreibt das Modell weiter
    text = "".join(e["text"] for e in events if e["type"] == "delta")
    assert text == "Die Antwort beginnt und geht weiter."
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    assert events[-1]["message"]["content"] == "Die Antwort beginnt und geht weiter."

    # Fertig: gespeichert, nichts läuft mehr, /live meldet nur noch „idle“
    data = client.get(f"/api/conversations/{conv}").json()
    assert data["running"] is False
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    assert _events(client.get(f"/api/conversations/{conv}/live").text.splitlines()) == [{"type": "idle"}]
    assert server.app.state.live_runs == {}


def test_live_is_only_for_the_owner(server):
    client = server.client
    assert client.get("/api/conversations/gibt-es-nicht/live").status_code == 404


# --- Desktop: Fenster zu, Arbeit läuft zu Ende ------------------------------------------------------------------------
def test_background_work_lists_what_is_running(admin, core):
    state = admin.app.state
    assert background_work(state) == []
    state.busy_conversations.add("c1")
    assert "eine Antwort wird geschrieben" in background_work(state)
    state.busy_conversations.discard("c1")
    user_id = core.db.val("SELECT id FROM users LIMIT 1")
    core.db.x("INSERT INTO local_research(id, user_id, question, status, created_at) VALUES(?,?,?,?,?)",
              ("r1", user_id, "Wer ist das?", "laeuft", now()))
    assert background_work(state) == ["eine Tiefenrecherche läuft"]
    core.db.x("INSERT INTO team_agents(id, name, created_at, updated_at) VALUES(?,?,?,?)", ("a1", "Test", now(), now()))
    core.db.x("INSERT INTO team_tasks(id, agent_id, user_id, kind, status, created_at) VALUES(?,?,?,?,?,?)",
              ("t1", "a1", user_id, "person", "laeuft", now()))
    assert "ein KI-Mitarbeiter arbeitet an einem Auftrag" in background_work(state)


class _Closed:
    """Fenster, das schon zu ist."""
    def poll(self):
        return 0


class _Alive:
    def is_alive(self):
        return True


def test_windows_app_finishes_work_before_quitting(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("AEGIS_APP_HOME", str(tmp_path))
    monkeypatch.setattr(windows_app, "stays_in_background", lambda: False)
    monkeypatch.setattr(windows_app, "EARLY_EXIT_SECONDS", 0)
    monkeypatch.setattr(windows_app, "IDLE_SECONDS", 1)
    monkeypatch.setattr(windows_app, "CHECK_SECONDS", 0)
    calls = {"n": 0}

    def work(app):
        calls["n"] += 1
        return ["eine Antwort wird geschrieben"] if calls["n"] <= 3 else []

    monkeypatch.setattr(windows_app, "_background_work", work)
    app = SimpleNamespace(state=SimpleNamespace())
    caplog.set_level("INFO", logger="aegis.windows")
    began = time.monotonic()
    windows_app._watch_window(_Closed(), app, _Alive())
    assert calls["n"] >= 4  # erst als nichts mehr lief, wurde beendet
    assert time.monotonic() - began >= 3
    assert "arbeitet im Hintergrund zu Ende (eine Antwort wird geschrieben)" in caplog.text


def test_windows_app_quits_right_away_without_work(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("AEGIS_APP_HOME", str(tmp_path))
    monkeypatch.setattr(windows_app, "stays_in_background", lambda: False)
    monkeypatch.setattr(windows_app, "EARLY_EXIT_SECONDS", 0)
    monkeypatch.setattr(windows_app, "_background_work", lambda app: [])
    caplog.set_level("INFO", logger="aegis.windows")
    windows_app._watch_window(_Closed(), SimpleNamespace(state=SimpleNamespace()), _Alive())
    assert "Fenster geschlossen – Ægis wird beendet." in caplog.text


def test_mac_app_keeps_running_when_the_window_closes():
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "desktop/macos/Sources/AppDelegate.swift").read_text()
    assert "applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }" in source
    assert "mainWindow.showWindow(nil)" in source  # Klick aufs Dock-Symbol holt das Fenster zurück


def test_windows_update_run_ends_when_the_update_has_nothing_left(tmp_path, monkeypatch, caplog):
    """„--update-lauf“ (geplante Aufgabe, alle zwei Stunden): unsichtbar, auch mit eingeschaltetem KI-Rechner nicht
    für immer – es endet, sobald das Geräte-Update nichts mehr zu tun hat."""
    monkeypatch.setenv("AEGIS_APP_HOME", str(tmp_path))
    monkeypatch.setattr(windows_app, "stays_in_background", lambda: True)
    monkeypatch.setattr(windows_app, "IDLE_SECONDS", 1)
    monkeypatch.setattr(windows_app, "CHECK_SECONDS", 0)
    monkeypatch.setattr(windows_app, "_background_work", lambda app: [])
    states = iter([False, False, False])
    monkeypatch.setattr(windows_app, "_update_settled", lambda app: next(states, True))
    app = SimpleNamespace(state=SimpleNamespace())
    caplog.set_level("INFO", logger="aegis.windows")
    began = time.monotonic()
    windows_app._watch_window(None, app, _Alive(), update_run=True)
    assert time.monotonic() - began >= 3  # erst als das Update fertig war
    assert "Update-Lauf fertig" in caplog.text
    assert app.state.fenster_offen is False  # nach einem Austausch kommt Ægis unsichtbar zurück
