"""Health page (nightly list P2): the state of every device, service and background loop, with a repair button.

``overview(core)`` runs all checks. A check returns findings: ``key`` (stable, also the name for repairing), ``group``
(geraete, dienste, hintergrund), ``state`` and a ``code`` with ``data``, from which ``health.<code>`` in the language
catalogs makes the sentence – the same one for the page, the chat and Telegram. States:

    ok       fine
    ruht     off or asleep, which is normal (a Mac with its lid closed)
    aus      not set up or switched off on purpose
    hinweis  works, but needs a look
    fehler   doesn't work

``fix`` names a repair Ægis can do itself (``FIXES``); otherwise ``link`` leads to the place where a person can. New parts
of Ægis add a check with ``@check`` – one broken check never hides the others. On a Mac or PC paired with the Pi the page
shows both: this device and, asked over the sync connection, the server.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import time
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from . import __version__, apikeys, einrichtung, geraete_update, selfupdate, sicherung, sprache
from .hintergrund import redact
from .stimme_lokal import VOICES, local_voice

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.zustand")

ONLINE_WITHIN = 180
FORGOTTEN_AFTER = 30 * 86400
CHECK_TIMEOUT = 8
ORDER = {"fehler": 0, "hinweis": 1, "ok": 2, "ruht": 3, "aus": 4}
LOOP_NAMES = ("erinnerungen", "abgleich", "radar", "abendbericht", "feintuning", "whatsapp", "mails", "zugriff", "ueberschreibung", "mitrechnen",
              "vorladen", "modelle", "modellordner", "tiefenrecherche", "team", "updates", "sicherung", "wissensnetz", "gruesse", "aufnahmen", "trading")

Check = Callable[["Core"], Awaitable[list[dict]]]
CHECKS: list[Check] = []


class HealthError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def check(fn: Check) -> Check:
    CHECKS.append(fn)
    return fn


def finding(key: str, group: str, state: str, code: str, *, name: str = "", fix: str = "", link: str = "", **data: Any) -> dict:
    """``name``: a proper name (device); without it the page shows ``health.name.<key>``."""
    return {"key": key, "group": group, "state": state, "code": code, "data": data, "name": name, "fix": fix, "link": link}


# --- Devices ------------------------------------------------------------------------------------------------------------
def _memory() -> tuple[int, int] | None:
    """(total, available) in bytes – Linux only, that's where Ægis runs on 2–8 GB."""
    try:
        rows = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        return int(rows["MemTotal"].split()[0]) * 1024, int(rows["MemAvailable"].split()[0]) * 1024
    except (OSError, KeyError, ValueError):
        return None


def _temperature() -> float | None:
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()) / 1000
    except (OSError, ValueError):
        return None


@check
async def this_device(core: "Core") -> list[dict]:
    name = sicherung.device_label()
    usage = await asyncio.to_thread(shutil.disk_usage, core.config.data_dir)
    free, total = usage.free, usage.total
    link = "#/einstellungen?tab=sicherung"
    out = []
    if free < 500e6 or free < total * 0.02:
        out.append(finding("speicher", "geraete", "fehler", "diskFull", name=name, frei=free, gesamt=total, link=link))
    elif free < 3e9 or free < total * 0.08:
        out.append(finding("speicher", "geraete", "hinweis", "diskLow", name=name, frei=free, gesamt=total, link=link))
    else:
        out.append(finding("speicher", "geraete", "ok", "device", name=name, frei=free, gesamt=total, version=__version__))
    memory = _memory()
    if memory and memory[1] < memory[0] * 0.06:
        out.append(finding("arbeitsspeicher", "geraete", "hinweis", "memoryLow", frei=memory[1], gesamt=memory[0]))
    warm = _temperature()
    if warm is not None and warm >= 80:  # the Raspberry Pi slows down from here on
        out.append(finding("temperatur", "geraete", "hinweis", "hot", grad=round(warm)))
    return out


