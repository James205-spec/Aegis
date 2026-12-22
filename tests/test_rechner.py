"""Ægis KI-Rechner (aegis/rechner) und seine Anbindung: Koppeln, Schutz, Weiterreichen an Ollama, Auswahl des
Rechners (fest, automatisch, verteilen), Ersatzrechner, Abgleich der Wahl zwischen Mac und Pi.

Der KI-Rechner läuft hier echt (eigener Port), dahinter ein nachgestelltes Ollama (tests/ollama_fake.py) als
richtiger HTTP-Dienst. Das Ollama „des Macs“ ist ein zweites nachgestelltes Ollama."""
from __future__ import annotations

import asyncio
import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import httpx
import pytest
import uvicorn

from aegis.llm.base import LLMError
from aegis.localai import hardware
from aegis.localai.service import local_ai
from aegis.rechner import agent
from aegis.rechner.agent import Rechner, allowed_ip, make_server, normalize_code

from .ollama_fake import FakeOllama
from .test_localai import RTX4090, fake, local, mac_hw  # noqa: F401 – Fixtures


def run(coro):
    return asyncio.run(coro)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Upstream:
    """Nachgestelltes Ollama als echter HTTP-Dienst (so wie Ollama auf dem PC)."""

    def __init__(self, fake_ollama: FakeOllama):
        self.fake = fake_ollama
        self.port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(fake_ollama.asgi(), host="127.0.0.1", port=self.port,
                                                    log_level="warning", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                break
            time.sleep(0.02)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(5)


class Agent:
    def __init__(self, folder, upstream_port: int, hw: dict | None = None):
        self.rechner = Rechner(folder, port=0, ollama_url=f"http://127.0.0.1:{upstream_port}", name="KI-PC",
                               hardware_info=hw or RTX4090)
        self.server = make_server(self.rechner, "127.0.0.1")
        self.port = self.rechner.port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def call(self, method, path, body=None, token="", headers=None, raw=False):
        request = urllib.request.Request(self.base + path, method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json", **(headers or {}),
                                                  **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = response.read()
                return response.status, (data if raw else json.loads(data or b"{}"))
        except urllib.error.HTTPError as exc:
            data = exc.read()
            return exc.code, (data if raw else json.loads(data or b"{}"))

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def pc_ollama():
    fake_pc = FakeOllama({"qwen3:32b": 19.0, "llama3.2:3b": 2.0}, tps=58.0)
    up = Upstream(fake_pc)
    yield up
    up.stop()


@pytest.fixture
def pc(tmp_path, pc_ollama):
    a = Agent(tmp_path / "rechner", pc_ollama.port)
    yield a
    a.stop()


class Routing(httpx.AsyncBaseTransport):
    """Ægis' Netzwerk im Test: Der KI-Rechner ist echt, alles andere (Ollama des Macs) nachgestellt."""

    def __init__(self, fake_transport, real_ports: set[int]):
        self.fake = fake_transport
        self.ports = real_ports

    async def handle_async_request(self, request):
        if request.url.port in self.ports:  # je Anfrage eine eigene Verbindung (Tests wechseln die Event-Loop)
            async with httpx.AsyncHTTPTransport() as real:
                response = await real.handle_async_request(request)
                body = await response.aread()
                return httpx.Response(response.status_code, headers=response.headers, content=body)
        return await self.fake.handle_async_request(request)


@pytest.fixture
def wired(local, core, fake, pc):  # noqa: F811
    core.http_transport = Routing(fake.transport(), {pc.port})
    local_ai(core).forget_nodes()
    return local


def pair(client, pc, name=""):
    response = client.post("/api/lokal/rechner/koppeln",
                           json={"url": f"127.0.0.1:{pc.port}", "code": pc.rechner.code, "name": name})
    assert response.status_code == 200, response.text
    return response.json()


# --- Der Dienst auf dem PC -----------------------------------------------------------------------------------------
def test_only_the_own_network_is_allowed():
    for ip in ("127.0.0.1", "192.168.178.20", "10.0.0.7", "172.16.4.1", "100.101.102.103", "fe80::1", "::1",
               "::ffff:192.168.1.5", "fd7a:115c:a1e0::1"):
        assert allowed_ip(ip), ip
    for ip in ("8.8.8.8", "100.200.1.1", "2001:4860:4860::8888", "::ffff:1.1.1.1", "kein-ip"):
        assert not allowed_ip(ip), ip
    assert normalize_code(" k7qx-m2pa ") == "K7QXM2PA"


def test_pairing_code_is_single_use_and_locks_after_wrong_tries(pc):
    status, hello = pc.call("GET", "/aegis/rechner")
    assert status == 200 and hello == {"app": "aegis-ki-rechner", "version": hello["version"], "name": "KI-PC",
                                       "koppeln": True, "id": hello["id"]}
    assert len(hello["id"]) == 16 and pc.call("GET", "/aegis/rechner")[1]["id"] == hello["id"]  # feste Kennung
    assert "hardware" not in hello  # ohne Kopplung verrät der PC nichts über sich
    code = pc.rechner.code
    assert len(normalize_code(code)) == 8 and not set(normalize_code(code)) & set("01IO")
    status, wrong = pc.call("POST", "/aegis/koppeln", {"code": "AAAA-AAAA", "client": "Test"})
    assert status == 403 and "noch 4 Versuche" in wrong["error"]
    status, ok = pc.call("POST", "/aegis/koppeln", {"code": code.lower().replace("-", " "), "client": "Ægis (Mac)"})
    assert status == 200 and len(ok["token"]) >= 40 and ok["hardware"]["accelerator"] == "cuda"
    assert pc.call("POST", "/aegis/koppeln", {"code": code, "client": "Noch einer"})[0] == 423  # einmal verwendbar
    stored = (pc.rechner.folder / "rechner.json").read_text()
    assert ok["token"] not in stored and agent.token_hash(ok["token"]) in stored  # nur der Hash liegt auf der Platte
    pc.rechner.rotate_code()
    for _ in range(4):
        assert pc.call("POST", "/aegis/koppeln", {"code": "ZZZZ-ZZZZ"})[0] == 403
    status, locked = pc.call("POST", "/aegis/koppeln", {"code": "ZZZZ-ZZZZ"})
    assert status == 423 and "gesperrt" in locked["error"]
    assert pc.call("POST", "/aegis/koppeln", {"code": pc.rechner.code or "x"})[0] == 423


def test_only_paired_clients_reach_ollama_and_only_allowed_paths(pc, pc_ollama):
    assert pc.call("GET", "/api/tags")[0] == 401
    assert pc.call("GET", "/aegis/info", token="falsch")[0] == 401
    token = pc.call("POST", "/aegis/koppeln", {"code": pc.rechner.code, "client": "Test"})[1]["token"]
    status, tags = pc.call("GET", "/api/tags", token=token)
    assert status == 200 and {m["name"] for m in tags["models"]} == {"qwen3:32b", "llama3.2:3b"}
    assert pc.call("POST", "/api/copy", {"source": "a", "destination": "b"}, token=token)[0] == 404
    assert pc.call("POST", "/api/push", {"model": "x"}, token=token)[0] == 404
    assert pc.call("GET", "/api/blobs/sha256:../../etc", token=token)[0] == 404
    status, info = pc.call("GET", "/aegis/info", token=token)
    assert status == 200 and info["ollama"]["online"] and "RTX 4090" in info["hardware"]["summary"]
    # Download läuft gestreamt durch
    status, raw = pc.call("POST", "/api/pull", {"model": "mistral-small3.2:24b", "stream": True}, token=token, raw=True)
    lines = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert status == 200 and lines[-1] == {"status": "success"} and "mistral-small3.2:24b" in pc_ollama.fake.models
    # Entkoppeln am PC: der Schlüssel gilt sofort nicht mehr
    client_id = pc.rechner.config["clients"][0]["id"]
    assert pc.rechner.remove_client(client_id)
    assert pc.call("GET", "/api/tags", token=token)[0] == 401


def test_chat_streams_and_counts_as_busy(pc, pc_ollama):
    token = pc.call("POST", "/aegis/koppeln", {"code": pc.rechner.code, "client": "Test"})[1]["token"]
    pc_ollama.fake.chat_delay = 0.4
    pc_ollama.fake.script = [{"text": "Antwort vom PC"}]
    seen = []

    def watch():
        for _ in range(30):
            seen.append(pc.call("GET", "/aegis/last", token=token)[1]["busy"])
            time.sleep(0.03)

    watcher = threading.Thread(target=watch)
    watcher.start()
    conn = http.client.HTTPConnection("127.0.0.1", pc.port, timeout=10)
    body = json.dumps({"model": "llama3.2:3b", "messages": [{"role": "user", "content": "Hallo"}], "stream": True})
    conn.request("POST", "/api/chat", body, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    response = conn.getresponse()
    assert response.status == 200 and response.getheader("Transfer-Encoding") == "chunked"
    text = response.read().decode()
    watcher.join()
    assert "Antwort vom PC" in text
    assert max(seen) >= 1 and pc.rechner.busy == 0


def test_status_page_only_on_the_pc_itself(pc):
    status, page = pc.call("GET", "/", raw=True)
    assert status == 200 and b"\xc3\x86gis KI-Rechner" in page
    status, data = pc.call("GET", "/status")
    assert status == 200 and data["pairing"]["code"] == pc.rechner.code and data["hardware"]["vram_gb"] == 24
    assert pc.call("GET", "/status", headers={"Host": "boese.example:11435"})[0] == 404  # DNS-Rebinding
    # Aktionen nur mit eigenem Kopf und ohne fremde Herkunft (CSRF)
    assert pc.call("POST", "/aktion/code", {})[0] == 403
    assert pc.call("POST", "/aktion/code", {}, headers={"X-Aegis-Rechner": "1", "Origin": "https://boese.example"})[0] == 403
    old = pc.rechner.code
    status, fresh = pc.call("POST", "/aktion/code", {}, headers={"X-Aegis-Rechner": "1"})
    assert status == 200 and fresh["code"] != old and pc.rechner.code == fresh["code"]


def test_requests_from_outside_are_refused(pc):
    """Eine Anfrage aus dem Internet (z. B. über eine Portweiterleitung) bekommt 403 – auch mit gültigem Code."""
    ours, theirs = socket.socketpair()
    ours.sendall(b"POST /aegis/koppeln HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                 b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(pc.rechner.code.encode() + b'{"code":""}')
                 + b'{"code":"' + pc.rechner.code.encode() + b'"}')
    handler_cls = type(pc.server).__mro__[0] and pc.server.RequestHandlerClass
    handler_cls(theirs, ("81.169.145.1", 5555), pc.server)
    theirs.close()
    answer = ours.recv(65536).decode()
    ours.close()
    assert answer.startswith("HTTP/1.1 403") and "eigenen Netz" in answer
    assert pc.rechner.code_open() and not pc.rechner.config["clients"]
    assert not allowed_ip("81.169.145.1")


def test_warns_when_ollama_itself_is_open(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11434")
    assert "ganze Netz" in agent.exposed_warning()
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11434")
    assert agent.exposed_warning() == ""


def test_selftest_passes(tmp_path):
    out = tmp_path / "selbsttest.json"
    assert agent.selftest(tmp_path / "daten", out) == 0
    result = json.loads(out.read_text())
    assert result["ok"] and result["koppeln"] == 200 and result["verboten"] == 404


def test_windows_graphics_cards_from_the_registry():
    amd = hardware.windows_gpu_entry("AMD Radeon RX 7900 XTX", 24 * 1024 ** 3)
    assert amd == {"name": "AMD Radeon RX 7900 XTX", "vendor": "amd", "vram_gb": 24.0, "bandwidth_gbs": 960.0}
    assert hardware.windows_gpu_entry("NVIDIA GeForce RTX 4070", 12 * 1024 ** 3)["bandwidth_gbs"] == 504.0
    assert hardware.windows_gpu_entry("Intel(R) UHD Graphics 770", 2 * 1024 ** 3) is None


# --- Ægis koppelt und nutzt den KI-Rechner ----------------------------------------------------------------------------
def test_pair_in_aegis_and_see_the_pc(wired, core, pc):
    bad = wired.post("/api/lokal/rechner/koppeln", json={"url": f"127.0.0.1:{pc.port}", "code": "AAAA-AAAA"})
    assert bad.status_code == 403 and "stimmt nicht" in bad.json()["detail"]
    assert wired.post("/api/lokal/rechner/koppeln", json={"url": "8.8.8.8", "code": "x"}).status_code == 400
    result = pair(wired, pc)
    assert result["name"] == "KI-PC" and "RTX 4090" in result["summary"]
    row = core.db.one("SELECT * FROM local_hosts")
    assert row["kind"] == "aegis" and row["token"].startswith("aes256gcm:v1:")  # verschlüsselt, reist so im Abgleich
    data = wired.get("/api/lokal?frisch=1").json()
    node = next(n for n in data["nodes"] if n["kind"] == "rechner")
    assert node["online"] and node["via"] == "aegis" and node["hardware"]["accelerator"] == "cuda"
    assert {m["name"] for m in node["models"]} == {"qwen3:32b", "llama3.2:3b"}
    assert "token" not in json.dumps(data).lower().replace("tokens_per_second", "")
    assert pc.rechner.config["clients"][0]["name"] == "Ægis (Mac)"


def test_download_and_chat_on_the_chosen_pc(wired, core, pc, pc_ollama, fake):
    pair(wired, pc)
    node_id = next(n["id"] for n in wired.get("/api/lokal?frisch=1").json()["nodes"] if n["kind"] == "rechner")
    started = wired.post("/api/lokal/download", json={"node": node_id, "model": "qwen3:8b"})
    assert started.status_code == 200
    deadline = time.time() + 10
    while "qwen3:8b" not in pc_ollama.fake.models and time.time() < deadline:
        time.sleep(0.05)
    assert "qwen3:8b" in pc_ollama.fake.models and "qwen3:8b" not in fake.models
    # Fest auf dem PC rechnen – obwohl das Modell auch auf dem Mac liegt
    chosen = wired.post("/api/lokal/modell", json={"model": "llama3.2:3b", "node": node_id})
    assert chosen.status_code == 200 and chosen.json()["choice"]["mode"] == "fest"
    assert wired.post("/api/lokal/modus", json={"mode": "lokal"}).status_code == 200
    service = local_ai(core)
    target = run(service.target("llama3.2:3b"))
    assert target["id"] == node_id
    pc_ollama.fake.script = [{"text": "Hallo vom KI-Rechner"}]
    result = run(service.chat("llama3.2:3b", [{"role": "user", "content": "Hi"}], None, None, 0.2))
    assert result.text == "Hallo vom KI-Rechner" and service.last_run["name"] == "KI-PC"
    # Modell, das nur auf dem Mac liegt, lässt sich nicht fest dem PC zuordnen
    fake.models["nur-mac:latest"] = 1
    service.forget_nodes()
    refused = wired.post("/api/lokal/modell", json={"model": "nur-mac:latest", "node": node_id})
    assert refused.status_code == 400 and "nicht auf KI-PC" in refused.json()["detail"]
    # Zurück auf den Mac
    assert wired.post("/api/lokal/modell", json={"model": "llama3.2:3b", "node": "hier"}).status_code == 200
    assert run(service.target("llama3.2:3b"))["id"] == "hier"


def test_fallback_when_the_chosen_pc_is_off(wired, core, pc):
    pair(wired, pc)
    service = local_ai(core)
    node_id = next(n["id"] for n in run(service.nodes(fresh=True)) if n["kind"] == "rechner")
    wired.post("/api/lokal/modell", json={"model": "llama3.2:3b", "node": node_id})
    pc.stop()
    service.forget_nodes()
    target = run(service.target("llama3.2:3b"))
    assert target["id"] == "hier" and target["fallback_for"] == "KI-PC"
    overview = wired.get("/api/lokal").json()
    assert overview["target"]["fallback_for"] == "KI-PC" and overview["choice_name"] == "KI-PC"
    off = next(n for n in overview["nodes"] if n["kind"] == "rechner")
    assert not off["online"] and "ist der PC an" in off["error"]
    assert wired.post("/api/lokal/einstellungen", json={"fallback": False}).status_code == 200
    with pytest.raises(LLMError, match="Gewählt ist „KI-PC“ – der ist gerade nicht erreichbar"):
        run(service.target("llama3.2:3b"))


def test_distribute_sends_the_next_request_to_the_free_computer(wired, core, pc, pc_ollama):
    pair(wired, pc)
    service = local_ai(core)
    node_id = next(n["id"] for n in run(service.nodes(fresh=True)) if n["kind"] == "rechner")
    assert wired.post("/api/lokal/modell", json={"model": "llama3.2:3b", "node": "verteilen"}).status_code == 200
    assert service.choice()["mode"] == "verteilen"
    # Beide frei: der schnellere (RTX 4090) bekommt die Anfrage
    assert run(service.target("llama3.2:3b"))["id"] == node_id
    # Der PC rechnet gerade (für ein anderes Gerät) – die nächste Anfrage geht an den Mac
    pc.rechner.busy = 1
    assert run(service.target("llama3.2:3b"))["id"] == "hier"
    pc.rechner.busy = 0
    # Zwei Anfragen gleichzeitig landen auf beiden Rechnern
    pc_ollama.fake.chat_delay = 0.3

    async def both():
        service._busy.clear()
        first = asyncio.create_task(service.chat("llama3.2:3b", [{"role": "user", "content": "Eins"}], None, None, 0.2))
        await asyncio.sleep(0.1)
        second_target = await service.target("llama3.2:3b")
        await first
        return second_target

    pc_ollama.fake.script = [{"text": "eins"}]
    assert run(both())["id"] == "hier"


def test_unpaired_pc_says_so(wired, core, pc):
    pair(wired, pc)
    pc.rechner.config["clients"].clear()
    node = next(n for n in run(local_ai(core).nodes(fresh=True)) if n["kind"] == "rechner")
    assert not node["online"] and node["unpaired"] and "neu koppeln" in node["error"]
    pc.rechner.rotate_code()  # am PC „Neuen Code“
    again = pair(wired, pc)  # neu koppeln ersetzt den Eintrag
    assert core.db.val("SELECT COUNT(*) FROM local_hosts") == 1 and again["id"] == node["id"]
    assert run(local_ai(core).nodes(fresh=True))[1]["online"]


def test_removing_the_chosen_pc_goes_back_to_auto(wired, core, pc):
    pair(wired, pc)
    node_id = next(n["id"] for n in run(local_ai(core).nodes(fresh=True)) if n["kind"] == "rechner")
    wired.post("/api/lokal/modell", json={"model": "llama3.2:3b", "node": node_id})
    assert core.get("local_node") == node_id
    assert wired.delete(f"/api/lokal/rechner/{node_id}").status_code == 200
    assert core.get("local_node") == "auto"


def test_choice_means_the_same_computer_on_mac_and_pi(local, core):  # noqa: F811
    service = local_ai(core)
    # allein (ohne Pi)
    assert service.canonical("hier") == "hier" and service.resolve("hier") == "hier"
    assert service.canonical("verteilen") == "verteilen" and service.resolve("") == "auto"

    class MacSync:
        def is_client(self):
            return True

        def client(self):
            return {"device_id": "mac123"}

        def devices(self):
            return []

    class PiSync(MacSync):
        def is_client(self):
            return False

        def client(self):
            return None

        def devices(self):
            return [{"id": "mac123"}]

    real = core.sync
    try:
        core.sync = MacSync()
        assert service.canonical("hier") == "geraet:mac123"       # „Dieser Mac“ wird so gespeichert …
        assert service.resolve("geraet:mac123") == "hier"         # … und auf dem Mac wieder als „hier“ gelesen
        assert service.resolve("server") == "server"              # der Pi selbst ist vom Mac aus kein Rechner
        assert service.resolve("rechner:ab12") == "rechner:ab12"
        core.sync = PiSync()
        assert service.resolve("geraet:mac123") == "geraet:mac123"  # auf dem Pi: der gekoppelte Mac
        assert service.canonical("hier") == "server" and service.resolve("server") == "hier"
    finally:
        core.sync = real


def test_mac_reports_its_load_to_the_pi(local, core):  # noqa: F811
    service = local_ai(core)
    service._busy["hier"] = 2
    report = run(service.worker.report())
    assert report["busy"] == 2
    hub = service.hub
    run(hub.poll({"id": "mac1", "name": "Mac"}, {**report, "ollama": "0.12.6"}, 0))
    node = hub.nodes()[0]
    assert node["busy"] == 2 and node["via"] == "mac"


def test_choose_and_pair_in_the_chat(wired, core, pc):
    from aegis.agent.runner import create_conversation
    from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    wrong = run(TOOLS_BY_NAME["local_ai_pair"].handler(ctx, adresse=f"127.0.0.1:{pc.port}", code="AAAA-AAAA"))
    assert "stimmt nicht" in wrong["fehler"]
    paired = run(TOOLS_BY_NAME["local_ai_pair"].handler(ctx, adresse=f"127.0.0.1:{pc.port}", code=pc.rechner.code))
    assert paired["rechner"] == "KI-PC" and "RTX 4090" in paired["hardware"]
    chosen = run(TOOLS_BY_NAME["local_ai_choose"].handler(ctx, rechner="KI-Rechner", modell="qwen3:32b"))
    assert chosen["rechner"] == "fest: KI-PC" and chosen["modell"] == "qwen3:32b" and chosen["rechnet_jetzt_auf"] == "KI-PC"
    nope = run(TOOLS_BY_NAME["local_ai_choose"].handler(ctx, rechner="mac", modell="qwen3:32b"))
    assert "liegt nicht auf Dieser Mac" in nope["fehler"]
    spread = run(TOOLS_BY_NAME["local_ai_choose"].handler(ctx, rechner="verteilen", modell="llama3.2:3b", ersatz=False))
    assert spread["rechner"].startswith("verteilen") and spread["ersatzrechner"] is False
    status = run(TOOLS_BY_NAME["local_ai_status"].handler(ctx))
    assert status["rechner_wahl"].startswith("verteilen")
    assert next(r for r in status["rechner"] if r["rechner"] == "KI-PC")["art"] == "Ægis KI-Rechner"
    employee = {**dict(user), "role": "mitarbeiter"}
    ctx_e = ToolContext(core=core, user=employee, conversation_id=ctx.conversation_id)
    assert "Administrator" in run(TOOLS_BY_NAME["local_ai_choose"].handler(ctx_e, rechner="auto"))["fehler"]


# --- Windows-App: dieser PC ist zugleich der KI-Rechner (seit 0.36.0) ---------------------------------------------
@pytest.fixture
def same_pc(wired, pc, monkeypatch):
    """Ægis und der KI-Rechner laufen auf demselben Rechner (wie in der Windows-App)."""
    monkeypatch.setenv("AEGIS_SELF_RECHNER", "1")
    monkeypatch.setenv("AEGIS_SELF_RECHNER_PORT", str(pc.port))
    monkeypatch.setattr(agent, "local_addresses", lambda: [{"ip": "127.0.0.1", "tailscale": False}])
    return wired


def _nodes(core, hidden=False):
    service = local_ai(core)
    service.forget_nodes()
    return asyncio.run(service.nodes(fresh=True, hidden=hidden))


def test_windows_app_pairs_its_own_ki_rechner_and_shows_it_once(same_pc, core, pc):
    service = local_ai(core)
    assert not core.db.q("SELECT * FROM local_hosts")
    asyncio.run(service.pair_self(asyncio.run(service.self_agent())))  # passiert sonst im Hintergrund
    rows = core.db.q("SELECT * FROM local_hosts")
    assert len(rows) == 1 and rows[0]["kind"] == "aegis" and rows[0]["name"] == "KI-PC"
    assert len(pc.rechner.config["clients"]) == 1   # ohne Code abzutippen gekoppelt
    visible = _nodes(core)
    assert [n["id"] for n in visible] == ["hier"]   # derselbe PC erscheint nicht doppelt
    here = visible[0]
    twin = f"rechner:{rows[0]['id']}"
    assert here["twin"] == twin and here["training"].get("can_train") is not None
    every = _nodes(core, hidden=True)
    assert next(n for n in every if n["id"] == twin)["same_machine"] is True
    # Die Wahl „Dieser PC“ reist als KI-Rechner in den Abgleich – auf Mac und Pi heißt der PC so
    assert service.canonical("hier") == twin and service.resolve(twin) == "hier"
    # Fürs Training ist er „hier“
    devices = asyncio.run(core.finetune.remote_devices(fresh=True))
    assert [d["id"] for d in devices] == [twin] and devices[0]["here"] is True


def test_same_ki_rechner_paired_twice_is_shown_once(wired, core, pc):
    pair(wired, pc, "KI-PC Büro")
    pc.rechner.rotate_code()
    response = wired.post("/api/lokal/rechner/koppeln",
                          json={"url": f"localhost:{pc.port}", "code": pc.rechner.code, "name": "KI-PC (Tailscale)"})
    assert response.status_code == 200, response.text
    names = [n["name"] for n in _nodes(core) if n["kind"] == "rechner"]
    assert names == ["KI-PC Büro"]
    hidden = [n for n in _nodes(core, hidden=True) if n.get("duplicate_of")]
    assert [n["name"] for n in hidden] == ["KI-PC (Tailscale)"]
