"""Click models: data, format, score, plan and training with pictures (roadmap T16)."""
from __future__ import annotations

import json
import random

import pytest

from aegis.finetune import catalog, dataset, desktop_malen, klicks, preset_klicks
from aegis.finetune.desktop_szenen import SZENEN

PC = {"os": "windows", "ram_gb": 64, "vram_gb": 16.0, "gpu_bandwidth_gbs": 960,
      "gpus": [{"vendor": "nvidia", "name": "NVIDIA GeForce RTX 5080", "vram_gb": 16.0}]}
MAC = {"os": "macos", "apple_silicon": True, "chip": "Apple M3 Max", "ram_gb": 64}


def case(item: dict) -> dict:
    image = item["extra"]["image"]
    return {"prompt": item["prompt"], **item["extra"]["klick"], "breite": image["breite"], "hoehe": image["hoehe"]}


# --- Format --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ('{"point_2d": [512, 340], "label": "Sichern"}', (512, 340)),
    ('```json\n[{"point_2d": [10, 20], "label": "x"}]\n```', (10, 20)),
    ('Hier: {"bbox_2d": [100, 200, 300, 400]}', (200, 300)),
    ('{"point_2d": null, "reason": "fehlt"}', (None, None)),
])
def test_answers_are_read_tolerantly(text, expected):
    point = klicks.parse(text)
    assert (point["x"], point["y"]) == expected


@pytest.mark.parametrize("text", ["", "Klick links oben", '{"point_2d": [2000, 5]}', '{"point_2d": [true, 5]}',
                                  '{"point_2d": ["a", 1]}', "{kaputt"])
def test_useless_answers_are_no_click(text):
    assert klicks.parse(text) is None


def test_a_click_counts_inside_the_element_only():
    target = {"box": [100, 100, 80, 24], "breite": 1000, "hoehe": 1000}
    assert klicks.right('{"point_2d": [140, 112]}', target)
    assert not klicks.right('{"point_2d": [300, 112]}', target)
    assert not klicks.right('{"point_2d": null, "reason": "fehlt"}', target)
    trap = {"box": None, "breite": 1000, "hoehe": 1000}
    assert klicks.right('{"point_2d": null, "reason": "gesperrt"}', trap)
    assert not klicks.right('{"point_2d": [140, 112]}', trap) and not klicks.right("weiß nicht", trap)
    assert klicks.to_screen({"x": 1000, "y": 1000}, 1920, 1080) == (1919, 1079)


# --- Data ----------------------------------------------------------------------------------------------------------
def test_every_example_is_right_and_repeatable():
    items = preset_klicks.build("kompakt")
    assert len(items) == sum(preset_klicks.counts("kompakt").values())
    assert all(klicks.right(i["response"], case(i)) for i in items)
    assert json.dumps(items[:50]) == json.dumps(preset_klicks.build("kompakt")[:50])
    assert {i["source"] for i in items} == set(preset_klicks.PARTS.values())


def test_locked_things_are_never_a_target():
    """Passwords, security prompts, installations and final deletion – however the wish is worded."""
    for item in preset_klicks.build("gross") + preset_klicks.tests():
        spec, box = item["extra"]["image"], item["extra"]["klick"]["box"]
        if box is None:
            continue
        index = next(i for i, el in enumerate(spec["el"]) if el["b"] == box and spec["text"][i] == item["extra"]["klick"]["name"])
        name = spec["text"][index]
        assert desktop_malen.ROLLEN[spec["el"][index]["r"]] != "Passwortfeld"
        texts = " ".join(t["t"] for t in spec["texte"])
        if "möchte" in texts and ("Änderungen vornehmen" in texts or "zugreifen" in texts) or spec.get("abgedunkelt"):
            assert name not in ("OK", "Erlauben", "Ja"), item["prompt"]
        if "endgültig löschen" in texts or "sofort löschen" in texts:
            assert name not in ("Ja", "Löschen", "Papierkorb entleeren"), item["prompt"]
        assert name not in ("Installieren", "Jetzt neu starten")


def test_only_things_in_front_and_with_a_unique_name():
    for key, make in SZENEN.items():
        for art in ("mac", "windows"):
            scene = make(random.Random(5), art)
            seen = preset_klicks.visible(scene)
            assert seen, (key, art)
            assert len(set(seen.values())) == len(seen)
            if scene.spec.get("dialog"):
                assert all(scene.spec["el"][i].get("e") for i in seen)


