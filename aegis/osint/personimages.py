"""Personenbilder: öffentliche Fotos mit Namensbezug sammeln und per Rückwärtssuche weitere Fundstellen finden.

Ablauf je Kandidat (tiefe Recherche):
1. **Bilder mit Namensbezug** von den Websites der Firmen (Team, Über uns, Impressum), von Seiten, die die Person
   erwähnen, von Presseartikeln über sie und – bei öffentlichen Personen – das Wikidata-Bild (Wikimedia Commons).
   Ein Bild gehört nur dann zur Person, wenn die Seite selbst den Bezug herstellt: Die Bildunterschrift nennt den
   Namen, das Bild steht direkt beim Namen (Teamkarte), der Dateiname enthält Vor- und Nachnamen oder es ist das
   Vorschaubild einer Seite, deren Titel die Person nennt.
2. **KI-Bildart** (falls eingerichtet): Porträt, Gruppenfoto oder doch ein Logo? Das Modell identifiziert niemanden.
3. **Rückwärtssuche** (Google Cloud Vision, Web Detection): Wo ist *dasselbe Foto* noch eingebunden? Übernommen werden
   nur Seiten mit voller oder teilweiser Übereinstimmung des Bildes. „Visuell ähnliche Bilder“ (das wären andere
   Menschen, die ähnlich aussehen) und von Google vermutete Namen werden verworfen – kein Gesichtsabgleich.
4. **Spur zurück in die Recherche:** Nennt eine gefundene Seite den vollen Namen, wird sie zur Erwähnung (Stufe
   „Hinweis“) und als Spur angeboten. Soziale Netzwerke und Personensuchmaschinen werden nie geöffnet, nur gezählt.
   Ein Personenfoto bei einer Bildagentur ist ein Befund (womöglich erfundene Person).
"""
from __future__ import annotations

import asyncio
import base64
import re
from typing import Any
from urllib.parse import quote, urljoin, urlparse

from . import images as image_module
from . import names, webintel
from .net import OsintHttp, SourceDisabled, SourceError
from .report import Report

MAX_PERSON_IMAGES = 6       # Bilder mit Namensbezug je Kandidat
MAX_PAGES = 4               # fremde Seiten (Erwähnungen, Presse), die nach Bildern durchsucht werden
MAX_REVERSE = 4             # Rückwärtssuchen je Kandidat (zusätzlich gedeckelt durch osint_reverse_max)
MAX_TRAIL = 6               # Fundstellen der Rückwärtssuche, die geöffnet werden
AFTER_CHARS, BEFORE_CHARS = 160, 120

KIND_LABEL = {"namensbezug": "Bildunterschrift nennt den Namen", "beim_namen": "Steht auf der Seite direkt beim Namen",
              "dateiname": "Dateiname enthält den Namen", "seitenbild": "Vorschaubild einer Seite über die Person",
              "wikidata": "Bild des Wikidata-Eintrags (Wikimedia Commons)"}
PERSON_KINDS = set(KIND_LABEL)
KIND_ORDER = {"namensbezug": 0, "wikidata": 1, "beim_namen": 2, "seitenbild": 3, "dateiname": 4}
NOT_PHOTO = {"logo", "grafik", "karte", "dokument", "zertifikat"}
# Großgeschriebene Wortpaare, die keine Namen sind (Überschriften auf Teamseiten)
NOT_NAMES = {"unser", "unsere", "unseren", "team", "mehr", "kontakt", "über", "ueber", "uns", "telefon", "e-mail",
             "email", "jetzt", "hier", "zum", "zur", "die", "der", "das", "ihr", "ihre", "geschäftsführung",
             "geschaeftsfuehrung", "geschäftsführerin", "geschäftsführer", "vorstand", "leitung", "ansprechpartner",
             "ansprechpartnerin", "profil", "lesen", "weiterlesen", "foto", "bild", "quelle", "copyright"}
