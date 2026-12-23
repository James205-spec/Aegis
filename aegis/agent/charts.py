"""Diagramme aus Zahlen: ein Layout, zwei Ausgaben (SVG für die Oberfläche, PNG als Datei).

Die Gestaltung folgt festen Regeln: schlanke Marken, abgerundete Datenenden, 2 px Abstand
zwischen angrenzenden Flächen, zurückhaltende Achsen, Beschriftung direkt an den Marken
und eine feste Farbreihenfolge (dieselbe geprüfte Palette wie in der Kontextanzeige).
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

from .. import servertext

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

TYPES = {"balken": "Balken", "saeulen": "Säulen", "linie": "Linie", "anteile": "Anteile"}
_TYPE_ALIASES = {"bar": "balken", "bars": "balken", "column": "saeulen", "columns": "saeulen", "säulen": "saeulen",
                 "line": "linie", "linien": "linie", "pie": "anteile", "kreis": "anteile", "torte": "anteile",
                 "donut": "anteile", "share": "anteile"}
# Helle Variante für eigenständige Dateien; in der Oberfläche überschreiben CSS-Variablen diese Werte.
COLORS = {
    "s1": "#2a78d6", "s2": "#eb6834", "s3": "#1baf7a", "s4": "#eda100", "s5": "#e87ba4", "s6": "#008300",
    "s7": "#6250d6", "other": "#a3a29b", "surface": "#fcfcfb", "grid": "#e4e3de", "text": "#0b0b0b",
    "text2": "#52514e", "text3": "#7b7a74", "white": "#ffffff", "ink": "#0b0b0b",
}
_DARK_INK_ON = {"s3", "s4", "s5", "other"}  # helle Flächen bekommen dunkle Schrift
WIDTH = 720
MAX_SERIES = 7


class ChartError(Exception):
    pass


@dataclass
class Scene:
    width: int
    height: int
    items: list[dict] = field(default_factory=list)

    def add(self, kind: str, **props) -> None:
        self.items.append({"kind": kind, **props})


def fmt(value: float, unit: str = "") -> str:
    """Zahl in der Schreibweise der Sprache (1.234,5 oder 1,234.5), höchstens zwei Nachkommastellen."""
    rounded = round(float(value), 2)
    text = f"{rounded:,.2f}".rstrip("0").rstrip(".") if rounded != int(rounded) else f"{int(rounded):,}"
    if servertext.LANG.get() == servertext.SOURCE:
        text = text.replace(",", " ").replace(".", ",").replace(" ", ".")
    return f"{text} {unit}".strip() if unit else text


def _compact(value: float) -> str:
    size = abs(value)
    if size >= 1_000_000:
        return fmt(value / 1_000_000) + servertext.translate(" Mio.")
    if size >= 10_000:
        return fmt(value / 1000) + servertext.translate(" Tsd.")
    return fmt(value)


def _text_width(text: str, size: float) -> float:
    return len(text) * size * 0.56


def _fit(text: str, size: float, width: float) -> str:
    if _text_width(text, size) <= width:
        return text
    keep = max(1, int(width / (size * 0.56)) - 1)
    return text[:keep].rstrip() + "…"


def _nice_scale(low: float, high: float, ticks: int = 4) -> tuple[float, float, float]:
    """Runde Achsengrenzen und Schrittweite."""
    if high == low:
        high = low + 1
    span = high - low
    raw = span / ticks
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    return math.floor(low / step) * step, math.ceil(high / step) * step, step


def normalize(title: str, chart_type: str, labels: list, series: list, unit: str = "") -> dict:
    """Prüft und bereinigt die Eingaben. Wirft ``ChartError`` mit verständlicher Meldung."""
    kind = _TYPE_ALIASES.get(str(chart_type).strip().lower(), str(chart_type).strip().lower())
    if kind not in TYPES:
        raise ChartError(f"Diagrammtyp unbekannt. Möglich: {', '.join(TYPES)}")
    labels = [str(label).strip()[:60] for label in labels or []]
    if not labels:
        raise ChartError("Es fehlen die Beschriftungen (labels).")
    if len(labels) > 40:
        raise ChartError("Höchstens 40 Werte je Diagramm.")
    clean = []
    for index, item in enumerate(series or []):
        if not isinstance(item, dict):
            raise ChartError("Jede Datenreihe braucht name und values.")
        values = item.get("values") or item.get("werte") or []
        try:
            numbers = [float(str(v).replace(",", ".")) if not isinstance(v, (int, float)) else float(v)
                       for v in values]
        except ValueError as exc:
            raise ChartError("Die Werte müssen Zahlen sein.") from exc
        if len(numbers) != len(labels):
            raise ChartError(f"Datenreihe {index + 1} hat {len(numbers)} Werte, es gibt aber {len(labels)} "
                             "Beschriftungen.")
        if any(math.isnan(n) or math.isinf(n) for n in numbers):
            raise ChartError("Die Werte müssen endliche Zahlen sein.")
        clean.append({"name": str(item.get("name") or f"Reihe {index + 1}").strip()[:40], "values": numbers})
    if not clean:
        raise ChartError("Es fehlt mindestens eine Datenreihe (series).")
    if len(clean) > MAX_SERIES:
        raise ChartError(f"Höchstens {MAX_SERIES} Datenreihen – bitte zusammenfassen oder aufteilen.")
    if kind in ("balken", "anteile") and len(clean) > 1:
        kind = "saeulen"  # mehrere Reihen lassen sich nur gruppiert vergleichen
    if kind == "saeulen" and len(clean) > 4:
        kind = "linie"
    if kind == "anteile" and any(v < 0 for v in clean[0]["values"]):
        raise ChartError("Anteile lassen sich nur aus positiven Werten bilden.")
    if kind == "anteile" and sum(clean[0]["values"]) <= 0:
        raise ChartError("Die Summe der Werte ist null.")
    return {"title": str(title or "Diagramm").strip()[:120], "type": kind, "labels": labels, "series": clean,
            "unit": str(unit or "").strip()[:12]}


# --- Layout ------------------------------------------------------------------
def _header(scene: Scene, spec: dict, legend: bool) -> float:
    scene.add("text", x=24, y=34, text=_fit(spec["title"], 17, WIDTH - 48), size=17, color="text", weight=600)
    y = 52.0
    if legend:
        x = 24.0
        for index, item in enumerate(spec["series"]):
            label = _fit(item["name"], 12.5, 180)
            width = 18 + _text_width(label, 12.5) + 18
            if x + width > WIDTH - 24:
                x, y = 24.0, y + 20
            scene.add("rect", x=x, y=y - 9, w=10, h=10, r=3, color=f"s{index + 1}")
            scene.add("text", x=x + 16, y=y, text=label, size=12.5, color="text2")
            x += width
        y += 16
    return y + 6


def _layout_bars(spec: dict) -> Scene:
    values = spec["series"][0]["values"]
    labels = spec["labels"]
    row, thick = 32, 18
    label_w = min(230.0, max(_text_width(label, 13) for label in labels) + 14)
    value_w = max(_text_width(fmt(v, spec["unit"]), 12.5) for v in values) + 12
    scene = Scene(WIDTH, 0)
    top = _header(scene, spec, False)
    left, right = 24 + label_w, WIDTH - 24 - value_w
    low, high = min(0.0, min(values)), max(0.0, max(values))
    span = (high - low) or 1.0
    zero = left + (0 - low) / span * (right - left)
    if low < 0:
        zero = max(zero, left + value_w)
    for index, (label, value) in enumerate(zip(labels, values)):
        y = top + index * row
        scene.add("text", x=left - 12, y=y + row / 2 + 4.5, text=_fit(label, 13, label_w - 14), size=13,
                  color="text2", anchor="end")
        length = abs(value) / span * (right - left)
        x = zero if value >= 0 else zero - length
        tip = f"{label}: {fmt(value, spec['unit'])}"
        scene.add("bar", x=x, y=y + (row - thick) / 2, w=max(length, 1.5), h=thick, r=4, color="s1",
                  end="right" if value >= 0 else "left", tip=tip)
        scene.add("text", x=(x + length + 8) if value >= 0 else (x - 8), y=y + row / 2 + 4.5,
                  text=fmt(value, spec["unit"]), size=12.5, color="text", anchor="start" if value >= 0 else "end")
    bottom = top + len(labels) * row
    scene.add("line", x1=zero, y1=top, x2=zero, y2=bottom, color="grid", width=1)
    scene.height = int(bottom + 20)
    return scene


def _axes(scene: Scene, spec: dict, top: float, include_zero: bool) -> tuple[float, float, float, float, float, float]:
    values = [v for item in spec["series"] for v in item["values"]]
    low, high = min(values), max(values)
    if include_zero or (low >= 0 and low < 0.5 * high):
        low = min(0.0, low)
    if include_zero:
        high = max(0.0, high)
    low, high, step = _nice_scale(low, high)
    ticks = [low + i * step for i in range(int(round((high - low) / step)) + 1)]
    tick_w = max(_text_width(_compact(t), 11.5) for t in ticks) + 10
    left, right, bottom = 24 + tick_w, WIDTH - 24.0, top + 250
    for tick in ticks:
        y = bottom - (tick - low) / (high - low) * (bottom - top)
        scene.add("line", x1=left, y1=y, x2=right, y2=y, color="grid", width=1)
        scene.add("text", x=left - 8, y=y + 4, text=_compact(tick), size=11.5, color="text3", anchor="end")
    if spec["unit"]:
        scene.add("text", x=left, y=top - 10, text=spec["unit"], size=11.5, color="text3")
    return left, right, top, bottom, low, high


def _x_labels(scene: Scene, labels: list[str], centers: list[float], band: float, y: float) -> None:
    longest = max(_text_width(label, 11.5) for label in labels)
    every = max(1, math.ceil((min(longest, 90) + 10) / band))
    for index, (label, x) in enumerate(zip(labels, centers)):
        if index % every == 0:
            scene.add("text", x=x, y=y, text=_fit(label, 11.5, max(band * every - 8, 40)), size=11.5,
                      color="text2", anchor="middle")


def _layout_columns(spec: dict) -> Scene:
    scene = Scene(WIDTH, 0)
    series, labels = spec["series"], spec["labels"]
    top = _header(scene, spec, len(series) > 1) + 16
    left, right, top, bottom, low, high = _axes(scene, spec, top, True)
    band = (right - left) / len(labels)
    thick = max(3.0, min(24.0, (band * 0.72) / len(series) - 2))
    group = len(series) * thick + (len(series) - 1) * 2
    zero = bottom - (0 - low) / (high - low) * (bottom - top)
    centers = []
    for index, label in enumerate(labels):
        center = left + band * (index + 0.5)
        centers.append(center)
        for s_index, item in enumerate(series):
            value = item["values"][index]
            height = abs(value) / (high - low) * (bottom - top)
            x = center - group / 2 + s_index * (thick + 2)
            name = f"{item['name']} · " if len(series) > 1 else ""
            scene.add("bar", x=x, y=zero - height if value >= 0 else zero, w=thick, h=max(height, 1.5), r=4,
                      color=f"s{s_index + 1}", end="top" if value >= 0 else "bottom",
                      tip=f"{name}{label}: {fmt(value, spec['unit'])}")
            if len(series) == 1 and len(labels) <= 12:
                scene.add("text", x=center, y=(zero - height - 7) if value >= 0 else (zero + height + 15),
                          text=fmt(value), size=11.5, color="text", anchor="middle")
    scene.add("line", x1=left, y1=zero, x2=right, y2=zero, color="text3", width=1)
    _x_labels(scene, labels, centers, band, bottom + 20)
    scene.height = int(bottom + 36)
    return scene


def _layout_lines(spec: dict) -> Scene:
    scene = Scene(WIDTH, 0)
    series, labels = spec["series"], spec["labels"]
    top = _header(scene, spec, len(series) > 1) + 16
    end_labels = len(series) <= 4
    left, right, top, bottom, low, high = _axes(scene, spec, top, False)
    if end_labels:
        right -= max(_text_width(fmt(item["values"][-1]), 12) for item in series) + 14
    step = (right - left) / max(len(labels) - 1, 1)
    xs = [left + step * i if len(labels) > 1 else (left + right) / 2 for i in range(len(labels))]
    y_of = lambda value: bottom - (value - low) / (high - low) * (bottom - top)  # noqa: E731
    placed: list[float] = []
    for s_index, item in enumerate(series):
        color = f"s{s_index + 1}"
        points = [(x, y_of(v)) for x, v in zip(xs, item["values"])]
        if len(points) > 1:
            scene.add("polyline", points=points, color=color, width=2)
        name = f"{item['name']} · " if len(series) > 1 else ""
        for (x, y), label, value in zip(points, labels, item["values"]):
            scene.add("hit", cx=x, cy=y, r=9, color=color, tip=f"{name}{label}: {fmt(value, spec['unit'])}")
        x, y = points[-1]
        scene.add("dot", cx=x, cy=y, r=4, color=color)
        if end_labels and all(abs(y - other) >= 13 for other in placed):
            placed.append(y)
            scene.add("text", x=x + 10, y=y + 4, text=fmt(item["values"][-1]), size=12, color="text")
    _x_labels(scene, labels, xs, max(step, 30), bottom + 20)
    scene.height = int(bottom + 36)
    return scene


def _layout_shares(spec: dict) -> Scene:
    pairs = sorted(zip(spec["labels"], spec["series"][0]["values"]), key=lambda pair: -pair[1])
    pairs = [pair for pair in pairs if pair[1] > 0]
    parts = [(label, value, f"s{index + 1}") for index, (label, value) in enumerate(pairs[:6])]
    if len(pairs) > 7:
        parts.append(("Sonstige", sum(value for _, value in pairs[6:]), "other"))
    elif len(pairs) == 7:
        parts.append((pairs[6][0], pairs[6][1], "s7"))
    total = sum(value for _, value, _ in parts)
    scene = Scene(WIDTH, 0)
    top = _header(scene, spec, False) + 4
    left, width, height = 24.0, WIDTH - 48.0, 30.0
    usable = width - 2 * (len(parts) - 1)
    x = left
    for index, (label, value, color) in enumerate(parts):
        seg = max(usable * value / total, 2.0)
        share = f"{fmt(value / total * 100)} %"
        scene.add("bar", x=x, y=top, w=seg, h=height, r=4, color=color,
                  end="left" if index == 0 else "right" if index == len(parts) - 1 else "none",
                  both=len(parts) == 1, tip=f"{label}: {fmt(value, spec['unit'])} ({share})")
        if _text_width(share, 12) + 14 <= seg:
            scene.add("text", x=x + seg / 2, y=top + height / 2 + 4.5, text=share, size=12, anchor="middle",
                      color="ink" if color in _DARK_INK_ON else "white", weight=600)
        x += seg + 2
    y = top + height + 30
    columns = 2 if len(parts) > 3 else 1
    col_w = width / columns
    for index, (label, value, color) in enumerate(parts):
        cx = left + (index % columns) * col_w
        cy = y + (index // columns) * 26
        scene.add("rect", x=cx, y=cy - 10, w=11, h=11, r=3, color=color)
        scene.add("text", x=cx + 18, y=cy, text=_fit(label, 13, col_w - 150), size=13, color="text")
        scene.add("text", x=cx + col_w - 24, y=cy, anchor="end", size=13, color="text2",
                  text=f"{fmt(value, spec['unit'])} · {fmt(value / total * 100)} %")
    scene.height = int(y + ((len(parts) - 1) // columns) * 26 + 22)
    return scene


def layout(spec: dict) -> Scene:
    return {"balken": _layout_bars, "saeulen": _layout_columns, "linie": _layout_lines,
            "anteile": _layout_shares}[spec["type"]](spec)


# --- SVG ---------------------------------------------------------------------
def _bar_path(item: dict) -> str:
    x, y, w, h = item["x"], item["y"], item["w"], item["h"]
    r = min(item["r"], w / 2, h / 2)
    tl = tr = br = bl = 0.0
    end = item.get("end")
    if item.get("both"):
        tl = tr = br = bl = r
    elif end == "right":
        tr = br = r
    elif end == "left":
        tl = bl = r
    elif end == "top":
        tl = tr = r
    elif end == "bottom":
        bl = br = r
    return (f"M{x + tl:.1f},{y:.1f} H{x + w - tr:.1f} A{tr:.1f},{tr:.1f} 0 0 1 {x + w:.1f},{y + tr:.1f} "
            f"V{y + h - br:.1f} A{br:.1f},{br:.1f} 0 0 1 {x + w - br:.1f},{y + h:.1f} H{x + bl:.1f} "
            f"A{bl:.1f},{bl:.1f} 0 0 1 {x:.1f},{y + h - bl:.1f} V{y + tl:.1f} A{tl:.1f},{tl:.1f} 0 0 1 "
            f"{x + tl:.1f},{y:.1f} Z")


def to_svg(scene: Scene, title: str = "") -> str:
    """SVG mit festen Farben (eigenständig nutzbar) und Klassen, über die die Oberfläche das Farbschema setzt."""
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {scene.width} {scene.height}" '
           f'width="{scene.width}" height="{scene.height}" role="img" aria-label="{escape(title, quote=True)}" '
           'font-family="-apple-system, Segoe UI, Inter, Helvetica, Arial, sans-serif">',
           f'<rect class="f-surface" width="{scene.width}" height="{scene.height}" rx="14" fill="{COLORS["surface"]}"/>']
    for item in scene.items:
        kind, color = item["kind"], item.get("color", "text")
        tip = f' data-tip="{escape(item["tip"], quote=True)}"' if item.get("tip") else ""
        if kind == "text":
            anchor = {"end": "end", "middle": "middle"}.get(item.get("anchor"), "start")
            out.append(f'<text class="f-{color}" x="{item["x"]:.1f}" y="{item["y"]:.1f}" font-size="{item["size"]}" '
                       f'font-weight="{item.get("weight", 400)}" text-anchor="{anchor}" fill="{COLORS[color]}">'
                       f'{escape(item["text"])}</text>')
        elif kind == "rect":
            out.append(f'<rect class="f-{color}" x="{item["x"]:.1f}" y="{item["y"]:.1f}" width="{item["w"]:.1f}" '
                       f'height="{item["h"]:.1f}" rx="{item.get("r", 0)}" fill="{COLORS[color]}"/>')
        elif kind == "bar":
            out.append(f'<path class="mark f-{color}" d="{_bar_path(item)}" fill="{COLORS[color]}"{tip}/>')
        elif kind == "line":
            out.append(f'<line class="k-{color}" x1="{item["x1"]:.1f}" y1="{item["y1"]:.1f}" x2="{item["x2"]:.1f}" '
                       f'y2="{item["y2"]:.1f}" stroke="{COLORS[color]}" stroke-width="{item["width"]}"/>')
        elif kind == "polyline":
            points = " ".join(f"{x:.1f},{y:.1f}" for x, y in item["points"])
            out.append(f'<polyline class="k-{color}" points="{points}" fill="none" stroke="{COLORS[color]}" '
                       f'stroke-width="{item["width"]}" stroke-linejoin="round" stroke-linecap="round"/>')
        elif kind == "dot":
            out.append(f'<circle class="f-{color} k-surface" cx="{item["cx"]:.1f}" cy="{item["cy"]:.1f}" '
                       f'r="{item["r"]}" fill="{COLORS[color]}" stroke="{COLORS["surface"]}" stroke-width="2"/>')
        elif kind == "hit":
            out.append(f'<circle class="mark hit f-{color}" cx="{item["cx"]:.1f}" cy="{item["cy"]:.1f}" '
                       f'r="{item["r"]}" fill="{COLORS[color]}" fill-opacity="0"{tip}/>')
    out.append("</svg>")
    return "".join(out)


# --- PNG ---------------------------------------------------------------------
def to_png(scene: Scene, scale: int = 2) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (scene.width * scale, scene.height * scale), COLORS["surface"])
    draw = ImageDraw.Draw(image)
    fonts: dict[tuple[float, bool], ImageFont.FreeTypeFont] = {}

    def font(size: float, bold: bool = False):
        if (size, bold) not in fonts:
            name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
            fonts[(size, bold)] = ImageFont.truetype(str(FONT_DIR / name), round(size * scale * 0.94))
        return fonts[(size, bold)]

    s = lambda value: value * scale  # noqa: E731
    for item in scene.items:
        kind, color = item["kind"], COLORS[item.get("color", "text")]
        if kind == "text":
            anchor = {"end": "rs", "middle": "ms"}.get(item.get("anchor"), "ls")
            draw.text((s(item["x"]), s(item["y"])), item["text"], fill=color, anchor=anchor,
                      font=font(item["size"], item.get("weight", 400) >= 600))
        elif kind == "rect":
            draw.rounded_rectangle((s(item["x"]), s(item["y"]), s(item["x"] + item["w"]), s(item["y"] + item["h"])),
                                   radius=s(item.get("r", 0)), fill=color)
        elif kind == "bar":
            end = item.get("end")
            corners = (True, True, True, True) if item.get("both") else {
                "right": (False, True, True, False), "left": (True, False, False, True),
                "top": (True, True, False, False), "bottom": (False, False, True, True),
            }.get(end, (False, False, False, False))
            radius = s(min(item["r"], item["w"] / 2, item["h"] / 2))
            draw.rounded_rectangle((s(item["x"]), s(item["y"]), s(item["x"] + item["w"]), s(item["y"] + item["h"])),
                                   radius=radius, fill=color, corners=corners)
        elif kind == "line":
            draw.line((s(item["x1"]), s(item["y1"]), s(item["x2"]), s(item["y2"])), fill=color,
                      width=max(1, round(s(item["width"]) / 2)))
        elif kind == "polyline":
            draw.line([(s(x), s(y)) for x, y in item["points"]], fill=color, width=s(item["width"]), joint="curve")
        elif kind == "dot":
            r = s(item["r"] + 2)
            draw.ellipse((s(item["cx"]) - r, s(item["cy"]) - r, s(item["cx"]) + r, s(item["cy"]) + r),
                         fill=COLORS["surface"])
            r = s(item["r"])
            draw.ellipse((s(item["cx"]) - r, s(item["cy"]) - r, s(item["cx"]) + r, s(item["cy"]) + r), fill=color)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def table_rows(spec: dict) -> list[list[str]]:
    """Die Zahlen als Tabelle – die barrierefreie Alternative zum Diagramm."""
    head = [""] + [item["name"] for item in spec["series"]]
    return [head] + [[label] + [fmt(item["values"][i], spec["unit"]) for item in spec["series"]]
                     for i, label in enumerate(spec["labels"])]
