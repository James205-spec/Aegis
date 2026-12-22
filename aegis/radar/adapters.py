"""Leser je Quellenart: holen den aktuellen Stand einer Quelle und liefern ihre Einträge.

Jeder Leser bekommt die Quelle (Zeile aus ``radar_sources``) und ihren Merkzettel (``cursor``: ETag, zuletzt
gesehene Kennung …) und liefert eine Liste von ``Entry``. Was davon neu ist, entscheidet ``service.ingest``.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import re
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

from .net import NotModified, RadarError, RadarHttp

GITHUB_API = "https://api.github.com"
HF_API = "https://huggingface.co/api/models"
X_API = "https://api.x.com/2"
GRAPH_API = "https://graph.facebook.com/v25.0"
BSKY_API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
HN_API = "https://hn.algolia.com/api/v1/search_by_date"
HANDLE = re.compile(r"^[A-Za-z0-9_.]{1,30}$")
# Woran ein KI-Thema in Überschriften zu erkennen ist (Hacker News, GitHub-Trends)
AI_WORDS = re.compile(
    r"\b(ai|a\.i\.|llms?|gpt[\w.-]*|chatgpt|openai|anthropic|claude|gemini|deepmind|mistral|llama|grok|deepseek|qwen|"
    r"hugging ?face|transformers?|diffusion|agents?|agentic|mcp|rag|embeddings?|fine-?tun\w*|inference|"
    r"language models?|neural|machine learning|copilot|ollama|vllm|multimodal|text-to-\w+|reasoning model)\b", re.I)


class MissingKey(RadarError):
    """Für diese Quelle fehlt der Schlüssel in den Einstellungen – sie ruht, das ist kein Fehler."""


@dataclass
class Entry:
    ext_id: str
    title: str
    url: str = ""
    summary: str = ""
    published: float | None = None
    kind: str = ""  # leer = aus der Quellenart
    provider: str = ""
    meta: dict = field(default_factory=dict)


@dataclass
class Result:
    entries: list[Entry]
    cost: int = 0  # gelesene Beiträge (X rechnet je Beitrag ab)


# --- Hilfen ----------------------------------------------------------------------------------
def clean(text: str, limit: int = 400) -> str:
    """HTML raus, Leerraum zusammenziehen, kürzen."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text or "", flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def parse_time(value) -> float | None:
    """Zeitangaben aus Feeds und APIs (RFC 822, ISO 8601, Unix-Sekunden) als Unix-Zeit."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        stamp = float(value)
        if stamp > 1e12:
            stamp /= 1000
        return stamp if 946684800 < stamp < time.time() + 86400 else None  # 2000 … morgen
    text = str(value).strip()
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    stamp = parsed.timestamp()
    return stamp if 946684800 < stamp < time.time() + 86400 else None


def _conditional(cursor: dict) -> dict:
    return {"etag": cursor.get("etag", ""), "modified": cursor.get("modified", "")}


def _remember(cursor: dict, page) -> None:
    cursor["etag"] = page.headers.get("etag", "")
    cursor["modified"] = page.headers.get("last-modified", "")


def _key(core, name: str, label: str) -> str:
    value = core.get(name) if name else ""
    if name and not value:
        raise MissingKey(f"{label} fehlt (Einstellungen → Schlüssel & Zugänge).")
    return value


# --- Modell-Listen ---------------------------------------------------------------------------
async def models(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    api = config.get("api", "openai")
    key = _key(core, config.get("key", ""), "Der API-Schlüssel")
    headers = {"Accept": "application/json"}
    if api == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif api == "google":
        headers["x-goog-api-key"] = key
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    page = await http.get(source["target"], headers=headers, **_conditional(cursor))
    _remember(cursor, page)
    data = page.json()
    rows = data.get("models") if api == "google" else data.get("data")
    if not isinstance(rows, list) or not rows:
        raise RadarError("Die Modell-Liste ist leer oder hat ein unerwartetes Format.")
    entries: dict[str, Entry] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ident = str(row.get("name") if api == "google" else row.get("id") or "").removeprefix("models/")
        ident = ident.split(":")[0].strip()  # OpenRouter-Varianten wie „:free“ sind kein neues Modell
        if not ident or ident in entries or len(ident) > 160:
            continue
        label = str(row.get("displayName") or row.get("display_name") or row.get("name") or "")
        label = "" if api == "google" and label.startswith("models/") else label
        entries[ident] = Entry(
            ext_id=ident, title=ident, summary=clean(str(row.get("description") or ""), 300),
            published=parse_time(row.get("created") or row.get("created_at")),
            url=f"https://openrouter.ai/{ident}" if api == "openrouter" else "",
            meta={k: v for k, v in {"label": label if label and label != ident else "",
                                    "context": row.get("context_length") or row.get("inputTokenLimit")}.items() if v})
    return Result(list(entries.values()))


# --- Hugging Face ----------------------------------------------------------------------------
async def hf(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    if config.get("trending"):
        url = f"{HF_API}?sort=trendingScore&direction=-1&limit=30"
    else:
        url = f"{HF_API}?author={quote(source['target'])}&sort=createdAt&direction=-1&limit=30"
    page = await http.get(url, headers={"Accept": "application/json"}, **_conditional(cursor))
    _remember(cursor, page)
    rows = page.json()
    if not isinstance(rows, list):
        raise RadarError("Hugging Face liefert ein unerwartetes Format.")
    entries = []
    for row in rows:
        ident = str(row.get("id") or row.get("modelId") or "")
        if "/" not in ident:
            continue
        task = str(row.get("pipeline_tag") or "")
        entries.append(Entry(ext_id=ident, title=ident, url=f"https://huggingface.co/{ident}", kind="modell",
                             summary=("Im Trend auf Hugging Face. " if config.get("trending") else "") + (
                                 f"Aufgabe: {task}." if task else ""),
                             published=parse_time(row.get("createdAt")),
                             meta={k: v for k, v in {"likes": row.get("likes"), "downloads": row.get("downloads"),
                                                     "task": task}.items() if v}))
    return Result(entries)


# --- GitHub ----------------------------------------------------------------------------------
def _github_headers(core) -> dict:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = core.get("radar_github_token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _repo_entry(row: dict) -> Entry | None:
    name = str(row.get("full_name") or "")
    if not name or row.get("fork") or row.get("archived"):
        return None
    return Entry(ext_id=name, title=name, url=str(row.get("html_url") or f"https://github.com/{name}"), kind="repo",
                 summary=clean(str(row.get("description") or ""), 300), published=parse_time(row.get("created_at")),
                 meta={k: v for k, v in {"stars": row.get("stargazers_count"), "language": row.get("language"),
                                         "topics": (row.get("topics") or [])[:6]}.items() if v})


async def github_org(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    url = f"{GITHUB_API}/users/{quote(source['target'])}/repos?sort=created&direction=desc&per_page=20&type=owner"
    page = await http.get(url, headers=_github_headers(core), **_conditional(cursor))
    _remember(cursor, page)
    rows = page.json()
    if not isinstance(rows, list):
        raise RadarError("GitHub liefert ein unerwartetes Format.")
    return Result([e for e in map(_repo_entry, rows) if e])


async def github_search(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=int(config.get("days", 7)))).strftime("%Y-%m-%d")
    query = f"{source['target']} created:>{since} stars:>={int(config.get('min_stars', 300))}"
    url = f"{GITHUB_API}/search/repositories?q={quote(query)}&sort=stars&order=desc&per_page=40"
    page = await http.get(url, headers=_github_headers(core))
    rows = page.json().get("items")
    if not isinstance(rows, list):
        raise RadarError("GitHub liefert ein unerwartetes Format.")
    entries = []
    for row in rows:
        entry = _repo_entry(row)
        # Gekaufte Sterne auf leeren Repos sind häufig: Beschreibung mit KI-Bezug ist Pflicht
        if entry and entry.summary and AI_WORDS.search(f"{entry.title} {entry.summary} {' '.join(row.get('topics') or [])}"):
            entries.append(entry)
    return Result(entries)


async def release(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    result = await _feed_from(http, f"https://github.com/{source['target']}/releases.atom", cursor)
    repo = source["target"]
    for entry in result.entries:
        entry.kind = "release"
        entry.title = entry.title if repo.split("/")[-1].lower() in entry.title.lower() else f"{repo} {entry.title}"
    return result


# --- Feeds (RSS, Atom, RDF) --------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_feed(text: str, base: str) -> list[Entry]:
    if "<!ENTITY" in text[:4000].upper():  # keine eigenen Entitäten (XML-Bomben)
        raise RadarError("Der Feed enthält unzulässige XML-Entitäten.")
    try:
        root = ElementTree.fromstring(text.encode("utf-8"))
    except ElementTree.ParseError as exc:
        raise RadarError("Das ist kein lesbarer RSS- oder Atom-Feed.") from exc
    items = [node for node in root.iter() if _local(node.tag) in ("item", "entry")]
    if _local(root.tag) not in ("rss", "feed", "rdf"):
        raise RadarError("Das ist kein RSS- oder Atom-Feed.")
    entries = []
    for node in items[:60]:
        fields: dict[str, str] = {}
        link = ""
        image = ""
        for child in node:
            name = _local(child.tag)
            if not image and name in ("content", "thumbnail", "enclosure") and child.get("url") and (
                    name == "thumbnail" or (child.get("medium") or child.get("type") or "").startswith("image")
                    or re.search(r"\.(jpe?g|png|webp)(\?|$)", child.get("url", ""), re.I)):
                image = child.get("url", "")  # media:content, media:thumbnail, enclosure (image of the post)
            if name == "link":
                href = child.get("href")
                if href and child.get("rel", "alternate") == "alternate":
                    link = link or href
                elif not href and (child.text or "").strip():
                    link = link or child.text.strip()
            elif name not in fields and (child.text or "").strip():
                fields[name] = child.text.strip()
            elif name in ("content", "summary") and name not in fields:
                fields[name] = "".join(child.itertext()).strip()
        link = urljoin(base, link) if link else ""
        if not image:
            html_body = fields.get("encoded") or fields.get("description") or fields.get("content") or ""
            found = re.search(r"<img[^>]+src=[\"']([^\"']+)", html_body, re.I)
            image = found.group(1) if found else ""
        image = urljoin(link or base, image) if image else ""
        ident = fields.get("guid") or fields.get("id") or link
        title = clean(fields.get("title", ""), 240)
        if not ident or not title:
            continue
        entries.append(Entry(
            ext_id=ident[:400], title=title, url=link if link.startswith("http") else "",
            summary=clean(fields.get("description") or fields.get("summary") or fields.get("encoded")
                          or fields.get("content") or "", 400),
            published=parse_time(fields.get("pubdate") or fields.get("published") or fields.get("updated")
                                 or fields.get("date")),
            meta={**({"author": clean(fields.get("creator") or fields.get("author") or "", 80)} if
                     fields.get("creator") or fields.get("author") else {}),
                  **({"image": image[:600]} if image.startswith("https://") else {})}))
    return entries


async def _feed_from(http: RadarHttp, url: str, cursor: dict) -> Result:
    page = await http.get(url, headers={"Accept": "application/atom+xml, application/rss+xml, application/xml;q=0.9, "
                                                  "text/xml;q=0.8, */*;q=0.5"}, **_conditional(cursor))
    _remember(cursor, page)
    return Result(parse_feed(page.text, page.url))


async def feed(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    return await _feed_from(http, source["target"], cursor)


# --- Webseiten ohne Feed -----------------------------------------------------------------------
class _Outline(HTMLParser):
    """Sammelt Links (mit Linktext) und sichtbare Textzeilen samt der Überschrift, unter der sie stehen."""

    SKIP = {"script", "style", "noscript", "svg", "template", "nav", "footer", "form", "select", "button"}
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "div", "section", "article", "tr", "br", "ul", "ol", "td",
             "header", "main", "time", "span"}
    HEADINGS = {"h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str, str]] = []  # (Adresse, Linktext, Überschrift im Link)
        self._anchor_heading = ""
        self.lines: list[tuple[str, str]] = []  # (Überschrift, Zeile)
        self._skip = 0
        self._href: str | None = None
        self._anchor: list[str] = []
        self._buffer: list[str] = []
        self._heading = ""
        self._in_heading = False
        self.feeds: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "link" and "alternate" in (attributes.get("rel") or "") and re.search(
                r"(rss|atom)\+xml", attributes.get("type") or "") and attributes.get("href"):
            self.feeds.append(attributes["href"])
        if tag in self.SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "a" and attributes.get("href"):
            self._href, self._anchor, self._anchor_heading = attributes["href"], [], ""
        if tag in self.BLOCK and tag != "span":
            self._flush()
        if tag in self.HEADINGS:
            self._in_heading = True

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "a" and self._href is not None:
            self.links.append((self._href, re.sub(r"\s+", " ", " ".join(self._anchor)).strip(), self._anchor_heading))
            self._href = None
        if tag in self.HEADINGS:
            text = re.sub(r"\s+", " ", " ".join(self._buffer)).strip()
            if text:
                self._heading = text[:160]
                if self._href is not None:
                    self._anchor_heading = text[:200]
            self._in_heading = False
        if tag in self.BLOCK and tag != "span":
            self._flush()

    def handle_data(self, data):
        if self._skip or not data.strip():
            return
        if self._href is not None:
            self._anchor.append(data.strip())
        self._buffer.append(data.strip())

    def _flush(self):
        text = re.sub(r"\s+", " ", " ".join(self._buffer)).strip()
        self._buffer = []
        if len(text) >= 25 and not self._in_heading:
            self.lines.append((self._heading, text))

    def close(self):
        super().close()
        self._flush()


def outline(text: str) -> _Outline:
    parser = _Outline()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:  # noqa: BLE001 – kaputtes HTML
        raise RadarError("Die Seite lässt sich nicht lesen.") from exc
    return parser


def _canonical(url: str) -> str:
    parsed = urlparse(url)
    return urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/") or "/", "", "", ""))


def _line_hash(line: str) -> str:
    return hashlib.sha1(re.sub(r"\W+", "", line.lower()).encode()).hexdigest()[:12]


async def page(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    url = source["target"]
    if not await http.allowed_by_robots(url):
        raise RadarError("Die Seite untersagt automatische Abrufe (robots.txt) – Ægis liest sie nicht.")
    got = await http.get(url, headers={"Accept": "text/html,application/xhtml+xml"}, **_conditional(cursor))
    _remember(cursor, got)
    doc = outline(got.text)
    if config.get("mode") == "text":
        return _page_text(doc, got.url, cursor)
    host = urlparse(got.url).hostname
    match = config.get("match") or (urlparse(url).path.rstrip("/") + "/")
    own = _canonical(got.url)
    seen: dict[str, Entry] = {}
    for href, label, heading in doc.links:
        target = _canonical(urljoin(got.url, href))
        parsed = urlparse(target)
        if parsed.hostname != host or target == own or not parsed.path.startswith(match) or parsed.path == match.rstrip("/"):
            continue
        if re.search(r"/(page|tag|tags|category|author)/|\.(png|jpe?g|svg|pdf|zip)$", parsed.path, re.I):
            continue
        slug = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        title = heading or (clean(label, 200) if len(label) >= 8 else "")
        entry = seen.setdefault(target, Entry(ext_id=target, title="", url=target))
        # Karten verlinken oft mehrfach: Überschrift als Titel, der längere Text als Anriss
        if heading:
            entry.title, entry.meta["heading"] = heading, True
        elif title and not entry.meta.get("heading"):
            if not entry.title or len(title) < len(entry.title):
                entry.summary, entry.title = entry.summary or (entry.title if len(entry.title) > len(title) else ""), title
        if label and label != entry.title and len(label) > len(entry.summary) and len(label) > 30:
            entry.summary = clean(label, 400)
        if not entry.title:
            entry.title = slug.replace("-", " ").replace("_", " ").strip().capitalize()
    for entry in seen.values():
        entry.meta.pop("heading", None)
        if entry.summary.startswith(entry.title):
            entry.summary = entry.summary[len(entry.title):].strip(" –-:·")
        if len(entry.summary) < 30:
            entry.summary = ""
    seen = {k: v for k, v in seen.items() if len(v.title) >= 4}
    if not seen:
        raise RadarError("Auf der Seite wurden keine Beiträge gefunden (wird sie erst im Browser aufgebaut?).")
    return Result(list(seen.values()))


def _page_text(doc: _Outline, url: str, cursor: dict) -> Result:
    """Changelog-Seiten: Neu ist, was an Textzeilen dazugekommen ist. Je Abruf ein Eintrag."""
    if len(doc.lines) < 3:
        raise RadarError("Die Seite enthält kaum Text (wird sie erst im Browser aufgebaut?).")
    known = set(cursor.get("lines") or [])
    hashes = [(_line_hash(line), heading, line) for heading, line in doc.lines]
    fresh = [(h, heading, line) for h, heading, line in hashes if h not in known]
    cursor["lines"] = [h for h, _, _ in hashes][:6000]
    # Erster Abruf oder Umbau der Seite: neuen Stand merken, nichts melden
    if not known or not fresh or (len(fresh) > 30 and len(fresh) > len(hashes) * 0.5):
        return Result([])
    heading, first = fresh[0][1], fresh[0][2]
    title = heading if heading and heading.lower() not in first.lower() else clean(first, 160)
    summary = clean(" · ".join(line for _, _, line in fresh[:4]), 500)
    return Result([Entry(ext_id=f"text:{fresh[0][0]}", title=title, url=url, summary=summary,
                         published=time.time())])


# --- Hacker News -------------------------------------------------------------------------------
async def hn(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    points = int(source["target"]) if str(source["target"]).isdigit() else 200
    since = int(time.time() - 3 * 86400)
    url = f"{HN_API}?tags=story&hitsPerPage=100&numericFilters=points%3E{points},created_at_i%3E{since}"
    data = (await http.get(url, headers={"Accept": "application/json"})).json()
    entries = []
    for hit in data.get("hits") or []:
        title = clean(str(hit.get("title") or ""), 240)
        if not title or not AI_WORDS.search(title):
            continue
        ident = str(hit.get("objectID") or "")
        discussion = f"https://news.ycombinator.com/item?id={ident}"
        entries.append(Entry(ext_id=ident, title=title, url=str(hit.get("url") or discussion),
                             published=parse_time(hit.get("created_at_i")),
                             meta={"points": hit.get("points"), "comments": hit.get("num_comments"),
                                   "discussion": discussion}))
    return Result(entries)


# --- Bluesky (offene, öffentliche API) -----------------------------------------------------------
async def bluesky(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    handle = source["target"].lstrip("@")
    data = (await http.get(f"{BSKY_API}?actor={quote(handle)}&limit=20&filter=posts_no_replies",
                           headers={"Accept": "application/json"})).json()
    entries = []
    for row in data.get("feed") or []:
        post = row.get("post") or {}
        if row.get("reason") or not post.get("uri"):  # geteilte Beiträge anderer überspringen
            continue
        text = clean(str((post.get("record") or {}).get("text") or ""), 500)
        if not text:
            continue
        entries.append(Entry(ext_id=post["uri"], title=text[:140], summary=text if len(text) > 140 else "",
                             url=f"https://bsky.app/profile/{handle}/post/{post['uri'].rsplit('/', 1)[-1]}", kind="post",
                             published=parse_time((post.get("record") or {}).get("createdAt")),
                             meta={"likes": post.get("likeCount")} if post.get("likeCount") else {}))
    return Result(entries)


# --- X: ausschließlich über die offizielle API ---------------------------------------------------
async def x(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    token = _key(core, "radar_x_bearer_token", "Der Bearer-Token der X-API")
    handle = source["target"].lstrip("@")
    if not HANDLE.match(handle):
        raise RadarError("Ungültiger X-Name.")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    cost = 0
    if not cursor.get("user_id"):
        data = (await http.get(f"{X_API}/users/by/username/{handle}", headers=headers)).json()
        user_id = str((data.get("data") or {}).get("id") or "")
        if not user_id:
            raise RadarError(f"X kennt das Profil @{handle} nicht.")
        cursor["user_id"] = user_id
        cost += 1
    url = (f"{X_API}/users/{cursor['user_id']}/tweets?max_results=5&exclude=retweets,replies"
           "&tweet.fields=created_at,public_metrics")
    if cursor.get("since_id"):
        url += f"&since_id={cursor['since_id']}"
    data = (await http.get(url, headers=headers)).json()
    rows = data.get("data") or []
    entries = []
    for row in rows:
        ident, text = str(row.get("id") or ""), clean(str(row.get("text") or ""), 600)
        if not ident or not text:
            continue
        metrics = row.get("public_metrics") or {}
        entries.append(Entry(ext_id=ident, title=text[:140], summary=text if len(text) > 140 else "", kind="post",
                             url=f"https://x.com/{handle}/status/{ident}", published=parse_time(row.get("created_at")),
                             meta={k: v for k, v in {"likes": metrics.get("like_count"),
                                                     "reposts": metrics.get("retweet_count")}.items() if v}))
    newest = (data.get("meta") or {}).get("newest_id") or max((e.ext_id for e in entries), key=int, default="")
    if newest:
        cursor["since_id"] = str(newest)
    return Result(entries, cost + len(rows))


# --- Instagram: ausschließlich über die offizielle API (Business Discovery) --------------------------
async def instagram(http: RadarHttp, core, source: dict, config: dict, cursor: dict) -> Result:
    token = _key(core, "radar_instagram_token", "Der Zugangsschlüssel der Instagram-API")
    own = core.get("radar_instagram_user_id").strip()
    if not own.isdigit():
        raise MissingKey("Die Kennung Ihres eigenen Instagram-Kontos fehlt (Einstellungen → Schlüssel & Zugänge).")
    handle = source["target"].lstrip("@").lower()
    if not HANDLE.match(handle):
        raise RadarError("Ungültiger Instagram-Name.")
    fields = f"business_discovery.username({handle}){{media.limit(8){{id,caption,permalink,timestamp,media_type}}}}"
    got = await http.get(f"{GRAPH_API}/{own}?fields={quote(fields, safe='(){},.')}",
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, ok=(200, 400))
    data = got.json()
    if got.status != 200 or "error" in data:
        error = data.get("error") or {}
        if error.get("code") == 190:
            raise RadarError("Der Zugangsschlüssel der Instagram-API ist abgelaufen oder ungültig. Bitte unter "
                             "Einstellungen → Schlüssel & Zugänge erneuern.")
        raise RadarError(f"Instagram: {clean(str(error.get('message') or 'Abruf abgelehnt'), 200)} – nur Business- "
                         "und Creator-Profile sind abrufbar.")
    media = (((data.get("business_discovery") or {}).get("media") or {}).get("data")) or []
    entries = []
    for row in media:
        ident = str(row.get("id") or "")
        text = clean(str(row.get("caption") or ""), 600) or "Neuer Beitrag ohne Text"
        if ident:
            entries.append(Entry(ext_id=ident, title=text[:140], summary=text if len(text) > 140 else "", kind="post",
                                 url=str(row.get("permalink") or f"https://www.instagram.com/{handle}/"),
                                 published=parse_time(row.get("timestamp")),
                                 meta={"media": str(row.get("media_type") or "").lower()}))
    return Result(entries)


ADAPTERS = {"models": models, "hf": hf, "github_org": github_org, "github_search": github_search, "release": release,
            "feed": feed, "page": page, "hn": hn, "bluesky": bluesky, "x": x, "instagram": instagram}

__all__ = ["ADAPTERS", "Entry", "MissingKey", "NotModified", "Result", "clean", "outline", "parse_feed", "parse_time"]