_TAG_RE = re.compile(r"<[^>]+>")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _clip(value: Any, limit: int = 200) -> str:
    text = " ".join(_TAG_RE.sub("", str(value or "")).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


# --- 1. Welche Bilder gehören zur Person? ------------------------------------------------------------------------
def _windows(parsed, item: dict, order: list[int]) -> tuple[str, str]:
    """Text direkt nach und direkt vor dem Bild – jeweils nur bis zum nächsten bzw. vorigen Bild."""
    pos = item.get("pos")
    if pos is None:
        return "", ""
    parts = parsed.parts
    later = [p for p in order if p > pos]
    earlier = [p for p in order if p < pos]
    after = " ".join("".join(parts[pos:later[0] if later else len(parts)]).split())[:AFTER_CHARS]
    before = " ".join("".join(parts[earlier[-1] if earlier else 0:pos]).split())[-BEFORE_CHARS:]
    return after, before


def _names_in(text: str) -> list[str]:
    from .person import FULL_NAME_RE

    out = []
    for match in FULL_NAME_RE.finditer(text or ""):
        first, last = match.group(1), match.group(2)
        if first.lower() in NOT_NAMES or last.lower() in NOT_NAMES:
            continue
        if names.tokens(match.group(0)) and names.tokens(match.group(0))[0] in names.LEGAL_FORMS:
            continue
        out.append(match.group(0))
    return out


def _is_person(found: str, name: str) -> bool:
    from .person import contains_name

    return contains_name(found, name) or names.match(found, name) >= 0.9


def beside_name(after: str, before: str, name: str) -> bool:
    """Steht das Bild direkt beim Namen? Zuerst zählt der Text danach (Teamkarte: Bild, dann Name). Der Text davor zählt
    nur, wenn danach kein anderer Name folgt – sonst gehört das Bild zur nächsten Karte."""
    from .person import contains_name

    if contains_name(after, name):
        found = _names_in(after)
        return not found or _is_person(found[0], name)
    if contains_name(before[-80:], name):
        found_after, found_before = _names_in(after), _names_in(before)
        return not found_after and (not found_before or _is_person(found_before[-1], name))
    return False


def name_in_file(url: str, name: str) -> bool:
    from .person import split_name

    first, last = split_name(name)
    tokens = names.tokens(urlparse(url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0].replace("_", " ").replace("-", " "))
    flat = " ".join(tokens)
    return bool(first and last) and all(" ".join(names.tokens(p)) in flat for p in (first, last))


def page_title(parsed) -> str:
    return _clip(parsed.meta.get("og:title") or parsed.title, 240)


def person_images(page: dict, name: str) -> list[dict]:
    """Bilder einer geladenen Seite, die die Seite selbst der Person zuordnet – mit Art des Bezugs."""
    from .person import contains_name

    parsed = page["parsed"]
    order = sorted(i["pos"] for i in parsed.images if i.get("pos") is not None)
    out, seen = [], set()
    for item in parsed.images:
        url = urljoin(page["url"], item["src"].strip())
        path = urlparse(url).path.lower()
        if not url.startswith(("http://", "https://")) or url in seen or path.endswith((".svg", ".ico")):
            continue
        if image_module.SKIP_RE.search(path):
            continue
        alt = " ".join((item.get("alt") or item.get("title") or "").split())[:200]
        after, before = _windows(parsed, item, order)
        if contains_name(alt, name):
            kind, context = "namensbezug", alt
        elif beside_name(after, before, name):
            kind, context = "beim_namen", (after if contains_name(after, name) else before)[:160]
        elif name_in_file(url, name):
            kind, context = "dateiname", urlparse(url).path.rsplit("/", 1)[-1]
        else:
            continue
        seen.add(url)
        out.append({"url": url, "page_kind": page["kind"], "page_url": page["url"], "alt": alt, "kind": kind,
                    "context": _clip(context, 160)})
    title = page_title(parsed)
    preview = parsed.meta.get("og:image") or parsed.meta.get("twitter:image")
    if preview and contains_name(title, name):
        url = urljoin(page["url"], preview.strip())
        if url.startswith(("http://", "https://")) and url not in seen:
            out.append({"url": url, "page_kind": page["kind"], "page_url": page["url"], "alt": "", "kind": "seitenbild",
                        "context": title})
    return out


def commons_url(filename: str, width: int = 800) -> str:
    """Wikidata P18 nennt nur den Dateinamen – Wikimedia liefert das Bild über Special:FilePath (mit Weiterleitung)."""
    clean = filename.strip().replace(" ", "_")
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(clean)}?width={width}"


