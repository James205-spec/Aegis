"""Draws the screens of the desktop training data (roadmap T16).

Split off from ``desktop_bilder``, because the training PC draws the pictures itself: a training job carries only the small
description of a screen (about 2 KB instead of an 80 KB picture), and ``cuda_bild.py`` turns it into the picture right before
the training step. Hence no imports from Ægis here – the file runs on its own next to the worker, only Pillow is needed."""
from __future__ import annotations

import io
import random
from pathlib import Path

MENU_H = 25      # menu bar macOS
TASK_H = 48      # task bar Windows 11
TITLE_MAC = 28   # title bar macOS
TITLE_WIN = 32   # title bar Windows
ROLLEN = ["Knopf", "Textfeld", "Passwortfeld", "Suchfeld", "Aufklappmenü", "Kontrollkästchen", "Schalter", "Optionsfeld",
          "Reiter", "Menü", "Menüeintrag", "Link", "Zeile", "Listeneintrag", "Zahlenfeld", "Schieberegler", "Symbol"]
HERE = Path(__file__).resolve().parent
FONT_DIRS = (HERE.parent / "assets" / "fonts", HERE / "fonts")  # in Ægis, and next to the worker on the training PC


def _load_font(size: int, bold: bool = False, symbol: bool = False):
    from PIL import ImageFont

    names = (["DejaVuSans.ttf"] if symbol else []) + ["IBMPlexSans-SemiBold.ttf" if bold else "IBMPlexSans-Regular.ttf"]
    for folder in FONT_DIRS:
        for name in names:
            try:
                return ImageFont.truetype(str(folder / name), size)
            except OSError:
                continue
    return ImageFont.load_default(size)


ACCENT = {"mac": (10, 122, 255), "windows": (0, 103, 192)}
SYMBOLE = {"Zurück": "‹", "Vorwärts": "›", "Nach oben": "↑", "Neu laden": "↻", "Neuer Tab": "+", "Neue E-Mail": "✎",
           "Archivieren": "▤", "Löschen": "✖", "Werbung": "⚠", "Antworten": "↩", "Allen antworten": "⇇",
           "Weiterleiten": "↪", "Ausschneiden": "✂", "Kopieren": "❐", "Umbenennen": "✎", "Teilen": "⇪"}


def _palette(spec: dict) -> dict:
    if spec.get("dunkel"):
        return {"win": (40, 40, 44), "bar": (54, 54, 58), "side": (48, 48, 52), "text": (236, 236, 240),
                "muted": (160, 160, 168), "line": (78, 78, 86), "field": (30, 30, 34), "btn": (88, 88, 94),
                "menu": (44, 44, 48), "sel": (64, 92, 150)}
    return {"win": (252, 252, 253), "bar": (236, 236, 239), "side": (243, 243, 246), "text": (28, 28, 32),
            "muted": (110, 110, 120), "line": (206, 206, 214), "field": (255, 255, 255), "btn": (255, 255, 255),
            "menu": (246, 246, 248), "sel": (205, 222, 250)}


def _hintergrund(img, draw, spec: dict, rng: random.Random) -> None:
    w, h = img.size
    a = rng.choice([((32, 58, 112), (120, 72, 150)), ((18, 82, 96), (96, 160, 170)), ((60, 40, 90), (210, 120, 100)),
                    ((14, 40, 80), (50, 120, 200)), ((70, 90, 60), (170, 190, 120))])
    for y in range(0, h, 2):
        t = y / h
        color = tuple(int(a[0][i] + (a[1][i] - a[0][i]) * t) for i in range(3))
        draw.rectangle([0, y, w, y + 2], fill=color)