@check
async def paired_devices(core: "Core") -> list[dict]:
    if core.sync.is_client():
        return []
    out = []
    for device in core.sync.devices():
        if device["revoked"]:
            continue
        seen = device["last_seen"]
        quiet = time.time() - (seen or device["created_at"])
        key, link = f"geraet:{device['id']}", "#/einstellungen?tab=server"
        if seen and quiet <= ONLINE_WITHIN:
            out.append(finding(key, "geraete", "ok", "deviceOnline", name=device["name"]))
        elif quiet > FORGOTTEN_AFTER:
            out.append(finding(key, "geraete", "hinweis", "deviceForgotten", name=device["name"], seit=seen or device["created_at"], link=link))
        else:
            out.append(finding(key, "geraete", "ruht", "deviceAsleep" if seen else "deviceNew", name=device["name"], seit=seen or device["created_at"]))
    return out


@check
async def server_connection(core: "Core") -> list[dict]:
    client = core.sync.client()
    if not client:
        return []
    name, link = client["server_name"] or client["url"], "#/einstellungen?tab=server"
    ok, failed = client["last_ok"] or 0, client["last_error_at"] or 0
    if client["last_error"] and failed > ok:
        return [finding("server", "geraete", "fehler", "serverLost", name=name, seit=ok or client["connected_at"],
                        grund=redact(client["last_error"], 200), fix="abgleich", link=link)]
    return [finding("server", "geraete", "ok", "serverOk", name=name, seit=ok or client["connected_at"])]


@check
async def ai_computers(core: "Core") -> list[dict]:
    from .localai.service import local_ai

    out = []
    for node in await local_ai(core).nodes(stale_ok=True):
        if node["kind"] != "rechner":
            continue
        key, link = node["id"], "#/einstellungen?tab=kirechner"
        if node["online"]:
            out.append(finding(key, "geraete", "ok", "nodeOk", name=node["name"], anzahl=len(node["models"])))
        elif node.get("unpaired"):
            out.append(finding(key, "geraete", "fehler", "nodeUnpaired", name=node["name"], link=link))
        elif node.get("reachable"):
            out.append(finding(key, "geraete", "hinweis", "nodeNoOllama", name=node["name"], link=link))
        else:
            out.append(finding(key, "geraete", "ruht", "nodeOff", name=node["name"]))
    return out


# --- Services -----------------------------------------------------------------------------------------------------------
@check
async def ai_provider(core: "Core") -> list[dict]:
    from .localai.service import local_ai

    link = "#/einstellungen?tab=ki"
    if core.get("ai_mode") == "lokal":
        nodes = await local_ai(core).nodes(stale_ok=True)
        ready = [n for n in nodes if n["online"]]
        if ready:
            return [finding("ki", "dienste", "ok", "aiLocal", modell=core.get("local_model") or "–")]
        return [finding("ki", "dienste", "fehler", "aiLocalOff", fix="ollama" if _can_start_ollama(core) else "", link="#/lokal")]
    provider = core.get("llm_provider")
    if provider in ("demo", ""):
        return [finding("ki", "dienste", "hinweis", "aiDemo", link=link)]
    spec = apikeys.get_spec(f"{provider}_api_key")
    if spec is None:
        return [finding("ki", "dienste", "ok", "aiOk", anbieter=provider, modell=core.get("llm_model"))]
    state = apikeys.status(core, spec)
    reason = redact((state["last_check"] or {}).get("message", ""), 200)
    keys = "#/einstellungen?tab=schluessel"
    if state["state"] == "fehlt":
        return [finding("ki", "dienste", "fehler", "aiNoKey", anbieter=spec.name, link=keys)]
    if state["state"] == "fehler":
        return [finding("ki", "dienste", "fehler", "aiKeyBad", anbieter=spec.name, grund=reason, fix="ki", link=keys)]
    if state["state"] == "unerreichbar":
        return [finding("ki", "dienste", "hinweis", "aiUnreachable", anbieter=spec.name, grund=reason, fix="ki", link=keys)]
    return [finding("ki", "dienste", "ok", "aiOk", anbieter=spec.name, modell=core.get("llm_model"))]


@check
async def other_keys(core: "Core") -> list[dict]:
    bad = [i for i in apikeys.overview(core)["items"] if i["state"] == "fehler" and i["key"] != f"{core.get('llm_provider')}_api_key"]
    if not bad:
        return []
    return [finding("schluessel", "dienste", "hinweis", "keysBad", namen=", ".join(i["name"] for i in bad[:5]), fix="schluessel",
                    link="#/einstellungen?tab=schluessel")]


