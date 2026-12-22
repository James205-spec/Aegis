"""Terminal im Chat: gespeicherte SSH-Server ansehen, anlegen, ändern und entfernen (nur Admins), dazu die
Server-Skills (0.74.0): ``server_skill`` führt nur hinterlegte Befehle aus, ``server_befehl`` beliebige – nur, solange
ein Admin den Skill „Terminal & Server (frei)“ eingeschaltet hat, nie über Telegram.

Die interaktive Shell öffnet weiterhin nur ein Mensch im Terminal nach dem Anmeldepasswort. Passwörter nimmt der Chat
nie an (gingen sonst an den KI-Anbieter) – die trägt man im Terminal oder beim Skill ein."""
from __future__ import annotations

from ..terminal import hosts
from ..terminal.sessions import TerminalError
from . import server_skills
from .tools import _STR, Tool, ToolContext, _obj


async def terminal_server(ctx: ToolContext, aktion: str = "liste", name: str = "", adresse: str = "",
                          benutzer: str = "", port: int | None = None, notiz: str = "", server: str = "") -> dict:
    link = f"{ctx.core.base_url()}/#/terminal"
    try:
        if aktion == "liste":
            items = hosts.list_hosts(ctx.core, ctx.user)
            state = await hosts.status(ctx.core, ctx.user) if items else {}
            return {"server": [{"name": h["name"], "ziel": h["target"], "befehl": h["command"],
                                "erreichbar": (state.get(h["id"]) or {}).get("online")} for h in items],
                    "hinweis": "Verbinden im Terminal (Startseite oben rechts) mit einem Tipp auf den Server oder "
                               "„ssh <kurzname>“.", "link": link}
        if aktion == "anlegen":
            saved = hosts.add_host(ctx.core, ctx.user, {"name": name, "host": adresse, "username": benutzer,
                                                        "port": port or 22, "note": notiz})
            return {"ok": True, "server": saved["name"], "ziel": saved["target"], "befehl": saved["command"], "link": link}
        host = hosts.get_host(ctx.core, ctx.user, server or name)
        if aktion == "aendern":
            saved = hosts.update_host(ctx.core, ctx.user, host["id"], {
                "name": name or host["name"], "host": adresse or host["host"], "username": benutzer or host["username"],
                "port": port or host["port"], "note": notiz or host["note"]})
            return {"ok": True, "server": saved["name"], "ziel": saved["target"], "befehl": saved["command"]}
        if aktion == "entfernen":
            hosts.remove_host(ctx.core, ctx.user, host["id"])
            return {"ok": True, "entfernt": host["name"]}
    except TerminalError as exc:
        return {"fehler": str(exc)}
    return {"fehler": "Unbekannte Aktion."}


TERMINAL_TOOLS: list[Tool] = [
    Tool("terminal_server", "Terminal: SSH-Server",
         "Gespeicherte SSH-Server des Terminals verwalten (Name + IP/Hostname, Benutzer, Port). aktion=liste zeigt sie "
         "samt Erreichbarkeit, anlegen/aendern/entfernen ändert sie. Passwörter nimmt der Chat nie an – die trägt der "
         "Nutzer im Terminal ein. Befehle führt dieses Werkzeug nicht aus (dafür gibt es Server-Skills).",
         _obj({"aktion": {"type": "string", "enum": ["liste", "anlegen", "aendern", "entfernen"]},
               "name": {**_STR, "description": "Name des Servers, z. B. „Pi im Wohnzimmer“"},
               "adresse": {**_STR, "description": "IP-Adresse oder Hostname"},
               "benutzer": _STR, "port": {"type": "integer"}, "notiz": _STR,
               "server": {**_STR, "description": "Bestehender Server (Name oder Kurzname) für aendern/entfernen"}},
              ["aktion"]),
         terminal_server, "Verwaltung", available=lambda ctx: ctx.user.get("role") == "admin"),
]


# --- Server-Skills (2026-12-10) -----------------------------------------------------------------------------
def _server_skill_available(ctx: ToolContext) -> bool:
    rows = ctx.core.db.q("SELECT config FROM skills WHERE kind = 'server' AND enabled = 1")
    if ctx.user.get("role") == "admin":
        return bool(rows)
    return any(server_skills.config_of(r).get("everyone") for r in rows)


