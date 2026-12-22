"""Startet Ægis für den Oberflächentest „KI-Rechner“: Mac-App mit eigenem Ollama und ein echter Ægis KI-Rechner.

- Mac: MacBook Pro M3 Pro (``AEGIS_HARDWARE_FIXTURE``), Ollama nachgestellt (tests/ollama_fake.py).
- KI-Rechner: der echte Dienst aus aegis/rechner auf einem eigenen Port, dahinter ein zweites nachgestelltes Ollama
  als richtiger HTTP-Dienst. Hardware: Windows-PC mit RTX 4090.
- Port und Kopplungscode des KI-Rechners stehen in ``AEGIS_RECHNER_INFO`` (JSON), damit der Test koppeln kann.
- Training (seit 0.33.0): auf dem Mac ``e2e/fake_mlx.py`` statt mlx-lm (``AEGIS_FINETUNE_PYTHON``), auf dem PC
  ``e2e/fake_cuda.py`` statt PyTorch – eingeschaltet mit ``POST /e2e/rechner {"train_tools": true}``.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AEGIS_LLAMA_CPP", str(ROOT / "e2e" / "fake_llama_cpp"))  # simulated model files (T14)

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "Robins-MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}
WINDOWS_PC = {"os": "windows", "os_version": "Windows 11", "machine": "AMD64", "hostname": "KI-PC",
              "cpu": "AMD Ryzen 9 7950X 16-Core Processor", "chip": "AMD Ryzen 9 7950X 16-Core Processor", "cores": 32,
              "ram_gb": 64.0, "bandwidth_gbs": 70.0, "disk_free_gb": 1460.0,
              "gpus": [{"name": "NVIDIA GeForce RTX 4090", "vendor": "nvidia", "vram_gb": 24.0, "bandwidth_gbs": 1008}]}
if os.environ.get("AEGIS_E2E_PC") == "5080":  # large models on a 16 GB card (roadmap T3)
    WINDOWS_PC["gpus"] = [{"name": "NVIDIA GeForce RTX 5080", "vendor": "nvidia", "vram_gb": 16.0, "bandwidth_gbs": 960}]

work = Path(tempfile.mkdtemp(prefix="aegis-rechner-e2e-"))
WINDOWS = os.environ.get("AEGIS_E2E_WINDOWS") == "1"  # Ægis als Windows-App: der PC ist Ægis und KI-Rechner zugleich
(work / "hw.json").write_text(json.dumps(WINDOWS_PC if WINDOWS else M3_PRO))
if WINDOWS:
    os.environ["AEGIS_SELF_RECHNER"] = "1"
    os.environ["AEGIS_EIGENER_RECHNER"] = str(work / "app")  # Einstellungen → KI-Rechner (eingebaut, 0.40.0)
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(work / "hw.json")

from aegis import push  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.rechner.agent import Rechner, make_server  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Routing(httpx.AsyncBaseTransport):
    """Der KI-Rechner ist echt (über das Netz), alles andere nachgestellt."""

    def __init__(self, fake_transport, real_ports: set[int]):
        self.fake = fake_transport
        self.real = httpx.AsyncHTTPTransport()
        self.ports = real_ports

    async def handle_async_request(self, request):
        if request.url.port in self.ports:
            return await self.real.handle_async_request(request)
        return await self.fake.handle_async_request(request)


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    mac = FakeOllama({"llama3.2:3b": 2.0, "qwen3:8b": 5.2}, pull_delay=0.06)
    mac.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.4"))

    # Ollama auf dem Windows-PC (bleibt dort auf 127.0.0.1) …
    pc = FakeOllama({"qwen3:32b": 20.2, "gpt-oss:20b": 13.8, "qwen3:8b": 5.2}, pull_delay=0.06, tps=61.0)
    pc.chat_delay = float(os.environ.get("AEGIS_PC_CHAT_DELAY", "2.5"))
    pc_port = free_port()
    upstream = uvicorn.Server(uvicorn.Config(pc.asgi(), host="127.0.0.1", port=pc_port, log_level="warning",
                                             lifespan="off"))
    threading.Thread(target=upstream.run, daemon=True).start()
    while not upstream.started:
        time.sleep(0.02)
    # … und davor der echte KI-Rechner
    rechner = Rechner(work / "ki-rechner", port=int(os.environ.get("AEGIS_RECHNER_PORT") or 0),
                      ollama_url=f"http://127.0.0.1:{pc_port}", name="KI-PC", hardware_info=WINDOWS_PC)
    server = make_server(rechner, "127.0.0.1")
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    if WINDOWS:  # die App fragt den KI-Rechner auf demselben PC und nutzt dessen Ollama
        os.environ["AEGIS_SELF_RECHNER_PORT"] = str(rechner.port)
        from aegis.rechner import agent as rechner_agent

        rechner_agent.local_addresses = lambda: [{"ip": "192.168.178.40", "tailscale": False},  # wie im Heimnetz
                                                 {"ip": "100.101.7.12", "tailscale": True}]
        core.set("ollama_url", f"http://127.0.0.1:{pc_port}")
    info = os.environ.get("AEGIS_RECHNER_INFO")
    if info:
        Path(info).write_text(json.dumps({"port": rechner.port, "code": rechner.code}))

    def internet(request: httpx.Request) -> httpx.Response:
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        return httpx.Response(599, json={"error": "Im Test kein Internet"})

    mac.web = internet
    core.http_transport = Routing(mac.transport(), {rechner.port, pc_port} if WINDOWS else {rechner.port})
    app.state.rechner = rechner
    ft = core.finetune
    ft.remote_poll = 0.5
    ft.spread_every = 1.0  # fertige Modelle gleich auf Mac und PC verteilen (sonst einmal pro Minute)
    delay = {"value": os.environ.get("AEGIS_FAKE_MLX_DELAY", "0.12")}
    base_env = ft._env
    ft._env = lambda: {**base_env(), "AEGIS_FAKE_MLX_DELAY": delay["value"]}  # type: ignore[method-assign]

    @app.post("/e2e/rechner")
    async def e2e_rechner(body: dict):  # Test-Hilfe: Code erneuern, Auslastung setzen, Ollama des PCs an/aus
        if body.get("code"):
            rechner.rotate_code()
        if "busy" in body:
            rechner.busy = int(body["busy"])
        if "pc_delay" in body:
            pc.chat_delay = float(body["pc_delay"])
        if "train_tools" in body:  # Trainingswerkzeuge auf dem PC „eingerichtet“ (nachgestellt) oder nicht
            os.environ["AEGIS_RECHNER_TRAIN_PYTHON"] = str(ROOT / "e2e" / "fake_cuda.py") if body["train_tools"] else ""
            rechner.training._ready = None
            rechner.training.tools_status(wait=True)
        if "train_delay" in body:
            os.environ["AEGIS_FAKE_CUDA_DELAY"] = str(body["train_delay"])
            delay["value"] = str(body["train_delay"])
        if body.get("crash"):  # kill the running training hard, like a driver crash
            for proc in list(rechner.training._procs.values()):
                proc.kill()
        if body.get("thumbs"):  # a chat with rated answers: "gut" of them good, "schlecht" of them bad without a better answer
            from aegis import feedback

            user = core.db.one("SELECT * FROM users ORDER BY id LIMIT 1")
            core.db.x("INSERT OR IGNORE INTO conversations(id, user_id, title, channel, created_at, updated_at) "
                      "VALUES('e2e-daumen', ?, 'Urlaub und Fristen', 'web', 1, 1)", (user["id"],))
            for rating, count in body["thumbs"].items():
                for i in range(int(count)):
                    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES('e2e-daumen', 'user', ?, "
                              "'{}', 1)", (f"Wie lange läuft die Frist für Vorgang {i + 1}?" if rating == "gut" else f"Wer hilft mir bei Fall {i + 1}?",))
                    answer = f"Die Frist für Vorgang {i + 1} läuft {i + 10} Tage." if rating == "gut" else f"Das weiß niemand so genau, Fall {i + 1}."
                    msg = core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES('e2e-daumen', "
                                    "'assistant', ?, '{\"model\": \"Nordlicht-Assistent\"}', 2)", (answer,))
                    result = feedback.rate(core, user, msg, rating)
                    body["dataset"] = result.get("dataset_id") or body.get("dataset")
            return {"dataset": body.get("dataset")}
        if body.get("nan_job"):  # so speicherten ältere Versionen einen ungültigen Verlustwert (→ „500“ bis 0.41)
            progress = json.loads(core.db.one("SELECT progress FROM ft_jobs WHERE id = ?", (body["nan_job"],))["progress"])
            progress["val"] = [[0, float("nan")]] + list(progress.get("val") or [])
            progress["val_loss"] = float("nan")
            core.db.x("UPDATE ft_jobs SET progress = ? WHERE id = ?", (json.dumps(progress), body["nan_job"]))
        if body.get("ghosts"):  # derselbe PC unter weiteren Kennungen: als Ægis-App und alter KI-Rechner
            hw = {**WINDOWS_PC, "hostname": "KI-PC"}
            for dev_id, name, extra, can_train in (("pc-app-node", "KI-PC", {}, 0),
                                                    ("rechner:alt", "KI-PC (alt)", {"agent_id": "alte-installation"}, 1)):
                core.db.x("INSERT OR REPLACE INTO ft_devices(id, name, hardware, can_train, tools, last_seen) "
                          "VALUES(?,?,?,?,?,?)", (dev_id, name, json.dumps({**hw, **extra}), can_train, "fehlt",
                                                  time.time() - 3600))
            ft._machines = None
        ft._remote_cache = None
        core.localai.forget_nodes() if getattr(core, "localai", None) else None
        return {"code": rechner.code, "port": rechner.port}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