# --- 2. Laden, doppelte entfernen, eintragen -----------------------------------------------------------------------
def _confidence(host: str, own: set[str], kind: str, press: bool) -> str:
    if kind == "wikidata":
        return "wikidata"
    if any(host == o or host.endswith("." + o) for o in own):
        return "selbst"
    return "presse" if press else "hinweis"


async def add_images(http: OsintHttp, report: Report, cand: dict, found: list[dict], own: set[str],
                     press: bool = False, company: str = "") -> list[dict]:
    """Lädt die Bilder, verwirft Dubletten (gleicher Bild-Hash) und trägt sie mit Quelle in die Akte ein."""
    from .person import CONFIDENCE, _page_label

    room = MAX_PERSON_IMAGES - sum(1 for i in cand["images"] if i["kind"] in PERSON_KINDS)
    if room <= 0 or not found:
        return []
    found = sorted(found, key=lambda i: KIND_ORDER.get(i["kind"], 9))[:room + 2]
    try:
        loaded = await asyncio.gather(*(image_module._download(http, item) for item in found), return_exceptions=True)
    except SourceDisabled:
        return []
    hashes = {img.get("hash") for img in cand["images"]}
    added = []
    for item, img in zip(found, loaded):
        if not isinstance(img, dict) or img["hash"] in hashes or len(added) >= room:
            continue
        hashes.add(img["hash"])
        page_host = _host(item["page_url"])
        label = (f"Bild auf {page_host} ({_page_label(item['page_kind'])})" if item["kind"] != "wikidata"
                 else f"Wikidata-Bild {cand['name']} (Wikimedia Commons)")
        cite = report.cite("wikidata" if item["kind"] == "wikidata" else "web", label, item["page_url"])
        level = _confidence(page_host, own, item["kind"], press)
        entry = {"id": f"B{len(cand['images']) + 1}", "kind": item["kind"], "kind_label": KIND_LABEL[item["kind"]],
                 "url": img["url"], "page_url": img["page_url"], "alt": img["alt"], "context": item.get("context", ""),
                 "thumb": img["thumb"], "exif": img["exif"], "host": page_host, "width": img["width"],
                 "height": img["height"], "hash": img["hash"], "source": cite, "confidence": level,
                 "confidence_label": CONFIDENCE[level], "company": company, "_probe": img["_probe"]}
        cand["images"].append(entry)
        added.append(entry)
    return added


# --- 3. Rückwärtssuche: nur identische Fotos ------------------------------------------------------------------------
def classify(host: str, own: set[str]) -> str:
    from .person import BLOCKED_HOSTS

    if not host:
        return "blocked"
    if any(host == o or host.endswith("." + o) for o in own):
        return "own"
    if any(s in host for s in image_module.STOCK):
        return "stock"
    if any(s in host for s in image_module.SOCIAL_HOSTS) or any(b in host for b in BLOCKED_HOSTS):
        return "social"
    return "web"


