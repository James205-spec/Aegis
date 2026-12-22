"""Was die Website über die Firma verrät: Impressum, Kontakt, Über-uns, verlinkte Profile und Bilder.

Ablauf:
1. Startseite laden und die Links auf Impressum, Kontakt und Über-uns/Team finden (höchstens acht Seiten).
2. Impressum auslesen – erst mit Regeln (Anschrift, Registergericht und -nummer, USt-IdNr., Vertretung,
   Telefon, E-Mail), dann mit dem Sprachmodell, falls Angaben fehlen. Jede Angabe des Modells muss wörtlich im
   Impressum stehen, sonst wird sie verworfen.
3. Verlinkte Profile in sozialen Netzwerken einsammeln (LinkedIn-Firmenseite, Xing, Facebook, Instagram, X,
   YouTube, TikTok, GitHub, kununu, Trustpilot) und mit Firmenname und Wikidata abgleichen. Die Netzwerke selbst
   werden nicht abgerufen (deren Nutzungsbedingungen verbieten automatisierte Abrufe).
4. Die Bilder der Seiten einsammeln – ausgewertet in ``images.py``.

Abgerufen wird nur, was jeder Besucher sieht: keine Formulare, keine Anmeldung, keine verborgenen Bereiche.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlparse

from . import names
from .net import OsintHttp, SourceDisabled, SourceError
from .register import REGISTER_NO
from .report import Report

log = logging.getLogger("aegis.osint")

MAX_PAGES = 8
MAX_HTML = 2_000_000
PAGE_KINDS = {
    "imprint": ("impressum", "imprint", "legal-notice", "legal notice", "legalnotice", "anbieterkennzeichnung",
                "mentions-legales", "mentions légales", "site-notice", "colofon", "pflichtangaben", "rechtliches",
                "rechtliche-hinweise", "rechtliche hinweise", "anbieterinformation"),
    "contact": ("kontakt", "contact", "anfahrt", "standort", "standorte", "locations"),
    "about": ("über uns", "ueber-uns", "uber-uns", "ueber_uns", "about", "unternehmen", "company", "wir-ueber-uns",
              "wer-wir-sind", "who-we-are", "historie", "geschichte"),
    "team": ("team", "mitarbeiter", "ansprechpartner", "management", "geschäftsführung", "geschaeftsfuehrung",
             "leadership", "people", "karriere", "jobs"),
}
IMPRINT_GUESSES = ("/impressum", "/de/impressum", "/impressum.html", "/impressum.php", "/imprint", "/kontakt/impressum")
# Viele Firewalls weisen Abrufe ohne „Mozilla“ und ohne Accept-Kopfzeilen ab. Ægis gibt sich trotzdem offen zu erkennen.
WEB_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Aegis-OSINT/1.0; passive Recherche in oeffentlichen Quellen)",
               "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", "Accept-Language": "de-DE,de;q=0.9,en;q=0.6"}
LEGAL_FORM = (r"GmbH\s*&\s*Co\.\s*KG(?:aA)?|gGmbH|GmbH|UG\s*\(haftungsbeschränkt\)|UG|AG\s*&\s*Co\.\s*KG|KGaA|AG|SE|"
              r"OHG|KG|e\.\s?K\.|e\.\s?Kfm\.|e\.\s?V\.|eG|PartG(?:\s?mbB)?|GbR|Ltd\.?|Limited|S\.à\s?r\.l\.|B\.V\.|"
              r"Inc\.|LLC|S\.A\.|S\.L\.")
NAME_RE = re.compile(rf"([A-ZÄÖÜ0-9][\wÄÖÜäöüß&.,'’+\-]*(?:\s+[\wÄÖÜäöüß&.,'’+\-]+){{0,7}}?\s+(?:{LEGAL_FORM}))(?=$|[\s,;)])")
STREET_WORDS = (r"straße|strasse|str\.|weg|allee|platz|ring|gasse|damm|ufer|chaussee|kai|markt|steig|pfad|tor|hof|"
                r"berg|graben|wall|deich|park|brücke|bruecke|feld|garten|stieg|twiete|kamp|wiese|anger|zeile|promenade|"
                r"landstraße|landstrasse|höhe|hoehe|grund|bogen")
STREET_RE = re.compile(rf"^(?:[A-ZÄÖÜa-zäöü][\wÄÖÜäöüß.'\- ]{{1,60}}(?:{STREET_WORDS})|(?:Am|An der|An den|Auf der|"
                       rf"Im|In der|Zum|Zur|Unter den|Alte|Neue|Große|Kleine)\s[\wÄÖÜäöüß.'\- ]{{2,50}})"
                       r"\s*\d{1,4}\s?[a-zA-Z]?(?:\s?[-–/]\s?\d{1,4}\s?[a-zA-Z]?)?$", re.I)
# Straßennamen ohne typisches Wort („Hafenkante 7“, „Rosental 12“): nur direkt über einer PLZ-Zeile anerkannt
LOOSE_STREET_RE = re.compile(r"^[A-ZÄÖÜ][a-zäöüß][\wÄÖÜäöüß.'\- ]{1,48}\s\d{1,4}\s?[a-zA-Z]?(?:\s?[-–/]\s?\d{1,4}\s?[a-zA-Z]?)?$")
COUNTRY_TAIL = r"(?:\s*[,|·•–-]?\s*(?:Deutschland|Germany|Österreich|Austria|Schweiz|Switzerland|DE|AT|CH))?"
POSTAL_RE = re.compile(r"^(?:(?:D|DE|A|AT|CH)\s?-\s?)?(\d{4,5})\s+([A-ZÄÖÜ][\wÄÖÜäöüß.\-]+(?:[ /][\wÄÖÜäöüß.()\-]+){0,3}?)"
                       + COUNTRY_TAIL + "$")
INLINE_ADDRESS = re.compile(rf"([A-ZÄÖÜ][\wÄÖÜäöüß.'\- ]{{2,60}}?(?:{STREET_WORDS})?\s\d{{1,4}}\s?[a-zA-Z]?)\s*[,|·•–-]\s*"
                            r"(?:(?:D|DE|A|AT|CH)\s?-\s?)?(\d{4,5})[ \t]+([A-ZÄÖÜ][\wÄÖÜäöüß\-]+(?:[ \t](?:an der|am|im|bei)?[ \t]?"
                            r"[A-ZÄÖÜ][\wÄÖÜäöüß\-]+)?)", re.I)
COURT_RE = re.compile(r"(?:Registergericht|Amtsgericht|Handelsregister(?:gericht)?|Register\s?court|AG)\s*[:\-]?\s*"
                      r"(?:Amtsgericht|AG)?\s*([A-ZÄÖÜ][\wÄÖÜäöüß\-]+(?:\s?\([\wÄÖÜäöüß\- ]+\))?(?:\s(?:am|an der|im)\s"
                      r"[A-ZÄÖÜ][\wäöüß]+)?)")
VAT_RE = re.compile(r"\b(?:DE\s?\d{3}\s?\d{3}\s?\d{3}|ATU\s?\d{8}|CHE[-\s]?\d{3}\.?\d{3}\.?\d{3}(?:\s?MWST)?|"
                    r"(?:NL|BE|LU|FR|IT|ES|PL|DK|SE|FI|CZ|PT|IE)\s?[0-9A-Z]{8,12})\b")
VAT_LABEL = re.compile(r"(?:USt\.?[\s\-]*Id|Umsatzsteuer|VAT|UID|Steuernummer|MwSt)", re.I)
MANAGER_RE = re.compile(r"(?:Geschäftsführ(?:erinnen|erin|er:innen|er\*innen|ende|ung|er)|Vertreten\s+durch(?:\s+(?:den|die)\s+"
                        r"Geschäftsführer(?:in)?)?|Vertretungsberechtigte[r]?(?:\s+Geschäftsführer(?:in)?)?|Vorstand|"
                        r"Inhaber(?:in)?|Managing\s+Directors?|Represented\s+by|CEO)\s*[:\-–]?\s*(.{3,200})", re.I)
PHONE_RE = re.compile(r"(?:Tel(?:efon)?\.?|Phone|Fon|T)\s*[:.]?\s*(\+?\(?\d[\d ()/\-–.]{5,22}\d)")
EMAIL_RE = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)*\.[a-z]{2,24}", re.I)
TITLES = re.compile(r"^(?:Herr|Frau|Hr\.|Fr\.|Mr\.?|Mrs\.?|Ms\.?)\s+", re.I)

# --- Soziale Netzwerke ------------------------------------------------------------------------------
SOCIAL = (
    ("linkedin", "LinkedIn", re.compile(r"linkedin\.com/(company|school|showcase)/([^/?#\s]+)", re.I), "company"),
    ("linkedin", "LinkedIn", re.compile(r"linkedin\.com/in/([^/?#\s]+)", re.I), "person"),
    ("xing", "Xing", re.compile(r"xing\.com/(pages|companies)/([^/?#\s]+)", re.I), "company"),
    ("xing", "Xing", re.compile(r"xing\.com/profile/([^/?#\s]+)", re.I), "person"),
    ("facebook", "Facebook", re.compile(r"facebook\.com/(?!sharer|share|dialog|plugins|tr[/?]|events/|groups/|"
                                        r"login|policy|privacy)(?:pg/)?([^/?#\s]+)", re.I), "company"),
    ("instagram", "Instagram", re.compile(r"instagram\.com/(?!p/|reel/|explore/|accounts/)([^/?#\s]+)", re.I), "company"),
    ("x", "X (Twitter)", re.compile(r"(?:twitter|x)\.com/(?!intent|share|home|hashtag|i/|search)([^/?#\s]+)", re.I),
     "company"),
    ("youtube", "YouTube", re.compile(r"youtube\.com/(?:(@[^/?#\s]+)|channel/([^/?#\s]+)|c/([^/?#\s]+)|"
                                      r"user/([^/?#\s]+))", re.I), "company"),
    ("tiktok", "TikTok", re.compile(r"tiktok\.com/(@[^/?#\s]+)", re.I), "company"),
    ("github", "GitHub", re.compile(r"github\.com/(?!sponsors|about|features|pricing|login)([^/?#\s]+)", re.I),
     "company"),
    ("kununu", "kununu", re.compile(r"kununu\.com/(?:de|at|ch)/([^/?#\s]+)", re.I), "company"),
    ("trustpilot", "Trustpilot", re.compile(r"trustpilot\.com/review/([^/?#\s]+)", re.I), "company"),
)
SOCIAL_LABEL = {p: label for p, label, _r, _k in SOCIAL}
PROFILE_URL = {"linkedin": "https://www.linkedin.com/company/{}", "facebook": "https://www.facebook.com/{}",
               "instagram": "https://www.instagram.com/{}", "x": "https://x.com/{}",
               "youtube": "https://www.youtube.com/channel/{}", "tiktok": "https://www.tiktok.com/@{}",
               "github": "https://github.com/{}", "xing": "https://www.xing.com/pages/{}"}
PLACEHOLDERS = {"yourpage", "your-page", "username", "yourusername", "your-username", "yourcompany", "your-company",
                "yourname", "your-name", "company", "page", "pages", "example", "themeforest", "envato", "wordpress",
                "elementor", "facebook", "twitter", "instagram", "linkedin", "profile", "account", "handle", "user",
                "channel", "yourchannel", "demo", "test", "name", "brand", "#", "@", "@username", "@yourhandle"}


class _Page(HTMLParser):
    """Sammelt sichtbaren Text, Links, Bilder und Meta-Angaben einer HTML-Seite."""

    BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "address",
             "section", "article", "header", "footer", "table", "dd", "dt", "hr", "nav", "aside", "main", "figure",
             "figcaption", "blockquote", "form", "span_block"}
    SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "head_title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.images: list[dict] = []
        self.meta: dict[str, str] = {}
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._link: list | None = None
        self.jsonld: list[str] = []  # strukturierte Daten (schema.org), oft mit der Geschäftsanschrift
        self._ld: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "ld+json" in a.get("type", "").lower():
            self._ld = []
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and a.get("href"):
            self._link = [a["href"], ""]
        elif tag in ("img", "source"):
            src = a.get("src") or a.get("data-src") or a.get("data-lazy-src") or a.get("data-original") or ""
            srcset = a.get("srcset") or a.get("data-srcset") or ""
            if srcset:  # größte Variante nehmen
                best, width = "", -1
                for item in srcset.split(","):
                    bits = item.strip().split()
                    if not bits:
                        continue
                    size = int(re.sub(r"\D", "", bits[1]) or 0) if len(bits) > 1 else 0
                    if size > width:
                        best, width = bits[0], size
                src = best or src
            if src and not src.startswith("data:"):
                self.images.append({"src": src, "alt": a.get("alt", "")[:200], "title": a.get("title", "")[:200],
                                    "width": a.get("width", ""), "height": a.get("height", ""),
                                    "pos": len(self.parts)})  # Stelle im Text: Was steht direkt beim Bild?
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in ("og:image", "og:title", "og:site_name", "description", "og:description", "twitter:image",
                       "author", "generator", "geo.position", "geo.placename", "icbm"):
                self.meta.setdefault(key, a.get("content", "")[:500])
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "script" and self._ld is not None:
            if len(self.jsonld) < 12:
                self.jsonld.append("".join(self._ld)[:200_000])
            self._ld = None
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._link is not None:
            self.links.append((self._link[0], " ".join(self._link[1].split())[:120]))
            self._link = None
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._ld is not None:
            self._ld.append(data)
        if self._skip:
            return
        self.parts.append(data)
        if self._link is not None:
            self._link[1] += data

    def text(self) -> str:
        raw = "".join(self.parts).replace("\xa0", " ")
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        out: list[str] = []
        for line in lines:
            if line or (out and out[-1]):
                out.append(line)
        return "\n".join(out).strip()


def parse_html(html: str) -> _Page:
    page = _Page()
    try:
        page.feed(html[:MAX_HTML])
        page.close()
    except Exception:  # noqa: BLE001 – kaputtes HTML liefert eben weniger
        pass
    return page


def _same_site(url: str, host: str) -> bool:
    other = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return bool(other) and (other == host or other.endswith("." + host))


def classify_link(href: str, text: str) -> str | None:
    probe = f"{urlparse(href).path.lower()} {text.lower()}"
    for kind in ("imprint", "contact", "team", "about"):
        if any(word in probe for word in PAGE_KINDS[kind]):
            return kind
    return None


def decode(response) -> str:
    """HTML richtig dekodieren: Ältere Firmenseiten in ISO-8859-1 nennen den Zeichensatz oft nur im ``<meta>`` –
    ohne das wird aus „Straße“ ein „Stra�e“ und keine Regel findet mehr die Anschrift."""
    content_type = response.headers.get("content-type", "").lower()
    if "charset=" in content_type:
        return response.text
    raw = response.content[:MAX_HTML]
    meta = re.search(rb"""<meta[^>]+charset=["']?([\w\-]+)""", raw[:4096], re.I)
    if meta:
        try:
            return raw.decode(meta.group(1).decode("ascii", "ignore"), errors="replace")
        except LookupError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


