"""Handy ohne leere Flächen (2026-12-01): iPhone-App mit zu kurz gemeldeter Seitenhöhe (iOS 26+).

Die Oberfläche selbst prüft ``node e2e/handy-hoehe.mjs`` (Fenster 402×812 auf 402×874-Bildschirm, Ränder wie am iPhone).
Hier stehen die Regeln, die beim Weiterbauen leicht verloren gehen.
"""
from __future__ import annotations

from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"


def test_short_viewport_is_detected_only_in_the_iphone_app():
    js = (WEB / "js" / "pwa.js").read_text(encoding="utf-8")
    start = js.index("export function shortViewportGap")
    body = js[start:js.index("\n}\n", start)]
    assert "!ios || !standalone" in body, "nur in der Home-Bildschirm-App auf iPhone/iPad"
    assert "gap > 120) return null" in body, "Tastatur/geteilter Bildschirm ändern den Stand nicht"
    assert "classList.contains('keyboard')" in js, "bei offener Tastatur nicht neu entscheiden"
    assert "watchShortViewport();" in js and "'orientationchange'" in js


def test_short_viewport_uses_the_strip_for_the_tabbar():
    """Den Streifen malt iOS in der Hintergrundfarbe der Seite – also Seite = Tab-Leiste = --chart-surface."""
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    assert ".ios-kurz .tabbar { padding-bottom: 2px; background: var(--chart-surface);" in css, "kein doppelter Abstand, deckend"
    assert "html.ios-kurz, html.ios-kurz body { background: var(--chart-surface); }" in css
    # schon ohne Skript beim Start der iPhone-App (iOS merkt sich die Farbe dann)
    block = css[css.index("@supports (-webkit-touch-callout: none)"):]
    assert "@media (display-mode: standalone)" in block[:200] and "html, body { background: var(--chart-surface); }" in block[:300]
    js = (WEB / "js" / "pwa.js").read_text(encoding="utf-8")
    assert "'#f7f8fb'" in js and "'#151a2b'" in js, "theme-color = Farbe der Tab-Leiste"


def test_hidden_offline_bar_leaves_the_status_bar():
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    rule = css[css.index(".offline-bar {"):]
    rule = rule[:rule.index("}")]
    assert "calc(-100% - max(10px, env(safe-area-inset-top))" in rule


def test_never_stretch_below_the_reported_height():
    """0.60.2 streckte die Oberfläche auf Bildschirmhöhe – iOS malt den Streifen aber darüber, die Tab-Symbole waren
    halb verdeckt (2026-12-02). Die Oberfläche bleibt an der Kante, die iOS meldet."""
    for path in [WEB / "js" / "pwa.js", WEB / "css" / "app.css", WEB / "css" / "native.css"]:
        text = path.read_text(encoding="utf-8")
        assert "--ios-hoehe" not in text and ".ios-voll" not in text, path.name
    profile = (WEB / "js" / "views" / "profile.js").read_text(encoding="utf-8")
    assert "viewportReport()" in profile, "Profil → Anzeige zeigt die Messwerte der iPhone-App"
