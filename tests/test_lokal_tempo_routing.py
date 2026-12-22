"""Lokale Modelle schneller und automatisch wählen (2026-11-27).

„Die umbenannten KI-Modelle müssen unten im Chat auswählbar sein. Bau mir auch ein Modell-Routing für solche Aufgaben –
falls ich gerade im Code-Modell bin, dass das Routing die Trainingsdaten abfragt und dann das richtige Modell auswählt.
Versuche auch mal, dass es nicht immer so ewig dauert, die KI in die Grafikkarte zu laden … weil bei jeder Anfrage
immer das KI-Modell lädt.“
"""
from __future__ import annotations

import asyncio
import re

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.llm import chat_models
from aegis.localai import models, routing
from aegis.localai.service import local_ai

from .conftest import ask
from .test_localai import fake, local, mac_hw  # noqa: F401 – Fixtures

GB = 1024 ** 3
MAC_FRAGEN = [
    "Wie mache ich unter Windows einen Screenshot?", "Wo finde ich im Finder den Downloads-Ordner?",
    "Wie öffne ich die Systemeinstellungen auf dem Mac?", "Wie deinstalliere ich ein Programm unter Windows 11?",
    "Welche Tastenkombination kopiert auf dem Mac?", "Wie verbinde ich den Drucker über WLAN?",
    "Wie leere ich den Papierkorb im Dock?", "Wo ist der Task-Manager in Windows?",
    "Wie ändere ich das Hintergrundbild am Desktop?", "Wie benenne ich im Explorer einen Ordner um?",
]
CODE_FRAGEN = ["Schreibe eine Python-Funktion, die eine Liste sortiert.", "Finde den Bug in diesem JavaScript-Code.",
               "Wie schreibe ich einen Unittest mit pytest?", "Erkläre diese SQL-Abfrage."]


def add_trained_model(core, fake, name: str, label: str, dataset: str, prompts: list[str], description: str = "") -> None:
    """Ein feingetuntes Modell wie nach einem Feintuning: Datensatz mit Beispielen, fertiger Auftrag, Register."""
    stamp = now()
    ds_id = f"ds-{name.split(':')[0]}"
    core.db.x("INSERT INTO ft_datasets(id, name, kind, description, created_at, updated_at) VALUES(?,?,?,?,?,?)",
              (ds_id, dataset, "frei", description, stamp, stamp))
    for prompt in prompts * 3:
        core.db.x("INSERT INTO ft_examples(dataset_id, prompt, response, created_at) VALUES(?,?,?,?)",
                  (ds_id, prompt, "Schritt für Schritt: …", stamp))
    core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, model_name, created_at, finished_at) "
              "VALUES(?,?,?,?,?,?,?,?)", (f"job-{ds_id}", ds_id, label, "llama3.2-3b", "fertig", name, stamp, stamp))
    models.register_model(core, name, "feintuning", label=label, base="llama3.2:3b",
                          meta={"job_id": f"job-{ds_id}", "dataset": dataset})
    fake.models[name] = 2 * GB


def setup_two(core, fake, local):
    """Kai-Coder (Code-Datensatz) und Mac-Hilfe (Mac & Windows bedienen) – Lokal-Modus mit Kai-Coder."""
    add_trained_model(core, fake, "kai-coder:3b", "Kai-Coder", "Programmieren mit Kai", CODE_FRAGEN,
                      "Python, JavaScript und Tests schreiben")
    add_trained_model(core, fake, "mac-hilfe:3b", "Mac-Hilfe", "Mac & Windows bedienen", MAC_FRAGEN,
                      "Ægis lernt, Mac und Windows sicher zu bedienen und sich nicht zu verklicken")
    local_ai(core).forget_nodes()
    assert local.post("/api/lokal/modus", json={"mode": "lokal", "model": "kai-coder:3b"}).status_code == 200


def chats(fake) -> list[dict]:
    return [r[2] for r in fake.requests if r[1] == "/api/chat"]


# --- 1. Umbenannte Exemplare unten im Chat ------------------------------------------------------------------------
def test_renamed_copy_stays_selectable_and_answers(local, core, fake):
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    copy = local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Vera-Llama"}).json()
    local.post("/api/lokal/umbenennen", json={"model": copy["model"], "label": "Veras Gehirn"})
    # Nach dem Kopieren vergisst Ægis den Blick auf die Rechner – die Auswahl kennt das Exemplar trotzdem (ohne Netz)
    listed = {m["model"]: m for m in chat_models(core)}
    assert listed["vera-llama:3b"]["label"] == "Veras Gehirn" and listed["vera-llama:3b"]["group"] == "Lokal"
    picker = local.get("/api/models").json()
    assert [m["model"] for m in picker][0] == "llama3.2:3b"  # gewähltes zuerst
    assert {"vera-llama:3b", "llama3.2:3b"} <= {m["model"] for m in picker}
    # Auswahl im Chat gilt wirklich (früher fiel sie still auf das Modell des Lokal-Modus zurück)
    local_ai(core).forget_nodes()
    message, _ = ask(local, "Was kannst du?", provider="ollama", model="vera-llama:3b")
    assert message["meta"]["model"] == "vera-llama:3b" and message["meta"]["model_label"] == "Veras Gehirn"
    assert chats(fake)[-1]["model"] == "vera-llama:3b"


