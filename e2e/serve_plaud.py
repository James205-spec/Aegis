"""Starts Ægis for the browser test of the recordings page (e2e/aufnahmen.mjs).

A stand-in plays Plaud's server (tests/plaud_server.py), a scripted model tells to-dos, calls and meetings apart and reads them, and puts
those about the same project into one topic; it also reads them for the knowledge net (``POST /e2e/netz`` does one round). ``POST /e2e/zustimmen`` plays the user who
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
from aegis.netz import merken  # noqa: E402
from aegis.osint import ai  # noqa: E402
from aegis.plaud import auswerten  # noqa: E402
from tests.plaud_server import PlaudServer, recording  # noqa: E402

ENGLISH = os.environ.get("AEGIS_E2E_ENGLISH") == "1"
LONG = int(os.environ.get("AEGIS_E2E_LINES") or 0)  # so many extra lines, to measure a very long transcript
WEEKDAY = time.strftime("%Y-%m-%d", time.localtime(time.time() + (7 - time.localtime().tm_wday) * 86400))  # next Monday


def when(days: float, hour: float) -> int:
    today = time.localtime()
    midnight = time.mktime((today.tm_year, today.tm_mon, today.tm_mday, 0, 0, 0, 0, 0, -1))
    return int((midnight - days * 86400 + hour * 3600) * 1000)


DE = {
    "titles": ["Umbau Lagerhalle: Planung", "Telefonat Spedition", "Jour fixe Team", "Gespräch auf dem Parkplatz", "Heute erledigen"],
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
    "topics": ["Zuerst wird der Boden erneuert, weil darunter eine alte Leitung liegt.", "Für den Brandschutz fehlt noch der Grundriss mit den Fluchtwegen.",
               "Die Regale kommen in der dritten Märzwoche, bis dahin soll der Boden fertig sein."],
    "decided": [("Der Umbau beginnt im Februar.", "Dann halten wir Februar fest"), ("Das Budget bleibt bei 85.000 Euro.", "Das Budget bleibt bei 85.000 Euro")],
    "about": "Der Umbau der Lagerhalle ist geplant: Er beginnt im Februar mit dem Boden, danach folgen Brandschutz und Regale.",
    "own": [("Also, was steht heute an. Ich muss die Rechnung an das Hotel Seeblick schicken.", "Rechnung an das Hotel Seeblick schicken"),
            ("Dann Kaffeefilter bestellen, zwei Kartons.", "Zwei Kartons Kaffeefilter bestellen"),
            ("Und Greta wegen der Schichten im Januar fragen.", "Greta wegen der Schichten im Januar fragen")],
    "call": [("Emre", "Spedition Hansen, Emre am Apparat."), ("Robin", "Hallo, hier ist Robin Falk. Es geht um die Abholung am Donnerstag."),
             ("Emre", "Ja, wir kommen um neun Uhr an Rampe zwei."), ("Robin", "Es sind vierzehn Paletten geworden, passt das noch?"),
             ("Emre", "Vierzehn kriegen wir unter, das kostet achtzig Euro mehr."), ("Robin", "Einverstanden. Weißt du schon, welcher Fahrer kommt?"),
             ("Emre", "Das kann ich noch nicht sagen."), ("Robin", "Gut. Ich mache die Frachtpapiere bis Mittwoch fertig. Auf Wiederhören.")],
    "agreed": [("Die Abholung ist am Donnerstag um 9 Uhr an Rampe 2.", "wir kommen um neun Uhr an Rampe zwei"),
               ("Alle vierzehn Paletten kommen mit, das kostet 80 Euro mehr.", "Vierzehn kriegen wir unter, das kostet achtzig Euro mehr")],
    "open": ("Welcher Fahrer kommt, steht noch nicht fest.", "Weißt du schon, welcher Fahrer kommt"),
    "call_about": "Die Abholung am Donnerstag ist bestätigt, auch mit zwei Paletten mehr.", "carrier": "Emre (Spedition Hansen)",
    "papers": ("Frachtpapiere bis Mittwoch fertig machen", "Ich mache die Frachtpapiere bis Mittwoch fertig"),
    "why": {"todo": "Eine Person zählt eigene Erledigungen auf", "anruf": "Jemand meldet sich mit Firma und „am Apparat“",
            "besprechung": "Drei Personen planen gemeinsam den Umbau", "notiz": "Eigene Gedanken ohne Erledigungen"},
    "short": ["Emre bestätigt die Abholung am Donnerstag um 9 Uhr. Rampe 2 bleibt bis 11 Uhr frei.",
              "Die neuen Kassenzeiten gelten ab Januar. Greta übernimmt die Einarbeitung der beiden Aushilfen."],
    "more": "Rückruf Steuerberaterin",
    # Three recordings about the café: (title, days ago, hour, is a call, lines)
    "cafe": [("Idee für das Café", 5, 20.2, False, ["Mir ist was eingefallen. Im vorderen Teil der Halle könnte ein kleines Café rein, mit Blick auf den Hafen.",
                                                    "Die Röstung soll man vom Tresen aus sehen, das gibt es hier noch nirgends.", "Vielleicht zwanzig Plätze, mehr nicht."]),
             ("Café, noch ein paar Gedanken", 3, 7.6, False, ["Noch mal zum Café. Morgens kommen die Leute aus den Büros nebenan, also muss es ab halb acht offen sein.",
                                                              "Kuchen könnten wir von der Bäckerei Lindner nehmen, statt selbst zu backen.",
                                                              "Ich weiß noch nicht, ob wir für zwanzig Plätze eine eigene Toilette brauchen."]),
             ("Anruf Hausverwaltung", 2, 11, True, ["Hausverwaltung Nordhafen, Behrens am Apparat.", "Robin Falk, guten Tag. Es geht um ein Café in unserer Halle.",
                                                    "Grundsätzlich geht das. Sie brauchen dafür eine Nutzungsänderung vom Bauamt.", "Wie lange dauert so was?",
                                                    "Rechnen Sie mit drei Monaten.", "Dann kümmere ich mich gleich im Januar darum. Auf Wiederhören."])],
    "fire": ("Nachtrag zum Umbau", ["Für den Umbau noch: Der Brandschutzprüfer hat erst in der zweiten Januarwoche Zeit.", "Bis dahin sollte der Grundriss mit den Fluchtwegen fertig sein."]),
    "cafe_note": ["Ein kleines Café im vorderen Teil der Halle, mit Blick auf den Hafen und eigener Röstung.",
                  "Früh öffnen für die Büros nebenan, Kuchen von der Bäckerei Lindner.", "Ein Café in der Halle ist möglich, braucht aber eine Nutzungsänderung."],
    "topics_made": [("Café in der Halle", "Ein kleines Café mit eigener Röstung im vorderen Teil der Halle."), ("Umbau Lagerhalle", "Der Umbau der Lagerhalle ab Februar.")],
    "cafe_state": "Im vorderen Teil der Halle soll ein kleines Café mit eigener Röstung entstehen. Die Hausverwaltung ist einverstanden, es fehlt aber "
                  "die Nutzungsänderung vom Bauamt. Die dauert etwa drei Monate.",
    "cafe_map": [("Ort und Größe", [("Es liegt im vorderen Teil der Halle, mit Blick auf den Hafen.", "Im vorderen Teil der Halle könnte ein kleines Café rein"),
                                    ("Etwa zwanzig Plätze reichen.", "Vielleicht zwanzig Plätze")]),
                 ("Genehmigung", [("Die Hausverwaltung ist grundsätzlich einverstanden.", "Grundsätzlich geht das"),
                                  ("Das Bauamt muss eine Nutzungsänderung genehmigen.", "Sie brauchen dafür eine Nutzungsänderung vom Bauamt"),
                                  ("Das dauert etwa drei Monate.", "Rechnen Sie mit drei Monaten")]),
                 ("Angebot", [("Die Röstung ist vom Tresen aus zu sehen.", "Die Röstung soll man vom Tresen aus sehen"),
                              ("Kuchen kommt von der Bäckerei Lindner.", "Kuchen könnten wir von der Bäckerei Lindner nehmen")]),
                 ("Gäste", [("Morgens kommen die Leute aus den Büros nebenan.", "Morgens kommen die Leute aus den Büros nebenan"),
                            ("Es öffnet schon um halb acht.", "also muss es ab halb acht offen sein")])],
    "cafe_open": [("Braucht das Café mit zwanzig Plätzen eine eigene Toilette?", "ob wir für zwanzig Plätze eine eigene Toilette brauchen")],
    "cafe_steps": [("Nutzungsänderung beim Bauamt beantragen", "Dann kümmere ich mich gleich im Januar darum"),
                   ("Bäckerei Lindner nach Kuchenpreisen fragen", "Kuchen könnten wir von der Bäckerei Lindner nehmen"),
                   ("Beim Bauamt klären, ob eine eigene Toilette nötig ist", "ob wir für zwanzig Plätze eine eigene Toilette brauchen")],
    "fire_state": "Der Umbau beginnt im Februar mit dem Boden. Der Brandschutzprüfer kommt in der zweiten Januarwoche und braucht den Grundriss.",
    "fire_map": [("Boden", [("Der alte Boden kommt zuerst raus.", "Der Boden muss als Erstes raus"), ("Darunter liegt eine Leitung, die frei bleiben muss.", "Darunter ist die alte Leitung")]),
                 ("Brandschutz", [("Der Prüfer hat ab der zweiten Januarwoche Zeit.", "Der Brandschutzprüfer hat erst in der zweiten Januarwoche Zeit")])]}
EN = {
    "titles": ["Warehouse conversion: planning", "Call with the carrier", "Team weekly", "Talk in the car park", "To do today"],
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
    "topics": ["The floor comes first, because an old pipe runs underneath.", "Fire safety still needs the floor plan with the escape routes.",
               "The shelves arrive in the third week of March; the floor should be finished by then."],
    "decided": [("The conversion starts in February.", "Then February it is"), ("The budget stays as planned.", "The budget stays as planned")],
    "about": "The warehouse conversion is planned: it starts in February with the floor, then fire safety and the shelves follow.",
    "own": [("So, what’s on today. I have to send the invoice to the Lakeview Hotel.", "Send the invoice to the Lakeview Hotel"),
            ("Then order coffee filters, two boxes.", "Order two boxes of coffee filters"),
            ("And ask Greta about the shifts in January.", "Ask Greta about the shifts in January")],
    "call": [("Emre", "Hansen Haulage, Emre speaking."), ("Alex", "Hello, this is Alex Falk. I’m calling about the pickup on Thursday."),
             ("Emre", "Yes, we’ll be at ramp two at nine."), ("Alex", "It’s fourteen pallets now, does that still work?"),
             ("Emre", "We can fit fourteen, that’s eighty euros more."), ("Alex", "Agreed. Do you know which driver is coming?"),
             ("Emre", "I can’t say yet."), ("Alex", "Fine. I’ll have the freight papers ready by Wednesday. Goodbye.")],
    "agreed": [("The pickup is on Thursday at 9 at ramp 2.", "we’ll be at ramp two at nine"),
               ("All fourteen pallets are collected, for 80 euros more.", "We can fit fourteen, that’s eighty euros more")],
    "open": ("It isn’t clear yet which driver is coming.", "Do you know which driver is coming"),
    "call_about": "The pickup on Thursday is confirmed, even with two more pallets.", "carrier": "Emre (Hansen Haulage)",
    "papers": ("Have the freight papers ready by Wednesday", "I’ll have the freight papers ready by Wednesday"),
    "why": {"todo": "One person lists their own errands", "anruf": "Somebody answers with their company’s name",
            "besprechung": "Three people plan the conversion together", "notiz": "Own thoughts without errands"},
    "short": ["Emre confirms the pickup on Thursday at 9. Ramp 2 stays free until 11.",
              "The new till hours apply from January. Greta trains the two temporary staff."],
    "more": "Tax adviser called back",
    "cafe": [("Idea for the café", 5, 20.2, False, ["I just had an idea. A small café could go into the front part of the hall, with a view of the harbour.",
                                                    "You should be able to see the roasting from the counter, nobody here does that yet.", "Maybe twenty seats, no more."]),
             ("Café, a few more thoughts", 3, 7.6, False, ["About the café again. In the morning people come from the offices next door, so it has to open at half past seven.",
                                                           "We could get the cakes from Lindner’s bakery instead of baking ourselves.",
                                                           "I don’t know yet whether we need our own toilet for twenty seats."]),
             ("Call with the property manager", 2, 11, True, ["Northport Property Management, Behrens speaking.", "Alex Falk, good morning. It’s about a café in our hall.",
                                                              "In principle that works. You need a change-of-use permit from the building authority.", "How long does that take?",
                                                              "Count on three months.", "Then I’ll take care of it right in January. Goodbye."])],
    "fire": ("One more thing about the conversion", ["About the conversion: the fire safety inspector is only free in the second week of January.", "The floor plan with the escape routes should be ready by then."]),
    "cafe_note": ["A small café in the front part of the hall, with a view of the harbour and its own roast.",
                  "Open early for the offices next door, cakes from Lindner’s bakery.", "A café in the hall is possible but needs a change-of-use permit."],
    "topics_made": [("Café in the hall", "A small café with its own roast in the front part of the hall."), ("Warehouse conversion", "The conversion of the warehouse from February.")],
    "cafe_state": "A small café with its own roast is planned in the front part of the hall. The property manager agrees, but the change-of-use permit is "
                  "still missing. It takes about three months.",
    "cafe_map": [("Place and size", [("It is in the front part of the hall, with a view of the harbour.", "A small café could go into the front part of the hall"),
                                     ("About twenty seats are enough.", "Maybe twenty seats")]),
                 ("Permit", [("The property manager agrees in principle.", "In principle that works"),
                             ("The building authority has to permit the change of use.", "You need a change-of-use permit from the building authority"),
                             ("That takes about three months.", "Count on three months")]),
                 ("Offer", [("Guests see the roasting from the counter.", "You should be able to see the roasting from the counter"),
                            ("The cakes come from Lindner’s bakery.", "We could get the cakes from Lindner’s bakery")]),
                 ("Guests", [("In the morning people come from the offices next door.", "In the morning people come from the offices next door"),
                             ("It opens at half past seven.", "so it has to open at half past seven")])],
    "cafe_open": [("Does a café with twenty seats need its own toilet?", "whether we need our own toilet for twenty seats")],
    "cafe_steps": [("Apply for the change-of-use permit", "Then I’ll take care of it right in January"),
                   ("Ask Lindner’s bakery about cake prices", "We could get the cakes from Lindner’s bakery"),
                   ("Ask the building authority whether a toilet is required", "whether we need our own toilet for twenty seats")],
    "fire_state": "The conversion starts in February with the floor. The fire safety inspector comes in the second week of January and needs the floor plan.",
    "fire_map": [("Floor", [("The old floor comes out first.", "The floor has to go first"), ("A pipe runs underneath and has to stay clear.", "The old pipe runs underneath")]),
                 ("Fire safety", [("The inspector is free from the second week of January.", "the fire safety inspector is only free in the second week of January")])]}
# What the scripted model reads out of the recordings for the knowledge net: title → entries (name, kind, what it is, facts) and links
NET = {
    0: ([("Henrik", "person", "Baut den neuen Boden in der Lagerhalle", ["Henrik schickt bis Montag das Angebot für den neuen Boden."]),
         ("Mara", "person", "Plant die Lieferungen", ["Mara verschiebt die Lieferung der Regale um eine Woche."]),
         ("Baubeginn", "ereignis", "Der Umbau beginnt im Februar", ["Der Umbau beginnt im Februar mit dem Boden."])], [("Henrik", "Baubeginn", "macht den Boden")]),
    1: ([("Emre", "person", "Disponent bei der Spedition Hansen", ["Emre holt am Donnerstag um neun Uhr vierzehn Paletten an Rampe zwei ab."]),
         ("Spedition Hansen", "firma", "Holt die Paletten ab", ["Die Spedition Hansen nimmt vierzehn Paletten mit, das kostet achtzig Euro mehr."])],
        [("Emre", "Spedition Hansen", "arbeitet bei")]),
    2: ([("Greta", "person", "Kollegin im Laden", ["Greta übernimmt die Einarbeitung der beiden Aushilfen."])], []),
    3: ([("Hafen", "ort", "", ["Das Café soll Blick auf den Hafen haben."])], []),
    4: ([("Bäckerei Lindner", "firma", "Könnte den Kuchen liefern", ["Kuchen könnte von der Bäckerei Lindner kommen."])], []),
    5: ([("Behrens", "person", "Ansprechpartner bei der Hausverwaltung", ["Behrens sagt, das Café braucht eine Nutzungsänderung vom Bauamt.", "Behrens rechnet mit drei Monaten für die Genehmigung."]),
         ("Hausverwaltung Nordhafen", "firma", "Verwaltet die Halle", []), ("Bauamt", "firma", "Genehmigt die Nutzungsänderung", ["Das Bauamt muss die Nutzungsänderung genehmigen."])],
        [("Behrens", "Hausverwaltung Nordhafen", "arbeitet bei")]),
    6: ([("Brandschutzprüfer", "person", "Prüft den Umbau", ["Der Brandschutzprüfer hat erst in der zweiten Januarwoche Zeit."])], [])}
NET_EN = {
    0: ([("Henry", "person", "Builds the new floor in the warehouse", ["Henry sends the quote for the new floor by Monday."]),
         ("Mara", "person", "Plans the deliveries", ["Mara moves the delivery of the shelves back by a week."]),
         ("Start of the works", "ereignis", "The conversion starts in February", ["The conversion starts in February with the floor."])], [("Henry", "Start of the works", "does the floor")]),
    1: ([("Emre", "person", "Dispatcher at Hansen Haulage", ["Emre collects fourteen pallets at ramp two on Thursday at nine."]),
         ("Hansen Haulage", "firma", "Collects the pallets", ["Hansen Haulage takes fourteen pallets for eighty euros more."])], [("Emre", "Hansen Haulage", "works for")]),
    2: ([("Greta", "person", "Colleague in the shop", ["Greta trains the two temporary staff."])], []),
    3: ([("Harbour", "ort", "", ["The café should have a view of the harbour."])], []),
    4: ([("Lindner’s bakery", "firma", "Could supply the cakes", ["The cakes could come from Lindner’s bakery."])], []),
    5: ([("Behrens", "person", "Contact at the property manager", ["Behrens says the café needs a change-of-use permit from the building authority.", "Behrens counts on three months for the permit."]),
         ("Northport Property Management", "firma", "Manages the hall", []), ("Building authority", "firma", "Permits the change of use", ["The building authority has to permit the change of use."])],
        [("Behrens", "Northport Property Management", "works for")]),
    6: ([("Fire safety inspector", "person", "Checks the conversion", ["The fire safety inspector is only free in the second week of January."])], [])}
TEXT = EN if ENGLISH else DE


def for_the_net(text: str) -> str:
    """The scripted answer for the knowledge net (aegis/netz/aufnahmen.py)."""
    titles = [*TEXT["titles"][:3], *(title for title, *_ in TEXT["cafe"]), TEXT["fire"][0]]
    nodes, links = next((found for n, found in (NET_EN if ENGLISH else NET).items() if f"Titel: {titles[n]}\n" in text), ([], []))
    return json.dumps({"eintraege": [{"name": name, "art": kind, "kurz": about, "fakten": facts} for name, kind, about, facts in nodes],
                       "verbindungen": [{"von": a, "zu": b, "was": label} for a, b, label in links]})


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
    call = [(2000 + i * 5000, who, text) for i, (who, text) in enumerate(TEXT["call"])]
    own = [(1000 + i * 6000, said, text) for i, (text, _) in enumerate(TEXT["own"])]
    cafe = [recording(f"c{n}", title, when(days, hour), 4, [(1000 + i * 6000, "" if not call else ("Behrens", said)[i % 2], text) for i, text in enumerate(spoken)], TEXT["cafe_note"][n])
            for n, (title, days, hour, call, spoken) in enumerate(TEXT["cafe"])]
    return [
        recording("a1", titles[0], when(0, 0.2), 24, lines, TEXT["summary"], [(10000, TEXT["marks"][0]), (62000, TEXT["marks"][1])]),
        recording("a2", titles[1], when(1, 16.5), 6, call, short[0]),
        recording("a3", titles[2], when(1, 9), 96, [(0, said, short[1])], short[1]),
        *cafe, recording("a8", TEXT["fire"][0], when(2, 18.5), 1, [(i * 7000, "", text) for i, text in enumerate(TEXT["fire"][1])], TEXT["fire"][1][0]),
        recording("a5", titles[3], when(0, 0.1), 2), recording("a7", titles[4], when(0, 0.25), 1, own)]


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    plaud = PlaudServer(recordings())
    plaud.sound, plaud.sound_type = tone(), "audio/wav"
    app.state.core.http_transport = plaud.transport()

    async def ask(core, target, messages, temperature=0.1):
        text = messages[0]["content"]
        if text.startswith("Du pflegst das Wissensnetz"):
            return for_the_net(messages[1]["content"]), "Demo"
        if "<aufnahmen>" in text:  # which recordings belong together?
            marks = {line.split("„")[1].split("“ (")[0]: line.split(":")[0] for line in text.split("<aufnahmen>")[1].split("</aufnahmen>")[0].strip().splitlines()}
            groups = [[title for title, *_ in TEXT["cafe"]], [TEXT["titles"][0], TEXT["fire"][0]]]
            return json.dumps({"themen": [{"thema": name, "worum": about, "aufnahmen": [marks[t] for t in titles if t in marks]}
                                                       for (name, about), titles in zip(TEXT["topics_made"], groups)]}), "Demo"
        if "<aufnahme nummer" in text:  # put the thoughts in order
            points = lambda items: [{"text": t, "aufnahme": "A1", "zitat": quote} for t, quote in items]  # noqa: E731
            which = "cafe" if TEXT["cafe"][0][4][0] in text else "fire"
            return json.dumps({"stand": TEXT[f"{which}_state"], "aeste": [{"titel": title, "punkte": points(items)} for title, items in TEXT[f"{which}_map"]],
                               "offen": points(TEXT.get(f"{which}_open", [])), "schritte": points(TEXT.get(f"{which}_steps", []))}), "Demo"
        cafe = next((n for n, (*_, spoken) in enumerate(TEXT["cafe"]) if spoken[0] in text), None)
        if cafe is not None:
            kind = "anruf" if TEXT["cafe"][cafe][3] else "notiz"
            if text.startswith("Ordne eine Tonaufnahme"):
                return json.dumps({"grund": TEXT["why"][kind], "art": kind}), "Demo"
            return json.dumps({"worum": TEXT["cafe_note"][cafe], "aufgaben": []}), "Demo"
        if TEXT["fire"][1][0] in text:
            return json.dumps({"art": "notiz", "grund": TEXT["why"]["notiz"], "worum": TEXT["fire"][1][0], "aufgaben": []}), "Demo"
        kind = "todo" if TEXT["own"][1][0] in text else "anruf" if TEXT["call"][0][1] in text else "besprechung"
        if text.startswith("Ordne eine Tonaufnahme"):
            return json.dumps({"grund": TEXT["why"][kind], "art": kind}), "Demo"
        quoted = lambda points: [{"text": t, "zitat": quote} for t, quote in points if quote in text]  # noqa: E731
        me = TEXT["talk"][0][0]
        if kind == "todo":
            return json.dumps({"worum": TEXT["own"][0][1], "aufgaben": [{"titel": title, "zitat": said} for said, title in TEXT["own"]]}), "Demo"
        if kind == "anruf":
            title, quote = TEXT["papers"]
            return json.dumps({"worum": TEXT["call_about"], "mit": [TEXT["carrier"]], "absprachen": quoted(TEXT["agreed"]), "offen": quoted([TEXT["open"]]),
                               "aufgaben": [{"titel": title, "person": me, "zitat": quote}]}), "Demo"
        found = [{"titel": t, "person": who, "faellig": due, "zitat": quote} for t, who, due, quote in TEXT["tasks"] if quote in text]
        if not found:
            return json.dumps({"worum": next((s for s in TEXT["short"] if s in text), "…"), "aufgaben": []}), "Demo"
        return json.dumps({"worum": TEXT["about"], "mit": sorted({who for who, _ in TEXT["talk"]}), "themen": TEXT["topics"],
                           "beschluesse": quoted(TEXT["decided"]), "aufgaben": found}), "Demo"

    ai.ask = ask
    auswerten.target = lambda core: ("mistral", "mistral-small-latest")

    @app.post("/e2e/zustimmen")
    def agree(url: str = Body(..., embed=True)):
        return {"address": plaud.agree(url)}

    @app.post("/e2e/neu")
    def another():
        plaud.recordings.append(recording("a6", TEXT["more"], int(time.time() * 1000), 4, [(0, "Robin", TEXT["short"][0])], TEXT["short"][0]))
        return {"ok": True}

    @app.post("/e2e/netz")
    async def read_for_the_net():
        while await merken.run_due(app.state.core):
            pass
        return {"wartet": merken.waiting(app.state.core)}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
