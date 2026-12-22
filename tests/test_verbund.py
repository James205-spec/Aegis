"""Rechner-Verbund (seit 0.43.0): Mac, PC und Pi.

- Hängen Mac und PC am Pi, sieht jedes Gerät alle anderen (nicht nur der Pi).
- Ein PC, der KI-Rechner und Ægis-App zugleich ist, steht nur einmal in der Liste.
- Arbeitet man am Mac und hat den PC fest gewählt, läuft der ganze Chat-Lauf auf dem PC (Frage hin, Datenbanken und
  Nachdenken dort), zurück kommt nur die Antwort; gespeichert wird sie auf dem Mac.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aegis.agent.runner import create_conversation, run_agent
from aegis.config import Config
from aegis.localai.service import FORCE_HERE, local_ai
from aegis.routers.auth import create_user

from .conftest import ADMIN, standalone_core
from .ollama_fake import FakeOllama
from .test_localai import mac_hw  # noqa: F401 – Fixture


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def verbund(config, tmp_path, mac_hw):
    """Pi (ohne Ollama), Mac mit qwen3:8b und PC mit qwen3:14b – beide mit dem Pi gekoppelt."""
    from aegis.app import create_app

    pi_app = create_app(config)
    pi = pi_app.state.core
    pi_fake = FakeOllama({})
    pi_fake.online = False
    pi.http_transport = pi_fake.transport()
    devices = {}
    for name, models, label in (("mac", {"qwen3:8b": 5.2}, "Robins MacBook Pro"),
                                ("pc", {"qwen3:14b": 9.3}, "ROBINS PC")):
        device = pi.sync.create_device(label)
        core = standalone_core(Config(data_dir=tmp_path / name, background=False, demo_delay=0.0))
        fake = FakeOllama(models)
        core.http_transport = fake.transport()
        core.sync.enable()
        core.sync.save_client("http://pi", {"device_id": device["device_id"], "secret": device["secret"], "seqs": {}})
        create_user(core, ADMIN["name"], ADMIN["email"], ADMIN["password"], "admin")  # kommt sonst per Abgleich
        worker = local_ai(core).worker
        worker.client_factory = lambda base: httpx.AsyncClient(transport=httpx.ASGITransport(app=pi_app), base_url=base)
        original = worker.report

        async def report(original=original, label=label):
            return {**await original(), "name": label}

        worker.report = report
        devices[name] = {"core": core, "fake": fake, "worker": worker, "device_id": device["device_id"], "pi_app": pi_app}
    yield pi, devices
    for item in devices.values():
        item["core"].close()
    pi.close()


async def _poll_all(devices):
    for item in devices.values():
        await item["worker"].poll_once(wait=0)
    for item in devices.values():  # zweite Runde: jetzt kennt der Pi alle und schickt den Verbund mit
        await item["worker"].poll_once(wait=0)
        local_ai(item["core"]).forget_nodes()


def test_every_device_sees_the_others(verbund):
    pi, devices = verbund

    async def flow():
        await _poll_all(devices)
        mac_nodes = await local_ai(devices["mac"]["core"]).nodes()
        pc_nodes = await local_ai(devices["pc"]["core"]).nodes()
        local_ai(pi).forget_nodes()
        pi_nodes = await local_ai(pi).nodes()
        return mac_nodes, pc_nodes, pi_nodes

    mac_nodes, pc_nodes, pi_nodes = run(flow())
    pc_on_mac = next(n for n in mac_nodes if n["kind"] == "geraet")
    assert pc_on_mac["name"] == "ROBINS PC" and pc_on_mac["online"] and pc_on_mac["model_names"] == ["qwen3:14b"]
    assert pc_on_mac["via"] == "pi" and pc_on_mac["relay"] and pc_on_mac["agent_runs"]
    mac_on_pc = next(n for n in pc_nodes if n["kind"] == "geraet")
    assert mac_on_pc["name"] == "Robins MacBook Pro" and mac_on_pc["model_names"] == ["qwen3:8b"]
    assert not [n for n in mac_nodes if n["kind"] == "geraet" and n["device_id"] == devices["mac"]["device_id"]]
    assert sorted(n["name"] for n in pi_nodes if n["kind"] == "geraet") == ["ROBINS PC", "Robins MacBook Pro"]


def test_model_call_from_mac_runs_on_the_pc(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]

    async def flow():
        await _poll_all(devices)
        service = local_ai(mac)
        pc_id = f"geraet:{devices['pc']['device_id']}"
        mac.set("local_node", pc_id)
        deltas: list[str] = []

        async def on_delta(text):
            deltas.append(text)

        chat = asyncio.create_task(service.chat("qwen3:14b", [{"role": "user", "content": "Hallo"}], None,
                                                on_delta, 0.3))
        await asyncio.sleep(0.1)
        job = await devices["pc"]["worker"].poll_once(wait=1)
        result = await asyncio.wait_for(chat, 10)
        await asyncio.gather(*devices["pc"]["worker"]._jobs)
        return job, result, deltas

    job, result, deltas = run(flow())
    assert job["kind"] == "chat" and result.node == "ROBINS PC" and "".join(deltas) == result.text
    assert [r for r in devices["pc"]["fake"].requests if r[1] == "/api/chat"]
    assert not [r for r in devices["mac"]["fake"].requests if r[1] == "/api/chat"]


def test_whole_chat_turn_runs_on_the_pc_only_the_answer_comes_back(verbund):
    pi, devices = verbund
    mac, pc = devices["mac"]["core"], devices["pc"]["core"]
    for core in (mac, pc):
        core.set("ai_mode", "lokal")
        core.set("local_model", "qwen3:14b")
    mac_user = dict(mac.db.one("SELECT * FROM users WHERE email = ?", (ADMIN["email"],)))
    conv = create_conversation(mac, mac_user["id"])
    mac.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
             (conv["id"], "user", "Wie heißt unser Kunde aus Kiel?", "{}", "2026-11-18T09:00:00"))
    mac.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
             (conv["id"], "assistant", "Nordlicht GmbH.", "{}", "2026-11-18T09:00:01"))

    async def flow():
        await _poll_all(devices)
        mac.set("local_node", f"geraet:{devices['pc']['device_id']}")
        target = await local_ai(mac).agent_target()
        assert target and target["name"] == "ROBINS PC"
        events: list[dict] = []

        async def emit(event):
            events.append(event)

        turn = asyncio.create_task(run_agent(mac, mac_user, conv["id"], "Und wo sitzt der?", emit=emit))
        await asyncio.sleep(0.1)
        job = await devices["pc"]["worker"].poll_once(wait=1)
        message = await asyncio.wait_for(turn, 15)
        await asyncio.gather(*devices["pc"]["worker"]._jobs)
        return job, message, events

    job, message, events = run(flow())
    assert job["kind"] == "agent" and job["text"] == "Und wo sitzt der?"
    assert [m["content"] for m in job["history"]] == ["Wie heißt unser Kunde aus Kiel?", "Nordlicht GmbH."]
    # Gerechnet und nachgedacht hat der PC – mit dem Verlauf vom Mac
    sent = [r for r in devices["pc"]["fake"].requests if r[1] == "/api/chat"]
    assert sent and "Nordlicht GmbH." in json.dumps(sent[0][2]["messages"], ensure_ascii=False)
    assert not [r for r in devices["mac"]["fake"].requests if r[1] == "/api/chat"]
    # Zurück kamen Schritte und Text, gespeichert ist die Antwort nur auf dem Mac
    assert message["meta"]["remote"] == "ROBINS PC" and message["meta"]["node"] == "ROBINS PC"
    assert message["meta"]["computed_on"]  # Bezeichnung des rechnenden Geräts aus dessen Sicht
    assert message["content"] and not message["meta"].get("error")
    assert events[0]["type"] == "start" and events[0]["remote"] == "ROBINS PC"
    assert any(e["type"] == "delta" for e in events) and events[-1]["type"] == "done"
    stored = mac.db.q("SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id", (conv["id"],))
    assert [r["role"] for r in stored] == ["user", "assistant", "user", "assistant"]
    assert stored[-1]["content"] == message["content"]
    assert pc.db.val("SELECT count(*) FROM messages") == 0  # auf dem PC entsteht kein zweites Gespräch


def test_pc_answers_with_a_clear_message_without_the_account(verbund):
    from aegis.agent.runner import run_remote_turn
    from aegis.llm import LLMError

    _, devices = verbund
    with pytest.raises(LLMError, match="Abgleich"):
        run(run_remote_turn(devices["pc"]["core"], {"user": {"email": "neu@firma.de"}, "text": "Hallo"},
                            lambda e: None))
    assert FORCE_HERE.get() is False


def test_pc_as_rechner_and_app_appears_once():
    from aegis.localai.service import LocalAI

    nodes = [{"id": "hier", "kind": "hier", "online": True},
             {"id": "rechner:abc", "kind": "rechner", "agent_id": "pc-1", "name": "Gaming-PC", "online": False,
              "models": [], "error": "nicht erreichbar"},
             {"id": "geraet:d1", "kind": "geraet", "device_id": "d1", "agent_id": "pc-1", "name": "ROBINS PC",
              "online": True, "reachable": True, "agent_runs": True, "relay": True,
              "models": [{"name": "qwen3:14b"}]}]
    LocalAI._merge_devices(nodes)
    assert nodes[2]["hidden"] and nodes[2]["duplicate_of"] == "rechner:abc"
    rig = nodes[1]
    assert rig["online"] and rig["via_device"] and rig["agent_device"] == "d1" and rig["agent_runs"]