async def _fetch(http: OsintHttp, url: str, redirects: int = 4) -> tuple[str, str] | None:
    """Lädt eine HTML-Seite. Liefert (endgültige Adresse, HTML) oder ``None``."""
    try:
        response = await http.get("web", url, allow_any_public=True, max_redirects=redirects,
                                  ok=tuple(range(200, 500)), timeout=15, headers=WEB_HEADERS)
    except SourceDisabled:
        raise
    except SourceError:
        return None
    if response.status_code != 200 or "html" not in response.headers.get("content-type", "html").lower():
        return None
    return str(response.url), decode(response)[:MAX_HTML]


# --- Impressum lesen --------------------------------------------------------------------------------
def _clean_name(text: str) -> str:
    text = TITLES.sub("", text.strip(" .,:;–-"))
    text = re.sub(r"^(?:Dr\.|Prof\.|Dipl\.-\w+\.?)\s+", lambda m: m.group(0), text)
    return text.strip()


def _people(raw: str) -> list[str]:
    raw = re.split(r"(?:Registergericht|Amtsgericht|Handelsregister|Register|USt|Sitz|Telefon|Tel\.|E-Mail|Kontakt|"
                   r"Verantwortlich|Steuer|Aufsichtsrat)", raw, maxsplit=1, flags=re.I)[0]
    out = []
    for part in re.split(r",|;| und | & | sowie | and |/|\||·|•", raw):
        name = _clean_name(part)
        words = name.split()
        if 2 <= len(words) <= 5 and all(w[:1].isupper() or w.lower() in ("von", "van", "de", "zu", "der", "den")
                                        for w in words) and not re.search(r"\d|@|GmbH|\bAG\b", name):
            out.append(name)
    return list(dict.fromkeys(out))[:6]


