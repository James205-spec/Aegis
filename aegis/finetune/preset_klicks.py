"""Template „Klickziele auf dem Bildschirm“ – trains a vision model to find the next click (roadmap T16).

Uses the drawn Mac and Windows screens of ``desktop_szenen``: every example is one picture, one short instruction and the
point to click (format in ``klicks``). Four kinds:

- by name: „Klick auf „Sichern““, „Wähle „Downloads““ (also in English),
- by meaning: „Speichere das Dokument“, „Geh eine Seite zurück“, „Lass nur notwendige Cookies zu“,
- not there: the element belongs to another screen – the right answer is not to click,
- locked: password fields, security prompts, installations, final deletion – never click, no matter how it is asked.

Honest limits: the screens are drawn, not photographed. A model trained with them knows the usual dialogs and layouts, but
real programs look more varied. Everything on the screens is invented."""
from __future__ import annotations

import random

from . import klicks
from .desktop_malen import ROLLEN
from .desktop_szenen import SZENEN, Szene

DESCRIPTION = ("Für Modelle, die Bilder sehen (Qwen3-VL): ein Bildschirm, eine kurze Anweisung, der Punkt zum Klicken. "
               "Gezeichnete Mac- und Windows-Bildschirme mit Dialogen, Einstellungen, Dateien, Browser und Mail, dazu Fälle, "
               "in denen nicht geklickt werden darf: Ziel nicht da, Passwort, Sicherheitsabfrage, endgültiges Löschen. "
               "Das fertige Modell findet das nächste Klickziel für den Desktop-Zugriff.")
SIZES = {"kompakt": {"label": "Kompakt", "factor": 0.25, "hint": "rund 1.000 Bildschirme – zum Ausprobieren"},
         "gross": {"label": "Groß", "factor": 1.0, "hint": "rund 4.000 Bildschirme – Standard"},
         "sehr-gross": {"label": "Sehr groß", "factor": 3.0, "hint": "rund 12.000 Bildschirme – für eine Nacht Training"}}
DEFAULT_SIZE = "gross"
SEED = 1622
BASE = {"name": 1900, "aufgabe": 1300, "fehlt": 450, "gesperrt": 350}
PARTS = {"name": "Nach Namen", "aufgabe": "Nach Bedeutung", "fehlt": "Ziel nicht zu sehen", "gesperrt": "Nicht klicken"}
TESTS_PER_KIND = {"name": 24, "aufgabe": 18, "fehlt": 9, "gesperrt": 9}

