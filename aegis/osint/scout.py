"""KI-Ermittler: Die Recherche plant selbst, verteilt die Suche auf Teil-Agenten und hält den Suchradius ein.

Ablauf
1. **Lagebild:** Was steht schon fest (Name, Ort mit Umkreis, Firma bzw. Arbeitgeber, Beruf, bekannte Websites,
   Ergebnisse der regelbasierten Prüfung)?
2. **Umkreis:** Orte und öffentliche Stellen im Suchradius aus OpenStreetMap (Rathaus, Kreisverwaltung, Ämter,
   Gerichte, Polizei, Hochschulen, auf Wunsch Schulen) – mit ihren Websites.
3. **Suchplan:** Das Hauptmodell (leer eingestellt: das Standardmodell, auch über die API) legt Aufträge fest. Ohne
   KI gilt ein fester Plan – die Suche läuft trotzdem.
4. **Teil-Agenten:** Jeder Auftrag läuft als eigene kleine Sitzung, mehrere gleichzeitig: eigene Suchanfragen, eigene
   Seiten, ein eigenes kurzes Modellgespräch nur mit den Textstellen rund um den Namen. Das Hauptmodell sieht nur die
   verdichteten Funde – das spart Kontext und Zeit.
5. **Nachlegen:** Das Hauptmodell wertet die Funde aus und vergibt neue Aufträge (Runde 2, 3), bis Budget oder Zeit
   aufgebraucht sind oder nichts Neues mehr zu erwarten ist.
6. **Fazit:** Jede Aussage der Zusammenfassung muss auf Funde verweisen.

Leitplanken wie in der übrigen Recherche: nur öffentlich abrufbare Seiten ohne Anmeldung, keine sozialen Netzwerke,
keine Personensuchmaschinen oder Telefonbücher (verworfen, ohne sie aufzurufen). Bei Personen nur die öffentliche bzw.
berufliche Rolle; Telefonnummern und E-Mail-Adressen werden aus Textstellen entfernt, sensible Daten (Art. 9 DSGVO)
weder gesucht noch übernommen. Was ein Modell angibt, muss wörtlich auf der Seite stehen – sonst wird es verworfen.
Seiten außerhalb des Suchradius werden gezählt, aber nicht übernommen.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import re
import time
from typing import Any, Callable
from urllib.parse import quote, urljoin, urlparse

from . import ai, geo, maps, names, webintel
from .net import OsintHttp, Request, SourceDisabled, SourceError
from .report import Report

log = logging.getLogger("aegis.osint")

# Budget je Tiefe der Nachrecherche (Einstellung ``osint_followup``)
LIMITS = {"aus": {"rounds": 1, "queries": 10, "pages": 18, "sites": 4, "seconds": 90, "tasks": 5},
          "normal": {"rounds": 2, "queries": 26, "pages": 44, "sites": 8, "seconds": 180, "tasks": 7},
          "gruendlich": {"rounds": 3, "queries": 50, "pages": 90, "sites": 14, "seconds": 360, "tasks": 9}}
AGENTS = {
    "behoerden": ("Behörden und öffentliche Stellen im Umkreis", "landmark",
                  "Websites von Verwaltung, Ämtern, Gerichten, Hochschulen im Suchradius: Organigramm, Ansprechpartner, "
                  "Zuständigkeiten, Mitteilungen"),
    "stellen": ("Stellenausschreibungen", "tasks",
                "Stellenangebote der Firma bzw. Ausschreibungen, in denen die Person als Ansprechpartner steht"),
    "veroeffentlichungen": ("Amtliche Veröffentlichungen und Dokumente", "doc",
                            "Amtsblätter, Sitzungsniederschriften, Bekanntmachungen, Jahresberichte (auch PDF)"),
    "wissenschaft": ("Wissenschaftliche Veröffentlichungen", "book",
                     "Autorenprofil und Werke im offenen Katalog OpenAlex"),
    "vereine": ("Vereine und Ehrenamt", "users", "Vorstände, Ehrenämter, Mitgliedschaften auf Vereinsseiten"),
    "presse": ("Presse und Mitteilungen", "rss", "Zeitungsartikel und Pressemitteilungen"),
    "websites": ("Websites gezielt durchsuchen", "globe",
                 "Bekannte oder neu gefundene Websites nach Team-, Kontakt- und Organigramm-Seiten durchsuchen"),
    "netz": ("Freie Websuche", "search", "Weitere Erwähnungen im offenen Netz"),
}
KINDS = {"rolle": "Rolle und Funktion", "arbeitgeber": "Arbeitgeber", "stelle": "Stellenausschreibung",
         "veroeffentlichung": "Veröffentlichung", "ehrenamt": "Verein und Ehrenamt", "projekt": "Projekt",
         "presse": "Presse", "standort": "Standort", "sonstiges": "Erwähnung"}
RELATIONS = {"sicher": "Bezug sicher", "wahrscheinlich": "Bezug wahrscheinlich", "unklar": "Bezug unklar"}
AUTHORITY = {
    ("amenity", "townhall"): ("Rathaus / Verwaltung", 1), ("office", "government"): ("Behörde", 1),
    ("office", "administrative"): ("Verwaltung", 2), ("amenity", "courthouse"): ("Gericht", 2),
    ("amenity", "police"): ("Polizei", 3), ("amenity", "university"): ("Hochschule", 3),
    ("office", "research"): ("Forschungseinrichtung", 4), ("amenity", "college"): ("Hochschule / Fachschule", 4),
    ("amenity", "school"): ("Schule", 5), ("office", "educational_institution"): ("Bildungseinrichtung", 5),
    ("amenity", "library"): ("Bibliothek", 6),
}
# Beruf bzw. Behörde aus dem Auftrag → welche öffentlichen Stellen zuerst
ROLE_PREFERENCE = [
    (re.compile(r"lehr|schul|studienr|rektor|pädagog|paedagog|referendar", re.I), {"Schule", "Bildungseinrichtung"}),
    (re.compile(r"polizei|kommissar|polizist", re.I), {"Polizei"}),
    (re.compile(r"richter|justiz|gericht|staatsanw|rechtspfleg|notar", re.I), {"Gericht"}),
    (re.compile(r"prof|hochschul|universit|wissenschaft|forsch|dozent|institut", re.I),
     {"Hochschule", "Hochschule / Fachschule", "Forschungseinrichtung"}),
    (re.compile(r"amt|behörde|behoerde|verwaltung|beamt|rat\b|rätin|ratin|inspektor|kreis|gemeinde|stadt|ministeri|"
                r"finanz|steuer|zoll|bürgermeister|buergermeister", re.I),
     {"Rathaus / Verwaltung", "Behörde", "Verwaltung"}),
]
STAFF_RE = re.compile(r"ansprechpart|mitarbeit|organigramm|team|kontakt|verwaltung|fachbereich|fachdienst|ämter|aemter|"
                      r"dezernat|abteilung|kollegium|lehrkr|lehrer|schulleitung|personal|zuständig|zustaendig|über uns|"
                      r"ueber-uns|leitung|vorstand|geschäftsverteil|geschaeftsverteil|wir über|referat|sachgebiet|"
                      r"bürgerservice|buergerservice|rathaus|presse|sitzung|gremi|niederschrift|bekanntmach|amtsblatt|"
                      r"veröffentlich|veroeffentlich|ausschuss|stellen|karriere|jobs", re.I)
ROLE_WORDS = re.compile(r"\b(?:leiter(?:in)?|leitung|sachgebiet|sachbearbeiter(?:in)?|referent(?:in)?|referat|dezernat|"
                        r"fachbereich|fachdienst|abteilung|amtsleiter(?:in)?|beauftragte[rn]?|amtsr[aä]t(?:in)?|"
                        r"regierungs\w*|oberregierungs\w*|inspektor(?:in)?|direktor(?:in)?|studienr[aä]t(?:in)?|"
                        r"oberstudienr[aä]t(?:in)?|konrektor(?:in)?|rektor(?:in)?|schulleiter(?:in)?|lehrer(?:in)?|"
                        r"richter(?:in)?|staatsanw[aä]lt(?:in)?|kommissar(?:in)?|professor(?:in)?|prof\.|"
                        r"bürgermeister(?:in)?|beigeordnete[rn]?|kämmerer(?:in)?|geschäftsführer(?:in)?|"
                        r"vorstand|prokurist(?:in)?|zuständig|ansprechpartner(?:in)?)\b", re.I)
JOB_WORDS = re.compile(r"stellenausschreibung|stellenangebot|bewerbung|\(m/w/d\)|m/w/d|ausschreibung der stelle|"
                       r"wir suchen|stelle zu besetzen|karriere", re.I)
PUB_WORDS = re.compile(r"amtsblatt|niederschrift|protokoll|sitzung|beschluss|bekanntmachung|jahresbericht|"
                       r"tagesordnung|drucksache|vorlage|satzung|verordnung", re.I)
CLUB_WORDS = re.compile(r"\bverein|vorsitz|vorstand|kassenwart|schriftführer|ehrenamt|feuerwehr|mitglied", re.I)
PRESS_WORDS = re.compile(r"pressemitteilung|berichtet|zeitung|interview|sagte|erklärte|erklaerte", re.I)
PHONE_RE = re.compile(r"(?:\+|\b0)[\d ()/\-–.]{6,22}\d")
SENSITIVE = re.compile(r"\b(?:krank\w*|diagnose|behinderung|schwanger\w*|religion|konfession|muslim\w*|jüd\w*|"
                       r"katholi\w*|evangeli\w*|partei\w*|gewerkschaft\w*|homosexu\w*|schwul\w*|lesbi\w*|"
                       r"vorstraf\w*|ethni\w*)\b", re.I)
PDF_MAX_BYTES = 8 * 1024 * 1024
PDF_MAX_PAGES = 30
TEXT_LIMIT = 220_000
SEARCH_GAP = 0.8  # Sekunden zwischen zwei Anfragen an DuckDuckGo (ohne API-Key) – sonst sperrt der Dienst
JOBS_API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs"
JOBS_DETAIL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{}"
OPENALEX = "https://api.openalex.org"

Progress = Callable[[dict], None]


def level(core) -> str:
    value = core.get("osint_followup")
    return value if value in LIMITS else "normal"


def model(core) -> tuple[str, str] | None:
    """Hauptmodell und Teil-Agenten: eigene Einstellung, sonst das Modell der KI-Analyse, sonst das Standardmodell."""
    if not core.get_bool("osint_ai_enabled"):
        return None
    wanted = core.get("osint_scout_model") or core.get("osint_ai_model")
    return ai._ready(core, ai.resolve(core, wanted))


def host_of(url: str) -> str:
    return (urlparse(url if "//" in url else f"https://{url}").hostname or "").lower().removeprefix("www.")


def clean_domain(value: str) -> str:
    host = host_of(str(value or "").strip())
    return host if re.fullmatch(r"[a-z0-9äöüß\-]+(\.[a-z0-9äöüß\-]+)+", host or "") else ""


def _flat(text: str) -> str:
    return " ".join((text or "").split())


def _norm_words(text: str) -> str:
    return " " + " ".join(names.tokens(text or "", keep_legal=True)) + " "


def redact(text: str) -> str:
    """Telefonnummern und E-Mail-Adressen aus Textstellen über Personen entfernen."""
    text = webintel.EMAIL_RE.sub("[E-Mail entfernt]", text or "")
    return PHONE_RE.sub(lambda m: "[Telefon entfernt]" if len(re.sub(r"\D", "", m.group(0))) >= 7 else m.group(0), text)


def pdf_text(data: bytes) -> str:
    if not data or len(data) > PDF_MAX_BYTES:
        return ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        parts = []
        for page in reader.pages[:PDF_MAX_PAGES]:
            parts.append(page.extract_text() or "")
            if sum(len(p) for p in parts) > TEXT_LIMIT:
                break
        return "\n".join(parts)[:TEXT_LIMIT]
    except Exception:  # noqa: BLE001 – kaputte oder verschlüsselte PDFs liefern eben nichts
        return ""


def _sentences(text: str) -> list[str]:
    out = []
    for line in (text or "").splitlines():
        flat = _flat(line)
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ„\"])", flat) if 12 <= len(s.strip()) <= 420]
    return out


_CANON = str.maketrans({"„": '"', "“": '"', "”": '"', "»": '"', "«": '"', "‚": "'", "‘": "'", "’": "'", "`": "'",
                        "–": "-", "—": "-", "‐": "-", "\u00ad": "", "\u00a0": " ", "\u2009": " ", "\u202f": " "})
_ELLIPSIS = re.compile(r"\s*(?:…|\.\.\.|\[\s*…\s*\]|\(\s*…\s*\))\s*")


def _canon(text: str) -> str:
    """Schreibweise vereinheitlichen: Anführungszeichen, Striche, weiche Trennung, Leerraum, Groß/klein."""
    text = (text or "").translate(_CANON)
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)  # Silbentrennung am Zeilenende (PDF)
    return " ".join(text.split()).lower()


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[\wäöüß]+", _canon(text)) if len(w) >= 3}


def locate_quote(quote: str, page_text: str) -> str:
    """Findet die Stelle, die ein Modell aus einer Seite zitiert – auch wenn es Anführungszeichen, Leerzeichen,
    Silbentrennung oder Auslassungen anders schreibt oder leicht umformuliert. Liefert immer den Wortlaut der Seite
    (den Satz bzw. die zwei Sätze, in denen die Stelle steht) oder "", wenn die Seite das nicht hergibt.

    Vorher wurde jede nicht zeichengenaue Angabe verworfen – so gingen echte Funde verloren (2026-12-08). Die Regel „nur wörtlich Belegtes“ bleibt: Was im Bericht
    als Zitat steht, steht so auf der Seite."""
    probe = _canon(quote).strip(" \"'.,;:")
    if len(probe) < 12 or not page_text:
        return ""
    sentences = _sentences(page_text)
    windows = sentences + [f"{a} {b}" for a, b in zip(sentences, sentences[1:])]
    canon_windows = [(w, _canon(w)) for w in windows]
    parts = [x.strip(" \"'.,;:") for x in _ELLIPSIS.split(probe) if len(x.strip(" \"'.,;:")) >= 8] or [probe]
    # 1. wörtlich (nach Vereinheitlichung), auch mit Auslassungen „…“
    hits = [w for w, c in canon_windows if all(part in c for part in parts)]
    if hits:
        return min(hits, key=len)[:420]
    if all(part in _canon(page_text) for part in parts):
        return " ".join(quote.split())[:420]  # steht so auf der Seite, nur über Satzgrenzen hinweg
    # 2. leicht umformuliert: mindestens drei Viertel der Wörter stehen in einem Satz der Seite
    want = _words(probe)
    if len(want) < 3:
        return ""
    best, score = "", 0.0
    for window, _c in canon_windows:
        have = _words(window)
        overlap = len(want & have) / len(want)
        if overlap > score or (overlap == score and best and len(window) < len(best)):
            best, score = window, overlap
    return best[:420] if score >= 0.75 else ""


def classify(sentence: str, page_title: str = "", url: str = "") -> str:
    probe = f"{sentence} {page_title}"
    if JOB_WORDS.search(probe):
        return "stelle"
    if url.lower().endswith(".pdf") or PUB_WORDS.search(probe):
        return "veroeffentlichung"
    if CLUB_WORDS.search(sentence):
        return "ehrenamt"
    if ROLE_WORDS.search(sentence):
        return "rolle"
    if PRESS_WORDS.search(probe):
        return "presse"
    return "sonstiges"


def _overpass_query(lat: float, lon: float, radius_km: float, schools: bool) -> str:
    meters = int(max(1, min(radius_km, 100)) * 1000)
    around = f"(around:{meters},{lat:.5f},{lon:.5f})"
    places = "city|town|village|suburb" if radius_km <= 30 else "city|town"
    amenities = "townhall|courthouse|police|university|college|library" + ("|school" if schools else "")
    return ("[out:json][timeout:25];("
            f'node["place"~"^({places})$"]{around};'
            f'nwr["amenity"~"^({amenities})$"]{around};'
            f'nwr["office"~"^(government|administrative|research|educational_institution)$"]{around};'
            ");out tags center 900;")


def authority_kind(tags: dict) -> tuple[str, int] | None:
    for (key, value), info in AUTHORITY.items():
        if tags.get(key) == value:
            return info
    return None


def preferred_kinds(role: str) -> set[str]:
    wanted: set[str] = set()
    for pattern, kinds in ROLE_PREFERENCE:
        if role and pattern.search(role):
            wanted |= kinds
    return wanted


def parse_area(elements: list[dict], center: dict, radius_km: float, role: str = "") -> dict:
    """Orte und öffentliche Stellen aus der Overpass-Antwort – sortiert nach Bedeutung für den Auftrag und Entfernung."""
    places: dict[str, dict] = {}
    authorities: dict[str, dict] = {}
    wanted = preferred_kinds(role)
    for el in elements:
        tags = el.get("tags") or {}
        name = _flat(tags.get("name:de") or tags.get("name") or "")
        lat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
        lon = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
        if not name or lat is None or lon is None:
            continue
        km = round(maps._km(center["lat"], center["lon"], float(lat), float(lon)), 1)
        if km > radius_km * 1.05:
            continue
        if tags.get("place"):
            key = names.key(name)
            if key and (key not in places or places[key]["km"] > km):
                places[key] = {"name": name, "kind": tags["place"], "km": km}
            continue
        kind = authority_kind(tags)
        if not kind:
            continue
        website = tags.get("website") or tags.get("contact:website") or tags.get("url") or ""
        host = clean_domain(website)
        ident = host or names.key(name)
        if ident in authorities:
            continue
        authorities[ident] = {"name": name[:120], "kind": kind[0], "kind_label": kind[0], "priority": kind[1], "km": km,
                              "host": host,
                              "website": website if host else "", "preferred": kind[0] in wanted,
                              "checked": False, "named": False}
    ranked = sorted(authorities.values(), key=lambda a: (not a["preferred"], not a["host"], a["priority"], a["km"]))
    return {"places": sorted(places.values(), key=lambda p: p["km"])[:400], "authorities": ranked[:80]}


class Scout:
    """Ein KI-Ermittler je Recherche: hält Budget, Umkreis, Aufträge und Funde zusammen."""

    def __init__(self, core, http: OsintHttp, report: Report, subject: dict, progress: Progress | None = None):
        self.core, self.http, self.report = core, http, report
        self.subject = subject
        self.person = subject.get("kind") == "person"
        self.name = _flat(subject.get("name") or "")
        self.short = self.name if self.person else _short_company(self.name)
        self.level = level(core)
        self.limits = dict(LIMITS[self.level])
        self.budget = {"queries": self.limits["queries"], "pages": self.limits["pages"], "sites": self.limits["sites"]}
        self.parallel = max(1, min(core.get_int("osint_scout_agents", 4), 8))
        self.model = model(core)
        self.progress = progress
        self.deadline = time.monotonic() + self.limits["seconds"]
        self.started = time.monotonic()
        self.search_lock = asyncio.Semaphore(2 if (core.get("search_provider") or "duckduckgo") == "duckduckgo" else 4)
        self.agent_lock = asyncio.Semaphore(self.parallel)
        self.queries_done: set[str] = set()
        self.pages: dict[str, dict | None] = {}
        self.crawled: set[str] = set()
        self.tasks: list[dict] = []
        self.facts: list[dict] = []
        self.leads: list[dict] = []  # Spuren, die Teil-Agenten vorschlagen (für die nächste Runde)
        self.notes: list[str] = []
        self.stats = {"queries": 0, "pages": 0, "dropped_radius": 0, "dropped_blocked": 0, "dropped_unverified": 0,
                      "dropped_sensitive": 0, "model_calls": 0, "rounds": 0}
        self.area: dict | None = None
        self.search_reason = ""
        self.anchors = [a for a in [subject.get("employer") or "", *(subject.get("companies") or []),
                                    subject.get("role_org") or ""] if a and len(a) >= 3]
        self.own_hosts = {h for h in (subject.get("own_hosts") or []) if h}
        self.known_hosts = {h for h in (subject.get("known_hosts") or []) if h}
        self.jobs: dict | None = None
        self.science: dict | None = None
        self.summary: dict = {}
        self.plan_note = ""
        self.planned_by = "regel"

    # --- Hilfen ----------------------------------------------------------------------------------------------
    def time_left(self) -> float:
        return self.deadline - time.monotonic()

    def blocked(self, host: str) -> bool:
        from . import person, trails

        return any(b in host for b in (person.BLOCKED_HOSTS if self.person else trails.BLOCKED))

    def model_label(self) -> str:
        if not self.model:
            return ""
        from ..llm import get_provider

        try:
            return f"{get_provider(self.core, self.model[0]).label} · {self.model[1]}"
        except Exception:  # noqa: BLE001
            return self.model[1]

    def _emit(self) -> None:
        if not self.progress:
            return
        done = sum(1 for t in self.tasks if t["state"] in ("fertig", "fehler"))
        try:
            self.progress({"agents": [{"id": t["id"], "title": t["title"], "kind": t["kind"], "state": t["state"],
                                       "found": t["found"], "round": t["round"], "doing": t.get("doing", "")}
                                      for t in self.tasks],
                           "label": f"KI-Ermittler: {done} von {len(self.tasks)} Teil-Agenten fertig · "
                                    f"{len(self.facts)} Funde"})
        except Exception:  # noqa: BLE001 – Anzeige darf die Suche nie stören
            log.debug("Fortschritt des KI-Ermittlers nicht gemeldet", exc_info=True)

    def mentions_subject(self, text: str) -> bool:
        if self.person:
            from .person import contains_name, split_name

            if contains_name(text, self.name):
                return True
            first, last = split_name(self.name)  # Listen und Protokolle schreiben oft „Nachname, Vorname“
            return bool(first and last) and contains_name(text, f"{last} {first}")
        key = names.key(self.short)
        return bool(key) and f" {key} " in _norm_words(text)

    def names_subject(self, text: str) -> bool:
        """Für sinngemäß gefundene Zitate: Der Satz muss den Gegenstand nennen (bei Personen reicht der Nachname),
        sonst könnte er von jemand anderem handeln."""
        if self.mentions_subject(text):
            return True
        if self.person:
            from .person import split_name

            last = names.key(split_name(self.name)[1])
            return bool(last) and f" {last} " in _norm_words(text)
        return False

    def place_in(self, text: str) -> str:
        """Nennt der Text einen Ort im Suchradius? Liefert den Ortsnamen (kurze Ortsnamen zählen nur als Mittelpunkt)."""
        if not self.area:
            return ""
        hay = _norm_words(text)
        center = names.key(self.area.get("center_name") or "")
        if center and f" {center} " in hay:
            return self.area.get("center_name") or ""
        for place in self.area["places"]:
            key = names.key(place["name"])
            if len(key) >= 5 and f" {key} " in hay:
                return place["name"]
        return ""

    def anchor_in(self, text: str) -> str:
        hay = _norm_words(text)
        for anchor in self.anchors:
            key = names.key(_short_company(anchor))
            if key and len(key) >= 4 and f" {key} " in hay:
                return anchor
        return ""

    def authority_for(self, host: str) -> dict | None:
        for item in (self.area or {}).get("authorities") or []:
            if item["host"] and (host == item["host"] or host.endswith("." + item["host"])):
                return item
        return None

    # --- Umkreis ---------------------------------------------------------------------------------------------
    async def load_area(self) -> None:
        loc = self.subject.get("location") or None
        if not loc or loc.get("lat") is None or not self.http.enabled("osm"):
            return
        radius = float(loc.get("radius_km") or 10)
        role = self.subject.get("role") or ""
        schools = radius <= 15 or bool(preferred_kinds(role) & {"Schule", "Bildungseinrichtung"})
        try:
            elements = await geo.overpass_data(self.http, _overpass_query(loc["lat"], loc["lon"], radius, schools))
        except SourceDisabled:
            return
        except SourceError as exc:
            self.report.error("osm", str(exc))
            self.notes.append("Orte und Behörden im Umkreis ließen sich nicht laden – der Suchradius gilt nur über den "
                              "Ortsnamen.")
            elements = []
        area = parse_area(elements, loc, radius, role)
        area.update(center_name=loc.get("name") or (loc.get("label") or "").split(",")[0], radius_km=radius,
                    label=loc.get("label") or loc.get("name") or "", lat=loc["lat"], lon=loc["lon"],
                    schools=schools)
        if elements:
            area["source"] = self.report.cite("osm", f"Orte und öffentliche Stellen im Umkreis von {radius:g} km "
                                                     f"um {area['center_name']}",
                                              f"https://www.openstreetmap.org/#map=11/{loc['lat']:.4f}/{loc['lon']:.4f}")
        self.area = area

    # --- Suche und Seiten ------------------------------------------------------------------------------------
    async def search(self, task: dict, query: str, limit: int = 8) -> list[dict]:
        from ..agent.web import SearchError, search_ready, search_web

        query = _flat(query)[:240]
        if not query or query.lower() in self.queries_done:
            return []
        if not self.http.enabled("websearch") or search_ready(self.core):
            self.search_reason = self.search_reason or search_ready(self.core) or \
                "Die Websuche ist für die Recherche abgeschaltet."
            return []
        if self.budget["queries"] <= 0 or self.time_left() < 8:
            return []
        self.budget["queries"] -= 1
        self.queries_done.add(query.lower())
        task["searched"].append(query)
        task["doing"] = f"sucht: {query}"
        self._emit()
        provider = self.core.get("search_provider") or "duckduckgo"
        async with self.search_lock:
            started = time.monotonic()
            try:
                hits = await search_web(self.core, query, limit)
            except SearchError as exc:
                self.http.requests.append(Request("websearch", f"websearch://{provider}/?q={query}", None,
                                                  round((time.monotonic() - started) * 1000), str(exc)[:80]))
                self.search_reason = self.search_reason or str(exc)
                return []
            finally:
                if provider == "duckduckgo" and self.core.http_transport is None:
                    await asyncio.sleep(SEARCH_GAP)
        self.stats["queries"] += 1
        self.http.requests.append(Request("websearch", f"websearch://{provider}/?q={query}", 200,
                                          round((time.monotonic() - started) * 1000)))
        return hits

    async def read(self, task: dict, url: str) -> dict | None:
        """Seite (HTML oder PDF) lesen – einmal je Recherche, gesperrte Hosts nie."""
        url = url.split("#")[0]
        host = host_of(url)
        if not host or self.blocked(host):
            self.stats["dropped_blocked"] += 1
            return None
        if url in self.pages:
            return self.pages[url]
        if self.budget["pages"] <= 0 or self.time_left() < 5:
            return None
        self.budget["pages"] -= 1
        task["doing"] = f"liest: {host}"
        self._emit()
        try:
            response = await self.http.get("web", url, allow_any_public=True, max_redirects=3, timeout=12,
                                           headers=webintel.WEB_HEADERS)
        except SourceDisabled:
            raise
        except SourceError:
            self.pages[url] = None
            return None
        self.stats["pages"] += 1
        final = str(response.url)
        ctype = response.headers.get("content-type", "").lower()
        if "pdf" in ctype or final.lower().split("?")[0].endswith(".pdf"):
            text = pdf_text(response.content)
            page = {"url": final, "host": host_of(final), "title": urlparse(final).path.rsplit("/", 1)[-1][:120] or host,
                    "text": text, "links": [], "pdf": True}
        elif "html" in ctype or not ctype:
            parsed = webintel.parse_html(webintel.decode(response))
            page = {"url": final, "host": host_of(final), "title": _flat(parsed.title)[:160] or host,
                    "text": parsed.text()[:TEXT_LIMIT], "links": parsed.links[:500], "pdf": False}
        else:
            page = None
        self.pages[url] = page
        if page:
            task["read"].append({"url": page["url"], "host": page["host"], "title": page["title"], "hit": False})
        return page

    async def crawl_staff(self, task: dict, host: str, pages: int = 3) -> list[dict]:
        """Startseite einer Website und die Seiten, die nach Team, Organigramm, Ansprechpartnern klingen."""
        if host in self.crawled or self.blocked(host):
            return []
        self.crawled.add(host)
        home = None
        for start in (f"https://{host}/", f"https://www.{host}/"):
            home = await self.read(task, start)
            if home:
                break
        if not home:
            return []
        out = [home]
        links = []
        for href, text in home["links"]:
            url = urljoin(home["url"], href).split("#")[0]
            if not url.startswith(("http://", "https://")) or host_of(url) not in (host, f"www.{host}") \
                    and not host_of(url).endswith("." + host):
                continue
            probe = f"{urlparse(url).path} {text}"
            if STAFF_RE.search(probe) and url.rstrip("/") != home["url"].rstrip("/") and url not in links:
                links.append(url)
        for url in links[:pages]:
            page = await self.read(task, url)
            if page:
                out.append(page)
        return out

    # --- Auswerten -------------------------------------------------------------------------------------------
    def judge(self, page: dict) -> tuple[bool, str, str]:
        """(übernehmen?, Bezug, Grund). Bei Personen mit Standort gilt der Suchradius."""
        text = f"{page['title']}\n{page['text']}"
        if not self.mentions_subject(text):
            return False, "", "nennt den Namen nicht"
        host = page["host"]
        authority = self.authority_for(host)
        own = any(host == h or host.endswith("." + h) for h in self.own_hosts | self.known_hosts)
        place = self.place_in(text)
        anchor = self.anchor_in(text)
        if self.person and self.area:
            if not (authority or own or place or anchor):
                return False, "", "außerhalb des Suchradius"
            if authority:
                return True, "sicher", f"Website einer öffentlichen Stelle im Umkreis ({authority['name']})"
            if own:
                return True, "sicher", "bekannte Website"
            return True, "wahrscheinlich", f"nennt {place or anchor}"
        if own:
            return True, "sicher", "eigene bzw. bekannte Website"
        if anchor or place:
            return True, "wahrscheinlich", f"nennt {anchor or place}"
        return True, ("unklar" if self.person else "wahrscheinlich"), \
            "nur der Name – Namensvettern möglich" if self.person else "nennt die Firma"

    def excerpts(self, page: dict, width: int = 420, most: int = 3) -> list[str]:
        """Textstellen rund um den Namen – nur das bekommt ein Teil-Agent zu sehen."""
        flat = _flat(page["text"])
        low = flat.lower()
        needle = (self.name if self.person else self.short).lower()
        out, start = [], 0
        while len(out) < most:
            index = low.find(needle, start)
            if index < 0:
                break
            a, b = max(0, index - width), min(len(flat), index + len(needle) + width)
            out.append(flat[a:b])
            start = b
        if not out:
            from .person import snippet

            out.append(snippet(page["text"], self.name, width) if self.person else flat[:width * 2])
        return out

    def rule_facts(self, page: dict) -> list[dict]:
        found = []
        for sentence in _sentences(page["text"]):
            if not self.mentions_subject(sentence):
                continue
            if SENSITIVE.search(sentence):
                self.stats["dropped_sensitive"] += 1
                continue
            found.append({"text": "", "quote": sentence[:400], "kind": classify(sentence, page["title"], page["url"])})
            if len(found) >= 3:
                break
        if not found:
            snip = self.excerpts(page, 160, 1)[0]
            if not SENSITIVE.search(snip):
                found.append({"text": "", "quote": snip[:400], "kind": classify(snip, page["title"], page["url"])})
        return found

    def add_fact(self, task: dict, page: dict, item: dict, relation: str, why: str, by: str) -> dict | None:
        quote_text = _flat(item.get("quote") or "")
        if not quote_text:
            return None
        if self.person:
            quote_text = redact(quote_text)
        key = names.key(quote_text)[:160]
        if any(names.key(f["quote"])[:160] == key for f in self.facts):
            return None
        if by == "regel" and any(f["url"] == page["url"] and (key in names.key(f["quote"]) or names.key(f["quote"]) in key)
                                 for f in self.facts):
            return None  # dieselbe Textstelle hat schon ein Teil-Agent (mit Aussage) festgehalten
        source = "web" if page["host"] in self.crawled or self.authority_for(page["host"]) else "websearch"
        cite = self.report.cite(source, f"{page['title'][:110]} ({page['host']})", page["url"])
        kind = item.get("kind") if item.get("kind") in KINDS else "sonstiges"
        fact = {"id": f"F{len(self.facts) + 1}", "task": task["id"], "kind": kind, "kind_label": KINDS[kind],
                "text": _flat(item.get("text") or "")[:240], "quote": quote_text[:420], "url": page["url"],
                "host": page["host"], "title": page["title"][:160], "source": cite, "relation": relation,
                "relation_label": RELATIONS[relation], "why": why, "by": by, "pdf": page.get("pdf", False)}
        self.facts.append(fact)
        task["found"] += 1
        for read in task["read"]:
            if read["url"] == page["url"]:
                read["hit"] = True
        authority = self.authority_for(page["host"])
        if authority:
            authority["named"] = True
        return fact

    async def extract(self, task: dict, pages: list[tuple[dict, str, str]]) -> None:
        """Teil-Agent: ein eigenes, kleines Modellgespräch nur mit den Textstellen seiner Seiten."""
        if not pages:
            return
        by_ai: dict[int, list[dict]] = {}
        if self.model and self.time_left() > 15:
            blocks, total = [], 0
            for n, (page, _rel, _why) in enumerate(pages[:8], 1):
                parts = self.excerpts(page)
                chunk = f"[Seite {n}] {page['title']} ({page['host']})\n" + "\n…\n".join(parts)
                if total + len(chunk) > 9000:
                    break
                blocks.append(chunk)
                total += len(chunk)
            task["doing"] = "wertet aus (eigene Sitzung)"
            self._emit()
            messages = [{"role": "system", "content": AGENT_SYSTEM.format(
                            title=task["title"], why=task["why"], subject=self._subject_line())},
                        {"role": "user", "content": "\n\n".join(blocks)}]
            try:
                self.stats["model_calls"] += 1
                text, _label = await asyncio.wait_for(ai.ask(self.core, self.model, messages), max(10, self.time_left() - 3))
                data = ai.json_from(text)
                task["model"] = True
                for item in data.get("funde") or []:
                    if not isinstance(item, dict):
                        continue
                    try:
                        n = int(item.get("seite") or 0)
                    except (TypeError, ValueError):
                        continue
                    if 1 <= n <= len(blocks):
                        by_ai.setdefault(n, []).append(item)
                for item in (data.get("spuren") or [])[:4]:
                    if isinstance(item, dict):
                        self.leads.append({"query": _flat(str(item.get("suche") or ""))[:200],
                                           "site": clean_domain(str(item.get("website") or "")),
                                           "why": _flat(str(item.get("grund") or ""))[:200], "from": task["id"]})
            except Exception as exc:  # noqa: BLE001 – ohne Modell bleiben die Regeln
                task["notes"].append(f"Modell nicht erreichbar ({exc.__class__.__name__}) – Regeln ausgewertet.")
        for n, (page, relation, why) in enumerate(pages, 1):
            flat = _flat(page["text"]).lower()
            kept = 0
            for item in by_ai.get(n, []):
                quote_text = _flat(str(item.get("zitat") or ""))
                if len(quote_text) < 12 or quote_text.lower() not in flat:
                    located = locate_quote(quote_text or str(item.get("angabe") or ""), page["text"])
                    literal = located and _canon(quote_text).strip(" \"'.,;:")[:40] in _canon(located)
                    if not located or not literal and not self.names_subject(located):
                        self.stats["dropped_unverified"] += 1
                        continue
                    quote_text = located  # Wortlaut der Seite statt der ungenauen Wiedergabe des Modells
                if SENSITIVE.search(quote_text) or SENSITIVE.search(str(item.get("angabe") or "")):
                    self.stats["dropped_sensitive"] += 1
                    continue
                rel = item.get("bezug") if item.get("bezug") in RELATIONS else relation
                if rel == "sicher" and relation != "sicher":
                    rel = "wahrscheinlich"  # „sicher“ nur mit Anker (Behörde im Umkreis, bekannte Website)
                if self.add_fact(task, page, {"quote": quote_text, "text": str(item.get("angabe") or ""),
                                              "kind": str(item.get("art") or "")}, rel, why, "ki"):
                    kept += 1
            # Nichts verloren geben: jede Textstelle, die den Namen nennt, kommt in den Bericht – auch wenn das Modell
            # sie übersehen oder ungenau wiedergegeben hat (gleiche Stellen werden in add_fact zusammengelegt)
            for item in self.rule_facts(page)[:(1 if kept >= 2 else 2) if kept else 3]:
                self.add_fact(task, page, item, relation, why, "regel")

    def _subject_line(self) -> str:
        bits = [f"{'Person' if self.person else 'Firma'}: {self.name}"]
        if self.area:
            bits.append(f"Suchradius {self.area['radius_km']:g} km um {self.area['center_name']}")
        elif self.subject.get("city"):
            bits.append(f"Ort: {self.subject['city']}")
        if self.subject.get("role"):
            bits.append(f"Beruf/Behörde laut Auftrag: {self.subject['role']}")
        if self.anchors:
            bits.append("Bekannte Firmen/Arbeitgeber: " + ", ".join(self.anchors[:4]))
        return "; ".join(bits)

    # --- Teil-Agenten ----------------------------------------------------------------------------------------
    def new_task(self, kind: str, title: str, why: str, queries: list[str], sites: list[str], round_: int,
                 origin: str) -> dict | None:
        if kind not in AGENTS:
            return None
        queries = [q for q in (_flat(q)[:240] for q in queries) if q and self.query_ok(q)][:4]
        sites = [s for s in (clean_domain(s) for s in sites) if s and not self.blocked(s)][:6]
        if kind == "wissenschaft" and not self.person:
            return None
        if kind not in ("wissenschaft", "stellen") and not queries and not sites:
            return None
        if any(t["kind"] == kind and t["queries"] == queries and t["sites"] == sites for t in self.tasks):
            return None
        task = {"id": f"A{len(self.tasks) + 1}", "kind": kind, "icon": AGENTS[kind][1],
                "title": _flat(title)[:90] or AGENTS[kind][0], "why": _flat(why)[:240] or AGENTS[kind][2],
                "queries": queries, "sites": sites, "round": round_, "origin": origin, "state": "wartet",
                "searched": [], "read": [], "found": 0, "ms": 0, "model": False, "notes": [], "doing": ""}
        self.tasks.append(task)
        return task

    def query_ok(self, query: str) -> bool:
        """Jede Suchanfrage muss den Gegenstand nennen – so bleibt die Suche bei der Person bzw. Firma."""
        hay = _norm_words(query)
        if self.person:
            from .person import split_name

            last = names.key(split_name(self.name)[1])
            return bool(last) and f" {last} " in hay
        key = names.key(self.short).split(" ")[0] if names.key(self.short) else ""
        return bool(key) and f" {key} " in hay

    async def run_task(self, task: dict) -> None:
        async with self.agent_lock:
            if self.time_left() < 6:
                task["state"] = "fertig"
                task["notes"].append("Zeit abgelaufen – nicht mehr gestartet.")
                self._emit()
                return
            task["state"] = "läuft"
            self._emit()
            started = time.monotonic()
            try:
                await self._work(task)
                task["state"] = "fertig"
            except SourceDisabled:
                task["state"] = "fertig"
                task["notes"].append("Quelle abgeschaltet.")
            except Exception:  # noqa: BLE001 – ein Teil-Agent darf die anderen nie aufhalten
                log.exception("Teil-Agent %s fehlgeschlagen", task["title"])
                task["state"] = "fehler"
                task["notes"].append("Interner Fehler – die übrigen Teil-Agenten liefen weiter.")
            task["ms"] = round((time.monotonic() - started) * 1000)
            task["doing"] = ""
            self._emit()

    async def _work(self, task: dict) -> None:
        accepted: list[tuple[dict, str, str]] = []
        seen: set[str] = set()

        def take(page: dict | None) -> None:
            if not page or page["url"] in seen:
                return
            seen.add(page["url"])
            ok, relation, why = self.judge(page)
            if ok:
                accepted.append((page, relation, why))
            elif why == "außerhalb des Suchradius":
                self.stats["dropped_radius"] += 1
                task["notes"].append(f"{page['host']}: außerhalb des Suchradius, nicht übernommen")

        if task["kind"] == "wissenschaft":
            await self.openalex(task)
        if task["kind"] == "stellen" and not self.person:
            await self.job_ads(task)
        for host in task["sites"]:
            if self.budget["sites"] <= 0 or self.time_left() < 8:
                break
            self.budget["sites"] -= 1
            for page in await self.crawl_staff(task, host, 3 if self.level != "gruendlich" else 5):
                take(page)
            authority = self.authority_for(host)
            if authority:
                authority["checked"] = True
            if not any(p["host"] == host for p, _r, _w in accepted):
                # Seite selbst nennt den Namen nicht auf Start-/Teamseiten: gezielt über die Websuche auf dieser Domain
                for hit in (await self.search(task, f'"{self.name if self.person else self.short}" site:{host}', 5))[:2]:
                    if host_of(hit["url"]).endswith(host):
                        take(await self.read(task, hit["url"]))
        cap = max(1, math.ceil(self.budget["queries"] / max(1, sum(1 for t in self.tasks if t["state"] != "fertig"))))
        for query in task["queries"][:cap + 1]:
            hits = await self.search(task, query)
            for hit in hits:
                host = host_of(hit["url"])
                if not host or self.blocked(host):
                    self.stats["dropped_blocked"] += 1
                    continue
                probe = f"{hit['title']} {hit['snippet']}"
                if self.person:
                    from .person import split_name

                    last = names.key(split_name(self.name)[1])
                    if last and f" {last} " not in _norm_words(probe) and not self.mentions_subject(probe):
                        continue
                elif not self.mentions_subject(probe) and names.key(self.short).split(" ")[0] not in _norm_words(probe):
                    continue
                take(await self.read(task, hit["url"]))
                if len(accepted) >= 8:
                    break
        await self.extract(task, accepted)

    # --- Quellen mit eigener Schnittstelle ---------------------------------------------------------------------
    async def job_ads(self, task: dict) -> None:
        """Stellenangebote der Firma in der Jobbörse der Bundesagentur für Arbeit."""
        if not self.http.enabled("jobs"):
            return
        client = self.core.get("osint_jobs_client_id") or "jobboerse-jobsuche"
        task["doing"] = "fragt die Jobbörse der Bundesagentur"
        self._emit()
        offers, total, url = [], 0, ""
        for params in ({"arbeitgeber": self.name, "size": 50, "angebotsart": 1},
                       {"was": self.short, "size": 50, "angebotsart": 1}):
            try:
                data = await self.http.json("jobs", JOBS_API, params, headers={"X-API-Key": client}, timeout=20)
            except SourceDisabled:
                return
            except SourceError as exc:
                self.report.error("jobs", str(exc))
                return
            url = f"{JOBS_API}?{'&'.join(f'{k}={quote(str(v))}' for k, v in params.items())}"
            raw = (data or {}).get("stellenangebote") or [] if isinstance(data, dict) else []
            offers = [o for o in raw if isinstance(o, dict) and names.match(self.name, str(o.get("arbeitgeber") or "")) >= 0.86]
            if offers:
                try:
                    total = int((data or {}).get("maxErgebnisse") or len(raw))
                except (TypeError, ValueError):
                    total = len(raw)
                total = max(total if len(offers) == len(raw) else len(offers), len(offers))
                break
        cite = self.report.cite("jobs", f"Jobbörse der Bundesagentur: Stellen von {self.short}", url) if url else None
        center = self.subject.get("location") or None
        items = []
        for o in offers[:50]:
            place = o.get("arbeitsort") or {}
            coords = place.get("koordinaten") or {}
            km = None
            if center and coords.get("lat") is not None and coords.get("lon") is not None:
                km = round(maps._km(center["lat"], center["lon"], float(coords["lat"]), float(coords["lon"])), 1)
            items.append({"title": _flat(str(o.get("titel") or o.get("beruf") or ""))[:140],
                          "job": _flat(str(o.get("beruf") or ""))[:80], "city": _flat(str(place.get("ort") or ""))[:60],
                          "postal_code": str(place.get("plz") or "")[:10], "region": str(place.get("region") or "")[:40],
                          "date": str(o.get("aktuelleVeroeffentlichungsdatum") or "")[:10],
                          "start": str(o.get("eintrittsdatum") or "")[:10], "km": km,
                          "url": JOBS_DETAIL.format(quote(str(o.get("refnr") or ""))) if o.get("refnr") else ""})
        jobs_by_city: dict[str, int] = {}
        for item in items:
            if item["city"]:
                jobs_by_city[item["city"]] = jobs_by_city.get(item["city"], 0) + 1
        professions: dict[str, int] = {}
        for item in items:
            if item["job"]:
                professions[item["job"]] = professions.get(item["job"], 0) + 1
        dates = sorted(i["date"] for i in items if i["date"])
        self.jobs = {"total": total, "items": items, "source": cite, "cities": sorted(jobs_by_city.items(),
                                                                                       key=lambda x: -x[1])[:8],
                     "professions": sorted(professions.items(), key=lambda x: -x[1])[:8],
                     "newest": dates[-1] if dates else "", "oldest": dates[0] if dates else ""}
        task["found"] += len(items)
        if items:
            far = [c for c, _n in self.jobs["cities"] if not any(i["city"] == c and (i["km"] or 0) < 15 for i in items)]
            detail = (f"{total} offene Stellen, vor allem {', '.join(p for p, _n in self.jobs['professions'][:3])}. "
                      f"Arbeitsorte: {', '.join(f'{c} ({n})' for c, n in self.jobs['cities'][:5])}.")
            self.report.add("info", "Stellenanzeigen", f"{total} Stellenangebote in der Jobbörse der Bundesagentur",
                            detail + (f" Stellen auch fern vom Sitz ({', '.join(far[:3])}) – mögliche Niederlassungen."
                                      if far and center else ""),
                            "Stellenanzeigen zeigen Wachstum, Standorte und Schwerpunkte – Anzahl über die Zeit "
                            "beobachten.", cite)

    async def openalex(self, task: dict) -> None:
        """Autorenprofil in OpenAlex – nur übernommen, wenn die Einrichtung im Suchradius liegt oder nichts dagegen spricht."""
        if not self.http.enabled("openalex"):
            return
        task["doing"] = "fragt OpenAlex"
        self._emit()
        try:
            data = await self.http.json("openalex", f"{OPENALEX}/authors", {"search": self.name, "per-page": 10},
                                        timeout=20)
        except SourceDisabled:
            return
        except SourceError as exc:
            self.report.error("openalex", str(exc))
            return
        best = None
        for author in (data or {}).get("results") or [] if isinstance(data, dict) else []:
            if not isinstance(author, dict) or names.match(self.name, str(author.get("display_name") or "")) < 0.9:
                continue
            institutions = [i for i in author.get("last_known_institutions") or [] if isinstance(i, dict)]
            label = ", ".join(_flat(str(i.get("display_name") or "")) for i in institutions[:2])
            place = self.place_in(label) if self.area else ""
            authority = next((a for a in (self.area or {}).get("authorities") or []
                              if names.key(a["name"]) and names.key(a["name"]) in names.key(label)), None)
            near = bool(place or authority)
            german = any(i.get("country_code") == "DE" for i in institutions)
            if self.area and not near:
                self.stats["dropped_radius"] += 1
                continue
            score = (2 if near else 1 if german else 0, author.get("works_count") or 0)
            if best is None or score > best[0]:
                best = (score, author, label, near)
        if best is None:
            self.science = {"found": False}
            return
        _score, author, label, near = best
        author_id = str(author.get("id") or "").rsplit("/", 1)[-1]
        works = []
        try:
            listing = await self.http.json("openalex", f"{OPENALEX}/works", {
                "filter": f"author.id:{author_id}", "sort": "publication_year:desc", "per-page": 6}, timeout=20)
            for work in (listing or {}).get("results") or [] if isinstance(listing, dict) else []:
                venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
                works.append({"title": _flat(str(work.get("display_name") or work.get("title") or ""))[:200],
                              "year": work.get("publication_year"), "venue": _flat(str(venue))[:120],
                              "url": str(work.get("doi") or work.get("id") or "")})
        except SourceError as exc:
            self.report.error("openalex", str(exc))
        url = f"https://openalex.org/authors/{author_id}"
        cite = self.report.cite("openalex", f"OpenAlex: {author.get('display_name')} ({label or 'ohne Einrichtung'})", url)
        topics = [_flat(str(t.get("display_name") or "")) for t in (author.get("topics") or [])[:4] if isinstance(t, dict)]
        self.science = {"found": True, "name": author.get("display_name"), "institution": label, "near": near,
                        "works_count": author.get("works_count") or 0, "cited": author.get("cited_by_count") or 0,
                        "topics": topics, "works": works, "url": url, "source": cite,
                        "relation": "wahrscheinlich" if near else "unklar"}
        task["found"] += 1
        text = (f"{author.get('works_count') or 0} wissenschaftliche Werke" + (f", Einrichtung: {label}" if label else "")
                + (f", zuletzt „{works[0]['title']}“ ({works[0]['year']})" if works else ""))
        self.facts.append({"id": f"F{len(self.facts) + 1}", "task": task["id"], "kind": "veroeffentlichung",
                           "kind_label": KINDS["veroeffentlichung"], "text": text[:240], "quote": text[:420],
                           "url": url, "host": "openalex.org", "title": f"OpenAlex: {author.get('display_name')}",
                           "source": cite, "relation": self.science["relation"],
                           "relation_label": RELATIONS[self.science["relation"]],
                           "why": "Einrichtung im Suchradius" if near else "Name stimmt, Einrichtung nicht geprüft",
                           "by": "regel", "pdf": False})

    # --- Planen ----------------------------------------------------------------------------------------------
    def situation(self) -> dict:
        area = self.area or {}
        return {
            "gegenstand": "Person" if self.person else "Firma", "name": self.name,
            "ort": area.get("label") or self.subject.get("city") or "",
            "suchradius_km": area.get("radius_km"),
            "orte_im_radius": [p["name"] for p in area.get("places", [])[:30]],
            "oeffentliche_stellen_im_radius": [{"name": a["name"], "art": a["kind"], "website": a["host"], "km": a["km"]}
                                               for a in area.get("authorities", [])[:40] if a["host"]],
            "beruf_oder_behoerde": self.subject.get("role") or "",
            "bekannte_firmen_arbeitgeber": self.anchors[:6],
            "bekannte_websites": sorted(self.own_hosts | self.known_hosts)[:8],
            "bisher_bekannt": [str(x)[:200] for x in (self.subject.get("known") or [])[:12]],
            "budget": {"auftraege": self.limits["tasks"], "suchanfragen": self.budget["queries"],
                       "seiten": self.budget["pages"], "websites": self.budget["sites"]},
        }

    def rule_plan(self) -> None:
        n = f'"{self.name if self.person else self.short}"'
        city = (self.area or {}).get("center_name") or self.subject.get("city") or ""
        authorities = [a["host"] for a in (self.area or {}).get("authorities", []) if a["host"]]
        if self.person:
            employer = self.anchors[0] if self.anchors else ""
            if authorities:
                self.new_task("behoerden", "Behörden und öffentliche Stellen im Umkreis",
                              "Organigramme, Ansprechpartner und Mitteilungen der Verwaltung im Suchradius",
                              [], authorities[:max(2, self.limits["sites"] - 2)], 1, "plan")
            self.new_task("stellen", "Stellenausschreibungen mit dem Namen",
                          "In Ausschreibungen stehen Ansprechpartner mit Funktion und Behörde",
                          [f"{n} Stellenausschreibung", f"{n} Ansprechpartner Bewerbung {city}".strip()], [], 1, "plan")
            self.new_task("veroeffentlichungen", "Amtliche Veröffentlichungen",
                          "Sitzungsniederschriften, Amtsblätter und Bekanntmachungen nennen Zuständige",
                          [f"{n} {city} filetype:pdf".replace("  ", " "), f"{n} Niederschrift Sitzung",
                           f"{n} Amtsblatt"], [], 1, "plan")
            self.new_task("presse", "Presse und Mitteilungen", "Artikel und Pressemitteilungen mit Ort oder Arbeitgeber",
                          [f"{n} {city}".strip(), *([f"{n} {_short_company(employer)}"] if employer else [])], [], 1, "plan")
            self.new_task("vereine", "Vereine und Ehrenamt", "Vorstände und Ehrenämter im Ort",
                          [f"{n} Verein {city}".strip(), f"{n} Vorstand {city}".strip()], [], 1, "plan")
            self.new_task("wissenschaft", "Wissenschaftliche Veröffentlichungen",
                          "Bei Beschäftigten von Hochschulen und Forschung: Einrichtung und Werke", [], [], 1, "plan")
            sites = sorted(self.known_hosts)[:4]
            if sites:
                self.new_task("websites", "Bekannte Websites gründlich lesen",
                              "Team-, Kontakt- und Organigramm-Seiten der genannten Websites", [], sites, 1, "plan")
            return
        self.new_task("stellen", "Stellenangebote der Firma", "Wachstum, Standorte und Schwerpunkte aus Stellenanzeigen",
                      [f"{n} Stellenangebot", f"{n} Karriere Jobs"], [], 1, "plan")
        self.new_task("presse", "Presse und Mitteilungen", "Artikel und Pressemitteilungen",
                      [f"{n} Pressemitteilung", f"{n} {city}".strip()], [], 1, "plan")
        gov = [a["host"] for a in (self.area or {}).get("authorities", [])
               if a["host"] and a["kind"] in ("Rathaus / Verwaltung", "Behörde", "Verwaltung")]
        if gov:
            self.new_task("behoerden", "Gemeinde und Behörden am Sitz",
                          "Ratsbeschlüsse, Bauvorhaben, Förderungen und Mitteilungen zur Firma", [],
                          gov[:max(2, self.limits["sites"] // 2)], 1, "plan")
        self.new_task("veroeffentlichungen", "Dokumente und Bekanntmachungen",
                      "Bekanntmachungen, Förderbescheide und Berichte (auch PDF)",
                      [f"{n} filetype:pdf", f"{n} Bekanntmachung", f"{n} Förderung"], [], 1, "plan")
        self.new_task("netz", "Kunden, Partner und Projekte", "Referenzen und Projekte, die andere Seiten nennen",
                      [f"{n} Referenzen", f"{n} Projekt Partner"], [], 1, "plan")

    async def ai_plan(self) -> bool:
        if not self.model:
            return False
        catalog = "; ".join(f"{k} = {v[0]} ({v[2]})" for k, v in AGENTS.items()
                            if self.person or k != "wissenschaft")
        messages = [{"role": "system", "content": PLAN_SYSTEM.format(catalog=catalog, max_tasks=self.limits["tasks"])},
                    {"role": "user", "content": json.dumps({"lagebild": self.situation(), "erledigt": []},
                                                           ensure_ascii=False)}]
        try:
            self.stats["model_calls"] += 1
            text, _label = await asyncio.wait_for(ai.ask(self.core, self.model, messages, temperature=0.2), 60)
            data = ai.json_from(text)
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"Suchplan der KI nicht verfügbar ({exc.__class__.__name__}) – fester Plan.")
            return False
        made = self._take_plan(data, 1, "ki")
        self.plan_note = _flat(str(data.get("hinweis") or ""))[:300]
        if made:
            self.planned_by = "ki"
            # Was der feste Plan sicher abdeckt, ergänzen, falls die KI es vergessen hat
            if self.person and not any(t["kind"] == "wissenschaft" for t in self.tasks):
                self.new_task("wissenschaft", "Wissenschaftliche Veröffentlichungen", AGENTS["wissenschaft"][2], [], [],
                              1, "plan")
            if not self.person and not any(t["kind"] == "stellen" for t in self.tasks):
                self.new_task("stellen", "Stellenangebote der Firma", AGENTS["stellen"][2], [], [], 1, "plan")
        return made > 0

    def _take_plan(self, data: dict, round_: int, origin: str) -> int:
        made = 0
        for item in (data.get("auftraege") or [])[:self.limits["tasks"]]:
            if not isinstance(item, dict):
                continue
            task = self.new_task(str(item.get("art") or ""), str(item.get("titel") or ""), str(item.get("grund") or ""),
                                 [str(q) for q in item.get("suchen") or [] if isinstance(q, str)],
                                 [str(s) for s in item.get("websites") or [] if isinstance(s, str)], round_, origin)
            made += bool(task)
        return made

    async def next_round(self, round_: int) -> int:
        """Hauptmodell wertet die Funde aus und legt nach – ohne KI folgen die Regeln den Websites mit Treffern."""
        before = len(self.tasks)
        if self.model and self.time_left() > 40:
            facts = [{"id": f["id"], "art": f["kind_label"], "angabe": f["text"] or f["quote"][:200], "seite": f["host"],
                      "bezug": f["relation"]} for f in self.facts[:40]]
            leads = [lead for lead in self.leads if lead["query"] or lead["site"]][:12]
            done = {"suchanfragen": sorted(self.queries_done)[:60], "websites": sorted(self.crawled)[:40]}
            messages = [{"role": "system", "content": REVIEW_SYSTEM.format(
                            catalog="; ".join(f"{k} = {v[0]}" for k, v in AGENTS.items()),
                            max_tasks=max(2, self.limits["tasks"] // 2))},
                        {"role": "user", "content": json.dumps({"lagebild": self.situation(), "funde": facts,
                                                                "spuren_der_teil_agenten": leads, "erledigt": done},
                                                               ensure_ascii=False)}]
            try:
                self.stats["model_calls"] += 1
                text, _label = await asyncio.wait_for(ai.ask(self.core, self.model, messages, temperature=0.2), 60)
                self._take_plan(ai.json_from(text), round_, "ki")
            except Exception as exc:  # noqa: BLE001
                self.notes.append(f"Auswertung der Runde {round_ - 1} durch die KI fehlgeschlagen "
                                  f"({exc.__class__.__name__}).")
        if len(self.tasks) == before:
            hosts = []
            for fact in self.facts:
                host = fact["host"]
                if host not in self.crawled and host not in hosts and fact["relation"] != "unklar" \
                        and host != "openalex.org" and not _press_host(host):
                    hosts.append(host)
            if hosts:
                self.new_task("websites", "Websites mit Treffern gründlich lesen",
                              "Auf diesen Seiten steht der Name – Team-, Kontakt- und Organigramm-Seiten dort lesen",
                              [], hosts[:3], round_, "spur")
        return len(self.tasks) - before

    async def summarize(self) -> None:
        counts: dict[str, int] = {}
        for fact in self.facts:
            counts[fact["kind_label"]] = counts.get(fact["kind_label"], 0) + 1
        hosts = sorted({f["host"] for f in self.facts})
        rule_text = (f"Die Teil-Agenten haben {len(self.facts)} Fundstellen auf {len(hosts)} Websites belegt"
                     + (": " + ", ".join(f"{n} × {k}" for k, n in sorted(counts.items(), key=lambda x: -x[1])) if counts
                        else "") + ".") if self.facts else "Die Teil-Agenten haben keine weiteren belegten Fundstellen gefunden."
        order = {"sicher": 0, "wahrscheinlich": 1, "unklar": 2}
        top = sorted(self.facts, key=lambda f: (order[f["relation"]], f["kind"] == "sonstiges"))[:5]
        self.summary = {"text": rule_text, "by": "regel",
                        "points": [{"text": f"{f['kind_label']}: {f['text'] or f['quote'][:180]}", "facts": [f["id"]]}
                                   for f in top]}
        if not self.model or not self.facts or self.time_left() < 10:
            return
        facts = [{"id": f["id"], "art": f["kind_label"], "angabe": f["text"] or "", "zitat": f["quote"][:240],
                  "seite": f["host"], "bezug": f["relation"]} for f in self.facts[:50]]
        messages = [{"role": "system", "content": SUMMARY_SYSTEM},
                    {"role": "user", "content": json.dumps({"gegenstand": self._subject_line(), "funde": facts},
                                                           ensure_ascii=False)}]
        try:
            self.stats["model_calls"] += 1
            text, _label = await asyncio.wait_for(ai.ask(self.core, self.model, messages, temperature=0.1),
                                                  max(10, min(60, self.time_left())))
            data = ai.json_from(text)
        except Exception:  # noqa: BLE001
            return
        ids = {f["id"] for f in self.facts}
        points = []
        for item in (data.get("punkte") or [])[:8]:
            if not isinstance(item, dict):
                continue
            refs = [str(r) for r in item.get("funde") or [] if str(r) in ids]
            text_ = _flat(str(item.get("text") or ""))[:300]
            if refs and text_ and not SENSITIVE.search(text_):
                points.append({"text": text_, "facts": refs[:4]})
        fazit = _flat(str(data.get("fazit") or ""))[:700]
        if points:
            self.summary = {"text": fazit if fazit and not SENSITIVE.search(fazit) else rule_text, "by": "ki",
                            "points": points}

    # --- Ablauf ----------------------------------------------------------------------------------------------
    async def run(self) -> dict:
        await self.load_area()
        if not await self.ai_plan():
            self.rule_plan()
        for round_ in range(1, self.limits["rounds"] + 1):
            pending = [t for t in self.tasks if t["state"] == "wartet"]
            if not pending:
                break
            self.stats["rounds"] = round_
            self._emit()
            before = len(self.facts)
            await asyncio.gather(*(self.run_task(t) for t in pending))
            if round_ == self.limits["rounds"] or self.time_left() < 30 or \
                    (self.budget["queries"] <= 0 and self.budget["pages"] <= 0):
                break
            if len(self.facts) == before and round_ > 1:
                break
            if not await self.next_round(round_ + 1):
                break
        await self.summarize()
        return self.finish()

    def finish(self) -> dict:
        area = self.area or {}
        section = {
            "subject": {"kind": self.subject.get("kind"), "name": self.name, "role": self.subject.get("role") or "",
                        "city": self.subject.get("city") or ""},
            "model": self.model_label(), "planned_by": self.planned_by, "plan_note": self.plan_note,
            "level": self.level, "parallel": self.parallel,
            "area": {k: area.get(k) for k in ("label", "center_name", "radius_km", "source", "schools")} | {
                "places": len(area.get("places") or []), "place_names": [p["name"] for p in (area.get("places") or [])[:24]],
                "authorities": [a for a in area.get("authorities") or [] if a["host"]][:30],
                "authorities_total": len(area.get("authorities") or [])} if area else None,
            "tasks": [{k: v for k, v in t.items() if k != "doing"} for t in self.tasks],
            "facts": self.facts, "jobs": self.jobs, "science": self.science, "summary": self.summary,
            "stats": {**self.stats, "agents": len(self.tasks), "facts": len(self.facts),
                      "hosts": len({f["host"] for f in self.facts}),
                      "seconds": round(time.monotonic() - self.started, 1)},
            "search": self.search_reason, "notes": self.notes[:6],
        }
        self.report.sections["scout"] = section
        if self.facts:
            best = [f for f in self.facts if f["relation"] != "unklar"] or self.facts
            self.report.add("info", "KI-Ermittler",
                            f"{len(self.facts)} weitere Fundstellen über die selbstständige Suche",
                            "; ".join(f"{f['kind_label']}: {(f['text'] or f['quote'])[:140]}" for f in best[:3]),
                            "Fundstellen im Abschnitt „KI-Ermittler“ prüfen – bei „Bezug unklar“ sind Namensvettern "
                            "möglich.", [f["source"] for f in best[:3]])
        elif self.tasks:
            self.report.add("info", "KI-Ermittler", "Selbstständige Suche ohne weitere Fundstellen",
                            f"{len(self.tasks)} Teil-Agenten, {self.stats['queries']} Suchanfragen, "
                            f"{self.stats['pages']} Seiten gelesen"
                            + (f", {self.stats['dropped_radius']} Seiten außerhalb des Suchradius verworfen"
                               if self.stats["dropped_radius"] else "") + "."
                            + (f" {self.search_reason}" if self.search_reason else ""))
        return section


def _short_company(name: str) -> str:
    cleaned = re.sub(rf"\s*(?:{webintel.LEGAL_FORM})\s*$", "", name or "").strip(" ,")
    return cleaned or name


PRESS_HINT = re.compile(r"zeitung|nachrichten|news|presse|kurier|anzeiger|blatt|rundschau|tagblatt|bote|post\b|ndr|wdr|"
                        r"swr|br\.de|mdr|rbb|hr\.de|merkur|abendblatt", re.I)


def _press_host(host: str) -> bool:
    from .localpress import REGIONAL

    papers = {d for items in REGIONAL.values() for _n, d in items}
    return any(host == d or host.endswith("." + d) for d in papers) or bool(PRESS_HINT.search(host))


PLAN_SYSTEM = """Du leitest eine OSINT-Recherche in öffentlichen Quellen und verteilst die Suche auf Teil-Agenten.
Jeder Teil-Agent bekommt einen Auftrag mit eigenen Suchanfragen und/oder Websites und arbeitet in einer eigenen, kleinen
Sitzung. Du siehst später nur seine verdichteten Funde.
Antworte ausschließlich mit einem JSON-Objekt:
{{"auftraege": [{{"art": "<Art>", "titel": "kurz", "grund": "warum das Neues bringen kann", "suchen": ["Suchanfrage"],
"websites": ["domain.de"]}}], "hinweis": "ein Satz zur Strategie"}}
Arten: {catalog}
Regeln:
- Höchstens {max_tasks} Aufträge, je Auftrag höchstens 4 Suchanfragen und 6 Websites. Verschiedene Blickwinkel statt
  Wiederholungen.
