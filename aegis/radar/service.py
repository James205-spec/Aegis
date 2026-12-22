"""KI-Radar: Quellen verwalten, im Takt prüfen, Neues speichern und melden."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import time
from collections import deque
from urllib.parse import urlparse

from .. import usage
from ..db import now
from . import adapters, classify
from .adapters import ADAPTERS, Entry, MissingKey
from .catalog import DEFAULTS, INTERVALS, KEYS, KINDS, MIN_INTERVAL
from .net import NotModified, RadarError, RadarHttp, RateLimited, check_url

log = logging.getLogger("aegis.radar")

NOTIFY = {"wichtig": "Nur Wichtiges (neue Modelle, Ankündigungen)", "alle": "Alles Neue", "aus": "Keine Mitteilungen"}
PRIORITIES = ("hoch", "normal", "niedrig")
OLD_AFTER = 14 * 86400  # Beiträge, die beim Auftauchen schon älter sind, werden nicht mehr gemeldet
MAX_BACKOFF = 6 * 3600
HEARTBEAT = 3600  # so oft wird „zuletzt erfolgreich“ höchstens gespeichert (schont den Abgleich Mac ↔ Pi)
BURST = 3  # mehr neue Einträge aus einer Quelle auf einmal → eine gemeinsame Mitteilung
CHECK_EVERY = 30  # seconds between two looks whether an evening report is due
PER_HOUR = 30  # Mitteilungen je Person und Stunde
PARALLEL = 6
POLL_TIMEOUT = 180  # one source that keeps the line open must not hold up all the others
DATED_KINDS = {"feed", "release", "page", "x", "instagram", "bluesky", "hn", "hf", "github_org"}


def _loads(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _month() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")


class RadarService:
    def __init__(self, core):
        self.core = core
        self._next: dict[int, float] = {}  # nächster Abruf je Quelle (nur im Speicher)
        self._checked: dict[int, float] = {}
        self._busy: set[int] = set()
        self._fails: dict[int, int] = {}
        self._sent: dict[int, deque] = {}
        self._last_purge = 0.0
        self._tasks: set[asyncio.Task] = set()
        self.last_tick = 0.0
        from .digest import Digest

        self.evening = Digest(self)  # evening report (PDF), see digest.py

    # --- Rechte ------------------------------------------------------------------------------
    def allowed(self, user: dict | None) -> bool:
        return bool(user) and self.core.get_bool("radar_enabled") and user["role"] in self.core.get("radar_roles").split(",")

    @staticmethod
    def can_manage(user: dict) -> bool:
        return user["role"] in ("admin", "manager")

    def polls_here(self) -> bool:
        """Mit dem Pi gekoppelte Mac-Apps prüfen nicht selbst – sonst käme jede Meldung doppelt."""
        return not self.core.sync.is_client()

    # --- Quellen -----------------------------------------------------------------------------
    def seed(self) -> None:
        """Mitgelieferte Quellen ergänzen (bestehende bleiben, wie sie sind)."""
        db = self.core.db
        known = {r["slug"] for r in db.q("SELECT slug FROM radar_sources")}
        rows = [(d.slug, d.kind, d.name, d.provider, d.target, json.dumps(d.config, ensure_ascii=False), d.priority,
                 d.interval, now()) for d in DEFAULTS if d.slug not in known]
        if rows:
            db.many("INSERT OR IGNORE INTO radar_sources(slug, kind, name, provider, target, config, priority, interval, "
                    "builtin, created_at) VALUES(?,?,?,?,?,?,?,?,1,?)", rows)

    def interval(self, source: dict) -> int:
        if source["interval"]:
            return max(MIN_INTERVAL, int(source["interval"]))
        kind = source["kind"]
        if kind == "models":
            return max(MIN_INTERVAL, self.core.get_int("radar_model_interval", 120))
        if kind == "x":
            return max(300, self.core.get_int("radar_x_interval", 15) * 60)
        base = INTERVALS.get(kind, 600)
        if kind == "github_org" and not self.core.get("radar_github_token"):
            base *= 2  # ohne Token: 60 Abfragen je Stunde für alle Labore zusammen
        return base

    def _key_missing(self, source: dict) -> str:
        """Name der Einstellung, die dieser Quelle fehlt (leer = alles da)."""
        name = KEYS.get(source["kind"]) or _loads(source["config"]).get("key", "")
        if name and not self.core.get(name):
            return name
        if source["kind"] == "instagram" and not self.core.get("radar_instagram_user_id").strip().isdigit():
            return "radar_instagram_user_id"
        return ""

    def x_usage(self) -> dict:
        month, used = _month(), 0
        for row in self.core.db.q("SELECT cursor FROM radar_sources WHERE kind = 'x'"):
            cursor = _loads(row["cursor"])
            if cursor.get("month") == month:
                used += int(cursor.get("reads") or 0)
        return {"used": used, "limit": max(0, self.core.get_int("radar_x_monthly_posts", 1000)), "month": month}

    def status_of(self, source: dict) -> str:
        if not source["enabled"]:
            return "pausiert"
        if self._key_missing(source):
            return "schluessel"
        if source["kind"] == "x":
            usage = self.x_usage()
            if usage["used"] >= usage["limit"]:
                return "budget"
        if source["last_error"]:
            return "fehler"
        return "ok" if source["last_ok"] or source["seeded"] else "neu"

    def source_out(self, source: dict) -> dict:
        status = self.status_of(source)
        return {"id": source["id"], "kind": source["kind"], "kind_label": KINDS.get(source["kind"], source["kind"]),
                "name": source["name"], "provider": source["provider"], "target": source["target"],
                "priority": source["priority"], "interval": self.interval(source), "custom_interval": bool(source["interval"]),
                "enabled": bool(source["enabled"]), "builtin": bool(source["builtin"]), "status": status,
                "error": source["last_error"] if status == "fehler" else "",
                "last_ok": max(source["last_ok"] or 0, self._checked.get(source["id"], 0)) or None,
                "last_item_at": source["last_item_at"], "busy": source["id"] in self._busy,
                "items": 0}

    def sources(self) -> list[dict]:
        counts = {r["source_id"]: r["n"] for r in self.core.db.q(
            "SELECT source_id, count(*) AS n FROM radar_items WHERE baseline = 0 GROUP BY source_id")}
        order = {kind: index for index, kind in enumerate(KINDS)}
        rows = self.core.db.q("SELECT * FROM radar_sources")
        rows.sort(key=lambda r: (order.get(r["kind"], 99), not r["builtin"], r["id"]))
        out = []
        for row in rows:
            item = self.source_out(row)
            item["items"] = counts.get(row["id"], 0)
            out.append(item)
        return out

    def source(self, source_id: int) -> dict:
        row = self.core.db.one("SELECT * FROM radar_sources WHERE id = ?", (source_id,))
        if not row:
            raise RadarError("Quelle nicht gefunden.")
        return row

    def update_source(self, source_id: int, changes: dict) -> dict:
        row = self.source(source_id)
        sets, params = [], []
        if "enabled" in changes:
            sets.append("enabled = ?")
            params.append(1 if changes["enabled"] else 0)
        if changes.get("priority") in PRIORITIES:
            sets.append("priority = ?")
            params.append(changes["priority"])
        if "interval" in changes:
            value = int(changes["interval"] or 0)
            floor = 300 if row["kind"] in ("x", "instagram") else MIN_INTERVAL
            sets.append("interval = ?")
            params.append(0 if value <= 0 else min(86400, max(floor, value)))
        if changes.get("name") and not row["builtin"]:
            sets.append("name = ?")
            params.append(str(changes["name"]).strip()[:80])
        if sets:
            self.core.db.x(f"UPDATE radar_sources SET {', '.join(sets)} WHERE id = ?", (*params, source_id))
            self._next.pop(source_id, None)
        return self.source_out(self.source(source_id))

    def delete_source(self, source_id: int) -> None:
        row = self.source(source_id)
        if row["builtin"]:
            raise RadarError("Mitgelieferte Quellen lassen sich pausieren, aber nicht löschen.")
        self.core.db.x("DELETE FROM radar_sources WHERE id = ?", (source_id,))

    # --- Quelle aus einer Eingabe erkennen --------------------------------------------------------
    async def detect(self, text: str) -> dict:
        """Aus „@OpenAI“, einer Profil-, Repo-, Feed- oder Seitenadresse wird ein Vorschlag für eine Quelle."""
        raw = (text or "").strip()
        if not raw:
            raise RadarError("Bitte eine Adresse oder einen Profilnamen angeben.")
        if raw.startswith("@") and adapters.HANDLE.match(raw[1:]):
            return {"kind": "x", "name": f"X: {raw}", "target": raw[1:]}
        if re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", raw):
            return {"kind": "release", "name": f"{raw} (Releases)", "target": raw}
        url = raw if "://" in raw else f"https://{raw}"
        host = check_url(url).removeprefix("www.").removeprefix("mobile.")
        parts = [p for p in urlparse(url).path.split("/") if p]
        if host in ("x.com", "twitter.com") and parts and adapters.HANDLE.match(parts[0].lstrip("@")):
            return {"kind": "x", "name": f"X: @{parts[0].lstrip('@')}", "target": parts[0].lstrip("@")}
        if host == "instagram.com" and parts and adapters.HANDLE.match(parts[0]):
            return {"kind": "instagram", "name": f"Instagram: @{parts[0]}", "target": parts[0].lower()}
        if host == "bsky.app" and len(parts) >= 2 and parts[0] == "profile":
            return {"kind": "bluesky", "name": f"Bluesky: {parts[1]}", "target": parts[1]}
        if host == "github.com" and parts and not url.endswith(".atom"):
            if len(parts) >= 2:
                repo = f"{parts[0]}/{parts[1]}"
                return {"kind": "release", "name": f"{repo} (Releases)", "target": repo}
            return {"kind": "github_org", "name": f"GitHub: {parts[0]}", "target": parts[0]}
        if host == "huggingface.co" and len(parts) == 1 and parts[0] not in ("blog", "models", "datasets", "spaces", "docs"):
            return {"kind": "hf", "name": f"Hugging Face: {parts[0]}", "target": parts[0]}
        if host in ("threads.net", "threads.com", "facebook.com", "linkedin.com", "tiktok.com"):
            raise RadarError("Diese Plattform bietet keinen erlaubten Weg, Profile automatisch zu lesen.")
        async with RadarHttp(self.core.http_transport) as http:
            page = await http.get(url)
            body = page.text
            head = body[:600].lower()
            if "<rss" in head or "<feed" in head or "<rdf:rdf" in head:
                title = re.search(r"<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", body, re.S)
                return {"kind": "feed", "name": adapters.clean(title.group(1), 80) if title else host, "target": page.url}
            doc = adapters.outline(body)
            title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
            name = adapters.clean(title.group(1), 80) if title else host
            if doc.feeds:
                from urllib.parse import urljoin

                return {"kind": "feed", "name": name, "target": urljoin(page.url, doc.feeds[0])}
            if not await http.allowed_by_robots(page.url):
                raise RadarError("Die Seite untersagt automatische Abrufe (robots.txt) – Ægis liest sie nicht.")
            path = urlparse(page.url).path.rstrip("/") + "/"
            links = [h for h, _, _ in doc.links if urlparse(urljoin_safe(page.url, h)).path.startswith(path)
                     and urlparse(urljoin_safe(page.url, h)).path.rstrip("/") + "/" != path]
            mode = "links" if len(set(links)) >= 3 else "text"
            return {"kind": "page", "name": name, "target": page.url, "config": {"mode": mode, "match": path if mode == "links" else ""}}

    async def add_source(self, user: dict, text: str, name: str = "") -> dict:
        found = await self.detect(text)
        slug = f"u:{found['kind']}:{found['target'].lower()}"[:300]
        db = self.core.db
        existing = db.one("SELECT * FROM radar_sources WHERE slug = ? OR (kind = ? AND lower(target) = ?)",
                          (slug, found["kind"], found["target"].lower()))
        if existing:
            if not existing["enabled"]:
                db.x("UPDATE radar_sources SET enabled = 1 WHERE id = ?", (existing["id"],))
                return {**self.source_out(self.source(existing["id"])), "reactivated": True}
            raise RadarError(f"„{existing['name']}“ wird schon beobachtet.")
        if db.val("SELECT count(*) FROM radar_sources WHERE builtin = 0") >= 300:
            raise RadarError("Es sind höchstens 300 eigene Quellen möglich.")
        source_id = db.x(
            "INSERT INTO radar_sources(slug, kind, name, target, config, priority, interval, builtin, created_by, created_at) "
            "VALUES(?,?,?,?,?,?,0,0,?,?)",
            (slug, found["kind"], (name.strip() or found["name"])[:80], found["target"],
             json.dumps(found.get("config") or {}, ensure_ascii=False), "normal", user["id"], now()))
        row = self.source(source_id)
        if self.polls_here() and not self._key_missing(row):
            await self.poll_many([row])  # gleich den Ausgangsstand holen – zeigt auch sofort, ob die Quelle lesbar ist
        out = self.source_out(self.source(source_id))
        out["baseline"] = db.val("SELECT count(*) FROM radar_items WHERE source_id = ?", (source_id,))
        return out

    # --- Prüfen ---------------------------------------------------------------------------------
    def due(self, force: bool = False) -> list[dict]:
        stamp = time.time()
        rows = []
        for row in self.core.db.q("SELECT * FROM radar_sources WHERE enabled = 1"):
            if row["id"] in self._busy or self.status_of(row) in ("schluessel", "budget"):
                continue
            if force or self._next.get(row["id"], 0) <= stamp:
                rows.append(row)
        return rows

    async def poll_many(self, rows: list[dict]) -> list[dict]:
        """Prüft die Quellen nebeneinander und liefert alle neuen (nicht stillen) Einträge."""
        if not rows:
            return []
        gate = asyncio.Semaphore(PARALLEL)
        found: list[dict] = []
        async with RadarHttp(self.core.http_transport) as http:
            async def one(row: dict) -> None:
                async with gate:
                    try:
                        found.extend(await self._poll(http, row))
                    except Exception:  # noqa: BLE001 – one source must never cost the others their turn
                        log.exception("KI-Radar: Quelle %s", row["slug"])
                        self._next[row["id"]] = time.time() + max(self.interval(row), 600)

            for row in rows:
                self._busy.add(row["id"])
            try:
                await asyncio.gather(*(one(row) for row in rows))
            finally:
                for row in rows:
                    self._busy.discard(row["id"])
        return found

    async def _poll(self, http: RadarHttp, source: dict) -> list[dict]:
        cursor = _loads(source["cursor"])
        before = json.dumps(cursor, sort_keys=True)
        interval = self.interval(source)
        stamp = now()
        error, delay, fresh, result = "", float(interval), [], None
        try:
            result = await asyncio.wait_for(
                ADAPTERS[source["kind"]](http, self.core, source, _loads(source["config"]), cursor), POLL_TIMEOUT)
        except NotModified:
            pass
        except MissingKey:
            self._next[source["id"]] = time.time() + interval
            return []
        except RateLimited as exc:
            error, delay = str(exc), max(exc.retry_after + 5, interval * 2)
        except RadarError as exc:
            error = str(exc)
        except asyncio.TimeoutError:
            error = "Die Quelle antwortet nicht (Zeitüberschreitung)."
        except Exception:  # noqa: BLE001 – ein Leser darf den Takt nie anhalten
            log.exception("KI-Radar: Quelle %s", source["slug"])
            error = "Unerwarteter Fehler beim Lesen der Quelle."
        fails = self._fails.get(source["id"], source["fails"]) + 1 if error else 0
        self._fails[source["id"]] = fails
        if error:
            delay = min(MAX_BACKOFF, max(delay, interval * 2 ** min(fails, 8)))
        self._next[source["id"]] = time.time() + delay
        sets: dict = {}
        if result is not None:
            if result.cost and source["kind"] == "x":
                month = _month()
                reads = int(cursor.get("reads") or 0) if cursor.get("month") == month else 0
                cursor.update(month=month, reads=reads + result.cost)
            fresh = self.ingest(source, result.entries)
            if not source["seeded"]:
                sets["seeded"] = 1
            if fresh:
                sets["last_item_at"] = stamp
        if not error:
            self._checked[source["id"]] = stamp
            if source["last_error"] or source["fails"] or not source["last_ok"] or stamp - source["last_ok"] > HEARTBEAT:
                sets.update(last_ok=stamp, last_error="", fails=0)
        elif error[:300] != source["last_error"]:
            sets.update(last_error=error[:300], fails=fails)
        after = json.dumps(cursor, sort_keys=True)
        if after != before:
            sets["cursor"] = json.dumps(cursor, ensure_ascii=False)
        if sets:
            self.core.db.x(f"UPDATE radar_sources SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                           (*sets.values(), source["id"]))
        return fresh

    def ingest(self, source: dict, entries: list[Entry]) -> list[dict]:
        """Speichert, was neu ist. Liefert die Einträge, die eine Meldung wert sind (nicht der Ausgangsstand)."""
        if not entries:
            return []
        db = self.core.db
        known = {r["ext_id"] for r in db.q("SELECT ext_id FROM radar_items WHERE source_id = ?", (source["id"],))}
        mute = classify.words(self.core.get("radar_mute"))
        keywords = classify.words(self.core.get("radar_keywords"))
        stamp = now()
        fresh: list[dict] = []
        with db.tx():
            for entry in entries:
                entry.ext_id = entry.ext_id[:400]  # as stored – otherwise a long address counts as new every time
                if not entry.ext_id or entry.ext_id in known or not entry.title:
                    continue
                known.add(entry.ext_id)
                if classify.contains(f"{entry.title}\n{entry.summary}", mute):
                    continue
                topic_probe = classify.model_topic(entry.ext_id) if (entry.kind or classify.KIND_OF.get(source["kind"])) == "modell" \
                    else "u:" + (entry.url or entry.ext_id)
                seen_topic = bool(db.val("SELECT 1 FROM radar_items WHERE topic = ? LIMIT 1", (topic_probe[:300],)))
                info = classify.classify(source, entry, keywords, seen_topic)
                old = bool(entry.published and source["kind"] in DATED_KINDS and stamp - entry.published > OLD_AFTER)
                baseline = 0 if source["seeded"] and not old else 1
                meta = dict(entry.meta)
                if info["why"]:
                    meta["why"] = info["why"]
                item_id = db.x(
                    "INSERT INTO radar_items(source_id, ext_id, kind, priority, title, summary, url, provider, topic, first, "
                    "baseline, meta, published_at, found_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (source["id"], entry.ext_id, info["kind"], info["priority"], entry.title[:300], entry.summary[:1000],
                     entry.url[:600], info["provider"][:60], info["topic"], 0 if seen_topic else 1, baseline,
                     json.dumps(meta, ensure_ascii=False), entry.published, stamp))
                if not baseline:
                    fresh.append({"id": item_id, "kind": info["kind"], "priority": info["priority"], "title": entry.title,
                                  "summary": entry.summary, "provider": info["provider"], "first": not seen_topic,
                                  "source": source["name"], "source_id": source["id"], "url": entry.url})
        return fresh

    # --- Mitteilungen -----------------------------------------------------------------------------
    def _raw_prefs(self, user: dict) -> dict:
        row = self.core.db.one("SELECT notify, seen_at, delivery, digest_time, compare, digest_day FROM radar_prefs "
                               "WHERE user_id = ?", (user["id"],))
        return dict(row) if row else {"notify": "wichtig" if user["role"] == "admin" else "aus", "seen_at": 0,
                                      "delivery": "", "digest_time": "", "compare": "", "digest_day": ""}

    def prefs(self, user: dict) -> dict:
        """Settings of one person. ``delivery`` not chosen yet: whoever had notifications gets the evening PDF
        (2026-12-13), everybody else stays without."""
        from .benchmarks import DEFAULT_COMPARE

        raw = self._raw_prefs(user)
        out = dict(raw)
        out["delivery"] = raw["delivery"] or ("aus" if raw["notify"] == "aus" else "abend")
        out["digest_time"] = raw["digest_time"] or self.core.get("radar_digest_time") or "21:00"
        try:
            from .digest import parse_clock

            out["digest_time"] = parse_clock(out["digest_time"])
        except RadarError:
            out["digest_time"] = "21:00"
        out["compare"] = raw["compare"] or self.core.get("radar_compare_model") or DEFAULT_COMPARE
        out["own_time"], out["own_compare"] = bool(raw["digest_time"]), bool(raw["compare"])
        return out

    def set_prefs(self, user: dict, notify: str | None = None, seen: bool = False, delivery: str | None = None,
                  digest_time: str | None = None, compare: str | None = None, digest_day: str | None = None) -> dict:
        from .digest import DELIVERY, parse_clock

        raw = self._raw_prefs(user)
        resolved = self.prefs(user)["delivery"]
        if notify is not None:
            if notify not in NOTIFY:
                raise RadarError("Ungültige Auswahl.")
            raw["notify"] = notify
            if notify == "aus":  # "no notifications" switches off the instant ones; an evening PDF stays
                raw["delivery"] = "abend" if resolved in ("abend", "beides") else "aus"
            elif resolved == "aus":
                raw["delivery"] = "sofort"
            elif resolved == "abend":
                raw["delivery"] = "beides"
        if delivery is not None:
            if delivery not in DELIVERY:
                raise RadarError("Bitte aus, sofort, abend oder beides wählen.")
            raw["delivery"] = delivery
            if delivery in ("sofort", "beides") and raw["notify"] == "aus":
                raw["notify"] = "wichtig"
        if digest_time is not None:
            raw["digest_time"] = parse_clock(digest_time) if digest_time.strip() else ""
        if compare is not None:
            raw["compare"] = re.sub(r"\s+", " ", compare).strip()[:80]
        if digest_day is not None:
            raw["digest_day"] = digest_day
        if seen:
            raw["seen_at"] = now()
        self.core.db.x(
            "INSERT INTO radar_prefs(user_id, notify, seen_at, delivery, digest_time, compare, digest_day, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET notify = excluded.notify, "
            "seen_at = excluded.seen_at, delivery = excluded.delivery, digest_time = excluded.digest_time, "
            "compare = excluded.compare, digest_day = excluded.digest_day, updated_at = excluded.updated_at",
            (user["id"], raw["notify"], raw["seen_at"], raw["delivery"], raw["digest_time"], raw["compare"],
             raw["digest_day"], now()))
        return self.prefs(user)

    @staticmethod
    def message(item: dict) -> str:
        if item["kind"] == "modell":
            who = f" ({item['provider']})" if item["provider"] and item["provider"].lower() not in item["title"].lower() else ""
            return f"🆕 Neues Modell: {item['title']}{who} – gesehen bei {item['source']}"
        text = f"📣 {item['source']}: {item['title']}"
        return text + (f" – {item['kurz']}" if item.get("kurz") else "")

    def announce(self, fresh: list[dict]) -> int:
        """Schickt Mitteilungen für neue Einträge – je Person nach ihrer Einstellung, gebündelt bei vielen auf einmal."""
        fresh = [item for item in fresh if item["first"]]  # dieselbe Neuigkeit aus einer zweiten Quelle nicht erneut
        if not fresh:
            return 0
        sent = 0
        users = self.core.db.q("SELECT * FROM users WHERE active = 1")
        for user in users:
            if not self.allowed(user):
                continue
            prefs = self.prefs(user)
            if prefs["delivery"] not in ("sofort", "beides"):
                continue  # evening PDF only (or nothing): no instant notifications
            level = prefs["notify"]
            mine = [i for i in fresh if level == "alle" or (level == "wichtig" and i["priority"] == "hoch")]
            if not mine:
                continue
            log_ = self._sent.setdefault(user["id"], deque())
            while log_ and log_[0] < time.time() - 3600:
                log_.popleft()
            by_source: dict[int, list[dict]] = {}
            for item in mine:
                by_source.setdefault(item["source_id"], []).append(item)
            for items in by_source.values():
                if len(log_) >= PER_HOUR:
                    break
                urgent = any(i["priority"] == "hoch" for i in items)
                if len(items) > BURST:
                    names = ", ".join(i["title"][:60] for i in items[:3])
                    text = f"📡 {len(items)} Neuigkeiten bei {items[0]['source']}: {names} …"
                    self.core.notify(user["id"], text, "#/radar", title="KI-Radar", urgent=urgent)
                    log_.append(time.time())
                    sent += 1
                    continue
                for item in items:
                    if len(log_) >= PER_HOUR:
                        break
                    self.core.notify(user["id"], self.message(item)[:400], f"#/radar?eintrag={item['id']}",
                                     title="KI-Radar", urgent=item["priority"] == "hoch")
                    log_.append(time.time())
                    sent += 1
        return sent

    async def summarize(self, fresh: list[dict]) -> None:
        """Wichtige Ankündigungen in einem deutschen Satz (optional, scheitert still)."""
        if not self.core.get_bool("radar_ai_enabled"):
            return
        todo = [i for i in fresh if i["priority"] == "hoch" and i["kind"] != "modell" and i["first"]][:4]
        if not todo:
            return
        from ..llm import get_provider
        from ..osint.ai import resolve

        target = resolve(self.core, self.core.get("radar_ai_model"))
        try:
            provider = get_provider(self.core, target[0]) if target else None
            if provider is None or not provider.configured:
                return
        except Exception:  # noqa: BLE001
            return

        async def one(item: dict) -> None:
            prompt = ("Fasse diese KI-Neuigkeit in genau einem deutschen Satz (höchstens 25 Wörter) zusammen. Nenne nur, "
                      "was im Text steht; erfinde nichts. Antworte nur mit dem Satz.\n\n"
                      f"Quelle: {item['source']}\nTitel: {item['title']}\nText: {item['summary'][:900]}")
            try:
                result = await asyncio.wait_for(provider.chat(target[1], [{"role": "user", "content": prompt}],
                                                              temperature=0.1), 15)
            except Exception:  # noqa: BLE001 – ohne Zusammenfassung geht die Meldung trotzdem raus
                return
            text = re.sub(r"\s+", " ", (result.text or "").strip().strip('"„“'))[:240]
            if text:
                item["kurz"] = text
                row = self.core.db.one("SELECT meta FROM radar_items WHERE id = ?", (item["id"],))
                if row:
                    meta = _loads(row["meta"])
                    meta["kurz"] = text
                    self.core.db.x("UPDATE radar_items SET meta = ? WHERE id = ?",
                                   (json.dumps(meta, ensure_ascii=False), item["id"]))

        await asyncio.gather(*(one(item) for item in todo))

    async def run(self, rows: list[dict]) -> dict:
        fresh = await self.poll_many(rows)
        if fresh:
            await self.summarize(fresh)
            self.announce(fresh)
        return {"checked": len(rows), "new": len(fresh)}

    @usage.in_area("radar")
    async def tick(self, force: bool = False) -> dict:
        """Ein Durchlauf: alle fälligen Quellen prüfen."""
        self.last_tick = time.time()
        if not self.core.get_bool("radar_enabled") or not self.polls_here():
            return {"checked": 0, "new": 0}
        if time.time() - self._last_purge > 3600:
            self._last_purge = time.time()
            self.purge()
        return await self.run(self.due(force))

    def start_poll(self, source_id: int | None = None) -> int:
        """„Jetzt prüfen“: stößt die Prüfung im Hintergrund an und liefert die Zahl der Quellen."""
        if not self.polls_here():
            raise RadarError("Diese Mac-App ist mit dem Ægis-Server gekoppelt – dort läuft das KI-Radar und prüft "
                             "laufend. Neues erscheint hier automatisch.")
        rows = [r for r in self.due(force=True) if source_id is None or r["id"] == source_id]
        if rows:
            task = asyncio.get_running_loop().create_task(self.run(rows))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return len(rows)

    async def loop(self) -> None:
        self.seed()
        await asyncio.sleep(5)
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("KI-Radar")
            await asyncio.sleep(10)

    async def evening_loop(self) -> None:
        """The evening report has a loop of its own: it comes even while the sources are slow or stuck."""
        await asyncio.sleep(20)
        while True:
            try:
                await self.evening_tick()
            except Exception:  # noqa: BLE001
                log.exception("KI-Radar: Abendbericht")
            await asyncio.sleep(CHECK_EVERY)

    @usage.in_area("radar")
    async def evening_tick(self) -> int:
        if not self.core.get_bool("radar_enabled") or not self.polls_here():
            return 0
        return await self.evening.due()

    def purge(self) -> None:
        days = max(7, self.core.get_int("radar_retention_days", 180))
        self.core.db.x(
            "DELETE FROM radar_items WHERE published_at IS NOT NULL AND kind != 'modell' AND found_at < ? "
            "AND id NOT IN (SELECT item_id FROM radar_marks)", (now() - days * 86400,))

    # --- Lesen ------------------------------------------------------------------------------------
    AT = "CASE WHEN i.baseline = 1 THEN i.published_at ELSE i.found_at END"

    def items(self, user: dict, kind: str = "", query: str = "", important: bool = False, marked: bool = False,
              source_id: int | None = None, before: float | None = None, limit: int = 60, days: int | None = None) -> list[dict]:
        where, params = [f"{self.AT} IS NOT NULL"], []
        if kind in classify.KIND_LABELS:
            where.append("i.kind = ?")
            params.append(kind)
        if important:
            where.append("i.priority = 'hoch'")
        if marked:
            where.append("i.id IN (SELECT item_id FROM radar_marks WHERE user_id = ?)")
            params.append(user["id"])
        if source_id:
            where.append("i.source_id = ?")
            params.append(source_id)
        if before:
            where.append(f"{self.AT} < ?")
            params.append(before)
        if days:
            where.append(f"{self.AT} > ?")
            params.append(now() - days * 86400)
        for word in (query or "").lower().split()[:5]:
            where.append("(lower(i.title) LIKE ? OR lower(i.summary) LIKE ? OR lower(i.provider) LIKE ? OR lower(s.name) LIKE ?)")
            params += [f"%{word}%"] * 4
        rows = self.core.db.q(
            f"SELECT i.*, {self.AT} AS at, s.name AS source_name, s.kind AS source_kind FROM radar_items i "
            f"JOIN radar_sources s ON s.id = i.source_id WHERE {' AND '.join(where)} ORDER BY at DESC, i.id DESC LIMIT ?",
            (*params, max(1, min(200, limit))))
        return self._decorate(user, rows)

    def _decorate(self, user: dict, rows: list[dict]) -> list[dict]:
        if not rows:
            return []
        seen_at = self.prefs(user)["seen_at"]
        ids = [r["id"] for r in rows]
        marks = {r["item_id"] for r in self.core.db.q(
            f"SELECT item_id FROM radar_marks WHERE user_id = ? AND item_id IN ({','.join('?' * len(ids))})",
            (user["id"], *ids))}
        topics = list({r["topic"] for r in rows if r["topic"].startswith("m:")})
        also: dict[str, list[str]] = {}
        if topics:
            for r in self.core.db.q(
                    f"SELECT DISTINCT i.topic, s.name FROM radar_items i JOIN radar_sources s ON s.id = i.source_id "
                    f"WHERE i.topic IN ({','.join('?' * len(topics))})", topics):
                also.setdefault(r["topic"], []).append(r["name"])
        out = []
        for r in rows:
            out.append({"id": r["id"], "kind": r["kind"], "kind_label": classify.KIND_LABELS.get(r["kind"], r["kind"]),
                        "priority": r["priority"], "title": r["title"], "summary": r["summary"], "url": r["url"],
                        "provider": r["provider"], "source": r["source_name"], "source_id": r["source_id"],
                        "source_kind": r["source_kind"], "at": r["at"], "published_at": r["published_at"],
                        "baseline": bool(r["baseline"]), "first": bool(r["first"]), "meta": _loads(r["meta"]),
                        "new": not r["baseline"] and r["found_at"] > seen_at, "marked": r["id"] in marks,
                        "also": [n for n in also.get(r["topic"], []) if n != r["source_name"]][:6]})
        return out

    def models(self, user: dict, days: int = 21, limit: int = 12) -> list[dict]:
        """Neue Modelle der letzten Tage – je Thema nur die erste Sichtung."""
        rows = self.core.db.q(
            f"SELECT i.*, {self.AT} AS at, s.name AS source_name, s.kind AS source_kind FROM radar_items i "
            f"JOIN radar_sources s ON s.id = i.source_id WHERE i.kind = 'modell' AND i.first = 1 AND i.priority = 'hoch' "
            f"AND {self.AT} > ? ORDER BY at DESC, i.id DESC LIMIT ?", (now() - days * 86400, limit))
        return self._decorate(user, rows)

    def mark(self, user: dict, item_id: int, marked: bool) -> None:
        if not self.core.db.val("SELECT 1 FROM radar_items WHERE id = ?", (item_id,)):
            raise RadarError("Eintrag nicht gefunden.")
        if marked:
            self.core.db.x("INSERT OR IGNORE INTO radar_marks(user_id, item_id, created_at) VALUES(?,?,?)",
                           (user["id"], item_id, now()))
        else:
            self.core.db.x("DELETE FROM radar_marks WHERE user_id = ? AND item_id = ?", (user["id"], item_id))

    def stats(self, days: int = 14) -> list[dict]:
        today = dt.date.today()
        buckets = {(today - dt.timedelta(days=offset)).isoformat(): {} for offset in range(days - 1, -1, -1)}
        for row in self.core.db.q(
                "SELECT kind, found_at FROM radar_items WHERE baseline = 0 AND found_at > ?", (now() - days * 86400,)):
            day = dt.date.fromtimestamp(row["found_at"]).isoformat()
            if day in buckets:
                buckets[day][row["kind"]] = buckets[day].get(row["kind"], 0) + 1
        return [{"day": day, "kinds": kinds, "total": sum(kinds.values())} for day, kinds in buckets.items()]

    def meta(self, user: dict) -> dict:
        rows = self.core.db.q("SELECT * FROM radar_sources")
        states = [self.status_of(r) for r in rows]
        active = [r for r, s in zip(rows, states) if s in ("ok", "neu", "fehler")]
        checked = [max(r["last_ok"] or 0, self._checked.get(r["id"], 0)) for r in active]
        upcoming = [self._next[r["id"]] for r in active if r["id"] in self._next]
        prefs = self.prefs(user)
        from .digest import DELIVERY, DELIVERY_HELP

        latest = self.evening.list(user, 1)
        return {
            "allowed": True, "can_manage": self.can_manage(user), "notify": prefs["notify"], "notify_options": NOTIFY,
            "delivery": prefs["delivery"], "delivery_options": DELIVERY, "delivery_help": DELIVERY_HELP,
            "digest_time": prefs["digest_time"], "compare": prefs["compare"], "own_time": prefs["own_time"],
            "own_compare": prefs["own_compare"], "digest_next": self.evening.next_run(prefs),
            "digest_next_label": self.evening.next_label(prefs),
            "digest_last": latest[0] if latest else None,
            "digest_defaults": {"time": self.core.get("radar_digest_time") or "21:00",
                                "compare": self.core.get("radar_compare_model") or "Claude Opus 5.5"},
            "kinds": classify.KIND_LABELS, "polls_here": self.polls_here(),
            "status": {"sources": len(rows), "active": len(active), "errors": states.count("fehler"),
                       "needs_key": states.count("schluessel"), "paused": states.count("pausiert"),
                       "busy": len(self._busy), "last_check": max(checked, default=0) or None,
                       "next_check": min(upcoming, default=0) or None,
                       "running": bool(self.core.config.background) and self.polls_here()},
            "new": self.core.db.val("SELECT count(*) FROM radar_items WHERE baseline = 0 AND found_at > ?",
                                    (prefs["seen_at"],)),
            "stats": self.stats(), "x": self.x_usage(),
            "keys": {"x": bool(self.core.get("radar_x_bearer_token")),
                     "instagram": bool(self.core.get("radar_instagram_token")) and
                     self.core.get("radar_instagram_user_id").strip().isdigit(),
                     "github": bool(self.core.get("radar_github_token"))},
        }

    def digest(self, user: dict, days: int = 2, limit: int = 12, important: bool = True) -> str:
        """Kurzfassung als Text – für Telegram und das Chat-Tool."""
        rows = self.items(user, important=important, days=days, limit=limit)
        if not rows:
            return ""
        lines = []
        for r in rows:
            when = dt.datetime.fromtimestamp(r["at"]).strftime("%d.%m. %H:%M")
            head = f"Neues Modell: {r['title']}" if r["kind"] == "modell" else r["title"]
            who = f" ({r['provider']})" if r["provider"] else ""
            lines.append(f"• {when} – {head}{who} · {r['source']}" + (f"\n  {r['url']}" if r["url"] else ""))
        return "\n".join(lines)


def urljoin_safe(base: str, href: str) -> str:
    from urllib.parse import urljoin

    try:
        return urljoin(base, href)
    except ValueError:
        return base
