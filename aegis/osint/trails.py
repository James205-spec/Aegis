"""Querverbindungen: Die Werkzeuge der Firmenprüfung ergänzen sich gegenseitig – in mehreren Runden.

Jede Quelle liefert Ansatzpunkte, die eine andere Quelle weiterverfolgen kann:

- **Website finden:** Nennen weder Eingabe noch Register eine Website, sucht Ægis sie selbst – über Wikidata,
  den eingestellten Suchdienst („Firmenname Impressum“) und naheliegende Domains. Übernommen wird eine Website nur,
  wenn ihr *eigenes Impressum* die Firma nennt (gleiche Registernummer oder gleicher Name am gleichen Ort).
- **Impressum → Netz:** Telefonnummer, Anschrift, USt-IdNr. und E-Mail-Adresse aus Impressum und Register gehen an
  den Suchdienst. Wo sie sonst noch auftauchen, liest Ægis die Fundstelle und prüft, ob der Anker dort wirklich steht.
- **Fremde Websites → Impressum:** Jede neue Domain – aus der Websuche, der E-Mail-Adresse im Impressum, den
  strukturierten Daten oder der Rückwärtssuche der Website-Fotos – wird über ihr eigenes Impressum zugeordnet:
  dieselbe Firma, eine verbundene Firma (gleiche Anschrift, Telefonnummer oder Person) oder eine fremde Firma.
- **Neue Namen → Sanktionslisten und Spuren:** Firmen und Personen aus fremden Impressen laufen gegen die
  Sanktionslisten und landen als „Spuren“ zum Weiterprüfen im Bericht.
- **Neue Anschriften → Standort:** Findet sich die Anschrift erst auf einer weiteren Website der Firma, baut Ægis
  damit das 3D-Modell.

Was dabei neu herauskommt, wandert in die nächste Runde (je nach Tiefe der Nachrecherche bis zu drei Runden).

Rechtlicher Rahmen wie im Rest der Recherche: nur öffentlich abrufbare Seiten, keine Anmeldung, keine sozialen
Netzwerke, keine Personensuchmaschinen oder Telefonbücher (werden verworfen, ohne sie aufzurufen). Personen werden
nur in ihrer geschäftlichen Rolle gesucht – zusammen mit dem Firmennamen.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

from . import names, webintel
from .net import OsintHttp, Request, SourceDisabled, SourceError
from .report import Report

log = logging.getLogger("aegis.osint")

# Budget je Tiefe der Nachrecherche (Einstellung ``osint_followup``)
LIMITS = {"aus": {"rounds": 1, "searches": 4, "sites": 3, "pages": 4},
          "normal": {"rounds": 2, "searches": 9, "sites": 6, "pages": 10},
          "gruendlich": {"rounds": 3, "searches": 18, "sites": 12, "pages": 22}}
# Nie abrufen: soziale Netzwerke, Personensuchmaschinen, Telefonbücher, Bewertungsportale, Registerkopien.
BLOCKED = ("linkedin.", "xing.", "facebook.", "instagram.", "tiktok.", "twitter.", "x.com", "threads.net",
           "pinterest.", "youtube.", "reddit.", "snapchat.", "vk.com", "ok.ru", "telegram.", "whatsapp.",
           "dasoertliche.", "dastelefonbuch.", "11880.", "telefonbuch.", "yasni.", "spokeo.", "pipl.", "radaris.",
           "peoplefinder", "personensuche", "stayfriends.", "123people", "truepeoplesearch", "whitepages.",
           "intelius.", "beenverified.", "familysearch.", "ancestry.", "myheritage.", "werkenntwen.",
           "tellows.", "wer-ruft-an", "werruft.", "cleverdialer.", "sync.me", "truecaller.")
# Seiten, die Firmendaten nur sammeln: werden gelesen, aber nie als „Website der Firma“ übernommen.
DIRECTORIES = ("northdata.", "firmenwissen.", "online-handelsregister.", "unternehmensregister.", "handelsregister.",
               "bundesanzeiger.", "wlw.de", "gelbeseiten.", "goyellow.", "cylex", "firmania.", "meinestadt.",
               "branchenbuch", "kompass.", "dnb.com", "creditreform.", "moneyhouse.", "firmenabc.", "implisense.",
               "companyhouse.", "kununu.", "trustpilot.", "provenexpert.", "yelp.", "golocal.", "wikipedia.",
               "wikidata.", "google.", "bing.", "duckduckgo.", "openstreetmap.", "11880", "hotfrog.", "wogibtswas.",
               "stadtbranchenbuch", "werzuwem.", "firmeneintrag", "unternehmen24", "dialo.", "infobel.")
FREEMAIL = ("gmail.", "googlemail.", "gmx.", "web.de", "t-online.", "yahoo.", "outlook.", "hotmail.", "live.",
            "icloud.", "me.com", "aol.", "freenet.", "posteo.", "mail.de", "proton", "arcor.", "1und1.", "online.de")
ORIGIN_ICON = {"websuche": "search", "impressum": "doc", "register": "landmark", "wikidata": "globe",
               "rueckwaertssuche": "image", "struktur": "code", "domain": "globe", "website": "globe"}
RELATION_LABEL = {"gleich": "dieselbe Firma", "verbunden": "verbundene Firma", "fremd": "andere Firma",
                  "verzeichnis": "Firmenverzeichnis", "unklar": "nicht zuzuordnen", "offline": "nicht erreichbar"}


def depth(core) -> str:
    value = core.get("osint_followup")
    return value if value in LIMITS else "normal"


def host_of(url: str) -> str:
    return (urlparse(url if "//" in url else f"https://{url}").hostname or "").lower().removeprefix("www.")


def blocked(host: str) -> bool:
    return any(b in host for b in BLOCKED)


def directory(host: str) -> bool:
    return any(d in host for d in DIRECTORIES)


def phone_key(value: str) -> str:
    """Telefonnummer vergleichbar machen: „+49 (0)40 123456-0“ und „040 1234560“ ergeben „401234560“."""
    digits = re.sub(r"\(0\)", "", value or "")
    digits = re.sub(r"\D", "", digits)
    for prefix in ("0049", "49", "0043", "43", "0041", "41"):
        if digits.startswith(prefix) and len(digits) - len(prefix) >= 7:
            digits = digits[len(prefix):]
            break
    return digits.lstrip("0")


PHONE_IN_TEXT = re.compile(r"(?:\+|\b0)[\d ()/\-–.]{6,22}\d")


def phones_in(text: str) -> set[str]:
    return {phone_key(m.group(0)) for m in PHONE_IN_TEXT.finditer(text or "") if len(phone_key(m.group(0))) >= 7}


def street_key(street: str) -> str:
    text = (street or "").lower().replace("straße", "str").replace("strasse", "str").replace("str.", "str")
    return re.sub(r"[^a-z0-9äöü]", "", text)


def mail_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower().strip(". ") if "@" in (email or "") else ""


def short_name(name: str) -> str:
    """Firmenname ohne Rechtsform – so steht er in Suchergebnissen meist."""
    cleaned = re.sub(rf"\s*(?:{webintel.LEGAL_FORM})\s*$", "", name or "").strip(" ,")
    return cleaned or name


class Trails:
    """Hält die Fakten der Recherche zusammen und verfolgt neue Ansatzpunkte quer über die Werkzeuge."""

    def __init__(self, core, http: OsintHttp, report: Report, name: str, reg: dict | None, level: str):
        self.core, self.http, self.report = core, http, report
        self.name, self.reg = name, reg or {}
        self.level = level if level in LIMITS else "normal"
        self.limits = LIMITS[self.level]
        self.section: dict[str, Any] = {
            "level": self.level, "rounds": 0, "searches": 0, "sites_checked": 0, "steps": [], "sites": [],
            "mentions": [], "leads": [], "website": None, "addresses": [], "sources_used": [],
            "search": "", "notes": []}
        report.sections["trails"] = self.section
        self.own_hosts: set[str] = set()
        self.done: set[tuple[str, str]] = set()
        self.queue: list[dict] = []
        self.pages_read = 0
        self.persons: set[str] = set()
        self.phones: set[str] = set()
        self.streets: set[str] = set()
        self.postals: set[str] = set()
        self.vats: set[str] = set()
        self.registers: set[str] = set()
        self._learn_from_report()

    # --- Wissen aus dem Bericht --------------------------------------------------------------------
    def _learn_from_report(self) -> None:
        s = self.report.sections
        reg = self.reg
        imp = s.get("imprint") or {}
        if reg:
            if reg.get("register_number"):
                self.registers.add(reg["register_number"].lstrip("0"))
            if reg.get("street"):
                self.streets.add(street_key(reg["street"]))
            if reg.get("postal_code"):
                self.postals.add(reg["postal_code"])
            if reg.get("vat_id"):
                self.vats.add(reg["vat_id"].upper())
            for person in (reg.get("management") or []) + (reg.get("owners") or []):
                if person.get("kind") == "person":
                    self.persons.add(names.key(person["name"]))
        if imp.get("found") or imp.get("postal_code"):
            if imp.get("register_number"):
                self.registers.add(imp["register_number"].lstrip("0"))
            if imp.get("street"):
                self.streets.add(street_key(imp["street"]))
            if imp.get("postal_code"):
                self.postals.add(imp["postal_code"])
            if imp.get("vat_id"):
                self.vats.add(imp["vat_id"].upper())
            if imp.get("phone"):
                self.phones.add(phone_key(imp["phone"]))
            for person in imp.get("management") or []:
                self.persons.add(names.key(person))
        for page in s.get("webpages") or []:
            self.own_hosts.add(host_of(page["url"]))
        self.phones.discard("")

    def used(self, label: str) -> None:
        if label not in self.section["sources_used"]:
            self.section["sources_used"].append(label)

    def step(self, origin: str, source: str, found: str, outcome: str, kind: str = "info", cite: int | None = None,
             via: int | None = None, **extra) -> int:
        """Ein Glied der Kette: Woher kam der Ansatz, was wurde gefunden, was folgte daraus."""
        number = len(self.section["steps"]) + 1
        self.section["steps"].append({"n": number, "round": max(1, self.section["rounds"]), "origin": origin,
                                      "icon": ORIGIN_ICON.get(origin, "radar"), "source": source[:160],
                                      "found": found[:240], "outcome": outcome[:300], "kind": kind, "cite": cite,
                                      "via": via, **extra})
        return number

    def push(self, kind: str, value: str, origin: str, label: str, via: int | None = None, **extra) -> None:
        value = (value or "").strip()
        if not value:
            return
        token = (kind, value.lower())
        if token in self.done or any((q["kind"], q["value"].lower()) == token for q in self.queue):
            return
        self.queue.append({"kind": kind, "value": value, "origin": origin, "label": label, "via": via, **extra})

    def lead(self, kind: str, target: str, reason: str, **extra) -> None:
        if not target or names.key(target) == names.key(self.name):
            return
        if any(item["kind"] == kind and names.key(item["target"]) == names.key(target) for item in self.section["leads"]):
            return
        self.section["leads"].append({"kind": kind, "target": target, "reason": reason, **extra})

    # --- Zuordnung über das Impressum ------------------------------------------------------------------
    def identity(self, imprint: dict) -> tuple[str, str]:
        """Wem gehört eine Website? Entscheidet allein ihr eigenes Impressum."""
        if not imprint or not (imprint.get("found") or imprint.get("postal_code")):
            return "unklar", "kein Impressum"
        number = (imprint.get("register_number") or "").lstrip("0")
        same_name = bool(imprint.get("name")) and (names.match(self.name, imprint["name"]) >= 0.85
                                                    or names.key(imprint["name"]) == names.key(self.name))
        if number and number in self.registers and (same_name or not imprint.get("name")):
            return "gleich", f"gleiche Registernummer ({imprint.get('register_type') or 'HRB'} {imprint['register_number']})"
        if number and self.registers and number not in self.registers and same_name:
            return "fremd", (f"gleicher Name, aber andere Registernummer ({imprint.get('register_type') or 'HRB'} "
                             f"{imprint['register_number']})")
        same_place = bool(imprint.get("postal_code")) and (not self.postals or imprint["postal_code"] in self.postals)
        if same_name and same_place:
            return "gleich", "gleicher Name und Ort"
        ties = []
        if imprint.get("street") and street_key(imprint["street"]) in self.streets and imprint.get("postal_code") in self.postals:
            ties.append("gleiche Anschrift")
        if imprint.get("phone") and phone_key(imprint["phone"]) in self.phones:
            ties.append("gleiche Telefonnummer")
        if imprint.get("vat_id") and imprint["vat_id"].upper() in self.vats:
            ties.append("gleiche USt-IdNr.")
        shared = [p for p in imprint.get("management") or [] if names.key(p) in self.persons]
        if shared:
            ties.append(f"gleiche Person ({', '.join(shared[:2])})")
        if same_name and not imprint.get("postal_code"):
            return "gleich", "gleicher Name"
        if ties:
            return "verbunden", ", ".join(ties)
        return "fremd", "anderer Anbieter"

    async def check_site(self, host: str, origin: str, why: str, via: int | None = None) -> dict | None:
        """Eine Domain über ihr Impressum zuordnen."""
        host = host_of(host)
        if not host or blocked(host) or ("site", host) in self.done:
            return None
        self.done.add(("site", host))
        if host in self.own_hosts:
            return None
        if self.section["sites_checked"] >= self.limits["sites"] or not self.http.enabled("web"):
            self.section["notes"].append(f"{host} nicht mehr geprüft (Grenze der Nachrecherche erreicht)")
            return None
        self.section["sites_checked"] += 1
        self.used("Websites und Impressen")
        if directory(host):
            entry = {"host": host, "origin": origin, "why": why, "relation": "verzeichnis",
                     "relation_label": RELATION_LABEL["verzeichnis"], "name": "", "address": "", "url": f"https://{host}/"}
            self.section["sites"].append(entry)
            return entry
        try:
            data = await webintel.investigate(self.core, self.http, host, self.report, light=True, section="probe")
        except SourceDisabled:
            return None
        except SourceError as exc:
            data = {"reachable": False, "error": str(exc)}
        imprint = data.get("imprint") or {}
        relation, reason = self.identity(imprint) if data.get("reachable") else ("offline", "nicht erreichbar")
        address = ", ".join(x for x in (imprint.get("street"), " ".join(y for y in (imprint.get("postal_code"),
                                                                                    imprint.get("city")) if y)) if x)
        cite = imprint.get("cite") if data.get("reachable") else None
        entry = {"host": host, "origin": origin, "why": why, "relation": relation, "relation_label": RELATION_LABEL[relation],
                 "reason": reason, "name": imprint.get("name", ""), "address": address,
                 "register": f"{imprint.get('register_type') or 'HRB'} {imprint['register_number']}" if imprint.get("register_number") else "",
                 "register_court": imprint.get("register_court", ""), "management": imprint.get("management", [])[:4],
                 "phone": imprint.get("phone", ""), "email": imprint.get("email", ""), "url": imprint.get("url") or data.get("home") or f"https://{host}/",
                 "cite": cite, "address_from": imprint.get("address_from", ""), "data": data}
        self.section["sites"].append(entry)
        return entry

    # --- Website finden --------------------------------------------------------------------------------
    async def find_website(self, wikidata: dict | None, city: str) -> str:
        """Website der Firma suchen, wenn niemand sie genannt hat. Liefert den Host oder ''."""
        candidates: list[tuple[str, str, str]] = []
        if (wikidata or {}).get("website"):
            candidates.append((host_of(wikidata["website"]), "wikidata", "Website laut Wikidata"))
        hits = await self.search(f'"{short_name(self.name)}" Impressum {city}'.strip(), "Website-Suche", 8)
        for hit in hits:
            host = host_of(hit["url"])
            if host and not blocked(host) and not directory(host):
                candidates.append((host, "websuche", f"Suchtreffer „{hit['title'][:80]}“"))
        for guess in self._guesses():
            candidates.append((guess, "domain", "naheliegende Domain"))
        seen: set[str] = set()
        tried = 0
        for host, origin, why in candidates:
            if not host or host in seen or blocked(host) or directory(host):
                continue
            seen.add(host)
            if tried >= max(3, self.limits["sites"] // 2 + 2):
                break
            tried += 1
            entry = await self.check_site(host, origin, why)
            if not entry:
                continue
            if entry["relation"] == "gleich":
                self.section["website"] = {"host": host, "origin": origin, "why": why, "reason": entry["reason"]}
                self.own_hosts.add(host)
                self.step(origin, why, host, f"Impressum bestätigt die Firma ({entry['reason']}) – Website übernommen",
                          "ok", entry.get("cite"))
                return host
            if entry["relation"] not in ("offline",) and origin != "domain":
                self.step(origin, why, host, f"Impressum gehört nicht zur Firma: {entry['reason']}"
                          + (f" ({entry['name']})" if entry.get("name") else ""), "info", entry.get("cite"))
        self.step("websuche", "Website-Suche", "keine", "Keine Website gefunden, deren Impressum die Firma nennt", "info")
        return ""

    def _guesses(self) -> list[str]:
        plain = short_name(self.name).lower()
        for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("&", " ")):
            plain = plain.replace(a, b)
        words = [w for w in re.findall(r"[a-z0-9]+", plain) if w not in ("und", "the", "of", "der", "die", "das")]
        if not words:
            return []
        joined, dashed = "".join(words), "-".join(words)
        out = [f"{dashed}.de", f"{joined}.de"] if len(words) > 1 else [f"{joined}.de"]
        out += [f"{dashed}.com"]
        if len(words) > 1 and len(words[0]) >= 5:
            out.append(f"{words[0]}.de")
        return list(dict.fromkeys(out))[:4]

    # --- Websuche --------------------------------------------------------------------------------------
    async def search(self, query: str, purpose: str, limit: int = 8) -> list[dict]:
        from ..agent.web import SearchError, search_ready, search_web

        if not self.http.enabled("websearch") or search_ready(self.core):
            if not self.section["search"]:
                self.section["search"] = search_ready(self.core) or "Websuche ist für die Recherche abgeschaltet."
            return []
        if self.section["searches"] >= self.limits["searches"]:
            return []
        self.section["searches"] += 1
        self.used("Websuche")
        started = time.monotonic()
        provider = self.core.get("search_provider") or "duckduckgo"
        try:
            hits = await search_web(self.core, query, limit)
        except SearchError as exc:
            self.http.requests.append(Request("websearch", f"websearch://{provider}/?q={query}", None,
                                              round((time.monotonic() - started) * 1000), str(exc)[:80]))
            if not self.section["search"]:
                self.section["search"] = str(exc)
            return []
        self.http.requests.append(Request("websearch", f"websearch://{provider}/?q={query}", 200,
                                          round((time.monotonic() - started) * 1000)))
        return hits

    async def _page_text(self, url: str) -> str | None:
        if self.pages_read >= self.limits["pages"]:
            return None
        self.pages_read += 1
        try:
            response = await self.http.get("web", url, allow_any_public=True, max_redirects=3, timeout=15,
                                           headers=webintel.WEB_HEADERS, ok=tuple(range(200, 500)))
        except SourceError:
            return None
        if response.status_code != 200 or "html" not in response.headers.get("content-type", "html"):
            return None
        return webintel.parse_html(webintel.decode(response)[:webintel.MAX_HTML]).text()

    @staticmethod
    def anchored(kind: str, value: str, text: str) -> bool:
        """Steht der gesuchte Anker wirklich auf der Seite?"""
        if not text:
            return False
        if kind == "phone":
            return phone_key(value) in phones_in(text)
        if kind == "address":
            street, postal = value.split("|", 1)
            flat = re.sub(r"[^a-z0-9äöü]", "", text.lower().replace("straße", "str").replace("strasse", "str")
                          .replace("str.", "str"))
            return street_key(street) in flat and postal in text
        if kind == "vat":
            return value.upper() in re.sub(r"[\s.\-]", "", text).upper()
        if kind == "email":
            return value.lower() in text.lower()
        if kind == "person":
            person, company = value.split("|", 1)
            low = " ".join(names.tokens(text))
            return names.key(person) in low and names.key(short_name(company)).split(" ")[0] in low
        return names.key(short_name(value)) in " ".join(names.tokens(text))

    def _companies_near(self, text: str, kind: str, value: str) -> list[str]:
        """Firmennamen in der Nähe des Ankers – z. B. eine andere Firma mit derselben Telefonnummer."""
        if kind == "phone":
            spots = [m.start() for m in PHONE_IN_TEXT.finditer(text) if phone_key(m.group(0)) == phone_key(value)]
        elif kind == "address":
            street = value.split("|", 1)[0]
            first = re.escape(street.split()[0][:6]) if street.split() else ""
            spots = [m.start() for m in re.finditer(first, text, re.I)] if first else []
        else:
            spots = [m.start() for m in re.finditer(re.escape(value.split("|")[0]), text, re.I)]
        found: list[str] = []
        for spot in spots[:6]:
            window = text[max(0, spot - 260):spot + 120]
            for line in window.splitlines():
                match = webintel.NAME_RE.search(line)
                if match and len(line) < 160:
                    company = " ".join(match.group(1).split()).strip(" ,.")
                    if names.match(self.name, company) < 0.85 and names.key(company) != names.key(self.name) \
                            and len(company) <= 90 and company not in found:
                        found.append(company)
        return found[:4]

    async def follow_anchor(self, fact: dict) -> None:
        """Einen Anker (Telefon, Anschrift, USt-IdNr., E-Mail, Person, Name) im Netz suchen und Fundstellen prüfen."""
        kind, value, label = fact["kind"], fact["value"], fact["label"]
        parts = value.split("|", 1)
        if kind in ("address", "person") and len(parts) < 2:
            return
        if kind == "address":
            query = f'"{parts[0]}" "{parts[1]}"'
        elif kind == "person":
            query = f'"{parts[0]}" "{short_name(parts[1])}"'
        elif kind == "name":
            query = f'"{short_name(value)}" {fact.get("city", "")}'.strip()
        else:
            query = f'"{value}"'
        hits = await self.search(query, label)
        if not hits:
            return
        via = self.step("websuche", f"Websuche nach {label}", query, f"{len(hits)} Treffer – Fundstellen werden geprüft",
                        "info", via=fact.get("via"))
        confirmed = 0
        for hit in hits:
            host = host_of(hit["url"])
            if not host or blocked(host):
                continue
            own = host in self.own_hosts or any(host.endswith("." + h) for h in self.own_hosts)
            if own:
                continue
            snippet = f"{hit['title']} {hit['snippet']}"
            text = snippet if self.anchored(kind, value, snippet) else None
            if text is None:
                text = await self._page_text(hit["url"])
                if not text or not self.anchored(kind, value, text):
                    continue
            confirmed += 1
            others = self._companies_near(text, kind, value) if kind in ("phone", "address", "email", "vat") else []
            cite = self.report.cite("websearch", f"{hit['title'][:120]} ({host})", hit["url"])
            mention = {"anchor": label, "kind": kind, "host": host, "url": hit["url"], "title": hit["title"][:160],
                       "snippet": hit["snippet"][:240], "others": others, "cite": cite,
                       "directory": directory(host)}
            self.section["mentions"].append(mention)
            if others:
                self.step("websuche", label, f"{host}: {', '.join(others[:2])}",
                          f"Dort steht dieselbe {label} auch bei {others[0]} – weitere Firma, die zusammenhängt"
                          if kind != "name" else
                          f"Dort steht derselbe Name auch bei {others[0]} – weitere Firma, die zusammenhängt",
                          "niedrig", cite, via)
                for other in others[:2]:
                    self.lead("company", other, f"gleiche {label} ({host})")
            if not directory(host) and kind != "person":
                self.push("domain", host, "websuche", f"Fundstelle der {label}", via, why=f"nennt {label} – {hit['title'][:60]}")
            if confirmed >= 4:
                break
        if confirmed:
            self.section["steps"][via - 1]["outcome"] = f"{confirmed} Fundstelle(n) nennen {label} wirklich"
        else:
            self.section["steps"][via - 1]["outcome"] = "keine Fundstelle, die den Anker wirklich nennt"

    # --- Ablauf ----------------------------------------------------------------------------------------
    def seed(self) -> None:
        """Ansatzpunkte aus allem, was die anderen Werkzeuge bisher gefunden haben."""
        s = self.report.sections
        reg, imp = self.reg, s.get("imprint") or {}
        city = reg.get("city") or imp.get("city", "")
        # E-Mail-Domain aus dem Impressum, wenn sie nicht zur Website gehört
        domain = mail_domain(imp.get("email", ""))
        if domain and domain not in self.own_hosts and not any(domain.endswith("." + h) for h in self.own_hosts):
            if any(f in domain for f in FREEMAIL):
                self.report.add("niedrig", "Impressum", "Impressum nennt eine Freemail-Adresse",
                                f"„{imp['email']}“ – Firmen mit eigener Website nutzen in der Regel eine eigene Domain.",
                                "Bei Zahlungen und Verträgen auf eine Adresse der Firmen-Domain bestehen.", imp.get("cite"))
                self.step("impressum", "E-Mail im Impressum", imp["email"], "Freemail-Adresse statt eigener Domain",
                          "niedrig", imp.get("cite"))
            else:
                self.push("domain", domain, "impressum", "E-Mail-Domain im Impressum", why=f"E-Mail {imp['email']}")
        # Weitere Domains aus Register, Wikidata und strukturierten Daten
        if reg.get("website"):
            self.push("domain", host_of(reg["website"]), "register", "Website laut Register", why="Registerauszug")
        wd = s.get("wikidata") or {}
        if wd.get("found") and wd.get("website"):
            self.push("domain", host_of(wd["website"]), "wikidata", "Website laut Wikidata", why="Wikidata")
        # Fotos der Website, die auch auf fremden Seiten stehen (Rückwärtssuche)
        for img in (s.get("images") or {}).get("items") or []:
            for match in ((img.get("reverse") or {}).get("matches") or [])[:4]:
                if match.get("kind") == "web":
                    label = (img.get("vision") or {}).get("kind_label") or "Foto"
                    self.push("domain", match["host"], "rueckwaertssuche", f"Rückwärtssuche {img.get('id', '')}",
                              why=f"{label} {img.get('id', '')} erscheint dort (identisch)" if match.get("full")
                              else f"{label} {img.get('id', '')} erscheint dort",
                              image=img.get("id", ""), image_url=match.get("url", ""))
        # Anker für die Websuche
        phone = imp.get("phone") or ""
        if phone and len(phone_key(phone)) >= 7:
            self.push("phone", phone, "impressum", "Telefonnummer")
        street = reg.get("street") or imp.get("street") or ""
        postal = reg.get("postal_code") or imp.get("postal_code") or ""
        if street and postal:
            self.push("address", f"{street}|{postal}", "register" if reg.get("street") else "impressum", "Anschrift")
        vat = imp.get("vat_id") or reg.get("vat_id") or ""
        if vat:
            self.push("vat", vat, "impressum" if imp.get("vat_id") else "register", "USt-IdNr.")
        if imp.get("email") and not any(f in mail_domain(imp["email"]) for f in FREEMAIL):
            self.push("email", imp["email"], "impressum", "E-Mail-Adresse")
        self.push("name", self.name, "register" if reg else "impressum", "Firmenname", city=city)
        if self.level == "gruendlich":
            managers = [p["name"] for p in reg.get("management") or [] if p.get("kind") == "person"][:2] \
                or (imp.get("management") or [])[:2]
            for person in managers:
                self.push("person", f"{person}|{self.name}", "register" if reg else "impressum", f"{person} mit Firmenname")

    async def run(self, rounds: int | None = None) -> None:
        """Arbeitet die Ansatzpunkte ab; was dabei neu auftaucht, kommt in die nächste Runde."""
        total = min(rounds or self.limits["rounds"], self.limits["rounds"])
        for _ in range(total):
            if not self.queue:
                break
            self.section["rounds"] += 1
            batch, self.queue = self.queue, []
            # Domains zuerst (liefern neue Anker), dann die Websuche nach Ankern
            batch.sort(key=lambda f: 0 if f["kind"] == "domain" else 1)
            for fact in batch:
                token = (fact["kind"], fact["value"].lower())
                if token in self.done:
                    continue
                self.done.add(token)
                try:
                    if fact["kind"] == "domain":
                        await self.follow_domain(fact)
                    else:
                        await self.follow_anchor(fact)
                except SourceDisabled:
                    continue
                except SourceError as exc:
                    self.report.error("web", f"Querverbindungen: {exc}")
        if self.queue:
            self.section["notes"].append(f"{len(self.queue)} weitere Ansatzpunkte nicht mehr verfolgt "
                                         "(Tiefe der Nachrecherche: „Gründlich“ verfolgt mehr)")

    async def follow_domain(self, fact: dict) -> None:
        entry = await self.check_site(fact["value"], fact["origin"], fact.get("why") or fact["label"], fact.get("via"))
        if not entry:
            return
        host, relation = entry["host"], entry["relation"]
        cite = entry.get("cite")
        origin = fact["origin"]
        if relation == "gleich":
            self.own_hosts.add(host)
            step = self.step(origin, fact["label"], host, f"Weitere Website derselben Firma ({entry['reason']})", "ok", cite,
                             fact.get("via"))
            data = entry.get("data") or {}
            imp = data.get("imprint") or {}
            # Neue Anker derselben Firma (z. B. eine zweite Telefonnummer, eine andere Anschrift)
            if imp.get("phone") and phone_key(imp["phone"]) not in self.phones:
                self.phones.add(phone_key(imp["phone"]))
                self.push("phone", imp["phone"], "website", f"Telefonnummer von {host}", step)
            if imp.get("postal_code") and imp.get("street") and street_key(imp["street"]) not in self.streets:
                self.streets.add(street_key(imp["street"]))
                self.section["addresses"].append({"street": imp["street"], "postal_code": imp["postal_code"],
                                                  "city": imp.get("city", ""), "from": f"Impressum {host}", "cite": cite})
                self.step("website", f"Impressum {host}", f"{imp['street']}, {imp['postal_code']} {imp.get('city', '')}",
                          "Weitere Anschrift der Firma", "info", cite, step)
            return
        if relation in ("offline", "verzeichnis", "unklar"):
            if origin in ("impressum", "register", "wikidata") and relation == "offline":
                self.step(origin, fact["label"], host, "Domain nicht erreichbar", "niedrig" if origin == "impressum" else "info",
                          None, fact.get("via"))
            return
        # Fremde oder verbundene Firma
        who = entry.get("name") or host
        detail = f"{who}" + (f", {entry['address']}" if entry.get("address") else "") + \
                 (f", {entry['register']}" if entry.get("register") else "")
        severity = "info"
        if origin == "rueckwaertssuche":
            severity = "niedrig" if relation == "verbunden" else "mittel"
            self.report.add(severity, "Bilder", f"Foto der Website auch bei {who}",
                            f"{fact.get('why', 'Ein Foto')} auf {host}. Laut deren Impressum: {detail}. Die Firmen hängen "
                            f"zusammen ({entry['reason']})." if relation == "verbunden" else
                            f"{fact.get('why', 'Ein Foto')} auf {host}. Laut deren Impressum: {detail}. Eine fremde Firma "
                            "mit denselben Fotos – kopierte Inhalte oder ein gemeinsamer Vorlagen-Auftritt.",
                            "Klären, wer die Fotos ursprünglich erstellt hat; bei Teamfotos besonders aufmerksam sein.", cite)
        elif origin == "impressum":
            severity = "niedrig" if relation == "verbunden" else "mittel"
            self.report.add(severity, "Impressum", "E-Mail-Domain im Impressum gehört einer anderen Firma",
                            f"{fact.get('why', '')} – das Impressum von {host} nennt {detail} (verbunden: "
                            f"{entry['reason']})." if relation == "verbunden" else
                            f"{fact.get('why', '')} – das Impressum von {host} nennt {detail}.",
                            "Klären, wer die E-Mails empfängt; Rechnungen nur an Adressen der eigenen Domain.", cite)
        elif origin == "websuche" and relation == "verbunden":
            severity = "niedrig"
            self.report.add("info", "Querverbindungen", f"Verbundene Firma gefunden: {who}",
                            f"{host} – {entry['reason']}. Laut Impressum: {detail}.",
                            "Verbindung bewerten (Konzern, Büroservice, gemeinsame Geschäftsführung).", cite)
        elif origin in ("register", "wikidata"):
            severity = "mittel"
            self.report.add("mittel", "Querverbindungen", f"Website laut {fact['label'].split()[-1]} gehört {who}",
                            f"{host}: {entry['reason']}. Laut Impressum: {detail}.",
                            "Klären, welche Website wirklich zur Firma gehört.", cite)
        self.step(origin, fact["label"], f"{host}: {who}", f"{entry['relation_label'][:1].upper()}{entry['relation_label'][1:]} – {entry['reason']}",
                  severity, cite, fact.get("via"))
        if entry.get("name"):
            node = self.report.node_for(entry["name"]) or self.report.node(f"web:{host}", entry["name"], "company",
                                                                            f"Impressum {host}")
            if self.report.root:
                label = {"rueckwaertssuche": "gleiche Fotos", "impressum": "E-Mail-Domain"}.get(origin, entry["reason"][:40])
                self.report.edge(self.report.root, node, label)
            self.lead("company", entry["name"] + (f" {entry['register']}" if entry.get("register") else ""),
                      f"{RELATION_LABEL[relation]}: {entry['reason']} ({host})")
        self.lead("domain", host, f"{RELATION_LABEL[relation]} – {fact.get('why') or fact['label']}")
        # Neue Namen gegen die Sanktionslisten
        entries = [(entry["name"], "organisation", f"Impressum {host}")] if entry.get("name") else []
        entries += [(p, "person", f"Impressum {host}") for p in entry.get("management") or []]
        self.screen(entries)

    def screen(self, entries: list[tuple[str, str, str]]) -> None:
        from . import sanctions

        section = self.report.sections.get("sanctions") or {}
        if self.core is None or not section.get("lists") or not entries:
            return
        checked = {n.lower() for n in section.get("checked") or []}
        hits = []
        for label, kind, role in entries:
            if not label or label.lower() in checked:
                continue
            checked.add(label.lower())
            section.setdefault("checked", []).append(label)
            hits += [{**hit, "query": label, "role": role} for hit in sanctions.screen(self.core, label, kind)]
        if not hits:
            return
        section["hits"] = list(section.get("hits") or []) + hits
        self.report.findings = [f for f in self.report.findings
                                if not (f["area"] == "Sanktionen" and f["severity"] == "ok")]
        self.report.add("hoch", "Sanktionen", "Möglicher Sanktionstreffer bei einer verbundenen Website",
                        "; ".join(f"{h['role']}: „{h['query']}“ ↔ {h['name']} ({h['list_label']} {h['ref']}, "
                                  f"{round(h['score'] * 100)} %)" for h in hits[:4]),
                        "Identität manuell prüfen, bevor Geschäfte mit der Firma weiterlaufen.")
        self.report.forced_risk = "hoch"
        self.step("impressum", "Sanktionslisten", ", ".join(h["query"] for h in hits[:3]),
                  "Name aus einem fremden Impressum steht womöglich auf einer Sanktionsliste", "hoch")

    def finish(self) -> dict:
        """Kennzahlen und Befund zum Abschluss; Rohdaten der geprüften Seiten werden nicht gespeichert."""
        for site in self.section["sites"]:
            site.pop("data", None)
        steps = self.section["steps"]
        sites = self.section["sites"]
        related = [s for s in sites if s["relation"] in ("verbunden", "fremd") and s.get("name")]
        self.section["summary"] = {
            "steps": len(steps), "sites": len(sites), "related": len(related),
            "mentions": len(self.section["mentions"]), "leads": len(self.section["leads"]),
            "sources": len(self.section["sources_used"])}
        if steps:
            rounds = self.section["rounds"] or 1
            mentions = len(self.section["mentions"])
            self.report.fact("Querverbindungen",
                             f"{len(steps)} Schritte in 1 Runde, {len(sites)} Websites zugeordnet, {mentions} Fundstellen"
                             if rounds <= 1 else
                             f"{len(steps)} Schritte in {rounds} Runden, {len(sites)} Websites zugeordnet, "
                             f"{mentions} Fundstellen")
        return self.section


def location_candidates(section: dict | None) -> list[dict]:
    """Anschriften derselben Firma, die erst die Querverbindungen gefunden haben – für Standort und 3D-Modell."""
    return list((section or {}).get("addresses") or [])
