"""Lokale KI (aegis/localai): Hardware-Scanner, Modellkatalog, Ollama, Lokal-Modus, Umschalten im Chat,
Weiterleitung Pi → Mac und Befinden mit dem lokalen Modell."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from aegis.agent.localai_tools import lean_tools, parse_switch
from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS, TOOLS_BY_NAME, ToolContext, tools_for
from aegis.db import now
from aegis.llm import get_provider
from aegis.localai import catalog, hardware, models
from aegis.localai.ollama import OllamaClient, OllamaError, check_url
from aegis.localai.service import local_ai

from .conftest import EMPLOYEE, ask, login_as, make_kb, make_user, standalone_core
from .ollama_fake import FakeOllama

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "Robins-MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}
PI5 = {"chip": "Raspberry Pi 5 Model B Rev 1.0", "board": "Raspberry Pi 5 Model B Rev 1.0", "ram_gb": 8.0,
       "bandwidth_gbs": 17.0, "gpus": []}
RTX4090 = {"chip": "AMD Ryzen 9 7950X", "ram_gb": 64.0, "bandwidth_gbs": 70.0,
           "gpus": [{"name": "NVIDIA GeForce RTX 4090", "vendor": "nvidia", "vram_gb": 24.0, "bandwidth_gbs": 1008}]}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def mac_hw(tmp_path, monkeypatch):
    path = tmp_path / "hw.json"
    path.write_text(json.dumps(M3_PRO))
    monkeypatch.setenv("AEGIS_HARDWARE_FIXTURE", str(path))
    hardware._CACHE.clear()
    return path


@pytest.fixture
def fake():
    return FakeOllama({"llama3.2:3b": 2.0})


@pytest.fixture
def local(admin, core, fake, mac_hw):
    core.http_transport = fake.transport()
    local_ai(core).forget_nodes()
    return admin


def wait_download(client, model, timeout=10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        items = [d for d in client.get("/api/lokal").json()["downloads"] if d["model"] == model]
        if items and items[0]["status"] != "laedt":
            return items[0]
        time.sleep(0.05)
    raise AssertionError("Download wurde nicht fertig")


# --- Hardware --------------------------------------------------------------------------------------------------
def test_scanner_runs_here_without_errors():
    info = hardware.scan()
    assert info["os"] in ("linux", "macos", "windows")
    assert info["ram_gb"] > 0 and info["cores"] > 0 and info["summary"]
    assert "error" not in info


def test_apple_chips_and_graphics_cards_get_their_bandwidth():
    assert hardware.apple_chip("Apple M3 Pro") == "M3 Pro"
    assert hardware.apple_chip("Apple M4") == "M4"
    assert hardware.apple_chip("Intel(R) Core(TM) i7") == ""
    assert hardware.apple_bandwidth("M3 Max", 40) == 400 and hardware.apple_bandwidth("M3 Max", 30) == 300
    assert hardware.apple_bandwidth("M9") > 150  # unbekannter, neuerer Chip: plausibel geschätzt
    assert hardware.gpu_bandwidth("NVIDIA GeForce RTX 4070 Ti SUPER") == 672
    assert hardware.gpu_bandwidth("NVIDIA GeForce RTX 4070") == 504
    assert hardware.apple_gpu_share(36) == 24.1 and hardware.apple_gpu_share(64) == 48.0


def test_finish_and_manual_hardware():
    mac = hardware.finish(dict(M3_PRO))
    assert mac["accelerator"] == "metal" and mac["vram_gb"] == 24.1
    assert mac["summary"] == "Apple M3 Pro · 36 GB gemeinsamer Speicher, 18 GPU-Kerne"
    pc = hardware.manual("Gaming-PC", 64, "RTX 4090", 24)
    assert pc["accelerator"] == "cuda" and pc["vram_gb"] == 24 and pc["gpu_bandwidth_gbs"] == 1008
    assert "RTX 4090 (24 GB)" in pc["summary"]
    studio = hardware.manual("Studio", 64, chip="Apple M4 Max")
    assert studio["apple_silicon"] and studio["bandwidth_gbs"] == 546


# --- Katalog ---------------------------------------------------------------------------------------------------
def test_catalog_entries_are_consistent():
    tags = [m.tag for m in catalog.CATALOG]
    assert len(tags) == len(set(tags)) >= 25
    for m in catalog.CATALOG:
        assert ":" in m.tag and m.size_gb > 0 and 1 <= m.quality <= 10 and 1 <= m.german <= 3
        assert m.need_gb > m.size_gb
    # Feintuning-Basen, auf die sich der Feintuning-Thread verlässt
    assert {"llama3.2:1b", "llama3.2:3b", "llama3.1:8b", "mistral:7b", "mistral-nemo:12b", "gemma2:2b", "gemma2:9b",
            "mistral-small:24b"} <= {m.tag for m in catalog.CATALOG if m.finetune}


def test_fit_and_speed_follow_the_hardware():
    mac, pi, pc = (hardware.finish(dict(x)) for x in (M3_PRO, PI5, RTX4090))
    qwen8 = catalog.assess(catalog.BY_TAG["qwen3:8b"], mac)
    assert qwen8["fits"] and qwen8["place"] == "grafik" and 12 <= qwen8["speed_tps"] <= 25
    assert not catalog.assess(catalog.BY_TAG["llama3.3:70b"], mac)["fits"]
    assert catalog.assess(catalog.BY_TAG["qwen3:32b"], mac)["place"] == "grafik"  # knapp, aber passt in 24 GB
    rtx4070 = hardware.manual("PC", 32, "RTX 4070", 12)
    big = catalog.assess(catalog.BY_TAG["mistral-small3.2:24b"], rtx4070)  # 15 GB passen nicht in 12 GB Grafik
    assert big["place"] == "teilweise" and big["warn"]
    assert big["speed_tps"] < catalog.assess(catalog.BY_TAG["qwen3:14b"], rtx4070)["speed_tps"]
    small_pi = catalog.assess(catalog.BY_TAG["llama3.2:3b"], pi)
    assert small_pi["place"] == "prozessor" and small_pi["rating"] in ("langsam", "zäh")
    assert not catalog.assess(catalog.BY_TAG["qwen3:8b"], pi)["fits"] or catalog.assess(
        catalog.BY_TAG["qwen3:8b"], pi)["speed_tps"] < 3
    fast = catalog.assess(catalog.BY_TAG["qwen3:8b"], pc)
    assert fast["rating"] == "flüssig" and fast["speed_tps"] > 100
    # Mixture of Experts: das große qwen3:30b ist schneller als das dichte qwen3:14b
    assert catalog.assess(catalog.BY_TAG["qwen3:30b"], pc)["speed_tps"] > catalog.assess(catalog.BY_TAG["qwen3:14b"], pc)["speed_tps"]


def test_recommendation_and_matrix():
    mac = hardware.finish(dict(M3_PRO))
    best = catalog.recommend(mac)
    assert best and best["tools"] and best["speed_tps"] >= 10 and best["place"] == "grafik"
    pi_best = catalog.recommend(hardware.finish(dict(PI5)))
    assert pi_best and pi_best["size_gb"] <= 3
    grid = catalog.matrix([("Mein Mac", mac)])
    assert grid["columns"][0] == {"name": "Mein Mac", "own": True, "summary": mac["summary"]}
    assert len(grid["columns"]) == 1 + len(catalog.REFERENCE_HARDWARE)
    row = next(r for r in grid["rows"] if r["tag"] == "gpt-oss:120b")
    assert not row["cells"][0]["fits"] and row["cells"][-3]["fits"]  # passt erst auf den Mac Studio mit 192 GB


# --- Ollama ----------------------------------------------------------------------------------------------------
def test_only_addresses_in_the_own_network_are_allowed():
    assert check_url("") == "http://127.0.0.1:11434"
    assert check_url("192.168.178.20") == "http://192.168.178.20:11434"
    assert check_url("http://100.101.102.103:11434") == "http://100.101.102.103:11434"  # Tailscale
    assert check_url("mac-studio.local") == "http://mac-studio.local:11434"
    assert check_url("gaming-pc:8080") == "http://gaming-pc:8080"
    assert check_url("https://pi.tail1234.ts.net") == "https://pi.tail1234.ts.net"
    for bad in ("https://api.example.com", "8.8.8.8", "http://user:pw@192.168.1.2", "http://10.0.0.2/v1"):
        with pytest.raises(OllamaError):
            check_url(bad)


def test_client_pull_delete_measure_and_create(tmp_path):
    fake = FakeOllama({})
    client = OllamaClient(transport=fake.transport())
    seen = []

    async def flow():
        assert await client.version() == "0.12.6"

        async def progress(event):
            seen.append(event)

        await client.pull("qwen3:4b", progress)
        assert [m["name"] for m in await client.tags()] == ["qwen3:4b"]
        speed = await client.measure("qwen3:4b")
        adapter = tmp_path / "adapter"
        adapter.mkdir()
        (adapter / "adapter_model.safetensors").write_bytes(b"\x00" * 64)
        (adapter / "adapter_config.json").write_text('{"r": 8}')
        await client.create_model("nordlicht-richtlinien", "llama3.2:3b", adapter, system="Du kennst unsere Richtlinien.")
        merged = tmp_path / "merged"
        (merged / "sub").mkdir(parents=True)
        (merged / "model.safetensors").write_bytes(b"\x01" * 64)
        (merged / "config.json").write_text('{"model_type": "qwen3"}')
        (merged / "sub" / "tokenizer.json").write_text("{}")
        await client.create_model("nordlicht-voll", model_dir=merged, quantize="q4_K_M")
        with pytest.raises(OllamaError, match="Basismodell oder einen Ordner"):
            await client.create_model("leer")
        await client.delete("qwen3:4b")
        with pytest.raises(OllamaError, match="gibt es in der Ollama-Bibliothek nicht"):
            await client.pull("gibtsnicht:1b")
        return speed

    speed = run(flow())
    assert seen[-1]["completed"] == seen[-1]["total"] > 0
    assert speed["tokens_per_second"] == pytest.approx(41.3, abs=0.2) and speed["load_seconds"] == 1.8
    created = fake.created[0]
    assert created["from"] == "llama3.2:3b" and set(created["adapters"]) == {"adapter_model.safetensors", "adapter_config.json"}
    assert all(d.startswith("sha256:") and d in fake.blobs for d in created["adapters"].values())
    assert "qwen3:4b" not in fake.models and "nordlicht-richtlinien" in fake.models
    full = fake.created[1]
    assert "from" not in full and full["quantize"] == "q4_K_M"
    assert set(full["files"]) == {"model.safetensors", "config.json", "sub/tokenizer.json"}


# --- Überblick, Download, Löschen -------------------------------------------------------------------------------
def test_overview_shows_this_mac_with_fit_and_recommendation(local):
    data = local.get("/api/lokal").json()
    here = data["nodes"][0]
    assert here["id"] == "hier" and here["online"] and here["ollama"] == "0.12.6"
    assert here["name"] == "Dieser Mac" and here["hardware"]["chip"] == "M3 Pro"
    assert data["mode"] == "standard" and data["admin"]
    assert data["fit"]["hier"]["qwen3:8b"]["fits"] and not data["fit"]["hier"]["llama3.3:70b"]["fits"]
    assert data["recommended"]["hier"] in catalog.BY_TAG
    assert [i["name"] for i in data["installed"]] == ["llama3.2:3b"]
    assert len(data["catalog"]) == len(catalog.CATALOG)


def test_download_registers_model_and_reports_errors(local, core):
    response = local.post("/api/lokal/download", json={"model": "qwen3:8b"})
    assert response.status_code == 200, response.text
    done = wait_download(local, "qwen3:8b")
    assert done["status"] == "fertig" and done["completed"] == done["total"] > 0
    assert models.get(core, "qwen3:8b")["source"] == "katalog"
    assert "qwen3:8b" in [i["name"] for i in local.get("/api/lokal?frisch=1").json()["installed"]]
    local.post("/api/lokal/download", json={"model": "gibtsnicht:7b"})
    failed = wait_download(local, "gibtsnicht:7b")
    assert failed["status"] == "fehler" and "gibt es in der Ollama-Bibliothek nicht" in failed["error"]
    assert local.post("/api/lokal/download", json={"model": "zwei worte"}).status_code == 400


def test_measure_and_delete_completely(local, core, fake):
    measured = local.post("/api/lokal/messen", json={"model": "llama3.2:3b"}).json()
    assert measured["tokens_per_second"] == pytest.approx(41.3, abs=0.2)
    assert models.get(core, "llama3.2:3b")["meta"]["speed"]["hier"]["tokens_per_second"] == measured["tokens_per_second"]
    assert local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"}).status_code == 200
    gone = local.post("/api/lokal/loeschen", json={"model": "llama3.2:3b"}).json()
    assert gone["removed_from"] == ["Dieser Mac"] and gone["still_on"] == []
    assert gone["mode"] == "standard" and "wieder im Standard-Modus" in gone["note"]
    assert "llama3.2:3b" not in fake.models and models.get(core, "llama3.2:3b") is None
    assert core.get("local_model") == "" and core.get("ai_mode") == "standard"
    assert local.post("/api/lokal/loeschen", json={"model": "llama3.2:3b"}).status_code == 404


def test_employees_see_but_cannot_change(local, client):
    make_user(local, EMPLOYEE)
    employee = login_as(client.app, EMPLOYEE)
    data = employee.get("/api/lokal").json()
    assert not data["admin"] and "url" not in data["nodes"][0]
    for path, body in (("/api/lokal/modus", {"mode": "lokal", "model": "llama3.2:3b"}),
                       ("/api/lokal/download", {"model": "qwen3:4b"}), ("/api/lokal/loeschen", {"model": "llama3.2:3b"})):
        assert employee.post(path, json=body).status_code == 403


# --- Lokal-Modus ------------------------------------------------------------------------------------------------
def test_switching_needs_an_installed_model(local, core):
    response = local.post("/api/lokal/modus", json={"mode": "lokal", "model": "qwen3:32b"})
    assert response.status_code == 400 and "liegt auf keinem Rechner" in response.json()["detail"]
    ok = local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"}).json()
    assert ok == {"mode": "lokal", "model": "llama3.2:3b", "notes": []}
    assert local.get("/api/auth/status").json()["features"]["lokal"] is True
    assert core.db.one("SELECT action FROM audit_log WHERE action = 'lokal_modus'")


def test_local_mode_never_calls_the_cloud(local, core, fake):
    local.put("/api/settings", json={"llm_provider": "mistral", "mistral_api_key": "sk-test"})
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    assert get_provider(core, "mistral").id == "ollama"
    assert get_provider(core, "mistral", raw=True).id == "mistral"  # nur fürs Prüfen des Schlüssels
    assert get_provider(core, "openai").id == "ollama" and get_provider(core, "demo").id == "demo"
    message, events = ask(local, "Lege eine Aufgabe an: Angebot für Polarstern anfragen")
    start = next(e for e in events if e["type"] == "start")
    assert start["provider"] == "ollama" and start["model"] == "llama3.2:3b"
    assert any(e["type"] == "step" and e["name"] == "create_todo" for e in events)
    assert "Angebot für Polarstern anfragen" in message["content"]
    assert set(fake.hosts) == {"127.0.0.1"}  # kein einziger Aufruf ins Internet
    chats = [r for r in fake.requests if r[1] == "/api/chat"]
    assert chats and chats[0][2]["options"]["num_ctx"] == 16384
    tool_names = {t["function"]["name"] for t in chats[0][2]["tools"]}
    assert "create_todo" in tool_names and "osint_company" not in tool_names and "web_search" not in tool_names
    models_in_chat = local.get("/api/models").json()
    assert models_in_chat and all(m["provider"] == "ollama" for m in models_in_chat)
    assert next(m for m in models_in_chat if m["default"])["model"] == "llama3.2:3b"


def test_model_without_tools_still_answers(local, core, fake):
    fake.tools = False
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    message, _ = ask(local, "Was kannst du alles?")
    assert "lokal auf diesem Rechner" in message["content"]
    chats = [r[2] for r in fake.requests if r[1] == "/api/chat"]
    assert chats[0].get("tools") and chats[-1].get("tools") is None  # erst mit, dann ohne Werkzeuge


def test_unreachable_ollama_gives_a_clear_answer_not_the_cloud(local, core, fake):
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    fake.online = False
    local_ai(core).forget_nodes()
    message, _ = ask(local, "Wie spät ist es?")
    assert message["meta"].get("error") and "nichts in die Cloud" in message["content"]


def test_switch_in_chat_without_language_model(local, core, fake):
    assert parse_switch("Wechsle in den lokalen Modus") == ("lokal", "")
    assert parse_switch("Bitte nutze lokal qwen3:8b") == ("lokal", "qwen3:8b")
    assert parse_switch("Schalte auf Mistral Small 3.2 24B lokal um") == ("lokal", "mistral-small3.2:24b")
    assert parse_switch("Zurück zum Standard-Modus") == ("standard", "")
    assert parse_switch("Lokalen Modus beenden") == ("standard", "")
    assert parse_switch("Was ist der lokale Modus?") is None
    assert parse_switch("Wie schnell läuft das lokal?") is None
    assert parse_switch("Erstelle eine Zusammenfassung der lokalen Presse") is None

    core.set("local_model", "llama3.2:3b")
    message, events = ask(local, "Wechsle in den lokalen Modus")
    assert core.get("ai_mode") == "lokal" and message["meta"]["shortcut"]
    assert "Lokal-Modus" in message["content"] and "llama3.2:3b" in message["content"]
    assert not [r for r in fake.requests if r[1] == "/api/chat"]  # ohne Sprachmodell erledigt
    message, _ = ask(local, "Wechsle zurück zum Standard-Modus")
    assert core.get("ai_mode") == "standard" and "Standard-Modus" in message["content"]


def test_chat_switch_without_model_choice_takes_an_installed_model(local, client, core):
    """Schalter API ↔ Lokal im Chatfenster: schickt kein Modell mit – ohne gemerktes nimmt Ægis ein vorhandenes."""
    assert core.get("local_model") == ""
    switched = local.post("/api/lokal/modus", json={"mode": "lokal", "model": ""})
    assert switched.status_code == 200, switched.text
    assert switched.json()["model"] == "llama3.2:3b" and core.get("ai_mode") == "lokal"
    assert local.get("/api/auth/status").json()["features"]["lokal"] is True
    assert [m["provider"] for m in local.get("/api/models").json()] == ["ollama"]  # Modellauswahl im Chat zieht nach
    back = local.post("/api/lokal/modus", json={"mode": "standard", "model": ""})
    assert back.json()["mode"] == "standard" and core.get("local_model") == "llama3.2:3b"  # Wahl bleibt gemerkt
    assert local.get("/api/auth/status").json()["features"]["lokal"] is False
    make_user(local, EMPLOYEE)
    employee = login_as(client.app, EMPLOYEE)
    assert employee.post("/api/lokal/modus", json={"mode": "lokal", "model": ""}).status_code == 403
    assert core.get("ai_mode") == "standard"


def test_chat_switch_explains_when_no_model_is_installed(local, core, fake):
    fake.models.clear()
    response = local.post("/api/lokal/modus", json={"mode": "lokal", "model": ""})
    assert response.status_code == 400 and "Bitte zuerst ein lokales Modell" in response.json()["detail"]
    assert core.get("ai_mode") == "standard"


def test_employee_cannot_switch_in_chat(local, client, core):
    core.set("local_model", "llama3.2:3b")
    make_user(local, EMPLOYEE)
    employee = login_as(client.app, EMPLOYEE)
    message, _ = ask(employee, "Wechsle in den lokalen Modus")
    assert core.get("ai_mode") == "standard" and "Administrator" in message["content"]


def test_voice_and_documents_stay_home_in_local_mode(local, core):
    from aegis import voice

    local.put("/api/settings", json={"mistral_api_key": "sk-test"})
    assert voice.status(core)["stt"] is True
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    status = voice.status(core)
    assert status["stt"] is False and "Lokal-Modus" in status["stt_error"]
    kb_id = make_kb(local)  # Datenbank mit lokalen Embeddings (offline): wird ganz normal eingelesen
    hits = run(core.kb.search(core.db.one("SELECT * FROM users WHERE role='admin'"), "Urlaub Tage", [kb_id]))
    assert hits["results"] if "results" in hits else hits


def test_lean_tools_and_web_switch(local, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    every = tools_for(ToolContext(core=core, user=user))
    lean = lean_tools(every, "Lege eine Aufgabe an")
    assert len(lean) < len(every) / 2 and "create_todo" in {t.name for t in lean}
    assert "osint_company" in {t.name for t in lean_tools(every, "Prüf bitte die Firma Polarstern")}
    assert "local_ai_mode" not in {t.name for t in lean}  # kommt bei Bedarf über werkzeuge_laden
    assert "local_ai_mode" in {t.name for t in lean_tools(every, "Welches lokale Modell passt?")}


def test_chat_tools_for_local_ai(local, core):
    assert {"local_ai_status", "local_ai_models", "local_ai_mode", "local_ai_download", "local_ai_delete",
            "local_ai_measure"} <= {t.name for t in TOOLS}
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "user", "Lade qwen3:8b", "{}", now()))
    status = run(TOOLS_BY_NAME["local_ai_status"].handler(ctx))
    assert status["modus"] == "standard" and status["rechner"][0]["rechner"] == "Dieser Mac"
    fits = run(TOOLS_BY_NAME["local_ai_models"].handler(ctx, werkzeuge=True))
    assert fits["empfehlung"] and all(m["werkzeuge"] for m in fits["modelle"])
    ask_first = run(TOOLS_BY_NAME["local_ai_download"].handler(ctx, modell="qwen3:8b"))
    assert ask_first["ausgefuehrt"] is False and "5.2 GB" in ask_first["rueckfrage"]
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "user", "ja", "{}", now()))
    started = run(TOOLS_BY_NAME["local_ai_download"].handler(ctx, modell="qwen3:8b", bestaetigung=True))
    assert "gestartet" in started["erledigt"]
    switched = run(TOOLS_BY_NAME["local_ai_mode"].handler(ctx, modus="lokal", modell="llama3.2:3b"))
    assert switched["modus"] == "lokal" and core.get("ai_mode") == "lokal"


# --- Weitere Rechner und Scanner --------------------------------------------------------------------------------
def test_other_computer_with_scanner(local, client, core, fake):
    assert local.post("/api/lokal/rechner", json={"name": "Cloud", "url": "https://ollama.example.com"}).status_code == 400
    added = local.post("/api/lokal/rechner", json={"name": "Gaming-PC", "url": "pc.local"}).json()
    assert added["url"] == "http://pc.local:11434" and added["commands"]["python"].startswith("python3 -c")
    script = client.get(f"/api/lokal/scanner/{added['code']}")
    assert script.status_code == 200 and "def scan(" in script.text
    assert f"main('http://testserver/api/lokal/scanner/{added['code']}')" in script.text
    compile(script.text, "scanner.py", "exec")  # gültiges Python
    assert client.get("/api/lokal/scanner/falsch").status_code == 404
    sent = dict(RTX4090, evil="<script>", cores=10 ** 9)
    result = client.post(f"/api/lokal/scanner/{added['code']}", content=json.dumps(sent))
    assert result.status_code == 200 and "RTX 4090" in result.json()["summary"]
    assert client.post(f"/api/lokal/scanner/{added['code']}", content="{}").status_code == 403  # Code verbraucht
    node = next(n for n in local.get("/api/lokal?frisch=1").json()["nodes"] if n["kind"] == "rechner")
    assert node["online"] and node["hardware"]["accelerator"] == "cuda" and "evil" not in node["hardware"]
    assert node["hardware"]["cores"] == 4096
    manual = local.put(f"/api/lokal/rechner/{node['id']}/hardware", json={"ram_gb": 32, "gpu": "RTX 4070", "vram_gb": 12})
    assert manual.json()["vram_gb"] == 12
    assert local.delete(f"/api/lokal/rechner/{node['id']}").json() == {"ok": True}


def test_fastest_computer_runs_the_model(local, core, fake):
    added = local.post("/api/lokal/rechner", json={"name": "Gaming-PC", "url": "pc.local"}).json()
    local_ai(core).set_host_hardware(added["id"], hardware.finish(dict(RTX4090)))
    target = run(local_ai(core).target("llama3.2:3b"))  # liegt auf beiden (gleiches Fake-Ollama)
    assert target["name"] == "Gaming-PC"


def test_registry_interface_for_finetuning(local, core, fake):
    models.register_model(core, "nordlicht-ton:latest", "feintuning", label="Nordlicht-Tonfall", base="llama3.2:3b",
                          meta={"job": 7})
    fake.models["nordlicht-ton:latest"] = 2 * 1024 ** 3
    local_ai(core).forget_nodes()
    item = next(i for i in local.get("/api/lokal").json()["installed"] if i["name"] == "nordlicht-ton:latest")
    assert item["source"] == "feintuning" and item["label"] == "Nordlicht-Tonfall" and item["base"] == "llama3.2:3b"
    result = run(models.remove_model(core, "nordlicht-ton:latest"))
    assert result["removed_from"] == ["Dieser Mac"] and models.get(core, "nordlicht-ton:latest") is None


# --- iPhone über den Pi: der Mac rechnet ------------------------------------------------------------------------
def test_pi_forwards_to_the_paired_mac(config, tmp_path, mac_hw):
    from aegis.app import create_app
    from aegis.config import Config

    pi_app = create_app(config)
    pi = pi_app.state.core
    pi_fake = FakeOllama({})
    pi_fake.online = False  # auf dem Pi läuft kein Ollama
    pi.http_transport = pi_fake.transport()
    device = pi.sync.create_device("MacBook Pro")

    mac = standalone_core(Config(data_dir=tmp_path / "mac", background=False, demo_delay=0.0))
    mac_fake = FakeOllama({"qwen3:8b": 5.2})
    mac.http_transport = mac_fake.transport()
    mac.sync.enable()
    mac.sync.save_client("http://pi", {"device_id": device["device_id"], "secret": device["secret"], "seqs": {}})
    worker = local_ai(mac).worker
    worker.client_factory = lambda base: httpx.AsyncClient(transport=httpx.ASGITransport(app=pi_app), base_url=base)

    async def flow():
        hub_service = local_ai(pi)
        with pytest.raises(Exception, match="nicht erreichbar|liegt auf keinem|läuft auf diesem Rechner nicht"):
            await hub_service.chat("qwen3:8b", [{"role": "user", "content": "Hallo"}], None, None, 0.3)
        await worker.poll_once(wait=0)  # Mac meldet sich mit Hardware und Modellen
        hub_service.forget_nodes()
        nodes = await hub_service.nodes()
        mac_node = next(n for n in nodes if n["kind"] == "geraet")
        assert mac_node["online"] and mac_node["model_names"] == ["qwen3:8b"]
        assert mac_node["hardware"]["chip"] == "M3 Pro" and mac_node["name"] == "Robins MacBook Pro"
        pi.set("ai_mode", "lokal")
        pi.set("local_model", "qwen3:8b")
        deltas: list[str] = []

        async def on_delta(text):
            deltas.append(text)

        chat = asyncio.create_task(get_provider(pi, "mistral").chat("mistral-large-latest", [
            {"role": "system", "content": "Du bist Ægis."}, {"role": "user", "content": "Hallo"}], None, on_delta, 0.3,
            think=False))
        await asyncio.sleep(0.05)
        job = await worker.poll_once(wait=1)
        assert job and job["kind"] == "chat" and job["model"] == "qwen3:8b"
        result = await asyncio.wait_for(chat, 10)
        await asyncio.gather(*worker._jobs)
        return result, deltas

    result, deltas = run(flow())
    assert "lokal auf diesem Rechner (qwen3:8b)" in result.text and "".join(deltas) == result.text
    assert [r[1] for r in mac_fake.requests if r[1] == "/api/chat"]  # gerechnet hat der Mac
    assert mac_fake.thinks == [False]  # „ohne Nachdenken“ kommt über den Pi beim Mac an
    assert not [r for r in pi_fake.requests if r[1] == "/api/chat"]
    mac.close()
    pi.close()


def test_job_endpoints_need_a_paired_device(client):
    assert client.post("/api/lokal/knoten/poll", json={"report": {}, "wait": 0}).status_code == 401
    assert client.post("/api/lokal/knoten/jobs/x", json={"done": True},
                       headers={"Authorization": "Aegis-Sync a:b"}).status_code == 401


# --- Befinden -----------------------------------------------------------------------------------------------------
def test_wellbeing_reflection_only_local_and_without_messages(local, core, fake):
    from aegis.llm.base import LLMError
    from aegis.localai import wellbeing as local_wellbeing

    data = {"empty": False, "weeks": [{"label": "KW 44", "index": 41, "state": "gedrueckt", "hours": 52.5,
                                       "text": "geheimer Satz"}],
            "current": {"label": "Unter Ihrem üblichen Bereich", "weeks_low": 1}, "compare": {"text": "Beobachtung"},
            "checkins": [{"day": "2026-11-10", "mood": 2, "note": "privat"}], "crisis": {"active": False}}
    facts = local_wellbeing.facts(data)
    assert "geheimer Satz" not in json.dumps(facts) and "privat" not in json.dumps(facts)
    with pytest.raises(LLMError, match="nur im Lokal-Modus"):
        run(local_wellbeing.reflect(core, data))
    local.post("/api/lokal/modus", json={"mode": "lokal", "model": "llama3.2:3b"})
    out = run(local_wellbeing.reflect(core, data))
    assert out["model"] == "llama3.2:3b" and out["text"]
    sent = [r for r in fake.requests if r[1] == "/api/chat"][-1][2]
    assert "Keine Diagnose" in sent["messages"][0]["content"] and "KW 44" in sent["messages"][1]["content"]
    assert local.get("/api/whatsapp/befinden").json().get("local_ai", {"active": True})["active"] in (True, False)


def test_settings_endpoint(local, core):
    assert local.post("/api/lokal/einstellungen", json={"ollama_url": "https://example.com"}).status_code == 400
    assert local.post("/api/lokal/einstellungen", json={"allow_web": True, "context": 32768,
                                                        "ollama_url": "127.0.0.1"}).json() == {"ok": True}
    assert core.get_bool("local_allow_web") and core.get_int("local_context") == 32768
    assert core.get("ollama_url") == "http://127.0.0.1:11434"


def test_sync_keeps_device_settings_local():
    from aegis.sync import LOCAL_SETTINGS

    assert {"ollama_url", "local_share"} <= LOCAL_SETTINGS
    assert "ai_mode" not in LOCAL_SETTINGS and "local_model" not in LOCAL_SETTINGS  # Modus gilt überall
    assert Path("aegis/localai/hardware.py").read_text().count("import ") < 20
