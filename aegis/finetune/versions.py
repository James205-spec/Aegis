"""Versions of a dataset (roadmap T11): every change can be seen, compared and taken back, and a training can use a fixed one.

Every operation that touches many examples (import, clean-up, teacher model …) runs inside ``change()``: what was edited by
hand since the last version is saved first, then the result of the operation. Single edits are collected and saved together:
before the next operation, when the versions are opened, when a training starts, or by itself after two quiet minutes.

Storage: a version is one row. ``manifest`` lists the content hash and state of every example, ``pack`` holds the contents
that its predecessor did not have – both compressed. 9,000 examples with one edited answer cost a few hundred kilobytes, not
another full copy. The table is synced like every other one. Example ids differ between devices, so versions never contain
them; examples are recognised by content and creation time.

A deleted example stays in older versions until those are deleted too (``delete``, ``forget``).
"""
from __future__ import annotations

import hashlib
import json
import logging
import zlib
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from ..db import now

log = logging.getLogger("aegis.finetune.versions")

KEEP = 60          # versions per dataset; older ones without a name that no training used go first
QUIET = 120.0      # seconds without an edit until single edits become a version
SINGLE = 3         # up to that many examples at once count as a single edit
SHOWN = 100        # examples per list when comparing
FIELDS = ("prompt", "response", "source", "origin", "extra")
REASONS = {"anfang": "Ausgangsstand", "einzeln": "Einzelne Änderungen", "import": "Import", "bereinigt": "Bereinigt",
           "aufbereitet": "Fürs Training aufbereitet", "erweitert": "Erweitert", "erzeugt": "Beispiele erzeugt",
           "lehrer": "Lehrer-Modell", "web": "Aus dem Web", "huggingface": "Hugging Face", "vorlage": "Vorlage",
           "quellen": "Aus Chats und WhatsApp", "auswahl": "Auswahl geändert", "autopilot": "Autopilot",
           "zurueck": "Zurückgesetzt", "gemerkt": "Gemerkt"}
_OPEN: ContextVar[frozenset] = ContextVar("aegis_dataset_change", default=frozenset())


class VersionError(Exception):
    """Message for the user."""


def _pack(value: Any) -> bytes:
    return zlib.compress(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(), 6)


def _unpack(blob: Any) -> Any:
    return json.loads(zlib.decompress(bytes(blob)).decode()) if blob else None


def content_hash(row: Any) -> str:
    return hashlib.blake2b(json.dumps([row[f] or "" for f in FIELDS], ensure_ascii=False).encode(), digest_size=12).hexdigest()


def pair_up(old: list[dict], new: list[dict]) -> tuple[list[tuple[dict, dict]], list[tuple[dict, dict]], list[dict], list[dict]]:
    """(same content, edited, only old, only new). Entries have ``hash`` and ``at``: an edited example keeps its creation
    time, that is how it is recognised."""
    def take(old: list[dict], new: list[dict], key: Any) -> tuple[list[tuple[dict, dict]], list[dict], list[dict]]:
        waiting: dict[Any, list[dict]] = defaultdict(list)
        for entry in reversed(old):
            waiting[key(entry)].append(entry)
        pairs, left = [], []
        for entry in new:
            found = waiting.get(key(entry))
            if found:
                pairs.append((found.pop(), entry))
            else:
                left.append(entry)
        used = {id(a) for a, _ in pairs}
        return pairs, [e for e in old if id(e) not in used], left

    exact, old, new = take(old, new, lambda e: (e["hash"], e["at"]))
    same, old, new = take(old, new, lambda e: e["hash"])
    edited, old, new = take(old, new, lambda e: e["at"])
    return exact + same, edited, old, new


