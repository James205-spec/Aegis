"""Nachgestellte Quellen für das KI-Radar (Tests und Browser-Test) – ohne Internet.

``World`` hält den Stand aller Quellen; Tests ändern ihn (neues Modell, neuer Blogbeitrag …) und prüfen, was das
Radar daraus macht. Alle Modell- und Beitragsnamen sind erfunden („Demo“).
"""
from __future__ import annotations

import json
import time
from email.utils import formatdate
from urllib.parse import parse_qs, unquote

import httpx

OPENAI_KEY = "sk-test-openai"
X_TOKEN = "x-test-bearer"
IG_TOKEN = "ig-test-token"
IG_USER = "17841400000000001"
GITHUB_TOKEN = "ghp_testtoken"


def _ago(hours: float) -> float:
    return time.time() - hours * 3600


class World:
    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.openrouter = [
            {"id": "openai/gpt-demo-5", "name": "OpenAI: GPT Demo 5", "created": _ago(24 * 40), "context_length": 400000,
             "description": "Demo flagship model."},
            {"id": "anthropic/claude-demo-4", "name": "Anthropic: Claude Demo 4", "created": _ago(24 * 9),
             "context_length": 200000, "description": "Demo model for long documents."},
            {"id": "mistralai/mistral-demo-large", "name": "Mistral: Demo Large", "created": _ago(24 * 5),
             "description": "Demo model hosted in the EU."},
            {"id": "mistralai/mistral-demo-large:free", "name": "Mistral: Demo Large (free)", "created": _ago(24 * 5)},
            {"id": "google/gemini-demo-3-pro", "name": "Google: Gemini Demo 3 Pro", "created": _ago(24 * 2)},
        ]
        self.openai = [{"id": "gpt-demo-5", "created": _ago(24 * 40)}, {"id": "gpt-demo-5-mini", "created": _ago(24 * 40)}]
        self.hf: dict[str, list[dict]] = {
            "meta-llama": [{"id": "meta-llama/Llama-Demo-4-70B", "createdAt": _iso(_ago(24 * 6)), "pipeline_tag":
                            "text-generation", "likes": 1210, "downloads": 88000}],
            "mistralai": [{"id": "mistralai/Voxtral-Demo-Mini", "createdAt": _iso(_ago(24 * 3)), "pipeline_tag":
                           "automatic-speech-recognition", "likes": 310}],
        }
        self.hf_trending = [{"id": "demo-labs/tiny-reasoner", "createdAt": _iso(_ago(24 * 80)), "likes": 4200,
                             "pipeline_tag": "text-generation"}]
        self.repos: dict[str, list[dict]] = {
            "openai": [_repo("openai/demo-agents-sdk", "Demo SDK for building agents", 5200, _ago(24 * 4))],
            "anthropics": [_repo("anthropics/demo-skills", "Demo skills for Claude", 2100, _ago(24 * 8))],
        }
        self.trending = [
            _repo("demo-labs/open-operator", "Open-source agent that operates a browser with an LLM", 4100, _ago(24 * 3)),
            _repo("example-dev/promptkit", "Tiny toolkit for LLM prompt tests", 640, _ago(24 * 2)),
            _repo("spam-farm/free-coins", "", 9000, _ago(24)),  # gekaufte Sterne, keine Beschreibung
        ]
        self.releases: dict[str, list[dict]] = {
            "ollama/ollama": [{"id": "tag:github.com,2008:Repository/1/v0.99.0", "title": "v0.99.0",
                               "url": "https://github.com/ollama/ollama/releases/tag/v0.99.0", "at": _ago(24 * 2),
                               "text": "Bug fixes and faster model loading."}],
        }
        self.feeds: dict[str, list[dict]] = {
            "https://openai.com/news/rss.xml": [
                {"id": "https://openai.com/news/demo-safety-update", "title": "Demo: Our approach to evaluations",
                 "at": _ago(24 * 3), "text": "How we test models before release."}],
            "https://deepmind.google/blog/rss.xml": [
                {"id": "https://deepmind.google/blog/demo-weather", "title": "Demo: Forecasting weather with AI",
                 "at": _ago(24 * 5), "text": "A research update."}],
            "https://the-decoder.com/feed/": [
                {"id": "https://the-decoder.com/demo-chips", "title": "Demo: Chip makers expand capacity",
                 "at": _ago(30), "text": "Industry news."}],
        }
        self.pages: dict[str, str] = {
            "https://www.anthropic.com/news": _news_page([("/news/demo-economic-index", "Demo: Economic Index report"),
                                                           ("/news/demo-office-tokyo", "Demo: A new office in Tokyo"),
                                                           ("/news/demo-policy", "Demo: Updates to our usage policy")]),
            "https://ai.google.dev/gemini-api/docs/changelog": _text_page("Release notes", [
                ("November 3", ["Demo: The batch endpoint now accepts larger files for all tiers.",
                                "Demo: Deprecated the legacy embedding model, see migration guide."]),
                ("October 21", ["Demo: Added structured outputs to the live API for preview models."])]),
        }
        self.robots: dict[str, str] = {}
        self.hn = [{"objectID": "4242", "title": "Show HN: A demo LLM that runs on a calculator", "points": 412,
                    "num_comments": 180, "url": "https://example.org/calculator-llm", "created_at_i": int(_ago(20))},
                   {"objectID": "4243", "title": "Why sourdough needs patience", "points": 390, "num_comments": 77,
                    "url": "https://example.org/bread", "created_at_i": int(_ago(22))}]
        self.x_users = {"openai": "1001", "anthropicai": "1002", "demo_lab": "1009"}
        self.x_posts: dict[str, list[dict]] = {
            "1001": [{"id": "9000000001", "text": "Demo: Thanks to everyone who joined DevDay.", "created_at": _iso(_ago(30))}],
        }
        self.instagram: dict[str, list[dict]] = {
            "openai": [{"id": "1790001", "caption": "Demo: Behind the scenes at our research lab.",
                        "permalink": "https://www.instagram.com/p/DEMO1/", "timestamp": _iso(_ago(50)),
                        "media_type": "IMAGE"}],
        }
        self.bluesky: dict[str, list[dict]] = {}
        self.binary: dict[str, tuple[bytes, str]] = {}  # Adresse → (Inhalt, Content-Type), z. B. Vorschaubilder
        self.fail: dict[str, int] = {}  # Host → Statuscode (Ausfall nachstellen)
        self.etag = False  # GitHub antwortet mit ETag und 304

    # --- Änderungen der Welt ---------------------------------------------------------------------
    def new_model(self, ident: str, name: str = "", at: float | None = None) -> None:
        self.openrouter.insert(0, {"id": ident, "name": name or ident, "created": at or time.time(),
                                   "description": "Demo model."})

    def post_feed(self, url: str, title: str, text: str = "", slug: str = "") -> None:
        ident = f"{url.rsplit('/', 1)[0]}/{slug or title.lower().replace(' ', '-')[:40]}"
        self.feeds.setdefault(url, []).insert(0, {"id": ident, "title": title, "at": time.time(), "text": text})

    def post_x(self, handle: str, text: str) -> str:
        user = self.x_users[handle.lower()]
        ident = str(9000000100 + sum(len(v) for v in self.x_posts.values()))
        self.x_posts.setdefault(user, []).insert(0, {"id": ident, "text": text, "created_at": _iso(time.time())})
        return ident

    # --- Antworten ---------------------------------------------------------------------------------
    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        host, path = request.url.host, request.url.path
        query = parse_qs(request.url.query.decode())
        url = f"https://{host}{path}"
        if host in self.fail:
            return httpx.Response(self.fail[host], text="down")
        if path == "/robots.txt":
            return httpx.Response(200, text=self.robots[host]) if host in self.robots else httpx.Response(404)
        if host == "openrouter.ai":
            return _json({"data": self.openrouter})
        if host == "api.openai.com":
            if request.headers.get("authorization") != f"Bearer {OPENAI_KEY}":
                return httpx.Response(401, json={"error": "bad key"})
            return _json({"object": "list", "data": self.openai})
        if host == "huggingface.co" and path == "/api/models":
            if query.get("sort") == ["trendingScore"]:
                return _json(self.hf_trending)
            return _json(self.hf.get(query.get("author", [""])[0], []))
        if host == "api.github.com":
            if path == "/search/repositories":
                stars = int(unquote(request.url.query.decode()).split("stars:>=")[1].split("&")[0])
                return _json({"items": [r for r in self.trending if r["stargazers_count"] >= stars]})
            if path.startswith("/users/"):
                rows = self.repos.get(path.split("/")[2], [])
                etag = f'"{len(rows)}-{rows[0]["full_name"] if rows else ""}"'
                if self.etag and request.headers.get("if-none-match") == etag:
                    return httpx.Response(304)
                return httpx.Response(200, json=rows, headers={"etag": etag} if self.etag else {})
        if host == "github.com" and path.endswith("/releases.atom"):
            return _xml(_atom(self.releases.get(path.removesuffix("/releases.atom").strip("/"), [])))
        if host == "hn.algolia.com":
            return _json({"hits": self.hn})
        if host == "api.x.com":
            if request.headers.get("authorization") != f"Bearer {X_TOKEN}":
                return httpx.Response(401, json={"title": "Unauthorized"})
            if path.startswith("/2/users/by/username/"):
                handle = path.rsplit("/", 1)[-1].lower()
                return _json({"data": {"id": self.x_users[handle]}} if handle in self.x_users else {"errors": [{}]})
            user = path.split("/")[3]
            since = int(query.get("since_id", ["0"])[0])
            rows = [p for p in self.x_posts.get(user, []) if int(p["id"]) > since][:5]
            return _json({"data": rows, "meta": {"newest_id": rows[0]["id"]}} if rows else {"meta": {"result_count": 0}})
        if host == "graph.facebook.com":
            if request.headers.get("authorization") != f"Bearer {IG_TOKEN}":
                return httpx.Response(400, json={"error": {"code": 190, "message": "Error validating access token"}})
            handle = unquote(request.url.query.decode()).split("username(")[1].split(")")[0]
            if handle not in self.instagram:
                return httpx.Response(400, json={"error": {"code": 110, "message": "Invalid user id"}})
            return _json({"business_discovery": {"media": {"data": self.instagram[handle]}}, "id": IG_USER})
        if host == "public.api.bsky.app":
            return _json({"feed": self.bluesky.get(query.get("actor", [""])[0], [])})
        if url in self.binary:
            data, kind = self.binary[url]
            return httpx.Response(200, content=data, headers={"content-type": kind})
        if url in self.feeds:
            return _xml(_rss(self.feeds[url]))
        if url in self.pages:
            return httpx.Response(200, text=self.pages[url], headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404, text="not found")