@check
async def telegram(core: "Core") -> list[dict]:
    if core.sync.is_client() or core.telegram is None:
        return []  # the bot runs on the server
    state, link = core.telegram.status(), "#/einstellungen?tab=telegram"
    if not state["enabled"] or not core.get("telegram_bot_token"):
        return [finding("telegram", "dienste", "aus", "telegramOff", link=link)]
    if state["error"] or not state["running"]:
        return [finding("telegram", "dienste", "fehler", "telegramDown", grund=redact(state["error"] or "–", 200), fix="telegram", link=link)]
    task = core.telegram._task
    if task is not None and task.done():
        return [finding("telegram", "dienste", "fehler", "telegramStopped", fix="telegram", link=link)]
    return [finding("telegram", "dienste", "ok", "telegramOk", name="", bot=state["username"])]


@check
async def backups(core: "Core") -> list[dict]:
    if core.sync.is_client():
        return []
    state = await asyncio.to_thread(sicherung.backups(core).status)
    link, what = "#/einstellungen?tab=sicherung", state["zustand"]
    last = (state.get("letzte") or {}).get("am")
    if what in ("ok", "laeuft"):
        return [finding("sicherung", "dienste", "ok", "backupOk", seit=last or time.time(), link=link)]
    if what == "aus":
        return [finding("sicherung", "dienste", "hinweis", "backupNone", link=link)]
    if what == "neu":
        return [finding("sicherung", "dienste", "ok", "backupFirst", link=link, fix="")]
    if what == "pausiert":
        return [finding("sicherung", "dienste", "aus", "backupPaused", link=link)]
    if what == "platte_fehlt":
        return [finding("sicherung", "dienste", "hinweis", "backupNoDisk", link=link)]
    probe = state.get("probe") or {}
    if not state.get("fehler") and probe.get("ok") is False:
        return [finding("sicherung", "dienste", "fehler", "backupTestBad", grund=redact(probe.get("meldung", ""), 200), fix="sicherung", link=link)]
    return [finding("sicherung", "dienste", "fehler", "backupBad", grund=redact(state.get("fehler") or "–", 200), fix="sicherung", link=link)]


@check
async def updates(core: "Core") -> list[dict]:
    link, out = "#/einstellungen?tab=updates", []
    if not core.sync.is_client():
        state = await asyncio.to_thread(selfupdate.status, core)
        if state.get("eingerichtet"):
            event = selfupdate.watchdog_event(state)
            if state.get("pausiert"):
                out.append(finding("update", "dienste", "aus", "updatePaused", link=link))
            elif event and event[2]:
                out.append(finding("update", "dienste", "fehler", "updateBad", grund=redact(event[1], 260), fix="update", link=link))
            else:
                out.append(finding("update", "dienste", "ok", "updateOk", version=__version__))
    device = await asyncio.to_thread(geraete_update.updater(core).status)
    if device["zustaendig"]:
        if device["zustand"] == "fehler":
            out.append(finding("app", "dienste", "fehler", "appUpdateBad", grund=redact(device["meldung"], 260), fix="app", link=link))
        elif device["zustand"] == "unbekannt":  # no server, and GitHub could not be asked
            out.append(finding("app", "dienste", "hinweis", "appUpdateUnknown", grund=redact(device["meldung"], 260), link=link))
        else:
            out.append(finding("app", "dienste", "ok", "updateOk", version=__version__))
    return out


@check
async def knowledge(core: "Core") -> list[dict]:
    def count() -> tuple[int, int, int]:
        bases = failed = waiting = 0
        for kb in core.db.q("SELECT id FROM knowledge_bases"):
            db = core.kb._db(kb["id"])
            bases += 1
            failed += db.val("SELECT count(*) FROM documents WHERE status = 'fehler'") or 0
            waiting += db.val("SELECT count(*) FROM documents WHERE status IN ('wartet', 'verarbeitet')") or 0
        return bases, failed, waiting

    bases, failed, waiting = await asyncio.to_thread(count)
    if not bases:
        return []
    if failed:
        return [finding("wissen", "dienste", "hinweis", "docsFailed", anzahl=failed, fix="wissen", link="#/wissen")]
    return [finding("wissen", "dienste", "ok", "docsWaiting" if waiting else "docsOk", anzahl=waiting or bases)]


