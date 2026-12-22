"""Alle Geräte gleich (0.61.0, 2026-12-01):

- Verbrauch & Kosten: Mac und PC zeigen genau die Beträge, die der Pi ausrechnet – mit ihren eigenen, frischen Zeilen.
- Modelle angleichen: Was ein Gerät lädt oder als Exemplar anlegt, holt jedes andere im Hintergrund nach (oder bietet es
  an); was nicht passt, wird nur angeboten; bewusst Gelöschtes kommt nicht zurück.
- Trainings angleichen: Der Adapter eines woanders trainierten Modells kommt über den Pi – stückweise.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest

from aegis import usage
from aegis.finetune import service as ft_service
from aegis.localai import angleich, models
from aegis.localai.service import local_ai

from .test_sync import fill, move_and_pair, pi, pi_admin, sync  # noqa: F401 – Fixtures
from .test_verbund import _poll_all, run, verbund  # noqa: F401 – Fixture: Pi + Mac + PC
from .test_localai import mac_hw  # noqa: F401


# --- Verbrauch & Kosten: überall dieselbe Anzeige ------------------------------------------------------------------
@pytest.fixture
def paired(admin, pi):  # noqa: F811
    fill(admin)
    move_and_pair(admin, pi)
    usage.forget_remote()
    yield admin, pi_admin(pi)
    usage.forget_remote()


def _row(core, provider, model, tin, tout, calls=1):
    with usage.area("chat"):
        for _ in range(calls):
            usage.record(core, provider, model, tokens_in=tin, tokens_out=tout)


def test_mac_shows_exactly_what_the_pi_computes(paired):
    mac, pi_client = paired
    mac_core, pi_core = mac.app.state.core, pi_client.app.state.core
    sync(mac)
    pi_core.db.x("DELETE FROM usage_daily")
    mac_core.db.x("DELETE FROM usage_daily")
    _row(pi_core, "mistral", "ministral-14b-2512", 2_000_000, 1_000_000)        # Telegram auf dem Pi
    _row(mac_core, "mistral", "mistral-large-latest", 1_000_000, 1_000_000, 2)  # Chat am Mac, noch nicht abgeglichen
    # Der Pi rechnet mit einem eigenen Preis – so sähe es aus, wenn Mac und Pi verschiedene Preislisten hätten
    pi_core.set("usage_prices", json.dumps({"ministral-14b": [1.0, 1.0]}))
    usage.forget_remote()

    on_mac = mac.get("/api/verbrauch").json()
    assert on_mac["source"] == "pi"
    # 3 € (Pi-Zeile mit Pi-Preis) + 2 × (0,50 + 1,50) € (frische Mac-Zeile) = 7 €
    assert on_mac["total_eur"] == pytest.approx(7.0)
    assert on_mac["calls"] == 3
    assert {d["key"] for d in on_mac["devices"]} == {pi_core.sync.node(), mac_core.sync.node()}
    assert on_mac["provider_days"]["mistral"][date.today().isoformat()] == pytest.approx(7.0)
    # Nach dem Abgleich zeigt der Pi (und damit das iPhone) dasselbe
    sync(mac)
    on_pi = pi_client.get("/api/verbrauch").json()
    assert on_pi["source"] == "hier" and on_pi["total_eur"] == pytest.approx(on_mac["total_eur"])
    # Die Startseite nimmt dieselben Zahlen
    usage.forget_remote()
    widget = mac.get("/api/start/daten?w=kosten_verlauf,kosten_3d").json()["kosten_3d"]
    assert widget["total_eur"] == pytest.approx(7.0)
    assert widget["landscape"]["rows"][0]["key"] == "mistral" and widget["landscape"]["rows"][0]["values"][-1] > 0


def test_mac_falls_back_to_own_numbers_when_the_pi_is_away(paired):
    mac, _ = paired
    core = mac.app.state.core
    core.db.x("DELETE FROM usage_daily")
    _row(core, "mistral", "mistral-small-latest", 1_000_000, 1_000_000)

    def offline(base):
        raise OSError("Netz weg")

    core.sync.client_factory = offline
    usage.forget_remote()
    data = mac.get("/api/verbrauch").json()
    assert data["source"] == "lokal" and data["hub_error"]
    assert data["total_eur"] == pytest.approx(0.40)
    page = mac.get("/api/verbrauch").json()  # Fehlschlag wird kurz gemerkt – kein Warten bei jedem Aufruf
    assert page["source"] == "lokal"


def test_pi_only_accepts_the_devices_own_rows(paired):
    mac, pi_client = paired
    pi_core = pi_client.app.state.core
    # Ohne Gerätezugang gibt der Pi nichts heraus
    assert pi_client.post("/api/sync/verbrauch", json={"rows": []}).status_code in (401, 403)
    pi_core.db.x("DELETE FROM usage_daily")
    today = date.today().isoformat()
    forged = [{"id": f"{pi_core.sync.node()}|{today}|mistral|mistral-large-latest|chat", "day": today,
               "node": pi_core.sync.node(), "provider": "mistral", "model": "mistral-large-latest", "calls": 99,
               "tokens_in": 10 ** 9, "tokens_out": 0},
              {"id": f"anderes|{today}|mistral|x|chat", "day": today, "node": "mac", "provider": "mistral",
               "model": "x", "calls": 1, "tokens_in": 10 ** 9, "tokens_out": 0}]
    data = mac.app.state.core.sync.remote("POST", "/api/sync/verbrauch", {"rows": forged})
    assert data["calls"] == 0 and data["total_eur"] == 0  # fremde Knoten und falsche Kennungen fliegen raus


def test_merge_keeps_the_fresher_counter():
    old = {"id": "a", "calls": 3, "tokens_in": 30}
    new = {"id": "a", "calls": 5, "tokens_in": 50}
    assert usage.merge_rows([old], [new]) == [new]
    assert usage.merge_rows([new], [old]) == [new]  # ein älterer Stand vom Gerät überschreibt nichts
    assert len(usage.merge_rows([old], [{"id": "b", "calls": 1}])) == 2


# --- Modelle angleichen --------------------------------------------------------------------------------------------
async def _settle(core):
    service = local_ai(core)
    tasks = [t for t in service._tasks.values() if not t.done()]
    if tasks:
        await asyncio.gather(*tasks)
    service.forget_nodes()


def test_model_downloaded_on_the_pc_comes_to_the_mac_in_the_background(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]

    async def flow():
        await _poll_all(devices)
        plan = await local_ai(mac).angleich.plan()
        await local_ai(mac).angleich.tick()
        await _settle(mac)
        return plan, await local_ai(mac).angleich.plan(fresh=True)

    before, after = run(flow())
    item = next(m for m in before["missing"] if m["name"] == "qwen3:14b")
    assert item["kind"] == "laden" and item["auto"] and item["on"] == ["ROBINS PC"] and item["label"] == "Qwen 3 14B"
    assert before["mode"] == "auto" and before["device"]
    assert "qwen3:14b" in devices["mac"]["fake"].models
    assert not [m for m in after["missing"] if m["name"] == "qwen3:14b"]
    assert mac.db.one("SELECT 1 FROM audit_log WHERE action = 'lokal_angleichen'")


def test_exemplar_is_rebuilt_from_its_base_model(verbund):
    pi, devices = verbund
    mac, pc = devices["mac"]["core"], devices["pc"]["core"]
    devices["pc"]["fake"].models["vera:14b"] = devices["pc"]["fake"].models["qwen3:14b"]
    for core in (mac, pc):  # das Register gleicht sich ab – hier direkt auf beiden Geräten
        models.register_model(core, "vera:14b", "kopie", label="Vera", base="qwen3:14b", meta={"copy_of": "qwen3:14b"})

    async def flow():
        await _poll_all(devices)
        plan = await local_ai(mac).angleich.plan()
        result = await local_ai(mac).angleich.fetch("vera:14b")
        await _settle(mac)
        return plan, result

    plan, result = run(flow())
    item = next(m for m in plan["missing"] if m["name"] == "vera:14b")
    assert item["kind"] == "exemplar" and item["base"] == "qwen3:14b" and item["label"] == "Vera"
    assert result["status"] == "laedt" and result["kind"] == "exemplar"
    fake = devices["mac"]["fake"]
    assert "vera:14b" in fake.models  # Basismodell geladen, Exemplar angelegt
    assert models.get(mac, "vera:14b")["label"] == "Vera"


def test_exemplar_copies_in_seconds_when_the_base_is_there(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]
    devices["pc"]["fake"].models["kai:8b"] = 5 * 1024 ** 3
    models.register_model(mac, "kai:8b", "kopie", label="Kai", base="qwen3:8b", meta={"copy_of": "qwen3:8b"})

    async def flow():
        await _poll_all(devices)
        return await local_ai(mac).angleich.fetch("kai:8b")

    result = run(flow())
    assert result["status"] == "fertig"
    assert "kai:8b" in devices["mac"]["fake"].models and "qwen3:8b" in devices["mac"]["fake"].models


def test_too_big_or_removed_models_are_only_offered(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]
    devices["pc"]["fake"].models["llama3.3:70b"] = 43 * 1024 ** 3
    angleich.note_removed(mac, "qwen3:14b")  # am Mac bewusst gelöscht

    async def flow():
        await _poll_all(devices)
        await local_ai(mac).angleich.tick()
        await _settle(mac)
        return await local_ai(mac).angleich.plan()

    plan = run(flow())
    big = next(m for m in plan["missing"] if m["name"] == "llama3.3:70b")
    assert not big["auto"] and not big["fits"] and "Passt nicht in den Speicher" in big["reason"]
    assert "llama3.3:70b" not in devices["mac"]["fake"].models
    assert "qwen3:14b" not in [m["name"] for m in plan["missing"]] and "qwen3:14b" in plan["removed"]
    assert "qwen3:14b" not in devices["mac"]["fake"].models
    # Wer es bewusst wieder lädt, nimmt den Eintrag zurück
    angleich.note_wanted(mac, "qwen3:14b")
    assert "qwen3:14b" not in angleich.removed(mac)


def test_mode_fragen_only_offers(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]
    mac.set("local_mirror", "fragen")

    async def flow():
        await _poll_all(devices)
        plan = await local_ai(mac).angleich.tick()
        await _settle(mac)
        return plan

    plan = run(flow())
    assert plan["mode"] == "fragen" and [m["name"] for m in plan["missing"]] == ["qwen3:14b"]
    assert "qwen3:14b" not in devices["mac"]["fake"].models
    text = angleich.text(plan)
    assert "bietet fehlende Modelle nur an" in text and "Qwen 3 14B (auf ROBINS PC)" in text


def test_mirror_setting_stays_on_each_device():
    from aegis.sync import LOCAL_SETTINGS

    assert {"local_mirror", "ft_installed"} <= LOCAL_SETTINGS
    assert "local_mirror_removed" not in LOCAL_SETTINGS  # bewusst Gelöschtes gilt für alle Geräte


def test_deleting_a_model_marks_it_removed(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]
    admin = mac.db.one("SELECT * FROM users WHERE role = 'admin'")

    async def flow():
        return await local_ai(mac).delete_model("hier", "qwen3:8b", admin)

    run(flow())
    assert "qwen3:8b" in angleich.removed(mac)


def test_api_and_chat_tool(verbund):
    pi, devices = verbund
    mac = devices["mac"]["core"]
    from aegis.agent.localai_tools import local_ai_sync
    from aegis.agent.tools import ToolContext

    admin = mac.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=mac, user=admin, conversation_id="")

    async def flow():
        await _poll_all(devices)
        shown = await local_ai_sync(ctx)
        changed = await local_ai_sync(ctx, aktion="modus", modus="aus")
        got = await local_ai_sync(ctx, aktion="holen", modell="qwen3:14b")
        await _settle(mac)
        return shown, changed, got

    shown, changed, got = run(flow())
    assert shown["fehlt"][0]["modell"] == "qwen3:14b" and "ROBINS PC" in shown["zusammenfassung"]
    assert changed["modus"] == "aus" and mac.get("local_mirror") == "aus"
    assert "wird auf" in got["erledigt"] and "qwen3:14b" in devices["mac"]["fake"].models


# --- Trainings angleichen: Adapter über den Pi --------------------------------------------------------------------
def test_adapter_travels_over_the_pi_in_pieces(verbund, tmp_path, monkeypatch):
    pi, devices = verbund
    mac, pc = devices["mac"]["core"], devices["pc"]["core"]
    for core in (mac, pc):
        core.finetune = ft_service.FinetuneService(core)
    weights = bytes(range(256)) * 400  # ~100 KB
    peft = tmp_path / "pc-peft"
    peft.mkdir()
    (peft / "adapter_model.safetensors").write_bytes(weights)
    (peft / "adapter_config.json").write_text('{"r": 8}')
    job = {"id": "a1b2c3d4e5f6", "device": pc.sync.node(), "device_name": "ROBINS PC", "params": {"method": "lora"}}

    async def portable(self, j):
        assert j["id"] == "a1b2c3d4e5f6"
        return peft

    monkeypatch.setattr(ft_service.FinetuneService, "portable_adapter", portable)
    monkeypatch.setattr(ft_service.FinetuneService, "job", lambda self, job_id: job)
    monkeypatch.setattr(ft_service, "ADAPTER_CHUNK", 30_000)  # mehrere Stücke

    async def answer_jobs(stop):
        worker = devices["pc"]["worker"]
        while not stop.is_set():
            await worker.poll_once(wait=0.2)
            await asyncio.sleep(0)

    async def flow():
        await _poll_all(devices)
        target = mac.finetune._relay_device_for(job)
        stop = asyncio.Event()
        helper = asyncio.create_task(answer_jobs(stop))
        try:
            got = await mac.finetune._adapter_via_pi(job)
        finally:
            stop.set()
            await helper
        return target, got

    target, got = run(flow())
    assert target == devices["pc"]["device_id"]  # über die Gerätekennung im Verbund gefunden
    assert (got / "adapter_model.safetensors").read_bytes() == weights
    assert json.loads((got / "adapter_config.json").read_text()) == {"r": 8}
    assert not list(got.glob("*.teil"))


def test_newest_training_wins_and_exemplars_do_not_count_by_name(core, monkeypatch):
    from aegis.finetune.service import FinetuneService

    ft = FinetuneService(core)
    rows = [
        {"id": "neu", "model_name": "vera:8b", "finished_at": 200},
        {"id": "alt", "model_name": "vera:8b", "finished_at": 100},
        {"id": "x", "model_name": "aegis-x:v1", "finished_at": 50},
    ]
    monkeypatch.setattr(ft, "_job_out", lambda r: {**r, "result": {"deployed": True}, "base_key": "llama3.2-3b",
                                                     "params": {"method": "lora", "exemplar": "vera:8b"}})

    class _DB:
        def q(self, sql, args=()):
            return rows

    monkeypatch.setattr(FinetuneService, "db", property(lambda self: _DB()))
    latest = ft._latest_trainings()
    assert [j["id"] for j in latest] == ["neu", "x"]  # das ältere Training desselben Exemplars reist nicht mehr


def test_pc_takes_over_the_training_of_an_exemplar_it_already_has(core, monkeypatch):
    """„Vera“ liegt auf dem PC (untrainiert), der Mac hat sie trainiert: Der PC übernimmt das Training im Hintergrund,
    obwohl der Name schon da ist – genau einmal, und ein neueres Training kommt wieder."""
    from aegis.finetune.service import FinetuneService
    from tests.test_finetune import FakeOllama as PcOllama

    ft = FinetuneService(core)
    core.finetune = ft
    ft.ollama_override = PcOllama()
    ft.ollama_override.models.append("vera:3b")
    ft.spread_every = 0
    taken: list[str] = []

    async def take(job, manifest=None):
        taken.append(job["id"])
        return "geraet"

    monkeypatch.setattr(ft, "_take_training", take)

    def job(job_id, finished):
        core.db.x("INSERT INTO ft_jobs(id, name, base_key, params, status, device, result, model_name, created_at, "
                  "finished_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (job_id, "Vera", "llama3.2-3b", json.dumps({"method": "lora", "exemplar": "vera:3b"}), "fertig",
                   "mac-knoten", json.dumps({"deployed": True}), "vera:3b", finished, finished))

    job("aaaaaaaaaaa1", 100)
    run(ft.sync_trainings())
    run(ft.sync_trainings())
    assert taken == ["aaaaaaaaaaa1"]
    assert ft.installed_map() == {"vera:3b": "aaaaaaaaaaa1"}
    copies = json.loads(core.db.val("SELECT result FROM ft_jobs WHERE id = 'aaaaaaaaaaa1'"))["copies"]
    assert copies[ft.node()]["status"] == "ok"  # „Auch auf …“ in der Oberfläche
    assert [t["here"] for t in ft.training_status()] == [True]
    job("aaaaaaaaaaa2", 200)  # neu trainiert am Mac
    assert [t["here"] for t in ft.training_status()] == [False]
    run(ft.sync_trainings())
    assert taken == ["aaaaaaaaaaa1", "aaaaaaaaaaa2"]
    # Ohne das Exemplar hier und mit „Modelle angleichen: fragen“ kommt ein neues trainiertes Modell nicht von selbst
    core.set("local_mirror", "fragen")
    core.db.x("INSERT INTO ft_jobs(id, name, base_key, params, status, device, result, model_name, created_at, "
              "finished_at) VALUES('aaaaaaaaaaa3','Neu','llama3.2-3b','{}','fertig','mac-knoten','{\"deployed\": true}',"
              "'aegis-neu:v1',300,300)")
    run(ft.sync_trainings())
    assert taken == ["aaaaaaaaaaa1", "aaaaaaaaaaa2"]
