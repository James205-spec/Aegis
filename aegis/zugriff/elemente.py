"""Bedienelemente des vorderen Fensters als Text – damit das Sprachmodell weiß, wo es klicken kann.

Ein Bildschirmfoto allein hilft einem reinen Textmodell nicht. Der Schritt „elemente“ liest deshalb über die
Bedienungshilfen des Systems (macOS: System Events, Windows: UI Automation) die Knöpfe, Felder, Menüs und Listen des
vorderen Fensters samt Position aus. Daraus wird eine Liste mit der **Mitte** jedes Elements in Punkten des
Bildschirmfotos – genau die Zahlen, die der Schritt „klicken“ erwartet.

Dieselbe Schreibweise nutzt der Feintuning-Datensatz „Mac und Windows sicher bedienen“: Das Modell lernt dort an
gezeichneten Bildschirmen, die Liste zu lesen und den richtigen Knopf zu treffen.
"""
from __future__ import annotations

import re

from .schirm import Abbild

MAX_ELEMENTE = 60

# Rollen der Bedienungshilfen → deutsche Bezeichnung (macOS AXRole bzw. Windows ControlType)
ROLLEN = {
    "axbutton": "Knopf", "button": "Knopf", "axmenubutton": "Menüknopf", "splitbutton": "Knopf",
    "axtextfield": "Textfeld", "axsecuretextfield": "Passwortfeld", "edit": "Textfeld", "axtextarea": "Textbereich",
    "document": "Dokument", "axsearchfield": "Suchfeld", "axcombobox": "Kombifeld", "combobox": "Aufklappmenü",
    "axpopupbutton": "Aufklappmenü", "axcheckbox": "Kontrollkästchen", "checkbox": "Kontrollkästchen",
    "axswitch": "Schalter", "axradiobutton": "Optionsfeld", "radiobutton": "Optionsfeld", "axtab": "Reiter",
    "tabitem": "Reiter", "axmenubaritem": "Menü", "menubaritem": "Menü", "axmenuitem": "Menüeintrag",
    "menuitem": "Menüeintrag", "axlink": "Link", "hyperlink": "Link", "axrow": "Zeile", "dataitem": "Zeile",
    "listitem": "Listeneintrag", "axcell": "Zelle", "treeitem": "Eintrag", "axoutlinerow": "Eintrag",
    "axslider": "Schieberegler", "slider": "Schieberegler", "axincrementor": "Zahlenfeld", "spinner": "Zahlenfeld",
    "axstatictext": "Text", "text": "Text", "axheading": "Überschrift", "header": "Überschrift", "aximage": "Bild",
    "image": "Bild", "axdisclosuretriangle": "Aufklapper", "axtoolbarbutton": "Knopf", "axdockitem": "Dock-Symbol",
}
# Was zum Klicken taugt, kommt zuerst; reiner Text nur, wenn Platz bleibt
WICHTIG = ("Knopf", "Menüknopf", "Textfeld", "Passwortfeld", "Textbereich", "Suchfeld", "Kombifeld", "Aufklappmenü",
           "Kontrollkästchen", "Schalter", "Optionsfeld", "Reiter", "Menü", "Menüeintrag", "Link", "Zeile",
           "Listeneintrag", "Zelle", "Eintrag", "Schieberegler", "Zahlenfeld", "Aufklapper", "Dock-Symbol")


def rolle(raw: object, subrole: object = "") -> str:
    key = re.sub(r"[^a-z]", "", str(raw or "").lower()).removeprefix("controltype")
    if str(subrole or "").lower() == "axswitch":
        return "Schalter"
    return ROLLEN.get(key, ROLLEN.get(key.removeprefix("ax"), ""))


def element(rolle_: str, name: str, x: float, y: float, zusatz: str = "") -> dict:
    out = {"rolle": rolle_, "name": re.sub(r"\s+", " ", str(name or "")).strip()[:80], "x": int(round(x)),
           "y": int(round(y))}
    if zusatz:
        out["zusatz"] = str(zusatz)[:60]
    return out


