"""KI-Team: Mitarbeiter, Aufträge, Beobachtungen und Akten – und der Takt, der sie abarbeitet.

Ein KI-Mitarbeiter ist ein eigener Agent mit Name, Avatar, Persönlichkeit, Werkzeugen und eigener Wissensdatenbank
(AES-256 wie jede Datenbank in Ægis). Er rechnet lokal (Ollama auf Mac/PC) oder über die API des Standard-Anbieters.

Aufträge laufen im Hintergrund: Ein lokaler Mitarbeiter fängt erst an, wenn ein Rechner mit dem lokalen Modell an ist
(„sobald der Rechner an ist“). Rechercheaufträge (Person, Firma, Domain, IP) gehen durch ``mission``: Standardprüfung,
Tiefenrecherche im Zeitbudget, Akte als PDF, Bericht per Telegram, Frage „Im Blick behalten?“. Beobachtungen starten
in wachsenden Abständen neue Runden mit neuen Suchansätzen und melden nur Neues.

Wie die geplanten Aufträge läuft der Takt nur auf dem Ægis-Server (Pi) – ein gekoppelter Mac rechnet über das Relay
mit, startet aber nichts doppelt.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import secrets
import time
from typing import TYPE_CHECKING, Any

from ..db import now
from .. import servertext
from . import avatars, case_text
from .presets import KAI, OLD_VERA_AVATAR, OLD_VERA_INSTRUCTIONS, ROLES, VERA

if TYPE_CHECKING:
    from ..core import Core

log = logging.getLogger("aegis.team")

RUNTIMES = {"lokal": "Lokal (eigener Rechner)", "api": "API (Cloud-Anbieter)", "auto": "Automatisch"}
RHYTHMS = {"aus": "Aus", "taeglich": "Täglich", "werktags": "Werktags", "woechentlich": "Wöchentlich (montags)"}
CADENCES = {"gestaffelt": "Gestaffelt (1, 3, 7, 14 Tage, dann monatlich)", "taeglich": "Täglich",
            "woechentlich": "Wöchentlich", "monatlich": "Monatlich"}
KINDS = {"person": "Person", "firma": "Firma", "domain": "Domain", "ip": "IP-Adresse", "frei": "Auftrag",
         "code": "Programmierauftrag", "routine": "Tagesroutine"}
OSINT_KIND = {"person": "personcheck", "firma": "company", "domain": "domain", "ip": "ip"}
STATUS = {"wartet": "wartet", "laeuft": "läuft", "fertig": "fertig", "fehler": "Fehler", "abgebrochen": "abgebrochen"}
PHASES = {"rechner": "wartet auf den Rechner", "standard": "Standardprüfung", "tief": "Tiefenrecherche",
          "akte": "schreibt die Akte", "arbeit": "arbeitet", "uebergabe": "wartet auf einen Kollegen"}
STAGGER_DAYS = (1, 3, 7, 14, 30)
ROUTINE_FROM_HOUR = 6
MAX_AGENTS = 40
VERA_ID = "vera"  # feste Kennung der vorkonfigurierten Rechercheagentin (eine Vera auf allen Geräten)
KAI_ID = "kai"    # ebenso der Coding-Agent
UPGRADE_LEVEL = 3  # team_upgrade: 2 = Notizbuch, Zusammenarbeit, Coding-Agent, neue Avatare
NOTE_KINDS = {"wissen": "Wissen", "gedanke": "Gedanken", "mitschrift": "Mitschriften"}
HINT_KEYS = ("ort", "firma", "websites", "geburtsjahr", "weitere", "location")
MAX_WATCHES_PER_USER = 30
PENDING_SECONDS = 48 * 3600
COMPUTE_TTL = 20.0
MAX_PARALLEL = 3
SETTINGS_KEYS = {"missions": bool, "telegram_reports": bool, "default_hours": float, "watch_minutes": int,
                 "purposes": dict, "quiet_rounds": bool, "handoff_html": bool, "local_model": str,
                 "connectors": list}
MAX_AGENT_CONNECTORS = 20


def _model_label(core, name: str) -> str:
    from ..localai import models as registry

    return registry.display(core, name)


class TeamError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def team(core: "Core") -> "TeamService":
    service = core.__dict__.get("_team")
    if service is None or service.core is not core:
        service = TeamService(core)
        core.__dict__["_team"] = service
    return service


def _json(text: str | None, fallback: Any) -> Any:
    try:
        value = json.loads(text or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def clean_hints_of(hints: dict | None) -> dict:
    """Anhaltspunkte vom Auftraggeber (Dialog „Auftrag geben“, Telegram-Rückfrage, Chat): Ort, Firma, Websites,
    Geburtsjahr, Weiteres und ein Standort aus der Kartensuche – geprüft und gekürzt."""
    if not isinstance(hints, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("ort", "firma", "geburtsjahr", "weitere"):
        value = " ".join(str(hints.get(key) or "").split())[:300 if key == "weitere" else 120]
        if value:
            out[key] = value
    sites = hints.get("websites") or []
    if isinstance(sites, str):
        sites = re.split(r"[\s,;]+", sites)
    clean_sites = []
    for site in sites[:8]:
        site = str(site).strip().strip("<>\"' ")
        if not site or len(site) > 300 or " " in site:
            continue
        if not re.match(r"^https?://", site, re.IGNORECASE):
            site = "https://" + site
        if re.match(r"^https?://[\w.-]+\.[a-z]{2,}(?:[/?#].*)?$", site, re.IGNORECASE):
            clean_sites.append(site)
    if clean_sites:
        out["websites"] = list(dict.fromkeys(clean_sites))
    location = hints.get("location")
    if isinstance(location, dict):
        try:
            lat, lon = float(location.get("lat")), float(location.get("lon"))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                out["location"] = {"lat": lat, "lon": lon, **{k: str(location.get(k))[:120] for k in
                                                              ("label", "name", "county", "state") if location.get(k)}}
                if location.get("radius_km") is not None:
                    out["location"]["radius_km"] = max(1, min(500, float(location.get("radius_km") or 25)))
        except (TypeError, ValueError):
            pass
    return out


# Felder, die über das Ende eines Auftrags entscheiden – nach einem Abbruch schreibt sie kein Ablauf mehr
_FINAL_FIELDS = {"status", "phase", "akte_id", "finished_at", "error", "started_at"}


def can_manage(user: dict) -> bool:
    return user.get("role") in ("admin", "manager")


def is_coder(agent: dict) -> bool:
    """Programmiert der Mitarbeiter (Code-Werkzeuge)? Dann gibt es kein Zeitbudget – er arbeitet, bis er fertig ist."""
    return any(str(t).startswith("code_") for t in agent.get("tools") or [])


class TeamService:
    def __init__(self, core: "Core"):
        self.core = core
        self.wake = asyncio.Event()
        self._jobs: set[asyncio.Task] = set()
        self._active: set[str] = set()      # Aufträge, an denen gerade ein Ablauf arbeitet
        self._task_jobs: dict[str, asyncio.Task] = {}  # Auftrag → sein Ablauf (zum sofortigen Abbrechen)
        self._cancelled: set[str] = set()   # abgebrochene Aufträge, deren Ablauf noch ausläuft
        self._loop: asyncio.AbstractEventLoop | None = None
        self._compute: tuple[float, dict] | None = None

    # --- Mitarbeiter -------------------------------------------------------------------------------------------
    def seed(self) -> None:
        """Vera (Recherche) und Kai (Coding) einmal anlegen. Wer sie löscht, bekommt sie nicht ungefragt zurück."""
        if self.core.get("team_seeded") == "1" and self.core.get("team_seeded_kai") == "1" \
                and self.core.get_int("team_upgrade", 0) >= UPGRADE_LEVEL:
            return
        if self.core.sync is not None and self.core.sync.is_client():
            return  # gekoppelte Geräte bekommen Vera vom Pi – sonst gäbe es sie auf jedem Gerät einmal
        admin = self.core.db.one("SELECT * FROM users WHERE role = 'admin' AND active = 1 ORDER BY id LIMIT 1")
        if not admin:
            return
        if self.core.get("team_seeded") != "1":
            if not self.core.db.one("SELECT id FROM team_agents WHERE preset = 'recherche'"):
                self.create_agent(admin, dict(VERA), seed=True)
            self.core.set("team_seeded", "1")
        if self.core.get("team_seeded_kai") != "1":
            if not self.core.db.one("SELECT id FROM team_agents WHERE preset = 'coding'"):
                try:
                    self.create_agent(admin, dict(KAI), seed=True)
                except TeamError as exc:  # z. B. es gibt schon jemanden namens Kai
                    log.info("Coding-Agent nicht angelegt: %s", exc)
            self.core.set("team_seeded_kai", "1")
        self.upgrade()

    def upgrade(self) -> None:
        """Bestehende Mitarbeiter auf den neuen Stand bringen (einmal je Stufe, nur auf dem Pi bzw. ohne Kopplung):
        Notizbuch- und Teamwerkzeuge dazu, eigene Datenbank sicherstellen; Vera bekommt neuen Avatar und neue
        Anweisungen nur, wenn sie noch die alten hat."""
        if self.core.get_int("team_upgrade", 0) >= UPGRADE_LEVEL:
            return
        from .presets import CODE_TOOLS, COMMON_TOOLS, NOTEBOOK_TOOLS

        for row in self.core.db.q("SELECT * FROM team_agents"):
            tools = _json(row["tools"], [])
            extra = NOTEBOOK_TOOLS + (["team_kollege"] if row["preset"] == "recherche" else COMMON_TOOLS)
            if "code_datei_schreiben" in tools:  # Coding-Agent: Projekte, Tests, Fragen per Telegram (Stufe 3)
                extra = extra + [t for t in CODE_TOOLS if t not in tools]
            tools = list(dict.fromkeys(tools + extra))
            fields: dict[str, Any] = {"tools": json.dumps(tools)}
            if row["preset"] == "recherche":
                if _json(row["avatar"], {}) == OLD_VERA_AVATAR:
                    fields["avatar"] = json.dumps(VERA["avatar"])
                if (row["instructions"] or "").strip() == OLD_VERA_INSTRUCTIONS.strip():
                    fields["instructions"] = VERA["instructions"]
                settings = _json(row["settings"], {})
                settings.setdefault("handoff_html", True)
                fields["settings"] = json.dumps(settings)
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.core.db.x(f"UPDATE team_agents SET {sets} WHERE id = ?", (*fields.values(), row["id"]))
        self.ensure_all_kbs()
        self.core.set("team_upgrade", str(UPGRADE_LEVEL))

    def ensure_all_kbs(self) -> None:
        """Jeder Mitarbeiter hat seine eigene, automatisch angelegte Datenbank (auch nach Löschen oder Abgleich)."""
        if self.core.kb is None:
            return
        for row in self.core.db.q("SELECT id, kb_id, created_by FROM team_agents"):
            if row["kb_id"] and self.core.kb.get(row["kb_id"]):
                continue
            owner = (self.core.user_by_id(row["created_by"]) if row["created_by"] else None) or self.core.db.one(
                "SELECT * FROM users WHERE role = 'admin' AND active = 1 ORDER BY id LIMIT 1")
            if owner:
                self.ensure_kb(row["id"], owner)

    def dedupe_seeded(self) -> int:
        """Doppelte Vera aufräumen (0.49.0 legte sie auf jedem Gerät an, der Abgleich bringt alle zusammen). Bleibt:
        die mit Arbeit, sonst die mit fester Kennung, sonst die älteste. Weg nur, was nie gearbeitet hat – samt ihrer
        leeren Datenbank. Läuft nur auf dem Pi bzw. dem Gerät ohne Kopplung; Löschungen reisen per Abgleich mit."""
        rows = self.core.db.q("SELECT * FROM team_agents WHERE preset = 'recherche' ORDER BY created_at")
        groups: dict[str, list[dict]] = {}
        for row in rows:
            groups.setdefault(row["name"].strip().lower(), []).append(row)
        removed = 0
        for group in groups.values():
            if len(group) < 2:
                continue
            work = {row["id"]: sum(self.core.db.val(f"SELECT count(*) FROM {table} WHERE agent_id = ?", (row["id"],)) or 0
                                   for table in ("team_tasks", "team_akten", "team_watches", "conversations"))
                    for row in group}
            keep = max(group, key=lambda r: (work[r["id"]] > 0, r["id"] == VERA_ID, -float(r["created_at"] or 0)))
            for row in group:
                if row["id"] == keep["id"] or work[row["id"]]:
                    continue
                self.core.db.x("DELETE FROM team_agents WHERE id = ?", (row["id"],))
                kb = self.core.kb.get(row["kb_id"]) if row["kb_id"] and self.core.kb is not None else None
                if kb and not kb.get("documents") and kb["name"].startswith("Team · ") \
                        and kb["id"] != keep["kb_id"]:
                    try:
                        self.core.kb.delete(kb["id"])
                    except Exception:  # noqa: BLE001 – eine leere Datenbank mehr schadet nicht
                        log.info("Leere Datenbank %s bleibt", kb["name"])
                removed += 1
        if removed:
            log.info("KI-Team: %d doppelte Vorlage(n) entfernt", removed)
        return removed

    def _row(self, agent_id: str) -> dict:
        row = self.core.db.one("SELECT * FROM team_agents WHERE id = ?", (agent_id,))
        if not row:
            raise TeamError("KI-Mitarbeiter nicht gefunden.", 404)
        return row

    def agent(self, agent_id: str) -> dict:
        return self.agent_out(self._row(agent_id))

    def agent_out(self, row: dict, stats: bool = True) -> dict:
        settings = {**VERA["settings"], "missions": False, **_json(row["settings"], {})} if row["preset"] != "recherche" \
            else {**VERA["settings"], **_json(row["settings"], {})}
        out = {"id": row["id"], "name": row["name"], "role": row["role"], "preset": row["preset"],
               "avatar": _json(row["avatar"], {}), "personality": row["personality"],
               "instructions": row["instructions"], "tools": _json(row["tools"], []),
               "keywords": _json(row["keywords"], []), "kb_id": row["kb_id"], "kb_ids": _json(row["kb_ids"], []),
               "runtime": row["runtime"], "runtime_label": RUNTIMES.get(row["runtime"], row["runtime"]),
               "provider": row["provider"], "model": row["model"], "routine": row["routine"],
               "routine_rhythm": row["routine_rhythm"], "routine_last": row["routine_last"],
               "settings": settings, "enabled": bool(row["enabled"]), "created_at": row["created_at"],
               "updated_at": row["updated_at"]}
        out["color"] = avatars.main_color(out["avatar"])
        out["connectors"] = self.connectors_of(out)
        own = self.local_model_of(out)
        out["local_model"] = own
        out["local_model_label"] = _model_label(self.core, own) if own else ""
        if stats:
            kb = self.core.kb.get(row["kb_id"]) if row["kb_id"] and self.core.kb is not None else None
            out["kb"] = {"id": kb["id"], "name": kb["name"], "documents": kb.get("documents", 0)} if kb else None
            out["stats"] = {
                "akten": self.core.db.val("SELECT count(*) FROM team_akten WHERE agent_id = ?", (row["id"],)) or 0,
                "running": self.core.db.val("SELECT count(*) FROM team_tasks WHERE agent_id = ? AND status = 'laeuft'",
                                            (row["id"],)) or 0,
                "waiting": self.core.db.val("SELECT count(*) FROM team_tasks WHERE agent_id = ? AND status = 'wartet'",
                                            (row["id"],)) or 0,
                "watches": self.core.db.val("SELECT count(*) FROM team_watches WHERE agent_id = ? AND enabled = 1",
                                            (row["id"],)) or 0,
                "last_akte": self.core.db.val("SELECT max(created_at) FROM team_akten WHERE agent_id = ?",
                                              (row["id"],)),
            }
            current = self.core.db.one("SELECT * FROM team_tasks WHERE agent_id = ? AND status IN ('laeuft','wartet') "
                                       "ORDER BY status = 'laeuft' DESC, created_at LIMIT 1", (row["id"],))
            out["current"] = self.task_out(current, light=True) if current else None
        return out

    # --- Konnektoren je Mitarbeiter (0.82.0) ---------------------------------------------------------------------
    # Ein Mitarbeiter bekommt verbundene Dienste
    # (Skills → Konnektoren) fest zugeteilt; im Gespräch und in Aufträgen sieht und nutzt er dann nur diese – das
    # Werkzeug „konnektor“ kommt automatisch dazu. Zugangsdaten bleiben im Tresor, das Modell sieht sie nie.
    def _clean_connectors(self, value: Any) -> list[str]:
        wanted = [str(v) for v in (value or []) if isinstance(v, (str, int))]
        if not wanted:
            return []
        known = {r["id"] for r in self.core.db.q("SELECT id FROM connectors")}
        return [c for c in dict.fromkeys(wanted) if c in known][:MAX_AGENT_CONNECTORS]

    def connectors_of(self, agent: dict) -> list[dict]:
        """Die zugeteilten Konnektoren mit Name, Dienst und Symbol (für Karte, Profil und Systemprompt)."""
        ids = (agent.get("settings") or {}).get("connectors") or []
        if not ids:
            return []
        from ..tresor.connectors import CATALOG_BY_TYPE

        rows = {r["id"]: r for r in self.core.db.q(
            "SELECT id, name, type, enabled, status FROM connectors WHERE id IN (%s)" % ",".join("?" * len(ids)),
            tuple(ids))}
        out = []
        for cid in ids:
            row = rows.get(cid)
            if not row:
                continue
            spec = CATALOG_BY_TYPE.get(row["type"], {})
            out.append({"id": row["id"], "name": row["name"], "type": row["type"], "icon": spec.get("icon", "rest"),
                        "service": spec.get("name", row["type"]), "enabled": bool(row["enabled"]),
                        "status": row["status"] or ""})
        return out

    def connector_ids(self, agent: dict) -> list[str] | None:
        """None = nichts festgelegt (wie bisher: alle erlaubten), sonst genau diese Konnektoren."""
        settings = agent.get("settings") or {}
        if "connectors" not in settings or not settings["connectors"]:
            return None
        return [c["id"] for c in self.connectors_of(agent)]

    def roster_light(self) -> list[dict]:
        """Ganz leichte Teamliste für die linke Spalte: wer ist da, wer arbeitet – ohne Akten zu zählen."""
        busy = {r["agent_id"]: r["status"] for r in self.core.db.q(
            "SELECT agent_id, status FROM team_tasks WHERE status IN ('laeuft','wartet') ORDER BY status = 'wartet'")}
        out = []
        for row in self.core.db.q("SELECT id, name, role, avatar, enabled, preset FROM team_agents "
                                  "ORDER BY preset != 'recherche', created_at"):
            status = "pausiert" if not row["enabled"] else {"laeuft": "arbeitet", "wartet": "wartet"}.get(
                busy.get(row["id"], ""), "bereit")
            out.append({"id": row["id"], "name": row["name"], "role": row["role"], "avatar": _json(row["avatar"], {}),
                        "status": status})
        return out

    def list_agents(self, enabled_only: bool = False) -> list[dict]:
        rows = self.core.db.q("SELECT * FROM team_agents" + (" WHERE enabled = 1" if enabled_only else "")
                              + " ORDER BY preset != 'recherche', created_at")
        return [self.agent_out(r) for r in rows]

    def find_agent(self, ref: str) -> dict | None:
        """Per Kennung oder Name (Groß-/Kleinschreibung egal)."""
        ref = (ref or "").strip()
        if not ref:
            return None
        row = self.core.db.one("SELECT * FROM team_agents WHERE id = ?", (ref,)) or self.core.db.one(
            "SELECT * FROM team_agents WHERE lower(name) = ?", (ref.lower(),))
        return self.agent_out(row) if row else None

    def research_agent(self) -> dict | None:
        """Der Mitarbeiter für Rechercheaufträge: zuerst Vera bzw. die Vorlage „Recherche“, sonst jeder mit Aufträgen."""
        for agent in self.list_agents(enabled_only=True):
            if agent["settings"].get("missions"):
                return agent
        return None

    def _clean(self, data: dict, current: dict | None = None) -> dict:
        from ..agent.tools import TOOLS_BY_NAME

        merged = {**(current or {}), **{k: v for k, v in data.items() if v is not None}}
        name = " ".join(str(merged.get("name") or "").split())[:40]
        if len(name) < 2:
            raise TeamError("Bitte einen Namen mit mindestens zwei Zeichen vergeben.")
        if not re.fullmatch(r"[\wÄÖÜäöüß .'-]+", name):
            raise TeamError("Der Name darf nur Buchstaben, Ziffern, Leerzeichen, Punkt, Bindestrich und Apostroph "
                            "enthalten.")
        if name.lower() in ("ægis", "aegis", "alle", "team"):
            raise TeamError("Dieser Name ist vergeben – bitte einen anderen wählen.")
        clash = self.core.db.one("SELECT id FROM team_agents WHERE lower(name) = ? AND id != ?",
                                 (name.lower(), (current or {}).get("id", "")))
        if clash:
            raise TeamError(f"Es gibt schon einen KI-Mitarbeiter namens {name}.", 409)
        runtime = str(merged.get("runtime") or "lokal")
        if runtime not in RUNTIMES:
            raise TeamError("Laufzeit bitte „lokal“, „api“ oder „auto“.")
        rhythm = str(merged.get("routine_rhythm") or "aus")
        if rhythm not in RHYTHMS:
            raise TeamError("Rhythmus der Tagesroutine unbekannt.")
        tools = [t for t in dict.fromkeys(merged.get("tools") or []) if isinstance(t, str) and t in TOOLS_BY_NAME]
        keywords = [str(k).strip().lower()[:30] for k in (merged.get("keywords") or []) if str(k).strip()][:12]
        kb_ids = [str(k) for k in (merged.get("kb_ids") or []) if isinstance(k, str)][:8]
        settings_in = merged.get("settings") or {}
        settings: dict = {}
        for key, kind in SETTINGS_KEYS.items():
            if key in settings_in:
                value = settings_in[key]
                try:
                    if kind is dict:
                        settings[key] = {k: str(v) for k, v in dict(value).items() if k in OSINT_KIND}
                    elif kind is list:
                        settings[key] = self._clean_connectors(value)
                    else:
                        settings[key] = kind(value)
                except (TypeError, ValueError):
                    continue
        if "default_hours" in settings:
            settings["default_hours"] = max(0.1, min(12.0, settings["default_hours"]))
        if "watch_minutes" in settings:
            settings["watch_minutes"] = max(5, min(240, settings["watch_minutes"]))
        if "local_model" in settings:  # eigenes lokales Modell (Ollama-Kennung), leer = das Modell von Ægis
            settings["local_model"] = settings["local_model"].strip()[:120]
            if settings["local_model"] and (any(c.isspace() for c in settings["local_model"])
                                            or ":" not in settings["local_model"]):
                raise TeamError("Das lokale Modell bitte als Ollama-Kennung angeben, z. B. „qwen3:8b“ oder „vera:8b“.")
        try:
            avatar = avatars.clean(merged.get("avatar"), seed=name)
        except avatars.AvatarError as exc:
            raise TeamError(str(exc)) from exc
        out = {"name": name, "role": str(merged.get("role") or "").strip()[:60],
               "personality": str(merged.get("personality") or "").strip()[:2000],
               "instructions": str(merged.get("instructions") or "").strip()[:4000],
               "tools": tools, "keywords": keywords, "kb_ids": kb_ids, "runtime": runtime,
               "provider": str(merged.get("provider") or "").strip()[:40],
               "model": str(merged.get("model") or "").strip()[:120],
               "routine": str(merged.get("routine") or "").strip()[:2000], "routine_rhythm": rhythm,
               "settings": settings, "avatar": avatar, "enabled": bool(merged.get("enabled", True))}
        if out["routine_rhythm"] != "aus" and len(out["routine"]) < 8:
            raise TeamError("Für die Tagesroutine bitte beschreiben, was der Mitarbeiter jeden Tag tun soll.")
        return out

    def create_agent(self, user: dict, data: dict, seed: bool = False) -> dict:
        if not seed and not can_manage(user):
            raise TeamError("KI-Mitarbeiter legen Administratoren und Teamleitungen an.", 403)
        if (self.core.db.val("SELECT count(*) FROM team_agents") or 0) >= MAX_AGENTS:
            raise TeamError(f"Es sind höchstens {MAX_AGENTS} KI-Mitarbeiter möglich.")
        preset = str(data.get("preset") or "eigene")
        template = ROLES.get(preset, ROLES["eigene"])
        data = {"tools": template["tools"], "keywords": template["keywords"], "role": template["role"],
                "routine": template["routine"], **{k: v for k, v in data.items() if v is not None}}
        if preset == "recherche":
            data["settings"] = {**VERA["settings"], **(data.get("settings") or {})}

        clean = self._clean(data)
        # Vera hat überall dieselbe Kennung: legen zwei Geräte sie an, wird sie beim Abgleich eine
        fixed = {"recherche": VERA_ID, "coding": KAI_ID}.get(preset, "")
        agent_id = fixed if seed and fixed and not self.core.db.one("SELECT 1 FROM team_agents WHERE id = ?", (fixed,)) \
            else secrets.token_hex(5)
        stamp = now()
        self.core.db.x(
            "INSERT INTO team_agents(id, name, role, preset, avatar, personality, instructions, tools, keywords, kb_ids, "
            "runtime, provider, model, routine, routine_rhythm, settings, enabled, created_by, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (agent_id, clean["name"], clean["role"], preset if preset in ROLES else "eigene",
             json.dumps(clean["avatar"]), clean["personality"], clean["instructions"], json.dumps(clean["tools"]),
             json.dumps(clean["keywords"], ensure_ascii=False), json.dumps(clean["kb_ids"]), clean["runtime"],
             clean["provider"], clean["model"], clean["routine"], clean["routine_rhythm"],
             json.dumps(clean["settings"]), int(clean["enabled"]), user.get("id"), stamp, stamp))
        self.ensure_kb(agent_id, user)
        self.core.audit("team_agent_created", clean["name"], None if seed else user)
        return self.agent(agent_id)

    def update_agent(self, user: dict, agent_id: str, data: dict) -> dict:
        if not can_manage(user):
            raise TeamError("KI-Mitarbeiter bearbeiten Administratoren und Teamleitungen.", 403)
        current = self.agent(agent_id)
        clean = self._clean(data, current)
        self.core.db.x(
            "UPDATE team_agents SET name = ?, role = ?, avatar = ?, personality = ?, instructions = ?, tools = ?, "
            "keywords = ?, kb_ids = ?, runtime = ?, provider = ?, model = ?, routine = ?, routine_rhythm = ?, "
            "settings = ?, enabled = ?, updated_at = ? WHERE id = ?",
            (clean["name"], clean["role"], json.dumps(clean["avatar"]), clean["personality"], clean["instructions"],
             json.dumps(clean["tools"]), json.dumps(clean["keywords"], ensure_ascii=False), json.dumps(clean["kb_ids"]),
             clean["runtime"], clean["provider"], clean["model"], clean["routine"], clean["routine_rhythm"],
             json.dumps({**current["settings"], **clean["settings"]}), int(clean["enabled"]), now(), agent_id))
        if clean["name"] != current["name"] and current.get("kb_id"):
            try:
                self.core.kb.update(current["kb_id"], name=f"Team · {clean['name']}", keywords=[clean["name"].lower()])
            except Exception:  # noqa: BLE001 – der Name der Datenbank ist Nebensache
                log.info("Datenbank von %s nicht umbenannt", clean["name"])
        self.core.audit("team_agent_updated", clean["name"], user)
        return self.agent(agent_id)

    def delete_agent(self, user: dict, agent_id: str, drop_kb: bool = False) -> None:
        if not can_manage(user):
            raise TeamError("KI-Mitarbeiter entfernen Administratoren und Teamleitungen.", 403)
        agent = self.agent(agent_id)
        for task in self.core.db.q("SELECT * FROM team_tasks WHERE agent_id = ? AND status IN ('wartet','laeuft')",
                                   (agent_id,)):
            self.apply_stop(task["id"], "abbrechen")
        # Akten bleiben (ohne Mitarbeiter), Aufträge und Beobachtungen gehen mit
        self.core.db.x("DELETE FROM team_agents WHERE id = ?", (agent_id,))
        if drop_kb and agent.get("kb_id"):
            try:
                self.core.kb.delete(agent["kb_id"])
            except Exception:  # noqa: BLE001
                log.exception("Datenbank von %s", agent["name"])
        self.core.audit("team_agent_deleted", agent["name"], user)

    def ensure_kb(self, agent_id: str, user: dict) -> str:
        """Eigene Wissensdatenbank des Mitarbeiters (verschlüsselt). Ægis zieht sie im Chat nur heran, wenn es um
        diesen Mitarbeiter geht (Stichwort = sein Name)."""
        row = self._row(agent_id)
        if row["kb_id"] and self.core.kb is not None and self.core.kb.get(row["kb_id"]):
            return row["kb_id"]
        if self.core.kb is None:
            return ""
        roles = list(dict.fromkeys(["admin", user.get("role") or "admin"]))
        try:
            kb = self.core.kb.create(f"Team · {row['name']}", f"Arbeitsgedächtnis von {row['name']}"
                                     + (f" ({row['role']})" if row["role"] else "") + ": Akten, Funde, Notizen.",
                                     roles, user.get("id"), icon="users")
            self.core.kb.update(kb["id"], scope="passend", keywords=[row["name"].lower()], auto_file=False)
        except Exception:  # noqa: BLE001 – ohne Datenbank arbeitet der Mitarbeiter trotzdem
            log.exception("Datenbank für %s", row["name"])
            return ""
        self.core.db.x("UPDATE team_agents SET kb_id = ? WHERE id = ?", (kb["id"], agent_id))
        return kb["id"]

    # --- Persönlichkeit im Chat (aegis/agent/runner.py) -----------------------------------------------------------
    def persona_for_conversation(self, conversation_id: str) -> dict | None:
        agent_id = self.core.db.val("SELECT agent_id FROM conversations WHERE id = ?", (conversation_id,))
        if not agent_id:
            return None
        row = self.core.db.one("SELECT * FROM team_agents WHERE id = ?", (agent_id,))
        return self.agent_out(row, stats=False) if row else None

    def persona_prompt(self, agent: dict, channel: str = "") -> str:
        lines = [f"Du bist {agent['name']}" + (f", {agent['role']}" if agent["role"] else "")
                 + f" im KI-Team von {self.core.get('company_name')}. Du arbeitest innerhalb von Ægis und nutzt "
                 "dieselben Regeln und Werkzeuge, aber mit eigener Persönlichkeit. Du sprichst von dir in der "
                 "ersten Person und mit deinem Namen."]
        if agent["personality"]:
            lines += ["", "## Deine Persönlichkeit", agent["personality"]]
        if agent["instructions"]:
            lines += ["", "## Dein Aufgabenbereich", agent["instructions"]]
        tools = set(agent.get("tools") or [])
        rules = []
        if "team_notiz" in tools:
            rules.append("- Dein Notizbuch ist deine eigene Datenbank „Team · " + agent["name"] + "“. Dauerhaftes legst "
                         "du mit team_notiz als „wissen“ ab, Überlegungen und Hypothesen als „gedanke“, Arbeits- und "
                         "Gesprächsprotokolle als „mitschrift“ – mit klarem Titel und sauber gegliedert. Bevor du neu "
                         "anfängst, schaust du mit team_notizen nach, was du schon weißt.")
        if "team_kollege" in tools:
            rules.append("- Du arbeitest im Team: Was ein Kollege besser kann (siehe unten), gibst du mit team_kollege "
                         "ab, wartest auf sein Ergebnis und baust es in deine Arbeit ein. Nenne dabei, wer was "
                         "beigetragen hat.")
        if rules:
            lines += ["", "## Notizbuch und Zusammenarbeit", *rules]
        conns = [c for c in (agent.get("connectors") if "connectors" in agent else self.connectors_of(agent))
                 if c.get("enabled")]
        if conns:
            lines += ["", "## Deine Konnektoren",
                      "Diese verbundenen Dienste gehören zu deiner Arbeit. Du nutzt sie mit dem Werkzeug „konnektor“ "
                      "(erst aktion=liste für Befehle und Werte, dann aktion=ausfuehren). Zugangsdaten setzt Ægis ein.",
                      *[f"- {c['name']} ({c['service']})" for c in conns]]
        if channel == "telegram":
            lines += ["", "## Telegram", f"- Du schreibst in einem Chat, in dem auch Ægis und Kollegen schreiben. "
                      f"Beginne deshalb jede Antwort mit „{agent['name']}:“, damit klar ist, wer spricht.",
                      "- Kaum Emojis: höchstens eines, und nur, wenn es wirklich etwas sagt. Keine Tabellen."]
        others = [a for a in self.list_agents(enabled_only=True) if a["id"] != agent["id"]][:10]
        if others:
            lines += ["", "## Deine Kolleginnen und Kollegen im KI-Team"]
            lines += [f"- {a['name']}" + (f" ({a['role']})" if a["role"] else "") + ": " + self.skills_of(a)
                      for a in others]
        return "\n".join(lines)

    @staticmethod
    def skills_of(agent: dict) -> str:
        """Was der Mitarbeiter kann – aus der Vorlage seiner Rolle, sonst aus dem Anfang seiner Anweisungen."""
        role = ROLES.get(agent.get("preset") or "", {})
        if agent.get("preset") not in ("", "eigene") and role.get("description"):
            return role["description"]
        text = " ".join((agent.get("instructions") or agent.get("personality") or "").split())
        return (text[:180] + "…") if len(text) > 180 else (text or "eigene Aufgaben")

    # --- Wer kann das übernehmen? (Ægis gibt Aufträge ab) ----------------------------------------------------------
    def match_agent(self, text: str) -> dict | None:
        """Passt die Nachricht zu einem KI-Mitarbeiter? Rechercheaufträge (Person, Firma, Domain, IP) gehen an den
        Recherche-Mitarbeiter, sonst zählen Name, Stichwörter des Mitarbeiters und seiner Rolle. Nur eindeutige
        Treffer – bei Gleichstand bleibt es bei Ægis."""
        from . import intent

        low = " ".join((text or "").lower().split())
        if len(low) < 6:
            return None
        agents = self.list_agents(enabled_only=True)
        if not agents:
            return None
        named = intent.addressed(text, [a["name"] for a in agents])
        if named:
            agent = next(a for a in agents if a["name"].lower() == named[0].lower())
            return {"agent": agent, "score": 10, "reason": f"{agent['name']} wurde direkt angesprochen"}
        mission = intent.parse_mission(text)
        if mission:
            worker = self.research_agent()
            if worker:
                return {"agent": worker, "score": 9, "reason": f"Recherche zu {KINDS.get(mission.kind)} "
                                                               f"{mission.target}", "mission": mission}
        scored = []
        for agent in agents:
            words = list(dict.fromkeys((agent.get("keywords") or [])
                                       + ROLES.get(agent.get("preset") or "", {}).get("keywords", [])))
            hits = [w for w in words if w and re.search(rf"(?<![\wäöüß]){re.escape(w)}", low)]
            if hits:
                scored.append((len(hits), agent, hits))
        if not scored:
            return None
        scored.sort(key=lambda x: -x[0])
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            return None
        count, agent, hits = scored[0]
        return {"agent": agent, "score": min(8, 3 + count), "reason": "passt zu " + ", ".join(f"„{h}“" for h in hits[:3])}

    def roster_prompt(self) -> str:
        """Abschnitt für Ægis' Systemprompt: wer im Team ist und wann Ægis abgibt."""
        agents = self.list_agents(enabled_only=True)
        if not agents:
            return ""
        from ..agent.bausteine import block

        lines = [block(self.core, "team_abgabe"), "", "Im Team:"]
        for agent in agents:
            lines.append(f"- {agent['name']}" + (f" ({agent['role']})" if agent["role"] else "") + ": "
                         + self.skills_of(agent) + (" [Recherchen]" if agent["settings"].get("missions") else ""))
        return "\n".join(lines)

    # --- Notizbuch: eigene Datenbank mit Wissen, Gedanken, Mitschriften --------------------------------------------
    def add_note(self, agent: dict, kind: str, title: str, text: str, user: dict | None = None,
                 source: dict | None = None) -> dict:
        from ..rag.store import KnowledgeError

        if kind not in NOTE_KINDS:
            raise TeamError("Art bitte „wissen“, „gedanke“ oder „mitschrift“.")
        title = " ".join((title or "").split())[:90]
        text = (text or "").strip()
        if len(title) < 2 or len(text) < 3:
            raise TeamError("Eine Notiz braucht einen Titel und Inhalt.")
        owner = user or self.core.db.one("SELECT * FROM users WHERE role = 'admin' AND active = 1 ORDER BY id LIMIT 1")
        kb_id = self.ensure_kb(agent["id"], owner or {"id": None, "role": "admin"})
        if not kb_id:
            raise TeamError("Die Datenbank des Mitarbeiters ist nicht erreichbar.")
        stamp = dt.datetime.now()
        safe = re.sub(r"[^\w äöüÄÖÜß.,()-]+", "", title).strip()[:80] or "Notiz"
        name = f"{NOTE_KINDS[kind]}/{stamp.strftime('%Y-%m-%d %H%M')} {safe}.md" if kind != "wissen" \
            else f"{NOTE_KINDS[kind]}/{safe}.md"
        body = (f"# {title}\n\n*{agent['name']} · {NOTE_KINDS[kind]} · {stamp.strftime('%d.%m.%Y %H:%M')}*\n\n"
                f"{text}\n").encode()
        db = self.core.kb.database(kb_id)
        if kind == "wissen":  # Wissen unter gleichem Titel wird aktualisiert statt verdoppelt
            old = db.one("SELECT id FROM documents WHERE filename = ?", (name,))
            if old:
                self.core.kb.delete_document(kb_id, old["id"])
        try:
            doc_id = self.core.kb.add_document(kb_id, name, "text/markdown", body, (owner or {}).get("id"),
                                               "team", {"team_note": kind, "agent": agent["id"], **(source or {})})
        except KnowledgeError as exc:
            raise TeamError(str(exc)) from exc
        try:
            self.core.kb.schedule(kb_id, doc_id)
        except RuntimeError:
            pass
        return {"id": doc_id, "kind": kind, "title": title, "filename": name, "kb_id": kb_id}

    def notes(self, agent: dict, kind: str = "", query: str = "", limit: int = 60) -> list[dict]:
        kb_id = agent.get("kb_id") or ""
        if not kb_id or self.core.kb is None or not self.core.kb.get(kb_id):
            return []
        out = []
        words = (query or "").lower().split()[:6]
        for doc in self.core.kb.documents(kb_id):
            folder = doc["filename"].split("/", 1)[0] if "/" in doc["filename"] else ""
            note_kind = next((k for k, v in NOTE_KINDS.items() if v == folder), "")
            if not note_kind and doc["filename"].startswith("Von Ægis/Akte "):
                note_kind = "akte"
            if kind and note_kind != kind:
                continue
            if not note_kind:
                note_kind = "dokument"
            text = ""
            if words or len(out) < 12:
                found = self.core.kb.file(kb_id, doc["id"])
                text = found[1].decode("utf-8", errors="replace") if found and doc["mime"].startswith("text") else ""
            if words and not all(w in (doc["filename"] + " " + text).lower() for w in words):
                continue
            title = doc["filename"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
            title = re.sub(r"^\d{4}-\d{2}-\d{2} \d{4} ", "", title)
            out.append({"id": doc["id"], "kind": note_kind, "title": title, "filename": doc["filename"],
                        "created_at": doc["created_at"], "size": doc["size"],
                        "text": re.sub(r"^# .*\n+(\*[^\n]*\*\n+)?", "", text)[:1200] if text else ""})
            if len(out) >= limit:
                break
        return out

    def local_model_of(self, agent: dict) -> str:
        """Das eigene lokale Modell eines Mitarbeiters (leer = er nimmt das Modell des Lokal-Modus von Ægis)."""
        own = str((agent.get("settings") or {}).get("local_model") or "").strip()
        if own:
            return own
        model = agent.get("model") or ""  # ältere Einträge: Ollama-Kennung im Modellfeld
        return model if model and ":" in model and agent.get("provider") in ("", "ollama") else ""

    def model_for(self, agent: dict) -> tuple[str, str]:
        """(Anbieter, Modell) für Chat und Routinen. Lokal rechnet der Mitarbeiter mit seinem eigenen lokalen Modell
        (2026-11-27), sonst mit dem
        des Lokal-Modus. Im Lokal-Modus rechnet jeder lokal – auch wer sonst die API nutzt."""
        from ..agent.runner import resolve_model
        from ..llm import local_mode

        own = self.local_model_of(agent)
        if agent["runtime"] == "lokal" or (agent["runtime"] == "auto" and self._compute_ok_cached(own)) \
                or local_mode(self.core):
            return "ollama", own or self.core.get("local_model")
        if agent["provider"] and agent["model"] and agent["provider"] != "ollama":
            return resolve_model(self.core, agent["provider"], agent["model"])
        return resolve_model(self.core, None, None)

    async def local_models(self) -> list[dict]:
        """Die lokalen Modelle zur Auswahl je Mitarbeiter (mit Anzeigenamen und wo sie liegen)."""
        from ..localai import models as registry
        from ..localai.catalog import is_helper
        from ..localai.service import local_ai

        try:
            nodes = await local_ai(self.core).nodes(stale_ok=True)  # nie auf einen ausgeschalteten PC warten
        except Exception as exc:  # noqa: BLE001 – Auswahl auch ohne Rechner
            log.info("Lokale Modelle fürs KI-Team: %s", exc)
            nodes = []
        found: dict[str, dict] = {}
        for node in nodes:
            for name in node.get("model_names", []):
                if is_helper(name):
                    continue
                item = found.setdefault(name, {"name": name, "label": registry.display(self.core, name), "nodes": [],
                                               "online": False})
                item["nodes"].append(node.get("name", ""))
                item["online"] = item["online"] or bool(node.get("online"))
        for agent in self.core.db.q("SELECT settings FROM team_agents"):  # gewählt, aber gerade auf keinem Rechner
            own = str(_json(agent["settings"], {}).get("local_model") or "")
            if own and own not in found:
                found[own] = {"name": own, "label": registry.display(self.core, own), "nodes": [], "online": False}
        return sorted(found.values(), key=lambda m: m["label"].lower())

    def agent_label_for_default(self) -> str:
        model = self.core.get("local_model")
        return _model_label(self.core, model) if model else ""

    def forget_local_model(self, name: str) -> list[str]:
        """Ein gelöschtes lokales Modell: Mitarbeiter, die es nutzten, nehmen wieder das Modell von Ægis."""
        freed = []
        for row in self.core.db.q("SELECT id, name, settings FROM team_agents"):
            settings = _json(row["settings"], {})
            if settings.get("local_model") == name:
                settings["local_model"] = ""
                self.core.db.x("UPDATE team_agents SET settings = ?, updated_at = ? WHERE id = ?",
                               (json.dumps(settings, ensure_ascii=False), now(), row["id"]))
                freed.append(row["name"])
        return freed

    def research_model(self, agent: dict) -> str:
        """Modell für die Tiefenrecherche: lokal das gewählte lokale Modell, sonst „api:anbieter:modell“."""
        provider, model = self.model_for(agent)
        if provider == "ollama":
            return model or self.core.get("local_model")
        return f"api:{provider}:{model}"

    def conversation(self, user: dict, agent: dict, channel: str = "web") -> str:
        """Das Gespräch mit einem Mitarbeiter (je Kanal eines), wird bei Bedarf angelegt."""
        from ..agent.runner import create_conversation

        row = self.core.db.one("SELECT id FROM conversations WHERE user_id = ? AND agent_id = ? AND channel = ? "
                               "ORDER BY updated_at DESC LIMIT 1", (user["id"], agent["id"], channel))
        if row:
            return row["id"]
        conv = create_conversation(self.core, user["id"], channel, f"{agent['name']}"
                                   + (f" · {agent['role']}" if agent["role"] else ""))
        self.core.db.x("UPDATE conversations SET agent_id = ? WHERE id = ?", (agent["id"], conv["id"]))
        return conv["id"]

    # --- Rechner an? -------------------------------------------------------------------------------------------
    def _compute_ok_cached(self, own: str = "") -> bool:
        if not self._compute:
            return False
        status = self._compute[1]
        return own in status.get("available", []) if own else bool(status.get("lokal"))

    async def compute(self, fresh: bool = False) -> dict:
        """Ist ein Rechner mit dem lokalen Modell erreichbar? Kurz zwischengespeichert. ``available``: alle Modelle auf
        eingeschalteten Rechnern (für Mitarbeiter mit eigenem Modell)."""
        if self._compute and not fresh and time.monotonic() - self._compute[0] < COMPUTE_TTL:
            return self._compute[1]
        from ..localai.service import local_ai

        model = self.core.get("local_model")
        status = {"lokal": False, "model": model, "model_label": _model_label(self.core, model) if model else "",
                  "reason": "", "nodes": [], "available": []}
        try:
            # Oberfläche und Auftragsplanung nehmen den letzten Blick, frisch abgefragt wird nebenher; nur „fresh“
            # (Labor → Rechner prüfen) wartet auf die Antwort der Rechner
            nodes = await local_ai(self.core).nodes(fresh=fresh, stale_ok=not fresh)
        except Exception as exc:  # noqa: BLE001
            nodes = []
            log.info("Rechnerstatus: %s", exc)
        online = [n for n in nodes if n.get("online")]
        status["nodes"] = [{"name": n.get("name", ""), "online": bool(n.get("online"))} for n in nodes][:8]
        status["available"] = sorted({name for n in online for name in n.get("model_names", [])})
        if not model:
            status["reason"] = "Es ist noch kein lokales Modell ausgewählt (Labor → Lokale KI)."
        else:
            status["lokal"] = bool(online)
            if not online:
                status["reason"] = "Der lokale Rechner ist gerade aus – lokale Mitarbeiter legen los, sobald er an ist."
        self._compute = (time.monotonic(), status)
        return status

    async def ready(self, agent: dict) -> tuple[bool, str]:
        status = await self.compute()
        own = self.local_model_of(agent)
        if own:  # eigenes lokales Modell: es muss auf einem eingeschalteten Rechner liegen
            local_ok = own in status.get("available", [])
            reason = "" if local_ok else (
                f"Das Modell „{_model_label(self.core, own)}“ liegt auf keinem eingeschalteten Rechner – "
                f"{agent.get('name') or 'der Mitarbeiter'} legt los, sobald es da ist." if any(
                    n["online"] for n in status["nodes"]) else
                "Der lokale Rechner ist gerade aus – lokale Mitarbeiter legen los, sobald er an ist.")
        else:
            local_ok, reason = status["lokal"], status["reason"]
        if agent["runtime"] == "lokal":
            return local_ok, reason
        if agent["runtime"] == "auto" and local_ok:
            return True, ""
        from ..llm import local_mode

        if local_mode(self.core):
            return local_ok, reason
        return True, ""

    # --- Aufträge ----------------------------------------------------------------------------------------------
    def create_task(self, user: dict, agent_id: str, kind: str, target: str = "", minutes: int | None = None,
                    note: str = "", instruction: str = "", channel: str = "web", purpose: str = "",
                    watch_id: str = "", round_no: int = 1, hints: dict | None = None, quick: bool = False,
                    parent_id: str = "", project_id: str = "", auto: bool = False) -> dict:
        from ..osint import service as osint

        agent = self.agent(agent_id)
        if not agent["enabled"]:
            raise TeamError(f"{agent['name']} ist gerade pausiert.")
        if kind not in KINDS:
            raise TeamError("Unbekannte Auftragsart.")
        note = " ".join((note or "").split())[:500]
        # Übergaben unter Kollegen tragen die Daten mit (Funde als JSON) – die dürfen länger sein
        instruction = (instruction or "").strip()[:40000 if parent_id or project_id else 4000]
        if kind not in OSINT_KIND and is_coder(agent):
            minutes = 0  # Programmieren ohne Zeitbudget: Kai arbeitet, bis die Aufgabe erledigt ist (2026-11-23)
        else:
            if minutes is None:
                minutes = round(float(agent["settings"].get("default_hours") or 1) * 60)
            minutes = int(max(5, min(720, int(minutes))))
        if kind in OSINT_KIND:
            if not osint.allowed(self.core, user):
                raise TeamError("Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.", 403)
            purpose = purpose or (agent["settings"].get("purposes") or {}).get(kind) or \
                VERA["settings"]["purposes"][kind]
            if kind == "person" and len(note) < 10:
                raise TeamError("Für eine Personenprüfung braucht es einen geschäftlichen Anlass (mindestens zehn "
                                "Zeichen) – er wird protokolliert.")
            if purpose == "sonstiges" and len(note) < 10:
                note = f"Auftrag an {agent['name']}: {KINDS[kind]} {target} recherchieren"[:500]
            try:
                target = osint.validate(OSINT_KIND[kind], target, purpose, note)
            except osint.OsintError as exc:
                raise TeamError(str(exc)) from exc
        else:
            if len(instruction) < 4:
                raise TeamError("Bitte beschreiben, was erledigt werden soll.")
            if not target:  # Titel aus dem ersten Satz, an einer Wortgrenze gekürzt
                from .projects import short_title

                target = short_title(instruction, 80)
            target = target.strip()
        state: dict[str, Any] = {}
        clean_hints = clean_hints_of(hints)
        if clean_hints:
            state["hints"] = clean_hints
        if quick and kind in OSINT_KIND:
            state["quick"] = True
        if parent_id:
            state["parent"] = parent_id
        if project_id:
            state["project_id"] = project_id
            if auto:
                state["auto"] = True
        task_id = secrets.token_hex(6)
        self.core.db.x(
            "INSERT INTO team_tasks(id, agent_id, user_id, kind, target, instruction, purpose, note, budget_minutes, "
            "status, phase, state, watch_id, round, channel, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, agent_id, user["id"], kind, target, instruction, purpose, note, minutes, "wartet", "",
             json.dumps(state, ensure_ascii=False), watch_id, round_no, channel, now()))
        self.core.audit("team_task", f"{agent['name']}: {KINDS[kind]} {target[:80]}"
                        + (f" ({minutes} min)" if minutes else ""), user)
        self.wake.set()
        return self.task(task_id)

    def task_row(self, task_id: str) -> dict:
        row = self.core.db.one("SELECT * FROM team_tasks WHERE id = ?", (task_id,))
        if not row:
            raise TeamError("Auftrag nicht gefunden.", 404)
        return row

    def task(self, task_id: str, user: dict | None = None) -> dict:
        row = self.task_row(task_id)
        if user is not None and user.get("role") != "admin" and row["user_id"] != user["id"]:
            raise TeamError("Auftrag nicht gefunden.", 404)
        return self.task_out(row)

    def task_out(self, row: dict, light: bool = False) -> dict:
        state = _json(row["state"], {})
        stop_row = self.core.db.one("SELECT mode, at FROM team_stops WHERE task_id = ?", (row["id"],)) \
            if row["status"] in ("wartet", "laeuft") else None
        started = row["started_at"]
        end = row["finished_at"] or now()
        used = (end - started) / 60 if started else 0
        budget = row["budget_minutes"] or 0
        if budget:
            progress = 100 if row["status"] == "fertig" else min(99, round(100 * used / budget)) if started else 0
        else:  # ohne Zeitbudget (Programmieren): Fortschritt aus den Runden
            progress = 100 if row["status"] == "fertig" else int(state.get("progress") or (5 if started else 0))
        out = {"id": row["id"], "agent_id": row["agent_id"], "kind": row["kind"], "kind_label": KINDS.get(row["kind"]),
               "target": row["target"], "instruction": row["instruction"], "purpose": row["purpose"],
               "note": row["note"], "budget_minutes": budget, "used_minutes": round(used, 1),
               "status": row["status"], "status_label": servertext.translate(STATUS.get(row["status"], row["status"])),
               "phase": row["phase"],
               "phase_label": servertext.translate(PHASES.get(row["phase"], row["phase"])),
               "round": row["round"], "watch_id": row["watch_id"], "akte_id": row["akte_id"],
               "channel": row["channel"], "error": row["error"], "created_at": row["created_at"],
               "started_at": started, "finished_at": row["finished_at"],
               "deadline": (started + budget * 60) if started and budget else None, "progress": progress,
               "stopping": bool(state.get("stop")) or bool(stop_row and row["status"] in ("wartet", "laeuft")),
               "stop_mode": (stop_row or {}).get("mode") or ("abschliessen" if state.get("stop") else ""),
               "case_ids": state.get("case_ids", []), "research_id": state.get("research_id", ""),
               "steps": [{**s, "text": case_text.step_text(s["text"])} for s in state.get("steps", [])[-12:]], "approach": state.get("approach", ""),
               "hints": state.get("hints", {}), "quick": bool(state.get("quick")), "parent_id": state.get("parent", ""),
               "project_id": state.get("project_id", ""), "auto": bool(state.get("auto")),
               "handoffs": state.get("handoffs", []), "workspace": state.get("workspace", "")}
        if not light and out["research_id"] and row["status"] == "laeuft":
            try:
                from ..localai.research import research

                item = research(self.core).get(out["research_id"], None, full=False)
                out["research"] = {"status": item["status"], "counts": item["counts"], "current": item["current"],
                                   "phase": item["phase"], "progress": item["progress"]}
            except Exception:  # noqa: BLE001 – die Tiefenrecherche kann schon weg sein
                pass
        return out

    def list_tasks(self, user: dict, agent_id: str = "", active: bool = False, limit: int = 50) -> list[dict]:
        where, args = [], []
        if user.get("role") != "admin":
            where.append("user_id = ?")
            args.append(user["id"])
        if agent_id:
            where.append("agent_id = ?")
            args.append(agent_id)
        if active:
            where.append("status IN ('wartet','laeuft')")
        rows = self.core.db.q("SELECT * FROM team_tasks" + (f" WHERE {' AND '.join(where)}" if where else "")
                              + " ORDER BY status = 'laeuft' DESC, status = 'wartet' DESC, created_at DESC LIMIT ?",
                              (*args, limit))
        return [self.task_out(r) for r in rows]

    def _stop_research(self, task: dict, cancel: bool) -> None:
        from ..localai.research import ResearchError, research

        research_id = _json(task.get("state"), {}).get("research_id")
        if not research_id:
            return
        try:
            owner = self.core.user_by_id(task["user_id"]) or {"id": task["user_id"], "role": "admin"}
            research(self.core).stop(research_id, owner, cancel=cancel)
        except ResearchError:
            pass

    def stop_task(self, user: dict, task_id: str, cancel: bool = False) -> dict:
        """Ohne ``cancel``: Suche beenden und mit dem bisherigen Stand die Akte schreiben. Mit: alles abbrechen.

        Seit 0.65.0 hört die Arbeit dabei wirklich auf: Der laufende Ablauf wird abgebrochen (Modellaufruf, Werkzeuge,
        Standardprüfung, Tiefenrecherche, Programme), ebenso Teilaufträge an Kollegen. Die Aufträge laufen auf dem Pi –
        auf Mac und PC geht die Bitte über die Tabelle ``team_stops`` und sofort per Anfrage an den Pi."""
        row = self.task_row(task_id)
        if user.get("role") != "admin" and row["user_id"] != user["id"]:
            raise TeamError("Auftrag nicht gefunden.", 404)
        if row["status"] not in ("wartet", "laeuft"):
            raise TeamError("Dieser Auftrag ist schon beendet.", 409)
        mode = "abbrechen" if cancel or row["status"] == "wartet" else "abschliessen"
        self.request_stop(task_id, mode)
        if self.core.sync.is_client():
            if self._forward_stop(user, task_id, mode) and mode == "abbrechen":
                # Der Pi hat abgebrochen – hier gleich so anzeigen, sein Stand kommt mit dem nächsten Abgleich
                self.core.db.x("UPDATE team_tasks SET status = 'abgebrochen', phase = '', finished_at = ? "
                               "WHERE id = ? AND status IN ('wartet','laeuft')", (now(), task_id))
        else:
            self.apply_stop(task_id, mode)
        self.core.audit("team_task_stop", f"{task_id} {'abgebrochen' if mode == 'abbrechen' else 'beendet'}", user)
        return self.task(task_id)

    def request_stop(self, task_id: str, mode: str) -> None:
        """Die Bitte festhalten (reist zum Pi). „abbrechen“ gewinnt immer gegen „abschliessen“."""
        self.core.db.x("INSERT INTO team_stops(task_id, mode, at, node) VALUES(?,?,?,?) ON CONFLICT(task_id) DO UPDATE "
                       "SET mode = CASE WHEN team_stops.mode = 'abbrechen' THEN 'abbrechen' ELSE excluded.mode END, "
                       "at = excluded.at, node = excluded.node",
                       (task_id, mode, now(), self.node()))

    def _forward_stop(self, user: dict, task_id: str, mode: str) -> bool:
        """Mac/PC: dem Pi sofort Bescheid geben. Klappt das nicht, setzt er die Bitte beim nächsten Abgleich um."""
        try:
            self.core.sync.remote("POST", "/api/sync/team-stop",
                                  {"task_id": task_id, "mode": mode, "email": user.get("email", "")}, timeout=8)
            return True
        except Exception as exc:  # noqa: BLE001 – Pi aus oder alt: der Abgleich bringt die Bitte hin
            log.info("KI-Team: Pi nicht direkt erreicht (%s) – Abbruch geht über den Abgleich", exc)
            return False

    def node(self) -> str:
        try:
            return self.core.sync.node()
        except Exception:  # noqa: BLE001 – ohne Abgleich gibt es nur dieses eine Gerät
            return ""

    def _in_loop(self, fn) -> None:
        """Etwas am Ablauf ändern (Task abbrechen, Takt wecken) – auch aus einem Thread der API heraus sicher."""
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is None or running is loop or loop.is_closed():
            fn()
        else:
            loop.call_soon_threadsafe(fn)

    def children(self, task_id: str) -> list[dict]:
        """Teilaufträge, die aus diesem Auftrag heraus an Kollegen gingen und noch laufen oder warten."""
        return [r for r in self.core.db.q("SELECT * FROM team_tasks WHERE status IN ('wartet','laeuft') AND state LIKE ?",
                                          (f'%"parent": "{task_id}"%',))
                if _json(r["state"], {}).get("parent") == task_id]

    def apply_stop(self, task_id: str, mode: str, _depth: int = 0) -> None:
        """Abbrechen bzw. Abschließen dort umsetzen, wo der Auftrag läuft (Pi). Wiederholt aufrufbar."""
        row = self.core.db.one("SELECT * FROM team_tasks WHERE id = ?", (task_id,))
        if not row or row["status"] not in ("wartet", "laeuft") or _depth > 4:
            return
        state = _json(row["state"], {})
        if mode == "abbrechen" or row["status"] == "wartet":
            self._cancelled.add(task_id)
            self._stop_research(row, cancel=True)
            self.core.db.x("UPDATE team_tasks SET status = 'abgebrochen', phase = '', finished_at = ? WHERE id = ?",
                           (now(), task_id))
            self.step(task_id, "Abgebrochen – Ægis hat alle Arbeiten an diesem Auftrag beendet.")
            self._pause_auto(row)
            for child in self.children(task_id):
                self.apply_stop(child["id"], "abbrechen", _depth + 1)
            job = self._task_jobs.get(task_id)
            if job is not None and not job.done():
                self._in_loop(job.cancel)
        else:
            if state.get("stop"):
                return  # schon dabei
            state["stop"] = True
            state["stop_at"] = now()
            self.core.db.x("UPDATE team_tasks SET state = ? WHERE id = ?", (json.dumps(state, ensure_ascii=False,
                                                                                      default=str), task_id))
            self.step(task_id, "Jetzt abschließen – Ægis hört auf zu suchen und schreibt mit dem bisherigen Stand.")
            self._stop_research(row, cancel=False)
            for child in self.children(task_id):
                self.apply_stop(child["id"], "abschliessen", _depth + 1)
        # Laufender Modellaufruf: sofort beenden statt die Runde zu Ende rechnen zu lassen
        turn = self.__dict__.get("_turns", {}).get(task_id)
        if turn is not None and not turn.done():
            self._in_loop(turn.cancel)
        self._in_loop(self.wake.set)

    def _pause_auto(self, row: dict) -> None:
        """Wer eine Runde im Auto-Modus abbricht, will nicht, dass gleich die nächste startet."""
        project_id = _json(row["state"], {}).get("project_id")
        if not project_id or not _json(row["state"], {}).get("auto"):
            return
        try:
            from . import projects

            projects.save_state(self.core, project_id, paused="Auto-Modus angehalten, weil die laufende Runde "
                                                              "abgebrochen wurde.")
        except Exception:  # noqa: BLE001 – das Projekt kann schon weg sein
            log.info("Auto-Modus von Projekt %s nicht angehalten", project_id)

    def apply_pending_stops(self) -> int:
        """Pi: Abbruch-Bitten von Mac/PC (über den Abgleich) umsetzen; alte Zeilen aufräumen."""
        done = 0
        for stop in self.core.db.q("SELECT s.task_id, s.mode, t.state FROM team_stops s JOIN team_tasks t ON "
                                   "t.id = s.task_id WHERE t.status IN ('wartet','laeuft')"):
            if stop["mode"] == "abbrechen" or not _json(stop["state"], {}).get("stop"):
                self.apply_stop(stop["task_id"], stop["mode"])
                done += 1
        self.core.db.x("DELETE FROM team_stops WHERE at < ?", (now() - 7 * 86400,))
        return done

    def stopped(self, task_id: str) -> bool:
        """Ist der Auftrag nicht mehr „läuft“ (abgebrochen, fertig …)? Abläufe fragen das zwischen ihren Schritten."""
        return self.core.db.val("SELECT status FROM team_tasks WHERE id = ?", (task_id,)) != "laeuft"

    def save_state(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        if _FINAL_FIELDS & fields.keys() and (task_id in self._cancelled or self.core.db.val(
                "SELECT status FROM team_tasks WHERE id = ?", (task_id,)) == "abgebrochen"):
            # Abgebrochen bleibt abgebrochen – ein auslaufender Ablauf darf nicht „fertig“ oder „Fehler“ draufschreiben
            fields = {k: v for k, v in fields.items() if k not in _FINAL_FIELDS}
            if not fields:
                return
        if "state" in fields and not isinstance(fields["state"], str):
            fields["state"] = json.dumps(fields["state"], ensure_ascii=False, default=str)
        sets = ", ".join(f"{key} = ?" for key in fields)
        self.core.db.x(f"UPDATE team_tasks SET {sets} WHERE id = ?", (*fields.values(), task_id))

    def update_state(self, task_id: str, **values: Any) -> None:
        """Einzelne Werte im Zustand des Auftrags setzen, ohne den Rest (Anhaltspunkte, Schritte …) zu verlieren."""
        state = _json(self.task_row(task_id)["state"], {})
        state.update(values)
        self.save_state(task_id, state=state)

    def step(self, task_id: str, text: str) -> None:
        """Ein Schritt im Arbeitsprotokoll des Auftrags (Oberfläche, Akte)."""
        row = self.task_row(task_id)
        state = _json(row["state"], {})
        state.setdefault("steps", []).append({"ts": now(), "text": text[:300]})
        state["steps"] = state["steps"][-60:]
        self.save_state(task_id, state=state)

    # --- Beobachtungen („im Blick behalten“) -------------------------------------------------------------------
    @staticmethod
    def interval_days(cadence: str, rounds: int) -> float:
        if cadence == "taeglich":
            return 1
        if cadence == "woechentlich":
            return 7
        if cadence == "monatlich":
            return 30
        return STAGGER_DAYS[min(max(rounds - 1, 0), len(STAGGER_DAYS) - 1)]

    def create_watch(self, user: dict, task_id: str = "", agent_id: str = "", kind: str = "", target: str = "",
                     note: str = "", purpose: str = "", cadence: str = "gestaffelt", minutes: int | None = None,
                     channel: str = "web") -> dict:
        known: list[str] = []
        if task_id:
            task = self.task(task_id, user)
            agent_id, kind, target = task["agent_id"], task["kind"], task["target"]
            note, purpose, channel = task["note"], task["purpose"], task["channel"]
            if task["akte_id"]:
                akte = self.core.db.one("SELECT data FROM team_akten WHERE id = ?", (task["akte_id"],))
                known = _json((akte or {}).get("data"), {}).get("keys", [])
        if kind not in OSINT_KIND:
            raise TeamError("Im Blick behalten lassen sich Personen, Firmen, Domains und IP-Adressen.")
        if cadence not in CADENCES:
            raise TeamError("Rhythmus unbekannt.")
        agent = self.agent(agent_id)
        existing = self.core.db.one("SELECT id FROM team_watches WHERE user_id = ? AND kind = ? AND lower(target) = ? "
                                    "AND enabled = 1", (user["id"], kind, target.lower()))
        if existing:
            return self.watch(existing["id"], user)
        if (self.core.db.val("SELECT count(*) FROM team_watches WHERE user_id = ? AND enabled = 1", (user["id"],))
                or 0) >= MAX_WATCHES_PER_USER:
            raise TeamError(f"Es lassen sich höchstens {MAX_WATCHES_PER_USER} Gegenstände gleichzeitig beobachten.")
        if kind == "person" and len(note) < 10:
            raise TeamError("Für eine Personenbeobachtung braucht es einen geschäftlichen Anlass.")
        minutes = int(max(5, min(240, minutes or agent["settings"].get("watch_minutes") or 30)))
        watch_id = secrets.token_hex(6)
        rounds = 1 if task_id else 0
        self.core.db.x(
            "INSERT INTO team_watches(id, agent_id, user_id, kind, target, purpose, note, cadence, minutes, rounds, "
            "next_run, last_run, enabled, known, approaches, channel, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)",
            (watch_id, agent_id, user["id"], kind, target, purpose, note, cadence, minutes, rounds,
             now() + self.interval_days(cadence, rounds) * 86400 if task_id else now(), now() if task_id else None,
             json.dumps(known), "[]", channel, now()))
        if task_id:
            self.core.db.x("UPDATE team_tasks SET watch_id = ? WHERE id = ?", (watch_id, task_id))
            self.core.db.x("UPDATE team_akten SET watch_id = ? WHERE task_id = ?", (watch_id, task_id))
        self.core.audit("team_watch", f"{agent['name']}: {KINDS[kind]} {target}", user)
        self.wake.set()
        return self.watch(watch_id, user)

    def watch(self, watch_id: str, user: dict | None = None) -> dict:
        row = self.core.db.one("SELECT * FROM team_watches WHERE id = ?", (watch_id,))
        if not row or (user is not None and user.get("role") != "admin" and row["user_id"] != user["id"]):
            raise TeamError("Beobachtung nicht gefunden.", 404)
        return self.watch_out(row)

    def watch_out(self, row: dict) -> dict:
        agent = self.core.db.one("SELECT name, avatar FROM team_agents WHERE id = ?", (row["agent_id"],)) or {}
        return {"id": row["id"], "agent_id": row["agent_id"], "agent_name": agent.get("name", ""),
                "agent_avatar": _json(agent.get("avatar"), {}), "kind": row["kind"],
                "kind_label": KINDS.get(row["kind"]), "target": row["target"], "note": row["note"],
                "cadence": row["cadence"], "cadence_label": CADENCES.get(row["cadence"]), "minutes": row["minutes"],
                "rounds": row["rounds"], "next_run": row["next_run"], "last_run": row["last_run"],
                "enabled": bool(row["enabled"]), "known": len(_json(row["known"], [])),
                "approaches": _json(row["approaches"], [])[-6:], "created_at": row["created_at"],
                "akten": self.core.db.val("SELECT count(*) FROM team_akten WHERE watch_id = ?", (row["id"],)) or 0,
                "running": bool(self.core.db.val("SELECT 1 FROM team_tasks WHERE watch_id = ? AND status IN "
                                                 "('wartet','laeuft')", (row["id"],)))}

    def list_watches(self, user: dict, agent_id: str = "") -> list[dict]:
        where, args = ["1 = 1"], []
        if user.get("role") != "admin":
            where.append("user_id = ?")
            args.append(user["id"])
        if agent_id:
            where.append("agent_id = ?")
            args.append(agent_id)
        rows = self.core.db.q(f"SELECT * FROM team_watches WHERE {' AND '.join(where)} "
                              "ORDER BY enabled DESC, next_run", args)
        return [self.watch_out(r) for r in rows]

    def update_watch(self, user: dict, watch_id: str, enabled: bool | None = None, cadence: str | None = None,
                     minutes: int | None = None, run_now: bool = False) -> dict:
        row = self.watch(watch_id, user)
        fields: dict[str, Any] = {}
        if cadence is not None:
            if cadence not in CADENCES:
                raise TeamError("Rhythmus unbekannt.")
            fields["cadence"] = cadence
            fields["next_run"] = (row["last_run"] or now()) + self.interval_days(cadence, row["rounds"]) * 86400
        if minutes is not None:
            fields["minutes"] = int(max(5, min(240, minutes)))
        if enabled is not None:
            fields["enabled"] = int(enabled)
            if enabled and not row["enabled"]:
                fields["next_run"] = now()
        if run_now:
            fields["next_run"] = now()
            fields["enabled"] = 1
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.core.db.x(f"UPDATE team_watches SET {sets} WHERE id = ?", (*fields.values(), watch_id))
        self.wake.set()
        return self.watch(watch_id, user)

    def delete_watch(self, user: dict, watch_id: str) -> None:
        row = self.watch(watch_id, user)
        self.core.db.x("DELETE FROM team_watches WHERE id = ?", (watch_id,))
        self.core.audit("team_watch_deleted", f"{row['kind_label']} {row['target']}", user)

    # --- Akten -------------------------------------------------------------------------------------------------
    def _code_preview(self, info: dict) -> str:
        """Vorschau-Adresse des gebauten HTML: im Projekt über Localhost (damit die App ihre eigene API erreicht),
        sonst die signierte Vorschau des Code-Arbeitsplatzes."""
        from . import code

        if not info.get("preview") or not info.get("workspace"):
            return ""
        if info["workspace"].startswith("p-"):
            from urllib.parse import quote

            from . import live

            return live.url(self.core, info["workspace"][2:]) + quote(info["preview"])
        return code.preview_url(self.core, info["workspace"], info["preview"])

    def akte_out(self, row: dict, full: bool = False) -> dict:
        data = _json(row.get("data"), {})
        agent = self.core.db.one("SELECT id, name, role, avatar FROM team_agents WHERE id = ?",
                                 (row["agent_id"],)) if row.get("agent_id") else None
        out = {"id": row["id"], "agent_id": row["agent_id"], "kind": row["kind"], "kind_label": KINDS.get(row["kind"]),
               "subject": row["subject"], "title": row["title"], "summary": row["summary"], "round": row["round"],
               "new_count": row["new_count"], "risk": row["risk"], "pinned": bool(row["pinned"]),
               "read": bool(row["read_at"]), "created_at": row["created_at"], "task_id": row["task_id"],
               "watch_id": row["watch_id"], "has_pdf": bool(row.get("has_pdf", row.get("pdf"))),
               "agent": {"id": agent["id"], "name": agent["name"], "role": agent["role"],
                         "avatar": _json(agent["avatar"], {})} if agent else None,
               "stats": data.get("stats", {}), "highlights": data.get("highlights", [])[:4]}
        if (data.get("code") or {}).get("preview"):  # gebautes HTML: Vorschau auch in der Übersicht
            out["preview_url"] = self._code_preview(data["code"])
        if full:
            work = data.get("work") or {}
            out.update(markdown=row["markdown"], body=case_text.body(row["markdown"], bool(work.get("steps"))),
                       data={**{k: v for k, v in data.items() if k != "keys"}, "work": case_text.work(work)})
            info = data.get("code") or {}
            if info.get("workspace"):
                from . import code

                out["code"] = {**info, "files": code.listing(self.core, info["workspace"]),
                               "preview_url": self._code_preview(info)}
            if row["watch_id"]:
                watch = self.core.db.one("SELECT * FROM team_watches WHERE id = ?", (row["watch_id"],))
                out["watch"] = self.watch_out(watch) if watch else None
            out["timeline"] = [self.akte_out(r) for r in self.core.db.q(
                "SELECT id, agent_id, kind, subject, title, summary, round, new_count, risk, pinned, read_at, created_at, "
                "task_id, watch_id, data, pdf IS NOT NULL AS has_pdf FROM team_akten WHERE user_id = ? AND "
                "((watch_id != '' AND watch_id = ?) OR (kind = ? AND lower(subject) = ?)) ORDER BY created_at DESC "
                "LIMIT 30", (row["user_id"], row["watch_id"], row["kind"], row["subject"].lower()))]
        return out

    def list_akten(self, user: dict, agent_id: str = "", kind: str = "", query: str = "", watch_id: str = "",
                   unread: bool = False, limit: int = 120) -> list[dict]:
        where, args = ["1 = 1"], []
        if user.get("role") != "admin":
            where.append("user_id = ?")
            args.append(user["id"])
        if agent_id:
            where.append("agent_id = ?")
            args.append(agent_id)
        if kind:
            where.append("kind = ?")
            args.append(kind)
        if watch_id:
            where.append("watch_id = ?")
            args.append(watch_id)
        if unread:
            where.append("read_at IS NULL")
        for word in (query or "").lower().split()[:6]:
            where.append("(lower(subject) LIKE ? OR lower(title) LIKE ? OR lower(markdown) LIKE ?)")
            args += [f"%{word}%"] * 3
        rows = self.core.db.q(
            "SELECT id, agent_id, kind, subject, title, summary, round, new_count, risk, pinned, read_at, created_at, "
            f"task_id, watch_id, data, pdf IS NOT NULL AS has_pdf FROM team_akten WHERE {' AND '.join(where)} "
            "ORDER BY pinned DESC, created_at DESC LIMIT ?", (*args, limit))
        return [self.akte_out(r) for r in rows]

    def akte_row(self, akte_id: str, user: dict) -> dict:
        row = self.core.db.one("SELECT * FROM team_akten WHERE id = ?", (akte_id,))
        if not row or (user.get("role") != "admin" and row["user_id"] != user["id"]):
            raise TeamError("Akte nicht gefunden.", 404)
        return row

    def akte(self, akte_id: str, user: dict, mark_read: bool = True) -> dict:
        row = self.akte_row(akte_id, user)
        if mark_read and not row["read_at"] and row["user_id"] == user["id"]:
            self.core.db.x("UPDATE team_akten SET read_at = ? WHERE id = ?", (now(), akte_id))
            row["read_at"] = now()
        return self.akte_out(row, full=True)

    def update_akte(self, user: dict, akte_id: str, pinned: bool | None = None, read: bool | None = None) -> dict:
        self.akte_row(akte_id, user)
        if pinned is not None:
            self.core.db.x("UPDATE team_akten SET pinned = ? WHERE id = ?", (int(pinned), akte_id))
        if read is not None:
            self.core.db.x("UPDATE team_akten SET read_at = ? WHERE id = ?", (now() if read else None, akte_id))
        return self.akte(akte_id, user, mark_read=False)

    def delete_akte(self, user: dict, akte_id: str) -> None:
        row = self.akte_row(akte_id, user)
        self.core.db.x("DELETE FROM team_akten WHERE id = ?", (akte_id,))
        self.core.audit("team_akte_deleted", row["title"], user)

    def akte_pdf(self, user: dict, akte_id: str) -> tuple[str, bytes]:
        row = self.akte_row(akte_id, user)
        if not row["pdf"]:
            raise TeamError("Zu dieser Akte gibt es kein PDF.", 404)
        name = re.sub(r"[^\w äöüÄÖÜß.-]+", "", row["title"]).strip()[:90] or "Akte"
        return f"{name}.pdf", bytes(row["pdf"])

    # --- Überblick ---------------------------------------------------------------------------------------------
    async def overview(self, user: dict) -> dict:
        self.seed()  # erste Einrichtung: das Administratorkonto entsteht erst nach dem Start
        compute = await self.compute()
        agents = self.list_agents()
        return {"agents": agents, "tasks": self.list_tasks(user, active=True, limit=20),
                "recent_tasks": [t for t in self.list_tasks(user, limit=12) if t["status"] not in ("wartet", "laeuft")],
                "watches": self.list_watches(user), "akten": self.list_akten(user, limit=6),
                "unread": self.core.db.val("SELECT count(*) FROM team_akten WHERE user_id = ? AND read_at IS NULL",
                                           (user["id"],)) or 0,
                "compute": compute, "can_manage": can_manage(user)}

    def meta(self, user: dict) -> dict:
        from ..agent.tools import TOOLS

        categories: dict[str, list[dict]] = {}
        for tool in TOOLS:
            categories.setdefault(tool.category, []).append({"name": tool.name, "label": tool.label})
        return {"roles": {k: {kk: vv for kk, vv in v.items()} for k, v in ROLES.items()},
                "traits": __import__("aegis.team.presets", fromlist=["TRAITS"]).TRAITS,
                "runtimes": RUNTIMES, "rhythms": RHYTHMS, "cadences": CADENCES, "kinds": KINDS,
                "avatar": avatars.options(), "tools": categories, "connectors": self.connector_choices(user),
                "kbs": [{"id": kb["id"], "name": kb["name"]} for kb in self.core.kb.list_for(user)]}

    def connector_choices(self, user: dict) -> dict:
        """Für den Editor (nur wer Mitarbeiter bearbeiten darf, sieht die verbundenen Konnektoren): verbundene Konnektoren
        und der Katalog (um Empfohlenes gleich verbinden zu können)."""
        from ..tresor.connectors import CATALOG, CATALOG_BY_TYPE

        rows = self.core.db.q("SELECT id, name, type, enabled, status FROM connectors ORDER BY name COLLATE NOCASE") \
            if can_manage(user) else []
        return {"connected": [{"id": r["id"], "name": r["name"], "type": r["type"], "enabled": bool(r["enabled"]),
                               "status": r["status"] or "",
                               "icon": CATALOG_BY_TYPE.get(r["type"], {}).get("icon", "rest"),
                               "service": CATALOG_BY_TYPE.get(r["type"], {}).get("name", r["type"])} for r in rows],
                "catalog": [{"type": c["type"], "name": c["name"], "icon": c.get("icon", "rest"),
                             "category": c.get("category", "")} for c in CATALOG]}

    # --- Rückfragen in Telegram ----------------------------------------------------------------------------------
    def set_pending(self, user_id: int, kind: str, payload: dict) -> None:
        self.core.db.x("INSERT INTO team_pending(user_id, kind, payload, created_at) VALUES(?,?,?,?) "
                       "ON CONFLICT(user_id) DO UPDATE SET kind = excluded.kind, payload = excluded.payload, "
                       "created_at = excluded.created_at",
                       (user_id, kind, json.dumps(payload, ensure_ascii=False), now()))

    def pending(self, user_id: int) -> dict | None:
        row = self.core.db.one("SELECT * FROM team_pending WHERE user_id = ?", (user_id,))
        if not row:
            return None
        if row["created_at"] < now() - PENDING_SECONDS:
            self.clear_pending(user_id)
            return None
        return {"kind": row["kind"], "payload": _json(row["payload"], {}), "created_at": row["created_at"]}

    def clear_pending(self, user_id: int) -> None:
        self.core.db.x("DELETE FROM team_pending WHERE user_id = ?", (user_id,))

    # --- Takt --------------------------------------------------------------------------------------------------
    def _spawn(self, task_id: str, coro) -> None:
        self._active.add(task_id)
        self._loop = asyncio.get_running_loop()

        async def runner() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                if task_id in self._cancelled:
                    log.info("KI-Team: Auftrag %s abgebrochen – Ablauf beendet", task_id)
                    return
                raise
            except Exception as exc:  # noqa: BLE001 – ein kaputter Auftrag darf den Takt nicht anhalten
                log.exception("KI-Team: Auftrag %s", task_id)
                self.save_state(task_id, status="fehler", phase="", error=f"Unerwarteter Fehler: {str(exc)[:200]}",
                                finished_at=now())
            finally:
                self._active.discard(task_id)
                self._cancelled.discard(task_id)
                if self._task_jobs.get(task_id) is job:
                    self._task_jobs.pop(task_id, None)

        job = asyncio.get_running_loop().create_task(runner())
        self._jobs.add(job)
        self._task_jobs[task_id] = job
        job.add_done_callback(self._jobs.discard)

    async def tick(self) -> None:
        """Ein Durchgang: wartende Aufträge starten, laufende weiterschieben, fällige Beobachtungen und Routinen."""
        from . import mission

        if self.core.sync.is_client():
            return
        self._loop = asyncio.get_running_loop()
        self.apply_pending_stops()  # Abbrechen/Abschließen von Mac und PC (über den Abgleich)
        self.seed()  # neue Vorlagen (Kai) und Upgrade bestehender Mitarbeiter – nur einmal, danach sofort zurück
        self.dedupe_seeded()
        from . import live, projects

        try:  # Projekte: nächste Auto-Runde, Testserver ohne Zugriff beenden
            await projects.auto_tick(self)
            await live.reap()
        except Exception:  # noqa: BLE001 – Projekte dürfen den Takt nie anhalten
            log.exception("Projekte im Takt")
        # laufende: Tiefenrecherche fertig? Abgebrochen? Nach einem Neustart fortsetzen
        for row in self.core.db.q("SELECT * FROM team_tasks WHERE status = 'laeuft' ORDER BY started_at"):
            if row["id"] in self._active or self._runs_elsewhere(row):
                continue
            if row["phase"] == "tief":
                if mission.deep_done(self, row):
                    self._spawn(row["id"], mission.finish(self, row["id"]))
            else:  # „standard“, „akte“, „arbeit“ ohne laufenden Ablauf: nach einem Neustart weitermachen
                self._spawn(row["id"], mission.resume(self, row["id"]))
        # wartende starten, sobald der Rechner an ist
        running = len(self._active)
        for row in self.core.db.q("SELECT * FROM team_tasks WHERE status = 'wartet' ORDER BY created_at"):
            if running >= MAX_PARALLEL or row["id"] in self._active:
                break
            try:
                agent = self.agent(row["agent_id"])
            except TeamError:
                continue
            ok, reason = await self.ready(agent)
            if not ok:
                if row["phase"] != "rechner":
                    self.save_state(row["id"], phase="rechner")
                    self.step(row["id"], reason or "Wartet auf den Rechner.")
                continue
            self.save_state(row["id"], status="laeuft", phase="standard" if row["kind"] in OSINT_KIND else "arbeit",
                            started_at=now())
            self.step(row["id"], f"{agent['name']} legt los.")
            self._spawn(row["id"], mission.run(self, row["id"]))
            running += 1
        await self._due_watches()
        await self._due_routines()

    def _runs_elsewhere(self, row: dict) -> bool:
        """Ein Teilauftrag, den Mac oder PC gerade selbst ausführen (Kollege im Chat mit „warten“) – nicht doppelt
        rechnen. Hängt er dort über sein Zeitbudget hinaus, übernimmt der Pi."""
        runner = _json(row["state"], {}).get("runner")
        if not runner or runner == self.node():
            return False
        return now() - (row["started_at"] or now()) < (row["budget_minutes"] or 60) * 60 + 900

    async def _due_watches(self) -> None:
        from . import mission

        for row in self.core.db.q("SELECT * FROM team_watches WHERE enabled = 1 AND next_run IS NOT NULL AND "
                                  "next_run <= ? ORDER BY next_run", (now(),)):
            if self.core.db.val("SELECT 1 FROM team_tasks WHERE watch_id = ? AND status IN ('wartet','laeuft')",
                                (row["id"],)):
                continue
            user = self.core.user_by_id(row["user_id"])
            agent_row = self.core.db.one("SELECT * FROM team_agents WHERE id = ?", (row["agent_id"],))
            if not user or not user["active"] or not agent_row:
                self.core.db.x("UPDATE team_watches SET enabled = 0 WHERE id = ?", (row["id"],))
                continue
            agent = self.agent_out(agent_row, stats=False)
            ok, _ = await self.ready(agent)
            if not ok:
                continue  # Runde startet, sobald der Rechner an ist
            approach = mission.next_approach(row)
            try:
                task = self.create_task(user, row["agent_id"], row["kind"], row["target"], row["minutes"], row["note"],
                                        instruction=approach["question"], channel=row["channel"],
                                        purpose=row["purpose"], watch_id=row["id"], round_no=row["rounds"] + 1)
            except TeamError as exc:
                log.info("Beobachtung %s: %s", row["id"], exc)
                self.core.db.x("UPDATE team_watches SET next_run = ? WHERE id = ?", (now() + 86400, row["id"]))
                continue
            used = _json(row["approaches"], [])
            used.append(approach["key"])
            self.core.db.x("UPDATE team_watches SET rounds = rounds + 1, last_run = ?, next_run = ?, approaches = ? "
                           "WHERE id = ?", (now(), now() + self.interval_days(row["cadence"], row["rounds"] + 1) * 86400,
                                            json.dumps(used[-40:]), row["id"]))
            self.update_state(task["id"], approach=approach["label"])

    async def _due_routines(self) -> None:
        today = dt.date.today()
        if dt.datetime.now().hour < ROUTINE_FROM_HOUR:
            return
        for row in self.core.db.q("SELECT * FROM team_agents WHERE enabled = 1 AND routine_rhythm != 'aus' AND "
                                  "routine != ''"):
            if row["routine_last"] == today.isoformat():
                continue
            rhythm = row["routine_rhythm"]
            if (rhythm == "werktags" and today.weekday() >= 5) or (rhythm == "woechentlich" and today.weekday() != 0):
                continue
            agent = self.agent_out(row, stats=False)
            ok, _ = await self.ready(agent)
            if not ok:
                continue  # „sobald der Rechner an ist“
            owner = self.core.user_by_id(row["created_by"]) if row["created_by"] else None
            owner = owner or self.core.db.one("SELECT * FROM users WHERE role = 'admin' AND active = 1 ORDER BY id")
            self.core.db.x("UPDATE team_agents SET routine_last = ? WHERE id = ?", (today.isoformat(), row["id"]))
            if not owner:
                continue
            try:
                self.create_task(owner, row["id"], "routine", f"Tagesroutine {today.strftime('%d.%m.%Y')}",
                                 instruction=row["routine"], channel="telegram" if owner.get("telegram_chat_id")
                                 else "web")
            except TeamError as exc:
                log.info("Routine von %s: %s", row["name"], exc)

    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("KI-Team-Takt")
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=20)
            except asyncio.TimeoutError:
                pass