class Versions:
    def __init__(self, ft: Any):
        self.ft = ft
        self._checked: dict[str, float] = {}
        self._loaded: dict[str, list[dict]] = {}

    @property
    def db(self):
        return self.ft.db

    # --- Saving -------------------------------------------------------------------------------------------------------
    def _current(self, dataset_id: str) -> list[dict]:
        """The dataset as it is now: entries with content, hash, state and creation time (and the id on this device)."""
        return [{**{f: r[f] or "" for f in FIELDS}, "id": r["id"], "hash": content_hash(r), "approved": int(r["approved"]),
                 "split": r["split"] or "", "at": r["created_at"]}
                for r in self.db.q("SELECT * FROM ft_examples WHERE dataset_id = ? ORDER BY id", (dataset_id,))]

    @staticmethod
    def _state(entries: list[dict], system_prompt: str) -> str:
        rows = sorted((e["hash"], e["approved"], e["split"]) for e in entries)
        return hashlib.blake2b(json.dumps([system_prompt, rows]).encode(), digest_size=12).hexdigest()

    @staticmethod
    def _entries(row: Any) -> list[dict]:
        return [{"hash": h, "approved": a, "split": s, "at": at} for h, a, s, at in _unpack(row["manifest"]) or []]

    def _last(self, dataset_id: str) -> Any:
        return self.db.one("SELECT * FROM ft_versions WHERE dataset_id = ? ORDER BY number DESC, created_at DESC LIMIT 1",
                           (dataset_id,))

    def capture(self, dataset_id: str, reason: str = "einzeln", detail: str = "", user: dict | None = None,
                name: str = "") -> dict | None:
        """Save the present state as a version, unless the newest one is already the same. Returns the newest version."""
        current = self.db.one("SELECT id, system_prompt, updated_at FROM ft_datasets WHERE id = ?", (dataset_id,))
        if not current:
            return None
        entries, last = self._current(dataset_id), self._last(dataset_id)
        if not entries and not last:
            return None
        state = self._state(entries, current["system_prompt"])
        if last and last["state"] == state:
            if name:
                self.db.x("UPDATE ft_versions SET name = ? WHERE id = ?", (name[:80], last["id"]))
            return self._out(self._last(dataset_id))
        before = self._entries(last) if last else []
        same, edited, gone, fresh = pair_up(before, entries)
        switched = sum((a["approved"], a["split"]) != (b["approved"], b["split"]) for a, b in same)
        have = {e["hash"] for e in before}
        pack = {e["hash"]: [e[f] for f in FIELDS] for e in entries if e["hash"] not in have}
        # The id follows from the content: two devices that save the same step produce the same row, not two
        version_id = hashlib.blake2b(f"{dataset_id}|{last['id'] if last else ''}|{state}".encode(), digest_size=8).hexdigest()
        if not last and reason == "einzeln":
            reason = "anfang"
        self.db.x("INSERT OR IGNORE INTO ft_versions(id, dataset_id, number, reason, detail, name, system_prompt, state, "
                  "examples, approved, tests, added, removed, changed, manifest, pack, created_by, created_at) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (version_id, dataset_id, (last["number"] if last else 0) + 1, reason, detail[:200], name[:80],
                   current["system_prompt"], state, len(entries), sum(e["approved"] for e in entries),
                   sum(e["split"] == "test" for e in entries), len(fresh), len(gone), len(edited) + switched,
                   _pack([[e["hash"], e["approved"], e["split"], e["at"]] for e in entries]), _pack(pack),
                   user["id"] if user else None, now()))
        self._prune(dataset_id)
        return self._out(self._last(dataset_id))

    def _safely(self, dataset_id: str, reason: str, detail: str = "", user: dict | None = None) -> None:
        try:
            self.capture(dataset_id, reason, detail, user)
        except Exception:  # noqa: BLE001 – the history must never get in the way of the work itself
            log.exception("Version of dataset %s", dataset_id)

    @contextmanager
    def change(self, dataset_id: str, reason: str, detail: str = "", user: dict | None = None) -> Iterator[None]:
        """Around an operation on many examples. Operations inside it (a clean-up blocks, deletes …) belong to it."""
        if dataset_id in _OPEN.get():
            yield
            return
        self._safely(dataset_id, "einzeln", user=user)
        token = _OPEN.set(_OPEN.get() | {dataset_id})
        try:
            yield
        finally:
            _OPEN.reset(token)
            self._safely(dataset_id, reason, detail, user)

    def before_edit(self, dataset_id: str) -> None:
        """Before a single edit: without any version yet, the state before it is saved. The edit itself is collected."""
        if dataset_id not in _OPEN.get() and not self.db.val("SELECT 1 FROM ft_versions WHERE dataset_id = ? LIMIT 1", (dataset_id,)):
            self._safely(dataset_id, "einzeln")
        self.db.x("UPDATE ft_datasets SET updated_at = ? WHERE id = ?", (now(), dataset_id))

    def flush(self) -> int:
        """Collected single edits become a version once it has been quiet for a while (called every few seconds)."""
        saved = 0
        for row in self.db.q("SELECT d.id, d.updated_at FROM ft_datasets d WHERE d.updated_at < ? AND d.updated_at > ("
                             "SELECT max(v.created_at) FROM ft_versions v WHERE v.dataset_id = d.id)", (now() - QUIET,)):
            task = self.ft._gen_tasks.get(row["id"])
            if self._checked.get(row["id"]) == row["updated_at"] or (task and not task.done()):
                continue
            self._checked[row["id"]] = row["updated_at"]
            self._safely(row["id"], "einzeln")
            saved += 1
        return saved

    # --- Reading ------------------------------------------------------------------------------------------------------
    def _row(self, dataset_id: str, version: str) -> Any:
        """A version by id or number („4“, „v4“)."""
        wanted = str(version or "").strip()
        row = self.db.one("SELECT * FROM ft_versions WHERE dataset_id = ? AND id = ?", (dataset_id, wanted))
        number = wanted.lower().removeprefix("version").strip().removeprefix("v")
        if not row and number.isdigit():
            row = self.db.one("SELECT * FROM ft_versions WHERE dataset_id = ? AND number = ? ORDER BY created_at DESC LIMIT 1",
                              (dataset_id, int(number)))
        if not row:
            raise VersionError("Diese Version gibt es nicht mehr.")
        return row

    @staticmethod
    def _out(row: Any) -> dict:
        out = {k: row[k] for k in ("id", "dataset_id", "number", "reason", "detail", "name", "examples", "approved", "tests",
                                   "added", "removed", "changed", "created_at")}
        out["reason_label"] = REASONS.get(row["reason"], row["reason"])
        out["bytes"] = len(row["manifest"] or b"") + len(row["pack"] or b"")
        return out

    def _uses(self, dataset_id: str) -> dict[str, list[dict]]:
        """Trainings per version: the ones fixed to it and the ones that ran with this state."""
        out: dict[str, list[dict]] = defaultdict(list)
        for job in self.db.q("SELECT id, name, status, params, result FROM ft_jobs WHERE dataset_id = ? ORDER BY created_at DESC",
                             (dataset_id,)):
            params, result = (json.loads(job[k] or "{}") or {} for k in ("params", "result"))
            used = params.get("version_id") or (result.get("data_version") or {}).get("id")
            if used:
                out[used].append({"id": job["id"], "name": job["name"], "status": job["status"]})
        return out

    def list(self, dataset_id: str, save: bool = True) -> dict:
        current = self.ft.dataset(dataset_id)
        if save and not current["generating"]:
            self._safely(current["id"], "einzeln")
        uses = self._uses(current["id"])
        rows = self.db.q("SELECT * FROM ft_versions WHERE dataset_id = ? ORDER BY number DESC, created_at DESC", (current["id"],))
        items = [{**self._out(r), "jobs": uses.get(r["id"], [])} for r in rows]
        return {"dataset": {k: current[k] for k in ("id", "name", "approved", "generating")}, "versions": items,
                "current": items[0]["id"] if items else ""}

    def _contents(self, dataset_id: str, hashes: set[str]) -> dict[str, dict]:
        """Contents by hash, collected from the packs of this dataset's versions."""
        found: dict[str, dict] = {}
        for row in self.db.q("SELECT id FROM ft_versions WHERE dataset_id = ? ORDER BY number DESC", (dataset_id,)):
            if len(found) == len(hashes):
                break
            pack = _unpack(self.db.val("SELECT pack FROM ft_versions WHERE id = ?", (row["id"],))) or {}
            found.update({h: dict(zip(FIELDS, pack[h])) for h in hashes & pack.keys() if h not in found})
        return found

    def _full(self, row: Any) -> list[dict]:
        entries = self._entries(row)
        contents = self._contents(row["dataset_id"], {e["hash"] for e in entries})
        missing = sum(e["hash"] not in contents for e in entries)
        if missing:  # the other device has not sent its part yet
            raise VersionError(f"Version {row['number']} ist auf diesem Gerät noch nicht vollständig ({missing} Beispiele "
                               "fehlen). Bitte nach dem nächsten Abgleich noch einmal versuchen.")
        return [{**contents[e["hash"]], **e} for e in entries]

    def data(self, dataset_id: str, version: str) -> tuple[dict, list[dict]]:
        """For a training on a fixed version: its description (with system prompt) and all its examples in order."""
        row = self._row(dataset_id, version)
        if row["id"] not in self._loaded:  # a version never changes; planning asks for it once per base model
            self._loaded = dict(list(self._loaded.items())[-1:]) | {row["id"]: self._full(row)}
        return {**self._out(row), "system_prompt": row["system_prompt"]}, [{**e, "id": None} for e in self._loaded[row["id"]]]

    def compare(self, dataset_id: str, version: str, base: str = "") -> dict:
        """What is different in ``version`` compared with ``base``: „“ = the version before it, „aktuell“ as either side =
        the dataset as it is now."""
        current = self.ft.dataset(dataset_id)

        def side(which: str) -> tuple[dict, list[dict]]:
            if which == "aktuell":
                return {"id": "aktuell", "number": None, "system_prompt": current["system_prompt"]}, self._current(current["id"])
            row = self._row(current["id"], which)
            return {**self._out(row), "system_prompt": row["system_prompt"]}, self._full(row)

        new_info, new = side(version)
        if base:
            old_info, old = side(base)
        else:
            row = self.db.one("SELECT id FROM ft_versions WHERE dataset_id = ? AND number < ? ORDER BY number DESC LIMIT 1",
                              (current["id"], new_info["number"] or 1 << 30))
            old_info, old = side(row["id"]) if row else ({"id": "", "number": 0, "system_prompt": new_info["system_prompt"]}, [])

        def short(e: dict) -> dict:
            return {"prompt": e["prompt"][:400], "response": e["response"][:600], "origin": e["origin"],
                    "approved": bool(e["approved"]), "split": e["split"], "steps": '"steps"' in e["extra"]}

        same, edited, gone, fresh = pair_up(old, new)
        switched = [(a, b) for a, b in same if (a["approved"], a["split"]) != (b["approved"], b["split"])]
        return {"version": new_info, "base": old_info, "unchanged": len(same) - len(switched),
                "added": {"count": len(fresh), "items": [short(e) for e in fresh[:SHOWN]]},
                "removed": {"count": len(gone), "items": [short(e) for e in gone[:SHOWN]]},
                "changed": {"count": len(edited), "items": [{"before": short(a), "after": short(b)} for a, b in edited[:SHOWN]]},
                "switched": {"count": len(switched), "items": [{"before": short(a), "after": short(b)} for a, b in switched[:SHOWN]]},
                "system_prompt": None if old_info["system_prompt"] == new_info["system_prompt"] else
                {"before": old_info["system_prompt"], "after": new_info["system_prompt"]}}

    # --- Going back, naming, deleting ---------------------------------------------------------------------------------
    def restore(self, user: dict, dataset_id: str, version: str) -> dict:
        """Bring the dataset back to a version. The present state is saved first, so this can be taken back as well."""
        self.ft.require(user)
        current = self.ft.dataset(dataset_id)
        if current["generating"]:
            raise VersionError("Für diesen Datensatz entstehen gerade Beispiele – bitte danach zurücksetzen.")
        row = self._row(current["id"], version)
        target = self._full(row)
        with self.change(current["id"], "zurueck", str(row["number"]), user), self.db.tx():
            same, edited, extra, missing = pair_up(self._current(current["id"]), target)
            self.db.many("UPDATE ft_examples SET approved = ?, split = ? WHERE id = ?",
                         [(b["approved"], b["split"], a["id"]) for a, b in same
                          if (a["approved"], a["split"]) != (b["approved"], b["split"])])
            self.db.many("UPDATE ft_examples SET prompt = ?, response = ?, source = ?, origin = ?, extra = ?, approved = ?, "
                         "split = ? WHERE id = ?",
                         [(*(b[f] for f in FIELDS), b["approved"], b["split"], a["id"]) for a, b in edited])
            self.db.many("DELETE FROM ft_examples WHERE id = ?", [(e["id"],) for e in extra])
            self.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, source, origin, extra, approved, split, "
                         "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         [(current["id"], *(e[f] for f in FIELDS), e["approved"], e["split"], e["at"]) for e in missing])
            self.db.x("UPDATE ft_datasets SET system_prompt = ?, updated_at = ? WHERE id = ?",
                      (row["system_prompt"], now(), current["id"]))
        self.ft.core.audit("finetune_version_restore", f"{current['name']}: Version {row['number']}", user)
        return {"restored": row["number"], "added": len(missing), "removed": len(extra), "changed": len(edited),
                "dataset": self.ft.dataset(current["id"])}

    def remember(self, user: dict, dataset_id: str, name: str, version: str = "") -> dict:
        """Give the present state (or a version) a name. Named versions are never removed automatically."""
        self.ft.require(user)
        current = self.ft.dataset(dataset_id)
        name = " ".join((name or "").split())[:80]
        if version:
            row = self._row(current["id"], version)
            self.db.x("UPDATE ft_versions SET name = ? WHERE id = ?", (name, row["id"]))
            return self._out(self._row(current["id"], row["id"]))
        if not name:
            raise VersionError("Bitte einen Namen eingeben.")
        saved = self.capture(current["id"], "gemerkt", user=user, name=name)
        if not saved:
            raise VersionError("Der Datensatz ist noch leer.")
        return saved

    def delete(self, user: dict, dataset_id: str, version: str) -> None:
        self.ft.require(user)
        current = self.ft.dataset(dataset_id)
        row = self._row(current["id"], version)
        for job in self._uses(current["id"]).get(row["id"], []):
            if job["status"] in ("wartet", "laeuft", "unterbrochen"):
                raise VersionError(f"Das Training „{job['name']}“ braucht Version {row['number']} noch.")
        if row["id"] == self._last(current["id"])["id"]:
            raise VersionError("Die neueste Version lässt sich nicht löschen – sie ist der heutige Stand.")
        self._remove(row)
        self.ft.core.audit("finetune_version_delete", f"{current['name']}: Version {row['number']}", user)

    def forget(self, user: dict, dataset_id: str) -> int:
        """Delete the whole history except the present state – for examples that must really be gone."""
        self.ft.require(user)
        current = self.ft.dataset(dataset_id)
        busy = [j for jobs in self._uses(current["id"]).values() for j in jobs if j["status"] in ("wartet", "laeuft", "unterbrochen")]
        if busy or current["generating"]:
            raise VersionError(f"Das Training „{busy[0]['name']}“ braucht eine der Versionen noch." if busy else
                               "Für diesen Datensatz entstehen gerade Beispiele – bitte danach versuchen.")
        number = (self._last(current["id"]) or {"number": 0})["number"]
        gone = self.db.val("SELECT count(*) FROM ft_versions WHERE dataset_id = ?", (current["id"],))
        with self.db.tx():
            self.db.x("DELETE FROM ft_versions WHERE dataset_id = ?", (current["id"],))
            if self.capture(current["id"], "anfang", user=user):  # numbering goes on, so „Version 7“ never means two things
                self.db.x("UPDATE ft_versions SET number = ? WHERE dataset_id = ?", (number + 1, current["id"]))
        self.ft.core.audit("finetune_versions_forget", f"{current['name']}: {gone} Versionen", user)
        return int(gone)

    def _remove(self, row: Any) -> None:
        """Delete a version; contents that only its pack holds but others still need move to a neighbour."""
        dataset_id, pack = row["dataset_id"], _unpack(row["pack"]) or {}
        with self.db.tx():
            others = self.db.q("SELECT id, number, manifest FROM ft_versions WHERE dataset_id = ? AND id != ? ORDER BY number",
                               (dataset_id, row["id"]))
            needed: dict[str, str] = {}
            for other in others:
                for entry in self._entries(other):
                    if entry["hash"] in pack:
                        needed.setdefault(entry["hash"], other["id"])
            moves: dict[str, dict] = defaultdict(dict)
            for content, home in needed.items():
                moves[home][content] = pack[content]
            for home, contents in moves.items():
                have = _unpack(self.db.val("SELECT pack FROM ft_versions WHERE id = ?", (home,))) or {}
                self.db.x("UPDATE ft_versions SET pack = ? WHERE id = ?", (_pack({**contents, **have}), home))
            self.db.x("DELETE FROM ft_versions WHERE id = ?", (row["id"],))

    def _prune(self, dataset_id: str) -> None:
        count = self.db.val("SELECT count(*) FROM ft_versions WHERE dataset_id = ?", (dataset_id,))
        if count <= KEEP:
            return
        used = self._uses(dataset_id)
        for row in self.db.q("SELECT * FROM ft_versions WHERE dataset_id = ? ORDER BY number", (dataset_id,))[:-10]:
            if not row["name"] and row["id"] not in used:
                self._remove(row)
                count -= 1
                if count <= KEEP:
                    return


def training_rows(entries: list[dict]) -> list[dict]:
    """Entries of a version as a training reads them from the table: approved ones only."""
    return [{k: e[k] for k in ("id", "prompt", "response", "extra", "split")} for e in entries if e["approved"]]


def summary(row: dict) -> str:
    """„+12 −3 ~4“ for chat and Telegram."""
    parts = [f"+{row['added']}" if row["added"] else "", f"−{row['removed']}" if row["removed"] else "",
             f"~{row['changed']}" if row["changed"] else ""]
    return " ".join(p for p in parts if p) or "–"
