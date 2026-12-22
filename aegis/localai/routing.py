"""Modell-Routing für lokale Modelle (2026-11-27).

„Bau mir auch ein Modell-Routing für solche Aufgaben – falls ich gerade im Code-Modell bin, dass das Routing die
Trainingsdaten abfragt und dann das richtige Modell auswählt.“

Jedes lokale Modell bekommt ein **Profil**: woraus es gelernt hat (Datensätze des Feintunings mit Name, Beschreibung,
Systemanweisung und einer Stichprobe der Trainingsfragen), wie es heißt (Anzeigename, z. B. „Kai-Coder“), wofür der
Katalog es empfiehlt und welche KI-Mitarbeiter damit arbeiten (Rolle, Stichwörter). Kopien und feingetunte Modelle
erben das Profil ihres Basismodells.

Für eine Frage zählt dann zweierlei – ohne Modellaufruf, also ohne Wartezeit und ohne ein zweites Modell zu laden:
- **Bereiche** (Programmieren, Mac & Windows bedienen, OSINT, Texte, Zahlen, Bilder): Woran erkennt man die Frage, und
  wie stark ist das Modell in diesem Bereich trainiert?
- **Wortwahl**: Wie ähnlich ist die Frage den Trainingsfragen (TF-IDF über alle Profile)?

Gewechselt wird nur, wenn ein anderes Modell klar besser passt (``MIN_SCORE``, ``MARGIN``) – sonst bleibt die Wahl im
Chat. Der Wechsel steht sichtbar über der Antwort (Meta ``model_route``). Abschalten: Einstellung ``local_routing``.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import catalog, models

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

MIN_SCORE = 0.35     # so gut muss das beste Modell mindestens passen
MARGIN = 0.15        # … und um so viel besser als das gewählte
EXAMPLES = 400       # Stichprobe der Trainingsfragen je Datensatz
CACHE_SECONDS = 60.0

# Bereiche: Name, Wortstämme (nach ``_norm``), Katalog-Einsatzzwecke
DOMAINS: dict[str, dict[str, Any]] = {
    "code": {"label": "Programmieren", "uses": (), "words": (
        "code", "coder", "coding", "programm", "python", "javascript", "typescript", "java", "html", "css", "sql",
        "funktion", "function", "klasse", "class", "variabl", "bug", "debug", "compil", "skript", "script", "api",
        "json", "git", "commit", "repository", "repo", "entwickl", "develop", "algorithm", "schleif", "array",
        "refactor", "unittest", "pytest", "react", "node", "rust", "golang", "swift", "kotlin", "regex",
        "stacktrac", "exception", "syntax", "framework", "backend", "frontend", "datenbankabfrag")},
    "desktop": {"label": "Mac & Windows bedienen", "uses": (), "words": (
        "mac", "macos", "macbook", "imac", "windows", "win11", "win10", "finder", "explorer", "dateiexplor",
        "taskleist", "startmenu", "startmenue", "dock", "menueleist", "menuleist", "spotlight", "systemeinstell",
        "systemsteuer", "fenster", "klick", "klicken", "rechtsklick", "doppelklick", "maus", "trackpad",
        "tastatur", "tastenkombination", "kurzbefehl", "shortcut", "befehlstast", "strg", "ctrl", "cmd",
        "ordner", "desktop", "schreibtisch", "papierkorb", "installier", "deinstallier", "drucker", "wlan", "bluetooth",
        "bildschirm", "bildschirmfoto", "screenshot", "monitor", "app", "apps",
        "browser", "safari", "edge", "chrome", "outlook", "terminal", "powershell", "taskmanag",
        "aktivitaetsanzeig", "festplatt", "speicherplatz", "usb", "airdrop", "icloud", "onedrive", "benutzerkonto",
        "timemachin", "backup", "verknuepf", "entpack", "oeffn",
        "minimier", "maximier", "button",
        "schaltflaech", "menue", "menu", "symbol", "icon")},
    "osint": {"label": "OSINT & Recherche", "uses": (), "words": (
        "osint", "recherch", "whois", "domain", "dns", "ip", "ipadress", "impressum", "handelsregist", "sanktion",
        "person", "spur", "spuren", "akte", "quell", "fundstell", "rueckwaertssuch", "exif", "metadat", "geolok",
        "standort", "profil", "linkedin", "darknet", "leak", "pruef", "ueberpruef", "hintergrund", "firmenpruef")},
    "texte": {"label": "Texte & E-Mails", "uses": ("Texte", "Lange Texte", "Zusammenfassen", "Firmenalltag"),
              "words": ("brief", "email", "anschreib", "formulier", "umformulier", "text", "texte", "zusammenfass",
                        "uebersetz", "korrigier", "rechtschreib", "stil", "ton", "angebot", "bewerbung", "absag",
                        "einladung", "protokoll", "bericht", "artikel", "beitrag", "post", "kuendig")},
    "zahlen": {"label": "Zahlen & Logik", "uses": ("Rechnen", "Logik", "Analyse"), "words": (
        "rechn", "berechn", "prozent", "summe", "durchschnitt", "tabell", "excel", "formel", "statistik", "kosten",
        "budget", "kalkul", "logik", "raetsel", "beweis", "gleichung", "mathe", "zins", "umsatz")},
    "bilder": {"label": "Bilder", "uses": ("Bilder",), "words": (
        "bild", "bilder", "foto", "fotos", "grafik", "screenshot", "bildschirmfoto", "zeig", "erkenn", "abgebildet")},
}

_UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "æ": "ae"})
_STOP = set("""
aber alle allem allen aller alles als also am an ander andere anderen auch auf aus bei beim bin bis bist bitte da
dabei damit dann das dass dein deine dem den denn der des dich die dies diese diesem diesen dieser dir doch dort du
durch ein eine einem einen einer eines er es etwa euch fuer gib gibt habe haben hast hat hier ich ihr im in ist ja
jetzt kann kannst kein keine man mein meine mich mir mit muss nach nicht noch nun nur ob oder ohne sehr sein sich sie
sind so soll sollte ueber um und uns unter vom von vor war was weil welche wenn wer wie wir wird wo zu zum zur
the and for you your with this that what how are can
""".split())
_SUFFIXES = ("ungen", "ung", "en", "er", "es", "e", "n", "s")


def _norm(word: str) -> str:
    word = word.lower().translate(_UMLAUTE)
    for suffix in _SUFFIXES:
        if len(word) - len(suffix) >= 4 and word.endswith(suffix):
            word = word[: -len(suffix)]
            break
    return word


def tokens(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[A-Za-zÄÖÜäöüß0-9+#]+(?:-[A-Za-zÄÖÜäöüß0-9+#]+)*", text or ""):
        parts = word.split("-")
        if len(parts) == 2 and len(parts[0]) <= 2:  # „E-Mail“ → email
            parts = ["".join(parts)]
        for part in parts:
            low = part.lower()
            if len(part) >= 2 and low not in _STOP and low.translate(_UMLAUTE) not in _STOP:
                out.append(_norm(part))
    return out


_DOMAIN_STEMS = {key: {_norm(w) for w in spec["words"]} for key, spec in DOMAINS.items()}


def _hits(stem: str) -> list[str]:
    """Bereiche, zu denen ein Wortstamm gehört (auch Komposita: „systemeinstellungen“ → desktop)."""
    out = []
    for key, stems in _DOMAIN_STEMS.items():
        if stem in stems or (len(stem) >= 7 and any(len(s) >= 5 and stem.startswith(s) for s in stems)):
            out.append(key)
    return out


def domains_of(words: list[str], weights: list[float] | None = None) -> dict[str, float]:
    counts: Counter = Counter()
    for i, stem in enumerate(words):
        for key in _hits(stem):
            counts[key] += weights[i] if weights else 1.0
    return dict(counts)


@dataclass
class Profile:
    model: str
    label: str
    datasets: list[dict] = field(default_factory=list)  # {name, examples}
    team: list[str] = field(default_factory=list)       # KI-Mitarbeiter, die damit rechnen
    uses: list[str] = field(default_factory=list)       # Einsatzzwecke laut Katalog
    terms: Counter = field(default_factory=Counter)
    domains: dict[str, float] = field(default_factory=dict)  # 0…1 je Bereich

    def public(self) -> dict:
        top = sorted(self.domains.items(), key=lambda kv: -kv[1])
        return {"model": self.model, "label": self.label, "datasets": self.datasets, "team": self.team,
                "uses": self.uses, "domains": [{"key": k, "label": DOMAINS[k]["label"], "strength": round(v, 2)}
                                               for k, v in top if v >= 0.15][:3],
                "keywords": [w for w, _ in self.terms.most_common(40) if len(w) >= 4][:8],
                "trained": bool(self.datasets)}


# --- Profile ---------------------------------------------------------------------------------------------------------
def _chain(core: "Core", name: str) -> list[str]:
    """Das Modell und seine Herkunft (Kopie von …, feingetunt aus …)."""
    out, current = [], name
    while current and current not in out and len(out) < 6:
        out.append(current)
        entry = models.get(core, current) or {}
        current = (entry.get("meta") or {}).get("copy_of") or entry.get("base") or ""
    return out


def _datasets_for(core: "Core", names: list[str]) -> list[dict]:
    found: dict[str, dict] = {}
    for name in names:
        entry = models.get(core, name) or {}
        job_ids = {str((entry.get("meta") or {}).get("job_id") or "")} - {""}
        rows = core.db.q("SELECT id, dataset_id, name FROM ft_jobs WHERE model_name = ? AND status = 'fertig'", (name,))
        for job_id in job_ids - {r["id"] for r in rows}:
            row = core.db.one("SELECT id, dataset_id, name FROM ft_jobs WHERE id = ?", (job_id,))
            if row:
                rows.append(row)
        ids = [link["dataset_id"] for row in rows for link in models.training_chain(core, row["id"])]
        for dataset_id in ids:  # auch die Datensätze der Trainings, auf denen es aufbaut (Weitertrainieren)
            if dataset_id and dataset_id not in found:
                ds = core.db.one("SELECT id, name, description, system_prompt FROM ft_datasets WHERE id = ?",
                                 (dataset_id,))
                if ds:
                    found[ds["id"]] = dict(ds)
    return list(found.values())


def _examples(core: "Core", dataset_id: str) -> tuple[int, list[str]]:
    total = int(core.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND approved = 1",
                            (dataset_id,)) or 0)
    rows = core.db.q("SELECT prompt FROM ft_examples WHERE dataset_id = ? AND approved = 1 "
                     "ORDER BY (id * 2654435761) % 1000003 LIMIT ?", (dataset_id, EXAMPLES))
    return total, [r["prompt"] for r in rows]


def _team_for(core: "Core") -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    try:
        rows = core.db.q("SELECT name, role, instructions, keywords, settings, provider, model FROM team_agents "
                         "WHERE enabled = 1")
    except Exception:  # noqa: BLE001 – ältere Datenbank ohne KI-Team
        return out
    for row in rows:
        try:
            settings = json.loads(row["settings"] or "{}")
        except ValueError:
            settings = {}
        own = str(settings.get("local_model") or "")
        if not own and ":" in (row["model"] or "") and row["provider"] in ("", "ollama"):
            own = row["model"]
        if own:
            out.setdefault(own, []).append(row)
    return out


def build_profile(core: "Core", name: str, team_rows: list[dict] | None = None) -> Profile:
    profile = Profile(model=name, label=models.display(core, name))
    weighted: list[tuple[str, float]] = []

    def add(text: str, weight: float) -> None:
        weighted.extend((t, weight) for t in tokens(text))

    chain = _chain(core, name)
    for link in chain:  # Anzeigename und Kennung sagen oft schon viel („Kai-Coder“, „mac-profi:8b“)
        add(models.display(core, link) + " " + link.split(":")[0].replace("-", " "), 4.0)
    for ds in _datasets_for(core, chain):
        total, prompts = _examples(core, ds["id"])
        profile.datasets.append({"name": ds["name"], "examples": total})
        add(f"{ds['name']} {ds['name']} {ds.get('description') or ''}", 3.0)
        add(ds.get("system_prompt") or "", 1.0)
        share = 6.0 / max(6, len(prompts))  # alle Beispiele zusammen zählen so viel wie sechs Beschreibungen …
        for prompt in prompts:
            add(prompt[:600], share * 4)    # … damit große Datensätze kleine nicht übertönen, aber deutlich zählen
    for row in team_rows or []:
        profile.team.append(row["name"])
        try:
            keywords = " ".join(json.loads(row["keywords"] or "[]"))
        except ValueError:
            keywords = ""
        add(f"{row['role']} {row['role']} {keywords}", 2.5)
        add((row["instructions"] or "")[:1500], 0.5)
    spec = models.spec(core, name)
    if spec:
        profile.uses = list(spec.uses)
        add(" ".join(spec.uses), 1.0)
    for stem, weight in weighted:
        profile.terms[stem] += weight
    counts = domains_of([s for s, _ in weighted], [w for _, w in weighted])
    if spec:  # Katalog: „Bilder“, „Rechnen“ … als leichter Hinweis, Bilder nur bei Modellen, die Bilder sehen
        for key, dom in DOMAINS.items():
            if any(u in dom["uses"] for u in spec.uses):
                counts[key] = counts.get(key, 0) + 2.0
        if not spec.vision:
            counts.pop("bilder", None)
    total = sum(counts.values())
    if total:
        confidence = min(1.0, total / 12.0)  # wenige Treffer: schwaches Profil
        profile.domains = {k: confidence * v / total for k, v in counts.items()}
    return profile


class Router:
    """Profile aller lokalen Modelle (zwischengespeichert, bis sich Datensätze, Modelle oder Team ändern)."""

    def __init__(self, core: "Core"):
        self.core = core
        self._cache: tuple[str, float, dict[str, Profile], dict[str, float]] | None = None

    def _fingerprint(self, names: list[str]) -> str:
        db = self.core.db
        parts = [",".join(sorted(names)),
                 str(db.val("SELECT max(finished_at) FROM ft_jobs") or ""),
                 str(db.val("SELECT max(updated_at) FROM ft_datasets") or ""),
                 str(db.val("SELECT count(*) FROM ft_examples") or ""),
                 str(db.val("SELECT group_concat(name || '=' || label || '=' || meta) FROM local_models") or "")]
        try:
            parts.append(str(db.val("SELECT max(updated_at) FROM team_agents") or ""))
        except Exception:  # noqa: BLE001
            pass
        return hashlib.sha256("|".join(parts).encode()).hexdigest()

    def profiles(self, names: list[str]) -> tuple[dict[str, Profile], dict[str, float]]:
        names = sorted({n for n in names if n and not catalog.is_helper(n)})
        key = self._fingerprint(names)
        if self._cache and self._cache[0] == key and time.monotonic() - self._cache[1] < CACHE_SECONDS * 10:
            return self._cache[2], self._cache[3]
        team_rows = _team_for(self.core)
        profiles = {n: build_profile(self.core, n, team_rows.get(n)) for n in names}
        docs = len(profiles) or 1
        df: Counter = Counter()
        for p in profiles.values():
            df.update(set(p.terms))
        idf = {t: math.log((1 + docs) / (1 + c)) + 0.3 for t, c in df.items()}
        self._cache = (key, time.monotonic(), profiles, idf)
        return profiles, idf

    def score(self, text: str, names: list[str], recent: str = "") -> list[dict]:
        """Wie gut passt jedes Modell zu ``text`` (0…1), mit Begründung – bestes zuerst."""
        profiles, idf = self.profiles(names)
        words = tokens(text) + tokens(recent)
        weights = [1.0] * len(tokens(text)) + [0.4] * (len(words) - len(tokens(text)))
        asked = domains_of(words, weights)
        asked_total = sum(asked.values())
        query = Counter()
        for word, weight in zip(words, weights):
            query[word] += weight
        out = []
        for name, p in profiles.items():
            evidence = min(1.0, asked_total / 2.0)  # ein einzelnes Signalwort zählt halb
            domain = evidence * sum((asked[k] / asked_total) * p.domains.get(k, 0.0) for k in asked) \
                if asked_total else 0.0
            lexical = 0.0
            matched: list[str] = []
            if p.terms and query:
                norm_p = math.sqrt(sum((v * idf.get(t, 1.0)) ** 2 for t, v in p.terms.items())) or 1.0
                norm_q = math.sqrt(sum((v * idf.get(t, 1.0)) ** 2 for t, v in query.items())) or 1.0
                dot = 0.0
                for t, v in query.items():
                    if t in p.terms:
                        dot += v * p.terms[t] * idf.get(t, 1.0) ** 2
                        matched.append(t)
                lexical = min(1.0, 4.0 * dot / (norm_p * norm_q))  # Kosinus wird bei kurzen Fragen klein
                lexical *= min(1.0, len(matched) / 3.0)  # ein einzelnes gemeinsames Wort („schreib“) reicht nicht
            value = round(min(1.0, 0.65 * domain + 0.35 * lexical), 3)
            best_domain = max(asked, key=lambda k: asked[k] * p.domains.get(k, 0.0)) if asked else ""
            out.append({"model": name, "label": p.label, "score": value, "domain": round(domain, 3),
                        "lexical": round(lexical, 3), "area": DOMAINS[best_domain]["label"] if best_domain and
                        p.domains.get(best_domain) else "", "matched": matched[:6], "reason": _reason(p, best_domain),
                        "datasets": p.datasets, "team": p.team})
        return sorted(out, key=lambda r: (-r["score"], r["label"].lower()))

    def asked_areas(self, text: str) -> list[str]:
        found = domains_of(tokens(text))
        return [DOMAINS[k]["label"] for k, _ in sorted(found.items(), key=lambda kv: -kv[1])]


def _reason(p: Profile, domain: str) -> str:
    if p.datasets:
        biggest = max(p.datasets, key=lambda d: d["examples"])
        text = f"trainiert mit „{biggest['name']}“ ({biggest['examples']:,} Beispiele)".replace(",", ".")
        if len(p.datasets) > 1:
            text += f" und {len(p.datasets) - 1} weiteren Datensätzen"
        return text
    if p.team:
        return "Modell von " + ", ".join(p.team)
    if domain and p.domains.get(domain):
        return f"passt laut Name und Katalog zu {DOMAINS[domain]['label']}"
    return ""


def router(core: "Core") -> Router:
    found = getattr(core, "model_router", None)
    if found is None:
        found = core.model_router = Router(core)
    return found


async def candidates(core: "Core") -> list[str]:
    """Lokale Modelle, die gerade antworten können (auf einem erreichbaren Rechner)."""
    from .service import local_ai

    service = local_ai(core)
    try:
        nodes = await service.nodes()
    except Exception:  # noqa: BLE001
        return sorted(service.known_names())
    online = {name for n in nodes if n.get("online") for name in n.get("model_names", [])}
    return sorted(n for n in online if not catalog.is_helper(n))


async def pick(core: "Core", text: str, current: str, recent: str = "") -> dict | None:
    """Das besser passende Modell für ``text`` – oder None (gewählte Modell bleibt)."""
    if not core.get_bool("local_routing") or not (text or "").strip():
        return None
    names = await candidates(core)
    if len(names) < 2:
        return None
    ranked = router(core).score(text, names + ([current] if current not in names else []), recent)
    best = ranked[0]
    mine = next((r for r in ranked if r["model"] == current), {"score": 0.0})
    if best["model"] == current or best["score"] < MIN_SCORE or best["score"] - mine["score"] < MARGIN:
        return None
    return {"model": best["model"], "label": best["label"], "from": current,
            "from_label": models.display(core, current) if current else "", "score": best["score"],
            "from_score": mine["score"], "area": best["area"], "reason": best["reason"],
            "matched": best["matched"]}


async def explain(core: "Core", text: str, current: str = "") -> dict:
    """Für Lokale KI und das Chat-Werkzeug: welches Modell für eine Frage antworten würde und warum."""
    names = await candidates(core)
    current = current or core.get("local_model")
    ranked = router(core).score(text, names + ([current] if current and current not in names else []))
    choice = await pick(core, text, current) if len(names) >= 2 else None
    return {"text": text, "current": current, "current_label": models.display(core, current) if current else "",
            "areas": router(core).asked_areas(text), "choice": choice,
            "answers": (choice or {}).get("model") or current, "ranking": ranked[:6],
            "enabled": core.get_bool("local_routing")}


async def overview(core: "Core") -> list[dict]:
    """Wofür sich jedes lokale Modell eignet (Profile für die Seite Lokale KI)."""
    names = await candidates(core)
    profiles, _ = router(core).profiles(names)
    return sorted((p.public() for p in profiles.values()), key=lambda p: (not p["trained"], p["label"].lower()))
