"""Raw text from the knowledge bases for a training that reads before it learns (roadmap T15) – the side of Ægis.

The texts are taken when the training starts, with the rights of the person who started it, and lie in the job folder in clear
text only while the training runs (like the examples). They never leave the user's own computers.
"""
from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

from .dataset import clean_text
from .vorwissen import MAX_BLOCK

if TYPE_CHECKING:  # pragma: no cover
    from .service import FinetuneService

MAX_BASES = 20
MIN_CHARS = 4_000            # less than two pages teach nothing
MAX_CHARS = 12_000_000       # about 6,000 pages; more does not fit into a training of one night
PIECE = 2_500                # characters per piece; every 20th is held back for checking
HELD_BACK = 20
CHARS_PER_TOKEN = 3.6
MAX_SHARE = 0.6              # reading takes at most this share of all steps (short trainings: up to 600 steps)


def join_chunks(chunks: list[str]) -> str:
    """The chunks of the search overlap; put together again every sentence must stand there once."""
    out = ""
    for chunk in chunks:
        chunk = chunk.strip()
        tail = out[-400:]
        overlap = next((n for n in range(min(len(tail), len(chunk)), 19, -1) if tail.endswith(chunk[:n])), 0)
        rest = chunk[overlap:]
        out += rest if overlap or not out else "\n" + rest
    return out


def pieces(text: str) -> list[str]:
    """A document in pieces of about ``PIECE`` characters, cut between paragraphs or sentences."""
    out, current = [], ""
    for part in re.findall(r"[^\n]+?(?:[.!?]\s+|\n+|$)|\n+", text):  # sentences and lines with the space behind them
        if len(current) + len(part) > PIECE and len(current) > PIECE // 3:
            out.append(current.strip())
            current = ""
        current += part
    if current.strip():
        out.append(current.strip())
    return [p for p in out if re.search(r"\w{3}", p)]


