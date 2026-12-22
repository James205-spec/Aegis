"""Server-Skills (2026-12-10): Ein Admin hinterlegt einen Server (Name, Adresse, Benutzer, Passwort) und einen
Befehl oder eine Befehlsfolge. Der Agent darf mit diesem Skill auf dem Server genau diese Befehle ausführen – nichts
anderes. Ausnahme: der mitgelieferte freie Skill „Terminal & Server“ (Art ``terminal``), der beliebige Befehle erlaubt –
ausgeschaltet geliefert, nur für Admins, nicht über Telegram, auf Wunsch mit Rückfrage vor jedem Befehl.

Wie die Grenze gezogen ist (nicht aufweichen):
* Das Werkzeug ``server_skill`` nimmt keinen Befehlstext an, nur den Skill, optional Schritt-Nummern und Werte für
  Platzhalter. Ausgeführt wird, was in der Datenbank steht. Platzhalter-Werte sind kurz, ohne Leerzeichen und
  Shell-Zeichen, beginnen nicht mit „-“ (keine Optionen einschleusen) und werden zusätzlich mit ``shlex.quote`` gesetzt.
* Befehle, Server und Art eines Skills ändert nur ein Admin in der Oberfläche (Skills & Tools). Das Chat-Werkzeug
  ``manage_skills`` lässt Server- und Terminal-Skills nicht ein-/ausschalten oder bearbeiten – sonst könnte sich das
  Modell selbst freie Befehle erlauben.
* Passwörter sieht das Modell nie (``hosts.secret_of`` liest sie nur in ``fernbefehl.connect``).
* Jeder Lauf steht im Protokoll (Skill, Server, Befehle, Exit-Codes).
"""
from __future__ import annotations

import json
import re
import shlex

from ..core import Core
from ..terminal import fernbefehl, hosts
from ..terminal.sessions import TerminalError

SERVER = "server"
TERMINAL = "terminal"
MAX_COMMANDS = 30
MAX_COMMAND = 2000
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]{0,30})\}")
_VALUE = re.compile(r"^[\w.,:@%+=/-]{1,200}$")

TERMINAL_SKILL = {
    "slug": "terminal", "name": "Terminal & Server (frei)", "icon": "terminal", "kind": TERMINAL, "enabled": 0,
    "description": "Beliebige Befehle auf gespeicherten Servern oder auf diesem Gerät ausführen – nur für Admins und "
                   "nur, solange dieser Skill eingeschaltet ist.",
    "instructions": (
        "Mit diesem Skill darfst du mit server_befehl beliebige Befehle auf den gespeicherten Servern des Terminals "
        "ausführen (server = Name oder Kurzname) oder auf dem Gerät, auf dem Ægis läuft (server = dieses-geraet).\n"
        "Arbeite in kleinen Schritten: erst nachsehen (ls, cat, systemctl status, df -h), dann ändern. Ein Befehl "
        "läuft ohne Terminal – nichts, was nachfragt (sudo mit Passwort, Editoren, less). Nutze nicht-interaktive "
        "Schalter (-y, --no-pager).\n"
        "Löschen, Neustarts, Paketinstallationen und alles, was Daten verändert, kündigst du vorher in einem Satz an. "
        "Fragt das Werkzeug zurück, stellst du genau diese Frage und wartest auf die Antwort.\n"
        "Fasse am Ende zusammen, was du getan hast und was der Server gemeldet hat (Exit-Codes, wichtige Zeilen)."),
    "config": {"confirm": True, "timeout": 120},
}