def _leiste(draw, spec: dict, pal: dict, fonts) -> None:
    w, h = spec["breite"], spec["hoehe"]
    apps = spec.get("leiste") or []
    if spec["art"] == "mac":
        draw.rectangle([0, 0, w, MENU_H], fill=(30, 30, 34) if spec.get("dunkel") else (232, 232, 236))
        draw.text((22, 4), "", font=fonts(15, True), fill=pal["text"])
        draw.ellipse([20, 7, 32, 19], fill=pal["text"])  # Apfel als Punkt
        draw.text((w - 120, 5), "Fr. 27. Nov. 14:03", font=fonts(12), fill=pal["text"])
        n = max(5, len(apps) + 3)
        dock_w = n * 58 + 16
        x0 = (w - dock_w) // 2
        draw.rounded_rectangle([x0, h - 70, x0 + dock_w, h - 6], 18, fill=(70, 70, 78) if spec.get("dunkel")
                               else (238, 238, 242), outline=(180, 180, 190))
        for i, name in enumerate(["Finder"] + apps + ["Papierkorb"]):
            cx = x0 + 16 + i * 58
            color = [(60, 140, 230), (240, 160, 60), (90, 190, 120), (220, 80, 90), (150, 110, 220)][i % 5]
            draw.rounded_rectangle([cx, h - 62, cx + 48, h - 14], 11, fill=color)
            draw.text((cx + 24, h - 38), name[:1], font=fonts(22, True), fill=(255, 255, 255), anchor="mm")
    else:
        draw.rectangle([0, h - TASK_H, w, h], fill=(32, 32, 36) if spec.get("dunkel") else (238, 240, 244))
        n = len(apps) + 3
        x0 = w // 2 - n * 22
        for i, name in enumerate(["Start", "Suche"] + apps + ["Explorer"]):
            cx = x0 + i * 44
            color = (0, 120, 212) if i == 0 else [(90, 90, 96), (240, 180, 40), (40, 130, 200), (30, 150, 90),
                                                  (200, 70, 60)][i % 5]
            draw.rounded_rectangle([cx + 6, h - 40, cx + 38, h - 8], 6, fill=color)
            draw.text((cx + 22, h - 24), "⊞" if i == 0 else name[:1], font=fonts(16, True), fill=(255, 255, 255),
                      anchor="mm")
        draw.text((w - 80, h - 34), "14:03", font=fonts(12), fill=pal["text"])
        draw.text((w - 92, h - 18), "27.11.2026", font=fonts(11), fill=pal["text"])