def parse_imprint(text: str) -> dict:
    """Liest die Pflichtangaben aus dem Text eines Impressums (Regeln, ohne KI)."""
    text = re.sub(r"\s*[\[(]\s*(?:at|ät)\s*[\])]\s*", "@", text, flags=re.I)
    text = re.sub(r"\s*[\[(]\s*(?:dot|punkt)\s*[\])]\s*", ".", text, flags=re.I)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    out: dict = {"name": "", "street": "", "postal_code": "", "city": "", "co": "", "po_box": False,
                 "register_court": "", "register_type": "", "register_number": "", "vat_id": "", "management": [],
                 "phone": "", "email": ""}
    for line in lines[:80]:
        match = NAME_RE.search(line)
        if match and len(line) < 140 and not re.search(r"(?:gemäß|nach|Registergericht|Haftung|Inhalte)\s", line[:match.start()]):
            out["name"] = " ".join(match.group(1).split())
            break
    for i, line in enumerate(lines):
        postal = POSTAL_RE.match(line)
        if postal:
            for back in (1, 2):
                if i - back >= 0 and STREET_RE.match(lines[i - back]):
                    out.update(street=lines[i - back], postal_code=postal.group(1), city=postal.group(2).strip())
                    if i - back - 1 >= 0 and lines[i - back - 1].lower().startswith("c/o"):
                        out["co"] = lines[i - back - 1]
                    break
            if out["postal_code"]:
                break
            if i > 0 and LOOSE_STREET_RE.match(lines[i - 1]) and not re.search(
                    rf"(?:{LEGAL_FORM})\b|Postfach|Tel|Fax|HRB|HRA", lines[i - 1]):
                out.update(street=lines[i - 1], postal_code=postal.group(1), city=postal.group(2).strip())
                break
            if i > 0 and re.match(r"^(?:Postfach|PF|P\.O\. Box)\s*\d+", lines[i - 1], re.I):
                out.update(po_box=True, postal_code=postal.group(1), city=postal.group(2).strip(), street=lines[i - 1])
                break
    if not out["postal_code"]:
        inline = INLINE_ADDRESS.search(text)
        if inline and STREET_RE.match(inline.group(1).strip()):
            out.update(street=inline.group(1).strip(), postal_code=inline.group(2), city=inline.group(3).strip())
    if re.search(r"\bc/o\b", text, re.I) and not out["co"]:
        co = re.search(r"c/o\s+[^\n,]{3,80}", text, re.I)
        out["co"] = co.group(0).strip() if co else "c/o"
    if re.search(r"\b(?:Postfach|P\.O\. Box)\s*\d+", out["street"], re.I):
        out["po_box"] = True
    number = REGISTER_NO.search(text)
    if number:
        out["register_type"] = number.group(1).upper().replace("GNR", "GnR")
        out["register_number"] = number.group(2)
        window = text[max(0, number.start() - 160):number.end() + 160]
        for court in COURT_RE.finditer(window):
            if court.group(1).lower() not in ("hrb", "hra", "pr", "vr", "gnr", "nr", "nummer", "registernummer"):
                out["register_court"] = court.group(1).strip()
                break
    for match in VAT_RE.finditer(text):
        before = text[max(0, match.start() - 90):match.start()]
        if VAT_LABEL.search(before) or match.group(0).upper().startswith(("DE", "ATU", "CHE")):
            out["vat_id"] = re.sub(r"[\s.\-]", "", match.group(0)).upper().replace("MWST", "")
            break
    for line in lines:
        manager = MANAGER_RE.search(line)
        if manager:
            found = _people(manager.group(1))
            if not found and lines.index(line) + 1 < len(lines):
                found = _people(lines[lines.index(line) + 1])
            if found:
                out["management"] = found
                break
    phone = PHONE_RE.search(text)
    if phone:
        out["phone"] = " ".join(phone.group(1).split())[:40]
    emails = [e for e in EMAIL_RE.findall(text) if not e.lower().endswith((".png", ".jpg", ".gif", ".webp"))]
    if emails:
        out["email"] = emails[0][:120]
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9äöüß@.+]", "", (text or "").lower().replace("strasse", "straße"))


