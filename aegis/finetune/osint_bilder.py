"""Bilder für die OSINT-Vorlage: erfundene Ladenschilder, Visitenkarten, Rechnungen, Website-Ausschnitte, Aushänge
und Fotos – gezeichnet mit Pillow aus einer kleinen Beschreibung (``spec``), nicht gespeichert.

Ein Bild-Beispiel trägt in ``ft_examples.extra`` nur die Beschreibung, z. B.::

    {"image": {"art": "schild", "datei": "IMG_4821.jpg", "titel": "Bäckerei Kalbquist",
               "text": ["Bäckerei Kalbquist", "seit 1987", "Tel. 040 66969 123"],
               "exif": {"hersteller": "Apple", "modell": "iPhone 13", "aufgenommen": "2026:10:14 15:32:10",
                        "gps": [53.5442, 9.9663]}}}

``render`` zeichnet daraus jederzeit dasselbe JPEG – samt echten EXIF-Daten (Kamera, Aufnahmezeit, GPS). Ändert man
im Beispiel einen Text, zeigt das Bild ihn sofort. Wer ein eigenes Foto hochlädt, ersetzt die Beschreibung durch das
Foto (``{"data": <Base64>, "mime": "image/jpeg"}``).

``attachment_text`` liefert genau den Text, den das Sprachmodell im Chat von Ægis zu einem angehängten Bild bekommt:
lesbarer Text aus der Texterkennung (OCR); bei Fotos ohne Text stattdessen die Metadaten. Darauf lernt ein reines
Textmodell. Bildfähige Modelle (Qwen-VL u. a.) bekommen beim Export mit Bildern zusätzlich das Bild selbst.
"""
from __future__ import annotations

import base64
import io
import random
from pathlib import Path
from typing import Any

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
ARTEN = {"schild": "Ladenschild / Firmenschild", "visitenkarte": "Visitenkarte", "rechnung": "Rechnung / Brief",
         "webseite": "Website-Ausschnitt", "plakat": "Aushang / Plakat", "foto": "Foto ohne Text",
         "person": "Foto einer Person"}
SIZE = {"schild": (1200, 900), "visitenkarte": (1200, 800), "rechnung": (900, 1200), "webseite": (1280, 860),
        "plakat": (900, 1200), "foto": (1200, 800), "person": (900, 1200)}
MAX_UPLOAD = 600_000  # eigene Fotos werden verkleinert, bis sie hierunter liegen


