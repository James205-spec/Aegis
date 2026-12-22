"""AI radar evening report: once a day a PDF with everything new – images from the blogs, charts, links, benchmarks.

At the end of the day: a PDF notification with a summary of the new AI developments, with charts and links. Notifications
can be switched off entirely or set to continuous or evening delivery.

Per person (radar_prefs):

* ``delivery`` – aus · sofort (continuous) · abend (evening PDF) · beides
* ``digest_time`` – HH:MM in the time zone ``radar_digest_timezone`` (default: setting ``radar_digest_time``)
* ``compare`` – comparison model (default: setting ``radar_compare_model``, Claude Opus 5.5)
* ``digest_day`` – the day the last evening report went out (prevents a second one)

The report is built where the radar polls (the Pi); the PDF lands in ``files`` and reaches every device of the person
via the bell, push notification and – if linked – Telegram.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import logging
import re
import secrets
import time
from urllib.parse import urljoin, urlparse

from .. import servertext
from ..db import now
from . import adapters, benchmarks
from .net import NotModified, RadarError, RadarHttp

log = logging.getLogger("aegis.radar")

DELIVERY = {"aus": "Aus", "sofort": "Dauernd", "abend": "Abend-PDF", "beides": "Beides"}
DELIVERY_HELP = {
    "aus": "Keine Benachrichtigungen vom KI-Radar. Neues steht trotzdem hier im Radar.",
    "sofort": "Jede Neuigkeit sofort als Mitteilung – auf Mac, iPhone, in der Glocke und in Telegram.",
    "abend": "Einmal am Abend ein PDF mit allem, was an dem Tag neu war: Bilder, Grafiken, Links, Benchmarks.",
    "beides": "Sofort-Mitteilungen tagsüber und abends zusätzlich das PDF.",
}
ARTICLE_KINDS = {"feed", "page", "release", "bluesky", "x", "hn", "instagram", "github_org", "github_search"}
MAX_ENRICH = 16
MAX_IMAGES = 10
MIN_IMAGE_WIDTH = 240
SEARCH_MODELS = 3
MAX_WINDOW = 48 * 3600
ENRICH_TIMEOUT = 600  # images and benchmarks are extras: after ten minutes the report goes out without the rest


def parse_clock(value: str) -> str:
    """'21', '21:00', '9.30' → 'HH:MM'. Raises RadarError for anything else."""
    text = (value or "").strip().lower().removesuffix("uhr").strip().replace(".", ":")
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", text)
    if not match or int(match.group(1)) > 23 or int(match.group(2) or 0) > 59:
        raise RadarError("Bitte eine Uhrzeit wie 21:00 angeben.")
    return f"{int(match.group(1)):02d}:{int(match.group(2) or 0):02d}"


def _og_image(body: str, base: str) -> str:
    for prop in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        for pattern in (rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]*content=["\']([^"\']+)',
                        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{re.escape(prop)}["\']'):
            match = re.search(pattern, body[:200_000], re.I)
            if match:
                return urljoin(base, adapters.html.unescape(match.group(1).strip()))
    return ""


def _article_text(body: str) -> str:
    """All visible text of a page (tables included – that is where benchmark values usually are)."""
    text = re.sub(r"<(script|style|noscript|svg|template|nav|footer|form|header)\b.*?</\1\s*>", " ", body or "",
                  flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<(?:br|/p|/div|/tr|/li|/h\d|/table|/section)[^>]*>", "\n", text, flags=re.I)
    text = adapters.html.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = (re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)[:40_000]


def _jpeg(data: bytes) -> tuple[bytes, int, int] | None:
    """Checks an image and makes it a compact JPEG (max. 1400 px wide). None for logos, icons and broken files."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.seek(0)
            if img.width < MIN_IMAGE_WIDTH or img.height < 120 or img.width / max(img.height, 1) > 4.5:
                return None
            frame = img.convert("RGB")
            frame.thumbnail((1400, 1400))
            out = io.BytesIO()
            frame.save(out, "JPEG", quality=82)
            return out.getvalue(), frame.width, frame.height
    except Exception:  # noqa: BLE001 – a broken image is simply left out
        return None


