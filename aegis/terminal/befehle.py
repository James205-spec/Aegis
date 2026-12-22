"""``run <werkzeug> …`` im Terminal: Ægis-Werkzeuge per Befehl starten, Ausgabe farbig als Text (ANSI).

Eigene Darstellung haben ``osint`` (Domain, IP oder Firma – erkennt die Art selbst), ``person`` (Personenprüfung),
``sanktion``, ``adresse3d``, ``system``, ``server`` und ``werkzeuge``. Jedes andere Chat-Werkzeug geht mit
``run <name> schluessel=wert …`` (z. B. ``run wetter ort=Kiel``) – dieselben Rechte wie im Chat.

Die Oberfläche versteht zwei Steuersequenzen (OSC 7777), die in einem normalen Terminal unsichtbar bleiben:
``aegis-3d;<modell-id>`` zeigt das 3D-Modell neben dem Terminal, Links laufen über OSC 8 mit ``aegis:#/…``.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import textwrap
import time
from typing import TYPE_CHECKING, AsyncIterator

from .. import __version__, servertext

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

ESC = "\x1b"
RESET = f"{ESC}[0m"
BOLD = f"{ESC}[1m"
DIM = f"{ESC}[2m"


def rgb(r: int, g: int, b: int) -> str:
    return f"{ESC}[38;2;{r};{g};{b}m"


CYAN, VIOLET, GREEN, AMBER, RED, GRAY, WHITE = (rgb(79, 209, 255), rgb(167, 139, 250), rgb(74, 222, 128),
                                                 rgb(251, 191, 36), rgb(248, 113, 113), rgb(148, 163, 184),
                                                 rgb(241, 245, 249))
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SEVERITY = {"hoch": (RED, "▲"), "mittel": (AMBER, "◆"), "niedrig": (CYAN, "●"), "info": (GRAY, "·"), "ok": (GREEN, "✔")}
RISK = {"gering": GREEN, "mittel": AMBER, "hoch": RED}
CLEAR_LINE = f"\r{ESC}[2K"


class RunError(Exception):
    pass


def link(target: str, text: str) -> str:
    """Klickbarer Link (OSC 8). ``aegis:#/…`` öffnet die Oberfläche die Seite in Ægis selbst."""
    return f"{ESC}]8;;{target}{ESC}\\{text}{ESC}]8;;{ESC}\\"


