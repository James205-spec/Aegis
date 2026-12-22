"""Große Monitore (2026-11-28): automatische Vergrößerung der Oberfläche auf 27/32 Zoll.

Die Oberfläche selbst prüft ``node e2e/grosse-monitore.mjs`` in zehn Bildschirmgrößen. Hier stehen die Regeln, die beim
Weiterbauen leicht verloren gehen.
"""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"


def test_scale_script_runs_before_the_app():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    scale = html.index('src="/static/js/scale.js"')
    app = html.index('src="/static/js/app.js"')
    assert scale < app
    # klassisches Skript im <head>, damit das erste Bild schon in der richtigen Größe kommt (CSP: kein Inline-Skript)
    assert scale < html.index("</head>")
    assert '<script src="/static/js/scale.js"></script>' in html


def test_auto_scale_rules():
    js = (WEB / "js" / "scale.js").read_text(encoding="utf-8")
    assert "/ 1920" in js and "/ 1080" in js, "Maßstab misst den Bildschirm an Full HD"
    assert "w / 1280" in js and "h / 900" in js, "im Fenster bleibt immer Platz für die normale Oberfläche"
    assert "w <= 820" in js, "Handy bleibt bei 100 %"
    assert "aegis.anzeige" in js, "Wahl im Profil gilt je Gerät"


def test_viewport_units_follow_the_zoom():
    """vh/vw in CSS laufen über var(--vk), sonst ragen Fenster und Dialoge bei Vergrößerung über den Rand."""
    bare = []
    for path in sorted((WEB / "css").glob("*.css")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "aurora" in line or "clamp(" in line:
                continue  # Hintergrund und gedeckelte Schriftgrößen dürfen mitwachsen
            for match in re.finditer(r"(?<![\w.-])\d+(?:\.\d+)?(?:dvh|vh|vw)\b", line):
                if "var(--vk" not in line[match.end():match.end() + 20]:
                    bare.append(f"{path.name}:{number}: {match.group(0)}")
    assert not bare, "vh/vw ohne var(--vk): " + ", ".join(bare)


def test_positioned_popups_use_zoom_factor():
    """Menüs, die per getBoundingClientRect an einen Knopf gesetzt werden, rechnen mit zoomK()."""
    for rel in ("js/app.js", "js/leitstand.js", "js/views/chat.js", "js/ui.js", "js/scene3d.js"):
        assert "zoomK()" in (WEB / rel).read_text(encoding="utf-8"), rel
    # Diagramme der Startseite rechnen nur in eigenen SVG-Koordinaten (seit 2026-12-08 ohne Fadenkreuz per Maus-Position)
    widgets = (WEB / "js" / "widgets.js").read_text(encoding="utf-8")
    assert "getBoundingClientRect" not in widgets or "zoomK()" in widgets
    w3d = (WEB / "js" / "widgets3d.js").read_text(encoding="utf-8")
    assert "devicePixelRatio || 1) * zoomK()" in w3d, "3D-Szenen bleiben bei Vergrößerung scharf"


def test_profile_has_display_size():
    js = (WEB / "js" / "views" / "profile.js").read_text(encoding="utf-8")
    assert "scalePanel()" in js and "aegisSetScale" in js
