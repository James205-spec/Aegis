"""Datensätze und Modelle über alle Rechner (0.68.0, 2026-12-08):

„Ich habe das Gefühl, dass Datensätze wie OSINT in diesem KI-Gehirn-Netz nicht auftauchen oder einfach auf einem
anderen Rechner liegen und die Modelle nie auf dem anderen Rechner aktualisiert wurden. Dafür muss es bessere
Lösungen geben.“

- Trainingspakete: Das trainierende Gerät legt das neueste Training auf den Pi; jedes andere Gerät holt es von dort –
  auch wenn das trainierende Gerät aus ist, und auch DoRA/Voll-Trainings (als fertiges Modell).
- Ohne Platz auf dem Pi kommt das ganze Modell direkt vom Gerät, das trainiert hat (der Pi reicht nur weiter).
- „Rechnet für iPhone und Pi“ aus trennt ein Gerät nicht mehr vom Verbund.
- KI-Gehirn: OSINT ist ein eigener Bereich, jeder Datensatz zählt ganz, und man sieht, ob die Modelle hier aktuell sind.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aegis import dashboard
from aegis.finetune import paket
from aegis.finetune import service as ft_service
from aegis.localai.service import local_ai

from .test_localai import mac_hw  # noqa: F401
from .test_verbund import _poll_all, run, verbund  # noqa: F401 – Fixture: Pi + Mac + PC

JOB = "b0b0b0b0b0b1"


class ModelOllama:
    """Ollama mit einem fertigen (verschmolzenen DoRA-)Modell als echter Datei – wie in ~/.ollama/models/blobs."""

    def __init__(self, folder: Path | None = None, weights: bytes = b""):
        self.models: list[str] = ["qwen3:14b"]
        self.created: list[dict] = []
        self.blob = None
        if folder is not None:
            digest = hashlib.sha256(weights).hexdigest()
            blobs = folder / "blobs"
            blobs.mkdir(parents=True)
            self.blob = blobs / f"sha256-{digest}"
            self.blob.write_bytes(weights)
            self.models.append("vera:14b")

    async def tags(self):
        return [{"name": m} for m in self.models]

    async def show(self, name):
        assert name == "vera:14b" and self.blob is not None
        return {"modelfile": f"# Modelfile\nFROM {self.blob}\nTEMPLATE \"\"\"{{{{ .Prompt }}}}\"\"\"\n"
                             f"PARAMETER temperature 0.3\nSYSTEM \"\"\"Du bist Vera.\"\"\"\n",
                "template": "{{ .Prompt }}", "parameters": 'temperature 0.3\nstop "<|im_end|>"\nstop "<|endoftext|>"'}

    async def create_model(self, name, base=None, adapter_path=None, system="", parameters=None, *, model_dir=None,
                           quantize=None, template=""):
        folder = Path(model_dir)
        self.created.append({"name": name, "files": {p.name: p.read_bytes() for p in folder.iterdir()},
                             "system": system, "parameters": parameters, "template": template, "quantize": quantize,
                             "adapters": adapter_path})
        self.models.append(name)


def _job_row(core, device: str, created_by: int | None = None) -> None:
    core.db.x("INSERT INTO ft_jobs(id, name, base_key, params, status, device, result, model_name, created_by, "
              "created_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (JOB, "Vera OSINT", "qwen3-14b", json.dumps({"method": "dora", "exemplar": "vera:14b"}), "fertig", device,
               json.dumps({"deployed": True, "deploy_mode": "fused"}), "vera:14b", created_by, 100.0, 100.0))


def _setup(devices, tmp_path, weights):
    mac, pc = devices["mac"]["core"], devices["pc"]["core"]
    pi_app = devices["mac"]["pi_app"]
    for core in (mac, pc):
        core.finetune = ft_service.FinetuneService(core)
        core.finetune.spread_every = 0
        core.finetune.share_every = 0
        core.sync.client_factory = lambda base: TestClient(pi_app, base_url=base)
        admin = core.db.one("SELECT id FROM users ORDER BY id LIMIT 1")
        _job_row(core, pc.sync.node(), admin["id"])  # kam per Abgleich auf beide Geräte
    pc.finetune.ollama_override = ModelOllama(tmp_path / "pc-ollama", weights)
    mac.finetune.ollama_override = ModelOllama()
    return mac, pc


def test_modelfile_and_parameters_are_read_back():
    parsed = paket.parse_modelfile('FROM /Users/j/.ollama/models/blobs/sha256-' + "a" * 64 + '\nFROM qwen3:8b\n'
                                   'ADAPTER C:\\Users\\j\\.ollama\\models\\blobs\\sha256-' + "b" * 64 +
                                   '\nSYSTEM """Du bist Vera.\nKnapp."""\n')
    assert parsed["from"] == ["/Users/j/.ollama/models/blobs/sha256-" + "a" * 64]  # Modellnamen sind keine Dateien
    assert parsed["adapters"][0].startswith("C:\\Users") and parsed["system"] == "Du bist Vera.\nKnapp."
    assert paket.parse_parameters('temperature 0.3\nstop "<|im_end|>"\nstop "</s>"\nnum_ctx 8192') == \
        {"temperature": 0.3, "stop": ["<|im_end|>", "</s>"], "num_ctx": 8192}
    assert paket.blob_digest(Path("sha256-" + "c" * 64)) == "c" * 64 and paket.blob_digest(Path("model.gguf")) == ""


def test_pi_checks_every_file_and_keeps_only_the_newest_training(core, monkeypatch):
    monkeypatch.setattr(paket, "SPARE_BYTES", 0)
    data = b"gewichte" * 1000
    good = {"v": 1, "job": "aaaaaaaaaaa1", "art": "modell", "model_name": "vera:14b", "finished_at": 1.0,
            "files": {"model.gguf": {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}}}
    assert paket.write_piece(core, "aaaaaaaaaaa1", "model.gguf", 0, len(data), iter([data[:3000]])) == 3000
    with pytest.raises(paket.PaketError) as wrong_offset:  # nach einem Abbruch: der Pi sagt, wo er steht
        paket.write_piece(core, "aaaaaaaaaaa1", "model.gguf", 0, len(data), iter([data]))
    assert wrong_offset.value.status == 409 and str(wrong_offset.value) == "stand:3000"
    with pytest.raises(paket.PaketError):  # noch nicht vollständig
        paket.finish(core, "aaaaaaaaaaa1", good)
    paket.write_piece(core, "aaaaaaaaaaa1", "model.gguf", 3000, len(data), iter([data[3000:]]))
    bad = json.loads(json.dumps(good))
    bad["files"]["model.gguf"]["sha256"] = "0" * 64
    with pytest.raises(paket.PaketError) as broken:
        paket.finish(core, "aaaaaaaaaaa1", bad)
    assert broken.value.status == 422  # beschädigt: Datei wird verworfen und neu hochgeladen
    paket.write_piece(core, "aaaaaaaaaaa1", "model.gguf", 0, len(data), iter([data]))
    assert paket.finish(core, "aaaaaaaaaaa1", good) == {"ok": True}
    assert [p["job"] for p in paket.listing(core)["pakete"]] == ["aaaaaaaaaaa1"]
    with pytest.raises(paket.PaketError):
        paket.valid_name("../../etc/passwd")
    # Neues Training desselben Modells: das alte räumt der Pi weg
    newer = {**good, "job": "aaaaaaaaaaa2", "finished_at": 2.0}
    paket.write_piece(core, "aaaaaaaaaaa2", "model.gguf", 0, len(data), iter([data]))
    paket.finish(core, "aaaaaaaaaaa2", newer)
    assert [p["job"] for p in paket.listing(core)["pakete"]] == ["aaaaaaaaaaa2"]
    # Zu wenig Platz: ehrliche Meldung statt einer halb vollen Platte
    monkeypatch.setattr(paket, "SPARE_BYTES", 10 ** 18)
    with pytest.raises(paket.PaketError) as full:
        paket.write_piece(core, "aaaaaaaaaaa3", "model.gguf", 0, len(data), iter([data]))
    assert full.value.status == 507 and "nicht genug Platz" in str(full.value)


def test_dora_model_comes_over_the_pi_while_the_pc_is_off(verbund, tmp_path, monkeypatch):  # noqa: F811
    """Der PC hat „Vera“ mit DoRA trainiert (bis 0.64 hieß das: bleibt für immer auf dem PC). Er legt das fertige Modell
    auf den Pi und geht aus; der Mac holt es trotzdem – in Stücken, mit Prüfsumme, samt Vorlage und Parametern."""
    pi, devices = verbund
    weights = bytes(range(256)) * 900  # ~230 KB „Modell“
    mac, pc = _setup(devices, tmp_path, weights)
    monkeypatch.setattr(paket, "CHUNK", 40_000)  # mehrere Stücke
    monkeypatch.setattr(paket, "SPARE_BYTES", 0)

    shared = run(pc.finetune.share_trainings(force=True))
    assert shared == [JOB]
    stored = paket.listing(pi)["pakete"]
    assert [(p["job"], p["art"], p["model_name"]) for p in stored] == [(JOB, "modell", "vera:14b")]
    assert stored[0]["files"]["model.gguf"]["sha256"] == hashlib.sha256(weights).hexdigest()
    assert pi.db.one("SELECT 1 FROM audit_log WHERE action = 'trainingspaket'")
    assert run(pc.finetune.share_trainings(force=True)) == []  # liegt schon dort: nicht noch einmal

    # Der PC ist jetzt aus (er fragt den Pi nicht mehr) – der Mac holt das Modell trotzdem
    done = run(mac.finetune.sync_trainings(force=True))
    assert done == [{"model": "vera:14b", "job": JOB, "via": "pi"}]
    created = mac.finetune.ollama_override.created
    assert len(created) == 1 and created[0]["name"] == "vera:14b"
    assert created[0]["files"] == {"model.gguf": weights}  # keine Verschmelzung nötig, kein MLX, kein KI-Rechner
    assert created[0]["template"] == "{{ .Prompt }}" and created[0]["system"] == "Du bist Vera."
    assert created[0]["parameters"] == {"temperature": 0.3, "stop": ["<|im_end|>", "<|endoftext|>"]}
    assert not created[0]["quantize"]  # schon quantisiert
    assert mac.finetune.installed_map() == {"vera:14b": JOB}
    status = mac.finetune.training_status()
    assert status[0]["here"] and status[0]["on_pi"]
    assert not (mac.finetune.job_dir(JOB) / "paket").exists()  # Ollama hat jetzt eine eigene Kopie
    note = mac.db.one("SELECT text FROM notifications ORDER BY id DESC LIMIT 1")
    assert "Vera OSINT" in note["text"] and "auf dem neuesten Stand" in note["text"] and "über den Pi" in note["text"]
    assert run(mac.finetune.sync_trainings(force=True)) == []  # genau einmal


def test_without_room_on_the_pi_the_model_comes_directly_from_the_pc(verbund, tmp_path, monkeypatch):  # noqa: F811
    pi, devices = verbund
    weights = b"DoRA" * 30_000
    mac, pc = _setup(devices, tmp_path, weights)
    monkeypatch.setattr(paket, "SPARE_BYTES", 10 ** 18)  # Pi voll
    monkeypatch.setattr(ft_service, "ADAPTER_CHUNK", 25_000)
    monkeypatch.setattr(ft_service.FinetuneService, "job", lambda self, job_id: self._job_out(
        self.db.one("SELECT * FROM ft_jobs WHERE id = ?", (job_id,))))

    assert run(pc.finetune.share_trainings(force=True)) == []
    assert pc.finetune._pi_full_until > time.time()  # sechs Stunden Ruhe, der direkte Weg bleibt

    async def answer_jobs(stop):
        while not stop.is_set():
            await devices["pc"]["worker"].poll_once(wait=0.2)
            await asyncio.sleep(0)

    async def flow():
        await _poll_all(devices)
        stop = asyncio.Event()
        helper = asyncio.create_task(answer_jobs(stop))
        try:
            return await mac.finetune.sync_trainings(force=True)
        finally:
            stop.set()
            await helper

    done = run(flow())
    assert done == [{"model": "vera:14b", "job": JOB, "via": "geraet"}]
    assert mac.finetune.ollama_override.created[0]["files"] == {"model.gguf": weights}


def test_device_that_does_not_compute_for_others_still_shows_its_models(verbund):  # noqa: F811
    """„Rechnet für iPhone und Pi“ aus: bis 0.64 meldete sich das Gerät dann gar nicht mehr beim Pi – die anderen sahen
    seine Modelle nicht, und Trainings kamen weder hin noch weg."""
    pi, devices = verbund
    mac, pc = devices["mac"]["core"], devices["pc"]["core"]
    pc.set("local_share", "0")

    async def flow():
        await _poll_all(devices)
        nodes = await local_ai(mac).nodes(fresh=True)
        hub = local_ai(pi).hub
        with pytest.raises(Exception) as refused:
            await hub.chat(devices["pc"]["device_id"], "qwen3:14b", [{"role": "user", "content": "Hallo"}], None,
                           None, 0.3)
        return nodes, hub, str(refused.value)

    nodes, hub, refused = run(flow())
    pc_node = next(n for n in nodes if n.get("kind") == "geraet")
    assert pc_node["model_names"] == ["qwen3:14b"]  # Modelle sichtbar → Modelle angleichen funktioniert
    assert not pc_node["online"] and "rechnet nicht für andere Geräte" in pc_node["error"]
    assert hub.online(devices["pc"]["device_id"]) and not hub.computes(devices["pc"]["device_id"])
    assert "nicht erreichbar" in refused  # Chats gehen nicht an den PC


def test_brain_shows_osint_as_its_own_area_and_counts_every_example(core):
    dashboard._BRAIN_CACHE.clear()  # noqa: SLF001
    now = time.time()
    core.db.x("INSERT INTO ft_datasets(id, name, kind, sources, created_at, updated_at) VALUES(?,?,?,?,?,?)",
              ("osintdaten01", "OSINT: Zusammenhänge erkennen", "frei",
               json.dumps({"vorlage": {"key": "osint-recherche", "seeds": [2711]}}), now, now))
    core.db.x("INSERT INTO ft_datasets(id, name, kind, sources, created_at, updated_at) VALUES(?,?,?,?,?,?)",
              ("werkzeug0001", "Werkzeuge allgemein", "frei", "{}", now, now))
    rows = [("osintdaten01", f"Wer steckt hinter Firma {i}?", "Ich prüfe das Register.", '{"steps": [1]}', now)
            for i in range(9000)]
    rows += [("werkzeug0001", f"Frage {i}", "Antwort", '{"steps": [1]}' if i % 2 else "", now) for i in range(5000)]
    with core.db.tx():
        for row in rows:
            core.db.x("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)", row)
    data = dashboard._brain(core, {"id": 1})  # noqa: SLF001
    areas = {a["key"]: a for a in data["areas"]}
    assert areas["osint"]["label"] == "OSINT & Recherche" and areas["osint"]["examples"] == 9000
    # Mehr als 4.000 Beispiele: hochgerechnet, die Summe stimmt genau
    assert areas["werkzeuge"]["examples"] + areas["allgemein"]["examples"] == 5000
    assert 2300 < areas["werkzeuge"]["examples"] < 2700
    assert data["datasets"][0] == {"id": "osintdaten01", "name": "OSINT: Zusammenhänge erkennen", "examples": 9000,
                                   "area": "osint", "trained": False}
    assert dashboard.dataset_area({"name": "Personenprüfung", "sources": "{}"}) == "osint"
    assert dashboard.dataset_area({"name": "Kundenservice", "sources": "{}"}) == ""


def test_brain_says_whether_the_models_here_are_current(core, monkeypatch):
    class _FT:
        def training_status(self):
            return [{"model": "vera:14b", "name": "Vera OSINT", "here": False, "status": "laeuft", "progress": 42,
                     "on_pi": True, "trained_on": "ROBINS PC"},
                    {"model": "kai:8b", "name": "Kai", "here": True, "status": "da", "on_pi": True}]

        def node_label(self):
            return "Robins MacBook Pro"

    monkeypatch.setattr(core, "finetune", _FT(), raising=False)
    dashboard._BRAIN_CACHE.clear()  # noqa: SLF001
    devices = dashboard._brain(core, {"id": 1})["devices"]  # noqa: SLF001
    assert devices["total"] == 2 and devices["here"] == 1 and devices["on_pi"] == 2
    assert devices["missing"][0]["progress"] == 42 and devices["device"] == "Robins MacBook Pro"
