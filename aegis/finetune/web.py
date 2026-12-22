"""Trainingsdaten aus öffentlichen Webseiten: einzelne Seiten oder ein Bereich einer Website.

Regeln (bewusst streng, weil fremde Server betroffen sind):

* nur ``http(s)`` und nur Adressen im öffentlichen Internet, auch nach Weiterleitungen (Schutz vor SSRF);
* ``robots.txt`` wird beachtet, ebenso ein dort angegebenes ``Crawl-delay`` (höchstens 10 s);
* höflich: eine Seite nach der anderen, mindestens eine Sekunde Pause je Host, eigener User-Agent;
* höchstens 200 Seiten je Lauf, nur Textseiten, keine Anmeldeseiten;
* soziale Netzwerke werden nicht gelesen (deren Nutzungsbedingungen verbieten das automatische Auslesen).

Aus jeder Seite entstehen zwei Dinge: fertige Frage-Antwort-Paare (FAQ-Bereiche, ``<details>``, Definitionslisten,
Überschriften mit Fragezeichen, schema.org ``FAQPage``) und der Haupttext für die normale Beispiel-Erzeugung.
"""
from __future__ import annotations

import asyncio
import html
import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse

from ..radar import net
from ..rag.extract import html_to_text

USER_AGENT = "AegisTraining/1.0 (liest oeffentliche Seiten fuer eigene Trainingsdaten; beachtet robots.txt)"
ROBOTS_AGENT = "AegisTraining"
MAX_PAGES = 200
MIN_DELAY = 1.0
MAX_DELAY = 10.0
MODES = ("seiten", "bereich")
BLOCKED_HOSTS = ("facebook.com", "instagram.com", "x.com", "twitter.com", "linkedin.com", "tiktok.com",
                 "threads.net", "xing.com", "snapchat.com", "pinterest.com", "whatsapp.com", "t.me", "telegram.org")
_SKIP_EXT = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|ico|pdf|zip|gz|mp[34]|mov|avi|webm|woff2?|ttf|css|js|xml|json|"
                       r"docx?|xlsx?|pptx?|exe|dmg|apk)$", re.I)
_SKIP_PATH = re.compile(r"/(?:login|anmelden|signin|sign-in|logout|abmelden|register|registrieren|warenkorb|cart|"
                        r"checkout|kasse|account|konto|wp-admin|wp-login)\b", re.I)
_TRACKING = re.compile(r"(?:^|&)(?:utm_[a-z]+|fbclid|gclid|mc_[a-z]+|ref)=[^&]*", re.I)

Progress = Callable[[dict], Awaitable[None]] | None


class WebError(Exception):
    """Eingabe ungültig (z. B. keine gültige Adresse) – Meldung für die Oberfläche."""


def blocked_reason(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        return "keine gültige Webadresse"
    if any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS):
        return "soziale Netzwerke erlauben kein automatisches Auslesen"
    if _SKIP_PATH.search(parsed.path):
        return "Anmelde- oder Kontoseite"
    return ""


def normalize(url: str) -> str:
    url = urldefrag(url.strip())[0]
    parsed = urlparse(url)
    query = _TRACKING.sub("", parsed.query).strip("&")
    path = parsed.path or "/"
    return parsed._replace(scheme=parsed.scheme.lower(), netloc=parsed.netloc.lower(), path=path, query=query).geturl()


def parse_urls(text: str | list[str]) -> list[str]:
    items = text if isinstance(text, list) else re.split(r"[\s,;]+", text or "")
    out: list[str] = []
    for item in items:
        item = str(item).strip().strip("<>\"'")
        if not item:
            continue
        if not re.match(r"^https?://", item, re.I):
            if "." not in item:
                continue
            item = "https://" + item
        url = normalize(item)
        if url not in out:
            out.append(url)
    return out[:50]


def _scope(url: str) -> tuple[str, str]:
    """Bereich einer Startadresse: gleicher Host, gleicher Pfad-Anfang (Ordner der Startseite)."""
    parsed = urlparse(url)
    path = parsed.path or "/"
    folder = path if path.endswith("/") else path.rsplit("/", 1)[0] + "/"
    return parsed.netloc.lower(), folder