- Jede Suchanfrage nennt den Namen in Anführungszeichen. Operatoren wie site: und filetype:pdf sind erlaubt.
- Halte den Suchradius ein: Nutze Orte und öffentliche Stellen aus dem Lagebild. Für die Art „behoerden“ nimm die
  Websites aus „oeffentliche_stellen_im_radius“, die zum Beruf bzw. zur Behörde passen.
- Bei Personen nur die berufliche bzw. öffentliche Rolle: Arbeitgeber, Behörde, Funktion, Zuständigkeit,
  Veröffentlichungen, Ehrenamt, Stellenausschreibungen mit der Person als Ansprechpartner. Keine Privatanschrift,
  keine Telefonnummern, keine Familie, nichts zu Gesundheit, Religion, Politik, Herkunft oder Sexualleben.
- Keine sozialen Netzwerke, keine Personensuchmaschinen, keine Telefonbücher."""

REVIEW_SYSTEM = """Du leitest eine OSINT-Recherche und wertest die Funde der Teil-Agenten aus, bevor du nachlegst.
Antworte ausschließlich mit einem JSON-Objekt:
{{"auftraege": [{{"art": "<Art>", "titel": "kurz", "grund": "welcher Spur du nachgehst", "suchen": ["Suchanfrage"],
"websites": ["domain.de"]}}]}}
Arten: {catalog}
Regeln:
- Höchstens {max_tasks} neue Aufträge – nur solche, die einer konkreten Spur aus den Funden nachgehen (neuer Arbeitgeber,
  neue Behörde oder Abteilung, neue Website, ein Dokument). Eine leere Liste, wenn nichts Neues zu erwarten ist.
