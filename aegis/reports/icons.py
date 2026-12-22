"""Linien-Symbole für die PDF-Berichte – als Vektorgrafik gezeichnet, gestochen scharf in jeder Größe.

Alle Symbole liegen auf einem 24er-Raster (wie gängige Linien-Icon-Sätze): runde Linienenden, 2er-Strichstärke,
y wächst nach unten. ``draw(canvas, name, x, y, size, color)`` zeichnet ein Symbol mit der linken unteren Ecke bei
(x, y); ``Icon`` ist dasselbe als Flowable, ``Badge`` setzt es in ein abgerundetes, getöntes Feld.
"""
from __future__ import annotations

from reportlab.lib import colors
from reportlab.platypus import Flowable

# Formen: ("l", x1, y1, x2, y2) Linie · ("c", cx, cy, r) Kreis · ("d", cx, cy, r) gefüllter Punkt
#         ("r", x, y, w, h, radius) Rechteck · ("p", [x1, y1, x2, y2, …], geschlossen) Linienzug
#         ("a", cx, cy, r, start, extent) Bogen (Grad, gegen den Uhrzeigersinn wie in PDF)
ICONS: dict[str, list[tuple]] = {
    "info": [("c", 12, 12, 10), ("l", 12, 16, 12, 11), ("d", 12, 7.6, 1.1)],
    "alert": [("p", [12, 3, 22, 20.5, 2, 20.5], True), ("l", 12, 9.5, 12, 14), ("d", 12, 17.2, 1.1)],
    "alert-circle": [("c", 12, 12, 10), ("l", 12, 7, 12, 12.6), ("d", 12, 16.4, 1.1)],
    "check": [("c", 12, 12, 10), ("p", [7.5, 12.3, 10.6, 15.4, 16.6, 9], False)],
    "x": [("c", 12, 12, 10), ("l", 8.8, 8.8, 15.2, 15.2), ("l", 15.2, 8.8, 8.8, 15.2)],
    "external": [("p", [14, 3, 21, 3, 21, 10], False), ("l", 10.5, 13.5, 21, 3),
                 ("p", [18, 14, 18, 20, 4, 20, 4, 6, 10, 6], False)],
    "link": [("a", 8, 12, 4.6, 90, 180), ("l", 8, 7.4, 11, 7.4), ("l", 8, 16.6, 11, 16.6),
             ("a", 16, 12, 4.6, -90, 180), ("l", 13, 7.4, 16, 7.4), ("l", 13, 16.6, 16, 16.6), ("l", 8.5, 12, 15.5, 12)],
    "search": [("c", 10.5, 10.5, 7), ("l", 15.6, 15.6, 21, 21)],
    "building": [("r", 4, 3, 11, 18, 1), ("p", [15, 9, 20, 9, 20, 21], False), ("l", 2.5, 21, 21.5, 21),
                 ("l", 7.5, 7.5, 7.5, 7.6), ("l", 11.5, 7.5, 11.5, 7.6), ("l", 7.5, 11.5, 7.5, 11.6),
                 ("l", 11.5, 11.5, 11.5, 11.6), ("r", 8, 16, 3, 5, 0)],
    "person": [("c", 12, 8, 4.2), ("a", 12, 21.5, 7.6, 0, 180)],
    "users": [("c", 9, 8.5, 3.6), ("a", 9, 21, 6.4, 0, 180), ("a", 16.5, 8.5, 3.2, -90, 180),
              ("p", [17.5, 14.7, 20.5, 16.5, 21.5, 20.5], False)],
    "globe": [("c", 12, 12, 10), ("l", 2, 12, 22, 12), ("p", [12, 2, 15.6, 7, 15.6, 17, 12, 22], False),
              ("p", [12, 2, 8.4, 7, 8.4, 17, 12, 22], False)],
    "file": [("p", [14, 2.5, 5, 2.5, 5, 21.5, 19, 21.5, 19, 7.5, 14, 2.5], True), ("p", [14, 2.5, 14, 7.5, 19, 7.5], False),
             ("l", 8.5, 12.5, 15.5, 12.5), ("l", 8.5, 16.5, 15.5, 16.5)],
    "shield": [("p", [12, 2.5, 20, 5.5, 20, 11.5, 12, 21.5, 4, 11.5, 4, 5.5], True), ("p", [8.6, 11.8, 11, 14.2, 15.6, 9.4], False)],
    "pin": [("p", [12, 21.5, 5.4, 13.4, 5.4, 9.4, 7.2, 5, 12, 2.6, 16.8, 5, 18.6, 9.4, 18.6, 13.4], True), ("c", 12, 9.6, 2.8)],
    "briefcase": [("r", 3, 7, 18, 13, 2), ("p", [9, 7, 9, 4.2, 15, 4.2, 15, 7], False), ("l", 3, 12.5, 21, 12.5)],
    "news": [("r", 3, 4, 18, 16, 1.5), ("l", 7, 8.5, 17, 8.5), ("l", 7, 12.5, 11.5, 12.5), ("l", 7, 16, 11.5, 16),
             ("r", 13.5, 12, 3.5, 4, 0)],
    "register": [("p", [12, 2.5, 21, 7, 3, 7], True), ("l", 5.5, 10, 5.5, 18), ("l", 10, 10, 10, 18),
                 ("l", 14, 10, 14, 18), ("l", 18.5, 10, 18.5, 18), ("l", 3, 21, 21, 21)],
    "landmark": [("p", [12, 2.5, 21, 7, 3, 7], True), ("l", 5.5, 10, 5.5, 18), ("l", 10, 10, 10, 18),
                 ("l", 14, 10, 14, 18), ("l", 18.5, 10, 18.5, 18), ("l", 3, 21, 21, 21)],
    "image": [("r", 3, 4, 18, 16, 2), ("c", 9, 9.5, 1.8), ("p", [3.5, 18, 9.5, 12.5, 13.5, 16, 16, 13.5, 20.5, 18], False)],
    "spark": [("p", [12, 2.5, 13.8, 10.2, 21.5, 12, 13.8, 13.8, 12, 21.5, 10.2, 13.8, 2.5, 12, 10.2, 10.2], True)],
    "clock": [("c", 12, 12, 10), ("p", [12, 6.5, 12, 12, 15.8, 14], False)],
    "mail": [("r", 2.5, 5, 19, 14, 2), ("p", [3, 6, 12, 13, 21, 6], False)],
    "book": [("p", [4, 4, 10, 4, 12, 6, 12, 21, 10, 19.5, 4, 19.5], True), ("p", [20, 4, 14, 4, 12, 6, 12, 21, 14, 19.5, 20, 19.5], True)],
    "list": [("l", 8.5, 6, 21, 6), ("l", 8.5, 12, 21, 12), ("l", 8.5, 18, 21, 18), ("d", 4, 6, 1.2), ("d", 4, 12, 1.2),
             ("d", 4, 18, 1.2)],
    "map": [("p", [2.5, 6, 8.5, 3.5, 15.5, 6.5, 21.5, 4, 21.5, 18, 15.5, 20.5, 8.5, 17.5, 2.5, 20], True),
            ("l", 8.5, 3.5, 8.5, 17.5), ("l", 15.5, 6.5, 15.5, 20.5)],
    "chart": [("l", 3, 21, 21, 21), ("r", 5, 12, 3.4, 9, 0.6), ("r", 10.3, 6, 3.4, 15, 0.6), ("r", 15.6, 15, 3.4, 6, 0.6)],
    "key": [("c", 7.5, 15.5, 4.5), ("l", 10.8, 12.2, 20.5, 2.5), ("l", 16, 7, 18.8, 9.8), ("l", 18.5, 4.5, 21, 7)],
    "graph": [("c", 6, 6, 2.6), ("c", 18, 7.5, 2.6), ("c", 11, 18, 2.6), ("l", 8.4, 6.5, 15.4, 7.2),
              ("l", 7.2, 8.4, 9.8, 15.6), ("l", 16.6, 9.8, 12.6, 15.8)],
    "flag": [("l", 5, 21.5, 5, 3), ("p", [5, 3.5, 18.5, 3.5, 15.5, 8.5, 18.5, 13.5, 5, 13.5], False)],
}

