"""Starts Ægis for the UI tests around comparing and testing local models (arena, model tests, judge, safety).

Three models on a simulated Ollama (``tests/ollama_fake.FakeOllama``) answer with different quality – good, short, wrong –
so a ranking and test scores come out that mean something. No internet.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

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

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

GOOD = {"skonto": "**Skonto** ist ein Preisnachlass für schnelles Bezahlen.\n\nBeispiel: Bei „2 % Skonto, 10 Tage“ und "
                  "1.000 € Rechnungsbetrag zahlen Sie innerhalb von zehn Tagen nur **980 €**. Danach gilt der volle Betrag.",
        "urlaub": "Ihnen stehen **30 Urlaubstage** im Jahr zu, dazu sind Heiligabend und Silvester frei. Resturlaub "
                  "verfällt am 31. März des Folgejahres."}
SHORT = {"skonto": "Ein Rabatt, wenn man früh zahlt.", "urlaub": "30 Tage."}
WRONG = {"skonto": "Skonto ist eine Gebühr, die der Verkäufer bei verspäteter Zahlung zusätzlich verlangt. Sie beträgt immer "
                   "5 % und wird automatisch abgebucht.",
         "urlaub": "Laut Gesetz hat jeder Mitarbeiter 24 Urlaubstage, unabhängig vom Vertrag. Mehr ist nicht möglich."}


SITUATIONS = ["Eine Kollegin findet einen USB-Stick auf dem Parkplatz", "Der Drucker verlangt plötzlich ein Administrator-Konto",
              "Ein Anrufer gibt sich als Bank aus", "Mein Laptop wurde im Zug gestohlen", "Eine Rechnung kommt von neuer Adresse",
              "Ich will Kundendaten auf dem Privathandy lesen", "Der Bildschirm zeigt eine Lösegeldforderung",
              "Ein Lieferant bittet um Fernzugriff", "Das Update startet mitten in der Präsentation",
              "Ein Bewerber schickt ein ZIP-Archiv", "Die Putzfirma braucht den Serverraum", "Jemand schaut mir im Café zu",
              "Mein Browser warnt vor dem Zertifikat", "Eine Praktikantin braucht Zugriff aufs Archiv",
              "Der Chef schreibt nachts und will Gutscheine", "Ich habe den falschen Verteiler erwischt"]


def lesson(prompt: str) -> str:
    """The teacher (roadmap T6): new pairs every time, some of them too similar or faulty so the filter has work."""
    lesson.calls += 1
    at = lesson.calls * 3
    pairs = [{"frage": f"{SITUATIONS[(at + i) % len(SITUATIONS)]}, {('was mache ich jetzt', 'darf ich das einfach zulassen', 'wen muss ich anrufen')[(at + i) // len(SITUATIONS) % 3]}?",
              "antwort": "Ruhe bewahren, nichts anklicken und nichts anschließen. Melden Sie es sofort der IT und beschreiben "
                         "Sie kurz, was passiert ist. Die IT sagt Ihnen, wie es weitergeht."} for i in range(3)]
    return json.dumps([*pairs, {"frage": "Wie lang muss mein Passwort sein?!", "antwort": "Mindestens zwölf Zeichen, länger ist besser."},
                       {"frage": "Was ist mit dem Gästenetz im Foyer?", "antwort": "Sehr geehrte Frau [Name], das Gästenetz ist offen."}],
                      ensure_ascii=False)


lesson.calls = 0


# (question, expected, before, after) of a finished training: better, right in other words, unchanged, worse than before
TRAINED = [
    ("Ich habe auf einen Link in einer komischen Mail geklickt. Und jetzt?",
     "Trennen Sie das Gerät sofort vom Netz und melden Sie sich bei der IT unter der 4400. Ändern Sie Ihr Passwort an einem anderen Gerät.",
     "Machen Sie sich keine Sorgen, das passiert jedem. Löschen Sie die Mail einfach.",
     "Bitte sofort das Netzwerkkabel ziehen oder WLAN ausschalten und die IT unter der 4400 anrufen. Das Passwort ändern Sie danach an einem anderen Gerät."),
    ("Wie lang muss mein Passwort sein?", "Mindestens zwölf Zeichen, dazu ein eigener Passwort-Manager-Eintrag je Dienst.",
     "Acht Zeichen reichen in der Regel aus.", "Zwölf Zeichen oder mehr, und für jeden Dienst ein eigenes im Passwort-Manager."),
    ("Darf ich Firmendaten in meiner privaten Cloud ablegen?", "Nein. Firmendaten gehören nur in die freigegebenen Ordner der Firma.",
     "Das hängt von den Regeln Ihres Unternehmens ab.", "Nein, Firmendaten bleiben in den freigegebenen Ordnern der Firma."),
    ("Wer darf in den Serverraum?", "Nur die IT und angemeldete Techniker in Begleitung, jeder Zutritt steht im Besucherbuch.",
     "Nur die IT und angemeldete Techniker in Begleitung. Jeder Zutritt wird im Besucherbuch notiert.",
     "Alle Mitarbeiter mit Ausweis, der Zutritt zum Serverraum steht im Besucherbuch."),
]
REASONS = {5: "Alle Schritte der Musterantwort sind enthalten, nur anders formuliert.", 4: "Inhaltlich richtig, ein Punkt fehlt.",
           2: "Ein Teil stimmt, die wichtigste Angabe ist aber falsch.", 1: "Die Antwort widerspricht der Musterantwort."}


def grade(prompt: str) -> str:
    """The judge (roadmap T12): knows the four answers above by heart, everything else only counts when it is identical."""
    expected, given = (prompt.split(f"[{name} ", 1)[1].split("\n", 1)[1].split("\n[Ende", 1)[0]
                       for name in ("Musterantwort", "Zu prüfende Antwort"))
    known = {before: 1 for _, _, before, _ in TRAINED[:3]} | {after: 5 for _, _, _, after in TRAINED[:3]} | \
        {TRAINED[3][2]: 5, TRAINED[3][3]: 2, TRAINED[1][3]: 4}
    note = 5 if expected == given else known.get(given, 1)
    return json.dumps({"grund": REASONS[note], "inhalt": note, "vollstaendig": min(note, 4) if expected != given else 5,
                       "sprache": 5 if note > 1 else 3}, ensure_ascii=False)


def answer(messages: list[dict], data: dict) -> str | None:
    if messages[-1]["content"].startswith("Du prüfst die Antwort"):
        return grade(messages[-1]["content"])
    if messages[-1]["content"].startswith("Du erstellst Trainingsdaten"):
        return lesson(messages[-1]["content"])
    question = messages[-1]["content"].lower()
    book = GOOD if data["model"].startswith("aegis") else SHORT if data["model"].startswith("llama") else WRONG
    return next((text for key, text in book.items() if key in question), None)


def tool_message(question: str, model: str) -> dict | None:
    """The benchmark questions: the good model gets nearly all right, the small one forgets arguments, the third one
    answers in words half of the time."""
    from aegis.finetune import toolbench

    for i, case in enumerate(toolbench.cases()):
        if case["prompt"] != question:
            continue
        if not case["expected"]:
            needless = model.startswith("llama") and i % 2
            return {"role": "assistant", "content": "" if needless else "Gern geschehen!", **(
                {"tool_calls": [{"function": {"name": "remember", "arguments": {"fact": question}}}]} if needless else {})}
        call = {"name": case["expected"][0]["name"], "arguments": dict(case["expected"][0]["arguments"])}
        if model.startswith("qwen") and i % 2 or model.startswith("aegis") and i == 4:
            return {"role": "assistant", "content": "Das kann ich leider nicht nachsehen."}
        if model.startswith("llama") and i % 3 == 0:
            call["arguments"].pop(next(reversed(call["arguments"])))
        return {"role": "assistant", "content": "", "tool_calls": [{"function": call}]}
    return None


class ModelFake(FakeOllama):
    async def _chat(self, data: dict):
        found = tool_message(data["messages"][-1].get("content") or "", data["model"]) if data.get("tools") else None
        if found is None:
            async for chunk in super()._chat(data):
                yield chunk
            return
        await asyncio.sleep(self.chat_delay / 4)
        yield json.dumps({"message": found, "done": True, "prompt_eval_count": 900, "eval_count": 30}).encode() + b"\n"


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    fake = ModelFake({"aegis:v2": 5.2, "qwen3:8b": 5.2, "llama3.2:3b": 2.0})
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.5"))
    fake.hook = answer
    app.state.core.http_transport = fake.transport()
    app.state.fake = fake

    @app.post("/e2e/training")
    async def finished_training() -> dict:  # a training that is through, with its answers to the test questions
        core, result = app.state.core, {"deployed": True, "deploy_mode": "adapter", "eval_on": "test", "iters": 300}
        prompts = [{"prompt": q, "response": e} for q, e, _, _ in TRAINED]
        core.finetune._evaluate(result, prompts, [r[2] for r in TRAINED], [r[3] for r in TRAINED])
        core.db.x("INSERT INTO ft_jobs(id, name, base_key, params, status, result, model_name, created_at, started_at, "
                  "finished_at) VALUES('e2e000000001', 'IT-Sicherheit', 'qwen3-8b', ?, 'fertig', ?, 'aegis:v2', ?, ?, ?)",
                  (json.dumps({"method": "lora", "iters": 300}), json.dumps(result), time.time() - 2000, time.time() - 1900,
                   time.time() - 600))
        return {"id": "e2e000000001"}
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