def _json(data) -> httpx.Response:
    return httpx.Response(200, content=json.dumps(data).encode(), headers={"content-type": "application/json"})


def _xml(text: str) -> httpx.Response:
    return httpx.Response(200, text=text, headers={"content-type": "application/xml; charset=utf-8"})


def _iso(stamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))


def _repo(name: str, description: str, stars: int, created: float) -> dict:
    return {"full_name": name, "html_url": f"https://github.com/{name}", "description": description,
            "stargazers_count": stars, "created_at": _iso(created), "language": "Python", "fork": False,
            "archived": False, "topics": ["llm"] if description else []}


def _rss(items: list[dict]) -> str:
    body = "".join(
        f"<item><title>{i['title']}</title><link>{i['id']}</link><guid>{i['id']}</guid>"
        f"<pubDate>{formatdate(i['at'])}</pubDate><description><![CDATA[<p>{i.get('text', '')}</p>]]></description></item>"
        for i in items)
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Demo-Feed</title>{body}</channel></rss>'


def _atom(items: list[dict]) -> str:
    body = "".join(
        f"<entry><id>{i['id']}</id><updated>{_iso(i['at'])}</updated><link rel=\"alternate\" type=\"text/html\" "
        f"href=\"{i['url']}\"/><title>{i['title']}</title><content type=\"html\">&lt;p&gt;{i.get('text', '')}&lt;/p&gt;"
        f"</content></entry>" for i in items)
    return f'<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Releases</title>{body}</feed>'


