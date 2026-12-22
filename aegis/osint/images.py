"""Bilder der Firmen-Website: Metadaten, KI-Bildanalyse und Rückwärtssuche.

Was Fotos über eine Firma verraten können:
- **Metadaten (EXIF/XMP/IPTC):** Kamera, Aufnahmedatum, Urheber, Bildagentur – und manchmal die GPS-Position.
  Ein „Firmengebäude“, das 400 km vom Sitz entfernt fotografiert wurde, ist ein Hinweis.
- **KI-Bildanalyse:** Ein Bildmodell (Standard: Mistral) sagt, was zu sehen ist (Team, Büro, Lager, Produkt,
  Siegel), liest Text im Bild und schätzt, ob es wie ein Stockfoto wirkt. Personen werden nie identifiziert.
- **Rückwärtssuche (Google Cloud Vision, Web Detection):** Wo kommt das Bild sonst vor? Ein „Teamfoto“ bei
  Shutterstock oder dasselbe „Bürogebäude“ auf drei fremden Firmen-Websites ist ein klassisches Warnsignal.

Geladen werden nur Bilder, die auf den öffentlichen Seiten der Firma eingebunden sind. Gespeichert wird je Bild
ein kleines Vorschaubild (ohne Metadaten) im verschlüsselten Bericht.
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import math
import re
from urllib.parse import urljoin, urlparse

from . import metadata
from .net import OsintHttp, SourceDisabled, SourceError
from .report import Report

log = logging.getLogger("aegis.osint")

MAX_CANDIDATES = 16
MAX_IMAGES = 12
MAX_VISION = 8
MAX_BYTES = 8 * 1024 * 1024
MIN_SIDE = 160
VISION_URL = "https://vision.googleapis.com/v1/images:annotate"
SKIP_RE = re.compile(r"(?:sprite|icon|favicon|pixel|spacer|blank|loader|loading|placeholder|emoji|flag|arrow|"
                     r"gravatar|tracking|1x1|transparent|cookie|badge-\d|payment|paypal|visa|mastercard)", re.I)
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".avif", ".jfif")
PAGE_ORDER = {"team": 0, "about": 1, "home": 2, "contact": 3, "imprint": 4}
STOCK = ("shutterstock.", "istockphoto.", "gettyimages.", "stock.adobe.", "adobestock.", "depositphotos.",
         "dreamstime.", "123rf.", "alamy.", "pexels.", "unsplash.", "pixabay.", "freepik.", "canstockphoto.",
         "bigstockphoto.", "fotolia.", "stocksy.", "colourbox.", "vecteezy.", "elements.envato.", "pond5.",
         "photocase.", "westend61.", "mauritius-images.", "imago-images.", "picjumbo.", "rawpixel.")
STOCK_WORDS = ("shutterstock", "istock", "getty images", "adobe stock", "fotolia", "depositphotos", "dreamstime",
               "123rf", "alamy", "pexels", "unsplash", "pixabay", "freepik", "westend61", "colourbox")
SOCIAL_HOSTS = ("linkedin.", "facebook.", "instagram.", "twitter.", "x.com", "pinterest.", "youtube.", "tiktok.",
                "xing.", "fbcdn.", "licdn.", "cdninstagram.", "twimg.", "pinimg.")
PEOPLE = {"team", "person"}
PLACES = {"buero", "gebaeude", "lager", "produktion"}
KIND_LABEL = {"team": "Teamfoto", "person": "Personenfoto", "buero": "Büro", "gebaeude": "Gebäude", "lager": "Lager",
              "produktion": "Produktion", "produkt": "Produkt", "fahrzeug": "Fahrzeug", "logo": "Logo",
              "grafik": "Grafik", "dokument": "Dokument", "zertifikat": "Zertifikat/Siegel", "karte": "Karte",
              "sonstiges": "Sonstiges"}


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def candidates(pages: list[dict]) -> list[dict]:
    """Bilder aller geladenen Seiten, die aussagekräftigsten zuerst (Team, Über uns, Startseite …)."""
    out, seen = [], set()
    ordered = sorted(pages, key=lambda p: PAGE_ORDER.get(p["kind"], 9))
    for page in ordered:
        parsed = page["parsed"]
        items = list(parsed.images)
        if page["kind"] == "home":  # Vorschaubild für soziale Netzwerke – nach den eingebundenen Bildern (bessere Alt-Texte)
            for key in ("og:image", "twitter:image"):
                if parsed.meta.get(key):
                    items.append({"src": parsed.meta[key], "alt": "Vorschaubild der Website", "title": ""})
        for item in items:
            url = urljoin(page["url"], item["src"].strip())
            path = urlparse(url).path.lower()
            if not url.startswith(("http://", "https://")) or url in seen or path.endswith((".svg", ".ico")):
                continue
            if SKIP_RE.search(path) or SKIP_RE.search(item.get("alt", "") or ""):
                continue
            if not path.endswith(IMAGE_EXT) and "." in path.rsplit("/", 1)[-1]:
                continue
            try:
                if item.get("width") and int(re.sub(r"\D", "", item["width"]) or 999) < MIN_SIDE:
                    continue
            except ValueError:
                pass
            seen.add(url)
            out.append({"url": url, "page_kind": page["kind"], "page_url": page["url"],
                        "alt": " ".join((item.get("alt") or item.get("title") or "").split())[:200]})
    return out[:MAX_CANDIDATES]


def _dhash(image) -> str:
    small = image.convert("L").resize((9, 8))
    px = list(small.getdata()) if not hasattr(small, "get_flattened_data") else list(small.get_flattened_data())
    bits = "".join("1" if px[r * 9 + c] > px[r * 9 + c + 1] else "0" for r in range(8) for c in range(8))
    return f"{int(bits, 2):016x}"


def _jpeg(image, side: int, quality: int) -> bytes:
    from PIL import Image

    copy = image.copy()
    if copy.mode in ("RGBA", "LA", "P"):
        copy = copy.convert("RGBA")
        canvas = Image.new("RGB", copy.size, (255, 255, 255))
        canvas.paste(copy, mask=copy.split()[-1])
        copy = canvas
    elif copy.mode != "RGB":
        copy = copy.convert("RGB")
    copy.thumbnail((side, side))
    buffer = io.BytesIO()
    copy.save(buffer, "JPEG", quality=quality, optimize=True)  # ohne exif= → Metadaten bleiben draußen
    return buffer.getvalue()


def km_between(a: dict, b: dict) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


EXIF_KEYS = {"Kamera": ("Kamera-Modell", "Kamera", "Gerät"), "Aufnahme": ("Aufgenommen am", "Erstellt am"),
             "Software": ("Software", "Bearbeitet mit"), "Urheber": ("Urheber", "Autor", "Künstler", "Fotograf"),
             "Copyright": ("Copyright", "Rechte", "Urheberrecht"), "Quelle": ("Quelle", "Credit", "Bildnachweis"),
             "Ort": ("Ort",)}


def _exif(meta: dict | None) -> dict:
    fields = (meta or {}).get("fields") or {}
    out = {}
    for label, keys in EXIF_KEYS.items():
        for key in keys:
            if fields.get(key):
                out[label] = str(fields[key])[:120]
                break
    return out


async def _download(http: OsintHttp, item: dict) -> dict | None:
    from PIL import Image, UnidentifiedImageError

    from ..media import register_heif

    try:
        response = await http.get("web", item["url"], allow_any_public=True, max_redirects=3, timeout=15)
    except SourceDisabled:
        raise
    except SourceError:
        return None
    kind = response.headers.get("content-type", "").lower()
    data = response.content
    if (kind and not kind.startswith("image/")) or not data or len(data) > MAX_BYTES or "svg" in kind:
        return None
    register_heif()
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    if min(image.size) < MIN_SIDE:
        return None
    name = urlparse(item["url"]).path.rsplit("/", 1)[-1] or "bild.jpg"
    if "." not in name:
        name += "." + (image.format or "jpg").lower()
    try:
        meta = metadata.inspect(name, data)
    except Exception:  # noqa: BLE001 – Metadaten sind Zugabe
        meta = None
    return {**item, "width": image.width, "height": image.height, "bytes": len(data), "format": image.format or "",
            "hash": _dhash(image), "thumb": "data:image/jpeg;base64," + base64.b64encode(_jpeg(image, 420, 70)).decode(),
            "_probe": _jpeg(image, 1024, 82), "exif": _exif(meta), "gps": (meta or {}).get("gps"),
            "host": _host(item["url"])}


# --- KI-Bildanalyse ---------------------------------------------------------------------------------
VISION_SYSTEM = """Du beschreibst Fotos von der Website eines Unternehmens für eine Geschäftspartnerprüfung.
Antworte ausschließlich mit einem JSON-Objekt:
{"art": "team|person|buero|gebaeude|lager|produktion|produkt|fahrzeug|logo|grafik|dokument|zertifikat|karte|sonstiges",
 "beschreibung": "ein sachlicher Satz", "text_im_bild": "lesbarer Text wörtlich, höchstens 300 Zeichen",
 "personen": 0, "wirkt_wie_stockfoto": false, "stock_grund": "", "siegel": ["z. B. ISO 9001, TÜV"],
 "ortshinweise": ["Straßenschild, Kennzeichen, Wahrzeichen, Firmenschild"], "auffaelligkeiten": [""]}
