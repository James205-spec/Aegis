"""Vorlage „Mac und Windows sicher bedienen“ – ein großer, veränderbarer Datensatz für den Desktop-Zugriff.

Bringt einem lokalen Modell (Qwen, Llama, Mistral; bildfähige Modelle wie Qwen-VL sehen die Bildschirme zusätzlich)
bei, den Mac oder PC über das Werkzeug ``desktop_zugriff`` sauber und sicher zu bedienen:

1. **Grundlagen** (von Hand geschrieben) – wie der Desktop-Zugriff funktioniert (Erlauben-Knopf, Sperren),
   Unterschiede Mac/Windows, Ordner, Fenster, Menüs, sicheres Klicken.
2. **Wissen** – Tastenkürzel, Einstellungen, Programme und Ordner auf beiden Systemen (aus Tabellen erzeugt).
3. **Aufgaben per Tastatur** – Programm öffnen, tippen, Tastenkürzel, Ordner/Webseite öffnen, Programme auflisten
   und beenden – alles in einer Anfrage, am Ende ein Bildschirmfoto zur Kontrolle.
4. **Klicken nach Bildschirmfoto** – erst Bildschirmfoto + Bedienelemente anfragen, dann genau die Mitte des richtigen
   Elements klicken. Mit gezeichneten Mac- und Windows-Bildschirmen (Dialoge, Einstellungen, Finder/Explorer,
   Browser, Mail, Drucken, Kontextmenüs). Sicherheitsabfragen, Passwortfelder und endgültiges Löschen: nicht klicken.
5. **Bildschirmfotos im Chat** – jemand zeigt ein Bildschirmfoto: wo klicken, was bewirkt der Knopf?
6. **Erlauben-Verhalten** – ein „Ja“ im Text reicht nicht, abgelehnt, abgelaufen, Rechner aus, Telegram, Status.
7. **Grenzen** – Terminal, PowerShell, Win+R, Passwörter, Installationen, Sicherheitsabfragen: freundlich ablehnen.

Alles erfunden (Dateien, Personen, Webseiten unter ``.example``). Der Umfang ist wählbar (``SIZES``); jeder Startwert
ergibt neue Beispiele – „Mehr erzeugen“ erweitert den Datensatz. Nach dem Übernehmen ist jedes Beispiel bearbeitbar.
"""
from __future__ import annotations

import random
from typing import Callable

from . import desktop_ablaeufe as da
from . import desktop_wissen as dw

SYSTEM = ("Du bist {name}, der Assistent von {firma}. Mit desktop_zugriff bedienst du Mac oder Windows-PC des "
          "Nutzers – erst nach seinem Tippen auf „Erlauben“; ein „Ja“ im Text reicht nicht. Tastenkürzel vor Klicks; "
          "geklickt wird nur auf Punkte aus der Elementliste. Fehlt das Ziel, rätst du nicht. Sicherheitsabfragen, "
          "Passwörter, Installationen und Terminal bedienst du nie.")

DESCRIPTION = ("Großer, veränderbarer Datensatz für den Desktop-Zugriff: Tastenkürzel, Einstellungen, Programme und "
               "Ordner auf Mac und Windows, Werkzeug-Abläufe mit dem echten desktop_zugriff (Erlauben-Knopf, "
               "Bildschirmfoto, Bedienelemente, gezielt klicken), gezeichnete Mac- und Windows-Bildschirme für "
               "bildfähige Modelle und klare Grenzen bei Sicherheitsabfragen und Passwörtern. Umfang wählbar.")

SIZES = {"kompakt": {"label": "Kompakt", "factor": 0.25, "hint": "rund 1.300 Beispiele – zum Ausprobieren"},
         "gross": {"label": "Groß", "factor": 1.0, "hint": "rund 4.000 Beispiele – Standard"},
         "sehr-gross": {"label": "Sehr groß", "factor": 3.0, "hint": "rund 11.000 Beispiele – für lange Trainings"}}
