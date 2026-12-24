"""Starts Ægis for the browser test of the recordings page (e2e/aufnahmen.mjs).

A stand-in plays Plaud's server (tests/plaud_server.py), a scripted model finds the tasks. ``POST /e2e/zustimmen`` plays the user who
agrees on Plaud's page and returns the address Plaud sends the browser to; ``POST /e2e/neu`` records one more conversation. No network
needed. With ``AEGIS_E2E_ENGLISH=1`` the conversations are English, for the pictures in the docs.
"""
from __future__ import annotations

import io
import json
import math
import os
import struct
import sys
import time
import wave
from pathlib import Path

import uvicorn
from fastapi import Body

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.osint import ai  # noqa: E402
from aegis.plaud import auswerten  # noqa: E402
from tests.plaud_server import PlaudServer, recording  # noqa: E402

ENGLISH = os.environ.get("AEGIS_E2E_ENGLISH") == "1"
LONG = int(os.environ.get("AEGIS_E2E_LINES") or 0)  # so many extra lines, to measure a very long transcript
WEEKDAY = time.strftime("%Y-%m-%d", time.localtime(time.time() + 4 * 86400))


def when(days: float, hour: float) -> int:
    today = time.localtime()
    midnight = time.mktime((today.tm_year, today.tm_mon, today.tm_mday, 0, 0, 0, 0, 0, -1))
    return int((midnight - days * 86400 + hour * 3600) * 1000)


DE = {
    "titles": ["Umbau Lagerhalle: Planung", "Telefonat Spedition", "Jour fixe Team", "Idee für das Café", "Gespräch auf dem Parkplatz"],
    "talk": [("Robin", "Guten Morgen Henrik, schön, dass es klappt. Fangen wir mit dem Boden an."),
             ("Henrik", "Der Boden muss als Erstes raus. Darunter ist die alte Leitung, die wir nicht überbauen dürfen."),
             ("Henrik", "Ich schicke dir bis Montag das Angebot für den neuen Boden."),
             ("Robin", "Gut. Was ist mit dem Brandschutz?"),
             ("Henrik", "Dafür brauchen wir den Grundriss mit den Fluchtwegen. Den alten kann ich nicht verwenden."),
             ("Robin", "Den habe ich. Ich lade den Grundriss heute noch in den gemeinsamen Ordner."),
             ("Mara", "Von mir noch eine Frage zum Zeitplan. Die Regale kommen in der dritten Märzwoche."),
             ("Mara", "Wenn der Boden dann nicht fertig ist, stehen die Paletten im Hof."),
             ("Henrik", "Bis dahin sind wir fertig, wenn wir im Februar anfangen."),
             ("Robin", "Dann halten wir Februar fest. Das Budget bleibt bei 85.000 Euro."),
             ("Mara", "Ich rufe die Spedition an und verschiebe die Lieferung um eine Woche nach hinten, zur Sicherheit."),
             ("Robin", "Sehr gut. Dann sehen wir uns nächste Woche vor Ort.")],
    "summary": "## Ergebnis\n\nDer Umbau startet im **Februar**. Zuerst wird der Boden erneuert, danach folgen Brandschutz und Regale.\n\n"
               "## Wichtige Punkte\n\n- Unter dem alten Boden liegt eine Leitung, die nicht überbaut werden darf.\n- Für den Brandschutz fehlt ein "
               "aktueller Grundriss mit Fluchtwegen.\n- Die Regale kommen in der dritten Märzwoche.\n- Das Budget bleibt bei 85.000 Euro.",
    "marks": ["Leitung unter dem Boden", "Budget"],
    "tasks": [("Angebot für den neuen Boden schicken", "Henrik", WEEKDAY, "Ich schicke dir bis Montag das Angebot für den neuen Boden"),
              ("Grundriss in den gemeinsamen Ordner laden", "Robin", "", "Ich lade den Grundriss heute noch in den gemeinsamen Ordner"),
              ("Lieferung der Regale um eine Woche verschieben", "Mara", "", "Ich rufe die Spedition an und verschiebe die Lieferung um eine Woche")],
    "short": ["Emre bestätigt die Abholung am Donnerstag um 9 Uhr. Rampe 2 bleibt bis 11 Uhr frei.",
              "Die neuen Kassenzeiten gelten ab Januar. Greta übernimmt die Einarbeitung der beiden Aushilfen.",
              "Ein kleines Café im vorderen Teil der Halle, mit Blick auf den Hafen und eigener Röstung."],
    "more": "Rückruf Steuerberaterin"}
