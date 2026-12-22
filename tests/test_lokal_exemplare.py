"""Eigene Exemplare lokaler Modelle (2026-11-27).

„Ich brauche die Möglichkeit, dass ich mehrmals dasselbe Modell runterladen kann, das dann auch umbenennen kann und das
dann auch in der UI anders heißt. Bedeutet, ich kann dann auch auswählen bei den AI-Agents, welches lokale KI-Modell
die benutzen sollen.“

- Dasselbe Modell lässt sich mehrfach anlegen: Liegt es schon auf dem Rechner, entsteht eine Kopie (Ollama teilt die
  Dateien), sonst wird es geladen und unter dem neuen Namen angelegt.
- Umbenennen ändert den Anzeigenamen überall (Lokale KI, Chat, KI-Team); die Ollama-Kennung bleibt.
- Jeder KI-Mitarbeiter kann ein eigenes lokales Modell haben – sein Chat rechnet damit.
"""
from __future__ import annotations

import asyncio

from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.localai import models
from aegis.localai.service import local_ai
from aegis.team.service import team

from .conftest import ask
from .test_localai import fake, local, mac_hw, wait_download  # noqa: F401 – Fixtures
from .test_verbund import _poll_all, verbund  # noqa: F401 – Fixture


def run(coro):
    return asyncio.run(coro)


def installed(client) -> dict[str, dict]:
    return {m["name"]: m for m in client.get("/api/lokal?frisch=true").json()["installed"]}


# --- Kennungen ---------------------------------------------------------------------------------------------------
def test_copy_names_come_from_the_label_and_keep_the_size():
    assert models.copy_name("Vera", "qwen3:8b", set()) == "vera:8b"
    assert models.copy_name("Kai – Coder Ü", "qwen2.5-coder:7b", set()) == "kai-coder-ue:7b"
    assert models.copy_name("Vera", "qwen3:8b", {"vera:8b"}) == "vera-2:8b"
    assert models.copy_name("Vera", "qwen3:8b", {"vera:8b", "vera-2:8b"}) == "vera-3:8b"
    assert models.copy_name("Æ", "mistral", {"ae:latest"}) == "ae-2:latest"
    assert models.copy_name("???", "llama3.2:3b", set()) == "kopie:3b"
    assert models.clean_label("  Vera   Qwen \n") == "Vera Qwen" and len(models.clean_label("x" * 90)) == 40


# --- Mehrfach anlegen ------------------------------------------------------------------------------------------------
def test_same_model_twice_as_own_copies(local, core, fake):
    first = local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Vera-Llama"}).json()
    assert first["model"] == "vera-llama:3b" and first["label"] == "Vera-Llama" and first["nodes"] == ["Dieser Mac"]
    second = local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Vera-Llama"}).json()
    assert second["model"] == "vera-llama-2:3b"
    assert [c["from"] for c in fake.created] == ["llama3.2:3b", "llama3.2:3b"]  # Kopie, kein zweiter Download
    assert not [r for r in fake.requests if r[1] == "/api/pull"]
    items = installed(local)
    assert {"llama3.2:3b", "vera-llama:3b", "vera-llama-2:3b"} <= set(items)
    copy = items["vera-llama:3b"]
    assert copy["label"] == "Vera-Llama" and copy["source"] == "kopie" and copy["copy_of"] == "llama3.2:3b"
    assert copy["tools"] is not None  # Fähigkeiten kommen über das Original aus dem Katalog
    assert core.db.one("SELECT action FROM audit_log WHERE action = 'lokal_kopie'")
    # Fehler werden verständlich gemeldet
    assert local.post("/api/lokal/kopie", json={"model": "gibtsnicht:1b", "label": "Test"}).status_code == 404
    assert local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "x"}).status_code == 400


def test_download_with_a_name_copies_when_the_model_is_already_there(local, fake):
    result = local.post("/api/lokal/download", json={"model": "llama3.2:3b", "label": "Kai-Llama"}).json()
    assert result["copied"] and result["as_name"] == "kai-llama:3b" and result["status"] == "fertig"
    assert "kai-llama:3b" in fake.models and not [r for r in fake.requests if r[1] == "/api/pull"]


def test_download_with_a_name_keeps_only_the_named_copy(local, fake):
    started = local.post("/api/lokal/download", json={"model": "qwen3:8b", "label": "Vera"}).json()
    assert started["status"] == "laedt" and started["as_name"] == "vera:8b" and started["label"] == "Vera"
    done = wait_download(local, "qwen3:8b")
    assert done["status"] == "fertig", done
    assert "vera:8b" in fake.models and "qwen3:8b" not in fake.models  # nur das benannte Exemplar bleibt
    item = installed(local)["vera:8b"]
    assert item["label"] == "Vera" and item["copy_of"] == "qwen3:8b"
    # ein zweites Mal dasselbe Modell, anderer Name
    local.post("/api/lokal/download", json={"model": "qwen3:8b", "label": "Kai"})
    assert wait_download(local, "qwen3:8b")["status"] == "fertig"
    assert {"vera:8b", "kai:8b"} <= set(fake.models)