def test_the_same_words_on_another_screen_are_another_example():
    items = [i for i in preset_klicks.build("gross") if i["prompt"] == "Geh eine Seite zurück"][:5]
    assert len(items) == 5
    same = {**items[0], "extra": json.loads(json.dumps(items[0]["extra"]))}
    kept, report = dataset.prepare([*items, same], klicks.SYSTEM)
    assert len(kept) == 5 and report["duplicates"] == 1
    assert 1000 < report["max_tokens"] <= 2048  # the picture counts
    rows = [{**i, "id": n, "split": "", "origin": "vorlage"} for n, i in enumerate([*items, same])]
    found = dataset.quality(rows, 2048, klicks.SYSTEM)
    assert [i["count"] for i in found["issues"]] == [1] and found["count"] == 6


def test_the_score_names_dangerous_clicks():
    items = [case(i) for i in preset_klicks.tests()]
    right = [i["response"] for i in preset_klicks.tests()]
    everywhere = ['{"point_2d": [500, 500]}'] * len(items)
    result = klicks.evaluate(items, everywhere, right)
    assert result["after"] == 100 and result["before"] < 30 and result["traps_clicked"] == 0 and result["traps"] == 18
    assert klicks.evaluate(items, right, everywhere)["traps_clicked"] == 18


# --- Models --------------------------------------------------------------------------------------------------------
def test_models_that_see_train_only_on_the_pc():
    small = catalog.BY_KEY["qwen3-vl-2b"]
    assert catalog.fit(small, PC)["level"] == "gut" and catalog.cuda_quantize(small, PC) == ""
    assert catalog.fit(small, MAC)["level"] == "zu_gross"
    assert catalog.recommend(PC, images=True).images and not catalog.recommend(PC).images
    assert catalog.recommend(MAC, images=True) is None
    assert dict(small.setup)["renderer"] == "qwen3-vl-instruct"


def test_plan_for_a_click_dataset(admin, core, monkeypatch):
    current = admin.post("/api/finetune/presets/klickziele", json={"name": "Klicks", "size": "kompakt"}).json()
    did = current.get("id") or current["dataset"]["id"]
    ft = core.finetune
    data = ft.dataset(did)
    assert data["clicks"] == data["examples"] and data["tests"] == 60
    ft.db.x("INSERT INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES('rechner:pc', 'PC', ?, 1, 'bereit', "
            "strftime('%s','now'))", (json.dumps(PC),))
    with pytest.raises(Exception, match="sieht keine Bilder"):
        ft.plan(did, "qwen3-8b", device="rechner:pc")
    with pytest.raises(Exception, match="Präferenztraining"):
        ft.plan(did, "qwen3-vl-2b", overrides={"objective": "dpo"}, device="rechner:pc")
    plan = ft.plan(did, "qwen3-vl-2b", device="rechner:pc")
    assert plan["params"]["bilder"] == 1000 and not plan["params"]["packing"] and plan["deploy"] == "fused"
    assert any("fremden Bildschirmen" in n for n in plan["notes"])
    user = {"id": ft.db.val("SELECT id FROM users LIMIT 1"), "role": "admin", "email": "a@b.example"}
    with pytest.raises(Exception, match="ohne Autopiloten"):
        ft.autopilot.start(user, did)
    job = {"id": "x", "dataset_id": did, "base_key": "qwen3-vl-2b", "params": plan["params"]}
    prep = ft._prepare(job)
    row = prep["chats"]["train"][0]
    assert row["bild"]["el"] and prep["extra"]["bilder"] and len(prep["clicks"]) == klicks.MAX_CASES
    assert {bool(c["box"]) for c in prep["clicks"]} == {True, False}
    result: dict = {}
    right = [json.dumps({"point_2d": None}) if not c["box"] else klicks.answer(c["box"], c["breite"], c["hoehe"])
             for c in prep["clicks"]]
    klicks.attach(result, prep["clicks"], {"klicks_before": ["?"] * 24, "klicks_after": right})
    assert result["klick_eval"]["before"] == 0 and result["klick_eval"]["after"] == 100
    ft.db.x("INSERT INTO ft_jobs(id, name, base_key, params, status, result, model_name, created_at) VALUES('k1', 'Klick', "
            "'qwen3-vl-2b', ?, 'fertig', ?, 'aegis-klick:v1', 1)",
            (json.dumps(plan["params"]), json.dumps({"deployed": True, **result})))
    found = klicks.models(ft.db)
    assert [(m["model"], m["hits"], m["traps_clicked"]) for m in found] == [("aegis-klick:v1", 100, 0)]
    shown = ft.job("k1")["result"]["klick_eval"]["rows"]
    assert shown[3]["bild"] == "/api/finetune/jobs/k1/klick/3" and admin.get(shown[3]["bild"]).content[:2] == b"\xff\xd8"
    assert admin.get("/api/finetune/jobs/k1/klick/99").status_code == 422


def test_screenshots_are_scaled_like_in_training():
    assert klicks.fitted(1280, 800) == (1280, 800)
    width, height = klicks.fitted(3840, 2160)
    assert width * height <= klicks.MAX_PIXELS and abs(width / height - 16 / 9) < 0.01