@check
async def radar(core: "Core") -> list[dict]:
    if core.sync.is_client():
        return []
    if not core.get_bool("radar_enabled"):  # says why page, widget and evening PDF are gone
        return [finding("radar", "dienste", "aus", "radarOff", link="#/einstellungen?tab=radar")]
    rows = core.db.q("SELECT name, last_ok, last_error FROM radar_sources WHERE enabled = 1")
    # One failed fetch is normal on the internet; a source that has been silent for two days is not
    silent = [r["name"] for r in rows if r["last_error"] and time.time() - (r["last_ok"] or 0) > 2 * 86400]
    if silent:
        return [finding("radar", "dienste", "hinweis", "radarSilent", anzahl=len(silent), namen=", ".join(silent[:4]), link="#/radar")]
    return [finding("radar", "dienste", "ok", "radarOk", anzahl=len(rows))] if rows else []


@check
async def evening_report(core: "Core") -> list[dict]:
    """The radar's evening PDF: does it come every day for everybody who wants it?"""
    if core.sync.is_client() or not core.get_bool("radar_enabled"):
        return []
    link = "#/radar/berichte"
    users = [u for u in core.db.q("SELECT * FROM users WHERE active = 1") if core.radar.allowed(u)]
    prefs = [core.radar.prefs(u) for u in users]
    wanted = [p for p in prefs if p["delivery"] in ("abend", "beides")]
    if not wanted:
        return [finding("abendbericht", "dienste", "aus", "eveningOff", link=link)] if prefs else []
    current = core.radar.evening.local_now()
    yesterday = (current.date() - timedelta(days=1)).isoformat()
    last = [p["digest_day"] for p in wanted if p["digest_day"]]  # nobody had one yet: the first is still to come
    if last and min(last) < yesterday:
        return [finding("abendbericht", "dienste", "fehler", "eveningMissing", datum=min(last), link=link)]
    return [finding("abendbericht", "dienste", "ok", "eveningOk" if last else "eveningFirst",
                    zeit=min(p["digest_time"] for p in wanted), link=link)]


# --- Background loops ---------------------------------------------------------------------------------------------------
@check
async def loops(core: "Core") -> list[dict]:
    out = []
    for loop in core.loops.status():
        key = f"schleife:{loop['key']}"
        if loop["zustand"] == "abgestuerzt":
            out.append(finding(key, "hintergrund", "fehler", "loopCrashed", anzahl=loop["abstuerze"], grund=loop["letzter_fehler"], fix="schleife"))
        elif loop["zustand"] == "haengt":
            out.append(finding(key, "hintergrund", "fehler", "loopStuck", sekunden=round(loop["puls_vor"]), fix="schleife"))
        elif loop["zustand"] == "fertig":
            out.append(finding(key, "hintergrund", "aus", "loopDone"))
        elif loop["letzter_absturz"] and time.time() - loop["letzter_absturz"] < 86400:
            out.append(finding(key, "hintergrund", "ok", "loopRecovered", seit=loop["letzter_absturz"], grund=loop["letzter_fehler"]))
        else:
            out.append(finding(key, "hintergrund", "ok", "loopOk", sekunden=round(loop["puls_vor"])))
    return out


@check
async def voice_here(core: "Core") -> list[dict]:
    if core.get("tts_provider") != "lokal" or not core.get_bool("voice_enabled"):
        return []
    service, link = local_voice(core), "#/einstellungen?tab=sprache"
    if service.ready():
        return [finding("stimme", "dienste", "ok", "voiceOk", stimme=VOICES[service.chosen()][0])]
    if service.loading():
        return [finding("stimme", "dienste", "ok", "voiceLoading")]
    if service.job.get("state") == "fehler":
        return [finding("stimme", "dienste", "fehler", "voiceBad", grund=redact(service.job["fehler"], 200), fix="stimme", link=link)]
    return [finding("stimme", "dienste", "hinweis", "voiceMissing", fix="stimme", link=link)]