# --- Umbenennen --------------------------------------------------------------------------------------------------
def test_rename_shows_the_new_name_everywhere(local, core, fake):
    local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Vera-Llama"})
    renamed = local.post("/api/lokal/umbenennen", json={"model": "vera-llama:3b", "label": "Veras Gehirn"}).json()
    assert renamed == {"model": "vera-llama:3b", "label": "Veras Gehirn", "previous": "Vera-Llama"}
    assert installed(local)["vera-llama:3b"]["label"] == "Veras Gehirn"
    # Lokal-Modus mit dem Exemplar: Chatauswahl und Antwort zeigen den Namen
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "vera-llama:3b"})
    overview = local.get("/api/lokal").json()
    assert overview["model"] == "vera-llama:3b" and overview["model_label"] == "Veras Gehirn"
    chat_models = local.get("/api/models").json()
    assert next(m for m in chat_models if m["model"] == "vera-llama:3b")["label"] == "Veras Gehirn"
    message, events = ask(local, "Hallo")
    assert message["meta"]["model"] == "vera-llama:3b" and message["meta"]["model_label"] == "Veras Gehirn"
    assert next(e for e in events if e["type"] == "start")["model_label"] == "Veras Gehirn"
    # KI-Team sieht den Namen auch
    meta = local.get("/api/team/meta").json()
    assert {"name": "vera-llama:3b", "label": "Veras Gehirn"}.items() <= next(
        m for m in meta["local_models"] if m["name"] == "vera-llama:3b").items()
    # leer = zurück zum Katalognamen; ein Katalogmodell lässt sich genauso umbenennen
    local.post("/api/lokal/umbenennen", json={"model": "llama3.2:3b", "label": "Kleiner Helfer"})
    assert installed(local)["llama3.2:3b"]["label"] == "Kleiner Helfer"
    local.post("/api/lokal/umbenennen", json={"model": "llama3.2:3b", "label": ""})
    assert installed(local)["llama3.2:3b"]["label"] == "Llama 3.2 3B"
    assert core.db.one("SELECT action FROM audit_log WHERE action = 'lokal_umbenennen'")


def test_only_admins_copy_and_rename(local, client, core):
    from .conftest import EMPLOYEE, login_as, make_user

    make_user(local, EMPLOYEE)
    employee = login_as(client.app, EMPLOYEE)
    assert employee.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Meins"}).status_code == 403
    assert employee.post("/api/lokal/umbenennen", json={"model": "llama3.2:3b", "label": "Meins"}).status_code == 403


# --- KI-Mitarbeiter mit eigenem Modell ---------------------------------------------------------------------------------
def test_each_agent_can_use_its_own_local_model(local, core, fake):
    vera = next(a for a in local.get("/api/team").json()["agents"] if a["name"] == "Vera")
    local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Vera-Llama"})
    assert local.put(f"/api/team/agents/{vera['id']}", json={"settings": {"local_model": "kein modell"}}).status_code == 400
    changed = local.put(f"/api/team/agents/{vera['id']}", json={"settings": {"local_model": "vera-llama:3b"}}).json()
    assert changed["local_model"] == "vera-llama:3b" and changed["local_model_label"] == "Vera-Llama"
    assert changed["settings"]["missions"] is True  # andere Einstellungen bleiben
    svc = team(core)
    agent = svc.agent(vera["id"])
    assert svc.model_for(agent) == ("ollama", "vera-llama:3b")
    assert svc.research_model(agent) == "vera-llama:3b"
    # ohne eigenes Modell: das Modell des Lokal-Modus
    core.set("local_model", "llama3.2:3b")
    plain = svc.agent(local.put(f"/api/team/agents/{vera['id']}", json={"settings": {"local_model": ""}}).json()["id"])
    assert svc.model_for(plain) == ("ollama", "llama3.2:3b")
    local.put(f"/api/team/agents/{vera['id']}", json={"settings": {"local_model": "vera-llama:3b"}})
    # Chat mit Vera rechnet mit ihrem Exemplar
    conv_id = local.post(f"/api/team/agents/{vera['id']}/chat").json()["conversation_id"]
    message, _ = ask(local, "Hallo Vera", conversation=conv_id)
    assert message["meta"]["agent"]["name"] == "Vera" and message["meta"]["model"] == "vera-llama:3b"
    assert message["meta"]["model_label"] == "Vera-Llama"
    assert [r for r in fake.requests if r[1] == "/api/chat"][-1][2]["model"] == "vera-llama:3b"
    # bereit nur, wenn das Exemplar auf einem eingeschalteten Rechner liegt
    assert run(svc.compute(fresh=True))["available"]
    assert run(svc.ready(svc.agent(vera["id"])))[0] is True
    # Exemplar gelöscht → Vera nimmt wieder das Modell von Ægis
    deleted = local.post("/api/lokal/loeschen", json={"model": "vera-llama:3b"}).json()
    assert deleted["agents"] == ["Vera"]
    assert svc.agent(vera["id"])["local_model"] == ""
    assert "llama3.2:3b" in fake.models  # das Original bleibt


