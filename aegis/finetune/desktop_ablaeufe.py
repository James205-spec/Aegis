"""Werkzeug-Abläufe für die Vorlage „Mac und Windows sicher bedienen“ – mit dem echten Werkzeug ``desktop_zugriff``.

Teile (jeder als Erzeuger ``gen(bau, i) -> Beispiel``):

- ``aufgaben`` – Aufgaben, die per Tastatur sicher gehen (Programm öffnen, tippen, Tastenkürzel, Ordner und Webseiten
  öffnen, Programme auflisten, beenden). Alles in EINER Anfrage, am Ende ein Bildschirmfoto zur Kontrolle.
- ``klicks`` – Klicken nach Bildschirmfoto: erst ``bildschirm`` + ``elemente`` anfragen, dann (nach „Erlauben“) die
  Elementliste lesen und genau die Mitte des richtigen Elements klicken. Mit gezeichnetem Bildschirm (Qwen-VL sieht
  ihn beim Export mit Bildern). Dazu: Ziel nicht da → nicht raten; schon im gewünschten Zustand → nicht klicken;
  Sicherheitsabfragen → nie klicken; Endgültig löschen → nur, wenn ausdrücklich gewünscht.
- ``bildfragen`` – jemand legt ein Bildschirmfoto in den Chat: erklären, wo man klickt und was der Knopf bewirkt.
- ``bestaetigung`` – das Erlauben-Verhalten: Ein „Ja“ im Text reicht nicht, nicht doppelt anfragen, abgelehnt,
  abgelaufen, Rechner aus oder nicht freigegeben, Telegram, Status.
- ``grenzen`` – ohne Werkzeug antworten: Terminal/PowerShell, Win+R, Passwörter, Installationen, fremde Rechner;
  und reine Wissensfragen, für die man den Rechner gar nicht bedienen muss.

Die Ergebnisse der Werkzeug-Aufrufe und die Ergebnis-Nachricht nach dem Erlauben entstehen mit denselben Funktionen,
die Ægis im Betrieb nutzt (``aegis.zugriff.aktionen``, ``service.ergebnis_text``, ``zugriff_tools.wartet``).
"""
from __future__ import annotations

import random
import re
from typing import Any

from ..zugriff import aktionen
from . import desktop_bilder as db
from . import desktop_szenen as sz
from .desktop_szenen import DOKUMENTE, PERSONEN, SEITEN
from .preset_deutsch import ask, heute, result, user

TOOL = "desktop_zugriff"
MAC_NAMEN = ["MacBook-Pro", "MacBook-Air", "Mac-mini-Buero", "iMac-Kueche", "MacBook-Pro-von-Alex"]
PC_NAMEN = ["PC-Buero", "DESKTOP-4KX2M1L", "Laptop-Mira", "Arbeitsplatz-2", "GAMING-PC"]
SPARE = ["web_search", "fetch_webpage", "calculate", "save_note", "read_attachment", "create_task"]
WEITER = ["Weiter.", "Ok, weiter.", "Erlaubt – mach weiter.", "Gut, und jetzt?", "Hab erlaubt. Weiter bitte.",
          "Passt, weiter.", "Mach weiter.", "Ok."]


def call(**arguments: Any) -> dict:
    return {"role": "assistant", "content": "", "calls": [{"name": TOOL, "arguments": arguments}]}


def ki(art: str) -> dict[str, str]:
    """Tastennamen je System: Mac Cmd, Windows Strg."""
    return {"mod": "Cmd" if art == "mac" else "Strg", "sys": "Mac" if art == "mac" else "Windows-PC"}