def _in_scope(url: str, scopes: list[tuple[str, str]]) -> bool:
    parsed = urlparse(url)
    return any(parsed.netloc.lower() == host and (parsed.path or "/").startswith(folder) for host, folder in scopes)


# --- Inhalt einer Seite ---------------------------------------------------------------------------------
def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html_to_text(fragment)).strip()


def _faq_jsonld(markup: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for block in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', markup):
        try:
            data = json.loads(html.unescape(block.strip()))
        except ValueError:
            continue
        stack: list[Any] = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                if item.get("@type") == "Question" and isinstance(item.get("acceptedAnswer"), dict):
                    q, a = _text(str(item.get("name", ""))), _text(str(item["acceptedAnswer"].get("text", "")))
                    if q and a:
                        pairs.append((q, a))
                stack.extend(v for v in item.values() if isinstance(v, (list, dict)))
    return pairs


def faq_pairs(markup: str) -> list[tuple[str, str]]:
    """Fertige Frage-Antwort-Paare aus einer Seite (ohne KI)."""
    pairs = _faq_jsonld(markup)
    for summary, body in re.findall(r"(?is)<details[^>]*>\s*<summary[^>]*>(.*?)</summary>(.*?)</details>", markup):
        pairs.append((_text(summary), _text(body)))
    for term, desc in re.findall(r"(?is)<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", markup):
        if "?" in term:
            pairs.append((_text(term), _text(desc)))
    for match in re.finditer(r"(?is)<h[2-5][^>]*>(.*?)</h[2-5]>", markup):
        question = _text(match.group(1))
        if not question.endswith("?") or len(question) > 200:
            continue
        rest = markup[match.end():]
        stop = re.search(r"(?is)<h[1-5][^>]*>|</main>|</article>|<footer", rest)
        answer = _text(rest[:stop.start() if stop else 4000])
        pairs.append((question, answer))
    seen: set[str] = set()
    out = []
    for q, a in pairs:
        key = q.lower()
        if 8 <= len(q) <= 300 and 15 <= len(a) and key not in seen:
            seen.add(key)
            out.append((q, a[:3000]))
    return out[:100]


def main_text(markup: str) -> str:
    """Haupttext ohne Navigation, Kopf- und Fußbereich, Formulare und Cookie-Hinweise."""
    body = markup
    for tag in ("main", "article"):
        found = re.findall(rf"(?is)<{tag}[^>]*>(.*?)</{tag}>", markup)
        if found:
            body = "\n".join(found)
            break
    body = re.sub(r"(?is)<(nav|header|footer|aside|form|button|select|dialog|template|iframe)[^>]*>.*?</\1>", " ", body)
    body = re.sub(r'(?is)<(div|section)[^>]+(?:class|id)="[^"]*(?:cookie|consent|banner|newsletter|share|social|'
                  r'breadcrumb|menu|sidebar)[^"]*"[^>]*>.*?</\1>', " ", body)
    # Überschriften als Markdown behalten, damit split_text Abschnitte erkennt
    body = re.sub(r"(?is)<h([1-4])[^>]*>(.*?)</h\1>", lambda m: f"\n\n{'#' * int(m.group(1))} {_text(m.group(2))}\n\n",
                  body)
    text = html_to_text(body)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line and not _boilerplate(line)).strip()


def _boilerplate(line: str) -> bool:
    low = line.lower()
    return len(line) < 3 or (len(line) < 80 and any(w in low for w in (
        "cookie", "alle rechte vorbehalten", "all rights reserved", "zum inhalt springen", "skip to content",
        "javascript aktivieren", "enable javascript", "newsletter abonnieren")))


def links(markup: str, base: str) -> list[str]:
    out: list[str] = []
    for href in re.findall(r'(?is)<a[^>]+href=["\']([^"\'#][^"\']*)["\']', markup):
        href = html.unescape(href.strip())
        if href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        url = normalize(urljoin(base, href))
        if url not in out and not _SKIP_EXT.search(urlparse(url).path):
            out.append(url)
    return out


def title_of(markup: str) -> str:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", markup) or re.search(r"(?is)<h1[^>]*>(.*?)</h1>", markup)
    return _text(match.group(1))[:200] if match else ""