class Digest:
    def __init__(self, radar):
        self.radar = radar
        self.core = radar.core
        self._running: set[int] = set()

    # --- time ------------------------------------------------------------------------------------------------
    def zone(self):
        from zoneinfo import ZoneInfo

        try:
            return ZoneInfo(self.core.get("radar_digest_timezone") or "Europe/Berlin")
        except Exception:  # noqa: BLE001
            return ZoneInfo("Europe/Berlin")

    def local_now(self) -> dt.datetime:
        return dt.datetime.now(self.zone())

    def next_run(self, prefs: dict) -> float | None:
        if prefs["delivery"] not in ("abend", "beides"):
            return None
        hour, minute = (int(x) for x in prefs["digest_time"].split(":"))
        current = self.local_now()
        target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if prefs.get("digest_day") == current.date().isoformat():
            target += dt.timedelta(days=1)
        elif target <= current:
            return time.time()  # due now (goes out within the next minute)
        return target.timestamp()

    def next_label(self, prefs: dict) -> str:
        """„heute um 21:00 Uhr“ / „morgen um 21:00 Uhr“ – in the report's time zone, not the browser's."""
        at = self.next_run(prefs)
        if not at:
            return ""
        if at - time.time() < 90:
            return "kommt in Kürze"
        moment = dt.datetime.fromtimestamp(at, self.zone())
        day = "heute" if moment.date() == self.local_now().date() else "morgen"
        return f"{day} um {moment.strftime('%H:%M')} Uhr"

    # --- scheduler ---------------------------------------------------------------------------------------------
    async def due(self) -> int:
        """Called from the radar's evening loop: sends every report that is due. Returns the number sent."""
        current = self.local_now()
        today = current.date().isoformat()
        sent = 0
        for user in self.core.db.q("SELECT * FROM users WHERE active = 1"):
            if not self.radar.allowed(user) or user["id"] in self._running:
                continue
            prefs = self.radar.prefs(user)
            if prefs["delivery"] not in ("abend", "beides") or prefs["digest_day"] == today:
                continue
            hour, minute = (int(x) for x in prefs["digest_time"].split(":"))
            if (current.hour, current.minute) < (hour, minute):
                continue
            if self.core.db.val("SELECT 1 FROM radar_digests WHERE user_id = ? AND day = ? AND origin = 'abend' LIMIT 1",
                                (user["id"], today)):
                self.radar.set_prefs(user, digest_day=today)
                continue
            self._running.add(user["id"])
            try:
                result = await self.create(user, origin="abend")
                self.radar.set_prefs(user, digest_day=today)  # stored before sending: never two reports on one day
                await self.deliver(user, result)
                sent += 1
            except Exception as exc:  # noqa: BLE001 – one report must never stop the radar
                log.exception("KI-Radar: Abendbericht für Nutzer %s", user["id"])
                self.radar.set_prefs(user, digest_day=today)  # no second try today – unlike a restart in the middle
                self.core.notify(user["id"], f"KI-Radar: Der Abendbericht konnte nicht erstellt werden ({exc}).",
                                 "#/radar/berichte", title="KI-Radar")
            finally:
                self._running.discard(user["id"])
        return sent

    # --- collecting ------------------------------------------------------------------------------------------
    def window(self, user: dict, until: float, origin: str) -> float:
        if origin != "abend":
            return until - 24 * 3600
        last = self.core.db.val("SELECT max(until) FROM radar_digests WHERE user_id = ? AND origin = 'abend'",
                                (user["id"],))
        return max(float(last or 0), until - MAX_WINDOW) if last else until - 24 * 3600

    def collect(self, user: dict, since: float, until: float) -> dict:
        rows = self.core.db.q(
            "SELECT i.*, s.name AS source_name, s.kind AS source_kind FROM radar_items i JOIN radar_sources s "
            "ON s.id = i.source_id WHERE i.baseline = 0 AND i.found_at > ? AND i.found_at <= ? "
            "ORDER BY i.found_at DESC, i.id DESC", (since, until))
        also: dict[str, list[str]] = {}
        for r in rows:
            also.setdefault(r["topic"], [])
            if r["source_name"] not in also[r["topic"]]:
                also[r["topic"]].append(r["source_name"])
        items = []
        for r in rows:
            if not r["first"]:
                continue  # the same news from a second source is listed under „auch bei“
            meta = self.radar_meta(r)
            items.append({"id": r["id"], "kind": r["kind"], "priority": r["priority"], "title": r["title"],
                          "summary": r["summary"], "url": r["url"], "provider": r["provider"],
                          "source": r["source_name"], "source_kind": r["source_kind"], "at": r["found_at"],
                          "published_at": r["published_at"], "meta": meta, "kurz": meta.get("kurz", ""),
                          "label": re.sub(r"^[^:/]{1,30}:\s*", "", meta.get("label") or "") or
                          (r["title"].split("/")[-1] if r["kind"] == "modell" else ""),
                          "also": [n for n in also.get(r["topic"], []) if n != r["source_name"]][:4],
                          "image": None, "benchmarks": [], "bench_source": "", "comparison": []})
        models = [i for i in items if i["kind"] == "modell" and i["priority"] == "hoch"]
        important = [i for i in items if i["kind"] != "modell" and i["priority"] == "hoch"]
        # announcements of the labs (blogs, changelogs) before posts about them
        important.sort(key=lambda i: (i["source_kind"] not in ("feed", "page"), -i["at"]))
        rest = [i for i in items if i not in models and i not in important]
        kinds: dict[str, int] = {}
        providers: dict[str, int] = {}
        for i in items:
            kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
            name = i["provider"] or i["source"]
            providers[name] = providers.get(name, 0) + 1
        return {"since": since, "until": until, "items": items, "models": models, "important": important, "rest": rest,
                "total": len(items), "raw_total": len(rows), "kinds": kinds, "providers": providers,
                "sources": len({r["source_id"] for r in rows}), "stats": self.radar.stats()}

    @staticmethod
    def radar_meta(row: dict) -> dict:
        from .service import _loads

        return _loads(row["meta"])

    # --- enriching: images, article text, benchmarks ---------------------------------------------------------
    async def _page(self, http: RadarHttp, url: str) -> tuple[str, str]:
        """(text of the article, address of its preview image) – only if robots.txt allows it."""
        if not url.startswith(("https://", "http://")) or not await http.allowed_by_robots(url):
            return "", ""
        page = await http.get(url, headers={"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"})
        kind = page.headers.get("content-type", "")
        if "html" not in kind and "<html" not in page.text[:500].lower():
            return "", ""
        return _article_text(page.text), _og_image(page.text, page.url)

    async def _image(self, http: RadarHttp, url: str) -> dict | None:
        if not url.startswith("https://") or not await http.allowed_by_robots(url):
            return None
        page = await http.get(url, headers={"Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8"})
        if not page.headers.get("content-type", "").startswith("image/") or "svg" in page.headers.get("content-type", ""):
            return None
        jpeg = await asyncio.to_thread(_jpeg, page.body)
        if not jpeg:
            return None
        return {"data": jpeg[0], "width": jpeg[1], "height": jpeg[2], "url": url, "host": urlparse(url).hostname or ""}

    async def enrich(self, data: dict, http: RadarHttp) -> None:
        todo = (data["models"][:6] + data["important"][:10])[:MAX_ENRICH]
        images_on = self.core.get_bool("radar_digest_images")
        gate = asyncio.Semaphore(4)
        images = 0

        async def one(item: dict) -> None:
            nonlocal images
            async with gate:
                text, og = "", ""
                if item["source_kind"] in ARTICLE_KINDS and item["url"]:
                    try:
                        text, og = await self._page(http, item["url"])
                    except (RadarError, NotModified):
                        pass
                item["text"] = text
                image_url = item["meta"].get("image") or og
                if images_on and image_url and images < MAX_IMAGES:
                    try:
                        item["image"] = await self._image(http, image_url)
                    except (RadarError, NotModified):
                        item["image"] = None
                    if item["image"]:
                        images += 1
                        item["image"]["page"] = item["url"]
                if text:
                    name = item["label"] or item["title"]
                    values = benchmarks.merge(await benchmarks.extract_with_ai(self.core, text, name),
                                              benchmarks.extract(text))
                    if len(values) >= 2 or (values and item["kind"] == "modell"):
                        item["benchmarks"], item["bench_source"] = values, item["url"]

        await asyncio.gather(*(one(item) for item in todo))
        self._link_announcements(data)
        await self._search_benchmarks(data, http)
        for item in todo:
            if item["benchmarks"]:
                benchmarks.remember(self.core, item["label"] or item["title"], item["benchmarks"], item["bench_source"])
        data["images"] = sum(1 for i in data["items"] if i.get("image"))

    async def _extras(self, data: dict, http: RadarHttp) -> None:
        await self.enrich(data, http)
        data["reference"] = await self.reference(data["compare"], http)

    @staticmethod
    def _link_announcements(data: dict) -> None:
        """A new model and the blog post announcing it: the model takes the benchmarks of the post."""
        posts = [i for i in data["important"] if i["benchmarks"]]
        for model in data["models"]:
            if model["benchmarks"]:
                continue
            name = benchmarks.model_key(model["label"] or model["title"])
            if len(name) < 3:
                continue
            for post in posts:
                title = benchmarks.model_key(post["title"].replace(":", " "))
                if re.search(rf"(?<![a-z0-9.]){re.escape(name)}(?![a-z0-9]|\.\d)", title):
                    model["benchmarks"], model["bench_source"] = post["benchmarks"], post["bench_source"]
                    model["bench_post"] = post["title"]
                    post["shown_with_model"] = model["label"] or model["title"]  # the comparison is shown once
                    break

    async def _search_benchmarks(self, data: dict, http: RadarHttp) -> None:
        """New models without values in their announcement: look them up via the web search (max. three)."""
        if not self.core.get_bool("radar_digest_search"):
            return
        from ..agent.web import SearchError, search_ready, search_web

        if search_ready(self.core):
            return
        for item in [m for m in data["models"] if not m["benchmarks"]][:SEARCH_MODELS]:
            data["searched"] = True
            name = item["label"] or item["title"]
            known = benchmarks.remembered(self.core, name)
            if known:
                item["benchmarks"], item["bench_source"] = known, known[0].get("source", "")
                continue
            try:
                hits = await search_web(self.core, f"{name} benchmark", 5)
            except SearchError:
                return
            for hit in hits[:3]:
                try:
                    text, _ = await self._page(http, hit["url"])
                except (RadarError, NotModified):
                    continue
                values = benchmarks.merge(await benchmarks.extract_with_ai(self.core, text, name),
                                          benchmarks.extract(text)) if text and name.lower().split()[0] in \
                    text.lower() else []
                if len(values) >= 2:
                    item["benchmarks"], item["bench_source"] = values, hit["url"]
                    item["bench_searched"] = True
                    break

    async def reference(self, name: str, http: RadarHttp) -> dict:
        """Values of the comparison model: built in (official), remembered (≤ 30 days) or looked up now."""
        known = benchmarks.remembered(self.core, name)
        ref = benchmarks.builtin(name)
        if ref:
            keys = {v["key"] for v in ref["values"]}
            ref["values"] += [v for v in known if v["key"] not in keys]
            return ref
        if known:
            return {"name": name, "origin": "gefunden", "source": known[0].get("source", ""), "date": "",
                    "values": known}
        urls: list[str] = []
        own = self.core.get("radar_compare_url").strip()
        if own and benchmarks.model_key(name) == benchmarks.model_key(self.core.get("radar_compare_model")):
            urls.append(own)
        elif self.core.get_bool("radar_digest_search"):
            from ..agent.web import SearchError, search_ready, search_web

            if not search_ready(self.core):
                try:
                    urls += [h["url"] for h in await search_web(self.core, f"{name} benchmarks", 5)][:3]
                except SearchError:
                    pass
        for url in urls:
            try:
                text, _ = await self._page(http, url)
            except (RadarError, NotModified):
                continue
            values = benchmarks.merge(await benchmarks.extract_with_ai(self.core, text, name),
                                      benchmarks.extract(text)) if text else []
            if len(values) >= 2:
                for v in values:
                    v["source"] = url
                benchmarks.remember(self.core, name, values, url)
                return {"name": name, "origin": "gefunden", "source": url, "date": "", "values": values}
        return {"name": name, "origin": "keine", "source": "", "date": "", "values": []}

    # --- summary ------------------------------------------------------------------------------------------------
    async def headline(self, data: dict) -> tuple[list[str], bool]:
        """3–5 key points. With a language model if one is set up, otherwise built from the entries themselves."""
        fallback = self._points(data)
        if not data["items"] or not self.core.get_bool("radar_ai_enabled"):
            return fallback, False
        from ..llm import get_provider
        from ..osint.ai import resolve

        target = resolve(self.core, self.core.get("radar_ai_model"))
        try:
            provider = get_provider(self.core, target[0]) if target else None
            if provider is None or not provider.configured:
                return fallback, False
        except Exception:  # noqa: BLE001
            return fallback, False
        lines = []
        for i in (data["models"] + data["important"] + data["rest"])[:30]:
            lines.append(f"- [{'Modell' if i['kind'] == 'modell' else i['kind']}] {i['title']} ({i['source']})"
                         + (f": {i['kurz'] or i['summary'][:180]}" if i['kurz'] or i['summary'] else ""))
        prompt = ("Hier sind die neuen KI-Meldungen des Tages. Schreibe 3 bis 5 kurze deutsche Stichpunkte mit dem "
                  "Wichtigsten (je höchstens 25 Wörter). Nenne nur, was in der Liste steht; erfinde nichts, keine "
                  "Wertungen. Antworte nur mit den Stichpunkten, jeder in einer eigenen Zeile mit „- “.\n\n"
                  + "\n".join(lines))
        try:
            result = await asyncio.wait_for(provider.chat(target[1], [{"role": "user", "content": prompt}],
                                                          temperature=0.1), 45)
        except Exception:  # noqa: BLE001
            return fallback, False
        points = [re.sub(r"^[-•*\d.)\s]+", "", line).strip() for line in (result.text or "").splitlines()]
        points = [p[:260] for p in points if len(p) > 8][:5]
        return (points, True) if points else (fallback, False)

    @staticmethod
    def _points(data: dict) -> list[str]:
        points = []
        if data["models"]:
            names = ", ".join(m["label"] or m["title"] for m in data["models"][:4])
            more = f" und {len(data['models']) - 4} weitere" if len(data["models"]) > 4 else ""
            points.append(f"{len(data['models'])} neue{'s' if len(data['models']) == 1 else ''} Modell"
                          f"{'' if len(data['models']) == 1 else 'e'}: {names}{more}.")
        for i in data["important"][:3]:
            points.append(f"{i['source']}: {i['kurz'] or i['title']}")
        if data["rest"] and len(points) < 5:
            points.append(f"Dazu {len(data['rest'])} weitere Meldungen aus "
                          f"{len({i['source'] for i in data['rest']})} Quellen.")
        return points[:5]

    # --- building and storing ----------------------------------------------------------------------------------
    async def create(self, user: dict, origin: str = "manuell") -> dict:
        from . import digest_pdf

        until = now()
        since = self.window(user, until, origin)
        data = self.collect(user, since, until)
        prefs = self.radar.prefs(user)
        day = dt.datetime.fromtimestamp(until, self.zone()).date()
        if not data["total"]:
            if origin != "abend":
                raise RadarError("In den letzten 24 Stunden ist nichts Neues dazugekommen – kein Bericht nötig.")
            return {"empty": True, "day": day.isoformat(), "since": since, "until": until}
        data["compare"] = prefs["compare"]
        data["reference"] = benchmarks.builtin(prefs["compare"]) or {
            "name": prefs["compare"], "origin": "keine", "source": "", "date": "", "values": []}
        try:
            async with RadarHttp(self.core.http_transport) as http:
                await asyncio.wait_for(self._extras(data, http), ENRICH_TIMEOUT)
        except Exception:  # noqa: BLE001 – without images or benchmarks the report is still worth sending
            log.exception("KI-Radar: Bilder und Benchmarks für den Abendbericht")
            data["images"] = sum(1 for i in data["items"] if i.get("image"))
        for item in data["items"]:
            if item["benchmarks"]:
                item["comparison"] = benchmarks.compare(item["benchmarks"], data["reference"]["values"])
        data["headline"], data["headline_ai"] = await self.headline(data)
        data["day"] = day
        data["zone"] = str(self.zone())
        data["origin"] = origin
        data["company"] = self.core.get("company_name")
        with servertext.using(servertext.user_language(self.core, user)):  # the report in the user's language
            pdf = await asyncio.to_thread(digest_pdf.render, data)
        name = f"KI-Radar {day.isoformat()}{'' if origin == 'abend' else ' (Vorschau)'}.pdf"
        file_id = secrets.token_urlsafe(12)
        self.core.db.x("INSERT INTO files(id, user_id, name, mime, content, created_at) VALUES(?,?,?,?,?,?)",
                       (file_id, user["id"], name, "application/pdf", pdf, now()))
        headline = " · ".join(data["headline"][:2])[:500]
        digest_id = self.core.db.x(
            "INSERT INTO radar_digests(user_id, file_id, day, origin, since, until, items, models, important, images, "
            "compare, headline, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (user["id"], file_id, day.isoformat(), origin, since, until, data["total"], len(data["models"]),
             len(data["important"]), data.get("images", 0), prefs["compare"], headline, now()))
        return {"empty": False, "id": digest_id, "file_id": file_id, "name": name, "pdf": pdf, "day": day.isoformat(),
                "items": data["total"], "models": len(data["models"]), "important": len(data["important"]),
                "images": data.get("images", 0), "headline": data["headline"], "url": f"/api/files/{file_id}"}

    @staticmethod
    def _day_label(day: str) -> str:
        return dt.date.fromisoformat(day).strftime("%d.%m.%Y")

    def text(self, result: dict) -> str:
        parts = []
        if result["models"]:
            parts.append(f"{result['models']} neue{'s' if result['models'] == 1 else ''} Modell"
                         f"{'' if result['models'] == 1 else 'e'}")
        if result["important"]:
            parts.append(f"{result['important']} wichtige Ankündigung{'' if result['important'] == 1 else 'en'}")
        parts.append(f"{result['items']} Meldung{'' if result['items'] == 1 else 'en'} insgesamt")
        return f"Dein Abendbericht vom {self._day_label(result['day'])} ist da: " + ", ".join(parts) + "."

    async def deliver(self, user: dict, result: dict) -> None:
        if result.get("empty"):
            self.core.notify(user["id"], "KI-Radar: Heute ist nichts Neues dazugekommen – deshalb kein Abendbericht.",
                             "#/radar", title="KI-Radar")
            return
        text = self.text(result)
        telegram = self.core.telegram
        chat = user.get("telegram_chat_id")
        by_telegram = bool(telegram is not None and getattr(telegram, "running", False) and chat)
        self.core.notify(user["id"], text, f"#/radar/berichte?bericht={result['id']}", push=not by_telegram,
                         title="KI-Radar")
        if by_telegram:
            try:
                points = "\n".join(f"• {p}" for p in result["headline"][:5])
                await telegram.send_text(chat, f"KI-Radar: {text}\n\n{points}".strip(), False)
                await telegram.send_document(chat, result["name"], result["pdf"], "application/pdf")
            except Exception:  # noqa: BLE001 – the report is in Ægis anyway
                log.exception("KI-Radar: Abendbericht per Telegram")

    # --- reading -------------------------------------------------------------------------------------------------
    def list(self, user: dict, limit: int = 30) -> list[dict]:
        rows = self.core.db.q(
            "SELECT d.*, f.name AS file_name, length(f.content) AS size FROM radar_digests d LEFT JOIN files f "
            "ON f.id = d.file_id WHERE d.user_id = ? ORDER BY d.created_at DESC LIMIT ?", (user["id"], limit))
        return [{"id": r["id"], "day": r["day"], "origin": r["origin"], "items": r["items"], "models": r["models"],
                 "important": r["important"], "images": r["images"], "compare": r["compare"],
                 "headline": r["headline"], "created_at": r["created_at"], "since": r["since"], "until": r["until"],
                 "name": r["file_name"] or "", "size": r["size"] or 0,
                 "url": f"/api/files/{r['file_id']}" if r["file_id"] and r["file_name"] else ""} for r in rows]

    def delete(self, user: dict, digest_id: int) -> None:
        row = self.core.db.one("SELECT * FROM radar_digests WHERE id = ? AND user_id = ?", (digest_id, user["id"]))
        if not row:
            raise RadarError("Bericht nicht gefunden.")
        with self.core.db.tx():
            self.core.db.x("DELETE FROM radar_digests WHERE id = ?", (digest_id,))
            if row["file_id"]:
                self.core.db.x("DELETE FROM files WHERE id = ? AND user_id = ?", (row["file_id"], user["id"]))
