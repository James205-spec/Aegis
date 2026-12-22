"""iPhone widget (2026-12-15): a widget of the Claude app on the iPhone shows the AI brain of Ægis while
nothing is running, and the running tasks as soon as something runs.

The widget (widget.js in the Claude app) fetches over Tailscale: ``/api/widget/daten`` for the tasks and
``/api/widget/gehirn.png`` for the brain, painted here exactly like the 3D brain on the start page.

Access without any key in the widget: on the Pi, Ægis listens on 127.0.0.1 and only ``tailscale serve`` reaches it.
For requests from a device of a tailnet user, Tailscale adds ``Tailscale-User-Login`` (and strips the header from
incoming requests). The user allows that login once (Profil → iPhone-Widget); the widget endpoints then answer such
requests – and only these two read-only endpoints. A normal Ægis session works too (preview in Ægis).
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import secrets
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .db import now

if TYPE_CHECKING:
    from .core import Core

FONTS = Path(__file__).resolve().parent / "assets" / "fonts"
MAX_LOGINS = 5
USED_EVERY = 1800  # "last used" is written at most every 30 minutes – otherwise every refresh would sync a row
SIZES = {"small": (170, 170), "medium": (364, 170), "large": (364, 382)}  # points, iPhone Pro Max (others scale)
FAMILIES = {"klein": "small", "mittel": "medium", "gross": "large", "groß": "large"}

# Colours of the start page brain (aegis/web/js/widgets3d.js, BRAIN_COLORS) – the widget must look like the same brain
BRAIN_COLORS = {"code": "#3987e5", "sprache": "#d55181", "wissen": "#199e70", "werkzeuge": "#c98500",
                "regeln": "#d95926", "allgemein": "#9085e9", "osint": "#1aa9c2"}
BASE_RGB = (120, 140, 190)
GROUP_COLORS = {"team": "#56d6a0", "training": "#8fb4ff", "projekte": "#e98bb0", "research": "#36c3da",
                "osint": "#36c3da", "downloads": "#e2b04a", "wissen": "#4fcf9b", "anfragen": "#a99cff",
                "mail": "#8fb4ff", "zugriff": "#f0be5a", "ueberschreibung": "#ff8a65", "angleichen": "#8fb4ff"}
INK = (232, 238, 255)
DIM = (150, 165, 200)
LIVE = (86, 214, 160)


class WidgetError(Exception):
    pass


# --- access via the Tailscale login -----------------------------------------------------------------------------
LOGIN_HEADER = "tailscale-user-login"
_LOGIN = re.compile(r"^[A-Za-z0-9._%+\-@]{2,120}$")
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def tailscale_login(request) -> str:
    """Login of the tailnet user behind the request – only trusted when it came through ``tailscale serve`` on this
    machine (loopback); anyone else could simply send the header."""
    host = request.client.host if request.client else ""
    if host not in LOOPBACK:
        return ""
    login = (request.headers.get(LOGIN_HEADER) or "").strip()
    return login if _LOGIN.match(login) else ""


def allow(core: "Core", user: dict, login: str) -> dict:
    login = (login or "").strip()
    if not _LOGIN.match(login):
        raise WidgetError("Bitte die Tailscale-Anmeldung angeben, z. B. name@gmail.com oder name@github.")
    taken = core.db.one("SELECT user_id FROM widget_access WHERE lower(tailscale_login) = lower(?)", (login,))
    if taken and taken["user_id"] != user["id"]:
        raise WidgetError("Diese Tailscale-Anmeldung ist schon einem anderen Ægis-Konto zugeordnet.")
    if taken:
        return {"login": login, "neu": False}
    if core.db.val("SELECT count(*) FROM widget_access WHERE user_id = ?", (user["id"],)) >= MAX_LOGINS:
        raise WidgetError(f"Höchstens {MAX_LOGINS} Tailscale-Anmeldungen – bitte erst eine entfernen.")
    core.db.x("INSERT INTO widget_access(id, user_id, tailscale_login, created_at, last_used_at) VALUES(?,?,?,?,0)",
              (secrets.token_hex(8), user["id"], login, now()))
    core.audit("iphone_widget", f"iPhone-Widget für Tailscale-Anmeldung {login} freigegeben", user)
    return {"login": login, "neu": True}


def access_list(core: "Core", user: dict) -> list[dict]:
    return core.db.q("SELECT id, tailscale_login AS login, created_at, last_used_at FROM widget_access "
                     "WHERE user_id = ? ORDER BY created_at", (user["id"],))


def revoke(core: "Core", user: dict, access_id: str) -> bool:
    row = core.db.one("SELECT tailscale_login FROM widget_access WHERE id = ? AND user_id = ?", (access_id, user["id"]))
    if not row:
        return False
    core.db.x("DELETE FROM widget_access WHERE id = ?", (access_id,))
    core.audit("iphone_widget", f"iPhone-Widget für {row['tailscale_login']} gesperrt", user)
    return True


def user_for_login(core: "Core", login: str) -> dict | None:
    if not login:
        return None
    row = core.db.one("SELECT a.id AS access_id, a.last_used_at, u.* FROM widget_access a JOIN users u "
                      "ON u.id = a.user_id WHERE lower(a.tailscale_login) = lower(?)", (login,))
    if not row or not row["active"]:
        return None
    if now() - (row["last_used_at"] or 0) > USED_EVERY:
        core.db.x("UPDATE widget_access SET last_used_at = ? WHERE id = ?", (now(), row["access_id"]))
    return row


# --- data -------------------------------------------------------------------------------------------------------------
def summary(core: "Core", user: dict) -> dict:
    """What the widget shows: the brain (as on the start page) and everything that is running right now."""
    from . import __version__, dashboard, progress

    brain = dashboard._brain(core, user)  # noqa: SLF001 – the same numbers as the start page widget
    tasks = []
    for group in progress.collect(core, user):
        for item in group["items"]:
            tasks.append({"titel": str(item.get("titel") or "")[:120], "prozent": item.get("prozent"),
                          "stand": str(item.get("stand") or "")[:160], "gruppe": group["label"],
                          "gruppe_key": group["key"], "link": item.get("link") or ""})
    return {
        "version": __version__, "zeit": now(),
        "gehirn": {"neuronen": brain["neurons"], "modell": brain["model_label"] or brain["model"],
                   "trainings": brain["trainings"], "training": brain["training"],
                   "bereiche": [a for a in brain["areas"] if a["examples"] > 0]},
        "aufgaben": tasks, "anzahl": len(tasks),
    }


def as_text(data: dict) -> str:
    """For Telegram and the chat: the same content in words."""
    brain = data["gehirn"]
    parts = [f"KI-Gehirn: {brain['neuronen']} Neuronen"]  # parts of their own, so that each can be translated
    if brain["modell"]:
        parts.append(f"Modell {brain['modell']}")
    if brain["trainings"]:
        parts.append(f"{brain['trainings']} fertige Trainings")
    lines = [" · ".join(parts)]
    if not data["aufgaben"]:
        lines.append("Gerade läuft nichts – das Widget zeigt nur das KI-Gehirn.")
    else:
        lines.append("Gerade läuft 1 Aufgabe:" if data["anzahl"] == 1 else f"Gerade laufen {data['anzahl']} Aufgaben:")
        for task in data["aufgaben"][:8]:
            pct = task["prozent"]
            lines.append(f"• {task['titel']}" + (f" – {round(pct)} %" if pct is not None else ""))
    return "\n".join(lines)


# --- painting ---------------------------------------------------------------------------------------------------------
def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


@lru_cache(maxsize=32)
def _font(name: str, size: int):
    from PIL import ImageFont

    return ImageFont.truetype(str(FONTS / name), size)


def _rng(seed: int):
    state = [(seed & 0xFFFFFFFF) or 1]

    def nxt() -> float:  # the same generator as widgets3d.js – same seed, same brain
        state[0] = (state[0] * 1664525 + 1013904223) & 0xFFFFFFFF
        return state[0] / 4294967296

    return nxt


def _neurons(brain: dict, cap: int = 520) -> tuple[list[dict], list[tuple[int, int]]]:
    """Neurons in a brain-shaped ellipsoid (two halves), trained areas on the cortex in their colours – a port of
    brainScene() in widgets3d.js."""
    import numpy as np

    count = max(60, min(cap, int(brain.get("neuronen") or 120)))
    areas = [a for a in brain.get("bereiche") or [] if a.get("examples", 0) > 0]
    weights = [math.sqrt(a["examples"]) for a in areas]
    total = sum(weights)
    rand = _rng(count * 31 + len(areas))
    sectors, acc = [], 0.0
    for area, weight in zip(areas, weights):
        start = acc
        acc += weight / total * math.tau
        sectors.append((start, acc, area["key"], _rgb(BRAIN_COLORS.get(area["key"], "#8fb4ff"))))
    examples = sum(a["examples"] for a in areas)
    share = min(0.78, 0.25 + 0.1 * math.log2(1 + examples / 25)) if total else 0
    training = brain.get("training")
    grow_from = math.floor(count * 0.86) if training else count
    out = []
    for i in range(count):
        while True:
            x, y, z = rand() * 2 - 1, rand() * 2 - 1, rand() * 2 - 1
            if x * x + y * y + z * z <= 1:
                break
        shell = rand() ** (1 / 3)
        length = math.sqrt(x * x + y * y + z * z) or 1
        x, y, z = x / length * shell * 1.45, y / length * shell * 0.95, z / length * shell * 1.12
        x += math.copysign(0.08, x or 1)
        color, area = BASE_RGB, "basis"
        if sectors and shell > 0.55 and rand() < share / 0.7:
            angle = (math.atan2(z, x) + math.tau) % math.tau
            sector = next((s for s in sectors if s[0] <= angle < s[1]), sectors[-1])
            color, area = sector[3], sector[2]
        out.append({"x": x, "y": y, "z": z, "color": color, "area": area, "r": 0.7 + rand() * 0.9,
                    "born": (i - grow_from) / max(1, count - grow_from) if i >= grow_from else -1})
    pts = np.array([[n["x"], n["y"], n["z"]] for n in out])
    dist = ((pts[:, None, :] - pts[None, :, :]) ** 2).sum(-1)
    np.fill_diagonal(dist, np.inf)
    nearest = np.argsort(dist, axis=1)[:, :2]
    edges = []
    for i in range(count):
        a, b = int(nearest[i, 0]), int(nearest[i, 1])
        if a > i:
            edges.append((i, a))
        if b > i and rand() < 0.7:
            edges.append((i, b))
    return out, edges


def _paint_brain(img, box: tuple[int, int, int, int], brain: dict, scale: float, yaw: float, dim: float = 1.0,
                 zoom: float = 1.3) -> None:
    """Paints the brain into ``box`` (x0, y0, x1, y1) of ``img`` (RGB): glow layer at quarter size, lines and neurons
    on top, back to front."""
    from PIL import Image, ImageDraw, ImageFilter

    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    neurons, edges = _neurons(brain)
    training = brain.get("training")
    grown = max(0.0, min(1.0, (training.get("progress") or 0) / 100)) if training else 1.0
    pitch, distance = 0.28, 4.6
    focal = (min(w, h * 1.35) / 2) / math.tan(0.5) * 0.9 * zoom  # tighter than the start page: a widget is small
    cx, cy = x0 + w / 2, y0 + h / 2
    cyaw, syaw, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)

    def project(x: float, y: float, z: float) -> tuple[float, float, float, float]:
        x1_ = x * cyaw - z * syaw
        z1 = x * syaw + z * cyaw
        y2 = y * cp - z1 * sp
        z2 = y * sp + z1 * cp
        s = focal / max(0.2, distance - z2)
        return cx + x1_ * s, cy - y2 * s, s, z2

    pts = []
    for n in neurons:
        px, py, s, z = project(n["x"], n["y"], n["z"])
        show = 1.0 if n["born"] < 0 else max(0.0, min(1.0, (grown - n["born"]) * 4))
        pts.append((px, py, s, z, show))

    # glow: core of the base model plus one soft blob per neuron, painted small and blurred
    q = 4
    glow = Image.new("RGB", (max(1, img.width // q), max(1, img.height // q)), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    core_x, core_y, core_s, _ = project(0, 0, 0)
    core_r = core_s * 0.55 / q
    core_rgb = (140, 190, 255) if training else (90, 120, 200)
    for k in range(6, 0, -1):
        f = k / 6
        level = (0.55 if training else 0.35) * (1 - f) * 0.6 * dim
        gd.ellipse([core_x / q - core_r * f, core_y / q - core_r * f, core_x / q + core_r * f, core_y / q + core_r * f],
                   fill=tuple(int(c * level) for c in core_rgb))
    for n, (px, py, s, z, show) in zip(neurons, pts):
        if show <= 0:
            continue
        depth = max(0.2, min(1.0, 0.45 + z / 2.4))
        r = max(1.2, n["r"] * s * 0.03 * 2.6 / q * (1.15 if n["area"] != "basis" else 0.8))
        level = depth * show * (0.55 if n["area"] != "basis" else 0.3) * dim
        gd.ellipse([px / q - r, py / q - r, px / q + r, py / q + r], fill=tuple(int(c * level) for c in n["color"]))
    glow = glow.filter(ImageFilter.GaussianBlur(max(1.5, 3.2 * scale / q * 3))).resize(img.size, Image.BILINEAR)
    from PIL import ImageChops

    img.paste(ImageChops.add(img, glow))

    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    line = max(1, round(0.5 * scale))
    for a, b in edges:
        pa, pb = pts[a], pts[b]
        vis = min(pa[4], pb[4])
        if vis <= 0:
            continue
        depth = max(0.12, min(1.0, 0.5 + (pa[3] + pb[3]) / 6))
        na, nb = neurons[a], neurons[b]
        col = na["color"] if na["area"] == nb["area"] and na["area"] != "basis" else BASE_RGB
        draw.line([pa[0], pa[1], pb[0], pb[1]], fill=(*col, int(255 * 0.26 * depth * vis * dim)), width=line)
    order = sorted(range(len(neurons)), key=lambda i: pts[i][3])
    for i in order:
        n = neurons[i]
        px, py, s, z, show = pts[i]
        if show <= 0:
            continue
        depth = max(0.2, min(1.0, 0.45 + z / 2.4))
        r = max(0.9 * scale, n["r"] * s * 0.03 * (0.8 if n["area"] == "basis" else 1.15) * (0.6 + 0.4 * show) * 0.9)
        alpha = int(255 * depth * show * dim)
        draw.ellipse([px - r, py - r, px + r, py + r], fill=(*n["color"], alpha))
        if r > 1.6 * scale:  # white hot centre like the glow sprites
            c = r * 0.38
            draw.ellipse([px - c, py - c, px + c, py + c], fill=(255, 255, 255, int(alpha * 0.85)))
    img.paste(layer, (0, 0), layer)


def _background(size: tuple[int, int]):
    """radial-gradient(120% 90% at 30% 10%, #172347 0%, #0b1024 55%, #060914 100%) – the start page's space."""
    import numpy as np
    from PIL import Image

    w, h = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx - 0.3 * w) / (1.2 * w)) ** 2 + ((yy - 0.1 * h) / (0.9 * h)) ** 2)
    stops = [(0.0, (0x17, 0x23, 0x47)), (0.55, (0x0B, 0x10, 0x24)), (1.0, (0x06, 0x09, 0x14))]
    out = np.zeros((h, w, 3), dtype=np.float32)
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        t = np.clip((d - p0) / (p1 - p0), 0, 1)[..., None]
        mask = ((d >= p0) & ((d < p1) | (p1 == 1.0)))[..., None]
        out = np.where(mask, np.array(c0) + (np.array(c1) - np.array(c0)) * t, out)
    out = np.where((d >= 1.0)[..., None], np.array(stops[-1][1], dtype=np.float32), out)
    return Image.fromarray(out.astype(np.uint8), "RGB")


