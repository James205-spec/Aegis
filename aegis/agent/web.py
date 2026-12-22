"""Websuche über austauschbare Suchdienste.

Welcher Dienst verwendet wird, legen Administratoren unter Einstellungen → Websuche
fest. Die Treffer werden wie Fundstellen aus dem Firmenwissen als nummerierte
Quellen mit Link geführt.
"""
from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from ..core import Core

SEARCH_LABELS = {
    "duckduckgo": "DuckDuckGo (ohne API-Key)",
    "brave": "Brave Search API",
    "tavily": "Tavily",
    "searxng": "SearXNG (eigene Instanz)",
    "aus": "Aus",
}


class SearchError(Exception):
    pass


def search_ready(core: Core) -> str:
    """Leerer Text, wenn die Websuche nutzbar ist – sonst der Grund, warum nicht."""
    provider = core.get("search_provider")
    if provider == "aus":
        return "Die Websuche ist ausgeschaltet (Einstellungen → Websuche)."
    if provider in ("brave", "tavily") and not core.get("search_api_key"):
        return f"Für {SEARCH_LABELS[provider]} fehlt der API-Key (Einstellungen → Websuche)."
    if provider == "searxng" and not core.get("search_base_url"):
        return "Für SearXNG fehlt die Adresse der Instanz (Einstellungen → Websuche)."
    return ""


def _strip(markup: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", markup or ""))).strip()


def _item(title: str, url: str, snippet: str) -> dict | None:
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        return None
    return {"title": _strip(title)[:200] or urlparse(url).hostname or url, "url": url,
            "snippet": _strip(snippet)[:500]}


def parse_duckduckgo(markup: str) -> list[dict]:
    """Liest die Treffer aus der HTML-Ergebnisseite von DuckDuckGo."""
    out = []
    links = re.findall(r'(?is)<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', markup)
    snippets = re.findall(r'(?is)<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', markup)
    for index, (href, title) in enumerate(links):
        href = html.unescape(href)
        if href.startswith("//"):
            href = "https:" + href
        parsed = urlparse(href)
        if parsed.hostname and parsed.hostname.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
            target = parse_qs(parsed.query).get("uddg", [""])[0]
            href = unquote(target) if target else href
        if "duckduckgo.com/y.js" in href:  # Anzeigen überspringen
            continue
        item = _item(title, href, snippets[index] if index < len(snippets) else "")
        if item:
            out.append(item)
    return out


async def search_web(core: Core, query: str, limit: int = 5) -> list[dict]:
    """Liefert Treffer als ``{"title", "url", "snippet"}``. Wirft ``SearchError``."""
    reason = search_ready(core)
    if reason:
        raise SearchError(reason)
    provider = core.get("search_provider")
    key = core.get("search_api_key")
    try:
        async with httpx.AsyncClient(timeout=20, transport=core.http_transport, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; Aegis-Agent/1.0)"}) as client:
            if provider == "brave":
                response = await client.get("https://api.search.brave.com/res/v1/web/search",
                                            params={"q": query, "count": limit},
                                            headers={"X-Subscription-Token": key, "Accept": "application/json"})
                _check(response, "Brave Search")
                raw = [(r.get("title"), r.get("url"), r.get("description"))
                       for r in (response.json().get("web") or {}).get("results", [])]
            elif provider == "tavily":
                response = await client.post("https://api.tavily.com/search",
                                             json={"query": query, "max_results": limit},
                                             headers={"Authorization": f"Bearer {key}"})
                _check(response, "Tavily")
                raw = [(r.get("title"), r.get("url"), r.get("content")) for r in response.json().get("results", [])]
            elif provider == "searxng":
                base = core.get("search_base_url").rstrip("/")
                response = await client.get(f"{base}/search", params={"q": query, "format": "json"})
                _check(response, "SearXNG")
                raw = [(r.get("title"), r.get("url"), r.get("content")) for r in response.json().get("results", [])]
            else:
                response = await client.get("https://html.duckduckgo.com/html/", params={"q": query, "kl": "de-de"})
                _check(response, "DuckDuckGo")
                return parse_duckduckgo(response.text)[:limit]
    except httpx.HTTPError as exc:
        raise SearchError(f"Der Suchdienst ist nicht erreichbar ({exc.__class__.__name__}).") from exc
    except ValueError as exc:
        raise SearchError("Der Suchdienst hat eine unerwartete Antwort geliefert.") from exc
    items = [_item(title or "", url or "", snippet or "") for title, url, snippet in raw]
    return [item for item in items if item][:limit]


def _check(response: httpx.Response, label: str) -> None:
    if response.status_code in (401, 403):
        raise SearchError(f"{label}: Der API-Key wurde abgelehnt ({response.status_code}).")
    if response.status_code == 429:
        raise SearchError(f"{label}: Anfragelimit erreicht. Bitte später erneut versuchen.")
    if response.status_code >= 400:
        raise SearchError(f"{label} antwortet mit Status {response.status_code}.")