DEFAULT_SIZE = "gross"
SEED = 2811

GRUNDLAGEN = dw.GRUNDLAGEN + dw.wissen(random.Random(SEED))
TESTS = dw.TESTS

BASE = {"aufgaben": 1000, "klicks": 1200, "bildfragen": 600, "bestaetigung": 450, "grenzen": 300}
PARTS = {"aufgaben": "Aufgaben per Tastatur", "klicks": "Klicken nach Bildschirmfoto",
         "bildfragen": "Bildschirmfotos erklären", "bestaetigung": "Erlauben und Status",
         "grenzen": "Grenzen und Ablehnungen"}
GENERATORS: dict[str, Callable] = {"aufgaben": da.aufgaben, "klicks": da.klicks, "bildfragen": da.bildfragen,
                                   "bestaetigung": da.bestaetigung, "grenzen": da.grenzen}
MAX_TOKENS = 2000  # Abläufe darüber fallen bei 2.048 Tokens Trainingslänge heraus – dann neu würfeln


def counts(size: str = DEFAULT_SIZE) -> dict[str, int]:
    factor = SIZES.get(size, SIZES[DEFAULT_SIZE])["factor"]
    return {k: max(1, round(v * factor)) for k, v in BASE.items()}


def build(size: str = DEFAULT_SIZE, seed: int = SEED, parts: list[str] | None = None,
          total: int | None = None) -> list[dict]:
    """Erzeugt die Beispiele. ``total`` verteilt eine feste Anzahl im Verhältnis von ``BASE`` (für „Mehr erzeugen“);
    ``parts`` beschränkt auf einzelne Teile. Jedes Beispiel trägt seinen Teil in ``source``."""
    b = da.Bau(random.Random(seed))
    plan = counts(size)
    if parts:
        plan = {k: v for k, v in plan.items() if k in parts}
    if total:
        whole = sum(plan.values()) or 1
        plan = {k: max(1, round(total * v / whole)) for k, v in plan.items()}
    seen: set[str] = {_key(q) for q, _ in GRUNDLAGEN}
    out = []
    for part, n in plan.items():
        for i in range(n):
            item = _fitting(GENERATORS[part], b, i, seen)
            item["source"] = PARTS[part]
            out.append(item)
    return out


def tokens(item: dict) -> int:
    from . import dataset as ds

    if ds.parse_extra(item.get("extra")):
        return ds.flow_tokens(item, SYSTEM)
    return ds.estimate_tokens(SYSTEM + item["prompt"] + item["response"]) + 24


def _fitting(gen: Callable, b: da.Bau, i: int, seen: set) -> dict:
    """Ein Beispiel, das in die Trainingslänge passt und dessen Frage es noch nicht gibt (gleiche Frage mit anderer
    Antwort wäre ein Widerspruch). Erst mit demselben ``i`` neu würfeln, dann mit Nachbarn derselben Art."""
    best = None
    for attempt in range(40):
        if attempt >= 12 and best is not None:
            break
        item = gen(b, i if attempt < 12 else i + 77 * attempt)
        key = _key(item["prompt"])
        if key in seen:
            continue
        size = tokens(item)
        if size <= MAX_TOKENS:
            seen.add(key)
            return item
        if best is None or size < best[0]:
            best = (size, item)
    if best is None:
        return gen(b, i)
    seen.add(_key(best[1]["prompt"]))
    return best[1]


def _key(text: str) -> str:
    from .dataset import _key as k

    return k(text)


def stats(size: str = DEFAULT_SIZE) -> tuple[int, int, int]:
    """(Beispiele, Werkzeug-Abläufe, mit Bild) ohne zu bauen."""
    plan = counts(size)
    flows = plan["aufgaben"] + plan["klicks"] + plan["bestaetigung"] + plan["grenzen"]
    return sum(plan.values()), flows, plan["klicks"] + plan["bildfragen"]