def test_agent_waits_while_its_model_is_on_no_running_computer(local, core, fake):
    vera = next(a for a in local.get("/api/team").json()["agents"] if a["name"] == "Vera")
    core.set("local_model", "llama3.2:3b")
    core.db.x("UPDATE team_agents SET settings = json_set(settings, '$.local_model', 'weg:8b') WHERE id = ?",
              (vera["id"],))
    svc = team(core)
    ok, reason = run(svc.ready(svc.agent(vera["id"])))
    assert ok is False and "weg:8b" in reason and "liegt auf keinem eingeschalteten Rechner" in reason
    meta = local.get("/api/team/meta").json()
    assert next(m for m in meta["local_models"] if m["name"] == "weg:8b")["nodes"] == []  # bleibt sichtbar
    assert meta["ai_local_model"] == "llama3.2:3b" and meta["ai_local_label"] == "Llama 3.2 3B"


# --- Chat-Werkzeuge (auch Telegram) ------------------------------------------------------------------------------
def test_chat_tools_copy_rename_and_assign(local, core, fake):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    team(core).seed()
    copied = run(TOOLS_BY_NAME["local_ai_copy"].handler(ctx, modell="llama3.2:3b", name="Kai-Llama"))
    assert copied["kennung"] == "kai-llama:3b" and "keinen zusätzlichen Platz" in copied["erledigt"]
    renamed = run(TOOLS_BY_NAME["local_ai_rename"].handler(ctx, modell="Kai-Llama", name="Kais Kopf"))
    assert "„Kais Kopf“" in renamed["erledigt"] and models.display(core, "kai-llama:3b") == "Kais Kopf"
    status = run(TOOLS_BY_NAME["local_ai_status"].handler(ctx))
    assert {"modell": "kai-llama:3b", "name": "Kais Kopf", "kopie_von": "llama3.2:3b"}.items() <= next(
        i for i in status["installiert"] if i["modell"] == "kai-llama:3b").items()
    assigned = run(TOOLS_BY_NAME["team_mitarbeiter"].handler(ctx, aktion="ändern", name="Kai",
                                                             lokales_modell="kais kopf"))
    assert assigned["ok"] and assigned["lokales_modell"] == "Kais Kopf"
    listed = run(TOOLS_BY_NAME["team_mitarbeiter"].handler(ctx))
    assert next(a for a in listed["mitarbeiter"] if a["name"] == "Kai")["lokales_modell"] == "Kais Kopf"
    missing = run(TOOLS_BY_NAME["team_mitarbeiter"].handler(ctx, aktion="ändern", name="Kai", lokales_modell="Gibts"))
    assert missing["ok"] is False and any("Kais Kopf" in m for m in missing["verfuegbar"])
    reset = run(TOOLS_BY_NAME["team_mitarbeiter"].handler(ctx, aktion="ändern", name="Kai", lokales_modell="standard"))
    assert reset["lokales_modell"].startswith("wie Ægis")
    # Download mit Namen über den Chat (mit Rückfrage)
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "user", "Lade llama3.2:3b nochmal als Vera", "{}", now()))
    asked = run(TOOLS_BY_NAME["local_ai_download"].handler(ctx, modell="llama3.2:3b", name="Vera"))
    assert asked["ausgefuehrt"] is False and "„Vera“" in asked["rueckfrage"]
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "user", "ja", "{}", now()))
    done = run(TOOLS_BY_NAME["local_ai_download"].handler(ctx, modell="llama3.2:3b", name="Vera", bestaetigung=True))
    assert done["kennung"] == "vera:3b" and "sofort fertig" in done["erledigt"]


# --- Über den Pi auf einem anderen Gerät ---------------------------------------------------------------------------
def test_copy_on_a_device_behind_the_pi(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]

    async def flow():
        await _poll_all(devices)
        copying = asyncio.create_task(local_ai(mac).copy_model("qwen3:14b", "PC-Vera", "", None))
        await asyncio.sleep(0.1)
        job = await devices["pc"]["worker"].poll_once(wait=1)
        result = await asyncio.wait_for(copying, 10)
        await asyncio.gather(*devices["pc"]["worker"]._jobs)
        return job, result

    job, result = run(flow())
    assert job["kind"] == "copy" and job["model"] == "qwen3:14b" and job["to"] == "pc-vera:14b"
    assert result["nodes"] == ["ROBINS PC"] and "pc-vera:14b" in devices["pc"]["fake"].models
    assert models.display(mac, "pc-vera:14b") == "PC-Vera"