def test_local_models_are_offered_in_api_mode_too(local, core, fake):
    local.put("/api/settings", json={"llm_provider": "demo"})
    local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Kai-Coder"})
    picker = local.get("/api/models").json()
    assert picker[0]["provider"] == "demo" and picker[0]["default"]
    lokal = [m for m in picker if m["provider"] == "ollama"]
    assert {m["label"] for m in lokal} >= {"Kai-Coder", "Llama 3.2 3B"} and not any(m["default"] for m in lokal)
    message, _ = ask(local, "Was kannst du?", provider="ollama", model="kai-coder:3b")  # API-Modus, lokales Modell
    assert message["meta"]["provider"] == "ollama" and message["meta"]["model"] == "kai-coder:3b"
    # Feintuning-Lehrer führen lokale Modelle selbst auf – dort keine doppelten Einträge
    assert all(m["provider"] != "ollama" for m in chat_models(core, with_local=False))


def test_without_any_local_setup_the_api_picker_is_unchanged(admin, core):
    assert all(m["provider"] != "ollama" for m in admin.get("/api/models").json())


# --- 3. Nicht bei jeder Anfrage neu laden -------------------------------------------------------------------------
def test_model_is_loaded_once_and_stays_loaded(local, core, fake):
    local.post("/api/lokal/einstellungen", json={"preload": False})  # hier: Laden in der ersten Antwort sehen
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    first, _ = ask(local, "Was steht heute an?")
    second, _ = ask(local, "Was steht morgen an?")
    assert fake.loads == [("llama3.2:3b", 16384)]  # einmal geladen, danach nie wieder
    assert set(fake.keep_alives) == {-1}            # „immer“: Ollama behält es im Speicher
    assert first["meta"]["load_seconds"] > 0 and second["meta"]["load_seconds"] == 0
    # Systemprompt ohne Uhrzeit: Sein Anfang bleibt gleich, Ollama muss ihn nicht jedes Mal neu einlesen
    bodies = chats(fake)
    system_a, system_b = bodies[0]["messages"][0]["content"], bodies[-1]["messages"][0]["content"]
    assert not re.search(r"\d\d:\d\d Uhr", system_a) and system_a[:300] == system_b[:300]
    assert re.search(r"\(Jetzt: \d\d:\d\d Uhr\)$", bodies[-1]["messages"][-1]["content"])


def test_preload_uses_the_chat_context_and_runs_only_once(local, core, fake):
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    for _ in range(50):  # Wechsel in den Lokal-Modus lädt im Hintergrund vor
        if fake.preloads:
            break
        asyncio.run(asyncio.sleep(0.02))
    again = local.post("/api/lokal/vorladen", json={"model": "llama3.2:3b"}).json()
    assert again["ok"] and again["already"]
    [body] = fake.preloads
    assert body["options"]["num_ctx"] == 16384 and body["keep_alive"] == -1 and body["messages"] == []
    message, _ = ask(local, "Was steht heute an?")
    assert message["meta"]["load_seconds"] == 0 and fake.loads == [("llama3.2:3b", 16384)]
    # Messen mit demselben Kontextfenster: kein Neuladen danach
    local.post("/api/lokal/messen", json={"model": "llama3.2:3b", "node": "hier"})
    generate = [r[2] for r in fake.requests if r[1] == "/api/generate"][-1]
    assert generate["options"]["num_ctx"] == 16384


def test_keep_alive_and_preload_are_settings(local, core, fake):
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    assert local.post("/api/lokal/einstellungen", json={"keep_alive": "30m", "preload": False}).status_code == 200
    settings = local.get("/api/lokal").json()["settings"]
    assert settings["keep_alive"] == "30m" and settings["preload"] is False and settings["routing"] is True
    assert local.post("/api/lokal/vorladen", json={}).json()["off"]
    ask(local, "Was steht heute an?")
    assert fake.keep_alives[-1] == "30m"
    assert local.post("/api/lokal/einstellungen", json={"keep_alive": "ewig"}).status_code == 422