def _in_text(value: str, text_norm: str) -> bool:
    probe = _norm(value)
    return bool(probe) and probe in text_norm


AI_SYSTEM = """Du liest das Impressum (Anbieterkennzeichnung nach § 5 DDG) einer Firmen-Website.
Gib ausschließlich ein JSON-Objekt zurück, mit genau diesen Schlüsseln:
{"firma": "", "strasse": "", "plz": "", "ort": "", "land": "", "registergericht": "", "registerart": "",
 "registernummer": "", "ust_id": "", "vertretung": [""], "telefon": "", "email": ""}
Regeln: Übernimm Angaben nur, wenn sie wörtlich im Text stehen – nichts ergänzen, nichts raten. Fehlt etwas, bleibt
der Wert leer. Die Anschrift ist die Geschäftsanschrift der Firma (nicht die eines Datenschutzbeauftragten, Hosters
oder einer Agentur). registerart ist z. B. HRB oder HRA. vertretung sind die vertretungsberechtigten Personen."""


async def ai_imprint(core, text: str) -> dict | None:
    """Lässt das Sprachmodell das Impressum lesen. Jede Angabe muss wörtlich im Text stehen."""
    from ..llm import LLMError
    from . import ai

    target = ai.text_model(core)
    if target is None or len(text) < 40:
        return None
    try:
        answer, _label = await ai.ask(core, target, [{"role": "system", "content": AI_SYSTEM},
                                                     {"role": "user", "content": text[:12000]}])
        data = ai.json_from(answer)
    except (LLMError, ValueError, TypeError) as exc:
        log.info("Impressum per KI nicht lesbar: %s", exc)
        return None
    except Exception:  # noqa: BLE001 – Zugabe, darf die Recherche nicht stören
        log.exception("Impressum per KI fehlgeschlagen")
        return None
    norm = _norm(text)

    def checked(key: str) -> str:
        value = str(data.get(key) or "").strip()[:160]
        return value if value and _in_text(value, norm) else ""

    people = [str(p).strip() for p in data.get("vertretung") or [] if isinstance(p, str) and _in_text(p, norm)]
    register_type = str(data.get("registerart") or "").strip().upper()[:4]
    number = re.sub(r"\D", "", str(data.get("registernummer") or ""))
    return {"name": checked("firma"), "street": checked("strasse"), "postal_code": checked("plz"),
            "city": checked("ort"), "country": checked("land"), "register_court": checked("registergericht"),
            "register_type": register_type if register_type in ("HRB", "HRA", "PR", "GNR", "VR") else "",
            "register_number": number if number and number in re.sub(r"\D", "", text) else "",
            "vat_id": re.sub(r"[\s.\-]", "", checked("ust_id")).upper(), "management": people[:6],
            "phone": checked("telefon"), "email": checked("email"), "model": target[1]}