EN = {
    "titles": ["Warehouse conversion: planning", "Call with the carrier", "Team weekly", "Idea for the café", "Talk in the car park"],
    "talk": [("Alex", "Good morning Henry, glad this works out. Let’s start with the floor."),
             ("Henry", "The floor has to go first. The old pipe runs underneath, and we can’t build over it."),
             ("Henry", "I’ll send you the quote for the new floor by Monday."),
             ("Alex", "Good. What about fire safety?"),
             ("Henry", "For that we need the floor plan with the escape routes. I can’t use the old one."),
             ("Alex", "I have it. I’ll upload the floor plan to the shared folder today."),
             ("Mara", "One question about the schedule. The shelves arrive in the third week of March."),
             ("Mara", "If the floor isn’t finished by then, the pallets will stand in the yard."),
             ("Henry", "We’ll be done by then if we start in February."),
             ("Alex", "Then February it is. The budget stays as planned."),
             ("Mara", "I’ll call the carrier and move the delivery back by a week, just to be safe."),
             ("Alex", "Very good. See you on site next week.")],
    "summary": "## Result\n\nThe conversion starts in **February**. The floor comes first, then fire safety and shelves.\n\n## Key points\n\n"
               "- A pipe runs under the old floor and must not be built over.\n- Fire safety needs a current floor plan with escape routes.\n"
               "- The shelves arrive in the third week of March.\n- The budget stays as planned.",
    "marks": ["Pipe under the floor", "Budget"],
    "tasks": [("Send the quote for the new floor", "Henry", WEEKDAY, "I’ll send you the quote for the new floor by Monday"),
              ("Upload the floor plan to the shared folder", "Alex", "", "I’ll upload the floor plan to the shared folder today"),
              ("Move the shelf delivery back by a week", "Mara", "", "I’ll call the carrier and move the delivery back by a week")],
    "short": ["Emre confirms the pickup on Thursday at 9. Ramp 2 stays free until 11.",
              "The new till hours apply from January. Greta trains the two temporary staff.",
              "A small café in the front part of the hall, with a view of the harbour and its own roast."],
    "more": "Tax adviser called back"}
TEXT = EN if ENGLISH else DE


def tone(seconds: int = 90) -> bytes:
    """A quiet tone, so that the player has something real to play."""
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(8000)
        second = b"".join(struct.pack("<h", int(900 * math.sin(2 * math.pi * 220 * i / 8000))) for i in range(8000))
        sound.writeframes(second * seconds)
    return out.getvalue()


def recordings() -> list[dict]:
    lines = [(3000 + i * 6500, who, text) for i, (who, text) in enumerate(TEXT["talk"])]
    lines += [(90000 + i * 4000, "Robin" if i % 3 else "Henrik", f"Satz {i} aus einem sehr langen Gespräch über den Umbau.") for i in range(LONG)]
    titles, short = TEXT["titles"], TEXT["short"]
    said = TEXT["talk"][0][0]
    return [
        recording("a1", titles[0], when(0, 0.2), 24, lines, TEXT["summary"], [(10000, TEXT["marks"][0]), (62000, TEXT["marks"][1])]),
        recording("a2", titles[1], when(1, 16.5), 6, [(0, said, short[0])], short[0]),
        recording("a3", titles[2], when(1, 9), 96, [(0, said, short[1])], short[1]),
        recording("a4", titles[3], when(5, 20.2), 3, [(0, said, short[2])], short[2]),
        recording("a5", titles[4], when(0, 0.1), 2)]


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    plaud = PlaudServer(recordings())
    plaud.sound, plaud.sound_type = tone(), "audio/wav"
    app.state.core.http_transport = plaud.transport()

    async def ask(core, target, messages, temperature=0.1):
        text = messages[0]["content"]
        found = [{"titel": t, "person": who, "faellig": due, "zitat": quote} for t, who, due, quote in TEXT["tasks"] if quote in text]
        return json.dumps({"kernpunkte": ["…"], "aufgaben": found}), "Demo"

    ai.ask = ask
    auswerten.target = lambda core: ("mistral", "mistral-small-latest")

    @app.post("/e2e/zustimmen")
    def agree(url: str = Body(..., embed=True)):
        return {"address": plaud.agree(url)}

    @app.post("/e2e/neu")
    def another():
        plaud.recordings.append(recording("a6", TEXT["more"], int(time.time() * 1000), 4, [(0, "Robin", TEXT["short"][0])], TEXT["short"][0]))
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