def _news_page(links: list[tuple[str, str]]) -> str:
    cards = "".join(f'<li><a href="{href}"><span>Announcements</span> <h3>{title}</h3></a></li>' for href, title in links)
    return (f"<html><head><title>Newsroom</title></head><body><nav><a href='/news/'>News</a><a href='/careers'>Jobs</a>"
            f"</nav><main><h1>Newsroom</h1><ul>{cards}</ul></main><footer><a href='/legal'>Legal</a></footer></body></html>")


def _text_page(title: str, sections: list[tuple[str, list[str]]]) -> str:
    body = "".join(f"<h2>{heading}</h2><ul>{''.join(f'<li>{line}</li>' for line in lines)}</ul>"
                   for heading, lines in sections)
    return f"<html><head><title>{title}</title></head><body><main><h1>{title}</h1>{body}</main></body></html>"


def add_news(world: World, url: str, href: str, title: str) -> None:
    world.pages[url] = world.pages[url].replace("<ul>", f'<ul><li><a href="{href}"><span>Announcements</span> '
                                                           f'<h3>{title}</h3></a></li>', 1)


def add_changelog(world: World, url: str, heading: str, lines: list[str]) -> None:
    block = f"<h2>{heading}</h2><ul>{''.join(f'<li>{line}</li>' for line in lines)}</ul>"
    world.pages[url] = world.pages[url].replace("</h1>", f"</h1>{block}", 1)


def demo_image(width: int = 1200, height: int = 630, color: tuple = (37, 99, 235)) -> bytes:
    """Vorschaubild wie bei Blogs (og:image): Fläche mit Verlauf, als PNG."""
    import io

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    for y in range(0, height, 6):
        shade = int(255 * y / height)
        draw.rectangle([0, y, width, y + 6], fill=(color[0] // 2 + shade // 4, color[1] // 2 + shade // 5, color[2]))
    draw.ellipse([width * 0.55, height * 0.15, width * 0.95, height * 0.85], fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def article(title: str, image: str = "", body: str = "") -> str:
    """Blogbeitrag mit Vorschaubild (og:image) und Text, z. B. einer Benchmark-Tabelle."""
    meta = f'<meta property="og:image" content="{image}">' if image else ""
    return (f"<html><head><title>{title}</title>{meta}</head><body><main><article><h1>{title}</h1>"
            f"{body}</article></main></body></html>")
