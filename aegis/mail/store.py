"""E-Mails in Ægis: speichern (ohne Doppeltes), einordnen, Rechnungen und Aufgaben pflegen, suchen, löschen.

Alles gehört genau einem Nutzer und ist für niemand anderen sichtbar – auch nicht für Administratoren. Die Datenbank
ist wie jede Datenbank in Ægis mit AES-256 verschlüsselt (SQLCipher) und gleicht sich zwischen Mac, PC und Pi ab.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import secrets

from ..core import Core
from ..db import now
from . import einordnen as rules
from .quellen import Found

log = logging.getLogger("aegis.mail")


class MailError(Exception):
    pass


def allowed(core: Core, user: dict | None) -> bool:
    return bool(user) and core.get_bool("mail_enabled")


# --- Speichern ----------------------------------------------------------------------------------------------------
def insert(core: Core, user: dict, source_id: str, host: str, found: list[Found]) -> list[str]:
    """Neue Mails speichern; bekannte (gleiche Message-ID bzw. gleicher Fingerabdruck) überspringen."""
    if not found:
        return []
    keys = [f.mail.key for f in found]
    known = set()
    for start in range(0, len(keys), 400):
        chunk = keys[start:start + 400]
        marks = ",".join("?" * len(chunk))
        known |= {r["msg_key"] for r in core.db.q(f"SELECT msg_key FROM mail_messages WHERE user_id = ? AND msg_key IN "
                                                  f"({marks})", (user["id"], *chunk))}
    added: list[str] = []
    with core.db.tx():
        for item in found:
            mail = item.mail
            if mail.key in known:
                continue
            known.add(mail.key)
            mail_id = secrets.token_urlsafe(10)
            snippet = " ".join(rules.strip_quotes(mail.body).split())[:240]
            core.db.x(
                "INSERT OR IGNORE INTO mail_messages(id, user_id, source_id, msg_key, message_id, folder, account, "
                "from_name, from_addr, to_addrs, cc_addrs, subject, ts, body, attachments, attachment_text, bulk, origin, "
                "host, category, summary, reply_to, refs, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (mail_id, user["id"], source_id, mail.key, mail.message_id, item.folder[:160], item.account[:160],
                 mail.from_name, mail.from_addr, json.dumps(mail.to, ensure_ascii=False),
                 json.dumps(mail.cc, ensure_ascii=False), mail.subject, mail.ts, mail.body,
                 json.dumps([a.out() for a in mail.attachments], ensure_ascii=False), mail.attachment_text(),
                 int(mail.bulk or mail.automatic), json.dumps(item.origin, ensure_ascii=False), host, "neu", snippet,
                 getattr(mail, "reply_to", "") or "", getattr(mail, "references", "") or "", now()))
            added.append(mail_id)
    return added


def mail_dict(row: dict) -> dict:
    """Zeile → dict für die Einordnung (Listen statt JSON)."""
    out = dict(row)
    for key in ("to_addrs", "cc_addrs", "attachments", "origin"):
        try:
            out[key] = json.loads(row.get(key) or ("{}" if key == "origin" else "[]"))
        except ValueError:
            out[key] = {} if key == "origin" else []
    out["to"] = out.get("to_addrs") or []
    out["automatic"] = bool(row.get("bulk"))
    return out


def save_result(core: Core, user: dict, mail_id: str, result: rules.Result, manual: bool = False) -> None:
    """Ergebnis der Einordnung speichern. Was der Nutzer schon bearbeitet hat (bezahlt, übernommen), bleibt."""
    auto_todos = core.get_bool("mail_auto_todos")
    with core.db.tx():
        core.db.x("DELETE FROM mail_invoices WHERE mail_id = ? AND status IN ('offen', 'lastschrift') AND note = ''",
                  (mail_id,))
        core.db.x("DELETE FROM mail_tasks WHERE mail_id = ? AND status = 'offen' AND todo_id IS NULL", (mail_id,))
        keep_invoice = core.db.val("SELECT count(*) FROM mail_invoices WHERE mail_id = ?", (mail_id,))
        if result.invoice and not keep_invoice:
            inv = result.invoice
            core.db.x("INSERT INTO mail_invoices(id, user_id, mail_id, issuer, number, amount, currency, invoice_date, "
                      "due_date, iban, kind, status, paid_at, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (secrets.token_urlsafe(9), user["id"], mail_id, inv.issuer, inv.number, inv.amount, inv.currency,
                       inv.invoice_date, inv.due_date, inv.iban, inv.kind, inv.status,
                       now() if inv.status == "bezahlt" else None, now(), now()))
        existing = {r["title"].lower() for r in core.db.q("SELECT title FROM mail_tasks WHERE mail_id = ?", (mail_id,))}
        for task in result.tasks:
            if task.title.lower() in existing:
                continue
            task_id = secrets.token_urlsafe(9)
            core.db.x("INSERT INTO mail_tasks(id, user_id, mail_id, title, detail, due_date, priority, status, created_at, "
                      "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (task_id, user["id"], mail_id, task.title, task.detail, task.due_date, task.priority, "offen",
                       now(), now()))
            if auto_todos:
                try:
                    to_board(core, user, task_id)
                except MailError:
                    log.info("Aufgabe aus Mail ließ sich nicht ins Board übernehmen")
        category = result.category
        if core.db.val("SELECT count(*) FROM mail_invoices WHERE mail_id = ?", (mail_id,)):
            category = "rechnung"
        elif core.db.val("SELECT count(*) FROM mail_tasks WHERE mail_id = ? AND status != 'verworfen'", (mail_id,)):
            category = "aufgabe"
        core.db.x("UPDATE mail_messages SET category = ?, summary = ?, processed_by = ?, processed_at = ?, "
                  "manual = ? WHERE id = ?", (category, result.summary[:300], result.by, now(), int(manual), mail_id))


async def classify(core: Core, user: dict, mail_ids: list[str], on_step=None) -> dict:
    """Mails einordnen – erst Regeln, dann (wenn eingeschaltet und sinnvoll) die KI."""
    target = rules.ai_target(core)
    counts = {"rechnung": 0, "aufgabe": 0, "info": 0, "ki": 0, "ki_fehler": 0}
    for index, mail_id in enumerate(mail_ids):
        row = core.db.one("SELECT * FROM mail_messages WHERE id = ? AND user_id = ?", (mail_id, user["id"]))
        if not row:
            continue
        mail = mail_dict(row)
        result = rules.by_rules(mail)
        if target and rules.wants_ai(mail, result):
            try:
                result = await rules.by_ai(core, target, mail, result, user.get("name") or "")
                counts["ki"] += 1
            except Exception as exc:  # noqa: BLE001 – Regeln bleiben, wenn die KI nicht antwortet
                log.info("KI-Einordnung fehlgeschlagen: %s", exc)
                counts["ki_fehler"] += 1
        save_result(core, user, mail_id, result)
        counts[result.category if result.category in counts else "info"] += 1
        if on_step:
            on_step(index + 1, len(mail_ids))
    return counts


def pending_ids(core: Core, user: dict, limit: int = 500) -> list[str]:
    return [r["id"] for r in core.db.q("SELECT id FROM mail_messages WHERE user_id = ? AND category = 'neu' "
                                       "ORDER BY ts DESC LIMIT ?", (user["id"], limit))]


# --- Ausgabe ------------------------------------------------------------------------------------------------------
def _overdue(due: str | None) -> bool:
    return bool(due) and due < dt.date.today().isoformat()


def invoice_out(row: dict) -> dict:
    out = {k: row[k] for k in ("id", "mail_id", "issuer", "number", "amount", "currency", "invoice_date", "due_date",
                               "iban", "kind", "status", "paid_at", "note", "created_at")}
    out["kind_label"] = rules.INVOICE_KINDS.get(row["kind"], row["kind"])
    out["status_label"] = rules.INVOICE_STATUS.get(row["status"], row["status"])
    out["amount_text"] = rules.euro(row["amount"], row["currency"])
    out["overdue"] = row["status"] == "offen" and _overdue(row["due_date"])
    for key in ("subject", "from_name", "from_addr", "ts", "attachments"):
        if key in row:
            out[key] = json.loads(row[key] or "[]") if key == "attachments" else row[key]
    return out


def task_out(row: dict) -> dict:
    out = {k: row[k] for k in ("id", "mail_id", "title", "detail", "due_date", "priority", "status", "todo_id",
                               "created_at")}
    out["status_label"] = rules.TASK_STATUS.get(row["status"], row["status"])
    out["overdue"] = row["status"] == "offen" and _overdue(row["due_date"])
    for key in ("subject", "from_name", "from_addr", "ts"):
        if key in row:
            out[key] = row[key]
    return out


def message_out(row: dict, full: bool = False) -> dict:
    keys = ("id", "source_id", "folder", "account", "from_name", "from_addr", "subject", "ts", "category", "summary",
            "processed_by", "manual", "seen", "host")
    out = {k: row[k] for k in keys}
    out["category_label"] = rules.CATEGORIES.get(row["category"], row["category"])
    out["attachments"] = json.loads(row["attachments"] or "[]")
    out["newsletter"] = bool(row["bulk"])
    if "drafts" in row:
        out["drafts"] = row["drafts"] or 0
    if full:
        out["to"] = json.loads(row["to_addrs"] or "[]")
        out["cc"] = json.loads(row["cc_addrs"] or "[]")
        out["body"] = row["body"]
        out["reply_to"] = row.get("reply_to") or ""
        out["has_original"] = bool(json.loads(row["origin"] or "{}").get("file"))
    return out


_INVOICE_SELECT = ("SELECT i.*, m.subject, m.from_name, m.from_addr, m.ts, m.attachments FROM mail_invoices i "
                   "JOIN mail_messages m ON m.id = i.mail_id")
_TASK_SELECT = ("SELECT t.*, m.subject, m.from_name, m.from_addr, m.ts FROM mail_tasks t "
                "JOIN mail_messages m ON m.id = t.mail_id")


def invoices(core: Core, user: dict, status: str = "offen", limit: int = 300) -> list[dict]:
    where = {"offen": "AND i.status = 'offen'", "erledigt": "AND i.status IN ('bezahlt', 'lastschrift')",
             "alle": "AND i.status != 'ignoriert'", "ignoriert": "AND i.status = 'ignoriert'"}.get(status, "")
    order = "coalesce(i.due_date, '9999'), m.ts DESC" if status == "offen" else "m.ts DESC"
    rows = core.db.q(f"{_INVOICE_SELECT} WHERE i.user_id = ? {where} ORDER BY {order} LIMIT ?", (user["id"], limit))
    return [invoice_out(r) for r in rows]


def tasks(core: Core, user: dict, status: str = "offen", limit: int = 300) -> list[dict]:
    where = {"offen": "AND t.status = 'offen'", "erledigt": "AND t.status = 'erledigt'",
             "alle": "AND t.status != 'verworfen'"}.get(status, "")
    order = "coalesce(t.due_date, '9999'), t.priority = 'hoch' DESC, m.ts DESC" if status == "offen" else "m.ts DESC"
    rows = core.db.q(f"{_TASK_SELECT} WHERE t.user_id = ? {where} ORDER BY {order} LIMIT ?", (user["id"], limit))
    return [task_out(r) for r in rows]


# Ansichten im Posteingang (linke Spalte) – jede ist ein Stück WHERE auf mail_messages (Alias m)
VIEWS = {
    "": ("Alle Mails", ""),
    "ungelesen": ("Ungelesen", "m.seen = 0"),
    "rechnung": ("Rechnungen", "m.category = 'rechnung'"),
    "aufgabe": ("Aufgaben", "m.category = 'aufgabe'"),
    "info": ("Information", "m.category = 'info' AND m.bulk = 0"),
    "newsletter": ("Newsletter", "m.bulk = 1"),
    "anhang": ("Mit Anhang", "m.attachments NOT IN ('', '[]')"),
    "entwurf": ("Mit Entwurf", "EXISTS (SELECT 1 FROM mail_drafts d WHERE d.mail_id = m.id AND d.status != 'verworfen')"),
    "neu": ("Noch nicht eingeordnet", "m.category = 'neu'"),
}
SORTS = {"neu": "m.ts DESC", "alt": "m.ts ASC", "absender": "lower(coalesce(nullif(m.from_name, ''), m.from_addr)), m.ts DESC"}


def _filters(user: dict, query: str = "", category: str = "", view: str = "", account: str = "",
             sender: str = "") -> tuple[list[str], list]:
    where, args = ["m.user_id = ?"], [user["id"]]
    if category in rules.CATEGORIES:  # alte Schreibweise ?kategorie=
        where.append("m.category = ?")
        args.append(category)
    if VIEWS.get(view, ("", ""))[1]:
        where.append(VIEWS[view][1])
    if account:
        where.append("(CASE WHEN m.account != '' THEN m.account ELSE m.source_id END) = ?")
        args.append(account)
    if sender:
        where.append("lower(m.from_addr) = ?")
        args.append(sender.strip().lower())
    for word in [w.lower() for w in (query or "").split() if len(w) >= 2][:6]:
        where.append("(lower(m.subject) LIKE ? OR lower(m.from_name) LIKE ? OR lower(m.from_addr) LIKE ? "
                     "OR lower(m.body) LIKE ? OR lower(m.attachment_text) LIKE ?)")
        args += [f"%{word}%"] * 5
    return where, args


def messages(core: Core, user: dict, query: str = "", category: str = "", limit: int = 100, offset: int = 0,
             view: str = "", account: str = "", sort: str = "neu", sender: str = "") -> dict:
    where, args = _filters(user, query, category, view, account, sender)
    sql = " AND ".join(where)
    total = core.db.val(f"SELECT count(*) FROM mail_messages m WHERE {sql}", args) or 0
    unseen = core.db.val(f"SELECT count(*) FROM mail_messages m WHERE {sql} AND m.seen = 0", args) or 0
    rows = core.db.q(f"SELECT m.*, (SELECT count(*) FROM mail_drafts d WHERE d.mail_id = m.id AND d.status != "
                     f"'verworfen') AS drafts FROM mail_messages m WHERE {sql} ORDER BY {SORTS.get(sort, SORTS['neu'])} "
                     f"LIMIT ? OFFSET ?", (*args, limit, offset))
    return {"total": total, "unseen": unseen, "items": [message_out(r) for r in rows]}


def facets(core: Core, user: dict) -> dict:
    """Zahlen für die linke Spalte des Posteingangs: je Ansicht (gesamt/ungelesen) und je Postfach."""
    views = []
    for key, (label, cond) in VIEWS.items():
        extra = f" AND {cond}" if cond else ""
        row = core.db.one(f"SELECT count(*) AS n, sum(CASE WHEN m.seen = 0 THEN 1 ELSE 0 END) AS u FROM mail_messages m "
                          f"WHERE m.user_id = ?{extra}", (user["id"],)) or {}
        views.append({"id": key, "label": label, "total": row.get("n") or 0, "unseen": row.get("u") or 0})
    labels = {r["id"]: r["label"] for r in core.db.q("SELECT id, label FROM mail_sources WHERE user_id = ?", (user["id"],))}
    accounts = []
    for r in core.db.q("SELECT CASE WHEN account != '' THEN account ELSE source_id END AS acc, source_id, count(*) AS n, "
                       "sum(CASE WHEN seen = 0 THEN 1 ELSE 0 END) AS u FROM mail_messages WHERE user_id = ? "
                       "GROUP BY acc ORDER BY n DESC LIMIT 20", (user["id"],)):
        accounts.append({"id": r["acc"], "label": r["acc"] if r["acc"] != r["source_id"] else
                         labels.get(r["source_id"], "Postfach"), "total": r["n"], "unseen": r["u"] or 0})
    drafts = core.db.val("SELECT count(*) FROM mail_drafts WHERE user_id = ? AND status = 'entwurf'", (user["id"],)) or 0
    return {"views": views, "accounts": accounts, "drafts_open": drafts}


def set_seen(core: Core, user: dict, mail_ids: list[str] | None, seen: bool) -> int:
    """Als gelesen/ungelesen markieren – nur in Ægis, das Postfach auf dem Rechner bleibt unverändert."""
    if mail_ids is None:
        count = core.db.val("SELECT count(*) FROM mail_messages WHERE user_id = ? AND seen != ?",
                            (user["id"], int(seen))) or 0
        core.db.x("UPDATE mail_messages SET seen = ? WHERE user_id = ? AND seen != ?", (int(seen), user["id"], int(seen)))
        return count
    count = 0
    for mail_id in mail_ids[:500]:
        if core.db.val("SELECT 1 FROM mail_messages WHERE id = ? AND user_id = ? AND seen != ?",
                       (mail_id, user["id"], int(seen))):
            core.db.x("UPDATE mail_messages SET seen = ? WHERE id = ?", (int(seen), mail_id))
            count += 1
    return count


def thread(core: Core, user: dict, row: dict, limit: int = 6) -> list[dict]:
    """Andere Mails aus demselben Verlauf (gleicher Betreff ohne Re:/AW:) oder vom selben Absender."""
    base = clean_subject(row.get("subject") or "")
    cond, args = ["lower(from_addr) = lower(?)"], [row.get("from_addr") or "-"]
    if len(base) >= 4:
        cond.append("lower(subject) LIKE ?")
        args.append(f"%{base.lower()}%")
    rows = core.db.q(f"SELECT * FROM mail_messages WHERE user_id = ? AND id != ? AND ({' OR '.join(cond)}) "
                     "ORDER BY ts DESC LIMIT ?", (user["id"], row["id"], *args, limit))
    return [message_out(r) for r in rows]


_PREFIX = re.compile(r"^\s*((re|aw|wg|fw|fwd|antw)\s*(\[\d+\])?\s*:\s*)+", re.I)


def clean_subject(subject: str) -> str:
    """Betreff ohne „Re:“, „AW:“, „Fwd:“ usw. davor."""
    return _PREFIX.sub("", subject or "").strip()


def message(core: Core, user: dict, mail_id: str, mark_seen: bool = True) -> dict:
    row = core.db.one("SELECT * FROM mail_messages WHERE id = ? AND user_id = ?", (mail_id, user["id"]))
    if not row:
        raise MailError("Mail nicht gefunden.")
    if not row["seen"] and mark_seen:
        core.db.x("UPDATE mail_messages SET seen = 1 WHERE id = ?", (mail_id,))
        row = {**row, "seen": 1}
    out = message_out(row, full=True)
    out["invoices"] = [invoice_out(r) for r in core.db.q(f"{_INVOICE_SELECT} WHERE i.mail_id = ?", (mail_id,))]
    out["tasks"] = [task_out(r) for r in core.db.q(f"{_TASK_SELECT} WHERE t.mail_id = ? ORDER BY t.created_at",
                                                   (mail_id,))]
    out["thread"] = thread(core, user, row)
    return out


def stats(core: Core, user: dict) -> dict:
    uid = user["id"]
    today = dt.date.today().isoformat()
    open_rows = core.db.q("SELECT amount, currency, due_date FROM mail_invoices WHERE user_id = ? AND status = 'offen'",
                          (uid,))
    sums: dict[str, float] = {}
    for r in open_rows:
        if r["amount"]:
            sums[r["currency"]] = sums.get(r["currency"], 0) + r["amount"]
    return {
        "mails": core.db.val("SELECT count(*) FROM mail_messages WHERE user_id = ?", (uid,)) or 0,
        "neu": core.db.val("SELECT count(*) FROM mail_messages WHERE user_id = ? AND category = 'neu'", (uid,)) or 0,
        "rechnungen_offen": len(open_rows),
        "rechnungen_ueberfaellig": sum(1 for r in open_rows if r["due_date"] and r["due_date"] < today),
        "summe_offen": round(sums.get("EUR", 0), 2), "summen": {k: round(v, 2) for k, v in sums.items()},
        "summe_offen_text": " + ".join(rules.euro(v, k) for k, v in sorted(sums.items())) or rules.euro(0),
        "aufgaben_offen": core.db.val("SELECT count(*) FROM mail_tasks WHERE user_id = ? AND status = 'offen'",
                                      (uid,)) or 0,
        "aufgaben_ueberfaellig": core.db.val("SELECT count(*) FROM mail_tasks WHERE user_id = ? AND status = 'offen' AND "
                                             "due_date IS NOT NULL AND due_date < ?", (uid, today)) or 0,
        "letzte": core.db.val("SELECT max(ts) FROM mail_messages WHERE user_id = ?", (uid,)),
        "ungelesen": core.db.val("SELECT count(*) FROM mail_messages WHERE user_id = ? AND seen = 0", (uid,)) or 0,
        "entwuerfe_offen": core.db.val("SELECT count(*) FROM mail_drafts WHERE user_id = ? AND status IN "
                                       "('entwurf', 'freigegeben')", (uid,)) or 0,
    }


# --- Bearbeiten ---------------------------------------------------------------------------------------------------
def _invoice_row(core: Core, user: dict, invoice_id: str) -> dict:
    row = core.db.one("SELECT * FROM mail_invoices WHERE id = ? AND user_id = ?", (invoice_id, user["id"]))
    if not row:
        raise MailError("Rechnung nicht gefunden.")
    return row


def update_invoice(core: Core, user: dict, invoice_id: str, **changes) -> dict:
    row = _invoice_row(core, user, invoice_id)
    fields: dict = {}
    if changes.get("status") is not None:
        if changes["status"] not in rules.INVOICE_STATUS:
            raise MailError("Status: offen, lastschrift, bezahlt oder ignoriert.")
        fields["status"] = changes["status"]
        fields["paid_at"] = now() if changes["status"] == "bezahlt" else None
    for key in ("issuer", "number", "iban", "note"):
        if changes.get(key) is not None:
            fields[key] = str(changes[key]).strip()[:200]
    if changes.get("amount") is not None:
        try:
            fields["amount"] = round(float(str(changes["amount"]).replace(",", ".")), 2) if changes["amount"] != "" else None
        except ValueError as exc:
            raise MailError("Den Betrag bitte als Zahl angeben, z. B. 49,90.") from exc
    for key in ("due_date", "invoice_date"):
        if key in changes and changes[key] is not None:
            value = str(changes[key]).strip()
            if value:
                try:
                    value = dt.date.fromisoformat(value[:10]).isoformat()
                except ValueError as exc:
                    raise MailError("Datum bitte als JJJJ-MM-TT.") from exc
            fields[key] = value or None
    if fields:
        fields["note"] = fields.get("note", row["note"]) or "bearbeitet"  # bearbeitet → beim Neu-Einordnen behalten
        sets = ", ".join(f"{k} = ?" for k in fields)
        core.db.x(f"UPDATE mail_invoices SET {sets}, updated_at = ? WHERE id = ?", (*fields.values(), now(), invoice_id))
    return invoice_out(core.db.one(f"{_INVOICE_SELECT} WHERE i.id = ?", (invoice_id,)))


def _task_row(core: Core, user: dict, task_id: str) -> dict:
    row = core.db.one("SELECT * FROM mail_tasks WHERE id = ? AND user_id = ?", (task_id, user["id"]))
    if not row:
        raise MailError("Aufgabe nicht gefunden.")
    return row


def update_task(core: Core, user: dict, task_id: str, **changes) -> dict:
    from .. import todos as todo_service

    row = _task_row(core, user, task_id)
    fields: dict = {}
    if changes.get("status") is not None:
        if changes["status"] not in rules.TASK_STATUS:
            raise MailError("Status: offen, erledigt oder verworfen.")
        fields["status"] = changes["status"]
    for key in ("title", "detail"):
        if changes.get(key) is not None and str(changes[key]).strip():
            fields[key] = str(changes[key]).strip()[:300]
    if changes.get("priority") in ("niedrig", "normal", "hoch"):
        fields["priority"] = changes["priority"]
    if "due_date" in changes and changes["due_date"] is not None:
        fields["due_date"] = str(changes["due_date"])[:10] or None
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        core.db.x(f"UPDATE mail_tasks SET {sets}, updated_at = ? WHERE id = ?", (*fields.values(), now(), task_id))
        if row["todo_id"] and fields.get("status") in ("erledigt", "offen"):
            try:  # im Aufgaben-Board mitziehen
                todo_service.update_todo(core, user, row["todo_id"], status=fields["status"])
            except todo_service.TodoError:
                pass
    return task_out(core.db.one(f"{_TASK_SELECT} WHERE t.id = ?", (task_id,)))


def to_board(core: Core, user: dict, task_id: str) -> dict:
    """Aufgabe aus einer Mail ins Aufgaben-Board übernehmen (einmal)."""
    from .. import todos as todo_service

    row = _task_row(core, user, task_id)
    if row["todo_id"] and core.db.val("SELECT 1 FROM todos WHERE id = ?", (row["todo_id"],)):
        return task_out(core.db.one(f"{_TASK_SELECT} WHERE t.id = ?", (task_id,)))
    mail = core.db.one("SELECT subject, from_name, from_addr, ts FROM mail_messages WHERE id = ?", (row["mail_id"],)) or {}
    when = dt.datetime.fromtimestamp(mail["ts"]).strftime("%d.%m.%Y") if mail.get("ts") else ""
    description = (f"{row['detail']}\n\nE-Mail vom {when}: [{mail.get('subject') or 'öffnen'}](#/mails/mail/"
                   f"{row['mail_id']})").strip()
    try:
        todo = todo_service.create_todo(core, user, row["title"], description, user["id"], row["due_date"],
                                        row["priority"] if row["priority"] in todo_service.PRIORITIES else "normal")
    except todo_service.TodoError as exc:
        raise MailError(str(exc)) from exc
    core.db.x("UPDATE mail_tasks SET todo_id = ?, updated_at = ? WHERE id = ?", (todo["id"], now(), task_id))
    return task_out(core.db.one(f"{_TASK_SELECT} WHERE t.id = ?", (task_id,)))


def recategorize(core: Core, user: dict, mail_id: str, category: str) -> dict:
    """Von Hand einordnen: als Rechnung (Angaben per Regeln), als Aufgabe (Betreff als Aufgabe) oder als Info."""
    row = core.db.one("SELECT * FROM mail_messages WHERE id = ? AND user_id = ?", (mail_id, user["id"]))
    if not row:
        raise MailError("Mail nicht gefunden.")
    mail = mail_dict(row)
    result = rules.Result(category=category, by="hand", summary=row["summary"])
    if category == "rechnung":
        text = f"{mail['body']}\n{mail.get('attachment_text', '')}"
        result.invoice = rules.extract_invoice(mail, text)
        core.db.x("DELETE FROM mail_invoices WHERE mail_id = ?", (mail_id,))
    elif category == "aufgabe":
        result.tasks = rules.extract_tasks({**mail, "bulk": 0, "automatic": False}) or \
            [rules.Task(title=(row["subject"] or "Mail beantworten")[:160],
                        detail=f"Aus der Mail von {row['from_name'] or row['from_addr']}.")]
        core.db.x("UPDATE mail_invoices SET status = 'ignoriert', note = 'von Hand' WHERE mail_id = ?", (mail_id,))
    elif category == "info":
        core.db.x("UPDATE mail_invoices SET status = 'ignoriert', note = 'von Hand' WHERE mail_id = ?", (mail_id,))
        core.db.x("UPDATE mail_tasks SET status = 'verworfen' WHERE mail_id = ? AND status = 'offen'", (mail_id,))
    else:
        raise MailError("Einordnung: rechnung, aufgabe oder info.")
    save_result(core, user, mail_id, result, manual=True)
    if category == "info":
        core.db.x("UPDATE mail_messages SET category = 'info' WHERE id = ?", (mail_id,))
    return message(core, user, mail_id)


def delete_message(core: Core, user: dict, mail_id: str) -> None:
    if not core.db.val("SELECT 1 FROM mail_messages WHERE id = ? AND user_id = ?", (mail_id, user["id"])):
        raise MailError("Mail nicht gefunden.")
    core.db.x("DELETE FROM mail_messages WHERE id = ?", (mail_id,))


def delete_all(core: Core, user: dict) -> int:
    """Alle E-Mail-Daten dieses Nutzers in Ægis löschen (die Postfächer auf dem Rechner bleiben unberührt)."""
    count = core.db.val("SELECT count(*) FROM mail_messages WHERE user_id = ?", (user["id"],)) or 0
    with core.db.tx():
        core.db.x("DELETE FROM mail_drafts WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM mail_messages WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM mail_sources WHERE user_id = ?", (user["id"],))
    core.audit("mail_deleted_all", f"{count} Mails", user)
    return count


# --- Texte für Telegram und Chat ------------------------------------------------------------------------------------
def overview_text(core: Core, user: dict, base_url: str = "") -> str:
    data = stats(core, user)
    lines = ["E-Mails – Überblick"]
    if not data["mails"]:
        return ("Noch keine E-Mails in Ægis. Richten Sie in der Ægis-App auf dem Mac oder PC unter E-Mails → Quellen "
                "Apple Mail, Thunderbird, Outlook oder einen Eingangsordner ein.")
    lines.append(f"Offene Rechnungen: {data['rechnungen_offen']} ({data['summe_offen_text']})"
                 + (f", davon {data['rechnungen_ueberfaellig']} überfällig" if data["rechnungen_ueberfaellig"] else ""))
    for inv in invoices(core, user, "offen", 6):
        due = f", fällig {rules.de_date(inv['due_date'])}" if inv["due_date"] else ""
        lines.append(f"• {inv['issuer']}: {inv['amount_text']}{due}" + (" – überfällig" if inv["overdue"] else ""))
    lines.append("")
    lines.append(f"Offene Aufgaben aus Mails: {data['aufgaben_offen']}")
    for task in tasks(core, user, "offen", 6):
        due = f" (bis {rules.de_date(task['due_date'])})" if task["due_date"] else ""
        lines.append(f"• {task['title'][:110]}{due} – von {task['from_name'] or task['from_addr']}")
    if base_url:
        lines += ["", f"{base_url}/#/mails"]
    return "\n".join(lines)
