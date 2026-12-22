"""Gezeichnete Bildschirme für die Vorlage „Mac und Windows sicher bedienen“.

Ein Bildschirm-Beispiel trägt in ``ft_examples.extra.image`` nur eine kleine Beschreibung: Art (``mac`` oder
``windows``), Größe, vorderes Programm, Fensterrahmen und eine Liste von Bedienelementen mit Rolle, Rahmen und Stil.
Die Beschriftungen stehen getrennt in ``text`` (eine Zeile je Element) – ändert man dort eine Zeile, heißt der Knopf
im Bild sofort anders. ``render`` zeichnet daraus jederzeit dasselbe JPEG: Menüleiste und Dock bzw. Taskleiste,
Fenster mit Ampel-Knöpfen bzw. Minimieren/Maximieren/Schließen, Dialoge, Knöpfe, Felder, Schalter, Listen.

Das Sprachmodell bekommt dazu Text, so wie Ægis ihn wirklich liefert:

- ``elemente_text``: die Liste des Schritts „elemente“ beim Desktop-Zugriff (Rolle, Name, Mitte x/y in Punkten des
  Bildschirmfotos) – dieselbe Schreibweise wie ``aegis.zugriff.elemente``.
- ``attachment_text``: was die Texterkennung liest, wenn jemand ein Bildschirmfoto in den Chat legt (ohne Positionen).

Bildfähige Modelle (Qwen-VL u. a.) bekommen beim Export mit Bildern zusätzlich das Bild selbst.
"""
from __future__ import annotations

import random
import re
from typing import Any

from ..zugriff import elemente as zg_elemente
from .desktop_malen import MENU_H, ROLLEN, TASK_H, TITLE_MAC, TITLE_WIN, render  # noqa: F401 – part of this module's interface

ARTEN = {"mac": "Mac-Bildschirm", "windows": "Windows-Bildschirm"}
MAC_GROESSEN = [(1440, 900), (1512, 982), (1470, 956), (1280, 800), (1680, 1050), (1728, 1117)]
WIN_GROESSEN = [(1920, 1080), (1366, 768), (1536, 864), (1600, 900), (1920, 1200), (1280, 720)]