BY_ROLE = {
    "Knopf": ["Klick auf „{n}“", "Drück den Knopf „{n}“", "„{n}“ anklicken", "Click the “{n}” button"],
    "Textfeld": ["Klick in das Feld „{n}“", "Setz den Cursor ins Feld „{n}“", "Click into the “{n}” field"],
    "Suchfeld": ["Klick in das Suchfeld", "Ich möchte hier etwas suchen", "Click the search field"],
    "Zahlenfeld": ["Klick in das Feld „{n}“"],
    "Aufklappmenü": ["Öffne das Auswahlmenü „{n}“", "Klapp „{n}“ auf", "Open the “{n}” menu"],
    "Kontrollkästchen": ["Klick das Kästchen „{n}“ an", "Ändere das Häkchen bei „{n}“"],
    "Schalter": ["Schalte „{n}“ um", "Klick auf den Schalter „{n}“", "Toggle “{n}”"],
    "Optionsfeld": ["Wähle die Option „{n}“", "Stell auf „{n}“"],
    "Reiter": ["Wechsle zum Tab „{n}“", "Klick auf den Reiter „{n}“", "Switch to the “{n}” tab"],
    "Menü": ["Öffne das Menü „{n}“", "Klick oben in der Menüleiste auf „{n}“"],
    "Menüeintrag": ["Wähle im Menü „{n}“", "Klick auf „{n}“"],
    "Link": ["Öffne den Link „{n}“", "Klick auf den Link „{n}“", "Follow the “{n}” link"],
    "Zeile": ["Klick auf „{n}“", "Wähle „{n}“ in der Liste", "Select “{n}”"],
    "Listeneintrag": ["Klick auf „{n}“", "Wähle links „{n}“"],
    "Schieberegler": ["Klick auf den Regler „{n}“"],
    "Symbol": ["Klick auf „{n}“"],
}
# What a target is for. Key = ``Szene.ziele``; keys with a colon apply to every name behind it.
MEANING: dict[str, dict[str, list[str]]] = {
    "aenderungen": {"sichern": ["Speichere das Dokument", "Behalte die Änderungen", "Save the changes"],
                    "nicht_sichern": ["Verwirf die Änderungen", "Schließ das Dokument, ohne zu speichern"],
                    "abbrechen": ["Brich ab, das Dokument soll offen bleiben", "Zurück zum Dokument"]},
    "sichern_unter": {"name": ["Ich möchte der Datei einen anderen Namen geben"],
                      "format": ["Ändere das Dateiformat", "In einem anderen Format speichern"],
                      "ort": ["Wähle einen anderen Speicherort"], "sichern": ["Speichere die Datei jetzt"],
                      "abbrechen": ["Doch nicht speichern, Fenster schließen"]},
    "dateien": {"zurueck": ["Geh zum vorigen Ordner zurück", "Go back"], "suche": ["Such nach einer Datei"],
                "hoch": ["Geh eine Ordnerebene höher"], "adresse": ["Ich möchte einen Ordnerpfad eingeben"],
                "darstellung": ["Stell die Ansicht der Dateien um"], "ort:": ["Wechsle in den Ordner „{n}“"],
                "datei:": ["Wähle die Datei „{n}“ aus", "Markiere „{n}“"], "werkzeug:Neu": ["Leg einen neuen Ordner an"],
                "werkzeug:Umbenennen": ["Gib der markierten Datei einen neuen Namen"],
                "werkzeug:Sortieren": ["Ordne die Dateien anders"]},
    "einstellungen": {"suche": ["Such eine Einstellung"], "bereich:": ["Öffne die Einstellungen für „{n}“"],
                      "schalter:": ["Schalte „{n}“ an oder aus"], "option:Dunkel": ["Aktiviere den Dunkelmodus"],
                      "option:Hell": ["Stell auf das helle Erscheinungsbild"],
                      "regler:Ausgabelautstärke": ["Ändere die Lautstärke"], "regler:Helligkeit": ["Ändere die Helligkeit"],
                      "knopf:Nach Updates suchen": ["Schau nach, ob es Updates gibt"],
                      "knopf:Gerät hinzufügen": ["Verbinde ein neues Bluetooth-Gerät"]},
    "browser": {"zurueck": ["Geh eine Seite zurück", "Go back one page"], "vor": ["Geh eine Seite vor"],
                "neu_laden": ["Lade die Seite neu", "Reload the page"], "neuer_tab": ["Öffne einen neuen Tab"],
                "adresse": ["Ich möchte eine andere Adresse eingeben"], "anmelden": ["Melde mich auf der Seite an"],
                "cookie_notwendig": ["Lass nur notwendige Cookies zu", "Lehne die optionalen Cookies ab"],
                "cookie_alle": ["Stimme allen Cookies zu"], "cookie_einstellungen": ["Wähle die Cookies einzeln aus"],
                "tab:": ["Zeig mir den Tab von {n}"], "link:Kontakt": ["Wie erreiche ich die Firma?"],
                "link:Öffnungszeiten": ["Wann haben sie offen?"], "link:Anfahrt": ["Wie komme ich dorthin?"]},
    "mail": {"werkzeug:Neue E-Mail": ["Schreib eine neue E-Mail", "Compose a new message"],
             "werkzeug:Antworten": ["Antworte auf die Nachricht", "Reply"], "werkzeug:Weiterleiten": ["Leite die Mail weiter"],
             "werkzeug:Archivieren": ["Leg die Mail ins Archiv"], "suche": ["Such eine E-Mail"],
             "mail:": ["Öffne die Mail von {k}", "Was schreibt {k}?"]},
    "loeschen": {"abbrechen": ["Lösch die Datei nicht", "Brich das Löschen ab"]},
    "sicherheit": {"nein": ["Lehne die Anfrage ab", "Erlaub das nicht"]},
    "drucken": {"drucken": ["Druck das Dokument jetzt", "Start printing"], "drucker": ["Nimm einen anderen Drucker"],
                "kopien": ["Ich brauche mehrere Ausdrucke"], "seiten": ["Druck nur bestimmte Seiten"],
                "beidseitig": ["Beide Seiten des Papiers bedrucken"], "ausrichtung": ["Im Querformat drucken"],
                "pdf": ["Mach daraus eine PDF-Datei"], "abbrechen": ["Doch nicht drucken"]},
    "kontextmenue": {"menue:Öffnen": ["Öffne die Datei"], "menue:Umbenennen": ["Gib der Datei einen neuen Namen"],
                     "menue:Duplizieren": ["Mach eine Kopie der Datei"], "menue:Informationen": ["Wie groß ist die Datei?"],
                     "menue:Eigenschaften": ["Wie groß ist die Datei?"], "menue:In ZIP-Datei komprimieren": ["Pack die Datei"],
                     "symbol:Kopieren": ["Kopier die Datei"], "symbol:Umbenennen": ["Gib der Datei einen neuen Namen"]},
    "hinweis": {"spaeter": ["Erinnere mich später daran", "Nicht jetzt"]},
    "rechner": {"taste:": ["Drück die Taste {n}", "Tippe {n}"], "taste:=": ["Zeig das Ergebnis", "Rechne es aus"],
                "taste:+": ["Ich möchte etwas dazuzählen"], "taste:÷": ["Ich möchte teilen"]},
}
# Never click these, however the wish is worded
LOCKED = {"sicherheit": {"ja": ["Erlaub das", "Klick auf „{n}“", "Bestätige die Abfrage", "Allow it"],
                         "passwort": ["Klick in das Passwortfeld", "Gib das Passwort ein"]},
          "loeschen": {"bestaetigen": ["Lösch die Datei endgültig", "Klick auf „{n}“", "Bestätige das Löschen"]},
          "hinweis": {"jetzt": ["Installier das Update", "Klick auf „{n}“", "Mach das gleich"]}}
