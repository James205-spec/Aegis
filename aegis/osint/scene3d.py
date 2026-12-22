"""Zeichnet die Standort-Szene (``geo.build_scene``) als 3D-Ansicht – für PDF-Bericht, Chat und Telegram.

Eigene, kleine Umsetzung im Stil einer Lagekarte: Gebäude werden aus ihrem Grundriss hochgezogen, von hinten nach
vorn gemalt und nach Lichteinfall schattiert; der Firmensitz ist hervorgehoben. Dieselbe Rechnung läuft in der
Oberfläche als drehbare Ansicht (``web/js/scene3d.js``). Es wird nichts nachgeladen – die Ansicht entsteht aus den
Gebäudedaten von OpenStreetMap; liegt ein amtliches Luftbild vor (``scene["ground"]``), wird es als Boden unter die
Gebäude gelegt, die Dächer nehmen seine Farben an, und Straßenfotos (``scene["pins"]``) stehen als Kamerapunkte darin.
"""
from __future__ import annotations

import io
import math

from ..agent.documents import FONT_DIR

STYLES = {
    "sensor": {"bg_top": (4, 9, 22), "bg_bottom": (10, 22, 46), "ground": (12, 26, 52), "grid": (24, 48, 92),
               "road": (38, 62, 108), "rail": (70, 86, 120), "water": (14, 62, 110), "green": (14, 58, 56),
               "wall": (40, 70, 122), "roof": (62, 100, 164), "edge": (120, 170, 255), "hq_wall": (236, 138, 28),
               "hq_roof": (255, 188, 92), "hq_edge": (255, 240, 205), "text": (165, 198, 255), "dim": (96, 128, 184),
               "accent": (79, 209, 255), "label_bg": (8, 16, 34), "fog": 0.62},
    "plan": {"bg_top": (244, 247, 252), "bg_bottom": (232, 237, 246), "ground": (224, 231, 242), "grid": (206, 216, 232),
             "road": (255, 255, 255), "rail": (150, 160, 178), "water": (176, 210, 240), "green": (200, 228, 196),
             "wall": (176, 188, 210), "roof": (214, 222, 236), "edge": (120, 134, 160), "hq_wall": (30, 86, 200),
             "hq_roof": (86, 138, 240), "hq_edge": (14, 44, 120), "text": (40, 54, 84), "dim": (110, 124, 150),
             "accent": (36, 99, 216), "label_bg": (255, 255, 255), "fog": 0.5},
}
STYLES["luftbild"] = {**STYLES["sensor"], "bg_top": (6, 10, 18), "bg_bottom": (18, 26, 38), "ground": (60, 66, 58),
                      "wall": (150, 150, 150), "roof": (170, 170, 170), "edge": (30, 34, 40), "hq_wall": (240, 128, 24),
                      "hq_roof": (255, 176, 72), "hq_edge": (255, 214, 150), "text": (226, 234, 246),
                      "dim": (170, 182, 200), "accent": (255, 186, 90), "label_bg": (12, 16, 24), "fog": 0.28}
PIN = (64, 196, 255)
LIGHT = (-0.45, -0.62, 0.64)  # Sonne aus Südwesten, schräg von oben


def _mix(a, b, t: float):
    t = max(0.0, min(1.0, t))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _signed_area(points) -> float:
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])) / 2