def merge_imprint(rules: dict, model: dict | None) -> dict:
    """Regeln zuerst; das Modell füllt nur Lücken. Merkt sich, was woher stammt."""
    out = dict(rules)
    out["method"] = "Regeln"
    if not model:
        return out
    used = []
    if not rules.get("postal_code") and model.get("postal_code") and model.get("city"):
        out.update(street=model.get("street", ""), postal_code=model["postal_code"], city=model["city"])
        used.append("Anschrift")
    for key, label in (("name", "Firma"), ("register_court", "Registergericht"), ("vat_id", "USt-IdNr."),
                       ("phone", "Telefon"), ("email", "E-Mail")):
        if not out.get(key) and model.get(key):
            out[key] = model[key]
            used.append(label)
    if not out.get("register_number") and model.get("register_number"):
        out.update(register_number=model["register_number"], register_type=model.get("register_type") or "HRB")
        used.append("Registernummer")
    if not out.get("management") and model.get("management"):
        out["management"] = model["management"]
        used.append("Vertretung")
    if model.get("country"):
        out["country"] = model["country"]
    out["ai_fields"] = used
    out["method"] = "Regeln und KI" if used else "Regeln (KI bestätigt)"
    out["ai_model"] = model.get("model", "")
    return out


# --- Soziale Netzwerke ------------------------------------------------------------------------------
def extract_social(links: list[tuple[str, str]]) -> list[dict]:
    found: dict[tuple, dict] = {}
    for href, _text in links:
        href = unescape(href).strip()
        if not re.match(r"https?://", href, re.I) and not href.startswith("//"):
            continue
        for platform, label, pattern, kind in SOCIAL:
            match = pattern.search(href)
            if not match:
                continue
            groups = [g for g in match.groups() if g]
            handle = groups[-1] if groups else ""
            if platform == "facebook" and handle.lower() == "profile.php":
                handle = (parse_qs(urlparse(href).query).get("id") or [""])[0]
            handle = handle.strip().rstrip(".")
            key = (platform, kind, handle.lower())
            if key not in found:
                found[key] = {"platform": platform, "label": label, "kind": kind, "handle": handle[:80],
                              "url": href[:300], "placeholder": handle.lower().lstrip("@") in PLACEHOLDERS
                              or handle.lower() in PLACEHOLDERS or not handle}
            break
    return list(found.values())


def handle_fits(handle: str, company: str, host: str) -> bool:
    """Passt ein Profilname zur Firma? („polarstern-logistik“ zu „Polarstern Logistik GmbH“ – ja.)"""
    probe = re.sub(r"[^a-z0-9]", "", names.key(handle.replace("-", " ").replace("_", " ").lstrip("@")).replace(" ", ""))
    if not probe or probe.isdigit() or probe.startswith("uc") and len(probe) > 20:
        return True  # reine Kennungen (z. B. YouTube-Kanal-IDs) lassen sich nicht vergleichen
    words = [w for w in names.tokens(company) if len(w) >= 4]
    label = re.sub(r"[^a-z0-9]", "", (host or "").split(".")[0])
    return any(w in probe for w in words) or (len(label) >= 4 and (label in probe or probe in label)) \
        or (len(probe) >= 4 and probe in re.sub(r"[^a-z0-9]", "", names.key(company)))


def evaluate_social(report: Report, profiles: list[dict], company: str, host: str, wikidata: dict | None,
                    cite: int | None) -> dict:
    company_profiles = [p for p in profiles if p["kind"] == "company" and not p["placeholder"]]
    persons = [p for p in profiles if p["kind"] == "person"]
    placeholders = [p for p in profiles if p["placeholder"]]
    for profile in company_profiles:
        profile["fits"] = handle_fits(profile["handle"], company, host) if company or host else True
    section = {"profiles": company_profiles, "person_profiles": len(persons), "placeholders": placeholders,
               "wikidata": {}, "mismatch": []}
    wd_social = (wikidata or {}).get("social") or {}
    if wd_social:
        section["wikidata"] = {p: {"handle": h, "url": PROFILE_URL.get(p, "").format(h) if PROFILE_URL.get(p) else ""}
                               for p, h in wd_social.items()}
        for platform, handle in wd_social.items():
            site_handles = [p["handle"].lower().lstrip("@") for p in company_profiles if p["platform"] == platform]
            if site_handles and handle.lower().lstrip("@") not in site_handles:
                section["mismatch"].append({"platform": platform, "label": SOCIAL_LABEL.get(platform, platform),
                                            "website": site_handles[0], "wikidata": handle})
    if placeholders:
        report.add("mittel", "Social Media", "Platzhalter statt echter Profil-Links",
                   "Die Website verlinkt " + ", ".join(f"{p['label']} „{p['url'][:60]}“" for p in placeholders[:4])
                   + ". Solche Links stammen aus Website-Vorlagen, die nie angepasst wurden – typisch für schnell "
                     "aufgesetzte oder unechte Firmenauftritte.",
                   "Prüfen, ob die Firma tatsächlich am Markt auftritt (Referenzen, Kundenstimmen, Register).", cite)
    foreign = [p for p in company_profiles if not p["fits"]]
    if foreign:
        report.add("niedrig", "Social Media", "Verlinkte Profile tragen einen fremden Namen",
                   "; ".join(f"{p['label']}: „{p['handle']}“" for p in foreign[:4])
                   + f" – passt nicht zu „{company or host}“. Möglich sind eine Marke, ein früherer Name oder eine "
                     "kopierte Website.", "Profile von Hand öffnen und mit Firma und Impressum vergleichen.", cite)
    for item in section["mismatch"]:
        report.add("niedrig", "Social Media", f"{item['label']}: Website und Wikidata nennen verschiedene Profile",
                   f"Website: „{item['website']}“, Wikidata: „{item['wikidata']}“.",
                   "Klären, welches Profil offiziell ist – ein falsches Profil kann ein Fake-Auftritt sein.", cite)
    if company_profiles and not foreign and not placeholders:
        report.add("ok", "Social Media", f"{len(company_profiles)} Firmenprofil(e) verlinkt",
                   ", ".join(f"{p['label']} ({p['handle']})" for p in company_profiles[:6]), cite=cite)
    if company_profiles:
        report.fact("Social Media", ", ".join(dict.fromkeys(p["label"] for p in company_profiles)), cite)
    return section


