"""Chat-Symbole (2026-12-01): Werkzeug-, Datenbank- und Ægis-Symbole dürfen im Chat nicht über dem Text liegen.

Ursache waren Regeln aus anderen Bereichen, die ohne Eingrenzung auch im Chat griffen. Die Oberfläche selbst misst
``node e2e/chat-symbole.mjs`` (PC mit 125 %, 27 Zoll, iPhone).
"""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"


def _rules(selector: str) -> list[tuple[str, str]]:
    """Alle Regeln, deren Selektorliste genau ``selector`` (allein, ohne Eltern) enthält."""
    found = []
    for path in sorted((WEB / "css").glob("*.css")):
        css = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if selector in [s.strip() for s in selectors.split(",")]:
                found.append((path.name, body))
    return found


def test_no_global_step_icon_rule():
    """Die 36-px-Symbole der Install-Anleitung galten früher für jedes .step-icon – auch im Chat (24-px-Spalte)."""
    assert _rules(".step-icon") == []
    chat = _rules(".steps .step-icon")
    assert chat and "width: 24px" in chat[0][1]
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    grid = re.search(r"\.step \{[^}]*grid-template-columns: (\d+)px", css)
    assert grid and grid.group(1) == "24", "Spalte und Symbol gleich breit"


def test_chat_steps_do_not_use_timeline_class():
    """.timeline ist der Akten-Verlauf (Punkte, Linie, Einzug) – im Ablauf rechts lagen die Punkte über den Symbolen."""
    chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
    assert "steps timeline" not in chat
    assert "class: 'steps ablauf'" in chat
    assert _rules(".steps.ablauf .step")