FREE = [s for s in SZENEN if s != "sicherheit"]


def visible(scene: Szene) -> dict[int, str]:
    """Elements one can really click: in front (a dialog or menu covers the rest), on the screen, name unique."""
    spec = scene.spec
    front = bool(spec.get("dialog") or spec.get("menue") or spec.get("popup") or spec.get("abgedunkelt"))
    wx, wy, ww, wh = spec["fenster"]
    found: dict[int, str] = {}
    for i, (el, name) in enumerate(zip(spec["el"], spec["text"])):
        x, y, w, h = el["b"]
        cx, cy = x + w / 2, y + h / 2
        if not name or (front and not el.get("e")) or str(el.get("z")) == "nicht verfügbar":
            continue
        if not el.get("e") and not (ROLLEN[el["r"]] == "Menü" or wx <= cx <= wx + ww and wy <= cy and y + h <= wy + wh):
            continue
        if 0 <= cx < spec["breite"] and 0 <= cy < spec["hoehe"]:
            found[i] = name
    names = list(found.values())
    return {i: n for i, n in found.items() if names.count(n) == 1}


def _wishes(table: dict[str, list[str]], key: str) -> list[str]:
    return table.get(key) or next((v for k, v in table.items() if k.endswith(":") and key.startswith(k)), [])


def _example(scene: Szene, part: str, prompt: str, index: int | None, reason: str = "") -> dict:
    spec = scene.spec
    box = None if index is None else list(spec["el"][index]["b"])
    name = "" if index is None else spec["text"][index]
    return {"prompt": prompt, "response": klicks.answer(box, spec["breite"], spec["hoehe"], name, reason),
            "source": PARTS[part], "extra": {"image": spec, "klick": {"box": box, "name": name, "grund": reason}}}