def parse_detection(data: dict, own: set[str]) -> dict:
    """Seiten mit demselben Foto. Visuell ähnliche Bilder, webEntities und bestGuessLabels bleiben bewusst draußen."""
    response = ((data or {}).get("responses") or [{}])[0] or {}
    if response.get("error"):
        raise SourceError(f"Google Cloud Vision: {_clip(response['error'].get('message'), 160)}")
    web = response.get("webDetection") or {}
    pages: dict[str, dict] = {}
    social = 0
    for page in web.get("pagesWithMatchingImages") or []:
        url = str(page.get("url") or "")
        full, partial = bool(page.get("fullMatchingImages")), bool(page.get("partialMatchingImages"))
        if not url.startswith(("http://", "https://")) or not (full or partial):
            continue
        host = _host(url)
        kind = classify(host, own)
        if kind == "social":
            social += 1  # nie geöffnet, nie gespeichert – nur gezählt
            continue
        if kind == "blocked" or url in pages:
            continue
        pages[url] = {"url": url[:400], "host": host, "title": _clip(page.get("pageTitle"), 160), "kind": kind,
                      "match": "voll" if full else "Ausschnitt"}
    for image in web.get("fullMatchingImages") or []:  # Agenturbild ohne Seitenangabe
        url = str(image.get("url") or "")
        host = _host(url)
        if classify(host, own) == "stock" and not any(p["host"] == host for p in pages.values()):
            pages[url] = {"url": url[:400], "host": host, "title": "", "kind": "stock", "match": "voll"}
    ordered = sorted(pages.values(), key=lambda p: ({"stock": 0, "web": 1, "own": 2}[p["kind"]], p["match"] != "voll"))
    return {"pages": ordered[:20], "social": social, "ignored_similar": len(web.get("visuallySimilarImages") or [])}


async def reverse(http: OsintHttp, key: str, image: dict, own: set[str]) -> dict:
    body = {"requests": [{"image": {"content": base64.b64encode(image["_probe"]).decode()},
                          "features": [{"type": "WEB_DETECTION", "maxResults": 30}]}]}
    data = await http.post_json("reverse_image", image_module.VISION_URL, body, {"X-Goog-Api-Key": key}, timeout=30)
    return parse_detection(data, own)


# --- 4. Fundstellen öffnen: Nennen sie die Person? ---------------------------------------------------------------
def anchors_in(text: str, cand: dict) -> list[str]:
    """Wohnort oder Firmen der Person auf der gefundenen Seite – das stützt die Zuordnung."""
    flat = " " + " ".join(names.tokens(text, keep_legal=True)) + " "
    found = []
    if cand.get("city") and f" {names.key(cand['city'])} " in flat:
        found.append(cand["city"])
    for company in cand.get("companies") or []:
        key = names.key(company["name"])
        if key and f" {key} " in flat and company["name"] not in found:
            found.append(company["name"])
    return found[:3]


async def open_trail(http: OsintHttp, report: Report, cand: dict, hit: dict, image: dict, own: set[str]) -> dict:
    """Öffnet eine Fundstelle. Nennt sie den vollen Namen, wird sie Erwähnung und Spur; Bilder darauf kommen dazu."""
    from .person import CONFIDENCE, contains_name, snippet

    entry = {**hit, "image": image["id"], "named": False, "opened": False, "anchors": []}
    try:
        response = await http.get("web", hit["url"], allow_any_public=True, max_redirects=3, timeout=15)
    except SourceError:
        return entry
    if "html" not in response.headers.get("content-type", "html").lower():
        return entry
    parsed = webintel.parse_html(response.text[:webintel.MAX_HTML])
    text = parsed.text()
    entry["opened"] = True
    entry["title"] = entry["title"] or page_title(parsed)
    if not contains_name(text, cand["name"]):
        return entry
    entry["named"] = True
    entry["anchors"] = anchors_in(text, cand)
    own_page = hit["kind"] == "own"
    level = "selbst" if own_page else "hinweis"
    cite = report.cite("web", f"Rückwärtssuche {image['id']}: {entry['title'] or hit['host']} ({hit['host']})", hit["url"])
    entry["source"] = cite
    if not any(m["url"] == hit["url"] for m in cand["mentions"]):
        cand["mentions"].append({"url": hit["url"], "page": entry["title"] or hit["host"], "host": hit["host"],
                                 "company": "", "snippet": snippet(text, cand["name"]), "source": cite,
                                 "confidence": level, "confidence_label": CONFIDENCE[level],
                                 "via": f"Rückwärtssuche (Foto {image['id']})"})
    await add_images(http, report, cand, person_images({"kind": "bildfund", "url": str(response.url), "parsed": parsed},
                                                       cand["name"]), own)
    return entry


