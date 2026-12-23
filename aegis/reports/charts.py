"""Diagramme für den Druck: dieselben Daten wie in der Oberfläche, als Vektorgrafik in der Berichtsschrift.

Regeln (wie in aegis/agent/charts.py): schlanke Marken mit abgerundetem Datenende, 2 pt Abstand zwischen
Flächen, zurückhaltende Achsen und Raster, Werte direkt an den Marken (nicht an jedem Punkt, wenn es zu
viele sind), feste Farbreihenfolge, ab zwei Reihen immer eine Legende. Der Titel steht in der Abbildungs-
unterschrift („Abb. n“), nicht in der Grafik.
"""
from __future__ import annotations

from reportlab.graphics.shapes import Circle, Drawing, Line, Path, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics

from .. import servertext
from ..agent.charts import _nice_scale, fmt
from .design import CONTENT_W, INK, INK_2, INK_3, LINE, LINE_2, SANS, SANS_MED, SERIES, WHITE, plain, shorten

FONT = 6.8


def _color(index: int) -> colors.Color:
    return colors.HexColor(SERIES[index % len(SERIES)])


def compact(value: float) -> str:
    """Achsen- und Wertebeschriftung ohne Einheit (die steht über der Achse)."""
    size = abs(value)
    if size >= 1_000_000:
        text = fmt(value / 1_000_000) + servertext.translate(" Mio.")
    elif size >= 10_000:
        text = fmt(value / 1000) + servertext.translate(" Tsd.")
    else:
        text = fmt(value)
    return text


def _bar(x: float, y: float, w: float, h: float, color, end: str = "top", r: float = 1.6) -> Path:
    """Rechteck mit abgerundetem Datenende (oben/unten/rechts/links), gerade an der Grundlinie."""
    r = max(0.0, min(r, abs(w) / 2, abs(h) / 2))
    path = Path(fillColor=color, strokeColor=None)
    if end == "top":
        path.moveTo(x, y)
        path.lineTo(x, y + h - r)
        path.curveTo(x, y + h, x, y + h, x + r, y + h)
        path.lineTo(x + w - r, y + h)
        path.curveTo(x + w, y + h, x + w, y + h, x + w, y + h - r)
        path.lineTo(x + w, y)
    elif end == "bottom":
        path.moveTo(x, y + h)
        path.lineTo(x, y + r)
        path.curveTo(x, y, x, y, x + r, y)
        path.lineTo(x + w - r, y)
        path.curveTo(x + w, y, x + w, y, x + w, y + r)
        path.lineTo(x + w, y + h)
    elif end == "right":
        path.moveTo(x, y)
        path.lineTo(x + w - r, y)
        path.curveTo(x + w, y, x + w, y, x + w, y + r)
        path.lineTo(x + w, y + h - r)
        path.curveTo(x + w, y + h, x + w, y + h, x + w - r, y + h)
        path.lineTo(x, y + h)
    else:  # links
        path.moveTo(x + w, y)
        path.lineTo(x + r, y)
        path.curveTo(x, y, x, y, x, y + r)
        path.lineTo(x, y + h - r)
        path.curveTo(x, y + h, x, y + h, x + r, y + h)
        path.lineTo(x + w, y + h)
    path.closePath()
    return path


def _legend(d: Drawing, names: list[str], y: float, x: float = 0.0) -> None:
    for i, name in enumerate(names):
        d.add(Rect(x, y, 2.4 * mm, 2.4 * mm, fillColor=_color(i), strokeColor=None))
        text = shorten(name, SANS, FONT, 50 * mm)
        d.add(String(x + 3.4 * mm, y + 0.35 * mm, text, fontName=SANS, fontSize=FONT, fillColor=INK_2))
        x += 3.4 * mm + pdfmetrics.stringWidth(text, SANS, FONT) + 5 * mm


def _y_axis(d: Drawing, low: float, high: float, step: float, left: float, right: float, bottom: float,
            top: float, unit: str) -> callable:
    def y_of(v: float) -> float:
        return bottom + (v - low) / ((high - low) or 1) * (top - bottom)
    value = low
    while value <= high + step / 1000:
        y = y_of(value)
        d.add(Line(left, y, right, y, strokeColor=LINE_2 if abs(value) > 1e-9 else INK_3,
                   strokeWidth=0.4 if abs(value) > 1e-9 else 0.6))
        d.add(String(left - 1.8 * mm, y - 2.2, compact(value), fontName=SANS, fontSize=6.4, fillColor=INK_3,
                     textAnchor="end"))
        value += step
    if unit:
        d.add(String(left - 1.8 * mm, top + 3.6 * mm, plain(unit), fontName=SANS_MED, fontSize=6.4, fillColor=INK_3,
                     textAnchor="end"))
    return y_of