Regeln: Identifiziere keine Personen, nenne keine Namen, schätze weder Alter, Herkunft noch Geschlecht. Beschreibe nur,
was sichtbar ist (z. B. „vier Personen in Bürokleidung an einem Besprechungstisch“). Text nur wörtlich übernehmen.
„wirkt_wie_stockfoto“ nur, wenn typische Merkmale vorliegen (inszeniert, perfekte Beleuchtung, generisches Motiv,
Wasserzeichen). Antworte auf Deutsch."""


def _clip(value, limit: int = 300) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def parse_vision(data: dict) -> dict:
    kind = str(data.get("art") or "sonstiges").lower().strip()
    kind = kind if kind in KIND_LABEL else "sonstiges"
    try:
        people = max(0, min(int(data.get("personen") or 0), 99))
    except (TypeError, ValueError):
        people = 0

    def texts(key: str, limit: int = 6) -> list[str]:
        return [_clip(x, 120) for x in data.get(key) or [] if isinstance(x, str) and x.strip()][:limit]

    return {"kind": kind, "kind_label": KIND_LABEL[kind], "description": _clip(data.get("beschreibung"), 300),
            "text": _clip(data.get("text_im_bild"), 300), "people": people,
            "stock_look": bool(data.get("wirkt_wie_stockfoto")), "stock_reason": _clip(data.get("stock_grund"), 200),
            "seals": texts("siegel"), "place_hints": texts("ortshinweise"), "notes": texts("auffaelligkeiten", 4)}


async def describe(core, target: tuple[str, str], image: dict, company: str) -> dict | None:
    from ..llm import LLMError
    from . import ai

    content = [{"type": "text", "text": f"Website von {company or image['host']}, Seite: {image['page_kind']}. "
                                        f"Alternativtext: {image['alt'] or '–'}"},
               ai.image_part(target[0], image["_probe"], "image/jpeg")]
    try:
        answer, _label = await ai.ask(core, target, [{"role": "system", "content": VISION_SYSTEM},
                                                     {"role": "user", "content": content}])
        return parse_vision(ai.json_from(answer))
    except LLMError as exc:
        return {"error": _clip(str(exc), 200)}
    except (ValueError, TypeError):
        return {"error": "Das Bildmodell hat keine auswertbare Antwort geliefert."}


# --- Rückwärtssuche -----------------------------------------------------------------------------------
def classify_match(host: str, own: set[str]) -> str:
    if not host or any(host == o or host.endswith("." + o) for o in own):
        return "own"
    if any(s in host for s in STOCK):
        return "stock"
    if any(s in host for s in SOCIAL_HOSTS):
        return "social"
    return "web"


def parse_web_detection(data: dict, own: set[str]) -> dict:
    response = ((data or {}).get("responses") or [{}])[0] or {}
    if response.get("error"):
        raise SourceError(f"Google Cloud Vision: {_clip(response['error'].get('message'), 160)}")
    web = response.get("webDetection") or {}
    matches: dict[str, dict] = {}
    for page in web.get("pagesWithMatchingImages") or []:
        url = str(page.get("url") or "")
        host = _host(url)
        kind = classify_match(host, own)
        if kind == "own" or host in matches:
            continue
        matches[host] = {"host": host, "url": url[:300], "kind": kind, "full": bool(page.get("fullMatchingImages"))}
    for image in web.get("fullMatchingImages") or []:
        host = _host(str(image.get("url") or ""))
        kind = classify_match(host, own)
        if kind in ("stock",) and host not in matches:
            matches[host] = {"host": host, "url": str(image.get("url"))[:300], "kind": kind, "full": True}
    ordered = sorted(matches.values(), key=lambda m: ({"stock": 0, "web": 1, "social": 2}[m["kind"]], not m["full"]))
    return {"matches": ordered[:12], "stock": [m["host"] for m in ordered if m["kind"] == "stock"],
            "elsewhere": [m["host"] for m in ordered if m["kind"] == "web" and m["full"]],
            "similar": len(web.get("visuallySimilarImages") or [])}


async def reverse(http: OsintHttp, key: str, image: dict, own: set[str]) -> dict:
    body = {"requests": [{"image": {"content": base64.b64encode(image["_probe"]).decode()},
                          "features": [{"type": "WEB_DETECTION", "maxResults": 20}]}]}
    data = await http.post_json("reverse_image", VISION_URL, body, {"X-Goog-Api-Key": key}, timeout=30)
    return parse_web_detection(data, own)


def _priority(image: dict) -> tuple:
    kind = (image.get("vision") or {}).get("kind", "")
    rank = 0 if kind in PEOPLE else 1 if kind in PLACES else 2 if kind in ("fahrzeug", "produkt", "sonstiges", "") else 9
    return rank, PAGE_ORDER.get(image["page_kind"], 9), -(image["width"] * image["height"])


# --- Ablauf ----------------------------------------------------------------------------------------
async def investigate(core, http: OsintHttp, pages: list[dict], report: Report, company: str, host: str,
                      reverse_key: str = "", reverse_max: int = 6) -> dict:
    from . import ai

    found = candidates(pages)
    section: dict = {"checked": len(found), "items": [], "vision": None, "reverse": None}
    if not found:
        report.sections["images"] = section
        return section
    loaded = [img for img in await asyncio.gather(*(_download(http, item) for item in found)) if img]
    unique, hashes = [], set()
    for img in loaded:  # dieselbe Grafik in mehreren Größen nur einmal
        if img["hash"] not in hashes:
            hashes.add(img["hash"])
            unique.append(img)
    images = unique[:MAX_IMAGES]
    for n, img in enumerate(images, 1):
        img["id"] = f"F{n}"
    own = {host, *(img_host for img_host in {i["host"] for i in images} if host and host in img_host)}

    target = ai.vision_model(core)
    if target and images:
        section["vision"] = {"provider": target[0], "model": target[1]}
        lock = asyncio.Semaphore(3)

        async def look(img: dict) -> None:
            async with lock:
                img["vision"] = await describe(core, target, img, company)

        await asyncio.gather(*(look(img) for img in images[:MAX_VISION]))
        errors = [img["vision"]["error"] for img in images if (img.get("vision") or {}).get("error")]
        if errors and len(errors) == len([i for i in images[:MAX_VISION]]):
            section["vision"]["error"] = errors[0]
            report.errors.append({"source": "", "source_name": "KI-Bildanalyse", "message": errors[0]})
        for img in images:
            if (img.get("vision") or {}).get("error"):
                img.pop("vision")

    if reverse_key and images and http.enabled("reverse_image"):
        chosen = [img for img in sorted(images, key=_priority)
                  if (img.get("vision") or {}).get("kind") not in ("logo", "grafik", "karte", "zertifikat", "dokument")
                  ][:max(0, reverse_max)]
        section["reverse"] = {"searched": len(chosen)}
        lock = asyncio.Semaphore(2)

        async def search(img: dict) -> None:
            async with lock:
                try:
                    img["reverse"] = await reverse(http, reverse_key, img, own)
                except SourceError as exc:
                    img["reverse"] = {"error": _clip(str(exc), 200)}

        await asyncio.gather(*(search(img) for img in chosen))
        failed = [img["reverse"]["error"] for img in chosen if (img.get("reverse") or {}).get("error")]
        if failed and len(failed) == len(chosen):
            report.error("reverse_image", failed[0])
            section["reverse"]["error"] = failed[0]

    site = report.sections.get("site") or {}
    for img in images:
        img.pop("_probe", None)
        if img.get("gps") and site.get("found"):
            img["gps_km"] = round(km_between(img["gps"], site), 1)
    section["items"] = images
    report.sections["images"] = section
    evaluate(report, section, company or host)
    return section


def evaluate(report: Report, section: dict, company: str) -> None:
    images = section["items"]
    if not images:
        return
    class _Cites(dict):  # Fundstellen nur für Bilder, die ein Befund tatsächlich nennt
        def __missing__(self, key):
            img = next(i for i in images if i["id"] == key)
            self[key] = report.cite("web", f"Bild {img['id']} der Website ({img['page_kind']})", img["url"])
            return self[key]

    cites = _Cites()
    stock_people, stock_places, stock_other, elsewhere = [], [], [], []
    for img in images:
        kind = (img.get("vision") or {}).get("kind", "")
        rev = img.get("reverse") or {}
        credit = " ".join(img.get("exif", {}).values()).lower()
        agencies = rev.get("stock") or [w for w in STOCK_WORDS if w in credit][:3]
        if agencies:
            (stock_people if kind in PEOPLE else stock_places if kind in PLACES else
             stock_other if not kind or kind == "sonstiges" else []).append((img, agencies))
            img["stock"] = agencies[:4]
        if rev.get("elsewhere") and kind in PEOPLE | PLACES:
            elsewhere.append((img, rev["elsewhere"]))
    if stock_people:
        report.add("mittel", "Bilder", "Personenfotos der Website stammen von Bildagenturen",
                   "; ".join(f"{img['id']} ({(img.get('vision') or {}).get('kind_label', 'Foto')}, Seite "
                             f"„{img['page_kind']}“): {', '.join(a)}" for img, a in stock_people[:4])
                   + ". Wer sein Team mit Stockfotos zeigt, hat womöglich keins – ein klassisches Merkmal unechter "
                     "Firmenauftritte.", "Echte Ansprechpartner per Videotelefonat oder vor Ort kennenlernen.",
                   [cites[img["id"]] for img, _a in stock_people[:4]])
    if stock_places:
        report.add("niedrig", "Bilder", "Büro- oder Gebäudefotos stammen von Bildagenturen",
                   "; ".join(f"{img['id']} ({(img.get('vision') or {}).get('kind_label', 'Foto')}): {', '.join(a)}"
                             for img, a in stock_places[:4]) + ". Die gezeigten Räume gehören vermutlich nicht der Firma.",
                   "Mit dem Gebäude am Firmensitz (3D-Modell) vergleichen.", [cites[img["id"]] for img, _a in stock_places[:4]])
    if stock_other:
        report.add("niedrig", "Bilder", "Fotos der Website stammen von Bildagenturen",
                   "; ".join(f"{img['id']} (Seite „{img['page_kind']}“, {img['alt']}): {', '.join(a)}" if img.get("alt")
                             else f"{img['id']} (Seite „{img['page_kind']}“): {', '.join(a)}" for img, a in stock_other[:4])
                   + ". Für Werbebilder üblich – nicht aber für Fotos, die Team, Räume oder Betrieb zeigen sollen.",
                   "Ansehen, was die Bilder darstellen sollen.", [cites[img["id"]] for img, _a in stock_other[:4]])
    if elsewhere:
        report.add("niedrig", "Bilder", "Fotos der Website erscheinen auch auf fremden Websites",
                   "; ".join(f"{img['id']}: {', '.join(hosts[:4])}" for img, hosts in elsewhere[:4])
                   + ". Möglich sind Partner, Presseberichte – oder eine kopierte Website.",
                   "Fundstellen öffnen und prüfen, wer das Bild zuerst veröffentlicht hat.",
                   [cites[img["id"]] for img, _h in elsewhere[:4]])
    far = [img for img in images if img.get("gps_km") is not None and img["gps_km"] > 30
           and (img.get("vision") or {}).get("kind", "") not in ("produkt", "logo", "grafik")]
    if far:
        report.add("niedrig", "Bilder", "Fotos wurden weit entfernt vom Firmensitz aufgenommen",
                   "; ".join(f"{img['id']}: GPS-Position {img['gps_km']:.0f} km vom Sitz" for img in far[:4])
                   + ". Bei Fotos von Gebäude, Büro oder Team ist das unerwartet.",
                   "Fragen, wo die gezeigten Räume liegen.", [cites[img["id"]] for img in far[:4]])
    with_gps = [img for img in images if img.get("gps")]
    if with_gps:
        report.add("info", "Bilder", f"{len(with_gps)} Foto(s) der Website enthalten eine GPS-Position",
                   ", ".join(f"{img['id']}: {img['gps']['lat']:.4f}, {img['gps']['lon']:.4f}" for img in with_gps[:4]),
                   "Für eigene Websites: Metadaten vor dem Hochladen entfernen.", [cites[img["id"]] for img in with_gps[:4]])
    seals = sorted({s for img in images for s in (img.get("vision") or {}).get("seals", [])})
    if seals:
        report.add("info", "Bilder", "Website zeigt Siegel und Zertifikate: " + ", ".join(seals[:6]),
                   "Erkannt von der KI-Bildanalyse. Siegel lassen sich leicht kopieren.",
                   "Zertifikatsnummer anfordern und beim Aussteller (z. B. TÜV, DEKRA, IQNet) prüfen.",
                   [cites[img["id"]] for img in images if (img.get("vision") or {}).get("seals")][:4])
    looks = [img for img in images if (img.get("vision") or {}).get("stock_look")
             and (img.get("vision") or {}).get("kind") in PEOPLE and not img.get("reverse")]
    if looks and not section.get("reverse"):
        report.add("info", "Bilder", "Personenfotos wirken wie Stockfotos (KI-Einschätzung)",
                   ", ".join(img["id"] for img in looks[:4]) + ". Eine Rückwärtssuche würde Klarheit bringen.",
                   "Google-Cloud-Vision-Schlüssel hinterlegen (Einstellungen → OSINT) oder Bild von Hand suchen.",
                   [cites[img["id"]] for img in looks[:4]])
    described = sum(1 for img in images if img.get("vision"))
    report.fact("Bilder der Website", f"{len(images)} ausgewertet" + (f", {described} per KI beschrieben" if described else "")
                + (f", {sum(1 for i in images if i.get('reverse') and not i['reverse'].get('error'))} rückwärts gesucht"
                   if section.get("reverse") else ""))