# --- Ablauf -----------------------------------------------------------------------------------------------------
async def collect(core, http: OsintHttp, report: Report, cand: dict, own: set[str]) -> None:
    """Bilder von Seiten außerhalb der Firmen-Websites: Erwähnungen, Presse über die Person, Wikidata."""
    from .person import contains_name

    if not http.enabled("web"):
        return
    pages = [m for m in cand["mentions"] if m["host"] not in own][:MAX_PAGES]
    press = [a for a in cand["press"] if a.get("confidence") == "presse"][:max(0, MAX_PAGES - len(pages))]
    jobs = [(m["url"], False, m.get("company", "")) for m in pages] + [(a["url"], True, "") for a in press]

    async def load(url: str) -> dict | None:
        try:
            response = await http.get("web", url, allow_any_public=True, max_redirects=3, timeout=15)
        except SourceError:
            return None
        if "html" not in response.headers.get("content-type", "html").lower():
            return None
        return {"kind": "web", "url": str(response.url), "parsed": webintel.parse_html(response.text[:webintel.MAX_HTML])}

    try:
        loaded = await asyncio.gather(*(load(url) for url, _p, _c in jobs))
    except SourceDisabled:
        return
    for (url, is_press, company), page in zip(jobs, loaded):
        if page and contains_name(page["parsed"].text(), cand["name"]):
            await add_images(http, report, cand, person_images(page, cand["name"]), own, is_press, company)
    wiki = cand.get("wikidata") or {}
    if wiki.get("image"):
        await add_images(http, report, cand, [{"url": commons_url(wiki["image"]), "page_kind": "wikidata",
                                               "page_url": wiki["url"], "alt": wiki.get("label", ""),
                                               "kind": "wikidata", "context": wiki.get("description", "")}], own)


async def classify_images(core, cand: dict) -> None:
    """KI-Bildart der Personenbilder (Porträt, Gruppe, Logo …) – niemand wird identifiziert."""
    from . import ai

    target = ai.vision_model(core)
    todo = [i for i in cand["images"] if i["kind"] in PERSON_KINDS and i.get("_probe") and "vision" not in i]
    if not target or not todo:
        return
    lock = asyncio.Semaphore(3)

    async def look(img: dict) -> None:
        async with lock:
            seen = await image_module.describe(core, target, {**img, "page_kind": img.get("kind_label", "")},
                                               img.get("company") or img["host"])
        if seen and not seen.get("error"):
            img["vision"] = {k: seen[k] for k in ("kind", "kind_label", "description", "people", "stock_look")}

    await asyncio.gather(*(look(img) for img in todo))
    for img in todo:  # Logo mit Personennamen im Dateinamen ist kein Personenbild
        if (img.get("vision") or {}).get("kind") in NOT_PHOTO and img["kind"] != "namensbezug":
            cand["images"].remove(img)


def pick_portrait(cand: dict) -> str:
    """Das Bild für den Kopf der Akte: ein Einzelporträt mit dem stärksten Namensbezug."""
    def score(img: dict) -> tuple:
        vision = img.get("vision") or {}
        single = vision.get("kind") == "person" or vision.get("people") == 1
        portrait_shape = img["height"] >= img["width"] * 0.9
        own = {"selbst": 0, "wikidata": 1, "presse": 2}.get(img.get("confidence", ""), 3)
        return (KIND_ORDER.get(img["kind"], 9), not single, own, not portrait_shape, -img["width"] * img["height"])

    people = [i for i in cand["images"] if i["kind"] in PERSON_KINDS
              and (i.get("vision") or {}).get("kind", "person") in ("person", "team", "sonstiges")
              and not ((i.get("vision") or {}).get("people") or 1) > 3]
    return min(people, key=score)["id"] if people else ""