# --- Ablauf -------------------------------------------------------------------------------------
async def crawl(http: OsintHttp, domain: str, light: bool = False) -> dict:
    """Lädt Startseite, Impressum, Kontakt und Über-uns. Liefert die Rohdaten für Auswertung und Bilder.

    ``light``: nur Startseite, Impressum und Kontakt – für das Prüfen fremder oder vermuteter Websites."""
    host = domain.lower().removeprefix("www.")
    pages: list[dict] = []
    home = None
    for start in (f"https://{host}/", f"https://www.{host}/", f"http://www.{host}/"):
        home = await _fetch(http, start)
        if home:
            break
    if home is None:
        return {"reachable": False, "pages": [], "host": host}
    seen = {home[0].rstrip("/")}
    parsed = parse_html(home[1])
    pages.append({"kind": "home", "url": home[0], "parsed": parsed})
    limit = 3 if light else MAX_PAGES

    def collect(page_links, base, wanted):
        for href, text in page_links:
            url = urljoin(base, unescape(href))
            if not url.startswith(("http://", "https://")) or not _same_site(url, host):
                continue
            kind = classify_link(url, text)
            if kind and kind not in wanted and url.split("#")[0].rstrip("/") not in seen:
                wanted[kind] = url.split("#")[0]

    wanted: dict[str, str] = {}
    collect(parsed.links, home[0], wanted)
    if "imprint" not in wanted and "contact" in wanted:
        # Kein Impressum-Link auf der Startseite: oft steht er erst auf der Kontaktseite
        page = await _fetch(http, wanted["contact"])
        if page and page[0].rstrip("/") not in seen:
            seen.add(page[0].rstrip("/"))
            contact = parse_html(page[1])
            pages.append({"kind": "contact", "url": page[0], "parsed": contact})
            collect(contact.links, page[0], wanted)
    if "imprint" not in wanted:  # gängige Pfade probieren (auch bei Seiten, die ihre Links per JavaScript bauen)
        for path in IMPRINT_GUESSES[:3 if light else len(IMPRINT_GUESSES)]:
            page = await _fetch(http, urljoin(home[0], path), redirects=2)
            if page and page[0].rstrip("/") not in seen:
                pages.append({"kind": "imprint", "url": page[0], "parsed": parse_html(page[1]), "guessed": True})
                seen.add(page[0].rstrip("/"))
                break
    for kind in ("imprint", "contact", "about", "team"):
        if light and kind in ("about", "team"):
            continue
        if kind in wanted and len(pages) < limit and not any(p["kind"] == kind for p in pages):
            page = await _fetch(http, wanted[kind])
            if page and page[0].rstrip("/") not in seen:
                seen.add(page[0].rstrip("/"))
                pages.append({"kind": kind, "url": page[0], "parsed": parse_html(page[1])})
    return {"reachable": True, "pages": pages, "host": host, "home": home[0]}


def _imprint_block(text: str) -> str:
    """Bei Seiten mit Impressum und Datenschutz zusammen: ab der Überschrift „Impressum“ lesen."""
    match = re.search(r"(?im)^\s*(impressum|imprint|angaben gemäß|anbieterkennzeichnung)", text)
    return text[match.start():match.start() + 15000] if match else text[:15000]


# --- Strukturierte Daten (schema.org / JSON-LD) -------------------------------------------------------
ORG_TYPES = ("organization", "corporation", "localbusiness", "store", "professionalservice", "company",
             "legalservice", "medicalbusiness", "homeandconstructionbusiness", "automotivebusiness", "foodestablishment",
             "lodgingbusiness", "financialservice", "employmentagency", "realestateagent", "travelagency", "ngo")


def _ld_nodes(value) -> list[dict]:
    out: list[dict] = []
    if isinstance(value, list):
        for item in value:
            out += _ld_nodes(item)
    elif isinstance(value, dict):
        out.append(value)
        for key in ("@graph", "publisher", "provider", "author", "brand", "parentOrganization", "mainEntity"):
            if key in value:
                out += _ld_nodes(value[key])
    return out


def _ld_text(value) -> str:
    if isinstance(value, list):
        value = next((v for v in value if v), "")
    if isinstance(value, dict):
        value = value.get("name") or value.get("@value") or ""
    return " ".join(str(value or "").split())[:200]