@check
async def first_steps(core: "Core") -> list[dict]:
    if core.get("einrichtung") != einrichtung.OPEN:
        return []
    return [finding("einrichtung", "dienste", "hinweis", "setupOpen", link="#/einrichten")]


# --- Repairing ----------------------------------------------------------------------------------------------------------
def _can_start_ollama(core: "Core") -> bool:
    from .localai import ordner

    return ordner.can_open(core) and ordner.ollama_program() is not None


async def _fix_loop(core: "Core", key: str) -> None:
    await core.loops.restart(key.split(":", 1)[1])


async def _fix_telegram(core: "Core", key: str) -> None:
    await core.telegram.restart()


async def _fix_backup(core: "Core", key: str) -> None:
    await asyncio.to_thread(sicherung.start, core, "sicherung")


async def _fix_update(core: "Core", key: str) -> None:
    await asyncio.to_thread(selfupdate.request_check, core)


async def _fix_app(core: "Core", key: str) -> None:
    await asyncio.to_thread(geraete_update.updater(core).refresh)


async def _fix_sync(core: "Core", key: str) -> None:
    await asyncio.to_thread(core.sync.sync_once)


async def _fix_provider(core: "Core", key: str) -> None:
    await apikeys.check(core, f"{core.get('llm_provider')}_api_key")


async def _fix_keys(core: "Core", key: str) -> None:
    bad = [i["key"] for i in apikeys.overview(core)["items"] if i["state"] == "fehler"]
    await asyncio.gather(*(apikeys.check(core, name) for name in bad))


async def _fix_ollama(core: "Core", key: str) -> None:
    from .localai import ordner
    from .localai.service import local_ai

    ordner.folder(local_ai(core)).start_ollama()
    for _ in range(12):
        await asyncio.sleep(0.5)
        if any(n["online"] and n["id"] == "hier" for n in await local_ai(core).nodes(fresh=True)):
            return


async def _fix_documents(core: "Core", key: str) -> None:
    for kb in core.db.q("SELECT id FROM knowledge_bases"):
        db = core.kb._db(kb["id"])
        for row in db.q("SELECT id FROM documents WHERE status = 'fehler'"):
            db.x("UPDATE documents SET status = 'wartet', error = '' WHERE id = ?", (row["id"],))
            core.kb.schedule(kb["id"], row["id"])


async def _fix_voice(core: "Core", key: str) -> None:
    local_voice(core).start_install()


FIXES: dict[str, Callable[["Core", str], Awaitable[None]]] = {
    "schleife": _fix_loop, "telegram": _fix_telegram, "sicherung": _fix_backup, "update": _fix_update, "app": _fix_app,
    "abgleich": _fix_sync, "ki": _fix_provider, "schluessel": _fix_keys, "ollama": _fix_ollama, "wissen": _fix_documents,
    "stimme": _fix_voice,
}


# --- Together -----------------------------------------------------------------------------------------------------------
async def _run(core: "Core", fn: Check) -> list[dict]:
    try:
        return await asyncio.wait_for(fn(core), CHECK_TIMEOUT)
    except asyncio.TimeoutError:
        return [finding(f"pruefung:{fn.__name__}", "dienste", "hinweis", "checkSlow", teil=fn.__name__)]
    except Exception as exc:  # noqa: BLE001 – a broken check is a finding, not the end of the page
        log.exception("Health check %s", fn.__name__)
        return [finding(f"pruefung:{fn.__name__}", "dienste", "hinweis", "checkFailed", teil=fn.__name__, grund=redact(str(exc), 160))]


async def local(core: "Core") -> dict:
    """The state of this device."""
    items = [item for part in await asyncio.gather(*(_run(core, fn) for fn in CHECKS)) for item in part]
    items.sort(key=lambda i: ORDER[i["state"]])  # stable: inside a state the order of the checks stays
    counts = {state: sum(1 for i in items if i["state"] == state) for state in ORDER}
    return {"geraet": sicherung.device_label(), "version": __version__, "plattform": sys.platform, "am": time.time(), "punkte": items,
            "anzahl": counts, "zustand": "fehler" if counts["fehler"] else "hinweis" if counts["hinweis"] else "ok",
            "fehler": core.errors.latest()}


