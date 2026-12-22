"""Verwechselbare Domains (Typosquatting) finden – Schutz vor Phishing mit dem eigenen Namen.

Ægis erzeugt Schreibvarianten des Namens (Tippfehler, vertauschte Buchstaben, ähnlich aussehende Zeichen,
andere Endungen …) und fragt per DNS ab, welche davon registriert sind. Es wird nichts registriert und
keine der Domains aufgerufen – nur die öffentliche DNS-Auskunft gelesen.
"""
from __future__ import annotations

import asyncio
import re

from . import dns
from .net import OsintHttp, SourceError
from .report import Report

KEYBOARD = {  # Nachbartasten auf der deutschen QWERTZ-Tastatur
    "q": "wa", "w": "qesa", "e": "wrds", "r": "etfd", "t": "rzgf", "z": "tuhg", "u": "zijh", "i": "uokj",
    "o": "iplk", "p": "ol", "a": "qwsy", "s": "awedxy", "d": "serfcx", "f": "drtgvc", "g": "ftzhbv",
    "h": "gzujnb", "j": "huikmn", "k": "jiolm", "l": "kop", "y": "asx", "x": "ysdc", "c": "xdfv", "v": "cfgb",
    "b": "vghn", "n": "bhjm", "m": "njk", "1": "2q", "2": "13w", "3": "24e", "4": "35r", "5": "46t",
    "6": "57z", "7": "68u", "8": "79i", "9": "80o", "0": "9p",
}
HOMOGLYPHS = [("rn", "m"), ("m", "rn"), ("l", "1"), ("i", "l"), ("l", "i"), ("o", "0"), ("0", "o"), ("vv", "w"),
              ("w", "vv"), ("cl", "d"), ("d", "cl"), ("nn", "m"), ("e", "3"), ("a", "4"), ("s", "5"), ("g", "q")]
CYRILLIC = {"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у", "i": "і"}
TLDS = ("com", "de", "net", "org", "eu", "info", "shop", "online", "co", "io", "at", "ch", "biz", "app")
WORDS = ("login", "secure", "support", "rechnung", "service", "online", "portal", "konto", "mail", "shop")
MAX_CANDIDATES = 90
TYPE_LABELS = {"homoglyph": "Ähnliche Zeichen", "tld": "Andere Endung", "omission": "Buchstabe fehlt",
               "transposition": "Vertauscht", "replacement": "Tippfehler", "repetition": "Doppelter Buchstabe",
               "hyphenation": "Bindestrich", "addition": "Zusatzwort", "bitsquatting": "Bitfehler",
               "vowel": "Anderer Vokal", "idn": "Internationale Zeichen"}
_VALID = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def _split(domain: str) -> tuple[str, str]:
    """Trennt den eigentlichen Namen von der Endung („firma“, „co.uk“)."""
    labels = domain.split(".")
    if len(labels) >= 3 and len(labels[-2]) <= 3 and len(labels[-1]) == 2:  # z. B. co.uk, com.au
        return ".".join(labels[:-2]), ".".join(labels[-2:])
    return ".".join(labels[:-1]), labels[-1]


def permutations(domain: str) -> list[dict]:
    name, tld = _split(domain)
    if "." in name:  # Subdomain angegeben – nur den letzten Teil variieren
        name = name.rsplit(".", 1)[1]
    out: dict[str, str] = {}

    def add(kind: str, label: str, ending: str = tld) -> None:
        if label and label != name and _VALID.match(label):
            candidate = f"{label}.{ending}"
            if candidate != domain and candidate not in out:
                out[candidate] = kind

    by_type: dict[str, list] = {}

    def collect(kind: str, items) -> None:
        by_type[kind] = list(items)

    collect("homoglyph", [name.replace(a, b, 1) for a, b in HOMOGLYPHS if a in name])
    collect("tld", [(name, t) for t in TLDS if t != tld])
    collect("omission", [name[:i] + name[i + 1:] for i in range(len(name)) if len(name) > 3])
    collect("transposition", [name[:i] + name[i + 1] + name[i] + name[i + 2:] for i in range(len(name) - 1)
                              if name[i] != name[i + 1]])
    collect("replacement", [name[:i] + c + name[i + 1:] for i, ch in enumerate(name) for c in KEYBOARD.get(ch, "")])
    collect("repetition", [name[:i] + ch + name[i:] for i, ch in enumerate(name) if ch.isalnum()])
    collect("hyphenation", [name[:i] + "-" + name[i:] for i in range(1, len(name)) if "-" not in name[i - 1:i + 1]])
    collect("addition", [f"{name}-{w}" for w in WORDS] + [(f"{name}-{w}", "com") for w in WORDS[:4]])
    collect("vowel", [name[:i] + v + name[i + 1:] for i, ch in enumerate(name) if ch in "aeiou" for v in "aeiou"
                      if v != ch])
    bits = []
    for i, ch in enumerate(name):
        for bit in range(7):
            flipped = chr(ord(ch) ^ (1 << bit))
            if re.match(r"[a-z0-9]", flipped):
                bits.append(name[:i] + flipped + name[i + 1:])
    collect("bitsquatting", bits)
    idn = []
    for i, ch in enumerate(name):
        if ch in CYRILLIC:
            try:
                idn.append(("xn--" + (name[:i] + CYRILLIC[ch] + name[i + 1:]).encode("punycode").decode()))
            except UnicodeError:
                continue
    collect("idn", idn[:4])

    # Abwechselnd aus jeder Art nehmen, damit eine große Art (Tippfehler) die anderen nicht verdrängt.
    order = ["homoglyph", "tld", "omission", "transposition", "replacement", "idn", "addition", "repetition",
             "hyphenation", "vowel", "bitsquatting"]
    index = 0
    while len(out) < MAX_CANDIDATES and any(index < len(by_type[k]) for k in order):
        for kind in order:
            if index < len(by_type[kind]):
                item = by_type[kind][index]
                if isinstance(item, tuple):
                    add(kind, item[0], item[1])
                else:
                    add(kind, item)
                if len(out) >= MAX_CANDIDATES:
                    break
        index += 1
    return [{"domain": d, "type": t} for d, t in out.items()]


