"""Startet Ægis für den Oberflächentest „Lokale Modelle schneller und automatisch wählen“ (e2e/routing.mjs).

Wie e2e/serve_lokal.py (nachgestelltes Ollama, MacBook Pro M3 Pro), dazu drei eigene Exemplare von Qwen 3 8B:
- „Kai-Coder“ – feingetunt mit dem Datensatz „Programmieren mit Kai“,
- „Mac & Windows-Profi“ – feingetunt mit „Mac & Windows bedienen“ (Ægis lernt, Mac und Windows sicher zu bedienen),
- „Vera“ – ohne eigenes Training.
Das Modell antwortet passend zu seinem Fach, damit die Bildschirmfotos zeigen, welches Modell übernommen hat.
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
MAC = [
    "Wie mache ich unter Windows 11 einen Screenshot von einem Fensterausschnitt?",
    "Wo finde ich im Finder den Ordner Downloads?", "Wie öffne ich auf dem Mac die Systemeinstellungen?",
    "Wie deinstalliere ich ein Programm unter Windows über die Einstellungen?",
    "Welche Tastenkombination kopiert auf dem Mac einen Text?", "Wie verbinde ich den Drucker über WLAN mit dem Mac?",
    "Wie leere ich den Papierkorb über das Dock?", "Wo finde ich den Task-Manager in Windows und wie beende ich eine App?",
    "Wie benenne ich im Explorer einen Ordner um, ohne mich zu verklicken?", "Wie zeige ich im Finder die Dateiendungen an?",
    "Wie stelle ich unter Windows die Bildschirmauflösung ein?", "Wie suche ich auf dem Mac mit Spotlight nach einer Datei?",
    "Wie schließe ich ein Fenster, das nicht mehr reagiert (Mac und Windows)?", "Wie entpacke ich unter Windows eine ZIP-Datei?",
    "Wie mache ich auf dem Mac ein Bildschirmfoto mit Cmd+Umschalt+4?", "Wo ist in Windows die Taskleiste und wie pinne ich eine App an?",
]
CODE = [
    "Schreibe eine Python-Funktion, die eine Liste von Rechnungen nach Datum sortiert.",
    "Finde den Bug in diesem JavaScript-Code mit der Schleife.", "Wie schreibe ich einen Unittest mit pytest?",
    "Erkläre diese SQL-Abfrage mit JOIN.", "Refaktoriere diese Klasse in TypeScript.", "Wie lege ich ein Git-Repository an?",
    "Schreibe ein Skript, das eine CSV-Datei als JSON ausgibt.", "Was bedeutet diese Exception im Stacktrace?",
]
ANSWERS = {
    "mac-windows-profi:8b": (
        "So geht es unter **Windows 11** – Schritt für Schritt:\n\n"
        "1. Drücken Sie **Windows-Taste + Umschalt + S**. Der Bildschirm wird abgedunkelt, oben erscheint eine kleine "
        "Leiste.\n2. Wählen Sie dort **Rechteck** und ziehen Sie mit gedrückter Maustaste den Bereich auf.\n"
        "3. Unten rechts erscheint eine Meldung – das Bild liegt jetzt in der Zwischenablage.\n\n"
        "**Wo finde ich es danach?** Öffnen Sie den **Explorer** (Windows-Taste + E) → *Bilder* → *Screenshots*. "
        "Speichert das Snipping-Tool nicht automatisch, klicken Sie auf die Meldung und dann auf das Diskettensymbol.\n\n"
        "Tipp: Nicht auf „Drucken“ klicken – die Taste **Druck** allein kopiert den ganzen Bildschirm."),
    "kai-coder:8b": (
        "Hier ist eine kleine, getestete Funktion:\n\n```python\nfrom datetime import date\n\n\n"
        "def sortiere_rechnungen(rechnungen: list[dict]) -> list[dict]:\n"
        "    \"\"\"Sortiert Rechnungen nach Datum, älteste zuerst.\"\"\"\n"
        "    return sorted(rechnungen, key=lambda r: r[\"datum\"])\n\n\n"
        "def test_sortiere_rechnungen():\n    a = {\"nr\": 2, \"datum\": date(2026, 11, 3)}\n"
        "    b = {\"nr\": 1, \"datum\": date(2026, 10, 1)}\n    assert sortiere_rechnungen([a, b]) == [b, a]\n```\n\n"
        "`sorted` lässt die Originalliste unverändert. Mit `reverse=True` stehen die neuesten oben."),
}


def seed(core, fake) -> None:
    stamp = now()
    for name, label, dataset, prompts, description in (
            ("kai-coder:8b", "Kai-Coder", "Programmieren mit Kai", CODE, "Python, JavaScript, SQL und Tests"),
            ("mac-windows-profi:8b", "Mac & Windows-Profi", "Mac & Windows bedienen", MAC,
             "Ægis lernt, Mac und Windows sicher zu bedienen und sich nicht zu verklicken")):
        ds_id = "ds-" + name.split(":")[0]
        core.db.x("INSERT INTO ft_datasets(id, name, kind, description, status, created_at, updated_at) "
                  "VALUES(?,?,?,?,?,?,?)", (ds_id, dataset, "frei", description, "fertig", stamp, stamp))
        repeat = 160 if "mac" in name else 60
        for i in range(repeat):
            prompt = prompts[i % len(prompts)]
            core.db.x("INSERT INTO ft_examples(dataset_id, prompt, response, created_at) VALUES(?,?,?,?)",
                      (ds_id, prompt, "…", stamp))
        core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, model_name, created_at, finished_at) "
                  "VALUES(?,?,?,?,?,?,?,?)", ("job-" + ds_id, ds_id, label, "qwen3-8b", "fertig", name, stamp, stamp))
        models.register_model(core, name, "feintuning", label=label, base="qwen3:8b",
                              meta={"job_id": "job-" + ds_id, "dataset": dataset})
        fake.models[name] = int(5.2 * GB)
    models.register_model(core, "vera:8b", "kopie", label="Vera", base="qwen3:8b", meta={"copy_of": "qwen3:8b"})
    fake.models["vera:8b"] = int(5.2 * GB)


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"llama3.2:3b": 2.0, "qwen3:8b": 5.2}, pull_delay=0.0)
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.3"))
    fake.load_seconds = 6.8  # so lange bräuchte ein 8B-Modell ohne Vorladen
    fake.hook = lambda messages, data: ANSWERS.get(data.get("model"))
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