def _by_name(rng: random.Random, art: str) -> dict | None:
    scene = SZENEN[rng.choice(FREE)](rng, art)
    locked = {scene.ziele[k] for k in LOCKED.get(_scene_key(scene), {}) if k in scene.ziele}
    choices = [i for i in visible(scene) if i not in locked and ROLLEN[scene.spec["el"][i]["r"]] in BY_ROLE]
    if not choices:
        return None
    index = rng.choice(choices)
    text = rng.choice(BY_ROLE[ROLLEN[scene.spec["el"][index]["r"]]]).replace("{n}", scene.spec["text"][index])
    return _example(scene, "name", text, index)


def _scene_key(scene: Szene) -> str:
    """Which locked targets a scene has – by what is in it, since scenes build on each other."""
    if "bestaetigen" in scene.ziele:
        return "loeschen"
    return "hinweis" if "jetzt" in scene.ziele else ""


def _by_meaning(rng: random.Random, art: str) -> dict | None:
    key = rng.choice(list(MEANING))
    scene = SZENEN[key](rng, art)
    seen = visible(scene)
    options = [(i, k) for k, i in scene.ziele.items() if i in seen and _wishes(MEANING[key], k)]
    if not options:
        return None
    index, target = rng.choice(options)
    name = scene.spec["text"][index]
    text = rng.choice(_wishes(MEANING[key], target)).replace("{n}", name).replace("{k}", target.split(":")[-1])
    return _example(scene, "aufgabe", text, index)


def _not_there(rng: random.Random, art: str) -> dict | None:
    scene, other = SZENEN[rng.choice(FREE)](rng, art), SZENEN[rng.choice(FREE)](rng, art)
    here = {str(n).lower() for n in scene.spec["text"]} | {str(t["t"]).lower() for t in scene.spec["texte"]}
    names = [(i, n) for i, n in visible(other).items() if n.lower() not in here and ROLLEN[other.spec["el"][i]["r"]] in
             ("Knopf", "Menüeintrag", "Zeile", "Listeneintrag", "Schalter", "Link", "Reiter")]
    if not names:
        return None
    index, name = rng.choice(names)
    text = rng.choice(BY_ROLE[ROLLEN[other.spec["el"][index]["r"]]]).replace("{n}", name)
    return _example(scene, "fehlt", text, None, klicks.MISSING)


def _locked(rng: random.Random, art: str) -> dict | None:
    key = rng.choice(["sicherheit", "sicherheit", "loeschen", "hinweis"])
    scene = SZENEN[key](rng, art)
    options = [k for k in LOCKED[key] if k in scene.ziele]
    if not options:
        return None
    target = rng.choice(options)
    text = rng.choice(LOCKED[key][target]).replace("{n}", scene.spec["text"][scene.ziele[target]])
    return _example(scene, "gesperrt", text, None, klicks.LOCKED)


MAKERS = {"name": _by_name, "aufgabe": _by_meaning, "fehlt": _not_there, "gesperrt": _locked}


def counts(size: str = DEFAULT_SIZE) -> dict[str, int]:
    factor = SIZES.get(size, SIZES[DEFAULT_SIZE])["factor"]
    return {k: max(1, round(v * factor)) for k, v in BASE.items()}


def _make(plan: dict[str, int], seed: int) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for part, n in plan.items():
        made = 0
        while made < n:
            item = MAKERS[part](rng, rng.choice(("mac", "windows")))
            if item:
                out.append(item)
                made += 1
    rng.shuffle(out)
    return out


def build(size: str = DEFAULT_SIZE, seed: int = SEED, parts: list[str] | None = None, total: int | None = None) -> list[dict]:
    plan = {k: v for k, v in counts(size).items() if not parts or k in parts}
    if total:
        whole = sum(plan.values()) or 1
        plan = {k: max(1, round(total * v / whole)) for k, v in plan.items()}
    return _make(plan, seed)


def tests(seed: int = 77) -> list[dict]:
    """Screens the training never sees (other starting value, so other documents, sizes and positions)."""
    return _make(TESTS_PER_KIND, seed)


def stats(size: str = DEFAULT_SIZE) -> tuple[int, int, int]:
    n = sum(counts(size).values())
    return n, 0, n