def aufbereiten(roh: list[dict], abbild: Abbild | float = 1.0, breite: int = 0, hoehe: int = 0,
                grenze: tuple[float, float, float, float] | None = None) -> list[dict]:
    """Rohdaten der Bedienungshilfen (Rolle, Name, linke obere Ecke, Größe in Bildschirmpunkten) → Liste mit Mitte in
    Punkten des Bildschirmfotos. ``abbild`` ist das des letzten Bildschirmfotos (oder nur sein Faktor: Bildschirmpunkte
    je Bildpunkt). Unsichtbare, namenlose und doppelte Elemente fallen weg. Zeigt das Foto nur einen Ausschnitt (das
    vordere Fenster), dürfen Elemente daneben liegen – ihre Zahlen sind dann negativ oder größer als das Bild.
    ``grenze``: Fläche aller Bildschirme; links vom Hauptbildschirm und darüber sind die Koordinaten negativ (D17)."""
    view = abbild if isinstance(abbild, Abbild) else Abbild(abbild or 1.0)
    out: list[dict] = []
    seen: dict[tuple, list[tuple[float, float]]] = {}
    for item in roh:
        name_ = str(item.get("name") or "").strip()
        rolle_ = rolle(item.get("rolle"), item.get("unterrolle"))
        if not rolle_ or not name_:
            continue
        try:
            x, y, w, h = (float(item.get(k) or 0) for k in ("x", "y", "b", "h"))
        except (TypeError, ValueError):
            continue
        if w < 2 or h < 2:
            continue
        mx, my = x + w / 2, y + h / 2
        left, top, right, bottom = (grenze[0], grenze[1], grenze[0] + grenze[2], grenze[1] + grenze[3]) if grenze else \
            (0.0, 0.0, float("inf"), float("inf"))
        if not (left <= mx <= right and top <= my <= bottom):
            continue
        cx, cy = view.bild(mx, my)
        if (breite and not 0 <= cx <= breite) or (hoehe and not 0 <= cy <= hoehe):
            continue
        near = seen.setdefault((rolle_, name_), [])  # dasselbe Element doppelt gemeldet (wenige Punkte daneben)
        if any(abs(cx - px) <= 4 and abs(cy - py) <= 4 for px, py in near):
            continue
        near.append((cx, cy))
        out.append(element(rolle_, name_, cx, cy, str(item.get("zusatz") or "")))
    out.sort(key=lambda e: (e["rolle"] not in WICHTIG, e["y"] // 12, e["x"]))
    return out[:MAX_ELEMENTE]


def zeile(e: dict) -> str:
    return f"- {e['rolle']} „{e['name']}“ bei x {e['x']}, y {e['y']}" + (f" ({e['zusatz']})" if e.get("zusatz") else "")


def text(fenster: dict | None, items: list[dict], breite: int = 0, hoehe: int = 0) -> str:
    """Die Liste so, wie sie im Ergebnis des Desktop-Zugriffs steht (und im Feintuning-Datensatz)."""
    lines = []
    if fenster and (fenster.get("programm") or fenster.get("titel")):
        title = f" – „{fenster['titel']}“" if fenster.get("titel") else ""
        lines.append(f"Vorderes Fenster: {fenster.get('programm') or 'unbekannt'}{title}")
    size = f" {breite} × {hoehe}" if breite and hoehe else ""
    if not items:
        lines.append("Keine bedienbaren Elemente gefunden (manche Programme melden sie nicht – dann hilft das "
                     "Bildschirmfoto oder ein Tastenkürzel).")
    else:
        lines.append(f"Bedienelemente (Mitte, in Punkten des Bildschirmfotos{size}):")
        lines += [zeile(e) for e in items]
    return "\n".join(lines)


# --- Click by name (nightly list D6) ----------------------------------------------------------------------------------
def _vergleich(text: object) -> str:
    """Compare names loosely: case, spaces, ellipsis and quotes do not matter („Speichern …“ = „speichern“)."""
    out = str(text or "").lower().replace("…", "").replace("...", "")
    out = re.sub(r"[„“\"'«»‚‘’]", "", out)
    return re.sub(r"\s+", " ", out).strip()


def _rolle_passt(gesucht: str, rolle_: str) -> bool:
    want = _vergleich(gesucht)
    if not want:
        return True
    have = _vergleich(rolle_)
    english = _vergleich(rolle(gesucht))  # „button“ / „AXButton“ → „knopf“
    return bool(have) and (want in have or have in want or (english and english == have))


class NichtGefunden(ValueError):
    """No control of that name – a click model may still see it on the picture (nightly list D13)."""


def finden(roh: list[dict], name: str, rolle_: str = "", nummer: int = 0) -> dict:
    """Find the element called ``name`` among the raw accessibility items (screen points). Exact name before „starts
    with“ before „contains“; within a tier clickable roles first. Several equally good hits are not guessed: the caller
    gets a list to pick from (``nummer``). Returns the raw item plus ``rolle_text`` and the centre ``mx``/``my`` in
    screen points. Raises ``ValueError`` with a German message the model can act on."""
    want = _vergleich(name)
    if not want:
        raise ValueError("Welcher Knopf soll geklickt werden?")
    tiers: list[list[dict]] = [[], [], []]
    for item in roh:
        label = str(item.get("name") or "").strip()
        role = rolle(item.get("rolle"), item.get("unterrolle"))
        if not label or not role or not _rolle_passt(rolle_, role):
            continue
        try:
            x, y, w, h = (float(item.get(k) or 0) for k in ("x", "y", "b", "h"))
        except (TypeError, ValueError):
            continue
        if w < 2 or h < 2:
            continue
        have = _vergleich(label)
        tier = 0 if have == want else 1 if have.startswith(want) else 2 if want in have else -1
        if tier < 0:
            continue
        hit = dict(item) | {"rolle_text": role, "name": label, "mx": x + w / 2, "my": y + h / 2}
        if "nicht verfügbar" in str(item.get("zusatz") or "").lower() or str(item.get("aktiv", "")).lower() == "false":
            hit["aus"] = True
        tiers[tier].append(hit)
    hits = next((t for t in tiers if t), [])
    if not hits:
        raise NichtGefunden(f"Im vorderen Fenster gibt es kein Element „{name}“"
                            + (f" ({rolle_})" if rolle_ else "") + ". Mit dem Schritt „elemente“ die Liste ansehen.")
    hits.sort(key=lambda e: (bool(e.get("aus")), e["rolle_text"] not in WICHTIG, e["my"] // 12, e["mx"]))
    usable = [h for h in hits if not h.get("aus") and h["rolle_text"] in WICHTIG] or \
        [h for h in hits if not h.get("aus")] or hits
    if nummer:
        if nummer > len(hits):
            raise ValueError(f"Es gibt nur {len(hits)} Treffer für „{name}“.")
        choice = hits[nummer - 1]
    elif len(usable) == 1:
        choice = usable[0]
    else:
        listing = "; ".join(f"{i}. {h['rolle_text']} „{h['name']}“" for i, h in enumerate(hits[:5], 1))
        raise ValueError(f"„{name}“ passt auf {len(hits)} Elemente: {listing}"
                         + (" …" if len(hits) > 5 else "") + ". Mit „nummer“ (oder genauerem Namen) eins wählen.")
    if choice.get("aus"):
        raise ValueError(f"{choice['rolle_text']} „{choice['name']}“ ist gerade nicht verfügbar (ausgegraut).")
    return choice


# --- What changed since the last look (nightly list D7) ----------------------------------------------------------------
MAX_AENDERUNGEN = 25
VERSCHOBEN = 8  # points – less is the same element


def _schluessel(e: dict) -> tuple[str, str]:
    return e["rolle"], e["name"]


def umrechnen(items: list[dict], alt: Abbild, neu: Abbild) -> list[dict]:
    """A screenshot in between can change what the numbers count in (window picture, other scale) – bring an earlier
    list into the numbers of the new one, so nothing looks „moved“ that did not move."""
    if alt == neu:
        return items
    out = []
    for e in items:
        x, y = neu.bild(alt.x0 + e["x"] * alt.faktor, alt.y0 + e["y"] * alt.faktor)
        out.append({**e, "x": round(x), "y": round(y)})
    return out


def aenderungen(vorher: list[dict], nachher: list[dict]) -> dict:
    """Compare two element lists (from ``aufbereiten``): new, gone, moved and changed state (``zusatz``, e.g. a switch
    „an“ → „aus“ or the content of a field). Elements with the same role and name are matched in reading order."""
    pool: dict[tuple, list[dict]] = {}
    for e in vorher:
        pool.setdefault(_schluessel(e), []).append(e)
    neu, verschoben, geaendert, gleich = [], [], [], 0
    for e in nachher:
        same = pool.get(_schluessel(e))
        if not same:
            neu.append(e)
            continue
        old = min(same, key=lambda o: abs(o["x"] - e["x"]) + abs(o["y"] - e["y"]))
        same.remove(old)
        if (old.get("zusatz") or "") != (e.get("zusatz") or ""):
            geaendert.append((old, e))
        elif abs(old["x"] - e["x"]) > VERSCHOBEN or abs(old["y"] - e["y"]) > VERSCHOBEN:
            verschoben.append(e)
        else:
            gleich += 1
    weg = [e for rest in pool.values() for e in rest]
    return {"neu": neu, "weg": weg, "verschoben": verschoben, "geaendert": geaendert, "gleich": gleich}


def aenderungen_text(fenster: dict | None, diff: dict) -> str:
    """Compact text for the model – much shorter than a screenshot or the full list."""
    lines = []
    if fenster and (fenster.get("programm") or fenster.get("titel")):
        title = f" – „{fenster['titel']}“" if fenster.get("titel") else ""
        lines.append(f"Vorderes Fenster: {fenster.get('programm') or 'unbekannt'}{title} (wie beim letzten Blick)")
    counts = [f"{len(diff['neu'])} neu", f"{len(diff['weg'])} weg", f"{len(diff['geaendert'])} geändert",
              f"{len(diff['verschoben'])} verschoben", f"{diff['gleich']} gleich"]
    if not (diff["neu"] or diff["weg"] or diff["geaendert"] or diff["verschoben"]):
        lines.append(f"Keine Änderung an den Bedienelementen ({diff['gleich']} gleich) – der Schritt hat sichtbar "
                     "nichts bewirkt oder wirkt außerhalb dieses Fensters.")
        return "\n".join(lines)
    lines.append("Geändert seit dem letzten Blick (Mitte, in Punkten des Bildschirmfotos): " + ", ".join(counts) + ".")
    rows = [f"+ {e['rolle']} „{e['name']}“ bei x {e['x']}, y {e['y']}" + (f" ({e['zusatz']})" if e.get("zusatz") else "")
            for e in diff["neu"]]
    rows += [f"~ {e['rolle']} „{e['name']}“: {o.get('zusatz') or '–'} → {e.get('zusatz') or '–'}"
             for o, e in diff["geaendert"]]
    rows += [f"↔ {e['rolle']} „{e['name']}“ jetzt bei x {e['x']}, y {e['y']}" for e in diff["verschoben"]]
    rows += [f"- {e['rolle']} „{e['name']}“" for e in diff["weg"]]
    lines += rows[:MAX_AENDERUNGEN]
    if len(rows) > MAX_AENDERUNGEN:
        lines.append(f"… und {len(rows) - MAX_AENDERUNGEN} weitere – der Schritt „elemente“ zeigt die ganze Liste.")
    return "\n".join(lines)
