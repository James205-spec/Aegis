"""Feintuning: ehrliche Speicherprüfung (Batch × Länge × Wortschatz), automatisch kleiner bei Überlauf und
Datensätze, die vor dem Training aufbereitet werden (säubern, Doppeltes/Leeres raus, zu Langes kürzen)."""
from __future__ import annotations

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.db import now
from aegis.finetune import catalog
from aegis.finetune import dataset as ds

from .test_finetune import MAC_16, MAC_36, _ctx, run

LONG = ("Die Firewall prüft jede Verbindung zwischen dem Firmennetz und dem Internet. " * 160).strip()


def make_dataset(client, examples: list[dict], name: str = "Lang") -> dict:
    created = client.post("/api/finetune/datasets", json={"name": name, "kind": "frei"}).json()
    response = client.post(f"/api/finetune/datasets/{created['id']}/examples", json={"items": examples})
    assert response.status_code == 200, response.text
    return client.get(f"/api/finetune/datasets/{created['id']}").json()


def plan(client, dataset_id: str, model: str, **body) -> dict:
    response = client.post("/api/finetune/plan", json={"dataset_id": dataset_id, "base_model": model, **body})
    assert response.status_code == 200, response.text
    return response.json()


# --- Speicher -----------------------------------------------------------------------------------------------
def test_memory_counts_batch_length_and_vocabulary():
    gemma = catalog.BY_KEY["gemma3-12b"]
    mistral = catalog.BY_KEY["mistral-7b"]
    # bisher geplant: Batch 4 × 2.048 Tokens – braucht viel mehr als die Gewichte (7,5 GB), mehr als ein 36-GB-Mac hat
    assert catalog.train_memory(gemma, "lora", 4, 2048, 16, 16, True) > catalog.usable_memory(MAC_36)
    assert catalog.train_memory(gemma, "lora", 1, 512, 16, 16, True) < 13
    # der Wortschatz zählt: gleiche Größe, aber Gemma (262.144 Wörter) braucht mehr als Mistral (32.768)
    assert catalog.train_memory(gemma, "lora", 2, 1024) - gemma.weights_gb > \
        catalog.train_memory(mistral, "lora", 2, 1024) - mistral.weights_gb
    assert catalog.train_memory(mistral, "lora", 4, 2048, checkpoint=False) > \
        catalog.train_memory(mistral, "lora", 4, 2048, checkpoint=True)
    want = {"batch_size": 4, "max_seq_length": 2048, "num_layers": 16, "rank": 16, "grad_checkpoint": True}
    chosen = catalog.choose_settings(gemma, MAC_36, "lora", want)
    assert chosen["fits"] and chosen["need_gb"] <= catalog.usable_memory(MAC_36) * 0.92
    assert chosen["batch_size"] < 4 and chosen["reduced"]
    # vom Nutzer fest gewählt bleibt fest – dann wird eben anderes verkleinert
    fixed = catalog.choose_settings(gemma, MAC_36, "lora", want, {"batch_size"})
    assert fixed["batch_size"] == 4 and fixed["max_seq_length"] < 2048
    # kurze Beispiele: nichts zu verkleinern
    short = catalog.choose_settings(mistral, MAC_16, "lora", {**want, "max_seq_length": 384})
    assert short["fits"] and not short["reduced"] and short["batch_size"] == 4
    # passt gar nicht
    huge = catalog.choose_settings(catalog.BY_KEY["mistral-small-24b"], MAC_16, "lora", want)
    assert not huge["fits"]


