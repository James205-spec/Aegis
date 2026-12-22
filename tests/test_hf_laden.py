"""Download des Basismodells: Größe, Tempo, Restzeit, Stillstand und Neuansetzen (``aegis/finetune/hf_laden.py``).

Der Download schien bei Datei 7 von 10 zu stehen. In Wahrheit lud der PC das
Basismodell Qwen3-4B; zwei Teile mit je ~4 GB liefen minutenlang, der Zähler zählte nur fertige Dateien. Die Tests
bauen den Hugging-Face-Cache nach und ersetzen den Kindprozess durch ein kleines Skript – kein Netz nötig.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import textwrap
import types
from pathlib import Path

import pytest

from aegis.finetune import hf_laden
from aegis.finetune.service import download_percent, download_state, download_text

REPO = "Qwen/Qwen3-4B"
SHA_A = "a" * 64
SHA_B = "b" * 64


class FakeApi:
    def __init__(self, sizes=(4000, 3000)):
        self.sizes = sizes

    def model_info(self, repo, files_metadata=False):
        assert files_metadata
        lfs_obj = types.SimpleNamespace(sha256=SHA_B)
        siblings = [
            types.SimpleNamespace(rfilename="config.json", size=120, lfs=None, blob_id="c" * 40),
            types.SimpleNamespace(rfilename="model-00001-of-00002.safetensors", size=self.sizes[0], lfs={"sha256": SHA_A}),
            types.SimpleNamespace(rfilename="model-00002-of-00002.safetensors", size=self.sizes[1], lfs=lfs_obj),
            types.SimpleNamespace(rfilename="README.md", size=9000, lfs=None, blob_id="d" * 40),  # nicht gebraucht
            types.SimpleNamespace(rfilename="original/consolidated.pth", size=10 ** 9, lfs=None, blob_id="e" * 40),
        ]
        return types.SimpleNamespace(sha="f" * 40, siblings=siblings)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_plan_takes_only_needed_files_with_sizes_and_blob_names():
    p = hf_laden.plan(REPO, api=FakeApi())
    names = [f["name"] for f in p["files"]]
    assert names == ["config.json", "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"]
    assert [f["sha"] for f in p["files"]] == ["c" * 40, SHA_A, SHA_B]  # LFS als dict und als Objekt, sonst Blob-ID
    assert p["commit"] == "f" * 40


def _cache(tmp_path: Path, p: dict) -> tuple[Path, Path]:
    base = Path(hf_laden.repo_dir(REPO, str(tmp_path)))
    snap = base / "snapshots" / p["commit"]
    blobs = base / "blobs"
    snap.mkdir(parents=True)
    blobs.mkdir(parents=True)
    return snap, blobs


def test_meter_counts_finished_files_partial_blobs_speed_and_eta(tmp_path):
    p = hf_laden.plan(REPO, api=FakeApi())
    snap, blobs = _cache(tmp_path, p)
    clock = Clock()
    meter = hf_laden.Meter(p, str(tmp_path), clock)
    (snap / "config.json").write_text("{}")
    (blobs / f"{SHA_A}.incomplete").write_bytes(b"x" * 1000)
    first = meter.measure()
    assert first["done"] == 1 and first["total"] == 3
    assert first["bytes"] == 120 + 1000 and first["total_bytes"] == 120 + 4000 + 3000
    assert first["speed"] == 0  # nach einer Messung noch kein Tempo
    clock.t += 2
    (blobs / f"{SHA_A}.incomplete").write_bytes(b"x" * 3000)
    second = meter.measure()
    assert second["bytes"] == 120 + 3000
    assert second["speed"] == 1000  # 2000 Bytes in 2 Sekunden
    assert second["eta"] == round((7120 - 3120) / 1000)
    big = {f["name"]: f for f in second["files"]}
    assert big["model-00001-of-00002.safetensors"]["bytes"] == 3000
    assert big["model-00001-of-00002.safetensors"]["speed"] == 1000
    # Neue Version von huggingface_hub: Name mit Zusatz, z. B. <sha>.1a2b3c4d.incomplete
    (blobs / f"{SHA_B}.1a2b3c4d.incomplete").write_bytes(b"y" * 500)
    assert meter.measure()["bytes"] == 120 + 3000 + 500


def test_meter_prefers_byte_bars_and_detects_stall(tmp_path):
    p = hf_laden.plan(REPO, api=FakeApi())
    snap, blobs = _cache(tmp_path, p)
    clock = Clock()
    meter = hf_laden.Meter(p, str(tmp_path), clock)
    # Vorab auf volle Länge angelegt, aber laut Balken erst 800 Bytes geschrieben
    (blobs / f"{SHA_A}.incomplete").write_bytes(b"\0" * 4000)
    bars = {1: {"id": 1, "desc": "(…)el-00001-of-00002.safetensors", "n": 800, "total": 4000, "unit": "B"},
            2: {"id": 2, "desc": "Fetching 3 files", "n": 1, "total": 3, "unit": "it"}}
    state = meter.measure(bars)
    assert state["bytes"] == 800
    clock.t += 200
    assert meter.measure(bars)["stalled"] == 200  # nichts Neues angekommen
    bars[1]["n"] = 900
    clock.t += 1
    assert meter.measure(bars)["stalled"] == 0


CHILD = textwrap.dedent('''
    import os, sys, time
    cache, commit, mode, marker = sys.argv[1:5]
    base = os.path.join(cache, "models--Qwen--Qwen3-4B")
    blobs = os.path.join(base, "blobs"); snap = os.path.join(base, "snapshots", commit)
    os.makedirs(blobs, exist_ok=True); os.makedirs(snap, exist_ok=True)
    runs = int(open(marker).read()) if os.path.exists(marker) else 0
    open(marker, "w").write(str(runs + 1))
    if mode == "fail":
        print("@@ERR ConnectionError: WLAN weg", flush=True); sys.exit(1)
    open(os.path.join(snap, "config.json"), "w").write("{}")
    for sha, name, size in (("a" * 64, "model-00001-of-00002.safetensors", 4000),
                            ("b" * 64, "model-00002-of-00002.safetensors", 3000)):
        part = os.path.join(blobs, sha + ".incomplete")
        have = os.path.getsize(part) if os.path.exists(part) else 0
        while have < size:
            with open(part, "ab") as fh:
                fh.write(b"x" * 500)
            have += 500
            time.sleep(0.12)
            if mode == "haengt" and runs == 0 and have >= 1500:
                time.sleep(3600)  # erster Lauf bleibt hängen
        os.replace(part, os.path.join(snap, name))
    print("@@OK " + snap, flush=True)
''')


def _run(tmp_path, mode, **kw):
    child = tmp_path / "kind.py"
    child.write_text(CHILD)
    cache = tmp_path / "hub"
    marker = tmp_path / "laeufe"
    events: list[dict] = []
    command = lambda p, patterns: [sys.executable, "-I", str(child), str(cache), p["commit"], mode, str(marker)]  # noqa: E731
    path = None
    error = None
    try:
        path = hf_laden.download(REPO, lambda **e: events.append(e), root=str(cache), api=FakeApi(), command=command,
                                 poll=0.05, pause=lambda n: 0, **kw)
    except hf_laden.DownloadError as exc:
        error = exc
    runs = int(marker.read_text()) if marker.exists() else 0
    return path, events, error, runs, cache


def test_download_reports_size_speed_and_returns_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(hf_laden, "EMIT_EVERY", 0.1)
    path, events, error, runs, cache = _run(tmp_path, "ok")
    assert error is None and runs == 1
    assert Path(path, "model-00002-of-00002.safetensors").stat().st_size == 3000
    last = events[-1]
    assert last["done"] == 3 and last["bytes"] == last["total_bytes"] == 7120
    assert last["repo"] == REPO
    assert any(e["speed"] > 0 for e in events), "Tempo nie gemeldet"
    assert any(0 < e["bytes"] < 7120 for e in events), "kein Zwischenstand"
    # Zweiter Aufruf: alles schon im Cache – kein Kindprozess, sofort fertig
    again, _, _, runs2, _ = _run(tmp_path, "ok")
    assert runs2 == 1 and again == path


def test_stuck_download_is_restarted_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(hf_laden, "EMIT_EVERY", 0.1)
    path, events, error, runs, cache = _run(tmp_path, "haengt", stall_warn=0.5, stall_restart=1.2)
    assert error is None, error
    assert runs == 2  # einmal neu angesetzt
    assert any(e["stalled"] for e in events), "Stillstand nie gemeldet"
    assert any(e["restarts"] == 1 and "Neu angesetzt" in e["note"] for e in events)
    assert events[-1]["bytes"] == 7120
    assert Path(path, "model-00001-of-00002.safetensors").stat().st_size == 4000  # fortgesetzt, nicht doppelt


def test_download_gives_up_with_clear_message(tmp_path):
    path, events, error, runs, _ = _run(tmp_path, "fail", max_restarts=2)
    assert path is None and runs == 3
    assert "nach 2 Anläufen" in str(error) and "WLAN weg" in str(error) and "setzt dort fort" in str(error)


def test_download_state_and_text_for_status_and_telegram():
    state = download_state({"event": "download", "done": 8, "total": 10, "bytes": 6.3e9, "total_bytes": 8.06e9,
                            "speed": 16.8e6, "eta": 104, "repo": REPO, "stalled": 0, "restarts": 0, "note": "",
                            "files": [{"name": "model-00001-of-00003.safetensors", "bytes": 3.1e9, "total": 3.96e9,
                                       "speed": 8.4e6}, "kaputt"], "fremd": "weg"})
    assert "fremd" not in state and len(state["files"]) == 1
    text = download_text(state)
    assert text == ("Basismodell Qwen/Qwen3-4B lädt: 6,3 GB von 8,1 GB (78 %), 16,8 MB/s, noch ca. 2 Min. "
                    "– Datei 8 von 10")
    assert download_percent(state) == pytest.approx(78.2, abs=0.1)
    stuck = download_text(dict(state, stalled=200))
    assert "seit 3 Min. kommt nichts an" in stuck
    # Ältere Worker melden nur Dateien
    old = download_state({"done": 7, "total": 10})
    assert download_text(old) == "Basismodell lädt – Datei 7 von 10" and download_percent(old) == 70.0
    assert download_state({"bytes": "nan", "speed": None})["bytes"] == 0


@pytest.mark.parametrize("worker", ["mlx_worker.py", "cuda_worker.py"])
def test_workers_load_hf_laden_beside_them_without_touching_sys_path(worker):
    path = Path(__file__).resolve().parents[1] / "aegis" / "finetune" / worker
    spec = importlib.util.spec_from_file_location(f"w_{worker[:-3]}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    before = list(sys.path)
    loader = module._hf_laden()
    assert loader is not None and callable(loader.ensure)
    assert sys.path == before
    assert str(path.parent) not in sys.path


def test_windows_ki_rechner_build_ships_hf_laden():
    script = (Path(__file__).resolve().parents[1] / "desktop" / "windows" / "build.ps1").read_text(encoding="utf-8")
    assert "finetune\\hf_laden.py" in script


def test_status_shows_download_instead_of_steps(monkeypatch):
    from aegis import progress

    job = {"id": "j1", "name": "Deutsch und Werkzeuge", "status": "laeuft", "phase": "download",
           "phase_label": "Basismodell laden (einmalig)", "device_name": "RobinsPC",
           "progress": {"iters": 418, "iteration": 0,
                        "download": {"done": 8, "total": 10, "bytes": 4e9, "total_bytes": 8e9, "speed": 1.6e7,
                                     "eta": 250, "repo": REPO}}}
    core = types.SimpleNamespace(finetune=types.SimpleNamespace(jobs=lambda user: [job]))
    items = progress._training(core, {"role": "admin"})
    assert items[0]["prozent"] == 50.0
    assert "4,0 GB von 8,0 GB" in items[0]["stand"] and "16,0 MB/s" in items[0]["stand"]
    assert "auf RobinsPC" in items[0]["stand"] and "Schritt" not in items[0]["stand"]