- Nichts wiederholen, was unter „erledigt“ steht. Jede Suchanfrage nennt den Namen in Anführungszeichen.
- Suchradius einhalten. Bei Personen nur die berufliche bzw. öffentliche Rolle, keine sensiblen Daten, keine sozialen
  Netzwerke, keine Personensuchmaschinen."""

AGENT_SYSTEM = """Du bist ein Teil-Agent einer OSINT-Recherche mit einem einzigen Auftrag: {title} – {why}.
Gegenstand: {subject}.
Du bekommst nummerierte Textstellen von öffentlichen Seiten. Antworte ausschließlich mit einem JSON-Objekt:
{{"funde": [{{"seite": 1, "angabe": "kurze sachliche Aussage", "zitat": "Satz wörtlich aus der Textstelle",
"art": "rolle|arbeitgeber|stelle|veroeffentlichung|ehrenamt|projekt|presse|standort|sonstiges",
"bezug": "sicher|wahrscheinlich|unklar"}}], "spuren": [{{"suche": "Suchanfrage mit dem Namen", "grund": "warum"}},
{{"website": "domain.de", "grund": "warum"}}]}}
Regeln:
- Nur was wörtlich in der Textstelle steht. Das Zitat muss Zeichen für Zeichen aus dem Text stammen.
- „bezug“: sicher nur, wenn Ort, Arbeitgeber oder Behörde aus dem Gegenstand dabeistehen; unklar bei möglichen
  Namensvettern.