def _font(size: int, bold: bool = False, serif: bool = False, mono: bool = False):
    from PIL import ImageFont

    name = ("IBMPlexMono-Regular.ttf" if mono else "IBMPlexSerif-SemiBold.ttf" if serif and bold
            else "IBMPlexSerif-Regular.ttf" if serif else "IBMPlexSans-SemiBold.ttf" if bold
            else "IBMPlexSans-Regular.ttf")
    try:
        return ImageFont.truetype(str(FONT_DIR / name), size)
    except OSError:
        try:
            return ImageFont.truetype(str(FONT_DIR / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)
        except OSError:
            return ImageFont.load_default()


def _fit(draw, text: str, width: int, size: int, **kw):
    """Größte Schrift bis ``size``, in der der Text in ``width`` passt."""
    while size > 12:
        font = _font(size, **kw)
        if draw.textlength(text, font=font) <= width:
            return font
        size -= 2
    return _font(12, **kw)


def _hex(color: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    try:
        color = str(color).lstrip("#")
        return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except (ValueError, IndexError):
        return fallback


def _lines(spec: dict) -> list[str]:
    return [str(x) for x in spec.get("text") or [] if str(x).strip()][:14]


# --- Zeichnen ------------------------------------------------------------------------------------------------------
def _schild(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    for y in range(h // 3):  # Himmel
        t = y / (h / 3)
        draw.line([(0, y), (w, y)], fill=(int(150 + 60 * t), int(190 + 40 * t), int(230 + 15 * t)))
    wall = _hex(spec.get("wand", ""), rng.choice([(176, 96, 74), (210, 196, 170), (150, 150, 150), (230, 225, 214)]))
    draw.rectangle([0, h // 6, w, h], fill=wall)
    for row in range(h // 6, h, 28):  # Fugen
        draw.line([(0, row), (w, row)], fill=tuple(max(0, c - 18) for c in wall), width=2)
    color = _hex(spec.get("farbe", ""), rng.choice([(20, 60, 110), (120, 30, 40), (30, 90, 60), (40, 40, 40)]))
    draw.rounded_rectangle([60, h // 6 + 40, w - 60, h // 6 + 230], radius=16, fill=color)
    lines = _lines(spec)
    title = str(spec.get("titel") or (lines[0] if lines else ""))
    draw.text((w // 2, h // 6 + 110), title, font=_fit(draw, title, w - 180, 96, bold=True, serif=True),
              fill=(250, 246, 235), anchor="mm")
    sub = [x for x in lines if x != title]
    if sub:
        draw.text((w // 2, h // 6 + 195), sub[0], font=_fit(draw, sub[0], w - 200, 40), fill=(235, 230, 215),
                  anchor="mm")
    top = h // 6 + 270
    for x0 in (80, w - 400):  # Schaufenster
        draw.rectangle([x0, top, x0 + 320, top + 330], fill=(60, 75, 90), outline=(30, 30, 30), width=6)
        draw.line([(x0 + 20, top + 300), (x0 + 120, top + 40)], fill=(110, 130, 150), width=4)
    door = (w // 2 - 120, top, w // 2 + 120, h - 30)
    draw.rectangle(door, fill=(70, 50, 40), outline=(30, 20, 15), width=6)
    if len(sub) > 1:  # Aushang an der Tür
        draw.rectangle([door[0] + 30, top + 40, door[2] - 30, top + 60 + 34 * (len(sub) - 1)], fill=(250, 250, 245))
        for i, line in enumerate(sub[1:7]):
            draw.text((w // 2, top + 62 + 34 * i), line, font=_fit(draw, line, 160, 22), fill=(20, 20, 20),
                      anchor="mm")
    draw.rectangle([0, h - 30, w, h], fill=(90, 90, 92))  # Gehweg


def _karte(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    base = rng.choice([(120, 84, 58), (60, 64, 70), (200, 200, 196)])
    for y in range(h):  # Tisch
        shade = int(10 * ((y // 40) % 2))
        draw.line([(0, y), (w, y)], fill=tuple(min(255, c + shade) for c in base))
    box = (170, 160, w - 170, h - 160)
    draw.rectangle((box[0] + 14, box[1] + 16, box[2] + 14, box[3] + 16), fill=tuple(max(0, c - 40) for c in base))
    draw.rectangle(box, fill=(252, 251, 247))
    color = _hex(spec.get("farbe", ""), rng.choice([(20, 60, 110), (150, 40, 40), (30, 90, 60)]))
    draw.rectangle((box[0], box[1], box[0] + 22, box[3]), fill=color)
    lines = _lines(spec)
    y = box[1] + 70
    for i, line in enumerate(lines):
        big = i == 0
        font = _fit(draw, line, box[2] - box[0] - 120, 52 if big else 30 if i < 3 else 26, bold=big or i == 2)
        draw.text((box[0] + 70, y), line, font=font, fill=(25, 25, 30) if i != 1 else (90, 90, 100))
        y += 74 if big else 46
        if i == 2:
            y += 30


def _rechnung(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    draw.rectangle([0, 0, w, h], fill=(225, 225, 222))
    draw.rectangle([50, 40, w - 50, h - 40], fill=(255, 255, 253))
    lines = _lines(spec)
    color = _hex(spec.get("farbe", ""), rng.choice([(20, 60, 110), (40, 90, 70), (110, 40, 40)]))
    if lines:
        draw.text((100, 100), lines[0], font=_fit(draw, lines[0], w - 220, 46, bold=True, serif=True), fill=color)
    draw.line([(100, 165), (w - 100, 165)], fill=color, width=3)
    y = 200
    for line in lines[1:]:
        bold = line.isupper() or line.startswith(("Rechnung", "RECHNUNG", "Betrag", "Summe", "Bitte"))
        draw.text((100, y), line, font=_fit(draw, line, w - 200, 26, bold=bold), fill=(30, 30, 30))
        y += 50 if bold else 42
    for i in range(6):  # graue Zeilen als „restlicher Text“
        draw.rectangle([100, y + 30 + 26 * i, w - 160 - rng.randint(0, 260), y + 40 + 26 * i], fill=(232, 232, 230))


def _webseite(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    draw.rectangle([0, 0, w, h], fill=(250, 250, 250))
    draw.rectangle([0, 0, w, 70], fill=(222, 225, 230))
    for i, c in enumerate([(236, 95, 90), (244, 190, 80), (98, 196, 100)]):
        draw.ellipse([24 + 30 * i, 26, 42 + 30 * i, 44], fill=c)
    draw.rounded_rectangle([140, 16, w - 40, 54], radius=18, fill=(255, 255, 255))
    url = str(spec.get("url") or "")
    draw.text((166, 35), url, font=_font(24, mono=True), fill=(70, 70, 80), anchor="lm")
    color = _hex(spec.get("farbe", ""), rng.choice([(20, 60, 110), (30, 90, 60), (90, 40, 110)]))
    draw.rectangle([0, 70, w, 160], fill=color)
    lines = _lines(spec)
    title = str(spec.get("titel") or (lines[0] if lines else ""))
    draw.text((60, 115), title, font=_fit(draw, title, w - 120, 44, bold=True), fill=(255, 255, 255), anchor="lm")
    y = 200
    for line in [x for x in lines if x != title]:
        bold = line.endswith(":") or line in ("Impressum", "Über uns", "Team", "Kontakt")
        draw.text((60, y), line, font=_fit(draw, line, w - 120, 28, bold=bold), fill=(30, 30, 36))
        y += 52 if bold else 42


def _plakat(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    wall = rng.choice([(196, 190, 180), (160, 170, 176), (120, 110, 100)])
    draw.rectangle([0, 0, w, h], fill=wall)
    color = _hex(spec.get("farbe", ""), rng.choice([(250, 210, 70), (240, 240, 235), (150, 210, 230)]))
    draw.rectangle([80, 70, w - 80, h - 70], fill=color, outline=(40, 40, 40), width=4)
    for x, y in ((100, 90), (w - 112, 90)):
        draw.ellipse([x, y, x + 14, y + 14], fill=(180, 30, 30))
    lines = _lines(spec)
    y = 170
    for i, line in enumerate(lines):
        font = _fit(draw, line, w - 240, 70 if i == 0 else 36, bold=i == 0, serif=i == 0)
        draw.text((w // 2, y), line, font=font, fill=(25, 25, 25), anchor="mm")
        y += 120 if i == 0 else 62


def _foto(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    motiv = spec.get("motiv") or rng.choice(["hafen", "feld", "stadt", "berg"])
    horizon = int(h * (0.55 if motiv != "berg" else 0.7))
    for y in range(horizon):
        t = y / horizon
        draw.line([(0, y), (w, y)], fill=(int(120 + 100 * t), int(170 + 60 * t), int(220 + 25 * t)))
    if motiv == "hafen":
        draw.rectangle([0, horizon, w, h], fill=(40, 80, 110))
        for x in range(80, w, 260):
            draw.line([(x, horizon), (x, horizon - 260)], fill=(200, 90, 40), width=12)
            draw.line([(x - 40, horizon - 250), (x + 160, horizon - 250)], fill=(200, 90, 40), width=10)
        for i in range(5):
            x = 60 + i * 220
            draw.rectangle([x, horizon - 70, x + 180, horizon], fill=rng.choice([(180, 40, 40), (40, 90, 160),
                                                                                (60, 140, 80)]))
    elif motiv == "feld":
        draw.rectangle([0, horizon, w, h], fill=(110, 150, 60))
        for y in range(horizon, h, 30):
            draw.line([(0, y), (w, y + 40)], fill=(130, 170, 70), width=6)
        draw.polygon([(800, horizon), (860, horizon - 120), (920, horizon)], fill=(140, 40, 30))
        draw.rectangle([810, horizon - 60, 910, horizon], fill=(220, 210, 190))
    elif motiv == "stadt":
        draw.rectangle([0, horizon, w, h], fill=(90, 90, 95))
        x = 0
        while x < w:
            bw, bh = rng.randint(80, 160), rng.randint(120, 380)
            draw.rectangle([x, horizon - bh, x + bw, horizon], fill=rng.choice([(150, 140, 130), (120, 120, 130),
                                                                                (170, 160, 150)]))
            for wy in range(horizon - bh + 20, horizon - 20, 40):
                for wx in range(x + 12, x + bw - 20, 30):
                    draw.rectangle([wx, wy, wx + 14, wy + 20], fill=(230, 220, 160))
            x += bw + rng.randint(4, 20)
    else:
        draw.polygon([(0, horizon), (300, 200), (600, horizon)], fill=(110, 110, 120))
        draw.polygon([(400, horizon), (800, 160), (1200, horizon)], fill=(90, 95, 105))
        draw.polygon([(740, 220), (800, 160), (860, 220)], fill=(245, 245, 250))
        draw.rectangle([0, horizon, w, h], fill=(80, 130, 70))


def _person(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    bg = rng.choice([(180, 200, 215), (210, 200, 185), (190, 210, 190)])
    draw.rectangle([0, 0, w, h], fill=bg)
    coat = rng.choice([(40, 50, 80), (120, 40, 40), (60, 90, 60), (80, 80, 80)])
    draw.ellipse([w // 2 - 130, 260, w // 2 + 130, 560], fill=(120, 110, 105))  # Kopf ohne Gesicht
    draw.rounded_rectangle([w // 2 - 260, 600, w // 2 + 260, h + 40], radius=120, fill=coat)


PAINTERS = {"schild": _schild, "visitenkarte": _karte, "rechnung": _rechnung, "webseite": _webseite,
            "plakat": _plakat, "foto": _foto, "person": _person}


def _exif(spec: dict):
    from PIL import Image

    data = spec.get("exif") or {}
    exif = Image.Exif()
    if data.get("hersteller"):
        exif[0x010F] = str(data["hersteller"])
    if data.get("modell"):
        exif[0x0110] = str(data["modell"])
    if data.get("software"):
        exif[0x0131] = str(data["software"])
    if data.get("aufgenommen"):
        exif.get_ifd(0x8769)[0x9003] = str(data["aufgenommen"])
    gps = data.get("gps")
    if gps and len(gps) == 2:
        def dms(value: float) -> tuple:
            value = abs(float(value))
            d = int(value)
            m = int((value - d) * 60)
            s = round(((value - d) * 60 - m) * 60, 2)
            return (d, m, s)
        ifd = exif.get_ifd(0x8825)
        ifd[1], ifd[2] = ("N" if gps[0] >= 0 else "S"), dms(gps[0])
        ifd[3], ifd[4] = ("E" if gps[1] >= 0 else "W"), dms(gps[1])
    return exif


def render(spec: dict) -> bytes:
    """Das Bild als JPEG (mit EXIF). Eigene, hochgeladene Fotos kommen unverändert zurück."""
    if spec.get("data"):
        return base64.b64decode(spec["data"])
    if _desktop(spec):
        from . import desktop_bilder

        return desktop_bilder.render(spec)
    from PIL import Image, ImageDraw

    art = spec.get("art") if spec.get("art") in PAINTERS else "foto"
    img = Image.new("RGB", SIZE[art], (255, 255, 255))
    draw = ImageDraw.Draw(img)
    PAINTERS[art](img, draw, spec, random.Random(str(spec.get("datei")) + art))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=84, exif=_exif(spec))
    return out.getvalue()


def _desktop(spec: dict) -> bool:
    """Gezeichneter Mac- oder Windows-Bildschirm (Vorlage „Mac und Windows sicher bedienen“)."""
    return spec.get("art") in ("mac", "windows") and bool(spec.get("el") is not None or spec.get("fenster"))


def mime(spec: dict) -> str:
    return str(spec.get("mime") or "image/jpeg") if spec.get("data") else "image/jpeg"


def data_url(spec: dict) -> str:
    return f"data:{mime(spec)};base64," + base64.b64encode(render(spec)).decode()


def from_upload(name: str, data: bytes, keep: dict | None = None) -> dict:
    """Eigenes Foto als Bild eines Beispiels: verkleinert, als JPEG, Metadaten ausgelesen; Textzeilen der alten
    Beschreibung bleiben (sie sind, was die Texterkennung „liest“ – also auch fürs eigene Foto anpassen)."""
    from PIL import Image, ImageOps

    from ..osint import metadata as osint_metadata

    meta = osint_metadata.safe_inspect(name, data) or {}
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    side, quality = 1600, 85
    while True:
        copy = img.copy()
        copy.thumbnail((side, side))
        out = io.BytesIO()
        copy.save(out, "JPEG", quality=quality)
        if out.tell() <= MAX_UPLOAD or side <= 400:
            break
        side, quality = int(side * 0.8), max(60, quality - 5)
    keep = keep or {}
    fields = (meta.get("fields") or {}) if isinstance(meta, dict) else {}
    # Der Dateiname der Vorlage bleibt – auf ihn verweisen Frage und Werkzeug-Aufrufe (osint_file_metadata)
    return {"art": keep.get("art", "foto"), "datei": (keep.get("datei") or name)[:120], "text": keep.get("text") or [],
            "data": base64.b64encode(out.getvalue()).decode(), "mime": "image/jpeg",
            "meta": {"fields": {k: v for k, v in fields.items() if k not in ("Format", "Größe")},
                     "gps": meta.get("gps") if isinstance(meta, dict) else None}}


# --- Was das Sprachmodell zu einem angehängten Bild sieht -------------------------------------------------------------
def meta_fields(spec: dict) -> tuple[dict[str, str], dict | None]:
    """Metadaten-Felder wie ``aegis.osint.mediameta.image`` sie liefert (ohne Format/Größe)."""
    from ..osint.mediameta import nice_date

    if spec.get("meta"):
        return dict(spec["meta"].get("fields") or {}), spec["meta"].get("gps")
    data = spec.get("exif") or {}
    fields: dict[str, str] = {}
    for key, label in (("hersteller", "Kamera-Hersteller"), ("modell", "Kamera-Modell"), ("software", "Software")):
        if data.get(key):
            fields[label] = str(data[key])
    if data.get("aufgenommen"):
        fields["Aufgenommen am"] = nice_date(str(data["aufgenommen"]))
    gps = data.get("gps")
    return fields, ({"lat": round(float(gps[0]), 6), "lon": round(float(gps[1]), 6)} if gps else None)


def summary(spec: dict) -> str:
    """Wie ``aegis.osint.metadata.summary`` für ein Bild – Format und Größe inklusive."""
    if _desktop(spec):
        from . import desktop_bilder

        return desktop_bilder.summary(spec)
    name = str(spec.get("datei") or "bild.jpg")
    art = spec.get("art") if spec.get("art") in SIZE else "foto"
    width, height = SIZE[art]
    fields, gps = meta_fields(spec)
    lines = [f"[Bild „{name}“ – kein Textinhalt, nur Metadaten]", "Format: JPEG"]
    if not spec.get("data"):
        lines.append(f"Größe: {width} × {height} px")
    lines += [f"{k}: {v}" for k, v in fields.items()]
    if gps:
        lines.append(f"GPS-Position: {gps['lat']}, {gps['lon']}")
    return "\n".join(lines)


def ocr_text(spec: dict) -> str:
    return "\n".join(_lines(spec))


def attachment_text(spec: dict) -> str:
    """Inhalt des Anhangs wie im Chat von Ægis: OCR-Text; ist kaum Text im Bild, stattdessen die Metadaten."""
    if _desktop(spec):
        from . import desktop_bilder

        return desktop_bilder.attachment_text(spec)
    text = ocr_text(spec)
    if len(text.strip()) < 20:
        text = (text.strip() + "\n\n" + summary(spec)).strip()
    return text


def attachment_block(spec: dict) -> str:
    return f"--- Angehängte Datei: {spec.get('datei') or 'bild.jpg'} ---\n{attachment_text(spec)}"


def with_attachment(prompt: str, spec: dict) -> str:
    """Frage mit dem (neuen) Anhang-Block – nach geändertem Bildtext oder eigenem Foto."""
    head, mark, _ = prompt.partition("--- Angehängte Datei:")
    return (head.rstrip() + "\n\n" if mark else prompt.rstrip() + "\n\n") + attachment_block(spec) if head.strip() \
        else attachment_block(spec)


def file_metadata(spec: dict) -> dict[str, Any]:
    """``metadaten`` im Ergebnis von ``osint_file_metadata``."""
    fields, gps = meta_fields(spec)
    art = spec.get("art") if spec.get("art") in SIZE else "foto"
    width, height = SIZE[art]
    out: dict[str, Any] = {"type": "Bild", "fields": {"Format": "JPEG", "Größe": f"{width} × {height} px", **fields}}
    if gps:
        out["gps"] = gps
    return out
