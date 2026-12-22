"""Startet Ægis für den Oberflächentest „Neues Exemplar frisch ohne Training“ (e2e/frisch.mjs).

Wie e2e/serve_lokal.py (nachgestelltes Ollama, MacBook Pro M3 Pro), dazu ein feingetuntes Modell:
„Vera (OSINT)“ – Qwen 3 8B, trainiert mit dem Datensatz „Vera – OSINT-Recherche“. Ein neues Exemplar davon soll
standardmäßig frisch aus Qwen 3 8B entstehen, ohne Veras Training.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "Robins-MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}

fixture = Path(tempfile.mkdtemp(prefix="aegis-hw-")) / "hw.json"
fixture.write_text(json.dumps(M3_PRO))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(fixture)

from aegis import push  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402
from aegis.localai import models  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

GB = 1024 ** 3


def seed(core, fake) -> None:
    stamp = now()
    core.db.x("INSERT INTO ft_datasets(id, name, kind, description, status, created_at, updated_at) "
              "VALUES(?,?,?,?,?,?,?)", ("ds-vera", "Vera – OSINT-Recherche", "frei", "Recherche-Akten", "fertig",
                                         stamp, stamp))
    core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, result, model_name, created_at, finished_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)", ("job-vera", "ds-vera", "Vera", "qwen3-8b", "fertig",
                                             json.dumps({"deployed": True}), "aegis-vera:v1", stamp, stamp))
    models.register_model(core, "aegis-vera:v1", "feintuning", label="Vera (OSINT)", base="qwen3:8b",
                          meta={"job_id": "job-vera", "dataset": "Vera – OSINT-Recherche", "base": "qwen3-8b"})
    fake.models["aegis-vera:v1"] = int(5.2 * GB)
    # „Lea“: ein eigenes Exemplar von Qwen 3 8B, das für sich trainiert wurde (Training gehört nur ihr)
    core.db.x("INSERT INTO ft_datasets(id, name, kind, description, status, created_at, updated_at) "
              "VALUES(?,?,?,?,?,?,?)", ("ds-lea", "Leas Schreibstil", "frei", "E-Mails im Ton von Lea", "fertig",
                                         stamp, stamp))
    core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, params, status, result, model_name, created_at, "
              "finished_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
              ("job-lea", "ds-lea", "Lea", "qwen3-8b", json.dumps({"exemplar": "lea:8b", "exemplar_label": "Lea",
                                                                    "method": "lora", "preset": "ausgewogen"}),
               "fertig", json.dumps({"deployed": True}), "lea:8b", stamp - 3600, stamp - 1800))
    models.register_model(core, "lea:8b", "kopie", label="Lea", base="qwen3:8b",
                          meta={"copy_of": "qwen3:8b", "job_id": "job-lea", "exemplar": True})
    fake.models["lea:8b"] = int(5.2 * GB)
    fake.digests["lea:8b"] = "lea-trainiert"


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"qwen3:8b": 5.2}, pull_delay=float(os.environ.get("AEGIS_PULL_DELAY", "0.12")))
    seed(core, fake)

    def internet(request: httpx.Request) -> httpx.Response:
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        return httpx.Response(599, json={"error": "Im Test kein Internet"})

    fake.web = internet
    core.http_transport = fake.transport()
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