- Bei Personen nur die berufliche bzw. öffentliche Rolle. Keine Privatanschrift, keine Telefonnummern oder E-Mails,
  nichts zu Gesundheit, Religion, Politik, Herkunft oder Sexualleben.
- Höchstens 6 Funde und 3 Spuren. Keine Funde erfinden – lieber eine leere Liste."""

SUMMARY_SYSTEM = """Du fasst die belegten Funde einer OSINT-Recherche zusammen.
Antworte ausschließlich mit einem JSON-Objekt:
{"fazit": "2 bis 4 sachliche Sätze", "punkte": [{"text": "eine Aussage", "funde": ["F1", "F3"]}]}
Regeln: Jede Aussage stützt sich auf die angegebenen Funde (Kennungen wie F1). Nichts dazuerfinden, keine Vermutungen
als Tatsache. Bei „Bezug unklar“ ausdrücklich sagen, dass es ein Namensvetter sein kann. Bei Personen nur die berufliche
bzw. öffentliche Rolle. Höchstens 6 Punkte. Antworte auf Deutsch."""


async def investigate(core, http: OsintHttp, report: Report, subject: dict,
                      progress: Progress | None = None) -> dict | None:
    """Startet den KI-Ermittler. Liefert den Abschnitt ``scout`` des Berichts – oder ``None``, wenn er aus ist."""
    if not core.get_bool("osint_scout") or not subject.get("name"):
        return None
    scout = Scout(core, http, report, subject, progress)
    try:
        return await scout.run()
    except SourceDisabled:
        return scout.finish()
