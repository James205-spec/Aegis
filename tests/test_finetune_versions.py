"""Dataset versions (roadmap T11): every change is saved, can be compared, taken back and trained on."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent.finetune_tools import finetune_dataset
from aegis.agent.tools import ToolContext
from aegis.db import now
from aegis.finetune import FinetuneError, versions
from aegis.finetune.versions import VersionError

from .test_sync import paired, pi, sync  # noqa: F401 – two paired devices

MAC = {"os": "macos", "machine": "arm64", "chip": "M4 Max", "ram_gb": 64.0, "apple_silicon": True, "unified_memory": True,
       "gpu_cores": 40, "bandwidth_gbs": 546.0, "disk_free_gb": 900.0,
       "gpus": [{"name": "Apple M4 Max", "vendor": "apple", "vram_gb": 48.0}]}


def _user(core) -> dict:
    return core.db.one("SELECT * FROM users LIMIT 1")


def _items(start: int, count: int) -> list[dict]:
    return [{"prompt": f"Was gilt bei Vorgang {i} im Lager?", "response": f"Vorgang {i} bearbeitet die Frühschicht, Regal {i}."}
            for i in range(start, start + count)]


@pytest.fixture
def data(admin, core):
    current = core.finetune.create_dataset(_user(core), "Lager", kind="frei", system_prompt="Du hilfst im Lager.")
    core.finetune.add_examples(_user(core), current["id"], _items(0, 20))
    return current["id"]


def _list(core, data) -> list[dict]:
    return core.finetune.versions.list(data)["versions"]


def _rows(core, data) -> list[tuple]:
    return [(r["prompt"], r["response"], r["approved"], r["split"]) for r in core.db.q(
        "SELECT * FROM ft_examples WHERE dataset_id = ? ORDER BY created_at", (data,))]


def _ids(core, data) -> list[int]:
    return [r["id"] for r in core.db.q("SELECT id FROM ft_examples WHERE dataset_id = ? ORDER BY id", (data,))]


# --- Saving ---------------------------------------------------------------------------------------------------------------
def test_operations_make_versions_and_single_edits_are_collected(admin, core, data):
    ft, user = core.finetune, _user(core)
    ids = _ids(core, data)
    ft.update_example(user, ids[0], response="Das macht jetzt die Spätschicht im Regal null.")
    ft.update_example(user, ids[1], approved=False)
    ft.delete_example(user, ids[2])
    ft.import_examples(user, data, "Frage;Antwort\nWo liegt der Schlüssel?;Beim Pförtner im Schrank.\n", "neu.csv")
    found = _list(core, data)
    assert [(v["number"], v["reason"], v["detail"]) for v in found] == [
        (3, "import", "neu.csv"), (2, "einzeln", ""), (1, "anfang", "")]
    assert (found[1]["added"], found[1]["removed"], found[1]["changed"]) == (0, 1, 2)
    assert (found[0]["added"], found[0]["examples"], found[0]["approved"]) == (1, 20, 19)


def test_clean_up_is_one_version_although_it_has_many_steps(admin, core, data):
    core.finetune.add_examples(_user(core), data, [*_items(0, 4), {"prompt": "Wer hat [Name] bestellt?", "response": "Das war Frau [Name] gestern."}])
    before = len(_list(core, data))
    core.finetune.fix_quality(_user(core), data, ["doppelt", "format"])
    found = _list(core, data)
    assert len(found) == before + 1 and found[0]["reason"] == "bereinigt" and (found[0]["removed"], found[0]["changed"]) == (4, 1)


def test_opening_the_list_does_not_add_versions(admin, core, data):
    assert len(_list(core, data)) == len(_list(core, data)) == 1


def test_quiet_edits_are_saved_by_themselves(admin, core, data):
    ft = core.finetune
    ft.update_example(_user(core), _ids(core, data)[0], response="Neu und anders als vorher, siehe Aushang.")
    assert ft.versions.flush() == 0  # just edited
    core.db.x("UPDATE ft_versions SET created_at = ?", (now() - 900,))
    core.db.x("UPDATE ft_datasets SET updated_at = ? WHERE id = ?", (now() - 300, data))
    assert ft.versions.flush() == 1 and ft.versions.flush() == 0
    assert core.db.val("SELECT count(*) FROM ft_versions WHERE dataset_id = ?", (data,)) == 2


def test_old_datasets_get_their_first_version_before_the_first_edit(admin, core, data):
    core.db.x("DELETE FROM ft_versions")  # as after the update to this release
    core.finetune.update_example(_user(core), _ids(core, data)[0], response="Heute macht das die Nachtschicht im Regal.")
    found = _list(core, data)
    assert [v["reason"] for v in found] == ["einzeln", "anfang"] and found[0]["changed"] == 1


def test_only_new_contents_are_stored_again(admin, core):
    ft, user = core.finetune, _user(core)
    current = ft.create_from_preset(user, "deutsch-werkzeuge")
    first = _list(core, current["id"])[0]
    ft.update_example(user, _ids(core, current["id"])[0], approved=False)
    second = _list(core, current["id"])[0]
    assert second["number"] == 2 and second["bytes"] < first["bytes"] / 3


def test_two_devices_saving_the_same_step_make_one_row(admin, core, data):
    core.finetune.update_example(_user(core), _ids(core, data)[0], approved=False)
    saved = core.finetune.versions.capture(data)
    core.db.x("DELETE FROM ft_versions WHERE id = ?", (saved["id"],))  # the other device, before the sync
    assert core.finetune.versions.capture(data)["id"] == saved["id"]


# --- Comparing and going back -------------------------------------------------------------------------------------------------
def test_compare_and_restore(admin, core, data):
    ft, user = core.finetune, _user(core)
    before, ids = _rows(core, data), _ids(core, data)
    ft.update_example(user, ids[3], response="Dafür ist seit heute das Büro zuständig.")
    ft.bulk(user, data, ids[5:10], "loeschen")
    ft.bulk(user, data, ids[10:15], "test")
    ft.add_examples(user, data, _items(50, 6))
    ft.update_dataset(user, data, system_prompt="Du hilfst im Büro.")
    diff = admin.get(f"/api/finetune/datasets/{data}/versions/1?base=aktuell").json()
    assert (diff["added"]["count"], diff["removed"]["count"], diff["changed"]["count"], diff["switched"]["count"]) == (5, 6, 1, 5)
    assert diff["changed"]["items"][0]["before"]["response"].startswith("Dafür ist seit heute")
    assert diff["system_prompt"] == {"before": "Du hilfst im Büro.", "after": "Du hilfst im Lager."}
    changed = _rows(core, data)
    result = admin.post(f"/api/finetune/datasets/{data}/versions/1/restore").json()
    assert (result["added"], result["removed"], result["changed"]) == (5, 6, 1)
    assert _rows(core, data) == before and ft.dataset(data)["system_prompt"] == "Du hilfst im Lager."
    assert set(ids[10:]) <= set(_ids(core, data))  # untouched examples keep their id
    # and the way back: the state before is a version of its own
    found = _list(core, data)
    assert found[0]["reason"] == "zurueck" and found[0]["detail"] == "1"
    ft.versions.restore(user, data, str(found[1]["number"]))
    assert sorted(_rows(core, data)) == sorted(changed)


def test_not_while_examples_are_being_written(admin, core, data, monkeypatch):
    monkeypatch.setattr(type(core.finetune), "dataset", lambda self, i: {"id": data, "name": "Lager", "generating": True})
    with pytest.raises(VersionError, match="gerade Beispiele"):
        core.finetune.versions.restore(_user(core), data, "1")


# --- Deleting and limits --------------------------------------------------------------------------------------------------------
def test_deleting_a_version_keeps_the_others_complete(admin, core, data):
    ft, user = core.finetune, _user(core)
    ft.add_examples(user, data, _items(30, 5))
    ft.add_examples(user, data, _items(40, 5))
    wanted = {n: [e["prompt"] for e in ft.versions.data(data, str(n))[1]] for n in (2, 3)}
    assert admin.delete(f"/api/finetune/datasets/{data}/versions/1").status_code == 200
    ft.versions._loaded.clear()
    assert {n: [e["prompt"] for e in ft.versions.data(data, str(n))[1]] for n in (2, 3)} == wanted
    assert admin.delete(f"/api/finetune/datasets/{data}/versions/3").status_code == 422  # the present state


def test_forgetting_removes_deleted_examples_for_good(admin, core, data):
    ft, user = core.finetune, _user(core)
    ft.add_examples(user, data, [{"prompt": "Wie lautet der Türcode?", "response": "Der Code ist 4711-Alpha-Lager."}])
    ft.versions.capture(data)
    ft.delete_example(user, core.db.val("SELECT max(id) FROM ft_examples"))
    ft.versions.capture(data)
    assert admin.delete(f"/api/finetune/datasets/{data}/versions").json()["deleted"] == 3
    left = _list(core, data)
    assert [v["number"] for v in left] == [4]
    packs = [versions._unpack(r["pack"]) for r in core.db.q("SELECT pack FROM ft_versions")]
    assert "4711-Alpha" not in json.dumps(packs)


def test_oldest_unnamed_versions_go_first(admin, core, data, monkeypatch):
    monkeypatch.setattr(versions, "KEEP", 12)
    ft, user = core.finetune, _user(core)
    ft.versions.remember(user, data, "Vor dem Umbau")
    for i in range(16):
        ft.add_examples(user, data, _items(100 + 5 * i, 4))
    found = _list(core, data)
    assert len(found) == 12 and found[-1]["name"] == "Vor dem Umbau" and found[-2]["number"] > 2
    assert len(ft.versions.data(data, str(found[-2]["number"]))[1]) == found[-2]["examples"]


# --- Training on a fixed version --------------------------------------------------------------------------------------------------
def test_training_uses_the_chosen_version(admin, core, data):
    ft, user = core.finetune, _user(core)
    ft.hardware_override = MAC
    ids = _ids(core, data)
    ft.bulk(user, data, ids[:4], "test")
    ft.add_examples(user, data, _items(60, 30))
    ft.update_dataset(user, data, system_prompt="Ganz neu.")
    number = _list(core, data)[-2]["number"]
    job = admin.post("/api/finetune/jobs", json={"dataset_id": data, "base_model": "qwen3-4b", "overrides": {"version_id": str(number)}}).json()
    assert job["params"]["version_number"] == number == 2
    assert (job["params"]["n_train"] + job["params"]["n_valid"], job["params"]["n_test"]) == (16, 4)
    prep = ft._prepare(ft.job(job["id"]))
    assert len(prep["rows"]) == 16 and len(prep["tests"]) == 4
    assert prep["data_version"] == {"id": job["params"]["version_id"], "number": 2, "fixed": True}
    assert "Du hilfst im Lager." in json.dumps(prep["messages"], ensure_ascii=False) and ft._job_system(ft.job(job["id"])) == "Du hilfst im Lager."
    # without a fixed version: today's state, and the job remembers which one that was
    newest = ft._prepare({**ft.job(job["id"]), "params": {**job["params"], "version_id": ""}})
    assert len(newest["rows"]) == 46 and newest["data_version"] == {"id": _list(core, data)[0]["id"], "number": 4, "fixed": False}
    with pytest.raises(VersionError, match="braucht Version 2 noch"):
        ft.versions.delete(user, data, "2")
    assert _list(core, data)[-2]["jobs"][0]["id"] == job["id"]
    with pytest.raises(FinetuneError, match="gibt es nicht mehr"):
        ft.plan(data, "qwen3-4b", overrides={"version_id": "99"})


# --- Chat ---------------------------------------------------------------------------------------------------------------------------
def test_chat_tool(admin, core, data):
    ctx = ToolContext(core=core, user=_user(core))
    core.finetune.add_examples(_user(core), data, _items(30, 5))

    def ask(**args):
        return asyncio.run(finetune_dataset(ctx, dataset=data, **args))
    assert [v["geaendert"] for v in ask(action="versionen")["versionen"]] == ["+5", "+20"]
    assert ask(action="version_vergleichen", version=2)["neu"] == 5
    assert ask(action="version_zurueck", version="1")["entfernt"] == 5
    assert "gibt es nicht mehr" in ask(action="version_zurueck", version="77")["fehler"]


# --- Two devices ------------------------------------------------------------------------------------------------------------------------
def test_restore_on_the_other_device(paired):
    mac, pi_client, _, _ = paired
    here, there = mac.app.state.core, pi_client.app.state.core
    # the Pi has examples of its own, so the synced ones get other ids there
    other = there.finetune.create_dataset(_user(there), "Anderes", kind="frei")
    there.finetune.add_examples(_user(there), other["id"], _items(500, 7))
    data = here.finetune.create_dataset(_user(here), "Lager", kind="frei")["id"]
    here.finetune.add_examples(_user(here), data, _items(0, 12))
    here.finetune.bulk(_user(here), data, _ids(here, data)[:6], "loeschen")
    sync(mac)
    assert set(_ids(here, data)) != set(_ids(there, data)) and len(_ids(there, data)) == 6
    assert [v["number"] for v in _list(there, data)] == [2, 1]  # looking at them makes no new version
    there.finetune.versions.restore(_user(there), data, "1")
    sync(mac)
    sync(mac)
    assert sorted(_rows(here, data)) == sorted(_rows(there, data)) and len(_rows(here, data)) == 12
    assert [v["reason"] for v in _list(here, data)] == ["zurueck", "auswahl", "anfang"]
