"""Reading knowledge bases before learning (roadmap T15): texts, rights, plan, Mac and KI-Rechner, chat tool."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from aegis.agent.tools import ToolContext
from aegis.finetune import lesestoff, vorwissen
from aegis.finetune.service import FinetuneError
from aegis.progress import _training

from .conftest import make_kb
from .test_finetune import policy_dataset
from .test_finetune_beenden import _drive_mac, _job, _mac, _pc_job, _status
from .test_rechner_training import (  # noqa: F401 – fixtures
    PI, _finish, drive, fake, fake_tools, local, mac_hw, pc, pc_ollama, status_of, wired_pc)

ROOT = Path(__file__).resolve().parents[1]
SECRET = "Projekt Kranichflug"


def handbook(n: int = 60) -> bytes:
    return "\n\n".join(f"Abschnitt {i}: Für Vorgang {i * 7} im {SECRET} gilt die Regel WZ-{i:03d}. Die Schichtleitung trägt den Vorgang in die "
                       f"Wochenliste ein und prüft Halle {i % 9} vor Beginn der Arbeit." for i in range(n)).encode()


# --- Texts ---------------------------------------------------------------------------------------------------------
def test_overlapping_chunks_become_one_text():
    text = " ".join(f"Satz Nummer {i} steht genau einmal da." for i in range(120))
    chunks = [text[i:i + 700] for i in range(0, len(text), 520)]
    joined = lesestoff.join_chunks(chunks)
    assert joined.count("Satz Nummer 57 steht") == 1 and abs(len(joined) - len(text)) < 40
    assert lesestoff.join_chunks(["Eins.", "Zwei."]) == "Eins.\nZwei."
    cut = lesestoff.pieces(joined)
    assert len(cut) == 2 and all(len(p) <= lesestoff.PIECE + 60 and p.endswith(".") for p in cut)


def test_blocks_lose_nothing_and_have_no_padding():
    texts = [[1, 2, 3], [4, 5], list(range(10, 210))]
    out = vorwissen.blocks(texts, 100, 9)
    assert sum(out, []) == [1, 2, 3, 9, 4, 5, 9, *range(10, 203)]  # only the remainder that is too short is dropped
    assert vorwissen.blocks([[7]], 100, None) == [] and vorwissen.blocks([], 100, 1) == []


def test_reading_order_is_the_same_again_after_a_break(tmp_path):
    for name, n in (("texts_train", 30), ("texts_valid", 2)):
        (tmp_path / f"{name}.jsonl").write_text("".join(json.dumps({"text": f"{'ab' * 40}{i}"}) + "\n" for i in range(n)))
    reading = vorwissen.Reading({"steps": 12}, str(tmp_path), lambda t: [ord(c) for c in t], 1, 64, 100)
    whole, later = reading.batches(4, 7), reading.batches(4, 7, skip=5)
    first = [next(whole) for _ in range(12)]
    assert [next(later) for _ in range(7)] == first[5:]
    assert sorted(set(sum(first, []))) == list(range(len(reading.blocks)))  # one round reads everything
    lessons = iter([["x"], ["y"]])
    assert list(reading.before(lessons, 1000, 2, 4, 7)) == [[1000 + i for i in first[0]], [1000 + i for i in first[1]], ["x"], ["y"]]
    assert vorwissen.Reading({"steps": 12}, str(tmp_path), lambda t: [ord(c) for c in t], 1, 64, 5).steps == 4  # examples always follow


# --- Plan and rights -----------------------------------------------------------------------------------------------
def plan(client, dataset, expect=200, **overrides):
    response = client.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b", "preset": "schnell",
                                                       "overrides": overrides})
    assert response.status_code == expect, response.text
    return response.json()


def test_plan_adds_reading_steps_and_says_so(admin, core, monkeypatch):
    _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    kb = make_kb(admin, "Werkshandbuch", files={"Handbuch.txt": handbook(500)})
    before, after, more = plan(admin, dataset), plan(admin, dataset, texts=["Werkshandbuch"]), plan(admin, dataset, texts=[kb], text_passes=4)
    texts = after["params"]["texts"]
    assert texts["databases"] == [kb] and texts["steps"] >= 5 and texts["passes"] >= 2 and texts["block"] == vorwissen.MAX_BLOCK
    assert after["params"]["iters"] == before["params"]["iters"] + texts["steps"] and after["params"]["repeats"] == before["params"]["repeats"]
    assert more["params"]["texts"]["steps"] >= 1.5 * texts["steps"] and after["est_seconds"] > before["est_seconds"]
    assert "Werkshandbuch" in after["notes"][0] and "Wissenssuche" in after["notes"][0] and "texts" not in before["params"]
    short = plan(admin, dataset, texts=[kb], minutes=5, text_passes=5)  # a wished duration covers both
    assert short["params"]["iters"] - short["params"]["texts"]["steps"] >= 10 and short["est_seconds"] < 5 * 60 * 1.3


def test_plan_refuses_what_makes_no_sense(admin, core, monkeypatch):
    _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    make_kb(admin, "Zettel", files={"Notiz.txt": b"Der Schluessel liegt beim Empfang."})
    make_kb(admin, "Werkshandbuch", files={"Handbuch.txt": handbook()})
    assert "zu wenig Text" in plan(admin, dataset, 422, texts=["Zettel"])["detail"]
    assert "nicht gefunden" in plan(admin, dataset, 404, texts=["Geheim"])["detail"]
    assert "text_passes" in plan(admin, dataset, 422, texts=["Werkshandbuch"], text_passes=50)["detail"]
    assert "normalen Training" in plan(admin, dataset, 422, texts=["Werkshandbuch"], objective="orpo")["detail"]


def test_only_databases_the_person_may_read(admin, core):
    kb = make_kb(admin, "Vorstand", roles=["admin"], files={"Plan.txt": handbook()})
    boss = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    assert core.finetune.reading.bases(boss, [kb])[0]["name"] == "Vorstand"
    for wanted in (kb, "Vorstand"):
        with pytest.raises(FinetuneError, match="nicht gefunden"):
            core.finetune.reading.bases({**boss, "id": "someone", "role": "mitarbeiter"}, [wanted])
    with pytest.raises(FinetuneError, match="Rechte"):
        core.finetune.reading.bases(None, [kb])


def test_held_back_texts_are_never_read(admin, core):
    kb = make_kb(admin, "Werkshandbuch", files={"Handbuch.txt": handbook(400)})
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    learn, held = core.finetune.reading.texts(user, [kb])
    assert held and len(learn) > 5 * len(held) and not set(learn) & set(held)
    assert sum(f"WZ-{i:03d}" in t for t in learn + held for i in (17, 255)) >= 2


# --- Training on the Mac and on the KI-Rechner ---------------------------------------------------------------------
def test_mac_reads_first_and_leaves_no_texts(admin, core, monkeypatch):
    _mac(core, monkeypatch, delay="0.01")
    dataset = policy_dataset(admin)
    kb = make_kb(admin, "Werkshandbuch", files={"Handbuch.txt": handbook()})
    job = _job(admin, dataset, overrides={"texts": [kb]})
    clear = []
    data = core.finetune.job_dir(job["id"]) / "data"

    def look():
        if (data / "texts_train.jsonl").exists():
            clear.append((oct((data / "texts_train.jsonl").stat().st_mode & 0o777), SECRET in (data / "texts_train.jsonl").read_text()))

    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"), during=look)
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    assert clear and set(clear) == {("0o600", True)} and not data.exists()
    known = done["progress"]["vorwissen"]
    assert known["start"] > known["ergebnis"] > known["gelesen"] and known["steps"] == done["params"]["texts"]["steps"]
    assert done["progress"]["best"][0] >= known["steps"]
    assert SECRET not in json.dumps(done, ensure_ascii=False)
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', phase = 'lesen' WHERE id = ?", (job["id"],))  # what chat and Telegram say
    assert "Wissensdatenbanken lesen" in _training(core, core.db.one("SELECT * FROM users WHERE role = 'admin'"))[0]["stand"]


def test_pc_gets_the_texts_and_an_old_one_refuses(wired_pc, core, pc, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.001")
    core.finetune.hardware_override = PI
    dataset = policy_dataset(wired_pc)
    kb = make_kb(wired_pc, "Werkshandbuch", files={"Handbuch.txt": handbook()})
    job = _pc_job(wired_pc, dataset, name="Liest", overrides={"texts": [kb]})
    _finish(core, job["id"])
    done = wired_pc.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    assert done["progress"]["vorwissen"]["blocks"] > 0 and "ergebnis" in done["progress"]["vorwissen"]
    folder = pc.rechner.training.job_dir(job["id"])
    assert not (folder / "data").exists() and SECRET not in json.dumps(pc.rechner.training.jobs[job["id"]], ensure_ascii=False, default=str)
    monkeypatch.setattr(core.finetune, "_remote_cache", None)
    real = pc.rechner.training.summary
    monkeypatch.setattr(pc.rechner.training, "summary", lambda *a, **k: {k2: v for k2, v in real(*a, **k).items() if k2 != "reads"})
    second = _pc_job(wired_pc, dataset, name="Alt", overrides={"texts": [kb]})
    drive(core, lambda: status_of(core, second["id"])["status"] not in ("wartet", "laeuft"))
    old = core.finetune.job(second["id"])
    assert old["status"] == "fehler" and "ältere Fassung" in old["error"]


def test_chat_tool(admin, core, monkeypatch):
    from aegis.agent.runner import create_conversation

    from .test_control import call, say

    _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    make_kb(admin, "Werkshandbuch", files={"Handbuch.txt": handbook()})
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    say(ctx, "Trainiere ein Modell und lass es vorher das Werkshandbuch lesen.")
    args = {"dataset": dataset["id"], "base_model": "llama3.2-1b", "preset": "schnell", "einstellungen": {"texts": ["Werkshandbuch"]}}
    planned = call(ctx, "finetune_train", action="planen", **args)
    assert planned["liest_zuerst"]["datenbanken"] == ["Werkshandbuch"] and planned["liest_zuerst"]["schritte"] >= 5
    assert "liest zuerst Werkshandbuch" in json.dumps(call(ctx, "finetune_train", action="starten", **args), ensure_ascii=False)


# --- Real models ---------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_TORCH_PYTHON"), reason="AEGIS_TEST_TORCH_PYTHON not set (Python with PyTorch and PEFT)")
def test_real_reading(tmp_path):
    env = {**os.environ, "HF_HUB_OFFLINE": "1"}
    script = str(ROOT / "tests" / "echt_vorwissen.py")
    runs = [[os.environ["AEGIS_TEST_TORCH_PYTHON"], script, str(tmp_path / "pc")]]
    if os.environ.get("AEGIS_TEST_MLX_PYTHON"):
        runs.append([os.environ["AEGIS_TEST_MLX_PYTHON"], script, str(tmp_path / "mac"), str(tmp_path / "pc" / "mini")])
    for run in runs:
        out = subprocess.run(run, capture_output=True, text=True, timeout=600, env=env)
        assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-3000:]