async def overview(core: "Core") -> dict:
    here = await local(core)
    if not core.sync.is_client():
        return {"hier": here, "server": None}
    from .sync import SyncError

    name = (core.sync.client() or {}).get("server_name") or "Server"
    try:
        remote = await asyncio.to_thread(core.sync.remote, "GET", "/api/sync/zustand", None, 12)
        return {"hier": here, "server": {"erreichbar": True, "name": name, **remote}}
    except SyncError as exc:
        return {"hier": here, "server": {"erreichbar": False, "name": name, "meldung": redact(str(exc), 200)}}


async def repair(core: "Core", key: str) -> dict:
    """Runs the repair that the health page offers for ``key`` right now, and looks again."""
    item = next((i for i in (await local(core))["punkte"] if i["key"] == key), None)
    if item is None:
        raise HealthError("Diesen Punkt gibt es nicht mehr.", 404)
    if not item["fix"]:
        raise HealthError("Dafür gibt es keine automatische Reparatur.", 409)
    try:
        await asyncio.wait_for(FIXES[item["fix"]](core, key), 60)
    except HealthError:
        raise
    except asyncio.TimeoutError as exc:
        raise HealthError("Die Reparatur dauert zu lange und wurde abgebrochen.", 504) from exc
    except Exception as exc:  # noqa: BLE001 – the reason belongs on the page, whatever it is
        log.warning("Repair %s failed", key, exc_info=True)
        raise HealthError(redact(str(exc)) or type(exc).__name__, 502) from exc
    return await local(core)


async def repair_on_server(core: "Core", key: str) -> dict:
    from .sync import SyncError

    try:
        return await asyncio.to_thread(core.sync.remote, "POST", "/api/sync/zustand/beheben", {"punkt": key}, 70)
    except SyncError as exc:
        raise HealthError(str(exc), 502 if exc.status >= 500 else exc.status) from exc


# --- As text (chat, Telegram) -------------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _catalog(language: str) -> dict[str, str]:
    return json.loads((sprache.CATALOG_DIR / f"{language}.json").read_text(encoding="utf-8"))


def _value(key: str, value: Any) -> str:
    if key in ("frei", "gesamt"):
        return f"{value / 1024**3:.1f} GB".replace(".", ",")
    if key == "sekunden":
        return f"{value} s" if value < 120 else f"{round(value / 60)} min" if value < 7200 else f"{round(value / 3600)} h"
    if key == "seit":
        return time.strftime("%d.%m. %H:%M", time.localtime(value))
    return str(value)


def name_of(item: dict, language: str = "de") -> str:
    texts = _catalog(language)
    if item["name"]:
        return item["name"]
    key = item["key"]
    if key.startswith("schleife:"):
        return texts.get(f"health.loop.{key.split(':', 1)[1]}", key)
    return texts.get(f"health.name.{key.split(':', 1)[0]}", key)


def sentence(item: dict, language: str = "de") -> str:
    text = _catalog(language).get(f"health.{item['code']}", item["code"])
    for key, value in item["data"].items():
        text = text.replace("{" + key + "}", _value(key, value))
    return text


def as_text(data: dict) -> str:
    """Short enough for Telegram: problems in full, everything else as a number."""
    lines = []
    for part, title in ((data["server"], "Server"), (data["hier"], "Dieses Gerät" if data["server"] else "")):
        if not part:
            continue
        if part.get("erreichbar") is False:
            lines.append(f"**{part['name']}** ist nicht erreichbar: {part['meldung']}")
            continue
        count = part["anzahl"]
        bad = [i for i in part["punkte"] if i["state"] in ("fehler", "hinweis")]
        head = f"**{title or 'Zustand'} {part['geraet']}** (Ægis {part['version']}): "
        lines.append(head + (f"alles in Ordnung, {count['ok']} Prüfungen." if not bad else
                             f"{count['fehler']} Fehler, {count['hinweis']} Hinweise, {count['ok']} in Ordnung."))
        lines += [f"• {name_of(i)}: {sentence(i)}" + (f" (Reparatur: {i['key']})" if i["fix"] else "") for i in bad[:12]]
    return "\n".join(lines)