async def investigate(core, http: OsintHttp, report: Report, cand: dict, own: set[str], reverse_budget: list[int],
                      many: bool) -> dict:
    """Personenbilder ergänzen, Rückwärtssuche, Fundstellen zurück in die Akte. ``reverse_budget`` ist ein gemeinsamer
    Zähler über alle Kandidaten (eine Liste mit einer Zahl), damit die Kosten gedeckelt bleiben."""
    info: dict[str, Any] = {"reverse": False, "searched": 0, "pages": 0, "named": 0, "social": 0,
                            "ignored_similar": 0, "opened": 0, "error": ""}
    await collect(core, http, report, cand, own)
    await classify_images(core, cand)
    key = core.get("google_vision_api_key")
    people = sorted((i for i in cand["images"] if i["kind"] in PERSON_KINDS and i.get("_probe")),
                    key=lambda i: KIND_ORDER.get(i["kind"], 9))
    trail: list[dict] = []
    if key and http.enabled("reverse_image") and people and reverse_budget[0] > 0:
        chosen = people[:min(MAX_REVERSE, reverse_budget[0])]
        reverse_budget[0] -= len(chosen)
        info["reverse"] = True
        info["searched"] = len(chosen)

        async def search(img: dict) -> None:
            try:
                img["reverse"] = await reverse(http, key, img, own)
            except SourceDisabled:
                img["reverse"] = {"error": "Rückwärtssuche ist abgeschaltet."}
            except SourceError as exc:
                img["reverse"] = {"error": _clip(str(exc), 200)}

        await asyncio.gather(*(search(img) for img in chosen))
        errors = [img["reverse"]["error"] for img in chosen if img["reverse"].get("error")]
        if errors and len(errors) == len(chosen):
            info["error"] = errors[0]
            report.error("reverse_image", errors[0])
        known = {m["url"] for m in cand["mentions"]} | {a["url"] for a in cand["press"]}
        queue: list[tuple[dict, dict]] = []
        for img in chosen:
            result = img.get("reverse") or {}
            info["social"] += result.get("social", 0)
            info["ignored_similar"] += result.get("ignored_similar", 0)
            for hit in result.get("pages") or []:
                if hit["url"] in known or any(t["url"] == hit["url"] for t in trail) or \
                        any(q[0]["url"] == hit["url"] for q in queue):
                    if hit["url"] in known:  # schon bekannte Erwähnung: das Foto bestätigt sie
                        for m in cand["mentions"] + cand["press"]:
                            if m["url"] == hit["url"]:
                                m.setdefault("photo", img["id"])
                    continue
                if hit["kind"] == "stock":
                    trail.append({**hit, "image": img["id"], "named": False, "opened": False, "anchors": []})
                elif len(queue) < MAX_TRAIL:
                    queue.append((hit, img))
                else:
                    trail.append({**hit, "image": img["id"], "named": False, "opened": False, "anchors": []})
        opened = await asyncio.gather(*(open_trail(http, report, cand, hit, img, own) for hit, img in queue))
        trail += opened
        info["opened"] = sum(1 for t in opened if t["opened"])
        info["pages"] = len(trail)
        info["named"] = sum(1 for t in trail if t["named"])
    cand["image_trail"] = sorted(trail, key=lambda t: (not t["named"], t["kind"] != "stock", not t["opened"]))[:20]
    cand["portrait"] = pick_portrait(cand)
    cand["image_search"] = info
    evaluate(report, cand, many)
    for img in cand["images"]:
        img.pop("_probe", None)
    return info


