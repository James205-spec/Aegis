"""E-Mail-Quellen einrichten und im Takt abrufen – nur auf dem Rechner, auf dem die Quelle liegt.

Wie beim WhatsApp-Abgleich gehört jede Quelle einem Nutzer und läuft nur auf ihrem Rechner (Hostname), auch wenn die
Einstellung über den Abgleich auf den Pi wandert. Die Mac-App ruft ab, solange sie offen ist; die Windows-App auch im
Hintergrund. Die gelesenen Mails, Rechnungen und Aufgaben gleichen sich mit dem Pi ab – so stehen sie auch auf dem
iPhone und in Telegram bereit.

Ein Durchlauf liest höchstens ``MAX_PER_RUN`` Mails; gibt es mehr (erster Abruf), geht es eine Minute später weiter.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
import threading
import time
from pathlib import Path

from ..core import Core
from ..db import now
from . import quellen, store
from .quellen import KINDS, QuellenError
from .store import MailError

log = logging.getLogger("aegis.mail.abruf")

MAX_PER_RUN = 250
_locks: dict[str, threading.Lock] = {}
_tasks: set[asyncio.Task] = set()


def host() -> str:
    return (socket.gethostname() or "").split(".")[0].lower()[:80]


def local_device(core: Core) -> bool:
    from .. import drops

    return drops.local_folder(core) is not None


def may_configure(core: Core, user: dict) -> bool:
    """Postfächer auf dem Rechner lesen: nur auf dem eigenen Gerät (Mac-/Windows-App) oder für Administratoren."""
    return local_device(core) or user.get("role") == "admin"


def default_inbox(core: Core) -> Path:
    from .. import drops

    return (drops.local_folder(core) or drops.default_folder()) / quellen.INBOX_NAME


def since_ts(core: Core) -> float:
    return now() - max(1, min(3650, core.get_int("mail_days", 60))) * 86400


# --- Ausgabe ----------------------------------------------------------------------------------------------------------
def source_out(core: Core, row: dict) -> dict:
    out = {k: row[k] for k in ("id", "kind", "path", "label", "host", "interval_min", "last_run", "created_at")}
    out["enabled"] = bool(row["enabled"])
    out["kind_label"] = KINDS.get(row["kind"], row["kind"])
    state = json.loads(row["state"] or "{}")
    out["state"] = {k: v for k, v in state.items() if k not in ("read",)}
    out["here"] = row["host"] == host()
    out["next_run"] = (row["last_run"] or 0) + row["interval_min"] * 60 if row["enabled"] else None
    out["mails"] = core.db.val("SELECT count(*) FROM mail_messages WHERE source_id = ?", (row["id"],)) or 0
    return out


def sources(core: Core, user: dict) -> list[dict]:
    rows = core.db.q("SELECT * FROM mail_sources WHERE user_id = ? ORDER BY created_at", (user["id"],))
    return [source_out(core, r) for r in rows]


def source_row(core: Core, user: dict, source_id: str) -> dict:
    row = core.db.one("SELECT * FROM mail_sources WHERE id = ? AND user_id = ?", (source_id, user["id"]))
    if not row:
        raise MailError("Quelle nicht gefunden.")
    return row


def overview(core: Core, user: dict) -> dict:
    found = quellen.discover() if may_configure(core, user) else []
    mine = sources(core, user)
    known = {(s["kind"], s["path"]) for s in mine if s["here"]}
    return {
        "enabled": core.get_bool("mail_enabled"), "host": host(), "local": local_device(core),
        "may_configure": may_configure(core, user), "sources": mine,
        "found": [f | {"configured": (f["kind"], f["path"]) in known} for f in found],
        "inbox": str(default_inbox(core)), "kinds": KINDS, "intervals": quellen.DEFAULT_INTERVAL,
        "ai": store.rules.ai_target(core) is not None, "days": core.get_int("mail_days", 60),
        "auto_todos": core.get_bool("mail_auto_todos"), "stats": store.stats(core, user),
        "running": any(s["state"].get("running") for s in mine),
    }


# --- Einrichten -------------------------------------------------------------------------------------------------------
def create_source(core: Core, user: dict, kind: str, path: str = "") -> dict:
    if not core.get_bool("mail_enabled"):
        raise MailError("Der E-Mail-Abruf ist ausgeschaltet (Einstellungen → E-Mail).")
    if kind not in KINDS:
        raise MailError("Unbekannte Quelle. Möglich: " + ", ".join(KINDS) + ".")
    if not may_configure(core, user):
        raise MailError("Postfächer richten Sie in der Ægis-App auf Ihrem Mac oder PC ein – dieser Server kann Ihre "
                        "Mails nicht sehen.")
    if kind == "ordner":
        folder = Path(os.path.expanduser(path.strip())) if path.strip() else default_inbox(core)
        if not path.strip():
            folder.mkdir(parents=True, exist_ok=True)
        if not folder.is_dir():
            raise MailError(f"Der Ordner „{folder}“ existiert nicht.")
        resolved, label = str(folder), f"Eingangsordner {folder.name}"
    else:
        try:
            resolved, label = quellen.resolve(kind, path)
        except QuellenError as exc:
            raise MailError(str(exc)) from exc
    duplicate = core.db.one("SELECT id FROM mail_sources WHERE user_id = ? AND kind = ? AND path = ? AND host = ?",
                            (user["id"], kind, resolved, host()))
    if duplicate:
        return source_out(core, source_row(core, user, duplicate["id"]))
    source_id = secrets.token_urlsafe(9)
    core.db.x("INSERT INTO mail_sources(id, user_id, kind, path, label, host, enabled, interval_min, options, state, "
              "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (source_id, user["id"], kind, resolved, label[:120], host(), 1, quellen.DEFAULT_INTERVAL[kind], "{}",
               "{}", now(), now()))
    core.audit("mail_source_created", KINDS[kind], user)
    return source_out(core, source_row(core, user, source_id))


def update_source(core: Core, user: dict, source_id: str, *, enabled_: bool | None = None,
                  interval_min: int | None = None) -> dict:
    source_row(core, user, source_id)
    fields: dict = {}
    if enabled_ is not None:
        fields["enabled"] = int(bool(enabled_))
    if interval_min is not None:
        fields["interval_min"] = max(1, min(24 * 60, int(interval_min)))
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        core.db.x(f"UPDATE mail_sources SET {sets}, updated_at = ? WHERE id = ?", (*fields.values(), now(), source_id))
    return source_out(core, source_row(core, user, source_id))


def delete_source(core: Core, user: dict, source_id: str, with_mails: bool = False) -> None:
    """Beendet den Abruf. Bereits gelesene Mails bleiben in Ægis – außer ``with_mails``."""
    row = source_row(core, user, source_id)
    with core.db.tx():
        if with_mails:
            core.db.x("DELETE FROM mail_messages WHERE source_id = ? AND user_id = ?", (source_id, user["id"]))
        core.db.x("DELETE FROM mail_sources WHERE id = ?", (row["id"],))
    core.audit("mail_source_deleted", KINDS.get(row["kind"], row["kind"]), user)


def _state(core: Core, source_id: str, **fields) -> dict:
    row = core.db.one("SELECT state FROM mail_sources WHERE id = ?", (source_id,))
    state = json.loads((row or {}).get("state") or "{}") | fields
    core.db.x("UPDATE mail_sources SET state = ? WHERE id = ?", (json.dumps(state, ensure_ascii=False), source_id))
    return state


# --- Ausführen ------------------------------------------------------------------------------------------------------
def _read(core: Core, row: dict) -> quellen.Batch:
    state = json.loads(row["state"] or "{}").get("read") or {}
    include_sent = core.get_bool("mail_include_sent")
    since = since_ts(core)
    if row["kind"] == "apple":
        return quellen.read_apple(row["path"], state, since, MAX_PER_RUN, include_sent)
    if row["kind"] == "thunderbird":
        return quellen.read_thunderbird(row["path"], state, since, MAX_PER_RUN, include_sent)
    if row["kind"] == "outlook":
        return quellen.read_outlook(state, since, MAX_PER_RUN, include_sent)
    return quellen.read_folder(row["path"], state, since, MAX_PER_RUN)


async def run_source(core: Core, user: dict, source_id: str) -> dict:
    """Ein Durchlauf: neue Mails lesen, speichern, einordnen. Vom Takt, von „Jetzt abrufen“, Chat oder Telegram."""
    row = source_row(core, user, source_id)
    if row["host"] != host():
        raise MailError(f"Diese Quelle liegt auf dem Rechner „{row['host']}“ und wird dort abgerufen, solange Ægis dort "
                        "läuft.")
    lock = _locks.setdefault(source_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise MailError("Der Abruf läuft gerade.")
    started = time.monotonic()
    try:
        core.db.x("UPDATE mail_sources SET last_run = ? WHERE id = ?", (now(), source_id))
        _state(core, source_id, running=True, phase="lesen", started_at=now(), done=0, total=0)
        try:
            batch = await asyncio.to_thread(_read, core, row)
        except QuellenError as exc:
            _state(core, source_id, running=False, phase="", ok=False, error=str(exc), error_at=now(), finished_at=now())
            raise MailError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.exception("E-Mail-Abruf")
            _state(core, source_id, running=False, phase="", ok=False, error=f"Unerwarteter Fehler: {exc}"[:240],
                   error_at=now(), finished_at=now())
            raise MailError("Der Abruf ist fehlgeschlagen.") from exc
        added = store.insert(core, user, source_id, row["host"], batch.mails)
        # Lesestand erst nach dem Speichern merken – bricht etwas ab, liest Ægis dieselben Mails noch einmal
        _state(core, source_id, read=batch.state, phase="einordnen", total=len(added), done=0)
        todo = added + [i for i in store.pending_ids(core, user, 100) if i not in added]

        def step(done: int, total: int) -> None:
            _state(core, source_id, done=done, total=total)

        counts = await store.classify(core, user, todo, on_step=step) if todo else {}
        previous = json.loads(core.db.val("SELECT state FROM mail_sources WHERE id = ?", (source_id,)) or "{}")
        state = _state(core, source_id, running=False, phase="", ok=True, error="", finished_at=now(),
                       added=len(added), scanned=batch.scanned, more=batch.more, skipped=batch.skipped[:8],
                       invoices=counts.get("rechnung", 0), tasks=counts.get("aufgabe", 0), ai=counts.get("ki", 0),
                       seconds=round(time.monotonic() - started, 1),
                       total_added=int(previous.get("total_added") or 0) + len(added))
        if added:
            core.audit("mail_synced", f"{KINDS.get(row['kind'])}: {len(added)} neue Mails, "
                                      f"{counts.get('rechnung', 0)} Rechnungen, {counts.get('aufgabe', 0)} mit Aufgaben",
                       user)
        return state
    finally:
        _state_safe(core, source_id)
        lock.release()


def _state_safe(core: Core, source_id: str) -> None:
    """Hängt „running“ nach einem Abbruch (z. B. App beendet) nicht fest."""
    try:
        row = core.db.one("SELECT state FROM mail_sources WHERE id = ?", (source_id,))
        if row and json.loads(row["state"] or "{}").get("running"):
            _state(core, source_id, running=False, phase="")
    except Exception:  # noqa: BLE001
        pass


def start_source(core: Core, user: dict, source_id: str) -> dict:
    """„Jetzt abrufen“ aus der Oberfläche: läuft im Hintergrund, die Seite zeigt den Fortschritt."""
    row = source_row(core, user, source_id)
    if row["host"] != host():
        raise MailError(f"Diese Quelle liegt auf dem Rechner „{row['host']}“.")
    lock = _locks.get(source_id)
    if lock and lock.locked():
        raise MailError("Der Abruf läuft gerade.")
    _state(core, source_id, running=True, phase="lesen", done=0, total=0)

    async def work() -> None:
        try:
            await run_source(core, user, source_id)
        except MailError as exc:
            log.info("E-Mail-Abruf: %s", exc)

    task = asyncio.get_running_loop().create_task(work())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return source_out(core, source_row(core, user, source_id))


async def run_user(core: Core, user: dict) -> list[dict]:
    """Alle Quellen eines Nutzers auf diesem Rechner sofort abrufen (Chat, Telegram)."""
    out = []
    for row in core.db.q("SELECT * FROM mail_sources WHERE user_id = ? AND enabled = 1", (user["id"],)):
        if row["host"] != host():
            out.append({"source": source_out(core, row), "remote": True})
            continue
        try:
            out.append({"source": source_out(core, row), "result": await run_source(core, user, row["id"])})
        except MailError as exc:
            out.append({"source": source_out(core, row), "error": str(exc)})
    return out


async def run_due(core: Core) -> int:
    if not core.get_bool("mail_enabled"):
        return 0
    count = 0
    for row in core.db.q("SELECT * FROM mail_sources WHERE enabled = 1 AND host = ?", (host(),)):
        state = json.loads(row["state"] or "{}")
        wait = 60 if state.get("more") else row["interval_min"] * 60  # erster Abruf: in Etappen weiter
        if (row["last_run"] or 0) + wait > now():
            continue
        user = core.db.one("SELECT * FROM users WHERE id = ? AND active = 1", (row["user_id"],))
        if not user:
            continue
        try:
            await run_source(core, user, row["id"])
            count += 1
        except MailError as exc:
            log.info("E-Mail-Abruf %s: %s", row["kind"], exc)
    return count


async def loop(core: Core) -> None:
    await asyncio.sleep(20)
    while True:
        try:
            await run_due(core)
        except Exception:  # noqa: BLE001
            log.exception("E-Mail-Abruf im Takt")
        await asyncio.sleep(60)


# --- Fortschritt (Telegram /status, Leitstand) und Kurztext -----------------------------------------------------------
def progress_items(core: Core, user: dict) -> list[dict]:
    out = []
    for row in core.db.q("SELECT * FROM mail_sources WHERE user_id = ?", (user["id"],)):
        state = json.loads(row["state"] or "{}")
        if not state.get("running"):
            continue
        total, done = int(state.get("total") or 0), int(state.get("done") or 0)
        if state.get("phase") == "einordnen" and total:
            stand, pct = f"ordnet ein: {done} von {total} Mails", 100 * done / total
        else:
            stand, pct = "liest neue Mails", None
        out.append({"titel": f"E-Mails aus {row['label']} ({row['host']})", "prozent": pct, "stand": stand,
                    "link": "#/mails/quellen"})
    return out


def status_text(core: Core, user: dict) -> str:
    rows = core.db.q("SELECT * FROM mail_sources WHERE user_id = ? ORDER BY created_at", (user["id"],))
    if not rows:
        return ("Noch kein E-Mail-Abruf eingerichtet. Öffnen Sie Ægis auf dem Mac oder PC → E-Mails → Quellen: Ægis liest "
                "dann Apple Mail, Thunderbird, Outlook oder einen Eingangsordner.")
    lines = ["E-Mail-Abruf:"]
    for row in rows:
        src = source_out(core, row)
        st = src["state"]
        when = time.strftime("zuletzt %d.%m. um %H:%M", time.localtime(src["last_run"])) if src["last_run"] \
            else "noch nie gelaufen"
        status = "aus" if not src["enabled"] else ("läuft gerade" if st.get("running") else
                                                   ("Fehler: " + st["error"]) if st.get("error") else
                                                   f"{st.get('added', 0)} neue Mails beim letzten Mal")
        lines.append(f"• {src['label']} auf „{src['host']}“ – alle {src['interval_min']} Min., {when}, {status}")
    return "\n".join(lines)

