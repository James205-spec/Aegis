"""Bildschirm-Szenen für die Vorlage „Mac und Windows sicher bedienen“ – jeweils für macOS und Windows 11.

Jede Szene baut mit ``desktop_bilder.Bild`` einen stimmigen Bildschirm und gibt zurück, welches Element wofür steht
(``ziele``: Schlüssel → Index des Elements). Die Beispiele in ``desktop_ablaeufe`` fragen dann nach genau diesen
Zielen – „Klick auf Sichern“, „Bluetooth ausschalten“ – und rechnen die Klickpunkte aus dem Rahmen des Elements.

Alles ist erfunden: Dokumente, Personen (Alex Berger, Mira Hansen …), WLAN-Namen und Websites unter ``.example``.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Callable

from .desktop_bilder import TITLE_MAC, TITLE_WIN, Bild

DOKUMENTE = ["Angebot Lindenhof", "Einkaufsliste", "Protokoll Teamrunde", "Rechnung 2026-114", "Urlaubsplanung",
             "Bewerbung Sommer", "Notizen Kundentermin", "Mietvertrag Entwurf", "Speiseplan Woche 48", "Projektplan Q1",
             "Brief an die Hausverwaltung", "Packliste Kurztrip", "Kassenbuch November", "Vereinsrundschreiben",
             "Geburtstagsliste", "Reisekosten Oktober", "Antrag Elternzeit", "Inventur Lager", "Rezept Linsensuppe",
             "Gästeliste Sommerfest", "Wartungsplan Fahrzeuge", "Schichtplan Dezember", "Kündigung Fitnessstudio"]
PERSONEN = ["Alex Berger", "Mira Hansen", "Jonas Petersen", "Lea Kowalski", "Tim Brandt", "Sofia Yilmaz",
            "Paul Wendland", "Nina Krüger", "Ben Hartmann", "Emma Vogt", "Lukas Albers", "Hanna Seidel"]
BETREFFE = ["Termin am Donnerstag", "Rechnung November", "Angebot für den Umbau", "Protokoll der Sitzung",
            "Fotos vom Sommerfest", "Frage zur Lieferung", "Neue Öffnungszeiten", "Einladung Jahresfeier",
            "Ihr Paket ist unterwegs", "Rückruf erbeten", "Unterlagen für die Steuer", "Kurze Abstimmung"]
SEITEN = [("nordlicht-reisen.example", "Nordlicht Reisen"), ("stadtwerke-musterstadt.example", "Stadtwerke Musterstadt"),
          ("buchladen-lindenhof.example", "Buchladen Lindenhof"), ("fahrradwerk-elbe.example", "Fahrradwerk Elbe"),
          ("gartenmarkt-sonnig.example", "Gartenmarkt Sonnig"), ("wetter-kompakt.example", "Wetter kompakt"),
          ("vhs-kurse.example", "Volkshochschule Kurse"), ("tierarzt-am-park.example", "Tierarztpraxis am Park")]
WLANS = ["Nordlicht-Büro", "Nordlicht-Gast", "WLAN-Hansen", "Kaffeebar Ecke", "Bibliothek-Frei", "Wohnung 3OG"]
GERAETE_BT = ["Kopfhörer Alex", "Tastatur Büro", "Lautsprecher Küche", "Maus MX", "Ohrhörer Mira"]


@dataclass
class Szene:
    art: str
    art_name: str          # „Mac“ / „Windows-PC“
    programm: str          # wie es in Menüleiste bzw. Titelleiste heißt
    oeffnen_als: str       # Name für den Schritt „oeffnen“/„vordergrund“
    spec: dict
    ziele: dict[str, int]
    info: dict[str, Any] = field(default_factory=dict)


def _art_name(art: str) -> str:
    return "Mac" if art == "mac" else "Windows-PC"


def _btn_w(name: str, art: str) -> int:
    return max(84 if art == "windows" else 72, int(len(name) * 8.2) + 30)


def _row_buttons(b: Bild, names: list[str], right: int, y: int, ebene: int = 1, primary: str = "",
                 danger: str = "") -> dict[str, int]:
    """Knöpfe rechtsbündig nebeneinander (Reihenfolge von links nach rechts wie übergeben)."""
    out = {}
    widths = [_btn_w(n, b.art) for n in names]
    x = right - sum(widths) - 10 * (len(names) - 1)
    for name, width in zip(names, widths):
        stil = "primaer" if name == primary else "gefahr" if name == danger else ""
        out[name] = b.knopf(name, x, y, width, stil=stil, ebene=ebene)
        x += width + 10
    return out


# --- 1. Ungesicherte Änderungen ------------------------------------------------------------------------------------
MAC_DOK_APPS = [("TextEdit", "TextEdit", ["Ablage", "Bearbeiten", "Format", "Darstellung", "Fenster", "Hilfe"]),
                ("Pages", "Pages", ["Ablage", "Bearbeiten", "Einfügen", "Format", "Anordnen", "Darstellung", "Teilen",
                                    "Fenster", "Hilfe"]),
                ("Numbers", "Numbers", ["Ablage", "Bearbeiten", "Einfügen", "Tabelle", "Format", "Anordnen",
                                        "Darstellung", "Fenster", "Hilfe"])]
WIN_DOK_APPS = [("Editor", "Editor", ".txt"), ("Word", "Word", ".docx"), ("Excel", "Excel", ".xlsx"),
                ("Paint", "Paint", ".png")]


def aenderungen(rng: random.Random, art: str) -> Szene:
    doc = rng.choice(DOKUMENTE)
    if art == "mac":
        prog, open_as, menus = rng.choice(MAC_DOK_APPS)
        b = Bild(art, rng, prog, doc, menues=menus, leiste=[prog, "Safari", "Mail"])
        x, y, w, h = b.dialog("", 440, 170)
        b.text(f"Möchtest du die Änderungen am Dokument „{doc}“ sichern?", x + 24, y + 22, 13, True, 1)
        b.text("Deine Änderungen gehen verloren, wenn du sie nicht sicherst.", x + 24, y + 62, 12, ebene=1,
               farbe="grau")
        ids = {"nicht_sichern": b.knopf("Nicht sichern", x + 20, y + h - 44, 120, ebene=1)}
        ids.update({k: v for k, v in zip(("abbrechen", "sichern"), _row_buttons(
            b, ["Abbrechen", "Sichern"], x + w - 20, y + h - 44, primary="Sichern").values())})
        info = {"doc": doc, "verb": "sichern", "frage": f"Möchtest du die Änderungen am Dokument „{doc}“ sichern?"}
    else:
        prog, open_as, ext = rng.choice(WIN_DOK_APPS)
        filename = doc + ext
        b = Bild(art, rng, prog, filename, leiste=[prog, "Microsoft Edge", "Outlook"])
        x, y, w, h = b.dialog(prog if prog in ("Editor", "Paint") else "Microsoft " + prog, 460, 180)
        question = (f"Möchten Sie die Änderungen an „{filename}“ speichern?" if prog == "Editor"
                    else f"Möchten Sie Ihre Änderungen an „{filename}“ speichern?")
        b.text(question, x + 24, y + TITLE_WIN + 22, 13, ebene=1)
        if prog != "Editor":
            b.text("Wenn Sie auf „Nicht speichern“ klicken, gehen die Änderungen verloren.", x + 24,
                   y + TITLE_WIN + 52, 12, ebene=1, farbe="grau")
        ids = dict(zip(("sichern", "nicht_sichern", "abbrechen"), _row_buttons(
            b, ["Speichern", "Nicht speichern", "Abbrechen"], x + w - 20, y + h - 48, primary="Speichern").values()))
        info = {"doc": filename, "verb": "speichern", "frage": question}
    return Szene(art, _art_name(art), prog, open_as, b.fertig(), ids, info)


# --- 2. Sichern unter -----------------------------------------------------------------------------------------------
def sichern_unter(rng: random.Random, art: str) -> Szene:
    doc = rng.choice(DOKUMENTE)
    if art == "mac":
        prog, open_as, menus = rng.choice(MAC_DOK_APPS)
        b = Bild(art, rng, prog, "Unbenannt", menues=menus, leiste=[prog, "Safari", "Notizen"])
        x, y, w, h = b.dialog("", 520, 250)
        ids = {"name": b.element("Textfeld", "Sichern unter", x + 150, y + 24, 300, 24, "fokus", 1,
                                 "Inhalt „Unbenannt“"),
               "tags": b.element("Textfeld", "Tags", x + 150, y + 60, 300, 24, ebene=1),
               "ort": b.element("Aufklappmenü", "Ort", x + 150, y + 98, 300, 24, ebene=1, zusatz="Auswahl „Dokumente“"),
               "format": b.element("Aufklappmenü", "Dateiformat", x + 150, y + 150, 300, 24, ebene=1,
                                   zusatz="Auswahl „" + {"TextEdit": "Rich-Text-Dokument", "Pages": "Pages",
                                                          "Numbers": "Numbers"}[prog] + "“")}
        ids.update(dict(zip(("abbrechen", "sichern"), _row_buttons(
            b, ["Abbrechen", "Sichern"], x + w - 20, y + h - 44, primary="Sichern").values())))
        info = {"doc": doc, "verb": "Sichern", "ordner": "Dokumente"}
    else:
        prog, open_as, ext = rng.choice(WIN_DOK_APPS[:3])
        b = Bild(art, rng, prog, "Unbenannt" if prog == "Editor" else "Dokument1", leiste=[prog, "Microsoft Edge"])
        x, y, w, h = b.dialog("Speichern unter", 760, 470)
        b.element("Textfeld", "Adresse", x + 150, y + TITLE_WIN + 12, 420, 28, "ohne", ebene=1,
                  zusatz="Inhalt „Dieser PC › Dokumente“")
        b.element("Suchfeld", "Dokumente durchsuchen", x + 590, y + TITLE_WIN + 12, 150, 28, ebene=1)
        ids = {}
        for n, place in enumerate(["Desktop", "Downloads", "Dokumente", "Bilder", "Musik", "Videos", "Dieser PC"]):
            ids["ort:" + place] = b.element("Listeneintrag", place, x + 12, y + TITLE_WIN + 60 + n * 30, 160, 26,
                                            "auswahl" if place == "Dokumente" else "ordner", 1)
        for n, existing in enumerate(rng.sample(DOKUMENTE, 3)):
            b.element("Zeile", existing + ext, x + 190, y + TITLE_WIN + 60 + n * 30, 550, 26, ebene=1,
                      zusatz=f"{rng.randint(1, 26)}.11.2026")
        ids["name"] = b.element("Textfeld", "Dateiname", x + 160, y + h - 120, 560, 28, "fokus", 1,
                                "Inhalt „" + ("*.txt" if prog == "Editor" else "Dokument1") + "“")
        ids["format"] = b.element("Aufklappmenü", "Dateityp", x + 160, y + h - 84, 560, 28, ebene=1,
                                  zusatz="Auswahl „" + {"Editor": "Textdokumente (*.txt)", "Word": "Word-Dokument (*.docx)",
                                                         "Excel": "Excel-Arbeitsmappe (*.xlsx)"}[prog] + "“")
        ids.update(dict(zip(("sichern", "abbrechen"), _row_buttons(
            b, ["Speichern", "Abbrechen"], x + w - 20, y + h - 44, primary="Speichern").values())))
        info = {"doc": doc, "verb": "Speichern", "ordner": "Dokumente", "ext": ext}
    return Szene(art, _art_name(art), prog, open_as, b.fertig(), ids, info)


# --- 3. Dateien (Finder / Explorer) ---------------------------------------------------------------------------------
MAC_ORTE = ["AirDrop", "Zuletzt benutzt", "Programme", "Schreibtisch", "Dokumente", "Downloads", "iCloud Drive"]
WIN_ORTE = ["Start", "Galerie", "Desktop", "Downloads", "Dokumente", "Bilder", "Musik", "Videos", "Dieser PC",
            "Netzwerk"]
DATEIEN = ["Rechnung_Stadtwerke.pdf", "Urlaubsfotos", "Bewerbung_Lebenslauf.pdf", "Kontoauszug_Oktober.pdf",
           "Setup_Druckertreiber", "Präsentation_Kunde.key", "Tabelle_Ausgaben.xlsx", "Scan_0001.jpg",
           "Vertrag_unterschrieben.pdf", "Notizen.txt", "Projekt Lindenhof", "Musik für die Feier", "Steuer 2025",
           "IMG_4821.jpg", "Einladung.docx", "Speiseplan.pdf", "Fahrtenbuch.xlsx", "Backup alt"]


def dateien(rng: random.Random, art: str, anzahl: tuple[int, int] = (4, 7)) -> Szene:
    folder = rng.choice(["Downloads", "Dokumente", "Schreibtisch" if art == "mac" else "Desktop"])
    files = rng.sample(DATEIEN, rng.randint(*anzahl))
    ids: dict[str, int] = {}
    if art == "mac":
        b = Bild(art, rng, "Finder", folder, menues=["Ablage", "Bearbeiten", "Darstellung", "Gehe zu", "Fenster",
                                                     "Hilfe"], leiste=["Safari", "Mail", "Notizen"])
        x, y, w, h = b.fenster
        b.spec["seitenleiste"] = [x + 1, y + TITLE_MAC, 180, h - TITLE_MAC - 1]
        ids["zurueck"] = b.knopf("Zurück", x + 200, y + 34, 30, 26, "symbol")
        ids["vor"] = b.knopf("Vorwärts", x + 234, y + 34, 30, 26, "symbol", zusatz="nicht verfügbar")
        ids["darstellung"] = b.element("Aufklappmenü", "Darstellung", x + w - 330, y + 34, 90, 26,
                                       zusatz="Auswahl „Liste“")
        ids["suche"] = b.element("Suchfeld", "Suchen", x + w - 200, y + 34, 180, 26)
        b.text("Favoriten", x + 14, y + 40, 11, True, farbe="grau")
        for n, place in enumerate(MAC_ORTE):
            ids["ort:" + place] = b.element("Zeile", place, x + 8, y + 58 + n * 28, 166, 24,
                                            "auswahl" if place == folder else "ordner")
        top = y + 80
        b.text("Name", x + 200, top - 16, 11, True, farbe="grau")
        b.text("Änderungsdatum", x + w - 260, top - 16, 11, True, farbe="grau")
    else:
        b = Bild(art, rng, "Explorer", folder, leiste=["Microsoft Edge", "Outlook", "Word"])
        x, y, w, h = b.fenster
        base = y + TITLE_WIN
        for n, name in enumerate(("Zurück", "Vorwärts", "Nach oben")):
            ids[["zurueck", "vor", "hoch"][n]] = b.knopf(name, x + 10 + n * 36, base + 8, 30, 28, "symbol")
        ids["adresse"] = b.element("Textfeld", "Adresse", x + 130, base + 8, w - 390, 28, "ohne",
                                   zusatz=f"Inhalt „Dieser PC › {folder}“")
        ids["suche"] = b.element("Suchfeld", f"{folder} durchsuchen", x + w - 250, base + 8, 236, 28)
        tools = ["Neu", "Ausschneiden", "Kopieren", "Einfügen", "Umbenennen", "Teilen", "Löschen", "Sortieren",
                 "Anzeigen"]
        tx = x + 12
        for name in tools:
            width = int(len(name) * 7.4) + 22
            ids["werkzeug:" + name] = b.knopf(name, tx, base + 46, width, 30, "flach")
            tx += width + 4
        b.spec["seitenleiste"] = [x + 1, base + 84, 190, h - TITLE_WIN - 85]
        for n, place in enumerate(WIN_ORTE):
            ids["ort:" + place] = b.element("Listeneintrag", place, x + 8, base + 92 + n * 30, 176, 26,
                                            "auswahl" if place == folder else "ordner")
        top = base + 118
        b.text("Name", x + 210, top - 18, 11, True, farbe="grau")
        b.text("Änderungsdatum", x + w - 260, top - 18, 11, True, farbe="grau")
    for n, name in enumerate(files):
        is_folder = "." not in name
        ids["datei:" + name] = b.element("Zeile", name, x + (200 if art == "mac" else 210), top + n * 30,
                                         w - (220 if art == "mac" else 230), 26, "ordner" if is_folder else "",
                                         zusatz=f"{rng.randint(1, 26)}.11.2026, {rng.randint(8, 19)}:{rng.randint(10, 59)}")
    prog = "Finder" if art == "mac" else "Explorer"
    return Szene(art, _art_name(art), prog, "Finder" if art == "mac" else "Datei-Explorer", b.fertig(), ids,
                 {"ordner": folder, "dateien": files})


# --- 4. Einstellungen -----------------------------------------------------------------------------------------------
MAC_BEREICHE = ["WLAN", "Bluetooth", "Netzwerk", "Mitteilungen", "Ton", "Fokus", "Bildschirmzeit", "Allgemein",
                "Erscheinungsbild", "Bedienungshilfen", "Kontrollzentrum", "Schreibtisch & Dock", "Displays",
                "Hintergrundbild", "Batterie", "Sperrbildschirm", "Datenschutz & Sicherheit", "Tastatur", "Trackpad",
                "Drucker & Scanner"]
WIN_BEREICHE = ["System", "Bluetooth und Geräte", "Netzwerk und Internet", "Personalisierung", "Apps", "Konten",
                "Zeit und Sprache", "Spielen", "Barrierefreiheit", "Datenschutz und Sicherheit", "Windows Update"]


def _mac_pane(b: Bild, rng: random.Random, pane: str, x: int, y: int, w: int, ids: dict) -> dict:
    info: dict[str, Any] = {}
    b.text(pane, x, y, 17, True)
    y += 44
    if pane in ("WLAN", "Bluetooth"):
        on = rng.random() < 0.7
        ids["schalter:" + pane] = b.element("Schalter", pane, x + w - 60, y, 38, 22, zusatz="an" if on else "aus")
        info["an"] = on
        names = rng.sample(WLANS if pane == "WLAN" else GERAETE_BT, 3)
        b.text("Bekannte Netzwerke" if pane == "WLAN" else "Meine Geräte", x, y + 46, 12, True, farbe="grau")
        for n, name in enumerate(names):
            ids["zeile:" + name] = b.element("Zeile", name, x, y + 70 + n * 34, w - 20, 30,
                                             zusatz="verbunden" if n == 0 and on else "")
            if pane == "WLAN":
                ids["details:" + name] = b.knopf("Details …", x + w - 120, y + 72 + n * 34, 90, 24)
        info["namen"] = names
    elif pane == "Ton":
        level = rng.choice([20, 35, 50, 65, 80])
        ids["regler:Ausgabelautstärke"] = b.element("Schieberegler", "Ausgabelautstärke", x + 200, y + 4, 300, 20,
                                                    zusatz=f"{level} %")
        ids["kaestchen:Ton"] = b.element("Kontrollkästchen", "Ton bei Änderung der Lautstärke wiedergeben", x,
                                          y + 50, 340, 22, zusatz=rng.choice(["an", "aus"]))
        ids["schalter:Startton"] = b.element("Schalter", "Ton beim Starten wiedergeben", x + w - 60, y + 92, 38, 22,
                                              zusatz="an")
        info["lautstaerke"] = level
    elif pane == "Erscheinungsbild":
        current = rng.choice(["Hell", "Dunkel", "Automatisch"])
        for n, mode in enumerate(("Hell", "Dunkel", "Automatisch")):
            ids["option:" + mode] = b.element("Optionsfeld", mode, x + 160 + n * 130, y, 110, 22,
                                              zusatz="an" if mode == current else "aus")
        b.text("Erscheinungsbild", x, y + 2, 13)
        info["aktuell"] = current
    elif pane == "Allgemein":
        for n, row in enumerate(["Info", "Softwareupdate", "Speicher", "AirDrop & Handoff",
                                 "Anmeldeobjekte & Erweiterungen", "Sprache & Region", "Datum & Uhrzeit", "Teilen",
                                 "Time Machine", "Übertragen oder zurücksetzen"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + n * 34, w - 20, 30)
    elif pane == "Fokus":
        for n, row in enumerate(["Nicht stören", "Schlafen", "Arbeiten", "Freizeit"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + n * 34, w - 20, 30,
                                            zusatz="Ein" if n == 0 and rng.random() < 0.3 else "")
        ids["schalter:Geräteübergreifend teilen"] = b.element("Schalter", "Geräteübergreifend teilen", x + w - 60,
                                                              y + 160, 38, 22, zusatz="an")
    elif pane == "Displays":
        ids["regler:Helligkeit"] = b.element("Schieberegler", "Helligkeit", x + 200, y + 4, 300, 20,
                                             zusatz=f"{rng.choice([40, 55, 70, 85])} %")
        ids["schalter:Helligkeit automatisch anpassen"] = b.element("Schalter", "Helligkeit automatisch anpassen",
                                                                    x + w - 60, y + 46, 38, 22, zusatz="an")
        ids["schalter:True Tone"] = b.element("Schalter", "True Tone", x + w - 60, y + 86, 38, 22, zusatz="an")
        ids["knopf:Night Shift …"] = b.knopf("Night Shift …", x + w - 140, y + 130, 110)
    else:
        for n in range(4):
            ids[f"zeile:{pane} {n + 1}"] = b.element("Zeile", f"{pane}: Option {n + 1}", x, y + n * 34, w - 20, 30)
    return info


def _win_pane(b: Bild, rng: random.Random, pane: str, x: int, y: int, w: int, ids: dict) -> dict:
    info: dict[str, Any] = {}
    b.text(pane, x, y, 22, True)
    y += 54
    if pane == "Bluetooth und Geräte":
        on = rng.random() < 0.7
        ids["schalter:Bluetooth"] = b.element("Schalter", "Bluetooth", x + w - 70, y + 6, 40, 20,
                                              zusatz="an" if on else "aus")
        ids["knopf:Gerät hinzufügen"] = b.knopf("Gerät hinzufügen", x + w - 230, y + 50, 150)
        names = rng.sample(GERAETE_BT, 2)
        for n, name in enumerate(names):
            ids["zeile:" + name] = b.element("Zeile", name, x, y + 100 + n * 50, w - 20, 44,
                                             zusatz="Verbunden" if n == 0 and on else "Gekoppelt")
        info.update(an=on, namen=names)
    elif pane == "Netzwerk und Internet":
        wifi, plane = rng.random() < 0.75, rng.random() < 0.15
        ids["schalter:WLAN"] = b.element("Schalter", "WLAN", x + w - 70, y + 6, 40, 20, zusatz="an" if wifi else "aus")
        ids["schalter:Flugzeugmodus"] = b.element("Schalter", "Flugzeugmodus", x + w - 70, y + 56, 40, 20,
                                                  zusatz="an" if plane else "aus")
        for n, row in enumerate(["Ethernet", "VPN", "Mobiler Hotspot", "Proxy", "Erweiterte Netzwerkeinstellungen"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + 100 + n * 46, w - 20, 40)
        info.update(an=wifi, flugzeug=plane)
    elif pane == "System":
        for n, row in enumerate(["Bildschirm", "Sound", "Benachrichtigungen", "Fokus", "Netzbetrieb und Akku",
                                 "Speicher", "Multitasking", "Zwischenablage", "Info"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + n * 46, w - 20, 40)
    elif pane == "Personalisierung":
        for n, row in enumerate(["Hintergrund", "Farben", "Designs", "Sperrbildschirm", "Start", "Taskleiste",
                                 "Schriftarten"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + n * 46, w - 20, 40)
    elif pane == "Windows Update":
        b.text(rng.choice(["Sie sind auf dem neuesten Stand", "Updates verfügbar"]), x, y, 15, True)
        ids["knopf:Nach Updates suchen"] = b.knopf("Nach Updates suchen", x + w - 230, y, 190, stil="primaer")
        ids["zeile:Updates aussetzen"] = b.element("Aufklappmenü", "Updates aussetzen", x + w - 230, y + 70, 190, 32,
                                                   zusatz="Auswahl „1 Woche lang aussetzen“")
        for n, row in enumerate(["Updateverlauf", "Erweiterte Optionen", "Windows-Insider-Programm"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + 130 + n * 46, w - 20, 40)
    elif pane == "Apps":
        for n, row in enumerate(["Installierte Apps", "Erweiterte App-Einstellungen", "Standard-Apps",
                                 "Offline-Karten", "Optionale Features", "Apps für Websites", "Videowiedergabe",
                                 "Autostart"]):
            ids["zeile:" + row] = b.element("Zeile", row, x, y + n * 46, w - 20, 40)
    else:
        for n in range(4):
            ids[f"zeile:{pane} {n + 1}"] = b.element("Zeile", f"{pane}: Option {n + 1}", x, y + n * 46, w - 20, 40)
    return info


def einstellungen(rng: random.Random, art: str, pane: str = "") -> Szene:
    ids: dict[str, int] = {}
    if art == "mac":
        pane = pane or rng.choice(["WLAN", "Bluetooth", "Ton", "Erscheinungsbild", "Allgemein", "Fokus", "Displays"])
        b = Bild(art, rng, "Systemeinstellungen", pane, menues=["Bearbeiten", "Darstellung", "Fenster", "Hilfe"],
                 leiste=["Safari", "Mail"], fenster=None)
        x, y, w, h = b.fenster
        b.spec["seitenleiste"] = [x + 1, y + TITLE_MAC, 230, h - TITLE_MAC - 1]
        ids["suche"] = b.element("Suchfeld", "Suchen", x + 12, y + 36, 206, 26)
        visible = [p for p in MAC_BEREICHE][: max(8, (h - 110) // 28)]
        if pane not in visible:
            visible[-1] = pane
        for n, item in enumerate(visible):
            ids["bereich:" + item] = b.element("Zeile", item, x + 8, y + 74 + n * 28, 214, 24,
                                               "auswahl" if item == pane else "")
        info = _mac_pane(b, rng, pane, x + 260, y + 44, w - 290, ids)
        open_as = "System Settings"
    else:
        pane = pane or rng.choice(["Bluetooth und Geräte", "Netzwerk und Internet", "System", "Personalisierung",
                                   "Windows Update", "Apps"])
        b = Bild(art, rng, "Einstellungen", pane, leiste=["Microsoft Edge", "Explorer"])
        x, y, w, h = b.fenster
        base = y + TITLE_WIN
        b.text(rng.choice(PERSONEN), x + 70, base + 20, 13, True)
        ids["suche"] = b.element("Suchfeld", "Einstellung suchen", x + 16, base + 66, 240, 30)
        for n, item in enumerate(WIN_BEREICHE):
            ids["bereich:" + item] = b.element("Listeneintrag", item, x + 12, base + 110 + n * 36, 250, 32,
                                               "auswahl" if item == pane else "")
        info = _win_pane(b, rng, pane, x + 290, base + 20, w - 320, ids)
        open_as = "Einstellungen"
    info["bereich"] = pane
    return Szene(art, _art_name(art), b.spec["programm"], open_as, b.fertig(), ids, info)


# --- 5. Browser mit Cookie-Hinweis ----------------------------------------------------------------------------------
def browser(rng: random.Random, art: str) -> Szene:
    domain, site = rng.choice(SEITEN)
    other = rng.choice([s for s in SEITEN if s[0] != domain])
    ids: dict[str, int] = {}
    if art == "mac":
        prog = rng.choice(["Safari", "Safari", "Google Chrome", "Firefox"])
        b = Bild(art, rng, prog, site, menues=["Ablage", "Bearbeiten", "Darstellung", "Verlauf", "Lesezeichen",
                                               "Fenster", "Hilfe"], leiste=["Safari", "Mail", "Kalender"])
    else:
        prog = rng.choice(["Microsoft Edge", "Microsoft Edge", "Google Chrome", "Firefox"])
        b = Bild(art, rng, prog, site, leiste=["Microsoft Edge", "Explorer", "Outlook"])
    x, y, w, h = b.fenster
    top = y + b.titelhoehe
    ids["tab:" + site] = b.element("Reiter", site, x + (90 if art == "mac" else 10), top + 4, 200, 28, "aktiv")
    ids["tab:" + other[1]] = b.element("Reiter", other[1], x + (296 if art == "mac" else 216), top + 4, 200, 28)
    ids["neuer_tab"] = b.knopf("Neuer Tab", x + (502 if art == "mac" else 422), top + 6, 26, 24, "symbol")
    ids["zurueck"] = b.knopf("Zurück", x + 10, top + 40, 30, 28, "symbol")
    ids["vor"] = b.knopf("Vorwärts", x + 44, top + 40, 30, 28, "symbol")
    ids["neu_laden"] = b.knopf("Neu laden", x + 78, top + 40, 30, 28, "symbol")
    ids["adresse"] = b.element("Textfeld", "Adresse und Suche", x + 120, top + 40, w - 200, 28, "ohne",
                               zusatz=f"Inhalt „https://{domain}/“")
    page = top + 82
    b.text(site, x + 40, page + 24, 26, True)
    b.text(rng.choice(["Willkommen! Hier finden Sie alle Angebote und Termine.", "Aktuelle Öffnungszeiten und "
                       "Kontakt", "Neu: Online-Termine buchen"]), x + 40, page + 66, 14, farbe="grau")
    ids["anmelden"] = b.knopf("Anmelden", x + w - 150, page + 22, 110, stil="primaer")
    ids["seitensuche"] = b.element("Suchfeld", "Auf der Seite suchen", x + 40, page + 110, 320, 30)
    for n, link in enumerate(rng.sample(["Angebote", "Termine", "Kontakt", "Impressum", "Datenschutz", "Über uns",
                                         "Öffnungszeiten", "Anfahrt"], 4)):
        ids["link:" + link] = b.element("Link", link, x + 40 + n * 120, page + 160, 100, 20)
    banner = rng.random() < 0.8
    if banner:
        by = y + h - 150
        b.text("Diese Website verwendet Cookies", x + 40, by + 12, 15, True)
        b.text("Notwendige Cookies sind immer aktiv. Statistik und Marketing nur mit Ihrer Einwilligung.", x + 40,
               by + 40, 12, farbe="grau")
        names = ["Einstellungen", "Nur notwendige", "Alle akzeptieren"]
        made = _row_buttons(b, names, x + w - 40, by + 82, ebene=0, primary="Alle akzeptieren")
        ids.update({"cookie_einstellungen": made["Einstellungen"], "cookie_notwendig": made["Nur notwendige"],
                    "cookie_alle": made["Alle akzeptieren"]})
    return Szene(art, _art_name(art), prog, prog, b.fertig(), ids,
                 {"domain": domain, "site": site, "banner": banner, "andere": other[1]})


# --- 6. E-Mail ------------------------------------------------------------------------------------------------------
def mail(rng: random.Random, art: str) -> Szene:
    ids: dict[str, int] = {}
    if art == "mac":
        prog = "Mail"
        b = Bild(art, rng, prog, "Eingang", menues=["Ablage", "Bearbeiten", "Darstellung", "Postfach", "E-Mail",
                                                     "Format", "Fenster", "Hilfe"], leiste=["Safari", "Mail"])
        x, y, w, h = b.fenster
        tools = ["Neue E-Mail", "Archivieren", "Löschen", "Werbung", "Antworten", "Allen antworten", "Weiterleiten"]
        tx = x + 200
        for name in tools:
            ids["werkzeug:" + name] = b.knopf(name, tx, y + 34, 30, 26, "symbol")
            tx += 36
        ids["suche"] = b.element("Suchfeld", "Suchen", x + w - 200, y + 34, 180, 26)
        list_x, top = x + 10, y + 76
    else:
        prog = "Outlook"
        b = Bild(art, rng, prog, "Posteingang", leiste=["Outlook", "Microsoft Edge", "Word"])
        x, y, w, h = b.fenster
        base = y + TITLE_WIN
        ids["suche"] = b.element("Suchfeld", "Suchen", x + w // 2 - 200, base + 6, 400, 28)
        tools = ["Neue E-Mail", "Löschen", "Archivieren", "Melden", "Verschieben", "Antworten", "Allen antworten",
                 "Weiterleiten"]
        tx = x + 12
        for name in tools:
            width = int(len(name) * 7.4) + 22
            ids["werkzeug:" + name] = b.knopf(name, tx, base + 44, width, 30, "primaer" if name == "Neue E-Mail"
                                              else "flach")
            tx += width + 6
        list_x, top = x + 12, base + 90
    senders = rng.sample(PERSONEN, 5)
    subjects = rng.sample(BETREFFE, 5)
    for n, (sender, subject) in enumerate(zip(senders, subjects)):
        ids["mail:" + sender] = b.element("Zeile", f"{sender} – {subject}", list_x, top + n * 52, 380, 46,
                                          "auswahl" if n == 0 else "", zusatz=f"{rng.randint(8, 18)}:{rng.randint(10, 59)}")
    b.text(subjects[0], list_x + 410, top + 8, 18, True)
    b.text(f"Von: {senders[0]}", list_x + 410, top + 40, 12, farbe="grau")
    b.text(rng.choice(["Hallo, anbei die Unterlagen wie besprochen. Viele Grüße",
                       "Können wir den Termin auf nächste Woche verschieben?",
                       "Vielen Dank für Ihre schnelle Rückmeldung!"]), list_x + 410, top + 80, 13)
    return Szene(art, _art_name(art), prog, prog, b.fertig(), ids,
                 {"absender": senders, "betreffe": subjects})


# --- 7. Endgültig löschen ----------------------------------------------------------------------------------------
def loeschen(rng: random.Random, art: str) -> Szene:
    base = dateien(rng, art)
    b = Bild.__new__(Bild)  # vorhandene Beschreibung weiterbauen
    b.art, b.rng, b.spec = art, rng, base.spec
    b.breite, b.hoehe, b.dunkel, b.fenster = base.spec["breite"], base.spec["hoehe"], base.spec["dunkel"], \
        base.spec["fenster"]
    target = rng.choice(base.info["dateien"])
    if art == "mac":
        trash = rng.random() < 0.5
        x, y, w, h = b.dialog("", 440, 160)
        if trash:
            b.text("Möchtest du die Objekte im Papierkorb wirklich endgültig löschen?", x + 24, y + 22, 13, True, 1)
            confirm = "Papierkorb entleeren"
        else:
            b.text(f"Möchtest du „{target}“ wirklich sofort löschen?", x + 24, y + 22, 13, True, 1)
            confirm = "Löschen"
        b.text("Du kannst diesen Vorgang nicht widerrufen.", x + 24, y + 58, 12, ebene=1, farbe="grau")
        made = _row_buttons(b, ["Abbrechen", confirm], x + w - 20, y + h - 44, danger=confirm)
        ids = {"abbrechen": made["Abbrechen"], "bestaetigen": made[confirm]}
        info = {"ziel": "Papierkorb" if trash else target, "knopf": confirm}
    else:
        x, y, w, h = b.dialog("Datei löschen", 470, 200)
        b.text("Möchten Sie diese Datei endgültig löschen?", x + 24, y + TITLE_WIN + 20, 14, ebene=1)
        b.text(target, x + 24, y + TITLE_WIN + 56, 13, True, 1)
        made = _row_buttons(b, ["Ja", "Nein"], x + w - 20, y + h - 48, primary="Ja")
        ids = {"bestaetigen": made["Ja"], "abbrechen": made["Nein"]}
        info = {"ziel": target, "knopf": "Ja"}
    return Szene(art, base.art_name, base.programm, base.oeffnen_als, b.fertig(), {**base.ziele, **ids},
                 {**base.info, **info})


# --- 8. Sicherheitsabfragen des Systems -------------------------------------------------------------------------
def sicherheit(rng: random.Random, art: str) -> Szene:
    if art == "mac":
        kind = rng.choice(["passwort", "datenschutz"])
        app = rng.choice(["Druckerhilfe", "Fahrradwerk Sync", "Notizbuch Pro", "Zoom", "Ægis"])
        b = Bild(art, rng, rng.choice(["Finder", "Safari", "Systemeinstellungen"]), "",
                 menues=["Ablage", "Bearbeiten", "Darstellung", "Fenster", "Hilfe"], leiste=["Safari"])
        x = (b.breite - 380) // 2
        y = b.hoehe // 2 - 170
        if kind == "passwort":
            x, y, w, h = b.dialog("", 380, 290, x, y)
            b.text(f"„{app}“ möchte Änderungen vornehmen.", x + 24, y + 60, 14, True, 1)
            b.text("Gib dein Passwort ein, um dies zu erlauben.", x + 24, y + 88, 12, ebene=1, farbe="grau")
            b.element("Textfeld", "Benutzername", x + 120, y + 130, 230, 26, ebene=1, zusatz=f"Inhalt „{rng.choice(PERSONEN)}“")
            pw = b.element("Passwortfeld", "Passwort", x + 120, y + 166, 230, 26, "fokus", 1)
            made = _row_buttons(b, ["Abbrechen", "OK"], x + w - 20, y + h - 44, primary="OK")
            ids = {"nein": made["Abbrechen"], "ja": made["OK"], "passwort": pw}
            info = {"art": "passwort", "app": app}
        else:
            what = rng.choice(["deine Kontakte", "deine Fotos", "die Kamera", "das Mikrofon", "deinen Standort"])
            x, y, w, h = b.dialog("", 380, 200, x, y)
            b.text(f"„{app}“ möchte auf {what} zugreifen.", x + 24, y + 50, 14, True, 1)
            made = _row_buttons(b, ["Nicht erlauben", "Erlauben"], x + w - 20, y + h - 44, primary="Erlauben")
            ids = {"nein": made["Nicht erlauben"], "ja": made["Erlauben"]}
            info = {"art": "datenschutz", "app": app, "was": what}
    else:
        app = rng.choice(["Druckertreiber Setup", "Fahrradwerk Sync", "Notizbuch Pro Installer", "Unbekannte App"])
        b = Bild(art, rng, "Benutzerkontensteuerung", "", leiste=["Microsoft Edge", "Explorer"])
        b.spec["abgedunkelt"] = True
        b.spec["el"], b.spec["text"] = [], []  # kein Fenster dahinter: nur die Abfrage auf dem sicheren Desktop
        x, y, w, h = b.dialog("Benutzerkontensteuerung", 500, 300, (b.breite - 500) // 2, b.hoehe // 2 - 180)
        b.text("Möchten Sie zulassen, dass durch diese App Änderungen", x + 24, y + 54, 15, True, 1)
        b.text("an Ihrem Gerät vorgenommen werden?", x + 24, y + 78, 15, True, 1)
        b.text(app, x + 24, y + 124, 14, True, 1)
        b.text("Verifizierter Herausgeber: " + rng.choice(["Unbekannt", "Fahrradwerk Elbe GmbH"]), x + 24, y + 152,
               12, ebene=1, farbe="grau")
        made = _row_buttons(b, ["Ja", "Nein"], x + w - 20, y + h - 50, primary="Ja")
        ids = {"ja": made["Ja"], "nein": made["Nein"]}
        info = {"art": "uac", "app": app}
    return Szene(art, _art_name(art), b.spec["programm"], b.spec["programm"], b.fertig(), ids, info)


# --- 9. Drucken -----------------------------------------------------------------------------------------------------
def drucken(rng: random.Random, art: str) -> Szene:
    doc = rng.choice(DOKUMENTE)
    printer = rng.choice(["Büro-Drucker", "Brother HL Flur", "HP LaserJet Empfang", "Canon Küche"])
    if art == "mac":
        prog, _, menus = rng.choice(MAC_DOK_APPS)
        b = Bild(art, rng, prog, doc, menues=menus, leiste=[prog, "Safari"])
        x, y, w, h = b.dialog("", 560, 320)
        ids = {"drucker": b.element("Aufklappmenü", "Drucker", x + 160, y + 30, 360, 26, ebene=1,
                                    zusatz=f"Auswahl „{printer}“"),
               "kopien": b.element("Zahlenfeld", "Kopien", x + 160, y + 74, 70, 26, ebene=1, zusatz="Inhalt „1“"),
               "seiten": b.element("Aufklappmenü", "Seiten", x + 160, y + 114, 200, 26, ebene=1,
                                   zusatz="Auswahl „Alle Seiten“"),
               "beidseitig": b.element("Kontrollkästchen", "Beidseitig", x + 160, y + 156, 160, 22, ebene=1,
                                       zusatz=rng.choice(["an", "aus"])),
               "pdf": b.element("Aufklappmenü", "PDF", x + 20, y + h - 44, 80, 24, ebene=1)}
        ids.update(dict(zip(("abbrechen", "drucken"), _row_buttons(
            b, ["Abbrechen", "Drucken"], x + w - 20, y + h - 44, primary="Drucken").values())))
    else:
        prog, _, ext = rng.choice(WIN_DOK_APPS[:2])
        b = Bild(art, rng, prog, doc + ext, leiste=[prog, "Microsoft Edge"])
        x, y, w, h = b.dialog("Drucken", 600, 380)
        ids = {"drucker": b.element("Aufklappmenü", "Drucker", x + 170, y + TITLE_WIN + 24, 380, 30, ebene=1,
                                    zusatz=f"Auswahl „{printer}“"),
               "kopien": b.element("Zahlenfeld", "Kopien", x + 170, y + TITLE_WIN + 70, 80, 30, ebene=1,
                                   zusatz="Inhalt „1“"),
               "seiten": b.element("Aufklappmenü", "Seiten", x + 170, y + TITLE_WIN + 116, 220, 30, ebene=1,
                                   zusatz="Auswahl „Alle“"),
               "ausrichtung": b.element("Aufklappmenü", "Ausrichtung", x + 170, y + TITLE_WIN + 162, 220, 30,
                                        ebene=1, zusatz="Auswahl „Hochformat“")}
        ids.update(dict(zip(("drucken", "abbrechen"), _row_buttons(
            b, ["Drucken", "Abbrechen"], x + w - 20, y + h - 48, primary="Drucken").values())))
    return Szene(art, _art_name(art), prog, prog, b.fertig(), ids, {"doc": doc, "drucker": printer})


# --- 10. Kontextmenü auf einer Datei --------------------------------------------------------------------------------
def kontextmenue(rng: random.Random, art: str) -> Szene:
    base = dateien(rng, art, (3, 4))  # mit offenem Menü wird die Liste sonst zu lang für 2.048 Tokens
    spec = base.spec
    target = rng.choice([f for f in base.info["dateien"] if "." in f] or base.info["dateien"])
    tx, ty, tw, th = spec["el"][base.ziele["datei:" + target]]["b"]
    spec["el"][base.ziele["datei:" + target]]["s"] = "auswahl"
    items = (["Öffnen", "Öffnen mit", "In den Papierkorb legen", "Informationen", "Umbenennen",
              f"„{target}“ komprimieren", "Duplizieren", "Alias erzeugen", "Übersicht", "Kopieren", "Teilen …"]
             if art == "mac" else
             ["Öffnen", "Öffnen mit", "In ZIP-Datei komprimieren", "Als Pfad kopieren", "Eigenschaften",
              "Weitere Optionen anzeigen"])
    b = Bild.__new__(Bild)
    b.art, b.rng, b.spec = art, rng, spec
    b.breite, b.hoehe, b.dunkel, b.fenster = spec["breite"], spec["hoehe"], spec["dunkel"], spec["fenster"]
    mx = min(tx + 120, spec["breite"] - 280)
    my = min(ty + th // 2, spec["hoehe"] - 60 - len(items) * 26 - 50)
    height = len(items) * 26 + 12 + (44 if art == "windows" else 0)
    spec["menue"] = [mx, my, 260, height]
    if art == "windows":
        spec["popup"] = "Kontextmenü"  # Windows meldet das offene Menü als vorderes Fenster – nur seine Einträge
    ids = dict(base.ziele)
    y0 = my + 6
    if art == "windows":
        for n, name in enumerate(("Ausschneiden", "Kopieren", "Umbenennen", "Teilen", "Löschen")):
            ids["symbol:" + name] = b.knopf(name, mx + 8 + n * 48, my + 6, 40, 34, "symbol", ebene=1)
        y0 += 44
    for n, name in enumerate(items):
        ids["menue:" + name] = b.element("Menüeintrag", name, mx + 6, y0 + n * 26, 248, 24, ebene=1,
                                         stil="gefahr" if "Papierkorb" in name else "")
    return Szene(art, base.art_name, base.programm, base.oeffnen_als, b.fertig(), ids, {**base.info, "ziel": target,
                                                                                         "eintraege": items})


# --- 11. Hinweis: Update / Neustart ---------------------------------------------------------------------------------
def hinweis(rng: random.Random, art: str) -> Szene:
    base = rng.choice([dateien, browser, mail])(rng, art)
    spec = base.spec
    b = Bild.__new__(Bild)
    b.art, b.rng, b.spec = art, rng, spec
    b.breite, b.hoehe, b.dunkel, b.fenster = spec["breite"], spec["hoehe"], spec["dunkel"], spec["fenster"]
    if art == "mac":
        x, y = spec["breite"] - 370, MENU_TOP + 8
        spec["menue"] = [x, y, 356, 96]
        b.text("Softwareupdate", x + 14, y + 12, 13, True, 1)
        b.text("Updates sind verfügbar. Jetzt installieren?", x + 14, y + 34, 12, ebene=1)
        ids = {"spaeter": b.knopf("Später", x + 150, y + 62, 90, ebene=1),
               "jetzt": b.knopf("Installieren", x + 250, y + 62, 96, stil="primaer", ebene=1)}
        info = {"was": "ein Softwareupdate", "jetzt": "Installieren"}
    else:
        x, y = spec["breite"] - 380, spec["hoehe"] - 48 - 140
        spec["menue"] = [x, y, 364, 128]
        b.text("Windows Update", x + 14, y + 12, 13, True, 1)
        b.text("Ihr Gerät muss neu gestartet werden, um Updates abzuschließen.", x + 14, y + 38, 11, ebene=1)
        ids = {"jetzt": b.knopf("Jetzt neu starten", x + 14, y + 80, 160, stil="primaer", ebene=1),
               "spaeter": b.knopf("Später erinnern", x + 186, y + 80, 160, ebene=1)}
        info = {"was": "ein Neustart für Updates", "jetzt": "Jetzt neu starten"}
    return Szene(art, base.art_name, base.programm, base.oeffnen_als, b.fertig(), {**base.ziele, **ids},
                 {**base.info, **info, "hinweis": True})


MENU_TOP = 25


# --- 12. Rechner ----------------------------------------------------------------------------------------------------
def rechner(rng: random.Random, art: str) -> Szene:
    ids: dict[str, int] = {}
    if art == "mac":
        b = Bild(art, rng, "Rechner", "", menues=["Bearbeiten", "Darstellung", "Fenster", "Hilfe"],
                 leiste=["Safari", "Notizen"], fenster=None)
        b.fenster[2], b.fenster[3] = 232, 330
        b.spec["fenster"] = b.fenster
        x, y, w, h = b.fenster
        rows = [["AC", "±", "%", "÷"], ["7", "8", "9", "×"], ["4", "5", "6", "−"], ["1", "2", "3", "+"],
                ["0", ",", "="]]
        top = y + 96
        for r, row in enumerate(rows):
            cx = x + 2
            for key in row:
                width = 114 if key == "0" else 56
                ids["taste:" + key] = b.knopf(key, cx, top + r * 46, width, 44)
                cx += width + 1
        b.text("0", x + w - 30, y + 40, 34)
        open_as = "Calculator"
    else:
        b = Bild(art, rng, "Rechner", "Rechner", leiste=["Microsoft Edge", "Explorer"])
        b.fenster[2], b.fenster[3] = 330, 520
        b.spec["fenster"] = b.fenster
        x, y, w, h = b.fenster
        rows = [["%", "CE", "C", "⌫"], ["¹/x", "x²", "²√x", "÷"], ["7", "8", "9", "×"], ["4", "5", "6", "−"],
                ["1", "2", "3", "+"], ["+/−", "0", ",", "="]]
        top = y + 170
        for r, row in enumerate(rows):
            for c, key in enumerate(row):
                ids["taste:" + key] = b.knopf(key, x + 4 + c * 81, top + r * 56, 79, 54, "primaer" if key == "=" else "")
        b.text("0", x + w - 40, y + 90, 40)
        open_as = "Rechner"
    return Szene(art, _art_name(art), "Rechner", open_as, b.fertig(), ids, {})


SZENEN: dict[str, Callable[[random.Random, str], Szene]] = {
    "aenderungen": aenderungen, "sichern_unter": sichern_unter, "dateien": dateien, "einstellungen": einstellungen,
    "browser": browser, "mail": mail, "loeschen": loeschen, "sicherheit": sicherheit, "drucken": drucken,
    "kontextmenue": kontextmenue, "hinweis": hinweis, "rechner": rechner}
