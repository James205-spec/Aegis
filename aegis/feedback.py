"""Chat feedback → training data (nightly list T1, 0.92.0).

Under every answer there are two buttons: thumbs up and thumbs down (web, iPhone; in Telegram `/gut` and
`/schlecht <bessere Antwort>` for the last answer; in the chat the tool ``chat_feedback``).

- **Thumbs up**: the question and this answer become a training example (SFT).
- **Thumbs down with a better answer**: the better answer becomes the example, and the original answer is kept as the
  rejected one – preference training (DPO) uses the pair directly (``preference.build_pairs``, kind ``feedback``).
- **Thumbs down without a better answer** is only stored (it trains nothing on its own, but shows what went wrong).

The examples go into one dataset per model, „Aus meinem Feedback – <Modell>“, owned by the user, sensitive by default
(examples from it are only ever processed without AI or with a local model). Only users who may use fine-tuning get
examples; for everyone else the vote is stored and nothing else happens. Changing or taking back a vote updates or
removes the example. Table ``chat_feedback`` syncs between Mac, PC and Pi like the chats.
"""
from __future__ import annotations

import json
import secrets
from typing import TYPE_CHECKING, Any

from .db import now

if TYPE_CHECKING:
    from .core import Core

RATINGS = ("gut", "schlecht")
ORIGIN = "feedback"
DATASET_PREFIX = "Aus meinem Feedback"
MAX_BETTER = 8000


class FeedbackError(ValueError):
    pass