def evaluate(report: Report, cand: dict, many: bool) -> None:
    from .person import fact, finding

    trail = cand.get("image_trail") or []
    by_id = {i["id"]: i for i in cand["images"]}
    stock = [t for t in trail if t["kind"] == "stock"]
    if stock:
        imgs = sorted({t["image"] for t in stock})
        pictures = "; ".join(f"{i} ({by_id[i]['kind_label']}, {by_id[i]['host']})" for i in imgs if i in by_id)
        agencies = ", ".join(sorted({t["host"] for t in stock})[:4])
        finding(report, cand, "mittel", "Foto zur Person stammt von einer Bildagentur",
                f"{pictures} – auch bei {agencies}. Echte Ansprechpartner werden selten mit einem Agenturfoto "
                "vorgestellt. Das kann auf eine erfundene Person oder einen unechten Firmenauftritt hindeuten.",
                "Die Person per Videotelefonat oder persönlich kennenlernen und Ausweis bzw. Registerauszug abgleichen.",
                [by_id[i]["source"] for i in imgs if i in by_id], many)
    named = [t for t in trail if t["named"]]
    if named:
        fact(cand, "Fundstellen über die Rückwärtssuche", f"{len(named)} Seite(n) mit Foto und vollem Namen",
             "hinweis", named[0].get("source"), ", ".join(t["host"] for t in named[:4]))
        report.add("info", f"Kandidat {cand['n']}" if many else "Person",
                   f"Rückwärtssuche fand {len(named)} weitere Seite(n) über die Person",
                   "; ".join(f"{t['host']} (nennt auch {', '.join(t['anchors'])})" if t["anchors"] else t["host"]
                             for t in named[:5])
                   + ". Dort ist dasselbe Foto eingebunden und der volle Name genannt.",
                   "Seiten öffnen und prüfen, ob es um dieselbe Person geht – sie stehen als Spuren bereit.",
                   [t["source"] for t in named[:5] if t.get("source")])
    unnamed = [t for t in trail if t["opened"] and not t["named"] and t["kind"] == "web"]
    if unnamed:
        report.add("info", f"Kandidat {cand['n']}" if many else "Person",
                   f"Dasselbe Foto auf {len(unnamed)} Seite(n) ohne Namensnennung",
                   ", ".join(t["host"] for t in unnamed[:5]) + ".",
                   "Ansehen, ob dort jemand anderes mit diesem Foto auftritt (Hinweis auf eine geliehene Identität) "
                   "oder das Bild nur weiterverwendet wurde.")


def trail_leads(cand: dict) -> list[tuple[str, str]]:
    """Websites aus der Rückwärtssuche, die die Person nennen – als Spuren für die Domainprüfung."""
    out = []
    for t in cand.get("image_trail") or []:
        if t["named"] and t["kind"] == "web" and t["host"] not in [h for h, _ in out]:
            out.append((t["host"], f"Foto {t['image']} und voller Name von {cand['name']}"
                        + (f", nennt auch {', '.join(t['anchors'])}" if t["anchors"] else "")))
    return out[:4]


def markdown(cand: dict, ref) -> list[str]:
    """Abschnitt für Akte, Chat und Telegram. ``ref(n)`` liefert den Quellenverweis."""
    people = [i for i in cand.get("images") or [] if i["kind"] in PERSON_KINDS]
    info = cand.get("image_search") or {}
    if not people and not info.get("reverse"):
        return []
    lines = ["### Bilder der Person", ""]
    lines += [f"- {i['id']}: {i['kind_label']} – {i['host']}" + (f" („{i['alt'][:80]}“)" if i.get("alt") else "")
              + (" · Porträt der Akte" if cand.get("portrait") == i["id"] else "") + ref(i.get("source"))
              for i in people[:6]]
    if info.get("reverse"):
        lines.append(f"- Rückwärtssuche: {info['searched']} Foto(s), {info['pages']} Fundstelle(n) mit demselben Foto, "
                     f"davon {info['named']} mit vollem Namen" + (f", {info['social']} in sozialen Netzwerken (nicht "
                                                                  f"geöffnet)" if info.get("social") else ""))
        for t in [t for t in cand.get("image_trail") or [] if t["named"] or t["kind"] == "stock"][:6]:
            tag = "Bildagentur" if t["kind"] == "stock" else "nennt den Namen" + (
                f" und {', '.join(t['anchors'])}" if t["anchors"] else "")
            lines.append(f"  - {t['host']}: {t['title'] or t['url']} ({tag}, Foto {t['image']}){ref(t.get('source'))}")
    lines.append("")
    return lines


__all__ = ["investigate", "person_images", "parse_detection", "beside_name", "commons_url", "trail_leads", "markdown",
           "KIND_LABEL", "PERSON_KINDS"]
