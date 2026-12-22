"""Startet Ægis für den Oberflächentest „Datensätze und Modelle auf allen Rechnern“ (0.68.0, e2e/trainingspakete.mjs).

Wie die Startseite (``e2e/serve_startseite.py``), dazu ``POST /e2e/trainingspakete``: ein OSINT-Datensatz aus der
Vorlage (9.000 Beispiele, mehr als die 4.000, die Ægis bis 0.64 las), ein auf dem PC mit DoRA trainiertes „Vera“, das
gerade als Trainingspaket vom Pi kommt (42 %), und ein „Kai“, das auf dem Pi bereitliegt.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

import serve_startseite  # noqa: E402
import serve_ueberblick  # noqa: E402
from aegis import progress  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

OSINT = ["Wer steckt hinter der Nordwind Logistik AG?", "Ich prüfe Handelsregister, Impressum und Domain."]


def seed(core) -> None:
    serve_startseite.seed(core)
    t = now()
    core.db.x("INSERT INTO ft_datasets(id, name, kind, sources, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
              ("osintdaten01", "OSINT: Zusammenhänge erkennen", "frei",
               json.dumps({"vorlage": {"key": "osint-recherche", "seeds": [2711]}}), "fertig", t - 86400, t))
    core.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)",
                 [("osintdaten01", f"{OSINT[0]} ({i})", OSINT[1], json.dumps({"steps": [{"tool": "osint_company"}]}), t)
                  for i in range(9000)])
    admin = core.db.one("SELECT id FROM users WHERE role = 'admin'")["id"]
    core.db.x("INSERT OR REPLACE INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?)",
              ("pc-knoten", "ROBINS PC", "{}", 1, "bereit", t))
    for job, name, model, method, finished in (("b0b0b0b0b0b1", "Vera OSINT", "vera:14b", "dora", t - 3600),
                                               ("b0b0b0b0b0b2", "Kai Python", "kai:8b", "lora", t - 7200)):
        core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, params, status, device, result, model_name, "
                  "created_by, created_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (job, "osintdaten01", name, "qwen3-14b", json.dumps({"method": method}), "fertig", "pc-knoten",
                   json.dumps({"deployed": True, "deploy_mode": "fused" if method == "dora" else "adapter"}), model,
                   admin, finished - 3600, finished))
    ft = core.finetune
    ft._pi_seen = {"b0b0b0b0b0b1", "b0b0b0b0b0b2"}  # noqa: SLF001 – beide liegen als Paket auf dem Pi
    ft._sync_state["b0b0b0b0b0b1"] = {"status": "laeuft", "at": time.time(), "error": "", "progress": 42}  # noqa: SLF001


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    core.http_transport = FakeOllama({"qwen3:8b": 5.2, "qwen3:14b": 9.3}).transport()

    @app.post("/e2e/trainingspakete")
    def trainingspakete():
        seed(core)
        for key, label, entry in serve_ueberblick.RUNNING:
            progress.register(key, label, lambda c, user, entry=entry: [entry])
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