def _free_available(ctx: ToolContext) -> bool:
    return ctx.user.get("role") == "admin" and ctx.channel != "telegram" and bool(
        ctx.core.db.val("SELECT count(*) FROM skills WHERE kind = 'terminal' AND enabled = 1"))


async def server_skill(ctx: ToolContext, skill: str, schritte: list[int] | None = None,
                       werte: dict | None = None) -> dict:
    found = server_skills.find_skill(ctx.core, skill)
    if not found:
        names = [r["slug"] for r in ctx.core.db.q("SELECT slug FROM skills WHERE kind = 'server' AND enabled = 1")]
        return {"fehler": f"Keinen aktiven Server-Skill „{skill}“ gefunden.", "server_skills": names}
    try:
        return await server_skills.run_skill(ctx.core, ctx.user, found, schritte, werte, ctx.channel)
    except TerminalError as exc:
        return {"fehler": str(exc)}


async def server_befehl(ctx: ToolContext, server: str, befehl: str, bestaetigung: bool | None = None) -> dict:
    if not _free_available(ctx):  # doppelt geprüft: das Werkzeug fehlt dann ohnehin
        return {"fehler": "Freie Server-Befehle sind aus. Ein Admin schaltet sie unter Skills & Tools mit dem Skill "
                          "„Terminal & Server (frei)“ ein – über Telegram gehen sie nie."}
    skill = ctx.core.db.one("SELECT * FROM skills WHERE kind = 'terminal' AND enabled = 1")
    if server_skills.config_of(skill or {}).get("confirm", True) and ctx.channel != "terminal":
        from .control import _confirm

        ask = _confirm(ctx, "server_befehl", {"server": server, "befehl": befehl},
                       f"Soll ich auf „{server}“ diesen Befehl ausführen: {befehl}", bestaetigung)
        if ask:
            return ask
    try:
        return await server_skills.run_free(ctx.core, ctx.user, server, befehl)
    except TerminalError as exc:
        return {"fehler": str(exc)}


SERVER_TOOLS: list[Tool] = [
    Tool("server_skill", "Server-Skill ausführen",
         "Führt die hinterlegten Befehle eines Server-Skills auf dessen Server aus – genau diese, nichts anderes "
         "(Befehlstext nimmt das Werkzeug nicht an). Vorher mit load_skill die Anleitung des Skills laden: Dort stehen "
         "Server, Befehle und Platzhalter. schritte = Nummern einzelner Befehle (nur wenn der Skill das erlaubt), "
         "werte = Platzhalter-Werte.",
         _obj({"skill": {**_STR, "description": "Kürzel des Server-Skills, z. B. „backup-webserver“"},
               "schritte": {"type": "array", "items": {"type": "integer"}, "description": "Nur diese Befehle (1 = erster)"},
               "werte": {"type": "object", "description": "Werte für Platzhalter, z. B. {\"dienst\": \"nginx\"}"}},
              ["skill"]),
         server_skill, "Server", available=_server_skill_available),
    Tool("server_befehl", "Befehl auf einem Server (frei)",
         "Führt einen beliebigen Befehl auf einem gespeicherten Server (Name oder Kurzname) oder auf diesem Gerät "
         "(server=dieses-geraet) aus. Nur verfügbar, solange der Skill „Terminal & Server (frei)“ eingeschaltet ist. "
         "Ohne Terminal: nichts, was nachfragt. Fragt das Werkzeug zurück, stelle die Frage und rufe es nach der "
         "Zustimmung mit bestaetigung=true erneut auf.",
         _obj({"server": {**_STR, "description": "Gespeicherter Server oder „dieses-geraet“"},
               "befehl": {**_STR, "description": "Ein Shell-Befehl, z. B. „systemctl status nginx --no-pager“"},
               "bestaetigung": {"type": "boolean"}}, ["server", "befehl"]),
         server_befehl, "Server", available=_free_available),
]