# --- Abruf ---------------------------------------------------------------------------------------------
class TrainingHttp(net.RadarHttp):
    """Wie der Abruf des KI-Radars (SSRF-Schutz, Größenlimit), aber mit eigenem User-Agent und Crawl-delay."""

    async def __aenter__(self) -> "TrainingHttp":
        await super().__aenter__()
        assert self._client is not None
        self._client.headers["User-Agent"] = USER_AGENT
        self._client.headers["Accept-Language"] = "de, en;q=0.8"
        return self

    async def robots(self, url: str) -> tuple[bool, float]:
        await super().allowed_by_robots(url)  # füllt den gemeinsamen robots.txt-Zwischenspeicher
        parsed = urlparse(url)
        parser = net._ROBOTS.get(f"{parsed.scheme}://{parsed.netloc}", (0, None))[1]
        if parser is None:
            return True, MIN_DELAY
        delay = parser.crawl_delay(ROBOTS_AGENT) or MIN_DELAY
        return parser.can_fetch(ROBOTS_AGENT, url), min(MAX_DELAY, max(MIN_DELAY, float(delay)))


async def scrape(urls: list[str], mode: str = "seiten", max_pages: int = 20, *, transport: Any = None,
                 progress: Progress = None, delay: float | None = None) -> dict:
    """Liest Seiten und liefert ``{"pages": [{url, title, text, faq}], "skipped": [{url, reason}]}``.

    ``mode`` „seiten“: nur die angegebenen Adressen. „bereich“: zusätzlich verlinkte Seiten im selben Ordner derselben
    Website (Breitensuche), bis ``max_pages`` erreicht ist."""
    if mode not in MODES:
        raise WebError("Bereich ist „seiten“ oder „bereich“.")
    start = parse_urls(urls)
    if not start:
        raise WebError("Bitte mindestens eine Webadresse angeben, z. B. https://www.beispiel.de/faq")
    limit = max(1, min(int(max_pages or 20), MAX_PAGES))
    if mode == "seiten":
        limit = min(limit, len(start))
    scopes = [_scope(u) for u in start]
    queue = list(start)
    seen = set(start)
    pages: list[dict] = []
    skipped: list[dict] = []
    last_hit: dict[str, float] = {}
    async with TrainingHttp(transport) as http:
        while queue and len(pages) < limit:
            url = queue.pop(0)
            reason = blocked_reason(url)
            if reason:
                skipped.append({"url": url, "reason": reason})
                continue
            try:
                allowed, wait = await http.robots(url)
            except net.RadarError as exc:
                skipped.append({"url": url, "reason": str(exc)})
                continue
            if not allowed:
                skipped.append({"url": url, "reason": "robots.txt verbietet das Auslesen"})
                continue
            host = urlparse(url).netloc
            pause = (delay if delay is not None else wait) - (time.monotonic() - last_hit.get(host, 0))
            if pause > 0:
                await asyncio.sleep(pause)
            last_hit[host] = time.monotonic()
            try:
                page = await http.get(url)
            except (net.RadarError, net.NotModified) as exc:
                skipped.append({"url": url, "reason": str(exc) or "keine Antwort"})
                continue
            kind = page.headers.get("content-type", "")
            markup = page.text
            if "html" not in kind and "<html" not in markup[:2000].lower():
                if "text/plain" in kind:
                    pages.append({"url": page.url, "title": urlparse(page.url).path.rsplit("/", 1)[-1] or host,
                                  "text": markup[:200_000], "faq": []})
                else:
                    skipped.append({"url": url, "reason": "keine Textseite"})
                continue
            text = main_text(markup)
            faq = faq_pairs(markup)
            if len(text) < 120 and not faq:
                skipped.append({"url": page.url, "reason": "kaum Text auf der Seite"})
            else:
                pages.append({"url": page.url, "title": title_of(markup) or host, "text": text[:200_000],
                              "faq": [{"q": q, "a": a} for q, a in faq]})
            if mode == "bereich":
                for link in links(markup, page.url):
                    if link not in seen and _in_scope(link, scopes):
                        seen.add(link)
                        queue.append(link)
            if progress:
                await progress({"pages": len(pages), "skipped": len(skipped), "limit": limit,
                                "current": page.url, "queued": len(queue)})
    return {"pages": pages, "skipped": skipped[:200]}