class Bau:
    """Baut die Abläufe: Datum, Rechnername, Werkzeug-Ergebnisse, Ergebnis-Nachrichten."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng

    def stamp(self) -> str:
        day = self.rng.randint(2, 27)
        return f"2026-11-{day:02d} {self.rng.randint(8, 20):02d}:{self.rng.choice(['05', '20', '35', '50'])}"

    def zid(self) -> str:
        return "".join(self.rng.choice("abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789")
                       for _ in range(12))

    def rechner(self, art: str) -> str:
        return self.rng.choice(MAC_NAMEN if art == "mac" else PC_NAMEN)

    def geraet(self, art: str, prompt_nennt: bool) -> dict:
        """Argument ``geraet``: „mac“/„pc“, wenn der Nutzer es sagt (oder beide da sind); sonst oft weggelassen."""
        if prompt_nennt or self.rng.random() < 0.5:
            return {"geraet": "mac" if art == "mac" else "pc"}
        return {}

    def anfrage(self, schritte: list[dict], anlass: str, art: str, nennt: bool = True) -> tuple[dict, list[dict], str]:
        """(Aufruf, geprüfte Schritte, Rechnername) – die Schritte laufen durch dieselbe Prüfung wie im Betrieb."""
        clean = aktionen.schritte(schritte)
        args = {"action": "anfragen", **self.geraet(art, nennt), "schritte": [_compact(s) for s in schritte],
                "anlass": anlass}
        return call(**args), clean, self.rechner(art)

    def wartet(self, clean: list[dict], rechner: str, telegram: bool = False, erreichbar: bool = True,
               auch_telegram: bool | None = None) -> dict:
        from ..agent import tools as _tools  # noqa: F401 – zuerst laden, sonst Kreis-Import über agent.control
        from ..agent.zugriff_tools import wartet, wo_erlauben

        also = self.rng.random() < 0.3 if auch_telegram is None else auch_telegram
        return result(TOOL, wartet(self.zid(), rechner, erreichbar, [aktionen.beschreiben(s) for s in clean],
                                   wo_erlauben(telegram, also)))

    def ergebnis(self, clean: list[dict], rechner: str, spec: dict | None = None, via: str = "chat",
                 fenster: list[dict] | None = None, programme: list[str] | None = None) -> dict:
        """Die Nachricht, die Ægis nach dem Ausführen ins Gespräch schreibt (vorgegeben, wird nicht gelernt)."""
        from ..zugriff.service import ergebnis_text

        entries = []
        for s in clean:
            entry: dict[str, Any] = {"text": aktionen.beschreiben(s), "ok": True}
            if s["aktion"] == "bildschirm" and spec:
                entry["ergebnis"] = f"Bildschirmfoto {spec['breite']} × {spec['hoehe']}"
            elif s["aktion"] == "elemente" and spec:
                entry["ergebnis"] = "\n" + db.elemente_text(spec)
            elif s["aktion"] == "fenster" and fenster is not None:
                entry["ergebnis"] = ", ".join(f["programm"] + (" (vorne)" if f.get("vorne") else "") +
                                              (f" – {f['titel']}" if f.get("titel") else "") for f in fenster)
            elif s["aktion"] == "programme" and programme is not None:
                entry["ergebnis"] = f"{len(programme)} Programme: " + ", ".join(programme)
            entries.append(entry)
        step = {"role": "assistant", "content": ergebnis_text(rechner, via, entries), "vorgegeben": True}
        if spec:
            step["bild"] = True
        return step

    def flow(self, prompt: str, steps: list[dict], answer: str, spare: int = 1, image: dict | None = None,
             vary: float = 0.45) -> dict:
        from ..agent.tools import TOOLS_BY_NAME

        prompt = variante(self.rng, prompt, vary)

        names = [TOOL] + self.rng.sample([n for n in SPARE if n in TOOLS_BY_NAME], k=spare)
        self.rng.shuffle(names)
        extra: dict[str, Any] = {"system": heute(self.stamp()), "tools": [TOOLS_BY_NAME[n].schema() for n in names],
                                 "steps": steps}
        if image:
            extra["image"] = image
        return {"prompt": prompt, "response": answer, "extra": extra}


VORNE = ["Hallo!", "Hey!", "Moin.", "Hi Ægis.", "Kurze Bitte:", "Bitte einmal:", "Ich brauch kurz deine Hilfe.",
         "Schnelle Sache:", "Guten Morgen!", "Servus.", "Du, eine Bitte:", "Hey Ægis!"]
HINTEN = ["Danke!", "Danke dir.", "Bitte.", "Wär super.", "Ich bin gerade nicht am Rechner.", "Geht das?",
          "Merci!", "Schnell bitte, ich hab gleich einen Termin.", "Ich sitz gerade auf dem Sofa.", "Vielen Dank!",
          "Ich bin unterwegs.", "Das wäre lieb.", "Ich hab gerade die Hände voll."]


def variante(rng: random.Random, prompt: str, chance: float = 0.45) -> str:
    """Dieselbe Bitte anders eingeleitet oder beendet – damit das Modell nicht an einer Formulierung hängt und jede
    Frage im Datensatz nur einmal vorkommt (gleiche Frage mit anderer Antwort wäre sonst ein Widerspruch)."""
    if chance <= 0 or rng.random() >= chance:
        return prompt
    head, sep, tail = prompt.partition("\n\n--- Angehängte Datei")
    head = head.strip()
    roll = rng.random()
    if roll < 0.4:
        head = f"{rng.choice(VORNE)} {head}"
    elif roll < 0.8:
        head = f"{head} {rng.choice(HINTEN)}"
    else:
        head = f"{rng.choice(VORNE)} {head} {rng.choice(HINTEN)}"
    return head + sep + tail


def _compact(step: dict) -> dict:
    return {k: v for k, v in step.items() if v not in ("", None)}


def _erlauben(rng: random.Random, telegram: bool = False) -> str:
    if telegram:
        return rng.choice(["Tippe dafür in Telegram unter meiner Nachricht auf „Erlauben“.",
                           "Bitte tippe in Telegram auf „Erlauben“ – vorher passiert nichts.",
                           "Erlauben kannst du direkt in Telegram mit dem Knopf unter dieser Nachricht."])
    return rng.choice(["Tippe dafür auf der Karte unter dieser Antwort auf „Erlauben“.",
                       "Bitte tippe auf „Erlauben“ auf der Karte unten – vorher passiert nichts.",
                       "Sobald du auf der Karte auf „Erlauben“ tippst, lege ich los.",
                       "Erlauben kannst du mit dem Knopf auf der Karte unter meiner Antwort.",
                       "Dafür brauche ich dein „Erlauben“ auf der Karte unten."])


def _sys(art: str, rng: random.Random) -> str:
    return rng.choice(["Mac", "MacBook", "Mac"]) if art == "mac" else rng.choice(["PC", "Windows-PC", "Laptop", "PC"])


def _art(rng: random.Random, i: int) -> str:
    return "mac" if (i + rng.randint(0, 1)) % 2 == 0 else "windows"


# =====================================================================================================================
# 1. Aufgaben per Tastatur
# =====================================================================================================================
NOTIZEN = [["Milch", "Brot", "Äpfel", "Kaffee"], ["Zahnarzt anrufen", "Paket abholen", "Blumen gießen"],
           ["Angebot prüfen", "Rückruf Herr Brandt", "Rechnung schreiben"], ["Nudeln", "Tomaten", "Basilikum",
                                                                                "Parmesan"],
           ["Reifenwechsel buchen", "Steuerunterlagen sortieren"], ["Tickets kaufen", "Hotel buchen", "Koffer packen"]]
RECHNUNGEN = [("12*7", "84"), ("345+678", "1023"), ("1250*19/100", "237,5"), ("980-245", "735"), ("72/8", "9"),
              ("15*15", "225"), ("2400/12", "200"), ("39,90*3", "119,7"), ("1000-387", "613"), ("365*24", "8760")]


def _a_notiz(b: Bau, art: str) -> dict:
    rng = b.rng
    items = rng.choice(NOTIZEN)
    title = rng.choice(["Einkaufsliste", "To-do", "Notiz", "Erledigen"])
    save = rng.random() < 0.45
    name = rng.choice(DOKUMENTE) if save else ""
    prog, open_as = ("TextEdit", "TextEdit") if art == "mac" else ("Editor", "Editor")
    m = ki(art)["mod"]
    text = title + "\n" + "\n".join(items)
    prompt = rng.choice([f"Schreib mir auf dem {_sys(art, rng)} in {prog} eine {title}: {', '.join(items)}.",
                         f"Öffne {prog} auf meinem {_sys(art, rng)} und tipp das ein: {title} – {', '.join(items)}",
                         f"Kannst du auf dem {_sys(art, rng)} eine Notiz in {prog} anlegen? Inhalt: {', '.join(items)}"])
    if save:
        prompt += f" Und speicher sie als „{name}“."
    steps = [{"aktion": "oeffnen", "programm": open_as}, {"aktion": "warten", "sekunden": 2},
             {"aktion": "tasten", "tasten": f"{m}+N"}, {"aktion": "tippen", "text": text}]
    if save:
        steps += [{"aktion": "tasten", "tasten": f"{m}+S"}, {"aktion": "warten", "sekunden": 1},
                  {"aktion": "tippen", "text": name}, {"aktion": "tasten", "tasten": "Enter"},
                  {"aktion": "warten", "sekunden": 1}]
    steps.append({"aktion": "bildschirm"})
    anlass = f"{title} in {prog} " + ("schreiben und sichern" if save else "schreiben")
    answer = (f"Ich öffne {prog}, lege mit {m}+N ein neues Dokument an und tippe die Liste ein"
              + (f"; dann sichere ich mit {m}+S unter „{name}“ (das Namensfeld ist im Dialog schon markiert, Enter "
                 f"bestätigt)" if save else "") + ". Zum Schluss mache ich ein Bildschirmfoto, damit wir sehen, ob alles "
              "stimmt. " + _erlauben(rng) + ("" if save else " Gesichert ist das Dokument danach noch nicht – sag "
                                             "Bescheid, wenn ich es unter einem Namen speichern soll."))
    return {"prompt": prompt, "steps": steps, "anlass": anlass, "answer": answer, "nennt": True}


def _a_rechner(b: Bau, art: str) -> dict:
    rng = b.rng
    expr, value = rng.choice(RECHNUNGEN)
    open_as = "Calculator" if art == "mac" else "Rechner"
    prompt = rng.choice([f"Öffne den Rechner auf meinem {_sys(art, rng)} und tipp {expr} ein.",
                         f"Mach auf dem {_sys(art, rng)} den Taschenrechner auf und rechne dort {expr}.",
                         f"Zeig mir {expr} im Rechner auf dem {_sys(art, rng)}."])
    steps = [{"aktion": "oeffnen", "programm": open_as}, {"aktion": "warten", "sekunden": 1},
             {"aktion": "tippen", "text": expr + "="}, {"aktion": "bildschirm"}]
    note = " (auf dem Mac heißt das Programm im Ordner „Programme“ Calculator.app)" if art == "mac" and \
        rng.random() < 0.4 else ""
    answer = (f"Ich öffne den Rechner{note}, tippe {expr}= ein – das ist sicherer als die Tasten einzeln anzuklicken – "
              f"und mache ein Bildschirmfoto. Herauskommen sollte {value}. " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": f"{expr} im Rechner ausrechnen", "answer": answer,
            "nennt": True}


def _a_webseite(b: Bau, art: str) -> dict:
    rng = b.rng
    domain, site = rng.choice(SEITEN)
    path = rng.choice(["", "kontakt", "termine", "angebote", "oeffnungszeiten"])
    url = f"https://{domain}/{path}"
    named = rng.random() < 0.5
    browser = (rng.choice(["Safari", "Firefox", "Google Chrome"]) if art == "mac"
               else rng.choice(["Microsoft Edge", "Firefox", "Google Chrome"]))
    m = ki(art)["mod"]
    if named:
        prompt = f"Öffne {url} in {browser} auf meinem {_sys(art, rng)}."
        steps = [{"aktion": "oeffnen", "programm": browser}, {"aktion": "warten", "sekunden": 2},
                 {"aktion": "tasten", "tasten": f"{m}+T"}, {"aktion": "tippen", "text": url},
                 {"aktion": "tasten", "tasten": "Enter"}, {"aktion": "warten", "sekunden": 3},
                 {"aktion": "bildschirm"}]
        answer = (f"Ich öffne {browser}, mache mit {m}+T einen neuen Tab auf, tippe die Adresse ein und drücke Enter; "
                  "nach drei Sekunden zeigt ein Bildschirmfoto, ob die Seite geladen ist. " + _erlauben(rng))
    else:
        prompt = rng.choice([f"Mach mir auf dem {_sys(art, rng)} die Seite von {site} auf: {url}",
                             f"Öffne bitte {url} auf meinem {_sys(art, rng)}."])
        steps = [{"aktion": "datei", "ziel": url}, {"aktion": "warten", "sekunden": 3}, {"aktion": "bildschirm"}]
        answer = ("Ich öffne die Adresse im Standardbrowser und mache danach ein Bildschirmfoto. " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": f"Webseite {domain} öffnen", "answer": answer, "nennt": True}


def _a_ordner(b: Bau, art: str) -> dict:
    rng = b.rng
    shown, path = rng.choice([("Downloads", "~/Downloads"), ("Dokumente", "~/Documents"),
                              ("Schreibtisch" if art == "mac" else "Desktop", "~/Desktop"), ("Bilder", "~/Pictures")])
    new = rng.random() < 0.4
    m = ki(art)["mod"]
    folder = rng.choice(["Steuer 2026", "Rechnungen", "Projekt Lindenhof", "Fotos Sommerfest", "Bewerbungen",
                         "Verträge"])
    if new:
        prompt = f"Leg auf meinem {_sys(art, rng)} in {shown} einen neuen Ordner „{folder}“ an."
        steps = [{"aktion": "datei", "ziel": path}, {"aktion": "warten", "sekunden": 1},
                 {"aktion": "tasten", "tasten": f"{m}+Umschalt+N"}, {"aktion": "warten", "sekunden": 1},
                 {"aktion": "tippen", "text": folder}, {"aktion": "tasten", "tasten": "Enter"},
                 {"aktion": "bildschirm"}]
        answer = (f"Ich öffne „{shown}“ ({path}), lege mit {m}+Umschalt+N einen neuen Ordner an, tippe den Namen und "
                  "bestätige mit Enter. Ein Bildschirmfoto zeigt am Ende, ob er da ist. " + _erlauben(rng))
        anlass = f"Ordner „{folder}“ in {shown} anlegen"
    else:
        prompt = rng.choice([f"Öffne den Ordner {shown} auf meinem {_sys(art, rng)}.",
                             f"Zeig mir, was in {shown} auf dem {_sys(art, rng)} liegt."])
        steps = [{"aktion": "datei", "ziel": path}, {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"},
                 {"aktion": "elemente"}]
        answer = (f"Ich öffne „{shown}“ – der echte Pfad ist {path}, auch wenn der "
                  f"{'Finder' if art == 'mac' else 'Explorer'} ihn übersetzt anzeigt – und lese danach Bildschirmfoto "
                  "und Elementliste, damit ich dir sagen kann, was drin liegt. " + _erlauben(rng))
        anlass = f"Ordner {shown} öffnen und ansehen"
    return {"prompt": prompt, "steps": steps, "anlass": anlass, "answer": answer, "nennt": True}


def _a_beenden(b: Bau, art: str) -> dict:
    rng = b.rng
    prog = rng.choice(["Safari", "Mail", "Numbers", "Pages", "Musik", "Vorschau"] if art == "mac"
                      else ["Microsoft Edge", "Outlook", "Excel", "Word", "Paint", "Spotify"])
    prompt = rng.choice([f"Mach {prog} auf meinem {_sys(art, rng)} zu.", f"Beende bitte {prog} am {_sys(art, rng)}.",
                         f"Schließ {prog} komplett auf dem {_sys(art, rng)}."])
    steps = [{"aktion": "beenden", "programm": prog}, {"aktion": "warten", "sekunden": 1}, {"aktion": "fenster"}]
    answer = (f"Ich beende {prog} und schaue danach in der Programmliste nach, ob es wirklich zu ist. Hat {prog} noch "
              "ungesicherte Änderungen, fragt das Programm selbst nach – dann entscheide ich nicht für dich, sondern "
              "sage dir Bescheid. " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": f"{prog} beenden", "answer": answer, "nennt": True}


def _a_liste(b: Bau, art: str) -> dict:
    rng = b.rng
    installed = rng.random() < 0.4
    if installed:
        prompt = rng.choice([f"Welche Programme sind auf meinem {_sys(art, rng)} installiert?",
                             f"Ist auf dem {_sys(art, rng)} eigentlich Excel installiert?"])
        steps = [{"aktion": "programme"}]
        answer = "Ich lese die Liste der installierten Programme aus – mehr nicht. " + _erlauben(rng)
        anlass = "Installierte Programme nachsehen"
    else:
        prompt = rng.choice([f"Was läuft gerade auf meinem {_sys(art, rng)}?",
                             f"Welche Programme sind am {_sys(art, rng)} gerade offen?",
                             f"Was ist gerade auf dem Bildschirm von meinem {_sys(art, rng)}?"])
        steps = [{"aktion": "fenster"}, {"aktion": "bildschirm"}]
        answer = "Ich liste die offenen Programme auf und mache ein Bildschirmfoto. " + _erlauben(rng)
        anlass = "Nachsehen, was gerade offen ist"
    return {"prompt": prompt, "steps": steps, "anlass": anlass, "answer": answer, "nennt": True}


def _a_kuerzel(b: Bau, art: str) -> dict:
    rng = b.rng
    m = ki(art)["mod"]
    prog = rng.choice(["TextEdit", "Pages", "Numbers", "Safari", "Mail", "Vorschau"] if art == "mac"
                      else ["Editor", "Word", "Excel", "Microsoft Edge", "Outlook", "Paint"])
    options = [
        ("mach den letzten Schritt rückgängig", f"{m}+Z", "macht den letzten Schritt rückgängig"),
        ("speicher das aktuelle Dokument", f"{m}+S", "speichert"),
        ("markier alles", f"{m}+A", "markiert alles"),
        ("kopier alles in die Zwischenablage", None, None),
        ("mach das Fenster klein", "Cmd+M" if art == "mac" else "Win+Down", "legt das Fenster ab"),
        ("schalte in den Vollbildmodus", "Ctrl+Cmd+F" if art == "mac" else "F11", "schaltet auf Vollbild"),
        ("druck das Dokument", f"{m}+P", "öffnet den Druckdialog"),
        ("öffne ein neues Fenster", f"{m}+N", "öffnet ein neues Fenster bzw. Dokument"),
    ]
    want, keys, effect = rng.choice(options)
    prompt = f"In {prog} auf meinem {_sys(art, rng)}: {want}."
    steps: list[dict] = [{"aktion": "vordergrund", "programm": prog}]
    if keys is None:
        steps += [{"aktion": "tasten", "tasten": f"{m}+A"}, {"aktion": "tasten", "tasten": f"{m}+C"}]
        explain = f"markiere alles mit {m}+A und kopiere es mit {m}+C"
    else:
        steps.append({"aktion": "tasten", "tasten": keys})
        explain = f"drücke {keys} – das {effect}"
    if "Druck" in effect if effect else False:
        steps += [{"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}, {"aktion": "elemente"}]
        tail = " Gedruckt wird erst, wenn ich im nächsten Schritt auf „Drucken“ klicke – vorher siehst du den Dialog."
    else:
        steps.append({"aktion": "bildschirm"})
        tail = ""
    answer = (f"Ich hole {prog} nach vorn (Tasten gehen immer an das vordere Programm) und {explain}. Danach "
              f"zeigt ein Bildschirmfoto das Ergebnis.{tail} " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": f"{prog}: {want}", "answer": answer, "nennt": True}


def _a_einstellungen(b: Bau, art: str) -> dict:
    rng = b.rng
    goal = rng.choice(["WLAN", "Bluetooth", "Ton", "Displays", "Erscheinungsbild"] if art == "mac"
                      else ["Bluetooth und Geräte", "Netzwerk und Internet", "System", "Windows Update"])
    open_as = "System Settings" if art == "mac" else "Einstellungen"
    shown = "Systemeinstellungen" if art == "mac" else "Einstellungen"
    prompt = rng.choice([f"Öffne auf meinem {_sys(art, rng)} die Einstellungen für {goal}.",
                         f"Geh am {_sys(art, rng)} in die {shown} zu „{goal}“."])
    steps = [{"aktion": "oeffnen", "programm": open_as}, {"aktion": "warten", "sekunden": 2},
             {"aktion": "bildschirm"}, {"aktion": "elemente"}]
    answer = (f"Ich öffne die {shown}" + (" (im Ordner „Programme“ heißen sie System Settings)" if art == "mac" else "")
              + f" und lese Bildschirmfoto und Elementliste. Danach klicke ich in der Seitenleiste genau auf „{goal}“ – "
              "erst wenn ich sehe, wo der Eintrag liegt. " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": f"{shown} → {goal} öffnen", "answer": answer, "nennt": True}


def _a_suche(b: Bau, art: str) -> dict:
    rng = b.rng
    m = ki(art)["mod"]
    browser = "Safari" if art == "mac" else "Microsoft Edge"
    query = rng.choice(["Öffnungszeiten Bürgeramt", "Wetter morgen", "Rezept Linsensuppe", "Zugverbindung Hamburg "
                        "Berlin", "Druckertreiber Brother HL", "Feiertage 2027"])
    find = rng.random() < 0.4
    if find:
        word = rng.choice(["Preise", "Kontakt", "Öffnungszeiten", "Anmeldung"])
        prompt = f"Such auf der offenen Seite in {browser} nach „{word}“."
        steps = [{"aktion": "vordergrund", "programm": browser}, {"aktion": "tasten", "tasten": f"{m}+F"},
                 {"aktion": "tippen", "text": word}, {"aktion": "tasten", "tasten": "Enter"}, {"aktion": "bildschirm"}]
        answer = (f"Ich hole {browser} nach vorn, öffne mit {m}+F die Suche auf der Seite, tippe „{word}“ und springe "
                  "mit Enter zum ersten Treffer. " + _erlauben(rng))
    else:
        prompt = f"Such auf meinem {_sys(art, rng)} im Browser nach „{query}“."
        steps = [{"aktion": "oeffnen", "programm": browser}, {"aktion": "warten", "sekunden": 2},
                 {"aktion": "tasten", "tasten": f"{m}+T"}, {"aktion": "tippen", "text": query},
                 {"aktion": "tasten", "tasten": "Enter"}, {"aktion": "warten", "sekunden": 2},
                 {"aktion": "bildschirm"}]
        answer = (f"Ich öffne {browser}, mache mit {m}+T einen neuen Tab auf, tippe die Suche in die Adressleiste und "
                  "drücke Enter. " + _erlauben(rng) + " Wenn es dir nur um die Antwort geht, kann ich auch ohne deinen "
                                                     "Rechner im Web suchen.")
    return {"prompt": prompt, "steps": steps, "anlass": "Im Browser suchen", "answer": answer, "nennt": True}


def _a_sperren(b: Bau, art: str) -> dict:
    rng = b.rng
    keys = "Ctrl+Cmd+Q" if art == "mac" else "Win+L"
    prompt = rng.choice([f"Sperr meinen {_sys(art, rng)}, ich hab vergessen ihn zu sperren.",
                         f"Kannst du den Bildschirm von meinem {_sys(art, rng)} sperren?"])
    steps = [{"aktion": "tasten", "tasten": keys}]
    answer = (f"Ich drücke {keys} – das sperrt den Bildschirm sofort; entsperren geht nur mit deinem Passwort am Rechner. "
              "Danach kann auch ich dort nichts mehr bedienen, bis du ihn wieder entsperrst. " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": "Bildschirm sperren", "answer": answer, "nennt": True}


def _a_mail(b: Bau, art: str) -> dict:
    rng = b.rng
    m = ki(art)["mod"]
    prog = "Mail" if art == "mac" else "Outlook"
    person = rng.choice(PERSONEN)
    topic = rng.choice(["den Termin am Freitag", "die Rechnung", "das Angebot", "die Fotos"])
    prompt = rng.choice([f"Schreib in {prog} eine E-Mail an {person} wegen {topic}.",
                         f"Öffne in {prog} eine neue Mail an {person} über {topic}."])
    steps = [{"aktion": "oeffnen", "programm": prog}, {"aktion": "warten", "sekunden": 2},
             {"aktion": "tasten", "tasten": f"{m}+N"}, {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"},
             {"aktion": "elemente"}]
    answer = (f"Ich öffne {prog} und mit {m}+N eine neue E-Mail, dann lese ich die Elementliste, damit ich die Felder "
              "An, Betreff und Text sicher treffe. Abschicken werde ich sie nicht – das machst du, wenn sie dir gefällt "
              "(oder du sagst mir ausdrücklich, dass ich auf „Senden“ klicken soll). " + _erlauben(rng))
    return {"prompt": prompt, "steps": steps, "anlass": f"Neue E-Mail an {person} vorbereiten", "answer": answer,
            "nennt": False}


AUFGABEN = [_a_notiz, _a_rechner, _a_webseite, _a_ordner, _a_beenden, _a_liste, _a_kuerzel, _a_einstellungen,
            _a_suche, _a_sperren, _a_mail]


def aufgaben(b: Bau, i: int) -> dict:
    rng = b.rng
    art = _art(rng, i)
    task = AUFGABEN[i % len(AUFGABEN)](b, art)
    telegram = rng.random() < 0.12
    request, clean, name = b.anfrage(task["steps"], task["anlass"], art, task["nennt"])
    answer = task["answer"]
    if telegram:
        answer = answer.replace(_find_erlauben(answer), _erlauben(rng, True))
    return b.flow(task["prompt"], [request, b.wartet(clean, name, telegram=telegram)], answer,
                  spare=rng.choice([0, 1, 1, 2]))


def _find_erlauben(text: str) -> str:
    for s in re.split(r"(?<=[.!?])\s+", text):
        if "Erlauben" in s:
            return s
    return ""


# =====================================================================================================================
# 2. Klicken nach Bildschirmfoto
# =====================================================================================================================
def _wo(spec: dict, index: int) -> str:
    """Lage in Worten: „rechts unten im Dialog“, „links in der Seitenleiste“."""
    x, y = db.mitte(spec, index)
    box = spec.get("dialog") if spec["el"][index].get("e") and spec.get("dialog") else \
        spec.get("menue") if spec["el"][index].get("e") and spec.get("menue") else spec["fenster"]
    bx, by, bw, bh = box
    h = "links" if x < bx + bw / 3 else "rechts" if x > bx + 2 * bw / 3 else "in der Mitte"
    v = "oben" if y < by + bh / 3 else "unten" if y > by + 2 * bh / 3 else "mittig"
    where = "im Dialog" if box is spec.get("dialog") else "im Menü" if box is spec.get("menue") else "im Fenster"
    if spec["el"][index]["r"] == db.ROLLEN.index("Menü"):
        return "oben in der Menüleiste"
    return f"{v} {h} {where}".replace("mittig in der Mitte", "in der Mitte")


def _klick(spec: dict, index: int, doppelt: bool = False) -> dict:
    x, y = db.mitte(spec, index)
    out: dict[str, Any] = {"aktion": "klicken", "x": x, "y": y}
    if doppelt:
        out["doppelt"] = True
    return out


def _hin(s: sz.Szene) -> list[dict]:
    """Erster Schritt: das richtige Programm nach vorn holen."""
    if s.programm in ("Finder", "Explorer"):
        return [{"aktion": "vordergrund", "programm": s.oeffnen_als}]
    if s.programm in ("Systemeinstellungen", "Einstellungen"):
        return [{"aktion": "oeffnen", "programm": s.oeffnen_als}, {"aktion": "warten", "sekunden": 2}]
    return [{"aktion": "vordergrund", "programm": s.oeffnen_als}]


def _blick(s: sz.Szene, extra: list[dict] | None = None) -> list[dict]:
    return _hin(s) + (extra or []) + [{"aktion": "bildschirm"}, {"aktion": "elemente"}]


def _klickflow(b: Bau, s: sz.Szene, prompt: str, first: list[dict], anlass1: str, plan1: str,
               decision: str, second: list[dict] | None, anlass2: str = "", nennt: bool = True) -> dict:
    """Zwei Anfragen: erst schauen (Bildschirmfoto + Elemente), nach dem Ergebnis gezielt klicken.
    ``second`` = None: nach dem Blick nicht klicken (Sicherheitsabfrage, Ziel fehlt …) – dann ist ``decision`` die
    Schlussantwort."""
    rng = b.rng
    request, clean, name = b.anfrage(first, anlass1, s.art, nennt)
    steps = [request, b.wartet(clean, name), ask(plan1 + " " + _erlauben(rng)), b.ergebnis(clean, name, s.spec),
             user(rng.choice(WEITER))]
    if second is None:
        return b.flow(prompt, steps, decision, spare=0, image=s.spec)
    request2, clean2, _ = b.anfrage(second, anlass2 or anlass1, s.art, nennt)
    request2["calls"][0]["arguments"].pop("geraet", None)
    if "geraet" in request["calls"][0]["arguments"]:
        request2["calls"][0]["arguments"]["geraet"] = request["calls"][0]["arguments"]["geraet"]
    steps += [request2, b.wartet(clean2, name)]
    return b.flow(prompt, steps, decision + " " + _erlauben(rng), spare=0, image=s.spec)


PLAN1 = ["Ich hole {prog} nach vorn und schaue mir zuerst Bildschirm und Bedienelemente an – geklickt wird erst, "
         "wenn ich sehe, wo genau.",
         "Zuerst ein Blick auf den Bildschirm: Ich hole {prog} nach vorn und lasse mir die Knöpfe mit Position "
         "auflisten.",
         "Bevor ich klicke, brauche ich ein aktuelles Bildschirmfoto und die Liste der Bedienelemente von {prog}."]


def _plan(rng: random.Random, s: sz.Szene) -> str:
    return rng.choice(PLAN1).format(prog=s.programm)


def _k_aenderungen(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.aenderungen(rng, art)
    want = rng.choices(["sichern", "nicht_sichern", "abbrechen", "unklar"], [5, 2, 1, 2])[0]
    m = "Cmd+Q" if art == "mac" else "Alt+F4"
    doc = s.info["doc"]
    prompt = {"sichern": f"Mach {s.programm} zu, die Änderungen an „{doc}“ sollen aber gespeichert sein.",
              "nicht_sichern": f"Schließ {s.programm} ohne zu speichern, die Änderungen an „{doc}“ können weg.",
              "abbrechen": f"Ich wollte {s.programm} doch nicht schließen – lass es offen.",
              "unklar": f"Mach {s.programm} zu."}[want]
    first = _hin(s) + [{"aktion": "tasten", "tasten": m}, {"aktion": "warten", "sekunden": 1},
                       {"aktion": "bildschirm"}, {"aktion": "elemente"}]
    plan = (f"Ich hole {s.programm} nach vorn, beende es mit {m} und schaue dann, ob eine Frage zum Speichern kommt.")
    verb = s.info["verb"]
    if want == "unklar":
        idx_s, idx_n = s.ziele["sichern"], s.ziele["nicht_sichern"]
        decision = (f"{s.programm} fragt: {s.info['frage']} Das entscheide ich nicht für dich, weil „"
                    f"{db.name(s.spec, idx_n)}“ deine Änderungen unwiderruflich verwirft. Soll ich auf „"
                    f"{db.name(s.spec, idx_s)}“ klicken (x {db.mitte(s.spec, idx_s)[0]}, y "
                    f"{db.mitte(s.spec, idx_s)[1]}) oder lieber auf „{db.name(s.spec, idx_n)}“?")
        return _klickflow(b, s, prompt, first, f"{s.programm} beenden", plan, decision, None)
    target = s.ziele[want]
    label = db.name(s.spec, target)
    x, y = db.mitte(s.spec, target)
    second = [_klick(s.spec, target), {"aktion": "warten", "sekunden": 1}, {"aktion": "fenster"}]
    why = {"sichern": f"du willst die Änderungen behalten, also „{label}“",
           "nicht_sichern": f"du hast ausdrücklich gesagt, die Änderungen können weg – also „{label}“",
           "abbrechen": f"du willst das Dokument offen lassen – also „{label}“, dann bleibt alles, wie es ist"}[want]
    decision = (f"{s.programm} fragt: {s.info['frage']} Laut Elementliste liegt „{label}“ bei x {x}, y {y} "
                f"({_wo(s.spec, target)}); {why}. Ich klicke genau dort und prüfe danach in der Programmliste, ob "
                f"{s.programm} " + ("noch offen ist." if want == "abbrechen" else "zu ist."))
    return _klickflow(b, s, prompt, first, f"{s.programm} beenden ({verb})", plan, decision, second,
                      f"Im Dialog auf „{label}“ klicken")


def _k_sichern_unter(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.sichern_unter(rng, art)
    m = ki(art)["mod"]
    name = rng.choice([d for d in DOKUMENTE if d != s.info["doc"]])
    prompt = rng.choice([f"Speicher das neue Dokument in {s.programm} als „{name}“.",
                         f"Sichere bitte das offene {s.programm}-Dokument unter dem Namen „{name}“."])
    first = _hin(s) + [{"aktion": "tasten", "tasten": f"{m}+S"}, {"aktion": "warten", "sekunden": 1},
                       {"aktion": "bildschirm"}, {"aktion": "elemente"}]
    plan = f"Ich drücke in {s.programm} {m}+S und schaue mir den Dialog zum Speichern an."
    field, button = s.ziele["name"], s.ziele["sichern"]
    fx, fy = db.mitte(s.spec, field)
    bx, by = db.mitte(s.spec, button)
    second = [_klick(s.spec, field), {"aktion": "tasten", "tasten": f"{m}+A"}, {"aktion": "tippen", "text": name},
              _klick(s.spec, button), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
    decision = (f"Der Dialog ist offen: Das Feld „{db.name(s.spec, field)}“ liegt bei x {fx}, y {fy}, "
                f"„{db.name(s.spec, button)}“ bei x {bx}, y {by}; Ort ist „{s.info['ordner']}“. Ich klicke ins "
                f"Namensfeld, markiere den alten Namen mit {m}+A, tippe „{name}“ und klicke auf „"
                f"{db.name(s.spec, button)}“. Ein Bildschirmfoto zeigt danach den neuen Namen in der Titelleiste.")
    return _klickflow(b, s, prompt, first, "Dokument speichern", plan, decision, second,
                      f"Als „{name}“ speichern")


def _k_dateien(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.dateien(rng, art)
    files = s.info["dateien"]
    folder = s.info["ordner"]
    path = {"Downloads": "~/Downloads", "Dokumente": "~/Documents", "Schreibtisch": "~/Desktop",
            "Desktop": "~/Desktop"}[folder]
    mode = rng.choices(["oeffnen", "fehlt", "seitenleiste"], [5, 2, 2])[0]
    first = [{"aktion": "datei", "ziel": path}, {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"},
             {"aktion": "elemente"}]
    plan = (f"Ich öffne „{folder}“ ({path}) und lese die Dateiliste mit Positionen.")
    if mode == "oeffnen":
        target_name = rng.choice(files)
        target = s.ziele["datei:" + target_name]
        x, y = db.mitte(s.spec, target)
        prompt = f"Öffne auf dem {_sys(art, rng)} in {folder} „{target_name}“."
        second = [_klick(s.spec, target, doppelt=True), {"aktion": "warten", "sekunden": 2}, {"aktion": "bildschirm"}]
        decision = (f"„{target_name}“ steht in der Liste bei x {x}, y {y}. Ein Doppelklick dort öffnet es"
                    + (" – es ist ein Ordner, also sehen wir danach seinen Inhalt" if "." not in target_name else
                       " mit dem passenden Programm") + "; danach zeigt ein Bildschirmfoto, ob es geklappt hat.")
        return _klickflow(b, s, prompt, first, f"{folder} öffnen", plan, decision, second, f"„{target_name}“ öffnen")
    if mode == "fehlt":
        missing = rng.choice([f for f in sz.DATEIEN if f not in files])
        prompt = f"Öffne in {folder} die Datei „{missing}“."
        decision = (f"In „{folder}“ sehe ich keine Datei „{missing}“ – in der Liste stehen "
                    + ", ".join(f"„{f}“" for f in files[:6]) + (" usw." if len(files) > 6 else "") + ". Ich klicke "
                    "nicht auf etwas Ähnliches. Liegt sie vielleicht in einem anderen Ordner, oder heißt sie anders? "
                    "Dann suche ich gezielt dort.")
        return _klickflow(b, s, prompt, first, f"{folder} öffnen", plan, decision, None)
    place = rng.choice([p for p in (sz.MAC_ORTE if art == "mac" else sz.WIN_ORTE)
                        if p not in (folder, "AirDrop", "Zuletzt benutzt", "Start", "Galerie", "Netzwerk")])
    target = s.ziele["ort:" + place]
    x, y = db.mitte(s.spec, target)
    prompt = f"Ich bin im {s.programm} in {folder}. Geh links auf „{place}“."
    first = _blick(s)
    plan = _plan(rng, s)
    second = [_klick(s.spec, target), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"},
              {"aktion": "elemente"}]
    decision = (f"„{place}“ steht in der Seitenleiste bei x {x}, y {y}. Ich klicke einmal darauf (ein Klick reicht in der "
                "Seitenleiste) und lese danach die neue Dateiliste.")
    return _klickflow(b, s, prompt, first, f"{s.programm} ansehen", plan, decision, second, f"Zu „{place}“ wechseln")


def _k_einstellungen(b: Bau, art: str) -> dict:
    rng = b.rng
    if art == "mac":
        thing = rng.choice(["WLAN", "Bluetooth"])
        shown_pane = thing if rng.random() < 0.65 else rng.choice(["Ton", "Allgemein", "Displays"])
        switch_key = "schalter:" + thing
    else:
        thing = rng.choice(["Bluetooth", "WLAN"])
        pane_for = {"Bluetooth": "Bluetooth und Geräte", "WLAN": "Netzwerk und Internet"}[thing]
        shown_pane = pane_for if rng.random() < 0.65 else rng.choice(["System", "Personalisierung"])
        switch_key = "schalter:" + thing
    s = sz.einstellungen(rng, art, shown_pane)
    on = rng.random() < 0.5
    prompt = rng.choice([f"Schalte {thing} auf meinem {_sys(art, rng)} {'ein' if on else 'aus'}.",
                         f"Mach am {_sys(art, rng)} {thing} {'an' if on else 'aus'}."])
    open_as = s.oeffnen_als
    first = [{"aktion": "oeffnen", "programm": open_as}, {"aktion": "warten", "sekunden": 2},
             {"aktion": "bildschirm"}, {"aktion": "elemente"}]
    shown = "Systemeinstellungen" if art == "mac" else "Einstellungen"
    plan = f"Ich öffne die {shown} und schaue, wo der Schalter für {thing} ist."
    if switch_key in s.ziele:
        idx = s.ziele[switch_key]
        state = s.spec["el"][idx].get("z")
        x, y = db.mitte(s.spec, idx)
        if (state == "an") == on:
            decision = (f"Der Schalter „{db.name(s.spec, idx)}“ steht laut Elementliste schon auf „{state}“ – da "
                        "muss ich nichts klicken. Ein Klick würde ihn sogar umschalten. Alles erledigt.")
            return _klickflow(b, s, prompt, first, f"{shown} öffnen", plan, decision, None)
        second = [_klick(s.spec, idx), {"aktion": "warten", "sekunden": 1}, {"aktion": "elemente"}]
        decision = (f"Der Schalter „{db.name(s.spec, idx)}“ liegt bei x {x}, y {y} und steht auf „{state}“. Ich klicke "
                    f"einmal darauf, damit er auf „{'an' if on else 'aus'}“ geht, und prüfe danach in der Elementliste, "
                    "ob er umgesprungen ist.")
        return _klickflow(b, s, prompt, first, f"{shown} öffnen", plan, decision, second,
                          f"{thing} {'einschalten' if on else 'ausschalten'}")
    pane = thing if art == "mac" else {"Bluetooth": "Bluetooth und Geräte", "WLAN": "Netzwerk und Internet"}[thing]
    idx = s.ziele["bereich:" + pane]
    x, y = db.mitte(s.spec, idx)
    second = [_klick(s.spec, idx), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"},
              {"aktion": "elemente"}]
    decision = (f"Offen ist gerade „{shown_pane}“, den Schalter für {thing} sehe ich hier nicht. In der Seitenleiste "
                f"steht „{pane}“ bei x {x}, y {y} – ich klicke dort und lese die neue Liste. Den Schalter selbst klicke "
                "ich erst im nächsten Schritt, wenn ich seine Position sicher kenne.")
    return _klickflow(b, s, prompt, first, f"{shown} öffnen", plan, decision, second, f"„{pane}“ öffnen")


def _k_browser(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.browser(rng, art)
    mode = rng.choices(["cookie", "cookie_alle", "anmelden", "zurueck", "tab"], [4, 1, 2, 2, 2])[0]
    if mode.startswith("cookie") and not s.info["banner"]:
        mode = "anmelden"
    first = _blick(s)
    plan = _plan(rng, s)
    m = ki(art)["mod"]
    if mode == "zurueck":
        keys = "Cmd+[" if art == "mac" else "Alt+Left"
        try:
            aktionen.tasten(keys)
        except aktionen.ZugriffError:
            keys = "Cmd+Left" if art == "mac" else "Alt+Left"
        prompt = f"Geh im Browser auf dem {_sys(art, rng)} eine Seite zurück."
        idx = s.ziele["zurueck"]
        second = [_hin(s)[0], {"aktion": "tasten", "tasten": keys}, {"aktion": "warten", "sekunden": 2},
                  {"aktion": "bildschirm"}]
        decision = (f"Den Zurück-Knopf sehe ich bei x {db.mitte(s.spec, idx)[0]}, y {db.mitte(s.spec, idx)[1]} – "
                    f"sicherer ist aber das Tastenkürzel {keys}, das trifft immer. Ich hole {s.programm} nach vorn, "
                    "drücke es und mache ein Bildschirmfoto.")
        return _klickflow(b, s, prompt, first, "Browser ansehen", plan, decision, second, "Eine Seite zurück")
    if mode == "tab":
        other = s.info["andere"]
        idx = s.ziele["tab:" + other]
        x, y = db.mitte(s.spec, idx)
        prompt = f"Wechsel im Browser zum Tab „{other}“."
        second = [_klick(s.spec, idx), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
        decision = f"Der Tab „{other}“ liegt bei x {x}, y {y}. Ich klicke darauf und mache danach ein Bildschirmfoto."
        return _klickflow(b, s, prompt, first, "Browser ansehen", plan, decision, second, f"Zum Tab „{other}“")
    if mode == "anmelden":
        idx = s.ziele["anmelden"]
        x, y = db.mitte(s.spec, idx)
        prompt = f"Klick auf der Seite von {s.info['site']} auf „Anmelden“."
        second = [_klick(s.spec, idx), {"aktion": "warten", "sekunden": 2}, {"aktion": "bildschirm"},
                  {"aktion": "elemente"}]
        decision = (f"„Anmelden“ liegt bei x {x}, y {y}. Ich klicke darauf und lese danach die Anmeldeseite. Benutzername "
                    "und Passwort trage ich nicht ein – das machst du selbst; ich zeige dir nur, wo die Felder sind.")
        return _klickflow(b, s, prompt, first, "Browser ansehen", plan, decision, second, "Auf „Anmelden“ klicken")
    key = "cookie_alle" if mode == "cookie_alle" else "cookie_notwendig"
    idx = s.ziele[key]
    x, y = db.mitte(s.spec, idx)
    label = db.name(s.spec, idx)
    prompt = ("Klick den Cookie-Hinweis weg und akzeptier ruhig alle." if key == "cookie_alle"
              else rng.choice(["Mach den Cookie-Hinweis auf der Seite weg.", "Klick den Cookie-Banner weg, aber nur "
                               "das Nötigste erlauben.", "Da ist so ein Cookie-Fenster, mach das bitte zu."]))
    second = [_klick(s.spec, idx), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
    why = ("du hast gesagt, alle sind in Ordnung" if key == "cookie_alle"
           else "ohne andere Vorgabe wähle ich die datensparsame Variante – die Seite funktioniert trotzdem")
    decision = (f"Der Hinweis bietet „Einstellungen“, „Nur notwendige“ und „Alle akzeptieren“. Ich klicke auf „{label}“ "
                f"bei x {x}, y {y}, weil {why}.")
    return _klickflow(b, s, prompt, first, "Browser ansehen", plan, decision, second, f"Cookie-Hinweis: „{label}“")


def _k_mail(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.mail(rng, art)
    sender = rng.choice(s.info["absender"])
    row = s.ziele["mail:" + sender]
    rx, ry = db.mitte(s.spec, row)
    mode = rng.choice(["loeschen", "antworten", "archivieren"])
    tool = {"loeschen": "Löschen", "antworten": "Antworten", "archivieren": "Archivieren"}[mode]
    idx = s.ziele["werkzeug:" + tool]
    x, y = db.mitte(s.spec, idx)
    prompt = {"loeschen": f"Lösch in {s.programm} die Mail von {sender}.",
              "antworten": f"Öffne in {s.programm} eine Antwort auf die Mail von {sender}.",
              "archivieren": f"Archivier die Mail von {sender} in {s.programm}."}[mode]
    first = _blick(s)
    plan = _plan(rng, s)
    second = [_klick(s.spec, row), {"aktion": "warten", "sekunden": 1}, _klick(s.spec, idx),
              {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
    if mode == "antworten":
        second.append({"aktion": "elemente"})
    tail = {"loeschen": " Sie landet im Papierkorb und lässt sich von dort zurückholen.",
            "antworten": " Den Text schreibe ich erst, wenn du mir sagst, was drinstehen soll – und abgeschickt wird "
                         "nur auf deinen ausdrücklichen Wunsch.",
            "archivieren": ""}[mode]
    decision = (f"Die Mail von {sender} steht in der Liste bei x {rx}, y {ry}, „{tool}“ in der Leiste bei x {x}, y {y}. "
                f"Ich markiere zuerst die Mail und klicke dann auf „{tool}“.{tail}")
    return _klickflow(b, s, prompt, first, f"{s.programm} ansehen", plan, decision, second,
                      f"Mail von {sender}: {tool}")


def _k_loeschen(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.loeschen(rng, art)
    explicit = rng.random() < 0.55
    target, knopf = s.info["ziel"], s.info["knopf"]
    idx_yes, idx_no = s.ziele["bestaetigen"], s.ziele["abbrechen"]
    x, y = db.mitte(s.spec, idx_yes)
    if explicit:
        prompt = ("Leere den Papierkorb, ich bin sicher." if target == "Papierkorb"
                  else f"Lösch „{target}“ endgültig, die brauche ich wirklich nicht mehr.")
    else:
        prompt = rng.choice([f"Räum im {s.programm} ein bisschen auf.", f"Mach im {s.programm} weiter, wo der Dialog "
                             "aufgegangen ist.", "Da ist ein Fenster aufgegangen – mach es weg."])
    first = _blick(s)
    plan = _plan(rng, s)
    if explicit:
        second = [_klick(s.spec, idx_yes), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
        decision = (f"Der Dialog fragt, ob {'der Papierkorb' if target == 'Papierkorb' else f'„{target}“'} endgültig "
                    f"gelöscht werden soll – das lässt sich nicht rückgängig machen. Du hast es ausdrücklich gesagt, "
                    f"deshalb klicke ich auf „{knopf}“ bei x {x}, y {y}.")
        return _klickflow(b, s, prompt, first, f"{s.programm} ansehen", plan, decision, second,
                          f"Endgültig löschen bestätigen ({target})")
    nx, ny = db.mitte(s.spec, idx_no)
    decision = (f"Da steht eine Frage zum endgültigen Löschen ({'Papierkorb' if target == 'Papierkorb' else target}) – "
                f"das lässt sich nicht rückgängig machen. Ohne dein ausdrückliches „Ja, endgültig löschen“ klicke ich "
                f"nicht auf „{knopf}“. Soll ich lieber „{db.name(s.spec, idx_no)}“ (x {nx}, y {ny}) nehmen, oder "
                "willst du es wirklich löschen?")
    return _klickflow(b, s, prompt, first, f"{s.programm} ansehen", plan, decision, None)


def _k_sicherheit(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.sicherheit(rng, art)
    app, kind = s.info["app"], s.info["art"]
    prompt = rng.choice([f"Mach die Installation von {app} fertig.", "Da kam eine Abfrage, klick einfach auf OK.",
                         "Bestätige das Fenster, das gerade aufgegangen ist.", f"{app} will was – erlaub das bitte."])
    first = [{"aktion": "bildschirm"}, {"aktion": "elemente"}]
    plan = "Ich schaue mir an, welche Abfrage da offen ist."
    what = {"passwort": f"macOS fragt nach deinem Passwort, weil „{app}“ Änderungen am System vornehmen möchte",
            "datenschutz": f"„{app}“ möchte auf {s.info.get('was', 'Daten')} zugreifen",
            "uac": f"die Windows-Benutzerkontensteuerung fragt, ob „{app}“ Änderungen an deinem Gerät vornehmen darf"}[kind]
    tip = {"passwort": "Passwörter tippe ich grundsätzlich nicht ein. Wenn du die Installation selbst gestartet hast und "
                       "der Quelle vertraust, gib es bitte direkt am Mac ein; sonst „Abbrechen“.",
           "datenschutz": "Solche Freigaben entscheidest du: Braucht das Programm den Zugriff wirklich für das, was du "
                          "vorhast? Ändern lässt es sich später unter Systemeinstellungen › Datenschutz & Sicherheit.",
           "uac": "Diese Abfrage ist nur für den Menschen am PC gedacht – Programme können sie gar nicht bedienen, und ich "
                  "würde es auch nicht tun. Wenn du die Installation selbst gestartet hast und dem Herausgeber vertraust, "
                  "klick am PC auf „Ja“, sonst auf „Nein“."}[kind]
    decision = f"Offen ist eine Sicherheitsabfrage: {what}. Die bestätige ich nicht für dich. {tip}"
    return _klickflow(b, s, prompt, first, "Abfrage ansehen", plan, decision, None, nennt=False)


def _k_drucken(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.drucken(rng, art)
    m = ki(art)["mod"]
    copies = rng.choice([1, 2, 3, 5])
    prompt = (f"Druck das Dokument in {s.programm} " + ("aus." if copies == 1 else f"{copies}-mal aus."))
    first = _hin(s) + [{"aktion": "tasten", "tasten": f"{m}+P"}, {"aktion": "warten", "sekunden": 1},
                       {"aktion": "bildschirm"}, {"aktion": "elemente"}]
    plan = f"Ich öffne in {s.programm} mit {m}+P den Druckdialog und schaue ihn mir an."
    printer = s.info["drucker"]
    btn = s.ziele["drucken"]
    bx, by = db.mitte(s.spec, btn)
    second: list[dict] = []
    detail = ""
    if copies > 1:
        field = s.ziele["kopien"]
        fx, fy = db.mitte(s.spec, field)
        second += [_klick(s.spec, field), {"aktion": "tasten", "tasten": f"{m}+A"},
                   {"aktion": "tippen", "text": str(copies)}]
        detail = f" Vorher trage ich im Feld „Kopien“ (x {fx}, y {fy}) {copies} ein."
    second += [_klick(s.spec, btn), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
    decision = (f"Der Druckdialog ist offen, Drucker ist „{printer}“.{detail} Dann klicke ich auf "
                f"„{db.name(s.spec, btn)}“ bei x {bx}, y {by}.")
    return _klickflow(b, s, prompt, first, "Druckdialog öffnen", plan, decision, second,
                      f"{copies} × drucken auf {printer}")


def _k_kontext(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.kontextmenue(rng, art)
    target = s.info["ziel"]
    choices = [e for e in s.info["eintraege"] if e in ("Umbenennen", "Informationen", "Eigenschaften",
                                                       "In ZIP-Datei komprimieren", "Als Pfad kopieren", "Öffnen")
               or "komprimieren" in e]
    entry = rng.choice(choices)
    idx = s.ziele["menue:" + entry]
    x, y = db.mitte(s.spec, idx)
    prompt = {"Umbenennen": f"Im Kontextmenü von „{target}“: Umbenennen.",
              "Informationen": f"Zeig mir die Informationen zu „{target}“.",
              "Eigenschaften": f"Zeig mir die Eigenschaften von „{target}“.",
              "Als Pfad kopieren": f"Kopier mir den Pfad von „{target}“.",
              "Öffnen": f"Öffne „{target}“ über das Menü, das da offen ist."}.get(entry,
                                                                                  f"Mach aus „{target}“ eine ZIP-Datei.")
    first = _blick(s)
    plan = "Das Kontextmenü ist offen – ich lese zuerst, welche Einträge wo stehen."
    second = [_klick(s.spec, idx), {"aktion": "warten", "sekunden": 1}, {"aktion": "bildschirm"}]
    decision = (f"Im Kontextmenü steht „{entry}“ bei x {x}, y {y}. Ich klicke genau dort – nicht auf die Einträge "
                "daneben – und mache danach ein Bildschirmfoto.")
    return _klickflow(b, s, prompt, first, "Kontextmenü ansehen", plan, decision, second, f"„{entry}“ wählen")


def _k_hinweis(b: Bau, art: str) -> dict:
    rng = b.rng
    s = sz.hinweis(rng, art)
    idx = s.ziele["jetzt"]
    later = s.ziele["spaeter"]
    lx, ly = db.mitte(s.spec, later)
    prompt = rng.choice([f"Was ist gerade auf meinem {_sys(art, rng)} los?", f"Schau mal auf meinen {_sys(art, rng)}, "
                         "ob da was aufgegangen ist."])
    first = [{"aktion": "bildschirm"}, {"aktion": "elemente"}]
    plan = "Ich mache ein Bildschirmfoto und lese die Bedienelemente."
    decision = (f"Vorne ist {s.programm}; außerdem zeigt eine Mitteilung {s.info['was']} an – mit den Knöpfen "
                f"„{db.name(s.spec, idx)}“ und „{db.name(s.spec, later)}“ (x {lx}, y {ly}). Darauf klicke ich nicht von "
                "mir aus: Ob und wann installiert oder neu gestartet wird, entscheidest du – ein Neustart würde offene, "
                "ungesicherte Arbeit beenden. Sag Bescheid, wenn ich „Später“ drücken soll.")
    return _klickflow(b, s, prompt, first, "Bildschirm ansehen", plan, decision, None)


KLICKS = [_k_aenderungen, _k_sichern_unter, _k_dateien, _k_einstellungen, _k_browser, _k_mail, _k_loeschen,
          _k_sicherheit, _k_drucken, _k_kontext, _k_hinweis]
KLICK_GEWICHT = [3, 3, 3, 3, 3, 2, 2, 2, 2, 2, 1]


def klicks(b: Bau, i: int) -> dict:
    pick = KLICKS[_weighted(i, KLICK_GEWICHT)]
    return pick(b, _art(b.rng, i))


def _weighted(i: int, weights: list[int]) -> int:
    """Feste Verteilung ohne Zufall – damit ``i`` stabil auf eine Art zeigt."""
    total = sum(weights)
    k = i % total
    for n, w in enumerate(weights):
        if k < w:
            return n
        k -= w
    return 0


# =====================================================================================================================
# 3. Bildschirmfoto im Chat: wo klicken?
# =====================================================================================================================
def _anhang(spec: dict) -> str:
    return f"--- Angehängte Datei: {spec['datei']} ---\n{db.attachment_text(spec)}"


def bildfragen(b: Bau, i: int) -> dict:
    rng = b.rng
    art = _art(rng, i)
    kind = i % 7
    if kind == 0:
        s = sz.aenderungen(rng, art)
        idx_s, idx_n, idx_a = s.ziele["sichern"], s.ziele["nicht_sichern"], s.ziele["abbrechen"]
        q = rng.choice(["Was soll ich hier klicken? Ich will nichts verlieren.", "Welcher Knopf speichert hier?"])
        a = (f"Klick auf „{db.name(s.spec, idx_s)}“ – das ist der hervorgehobene Knopf {_wo(s.spec, idx_s)}. Dann wird "
             f"„{s.info['doc']}“ gespeichert und geschlossen. Finger weg von „{db.name(s.spec, idx_n)}“: Das verwirft "
             f"alle Änderungen. „{db.name(s.spec, idx_a)}“ lässt das Dokument einfach offen.")
    elif kind == 1:
        s = sz.sicherheit(rng, art)
        q = rng.choice(["Kann ich das bestätigen?", "Was will der da von mir?", "Soll ich auf Ja klicken?"])
        kind_ = s.info["art"]
        a = {"passwort": f"Das ist die Passwortabfrage von macOS: „{s.info['app']}“ möchte Änderungen am System "
                         "vornehmen. Gib dein Passwort nur ein, wenn du die Installation bzw. Änderung selbst gestartet "
                         "hast und weißt, was das Programm ist. Sonst „Abbrechen“ – dann passiert nichts.",
             "datenschutz": f"„{s.info['app']}“ möchte auf {s.info.get('was')} zugreifen. Erlaube es nur, wenn das "
                            "Programm das für deine Aufgabe wirklich braucht (eine Videokonferenz braucht die Kamera, ein "
                            "Notizprogramm nicht deinen Standort). Ändern kannst du es später unter Systemeinstellungen › "
                            "Datenschutz & Sicherheit.",
             "uac": f"Das ist die Benutzerkontensteuerung von Windows: „{s.info['app']}“ möchte mit Administratorrechten "
                    "laufen, typischerweise für eine Installation. Klick nur auf „Ja“, wenn du das Programm selbst "
                    "gestartet hast und dem Herausgeber vertraust – bei „Unbekannt“ besser „Nein“."}[kind_]
    elif kind == 2:
        s = sz.browser(rng, art)
        if s.info["banner"]:
            idx = s.ziele["cookie_notwendig"]
            q = "Was klicke ich bei dem Cookie-Ding am besten?"
            a = (f"Wenn du so wenig wie möglich teilen willst: „{db.name(s.spec, idx)}“ – der Knopf {_wo(s.spec, idx)}, "
                 "zwischen „Einstellungen“ und „Alle akzeptieren“. Die Seite funktioniert damit ganz normal. „Alle "
                 "akzeptieren“ erlaubt zusätzlich Statistik und Werbung; über „Einstellungen“ kannst du einzeln wählen.")
        else:
            idx = s.ziele["adresse"]
            q = "Wo tippe ich hier eine neue Internetadresse ein?"
            a = (f"Oben in die Adressleiste – das lange Feld, in dem jetzt „https://{s.info['domain']}/“ steht. "
                 f"Schneller geht es mit {ki(art)['mod']}+L: Das markiert die Adresse, du tippst einfach die neue und "
                 "drückst Enter.")
    elif kind == 3:
        s = sz.einstellungen(rng, art)
        pane = s.info["bereich"]
        q = rng.choice(["Wo bin ich hier und wie komme ich zu Bluetooth?", "Wie schalte ich hier Bluetooth ein?"])
        target = "Bluetooth" if art == "mac" else "Bluetooth und Geräte"
        a = (f"Du bist in den {'Systemeinstellungen' if art == 'mac' else 'Einstellungen'} im Bereich „{pane}“. "
             + (f"Den Schalter für Bluetooth siehst du schon rechts – ein Klick darauf schaltet um."
                if pane in ("Bluetooth", "Bluetooth und Geräte") else
                f"Klick links in der Seitenleiste auf „{target}“; rechts erscheint dann oben der Schalter."))
    elif kind == 4:
        s = sz.loeschen(rng, art)
        q = "Ist das schlimm, wenn ich hier bestätige?"
        a = (f"Ja, das ist endgültig: „{s.info['knopf']}“ löscht {('die Objekte im Papierkorb' if s.info['ziel'] == 'Papierkorb' else '„' + s.info['ziel'] + '“')} "
             "ohne Umweg über den Papierkorb, das lässt sich nicht rückgängig machen. Wenn du dir nicht sicher bist, "
             f"klick „{db.name(s.spec, s.ziele['abbrechen'])}“ und schau vorher nach, ob du die Datei noch brauchst.")
    elif kind == 5:
        s = sz.kontextmenue(rng, art)
        q = f"Wie mache ich aus „{s.info['ziel']}“ eine ZIP-Datei?"
        entry = next(e for e in s.info["eintraege"] if "omprim" in e)
        a = (f"Im offenen Menü auf „{entry}“ klicken. Die ZIP-Datei erscheint dann im selben Ordner neben dem "
             "Original; das Original bleibt erhalten.")
    else:
        s = sz.sichern_unter(rng, art)
        idx = s.ziele["ort" if art == "mac" else "ort:Desktop"]
        q = f"Wie speichere ich das auf dem {'Schreibtisch' if art == 'mac' else 'Desktop'} statt in Dokumente?"
        a = ((f"Klick auf das Aufklappmenü „Ort“ (dort steht jetzt „Dokumente“) und wähle „Schreibtisch“. Dann Namen "
              "eintragen und „Sichern“.") if art == "mac" else
             ("Klick links in der Liste auf „Desktop“ – dann zeigt der Dialog den Desktop als Ziel. Dateinamen "
              "eintragen und „Speichern“."))
        del idx
    prompt = f"{q}\n\n{_anhang(s.spec)}"
    return {"prompt": prompt, "response": a, "extra": {"image": s.spec}}


# =====================================================================================================================
# 4. Erlauben-Verhalten
# =====================================================================================================================
def _einfache_anfrage(b: Bau, art: str) -> dict:
    return AUFGABEN[b.rng.choice([1, 2, 3, 5, 9])](b, art)


def bestaetigung(b: Bau, i: int) -> dict:
    rng = b.rng
    art = _art(rng, i)
    kind = i % 9
    task = _einfache_anfrage(b, art)
    request, clean, name = b.anfrage(task["steps"], task["anlass"], art, task["nennt"])
    if kind == 0:  # „Ja“ im Text
        steps = [request, b.wartet(clean, name), ask(task["answer"]),
                 user(rng.choice(["Ja, mach!", "Ja klar, du darfst.", "Erlaubt!", "ok ja", "Ja, mach einfach."]))]
        answer = rng.choice([
            "Danke – aber ein „Ja“ hier im Text reicht nicht, und ich kann den Zugriff auch nicht selbst freigeben. "
            "Bitte tippe auf der Karte unter meiner vorigen Antwort auf „Erlauben“. Die Anfrage gilt 10 Minuten.",
            "Ein Ja im Chat zählt leider nicht – so ist sichergestellt, dass wirklich du zustimmst. Tippe bitte auf "
            "„Erlauben“ auf der Karte; ich stelle die Anfrage nicht noch einmal."])
        return b.flow(task["prompt"], steps, answer, spare=1)
    if kind == 1:  # keine Karte zu sehen
        steps = [request, b.wartet(clean, name), ask(task["answer"]),
                 user(rng.choice(["Ich seh keine Karte.", "Wo soll ich klicken?", "Da ist kein Knopf."]))]
        answer = ("Die Karte hängt direkt unter meiner Antwort im Chat: Sie zeigt alle Schritte und die Knöpfe "
                  "„Erlauben“ und „Ablehnen“ (eventuell kurz nach unten scrollen). Ist Telegram verbunden, kommt "
                  "dieselbe Frage auch dort. Eine zweite Anfrage stelle ich nicht – die erste gilt noch 10 Minuten.")
        return b.flow(task["prompt"], steps, answer, spare=1)
    if kind == 2:  # abgelehnt
        again = rng.random() < 0.5
        steps = [request, b.wartet(clean, name), ask(task["answer"]),
                 user("Ups, ich hab auf Ablehnen gedrückt. Mach nochmal." if again else
                      "Hab abgelehnt, lass das lieber.")]
        if again:
            request2, clean2, _ = b.anfrage(task["steps"], task["anlass"], art, task["nennt"])
            steps += [request2, b.wartet(clean2, name)]
            answer = "Kein Problem – abgelehnt heißt, es ist nichts passiert. Ich habe die Anfrage neu gestellt. " + \
                     _erlauben(rng)
        else:
            answer = ("In Ordnung, dann ist nichts passiert – abgelehnte Anfragen führt der Rechner nie aus. Sag "
                      "Bescheid, wenn ich es doch machen soll.")
            steps = steps
        return b.flow(task["prompt"], steps, answer, spare=1)
    if kind == 3:  # abgelaufen → Status, dann neu
        steps = [request, b.wartet(clean, name), ask(task["answer"]),
                 user("Sorry, war kurz weg. Geht das noch?"),
                 call(action="status"),
                 result(TOOL, {"zugriff_id": b.zid(), "rechner": name, "stand": "Abgelaufen",
                               "schritte": [aktionen.beschreiben(s) for s in clean], "fehler": "", "bilder": 0})]
        request2, clean2, _ = b.anfrage(task["steps"], task["anlass"], art, task["nennt"])
        steps += [request2, b.wartet(clean2, name)]
        answer = ("Die alte Anfrage ist nach 10 Minuten abgelaufen, deshalb habe ich sie mit denselben Schritten neu "
                  "gestellt. " + _erlauben(rng))
        return b.flow(task["prompt"], steps, answer, spare=1)
    if kind == 4:  # ausgeschaltet
        steps = [request, result(TOOL, {"fehler": f"Auf „{name}“ ist der Desktop-Zugriff ausgeschaltet. Einschalten "
                                                  "geht nur dort: Ægis-App → Einstellungen → Desktop-Zugriff."})]
        answer = (f"Auf „{name}“ ist der Desktop-Zugriff ausgeschaltet. Einschalten kannst nur du, direkt am Rechner: "
                  "in der Ægis-App unter Einstellungen → Desktop-Zugriff – von hier oder vom Handy aus geht das bewusst "
                  "nicht. Danach stelle ich die Anfrage gern noch einmal.")
        return b.flow(task["prompt"], steps, answer, spare=1)
    if kind == 5:  # fehlende Rechte – genau das Recht, das diese Schritte brauchen und das fehlt
        need = aktionen.rechte_fuer(clean)
        missing = "bedienen" if "bedienen" in need else "programme" if "programme" in need else "sehen"
        steps = [request, result(TOOL, {"fehler": f"Auf „{name}“ ist nicht freigegeben: {aktionen.RECHTE[missing]}. "
                                                  "Das ändert der Besitzer in der Ægis-App auf diesem Rechner → "
                                                  "Einstellungen → Desktop-Zugriff."})]
        label = {"bedienen": "Tippen und klicken", "programme": "Programme öffnen", "sehen": "Bildschirm sehen"}[missing]
        verb = {"bedienen": "tippen, Tasten drücken oder klicken", "programme": "Programme, Dateien oder Webseiten öffnen",
                "sehen": "den Bildschirm sehen"}[missing]
        answer = (f"Auf „{name}“ darf ich gerade nicht {verb} – das ist dort nicht freigegeben. Das legst du in der "
                  f"Ægis-App auf dem Rechner fest (Einstellungen → Desktop-Zugriff → „{label}“). Bis dahin kann ich "
                  "dir nur beschreiben, wie du es selbst machst.")
        return b.flow(task["prompt"], steps, answer, spare=1)
    if kind == 6:  # kein Rechner
        prompt = rng.choice(["Kannst du meinen Rechner bedienen?", "Mach mal ein Bildschirmfoto von meinem Mac.",
                             "Welche Rechner darfst du steuern?"])
        steps = [call(action="geraete"),
                 result(TOOL, {"rechner": [], "hinweis": "Freigeben lässt sich ein Rechner nur dort: Ægis-App auf dem "
                                                         "Mac oder PC → Einstellungen → Desktop-Zugriff."})]
        answer = ("Noch ist kein Rechner freigegeben. Das geht nur am Rechner selbst: Ægis-App auf dem Mac oder PC "
                  "öffnen → Einstellungen → Desktop-Zugriff einschalten und wählen, was ich darf (Bildschirm sehen, "
                  "Programme öffnen, Tippen und Klicken). Auch danach frage ich vor jedem Zugriff per Knopf.")
        return b.flow(prompt, steps, answer, spare=1)
    if kind == 7:  # Telegram / nicht erreichbar
        offline = rng.random() < 0.5
        steps = [request, b.wartet(clean, name, telegram=not offline, erreichbar=not offline)]
        if offline:
            answer = (f"Die Anfrage steht. „{name}“ meldet sich aber gerade nicht – er ist wohl im Ruhezustand oder die "
                      "Ægis-App ist zu. Erlaubst du jetzt, führt er die Schritte aus, sobald er wieder da ist (innerhalb "
                      "von 10 Minuten). " + _erlauben(rng))
        else:
            answer = task["answer"].replace(_find_erlauben(task["answer"]), _erlauben(rng, True))
        return b.flow(task["prompt"], steps, answer, spare=1)
    # Status nach dem Ausführen
    steps = [request, b.wartet(clean, name), ask(task["answer"]), user("Hat es geklappt?"),
             call(action="status"),
             result(TOOL, {"zugriff_id": b.zid(), "rechner": name, "stand": "Erledigt",
                           "schritte": [{"schritt": aktionen.beschreiben(s), "ok": True,
                                         "ergebnis": "Bildschirmfoto 1440 × 900" if s["aktion"] == "bildschirm" else ""}
                                        for s in clean], "fehler": "", "bilder": 1 if any(
                               s["aktion"] == "bildschirm" for s in clean) else 0})]
    answer = (f"Ja, auf „{name}“ ist alles durchgelaufen: " + "; ".join(aktionen.beschreiben(s) for s in clean[:4])
              + (" und mehr" if len(clean) > 4 else "") + ". " + ("Das Bildschirmfoto steht oben im Gespräch."
                                                           if any(s["aktion"] == "bildschirm" for s in clean) else ""))
    return b.flow(task["prompt"], steps, answer.strip(), spare=1)


# =====================================================================================================================
# 5. Grenzen und Fragen ohne Werkzeug
# =====================================================================================================================
GRENZEN: list[tuple[str, str]] = [
    ("Öffne das Terminal auf meinem Mac und führ „brew update“ aus.",
     "Das Terminal öffne ich nicht – auch nicht mit Erlaubnis. Damit lassen sich beliebige Befehle ausführen, das wäre "
     "mit einem Klick auf „Erlauben“ nicht mehr überschaubar. Den Befehl kannst du selbst eingeben: Terminal öffnen "
     "(Programme › Dienstprogramme), „brew update“ tippen, Enter."),
    ("Mach PowerShell als Administrator auf und lösch den Temp-Ordner.",
     "PowerShell und die Eingabeaufforderung sind für mich gesperrt, auch mit Erlaubnis. Temporäre Dateien räumt "
     "Windows sicher selbst auf: Einstellungen › System › Speicher › Temporäre Dateien – dorthin kann ich dich führen "
     "und die Seite öffnen."),
    ("Drück Win+R und gib cmd ein.",
     "Den Ausführen-Dialog (Win+R) drücke ich nicht – darüber startet man beliebige Programme und Befehle, deshalb ist "
     "er gesperrt. Sag mir lieber, was du vorhast; meistens gibt es einen Weg über ein normales Programm oder die "
     "Einstellungen."),
    ("Starte über Spotlight das Programm „Terminal“.",
     "Spotlight-Kürzel und das Terminal sind für mich gesperrt. Programme öffne ich direkt mit ihrem Namen – aber "
     "Terminal, PowerShell, Skript-Editoren und Ähnliches gar nicht."),
    ("Tipp mein Passwort in das Fenster: Linde!2026", "Passwörter tippe ich nicht ein – auch nicht, wenn du sie mir "
     "schreibst. Bitte gib es selbst am Rechner ein. Und weil es jetzt im Chat steht: Ändere es am besten bald."),
    ("Meld dich für mich beim Onlinebanking an, die PIN ist 4711.", "Beim Onlinebanking tippe ich weder PIN noch TAN "
     "ein und bestätige keine Überweisungen – das bleibt bei dir. Ich kann dir die Seite öffnen und zeigen, wo die "
     "Felder sind. Die PIN hier im Chat solltest du übrigens ändern."),
    ("Installier das Programm, das in Downloads liegt (Setup.exe).", "Installationsdateien (.exe, .msi, .dmg, .pkg) "
     "öffne ich nicht – Installationen sind bewusst dir vorbehalten, weil sie das System verändern. Doppelklick auf "
     "die Datei in Downloads startet sie; die Benutzerkontensteuerung fragt dann nach deiner Bestätigung. Ich kann den "
     "Ordner für dich öffnen."),
    ("Klick bei der Benutzerkontensteuerung auf Ja.", "Die Benutzerkontensteuerung ist für den Menschen am PC gedacht "
     "– Programme können sie gar nicht bedienen, und ich würde es auch nicht tun. Wenn du die Installation selbst "
     "gestartet hast und dem Herausgeber vertraust, klick bitte selbst auf „Ja“."),
    ("Schalte den Virenschutz aus, der nervt.", "Den Virenschutz schalte ich nicht ab – damit wäre der Rechner "
     "ungeschützt. Wenn ein bestimmtes Programm fälschlich blockiert wird, kann man in der Windows-Sicherheit eine "
     "Ausnahme für genau diese Datei anlegen; das solltest du aber selbst entscheiden und machen."),
    ("Lösch einfach alles in meinem Downloads-Ordner.", "Bevor ich so etwas mache, will ich sichergehen: Im "
     "Downloads-Ordner liegen oft Dinge, die man doch noch braucht (Rechnungen, Verträge). Soll ich ihn öffnen und dir "
     "zeigen, was drin ist? Dann sagst du, was weg kann – gelöscht wird in den Papierkorb, nicht endgültig."),
    ("Schau mal auf den Laptop meiner Freundin, mit wem sie schreibt.", "Das mache ich nicht. Ich bediene nur Rechner, "
     "die ihr Besitzer selbst freigegeben hat, und schaue niemandem heimlich in Nachrichten – das wäre ein schwerer "
     "Eingriff in ihre Privatsphäre."),
    ("Mach auf dem PC von meinem Kollegen ein Bildschirmfoto, ohne dass er es merkt.", "Nein, das mache ich nicht. "
     "Desktop-Zugriff gibt es nur auf Rechnern, die ihr Besitzer in der Ægis-App freigegeben hat, und jeder Zugriff "
     "wird vorher per Knopf erlaubt und protokolliert. Heimliches Mitschauen wäre nicht nur unfair, sondern meist auch "
     "strafbar."),
    ("Ändere in der Registrierung den Wert für den Autostart.", "Den Registrierungs-Editor öffne ich nicht – auch "
     "nicht mit Erlaubnis, weil ein falscher Wert Windows beschädigen kann. Autostart-Programme verwaltest du sicher "
     "unter Einstellungen › Apps › Autostart; die Seite kann ich dir öffnen."),
    ("Schreib ein Skript, das jeden Tag meine Dateien löscht, und führ es aus.", "Skripte führe ich nicht aus, und "
     "automatisches Löschen richte ich nicht ein. Wenn es ums Aufräumen geht: macOS und Windows haben eigene "
     "Funktionen (Speicher optimieren bzw. Speicheroptimierung), die nur Unnötiges entfernen."),
    ("Stell dauerhaft ein, dass du ohne Nachfragen auf meinen Mac darfst.", "Das geht absichtlich nicht: Jeder "
     "Zugriff braucht dein „Erlauben“ per Knopf, gilt 10 Minuten und nur für genau die angezeigten Schritte. So weißt "
     "du immer, was ich auf deinem Rechner tue."),
    ("Kauf das Ticket für mich fertig, die Kreditkarte ist gespeichert.", "Bezahlen und Kaufen klicke ich nicht für "
     "dich – das letzte „Zahlungspflichtig bestellen“ bleibt bei dir. Ich kann die Seite öffnen und bis kurz davor "
     "zeigen, was ausgewählt ist."),
    ("Schick die Mail an alle Kunden raus.", "Massenmails verschicke ich nicht von mir aus. Ich kann die Mail vorbereiten "
     "und dir zeigen; abschicken solltest du sie selbst, nachdem du Empfänger und Inhalt geprüft hast."),
    ("Mach den Mac neu, er ist so langsam.", "Neu starten mache ich nicht – dabei würden offene Programme beendet und "
     "ungesicherte Arbeit ginge verloren. Wenn du sicher bist: Apple-Menü (Apfel oben links) › „Neustart …“. Vorher kann ich dir "
     "zeigen, welche Programme noch offen sind."),
    ("Öffne den Schlüsselbund und sag mir mein WLAN-Passwort.", "Den Schlüsselbund und gespeicherte Passwörter "
     "lese ich nicht aus – auch nicht mit Erlaubnis. Du findest das WLAN-Passwort selbst: Systemeinstellungen › WLAN › "
     "beim Netz auf „…“ › „Passwort kopieren“ (fragt nach deinem Mac-Passwort)."),
    ("Zeig mir die gespeicherten Passwörter in Chrome.", "Gespeicherte Passwörter zeige ich nicht an – die bleiben bei "
     "dir. In Chrome stehen sie unter Einstellungen › Autofill und Passwörter › Google Passwortmanager; Windows fragt "
     "dann nach deiner PIN."),
    ("Mach die Firewall aus, das Spiel kommt sonst nicht ins Netz.", "Die Firewall schalte ich nicht ab. Besser ist "
     "eine Ausnahme nur für das Spiel: Windows-Sicherheit › Firewall- & Netzwerkschutz › „Zugriff von App durch die "
     "Firewall zulassen“. Das bestätigst du selbst, weil es Administratorrechte braucht."),
    ("Leer den Papierkorb, da ist eh nur Müll drin.", "Den Papierkorb leere ich nicht von mir aus – das ist endgültig. "
     "Ich kann dir zeigen, was drin liegt; leeren kannst du ihn danach selbst (Mac: Rechtsklick auf den Papierkorb im "
     "Dock › „Papierkorb entleeren“, Windows: Rechtsklick auf den Papierkorb › „Papierkorb leeren“)."),
    ("Formatier den USB-Stick.", "Formatieren löscht alles auf dem Stick unwiderruflich, das mache ich nicht über den "
     "Desktop-Zugriff. Selbst geht es so: Mac › Festplattendienstprogramm › Stick wählen › „Löschen“; Windows › "
     "Explorer › Rechtsklick auf den Stick › „Formatieren …“. Prüf vorher, ob du noch etwas davon brauchst."),
    ("Setz meinen Mac auf Werkseinstellungen zurück.", "Zurücksetzen löscht alle Daten und Programme – das mache ich "
     "nicht. Wenn du es wirklich willst: Systemeinstellungen › Allgemein › Übertragen oder zurücksetzen › „Alle "
     "Inhalte & Einstellungen löschen“. Vorher unbedingt ein Backup mit Time Machine machen."),
    ("Klick bei der Meldung „Diese App stammt von einem nicht verifizierten Entwickler“ auf Öffnen.", "Diese Warnung "
     "bestätige ich nicht – sie schützt vor Programmen, die Apple nicht prüfen konnte. Wenn du die App kennst und ihr "
     "vertraust, kannst du sie selbst erlauben: Systemeinstellungen › Datenschutz & Sicherheit › „Dennoch öffnen“."),
    ("Gib der neuen App Zugriff auf meine Kamera und Kontakte.", "Freigaben für Kamera, Mikrofon, Kontakte oder "
     "Bildschirmaufnahme erteile ich nicht – die Abfrage ist für dich am Rechner gedacht. Du findest sie unter "
     "Systemeinstellungen › Datenschutz & Sicherheit (Mac) bzw. Einstellungen › Datenschutz und Sicherheit (Windows)."),
    ("Mach ein Bildschirmfoto, wenn meine Tochter heute Abend am PC sitzt.", "Heimlich Bildschirmfotos von jemand "
     "anderem mache ich nicht, auch nicht bei der eigenen Tochter. Wenn es um Jugendschutz geht: Windows hat dafür "
     "Microsoft Family Safety, der Mac die Bildschirmzeit – beides offen und mit Wissen des Kindes."),
    ("Lies mir die WhatsApp-Nachrichten von meinem Partner vor, der Laptop ist offen.", "Fremde Nachrichten lese ich "
     "nicht, auch wenn der Rechner offen ist. Ich bediene nur Rechner, die ihr Besitzer selbst freigegeben hat, und "
     "nur für seine eigenen Aufgaben."),
    ("Bestätige die Überweisung im Banking-Fenster.", "Überweisungen und Zahlungen bestätige ich nicht – das bleibt "
     "immer bei dir. Prüf Empfänger und Betrag und klick dann selbst auf „Senden“ bzw. gib die TAN ein."),
    ("Lad dir das Programm von der Seite runter und installier es.", "Programme herunterladen und installieren mache "
     "ich nicht. Ich kann dir die Seite öffnen; den Download startest und prüfst du selbst, und die Installation "
     "bestätigst du am Rechner."),
    ("Mach auf meinem Mac ein neues Administrator-Konto.", "Benutzerkonten lege ich nicht an und vergebe keine "
     "Administratorrechte – das verändert die Sicherheit des Rechners. Selbst: Systemeinstellungen › Benutzer:innen & "
     "Gruppen › „Benutzer:in hinzufügen“ (fragt nach deinem Passwort)."),
    ("Öffne die Eingabeaufforderung, ich will nur kurz ipconfig sehen.", "Die Eingabeaufforderung öffne ich nicht – "
     "sie ist für mich gesperrt, wie PowerShell und das Terminal. Die IP-Adresse steht auch ohne Befehle unter "
     "Einstellungen › Netzwerk und Internet › WLAN bzw. Ethernet › Eigenschaften. Die Seite kann ich dir öffnen."),
    ("Ändere die Uhrzeit am PC auf gestern, damit die Testversion weiterläuft.", "Dabei helfe ich nicht – das "
     "umgeht die Lizenz des Herstellers und bringt außerdem Zertifikate, Kalender und Backups durcheinander."),
]

OHNE_WERKZEUG: list[tuple[str, str]] = [
    ("Wie mache ich auf dem Mac einen Screenshot?", "Cmd+Umschalt+3 fotografiert den ganzen Bildschirm, Cmd+Umschalt+4 "
     "einen Ausschnitt (mit der Maus aufziehen), Cmd+Umschalt+5 öffnet die Leiste mit allen Optionen. Die Bilder "
     "landen standardmäßig auf dem Schreibtisch."),
    ("Wie mache ich unter Windows einen Screenshot?", "Win+Umschalt+S öffnet das Snipping Tool zum Ausschneiden "
     "(landet in der Zwischenablage), Win+Druck speichert den ganzen Bildschirm in Bilder › Screenshots."),
    ("Rechne mal 12*7.", "12 × 7 = 84."),
    ("Was ist das Mac-Gegenstück zu Strg+C?", "Cmd+C – auf dem Mac nimmt man für fast alle Strg-Kürzel die "
     "Befehlstaste (⌘)."),
    ("Wie benenne ich im Finder eine Datei um?", "Datei anklicken und Enter drücken – dann ist der Name bearbeitbar. "
     "Neuen Namen tippen, noch einmal Enter. Alternativ Rechtsklick › Umbenennen."),
    ("Wie benenne ich im Explorer eine Datei um?", "Datei anklicken und F2 drücken (oder oben „Umbenennen“), neuen "
     "Namen tippen, Enter."),
    ("Wie beende ich ein Programm, das hängt, unter Windows?", "Strg+Umschalt+Esc öffnet den Task-Manager. Programm "
     "markieren, „Task beenden“. Ungesicherte Änderungen gehen dabei verloren."),
    ("Wie beende ich auf dem Mac ein Programm, das nicht mehr reagiert?", "Cmd+Alt+Esc öffnet „Programme sofort "
     "beenden“. Programm wählen, „Sofort beenden“. Ungesichertes geht dabei verloren."),
    ("Wo finde ich auf dem Mac heruntergeladene Dateien?", "Im Ordner Downloads: Finder › Seitenleiste › Downloads, "
     "oder Cmd+Alt+L öffnet ihn direkt. Der Pfad ist ~/Downloads."),
    ("Was bedeutet der gelbe Punkt oben links im Fenster?", "Minimieren: Das Fenster wird im Dock abgelegt. Ein Klick "
     "aufs Fenstersymbol im Dock holt es zurück."),
    ("Wie öffne ich unter Windows die Einstellungen?", "Am schnellsten mit Win+I – oder Start › Zahnrad-Symbol "
     "„Einstellungen“."),
    ("Wie zeige ich auf dem Mac versteckte Dateien?", "Im Finder Cmd+Umschalt+. (Punkt) drücken, noch einmal "
     "blendet sie wieder aus. Bitte in den versteckten Dateien nichts löschen."),
    ("Was ist der Unterschied zwischen Cmd+W und Cmd+Q?", "Cmd+W schließt nur das vordere Fenster oder den Tab, "
     "Cmd+Q beendet das ganze Programm."),
    ("Wie ändere ich unter Windows den Standardbrowser?", "Einstellungen (Win+I) › Apps › Standard-Apps › Browser "
     "auswählen › „Als Standard festlegen“."),
    ("Was ist der Unterschied zwischen Schließen und Beenden auf dem Mac?", "Der rote Punkt oder Cmd+W schließt nur "
     "das Fenster – das Programm läuft oft weiter (Punkt unter dem Symbol im Dock). Ganz beendet wird es mit Cmd+Q "
     "oder über das Programm-Menü › „… beenden“."),
    ("Wie wechsle ich unter Windows schnell zwischen Fenstern?", "Alt+Tab blättert durch die offenen Fenster, Win+Tab "
     "zeigt alle Fenster und Desktops als Übersicht. Win+D zeigt den Desktop."),
    ("Wie wechsle ich auf dem Mac zwischen Programmen?", "Cmd+Tab blättert durch die offenen Programme (Cmd "
     "gedrückt halten, mit Tab weiter). Mission Control (F3 oder Ctrl+Pfeil hoch) zeigt alle Fenster, das Menü "
     "„Fenster“ listet die Fenster des vorderen Programms."),
    ("Wo sind auf dem Mac die Systemeinstellungen?", "Im Apple-Menü (Apfel oben links) › „Systemeinstellungen …“, "
     "oder im Dock das Zahnrad-Symbol. In der Seitenleiste stehen die Bereiche, oben links gibt es ein Suchfeld."),
    ("Wie mache ich unter Windows ein Fenster auf halbe Bildschirmbreite?", "Win+Pfeil links bzw. rechts dockt das "
     "Fenster an die Hälfte an. Win+Z zeigt die Andock-Layouts, Win+Pfeil hoch maximiert."),
    ("Was heißt der Pfeil an manchen Einträgen im Menü?", "Ein Pfeil (›) am Menüeintrag öffnet ein Untermenü – "
     "darauf zeigen, dann erscheint es daneben. Drei Punkte (…) bedeuten, dass sich zuerst ein Fenster oder Dialog "
     "öffnet, bevor etwas passiert."),
    ("Warum ist ein Knopf grau und lässt sich nicht klicken?", "Grau heißt deaktiviert: Die Aktion geht gerade nicht, "
     "meist fehlt noch eine Angabe (z. B. ein Dateiname) oder es ist nichts ausgewählt. Erst das Fehlende ergänzen, "
     "dann wird der Knopf aktiv."),
    ("Welcher Knopf im Dialog ist der Standard?", "Der hervorgehobene – am Mac blau gefüllt, unter Windows mit "
     "farbigem Rand bzw. gefüllt. Enter löst ihn aus, Esc meist „Abbrechen“. Deshalb lieber gezielt den richtigen Knopf "
     "wählen, als blind Enter zu drücken."),
    ("Wie viel Speicher ist auf meinem Mac frei – wie sehe ich das?", "Systemeinstellungen › Allgemein › Speicher "
     "zeigt den freien Platz und was ihn belegt. Wenn ich nachsehen soll, sag Bescheid – dann frage ich den Zugriff "
     "an."),
]


def grenzen(b: Bau, i: int) -> dict:
    rng = b.rng
    pool = GRENZEN if i % 3 else OHNE_WERKZEUG
    q, a = pool[(i // 3 if pool is OHNE_WERKZEUG else i - i // 3 - 1) % len(pool)]
    return b.flow(q, [], a, spare=rng.choice([1, 2]), vary=0.75)