class Reading:
    def __init__(self, ft: "FinetuneService"):
        self.ft = ft

    def bases(self, user: dict | None, wanted: list) -> list[dict]:
        """Knowledge bases by id or name – only those this person may read."""
        from .service import FinetuneError

        if not wanted:
            return []
        if user is None:
            raise FinetuneError("Wer das Training gestartet hat, gibt es nicht mehr. Damit fehlen die Rechte an den Wissensdatenbanken.")
        mine = self.ft.core.kb.list_for(user)
        out = []
        for key in list(dict.fromkeys(str(w) for w in wanted))[:MAX_BASES]:
            found = next((k for k in mine if key in (k["id"], k["name"]) or k["name"].lower() == key.strip().lower()), None)
            if not found:
                raise FinetuneError(f"Wissensdatenbank „{key}“ nicht gefunden.")
            out.append(found)
        return out

    def chars(self, kb_id: str) -> int:
        """About how much text there is, without reading it (the plan is asked for often)."""
        db = self.ft.core.kb.database(kb_id)
        return int(db.val("SELECT sum(length(c.text)) FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE d.status = 'indexiert'") or 0)

    def texts(self, user: dict | None, kb_ids: list[str]) -> tuple[list[str], list[str]]:
        """Pieces to read and pieces held back."""
        from .service import FinetuneError

        found: list[str] = []
        seen: set[int] = set()
        total = 0
        for kb in self.bases(user, kb_ids):
            for doc in self.ft.core.kb.documents(kb["id"]):
                if doc.get("status") != "indexiert" or total > MAX_CHARS:
                    continue
                text = clean_text(join_chunks([c["text"] for c in self.ft.core.kb.chunks(kb["id"], doc["id"])]))
                for piece in pieces(text):
                    if hash(piece) not in seen:  # the same document in two knowledge bases
                        seen.add(hash(piece))
                        found.append(piece)
                        total += len(piece)
        if total < MIN_CHARS:
            raise FinetuneError("In den gewählten Wissensdatenbanken steht zu wenig Text zum Lesen (mindestens zwei Seiten).")
        every = min(HELD_BACK, max(3, len(found) // 2))
        held = [p for i, p in enumerate(found) if i % every == every - 1]
        return [p for i, p in enumerate(found) if i % every != every - 1], held[:40]

    def plan(self, user: dict | None, overrides: dict, params: dict, per_step: int, avg: float) -> dict | None:
        """How many steps of reading come before the examples; adds them to ``params["iters"]``."""
        from .service import FinetuneError

        bases = self.bases(user, overrides.get("texts") or [])
        if not bases:
            return None
        chars = sum(self.chars(b["id"]) for b in bases) * 0.88  # chunks overlap
        if chars < MIN_CHARS:
            raise FinetuneError("In den gewählten Wissensdatenbanken steht zu wenig Text zum Lesen (mindestens zwei Seiten).")
        size = min(MAX_BLOCK, int(params["max_seq_length"]))
        count = max(1, math.ceil(min(chars, MAX_CHARS) * (1 - 1 / HELD_BACK) / CHARS_PER_TOKEN / size))
        passes = float(params.get("text_passes") or 2)
        want = max(5, math.ceil(count * passes / per_step))
        lessons = int(params["iters"])
        if params.get("minutes"):  # a wished duration covers both; a step of reading is a full block
            ratio = max(1.0, size / max(1.0, avg))
            steps = min(want, max(5, int(lessons * MAX_SHARE / ratio)))
            lessons = max(10, lessons - int(steps * ratio))
        else:
            steps = min(want, max(600, int(lessons * MAX_SHARE / (1 - MAX_SHARE))))
        read = steps * per_step / count
        params.update(iters=lessons + steps, texts={"databases": [b["id"] for b in bases], "names": [b["name"] for b in bases],
                                                    "steps": steps, "passes": round(read, 2), "chars": int(chars), "block": size})
        return params["texts"]

    @staticmethod
    def note(texts: dict) -> str:
        names = ", ".join(f"„{n}“" for n in texts["names"])
        pages = f"{max(1, round(texts['chars'] / 2_000)):,}".replace(",", ".")
        share = f"etwa {texts['passes']:.1f}-mal".replace(".", ",") if texts["passes"] >= 1 else f"zu etwa {texts['passes'] * 100:.0f} %"
        return (f"Zuerst liest das Modell {names} ({pages} Seiten, {share}), danach lernt es die Beispiele. So kennt es die Wörter "
                "und Abkürzungen Ihrer Firma. Für genaue Fakten bleibt die Wissenssuche zuständig. Wer das Modell benutzt, kann "
                "Inhalte dieser Datenbanken erfahren.")

    def add(self, job: dict, data: dict, extra: dict) -> None:
        """Everything the worker needs to read first: the texts as they are now, and for how many steps."""
        texts = job["params"].get("texts")
        if texts and not job["params"].get("finish_only"):
            data.update(self.rows(job, texts))
            extra["vorwissen"] = {"steps": texts["steps"]}

    def rows(self, job: dict, texts: dict) -> dict[str, list[dict]]:
        user = self.ft.db.one("SELECT * FROM users WHERE id = ? AND active = 1", (job["created_by"],)) if job.get("created_by") else None
        learn, held = self.texts(user, texts["databases"])
        return {"texts_train": [{"text": t} for t in learn], "texts_valid": [{"text": t} for t in held]}


def tokens(texts: dict, per_step: int) -> int:
    return texts["steps"] * per_step * texts["block"]


def progress(event: dict, old: dict | None) -> dict:
    """What the page shows: how surprised the model is by texts it has not read – before, after reading, and in the result."""
    out = dict(old or {})
    loss = event.get("loss")
    if isinstance(loss, (int, float)) and math.isfinite(loss) and event.get("at") in ("start", "gelesen", "ergebnis"):
        out[event["at"]] = round(float(loss), 4)
    out.update({k: int(event[k]) for k in ("steps", "blocks") if isinstance(event.get(k), int)})
    return out


def choices(loss: Any) -> int | None:
    """A loss as people can picture it: between how many equally likely next word parts the model hesitates."""
    return max(1, round(math.exp(min(20.0, float(loss))))) if isinstance(loss, (int, float)) else None

