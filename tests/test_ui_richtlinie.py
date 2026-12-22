"""UI-Richtlinie (2026-12-01): Ægis fühlt sich auf dem Handy an wie eine App, nicht wie eine Website.

Die Regeln stehen in ``docs/ui-guidelines.md`` und gelten für jedes neue Modul. Hier stehen die, die sich im Code
prüfen lassen; das Verhalten auf dem iPhone (mit langsamem Pi) prüft ``node e2e/app-gefuehl.mjs``.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "aegis" / "web"
JS = sorted((WEB / "js").rglob("*.js"))
VIEWS = sorted((WEB / "js" / "views").glob("*.js"))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_no_browser_dialogs():
    """Nie alert/confirm/prompt des Browsers – auf dem Handy wirken sie wie eine Website. Stattdessen modal(),
    confirmDialog(), promptDialog() oder actionSheet() aus js/ui.js (erscheinen dort als Blatt von unten)."""
    pattern = re.compile(r"(?<![.\w])(?:window\.)?(alert|confirm|prompt)\(")
    hits = [f"{p.relative_to(ROOT)}:{i}" for p in JS for i, line in enumerate(read(p).splitlines(), 1)
            if pattern.search(line) and not line.lstrip().startswith("//")]
    assert not hits, f"Browser-Dialog statt Ægis-Dialog: {hits}"


def test_views_fill_main_with_clear():
    """Der Platzhalter beim ersten Besuch verschwindet nur, wenn eine Seite main mit clear(main, …) füllt."""
    hits = [p.name for p in VIEWS if re.search(r"\bmain\.(append|appendChild|prepend|insertAdjacent\w*|innerHTML)\b", read(p))]
    assert not hits, f"main nicht mit clear() gefüllt: {hits}"


def test_back_links_are_marked_as_back():
    """Unterseiten: Zurück-Link mit Klasse „back“ – davon leben Zurückwischen und der Pfeil in der Kopfleiste."""
    pattern = re.compile(r"h\('a', \{ class: '([^']*)', href: '#/[^']*' \}, icon\('chevron'")
    wrong = [(p.name, m.group(1)) for p in VIEWS for m in pattern.finditer(read(p)) if "back" not in m.group(1).split()]
    assert not wrong, f"Zurück-Links ohne Klasse back: {wrong}"


def test_tabbar_has_at_most_four_tabs_plus_more_and_filled_icons():
    app = read(WEB / "js" / "app.js")
    tabs = re.search(r"const TAB_IDS = \[([^\]]*)\]", app).group(1)
    ids = re.findall(r"'(\w+)'", tabs)
    assert 1 <= len(ids) <= 4, "höchstens vier Reiter plus „Mehr“ – neue Bereiche gehören unter „Mehr“"
    mapping = dict(re.findall(r"(\w+): '(\w+)'", re.search(r"const TAB_ICON = \{([^}]*)\}", app).group(1)))
    ui = read(WEB / "js" / "ui.js")
    block = ui[ui.index("export const TAB_ICONS"):ui.index("function tabSvg")]
    for tab in [*ids, "more"]:
        name = mapping.get(tab)
        assert name, f"Reiter {tab} ohne eigenes Symbol"
        entry = re.search(rf"\n  {name}: \{{(.*?)\}},\n", block, re.S)
        assert entry and "line:" in entry.group(1) and "fill:" in entry.group(1), f"{name}: Umriss und gefüllte Fassung"
    css = read(WEB / "css" / "native.css")
    assert ".tab.active .ti-fill { opacity: 1; }" in css and ".tab .ti-fill { opacity: 0; }" in css


def test_pages_switch_instantly_from_memory():
    app = read(WEB / "js" / "app.js")
    route = app[app.index("async function route()"):app.index("async function refreshPage()")]
    for needed in ("keepPage(shownHash, leaving)", "keptPage(hash)", "coverWith(main, kept)", "skeletonLater(main, ", "reveal?.()", "pageMemory()"):
        assert needed in route, needed
    # Nichts von der Firma bleibt nach dem Abmelden im Speicher
    assert app.count("forgetPages()") >= 3
    native = read(WEB / "js" / "native.js")
    assert "localStorage" not in native and "sessionStorage" not in native and "caches." not in native, \
        "Seiten nur im Arbeitsspeicher, nie auf dem Gerät"
    assert "const MAX_PAGES = 8;" in native
    # Beim Seitenwechsel nicht jedes Mal die Glocke beim Pi abfragen
    assert "renderBell(root.querySelector('.bell'), { fresh: false })" in app
    # Zwischengespeicherte Glocke gehört genau einem Nutzer – nach Abmelden/Anmelden nie die des vorigen
    assert "bellCache?.uid === uid" in app and "bellCache = null;" in app


def test_phone_patterns_in_css():
    css = read(WEB / "css" / "native.css")
    phone = css[css.index("@media (max-width: 820px)"):]
    for rule in (".appbar.show", ".overlay { place-items: end stretch;", ".modal-actions { flex-direction: column-reverse;",
                 ".menu-open .sidebar { transform: none;", ".popover {", ".main.nav-push", ".ptr"):
        assert rule in phone, rule
    touch = css[css.index("@media (hover: none) and (pointer: coarse)"):css.index("/* --- Handy")]
    assert "user-select: none" in touch and "-webkit-touch-callout: none" in touch
    assert ":active" in touch, "Tipp-Feedback"
    app_css = read(WEB / "css" / "app.css")
    assert "select, textarea, .composer textarea" in app_css and "font-size: 16px" in app_css, "kein Zoom beim Antippen"
    html = read(WEB / "index.html")
    assert "maximum-scale=1" in html
    assert html.index("/static/css/app.css") < html.index("/static/css/native.css"), "native.css nach app.css"


def test_dialogs_become_sheets_and_can_be_swiped_away():
    ui = read(WEB / "js" / "ui.js")
    modal = ui[ui.index("export function modal("):ui.index("export function actionSheet")]
    assert "dragToClose(box, close)" in modal and "sheet-grabber" in modal
    assert "export function actionSheet" in ui
    app = read(WEB / "js" / "app.js")
    assert "onLongPress(row," in app, "Chats: lange drücken → Aktionsblatt"
    assert "dragToClose(sidebar," in app, "„Mehr“-Blatt nach unten wegziehen"


def test_guideline_is_binding():
    claude = read(ROOT / "CLAUDE.md")
    assert "docs/ui-guidelines.md" in claude
    doc = read(ROOT / "docs" / "ui-guidelines.md")
    assert "binding" in doc and "node e2e/app-gefuehl.mjs" in doc


def test_json_is_compressed_but_streams_are_not(client):
    from aegis import app as app_module
    big = client.get("/static/js/app.js", headers={"Accept-Encoding": "gzip"})
    assert big.status_code == 200 and big.headers.get("content-encoding") == "gzip"
    source = Path(app_module.__file__).read_text(encoding="utf-8")
    assert '"application/x-ndjson"' in source, "Modell-Download (NDJSON) kommt Stück für Stück"
    import starlette.middleware.gzip as gzip
    assert "text/event-stream" in gzip.DEFAULT_EXCLUDED_CONTENT_TYPES, "Chat live bleibt unkomprimiert"


# --- Bedienung auf dem Handy (2026-12-08) -------------------------------------------------------------------------------
# Fenster schließen immer mit X, Wegtippen oder Wegziehen, die App lässt sich nicht verschieben.


def test_no_hand_made_windows():
    """Fenster nur über modal()/confirmDialog()/promptDialog()/actionSheet(): Nur die haben auf dem Handy Griff, rundes X
    oben rechts, Wegtippen, Wegziehen und Escape. Selbstgebaute Overlays (so waren die Feintuning-Fenster) haben nichts
    davon – dort ließ sich das Fenster nicht schließen und die ganze App zerren."""
    pattern = re.compile(r"h\('div', \{ class: '[^']*(?<![\w-])(overlay|modal)(?![\w-])")
    hits = [f"{p.relative_to(ROOT)}:{i}" for p in JS if p.name != "ui.js"
            for i, line in enumerate(read(p).splitlines(), 1)
            if pattern.search(line) and "palette-overlay" not in line]  # Suche (⌘K): eigenes Muster wie Spotlight
    assert not hits, f"Selbstgebautes Fenster statt modal() aus ui.js: {hits}"


def test_sheet_close_button_and_ghost_taps():
    ui = read(WEB / "js" / "ui.js")
    block = ui[ui.index("export function modal("):ui.index("export function actionSheet")]
    assert "sheet-close" in block and "'aria-label': t('common.close')" in block, "X mit Namen für VoiceOver"
    assert "swallowGhostTaps()" in block, "zweiter Tipp eines Doppeltipps trifft nichts unter dem Fenster"
    assert "hashchange" in block, "Fenster geht beim Seitenwechsel mit zu"
    assert "event.target === overlay && event.cancelable" in block, "Ziehen neben dem Blatt bewegt die App nicht"
    assert "lastPointer === 'touch'" in ui, "nur Finger-Tipps werden verschluckt, nie Maus oder Tastatur"
    css = read(WEB / "css" / "native.css")
    assert ".modal > header .sheet-close {" in css and "border-radius: 50%" in css
    assert ".modal > header .sheet-close::before { content: \"\"; position: absolute; inset: -9px; }" in css, "Trefferfläche ≥ 44 pt"


def test_whole_app_does_not_rubber_band_or_double_tap_zoom():
    css = read(WEB / "css" / "native.css")
    assert "html { overscroll-behavior: none; touch-action: manipulation; }" in css


def test_bell_closes_on_second_tap():
    app = read(WEB / "js" / "app.js")
    block = app[app.index("button.onclick = async () => {"):app.index("function announce(")]
    assert "button.contains(event.target)" in block and "event.stopPropagation()" in block
    assert "dragToClose(pop, dismiss)" in block


def test_native_extras_are_wired():
    native = read(WEB / "js" / "native.js")
    app = read(WEB / "js" / "app.js")
    assert "export function swipeActions(" in native and "return swipeActions(row," in app, "Chats nach links wischen"
    assert "export function dismissKeyboardOnDrag(" in native and "dismissKeyboardOnDrag();" in app, "Tastatur beim Scrollen weg"
    ui = read(WEB / "js" / "ui.js")
    assert "nach oben wischen blendet sie aus" in ui, "Meldungen wegwischen"