# --- 2. Modell-Routing nach Trainingsdaten ----------------------------------------------------------------------
def test_routing_switches_from_the_code_model_to_the_desktop_model(local, core, fake):
    setup_two(core, fake, local)
    message, events = ask(local, "Wie mache ich unter Windows einen Screenshot und wo finde ich ihn danach im Explorer?")
    route = message["meta"]["model_route"]
    assert message["meta"]["model"] == "mac-hilfe:3b" and chats(fake)[-1]["model"] == "mac-hilfe:3b"
    assert route["from"] == "kai-coder:3b" and route["label"] == "Mac-Hilfe" and route["from_label"] == "Kai-Coder"
    assert route["area"] == "Mac & Windows bedienen" and "Mac & Windows bedienen" in route["reason"]
    assert next(e for e in events if e["type"] == "start")["model_route"]["model"] == "mac-hilfe:3b"
    # Code-Frage: Kai-Coder passt – kein Wechsel
    message, _ = ask(local, "Schreibe mir eine Python-Funktion mit Unittest, die eine Liste sortiert.")
    assert message["meta"]["model"] == "kai-coder:3b" and "model_route" not in message["meta"]
    # Allgemeine Frage ohne klares Thema: das gewählte Modell bleibt
    message, _ = ask(local, "Danke dir!")
    assert message["meta"]["model"] == "kai-coder:3b" and "model_route" not in message["meta"]


def test_routing_follows_the_conversation_and_can_be_switched_off(local, core, fake):
    setup_two(core, fake, local)
    conv = local.post("/api/conversations").json()["id"]
    ask(local, "Wie öffne ich auf dem Mac die Systemeinstellungen?", conversation=conv)
    follow, _ = ask(local, "Und wo stelle ich dort den Drucker ein?", conversation=conv)
    assert follow["meta"]["model"] == "mac-hilfe:3b"
    local.post("/api/lokal/einstellungen", json={"routing": False})
    message, _ = ask(local, "Wie mache ich unter Windows einen Screenshot im Explorer?")
    assert message["meta"]["model"] == "kai-coder:3b" and "model_route" not in message["meta"]


def test_routing_overview_and_test_show_what_each_model_learned(local, core, fake):
    setup_two(core, fake, local)
    profiles = {p["model"]: p for p in local.get("/api/lokal/routing").json()["models"]}
    mac = profiles["mac-hilfe:3b"]
    assert mac["trained"] and mac["datasets"] == [{"name": "Mac & Windows bedienen", "examples": 30}]
    assert mac["domains"][0]["label"] == "Mac & Windows bedienen"
    assert profiles["kai-coder:3b"]["domains"][0]["label"] == "Programmieren"
    assert not profiles["llama3.2:3b"]["trained"]
    result = local.post("/api/lokal/routing/testen", json={"text": "Wo finde ich im Finder den Papierkorb?"}).json()
    assert result["choice"]["model"] == "mac-hilfe:3b" and result["answers"] == "mac-hilfe:3b"
    assert result["ranking"][0]["model"] == "mac-hilfe:3b" and "Mac & Windows bedienen" in result["areas"]


def test_routing_uses_names_and_team_roles_without_training_data(local, core, fake):
    """Kopien ohne eigenes Training: Name („Kai-Coder“) und Rolle im KI-Team reichen als Hinweis."""
    fake.models["qwen3:8b"] = 5 * GB
    local.post("/api/lokal/kopie", json={"model": "qwen3:8b", "label": "Kai-Coder"})
    local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Desktop-Profi Mac Windows"})
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "kai-coder:8b"})
    message, _ = ask(local, "Wie deinstalliere ich unter Windows ein Programm über die Systemsteuerung?")
    assert message["meta"]["model"] == "desktop-profi-mac-windows:3b", message["meta"].get("model_route")


def test_copies_inherit_the_training_profile(local, core, fake):
    setup_two(core, fake, local)
    # nur eine Kopie MIT Training erbt das Profil (Standard seit 2026-11-30: frisch ohne Training)
    copy = local.post("/api/lokal/kopie", json={"model": "mac-hilfe:3b", "label": "Zweite Hilfe",
                                                "with_training": True}).json()
    profile = routing.build_profile(core, copy["model"])
    assert profile.datasets and profile.datasets[0]["name"] == "Mac & Windows bedienen"
    fresh = local.post("/api/lokal/kopie", json={"model": "mac-hilfe:3b", "label": "Dritte Hilfe"}).json()
    assert fresh["fresh"] and routing.build_profile(core, fresh["model"]).datasets == []


def test_chat_tool_can_explain_and_switch_routing(local, core, fake):
    setup_two(core, fake, local)
    admin_user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=admin_user, channel="web", conversation_id="")
    tool = TOOLS_BY_NAME["local_ai_routing"]
    tested = asyncio.run(tool.handler(ctx, aktion="testen", frage="Wie leere ich auf dem Mac den Papierkorb?"))
    assert tested["wechsel"] and tested["antworten_wuerde"] == "Mac-Hilfe"
    status = asyncio.run(tool.handler(ctx, aktion="status"))
    assert any(m["modell"] == "Mac-Hilfe" and "Mac & Windows bedienen" in m["staerken"] for m in status["modelle"])
    assert "aus" in asyncio.run(tool.handler(ctx, aktion="aus"))["erledigt"] and not core.get_bool("local_routing")