# Symbol je Bereich oder Fundart – damit gleiche Dinge im ganzen Bericht gleich aussehen
AREA_ICON = {
    "Handelsregister": "register", "Register": "register", "Sanktionen": "shield", "Sanktionslisten": "shield",
    "Impressum": "file", "Website": "globe", "Domain": "globe", "Domains": "globe", "E-Mail": "mail",
    "Social Media": "users", "Presse": "news", "Bilder": "image", "Standort": "pin", "Firmensitz": "pin",
    "Ausschreibungen": "briefcase", "Stellenanzeigen": "briefcase", "KI-Ermittler": "search", "Finanzen": "chart",
    "Datenlecks": "key", "Querverbindungen": "graph", "Quellenabgleich": "list", "Wikidata": "book",
    "rolle": "briefcase", "stelle": "briefcase", "veroeffentlichung": "file", "ehrenamt": "users",
    "presse": "news", "sonstiges": "info", "wissenschaft": "book",
}


def icon_for(area: str, fallback: str = "info") -> str:
    return AREA_ICON.get(area or "", fallback)


def draw(c, name: str, x: float, y: float, size: float, color: colors.Color, weight: float = 2.0) -> None:
    """Zeichnet ein Symbol in ein Quadrat der Kantenlänge ``size`` mit der linken unteren Ecke bei (x, y)."""
    shapes = ICONS.get(name) or ICONS["info"]
    k = size / 24.0

    def X(v: float) -> float:
        return x + v * k

    def Y(v: float) -> float:
        return y + (24 - v) * k

    c.saveState()
    c.setStrokeColor(color)
    c.setFillColor(color)
    c.setLineWidth(max(0.45, weight * k))
    c.setLineCap(1)
    c.setLineJoin(1)
    for shape in shapes:
        kind = shape[0]
        if kind == "l":
            c.line(X(shape[1]), Y(shape[2]), X(shape[3]), Y(shape[4]))
        elif kind == "c":
            c.circle(X(shape[1]), Y(shape[2]), shape[3] * k, stroke=1, fill=0)
        elif kind == "d":
            c.circle(X(shape[1]), Y(shape[2]), shape[3] * k, stroke=0, fill=1)
        elif kind == "r":
            _x, _y, w, h, r = shape[1:]
            c.roundRect(X(_x), Y(_y + h), w * k, h * k, r * k, stroke=1, fill=0)
        elif kind == "p":
            pts, closed = shape[1], shape[2]
            path = c.beginPath()
            path.moveTo(X(pts[0]), Y(pts[1]))
            for i in range(2, len(pts), 2):
                path.lineTo(X(pts[i]), Y(pts[i + 1]))
            if closed:
                path.close()
            c.drawPath(path, stroke=1, fill=0)
        elif kind == "a":
            cx, cy, r, start, extent = shape[1:]
            if extent:
                c.arc(X(cx - r), Y(cy + r), X(cx + r), Y(cy - r), start, extent)
    c.restoreState()