def _fit(draw, text: str, font, width: float) -> str:
    text = " ".join(str(text).split())
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip(" ·–-,") + "…"


def _wrap(draw, text: str, font, width: float, lines: int) -> list[str]:
    words, out, cur = " ".join(str(text).split()).split(" "), [], ""
    for i, word in enumerate(words):
        test = f"{cur} {word}".strip()
        if draw.textlength(test, font=font) <= width or not cur:
            cur = test
            continue
        out.append(cur)
        cur = word
        if len(out) == lines - 1:
            cur = " ".join(words[i:])
            break
    out.append(cur)
    out = out[:lines]
    out[-1] = _fit(draw, out[-1], font, width)
    return out


def _clock(ts: float, tz: str) -> str:
    try:
        zone = ZoneInfo(tz) if tz else None
    except Exception:  # noqa: BLE001 – unknown zone: local time of the server
        zone = None
    return datetime.fromtimestamp(ts, zone).strftime("%H:%M")


def _pct(value) -> str:
    return f"{round(value)} %"


def render(data: dict, family: str = "medium", scale: int = 3, tz: str = "", yaw: float | None = None) -> bytes:
    """The widget as PNG. Nothing running: only the brain. Something running: the tasks with progress, the brain
    beside (medium), above (large) or behind them (small)."""
    from PIL import Image, ImageDraw

    family = FAMILIES.get(family, family)
    if family not in SIZES:
        raise WidgetError("Größe: small, medium oder large.")
    scale = max(1, min(3, int(scale or 3)))
    pw, ph = SIZES[family]
    W, H = pw * scale, ph * scale
    S = float(scale)
    img = _background((W, H))
    brain, tasks = data["gehirn"], data["aufgaben"]
    if yaw is None:  # every refresh looks at the brain from a slightly different side – it "lives"
        yaw = 0.5 + (data.get("zeit", time.time()) / 900) % math.tau
    busy = bool(tasks)
    draw = ImageDraw.Draw(img)
    pad = 15 * S

    def f(name: str, size: float):
        return _font(name, max(6, round(size * S)))

    def live_dot(x: float, y: float) -> None:
        r = 3.6 * S
        draw.ellipse([x - r * 1.9, y - r * 1.9, x + r * 1.9, y + r * 1.9], fill=(30, 70, 62))
        draw.ellipse([x - r, y - r, x + r, y + r], fill=LIVE)

    def bar(x: float, y: float, width: float, pct, color) -> None:
        hgt = 4 * S
        draw.rounded_rectangle([x, y, x + width, y + hgt], radius=hgt / 2, fill=(36, 44, 74))
        if pct is not None:
            fill = max(hgt, width * max(0.0, min(100.0, float(pct))) / 100)
            draw.rounded_rectangle([x, y, x + fill, y + hgt], radius=hgt / 2, fill=color)

    if not busy:
        _paint_brain(img, (0, 0, W, H), brain, S, yaw)
        draw = ImageDraw.Draw(img)
        if family != "small":  # just a whisper of text – the brain is the picture
            title = f("Inter-SemiBold.ttf", 13)
            meta = f("Inter-Medium.ttf", 11)
            draw.text((pad, H - pad - 30 * S), "KI-Gehirn", font=title, fill=INK)
            line = f"{brain['neuronen']} Neuronen" + (f" · {brain['trainings']} Trainings" if brain["trainings"] else "")
            draw.text((pad, H - pad - 13 * S), line, font=meta, fill=DIM)
            stamp = _clock(data.get("zeit", time.time()), tz)
            draw.text((W - pad - draw.textlength(stamp, font=meta), H - pad - 13 * S), stamp, font=meta, fill=DIM)
        return _png(img)

    count = len(tasks)
    head = "Läuft gerade"
    if family == "small":
        _paint_brain(img, (int(20 * S), int(-6 * S), W + int(30 * S), int(112 * S)), brain, S * 0.8, yaw, dim=0.55)
        draw = ImageDraw.Draw(img)
        live_dot(pad + 4 * S, pad + 6 * S)
        draw.text((pad + 14 * S, pad - 1 * S), f"{count} läuft" if count == 1 else f"{count} laufen",
                  font=f("Inter-SemiBold.ttf", 13), fill=INK)
        task = tasks[0]
        width = W - 2 * pad
        title_font = f("Inter-SemiBold.ttf", 15)
        lines = _wrap(draw, task["titel"], title_font, width, 2)
        y = H - pad - 22 * S - len(lines) * 18 * S
        for text in lines:
            draw.text((pad, y), text, font=title_font, fill=INK)
            y += 18 * S
        color = _rgb(GROUP_COLORS.get(task["gruppe_key"], "#8fb4ff"))
        meta = f("Inter-Medium.ttf", 11)
        if task["prozent"] is not None:
            label = _pct(task["prozent"])
            lw = draw.textlength(label, font=meta)
            bar(pad, y + 9 * S, width - lw - 8 * S, task["prozent"], color)
            draw.text((W - pad - lw, y + 3 * S), label, font=meta, fill=INK)
        else:
            draw.text((pad, y + 3 * S), _fit(draw, task["stand"] or task["gruppe"], meta, width), font=meta, fill=DIM)
        return _png(img)

    if family == "medium":
        side = int(150 * S)
        _paint_brain(img, (int(-8 * S), 0, side, H), brain, S * 0.85, yaw)
        draw = ImageDraw.Draw(img)
        x = side + 4 * S
        rows, top = 3, pad
    else:  # large: brain on top, tasks below
        brain_h = int(150 * S)
        _paint_brain(img, (0, int(-4 * S), W, brain_h), brain, S, yaw)
        draw = ImageDraw.Draw(img)
        x, rows, top = pad, 5, brain_h + 2 * S
    width = W - x - pad
    head_font = f("Inter-SemiBold.ttf", 13)
    live_dot(x + 4 * S, top + 8 * S)
    draw.text((x + 14 * S, top), head, font=head_font, fill=INK)
    meta = f("Inter-Medium.ttf", 11)
    stamp = _clock(data.get("zeit", time.time()), tz)
    draw.text((W - pad - draw.textlength(stamp, font=meta), top + 2 * S), stamp, font=meta, fill=DIM)
    shown = tasks[:rows] if count <= rows else tasks[:rows - 1]
    y = top + 24 * S
    row_h = (H - pad - y) / rows if family == "large" else 37 * S
    title_font = f("Inter-SemiBold.ttf", 13)
    for task in shown:
        color = _rgb(GROUP_COLORS.get(task["gruppe_key"], "#8fb4ff"))
        r = 3 * S
        draw.ellipse([x, y + 6.5 * S - r, x + 2 * r, y + 6.5 * S + r], fill=color)
        tx = x + 11 * S
        pct = task["prozent"]
        label = _pct(pct) if pct is not None else ""
        lw = draw.textlength(label, font=meta) if label else 0
        draw.text((tx, y - 1 * S), _fit(draw, task["titel"], title_font, width - 11 * S - (lw + 8 * S if label else 0)),
                  font=title_font, fill=INK)
        if label:
            draw.text((W - pad - lw, y), label, font=meta, fill=INK)
        if pct is not None:
            bar(tx, y + 20 * S, width - 11 * S, pct, color)
        else:
            draw.text((tx, y + 15 * S), _fit(draw, task["stand"] or task["gruppe"], meta, width - 11 * S), font=meta,
                      fill=DIM)
        y += row_h
    if count > len(shown):
        more = count - len(shown)
        draw.text((x + 11 * S, y - 1 * S), f"+ {more} weitere", font=f("Inter-Medium.ttf", 12), fill=DIM)
    return _png(img)