def test_plan_picks_settings_that_fit_and_explains_them(admin, core):
    core.finetune.hardware_override = MAC_36
    long_ds = make_dataset(admin, [{"prompt": f"Erkläre Regel {i} ausführlich.", "response": LONG + f" Regel {i}."}
                                   for i in range(30)])
    p = plan(admin, long_ds["id"], "gemma3-12b")
    params = p["params"]
    assert params["memory_gb"] <= p["fit"]["usable_gb"] and not p["warning"]
    assert params["batch_size"] < 4 and params["grad_accumulation_steps"] * params["batch_size"] >= 4
    assert p["fit"]["level"] == "knapp" and p["fit"]["need_gb"] == params["memory_gb"]
    assert any("Grafikspeicher" in n and "gesammelt" in n for n in p["notes"])
    assert any("lange Beispiele gekürzt" in n for n in p["notes"]) == (params["max_seq_length"] < 2900)  # whole where it fits (T20)
    # kurze Beispiele: kurze Höchstlänge, volle Batch, keine Verkleinerung
    short_ds = make_dataset(admin, [{"prompt": f"Frage {i}?", "response": f"Kurze Antwort {i}."} for i in range(30)],
                            "Kurz")
    q = plan(admin, short_ds["id"], "mistral-7b")["params"]
    assert q["max_seq_length"] == 256 and q["batch_size"] == 4 and not q["memory_reduced"]
    # Expertenmodus: feste Batch bleibt
    fixed = plan(admin, long_ds["id"], "gemma3-12b", overrides={"batch_size": 4})["params"]
    assert fixed["batch_size"] == 4 and fixed["max_seq_length"] < 2048
    # passt auch klein nicht → klare Meldung statt Abbruch beim ersten Schritt
    core.finetune.hardware_override = MAC_16
    big = plan(admin, long_ds["id"], "mistral-small-24b")
    assert "zu groß" in big["warning"] and "kleinsten Einstellungen" in big["warning"]


