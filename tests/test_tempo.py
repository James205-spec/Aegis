"""Tempo der Oberfläche (2026-11-28):
Die Oberfläche wartet nie auf einen ausgeschalteten KI-Rechner (letzter Blick sofort, frisch abgefragt wird nebenher,
gleichzeitige Abfragen teilen sich eine Runde), und das KI-Gehirn der Startseite zählt große Datensätze nur neu, wenn
sich etwas geändert hat."""
from __future__ import annotations

import asyncio
import json
import secrets
import time

import httpx

from aegis import dashboard
from aegis.db import now
from aegis.localai.service import local_ai
from aegis.team.service import team

from .conftest import standalone_core
from .ollama_fake import FakeOllama

HANG = 3.0


class OffPc(httpx.AsyncBaseTransport):
    """„pc-aus.tailnet“ antwortet nie (ausgeschalteter PC im Tailnet), alles andere ist ein Ollama auf dem Mac."""

    def __init__(self) -> None:
        self.fake = FakeOllama({"qwen3:8b": 5.0})
        self.inner = self.fake.transport()
        self.pc_calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "pc-aus.tailnet":
            self.pc_calls += 1
            await asyncio.sleep(HANG)
            raise httpx.ConnectTimeout("Zeitüberschreitung", request=request)
        return await self.inner.handle_async_request(request)


def _core_with_off_pc(config):
    transport = OffPc()
    core = standalone_core(config, transport)
    core.set("ollama_url", "http://127.0.0.1:11434")
    core.set("local_model", "qwen3:8b")
    core.db.x("INSERT INTO local_hosts(id, name, url, created_at, kind) VALUES(?,?,?,?,?)",
              ("pc1", "Gaming-PC", "http://pc-aus.tailnet:11434", now(), "ollama"))
    return core, transport


def _expire(service) -> None:
    service._nodes = (time.monotonic() - 3600, service._nodes[1])  # noqa: SLF001 – Blick ist abgelaufen


def test_ui_never_waits_for_an_off_pc_once_it_looked(config):
    core, transport = _core_with_off_pc(config)
    service = local_ai(core)

    async def scenario():
        first = await service.nodes()  # allererster Blick: wartet (wie bisher) auf den PC
        assert {n["name"] for n in first} >= {"Gaming-PC"}
        assert next(n for n in first if n["name"] == "Gaming-PC")["online"] is False
        calls = transport.pc_calls
        _expire(service)
        started = time.monotonic()
        quick = await service.nodes(stale_ok=True)
        assert time.monotonic() - started < 0.3, "Oberfläche wartet nicht auf den ausgeschalteten PC"
        assert [n["id"] for n in quick] == [n["id"] for n in first]
        # nebenher läuft genau eine frische Runde – auch wenn drei Seiten gleichzeitig fragen
        await asyncio.gather(service.nodes(stale_ok=True), service.nodes(stale_ok=True), team(core).compute())
        await asyncio.sleep(HANG + 0.5)
        assert transport.pc_calls == calls + 1
        assert time.monotonic() - service._nodes[0] < HANG + 1  # noqa: SLF001 – frischer Blick ist da

    asyncio.run(scenario())


def test_first_look_waits_at_most_a_moment(config):
    core, _ = _core_with_off_pc(config)
    service = local_ai(core)

    async def scenario():
        started = time.monotonic()
        result = await service.nodes(stale_ok=True, wait=0.4)
        assert time.monotonic() - started < 1.0
        assert result == []  # noch kein Blick – die Runde läuft weiter
        await asyncio.sleep(HANG + 0.5)
        assert any(n["name"] == "Gaming-PC" for n in await service.nodes(stale_ok=True))

    asyncio.run(scenario())


def test_team_pages_and_model_choice_answer_at_once(config):
    core, transport = _core_with_off_pc(config)
    service = local_ai(core)
    svc = team(core)

    async def scenario():
        await service.nodes()
        _expire(service)
        svc._compute = None  # noqa: SLF001 – auch der Rechnerstatus des Teams ist abgelaufen
        started = time.monotonic()
        status = await svc.compute()           # Startseite, AI Team, Begrüßung
        models = await svc.local_models()      # „Neuer Mitarbeiter“: Modellauswahl
        await service.warm_names()             # Modellauswahl im Chat
        assert time.monotonic() - started < 0.3
        assert status["lokal"] is True and "qwen3:8b" in status["available"]
        assert [m["name"] for m in models] == ["qwen3:8b"]
        # „Rechner prüfen“ im Labor (frisch=1) wartet weiterhin auf die Antwort
        started = time.monotonic()
        await svc.compute(fresh=True)
        assert time.monotonic() - started >= HANG - 0.2
        assert transport.pc_calls >= 2

    asyncio.run(scenario())