def _x_labels(d: Drawing, labels: list[str], centers: list[float], band: float, y: float) -> None:
    widest = max(pdfmetrics.stringWidth(plain(label), SANS, 6.6) for label in labels)
    every = 1
    while widest + 2 * mm > band * every and every < len(labels):
        every += 1
    for i, (label, x) in enumerate(zip(labels, centers)):
        if i % every == 0 or i == len(labels) - 1 and every == 1:
            d.add(String(x, y, shorten(label, SANS, 6.6, band * every - 1 * mm), fontName=SANS, fontSize=6.6,
                         fillColor=INK_2, textAnchor="middle"))


def columns(spec: dict, width: float, height: float) -> Drawing:
    series, labels, unit = spec["series"], spec["labels"], spec.get("unit", "")
    d = Drawing(width, height)
    legend = len(series) > 1
    top = height - (9 * mm if legend else 6 * mm)
    if legend:
        _legend(d, [s["name"] for s in series], height - 3 * mm)
    values = [v for s in series for v in s["values"]]
    low, high, step = _nice_scale(min(0.0, min(values)), max(0.0, max(values)))
    left = max(pdfmetrics.stringWidth(compact(v), SANS, 6.4) for v in (low, high)) + 3 * mm
    bottom, right = 7 * mm, width
    y_of = _y_axis(d, low, high, step, left, right, bottom, top, unit)
    band = (right - left) / len(labels)
    group = min(band * 0.62, len(series) * 9 * mm)
    bar_w = (group - (len(series) - 1) * 0.8) / len(series)
    show_values = len(series) == 1 and len(labels) <= 16
    centers = []
    for i in range(len(labels)):
        center = left + band * (i + 0.5)
        centers.append(center)
        for k, s in enumerate(series):
            value = s["values"][i]
            x = center - group / 2 + k * (bar_w + 0.8)
            y0, y1 = y_of(0), y_of(value)
            if abs(y1 - y0) < 0.3:
                continue
            d.add(_bar(x, min(y0, y1), bar_w, abs(y1 - y0), _color(k), "top" if value >= 0 else "bottom"))
            if show_values:
                ty = y1 + 1.4 * mm if value >= 0 else y1 - 3.2 * mm
                d.add(String(x + bar_w / 2, ty, compact(value), fontName=SANS, fontSize=6.4, fillColor=INK,
                             textAnchor="middle"))
    _x_labels(d, labels, centers, band, 2.4 * mm)
    return d


def lines(spec: dict, width: float, height: float) -> Drawing:
    series, labels, unit = spec["series"], spec["labels"], spec.get("unit", "")
    d = Drawing(width, height)
    legend = len(series) > 1
    top = height - (9 * mm if legend else 6 * mm)
    if legend:
        _legend(d, [s["name"] for s in series], height - 3 * mm)
    values = [v for s in series for v in s["values"]]
    low, high, step = _nice_scale(min(0.0, min(values)), max(values))
    left = max(pdfmetrics.stringWidth(compact(v), SANS, 6.4) for v in (low, high)) + 3 * mm
    right_pad = 12 * mm if len(series) <= 4 else 2 * mm
    bottom, right = 7 * mm, width - right_pad
    y_of = _y_axis(d, low, high, step, left, right, bottom, top, unit)
    n = len(labels)
    xs = [left + (right - left) * (i / max(n - 1, 1)) if n > 1 else (left + right) / 2 for i in range(n)]
    for k, s in enumerate(series):
        points = []
        for x, v in zip(xs, s["values"]):
            points += [x, y_of(v)]
        d.add(PolyLine(points, strokeColor=_color(k), strokeWidth=1.4, strokeLineJoin=1, strokeLineCap=1))
        if n <= 24:
            for x, v in zip(xs, s["values"]):
                d.add(Circle(x, y_of(v), 1.5, fillColor=_color(k), strokeColor=WHITE, strokeWidth=0.8))
        if len(series) <= 4:
            d.add(String(xs[-1] + 2 * mm, y_of(s["values"][-1]) - 2.2, compact(s["values"][-1]), fontName=SANS,
                         fontSize=6.4, fillColor=INK, textAnchor="start"))
    band = (right - left) / max(n - 1, 1)
    _x_labels(d, labels, xs, band, 2.4 * mm)
    return d


