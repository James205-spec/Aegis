"""Operating Ægis from the chat (web and Telegram): backups (aegis/sicherung.py), health page (aegis/zustand.py), local voice
(aegis/stimme_lokal.py)."""
from __future__ import annotations

import time

from starlette.concurrency import run_in_threadpool

from .. import sicherung, zustand
from ..stimme_lokal import VOICES, local_voice
from .tools import Tool, ToolContext, _obj


def _admin(ctx: ToolContext) -> bool:
    return ctx.user["role"] == "admin"


def _when(value: float | None) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(value)) if value else "noch nie"


STATES = {"aus": "nicht eingerichtet", "neu": "eingerichtet, die erste Sicherung steht noch aus", "ok": "alles in Ordnung", "laeuft": "läuft gerade",
          "pausiert": "ausgeschaltet", "platte_fehlt": "die Festplatte ist nicht angeschlossen", "fehler": "Problem",
          "veraltet": "die letzte Sicherung ist zu alt", "unbekannt": "Server nicht erreichbar"}


def backup_brief(data: dict) -> dict:
    out = {"wo": data.get("server") if data.get("ort") == "server" else "auf diesem Gerät", "zustand": STATES.get(data.get("zustand"), ""),
           "link": "/#/einstellungen?tab=sicherung"}
    if not data.get("eingerichtet"):
        return {**out, "hinweis": data.get("meldung") or "Festplatte anschließen und unter Einstellungen → Sicherung auswählen. Der "
                                                         "Sicherungs-Code erscheint nur dort, nie im Chat."}
    probe = data.get("probe") or {}
    disk = data.get("platte") or {}
    out.update(letzte_sicherung=_when((data.get("letzte") or {}).get("am")), anzahl=len(data.get("sicherungen") or []),
               taeglich_um=f"{data.get('stunde', 3)}:00 Uhr",
               letzte_probe=f"{_when(probe.get('am'))} – {'bestanden' if probe.get('ok') else 'fehlgeschlagen: ' + str(probe.get('meldung', ''))}"
               if probe else "noch keine")
    if disk:
        out["frei_auf_der_platte_gb"] = round(disk["frei"] / 1e9, 1)
    if data.get("fehler"):
        out["fehler"] = data["fehler"]
    if data.get("laeuft"):
        out["fortschritt_prozent"] = data["laeuft"].get("prozent")
    return out


async def backup(ctx: ToolContext, action: str = "status") -> dict:
    try:
        if action in ("jetzt_sichern", "probe"):
            data = await run_in_threadpool(sicherung.start, ctx.core, "probe" if action == "probe" else "sicherung")
            ctx.core.audit("backup_started", f"{action} (Chat)", ctx.user)
            return {**backup_brief(data), "erledigt": "Gestartet, läuft im Hintergrund."}
        return backup_brief(await run_in_threadpool(sicherung.overview, ctx.core))
    except sicherung.BackupError as exc:
        return {"fehler": str(exc)}


async def health(ctx: ToolContext, action: str = "status", punkt: str = "") -> dict:
    core = ctx.core
    if action == "beheben":
        if not punkt:
            return {"fehler": "Welcher Punkt? Erst den Zustand abfragen, dort steht die Kennung in Klammern."}
        where = "hier"
        if core.sync.is_client() and (data := await zustand.overview(core))["server"].get("punkte"):
            here = any(i["key"] == punkt and i["fix"] for i in data["hier"]["punkte"])
            where = "hier" if here else "server"
        core.audit("health_repair", f"{punkt} ({where}, Chat)", ctx.user)
        try:
            await (zustand.repair_on_server if where == "server" else zustand.repair)(core, punkt)
        except zustand.HealthError as exc:
            return {"fehler": str(exc)}
    return {"zustand": zustand.as_text(await zustand.overview(core)), "link": "/#/zustand",
            **({"erledigt": f"Reparatur für {punkt} ausgeführt, danach neu geprüft."} if action == "beheben" else {})}


async def voice_tool(ctx: ToolContext, action: str = "status", stimme: str = "", tempo: float | None = None) -> dict:
    service = local_voice(ctx.core)
    if action == "verwenden":
        known = {name.lower(): vid for vid, (name, *_) in reversed(VOICES.items())}  # the smaller Thorsten wins
        voice = stimme if stimme in VOICES else known.get(stimme.strip().lower(), "")
        if stimme and not voice:
            return {"fehler": f"Diese Stimme gibt es nicht. Zur Wahl stehen: {', '.join(VOICES)}"}
        if voice:
            ctx.core.set("local_voice", voice, ctx.user["id"])
        if tempo is not None:
            ctx.core.set("local_voice_speed", f"{min(1.6, max(0.6, tempo)):g}", ctx.user["id"])
        ctx.core.set("tts_provider", "lokal", ctx.user["id"])
        ctx.core.audit("stimme_gewaehlt", f"{service.chosen()} (Chat)", ctx.user)
        service.ensure()
    state = service.status()
    return {"bereit": state["bereit"], "wird_benutzt": ctx.core.get("tts_provider") == "lokal", "stimme": state["stimme"],
            "tempo": state["tempo"], "wird_geladen": service.loading(), "fehler_beim_laden": service.job.get("fehler", ""),
            "zur_wahl": [f"{v['name']} ({v['sprache']}, {v['id']}{', geladen' if v['da'] else ''})" for v in state["stimmen"]]}


OPERATION_TOOLS: list[Tool] = [
    Tool("local_voice", "Lokale Stimme",
         "Lokale Vorlesestimme (Piper): liest Antworten auf dem eigenen Gerät vor, kostenlos und ohne Internet. status oder verwenden "
         "(einschalten, fehlende Teile werden geladen); stimme und tempo (0,6 bis 1,6) sind freiwillig.",
         _obj({"action": {"type": "string", "enum": ["status", "verwenden"]}, "stimme": {"type": "string"}, "tempo": {"type": "number"}}),
         voice_tool, "Verwaltung", available=_admin),
    Tool("backup", "Sicherung",
         "Verschlüsselte Sicherungen von Ægis auf einer externen Festplatte: Stand (letzte Sicherung, letzte Probe-Wiederherstellung, "
         "freier Platz, Fehler), jetzt sichern oder die Probe-Wiederherstellung jetzt laufen lassen. Einrichten, Code und Einspielen "
         "gehen nur in den Einstellungen.",
         _obj({"action": {"type": "string", "enum": ["status", "jetzt_sichern", "probe"]}}), backup, "Verwaltung", available=_admin),
    Tool("health_status", "Zustand",
         "Läuft alles? Zustand aller Geräte, Dienste und Hintergrundaufgaben von Ægis (Speicherplatz, gekoppelte Geräte, Sprachmodell, "
         "Telegram, Sicherung, Updates, Wissensdatenbanken). beheben: führt die angebotene Reparatur für einen Punkt aus, punkt = die "
         "Kennung aus der Klammer.",
         _obj({"action": {"type": "string", "enum": ["status", "beheben"]}, "punkt": {"type": "string"}}), health, "Verwaltung",
         available=_admin),
]
