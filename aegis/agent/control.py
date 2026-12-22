"""Ægis im Chat steuern: alle Funktionen der Oberfläche auch als Werkzeuge des Agenten.

Grundregel (2026-11-13): „Grundsätzlich muss er in der Lage sein, egal welche Funktion auch im Chat
auszuführen.“ Dieses Modul ergänzt ``tools.TOOLS`` um Einstellungen, Nutzer, Schlüssel, Skills, Tools, Protokoll,
Aufträge, Gespräche, Mitteilungen, OSINT-Verwaltung, WhatsApp, Befinden, KI-Radar, Abgleich und Sprache.

Sicherheit
- Jedes Tool prüft dieselben Rechte wie die Oberfläche (Admin, OSINT-/WhatsApp-/Radar-Freigabe).
- Riskante Aktionen (Löschen, Konten, Einstellungen, Zustimmungen) laufen über ``_confirm``: Der erste Aufruf
  liefert nur eine Rückfrage mit Code. Ausgeführt wird erst, wenn der Nutzer in einer *späteren* Nachricht
  zugestimmt hat – das prüft der Server anhand des Gesprächsverlaufs, nicht das Sprachmodell.
- Geheimnisse gehen nie durch das Sprachmodell: API-Schlüssel und Passwörter werden im Chat nicht angenommen;
  neue Startpasswörter landen in einer verschlüsselt abgelegten Datei, deren Inhalt das Modell nicht sieht.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
import secrets
import time
from typing import Any

from ..core import SETTINGS
from ..db import now
from ..security import ROLES
from .tools import _INT, _STR, SECRET_MIME, Tool, ToolContext, _attachment, _obj

# --- Rückfrage vor riskanten Aktionen -----------------------------------------------------------
CONFIRM_TTL = 30 * 60
_PENDING: dict[tuple[int, str, str], dict] = {}
_AFFIRM = re.compile(r"\b(ja+|jap|jo|jup|jawohl|ok|okay|okey|bestätig\w*|mach\w*|los|genau|einverstanden|sicher|"
                     r"yes|passt|gerne|gern|klar|richtig|tu es|go|freigeben|l[öo]sch\w*|weg damit|zustimm\w*|"
                     r"ausführen|durchführen)\b", re.I)
_DENY = re.compile(r"\b(nein|nö|nee|ne|nicht|kein\w*|stopp?|abbrechen|abbruch|warte|halt|no|lieber doch)\b", re.I)
_CONFIRM = {"type": "boolean", "description": "Nur true, wenn der Nutzer genau dieser Rückfrage in seiner letzten "
                                               "Nachricht zugestimmt hat; sonst weglassen."}


def _last_user_message(ctx: ToolContext) -> dict | None:
    if not ctx.conversation_id:
        return None
    return ctx.core.db.one("SELECT id, content FROM messages WHERE conversation_id = ? AND role = 'user' "
                           "ORDER BY id DESC LIMIT 1", (ctx.conversation_id,))


def _confirm(ctx: ToolContext, action: str, args: dict, question: str, confirmed: Any) -> dict | None:
    """``None`` = ausführen. Sonst die Antwort für das Modell (Rückfrage, Abbruch oder Fehler).

    Der Server merkt sich die Rückfrage für genau diese Aktion mit genau diesen Angaben in diesem Gespräch. Ausgeführt
    wird erst, wenn danach eine *neue* Nachricht des Nutzers kam, die zustimmt („ja“, „mach“, „lösch es“ …) und
    nichts verneint. So kann das Modell eine Rückfrage nicht im selben Schritt selbst beantworten – ``bestaetigt``
    allein genügt nie."""
    if ctx.channel == "auftrag":
        return {"fehler": "In einem geplanten Auftrag führt Ægis das nicht ohne Rückfrage aus. Frag den Nutzer mit "
                          "notify_user und lass ihn die Aktion im Chat bestätigen."}
    from .. import ueberschreibung

    if ueberschreibung.erlaubt(ctx.core, ctx.user, ctx.channel):  # vom Admin selbst getippt, zeitlich begrenzt
        ueberschreibung.genutzt(ctx.core, ctx.user, f"Rückfrage übersprungen: {action} – {question}")
        return None
    fingerprint = hashlib.sha256(json.dumps([action, args], sort_keys=True, default=str).encode()).hexdigest()[:20]
    key = (ctx.user["id"], ctx.conversation_id, fingerprint)
    for old in [k for k, v in _PENDING.items() if time.time() - v["at"] > CONFIRM_TTL]:
        _PENDING.pop(old, None)
    last = _last_user_message(ctx)
    last_id = last["id"] if last else 0
    pending = _PENDING.get(key)
    if pending and last and last_id > pending["after"]:
        text = last["content"] or ""
        if _DENY.search(text):
            _PENDING.pop(key, None)
            return {"abgebrochen": True, "hinweis": "Der Nutzer hat nicht zugestimmt. Es wurde nichts geändert."}
        if confirmed in (True, "true", "ja", 1) and _AFFIRM.search(text):
            _PENDING.pop(key, None)
            return None
    if not pending or last_id > pending["after"]:
        _PENDING[key] = {"after": last_id, "at": time.time()}
    return {"ausgefuehrt": False, "rueckfrage": question,
            "hinweis": "Noch NICHT ausgeführt. Stelle dem Nutzer genau diese Rückfrage und beende deine Antwort. "
                       "Stimmt er in seiner nächsten Nachricht zu (z. B. „ja“), rufe dieses Tool mit denselben Angaben "
                       "und bestaetigung=true erneut auf. Ändert er etwas, frag neu."}


# --- Hilfen ------------------------------------------------------------------------------------
def _admin(ctx: ToolContext) -> bool:
    return ctx.user.get("role") == "admin"


def _when(stamp: float | None, with_time: bool = True) -> str:
    if not stamp:
        return ""
    return dt.datetime.fromtimestamp(stamp).strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


def _norm(value: str | None) -> str:
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", " ": "_", "-": "_"})
    return (value or "").strip().lower().translate(table)


def _pick(rows: list[dict], ref: Any, *fields: str) -> dict | None:
    """Findet einen Eintrag über Nummer/ID oder Namen (exakt, sonst eindeutig enthalten)."""
    text = str(ref if ref is not None else "").strip()
    if not text:
        return None
    for row in rows:
        if str(row.get("id")) == text:
            return row
    needle = text.lower()
    exact = [r for r in rows if any(str(r.get(f) or "").lower() == needle for f in fields)]
    if len(exact) == 1:
        return exact[0]
    partial = [r for r in rows if any(needle in str(r.get(f) or "").lower() for f in fields)]
    return partial[0] if len(partial) == 1 else None


def _file_link(info: dict) -> str:
    return info["url"]


_BACKGROUND: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


# Rohdaten von Chat-Anhängen (nur im Arbeitsspeicher, 2 Stunden) – z. B. für „Datei bereinigen“.
UPLOAD_TTL = 2 * 3600
_UPLOADS: dict[tuple[int, str], tuple[float, bytes]] = {}


def keep_upload(user_id: int, name: str, data: bytes | None) -> None:
    if not data:
        return
    cutoff = time.time() - UPLOAD_TTL
    for key in [k for k, (ts, _) in _UPLOADS.items() if ts < cutoff]:
        _UPLOADS.pop(key, None)
    _UPLOADS[(user_id, name)] = (time.time(), data)


def _upload(user_id: int, name: str) -> bytes | None:
    item = _UPLOADS.get((user_id, name))
    if not item or item[0] < time.time() - UPLOAD_TTL:
        return None
    return item[1]


# --- Persönlich: Mein Tag, Mitteilungen, Profil, Telegram, Gedächtnis, Geräte -----------------
async def my_day(ctx: ToolContext) -> dict:
    from .. import schedules as schedule_service
    from .. import todos as todo_service

    today = dt.date.today().isoformat()
    todos = [t for t in todo_service.list_todos(ctx.core, ctx.user, "meine") if t["status"] != "erledigt"]
    todos.sort(key=lambda t: (t["due_date"] is None, t["due_date"] or "", t["priority"] != "hoch"))
    reminders = ctx.core.db.q("SELECT text, due_at FROM reminders WHERE user_id = ? AND sent = 0 ORDER BY due_at "
                              "LIMIT 8", (ctx.user["id"],))
    plans = [s for s in schedule_service.list_for(ctx.core, ctx.user) if s["enabled"]]
    unread = ctx.core.db.val("SELECT count(*) FROM notifications WHERE user_id = ? AND read = 0", (ctx.user["id"],))
    return {"heute": today,
            "aufgaben": [{"id": t["id"], "titel": t["title"], "faellig": t["due_date"], "prioritaet": t["priority"],
                          "ueberfaellig": bool(t["due_date"] and t["due_date"] < today)} for t in todos[:10]],
            "aufgaben_offen": len(todos),
            "erinnerungen": [{"text": r["text"], "wann": _when(r["due_at"])} for r in reminders],
            "auftraege": [{"id": s["id"], "titel": s["title"], "wann": s["description"],
                           "naechster_lauf": _when(s["next_run"])} for s in plans[:8]],
            "ungelesene_mitteilungen": unread or 0, "link": "/#/heute"}


async def notifications(ctx: ToolContext, action: str = "anzeigen") -> dict:
    if _norm(action) in ("gelesen", "alle_gelesen", "als_gelesen_markieren"):
        ctx.core.db.x("UPDATE notifications SET read = 1 WHERE user_id = ?", (ctx.user["id"],))
        return {"erledigt": "Alle Mitteilungen sind als gelesen markiert."}
    rows = ctx.core.db.q("SELECT text, link, read, created_at FROM notifications WHERE user_id = ? ORDER BY id DESC "
                         "LIMIT 20", (ctx.user["id"],))
    return {"mitteilungen": [{"text": r["text"], "gelesen": bool(r["read"]), "wann": _when(r["created_at"]),
                              "link": ("/" + r["link"]) if r["link"] and r["link"].startswith("#") else r["link"]}
                             for r in rows],
            "ungelesen": sum(1 for r in rows if not r["read"])}


async def update_profile(ctx: ToolContext, name: str | None = None, department: str | None = None) -> dict:
    if name is not None:
        if not name.strip():
            return {"fehler": "Bitte einen Namen angeben."}
        ctx.core.db.x("UPDATE users SET name = ? WHERE id = ?", (name.strip()[:120], ctx.user["id"]))
    if department is not None:
        ctx.core.db.x("UPDATE users SET department = ? WHERE id = ?", (department.strip()[:120], ctx.user["id"]))
    user = ctx.core.user_by_id(ctx.user["id"])
    return {"name": user["name"], "abteilung": user["department"], "email": user["email"],
            "hinweis": "Das Passwort ändert der Nutzer aus Sicherheitsgründen selbst unter [Profil](/#/profil) – "
                       "nie im Chat."}


async def telegram_connect(ctx: ToolContext, action: str = "verknuepfen", bestaetigung: bool | None = None) -> dict:
    act = _norm(action)
    if act in ("trennen", "loesen", "entfernen"):
        if not ctx.user.get("telegram_chat_id"):
            return {"hinweis": "Es ist kein Telegram-Konto verknüpft."}
        ask = _confirm(ctx, "telegram_unlink", {}, "Soll ich die Verknüpfung mit Telegram wirklich lösen? Danach "
                       "antwortet Ægis dort nicht mehr.", bestaetigung)
        if ask:
            return ask
        ctx.core.db.x("UPDATE users SET telegram_chat_id = NULL, telegram_username = NULL WHERE id = ?",
                      (ctx.user["id"],))
        ctx.core.audit("telegram_unlinked", "im Chat", ctx.user)
        return {"erledigt": "Telegram ist getrennt."}
    status = ctx.core.telegram.status() if ctx.core.telegram is not None else {"running": False}
    if not status.get("running"):
        return {"fehler": "Der Telegram-Bot läuft nicht. Ein Administrator schaltet ihn unter Einstellungen → "
                          "Telegram ein (Bot-Token unter Schlüssel & Zugänge)."}
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    ctx.core.db.x("DELETE FROM telegram_links WHERE user_id = ? OR expires_at < ?", (ctx.user["id"], now()))
    ctx.core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES(?,?,?)",
                  (code, ctx.user["id"], now() + 900))
    bot = ctx.core.telegram.username
    return {"code": code, "bot": f"@{bot}" if bot else "", "gueltig_minuten": 15,
            "anleitung": f"In Telegram den Bot {('@' + bot) if bot else ''} öffnen und „/start {code}“ senden.",
            "link": f"https://t.me/{bot}?start={code}" if bot else ""}


async def manage_memories(ctx: ToolContext, action: str = "anzeigen", bestaetigung: bool | None = None) -> dict:
    if _norm(action) in ("alle_loeschen", "alles_loeschen", "leeren"):
        count = ctx.core.db.val("SELECT count(*) FROM memories WHERE user_id = ?", (ctx.user["id"],)) or 0
        if not count:
            return {"hinweis": "Das Gedächtnis ist schon leer."}
        ask = _confirm(ctx, "memories_clear", {}, f"Soll ich wirklich alle {count} gemerkten Einträge vergessen?",
                       bestaetigung)
        if ask:
            return ask
        ctx.core.db.x("DELETE FROM memories WHERE user_id = ?", (ctx.user["id"],))
        return {"erledigt": f"{count} Einträge vergessen."}
    rows = ctx.core.db.q("SELECT id, text, created_at FROM memories WHERE user_id = ? ORDER BY id DESC",
                         (ctx.user["id"],))
    return {"gedaechtnis": [{"id": r["id"], "text": r["text"], "seit": _when(r["created_at"], False)} for r in rows],
            "hinweis": "Einzelne Einträge löscht forget(id), neue speichert remember."}


async def push_devices(ctx: ToolContext, action: str = "anzeigen", device: str | None = None,
                       bestaetigung: bool | None = None) -> dict:
    push = ctx.core.push
    devices = push.devices(ctx.user["id"])
    act = _norm(action)
    if act in ("probe", "test", "testen"):
        if not push.enabled():
            return {"fehler": "Mitteilungen sind in den Einstellungen ausgeschaltet."}
        if not devices:
            return {"fehler": "Noch kein Gerät eingerichtet. Mitteilungen schaltet man auf dem Gerät selbst ein "
                              "(Profil → Mitteilungen), weil der Browser dort zustimmen muss."}
        futures = push.send(ctx.user["id"], "So sehen Mitteilungen von Ægis aus. Alles eingerichtet.", "#/profil",
                            title="Ægis: Probe-Mitteilung")
        results = await asyncio.gather(*(asyncio.to_thread(f.result, 20) for f in futures), return_exceptions=True)
        ok = sum(1 for r in results if r in (200, 201, 202))
        return {"gesendet": ok, "geraete": len(futures), "fehlgeschlagen": len(futures) - ok}
    if act in ("entfernen", "loeschen", "abmelden"):
        found = _pick(devices, device, "label")
        if not found:
            return {"fehler": "Welches Gerät? Bitte Nummer oder Namen aus der Liste angeben.",
                    "geraete": [{"id": d["id"], "name": d["label"]} for d in devices]}
        ask = _confirm(ctx, "push_remove", {"id": found["id"]},
                       f"Soll „{found['label']}“ keine Mitteilungen mehr bekommen?", bestaetigung)
        if ask:
            return ask
        push.unsubscribe(ctx.user["id"], device_id=found["id"])
        return {"erledigt": f"„{found['label']}“ bekommt keine Mitteilungen mehr."}
    return {"mitteilungen_an": push.enabled(),
            "geraete": [{"id": d["id"], "name": d["label"], "seit": _when(d.get("created_at"), False),
                         "zuletzt": _when(d.get("last_ok_at")), "dienst": d.get("service")} for d in devices],
            "hinweis": "Ein neues Gerät meldet man auf dem Gerät selbst an (Profil → Mitteilungen), weil der Browser "
                       "dort zustimmen muss."}


async def manage_conversations(ctx: ToolContext, action: str = "anzeigen", conversation: str | None = None,
                               title: str | None = None, bestaetigung: bool | None = None) -> dict:
    rows = ctx.core.db.q("SELECT id, title, channel, updated_at FROM conversations WHERE user_id = ? "
                         "ORDER BY updated_at DESC LIMIT 60", (ctx.user["id"],))
    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        return {"gespraeche": [{"id": r["id"], "titel": r["title"], "kanal": r["channel"],
                                "zuletzt": _when(r["updated_at"]), "link": f"/#/chat/{r['id']}"} for r in rows[:30]]}
    found = _pick(rows, conversation, "title") if conversation else \
        next((r for r in rows if r["id"] == ctx.conversation_id), None)
    if not found:
        return {"fehler": "Welches Gespräch? Bitte Titel oder ID angeben (leer = dieses Gespräch)."}
    if act in ("umbenennen", "titel"):
        new = " ".join((title or "").split())[:120]
        if not new:
            return {"fehler": "Wie soll das Gespräch heißen?"}
        ctx.core.db.x("UPDATE conversations SET title = ? WHERE id = ?", (new, found["id"]))
        return {"erledigt": f"Umbenannt in „{new}“.", "link": f"/#/chat/{found['id']}"}
    if act in ("loeschen", "entfernen"):
        if found["id"] == ctx.conversation_id:
            return {"fehler": "Das laufende Gespräch löscht der Nutzer selbst in der Seitenleiste."}
        ask = _confirm(ctx, "conversation_delete", {"id": found["id"]},
                       f"Soll ich das Gespräch „{found['title']}“ mit allen Nachrichten löschen?", bestaetigung)
        if ask:
            return ask
        ctx.core.db.x("DELETE FROM messages WHERE conversation_id = ?", (found["id"],))
        ctx.core.db.x("DELETE FROM attachments WHERE conversation_id = ?", (found["id"],))
        ctx.core.db.x("DELETE FROM conversations WHERE id = ?", (found["id"],))
        return {"erledigt": f"„{found['title']}“ gelöscht."}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, umbenennen, loeschen."}


# --- Aufgaben & Aufträge ---------------------------------------------------------------------------
async def delete_todo(ctx: ToolContext, id: int, bestaetigung: bool | None = None) -> dict:
    from .. import todos as todo_service

    try:
        todo = todo_service.get_todo(ctx.core, ctx.user, int(id))
    except todo_service.TodoError as exc:
        return {"fehler": str(exc)}
    ask = _confirm(ctx, "todo_delete", {"id": todo["id"]}, f"Soll ich die Aufgabe „{todo['title']}“ löschen?",
                   bestaetigung)
    if ask:
        return ask
    try:
        todo_service.delete_todo(ctx.core, ctx.user, int(id))
    except todo_service.TodoError as exc:
        return {"fehler": str(exc)}
    return {"erledigt": f"Aufgabe „{todo['title']}“ gelöscht."}


async def todo_comments(ctx: ToolContext, id: int) -> dict:
    from .. import todos as todo_service

    try:
        todo = todo_service.get_todo(ctx.core, ctx.user, int(id))
        rows = todo_service.comments(ctx.core, ctx.user, int(id))
    except todo_service.TodoError as exc:
        return {"fehler": str(exc)}
    return {"aufgabe": todo["title"], "kommentare": [
        {"von": r.get("user_name") or "", "text": r["text"], "wann": _when(r["created_at"])}
        for r in rows], "hinweis": "Neue Kommentare schreibt update_todo mit comment."}


async def manage_scheduled_task(ctx: ToolContext, id: int, action: str) -> dict:
    from .. import schedules as schedule_service

    act = _norm(action)
    try:
        if act in ("pausieren", "anhalten", "aus"):
            row = schedule_service.set_enabled(ctx.core, ctx.user, int(id), False)
            return {"erledigt": f"„{row['title']}“ ist pausiert."}
        if act in ("fortsetzen", "aktivieren", "ein"):
            row = schedule_service.set_enabled(ctx.core, ctx.user, int(id), True)
            return {"erledigt": f"„{row['title']}“ läuft wieder.", "naechster_lauf": _when(row.get("next_run"))}
    except schedule_service.ScheduleError as exc:
        return {"fehler": str(exc)}
    if act in ("jetzt", "jetzt_ausfuehren", "ausfuehren", "starten"):
        row = ctx.core.db.one("SELECT id, title FROM schedules WHERE id = ? AND user_id = ?", (int(id), ctx.user["id"]))
        if not row:
            return {"fehler": "Auftrag nicht gefunden."}
        if ctx.channel == "auftrag":
            return {"fehler": "Ein Auftrag kann keinen anderen Auftrag starten."}
        _spawn(schedule_service.run(ctx.core, row["id"]))
        return {"gestartet": row["title"], "hinweis": "Läuft im Hintergrund; das Ergebnis kommt als Benachrichtigung "
                                                       "und in der Unterhaltung des Auftrags."}
    return {"fehler": "Unbekannte Aktion. Möglich: pausieren, fortsetzen, jetzt_ausfuehren (löschen: "
                      "cancel_scheduled_task)."}


# --- System --------------------------------------------------------------------------------------
async def system_status(ctx: ToolContext) -> dict:
    from .. import __version__, voice
    from ..osint import sanctions

    telegram = ctx.core.telegram.status() if ctx.core.telegram is not None else {"running": False}
    sync = ctx.core.sync.overview()
    out: dict[str, Any] = {
        "version": __version__, "firma": ctx.core.get("company_name"),
        "betrieb": "Mac-App" if ctx.core.config.desktop_token else "Server",
        "ki_anbieter": ctx.core.get("llm_provider"), "modell": ctx.core.get("llm_model"),
        "telegram": {"aktiv": bool(telegram.get("running")), "bot": telegram.get("username") or "",
                     "fehler": telegram.get("error") or ""},
        "mitteilungen": ctx.core.push.enabled(),
        "sprache": {k: v for k, v in voice.status(ctx.core).items() if k in ("enabled", "stt", "tts", "conversation")},
        "abgleich": {"rolle": sync.get("role"), "server": (sync.get("client") or {}).get("server_name", ""),
                     "letzter_abgleich": _when((sync.get("client") or {}).get("last_ok"))},
    }
    if _admin(ctx):
        from .. import apikeys

        out["verschluesselung"] = ctx.core.db.cipher_info()
        out["schluessel"] = apikeys.overview(ctx.core)["counts"]
        out["sanktionslisten"] = [{"liste": s["label"], "eintraege": s["entries"], "stand": _when(s["fetched_at"])}
                                  for s in sanctions.status(ctx.core)]
        out["konten"] = ctx.core.db.val("SELECT count(*) FROM users WHERE active = 1")
        from .. import selfupdate

        if selfupdate.available(ctx.core):
            brief = _update_brief(selfupdate.overview(ctx.core))
            out["automatische_updates"] = {k: brief.get(k) for k in ("zustand", "meldung", "pausiert", "zuletzt_geprueft")}
    return out


def _update_brief(data: dict) -> dict:
    """Stand der automatischen Updates – knapp, für Chat und Systemstatus."""
    if not data.get("eingerichtet"):
        return {"eingerichtet": False, "hinweis": data.get("meldung", "")}
    installed = data.get("installiert") or {}
    available = data.get("verfuegbar") or {}
    last = data.get("letztes_update") or {}
    out = {
        "eingerichtet": True,
        "wo": "auf dem Pi" if data.get("ort") == "server" else "auf diesem Server",
        "zustand": data.get("zustand"), "meldung": data.get("meldung", ""),
        "pausiert": bool(data.get("pausiert")),
        "installiert": installed.get("version") or data.get("version_laufend"),
        "neueste_version": available.get("version") or "",
        "zuletzt_geprueft": _when(data.get("geprueft_am")),
        "naechste_pruefung": _when(data.get("naechste_pruefung")),
        "letztes_update": f"{last.get('von')} → {last.get('auf')} am {_when(last.get('am'))}" if last else "",
        "verlauf": [f"{_when(v.get('am'))}: {v.get('text')}" for v in (data.get("verlauf") or [])[:5]],
    }
    if data.get("zustand") == "zurueckgerollt" and data.get("fehlgeschlagen"):
        out["fehlgeschlagen"] = (data["fehlgeschlagen"] or {}).get("fehler", "")
    return out


async def server_update(ctx: ToolContext, action: str = "status") -> dict:
    from starlette.concurrency import run_in_threadpool

    from .. import selfupdate

    act = _norm(action)
    try:
        if act in ("jetzt", "jetzt_pruefen", "pruefen", "suchen", "aktualisieren"):
            data = await run_in_threadpool(selfupdate.check_now, ctx.core)
            ctx.core.audit("server_update_requested", f"{data.get('ort', '')} (Chat)", ctx.user)
            brief = _update_brief(data)
            brief["erledigt"] = ("Prüfung angefordert – der Server sucht jetzt nach einer neuen Version und installiert "
                                 "sie gleich (mit Sicherung; geht etwas schief, läuft die bisherige Version weiter). "
                                 "Ægis ist dabei etwa eine Minute nicht erreichbar.")
            return brief
        if act in ("pausieren", "anhalten", "aus"):
            data = await run_in_threadpool(selfupdate.pause, ctx.core, True)
            ctx.core.audit("server_update_paused", f"{data.get('ort', '')} (Chat)", ctx.user)
            return {**_update_brief(data), "erledigt": "Automatische Updates sind pausiert."}
        if act in ("fortsetzen", "einschalten", "ein"):
            data = await run_in_threadpool(selfupdate.pause, ctx.core, False)
            ctx.core.audit("server_update_resumed", f"{data.get('ort', '')} (Chat)", ctx.user)
            return {**_update_brief(data), "erledigt": "Automatische Updates laufen wieder."}
    except selfupdate.SelfUpdateError as exc:
        return {"fehler": str(exc)}
    if act not in ("status", "anzeigen", ""):
        return {"fehler": "Unbekannte Aktion. Möglich: status, jetzt_pruefen, pausieren, fortsetzen."}
    return _update_brief(await run_in_threadpool(selfupdate.overview, ctx.core))


async def device_update(ctx: ToolContext, action: str = "status") -> dict:
    """Mac/PC: den Stand des Pi (ohne Pi: von GitHub) holen und sich selbst bauen (aegis/geraete_update.py)."""
    from starlette.concurrency import run_in_threadpool

    from .. import geraete_update

    worker = geraete_update.updater(ctx.core)
    act = _norm(action)
    try:
        if act in ("jetzt", "aktualisieren", "bauen", "installieren"):
            data = await run_in_threadpool(worker.start, True)
            ctx.core.audit("device_update_requested", f"{data.get('zustand', '')} (Chat)", ctx.user)
        elif act in ("automatisch", "von_hand"):
            data = await run_in_threadpool(worker.set_mode, act)
            ctx.core.audit("device_update_mode", f"{act} (Chat)", ctx.user)
        elif act in ("status", "anzeigen", ""):
            data = await run_in_threadpool(worker.refresh)
        else:
            return {"fehler": "Unbekannte Aktion. Möglich: status, jetzt, automatisch, von_hand."}
    except geraete_update.DeviceUpdateError as exc:
        return {"fehler": str(exc)}
    release = data.get("freigabe") or {}
    return {
        "zustand": data.get("zustand"), "meldung": data.get("meldung"), "version_hier": data.get("version_hier"),
        "stand_hier": (data.get("stand_hier") or "")[:7] or "unbekannt",
        "updates_kommen_von": "GitHub (kein Server gekoppelt)" if data.get("quelle") == "github" else "Pi",
        "neuester_stand": release.get("stand") or "", "neueste_version": release.get("version") or "",
        "modus": data.get("modus"),
        "zuletzt_geprueft": _when(data.get("geprueft_am")),
        "fehlgeschlagen": (data.get("fehlgeschlagen") or {}).get("fehler", ""),
        "verlauf": [f"{_when(v.get('am'))}: {v.get('text')}" for v in (data.get("verlauf") or [])[:5]],
    }


async def speak_text(ctx: ToolContext, text: str) -> dict:
    from .. import voice

    if not ctx.core.get_bool("voice_enabled"):
        return {"fehler": "Sprache ist ausgeschaltet (Einstellungen → Sprache)."}
    speakable = voice.speakable(text or "")
    if not speakable.strip():
        return {"fehler": "Kein Text zum Vorlesen."}
    try:
        audio, mime = await voice.synthesize(ctx.core, speakable[:voice.MAX_SPEECH_CHARS], "mp3")
    except voice.VoiceError as exc:
        return {"fehler": str(exc)}
    info = ctx.store_file(f"Ægis vorgelesen.{'wav' if mime == 'audio/wav' else 'mp3'}", mime, audio)
    return {"datei": info["name"], "link": _file_link(info), "zeichen": len(speakable),
            "hinweis": "Die Audiodatei hängt an der Antwort."}


# --- Verwaltung (Administratoren) ------------------------------------------------------------------
_SECRET_HINT = ("API-Schlüssel, Tokens und Passwörter nimmt Ægis im Chat bewusst nicht an: Sie würden sonst an den "
                "KI-Anbieter übertragen und im Verlauf stehen. Ein Administrator trägt sie unter [Einstellungen → "
                "Schlüssel & Zugänge](/#/einstellungen/schluessel) ein; prüfen lassen sie sich mit api_keys.")


async def show_settings(ctx: ToolContext, group: str | None = None, search: str | None = None) -> dict:
    groups = sorted({s.group for s in SETTINGS.values() if s.group != "intern"})
    wanted = _norm(group)
    needle = (search or "").strip().lower()
    items = []
    for key, spec in SETTINGS.items():
        if spec.group == "intern" or (wanted and spec.group != wanted):
            continue
        if needle and needle not in key.lower() and needle not in spec.label.lower() and needle not in spec.help.lower():
            continue
        value = ctx.core.get(key)
        entry = {"einstellung": key, "bereich": spec.group, "name": spec.label, "art": spec.kind}
        if spec.secret:
            entry["wert"] = "hinterlegt" if value else "fehlt"
            entry["geheim"] = True
        else:
            entry["wert"] = value if len(value) <= 300 else value[:300] + " …"
        if spec.options:
            entry["auswahl"] = list(spec.options)
        items.append(entry)
    if not wanted and not needle:  # Überblick: ohne Filter wird es sonst zu lang
        return {"bereiche": groups, "anzahl": len(items),
                "hinweis": "Nenne einen Bereich (group) oder Suchbegriff (search), um die Werte zu sehen."}
    return {"einstellungen": items[:60], "bereiche": groups}


async def change_settings(ctx: ToolContext, values: dict, bestaetigung: bool | None = None) -> dict:
    from ..routers.admin import SettingsError, apply_settings

    if not isinstance(values, dict) or not values:
        return {"fehler": "Bitte die Einstellungen als {\"einstellung\": \"neuer Wert\"} angeben (Namen aus "
                          "show_settings)."}
    secret = [k for k in values if k in SETTINGS and SETTINGS[k].secret]
    if secret:
        return {"fehler": _SECRET_HINT, "betroffen": secret}
    unknown = [k for k in values if k not in SETTINGS or SETTINGS[k].group == "intern"]
    if unknown:
        return {"fehler": f"Unbekannte Einstellung: {', '.join(unknown)}. Namen liefert show_settings."}
    lines = []
    for key, value in values.items():
        spec = SETTINGS[key]
        old = ctx.core.get(key)
        shown = ("an" if value in (True, "1", 1, "true") else "aus") if spec.kind == "bool" else str(value)[:120]
        lines.append(f"{spec.label}: „{old[:60] if spec.kind != 'bool' else ('an' if old == '1' else 'aus')}“ → „{shown}“")
    ask = _confirm(ctx, "settings", values, "Soll ich diese Einstellungen ändern? " + "; ".join(lines), bestaetigung)
    if ask:
        return ask
    try:
        result = await apply_settings(ctx.core, ctx.user, values, "chat")
    except SettingsError as exc:
        return {"fehler": str(exc)}
    return {"geaendert": [SETTINGS[k].label for k in result["changed"]], "warnungen": result["warnings"],
            "hinweis": "Nichts geändert – die Werte waren schon so." if not result["changed"] else ""}


async def manage_system_prompt(ctx: ToolContext, action: str = "anzeigen", variante: str | None = None,
                               name: str | None = None, text: str | None = None,
                               bestaetigung: bool | None = None) -> dict:
    from . import bausteine as bs
    from . import systemprompt as sp
    from .tools import TOOLS_BY_NAME as tools_by_name

    link = "[Einstellungen → Systemprompt](/#/einstellungen?tab=systemprompt)"
    target = (name or "").strip()
    try:
        if action == "bausteine":
            return {"bausteine": [{"name": b["id"], "titel": b["label"], "wann": b["when"], "angepasst": b["customized"],
                                   "text": b["text"]} for b in sp.blocks_overview(ctx.core)],
                    "berechnet": [{"titel": c["label"], "wann": c["when"]} for c in sp.computed_sections(ctx.core, ctx.user)],
                    "bearbeiten": link}
        if action == "werkzeuge":
            rows = sp.tools_overview(ctx.core, ctx.user)
            if target:
                row = next((r for r in rows if r["name"] == target), None)
                if row is None:
                    return {"fehler": f"Unbekanntes Werkzeug „{target}“."}
                return {"werkzeug": row["name"], "titel": row["label"], "beschreibung": row["description"],
                        "angepasst": row["customized"], "parameter": row["params"], "bearbeiten": link}
            return {"anzahl": len(rows), "angepasst": [r["name"] for r in rows if r["customized"]],
                    "werkzeuge": [{"name": r["name"], "titel": r["label"], "bereich": r["category"]} for r in rows],
                    "hinweis": "Mit name=<werkzeug> zeigt Ægis Beschreibung und Parameter eines Werkzeugs."}
        if action in ("baustein_aendern", "werkzeug_aendern") or (action == "zuruecksetzen" and target):
            kind = "werkzeug" if action == "werkzeug_aendern" or (target in tools_by_name and target not in bs.BLOCKS) \
                else "baustein"
            if kind == "baustein" and target not in bs.BLOCKS:
                return {"fehler": f"Unbekannter Baustein „{target}“. Möglich: {', '.join(bs.BLOCKS)}."}
            if kind == "werkzeug" and target not in tools_by_name:
                return {"fehler": f"Unbekanntes Werkzeug „{target}“."}
            new = "" if action == "zuruecksetzen" else (text or "").strip()
            if action != "zuruecksetzen" and not new:
                return {"fehler": "Bitte den vollständigen neuen Text angeben (text). Zum Zurücksetzen "
                                  "action=zuruecksetzen mit name."}
            what = f"die Beschreibung des Werkzeugs „{target}“" if kind == "werkzeug" else \
                f"den Baustein „{bs.BLOCKS[target].label}“"
            question = (f"Soll ich {what} auf die eingebaute Fassung zurücksetzen?" if not new else
                        f"Soll ich {what} durch den neuen Text ({len(new)} Zeichen, beginnt mit „{new[:80]}“) ersetzen?")
            ask = _confirm(ctx, "systemprompt", {"art": kind, "name": target, "text": new}, question, bestaetigung)
            if ask:
                return ask
            changed = (sp.save_tool if kind == "werkzeug" else sp.save_block)(ctx.core, ctx.user, target, new, "chat")
            return {"geaendert": changed, "name": target,
                    "hinweis": "Gilt ab der nächsten Nachricht." if changed else "Nichts geändert – der Text war schon so."}
        variant = sp._variant(variante)
        label = sp.PROMPT_VARIANTS[variant][1]
        if action == "anzeigen":
            info = next(v for v in sp.overview(ctx.core, ctx.user)["variants"] if v["id"] == variant)
            return {"variante": label, "angepasst": info["customized"], "vorlage": info["template"],
                    "platzhalter": list(sp.PLACEHOLDERS), "automatisch_angehaengt": sp.AUTOMATIC,
                    "weiteres": "Bausteine mit action=bausteine, Werkzeug-Beschreibungen mit action=werkzeuge.",
                    "bearbeiten": link}
        if action == "vorschau":
            out = sp.preview(ctx.core, ctx.user, variant)
            return {"variante": label, "text": out["text"], "tokens": out["tokens"],
                    "werkzeuge": len(out["tools"]), "werkzeuge_tokens": out["tools_tokens"],
                    "hinweis": "Die vollständige Werkzeugliste steht unter " + link + "."}
        if action not in ("aendern", "zuruecksetzen"):
            return {"fehler": "action: anzeigen, vorschau, aendern, zuruecksetzen, bausteine, baustein_aendern, "
                              "werkzeuge oder werkzeug_aendern."}
        new = "" if action == "zuruecksetzen" else (text or "").strip()
        if action == "aendern" and not new:
            return {"fehler": "Bitte den vollständigen neuen Text der Vorlage angeben (text). Zum Zurücksetzen "
                              "action=zuruecksetzen."}
        question = (f"Soll ich den Systemprompt „{label}“ auf die eingebaute Fassung zurücksetzen?" if not new else
                    f"Soll ich den Systemprompt „{label}“ durch den neuen Text ({len(new)} Zeichen, beginnt mit "
                    f"„{new[:80]}“) ersetzen?")
        ask = _confirm(ctx, "systemprompt", {"variante": variant, "text": new}, question, bestaetigung)
        if ask:
            return ask
        result = sp.save(ctx.core, ctx.user, variant, new, "chat")
    except sp.PromptError as exc:
        return {"fehler": str(exc)}
    return {"geaendert": result["changed"], "variante": label, "angepasst": result["customized"],
            "hinweis": "Gilt ab der nächsten Nachricht." if result["changed"] else "Nichts geändert – der Text war schon so."}


async def test_ai_model(ctx: ToolContext, provider: str | None = None, model: str | None = None,
                        setting: str | None = None, kind: str = "text") -> dict:
    from ..routers.admin import ModelRef, ProviderRef, test_model, test_provider

    if provider and not model and not setting:
        result = await test_provider(ProviderRef(provider=_norm(provider)), ctx.user, ctx.core)
        return {"ok": result["ok"], "meldung": result["message"], "modelle": result["models"][:40]}
    result = await test_model(ModelRef(model=model or "", kind="vision" if _norm(kind) in ("vision", "bild") else "text",
                                       setting=setting or ""), ctx.user, ctx.core)
    return {"ok": result["ok"], "meldung": result["message"], "anbieter": result.get("provider_label", ""),
            "modell": result.get("model", ""), "vorschlaege": result.get("suggestions", [])[:8]}


async def api_keys(ctx: ToolContext, action: str = "anzeigen", key: str | None = None) -> dict:
    from .. import apikeys

    def brief(item: dict) -> dict:
        out = {"schluessel": item["key"], "dienst": item["name"], "zustand": item["state"], "wofuer": item["purpose"],
               "genutzt_von": item["used_by"], "beantragen": item["get_url"]}
        if item.get("last_check"):
            out["letzte_pruefung"] = f"{_when(item['last_check']['at'])}: {item['last_check']['message']}"
        if item.get("missing"):
            out["fehlt_noch"] = [SETTINGS[k].label for k in item["missing"]]
        if item.get("note"):
            out["hinweis"] = item["note"]
        return out

    act = _norm(action)
    if act in ("pruefen", "testen", "check"):
        if not key or _norm(key) in ("alle", "all"):
            todo = [s.setting for s in apikeys.specs() if s.test and apikeys.status(ctx.core, s)["state"] != "fehlt"]
            results = await asyncio.gather(*(apikeys.check(ctx.core, k) for k in todo))
            ctx.core.audit("keys_checked", f"{len(todo)} Schlüssel geprüft (Chat)", ctx.user)
            return {"geprueft": [{"dienst": r["name"], "ok": r["ok"], "meldung": r["message"]} for r in results],
                    "hinweis": "Fehlende Schlüssel wurden übersprungen." if results else "Es ist noch kein prüfbarer "
                                                                                       "Schlüssel hinterlegt."}
        items = apikeys.overview(ctx.core)["items"]
        found = next((i for i in items if i["key"] == key.strip()), None) or _pick(items, key, "name", "key")
        if not found:
            return {"fehler": "Unbekannter Schlüssel.", "schluessel": [i["name"] for i in items]}
        result = await apikeys.check(ctx.core, found["key"])
        ctx.core.audit("key_checked", f"{result['name']}: {result['state']} (Chat)", ctx.user)
        return {"dienst": result["name"], "ok": result["ok"], "meldung": result["message"], "zustand": result["state"]}
    if act in ("setzen", "aendern", "eintragen", "loeschen", "entfernen"):
        return {"fehler": _SECRET_HINT}
    data = apikeys.overview(ctx.core)
    return {"zaehlung": data["counts"], "schluessel": [brief(i) for i in data["items"]],
            "hinweis": "Werte zeigt Ægis nie an. " + _SECRET_HINT}


async def manage_skills(ctx: ToolContext, action: str = "anzeigen", skill: str | None = None, name: str | None = None,
                        description: str | None = None, instructions: str | None = None,
                        bestaetigung: bool | None = None) -> dict:
    rows = ctx.core.db.q("SELECT * FROM skills ORDER BY name COLLATE NOCASE")
    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        return {"skills": [{"id": r["id"], "slug": r["slug"], "name": r["name"], "beschreibung": r["description"],
                            "aktiv": bool(r["enabled"]), "mitgeliefert": bool(r["builtin"])} for r in rows],
                "hinweis": "Neue Skills legt create_skill an."}
    found = _pick(rows, skill, "slug", "name")
    if not found:
        return {"fehler": "Welcher Skill? Bitte Name, Kürzel oder Nummer angeben.", "skills": [r["name"] for r in rows]}
    if found.get("kind") in ("server", "terminal"):
        # Server-Befehle schaltet nur ein Admin in der Oberfläche frei – sonst könnte sich das Modell selbst freie
        # Befehle auf Servern erlauben (server_skills.py)
        return {"fehler": f"„{found['name']}“ ist ein Server-Skill. Den schaltet und ändert ein Admin nur unter "
                          "Skills & Tools in der Oberfläche, nicht im Chat.", "link": f"{ctx.core.base_url()}/#/skills"}
    if act in ("aktivieren", "einschalten", "deaktivieren", "ausschalten"):
        on = act in ("aktivieren", "einschalten")
        ctx.core.db.x("UPDATE skills SET enabled = ? WHERE id = ?", (int(on), found["id"]))
        ctx.core.audit("skill_updated", f"{found['name']}: {'an' if on else 'aus'} (Chat)", ctx.user)
        return {"erledigt": f"„{found['name']}“ ist {'aktiv' if on else 'deaktiviert'}."}
    if act in ("bearbeiten", "aendern"):
        new = {"name": (name or found["name"]).strip()[:60], "description": (description or found["description"]).strip()[:240],
               "instructions": (instructions or found["instructions"]).strip()[:200_000]}
        if not all(new.values()):
            return {"fehler": "Name, Beschreibung und Anleitung dürfen nicht leer sein."}
        ctx.core.db.x("UPDATE skills SET name = ?, description = ?, instructions = ? WHERE id = ?",
                      (new["name"], new["description"], new["instructions"], found["id"]))
        ctx.core.audit("skill_updated", f"{new['name']} (Chat)", ctx.user)
        return {"erledigt": f"„{new['name']}“ ist aktualisiert."}
    if act in ("loeschen", "entfernen"):
        if found["builtin"]:
            return {"fehler": "Mitgelieferte Skills lassen sich nur deaktivieren, nicht löschen."}
        ask = _confirm(ctx, "skill_delete", {"id": found["id"]}, f"Soll ich den Skill „{found['name']}“ löschen?",
                       bestaetigung)
        if ask:
            return ask
        ctx.core.db.x("DELETE FROM skills WHERE id = ?", (found["id"],))
        ctx.core.audit("skill_deleted", f"{found['name']} (Chat)", ctx.user)
        return {"erledigt": f"„{found['name']}“ gelöscht."}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, aktivieren, deaktivieren, bearbeiten, loeschen."}


_UNTOUCHABLE_TOOLS = {"manage_tools"}  # sonst sperrt sich der Chat selbst aus


async def manage_tools(ctx: ToolContext, action: str = "anzeigen", tool: str | None = None) -> dict:
    from .tools import TOOLS

    disabled = ctx.core.disabled_tools()
    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        by_cat: dict[str, list] = {}
        for t in TOOLS:
            by_cat.setdefault(t.category, []).append(f"{t.name} ({t.label})" + (" – aus" if t.name in disabled else ""))
        return {"werkzeuge": by_cat, "ausgeschaltet": sorted(disabled)}
    rows = [{"id": t.name, "name": t.name, "label": t.label} for t in TOOLS]
    found = _pick(rows, tool, "name", "label")
    if not found:
        return {"fehler": "Welches Werkzeug? Bitte den Namen aus der Liste angeben."}
    on = act in ("einschalten", "an", "aktivieren")
    if not on and found["name"] in _UNTOUCHABLE_TOOLS:
        return {"fehler": "Dieses Werkzeug bleibt an, sonst ließen sich Werkzeuge im Chat nicht mehr verwalten."}
    (disabled.discard if on else disabled.add)(found["name"])
    ctx.core.set("disabled_tools", json.dumps(sorted(disabled)), ctx.user["id"])
    ctx.core.audit("tool_toggled", f"{found['name']}: {'an' if on else 'aus'} (Chat)", ctx.user)
    return {"erledigt": f"{found['label']} ist {'eingeschaltet' if on else 'ausgeschaltet'}.",
            "gilt_ab": "der nächsten Nachricht"}


async def audit_log(ctx: ToolContext, limit: int = 30, search: str | None = None) -> dict:
    limit = max(1, min(int(limit or 30), 100))
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        rows = ctx.core.db.q("SELECT ts, actor, action, detail, ip FROM audit_log WHERE lower(action) LIKE ? OR "
                             "lower(detail) LIKE ? OR lower(actor) LIKE ? ORDER BY id DESC LIMIT ?",
                             (like, like, like, limit))
    else:
        rows = ctx.core.db.q("SELECT ts, actor, action, detail, ip FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
    return {"protokoll": [{"wann": _when(r["ts"]), "wer": r["actor"], "aktion": r["action"], "detail": r["detail"],
                           "ip": r["ip"]} for r in rows]}


def _credentials_file(ctx: ToolContext, account: dict, password: str, reason: str) -> dict:
    """Startpasswort als verschlüsselt abgelegte Textdatei – das Sprachmodell bekommt nur den Link."""
    text = (f"Ægis – Zugang für {account['name']}\n\nAdresse: {ctx.core.base_url() or '(Adresse von Ægis)'}\n"
            f"E-Mail: {account['email']}\nStartpasswort: {password}\n\n{reason}\nBitte nach der ersten Anmeldung unter "
            "Profil ein eigenes Passwort setzen. Diese Datei danach löschen.\n")
    return ctx.store_file(f"Zugang {account['name']}.txt", SECRET_MIME, text.encode())


def _new_password() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4)) + secrets.choice("23456789")


async def manage_users(ctx: ToolContext, action: str = "anzeigen", account: str | None = None,
                       name: str | None = None, email: str | None = None, role: str | None = None,
                       department: str | None = None, bestaetigung: bool | None = None) -> dict:
    from ..core import public_user
    from ..security import hash_password, validate_email

    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        rows = ctx.core.db.q("SELECT * FROM users ORDER BY active DESC, name")
        return {"konten": [{"id": u["id"], "name": u["name"], "email": u["email"], "rolle": ROLES.get(u["role"], u["role"]),
                            "abteilung": u["department"], "aktiv": bool(u["active"]),
                            "telegram": bool(u["telegram_chat_id"])} for u in rows],
                "rollen": ROLES}
    role_id = None
    if role:
        role_id = next((k for k, v in ROLES.items() if _norm(role) in (k, _norm(v))), None)
        if not role_id:
            return {"fehler": f"Unbekannte Rolle. Möglich: {', '.join(ROLES.values())}."}
    if act in ("anlegen", "neu", "erstellen"):
        from ..routers.auth import create_user

        if not name or not email:
            return {"fehler": "Für ein neues Konto brauche ich Name und E-Mail-Adresse (Rolle optional)."}
        email_clean = email.strip().lower()
        if not validate_email(email_clean):
            return {"fehler": "Bitte eine gültige E-Mail-Adresse angeben."}
        if ctx.core.db.one("SELECT id FROM users WHERE email = ?", (email_clean,)):
            return {"fehler": "Für diese E-Mail-Adresse gibt es bereits ein Konto."}
        role_id = role_id or "mitarbeiter"
        ask = _confirm(ctx, "user_create", {"name": name.strip(), "email": email_clean, "role": role_id,
                                            "department": (department or "").strip()},
                       f"Soll ich das Konto für {name.strip()} ({email_clean}, {ROLES[role_id]}) anlegen?", bestaetigung)
        if ask:
            return ask
        password = _new_password()
        try:
            user = create_user(ctx.core, name.strip(), email_clean, password, role_id, (department or "").strip())
        except Exception as exc:  # noqa: BLE001 – create_user meldet Fehler als HTTPException
            return {"fehler": getattr(exc, "detail", None) or str(exc)}
        ctx.core.audit("user_created", f"{user['email']} ({user['role']}) im Chat", ctx.user)
        info = _credentials_file(ctx, user, password, "Ihr Konto wurde angelegt.")
        return {"angelegt": public_user(user)["email"], "rolle": ROLES[user["role"]], "zugangsdaten": info["url"],
                "hinweis": "Das Startpasswort steht nur in der angehängten Datei – du kennst es nicht und nennst keins. "
                           "Sag dem Nutzer, dass er die Datei sicher weitergibt."}
    rows = ctx.core.db.q("SELECT * FROM users ORDER BY name")
    found = _pick(rows, account, "email", "name")
    if not found:
        return {"fehler": "Welches Konto? Bitte E-Mail-Adresse, Namen oder Nummer angeben."}
    admins = ctx.core.db.val("SELECT count(*) FROM users WHERE role = 'admin' AND active = 1")
    is_last_admin = found["role"] == "admin" and found["active"] and admins <= 1
    if act in ("aendern", "bearbeiten", "rolle"):
        changes: dict[str, Any] = {}
        if name and name.strip() and name.strip() != found["name"]:
            changes["name"] = name.strip()[:120]
        if department is not None and department.strip() != (found["department"] or ""):
            changes["department"] = department.strip()[:120]
        if email and email.strip().lower() != found["email"]:
            new_mail = email.strip().lower()
            if not validate_email(new_mail):
                return {"fehler": "Bitte eine gültige E-Mail-Adresse angeben."}
            if ctx.core.db.one("SELECT id FROM users WHERE email = ? AND id != ?", (new_mail, found["id"])):
                return {"fehler": "Für diese E-Mail-Adresse gibt es bereits ein Konto."}
            changes["email"] = new_mail
        if role_id and role_id != found["role"]:
            if is_last_admin:
                return {"fehler": "Das letzte Administrator-Konto kann nicht herabgestuft werden."}
            changes["role"] = role_id
        if not changes:
            return {"hinweis": "Nichts zu ändern."}
        summary = ", ".join(f"{k}: {ROLES.get(v, v) if k == 'role' else v}" for k, v in changes.items())
        ask = _confirm(ctx, "user_update", {"id": found["id"], **changes},
                       f"Soll ich beim Konto {found['name']} ändern: {summary}?", bestaetigung)
        if ask:
            return ask
        cols = ", ".join(f"{k} = ?" for k in changes)
        ctx.core.db.x(f"UPDATE users SET {cols} WHERE id = ?", (*changes.values(), found["id"]))
        ctx.core.audit("user_updated", f"{found['email']}: {', '.join(changes)} (Chat)", ctx.user)
        return {"erledigt": f"Konto {found['name']} geändert: {summary}."}
    if act in ("deaktivieren", "sperren", "aktivieren", "entsperren"):
        on = act in ("aktivieren", "entsperren")
        if not on and found["id"] == ctx.user["id"]:
            return {"fehler": "Das eigene Konto lässt sich nicht im Chat deaktivieren."}
        if not on and is_last_admin:
            return {"fehler": "Das letzte Administrator-Konto kann nicht deaktiviert werden."}
        ask = _confirm(ctx, "user_active", {"id": found["id"], "on": on},
                       f"Soll ich das Konto {found['name']} ({found['email']}) "
                       f"{'wieder freischalten' if on else 'deaktivieren (alle Sitzungen enden)'}?", bestaetigung)
        if ask:
            return ask
        ctx.core.db.x("UPDATE users SET active = ? WHERE id = ?", (int(on), found["id"]))
        if not on:
            ctx.core.db.x("DELETE FROM sessions WHERE user_id = ?", (found["id"],))
        ctx.core.audit("user_updated", f"{found['email']}: active (Chat)", ctx.user)
        return {"erledigt": f"Konto {found['name']} ist {'aktiv' if on else 'deaktiviert'}."}
    if act in ("passwort_zuruecksetzen", "passwort", "zuruecksetzen"):
        if found["id"] == ctx.user["id"]:
            return {"fehler": "Das eigene Passwort ändert man unter [Profil](/#/profil)."}
        ask = _confirm(ctx, "user_password", {"id": found["id"]},
                       f"Soll ich für {found['name']} ein neues Startpasswort erzeugen? Alle Sitzungen dieses Kontos "
                       "enden.", bestaetigung)
        if ask:
            return ask
        password = _new_password()
        ctx.core.db.x("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), found["id"]))
        ctx.core.db.x("DELETE FROM sessions WHERE user_id = ?", (found["id"],))
        ctx.core.audit("user_updated", f"{found['email']}: Passwort zurückgesetzt (Chat)", ctx.user)
        info = _credentials_file(ctx, found, password, "Ihr Passwort wurde zurückgesetzt.")
        return {"erledigt": f"Neues Startpasswort für {found['name']} erzeugt.", "zugangsdaten": info["url"],
                "hinweis": "Das Passwort steht nur in der angehängten Datei – du kennst es nicht und nennst keins."}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, anlegen, aendern, deaktivieren, aktivieren, "
                      "passwort_zuruecksetzen."}


async def sync_control(ctx: ToolContext, action: str = "status", device: str | None = None,
                       bestaetigung: bool | None = None) -> dict:
    from starlette.concurrency import run_in_threadpool

    from ..sync import SyncError, device_name

    sync = ctx.core.sync
    act = _norm(action)
    if act in ("jetzt", "jetzt_abgleichen", "abgleichen"):
        if not sync.is_client():
            return {"fehler": "Dieses Gerät ist mit keinem Server gekoppelt."}
        try:
            result = await run_in_threadpool(sync.sync_once)
        except SyncError as exc:
            return {"fehler": str(exc)}
        await sync._client_housekeeping()
        return {"erledigt": "Abgeglichen.", "ergebnis": {k: v for k, v in result.items() if isinstance(v, (int, str))}}
    if act in ("alles_nachholen", "nachholen", "vollstaendig", "vollstaendig_abgleichen"):
        if not sync.is_client():
            return {"fehler": "Dieses Gerät ist mit keinem Server gekoppelt – „Alles nachholen“ startet das gekoppelte "
                              "Gerät (z. B. die Mac-App)."}
        try:
            report = await run_in_threadpool(sync.full_check)
        except SyncError as exc:
            return {"fehler": str(exc)}
        tables = {}
        for part in report["databases"].values():
            for table, n in part.get("tables", {}).items():
                tables[table] = tables.get(table, 0) + n
        return {"erledigt": "Alles nachgeholt – beide Seiten haben jetzt dieselben Einträge."
                if report["sent"] or report["fetched"] else "Alles nachgeholt – es fehlte nichts.",
                "an_den_server": report["sent"], "vom_server": report["fetched"], "tabellen": tables}
    if act in ("trennen", "entkoppeln"):
        client = sync.client()
        if not client:
            return {"hinweis": "Dieses Gerät ist mit keinem Server gekoppelt."}
        ask = _confirm(ctx, "sync_disconnect", {"url": client["url"]},
                       f"Soll ich die Kopplung mit {client['server_name'] or client['url']} lösen? Ægis auf diesem "
                       "Gerät rechnet danach allein weiter.", bestaetigung)
        if ask:
            return ask
        sync.disconnect()
        ctx.core.audit("sync_disconnected", f"Kopplung mit {client['url']} gelöst (Chat)", ctx.user)
        return {"erledigt": "Kopplung gelöst."}
    if act in ("geraet_entfernen", "entfernen", "sperren"):
        devices = [d for d in sync.devices() if not d.get("revoked")]
        found = _pick(devices, device, "name")
        if not found:
            return {"fehler": "Welches Gerät? Bitte Namen oder ID angeben.",
                    "geraete": [{"id": d["id"], "name": d["name"]} for d in devices]}
        ask = _confirm(ctx, "sync_revoke", {"id": found["id"]},
                       f"Soll „{found['name']}“ nicht mehr mit diesem Server abgleichen dürfen?", bestaetigung)
        if ask:
            return ask
        sync.revoke(found["id"])
        ctx.core.audit("sync_device_removed", f"{found['id']} (Chat)", ctx.user)
        return {"erledigt": f"„{found['name']}“ ist entfernt."}
    info = sync.overview()
    client = info.get("client")
    out: dict[str, Any] = {"rolle": {"client": "gekoppelt mit einem Server", "server": "Server für andere Geräte",
                                     "aus": "kein Abgleich"}.get(info.get("role"), info.get("role")),
                           "dieses_geraet": device_name()}
    if client:
        full = info.get("full") or {}
        out.update(server=client["server_name"] or client["url"], letzter_abgleich=_when(client["last_ok"]),
                   letzter_fehler=client["last_error"] or "", ausstehend=client["pending"],
                   vollstaendig_geprueft=_when(full.get("last_full")) if full.get("last_full") else "noch nie",
                   zuletzt_nachgeholt={"an_den_server": (full.get("last_result") or {}).get("sent", 0),
                                       "vom_server": (full.get("last_result") or {}).get("fetched", 0)})
    else:
        out["geraete"] = [{"id": d["id"], "name": d["name"], "zuletzt": _when(d.get("last_seen")),
                           "entfernt": bool(d.get("revoked"))} for d in sync.devices()]
    out["hinweis"] = ("Eine neue Kopplung richtet man in der Oberfläche ein (Einstellungen → Abgleich), weil dafür "
                      "das Passwort des Server-Kontos nötig ist – Passwörter nimmt Ægis im Chat nicht an.")
    return out


# --- OSINT-Verwaltung ------------------------------------------------------------------------------
def _osint_ok(ctx: ToolContext) -> bool:
    from ..osint import service

    return service.allowed(ctx.core, ctx.user)


async def osint_cases(ctx: ToolContext, action: str = "anzeigen", case_id: str | None = None, number: int | None = None,
                      bestaetigung: bool | None = None) -> dict:
    from ..osint import service
    from ..osint.dossier import DossierError

    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        rows = service.list_cases(ctx.core, ctx.user, 40)
        return {"recherchen": [{"case_id": r["id"], "art": r["kind_label"], "ziel": r["target"], "zweck": r["purpose_label"],
                                "status": r["status"], "risiko": r["risk"], "wann": _when(r["created_at"]),
                                "kurz": (r["summary"] or "")[:160], "link": f"/#/recherche/fall/{r['id']}"} for r in rows]}
    try:
        case = service.get_case(ctx.core, (case_id or "").strip(), ctx.user)
    except service.OsintError as exc:
        return {"fehler": str(exc) + " Fallnummern liefert osint_cases mit action=anzeigen."}
    if act in ("lesen", "oeffnen", "details"):
        from .tools import _osint_output

        return _osint_output(ctx, case)
    if act in ("loeschen", "entfernen"):
        ask = _confirm(ctx, "osint_case_delete", {"id": case["id"]},
                       f"Soll ich die Recherche „{case['kind_label']}: {case['target']}“ löschen?", bestaetigung)
        if ask:
            return ask
        service.delete_case(ctx.core, case["id"], ctx.user)
        return {"erledigt": f"Recherche „{case['target']}“ gelöscht."}
    if act in ("kandidat_als_akte", "kandidat", "akte_aus_kandidat"):
        try:
            item = service.candidate_dossier(ctx.core, ctx.user, case, int(number or 0), author="ki")
        except (service.OsintError, DossierError) as exc:
            return {"fehler": str(exc)}
        return {"akte": item["title"], "link": f"/#/recherche/akte/{item['id']}"}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, lesen, loeschen, kandidat_als_akte (PDF: osint_report)."}


async def osint_dossier_manage(ctx: ToolContext, action: str, dossier: str | None = None, title: str | None = None,
                               description: str | None = None, item: int | None = None, content: str | None = None,
                               url: str | None = None, bestaetigung: bool | None = None) -> dict:
    from ..osint import dossier as dossier_mod
    from ..osint import pdf as osint_pdf
    from ..osint import service

    try:
        target = dossier_mod.resolve(ctx.core, ctx.user, dossier, ctx.dossier_id)
    except dossier_mod.DossierError as exc:
        return {"fehler": str(exc)}
    act = _norm(action)
    link = f"/#/recherche/akte/{target['id']}"
    try:
        if act in ("umbenennen", "aendern", "beschreibung"):
            updated = dossier_mod.update(ctx.core, target["id"], ctx.user, title, description)
            return {"erledigt": f"Akte heißt „{updated['title']}“.", "link": link}
        if act in ("eintrag_aendern", "eintrag_bearbeiten"):
            entry = dossier_mod.update_item(ctx.core, target["id"], int(item or 0), ctx.user, title, content, url)
            return {"erledigt": f"Eintrag „{entry['title'] or entry['kind_label']}“ geändert.", "link": link}
        if act in ("eintrag_loeschen", "eintrag_entfernen"):
            entry = next((i for i in target.get("items") or [] if i["id"] == int(item or 0)), None)
            if not entry:
                return {"fehler": "Eintrag nicht gefunden – Nummern liefert osint_dossier_read."}
            ask = _confirm(ctx, "dossier_item_delete", {"id": entry["id"]},
                           f"Soll ich den Eintrag „{entry['title'] or entry['kind_label']}“ aus der Akte "
                           f"„{target['title']}“ löschen?", bestaetigung)
            if ask:
                return ask
            dossier_mod.delete_item(ctx.core, target["id"], entry["id"], ctx.user)
            return {"erledigt": "Eintrag gelöscht.", "link": link}
        if act in ("loeschen", "akte_loeschen"):
            ask = _confirm(ctx, "dossier_delete", {"id": target["id"]},
                           f"Soll ich die ganze Akte „{target['title']}“ mit allen Einträgen und Dateien löschen?",
                           bestaetigung)
            if ask:
                return ask
            dossier_mod.delete(ctx.core, target["id"], ctx.user)
            return {"erledigt": f"Akte „{target['title']}“ gelöscht."}
    except dossier_mod.DossierError as exc:
        return {"fehler": str(exc)}
    if act in ("pdf", "bericht", "export"):
        def preview(file_id: str) -> bytes | None:
            row = ctx.core.db.one("SELECT preview, mime, content FROM osint_dossier_files WHERE id = ? AND dossier_id = ?",
                                  (file_id, target["id"]))
            if not row:
                return None
            if row["preview"]:
                return bytes(row["preview"])
            return bytes(row["content"]) if row["mime"] in ("image/jpeg", "image/png") else None

        pdf = await asyncio.to_thread(osint_pdf.dossier_pdf, target, service.LEGAL_NOTE, ctx.core.base_url(), preview)
        stem = re.sub(r"[^\w\-. äöüÄÖÜß]", "_", target["title"])[:60] or "Akte"
        info = ctx.store_file(f"Akte {stem}.pdf", "application/pdf", pdf)
        return {"datei": info["name"], "link": info["url"], "hinweis": "Das PDF hängt an der Antwort."}
    return {"fehler": "Unbekannte Aktion. Möglich: umbenennen, eintrag_aendern, eintrag_loeschen, loeschen, pdf "
                      "(anlegen/ergänzen: osint_dossier_create, osint_dossier_add)."}


async def osint_clean_file(ctx: ToolContext, file: str | None = None) -> dict:
    from ..osint import metadata
    from ..rag.extract import mime_for

    row = _attachment(ctx, file)
    if not row:
        return {"fehler": "In diesem Gespräch gibt es keine passende angehängte Datei."}
    name = row["name"]
    if not metadata.cleanable(name):
        return {"fehler": "Für dieses Format gibt es keine bereinigte Kopie. Bitte beim Export die Metadaten weglassen "
                          "(z. B. „Ort entfernen“ in der Fotos-App)."}
    data = _upload(ctx.user["id"], name)
    if data is None:
        return {"fehler": f"Die Originaldatei „{name}“ liegt nicht mehr vor (Ægis hält Anhänge nur zwei Stunden im "
                          "Arbeitsspeicher). Bitte die Datei noch einmal anhängen."}
    try:
        if metadata.ext_of(name) in metadata.CLEANABLE_IMAGES:
            out_name, cleaned = await asyncio.to_thread(metadata.clean_image, name, data)
        else:
            out_name, cleaned = name, await asyncio.to_thread(metadata.clean, name, data)
    except metadata.MetadataError as exc:
        return {"fehler": str(exc)}
    except Exception:  # noqa: BLE001
        return {"fehler": "Die Datei ließ sich nicht bereinigen."}
    stem, _, ext = out_name.rpartition(".")
    ctx.core.audit("osint_file_cleaned", f"{name} (Chat)", ctx.user)
    info = ctx.store_file(f"{stem or out_name} (bereinigt).{ext}", mime_for(out_name), cleaned)
    return {"datei": info["name"], "link": info["url"], "vorher_bytes": len(data), "nachher_bytes": len(cleaned),
            "hinweis": "Die bereinigte Kopie (ohne Ort, Gerät, Autor, Kommentare) hängt an der Antwort."}


async def osint_admin(ctx: ToolContext, action: str = "quellen", source: str | None = None) -> dict:
    from ..osint import sanctions, service

    act = _norm(action)
    if act in ("quellen", "anzeigen", ""):
        return {"quellen": [{"id": s["id"], "name": s["name"], "anbieter": s["provider"], "aktiv": s["enabled"],
                             "eingeschaltet": s["switched_on"], "braucht_schluessel": s["needs_key"] and not s["key_set"],
                             "gruppe": s["group"]} for s in service.sources_overview(ctx.core)]}
    if act in ("quelle_ein", "quelle_aus", "einschalten", "ausschalten"):
        rows = [{"id": s["id"], "name": s["name"]} for s in service.sources_overview(ctx.core)]
        found = _pick(rows, source, "name")
        if not found:
            return {"fehler": "Welche Quelle? Bitte ID oder Namen aus der Liste angeben."}
        disabled = sanctions.core_disabled(ctx.core)
        on = act in ("quelle_ein", "einschalten")
        (disabled.discard if on else disabled.add)(found["id"])
        service.set_disabled_sources(ctx.core, set(disabled), ctx.user)
        ctx.core.audit("osint_sources_changed", "abgeschaltet: " + (", ".join(sorted(disabled)) or "keine") + " (Chat)",
                       ctx.user)
        return {"erledigt": f"{found['name']} ist {'eingeschaltet' if on else 'abgeschaltet'}."}
    if act in ("sanktionslisten", "sanktionen"):
        return {"listen": [{"liste": s["label"], "eintraege": s["entries"], "stand": _when(s["fetched_at"])}
                           for s in sanctions.status(ctx.core)]}
    if act in ("sanktionslisten_laden", "sanktionen_aktualisieren", "listen_laden"):
        ctx.core.audit("osint_sanctions_refresh", "Chat", ctx.user)
        _spawn(sanctions.refresh(ctx.core, user_id=ctx.user["id"]))
        return {"gestartet": True, "hinweis": "Die Listen laden im Hintergrund (einige Minuten). Stand: "
                                              "osint_admin action=sanktionslisten."}
    if act in ("protokoll", "anfragen", "log"):
        service.purge_expired(ctx.core)
        rows = service.requests_for(ctx.core, limit=40)
        return {"anfragen": [{"wann": _when(r["ts"]), "wer": r.get("user_name"), "quelle": r.get("source"),
                              "ziel": r.get("target"), "zweck": r.get("purpose"), "status": r.get("status")} for r in rows]}
    return {"fehler": "Unbekannte Aktion. Möglich: quellen, quelle_ein, quelle_aus, sanktionslisten, "
                      "sanktionslisten_laden, protokoll."}


# --- WhatsApp ------------------------------------------------------------------------------------
def _social_ok(ctx: ToolContext) -> bool:
    from ..social import store

    return store.allowed(ctx.core, ctx.user)


def _store_pdf(ctx: ToolContext, name: str, data: bytes) -> dict:
    info = ctx.store_file(name, "application/pdf", data)
    return {"datei": info["name"], "link": info["url"], "hinweis": "Das PDF hängt an der Antwort."}


async def whatsapp_manage_contact(ctx: ToolContext, contact: str | None = None, action: str = "aendern",
                                  name: str | None = None, relation: str | None = None, relation_note: str | None = None,
                                  phone: str | None = None, notes: str | None = None, target_days: int | None = None,
                                  bestaetigung: bool | None = None) -> dict:
    from ..social import pdf as social_pdf
    from ..social import service, store
    from ..social.store import SocialError
    from .tools import _social_contact

    found = _social_contact(ctx, contact)
    if not found:
        return {"fehler": "Kontakt nicht gefunden – bitte den Namen so angeben, wie er in Ægis heißt."}
    act = _norm(action)
    link = f"/#/whatsapp/kontakt/{found['id']}"
    try:
        if act in ("aendern", "bearbeiten"):
            fields: dict[str, Any] = {}
            if name is not None:
                fields["name"] = name
            if relation is not None:
                rel = _norm(relation)
                rel = next((k for k, v in store.RELATIONS.items() if rel in (k, _norm(v))), rel)
                fields["relation"] = rel
            for key, value in (("relation_note", relation_note), ("phone", phone), ("notes", notes)):
                if value is not None:
                    fields[key] = value
            if target_days is not None:
                fields["target_days"] = target_days
            if not fields:
                return {"fehler": "Was soll sich ändern? Möglich: name, relation, relation_note, phone, notes, "
                                  "target_days.", "beziehungen": list(store.RELATIONS)}
            updated = store.update_contact(ctx.core, ctx.user, found["id"], **fields)
            return {"erledigt": f"{updated['name']} aktualisiert.", "beziehung": updated["relation_label"],
                    "rhythmus_tage": updated.get("target"), "link": link}
        if act in ("einschaetzen", "analysieren", "einschaetzung"):
            result = await service.analyze_contact(ctx.core, ctx.user, found["id"])
            analysis = result.get("analysis") if isinstance(result, dict) and "analysis" in result else result
            return {"kontakt": found["name"], "einschaetzung": analysis, "link": link,
                    "hinweis": "Beschreibt nur das Kommunikationsverhalten, keine Diagnose."}
        if act in ("pdf", "bericht", "kontaktprofil"):
            detail = service.contact_detail(ctx.core, ctx.user, found["id"])
            data = await asyncio.to_thread(social_pdf.contact_pdf, ctx.user, detail)
            return _store_pdf(ctx, f"Kontaktprofil {detail['contact']['name']}.pdf", data)
        if act in ("loeschen", "entfernen"):
            ask = _confirm(ctx, "social_contact_delete", {"id": found["id"]},
                           f"Soll ich {found['name']} mit allen Einzelchats, Nachrichten, Medien und Einschätzungen aus "
                           "Ægis löschen?", bestaetigung)
            if ask:
                return ask
            result = store.delete_contact(ctx.core, ctx.user, found["id"])
            return {"erledigt": f"{found['name']} gelöscht.", "geloescht": result}
    except SocialError as exc:
        return {"fehler": str(exc)}
    return {"fehler": "Unbekannte Aktion. Möglich: aendern, einschaetzen, pdf, loeschen."}


async def whatsapp_drafts(ctx: ToolContext, action: str = "anzeigen", draft: int | None = None,
                          text: str | None = None) -> dict:
    from ..social import service
    from ..social.store import SocialError

    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        rows = service.drafts_for(ctx.core, ctx.user, limit=20)
        return {"entwuerfe": [{"id": d["id"], "kontakt": d.get("contact_name"), "status": d.get("status"),
                               "varianten": [v["text"] for v in d.get("variants") or []][:3],
                               "freigegeben": d.get("final_text") or ""} for d in rows],
                "hinweis": "Ægis sendet nie selbst. Freigegebene Texte sendet der Nutzer in WhatsApp."}
    try:
        if act in ("freigeben", "uebernehmen"):
            row = ctx.core.db.one("SELECT variants FROM social_drafts WHERE id = ? AND user_id = ?",
                                  (int(draft or 0), ctx.user["id"]))
            if not row:
                return {"fehler": "Entwurf nicht gefunden."}
            final = (text or "").strip()
            if not final:
                variants = json.loads(row["variants"] or "[]")
                final = (variants[0].get("text") if variants and isinstance(variants[0], dict) else "") or ""
            out = service.decide_draft(ctx.core, ctx.user, int(draft or 0), "freigeben", final)
            return {"freigegeben": out.get("final_text") or final, "whatsapp_link": out.get("wa_link") or out.get("link"),
                    "hinweis": "Nicht gesendet. Der Nutzer öffnet den Link oder kopiert den Text und sendet selbst."}
        if act in ("verwerfen", "loeschen"):
            service.decide_draft(ctx.core, ctx.user, int(draft or 0), "verwerfen")
            return {"erledigt": "Entwurf verworfen."}
    except SocialError as exc:
        return {"fehler": str(exc)}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, freigeben, verwerfen (neue Entwürfe: whatsapp_draft)."}


async def whatsapp_my_analysis(ctx: ToolContext, action: str = "analysieren") -> dict:
    from ..social import pdf as social_pdf
    from ..social import service
    from ..social.store import SocialError

    act = _norm(action)
    if act in ("pdf", "bericht", "verhaltensprofil"):
        data = await asyncio.to_thread(social_pdf.profile_pdf, ctx.user, service.me(ctx.core, ctx.user),
                                       service.dashboard(ctx.core, ctx.user))
        return _store_pdf(ctx, f"Verhaltensprofil {ctx.user['name']}.pdf", data)
    try:
        result = await service.analyze_self(ctx.core, ctx.user)
    except SocialError as exc:
        return {"fehler": str(exc)}
    analysis = result.get("analysis") if isinstance(result, dict) and "analysis" in result else result
    return {"ki_profil": analysis, "link": "/#/whatsapp/ich"}


async def whatsapp_chats(ctx: ToolContext, action: str = "anzeigen", chat: str | None = None,
                         bestaetigung: bool | None = None) -> dict:
    from ..social import store
    from ..social.store import SocialError

    rows = store.chats(ctx.core, ctx.user)
    act = _norm(action)
    if act in ("anzeigen", "liste", ""):
        return {"chats": [{"id": c["id"], "titel": c["title"], "art": c.get("kind"),
                           "nachrichten": c.get("message_count"), "bis": _when(c.get("last_ts"), False)}
                          for c in rows[:60]],
                "import": "Neue Exporte lädt man unter [WhatsApp → Import](/#/whatsapp/import) hoch oder schickt sie "
                          "per Telegram mit „/whatsapp“; laufend holt whatsapp_sync."}
    if act in ("loeschen", "entfernen"):
        found = _pick(rows, chat, "title")
        if not found:
            return {"fehler": "Welcher Chat? Bitte Titel oder ID aus der Liste angeben."}
        ask = _confirm(ctx, "social_chat_delete", {"id": found["id"]},
                       f"Soll ich den Chat „{found['title']}“ mit allen Nachrichten und Medien aus Ægis löschen?",
                       bestaetigung)
        if ask:
            return ask
        try:
            store.delete_chat(ctx.core, ctx.user, found["id"])
        except SocialError as exc:
            return {"fehler": str(exc)}
        return {"erledigt": f"Chat „{found['title']}“ gelöscht."}
    if act in ("alles_loeschen", "alle_loeschen"):
        ask = _confirm(ctx, "social_delete_all", {}, "Soll ich wirklich ALLE WhatsApp-Daten in Ægis löschen (Chats, "
                       "Kontakte, Medien, Profile, Entwürfe)? Das lässt sich nicht rückgängig machen.", bestaetigung)
        if ask:
            return ask
        return {"erledigt": "Alle WhatsApp-Daten gelöscht.", "geloescht": store.delete_everything(ctx.core, ctx.user)}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, loeschen, alles_loeschen."}


async def whatsapp_auto(ctx: ToolContext, action: str = "anzeigen", source: str | None = None, kind: str | None = None,
                        path: str | None = None, minutes: int | None = None, bestaetigung: bool | None = None) -> dict:
    from ..social import autosync
    from ..social.store import SocialError

    act = _norm(action)
    try:
        if act in ("anzeigen", "liste", ""):
            data = autosync.overview(ctx.core, ctx.user)
            return {"eingeschaltet": data["enabled"], "dieser_rechner": data["host"],
                    "einrichten_moeglich": data["may_configure"], "arten": data["kinds"],
                    "quellen": [{"id": s["id"], "name": s["label"], "art": s["kind"], "rechner": s.get("host"),
                                 "aktiv": s.get("enabled"), "takt_min": s.get("interval_min"),
                                 "zuletzt": _when(s.get("last_run")), "chats_gewaehlt": s.get("selected")} for s in data["sources"]],
                    "gefunden": [{"art": f["kind"], "pfad": f["path"], "eingerichtet": f["configured"]}
                                 | ({"lesbar": f["readable"], "befund": f["reason"], "stattdessen": f["fallback"]}
                                    if f["kind"] == "windows" else {})
                                 | ({"verschluesselt": True} if f.get("encrypted") else {})
                                 for f in data["found"]]}
        if act in ("einrichten", "anlegen", "neu"):
            if not kind:
                return {"fehler": "Welche Quelle? art = " + ", ".join(autosync.KINDS) + " (Pfad optional)."}
            created = await asyncio.to_thread(autosync.create_source, ctx.core, ctx.user, _norm(kind), path or "", None)
            return {"erledigt": f"„{created['label']}“ eingerichtet.", "id": created["id"],
                    "hinweis": "Welche Chats abgeglichen werden, wählt der Nutzer unter [WhatsApp → Automatisch]"
                               "(/#/whatsapp/auto)."}
        found = _pick(autosync.sources(ctx.core, ctx.user), source, "label", "kind")
        if not found:
            return {"fehler": "Welche Quelle? Bitte Namen oder ID aus whatsapp_auto action=anzeigen angeben."}
        if act in ("ein", "aus", "einschalten", "ausschalten", "pausieren"):
            on = act in ("ein", "einschalten")
            autosync.update_source(ctx.core, ctx.user, found["id"], enabled_=on)
            return {"erledigt": f"„{found['label']}“ ist {'aktiv' if on else 'pausiert'}."}
        if act in ("takt", "intervall"):
            out = autosync.update_source(ctx.core, ctx.user, found["id"], interval_min=int(minutes or 0))
            return {"erledigt": f"„{found['label']}“ gleicht alle {out.get('interval_min')} Minuten ab."}
        if act in ("loeschen", "entfernen"):
            ask = _confirm(ctx, "social_source_delete", {"id": found["id"]},
                           f"Soll ich den automatischen Abgleich „{found['label']}“ entfernen? Bereits übernommene "
                           "Nachrichten bleiben.", bestaetigung)
            if ask:
                return ask
            autosync.delete_source(ctx.core, ctx.user, found["id"])
            return {"erledigt": f"„{found['label']}“ entfernt."}
    except SocialError as exc:
        return {"fehler": str(exc)}
    return {"fehler": "Unbekannte Aktion. Möglich: anzeigen, einrichten, ein, aus, takt, loeschen (jetzt abgleichen: "
                      "whatsapp_sync)."}


# --- Befinden ------------------------------------------------------------------------------------
def _wellbeing_ok(ctx: ToolContext) -> bool:
    from ..social import wellbeing

    return wellbeing.allowed(ctx.core, ctx.user)


async def wellbeing(ctx: ToolContext, action: str = "ueberblick", mood: int | None = None, note: str | None = None,
                    day: str | None = None, start: str | None = None, end: str | None = None, id: int | None = None,
                    bestaetigung: bool | None = None) -> dict:
    from ..social import wellbeing as wb
    from ..social.store import SocialError

    act = _norm(action)
    try:
        if act in ("zustimmen", "zustimmung"):
            ask = _confirm(ctx, "wellbeing_consent", {}, "Darf Ægis Ihre eigenen WhatsApp-Nachrichten zur "
                           "Selbstbeobachtung auswerten (Wochenwerte, Arbeitszeiten, Selbsteinschätzung)? Das ist keine "
                           "Diagnose; Sie können jederzeit widerrufen, dann wird alles gelöscht.", bestaetigung)
            if ask:
                return ask
            wb.give_consent(ctx.core, ctx.user)
            return {"erledigt": "Zustimmung erteilt.", "link": "/#/whatsapp/befinden"}
        if act in ("zustimmung_zurueckziehen", "widerrufen", "alles_loeschen", "loeschen"):
            ask = _confirm(ctx, "wellbeing_delete", {}, "Soll ich die Zustimmung zurückziehen und alle Arbeitszeiten, "
                           "Selbsteinschätzungen und den iPhone-Zugang löschen?", bestaetigung)
            if ask:
                return ask
            return {"erledigt": "Zustimmung zurückgezogen, alles gelöscht.", "geloescht": wb.delete_all(ctx.core, ctx.user)}
        if act in ("einschaetzung", "checkin", "stimmung"):
            if mood is None:
                return {"fehler": "Wie geht es Ihnen heute auf einer Skala von 1 bis 5?", "skala": wb.MOODS}
            out = wb.checkin(ctx.core, ctx.user, int(mood), note or "")
            return {"erledigt": f"Für heute notiert: {wb.MOODS[out['mood']]}.", "tag": out["day"]}
        if act in ("mitteilungen_ein", "mitteilungen_aus"):
            on = act == "mitteilungen_ein"
            wb.set_notify(ctx.core, ctx.user, on)
            return {"erledigt": f"Hinweise per Mitteilung sind {'an' if on else 'aus'}."}
        if act in ("arbeitszeit_nachtragen", "arbeitszeit"):
            if not (day and start and end):
                return {"fehler": "Bitte Tag (JJJJ-MM-TT), Beginn und Ende (HH:MM) angeben."}
            out = wb.add_work(ctx.core, ctx.user, day, start, end)
            hours = (out["end_ts"] - out["start_ts"]) / 3600
            return {"erledigt": f"Arbeitszeit am {day} von {start} bis {end} ({hours:.1f} Std.) notiert.", "id": out["id"]}
        if act in ("arbeitszeit_loeschen", "arbeitszeiten_loeschen"):
            what = f"die Arbeitszeit Nr. {id}" if id else "alle Arbeitszeiten"
            ask = _confirm(ctx, "wellbeing_work_delete", {"id": id}, f"Soll ich {what} löschen?", bestaetigung)
            if ask:
                return ask
            return {"erledigt": "Gelöscht.", "anzahl": wb.delete_work(ctx.core, ctx.user, int(id) if id else None)}
        if act in ("iphone_aus", "iphone_meldungen_aus", "standort_aus"):
            wb.disable_tracking(ctx.core, ctx.user)
            return {"erledigt": "Meldungen vom iPhone sind aus; der bisherige Zugangscode ist wertlos."}
        if act in ("iphone_ein", "iphone_meldungen_ein", "standort_ein"):
            return {"hinweis": "Die iPhone-Meldungen richtet der Nutzer unter [Befinden → iPhone](/#/whatsapp/befinden) "
                               "ein: Der Zugangscode ist ein Geheimnis, das Ægis nur dort einmal anzeigt."}
    except SocialError as exc:
        return {"fehler": str(exc)}
    data = wb.overview(ctx.core, ctx.user)
    out: dict[str, Any] = {"zustimmung": data["consent"], "iphone_meldungen": data["tracking"]["enabled"],
                           "mitteilungen": data["notify"], "hinweis": data["note"], "link": "/#/whatsapp/befinden"}
    if not data["consent"]:
        out["naechster_schritt"] = "Ohne Zustimmung wertet Ægis nichts aus (action=zustimmen)."
        return out
    current = data.get("current") or {}
    work = data.get("work") or {}
    out.update(aktuell={"zustand": current.get("label"), "text": current.get("text"), "woche": current.get("week")},
               nachrichten=data.get("messages"), stand=_when(data.get("as_of"), False),
               arbeitszeit={"tage": work.get("count"), "median_stunden": work.get("median_hours"),
                            "heute_stunden": work.get("today_hours")},
               heute_eingeschaetzt=(data.get("today") or {}).get("mood"),
               hinweise=[{"titel": h["title"], "text": h["text"]} for h in data.get("hints") or []])
    if (data.get("crisis") or {}).get("active"):
        out["hilfe"] = [{"name": h["name"], "kontakt": h["contact"], "text": h["text"]} for h in data["help"]]
        out["wichtig"] = ("Nenne die Hilfsangebote ruhig und ohne Diagnose. Ægis ersetzt keine Hilfe durch Menschen.")
    return out


# --- KI-Radar ------------------------------------------------------------------------------------
def _radar_ok(ctx: ToolContext) -> bool:
    return ctx.core.radar is not None and ctx.core.radar.allowed(ctx.user)


async def ai_radar_manage(ctx: ToolContext, action: str = "quellen", source: str | None = None, value: str | None = None,
                          item: int | None = None, bestaetigung: bool | None = None) -> dict:
    from ..radar.net import RadarError

    radar = ctx.core.radar
    act = _norm(action)
    try:
        if act == "mitteilungen":
            from ..radar.service import NOTIFY

            if not value:
                return {"aktuell": radar.prefs(ctx.user)["notify"], "moeglich": list(NOTIFY)}
            out = radar.set_prefs(ctx.user, notify=_norm(value))
            return {"erledigt": f"Radar-Mitteilungen: {out['notify']}."}
        if act in ("benachrichtigung", "zustellung", "abendbericht_einstellen", "uhrzeit", "vergleichsmodell"):
            from ..radar.digest import DELIVERY

            if act in ("benachrichtigung", "zustellung") and value:
                aliases = {"dauernd": "sofort", "pdf": "abend", "abend_pdf": "abend", "abendpdf": "abend"}
                radar.set_prefs(ctx.user, delivery=aliases.get(_norm(value), _norm(value)))
            elif act == "uhrzeit" and value is not None:
                radar.set_prefs(ctx.user, digest_time="" if _norm(value) == "standard" else value)
            elif act == "vergleichsmodell" and value is not None:
                radar.set_prefs(ctx.user, compare="" if _norm(value) == "standard" else value)
            prefs = radar.prefs(ctx.user)
            return {"benachrichtigung": prefs["delivery"], "bedeutung": DELIVERY[prefs["delivery"]],
                    "moeglich": {"aus": "keine", "sofort": "dauernd/sofort", "abend": "Abend-PDF", "beides": "beides"},
                    "abendbericht_uhrzeit": prefs["digest_time"], "vergleichsmodell": prefs["compare"]}
        if act in ("abendbericht", "bericht", "pdf"):
            result = await radar.evening.create(ctx.user, origin="manuell")
            info = {"id": result["file_id"], "name": result["name"], "mime": "application/pdf",
                    "size": len(result["pdf"]), "url": result["url"]}
            ctx.files.append(info)  # the PDF is already stored – attach it to the answer
            return {"erledigt": f"Bericht der letzten 24 Stunden erstellt: {result['items']} Meldungen, "
                                f"{result['models']} neue Modelle, {result['images']} Bilder.",
                    "stichpunkte": result["headline"], "datei": info}
        if act in ("merken", "nicht_merken"):
            radar.mark(ctx.user, int(item or 0), act == "merken")
            return {"erledigt": "Gemerkt." if act == "merken" else "Nicht mehr gemerkt."}
        if act in ("quellen", "anzeigen", ""):
            return {"quellen": [{"id": s["id"], "name": s["name"], "art": s["kind_label"], "aktiv": s["enabled"],
                                 "prioritaet": s["priority"], "zustand": s["status"], "fehler": s.get("error") or "",
                                 "zuletzt": _when(s.get("last_ok"))} for s in radar.sources()],
                    "verwalten_erlaubt": radar.can_manage(ctx.user)}
        if not radar.can_manage(ctx.user):
            return {"fehler": "Quellen verwalten Administratoren und Teamleitungen."}
        if act in ("jetzt_pruefen", "abrufen", "pruefen"):
            found = _pick(radar.sources(), source, "name") if source else None
            started = radar.start_poll(found["id"] if found else None)
            return {"gestartet": started, "hinweis": "Neue Einträge erscheinen gleich im Radar (ai_radar)."}
        found = _pick(radar.sources(), source, "name")
        if not found:
            return {"fehler": "Welche Quelle? Bitte Namen oder Nummer aus ai_radar_manage action=quellen angeben."}
        if act in ("pausieren", "fortsetzen", "aus", "ein"):
            on = act in ("fortsetzen", "ein")
            radar.update_source(found["id"], {"enabled": on})
            return {"erledigt": f"„{found['name']}“ ist {'aktiv' if on else 'pausiert'}."}
        if act in ("prioritaet", "wichtigkeit"):
            from ..radar.service import PRIORITIES

            if _norm(value) not in PRIORITIES:
                return {"fehler": f"Priorität: {', '.join(PRIORITIES)}."}
            out = radar.update_source(found["id"], {"priority": _norm(value)})
            return {"erledigt": f"„{out['name']}“: Priorität {out['priority']}."}
        if act in ("takt", "intervall"):
            seconds = int(float(value or 0) * 60)
            out = radar.update_source(found["id"], {"interval": seconds})
            every = "im Standardtakt" if not seconds else f"alle {round((out.get('interval') or seconds) / 60)} Minuten"
            return {"erledigt": f"„{out['name']}“ wird {every} geprüft."}
        if act in ("umbenennen", "name"):
            out = radar.update_source(found["id"], {"name": value or ""})
            return {"erledigt": f"Quelle heißt „{out['name']}“."}
        if act in ("loeschen", "entfernen"):
            ask = _confirm(ctx, "radar_source_delete", {"id": found["id"]},
                           f"Soll ich die Radar-Quelle „{found['name']}“ löschen?", bestaetigung)
            if ask:
                return ask
            radar.delete_source(found["id"])
            ctx.core.audit("radar_source_deleted", f"{found['name']} (Chat)", ctx.user)
            return {"erledigt": f"„{found['name']}“ gelöscht."}
    except RadarError as exc:
        return {"fehler": str(exc)}
    return {"fehler": "Unbekannte Aktion. Möglich: quellen, pausieren, fortsetzen, prioritaet, takt, umbenennen, "
                      "loeschen, jetzt_pruefen, mitteilungen, merken, nicht_merken (neue Quelle: ai_radar_follow)."}


# --- Werkzeugliste -------------------------------------------------------------------------------
async def sidebar(ctx: ToolContext, action: str = "anzeigen", bereich: str = "", position: int | None = None) -> dict:
    """Linke Spalte im Chat anpassen (aegis/navigation.py) – dieselbe Einstellung wie im Shop hinter dem Zahnrad."""
    from .. import navigation

    action = (action or "anzeigen").lower()
    link = f"{ctx.core.base_url()}/#/seitenleiste" if ctx.core.base_url() else "#/seitenleiste"
    data = navigation.layout(ctx.core, ctx.user)
    labels = {item["id"]: item["label"] for item in data["items"]}

    def summary(state: dict) -> dict:
        return {"in_der_spalte": [labels.get(i, i) for i in state["pinned"]],
                "im_shop": [item["label"] + (" (neu)" if item["new"] else "") for item in state["items"]
                            if not item["pinned"]],
                "anpassen": link}

    if action == "anzeigen":
        return summary(data)
    if action == "zuruecksetzen":
        return {"ok": True, "hinweis": "Standard-Spalte wiederhergestellt.", **summary(navigation.reset(ctx.core, ctx.user))}
    if action not in ("hinzufuegen", "entfernen", "verschieben"):
        return {"fehler": "Aktion unbekannt (anzeigen, hinzufuegen, entfernen, verschieben, zuruecksetzen)."}
    entry = navigation.find(ctx.core, ctx.user, bereich)
    if not entry:
        return {"fehler": f"Keinen Bereich „{bereich}“ gefunden.", "moeglich": list(labels.values())}
    try:
        state = navigation.move(ctx.core, ctx.user, entry.id, position, pin=action != "entfernen")
    except navigation.NavError as exc:
        return {"fehler": str(exc)}
    verb = {"hinzufuegen": "steht jetzt in", "entfernen": "ist raus aus", "verschieben": "steht jetzt an neuer Stelle in"}
    return {"ok": True, "hinweis": f"„{entry.label}“ {verb[action]} der linken Spalte.", **summary(state)}


def _act(*options: str, default: str | None = None) -> dict:
    out = {"type": "string", "enum": list(options)}
    if default:
        out["description"] = f"Standard: {default}"
    return out


CONTROL_TOOLS: list[Tool] = [
    # Persönlich
    Tool("my_day", "Mein Tag",
         "Was heute ansteht: offene Aufgaben, Erinnerungen, aktive Aufträge, ungelesene Mitteilungen.",
         _obj({}), my_day, "Persönlich"),
    Tool("notifications", "Mitteilungen",
         "Zeigt die Mitteilungen (Glocke) des Nutzers oder markiert alle als gelesen.",
         _obj({"action": _act("anzeigen", "gelesen", default="anzeigen")}), notifications, "Persönlich"),
    Tool("update_profile", "Profil ändern", "Ändert Namen oder Abteilung des Nutzers (nicht das Passwort).",
         _obj({"name": _STR, "department": _STR}), update_profile, "Persönlich"),
    Tool("telegram_connect", "Telegram verknüpfen",
         "Erzeugt einen Code, mit dem der Nutzer sein Telegram mit Ægis verknüpft – oder trennt die Verknüpfung "
         "(mit Rückfrage).",
         _obj({"action": _act("verknuepfen", "trennen"), "bestaetigung": _CONFIRM}), telegram_connect, "Persönlich"),
    Tool("manage_memories", "Gedächtnis verwalten",
         "Zeigt alles, was sich Ægis dauerhaft über den Nutzer gemerkt hat, oder leert das Gedächtnis (mit Rückfrage).",
         _obj({"action": _act("anzeigen", "alle_loeschen"), "bestaetigung": _CONFIRM}), manage_memories, "Persönlich"),
    Tool("push_devices", "Mitteilungsgeräte",
         "Geräte mit Mitteilungen anzeigen, eine Probe-Mitteilung schicken oder ein Gerät abmelden (mit Rückfrage).",
         _obj({"action": _act("anzeigen", "probe", "entfernen"), "device": {**_STR, "description": "Nummer oder Name"},
               "bestaetigung": _CONFIRM}), push_devices, "Persönlich"),
    Tool("manage_conversations", "Gespräche verwalten",
         "Frühere Gespräche auflisten, umbenennen oder löschen (mit Rückfrage). Inhalte durchsucht "
         "search_conversations.",
         _obj({"action": _act("anzeigen", "umbenennen", "loeschen"),
               "conversation": {**_STR, "description": "Titel oder ID; leer = dieses Gespräch"},
               "title": {**_STR, "description": "Neuer Titel"}, "bestaetigung": _CONFIRM}),
         manage_conversations, "Persönlich"),
    Tool("seitenleiste", "Seitenleiste anpassen",
         "Die linke Spalte (Navigation) des Nutzers anzeigen oder anpassen: Bereiche hinzufügen, entfernen, "
         "verschieben (position 1 = ganz oben) oder auf Standard zurücksetzen. Gilt auf allen Geräten.",
         _obj({"action": _act("anzeigen", "hinzufuegen", "entfernen", "verschieben", "zuruecksetzen",
                              default="anzeigen"),
               "bereich": {**_STR, "description": "Name des Bereichs, z. B. WhatsApp, KI-Radar, Tiefenrecherchen"},
               "position": {**_INT, "description": "1 = ganz oben"}}), sidebar, "Persönlich"),
    # Aufgaben & Aufträge
    Tool("delete_todo", "Aufgabe löschen", "Löscht eine Aufgabe (mit Rückfrage). IDs liefert list_todos.",
         _obj({"id": _INT, "bestaetigung": _CONFIRM}, ["id"]), delete_todo, "Aufgaben"),
    Tool("todo_comments", "Aufgaben-Kommentare", "Liest die Kommentare einer Aufgabe.",
         _obj({"id": _INT}, ["id"]), todo_comments, "Aufgaben"),
    Tool("manage_scheduled_task", "Auftrag steuern",
         "Pausiert einen geplanten Auftrag, setzt ihn fort oder führt ihn sofort aus. IDs liefert list_scheduled_tasks.",
         _obj({"id": _INT, "action": _act("pausieren", "fortsetzen", "jetzt_ausfuehren")}, ["id", "action"]),
         manage_scheduled_task, "Automatisierung"),
    # System
    Tool("system_status", "Systemstatus",
         "Version, KI-Anbieter, Telegram, Mitteilungen, Sprache, Abgleich – für Admins auch Verschlüsselung, "
         "Schlüssel-Zustand und Sanktionslisten.", _obj({}), system_status, "System"),
    Tool("speak_text", "Vorlesen (Audiodatei)",
         "Erzeugt aus einem Text eine MP3-Datei mit der eingestellten Stimme und hängt sie an.",
         _obj({"text": _STR}, ["text"]), speak_text, "System",
         available=lambda ctx: ctx.core.get_bool("voice_enabled")),
    # Verwaltung
    Tool("show_settings", "Einstellungen anzeigen",
         "Zeigt Einstellungen von Ægis (Bereiche: allgemein, ki, mistral, openai, anthropic, custom, wissen, web, "
         "sprache, telegram, mitteilungen, email, osint, whatsapp, radar). Geheime Werte erscheinen nur als "
         "„hinterlegt/fehlt“.",
         _obj({"group": _STR, "search": {**_STR, "description": "Suchbegriff in Name oder Beschreibung"}}),
         show_settings, "Verwaltung", available=_admin),
    Tool("change_settings", "Einstellungen ändern",
         "Ändert eine oder mehrere Einstellungen (Namen aus show_settings) – mit Rückfrage. Nimmt keine API-Schlüssel, "
         "Tokens oder Passwörter an.",
         _obj({"values": {"type": "object", "description": "{\"einstellung\": \"neuer Wert\"}; Schalter: true/false"},
               "bestaetigung": _CONFIRM}, ["values"]), change_settings, "Verwaltung", available=_admin),
    Tool("manage_system_prompt", "Systemprompt",
         "Zeigt und ändert alles, was das Modell als Anweisung bekommt – mit Rückfrage: die Grundanweisung (variante: "
         "voll = Cloud-Modelle, kompakt = lokale Modelle, kurz = Grüße; Platzhalter wie {firma}, {nutzer}, {datum}), "
         "die Bausteine für besondere Gespräche (Sprache, Programmieren, Akte, WhatsApp, KI-Team, vorab gefundenes "
         "Wissen) und die Beschreibungen der Werkzeuge. zuruecksetzen mit name setzt einen Baustein oder ein Werkzeug "
         "zurück, ohne name die Grundanweisung.",
         _obj({"action": _act("anzeigen", "vorschau", "aendern", "zuruecksetzen", "bausteine", "baustein_aendern",
                              "werkzeuge", "werkzeug_aendern", default="anzeigen"),
               "variante": _act("voll", "kompakt", "kurz", default="voll"),
               "name": {**_STR, "description": "Baustein (z. B. sprache, akte, team_abgabe) oder Werkzeugname"},
               "text": {**_STR, "description": "Bei aendern/baustein_aendern/werkzeug_aendern: der vollständige neue Text"},
               "bestaetigung": _CONFIRM}), manage_system_prompt, "Verwaltung", available=_admin),
    Tool("test_ai_model", "KI-Modell prüfen",
         "Prüft die Verbindung zu einem KI-Anbieter (provider: mistral, openai, anthropic, custom) oder ob ein Modell "
         "angenommen wird (model oder setting, z. B. osint_vision_model; kind=vision für Bildmodelle).",
         _obj({"provider": _STR, "model": _STR, "setting": _STR, "kind": _act("text", "vision")}),
         test_ai_model, "Verwaltung", available=_admin),
    Tool("api_keys", "Schlüssel & Zugänge",
         "Zeigt den Zustand aller API-Schlüssel (ohne Werte) und prüft einzelne oder alle beim Dienst.",
         _obj({"action": _act("anzeigen", "pruefen"), "key": {**_STR, "description": "Schlüssel oder Dienst; leer/alle"}}),
         api_keys, "Verwaltung", available=_admin),
    Tool("manage_skills", "Skills verwalten",
         "Skills auflisten, aktivieren, deaktivieren, bearbeiten oder löschen (mit Rückfrage).",
         _obj({"action": _act("anzeigen", "aktivieren", "deaktivieren", "bearbeiten", "loeschen"),
               "skill": {**_STR, "description": "Name, Kürzel oder Nummer"}, "name": _STR, "description": _STR,
               "instructions": _STR, "bestaetigung": _CONFIRM}), manage_skills, "Verwaltung", available=_admin),
    Tool("manage_tools", "Werkzeuge verwalten", "Zeigt alle Werkzeuge von Ægis und schaltet einzelne ein oder aus.",
         _obj({"action": _act("anzeigen", "einschalten", "ausschalten"), "tool": _STR}), manage_tools, "Verwaltung",
         available=_admin),
    Tool("audit_log", "Protokoll", "Liest das Sicherheitsprotokoll (wer hat wann was geändert).",
         _obj({"limit": _INT, "search": _STR}), audit_log, "Verwaltung", available=_admin),
    Tool("manage_users", "Benutzer verwalten",
         "Konten auflisten, anlegen, Name/E-Mail/Rolle/Abteilung ändern, deaktivieren, aktivieren oder Passwort "
         "zurücksetzen – alles außer Anzeigen mit Rückfrage. Startpasswörter landen in einer angehängten Datei, nie im "
         "Chat.",
         _obj({"action": _act("anzeigen", "anlegen", "aendern", "deaktivieren", "aktivieren", "passwort_zuruecksetzen"),
               "account": {**_STR, "description": "E-Mail, Name oder Nummer des Kontos"}, "name": _STR, "email": _STR,
               "role": {**_STR, "description": "admin, teamleitung, mitarbeiter …"}, "department": _STR,
               "bestaetigung": _CONFIRM}), manage_users, "Verwaltung", available=_admin),
    Tool("server_update", "Automatische Updates (Pi)",
         "Stand der automatischen Updates des Servers (Raspberry Pi): installierte und neueste Version, letzte "
         "Aktualisierung, Verlauf. Der Pi holt sich jeden neuen Stand von main selbst (ohne GitHub-Build) und verteilt "
         "ihn an Mac und PC. Kann sofort nach einem neuen Stand suchen lassen (installiert ihn dann) oder die automatischen "
         "Updates pausieren/fortsetzen. In einer mit dem Pi gekoppelten Mac-App gilt das für den Pi.",
         _obj({"action": _act("status", "jetzt_pruefen", "pausieren", "fortsetzen")}), server_update, "Verwaltung",
         available=_admin),
    Tool("device_update", "Update dieses Mac/PC",
         "Mac und PC holen den Stand, mit dem der Pi läuft, beim Pi ab – ohne Pi oder Server den neuesten Stand direkt "
         "von GitHub –, bauen sich daraus selbst (kein GitHub-Build) und "
         "starten neu, sobald nichts läuft. Zeigt den Stand (Stand hier, Stand auf dem Pi oder GitHub, baut gerade, gebaut und "
         "wartet, Fehler), kann sofort laden/bauen/einsetzen (jetzt) oder zwischen automatisch und von Hand umschalten. "
         "Auf dem Pi selbst gilt server_update.",
         _obj({"action": _act("status", "jetzt", "automatisch", "von_hand")}), device_update, "Verwaltung",
         available=_admin),
    Tool("sync_control", "Abgleich Mac ↔ Pi",
         "Stand des Abgleichs, jetzt abgleichen, alles nachholen (beide Seiten vollständig vergleichen und Fehlendes – "
         "z. B. WhatsApp-Chats, Wissensdatenbanken – in beide Richtungen nachliefern), Kopplung trennen oder ein "
         "gekoppeltes Gerät entfernen (mit Rückfrage).",
         _obj({"action": _act("status", "jetzt_abgleichen", "alles_nachholen", "trennen", "geraet_entfernen"),
               "device": _STR,
               "bestaetigung": _CONFIRM}), sync_control, "Verwaltung", available=_admin),
    # OSINT
    Tool("osint_cases", "OSINT: Recherchen verwalten",
         "Frühere Recherchen auflisten, eine öffnen (lesen), löschen (mit Rückfrage) oder aus einem Kandidaten einer "
         "Personenprüfung eine Personen-Akte anlegen.",
         _obj({"action": _act("anzeigen", "lesen", "loeschen", "kandidat_als_akte"), "case_id": _STR,
               "number": {**_INT, "description": "Kandidatennummer"}, "bestaetigung": _CONFIRM}),
         osint_cases, "OSINT", available=_osint_ok),
    Tool("osint_dossier_manage", "OSINT: Akte bearbeiten",
         "Akte umbenennen/beschreiben, einen Eintrag ändern oder löschen, die ganze Akte löschen (Löschen mit "
         "Rückfrage) oder die Akte als PDF ausgeben.",
         _obj({"action": _act("umbenennen", "eintrag_aendern", "eintrag_loeschen", "loeschen", "pdf"),
               "dossier": {**_STR, "description": "Titel oder Nummer; leer = Akte dieses Gesprächs"}, "title": _STR,
               "description": _STR, "item": {**_INT, "description": "Eintragsnummer"}, "content": _STR, "url": _STR,
               "bestaetigung": _CONFIRM}, ["action"]), osint_dossier_manage, "OSINT", available=_osint_ok),
    Tool("osint_clean_file", "OSINT: Datei bereinigen",
         "Erstellt von einer angehängten Datei (Foto, PDF, Word, Excel, PowerPoint) eine Kopie ohne Metadaten (Ort, "
         "Gerät, Autor, Kommentare) und hängt sie an.",
         _obj({"file": {**_STR, "description": "Dateiname; leer = zuletzt angehängt"}}), osint_clean_file, "OSINT",
         available=_osint_ok),
    Tool("osint_admin", "OSINT: Quellen & Listen",
         "Für Admins: OSINT-Quellen anzeigen und ein-/ausschalten, Sanktionslisten anzeigen oder neu laden, "
         "Anfrageprotokoll lesen.",
         _obj({"action": _act("quellen", "quelle_ein", "quelle_aus", "sanktionslisten", "sanktionslisten_laden",
                              "protokoll"), "source": _STR}),
         osint_admin, "OSINT", available=lambda ctx: _admin(ctx) and _osint_ok(ctx)),
    # WhatsApp
    Tool("whatsapp_manage_contact", "WhatsApp: Kontakt bearbeiten",
         "Kontakt ändern (Name, Beziehung, Notiz zur Beziehung, Telefon, Notizen, Wunsch-Rhythmus in Tagen), KI-"
         "Einschätzung neu erstellen, Kontaktprofil als PDF oder Kontakt mit allen Chats löschen (mit Rückfrage).",
         _obj({"contact": _STR, "action": _act("aendern", "einschaetzen", "pdf", "loeschen"), "name": _STR,
               "relation": {**_STR, "description": "familie, partner, freunde, kollegen, bekannte, sonstige …"},
               "relation_note": _STR, "phone": _STR, "notes": _STR, "target_days": _INT, "bestaetigung": _CONFIRM}),
         whatsapp_manage_contact, "WhatsApp", available=_social_ok),
    Tool("whatsapp_drafts", "WhatsApp: Entwürfe",
         "Antwort-Entwürfe anzeigen, einen freigeben (der Nutzer sendet selbst) oder verwerfen. Ægis sendet nie.",
         _obj({"action": _act("anzeigen", "freigeben", "verwerfen"), "draft": _INT,
               "text": {**_STR, "description": "Freizugebender Text; leer = erste Variante"}}),
         whatsapp_drafts, "WhatsApp", available=_social_ok),
    Tool("whatsapp_my_analysis", "WhatsApp: Mein Profil auswerten",
         "Erstellt das KI-Profil des eigenen Schreibverhaltens neu oder gibt das Verhaltensprofil als PDF aus.",
         _obj({"action": _act("analysieren", "pdf")}), whatsapp_my_analysis, "WhatsApp", available=_social_ok),
    Tool("whatsapp_chats", "WhatsApp: Chats verwalten",
         "Importierte Chats auflisten, einen Chat löschen oder alle WhatsApp-Daten löschen (mit Rückfrage).",
         _obj({"action": _act("anzeigen", "loeschen", "alles_loeschen"), "chat": _STR, "bestaetigung": _CONFIRM}),
         whatsapp_chats, "WhatsApp", available=_social_ok),
    Tool("whatsapp_auto", "WhatsApp: Automatischer Abgleich",
         "Quellen des automatischen Abgleichs (WhatsApp für Mac, WhatsApp für Windows, iPhone-Backup, Eingangsordner) anzeigen, einrichten, "
         "pausieren, Takt ändern oder entfernen (mit Rückfrage).",
         _obj({"action": _act("anzeigen", "einrichten", "ein", "aus", "takt", "loeschen"), "source": _STR,
               "kind": {**_STR, "description": "Art beim Einrichten (siehe anzeigen)"}, "path": _STR,
               "minutes": _INT, "bestaetigung": _CONFIRM}), whatsapp_auto, "WhatsApp", available=_social_ok),
    # Befinden
    Tool("wellbeing", "Befinden",
         "Selbstbeobachtung aus den eigenen Nachrichten: Überblick, Zustimmung geben oder zurückziehen (mit Rückfrage, "
         "Zurückziehen löscht alles), tägliche Selbsteinschätzung (1–5), Mitteilungen an/aus, Arbeitszeit nachtragen "
         "oder löschen, iPhone-Meldungen aus. Keine Diagnosen.",
         _obj({"action": _act("ueberblick", "zustimmen", "zustimmung_zurueckziehen", "einschaetzung", "mitteilungen_ein",
                              "mitteilungen_aus", "arbeitszeit_nachtragen", "arbeitszeit_loeschen", "iphone_aus"),
               "mood": {**_INT, "description": "1 sehr schlecht … 5 sehr gut"}, "note": _STR,
               "day": {**_STR, "description": "JJJJ-MM-TT"}, "start": {**_STR, "description": "HH:MM"},
               "end": {**_STR, "description": "HH:MM"}, "id": _INT, "bestaetigung": _CONFIRM}),
         wellbeing, "Befinden", available=_wellbeing_ok),
    # KI-Radar
    Tool("ai_radar_manage", "KI-Radar: verwalten",
         "Radar-Quellen anzeigen, pausieren, fortsetzen, Priorität/Takt/Name ändern, löschen (mit Rückfrage) oder jetzt "
         "prüfen; eigene Radar-Mitteilungen einstellen; Einträge merken. Benachrichtigungen wählen (benachrichtigung: "
         "aus, sofort = dauernd, abend = Abend-PDF, beides), Uhrzeit und Vergleichsmodell (Standard Claude Opus 5.5) "
         "des Abend-PDFs ändern, oder den Bericht der letzten 24 Stunden sofort als PDF erstellen (abendbericht).",
         _obj({"action": _act("quellen", "pausieren", "fortsetzen", "prioritaet", "takt", "umbenennen", "loeschen",
                              "jetzt_pruefen", "mitteilungen", "merken", "nicht_merken", "benachrichtigung", "uhrzeit",
                              "vergleichsmodell", "abendbericht"),
               "source": {**_STR, "description": "Name oder Nummer der Quelle"},
               "value": {**_STR, "description": "Neuer Wert (Priorität, Takt in Minuten, Name, Mitteilungsstufe, "
                                                  "Benachrichtigung aus|sofort|abend|beides, Uhrzeit HH:MM, "
                                                  "Vergleichsmodell; „standard“ setzt zurück)"},
               "item": {**_INT, "description": "Eintragsnummer zum Merken"}, "bestaetigung": _CONFIRM}),
         ai_radar_manage, "KI-Radar", available=_radar_ok),
]