class Bild:
    """Baut einen Bildschirm: Fenster, Elemente (mit Beschriftung) und reine Texte (Überschriften, Hinweise)."""

    def __init__(self, art: str, rng: random.Random, programm: str, titel: str = "", groesse: tuple | None = None,
                 dunkel: bool | None = None, menues: list[str] | None = None, leiste: list[str] | None = None,
                 fenster: tuple | None = None, datei: str = "") -> None:
        self.art, self.rng = art, rng
        self.breite, self.hoehe = groesse or rng.choice(MAC_GROESSEN if art == "mac" else WIN_GROESSEN)
        self.dunkel = rng.random() < 0.25 if dunkel is None else dunkel
        top = MENU_H if art == "mac" else 0
        bottom = 78 if art == "mac" else TASK_H
        if fenster:
            fx, fy, fw, fh = fenster
        else:
            fw = min(self.breite - 80, rng.randint(860, 1180))
            fh = min(self.hoehe - top - bottom - 30, rng.randint(560, 760))
            fx = rng.randint(30, max(31, self.breite - fw - 30))
            fy = top + rng.randint(12, max(13, self.hoehe - top - bottom - fh - 10))
        self.fenster = [fx, fy, fw, fh]
        self.spec: dict[str, Any] = {
            "art": art, "datei": datei or self._dateiname(), "breite": self.breite, "hoehe": self.hoehe,
            "dunkel": self.dunkel, "programm": programm, "titel": titel, "fenster": self.fenster,
            "menues": menues or [], "leiste": leiste or [], "el": [], "texte": [], "text": []}
        self._chrome()

    # --- Grundgerüst ---------------------------------------------------------------------------------------------
    def _dateiname(self) -> str:
        d, h, m, s = self.rng.randint(1, 27), self.rng.randint(8, 19), self.rng.randint(0, 59), self.rng.randint(0, 59)
        if self.art == "mac":
            return f"Bildschirmfoto 2026-11-{d:02d} um {h:02d}.{m:02d}.{s:02d}.png"
        return f"Screenshot 2026-11-{d:02d} {h:02d}{m:02d}{s:02d}.png"

    @property
    def titelhoehe(self) -> int:
        return TITLE_MAC if self.art == "mac" else TITLE_WIN

    @property
    def inhalt(self) -> tuple[int, int, int, int]:
        """Innenfläche des Fensters unter der Titelleiste: x, y, Breite, Höhe."""
        x, y, w, h = self.fenster
        return x, y + self.titelhoehe, w, h - self.titelhoehe

    def _chrome(self) -> None:
        x, y, w, _ = self.fenster
        if self.art == "mac":
            for n, name in enumerate(("Schließen", "Im Dock ablegen", "Vollbild")):
                self.element("Knopf", name, x + 13 + n * 20, y + 8, 12, 12, stil="ampel" + str(n))
            x0 = 58
            for n, name in enumerate([self.spec["programm"]] + self.spec["menues"]):
                width = int(len(name) * 7.6) + 18
                self.element("Menü", name, x0, 2, width, 21, stil="fett" if n == 0 else "menueleiste")
                x0 += width
        else:
            for n, name in enumerate(("Minimieren", "Maximieren", "Schließen")):
                self.element("Knopf", name, x + w - 46 * (3 - n), y, 46, TITLE_WIN, stil="fenster" + str(n))

    def element(self, rolle: str, name: str, x: float, y: float, w: float, h: float, stil: str = "", ebene: int = 0,
                zusatz: str = "") -> int:
        item: dict[str, Any] = {"r": ROLLEN.index(rolle), "b": [int(x), int(y), int(w), int(h)]}
        if stil:
            item["s"] = stil
        if ebene:
            item["e"] = ebene
        if zusatz:
            item["z"] = zusatz
        self.spec["el"].append(item)
        self.spec["text"].append(name)
        return len(self.spec["el"]) - 1

    def knopf(self, name: str, x: float, y: float, w: float | None = None, h: float = 0, stil: str = "",
              ebene: int = 0, zusatz: str = "") -> int:
        w = w or max(70, int(len(name) * 8.2) + 30)
        h = h or (24 if self.art == "mac" else 32)
        return self.element("Knopf", name, x, y, w, h, stil, ebene, zusatz)

    def text(self, value: str, x: float, y: float, groesse: int = 14, fett: bool = False, ebene: int = 0,
             farbe: str = "") -> None:
        item: dict[str, Any] = {"t": value, "p": [int(x), int(y)], "g": groesse}
        if fett:
            item["f"] = 1
        if ebene:
            item["e"] = ebene
        if farbe:
            item["c"] = farbe
        self.spec["texte"].append(item)

    def dialog(self, titel: str, w: int, h: int, x: int | None = None, y: int | None = None) -> tuple[int, int, int, int]:
        """Ein Dialog über dem Fenster (macOS: Blatt unter der Titelleiste, Windows: eigenes kleines Fenster)."""
        fx, fy, fw, fh = self.fenster
        if x is None:
            x = fx + (fw - w) // 2
        if y is None:
            y = fy + self.titelhoehe + (0 if self.art == "mac" else (fh - h) // 3)
        self.spec["dialog"] = [int(x), int(y), int(w), int(h)]
        self.spec["dialog_titel"] = titel
        if self.art == "windows":
            self.element("Knopf", "Schließen", x + w - 46, y, 46, TITLE_WIN, stil="fenster2", ebene=1)
        return int(x), int(y), int(w), int(h)

    def fertig(self) -> dict:
        return self.spec


# --- Was das Modell liest --------------------------------------------------------------------------------------------
def _items(spec: dict) -> list[tuple[int, dict, str]]:
    names = list(spec.get("text") or [])
    out = []
    for i, el in enumerate(spec.get("el") or []):
        name = names[i] if i < len(names) else ""
        out.append((i, el, str(name)))
    return out


def vorne(spec: dict) -> dict:
    """Vorderes Fenster, wie die Bedienungshilfen es melden (Windows: ein offener Dialog ist ein eigenes Fenster)."""
    if spec.get("art") == "windows" and spec.get("dialog"):
        return {"programm": spec.get("programm", ""), "titel": spec.get("dialog_titel", "")}
    if spec.get("art") == "windows" and spec.get("popup"):  # Kontextmenü: eigenes Fenster vor dem Explorer
        return {"programm": spec.get("programm", ""), "titel": spec.get("popup", "")}
    titel = spec.get("titel", "")
    return {"programm": spec.get("programm", ""), "titel": titel}


def liste(spec: dict) -> list[dict]:
    """Die Elemente mit ihrer Mitte – in derselben Reihenfolge und Form wie beim echten Schritt „elemente“."""
    nur_dialog = spec.get("art") == "windows" and (spec.get("dialog") or spec.get("popup"))
    roh = []
    for _, el, name in _items(spec):
        if nur_dialog and not el.get("e"):
            continue
        x, y, w, h = el["b"]
        roh.append({"rolle": "", "name": name, "x": x, "y": y, "b": w, "h": h, "zusatz": el.get("z", ""),
                    "_rolle": ROLLEN[el["r"]]})
    out = []
    for item in roh:  # Rollen sind schon deutsch – nur Mitte und Sortierung wie in aegis.zugriff.elemente
        if not item["name"]:
            continue
        out.append(zg_elemente.element(item["_rolle"], item["name"], item["x"] + item["b"] / 2,
                                       item["y"] + item["h"] / 2, item["zusatz"]))
    for t in spec.get("texte") or []:  # Beschriftungen und Fragen in Dialogen melden die Bedienungshilfen als Text
        if (nur_dialog and not t.get("e")) or len(t["t"]) < 4 or t.get("c") == "grau" and not t.get("e"):
            continue
        width = len(t["t"]) * t["g"] * 0.55
        out.append(zg_elemente.element("Text", t["t"], t["p"][0] + width / 2, t["p"][1] + t["g"] * 0.6))
    out.sort(key=lambda e: (e["rolle"] not in zg_elemente.WICHTIG, e["y"] // 12, e["x"]))
    return out[:zg_elemente.MAX_ELEMENTE]


def mitte(spec: dict, index: int) -> tuple[int, int]:
    x, y, w, h = spec["el"][index]["b"]
    return int(round(x + w / 2)), int(round(y + h / 2))


def name(spec: dict, index: int) -> str:
    return str((spec.get("text") or [])[index])


def elemente_text(spec: dict) -> str:
    return zg_elemente.text(vorne(spec), liste(spec), spec["breite"], spec["hoehe"])


def ocr_text(spec: dict) -> str:
    """Was die Texterkennung auf dem Bildschirmfoto liest – Zeile für Zeile von oben nach unten, ohne Positionen."""
    words: list[tuple[int, int, str]] = []
    if spec.get("art") == "mac":
        words.append((0, 0, ""))
    fx, fy, fw, _ = spec["fenster"]
    title = spec.get("titel") or spec.get("programm") or ""
    if title:
        words.append((fy + 8, fx + fw // 2 - 40, title))
    for _, el, label in _items(spec):
        if label and not str(el.get("s", "")).startswith(("ampel", "fenster")):
            words.append((el["b"][1] + el["b"][3] // 2, el["b"][0], label))
    for t in spec.get("texte") or []:
        words.append((t["p"][1] + t["g"] // 2, t["p"][0], t["t"]))
    if spec.get("dialog_titel") and spec.get("art") == "windows":
        dx, dy, *_ = spec["dialog"]
        words.append((dy + 14, dx + 10, spec["dialog_titel"]))
    words.sort(key=lambda w: (w[0] // 14, w[1]))
    lines: list[str] = []
    current, row = [], None
    for y, _, text in words:
        if not text:
            continue
        if row is not None and y // 14 != row:
            lines.append("  ".join(current))
            current = []
        row = y // 14
        current.append(text)
    if current:
        lines.append("  ".join(current))
    return "\n".join(lines[:40])


def attachment_text(spec: dict) -> str:
    return ocr_text(spec)


def summary(spec: dict) -> str:
    return f"[Bildschirmfoto „{spec.get('datei')}“ – {ARTEN.get(spec.get('art'), 'Bildschirm')}, " \
           f"{spec.get('breite')} × {spec.get('hoehe')} Punkte]"


# --- Bearbeiten in Ægis ---------------------------------------------------------------------------------------------
def namen_setzen(spec: dict, lines: list) -> dict:
    """„Text im Bild“ eines gezeichneten Bildschirms: eine Zeile je Bedienelement, in derselben Reihenfolge. Fehlende
    Zeilen am Ende behalten den alten Namen; eine leere Zeile nimmt das Element aus der Liste (Bild ohne Beschriftung)."""
    old = [str(x) for x in spec.get("text") or []]
    new = [str(x).strip()[:80] for x in lines]
    while new and not new[-1]:
        new.pop()
    spec["text"] = new[:len(old)] + old[len(new):]
    return spec


_AUSLESUNG = re.compile(r"(?m)^   (?:Vorderes Fenster|Bedienelemente|Keine bedienbaren)[^\n]*(?:\n   [^\n]*)*")


def ergebnis_erneuern(content: str, spec: dict) -> str:
    """Die Elementliste in der Ergebnis-Nachricht (eingerückt unter „Knöpfe, Felder und Menüs …“) neu aus dem Bild."""
    fresh = "\n".join("   " + line for line in elemente_text(spec).split("\n"))
    return _AUSLESUNG.sub(lambda _m: fresh, content, count=1)
