"""Finished trainings as GGUF files with importance matrix (roadmap T14)."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

from aegis.finetune import catalog, modelfile
from aegis.finetune.service import AFTER_TRAINING, PHASE_LABELS
from aegis.rechner import gguf
from aegis.rechner import training as tr

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "e2e" / "fake_llama_cpp"
SAMPLE = "Die Rückgabe ist innerhalb von 30 Tagen möglich. " * 200


def merged(folder: Path) -> Path:
    folder.mkdir()
    (folder / "config.json").write_text("{}")
    (folder / "model.safetensors").write_bytes(b"x" * 100)
    return folder


def build(tmp_path, **kw):
    kw = {"tools": FAKE, "python": sys.executable, "sample": SAMPLE, **kw}
    return gguf.build(merged(tmp_path / "fused"), tmp_path / "out", **kw)


# --- Decisions -----------------------------------------------------------------------------------------------------
def test_ollama_takes_adapters_only_up_to_0_34_0():
    assert gguf.takes_adapters("0.12.7") and gguf.takes_adapters("0.34.0") and gguf.takes_adapters("")
    assert not any(gguf.takes_adapters(v) for v in ("0.34.1", "0.35.0", "0.40.21", "v0.40.0-rc0", "1.0.0"))


def test_quantization_fits_the_device():
    assert gguf.pick(1.2, 16) == "q8_0"        # small model on a 16 GB card: finest
    assert gguf.pick(8.2, 16) == "q5_K_M"
    assert gguf.pick(14.8, 16) == gguf.pick(32.8, 16) == "q4_K_M"
    assert gguf.pick(4.0, 5.3) == "q4_K_M"     # Mac with 8 GB
    assert gguf.pick(4.0, 0) == "q4_K_M"
    assert gguf.pick(32.8, 16, "q8_0") == "q8_0"  # a wish counts
    assert set(gguf.CHOICES) == {"auto", "q4_K_M", "q5_K_M", "q8_0"}


def test_every_file_from_the_net_has_a_checksum():
    for _, sha in gguf.PROGRAMS.values():
        assert re.fullmatch(r"[0-9a-f]{64}", sha)
    assert all(re.fullmatch(r"[0-9a-f]{64}", sha) for sha in gguf.SCRIPTS.values())
    assert {("windows", "x86_64"), ("darwin", "arm64")} <= set(gguf.PROGRAMS)
    # the Windows app bundles only what build.ps1 names
    assert "--hidden-import aegis.rechner.gguf" in (ROOT / "desktop/windows/build.ps1").read_text(encoding="utf-8")


def test_changed_download_is_never_used(tmp_path, monkeypatch):
    source = tmp_path / "x"
    source.write_bytes(b"something else")
    monkeypatch.setattr(gguf.time, "sleep", lambda s: None)
    with pytest.raises(gguf.GgufError, match="Prüfsumme"):
        gguf._fetch(source.as_uri(), tmp_path / "tools" / "x", "0" * 64)
    assert not list((tmp_path / "tools").iterdir())
    gguf._fetch(source.as_uri(), tmp_path / "tools" / "x", gguf._sha(source))
    assert (tmp_path / "tools" / "x").read_bytes() == b"something else"


def test_archives_unpack_flat(tmp_path):
    import tarfile

    src = tmp_path / "llama-b1"
    src.mkdir()
    (src / "llama-quantize").write_text("#!")
    (src / "libx.so.1").write_text("lib")
    os.symlink("libx.so.1", src / "libx.so")
    with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as tf:
        tf.add(src, "llama-b1")
        tf.add(src / "llama-quantize", "../../boese")  # never outside the folder
    gguf._unpack(tmp_path / "a.tar.gz", tmp_path / "neu" / "bin")
    assert sorted(p.name for p in (tmp_path / "neu" / "bin").iterdir()) == ["boese", "libx.so", "libx.so.1", "llama-quantize"]
    assert (tmp_path / "neu" / "bin" / "libx.so").read_text() == "lib"


# --- Building ------------------------------------------------------------------------------------------------------
def test_build_uses_the_matrix_and_tidies_up(tmp_path):
    steps = []
    info = build(tmp_path, quant="q5_K_M", consume=True, step=lambda n, s: steps.append(n))
    assert b"Q5_K_M matrix" in info["files"]["model.gguf"].read_bytes() and info["imatrix"]
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["model.gguf"]  # no sample text, no 16-bit file
    assert not (tmp_path / "fused").exists()
    assert list(dict.fromkeys(steps)) == ["umwandeln", "wichtigkeit", "komprimieren"]
    assert modelfile.describe(gguf.public(info)) == "Q5_K_M mit Wichtigkeitsmatrix, 1 MB"


def test_build_without_matrix_when_it_cannot_help(tmp_path):
    for i, (kw, note) in enumerate([({"quant": "q8_0"}, "nicht nötig"), ({"sample": "kurz"}, "zu wenig"),
                                    ({"memory_gb": 1e-9}, "zu groß"), ({"sample": "KEINE-MATRIX " * 900}, "failed")]):
        (tmp_path / str(i)).mkdir()
        info = build(tmp_path / str(i), **kw)
        assert not info["imatrix"] and note in info["imatrix_note"], kw
        assert b"plain" in info["files"]["model.gguf"].read_bytes()


def test_image_models_get_a_second_file(tmp_path):
    info = build(tmp_path, vision=True)
    assert b"image part" in info["files"]["mmproj.gguf"].read_bytes()


def test_broken_weights_and_cancelling(tmp_path):
    (tmp_path / "leer").mkdir()
    with pytest.raises(gguf.GgufError, match="no weights"):
        gguf.build(tmp_path / "leer", tmp_path / "out", tools=FAKE, python=sys.executable)
    runner = gguf.Runner()
    runner.cancel()
    with pytest.raises(gguf.Cancelled):
        build(tmp_path, runner=runner)
    assert not list((tmp_path / "out").iterdir())


def test_sample_text_mixes_own_and_general():
    rows = [{"prompt": f"Frage {i}", "response": "Nordlicht liefert dienstags. " * 20} for i in range(400)]
    text = modelfile.sample_text(rows, "Du bist Vera.")
    assert text.startswith("Du bist Vera.") and len(text) <= gguf.MAX_SAMPLE
    first = text[:len(text) // 2]
    assert "Nordlicht" in first and any(a[:60] in first for _, a in modelfile.preset_deutsch.GRAMMATIK)
    assert len(modelfile.sample_text([], "")) > gguf.MIN_SAMPLE  # also without a dataset (deleted meanwhile)


def test_real_tools_if_present(tmp_path):
    """With the real llama.cpp (``AEGIS_TEST_LLAMA_CPP``, ``AEGIS_TEST_TORCH_PYTHON``, a small model folder)."""
    tools, python, model = (os.environ.get(k, "") for k in ("AEGIS_TEST_LLAMA_CPP", "AEGIS_TEST_TORCH_PYTHON",
                                                            "AEGIS_TEST_HF_MODEL"))
    if not (tools and python and model):
        pytest.skip("needs the real llama.cpp")
    info = gguf.build(Path(model), tmp_path / "out", tools=Path(tools), python=python, sample=SAMPLE * 4)
    assert info["files"]["model.gguf"].read_bytes()[:4] == b"GGUF" and info["bytes"] < info["full_bytes"]


# --- Plan ----------------------------------------------------------------------------------------------------------
def test_plan_and_deploy_fields():
    model = catalog.BY_KEY["qwen3-8b"]
    hw = {"vram_gb": 16, "gpu": "RTX 5080"}
    assert "Q5_K_M" in modelfile.plan_note(model, hw, "auto") and "Wichtigkeitsmatrix" in modelfile.plan_note(model, hw, "auto")
    assert "Wichtigkeitsmatrix" not in modelfile.plan_note(model, hw, "q8_0")
    assert modelfile.deploy_fields(model, {"quant": "q8_0"}) == {"quant": "q8_0", "params_b": 8.2, "vision": False, "setup": {}}


def test_renderer_and_parser_reach_ollama(monkeypatch):
    sent = []

    def http(base, method, path, body=None, timeout=0):
        if path == "/api/show":
            return 200, json.dumps({"template": "{{ .Prompt }}", "renderer": "qwen3-vl-instruct",
                                    "parser": "qwen3-vl-instruct", "parameters": 'stop "<|im_end|>"'}).encode()
        sent.append(body)
        return 200, b'{"status":"success"}'

    monkeypatch.setattr(tr, "_http", http)
    setup, stops = tr.base_setup("http://x", "qwen3-vl:4b")
    assert setup == {"template": "{{ .Prompt }}", "renderer": "qwen3-vl-instruct", "parser": "qwen3-vl-instruct"}
    assert stops == ["<|im_end|>"]
    tr.ollama_create("http://x", "neu", base_model="b", setup=setup)
    assert sent[0]["renderer"] == sent[0]["parser"] == "qwen3-vl-instruct"


def test_phases_have_labels():
    assert {"werkzeuge", "umwandeln", "wichtigkeit", "komprimieren"} <= set(PHASE_LABELS) & set(AFTER_TRAINING)


def test_a_finished_training_gets_another_compression(admin, core):
    """Button and chat „Neu komprimieren“: in the background, the old model stays when it fails."""
    import asyncio
    import time

    ft = core.finetune
    did = admin.post("/api/finetune/presets/it-sicherheit", json={"name": "Test"}).json()
    did = did.get("id") or did["dataset"]["id"]
    row = core.finetune.db.one("SELECT id FROM users LIMIT 1")
    user = {"id": row["id"], "role": "admin", "email": "a@b.example"}
    core.db.x("INSERT INTO ft_jobs(id, name, dataset_id, base_key, status, device, model_name, params, result, "
              "created_at, created_by) VALUES ('job1', 'Sicherheit', ?, 'qwen3-8b', 'fertig', ?, 'aegis-sicherheit', "
              """'{"method": "lora", "quant": "auto"}', '{"deployed": true, "deploy_mode": "fused"}', ?, ?)""",
              (did, ft.node(), time.time(), user["id"]))
    assert admin.post("/api/finetune/jobs/job1/komprimierung", json={"quant": "q2"}).status_code >= 400
    seen = []

    async def scenario(fail: bool) -> dict:
        async def deploy(_user, job_id):
            seen.append(ft.job(job_id))
            if fail:
                raise RuntimeError("kein Platz")
            result = {**ft.job(job_id)["result"], "gguf": {"quant": "q8_0", "imatrix": False, "bytes": 8.7e9}}
            ft._set(job_id, result=result)
        ft.deploy = deploy
        out = ft.rebuild(user, "job1", "q8_0" if not fail else "q4_K_M")
        assert out["rebuilding"]
        with pytest.raises(Exception, match="schon neu gebaut"):
            ft.rebuild(user, "job1", "q8_0")
        await ft._rebuild_tasks["job1"]
        return ft.job("job1")

    done = asyncio.run(scenario(False))
    assert seen[0]["params"]["quant"] == "q8_0" and not done["rebuilding"] and done["phase"] == ""
    assert done["gguf_text"] == "Q8_0, 8,7 GB"
    failed = asyncio.run(scenario(True))
    assert failed["params"]["quant"] == "q8_0" and "kein Platz" in failed["result"]["rebuild_error"]
    assert failed["result"]["deployed"] and not failed["rebuilding"]

    # a restart in between: nothing hangs, the old model stays
    ft._set("job1", result={**failed["result"], "rebuild": {"by": ft.node(), "quant": "q5_K_M"}}, phase="komprimieren")
    ft.recover()
    after = ft.job("job1")
    assert not after["rebuilding"] and after["phase"] == "" and "beendet" in after["result"]["rebuild_error"]