# --- Konfiguration -------------------------------------------------------------------------------------------------
def config_of(skill: dict) -> dict:
    try:
        data = json.loads(skill.get("config") or "{}")
    except (TypeError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def placeholders(commands: list[str]) -> list[str]:
    seen: list[str] = []
    for command in commands:
        for name in _PLACEHOLDER.findall(command):
            if name not in seen:
                seen.append(name)
    return seen


def validate_config(core: Core, user: dict, kind: str, raw: dict | None) -> dict:
    """Prüft die Angaben eines Server- oder Terminal-Skills aus der Oberfläche (nur Admins)."""
    raw = raw or {}
    timeout = max(5, min(int(raw.get("timeout") or fernbefehl.DEFAULT_TIMEOUT), fernbefehl.MAX_TIMEOUT))
    if kind == TERMINAL:
        return {"confirm": bool(raw.get("confirm", True)), "timeout": timeout}
    host = hosts.host_by_id(core, str(raw.get("host_id") or ""))
    if not host:
        raise TerminalError("Bitte einen gespeicherten Server wählen (oder neu anlegen).")
    commands = raw.get("commands") or []
    if isinstance(commands, str):
        commands = commands.splitlines()
    commands = [str(c).strip() for c in commands if str(c).strip()]
    if not commands:
        raise TerminalError("Bitte mindestens einen Befehl eintragen.")
    if len(commands) > MAX_COMMANDS:
        raise TerminalError(f"Höchstens {MAX_COMMANDS} Befehle je Skill.")
    for command in commands:
        if len(command) > MAX_COMMAND:
            raise TerminalError(f"Ein Befehl ist zu lang (höchstens {MAX_COMMAND} Zeichen).")
        if "\n" in command or "\r" in command:
            raise TerminalError("Je Zeile genau ein Befehl.")
    return {"host_id": host["id"], "commands": commands, "mode": "auswahl" if raw.get("mode") == "auswahl" else "alle",
            "stop_on_error": bool(raw.get("stop_on_error", True)), "everyone": bool(raw.get("everyone", False)),
            "timeout": timeout}


def instructions_for(core: Core, skill: dict) -> str:
    """Anleitung, die das Modell beim Laden eines Server-Skills bekommt (aus den hinterlegten Befehlen erzeugt)."""
    config = config_of(skill)
    host = hosts.host_by_id(core, config.get("host_id", "")) or {"name": "(Server fehlt)", "target": "?"}
    lines = [f"Dieser Skill führt auf dem Server „{host['name']}“ ({host['target']}) genau diese Befehle aus:"]
    lines += [f"  {i}. {c}" for i, c in enumerate(config.get("commands") or [], 1)]
    names = placeholders(config.get("commands") or [])
    lines.append(f"Rufe dafür server_skill mit skill=\"{skill['slug']}\" auf. Andere Befehle auf diesem Server sind mit "
                 "diesem Skill nicht erlaubt – das Werkzeug nimmt auch keine an.")
    if config.get("mode") == "auswahl":
        lines.append("Du darfst einzelne Schritte wählen (schritte=[Nummern]); ohne Angabe laufen alle nacheinander.")
    else:
        lines.append("Die Befehle laufen immer vollständig nacheinander.")
    if names:
        lines.append("Platzhalter, die du mit werte={…} füllst: " + ", ".join(names)
                     + ". Werte: ein Wort ohne Leerzeichen (Buchstaben, Ziffern, . , : @ % + = / -), nicht mit „-“ am Anfang.")
    if skill.get("instructions"):
        lines.append("Hinweise des Admins: " + skill["instructions"])
    lines.append("Berichte danach knapp: Exit-Code je Schritt und die wichtigsten Zeilen der Ausgabe.")
    return "\n".join(lines)


def render(commands: list[str], values: dict | None) -> list[str]:
    values = {str(k): str(v) for k, v in (values or {}).items()}
    missing = [n for n in placeholders(commands) if not values.get(n)]
    if missing:
        raise TerminalError("Es fehlen Werte für: " + ", ".join(missing) + ".")
    for name, value in values.items():
        if not _VALUE.match(value) or value.startswith("-"):
            raise TerminalError(f"Der Wert für „{name}“ ist nicht erlaubt (ein Wort ohne Leerzeichen und Sonderzeichen, "
                                "nicht mit „-“ am Anfang).")
    return [_PLACEHOLDER.sub(lambda m: shlex.quote(values[m.group(1)]), c) for c in commands]


# --- Ausführen -----------------------------------------------------------------------------------------------------
def find_skill(core: Core, ref: str, kind: str = SERVER) -> dict | None:
    ref = (ref or "").strip().lstrip("/").lower()
    rows = core.db.q("SELECT * FROM skills WHERE kind = ? AND enabled = 1", (kind,))
    for row in rows:
        if ref in (row["slug"].lower(), row["name"].lower(), str(row["id"])):
            return row
    return None


async def run_skill(core: Core, user: dict, skill: dict, steps: list[int] | None = None, values: dict | None = None,
                    channel: str = "web") -> dict:
    config = config_of(skill)
    if user.get("role") != "admin" and not config.get("everyone"):
        raise TerminalError(f"Den Server-Skill „{skill['name']}“ dürfen nur Admins verwenden.")
    host = hosts.host_by_id(core, config.get("host_id", ""))
    if not host:
        raise TerminalError(f"Der Server dieses Skills ist nicht mehr gespeichert – bitte den Skill „{skill['name']}“ "
                            "unter Skills & Tools neu einrichten.")
    commands = list(config.get("commands") or [])
    chosen = list(range(1, len(commands) + 1))
    if steps and config.get("mode") == "auswahl":
        wrong = [s for s in steps if not isinstance(s, int) or not 1 <= s <= len(commands)]
        if wrong:
            raise TerminalError(f"Diese Schritte gibt es nicht: {wrong}. Der Skill hat {len(commands)} Befehle.")
        chosen = list(dict.fromkeys(steps))
    picked = render([commands[i - 1] for i in chosen], values)
    results = await fernbefehl.run_on_host(core, host, picked, timeout=config.get("timeout") or fernbefehl.DEFAULT_TIMEOUT,
                                           stop_on_error=config.get("stop_on_error", True))
    for entry, number in zip(results, chosen):
        entry["schritt"] = number
    ok = all(r["exit"] == 0 for r in results) and len(results) == len(picked)
    core.audit("server_skill", f"{skill['name']} auf {host['name']} ({channel}): "
               + "; ".join(f"{r['schritt']}→{r['exit']}" for r in results), user)
    return {"skill": skill["name"], "server": host["name"], "ziel": host["target"], "erfolgreich": ok,
            "schritte": results, "nicht_ausgefuehrt": [n for n in chosen[len(results):]]}


async def run_free(core: Core, user: dict, server: str, command: str) -> dict:
    """Ein beliebiger Befehl (freier Terminal-Skill) – die Prüfungen (Admin, Skill an, Kanal) macht das Werkzeug."""
    skill = core.db.one("SELECT * FROM skills WHERE kind = ? AND enabled = 1", (TERMINAL,))
    timeout = config_of(skill or {}).get("timeout") or fernbefehl.DEFAULT_TIMEOUT
    command = (command or "").strip()
    if not command:
        raise TerminalError("Welcher Befehl?")
    if len(command) > MAX_COMMAND:
        raise TerminalError("Der Befehl ist zu lang.")
    if server.strip().lower() in (fernbefehl.LOCAL, "dieses gerät", "dieses geraet", "lokal", "localhost-geraet"):
        entry = await fernbefehl.run_local(core, command, timeout=timeout)
        target = "dieses Gerät"
    else:
        host = hosts.get_host(core, user, server)
        entry = (await fernbefehl.run_on_host(core, host, [command], timeout=timeout, stop_on_error=False))[0]
        target = host["name"]
    core.audit("server_befehl", f"{target}: {command[:300]} → {entry['exit']}", user)
    return {"server": target, **entry}


def skill_out(core: Core, row: dict, admin: bool) -> dict:
    """Skill für die Oberfläche: Server-Skills mit Server-Namen, ohne Passwort."""
    from .skill_editor import extra_of

    out = dict(row)
    config = config_of(row)
    out.pop("config", None)
    out["extra"] = extra_of(row)
    if row.get("kind") == SERVER:
        host = hosts.host_by_id(core, config.get("host_id", ""))
        out["server"] = {"id": host["id"], "name": host["name"], "target": host["target"],
                         "has_password": host["has_password"]} if host else None
        out["steps"] = len(config.get("commands") or [])
    if admin and row.get("kind") in (SERVER, TERMINAL):
        out["config"] = config
    return out