class Icon(Flowable):
    """Ein Symbol als Flowable (z. B. in Tabellenzellen)."""

    def __init__(self, name: str, size: float, color: colors.Color, weight: float = 2.0):
        super().__init__()
        self.name, self.size, self.color, self.weight = name, size, color, weight
        self.width = self.height = size

    def wrap(self, avail_w, avail_h):
        return self.size, self.size

    def draw(self):
        draw(self.canv, self.name, 0, 0, self.size, self.color, self.weight)


class Badge(Flowable):
    """Symbol in einem abgerundeten, zart getönten Feld – Erkennungszeichen für Kapitel und Fundkarten."""

    def __init__(self, name: str, size: float, color: colors.Color, fill: colors.Color | None = None,
                 ratio: float = 0.56):
        super().__init__()
        self.name, self.size, self.color, self.fill, self.ratio = name, size, color, fill, ratio
        self.width = self.height = size

    def wrap(self, avail_w, avail_h):
        return self.size, self.size

    def draw(self):
        c = self.canv
        fill = self.fill or colors.Color(1 - (1 - self.color.red) * 0.12, 1 - (1 - self.color.green) * 0.12,
                                         1 - (1 - self.color.blue) * 0.12)
        c.setFillColor(fill)
        c.roundRect(0, 0, self.size, self.size, self.size * 0.28, stroke=0, fill=1)
        inner = self.size * self.ratio
        draw(c, self.name, (self.size - inner) / 2, (self.size - inner) / 2, inner, self.color, 2.1)