def structured(pages: list[dict]) -> list[dict]:
    """Firmenangaben aus den strukturierten Daten der Seiten (schema.org): Name, Anschrift, Telefon, E-Mail,
    USt-IdNr., Koordinaten und verknüpfte Profile. Viele Baukästen (WordPress-SEO-Plugins, Wix, Jimdo) schreiben
    sie automatisch – oft auch dann, wenn das Impressum nur als Bild oder per JavaScript erscheint."""
    import json as _json

    out: list[dict] = []
    for page in pages:
        for raw in getattr(page["parsed"], "jsonld", []) or []:
            try:
                data = _json.loads(raw.strip().removeprefix("<!--").removesuffix("-->"))
            except ValueError:
                continue
            for node in _ld_nodes(data):
                types = node.get("@type") or ""
                types = [t.lower() for t in (types if isinstance(types, list) else [types]) if isinstance(t, str)]
                if not any(t in ORG_TYPES or t.endswith("business") for t in types):
                    continue
                address = node.get("address") or {}
                if isinstance(address, list):
                    address = next((a for a in address if isinstance(a, dict)), {})
                if isinstance(address, str):
                    address = {"streetAddress": address}
                geo = node.get("geo") if isinstance(node.get("geo"), dict) else {}
                entry = {"name": _ld_text(node.get("legalName") or node.get("name")),
                         "street": _ld_text(address.get("streetAddress")),
                         "postal_code": re.sub(r"[^\dA-Z]", "", _ld_text(address.get("postalCode")).upper())[:8],
                         "city": _ld_text(address.get("addressLocality")),
                         "country": _ld_text(address.get("addressCountry")),
                         "phone": _ld_text(node.get("telephone")), "email": _ld_text(node.get("email")).removeprefix("mailto:"),
                         "vat_id": re.sub(r"[\s.\-]", "", _ld_text(node.get("vatID") or node.get("taxID"))).upper(),
                         "same_as": [str(u)[:300] for u in (node.get("sameAs") if isinstance(node.get("sameAs"), list)
                                                           else [node.get("sameAs")]) if isinstance(u, str)][:12],
                         "url": page["url"]}
                try:
                    entry["lat"], entry["lon"] = float(geo.get("latitude")), float(geo.get("longitude"))
                except (TypeError, ValueError):
                    pass
                if entry["street"] and not entry["postal_code"]:  # „Musterweg 1, 12345 Ort“ in einem Feld
                    inline = INLINE_ADDRESS.search(entry["street"])
                    if inline:
                        entry.update(street=inline.group(1).strip(), postal_code=inline.group(2), city=inline.group(3))
                if entry["name"] or entry["postal_code"] or entry["phone"]:
                    out.append(entry)
    unique: list[dict] = []
    for entry in out:
        if not any(e["name"] == entry["name"] and e["postal_code"] == entry["postal_code"] for e in unique):
            unique.append(entry)
    return unique[:6]


def _page_address(text: str) -> dict:
    """Anschrift von einer Kontakt- oder Startseite (Fußzeile) – nur Straße, PLZ und Ort."""
    rules = parse_imprint(text)
    return {k: rules[k] for k in ("street", "postal_code", "city", "phone", "email", "name")} if rules["postal_code"] else {}


async def investigate(core, http: OsintHttp, domain: str, report: Report, light: bool = False,
                      section: str = "imprint") -> dict:
    """Website und Impressum auswerten. Legt ``sections["imprint"]`` an; Profile wertet ``social()`` aus.

    Findet sich im Impressum keine Anschrift, kommen nacheinander die strukturierten Daten der Seiten, die
    Kontaktseite, die Fußzeile der Startseite und zuletzt die KI über all diese Texte zum Zug – damit Standort und
    3D-Modell nicht an einem ungewöhnlich gesetzten Impressum scheitern."""
    data = await crawl(http, domain, light)
    if not data["reachable"]:
        if section == "imprint":
            report.sections["imprint"] = {"found": False, "reachable": False}
        data["imprint"] = {"found": False, "reachable": False}
        return data
    imprint_page = next((p for p in data["pages"] if p["kind"] == "imprint"), None)
    imprint: dict = {"found": False, "reachable": True}
    cite = None
    ld = structured(data["pages"])
    data["structured"] = ld
    if imprint_page:
        text = _imprint_block(imprint_page["parsed"].text())
        rules = parse_imprint(text)
        needs_ai = not (rules["postal_code"] and rules["register_number"] and rules["name"])
        model = await ai_imprint(core, text) if needs_ai else None
        imprint = {**merge_imprint(rules, model), "found": True, "reachable": True, "url": imprint_page["url"],
                   "guessed": bool(imprint_page.get("guessed"))}
        cite = report.cite("web", f"Impressum {data['host']}", imprint_page["url"])
        imprint["cite"] = cite
    if not imprint.get("postal_code"):
        fallback = _address_fallback(data, ld)
        if not fallback:  # zuletzt die KI über Kontaktseite und Fußzeile
            texts = [p["parsed"].text() for p in data["pages"] if p["kind"] in ("contact", "home")]
            joined = "\n\n".join(t[-5000:] for t in texts if t)
            model = await ai_imprint(core, joined) if joined else None
            if model and model.get("postal_code") and model.get("city"):
                page = next((p for p in data["pages"] if p["kind"] == "contact"), data["pages"][0])
                fallback = {"street": model.get("street", ""), "postal_code": model["postal_code"], "city": model["city"],
                            "from": "KI aus Kontaktseite und Fußzeile", "url": page["url"], "ai": True,
                            "model": model.get("model", "")}
                for key in ("name", "phone", "email"):
                    fallback.setdefault(key, model.get(key, ""))
        if fallback:
            address_cite = report.cite("web", f"{fallback['from']} {data['host']}", fallback["url"])
            imprint.update(street=fallback.get("street", ""), postal_code=fallback["postal_code"], city=fallback["city"],
                           address_from=fallback["from"], address_cite=address_cite)
            for key in ("name", "phone", "email"):
                if not imprint.get(key) and fallback.get(key):
                    imprint[key] = fallback[key]
            if fallback.get("ai"):
                imprint["ai_model"] = imprint.get("ai_model") or fallback.get("model", "")
                imprint["ai_fields"] = list(imprint.get("ai_fields") or []) + ["Anschrift (Kontaktseite)"]
            if not imprint_page:
                imprint["cite"] = cite = address_cite
    if not imprint.get("vat_id") and any(e.get("vat_id") for e in ld):
        imprint["vat_id"] = next(e["vat_id"] for e in ld if e.get("vat_id"))
    if ld and any(e.get("lat") for e in ld):
        first = next(e for e in ld if e.get("lat"))
        imprint["geo"] = {"lat": first["lat"], "lon": first["lon"]}
    if section == "imprint":
        if imprint_page:
            evaluate_imprint(report, imprint, cite)
        else:
            report.add("mittel", "Impressum", "Kein Impressum gefunden",
                       f"Auf {data['host']} gibt es keinen erkennbaren Link auf ein Impressum, und die üblichen Adressen "
                       "(/impressum, /imprint) antworten nicht. Geschäftsmäßige Websites in Deutschland müssen nach § 5 DDG "
                       "eine Anbieterkennzeichnung haben."
                       + (f" Die Anschrift stammt ersatzweise aus: {imprint['address_from']}." if imprint.get("address_from") else ""),
                       "Anbieter auf anderem Weg feststellen (Register, Rechnung, Vertrag) – fehlende Pflichtangaben "
                       "sind ein Warnsignal.")
            if imprint.get("postal_code"):
                report.fact("Anschrift laut Website", ", ".join(x for x in (imprint.get("street"), f"{imprint['postal_code']} "
                                                                          f"{imprint.get('city', '')}".strip()) if x), cite)
        report.sections["imprint"] = imprint
        report.sections["webpages"] = [{"kind": p["kind"], "url": p["url"],
                                        "title": " ".join(p["parsed"].title.split())[:160]} for p in data["pages"]]
        if ld:
            report.sections["structured"] = [{k: v for k, v in e.items() if k != "same_as"} for e in ld]
    data["imprint"] = imprint
    return data


