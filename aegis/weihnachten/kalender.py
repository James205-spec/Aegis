"""Advent calendar: 24 doors, each with one thing Ægis can do and a link to try it right away.

A door opens on its day and stays open, so whoever starts late (or gets the update on 23 December) opens the missed ones
then. The server never sends the content of a door that is still closed. Every year starts with closed doors; from January
to November the doors of last December can still be opened. A tip about an area the user can't use is replaced by a spare one.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..db import now
from . import WeihnachtenError, today

if TYPE_CHECKING:
    from ..core import Core

DOORS = 24


def _tip(title: str, text: str, link: str = "", ask: str = "", needs: str = "", extra: str = "") -> dict:
    return {"title": title, "text": text, "link": link, "ask": ask, "needs": needs, "extra": extra}


TIPS: dict[int, dict] = {
    1: _tip("Das Wissensnetz", "Personen, Orte und Themen aus den Gesprächen hängen hier zusammen. Ein Tipp auf einen Punkt zeigt, was Ægis dazu weiß und womit er verbunden ist.", "#/netz"),
    2: _tip("Alles auf einmal durchsuchen", "Strg+K, am Mac ⌘K, öffnet die Suche über Seiten, Gespräche, Dokumente und Aufgaben. Einfach lostippen, Enter öffnet den Treffer.", "#/start"),
    3: _tip("Die Startseite gehört Ihnen", "Unter „Gestalten“ lassen sich Widgets hinzufügen, verschieben, vergrößern und umfärben, vom KI-Gehirn in 3D bis zu den offenen Aufgaben.", "#/start"),
    4: _tip("Neue Farben", "Im Profil unter „Anzeige“ wechselt ein Klick die Farbwelt der ganzen App. Sie gilt danach auf allen Geräten.", "#/profil"),
    5: _tip("Erinnern lassen", "Ein Satz genügt: Ægis versteht Datum und Uhrzeit und meldet sich pünktlich, auf Wunsch auch über Telegram.", ask="Erinnere mich morgen um 9 Uhr daran, Geschenkpapier zu kaufen."),
    6: _tip("Nikolaus war da", "Im Stiefel steckt goldener Schnee. Er fällt eine halbe Minute lang, auf jeder Seite.", extra="gold"),
    7: _tip("Was läuft gerade?", "In Telegram zeigt /status, woran Ægis und das KI-Team arbeiten und wie weit sie sind. Im Chat reicht die Frage danach.", ask="Was läuft gerade?"),
    8: _tip("Arbeit abgeben", "Das KI-Team übernimmt ganze Aufträge und liefert eine Akte ab, während die App zu ist.", "#/team"),
    9: _tip("Jeden Morgen von selbst", "Ein geplanter Auftrag läuft täglich oder wöchentlich ohne Zutun, zum Beispiel ein kurzer Überblick über den Tag.", "#/auftraege"),
    10: _tip("Zahlen als Bild", "Aus ein paar Zahlen oder einer Tabelle im Anhang macht Ægis ein Diagramm, direkt in der Antwort.", ask="Erstelle ein Kreisdiagramm: Miete 900, Essen 400, Freizeit 250, Sparen 200."),
    11: _tip("Dokumente befragen", "Dateien in eine Wissensdatenbank laden und dann im Chat fragen. Jede Antwort nennt die Stelle, aus der sie stammt.", "#/wissen"),
    12: _tip("Fest merken", "Was Ægis nie vergessen soll, sagt man ihm einfach. Alles Gemerkte steht im Profil und lässt sich dort löschen.", ask="Merk dir, dass ich meinen Kaffee schwarz trinke."),
    13: _tip("Eine Adresse in 3D", "Das Widget „Adresse in 3D“ baut aus einer Adresse ein drehbares Modell der Gebäude. Hinzufügen unter „Gestalten“.", "#/start", needs="osint"),
    14: _tip("Schneit es dort schon?", "Öffentliche Verkehrskameras zeigen, wie es unterwegs gerade aussieht. Ort eingeben, Kamera öffnen, mit dem Stern merken.", "#/verkehrskameras", needs="osint"),
    15: _tip("Die Seitenleiste umbauen", "Das Zahnrad an der Seitenleiste öffnet alle Bereiche als Karten. Was gebraucht wird, kommt hinein, der Rest bleibt draußen.", "#/seitenleiste"),
    16: _tip("Neues aus der KI-Welt", "Das KI-Radar sammelt Meldungen, sortiert sie nach Wichtigkeit und erklärt, was dahintersteckt.", "#/radar", needs="radar"),
    17: _tip("Eigene Skills", "Ein Skill ist eine Anleitung, der Ægis immer gleich folgt, etwa für Angebote oder Protokolle. Der Editor hilft beim Schreiben.", "#/skills"),
    18: _tip("Alte Gespräche wiederfinden", "Ægis durchsucht frühere Gespräche nach dem Inhalt, nicht nur nach dem Titel.", ask="Worüber haben wir letzte Woche gesprochen?"),
    19: _tip("Ohne Maus", "Die Taste ? zeigt alle Tastenkürzel. Damit geht das meiste ohne Maus.", "#/start"),
    20: _tip("KI ohne Internet", "Die Übersicht zeigt, welche Modelle auf dem eigenen Rechner laufen. Was sie lesen, bleibt im Haus.", "#/lokal/passt"),
    21: _tip("Aufgaben mit einem Satz", "Aufgaben lassen sich im Chat anlegen, mit Frist und Zuständigen. Sie erscheinen sofort auf dem Board.", ask="Leg eine Aufgabe an: Plätzchen backen, fällig am Samstag."),
    22: _tip("Noch kein Geschenk?", "Ægis schlägt Geschenke vor, die zu dem passen, was über die Person im Wissensnetz steht, und sagt jeweils warum.", "#/weihnachten/geschenke"),
    23: _tip("Ein persönlicher Gruß", "Ægis schreibt einen Entwurf, Sie passen ihn an, und der Bot überbringt ihn über Telegram, auf Wunsch erst morgen früh.", "#/weihnachten/gruesse"),
    24: _tip("Frohe Weihnachten", "Heute gibt es keinen Tipp, sondern Sternschnuppen.", extra="sterne"),
}
SPARE = [
    _tip("Das Aufgaben-Board", "Offen, in Arbeit, erledigt: Aufgaben lassen sich ziehen, zuweisen und kommentieren.", "#/aufgaben"),
    _tip("Notizen im Vorbeigehen", "Was man im Chat als Notiz ablegt, findet Ægis später wieder.", ask="Notiere: Ideen für den Winterurlaub sammeln."),
    _tip("Rechnen lassen", "Ægis rechnet Termine und Beträge genau nach, statt zu schätzen.", ask="Wie viele Tage sind es noch bis Ostern?"),
]


def season(core: "Core | None" = None) -> tuple[int, int]:
    """(year of the calendar, last door that may be opened)"""
    day = today()
    return (day.year, min(day.day, DOORS)) if day.month == 12 else (day.year - 1, DOORS)


def _tips(core: "Core", user: dict) -> dict[int, dict]:
    from ..navigation import features

    feats = features(core, user)
    spare = iter(SPARE)
    return {nr: tip if not tip["needs"] or feats.get(tip["needs"]) else next(spare) for nr, tip in TIPS.items()}


def _content(tip: dict) -> dict:
    return {k: tip[k] for k in ("title", "text", "ask", "link", "extra")}


def _opened(core: "Core", user: dict, year: int) -> set[int]:
    return {r["door"] for r in core.db.q("SELECT door FROM advent_doors WHERE user_id = ? AND year = ?", (user["id"], year))}


def status(core: "Core", user: dict) -> dict:
    year, last = season()
    opened, tips = _opened(core, user, year), _tips(core, user)
    doors = [{"nr": nr, "ready": nr <= last, "opened": nr in opened and nr <= last,
              **(_content(tips[nr]) if nr in opened and nr <= last else {})} for nr in range(1, DOORS + 1)]
    return {"year": year, "today": last if today().month == 12 and today().day <= DOORS else None, "last": last,
            "opened": sum(d["opened"] for d in doors), "waiting": sum(d["ready"] and not d["opened"] for d in doors), "doors": doors}


def open_door(core: "Core", user: dict, nr: int) -> dict:
    from ..netz.store import _account, _hash

    year, last = season()
    if not 1 <= nr <= DOORS:
        raise WeihnachtenError("Der Adventskalender hat die Türchen 1 bis 24.")
    if nr > last:
        raise WeihnachtenError(f"Türchen {nr} geht erst am {nr}. Dezember auf.", 409)
    # the id is built from account, year and door: opened on two coupled devices it is still one row
    core.db.x("INSERT OR IGNORE INTO advent_doors(id, user_id, year, door, opened_at) VALUES(?,?,?,?,?)",
              (_hash("advent", _account(core, user["id"]), year, nr), user["id"], year, nr, now()))
    return {"nr": nr, "ready": True, "opened": True, **_content(_tips(core, user)[nr])}


def next_door(core: "Core", user: dict) -> int | None:
    """Today's door, otherwise the earliest one missed."""
    state = status(core, user)
    closed = [d["nr"] for d in state["doors"] if d["ready"] and not d["opened"]]
    return state["today"] if state["today"] in closed else closed[0] if closed else None