def display(domain: str) -> str:
    try:
        return domain.encode("ascii").decode("idna")
    except UnicodeError:
        return domain


async def investigate(http: OsintHttp, domain: str, report: Report, resolver: str = "google",
                      progress=None) -> list[dict]:
    candidates = permutations(domain)
    try:
        own_ns = set((await dns.query(http, resolver, domain, "NS")).records)
    except SourceError:
        own_ns = set()

    async def check(item: dict) -> dict | None:
        try:
            ns = await dns.query(http, resolver, item["domain"], "NS")
            soa = ns if ns.records or ns.nxdomain else await dns.query(http, resolver, item["domain"], "SOA")
        except SourceError:
            return None
        if ns.nxdomain or (not ns.records and not soa.records):
            return {**item, "registered": False}
        a, mx = await asyncio.gather(dns.query(http, resolver, item["domain"], "A"),
                                     dns.query(http, resolver, item["domain"], "MX"), return_exceptions=True)
        a_records = a.records if not isinstance(a, Exception) else []
        mx_records = [r for r in (mx.records if not isinstance(mx, Exception) else []) if not r.endswith(" .")
                      and r.strip() != "0 ."]
        same_ns = bool(own_ns) and bool(set(ns.records) & own_ns)
        risk = "info" if same_ns else "hoch" if mx_records else "mittel" if a_records else "niedrig"
        return {**item, "registered": True, "a": a_records[:3], "mx": bool(mx_records), "ns": ns.records[:2],
                "same_ns": same_ns, "risk": risk, "url": ns.url}

    results = await asyncio.gather(*(check(c) for c in candidates))
    if progress:
        progress("lookalikes")
    checked = [r for r in results if r is not None]
    registered = [r for r in checked if r["registered"]]
    rank = {"hoch": 0, "mittel": 1, "niedrig": 2, "info": 3}
    registered.sort(key=lambda r: (rank[r["risk"]], r["domain"]))
    rows = [{"domain": r["domain"], "display": display(r["domain"]), "type": TYPE_LABELS[r["type"]],
             "a": r["a"], "mx": r["mx"], "same_ns": r["same_ns"], "risk": r["risk"]} for r in registered]
    report.sections["lookalikes"] = {"checked": len(checked), "generated": len(candidates), "registered": rows}
    if len(checked) < len(candidates):
        report.error("dns", f"{len(candidates) - len(checked)} von {len(candidates)} Varianten ließen sich nicht "
                            "abfragen.")
    root = f"domain:{domain}"
    report.node(root, domain, "domain", "Untersuchte Domain")
    for row, raw in zip(rows[:8], registered[:8]):
        if row["risk"] in ("hoch", "mittel"):
            report.edge(report.node(f"domain:{row['domain']}", row["display"], "lookalike", row["type"]), root,
                        "ähnelt")
    groups = {"hoch": [r for r in registered if r["risk"] == "hoch"],
              "mittel": [r for r in registered if r["risk"] == "mittel"],
              "niedrig": [r for r in registered if r["risk"] == "niedrig"]}
    if groups["hoch"]:
        report.add("hoch", "Phishing-Domains",
                   f"{len(groups['hoch'])} verwechselbare Domains können E-Mails empfangen",
                   "Mit MX-Eintrag: " + ", ".join(display(r["domain"]) for r in groups["hoch"][:6]) + ". Solche "
                   "Domains werden für gefälschte Rechnungen und CEO-Betrug genutzt.",
                   "Mitarbeitende warnen, die Domains im E-Mail-Filter sperren und beim Registrar bzw. über die "
                   "UDRP-Schlichtung gegen Markenverletzungen vorgehen.",
                   [report.cite("dns", f"DNS-Abfrage {r['domain']}", r["url"]) for r in groups["hoch"][:3]])
    if groups["mittel"]:
        report.add("mittel", "Phishing-Domains", f"{len(groups['mittel'])} verwechselbare Domains mit Website",
                   ", ".join(display(r["domain"]) for r in groups["mittel"][:6]),
                   "Inhalt der Seiten manuell prüfen (Fake-Shop, Login-Imitat?).",
                   [report.cite("dns", f"DNS-Abfrage {r['domain']}", r["url"]) for r in groups["mittel"][:3]])
    if groups["niedrig"]:
        report.add("niedrig", "Phishing-Domains", f"{len(groups['niedrig'])} verwechselbare Domains registriert, "
                   "aber ohne Website und E-Mail", ", ".join(display(r["domain"]) for r in groups["niedrig"][:8]),
                   "Beobachten – geparkte Domains werden oft erst später aktiviert.")
    own = [r for r in registered if r["risk"] == "info"]
    if own:
        report.add("info", "Phishing-Domains", f"{len(own)} Varianten nutzen dieselben Nameserver",
                   "Vermutlich eigene Schutzregistrierungen: " + ", ".join(display(r["domain"]) for r in own[:6]))
    if not registered and checked:
        report.add("ok", "Phishing-Domains", "Keine verwechselbare Domain registriert",
                   f"{len(checked)} Schreibvarianten geprüft.")
    return rows