def _message(core: "Core", user: dict, message_id: int) -> dict:
    row = core.db.one("SELECT m.*, c.user_id FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                      "WHERE m.id = ?", (int(message_id),))
    if not row or row["user_id"] != user["id"]:
        raise FeedbackError("Diese Antwort gibt es nicht.")
    if row["role"] != "assistant" or not (row["content"] or "").strip():
        raise FeedbackError("Bewerten lassen sich nur Antworten von Ægis.")
    return row


def _question(core: "Core", message: dict) -> str:
    row = core.db.one("SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' AND id < ? "
                      "ORDER BY id DESC LIMIT 1", (message["conversation_id"], message["id"]))
    return (row["content"] if row else "").strip()


def _model(message: dict) -> str:
    try:
        meta = json.loads(message["meta"] or "{}")
    except ValueError:
        meta = {}
    return str(meta.get("model_label") or meta.get("model") or "").strip()[:80]


def dataset_name(model: str) -> str:
    return f"{DATASET_PREFIX} – {model}" if model else DATASET_PREFIX


def _service(core: "Core"):
    return getattr(core, "finetune", None)


def may_train(core: "Core", user: dict) -> bool:
    service = _service(core)
    return bool(service is not None and service.allowed(user))


def _dataset(core: "Core", user: dict, model: str) -> str:
    """The user's feedback dataset for this model – created on the first vote."""
    name = dataset_name(model)
    row = core.db.one("SELECT id FROM ft_datasets WHERE name = ? AND created_by = ? ORDER BY created_at LIMIT 1",
                      (name, user["id"]))
    if row:
        return row["id"]
    data = _service(core).create_dataset(
        user, name, kind="frei", sensitive=True, system_prompt="",
        description="Antworten, die im Chat mit Daumen hoch oder einer besseren Antwort bewertet wurden"
                    + (f" (Modell {model})." if model else "."))
    return data["id"]


def _remove_example(core: "Core", row: dict | None) -> None:
    if row and row.get("example_id"):
        if row.get("dataset_id") and _service(core) is not None:
            _service(core).versions.before_edit(row["dataset_id"])
        core.db.x("DELETE FROM ft_examples WHERE id = ? AND origin = ?", (row["example_id"], ORIGIN))


def rate(core: "Core", user: dict, message_id: int, rating: str, better: str = "", channel: str = "web") -> dict:
    """Store (or change, or with ``rating=""`` take back) the vote on one answer and keep the training example in
    step with it."""
    rating = (rating or "").strip().lower()
    rating = {"up": "gut", "down": "schlecht", "+": "gut", "-": "schlecht", "1": "gut", "0": "schlecht"}.get(rating, rating)
    if rating and rating not in RATINGS:
        raise FeedbackError("Bewertung ist „gut“ oder „schlecht“.")
    better = (better or "").strip()[:MAX_BETTER]
    if better and rating != "schlecht":
        raise FeedbackError("Eine bessere Antwort gibt es nur zu „schlecht“.")
    message = _message(core, user, message_id)
    old = core.db.one("SELECT * FROM chat_feedback WHERE user_id = ? AND message_id = ?", (user["id"], message["id"]))
    _remove_example(core, old)
    if not rating:
        if old:
            core.db.x("DELETE FROM chat_feedback WHERE id = ?", (old["id"],))
        return {"message_id": message["id"], "rating": "", "better": "", "example": False, "dataset_id": None}
    model = _model(message)
    question = _question(core, message)
    example_id, dataset_id = None, None
    trains = may_train(core, user) and bool(question) and (rating == "gut" or bool(better))
    if trains:
        dataset_id = _dataset(core, user, model)
        item = {"prompt": question, "response": better or message["content"], "source": f"Chat {message['conversation_id']}",
                "origin": ORIGIN}
        if better:
            item["extra"] = {"abgelehnt": message["content"][:MAX_BETTER]}
        _service(core).add_examples(user, dataset_id, [item], origin=ORIGIN)
        example_id = core.db.val("SELECT max(id) FROM ft_examples WHERE dataset_id = ? AND origin = ?",
                                 (dataset_id, ORIGIN))
    values = (rating, better, model, dataset_id, example_id, channel, now())
    if old:
        core.db.x("UPDATE chat_feedback SET rating = ?, better = ?, model = ?, dataset_id = ?, example_id = ?, "
                  "channel = ?, updated_at = ? WHERE id = ?", (*values, old["id"]))
    else:
        core.db.x("INSERT INTO chat_feedback(rating, better, model, dataset_id, example_id, channel, updated_at, id, "
                  "user_id, message_id, conversation_id, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (*values, secrets.token_hex(8), user["id"], message["id"], message["conversation_id"], now()))
    core.audit("chat_feedback", f"{rating} · Nachricht {message['id']}" + (" · bessere Antwort" if better else ""), user)
    return {"message_id": message["id"], "rating": rating, "better": better, "example": example_id is not None,
            "dataset_id": dataset_id, "dataset": dataset_name(model) if dataset_id else "",
            "hinweis": _hint(rating, better, example_id is not None, may_train(core, user))}


def _hint(rating: str, better: str, example: bool, allowed: bool) -> str:
    if example:
        return ("Als Trainingsbeispiel gespeichert." if rating == "gut" else
                "Bessere Antwort gespeichert – sie wird Trainingsbeispiel, die alte Antwort das Gegenbeispiel.")
    if not allowed:
        return "Danke – gespeichert. Trainingsdaten entstehen nur für Konten mit Feintuning-Recht."
    return "Danke – gespeichert. Mit einer besseren Antwort wird daraus auch ein Trainingsbeispiel."


def thumbs_down(core: "Core", dataset_id: str) -> list[dict]:
    """Thumbs down without a better answer that belong to a feedback dataset (same person, same model). They teach nothing as
    examples, but KTO learns from them (roadmap T8). Read fresh every time, never stored in the dataset."""
    out = []
    for row in core.db.q("SELECT f.message_id, f.user_id, m.content, m.conversation_id FROM chat_feedback f JOIN messages m ON m.id = "
                         "f.message_id WHERE f.rating = 'schlecht' AND f.better = '' AND EXISTS (SELECT 1 FROM chat_feedback o "
                         "WHERE o.dataset_id = ? AND o.user_id = f.user_id AND o.model = f.model) ORDER BY f.updated_at DESC "
                         "LIMIT 400", (dataset_id,)):
        question = _question(core, {"id": row["message_id"], "conversation_id": row["conversation_id"]})
        if question and row["content"].strip():
            out.append({"prompt": question, "response": row["content"][:MAX_BETTER]})
    return out


def for_conversation(core: "Core", user: dict, conversation_id: str) -> dict[int, dict]:
    rows = core.db.q("SELECT message_id, rating, better FROM chat_feedback WHERE user_id = ? AND conversation_id = ?",
                     (user["id"], conversation_id))
    return {r["message_id"]: {"rating": r["rating"], "better": bool(r["better"])} for r in rows}


def last_answer(core: "Core", user: dict, conversation_id: str | None = None, channel: str = "") -> dict | None:
    """The newest answer of Ægis to this user – in one conversation, or the newest one of a channel (Telegram)."""
    if conversation_id:
        return core.db.one("SELECT m.id FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE "
                           "c.id = ? AND c.user_id = ? AND m.role = 'assistant' ORDER BY m.id DESC LIMIT 1",
                           (conversation_id, user["id"]))
    where, args = "c.user_id = ? AND m.role = 'assistant'", [user["id"]]
    if channel:
        where += " AND c.channel = ?"
        args.append(channel)
    return core.db.one(f"SELECT m.id FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE {where} "
                       "ORDER BY m.id DESC LIMIT 1", args)


def overview(core: "Core", user: dict) -> dict[str, Any]:
    counts = {r["rating"]: r["n"] for r in core.db.q(
        "SELECT rating, count(*) AS n FROM chat_feedback WHERE user_id = ? GROUP BY rating", (user["id"],))}
    better = core.db.val("SELECT count(*) FROM chat_feedback WHERE user_id = ? AND better != ''", (user["id"],))
    sets = core.db.q("SELECT d.id, d.name, (SELECT count(*) FROM ft_examples e WHERE e.dataset_id = d.id AND "
                     "e.origin = ?) AS n FROM ft_datasets d WHERE d.created_by = ? AND d.name LIKE ? ORDER BY d.name",
                     (ORIGIN, user["id"], DATASET_PREFIX + "%"))
    return {"gut": counts.get("gut", 0), "schlecht": counts.get("schlecht", 0), "bessere": better,
            "datensaetze": [{"id": s["id"], "name": s["name"], "beispiele": s["n"]} for s in sets],
            "darf_trainieren": may_train(core, user)}


def as_text(data: dict) -> str:
    lines = [f"Feedback: {data['gut']}× gut, {data['schlecht']}× schlecht ({data['bessere']} mit besserer Antwort)."]
    for item in data["datensaetze"]:
        lines.append(f"- {item['name']}: {item['beispiele']} Beispiele")
    if not data["darf_trainieren"]:
        lines.append("Trainingsdaten entstehen nur für Konten mit Feintuning-Recht.")
    return "\n".join(lines)