def _fenster(draw, spec: dict, pal: dict, fonts) -> None:
    x, y, w, h = spec["fenster"]
    title_h = TITLE_MAC if spec["art"] == "mac" else TITLE_WIN
    radius = 10 if spec["art"] == "mac" else 8
    draw.rounded_rectangle([x + 4, y + 8, x + w + 4, y + h + 10], radius, fill=(18, 18, 26))
    draw.rounded_rectangle([x, y, x + w, y + h], radius, fill=pal["win"], outline=pal["line"])
    draw.rounded_rectangle([x, y, x + w, y + title_h], radius, fill=pal["bar"])
    draw.rectangle([x, y + title_h - radius, x + w, y + title_h], fill=pal["bar"])
    draw.line([(x, y + title_h), (x + w, y + title_h)], fill=pal["line"])
    title = spec.get("titel") or spec.get("programm") or ""
    if spec["art"] == "mac":
        draw.text((x + w // 2, y + title_h // 2), title, font=fonts(13, True), fill=pal["text"], anchor="mm")
    else:
        draw.rectangle([x + 12, y + 9, x + 26, y + 23], fill=ACCENT["windows"])
        draw.text((x + 36, y + title_h // 2), f"{title} – {spec['programm']}" if spec.get("titel") and
                  spec["titel"] != spec["programm"] else title, font=fonts(12), fill=pal["text"], anchor="lm")


def _dialog(draw, spec: dict, pal: dict, fonts) -> None:
    if not spec.get("dialog"):
        return
    x, y, w, h = spec["dialog"]
    draw.rounded_rectangle([x + 6, y + 10, x + w + 6, y + h + 12], 12, fill=(30, 30, 40))
    draw.rounded_rectangle([x, y, x + w, y + h], 12 if spec["art"] == "mac" else 8, fill=pal["menu"],
                           outline=pal["line"])
    if spec["art"] == "windows":
        draw.rectangle([x + 1, y + 1, x + w - 1, y + TITLE_WIN], fill=pal["bar"])
        draw.text((x + 14, y + TITLE_WIN // 2), spec.get("dialog_titel", ""), font=fonts(12), fill=pal["text"],
                  anchor="lm")


def _el(draw, spec: dict, el: dict, label: str, pal: dict, fonts) -> None:
    rolle = ROLLEN[el["r"]]
    x, y, w, h = el["b"]
    stil = str(el.get("s", ""))
    zusatz = str(el.get("z", ""))
    accent = ACCENT[spec["art"]]
    box = [x, y, x + w, y + h]
    if stil.startswith("ampel"):
        color = [(255, 95, 86), (255, 189, 46), (39, 201, 63)][int(stil[-1])]
        draw.ellipse(box, fill=color)
        return
    if stil.startswith("fenster"):
        n = int(stil[-1])
        cx, cy = x + w // 2, y + h // 2
        if n == 0:
            draw.line([(cx - 5, cy), (cx + 5, cy)], fill=pal["text"])
        elif n == 1:
            draw.rectangle([cx - 5, cy - 5, cx + 5, cy + 5], outline=pal["text"])
        else:
            draw.line([(cx - 5, cy - 5), (cx + 5, cy + 5)], fill=pal["text"])
            draw.line([(cx - 5, cy + 5), (cx + 5, cy - 5)], fill=pal["text"])
        return
    font = fonts(13 if spec["art"] == "mac" else 13, stil in ("fett", "primaer"))
    if rolle == "Menü":
        draw.text((x + w // 2, y + h // 2), label, font=fonts(13, stil == "fett"), fill=pal["text"], anchor="mm")
    elif rolle == "Knopf":
        if stil == "symbol":
            draw.rounded_rectangle(box, 6, fill=pal["bar"], outline=pal["line"])
            draw.text((x + w // 2, y + h // 2), SYMBOLE.get(label, label[:1]), font=fonts(15, False, True),
                      fill=pal["text"], anchor="mm")
            return
        if stil == "flach":
            draw.text((x + w // 2, y + h // 2), label, font=font, fill=pal["text"], anchor="mm")
            return
        fill = accent if stil == "primaer" else pal["btn"]
        color = (255, 255, 255) if stil == "primaer" else (215, 40, 40) if stil == "gefahr" else pal["text"]
        if zusatz == "nicht verfügbar":
            color = pal["muted"]
        draw.rounded_rectangle(box, 6 if spec["art"] == "mac" else 4, fill=fill,
                               outline=None if stil == "primaer" else pal["line"])
        draw.text((x + w // 2, y + h // 2), label, font=fonts(13, stil == "primaer", not label.isascii() and
                                                           len(label) <= 3), fill=color, anchor="mm")
    elif rolle in ("Textfeld", "Passwortfeld", "Suchfeld", "Zahlenfeld"):
        draw.rounded_rectangle(box, 5, fill=pal["field"], outline=accent if stil == "fokus" else pal["line"],
                               width=2 if stil == "fokus" else 1)
        content = zusatz.removeprefix("Inhalt „").removesuffix("“") if zusatz.startswith("Inhalt") else ""
        if rolle == "Passwortfeld":
            content = "•" * len(content) if content else ""
        if rolle == "Suchfeld" and not content:
            draw.text((x + 10, y + h // 2), "⌕ " + label, font=fonts(12), fill=pal["muted"], anchor="lm")
        elif content:
            draw.text((x + 8, y + h // 2), content, font=fonts(13), fill=pal["text"], anchor="lm")
        if rolle != "Suchfeld" and label and stil != "ohne":
            draw.text((x - 8, y + h // 2), label + ":", font=fonts(13), fill=pal["text"], anchor="rm")
    elif rolle == "Aufklappmenü":
        draw.rounded_rectangle(box, 5, fill=pal["btn"], outline=pal["line"])
        value = zusatz.removeprefix("Auswahl „").removesuffix("“") if zusatz.startswith("Auswahl") else label
        draw.text((x + 10, y + h // 2), value, font=fonts(13), fill=pal["text"], anchor="lm")
        draw.text((x + w - 14, y + h // 2), "⌄", font=fonts(13), fill=pal["muted"], anchor="mm")
        if zusatz.startswith("Auswahl") and label:
            draw.text((x - 8, y + h // 2), label + ":", font=fonts(13), fill=pal["text"], anchor="rm")
    elif rolle == "Schalter":
        on = zusatz == "an"
        draw.rounded_rectangle(box, h // 2, fill=accent if on else pal["line"])
        knob = x + w - h + 2 if on else x + 2
        draw.ellipse([knob, y + 2, knob + h - 4, y + h - 2], fill=(255, 255, 255))
        draw.text((x - 16, y + h // 2), label, font=fonts(13), fill=pal["text"], anchor="rm")
    elif rolle in ("Kontrollkästchen", "Optionsfeld"):
        on = zusatz == "an"
        mark = [x, y + h // 2 - 8, x + 16, y + h // 2 + 8]
        if rolle == "Optionsfeld":
            draw.ellipse(mark, fill=accent if on else pal["field"], outline=pal["line"])
        else:
            draw.rounded_rectangle(mark, 3, fill=accent if on else pal["field"], outline=pal["line"])
            if on:
                draw.text((x + 8, y + h // 2), "✓", font=fonts(12, True), fill=(255, 255, 255), anchor="mm")
        draw.text((x + 24, y + h // 2), label, font=fonts(13), fill=pal["text"], anchor="lm")
    elif rolle == "Reiter":
        if stil == "aktiv":
            draw.rounded_rectangle(box, 6, fill=pal["btn"], outline=pal["line"])
            draw.line([(x + 8, y + h - 2), (x + w - 8, y + h - 2)], fill=accent, width=3)
        draw.text((x + w // 2, y + h // 2), label, font=fonts(13, stil == "aktiv"), fill=pal["text"], anchor="mm")
    elif rolle in ("Zeile", "Listeneintrag", "Menüeintrag"):
        if stil == "auswahl":
            draw.rounded_rectangle(box, 5, fill=accent if rolle == "Menüeintrag" else pal["sel"])
        color = (255, 255, 255) if stil == "auswahl" and rolle == "Menüeintrag" else \
            (215, 40, 40) if stil == "gefahr" else pal["muted"] if zusatz == "nicht verfügbar" else pal["text"]
        icon_x = x + 8
        if rolle != "Menüeintrag":
            draw.rounded_rectangle([icon_x, y + h // 2 - 7, icon_x + 14, y + h // 2 + 7], 3,
                                   fill=(90, 150, 230) if stil != "ordner" else (110, 170, 240))
            icon_x += 22
        draw.text((icon_x, y + h // 2), label, font=fonts(13), fill=color, anchor="lm")
        if zusatz and zusatz not in ("nicht verfügbar", "ausgewählt") and rolle == "Zeile":
            draw.text((x + w - 10, y + h // 2), zusatz, font=fonts(12), fill=pal["muted"], anchor="rm")
    elif rolle == "Link":
        draw.text((x, y + h // 2), label, font=fonts(13), fill=accent, anchor="lm")
    elif rolle == "Schieberegler":
        draw.line([(x, y + h // 2), (x + w, y + h // 2)], fill=pal["line"], width=4)
        pos = x + int(w * (int(zusatz.rstrip(" %") or 50) / 100 if zusatz.rstrip(" %").isdigit() else 0.5))
        draw.ellipse([pos - 8, y + h // 2 - 8, pos + 8, y + h // 2 + 8], fill=(255, 255, 255), outline=pal["line"])
        draw.text((x - 12, y + h // 2), label, font=fonts(13), fill=pal["text"], anchor="rm")
    elif rolle == "Symbol":
        draw.rounded_rectangle(box, 10, fill=pal["sel"])
        draw.text((x + w // 2, y + h // 2), label[:1], font=fonts(18, True), fill=pal["text"], anchor="mm")


def picture(spec: dict):
    """The screen as a Pillow image – same description, same picture."""
    from PIL import Image, ImageDraw

    cache: dict = {}

    def fonts(size: int, bold: bool = False, symbol: bool = False):
        key = (size, bold, symbol)
        if key not in cache:
            cache[key] = _load_font(size, bold, symbol)
        return cache[key]

    rng = random.Random(str(spec.get("datei")) + str(spec.get("art")))
    width, height = int(spec.get("breite") or 1440), int(spec.get("hoehe") or 900)
    img = Image.new("RGB", (width, height), (40, 40, 60))
    draw = ImageDraw.Draw(img)
    pal = _palette(spec)
    _hintergrund(img, draw, spec, rng)
    _leiste(draw, spec, pal, fonts)
    if spec.get("abgedunkelt"):  # Windows-Benutzerkontensteuerung: abgedunkelter, sicherer Desktop ohne Fenster
        overlay = Image.new("RGB", img.size, (0, 0, 0))
        img.paste(Image.blend(img, overlay, 0.55))
        draw = ImageDraw.Draw(img)
    else:
        _fenster(draw, spec, pal, fonts)
    side = spec.get("seitenleiste")
    if side:
        sx, sy, sw, sh = side
        draw.rectangle([sx, sy, sx + sw, sy + sh], fill=pal["side"])
        draw.line([(sx + sw, sy), (sx + sw, sy + sh)], fill=pal["line"])
    names = spec.get("text") or []
    for ebene in (0, 1):
        if ebene == 1:
            _dialog(draw, spec, pal, fonts)
        panel = spec.get("menue") if ebene == 1 else None
        if panel:
            px, py, pw, ph = panel
            draw.rounded_rectangle([px + 3, py + 5, px + pw + 3, py + ph + 6], 8, fill=(40, 40, 50))
            draw.rounded_rectangle([px, py, px + pw, py + ph], 8, fill=pal["menu"], outline=pal["line"])
        for t in spec.get("texte") or []:
            if int(t.get("e", 0)) == ebene:
                color = {"grau": pal["muted"], "rot": (210, 40, 40), "blau": ACCENT[spec["art"]]}.get(t.get("c", ""),
                                                                                                     pal["text"])
                draw.text(tuple(t["p"]), t["t"], font=fonts(int(t.get("g", 14)), bool(t.get("f"))), fill=color)
        for i, el in enumerate(spec.get("el") or []):
            if int(el.get("e", 0)) == ebene:
                _el(draw, spec, el, str(names[i]) if i < len(names) else "", pal, fonts)
    return img


def render(spec: dict) -> bytes:
    """The screen as JPEG."""
    out = io.BytesIO()
    picture(spec).save(out, "JPEG", quality=82)
    return out.getvalue()