def bars(spec: dict, width: float, height: float | None = None) -> Drawing:
    labels, values, unit = spec["labels"], spec["series"][0]["values"], spec.get("unit", "")
    row, thick = 5.6 * mm, 3.2 * mm
    label_w = min(width * 0.38, max(pdfmetrics.stringWidth(plain(label), SANS, 7.2) for label in labels) + 3 * mm)
    value_w = max(pdfmetrics.stringWidth(fmt(v, unit), SANS, 6.8) for v in values) + 3 * mm
    h = row * len(labels) + 2 * mm
    d = Drawing(width, h)
    left, right = label_w, width - value_w
    low, high = min(0.0, min(values)), max(0.0, max(values))
    span = (high - low) or 1.0
    zero = left + (0 - low) / span * (right - left)
    for i, (label, value) in enumerate(zip(labels, values)):
        y = h - (i + 1) * row
        d.add(String(left - 2 * mm, y + (row - 2.4) / 2, shorten(label, SANS, 7.2, label_w - 3 * mm), fontName=SANS,
                     fontSize=7.2, fillColor=INK_2, textAnchor="end"))
        length = abs(value) / span * (right - left)
        x = zero if value >= 0 else zero - length
        if length >= 0.3:
            d.add(_bar(x, y + (row - thick) / 2, length, thick, _color(0), "right" if value >= 0 else "left"))
        tx = x + length + 1.6 * mm if value >= 0 else x - 1.6 * mm
        d.add(String(tx, y + (row - 2.4) / 2, fmt(value, unit), fontName=SANS, fontSize=6.8, fillColor=INK,
                     textAnchor="start" if value >= 0 else "end"))
    d.add(Line(zero, 0, zero, h, strokeColor=LINE, strokeWidth=0.5))
    return d


def shares(spec: dict, width: float, height: float | None = None) -> Drawing:
    pairs = sorted(zip(spec["labels"], spec["series"][0]["values"]), key=lambda pair: -pair[1])
    pairs = [pair for pair in pairs if pair[1] > 0]
    parts = [(label, value, _color(i)) for i, (label, value) in enumerate(pairs[:6])]
    if len(pairs) > 7:
        parts.append(("Sonstige", sum(v for _, v in pairs[6:]), colors.HexColor("#a3a29b")))
    elif len(pairs) == 7:
        parts.append((pairs[6][0], pairs[6][1], _color(6)))
    total = sum(v for _, v, _ in parts) or 1
    columns_n = 2 if len(parts) > 3 else 1
    rows = (len(parts) + columns_n - 1) // columns_n
    bar_h = 6 * mm
    h = bar_h + 5 * mm + rows * 5 * mm
    d = Drawing(width, h)
    x = 0.0
    usable = width - 0.8 * (len(parts) - 1)
    for i, (label, value, color) in enumerate(parts):
        seg = max(usable * value / total, 1.0)
        end = "left" if i == 0 else "right" if i == len(parts) - 1 else None
        if end and len(parts) > 1:
            d.add(_bar(x, h - bar_h, seg, bar_h, color, end))
        else:
            d.add(Rect(x, h - bar_h, seg, bar_h, rx=1.6 if len(parts) == 1 else 0, fillColor=color, strokeColor=None))
        share = f"{fmt(value / total * 100)} %"
        if pdfmetrics.stringWidth(share, SANS_MED, 6.8) + 3 * mm < seg:
            d.add(String(x + seg / 2, h - bar_h / 2 - 2.3, share, fontName=SANS_MED, fontSize=6.8,
                         fillColor=WHITE if i in (0, 1, 5, 6) else INK, textAnchor="middle"))
        x += seg + 0.8
    col_w = width / columns_n
    for i, (label, value, color) in enumerate(parts):
        cx = (i % columns_n) * col_w
        cy = h - bar_h - 5.5 * mm - (i // columns_n) * 5 * mm
        d.add(Rect(cx, cy, 2.4 * mm, 2.4 * mm, fillColor=color, strokeColor=None))
        d.add(String(cx + 3.4 * mm, cy + 0.35 * mm, shorten(label, SANS, 7, col_w - 38 * mm), fontName=SANS,
                     fontSize=7, fillColor=INK))
        d.add(String(cx + col_w - 4 * mm, cy + 0.35 * mm, f"{fmt(value, spec.get('unit', ''))} · "
                     f"{fmt(value / total * 100)} %", fontName=SANS, fontSize=7, fillColor=INK_2, textAnchor="end"))
    return d


def draw(spec: dict, width: float = CONTENT_W, height: float | None = None) -> Drawing:
    """Ein Diagramm aus einer geprüften Spezifikation (aegis.agent.charts.normalize)."""
    kind = spec.get("type")
    if kind == "balken":
        return bars(spec, width)
    if kind == "anteile":
        return shares(spec, width)
    height = height or max(38 * mm, min(62 * mm, width * 0.5))
    if kind == "linie":
        return lines(spec, width, height)
    return columns(spec, width, height)