def render_brain(brain: dict, width: int = 342, height: int = 162, scale: int = 3, yaw: float | None = None,
                 zeit: float | None = None) -> bytes:
    """Only the brain on its space background, ``width`` × ``height`` points – the picture of the Claude widget."""
    width, height = max(40, min(400, int(width))), max(40, min(600, int(height)))
    scale = max(1, min(3, int(scale or 3)))
    W, H = width * scale, height * scale
    img = _background((W, H))
    if yaw is None:
        yaw = 0.5 + ((zeit or time.time()) / 900) % math.tau
    zoom = 1.3 if width / height > 1.6 else 1.45
    _paint_brain(img, (0, 0, W, H), brain, float(scale), yaw, zoom=zoom)
    return _png(img)


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


_CACHE: dict[str, tuple[float, bytes]] = {}


def picture(core: "Core", user: dict, family: str, scale: int = 3, tz: str = "") -> tuple[bytes, dict]:
    """Widget picture for a user – the same data within a minute is painted only once (the Pi is slow)."""
    data = summary(core, user)
    minute = int(data["zeit"] // 60)
    fingerprint = json.dumps([data["gehirn"], data["aufgaben"], family, scale, tz, minute], sort_keys=True, default=str)
    key = hashlib.sha256(f"{user['id']}|{fingerprint}".encode()).hexdigest()
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1], data
    png = render(data, family, scale, tz)
    if len(_CACHE) > 24:
        _CACHE.clear()
    _CACHE[key] = (time.time(), png)
    return png, data