def visible_len(text: str) -> int:
    return len(re.sub(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x1b]*\x1b\\\\", "", text))


class Out:
    def __init__(self, cols: int):
        self.width = max(40, min(cols - 2, 96))

    def head(self, tool: str, subtitle: str = "") -> str:
        title = f" ÆGIS {GRAY}//{CYAN} {tool.upper()} "
        line = "─" * max(4, self.width - visible_len(title) - 3)
        sub = f"\r\n{GRAY}  {servertext.translate(subtitle)}{RESET}" if subtitle else ""
        return f"\r\n{CYAN}╭─{BOLD}{title}{RESET}{CYAN}{line}╮{RESET}{sub}\r\n"

    def foot(self, text: str = "") -> str:
        inner = f" {servertext.translate(text)} " if text else ""
        line = "─" * max(4, self.width - visible_len(inner) - 3)
        return f"{CYAN}╰─{RESET}{GRAY}{inner}{RESET}{CYAN}{line}╯{RESET}\r\n"

    def kv_meter(self, key: str, value: str, pct: int) -> str:
        """Wert mit Füllstand; auf dem Handy steht der Balken in einer eigenen Zeile."""
        if self.width < 60:
            return self.kv(key, value) + f"  {' ' * 12}{self.meter(pct)}\r\n"
        return self.kv(key, f"{value}  {self.meter(pct)}")

    def kv(self, key: str, value: str, color: str = WHITE, width: int = 14) -> str:
        key, value = servertext.translate(key), servertext.translate(value)
        if self.width < 60:  # Handy: Wert in die nächste Zeile statt umbrechen
            width = min(width, 12)
        key = key if len(key) < width else key[:width - 2] + "…"
        return f"  {GRAY}{key:<{width}}{RESET}{color}{value}{RESET}\r\n"

    def wrap(self, text: str, indent: int = 2, color: str = WHITE) -> str:
        lines = textwrap.wrap(" ".join(str(text or "").split()), self.width - indent) or [""]
        return "".join(f"{' ' * indent}{color}{line}{RESET}\r\n" for line in lines)

    def ok(self, text: str) -> str:
        return f"{CLEAR_LINE}  {GREEN}✔{RESET} {servertext.compose(text)}\r\n"

    def fail(self, text: str) -> str:
        return f"{CLEAR_LINE}  {RED}✖ {servertext.compose(text)}{RESET}\r\n"

    def meter(self, pct: int) -> str:
        """Füllstand in Prozent – schmaler, wenn das Terminal schmal ist (Handy)."""
        width = 18 if self.width >= 70 else 8
        pct = max(0, min(100, pct))
        filled = round(width * pct / 100)
        color = RED if pct >= 90 else AMBER if pct >= 75 else CYAN
        return f"{color}{'█' * filled}{GRAY}{'░' * (width - filled)}{RESET} {pct} %"

    def bar(self, done: int, total: int, width: int = 22) -> str:
        total = max(total, 1)
        filled = round(width * done / total)
        return f"{CYAN}{'█' * filled}{GRAY}{'░' * (width - filled)}{RESET} {done}/{total}"


# --- Argumente ---------------------------------------------------------------------------------------------------
FLAGS = {"berechtigt", "schnell", "phishing", "json"}


def parse(args: list[str]) -> tuple[list[str], dict]:
    positional: list[str] = []
    options: dict = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg.startswith("--") and len(arg) > 2:
            key, _, value = arg[2:].partition("=")
            key = key.lower()
            if value:
                options[key] = value
            elif key in FLAGS or i + 1 >= len(args) or args[i + 1].startswith("--"):
                options[key] = True
            else:
                options[key] = args[i + 1]
                i += 1
        else:
            positional.append(arg)
        i += 1
    return positional, options


def _purpose(value, default: str) -> str:
    from ..osint.service import PURPOSES

    if not value or value is True:
        return default
    text = str(value).lower().strip()
    for key, label in PURPOSES.items():
        if text in (key, label.lower()) or key.startswith(text) or label.lower().startswith(text):
            return key
    raise RunError("Unbekannter Zweck. Möglich: " + ", ".join(PURPOSES))


def detect_kind(target: str) -> str:
    text = target.strip()
    try:
        ipaddress.ip_address(text)
        return "ip"
    except ValueError:
        pass
    if " " not in text and (re.match(r"^(https?://)?[\w.-]+\.[a-z]{2,}(/.*)?$", text, re.I) or "@" in text):
        return "domain"
    return "company"


# --- Befehle -----------------------------------------------------------------------------------------------------
HELP = [
    ("osint <ziel>", "Domain, IP oder Firma prüfen (erkennt die Art selbst)", "run osint polarstern-logistik.de"),
    ("person \"Vor Nachname\"", "Personenprüfung (--anlass \"…\" --berechtigt)", "run person \"Hanna Wendelmoor\" --anlass \"Pachtvertrag Hof\" --berechtigt"),
    ("sanktion \"Name\"", "Name gegen Sanktionslisten abgleichen", "run sanktion \"Max Mustermann\""),
    ("adresse3d <adresse>", "3D-Modell einer beliebigen Adresse (auch: 3d)", "run adresse3d Kiellinie 1, 24105 Kiel"),
    ("system", "Zustand dieses Geräts: Version, Last, Speicher", "run system"),
    ("server", "Gespeicherte SSH-Server (ssh <kurzname>)", "run server"),
    ("werkzeuge", "Alle Chat-Werkzeuge, die run kennt", "run werkzeuge"),
    ("<werkzeug> k=v …", "Jedes Chat-Werkzeug direkt aufrufen", "run wetter ort=Kiel"),
]
ALIASES = {"3d": "adresse3d", "adresse": "adresse3d", "help": "hilfe", "-h": "hilfe", "--help": "hilfe",
           "tools": "werkzeuge", "domain": "osint", "ip": "osint", "firma": "osint", "sanktionen": "sanktion",
           "status": "system", "hosts": "server", "personen": "person"}


async def run(core: "Core", user: dict, args: list[str], cols: int = 80) -> AsyncIterator[str]:
    out = Out(cols)
    if not args or not args[0].strip():
        args = ["hilfe"]
    name = args[0].lower().strip()
    command = ALIASES.get(name, name)
    rest = args[1:]
    started = time.monotonic()
    try:
        if command == "hilfe":
            async for chunk in _help(out):
                yield chunk
            return
        handler = COMMANDS.get(command)
        if handler is None:
            async for chunk in _tool(core, user, out, command, rest):
                yield chunk
        else:
            kind = {"domain": "domain", "ip": "ip", "firma": "company"}.get(name)
            gen = handler(core, user, out, rest, kind) if command == "osint" else handler(core, user, out, rest)
            async for chunk in gen:
                yield chunk
    except RunError as exc:
        yield out.fail(str(exc))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 – ein Fehler im Werkzeug darf das Terminal nicht hängen lassen
        yield out.fail(f"Fehler: {exc}")
    else:
        return
    finally:
        if command not in ("hilfe",):
            core.audit("terminal_run", f"run {' '.join(args)[:200]} ({time.monotonic() - started:.1f} s)", user)


async def _help(out: Out) -> AsyncIterator[str]:
    yield out.head("run", "Ægis-Werkzeuge direkt aus dem Terminal starten")
    for usage, text, _example in HELP:
        yield f"  {CYAN}run {usage:<24}{RESET}{GRAY}{servertext.translate(text)}{RESET}\r\n"
    yield "\r\n"
    yield f"  {GRAY}{servertext.translate('Beispiele')}{RESET}\r\n"
    for _u, _t, example in HELP[:4]:
        yield f"  {VIOLET}${RESET} {example}\r\n"
    yield out.foot("Strg+C bricht ab")


async def _spin_until(task: asyncio.Task, out: Out, label, started: float) -> AsyncIterator[str]:
    """Drehendes Zeichen mit Laufzeit, bis ``task`` fertig ist. ``label`` darf eine Funktion sein (live)."""
    frame = 0
    while not task.done():
        text = label() if callable(label) else label
        yield f"{CLEAR_LINE}  {CYAN}{SPIN[frame % len(SPIN)]}{RESET} {text} {GRAY}{time.monotonic() - started:5.1f} s{RESET}"
        frame += 1
        await asyncio.wait({task}, timeout=0.12)
    yield CLEAR_LINE


async def _osint(core: "Core", user: dict, out: Out, args: list[str], kind: str | None = None) -> AsyncIterator[str]:
    from ..agent.tools import ToolContext, _deep_option
    from ..osint import service

    positional, opts = parse(args)
    target = " ".join(positional).strip()
    if not target:
        raise RunError("Was soll ich prüfen? Beispiel: run osint polarstern-logistik.de")
    kind = kind or detect_kind(target)
    purpose = _purpose(opts.get("zweck"), "lieferantenpruefung")
    options: dict = {}
    if kind == "domain" and opts.get("phishing"):
        options["lookalikes"] = True
    if kind == "company":
        for key, opt in (("domain", "website"), ("country", "land"), ("vat_id", "ustid")):
            if opts.get(opt) and opts[opt] is not True:
                options[key] = str(opts[opt])
    if opts.get("tief"):
        deep = _deep_option(ToolContext(core, user), opts["tief"], opts.get("frage") if opts.get("frage") is not True else None)
        if isinstance(deep, str):
            raise RunError(deep)
        options.update(deep)
    try:
        case = service.create_case(core, user, kind, target, purpose, str(opts.get("notiz") or ""), options,
                                   channel="terminal")
    except service.OsintError as exc:
        raise RunError(str(exc)) from exc
    async for chunk in _follow_case(core, user, out, case, options, f"{case['kind_label']} · Zweck: {case['purpose_label']}"):
        yield chunk


async def _follow_case(core: "Core", user: dict, out: Out, case: dict, options: dict, subtitle: str) -> AsyncIterator[str]:
    from ..osint import service

    yield out.head("osint", subtitle)
    yield out.kv("Ziel", case["target"], BOLD + WHITE)
    yield out.kv("Fall", case["id"], GRAY)
    yield "\r\n"
    started = time.monotonic()
    task = asyncio.create_task(service.run_case(core, case["id"], options))
    shown: set[str] = set()
    frame = 0
    try:
        while not task.done():
            steps = list(service._progress(core).get(case["id"], {}).get("steps", []))
            for step in steps:
                if step["state"] == "fertig" and step["id"] not in shown:
                    shown.add(step["id"])
                    yield out.ok(step["label"])
            current = next((s["label"] for s in steps if s["state"] != "fertig"), "Auswerten")
            done = sum(1 for s in steps if s["state"] == "fertig")
            yield (f"{CLEAR_LINE}  {CYAN}{SPIN[frame % len(SPIN)]}{RESET} {current:<34.34} "
                   f"{out.bar(done, len(steps) or 1)} {GRAY}{time.monotonic() - started:5.1f} s{RESET}")
            frame += 1
            await asyncio.wait({task}, timeout=0.12)
        result_case = task.result()
    except asyncio.CancelledError:
        task.cancel()
        raise
    yield CLEAR_LINE
    async for chunk in _case_summary(core, out, result_case, time.monotonic() - started):
        yield chunk


async def _case_summary(core: "Core", out: Out, case: dict, seconds: float) -> AsyncIterator[str]:
    result = case.get("result") or {}
    risk = case.get("risk") or result.get("risk") or ""
    score = case.get("score") if case.get("score") is not None else result.get("score")
    color = RISK.get(risk, WHITE)
    yield f"  {GREEN}✔{RESET} {BOLD}Recherche abgeschlossen{RESET} {GRAY}in {seconds:.1f} s{RESET}\r\n\r\n"
    if score is not None:
        yield out.kv("Risiko", f"{BOLD}{str(risk).upper()}{RESET}{color}  ·  {score}/100 Punkte", color)
    if case.get("summary") or result.get("summary"):
        yield out.kv("Ergebnis", "", WHITE)
        yield out.wrap(case.get("summary") or result.get("summary"), 4)
    facts = result.get("facts") or []
    if facts:
        yield f"\r\n  {VIOLET}{BOLD}ECKDATEN{RESET}\r\n"
        for fact in facts[:8]:
            yield out.kv(str(fact.get("label", "")), str(fact.get("value", ""))[:out.width - 28], width=26)
    findings = result.get("findings") or []
    if findings:
        yield f"\r\n  {VIOLET}{BOLD}BEFUNDE{RESET}\r\n"
        order = {"hoch": 0, "mittel": 1, "niedrig": 2, "info": 3, "ok": 4}
        for item in sorted(findings, key=lambda f: order.get(f.get("severity"), 5))[:10]:
            sev_color, mark = SEVERITY.get(item.get("severity"), (GRAY, "·"))
            yield f"  {sev_color}{mark}{RESET} {str(item.get('title', ''))[:out.width - 6]}\r\n"
        if len(findings) > 10:
            yield f"  {GRAY}… und {len(findings) - 10} weitere im Bericht{RESET}\r\n"
    for error in (result.get("errors") or [])[:3]:
        yield out.wrap(f"! {error.get('source_name', '')}: {error.get('message', '')}", 2, AMBER)
    yield "\r\n"
    case_id = case["id"]
    yield f"  {CYAN}→{RESET} {link('aegis:#/recherche/' + case_id, CYAN + 'Vollständigen Bericht öffnen' + RESET)}" \
          f" {GRAY}(#/recherche/{case_id}){RESET}\r\n"
    yield out.foot(f"{case['kind_label']} · {case['target']}")


async def _person(core: "Core", user: dict, out: Out, args: list[str]) -> AsyncIterator[str]:
    from ..osint import service

    positional, opts = parse(args)
    name = " ".join(positional).strip()
    if not name:
        raise RunError("Bitte einen Namen angeben: run person \"Vorname Nachname\" --anlass \"…\" --berechtigt")
    if not opts.get("berechtigt"):
        raise RunError("Eine Personenprüfung braucht ein berechtigtes Interesse. Bitte mit --berechtigt bestätigen "
                       "und den Anlass mit --anlass \"…\" angeben – beides wird protokolliert.")
    anlass = opts.get("anlass") if isinstance(opts.get("anlass"), str) else ""
    options = {"legitimate": True, "mode": "schnell" if opts.get("schnell") else "beides"}
    for key, opt in (("location", "ort"), ("birth_year", "jahrgang")):
        if isinstance(opts.get(opt), str):
            options[key] = opts[opt]
    try:
        case = service.create_case(core, user, "personcheck", name, _purpose(opts.get("zweck"), "geschaeftspartner"),
                                   anlass, options, channel="terminal")
    except service.OsintError as exc:
        raise RunError(str(exc)) from exc
    async for chunk in _follow_case(core, user, out, case, options, f"Personenprüfung · Anlass: {anlass}"):
        yield chunk


async def _sanktion(core: "Core", user: dict, out: Out, args: list[str]) -> AsyncIterator[str]:
    from ..osint import service

    positional, opts = parse(args)
    name = " ".join(positional).strip()
    if not name:
        raise RunError("Bitte einen Namen angeben: run sanktion \"Name\"")
    try:
        case = service.create_case(core, user, "person", name, "sanktionspruefung", str(opts.get("notiz") or ""), {},
                                   channel="terminal")
    except service.OsintError as exc:
        raise RunError(str(exc)) from exc
    async for chunk in _follow_case(core, user, out, case, {}, "Sanktionslistenprüfung (Compliance)"):
        yield chunk


async def _adresse3d(core: "Core", user: dict, out: Out, args: list[str]) -> AsyncIterator[str]:
    from .. import adresse3d, dashboard

    positional, _opts = parse(args)
    address = " ".join(positional).strip()
    if not address:
        raise RunError("Welche Adresse? Beispiel: run adresse3d Kiellinie 1, 24105 Kiel")
    yield out.head("adresse 3d", "Gebäude aus OpenStreetMap, amtliches Luftbild als Boden")
    yield out.kv("Adresse", address, BOLD + WHITE)
    yield "\r\n"
    started = time.monotonic()
    task = asyncio.create_task(adresse3d.build(core, user, address))
    phases = ["Adresse verorten (OpenStreetMap)", "Gebäude im Umkreis laden", "Höhen und Dächer berechnen",
              "Luftbild einpassen", "Szene zusammensetzen"]

    def phase() -> str:
        return phases[min(int((time.monotonic() - started) / 0.9), len(phases) - 1)]

    try:
        async for chunk in _spin_until(task, out, phase, started):
            yield chunk
        built = task.result()
    except asyncio.CancelledError:
        task.cancel()
        raise
    except adresse3d.AdresseError as exc:
        raise RunError(str(exc)) from exc
    model = built["model"]
    scene = model.get("site") or {}
    hq = scene.get("hq") or {}
    for label in phases:
        yield out.ok(label)
    yield "\r\n"
    yield out.kv("Ort", scene.get("label") or model.get("address", ""))
    if hq:
        area = f"{hq.get('footprint', 0):,}".replace(",", ".")
        yield out.kv("Gebäude", f"{hq.get('kind_label', 'Gebäude')} · {'' if hq.get('levels_known') else '~'}"
                                f"{hq.get('levels', '?')} Geschosse · {area} m²", AMBER)
    yield out.kv("Umgebung", f"{len(scene.get('buildings') or [])} Gebäude im Umkreis von {scene.get('radius') or 210} m")
    if (scene.get("ground") or {}).get("credit"):
        yield out.kv("Luftbild", scene["ground"]["credit"], GRAY)
    if built.get("note"):
        yield out.wrap(f"! {built['note']}", 2, AMBER)
    try:
        if not any(i["widget"] == "firmensitz_3d" for i in dashboard.layout(core, user)["items"]):
            dashboard.add(core, user, "firmensitz_3d", "", position=1)
    except Exception:  # noqa: BLE001 – Startseite ist Zugabe
        pass
    yield f"{ESC}]7777;aegis-3d;{model['id']}\x07"
    yield f"\r\n  {CYAN}→{RESET} {link('aegis:#/start', CYAN + 'Auf der Startseite ansehen' + RESET)} " \
          f"{GRAY}(Widget „Adresse in 3D“){RESET}\r\n"
    yield out.foot(f"Modell {model['id']} · {time.monotonic() - started:.1f} s")


def _fmt_bytes(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return str(value)


async def _system(core: "Core", user: dict, out: Out, args: list[str]) -> AsyncIterator[str]:
    yield out.head("system", f"{socket.gethostname()} · {platform.system()} {platform.release()} · {platform.machine()}")
    yield out.kv("Ægis", f"Version {__version__}", CYAN)
    yield out.kv("Python", platform.python_version())
    try:
        load = os.getloadavg()
        cores = os.cpu_count() or 1
        pct = min(100, round(load[0] / cores * 100))
        yield out.kv_meter("Last", f"{load[0]:.2f} {load[1]:.2f} {load[2]:.2f}", pct)
    except (AttributeError, OSError):
        pass
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            info = {line.split(":")[0]: int(line.split()[1]) * 1024 for line in fh if ":" in line}
        total, free = info.get("MemTotal", 0), info.get("MemAvailable", 0)
        if total:
            used = total - free
            yield out.kv_meter("Speicher", f"{_fmt_bytes(used)} / {_fmt_bytes(total)}", round(used / total * 100))
    except OSError:
        pass
    try:
        disk = shutil.disk_usage(core.config.data_dir)
        yield out.kv_meter("Datenträger", f"{_fmt_bytes(disk.used)} / {_fmt_bytes(disk.total)}",
                           round(disk.used / disk.total * 100))
    except OSError:
        pass
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:
            up = float(fh.read().split()[0])
        yield out.kv("Läuft seit", f"{int(up // 86400)} T {int(up % 86400 // 3600)} Std {int(up % 3600 // 60)} Min")
    except OSError:
        pass
    temp = None
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", encoding="utf-8") as fh:
            temp = int(fh.read().strip()) / 1000
    except (OSError, ValueError):
        pass
    if temp is not None:
        yield out.kv("Temperatur", f"{temp:.1f} °C", RED if temp > 75 else AMBER if temp > 60 else GREEN)
    yield out.foot("alles im grünen Bereich" if (temp or 0) < 75 else "Gerät ist warm")


async def _server(core: "Core", user: dict, out: Out, args: list[str]) -> AsyncIterator[str]:
    from . import hosts

    items = hosts.list_hosts(core, user)
    yield out.head("server", "Gespeicherte SSH-Ziele – verbinden mit ssh <kurzname>")
    if not items:
        yield f"  {GRAY}Noch keine Server gespeichert. Im Terminal-Fenster unter „Server“ anlegen.{RESET}\r\n"
        yield out.foot()
        return
    state = await hosts.status(core, user)
    for host in items:
        info = state.get(host["id"]) or {}
        dot = f"{GREEN}●{RESET}" if info.get("online") else f"{RED}●{RESET}"
        ms = f"{info['ms']} ms" if info.get("online") else "nicht erreichbar"
        yield f"  {dot} {BOLD}{host['name'][:22]:<22}{RESET} {CYAN}ssh {host['alias']:<20}{RESET} " \
              f"{GRAY}{host['target']:<24} {ms}{RESET}\r\n"
    yield out.foot(f"{len(items)} Server")


async def _werkzeuge(core: "Core", user: dict, out: Out, args: list[str]) -> AsyncIterator[str]:
    from ..agent.tools import ToolContext, tools_for

    tools = tools_for(ToolContext(core, user))
    yield out.head("werkzeuge", f"{len(tools)} Werkzeuge · run <name> schluessel=wert …")
    current = None
    for tool in sorted(tools, key=lambda t: (t.category, t.name)):
        if tool.category != current:
            current = tool.category
            yield f"\r\n  {VIOLET}{BOLD}{current.upper()}{RESET}\r\n"
        yield f"  {CYAN}{tool.name:<26}{RESET}{GRAY}{tool.label[:out.width - 30]}{RESET}\r\n"
    yield "\r\n" + out.foot("Parameter: run <name> --hilfe")


def _value(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def _pretty(value, out: Out, indent: int = 2, depth: int = 0) -> str:
    pad = " " * indent
    if depth > 4:
        return f"{pad}{GRAY}…{RESET}\r\n"
    if isinstance(value, dict):
        lines = []
        for key, item in list(value.items())[:40]:
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{VIOLET}{key}{RESET}\r\n" + _pretty(item, out, indent + 2, depth + 1))
            else:
                text = json.dumps(item, ensure_ascii=False) if not isinstance(item, str) else item
                lines.append(f"{pad}{VIOLET}{key}{RESET} {GRAY}={RESET} {WHITE}{text[:600]}{RESET}\r\n")
        return "".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value[:25]:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{CYAN}•{RESET}\r\n" + _pretty(item, out, indent + 2, depth + 1))
            else:
                lines.append(f"{pad}{CYAN}•{RESET} {item}\r\n")
        if len(value) > 25:
            lines.append(f"{pad}{GRAY}… {len(value) - 25} weitere{RESET}\r\n")
        return "".join(lines)
    return f"{pad}{value}\r\n"


async def _tool(core: "Core", user: dict, out: Out, name: str, args: list[str]) -> AsyncIterator[str]:
    from ..agent.tools import ToolContext, tools_for

    ctx = ToolContext(core, user)
    tools = {t.name: t for t in tools_for(ctx)}
    tool = tools.get(name) or tools.get(name.replace("-", "_"))
    if tool is None:
        close = [t for t in tools if name in t][:5]
        hint = f" Meintest du: {', '.join(close)}?" if close else " Übersicht: run werkzeuge"
        raise RunError(f"Unbekanntes Werkzeug „{name}“.{hint}")
    props = (tool.parameters or {}).get("properties") or {}
    required = list((tool.parameters or {}).get("required") or [])
    if any(a in ("--hilfe", "--help", "-h") for a in args):
        yield out.head(tool.name, tool.label)
        yield out.wrap(tool.description, 2, GRAY)
        yield "\r\n"
        for key, spec in props.items():
            mark = f"{AMBER}*{RESET}" if key in required else " "
            desc = spec.get("description") or spec.get("type") or ""
            if spec.get("enum"):
                desc = f"{desc} [{', '.join(map(str, spec['enum']))[:60]}]".strip()
            yield f"  {mark}{CYAN}{key:<22}{RESET}{GRAY}{str(desc)[:out.width - 26]}{RESET}\r\n"
        yield out.foot("* = Pflicht")
        return
    arguments: dict = {}
    loose: list[str] = []
    for arg in args:
        key, sep, value = arg.partition("=")
        if sep and key.lstrip("-") in props:
            arguments[key.lstrip("-")] = _value(value)
        else:
            loose.append(arg)
    if loose:  # Freier Text füllt den ersten fehlenden Pflicht-Parameter
        missing = [k for k in required if k not in arguments] or [k for k in props if k not in arguments]
        if missing:
            arguments[missing[0]] = " ".join(loose)
    missing = [k for k in required if k not in arguments]
    if missing:
        raise RunError(f"Es fehlt: {', '.join(missing)}. Hilfe: run {tool.name} --hilfe")
    yield out.head(tool.name, tool.label)
    started = time.monotonic()
    task = asyncio.create_task(tool.handler(ctx, **arguments))
    try:
        async for chunk in _spin_until(task, out, f"{tool.label} läuft", started):
            yield chunk
        result = task.result()
    except asyncio.CancelledError:
        task.cancel()
        raise
    except TypeError as exc:
        raise RunError(f"Parameter passen nicht: {exc}. Hilfe: run {tool.name} --hilfe") from exc
    if isinstance(result, dict) and result.get("fehler"):
        yield out.fail(str(result["fehler"]))
    else:
        yield _pretty(result, out)
    for info in ctx.files:
        size = _fmt_bytes(info["size"])
        yield f"  {CYAN}↓{RESET} {link('aegis-file:' + info['url'], info['name'])} {GRAY}({size}){RESET}\r\n"
    yield out.foot(f"{time.monotonic() - started:.1f} s")


COMMANDS = {"osint": _osint, "person": _person, "sanktion": _sanktion, "adresse3d": _adresse3d, "system": _system,
            "server": _server, "werkzeuge": _werkzeuge}