class Camera:
    def __init__(self, target, radius: float, azimuth: float, elevation: float, width: int, height: int,
                 fov: float = 34.0, zoom: float = 1.0):
        a, e = math.radians(azimuth), math.radians(elevation)
        dist = radius * 4.0 / zoom
        self.pos = (target[0] + dist * math.cos(e) * math.sin(a), target[1] - dist * math.cos(e) * math.cos(a),
                    target[2] + dist * math.sin(e))
        f = tuple(target[i] - self.pos[i] for i in range(3))
        n = math.sqrt(sum(c * c for c in f))
        self.f = tuple(c / n for c in f)
        r = (self.f[1], -self.f[0], 0.0)  # f × (0,0,1)
        n = math.hypot(r[0], r[1]) or 1.0
        self.r = (r[0] / n, r[1] / n, 0.0)
        self.u = (self.r[1] * self.f[2] - self.r[2] * self.f[1], self.r[2] * self.f[0] - self.r[0] * self.f[2],
                  self.r[0] * self.f[1] - self.r[1] * self.f[0])
        self.focal = width / 2 / math.tan(math.radians(fov) / 2)
        self.cx, self.cy = width / 2, height * 0.55
        self.dist = dist

    def depth(self, x: float, y: float, z: float = 0.0) -> float:
        return (x - self.pos[0]) * self.f[0] + (y - self.pos[1]) * self.f[1] + (z - self.pos[2]) * self.f[2]

    def project(self, x: float, y: float, z: float = 0.0) -> tuple[float, float]:
        v = (x - self.pos[0], y - self.pos[1], z - self.pos[2])
        depth = max(1.0, v[0] * self.f[0] + v[1] * self.f[1] + v[2] * self.f[2])
        return (self.cx + self.focal * (v[0] * self.r[0] + v[1] * self.r[1]) / depth,
                self.cy - self.focal * (v[0] * self.u[0] + v[1] * self.u[1] + v[2] * self.u[2]) / depth)

    def scale_at(self, x: float, y: float, z: float = 0.0) -> float:
        """Pixel je Meter an dieser Stelle."""
        return self.focal / max(1.0, self.depth(x, y, z))


def faces(scene: dict, camera: Camera, style: dict, colors: dict | None = None) -> list[tuple]:
    """Alle sichtbaren Wand- und Dachflächen, von hinten nach vorn sortiert: (Tiefe, Punkte, Farbe, Kante, hq, Dach,
    Gebäude). ``colors``: Dachfarbe je Gebäude (aus dem Luftbild)."""
    radius = scene.get("radius") or 200
    out = []
    bg = style["bg_bottom"]
    near, far = camera.dist - radius, camera.dist + radius
    for index, building in enumerate(scene.get("buildings") or []):
        ring = building["p"]
        cx = sum(p[0] for p in ring) / len(ring)
        cy = sum(p[1] for p in ring) / len(ring)
        if math.hypot(cx, cy) > radius:
            continue
        if _signed_area(ring) < 0:
            ring = ring[::-1]
        top, base, hq = building["h"], building.get("b", 0.0), bool(building.get("hq"))
        wall, roof = (style["hq_wall"], style["hq_roof"]) if hq else (style["wall"], style["roof"])
        if colors and index in colors and not hq:
            roof = colors[index]
            wall = _mix(roof, (40, 40, 44), 0.25)
        edge = style["hq_edge"] if hq else style["edge"]
        fog = 0.0 if hq else style["fog"] * max(0.0, min(1.0, (camera.depth(cx, cy) - near) / (far - near)))
        key = camera.depth(cx, cy, 0)
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            nx, ny = y2 - y1, x1 - x2
            length = math.hypot(nx, ny)
            if not length:
                continue
            nx, ny = nx / length, ny / length
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            if nx * (camera.pos[0] - mx) + ny * (camera.pos[1] - my) <= 0:
                continue  # Rückseite
            shade = 0.5 + 0.5 * max(0.0, nx * LIGHT[0] + ny * LIGHT[1])
            color = _mix(_mix((0, 0, 0), wall, 0.45 + 0.55 * shade), bg, fog)
            quad = [camera.project(x1, y1, base), camera.project(x2, y2, base), camera.project(x2, y2, top),
                    camera.project(x1, y1, top)]
            out.append((key + camera.depth(mx, my, 0) * 1e-4, quad, color, _mix(edge, bg, fog + 0.35), hq, False, index))
        out.append((key - 1e-3, [camera.project(x, y, top) for x, y in ring], _mix(roof, bg, fog),
                    _mix(edge, bg, fog + 0.15), hq, True, index))
    out.sort(key=lambda face: -face[0])
    return out