def test_an_older_round_never_overwrites_a_newer_one(config):
    core, _ = _core_with_off_pc(config)
    service = local_ai(core)

    async def scenario():
        old = service._start_nodes()  # noqa: SLF001 – langsame Runde (PC hängt)
        await asyncio.sleep(0.05)
        core.db.x("DELETE FROM local_hosts")
        new = await service.nodes(fresh=True)  # nach einer Änderung: neue Runde, ohne PC
        assert not any(n["name"] == "Gaming-PC" for n in new)
        await old
        assert not any(n["name"] == "Gaming-PC" for n in await service.nodes())

    asyncio.run(scenario())


def test_rechner_endpoint_quick_by_default(admin):
    data = admin.get("/api/team/rechner").json()
    assert {"lokal", "nodes", "reason"} <= set(data)
    assert admin.get("/api/team/rechner?frisch=1").status_code == 200


# --- KI-Gehirn: große Datensätze nur bei Änderungen neu zählen ------------------------------------------------------
def _dataset(core, n: int, kind: str = "frei") -> str:
    ds = secrets.token_hex(5)
    t = now()
    core.db.x("INSERT INTO ft_datasets(id, name, kind, status, created_at, updated_at) VALUES(?,?,?,?,?,?)",
              (ds, f"Satz {ds}", kind, "fertig", t, t))
    core.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)",
                 [(ds, f"Frage {i}", "```python\nprint(1)\n```" if i % 2 else "Antwort", "", t) for i in range(n)])
    return ds


def test_brain_counts_big_datasets_only_when_something_changed(admin, monkeypatch):
    core = admin.app.state.core
    user = dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    dashboard._BRAIN_CACHE.clear()  # noqa: SLF001
    ds = _dataset(core, 3000)
    first = dashboard._brain(core, user)  # noqa: SLF001
    areas = {a["key"]: a["examples"] for a in first["areas"]}
    assert areas["code"] == 1500 and areas["allgemein"] == 1500

    reads = []
    original = core.db.q

    def counting(sql, *args, **kwargs):
        if "SELECT prompt, response, extra FROM ft_examples" in sql:
            reads.append(sql)
        return original(sql, *args, **kwargs)

    monkeypatch.setattr(core.db, "q", counting)
    again = dashboard._brain(core, user)  # noqa: SLF001
    assert reads == [], "unverändert: kein Beispiel wird neu gelesen"
    assert again["areas"] == first["areas"]

    # neue Beispiele, ein fertiges Training: neu gezählt
    core.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)",
                 [(ds, "Wetter?", "Ich frage das Werkzeug.", json.dumps({"tools": ["wetter"]}), now())] * 10)
    core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, created_at, finished_at) VALUES(?,?,?,?,?,?,?)",
              ("job1", ds, "Training", "qwen3-8b", "fertig", now(), now()))
    third = dashboard._brain(core, user)  # noqa: SLF001
    assert reads, "geändert: neu gezählt"
    by_key = {a["key"]: a for a in third["areas"]}
    assert by_key["werkzeuge"]["examples"] == 10 and by_key["werkzeuge"]["trained"] == 10
    assert third["trainings"] == 1


def test_start_data_is_quick_with_twelve_thousand_examples(admin):
    core = admin.app.state.core
    dashboard._BRAIN_CACHE.clear()  # noqa: SLF001
    for _ in range(3):
        _dataset(core, 4000)
    assert admin.get("/api/start/daten?w=ki_gehirn").status_code == 200  # einmal zählen
    started = time.monotonic()
    for _ in range(5):  # wie das Auffrischen der Startseite alle 15 Sekunden
        data = admin.get("/api/start/daten?w=ki_gehirn").json()["ki_gehirn"]
    assert (time.monotonic() - started) / 5 < 0.15
    assert sum(a["examples"] for a in data["areas"]) == 12000