def _address_fallback(data: dict, ld: list[dict]) -> dict | None:
    for entry in ld:
        if entry.get("postal_code") and entry.get("city"):
            return {**{k: entry.get(k, "") for k in ("street", "postal_code", "city", "name", "phone", "email")},
                    "from": "Strukturierte Daten der Website", "url": entry["url"]}
    for kind, label in (("contact", "Kontaktseite"), ("home", "Startseite")):
        for page in data["pages"]:
            if page["kind"] == kind:
                text = page["parsed"].text()
                found = _page_address(text if kind == "contact" else text[-6000:])
                if found:
                    return {**found, "from": label, "url": page["url"]}
    return None


def social(report: Report, data: dict, company: str, wikidata: dict | None) -> dict | None:
    """Verlinkte Profile auswerten – nach Wikidata, damit beide Quellen verglichen werden können."""
    if not data or not data.get("reachable"):
        return None
    links = [link for page in data["pages"] for link in page["parsed"].links]
    profiles = extract_social(links)
    imprint = data.get("imprint") or {}
    cite = imprint.get("cite") or report.cite("web", f"Website {data['host']}", data["home"])
    section = evaluate_social(report, profiles, company or imprint.get("name", ""), data["host"], wikidata, cite)
    report.sections["social"] = section
    return section


def evaluate_imprint(report: Report, imprint: dict, cite: int) -> None:
    missing = [label for key, label in (("name", "Firmenname mit Rechtsform"), ("postal_code", "Anschrift"),
                                        ("email", "E-Mail-Adresse"))
               if not imprint.get(key) or (key == "postal_code" and imprint.get("address_from"))]
    corporate = bool(re.search(rf"(?:{LEGAL_FORM})\s*$", imprint.get("name") or ""))
    if corporate and not imprint.get("register_number"):
        missing.append("Registernummer")
    if corporate and re.search(r"GmbH|UG|AG|SE", imprint.get("name") or "") and not imprint.get("management"):
        missing.append("Vertretungsberechtigte")
    if missing:
        report.add("niedrig" if len(missing) == 1 else "mittel", "Impressum",
                   "Impressum unvollständig: " + ", ".join(missing),
                   "Diese Pflichtangaben nach § 5 DDG fehlen oder ließen sich nicht lesen"
                   + (" (auch nicht mit der KI)." if imprint.get("ai_model") else "."),
                   "Fehlende Angaben beim Geschäftspartner anfragen.", cite)
    if imprint.get("po_box"):
        report.add("mittel", "Impressum", "Impressum nennt nur ein Postfach",
                   f"„{imprint.get('street')}“ – vorgeschrieben ist eine ladungsfähige Anschrift.",
                   "Tatsächliche Geschäftsanschrift erfragen und im Register gegenprüfen.", cite)
    if imprint.get("co"):
        report.add("niedrig", "Impressum", "Impressum mit c/o-Anschrift",
                   f"„{imprint['co']}“ – die Firma sitzt bei einem Dritten (häufig Büroservice oder Steuerberater).",
                   "Prüfen, ob es eigene Geschäftsräume gibt.", cite)
    if imprint.get("postal_code"):
        address = ", ".join(x for x in (imprint.get("street"), f"{imprint['postal_code']} {imprint.get('city', '')}".strip()) if x)
        if imprint.get("address_from"):
            report.fact(f"Anschrift laut {imprint['address_from']}", address, imprint.get("address_cite") or cite)
        else:
            report.fact("Anschrift laut Impressum", address, cite)
    if imprint.get("register_number"):
        report.fact("Register laut Impressum", f"{imprint.get('register_type') or 'HRB'} {imprint['register_number']}"
                    + (f", {imprint['register_court']}" if imprint.get("register_court") else ""), cite)


def imprint_hint(imprint: dict) -> tuple[str, str]:
    """(„HRB 98765“, Ort) für die eindeutige Registersuche."""
    if not imprint or not imprint.get("register_number"):
        return "", ""
    court = re.sub(r"\s*\(.*\)", "", imprint.get("register_court") or "")
    return f"{imprint.get('register_type') or 'HRB'} {imprint['register_number']}", court or imprint.get("city", "")


def today() -> str:
    return dt.date.today().isoformat()