def test_out_of_memory_restarts_once_with_smaller_settings(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = make_dataset(admin, [{"prompt": f"Frage {i}?", "response": f"Antwort {i}."} for i in range(30)])
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b"}).json()
    ft = core.finetune
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = 'mac' WHERE id = ?", (job["id"],))
    error = "[METAL] Command buffer execution failed: Insufficient Memory (kIOGPUCommandBufferCallbackErrorOutOfMemory)"
    assert ft._retry_smaller(job["id"], error)
    again = ft.job(job["id"])
    assert again["status"] == "wartet" and again["params"]["batch_size"] == 1 and again["params"]["auto_smaller"]
    assert again["params"]["grad_checkpoint"] and again["params"]["max_seq_length"] <= 1024
    assert again["params"]["grad_accumulation_steps"] >= 4
    core.db.x("UPDATE ft_jobs SET status = 'laeuft' WHERE id = ?", (job["id"],))
    assert not ft._retry_smaller(job["id"], error)  # nur einmal – danach ehrlicher Fehler
    assert not ft._retry_smaller(job["id"], "Netzwerkfehler")
    assert "kleinsten Einstellungen" in ft._explain("CUDA out of memory. Tried to allocate 2.00 GiB", [])


def test_ollama_models_are_unloaded_before_training(core):
    class Busy:
        def __init__(self):
            self.unloaded = []

        async def ps(self):
            return [{"name": "gemma3:12b"}, {"name": "aegis:latest"}]

        async def unload(self, name):
            self.unloaded.append(name)

    fake = Busy()
    core.finetune.ollama_override = fake
    assert run(core.finetune._free_gpu()) == ["gemma3:12b", "aegis:latest"] == fake.unloaded
    core.finetune.ollama_override = object()  # kein Ollama: kein Fehler
    assert run(core.finetune._free_gpu()) == []


# --- Aufbereiten -----------------------------------------------------------------------------------------------
def test_prepare_cleans_dedupes_and_shortens():
    items = [
        {"prompt": "<p>Was ist&nbsp;eine Firewall?</p>", "response": "Ein Filter&amp;Wächter.<br>Mehr nicht."},
        {"prompt": "Was ist eine Firewall?", "response": "Ein Filter&Wächter.\nMehr nicht."},  # doppelt nach Säubern
        {"prompt": "Leer?", "response": "  …  "},
        {"prompt": "", "response": "ohne Frage"},
        {"prompt": "Lang?", "response": LONG},
        {"prompt": "Kontext:\n" + LONG + "\nFrage: Was prüft die Firewall?", "response": "Jede Verbindung."},
        {"prompt": "Zeile​ mit\r\nunsichtbaren   Zeichen", "response": "Ok."},
    ]
    out, report = ds.prepare(items, "System", 512)
    assert out[0]["prompt"] == "Was ist eine Firewall?" and out[0]["response"] == "Ein Filter&Wächter.\nMehr nicht."
    assert (report["duplicates"], report["empty"], report["shortened"], report["after"]) == (1, 2, 2, 4)
    assert all(ds.estimate_tokens(e["prompt"]) + ds.estimate_tokens(e["response"]) + 14 <= 512 for e in out)
    long_answer = next(e for e in out if e["prompt"] == "Lang?")["response"]
    assert long_answer.endswith(".") and len(long_answer) < len(LONG)  # an einer Satzgrenze gekürzt
    context = next(e for e in out if e["prompt"].startswith("Kontext"))["prompt"]
    assert context.endswith("Frage: Was prüft die Firewall?") and "[…]" in context  # die Frage am Ende bleibt
    assert out[-1]["prompt"] == "Zeile mit\nunsichtbaren Zeichen"
    assert items[0]["prompt"].startswith("<p>")  # Eingabe bleibt unverändert
    assert ds.prepare_summary(report) == "2 lange Beispiele gekürzt, 1 doppeltes entfernt, 2 leere entfernt"


def test_prepare_dataset_permanently_and_in_chat(admin, core):
    dataset = make_dataset(admin, [
        {"prompt": "Frage A?", "response": "Antwort A."}, {"prompt": "Frage A?", "response": "Antwort A."},
        {"prompt": "Frage B?", "response": LONG * 7}, {"prompt": "<b>Frage C?</b>", "response": "Antwort C."}] +
        [{"prompt": f"Frage {i}?", "response": f"Antwort {i}."} for i in range(12)])
    # die zweite „Frage A?“ ist Testfrage → die bleibt, das Trainingsbeispiel geht
    dup = [e for e in admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?limit=50").json()["items"]
           if e["prompt"] == "Frage A?"]
    core.db.x("UPDATE ft_examples SET split = 'test' WHERE id = ?", (max(e["id"] for e in dup),))
    r = admin.post(f"/api/finetune/datasets/{dataset['id']}/prepare").json()
    # „<b>Frage C?</b>“ wurde schon beim Hinzufügen gesäubert – geändert wird nur das gekürzte Beispiel
    assert (r["duplicates"], r["shortened"], r["removed"]) == (1, 1, 1) and r["changed"] == 1
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?limit=50").json()["items"]
    assert sum(e["prompt"] == "Frage A?" for e in items) == 1
    assert next(e for e in items if e["prompt"] == "Frage A?")["split"] == "test"
    assert any(e["prompt"] == "Frage C?" for e in items)
    assert len(next(e for e in items if e["prompt"] == "Frage B?")["response"]) < len(LONG) * 7
    again = admin.post(f"/api/finetune/datasets/{dataset['id']}/prepare").json()
    assert again["summary"] == "" and again["removed"] == 0
    out = run(TOOLS_BY_NAME["finetune_dataset"].handler(_ctx(core), action="aufbereiten", dataset=dataset["name"]))
    assert out["aufbereitet"] and out["ergebnis"] == "nichts zu tun"


def test_training_data_is_prepared_and_bulk_imports_skip_known(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = make_dataset(admin, [{"prompt": f"Frage {i}?", "response": LONG} for i in range(14)])
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                 "overrides": {"max_seq_length": 512}}).json()
    prep = core.finetune._prepare(core.finetune.job(job["id"]))
    for chat in prep["chats"]["train"]:
        text = " ".join(m["content"] for m in chat["messages"])
        assert ds.estimate_tokens(text) < 512
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    core.finetune.add_examples(user, dataset["id"], [{"prompt": "Bekannt?", "response": "Schon da."}])
    added = core.finetune.add_examples(user, dataset["id"], [{"prompt": "Bekannt?", "response": "Schon  da."},
                                                             {"prompt": "Neu?", "response": "Ja."},
                                                             {"prompt": "Neu?", "response": "Ja."}], origin="web")
    assert added == 1
    core.db.x("INSERT INTO ft_examples(dataset_id, prompt, response, source, origin, approved, created_at) "
              "VALUES(?,?,?,?,?,?,?)", (dataset["id"], "x", "y", "", "manuell", 1, now()))
    assert core.finetune.dataset(dataset["id"])["examples"] == 17