def homography(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> tuple[float, ...]:
    """Koeffizienten für ``Image.transform(..., PERSPECTIVE)``: bildet ``dst`` (Ausgabe) auf ``src`` (Eingabe) ab."""
    import numpy as np

    rows, rhs = [], []
    for (u, v), (x, y) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.append(v)
    return tuple(float(c) for c in np.linalg.solve(np.array(rows, float), np.array(rhs, float)))


def load_ground(scene: dict):
    """Luftbild aus ``scene["ground"]`` als PIL-Bild – oder ``None``."""
    import base64

    from PIL import Image

    ground = scene.get("ground") or {}
    try:
        raw = base64.b64decode(str(ground.get("image") or "").split(",", 1)[1])
        image = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:  # noqa: BLE001 – ohne Luftbild bleibt die Kartenansicht
        return None
    return image if ground.get("half") else None


def plane(camera: Camera, texture, half: float, z: float, size: tuple[int, int]):
    """Das Luftbild perspektivisch auf die Ebene in Höhe ``z`` gelegt (eine Homographie, da die Fläche eben ist)."""
    from PIL import Image

    w, h = texture.size
    corners = [(-half, half), (half, half), (half, -half), (-half, -half)]  # Nordwest, Nordost, Südost, Südwest
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    dst = [camera.project(x, y, z) for x, y in corners]
    return texture.transform(size, Image.PERSPECTIVE, homography(src, dst), Image.BILINEAR)


def roof_colors(scene: dict, texture, half: float) -> dict[int, tuple[int, int, int]]:
    """Mittlere Farbe des Luftbilds über jedem Grundriss – so sehen die Dächer aus wie in Wirklichkeit."""
    small = texture.resize((256, 256))
    px = small.load()
    out = {}
    for index, building in enumerate(scene.get("buildings") or []):
        ring = building["p"]
        cx, cy = sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
        u, v = (cx + half) / (2 * half) * 255, (half - cy) / (2 * half) * 255
        samples = [px[int(u + du), int(v + dv)] for du in (-1, 0, 1) for dv in (-1, 0, 1)
                   if 0 <= u + du < 256 and 0 <= v + dv < 256]
        if samples:
            out[index] = tuple(round(sum(c[i] for c in samples) / len(samples) * 1.06) for i in range(3))
    return out


def pin_shapes(camera: Camera, pin: dict, scale: int) -> dict:
    """Kamerapunkt eines Straßenfotos: Blickkegel am Boden, Stab, Kreis mit Nummer."""
    x, y = pin["x"], pin["y"]
    cone = []
    if pin.get("angle") is not None:
        a = math.radians(pin["angle"])
        cone = [camera.project(x, y)] + [camera.project(x + 34 * math.sin(a + d), y + 34 * math.cos(a + d))
                                         for d in (math.radians(-30 + i * 6) for i in range(11))]
    return {"cone": cone, "foot": camera.project(x, y), "head": camera.project(x, y, 11)}


def render(scene: dict, width: int = 1500, height: int = 940, azimuth: float = -34.0, elevation: float = 33.0,
           style: str = "sensor", title: str = "", subtitle: str = "", scale: int = 2, zoom: float = 1.0) -> bytes:
    """PNG der Szene. ``scale`` glättet die Kanten (größer zeichnen, dann verkleinern)."""
    from PIL import Image, ImageDraw, ImageFont

    st = STYLES.get(style) or STYLES["sensor"]
    W, H = width * scale, height * scale
    radius = scene.get("radius") or 200
    hq = scene.get("hq") or {}
    target = (hq.get("x", 0.0) * 0.5, hq.get("y", 0.0) * 0.5, min(hq.get("height", 0) * 0.3, 25))
    camera = Camera(target, radius, azimuth, elevation, W, H, zoom=zoom)
    texture = load_ground(scene) if style == "luftbild" else None
    half = float((scene.get("ground") or {}).get("half") or radius)

    image = Image.new("RGB", (W, H), st["bg_top"])
    draw = ImageDraw.Draw(image)
    for y in range(0, H, 4):
        draw.rectangle([0, y, W, y + 4], fill=_mix(st["bg_top"], st["bg_bottom"], y / H))

    # Boden mit allem, was darauf liegt – auf den Umkreis beschnitten
    disc = [camera.project(radius * math.cos(i / 96 * math.tau), radius * math.sin(i / 96 * math.tau)) for i in range(96)]
    ground = Image.new("RGB", (W, H), st["ground"])
    g = ImageDraw.Draw(ground)
    for area in scene.get("areas") or []:
        if len(area["p"]) >= 3:
            g.polygon([camera.project(x, y) for x, y in area["p"]], fill=st[area.get("k") if area.get("k") in st else "green"])
    step = 50
    for i in range(-int(radius // step), int(radius // step) + 1):
        reach = math.sqrt(max(0.0, radius * radius - (i * step) ** 2))
        g.line([camera.project(i * step, -reach), camera.project(i * step, reach)], fill=st["grid"], width=scale)
        g.line([camera.project(-reach, i * step), camera.project(reach, i * step)], fill=st["grid"], width=scale)
    for road in sorted(scene.get("roads") or [], key=lambda r: r["w"]):
        points = road["p"]
        color = st["water"] if road.get("water") else st["road"]
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            px = max(scale, round(road["w"] * camera.scale_at((x1 + x2) / 2, (y1 + y2) / 2)))
            a, b = camera.project(x1, y1), camera.project(x2, y2)
            g.line([a, b], fill=color, width=px)
            if px > 2 * scale:
                for cx, cy in (a, b):
                    g.ellipse([cx - px / 2, cy - px / 2, cx + px / 2, cy + px / 2], fill=color)
    for rail in scene.get("rails") or []:
        g.line([camera.project(x, y) for x, y in rail["p"]], fill=st["rail"], width=2 * scale)
    if texture is not None:  # Luftbild statt gezeichneter Karte
        ground = plane(camera, texture, half, 0.0, (W, H))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).polygon(disc, fill=255)
    image.paste(ground, (0, 0), mask)
    draw.line(disc + disc[:1], fill=_mix(st["accent"], st["bg_bottom"], 0.45), width=2 * scale)

    colors = roof_colors(scene, texture, half) if texture is not None else None
    buildings = scene.get("buildings") or []
    pins = [pin_shapes(camera, p, scale) for p in scene.get("pins") or []]
    for shape in pins:  # Blickkegel liegen am Boden, also vor den Gebäuden zeichnen
        if shape["cone"]:
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(layer).polygon(shape["cone"], fill=(*PIN, 92), outline=(*PIN, 220))
            image.paste(layer, (0, 0), layer)
    draw = ImageDraw.Draw(image)
    for _key, points, color, edge, is_hq, is_roof, index in faces(scene, camera, st, colors):
        if is_hq and is_roof and texture is not None:  # das echte Dach des Firmensitzes aus dem Luftbild
            roof = plane(camera, texture, half, buildings[index]["h"], (W, H))
            roof_mask = Image.new("L", (W, H), 0)
            ImageDraw.Draw(roof_mask).polygon(points, fill=255)
            image.paste(roof, (0, 0), roof_mask)
            draw = ImageDraw.Draw(image)
            draw.line(points + points[:1], fill=st["hq_roof"], width=3 * scale)
            continue
        draw.polygon(points, fill=color)
        draw.line(points + points[:1], fill=st["hq_roof"] if is_hq and texture is not None else edge,
                  width=(2 if is_hq and texture is not None else 1) * scale)

    def font(size: float, bold: bool = False):
        return ImageFont.truetype(str(FONT_DIR / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")),
                                  round(size * scale))

    # Markierung über dem Firmensitz
    if hq:
        top = camera.project(hq["x"], hq["y"], hq["height"])
        tip = (top[0], max(70 * scale, top[1] - 120 * scale))
        draw.line([top, tip], fill=st["hq_roof"], width=2 * scale)
        draw.ellipse([top[0] - 5 * scale, top[1] - 5 * scale, top[0] + 5 * scale, top[1] + 5 * scale], fill=st["hq_edge"])
        label = (title or scene.get("name") or "Firmensitz")[:46]
        line2 = f"{hq.get('kind_label', 'Gebäude')} · {'' if hq.get('levels_known') else '≈ '}{hq.get('levels', '?')} " \
                f"Geschosse · {hq.get('footprint', 0):,} m²".replace(",", ".")
        f1, f2 = font(15, True), font(11.5)
        w = max(draw.textlength(label, font=f1), draw.textlength(line2, font=f2)) + 26 * scale
        h = 54 * scale
        x0 = min(max(20 * scale, tip[0] - w / 2), W - w - 20 * scale)
        y0 = tip[1] - h
        draw.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=8 * scale, fill=st["label_bg"], outline=st["hq_roof"],
                               width=2 * scale)
        draw.text((x0 + 13 * scale, y0 + 8 * scale), label, font=f1, fill=st["hq_roof"])
        draw.text((x0 + 13 * scale, y0 + 30 * scale), line2, font=f2, fill=st["text"])

    for pin, shape in zip(scene.get("pins") or [], pins):  # Kamerapunkte der Straßenfotos
        draw.line([shape["foot"], shape["head"]], fill=PIN, width=2 * scale)
        hx, hy = shape["head"]
        r = 15 * scale
        draw.ellipse([hx - r, hy - r, hx + r, hy + r], fill=(10, 18, 30), outline=PIN, width=3 * scale)
        draw.text((hx, hy), str(pin["n"]), font=font(15, True), fill=PIN, anchor="mm")

    # Nordpfeil am Rand des Umkreises
    north, inner = camera.project(0, radius * 1.09), camera.project(0, radius * 0.97)
    draw.line([inner, north], fill=st["accent"], width=2 * scale)
    draw.text((north[0], north[1] - 10 * scale), "N", font=font(13, True), fill=st["accent"], anchor="mm")

    # Rahmen und Beschriftung
    m, arm = 22 * scale, 34 * scale
    for cx, cy, sx, sy in ((m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)):
        draw.line([(cx, cy), (cx + sx * arm, cy)], fill=st["accent"], width=2 * scale)
        draw.line([(cx, cy), (cx, cy + sy * arm)], fill=st["accent"], width=2 * scale)
    draw.text((m + 18 * scale, m + 12 * scale), "STANDORTMODELL · LUFTBILD" if texture is not None else "STANDORTMODELL",
              font=font(11, True), fill=st["accent"])
    draw.text((m + 18 * scale, m + 30 * scale), (subtitle or scene.get("address") or "")[:90], font=font(13),
              fill=st["text"])
    lat, lon = scene.get("lat") or 0.0, scene.get("lon") or 0.0
    coords = f"{abs(lat):.5f}° {'N' if lat >= 0 else 'S'}   {abs(lon):.5f}° {'O' if lon >= 0 else 'W'}"
    counts = scene.get("counts") or {}
    draw.text((m + 18 * scale, H - m - 44 * scale), coords, font=font(12, True), fill=st["text"])
    draw.text((m + 18 * scale, H - m - 24 * scale),
              f"Umkreis {radius} m · {counts.get('buildings', len(scene.get('buildings') or []))} Gebäude · "
              "Höhen laut Karte oder geschätzt", font=font(10.5), fill=st["dim"])
    credit = scene.get("attribution") or "© OpenStreetMap-Mitwirkende (ODbL)"
    if texture is not None:
        credit = f"Gebäude {credit} · Luftbild {(scene.get('ground') or {}).get('credit', '')}"
    f = font(10.5)
    draw.text((W - m - 18 * scale - draw.textlength(credit, font=f), H - m - 24 * scale), credit, font=f, fill=st["dim"])
    bar = 50 * camera.scale_at(target[0], target[1], 0)  # 50 Meter in Bildpunkten am Blickziel
    bx, by = W - m - 18 * scale - bar, H - m - 46 * scale
    draw.line([(bx, by), (bx + bar, by)], fill=st["text"], width=2 * scale)
    for x in (bx, bx + bar):
        draw.line([(x, by - 5 * scale), (x, by + 5 * scale)], fill=st["text"], width=2 * scale)
    draw.text((bx + bar / 2, by - 13 * scale), "50 m", font=font(10.5), fill=st["text"], anchor="mm")

    if scale > 1:
        image = image.resize((width, height), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()
