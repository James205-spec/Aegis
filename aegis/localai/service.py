"""Lokal-Modus: Modus, Rechner, Modelle, Downloads – und welcher Rechner eine Anfrage ausführt.

Rechner („Knoten“)
- ``hier``: der Rechner, auf dem dieses Ægis läuft (Mac-App oder Pi), Ollama unter dem Setting ``ollama_url``.
- ``geraet:<id>``: ein mit dem Pi gekoppeltes Gerät (Mac- oder Windows-App), das Rechenzeit anbietet
  (aegis/localai/relay.py). Auf dem Pi direkt, auf Mac und PC über den Pi (Rechner-Verbund, seit 0.43.0). So nutzt das
  iPhone das Modell des Macs, und der Mac den PC. Ist ein Gerät zugleich als KI-Rechner gekoppelt, führt die Liste
  beide zu einem Eintrag zusammen. Ist ein anderes Gerät fest gewählt, läuft dort der **ganze Chat-Lauf**
  (``agent_target``/``run_agent_on``): Wissenssuche, Werkzeuge und Nachdenken auf dem Gerät, zurück nur die Antwort.
- ``rechner:<id>``: ein weiterer Rechner im eigenen Netz (Tabelle ``local_hosts``), z. B. ein PC mit Grafikkarte –
  entweder ein **Ægis KI-Rechner** (``kind = 'aegis'``, aegis/rechner: gekoppelt per Code, jede Anfrage mit
  Zugangsschlüssel, Hardware meldet er selbst) oder ein offenes Ollama (``kind = 'ollama'``, Hardware über den
  Scanner ``GET /api/lokal/scanner/<code>`` oder von Hand).

Welcher Rechner rechnet (Setting ``local_node``, reist im Abgleich mit):
- ``auto``: der schnellste erreichbare Rechner mit dem Modell (gemessen, sonst geschätzt),
- ``verteilen``: der Rechner, der gerade am wenigsten zu tun hat (bei Gleichstand der schnellste) – so laufen
  Anfragen von Mac, iPhone und Tiefenrecherche gleichzeitig auf verschiedenen Rechnern,
- ein fester Rechner. Gespeichert geräteunabhängig: ``rechner:<id>``, ``geraet:<Mac-Kennung>`` (auf dem Mac selbst =
  „hier“) oder ``server`` (der Pi selbst). Ist er aus, rechnet mit ``local_fallback`` ein anderer eigener Rechner mit
  demselben Modell – nie die Cloud.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import secrets
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from ..db import now
from ..llm.base import ChatResult, LLMError
from . import angleich, catalog, hardware, models
from .ollama import OllamaClient, OllamaError, check_url

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

log = logging.getLogger("aegis.localai")

MODES = ("standard", "lokal")
CHOICES = ("auto", "verteilen")
NODE_TTL = 15.0         # so lange gilt ein Blick auf die Rechner (Ollama-Abfragen kosten Zeit)
SCAN_CODE_HOURS = 24
AGENT_PORT = 11435      # Ægis KI-Rechner (aegis/rechner)
STALE_WAIT = 2.5        # so lange wartet die Oberfläche höchstens auf den allerersten Blick auf die Rechner
SELF_AGENT_TTL = 60.0   # so lange gilt der Blick auf den KI-Rechner desselben PCs
SELF_PAIR_PAUSE = 600.0 # nach einem misslungenen Selbst-Koppeln erst in 10 Minuten wieder
WARM_BONUS = 1.5        # automatisch: ein Rechner, auf dem das Modell schon geladen ist, darf bis 1/3 langsamer sein
PRELOAD_PAUSE = 120.0   # so lange gilt ein Modell nach dem Vorladen oder einer Antwort als geladen


class LocalAIError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def local_ai(core: "Core") -> "LocalAI":
    service = getattr(core, "localai", None)
    if service is None:
        service = core.localai = LocalAI(core)
    return service


# Ein ganzer Chat-Lauf für ein anderes Gerät rechnet immer auf diesem Gerät selbst (nicht weiterreichen)
FORCE_HERE: contextvars.ContextVar[bool] = contextvars.ContextVar("aegis_local_force_here", default=False)
VERBUND_SECONDS = 90.0


def active(core: "Core") -> bool:
    """Lokal-Modus an? (Wird bei jedem Aufruf eines Anbieters gefragt – darum ohne Netz.)"""
    try:
        return core.get("ai_mode") == "lokal"
    except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
        return False


class LocalAI:
    def __init__(self, core: "Core"):
        from .relay import ComputeHub, ComputeWorker

        self.core = core
        self.hub = ComputeHub(self)        # Pi: gekoppelte Macs, die rechnen
        self.worker = ComputeWorker(self)  # Mac: rechnet für den Pi
        self.downloads: dict[tuple[str, str], dict] = {}
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._nodes: tuple[float, list[dict]] | None = None
        # Letzter Blick auf die Rechner, auch abgelaufen oder nach forget_nodes – für die Oberfläche, die nie auf einen
        # ausgeschalteten PC warten soll (2026-11-28). Frisch abgefragt wird nebenher.
        self._stale: list[dict] | None = None
        self._nodes_task: asyncio.Task | None = None
        self._nodes_started = float("-inf")  # Beginn der Runde, deren Ergebnis gerade gilt (ältere überschreiben nie)
        self._known: set[str] | None = None  # Modellnamen aus dem letzten Blick auf die Rechner (bleibt über forget_nodes)
        self._warm: dict[tuple[str, str], float] = {}  # (Rechner, Modell) → wann zuletzt vorgeladen
        self._tokens: dict[str, str] = {}   # Rechner-Kennung → Zugangsschlüssel (nur im Speicher, nie in Antworten)
        self._busy: dict[str, int] = {}     # laufende Anfragen je Rechner (von diesem Ægis)
        self.last_run: dict[str, Any] = {}
        self._self_agent: tuple[float, dict] | None = None
        self._twin = ""                     # KI-Rechner, der auf demselben PC läuft wie dieses Ægis (Windows-App)
        self._self_pair_at = float("-inf")  # monotonic beginnt beim Systemstart – kurz danach sonst gesperrt
        self._pair_task: asyncio.Task | None = None
        self.angleich = angleich.Angleich(self)      # Modelle auf allen Geräten gleich halten (2026-12-01)

    # --- Modus -------------------------------------------------------------------------------------------
    def mode(self) -> str:
        return "lokal" if active(self.core) else "standard"

    def model(self) -> str:
        return self.core.get("local_model")

    async def set_mode(self, mode: str, model: str | None = None, user: dict | None = None,
                       node: str | None = None) -> dict:
        if mode not in MODES:
            raise LocalAIError("Modus ist „standard“ oder „lokal“.")
        model = (model or "").strip()
        notes: list[str] = []
        if mode == "lokal":
            nodes = await self.nodes()
            chosen = model or self.model()
            if not chosen:  # z. B. Schalter im Chat: noch nie ein Modell gewählt → erstes vorhandene nehmen
                chosen = next((name for n in sorted(nodes, key=lambda n: not n["online"])
                               for name in n["model_names"] if not catalog.is_helper(name)), "")
            if not chosen:
                raise LocalAIError("Bitte zuerst ein lokales Modell auswählen – unter Lokale KI herunterladen.")
            where = [n for n in nodes if chosen in n["model_names"]]
            if not where:
                raise LocalAIError(f"„{chosen}“ liegt auf keinem Rechner. Bitte unter Lokale KI zuerst herunterladen.")
            if node:
                await self._store_choice(chosen, node, user)
            if not any(n["online"] for n in where):
                notes.append(f"{where[0]['name']} ist gerade nicht erreichbar – Antworten gibt es, sobald er wieder "
                             "läuft.")
            self.core.set("local_model", chosen, user["id"] if user else None)
            self.preload_soon(chosen)  # erste Frage im Lokal-Modus ohne Ladezeit
        self.core.set("ai_mode", mode, user["id"] if user else None)
        self.core.audit("lokal_modus", f"{mode}" + (f" ({self.model()})" if mode == "lokal" else ""), user)
        if mode == "standard":
            self._resume_waiting_documents()
        return {"mode": mode, "model": self.model(), "notes": notes}

    async def choose(self, model: str, user: dict | None = None, node: str | None = None) -> dict:
        """Wählt Modell und Rechner für den Lokal-Modus (ohne den Modus zu wechseln). ``node``: ``auto``,
        ``verteilen`` oder eine Rechner-Kennung; leer = Rechner-Wahl bleibt."""
        if model and not any(model in n["model_names"] for n in await self.nodes()):
            raise LocalAIError(f"„{model}“ liegt auf keinem Rechner.")
        if node:
            await self._store_choice(model, node, user)
        self.core.set("local_model", model, user["id"] if user else None)
        if active(self.core):
            self.preload_soon(model)
        return {"model": model, "choice": self.choice()}

    # --- Welcher Rechner rechnet? -----------------------------------------------------------------------------------
    def _own_device(self) -> str:
        row = self.core.sync.client() if self.core.sync.is_client() else None
        return (row or {}).get("device_id") or ""

    def canonical(self, node_id: str) -> str:
        """Rechner-Kennung so, dass sie auf jedem Gerät dasselbe meint (die Wahl reist im Abgleich mit)."""
        if node_id in CHOICES or node_id != "hier":
            return node_id
        if self._twin:
            return self._twin        # dieser PC ist auch der KI-Rechner – so heißt er auf Mac, Pi und iPhone
        own = self._own_device()
        if own:
            return f"geraet:{own}"   # dieser Mac – auf dem Pi heißt er so
        if self.core.sync.devices():
            return "server"          # dieser Pi
        return "hier"

    def resolve(self, stored: str) -> str:
        """Gespeicherte Wahl → Kennung auf diesem Gerät (``auto``/``verteilen``/Rechner-Kennung)."""
        stored = (stored or "auto").strip()
        if stored in CHOICES:
            return stored
        if stored == "hier" or (stored == "server" and not self.core.sync.is_client()):
            return "hier"
        if self._twin and stored == self._twin:
            return "hier"
        own = self._own_device()
        if own and stored == f"geraet:{own}":
            return "hier"
        return stored

    def choice(self) -> dict:
        stored = self.core.get("local_node") or "auto"
        resolved = self.resolve(stored)
        return {"mode": resolved if resolved in CHOICES else "fest", "node": "" if resolved in CHOICES else resolved,
                "stored": stored, "fallback": self.core.get_bool("local_fallback")}

    async def _store_choice(self, model: str, node: str, user: dict | None) -> None:
        node = (node or "").strip()
        if node not in CHOICES:
            found = next((n for n in await self.nodes() if n["id"] == node), None)
            if not found:
                raise LocalAIError("Diesen Rechner kennt Ægis nicht.", 404)
            if model and model not in found["model_names"]:
                raise LocalAIError(f"„{model}“ liegt nicht auf {found['name']}. Bitte dort zuerst herunterladen oder "
                                   "ein Modell dieses Rechners wählen.")
        self.core.set("local_node", self.canonical(node), user["id"] if user else None)

    def set_fallback(self, on: bool, user: dict | None = None) -> None:
        self.core.set("local_fallback", "1" if on else "0", user["id"] if user else None)

    def _resume_waiting_documents(self) -> None:
        """Dokumente, die im Lokal-Modus nicht eingelesen werden konnten, jetzt einlesen."""
        kb = self.core.kb
        if kb is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        for row in self.core.db.q("SELECT id FROM knowledge_bases"):
            for doc in kb.documents(row["id"]):
                if doc["status"] == "wartet":
                    loop.call_soon(kb.schedule, row["id"], doc["id"])

    # --- Rechner -----------------------------------------------------------------------------------------
    def client(self, url: str | None = None, token: str | None = None) -> OllamaClient:
        return OllamaClient(url or self.core.get("ollama_url"), transport=self.core.http_transport, token=token)

    def client_for(self, node: dict) -> OllamaClient:
        """Client für einen Rechner – beim Ægis KI-Rechner mit Zugangsschlüssel."""
        return self.client(node["url"], self._tokens.get(node["id"]))

    def device_label(self) -> str:
        info = hardware.cached(self.core)
        if info.get("os") == "windows":
            return "Dieser PC"
        if self.core.sync.is_client() or info.get("os") == "macos":
            return "Dieser Mac"
        if str(info.get("board", "")).startswith("Raspberry"):
            return "Dieser Pi"
        return "Dieser Rechner"

    async def _probe(self, url: str, token: str | None = None) -> dict:
        client = self.client(url, token)
        agent: dict = {}
        try:
            if token:  # Ægis KI-Rechner: Hardware, Ollama-Stand und Auslastung meldet er selbst
                agent = await asyncio.wait_for(client.agent_info(), 5)
                if not (agent.get("ollama") or {}).get("online"):
                    return {"online": False, "ollama": "", "models": [], "running": [], "reachable": True,
                            "agent": agent, "busy": int(agent.get("busy") or 0),
                            "error": "Der KI-Rechner läuft, aber Ollama dort nicht. Auf dem PC die Statusseite "
                                     "öffnen (Startmenü → Ægis KI-Rechner) und Ollama starten."}
            version = await asyncio.wait_for(client.version(), 4)
            tags = await asyncio.wait_for(client.tags(), 6)
            try:
                running = await asyncio.wait_for(client.ps(), 3)
            except (OllamaError, asyncio.TimeoutError):
                running = []
            return {"online": True, "ollama": version, "models": tags, "running": [r.get("name") for r in running],
                    "error": "", "reachable": True, "agent": agent, "busy": int(agent.get("busy") or 0)}
        except (OllamaError, asyncio.TimeoutError) as exc:
            message = str(exc) if isinstance(exc, OllamaError) else f"Ollama unter {url} antwortet nicht."
            if token and not isinstance(exc, OllamaError):
                message = f"Der KI-Rechner unter {url} antwortet nicht – ist der PC an?"
            elif token and exc.status == 503:
                message = (f"Der KI-Rechner unter {url} ist nicht erreichbar – ist der PC an und der KI-Rechner "
                           "gestartet?")
            unpaired = isinstance(exc, OllamaError) and exc.status == 401
            return {"online": False, "ollama": "", "models": [], "running": [], "error": message,
                    "reachable": bool(agent) or unpaired, "unpaired": unpaired, "agent": agent, "busy": 0}

    async def self_agent(self) -> dict:
        """Läuft auf diesem Rechner ein Ægis KI-Rechner? (Windows-App: dann ist der PC beides.) Nur in der App –
        auf dem Pi oder einem Server gibt es ihn nicht."""
        if not (self.core.config.desktop_token or os.environ.get("AEGIS_SELF_RECHNER")):
            return {}
        if self._self_agent and time.monotonic() - self._self_agent[0] < SELF_AGENT_TTL:
            return self._self_agent[1]
        import httpx

        port = int(os.environ.get("AEGIS_SELF_RECHNER_PORT") or AGENT_PORT)
        found: dict = {}
        try:
            async with httpx.AsyncClient(transport=self.core.http_transport, timeout=1.5) as client:
                response = await client.get(f"http://127.0.0.1:{port}/aegis/rechner")
            data = response.json() if response.status_code == 200 else {}
            if data.get("app") == "aegis-ki-rechner" and data.get("id"):
                found = {"id": str(data["id"]), "name": str(data.get("name") or "")[:60], "port": port}
        except (httpx.HTTPError, ValueError):
            pass
        self._self_agent = (time.monotonic(), found)
        return found

    async def pair_self(self, me: dict) -> dict | None:
        """Den KI-Rechner desselben PCs koppeln (einmalig, ohne Code abzutippen): Ægis holt sich am PC selbst einen
        Code und koppelt unter der Adresse im eigenen Netz – so gilt die Kopplung auch für Mac, Pi und iPhone."""
        import httpx

        if time.monotonic() - self._self_pair_at < SELF_PAIR_PAUSE:
            return None
        self._self_pair_at = time.monotonic()
        base = f"http://127.0.0.1:{me['port']}"
        try:
            async with httpx.AsyncClient(base_url=base, transport=self.core.http_transport, timeout=5) as client:
                status = (await client.get("/status")).json()
                code = (status.get("pairing") or {}).get("code") or ""
                if not code:
                    code = (await client.post("/aktion/code", headers={"X-Aegis-Rechner": "1"}, json={})).json()["code"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.info("KI-Rechner dieses PCs ließ sich nicht koppeln: %s", exc)
            return None
        addresses = sorted(status.get("addresses") or [], key=lambda a: (not a.get("tailscale"), a.get("ip", "")))
        if not addresses:
            log.info("KI-Rechner dieses PCs: keine Adresse im eigenen Netz gefunden.")
            return None
        try:
            return await self.pair_host(f"{addresses[0]['ip']}:{me['port']}", code, me.get("name") or "")
        except LocalAIError as exc:
            log.info("KI-Rechner dieses PCs ließ sich nicht koppeln: %s", exc)
            return None

    async def nodes(self, fresh: bool = False, hidden: bool = False, stale_ok: bool = False,
                    wait: float = STALE_WAIT) -> list[dict]:
        """Alle Rechner. ``hidden``: auch doppelte Einträge (derselbe KI-Rechner zweimal gekoppelt) und den
        KI-Rechner, der dieser PC selbst ist – den führt die Liste sonst als „Dieser PC“.

        ``stale_ok`` (für die Oberfläche): Ist der Blick abgelaufen, kommt sofort der letzte und die Rechner werden
        nebenher neu abgefragt – ein ausgeschalteter PC hält so keine Seite mehr Sekunden lang auf. Gibt es noch gar
        keinen Blick, wartet Ægis höchstens ``wait`` Sekunden (sonst leere Liste, die Abfrage läuft weiter).
        Gleichzeitige Abfragen teilen sich eine Runde, statt jeden Rechner mehrfach anzufragen."""
        def pick(result: list[dict]) -> list[dict]:
            return result if hidden else [n for n in result if not n.get("hidden")]

        if self._nodes and not fresh and time.monotonic() - self._nodes[0] < NODE_TTL:
            return pick(self._nodes[1])
        if fresh:
            task = self._start_nodes(new=True)
        else:
            task = self._start_nodes()
            if stale_ok:
                if self._stale is not None:
                    return pick(self._stale)
                try:
                    return pick(await asyncio.wait_for(asyncio.shield(task), wait))
                except asyncio.TimeoutError:
                    return []
        return pick(await asyncio.shield(task))

    def _start_nodes(self, new: bool = False) -> asyncio.Task:
        """Eine Abfrage-Runde starten oder die laufende mitbenutzen (``new``: immer eine neue, z. B. nach Änderungen)."""
        task = self._nodes_task
        if new or task is None or task.done():
            task = asyncio.get_running_loop().create_task(self._load_nodes())
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # Fehler nicht als „nie abgeholt“ melden
            self._nodes_task = task
        return task

    async def _load_nodes(self) -> list[dict]:
        started = time.monotonic()
        here_url = self.core.get("ollama_url")
        hosts = self.core.db.q("SELECT * FROM local_hosts ORDER BY created_at")
        tokens = {f"rechner:{h['id']}": self._token(h) for h in hosts}
        self._tokens = {k: v for k, v in tokens.items() if v}
        probes = await asyncio.gather(self._probe(here_url),
                                      *(self._probe(h["url"], tokens[f"rechner:{h['id']}"]) for h in hosts))
        result = [{"id": "hier", "kind": "hier", "name": self.device_label(), "url": here_url,
                   "hardware": hardware.cached(self.core), "via": "ollama", **probes[0]}]
        for host, probe in zip(hosts, probes[1:]):
            try:
                hw = json.loads(host["hardware"] or "{}")
            except ValueError:
                hw = {}
            agent = probe.pop("agent", {}) or {}
            fresh_hw = agent.get("hardware") if isinstance(agent.get("hardware"), dict) else None
            if fresh_hw and fresh_hw.get("summary") and fresh_hw.get("summary") != hw.get("summary"):
                hw = _clean_hardware(fresh_hw)  # der KI-Rechner meldet seine Hardware selbst
                self.core.db.x("UPDATE local_hosts SET hardware = ? WHERE id = ?",
                               (json.dumps(hw, ensure_ascii=False), host["id"]))
            via = host.get("kind") or "ollama"
            result.append({"id": f"rechner:{host['id']}", "kind": "rechner", "name": host["name"], "url": host["url"],
                           "via": via, "agent_version": str(agent.get("version") or "")[:20],
                           "agent_id": str(agent.get("id") or "")[:40],
                           "training": agent.get("training") if isinstance(agent.get("training"), dict) else {},
                           "hardware": hardware.finish(hw) if hw else {}, "scan_pending": via == "ollama"
                           and bool(host["scan_code"]) and host["scan_until"] > now(), **probe})
        probes[0].pop("agent", None)
        result[0].pop("agent", None)
        await self._mark_twins(result)
        result.extend(self.hub.nodes())
        result.extend(self._verbund_nodes())
        self._merge_devices(result)
        for node in result:
            node["model_names"] = [m["name"] for m in node["models"]]
            node["reported_busy"] = int(node.get("busy") or 0)
            node["busy"] = max(node["reported_busy"], self._busy.get(node["id"], 0))
        if started >= self._nodes_started:  # eine später begonnene Runde (z. B. nach einer Änderung) gilt schon
            self._nodes_started = started
            self._nodes = (time.monotonic(), result)
            self._stale = result
            self._known = {name for node in result for name in node["model_names"]}
        return result

    async def _mark_twins(self, result: list[dict]) -> None:
        """Derselbe KI-Rechner zweimal gekoppelt (z. B. vom Mac unter Tailscale, vom PC unter der Heimnetz-Adresse):
        nur einmal zeigen. Ist er dieser PC selbst, zeigt Ægis ihn als „Dieser PC“ (Ollama ist dasselbe)."""
        me = await self.self_agent()
        seen: dict[str, str] = {}
        twin: dict | None = None
        for node in result[1:]:
            agent_id = node.get("agent_id") or ""
            if not agent_id:
                continue
            if agent_id in seen:
                node.update(hidden=True, duplicate_of=seen[agent_id])
                continue
            seen[agent_id] = node["id"]
            if me and agent_id == me["id"]:
                node.update(hidden=True, same_machine=True)
                twin = node
        here = result[0]
        self._twin = twin["id"] if twin else ""
        if twin:
            here.update(twin=twin["id"], training=twin.get("training") or {}, agent_version=twin.get("agent_version"))
        elif me and not any(n.get("kind") == "rechner" and not n.get("online") and not n.get("agent_id")
                            for n in result[1:]):
            # Noch nicht gekoppelt: im Hintergrund nachholen (nicht, solange ein gekoppelter Rechner bloß aus ist)
            if self._pair_task is None or self._pair_task.done():
                self._pair_task = asyncio.get_running_loop().create_task(self.pair_self(me))

    def forget_nodes(self) -> None:
        self._nodes = None

    def known_names(self) -> set[str]:
        """Alle lokalen Modelle, die Ægis zuletzt auf einem Rechner gesehen hat – ohne Netz (für die Modellauswahl im
        Chat). Gilt auch nach ``forget_nodes`` weiter, damit ein frisch kopiertes oder umbenanntes Exemplar nicht aus der
        Auswahl verschwindet, bis jemand die Rechner neu abfragt. Vor dem ersten Blick: das Register."""
        if self._nodes:
            return {name for node in self._nodes[1] for name in node["model_names"]}
        if self._known is not None:
            return set(self._known)
        try:
            return set(models.all_models(self.core))
        except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
            return set()

    def note_name(self, name: str, present: bool = True) -> None:
        """Ein Modell kam dazu oder ist weg – sofort in der Auswahl, auch bevor die Rechner neu abgefragt sind."""
        known = self.known_names()
        if present:
            known.add(name)
        else:
            known.discard(name)
        self._known = known

    async def warm_names(self, wait: float = 2.5) -> None:
        """Für die Modellauswahl: Ist der Blick auf die Rechner abgelaufen, nebenher frisch nachsehen. Kennt Ægis schon
        Modelle (letzter Blick, Register), nimmt die Auswahl sofort das Gemerkte – neue oder umbenannte Exemplare trägt
        ``note_name`` ohnehin gleich ein. Nur beim allerersten Mal höchstens ``wait`` Sekunden warten."""
        if self._nodes and time.monotonic() - self._nodes[0] < NODE_TTL:
            return
        task = self._start_nodes()
        if self._stale is not None or self._known is not None:
            return  # Gemerktes reicht für die Auswahl; die frische Runde läuft nebenher (nie auf einen PC warten)
        try:
            await asyncio.wait_for(asyncio.shield(task), wait)
        except asyncio.TimeoutError:
            pass
        except Exception as exc:  # noqa: BLE001 – die Auswahl kommt auch ohne frischen Blick aus
            log.info("Lokale Modelle für die Auswahl: %s", exc)

    def _verbund_nodes(self) -> list[dict]:
        """Auf Mac und PC: die übrigen Geräte am Pi (aus dem letzten Abruf des Pi)."""
        worker = self.worker
        if not self.core.sync.is_client() or time.monotonic() - worker.verbund_at > VERBUND_SECONDS:
            return []
        out = []
        for item in worker.verbund:
            models_ = [m for m in item.get("models") or [] if isinstance(m, dict) and m.get("name")]
            out.append({**item, "id": f"geraet:{item['device_id']}", "kind": "geraet", "url": "", "via": "pi",
                        "relay": True, "models": models_, "running": item.get("running") or [],
                        "hardware": item.get("hardware") if isinstance(item.get("hardware"), dict) else {},
                        "online": bool(item.get("online")), "reachable": bool(item.get("reachable", True))})
        return out

    @staticmethod
    def _merge_devices(result: list[dict]) -> None:
        """Ein PC, der als KI-Rechner gekoppelt ist und zugleich als Ægis-App am Pi hängt, erscheint nur einmal: als
        KI-Rechner (direkt im Heimnetz), der zusätzlich ganze Chat-Läufe annimmt. Ist er im Heimnetz nicht erreichbar,
        rechnet er über den Pi."""
        agents = {n["agent_id"]: n for n in result if n.get("kind") == "rechner" and n.get("agent_id")
                  and not n.get("duplicate_of")}
        for device in [n for n in result if n.get("kind") == "geraet" and n.get("agent_id")]:
            rig = agents.get(device["agent_id"])
            if not rig:
                continue
            device.update(hidden=True, duplicate_of=rig["id"])
            rig.update(agent_device=device["device_id"], agent_relay=bool(device.get("relay")),
                       agent_runs=bool(device.get("agent_runs")) and bool(device.get("reachable")))
            if not rig.get("online") and device.get("online"):
                rig.update(online=True, models=device["models"], running=device.get("running") or [], error="",
                           via_device=True)

    # --- KI-Rechner in der Windows-App (eingebaut, in den Einstellungen schaltbar, seit 0.40.0) ---------------------
    async def own_rechner(self) -> dict:
        from ..rechner import eingebaut

        manager = eingebaut.manager()
        if manager is None:
            return {"available": False}
        status = await asyncio.to_thread(manager.status)
        if status["running"] and self._twin:
            status["paired_as"] = self.device_label()
        status["verbund"] = self.verbund_status()
        return status

    def verbund_status(self) -> dict:
        """Hängt dieses Gerät am Pi – und welche Geräte sieht es dort? (Rechner-Verbund, seit 0.43.0)"""
        sync = self.core.sync
        if not sync.is_client():
            return {"paired": False, "connected": False, "share": self.core.get_bool("local_share"), "devices": []}
        fresh = time.monotonic() - self.worker.verbund_at <= VERBUND_SECONDS
        return {"paired": True, "connected": bool(self.worker.state.get("connected")),
                "share": self.core.get_bool("local_share"),
                "devices": [{"name": n.get("name") or "Gerät", "online": bool(n.get("online"))}
                            for n in (self.worker.verbund if fresh else [])]}

    async def set_own_rechner(self, enabled: bool | None = None, autostart: bool | None = None,
                              user: dict | None = None) -> dict:
        from ..rechner import eingebaut

        manager = eingebaut.manager()
        if manager is None:
            raise LocalAIError("Den eingebauten KI-Rechner gibt es nur in der Ægis-App auf einem Windows-PC.", 404)
        result = await asyncio.to_thread(manager.update, enabled, autostart)
        self._self_agent = None  # neu nachsehen: gleich koppeln bzw. „Dieser PC“ ohne Grafikkarte zeigen
        self._self_pair_at = float("-inf")
        self.forget_nodes()
        changes = ", ".join(f"{k}={'an' if v else 'aus'}" for k, v in (("an", enabled), ("autostart", autostart))
                            if v is not None)
        self.core.audit("ki_rechner_hier", changes, user)
        if result["running"]:
            await self.nodes(fresh=True)  # koppelt den KI-Rechner beim ersten Mal selbst (im Hintergrund)
        return result

    async def own_rechner_action(self, action: str) -> dict:
        from ..rechner import eingebaut

        manager = eingebaut.manager()
        if manager is None:
            raise LocalAIError("Den eingebauten KI-Rechner gibt es nur in der Ægis-App auf einem Windows-PC.", 404)
        try:
            return await asyncio.to_thread(manager.action, action)
        except (ValueError, OSError) as exc:
            raise LocalAIError(str(exc)) from exc

    def _token(self, host: dict) -> str:
        if (host.get("kind") or "ollama") != "aegis" or not host.get("token"):
            return ""
        try:
            return self.core.keys.decrypt(host["token"])
        except Exception:  # noqa: BLE001 – mit einem anderen Schlüssel verschlüsselt (sollte der Abgleich lösen)
            log.warning("Zugangsschlüssel für KI-Rechner %s nicht lesbar", host.get("id"))
            return ""

    def busy_count(self, node_id: str = "hier") -> int:
        return self._busy.get(node_id, 0)

    async def node(self, node_id: str) -> dict:
        found = next((n for n in await self.nodes() if n["id"] == (node_id or "hier")), None)
        if not found:
            raise LocalAIError("Diesen Rechner kennt Ægis nicht.", 404)
        return found

    def _speed(self, node: dict, model: str) -> float:
        entry = models.get(self.core, model)
        measured = ((entry or {}).get("meta", {}).get("speed") or {}).get(node["id"])
        if measured and measured.get("tokens_per_second"):
            return float(measured["tokens_per_second"])
        spec = models.spec(self.core, model)
        hw = node.get("hardware") or {}
        if spec and hw:
            return catalog.assess(spec, hw)["speed_tps"] or 0.1
        return float(hw.get("gpu_bandwidth_gbs") or hw.get("bandwidth_gbs") or 1) / 10

    async def target(self, model: str) -> dict:
        """Der Rechner, der ``model`` jetzt ausführt – oder eine verständliche Meldung, warum keiner kann.

        Beachtet die Wahl unter Lokale KI (``local_node``): automatisch, verteilen oder ein fester Rechner."""
        nodes = await self.nodes()
        if FORCE_HERE.get():  # Auftrag eines anderen Geräts: hier rechnen, nicht weiterreichen
            here = nodes[0] if nodes[0]["online"] else next((n for n in nodes if n.get("same_machine")
                                                               and n["online"]), nodes[0])
            if here["online"] and model in here["model_names"]:
                return here
            raise LLMError(f"Auf {self.device_label().replace('Dieser ', 'diesem ').replace('Diese ', 'dieser ')} "
                           f"läuft das Modell „{model}“ nicht (Ollama aus oder Modell nicht geladen).")
        having = [n for n in nodes if model in n["model_names"]]
        online = [n for n in having if n["online"]]
        choice = self.choice()
        if choice["mode"] == "fest":
            fixed = next((n for n in nodes if n["id"] == choice["node"]), None)
            if fixed and fixed["online"] and model in fixed["model_names"]:
                return fixed
            others = [n for n in online if n["id"] != choice["node"]]
            name = fixed["name"] if fixed else _stored_name(choice["stored"])
            if not choice["fallback"] or not others:
                self.forget_nodes()
                why = (f"hat das Modell „{model}“ nicht" if fixed and fixed["online"] else
                       "ist gerade nicht erreichbar" if fixed else "ist von diesem Gerät aus nicht erreichbar")
                extra = "" if choice["fallback"] else " Ein Ersatzrechner ist unter Lokale KI ausgeschaltet."
                raise LLMError(f"Gewählt ist „{name}“ – der {why}.{extra} Im Lokal-Modus schickt Ægis nichts in die "
                               "Cloud.")
            best = max(others, key=lambda n: (self._speed(n, model), n["kind"] == "hier"))
            return {**best, "fallback_for": name}
        if online:
            if choice["mode"] == "verteilen" and len(online) > 1:
                await self._refresh_busy(online)
                return min(online, key=lambda n: (n["busy"], -self._speed(n, model), n["kind"] != "hier"))
            return max(online, key=lambda n: (self._speed(n, model) * (WARM_BONUS if model in n.get("running", [])
                                                                        else 1.0), n["kind"] == "hier"))
        self.forget_nodes()
        if any(n["kind"] == "geraet" for n in having):
            mac = next(n for n in having if n["kind"] == "geraet")
            raise LLMError(f"Das lokale Modell läuft auf „{mac['name']}“ – der ist gerade nicht erreichbar. Der Mac muss "
                           "an sein und Ægis geöffnet haben. Im Lokal-Modus schickt Ægis nichts in die Cloud.")
        if having:
            raise LLMError(f"Der Rechner mit dem Modell „{model}“ ({having[0]['name']}) ist nicht erreichbar: "
                           f"{having[0].get('error') or 'keine Antwort'}. Im Lokal-Modus schickt Ægis nichts in die Cloud.")
        here = nodes[0]
        if not here["online"] and len(nodes) == 1:
            raise LLMError("Ollama läuft auf diesem Rechner nicht. Bitte Ollama starten (Lokale KI → Einrichten) – im "
                           "Lokal-Modus schickt Ægis nichts in die Cloud.")
        raise LLMError(f"Das Modell „{model}“ liegt auf keinem erreichbaren Rechner. Unter Lokale KI herunterladen oder "
                       "ein anderes wählen.")

    async def _refresh_busy(self, nodes: list[dict]) -> None:
        """Verteilen: frische Auslastung der KI-Rechner (sie zählen auch Anfragen anderer Geräte)."""
        async def one(node: dict) -> None:
            token = self._tokens.get(node["id"])
            if not token:
                node["busy"] = max(int(node.get("reported_busy") or 0), self._busy.get(node["id"], 0))
                return
            try:
                data = await asyncio.wait_for(self.client(node["url"], token).agent_info("/aegis/last", 2), 2.5)
                node["busy"] = max(int(data.get("busy") or 0), self._busy.get(node["id"], 0))
            except (OllamaError, asyncio.TimeoutError, ValueError):
                node["busy"] = self._busy.get(node["id"], 0)

        await asyncio.gather(*(one(n) for n in nodes))

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None, on_delta, temperature: float,
                   think: bool | None = None) -> ChatResult:
        from ..llm.ollama import OllamaChat, keep_alive_value

        node = await self.target(model)
        self._busy[node["id"]] = self._busy.get(node["id"], 0) + 1
        self.last_run = {"node": node["id"], "name": node["name"], "model": model, "at": now(),
                         "fallback_for": node.get("fallback_for", "")}
        label = f"Lokal ({node['name']}" + (f" statt {node['fallback_for']})" if node.get("fallback_for") else ")")
        try:
            if node["kind"] == "geraet" and node.get("relay") or node.get("via_device"):
                from .relay import result_from_wire, wire_messages

                device = node.get("agent_device") or node["device_id"]
                result = result_from_wire(await self.worker.relay(device, {
                    "kind": "chat", "model": model, "messages": wire_messages(messages), "tools": tools,
                    "temperature": temperature, "num_ctx": self.core.get_int("local_context", 16384), "think": think},
                    on_delta=on_delta) if not self.core.sync.devices() else await self.hub.forward(device, {
                    "kind": "chat", "model": model, "messages": wire_messages(messages), "tools": tools,
                    "temperature": temperature, "num_ctx": self.core.get_int("local_context", 16384), "think": think},
                    on_delta))
            elif node["kind"] == "geraet":
                result = await self.hub.chat(node["device_id"], model, messages, tools, on_delta, temperature,
                                             self.core.get_int("local_context", 16384), think=think)
            else:
                provider = OllamaChat(node["url"], transport=self.core.http_transport, label=label,
                                      num_ctx=self.core.get_int("local_context", 16384), think=think,
                                      token=self._tokens.get(node["id"]), keep_alive=keep_alive_value(self.core))
                result = await provider.chat(model, messages, tools, on_delta, temperature)
            from ..llm.thinking import strip as strip_thinking

            result.text = strip_thinking(result.text)  # auch was ein älteres Ægis auf dem Mac ungefiltert schickt
            result.node = node["name"] + (f" (statt {node['fallback_for']})" if node.get("fallback_for") else "")
            self._warm[(node["id"], model)] = time.monotonic()  # liegt jetzt im Speicher
            if model not in node.setdefault("running", []):
                node["running"].append(model)
            from .. import usage

            usage.record(self.core, "ollama", model, messages, result.text, result.prompt_tokens,
                         result.completion_tokens)  # kostet nichts – zeigt unter Verbrauch, was lokal „gespart“ ist
            return result
        finally:
            self._busy[node["id"]] = max(0, self._busy.get(node["id"], 1) - 1)

    # --- Embeddings: Wissensdatenbanken lokal indexieren ---------------------------------------------------------
    async def embed_target(self, model: str) -> dict:
        """Der Rechner, der das Embedding-Modell ``model`` jetzt rechnet: dieser zuerst (kurze Wege), sonst der
        schnellste erreichbare, der es hat. Ohne Treffer eine verständliche Meldung – nie die Cloud."""
        nodes = await self.nodes()
        having = [n for n in nodes if model in n["model_names"]]
        online = [n for n in having if n["online"]]
        if online:
            return max(online, key=lambda n: (n["kind"] == "hier", model in n.get("running", []),
                                              float((n.get("hardware") or {}).get("ram_gb") or 0)))
        self.forget_nodes()
        if having:
            raise LLMError(f"Das Embedding-Modell „{model}“ liegt auf {having[0]['name']} – der ist gerade nicht "
                           "erreichbar. Lokale Datenbanken gehen nicht an eine API.")
        raise LLMError(f"Das Embedding-Modell „{model}“ ist auf keinem Rechner installiert. Unter Lokale KI → Rechner & "
                       "Modelle herunterladen (Vorschlag: Qwen3-Embedding).")

    async def embed(self, model: str, texts: list[str], batch: int = 32) -> list[list[float]]:
        """Vektoren für ``texts`` mit einem lokalen Embedding-Modell – auf diesem Rechner, einem KI-Rechner im Netz
        oder (über den Pi) auf dem Mac/PC. In Paketen, damit lange Dokumente nicht an einer Anfrage hängen."""
        from ..llm.ollama import keep_alive_value

        if not texts:
            return []
        node = await self.embed_target(model)
        out: list[list[float]] = []
        self._busy[node["id"]] = self._busy.get(node["id"], 0) + 1
        try:
            for start in range(0, len(texts), batch):
                part = [t[:24_000] for t in texts[start:start + batch]]
                if node["kind"] == "geraet" and node.get("relay") or node.get("via_device"):
                    device = node.get("agent_device") or node["device_id"]
                    job = {"kind": "embed", "model": model, "texts": part}
                    data = await self.worker.relay(device, job) if not self.core.sync.devices() \
                        else await self.hub.forward(device, job)
                    vectors = (data or {}).get("vectors") or []
                elif node["kind"] == "geraet":
                    vectors = await self.hub.embed(node["device_id"], model, part)
                else:
                    try:
                        vectors = await self.client_for(node).embed(model, part, keep_alive_value(self.core))
                    except OllamaError as exc:
                        raise LLMError(f"Lokales Embedding auf {node['name']}: {exc}") from exc
                if len(vectors) != len(part):
                    raise LLMError(f"{node['name']} hat keine passenden Vektoren geliefert (älteres Ægis dort? Bitte "
                                   "aktualisieren).")
                out.extend(vectors)
        finally:
            self._busy[node["id"]] = max(0, self._busy.get(node["id"], 1) - 1)
        self._warm[(node["id"], model)] = time.monotonic()
        if model not in node.setdefault("running", []):
            node["running"].append(model)
        return out

    async def rerank(self, model: str, query: str, texts: list[str]) -> list[float]:
        """Wie gut beantwortet jeder Text die Frage (0…1)? Rechnet ein lokales Modell auf einem erreichbaren Rechner –
        nie eine API (aegis/rag/nachsortieren.py)."""
        from ..llm.ollama import keep_alive_value

        having = [n for n in await self.nodes(stale_ok=True) if model in n["model_names"] and n["online"]]
        if not having:
            raise LLMError("das Modell ist gerade auf keinem erreichbaren Rechner")
        # the fastest computer, not the nearest one: ten passages take a Pi half a minute
        node = max(having, key=lambda n: (model in n.get("running", []), bool((n.get("hardware") or {}).get(
            "apple_silicon")) or float((n.get("hardware") or {}).get("vram_gb") or 0) > 0, n["kind"] == "hier"))
        texts = [t[:6000] for t in texts]
        self._busy[node["id"]] = self._busy.get(node["id"], 0) + 1
        try:
            if node["kind"] == "geraet" and node.get("relay") or node.get("via_device"):
                device = node.get("agent_device") or node["device_id"]
                job = {"kind": "rerank", "model": model, "query": query, "texts": texts}
                data = await self.worker.relay(device, job) if not self.core.sync.devices() \
                    else await self.hub.forward(device, job)
                scores = (data or {}).get("scores") or []
            elif node["kind"] == "geraet":
                scores = await self.hub.rerank(node["device_id"], model, query, texts)
            else:
                try:
                    scores = await self.client_for(node).rerank(model, query, texts, keep_alive_value(self.core))
                except OllamaError as exc:
                    raise LLMError(f"{node['name']}: {exc}") from exc
        finally:
            self._busy[node["id"]] = max(0, self._busy.get(node["id"], 1) - 1)
        if len(scores) != len(texts):
            raise LLMError(f"{node['name']} hat nicht geantwortet (älteres Ægis dort?)")
        return [float(s) for s in scores]

    async def embedding_overview(self) -> dict:
        """Für Wissen und Lokale KI: welche Embedding-Modelle liegen wo, und welches Qwen3-Embedding passt?"""
        nodes = await self.nodes(stale_ok=True)
        installed: dict[str, list[str]] = {}
        for node in nodes:
            for name in node["model_names"]:
                if catalog.is_embedding(name):
                    installed.setdefault(name, []).append(node["name"])
        best = max((n for n in nodes if (n.get("hardware") or {}).get("ram_gb")),
                   key=lambda n: (n["online"], float(n["hardware"].get("ram_gb") or 0)), default=None)
        recommended = catalog.recommend_embedding((best or {}).get("hardware"))
        recommended.update(node=(best or nodes[0])["id"] if nodes else "hier",
                           node_name=(best or nodes[0])["name"] if nodes else "")
        chosen = self.core.get("local_embed_model") or catalog.DEFAULT_EMBEDDING
        from ..llm import PROVIDER_LABELS

        api = self.core.get("embed_provider")
        return {"chosen": chosen, "chosen_installed": chosen in installed, "recommended": recommended,
                "default_indexing": self.core.get("kb_default_indexing"),
                "api_model": f"{PROVIDER_LABELS.get(api, api)} · {self.core.get('embed_model')}",
                "installed": [{"name": k, "nodes": v, "label": (catalog.EMBED_BY_TAG.get(k).name
                                                                 if catalog.EMBED_BY_TAG.get(k) else k)}
                              for k, v in sorted(installed.items())],
                "catalog": [catalog.embedding_entry(m) for m in catalog.EMBEDDINGS],
                "downloads": [d for d in self.download_list() if catalog.is_embedding(d.get("model", ""))]}

    async def installed_names(self) -> list[str]:
        return sorted({name for n in await self.nodes() for name in n["model_names"]})

    # --- Weitere Rechner ---------------------------------------------------------------------------------
    def add_host(self, name: str, url: str, user: dict | None = None) -> dict:
        try:
            clean = check_url(url)
        except OllamaError as exc:
            raise LocalAIError(str(exc)) from exc
        host_id = secrets.token_hex(6)
        self.core.db.x("INSERT INTO local_hosts(id, name, url, hardware, created_at) VALUES(?,?,?,?,?)",
                       (host_id, (name or "Rechner").strip()[:60], clean, "{}", now()))
        self.core.audit("lokal_rechner", f"{name} ({clean}) hinzugefügt", user)
        self.forget_nodes()
        return {"id": f"rechner:{host_id}", "url": clean, **self.scan_code(host_id)}

    async def pair_host(self, address: str, code: str, name: str = "", user: dict | None = None) -> dict:
        """Koppelt einen Ægis KI-Rechner (aegis/rechner): Adresse und den Code, den der PC anzeigt."""
        import httpx

        from .. import __version__

        try:
            clean = check_url(address, default_port=AGENT_PORT)
        except OllamaError as exc:
            raise LocalAIError(str(exc)) from exc
        label = f"Ægis ({self.device_label().removeprefix('Dieser ').removeprefix('Diese ')})"
        try:
            async with httpx.AsyncClient(base_url=clean, transport=self.core.http_transport, follow_redirects=False,
                                         timeout=httpx.Timeout(20.0, connect=5.0),
                                         headers={"User-Agent": f"Aegis/{__version__} (Lokale KI)"}) as client:
                hello = await client.get("/aegis/rechner")
                if hello.status_code != 200 or (hello.json() or {}).get("app") != "aegis-ki-rechner":
                    raise LocalAIError(f"Unter {clean} antwortet kein Ægis KI-Rechner. Läuft er auf dem PC (Startmenü → "
                                       "Ægis KI-Rechner)? Port ist 11435.", 502)
                response = await client.post("/aegis/koppeln", json={"code": (code or "").strip()[:20], "client": label})
        except httpx.HTTPError as exc:
            raise LocalAIError(f"{clean} ist nicht erreichbar ({exc.__class__.__name__}). Ist der PC an, im selben Netz "
                               "oder in Tailscale, und erlaubt die Windows-Firewall den KI-Rechner?", 502) from exc
        except ValueError as exc:
            raise LocalAIError(f"Unter {clean} antwortet kein Ægis KI-Rechner.", 502) from exc
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code != 200 or not data.get("token"):
            raise LocalAIError(str(data.get("error") or f"Der KI-Rechner lehnt ab ({response.status_code})."),
                               403 if response.status_code in (403, 423) else 502)
        hw = _clean_hardware(data.get("hardware") or {}) if isinstance(data.get("hardware"), dict) else {}
        title = (name or data.get("name") or "KI-Rechner").strip()[:60]
        token = self.core.keys.encrypt(str(data["token"]))
        existing = self.core.db.one("SELECT id FROM local_hosts WHERE url = ?", (clean,))
        if existing:  # neu gekoppelt (z. B. nach „Entkoppeln“ am PC)
            host_id = existing["id"]
            self.core.db.x("UPDATE local_hosts SET name = ?, hardware = ?, kind = 'aegis', token = ?, scan_code = '', "
                           "scan_until = 0 WHERE id = ?", (title, json.dumps(hw, ensure_ascii=False), token, host_id))
        else:
            host_id = secrets.token_hex(6)
            self.core.db.x("INSERT INTO local_hosts(id, name, url, hardware, created_at, kind, token) "
                           "VALUES(?,?,?,?,?,?,?)",
                           (host_id, title, clean, json.dumps(hw, ensure_ascii=False), now(), "aegis", token))
        self.core.audit("lokal_rechner", f"KI-Rechner {title} ({clean}) gekoppelt", user)
        self.forget_nodes()
        return {"id": f"rechner:{host_id}", "name": title, "url": clean, "hardware": hw,
                "summary": hw.get("summary", ""), "ollama": data.get("ollama") or {}}

    async def refresh_host(self, node_id: str) -> dict:
        """KI-Rechner: Hardware neu abfragen."""
        host_id = self._host_id(node_id)
        row = self.core.db.one("SELECT * FROM local_hosts WHERE id = ?", (host_id,))
        token = self._token(row)
        if not token:
            raise LocalAIError("Das geht nur bei einem gekoppelten Ægis KI-Rechner – sonst den Scanner nutzen.")
        try:
            info = await self.client(row["url"], token).agent_info()
        except OllamaError as exc:
            raise LocalAIError(str(exc), 502) from exc
        hw = _clean_hardware(info.get("hardware") or {})
        self.core.db.x("UPDATE local_hosts SET hardware = ? WHERE id = ?", (json.dumps(hw, ensure_ascii=False), host_id))
        self.forget_nodes()
        return hw

    def _host_id(self, node_id: str) -> str:
        host_id = node_id.removeprefix("rechner:")
        if not self.core.db.one("SELECT id FROM local_hosts WHERE id = ?", (host_id,)):
            raise LocalAIError("Diesen Rechner kennt Ægis nicht.", 404)
        return host_id

    def scan_code(self, node_id: str) -> dict:
        """Einmal-Code für den Scanner auf dem anderen Rechner (24 Stunden gültig, nur als SHA-256 gespeichert)."""
        import hashlib

        host_id = self._host_id(node_id)
        code = secrets.token_urlsafe(18)
        self.core.db.x("UPDATE local_hosts SET scan_code = ?, scan_until = ? WHERE id = ?",
                       (hashlib.sha256(code.encode()).hexdigest(), now() + SCAN_CODE_HOURS * 3600, host_id))
        return {"code": code, "valid_hours": SCAN_CODE_HOURS}

    def accept_scan(self, code: str, info: dict) -> dict:
        import hashlib

        digest = hashlib.sha256((code or "").encode()).hexdigest()
        row = self.core.db.one("SELECT * FROM local_hosts WHERE scan_code = ? AND scan_until > ?", (digest, now()))
        if not row:
            raise LocalAIError("Der Scanner-Code ist ungültig oder abgelaufen. Bitte in Ægis einen neuen anfordern.", 403)
        clean = _clean_hardware(info)
        self.core.db.x("UPDATE local_hosts SET hardware = ?, scan_code = '', scan_until = 0 WHERE id = ?",
                       (json.dumps(clean, ensure_ascii=False), row["id"]))
        self.forget_nodes()
        return {"name": row["name"], "summary": clean.get("summary", "")}

    def set_host_hardware(self, node_id: str, info: dict) -> dict:
        host_id = self._host_id(node_id)
        self.core.db.x("UPDATE local_hosts SET hardware = ? WHERE id = ?", (json.dumps(info, ensure_ascii=False), host_id))
        self.forget_nodes()
        return info

    def remove_host(self, node_id: str, user: dict | None = None) -> None:
        host_id = self._host_id(node_id)
        self.core.db.x("DELETE FROM local_hosts WHERE id = ?", (host_id,))
        if self.core.get("local_node") == f"rechner:{host_id}":
            self.core.set("local_node", "auto", user["id"] if user else None)
        self.core.audit("lokal_rechner", f"Rechner {host_id} entfernt", user)
        self.forget_nodes()

    async def _device_command(self, node: dict, kind: str, model: str, wait: bool = False,
                              extra: dict | None = None) -> Any:
        """Laden, Abbrechen, Löschen, Messen, Kopieren auf einem gekoppelten Gerät – auf dem Pi direkt, sonst über den
        Pi. ``extra``: z. B. ``{"to": "vera:8b"}`` für ein eigenes Exemplar."""
        if node.get("relay"):
            try:
                return await self.worker.relay(node["device_id"], {"kind": kind, "model": model, **(extra or {})},
                                               timeout=900 if kind in ("measure", "pull") else 120)
            except LLMError as exc:
                raise LocalAIError(str(exc), 502) from exc
        try:
            return await self.hub.command(node["device_id"], kind, model, wait=wait, extra=extra)
        except LLMError as exc:
            raise LocalAIError(str(exc), 502) from exc

    # --- Ganzer Chat-Lauf auf einem anderen Gerät (Rechner-Verbund) ----------------------------------------------
    async def agent_target(self) -> dict | None:
        """Ist im Lokal-Modus ein anderes Gerät mit Ægis fest gewählt, läuft dort der ganze Chat-Lauf: Frage hin,
        Datenbanken und Nachdenken dort, nur die Antwort zurück. Sonst ``None`` (dann rechnet dieses Ægis und schickt
        höchstens einzelne Modellaufrufe an einen anderen Rechner)."""
        if FORCE_HERE.get() or not active(self.core):
            return None
        choice = self.choice()
        if choice["mode"] != "fest":
            return None
        node = next((n for n in await self.nodes() if n["id"] == choice["node"]), None)
        if not node:
            return None
        if node["kind"] == "geraet" and node.get("agent_runs") and node.get("reachable"):
            return {"device_id": node["device_id"], "name": node["name"], "relay": bool(node.get("relay")),
                    "node": node["id"]}
        if node["kind"] == "rechner" and node.get("agent_device") and node.get("agent_runs"):
            return {"device_id": node["agent_device"], "name": node["name"], "relay": bool(node.get("agent_relay")),
                    "node": node["id"]}
        return None

    async def run_agent_on(self, target: dict, payload: dict, on_event) -> dict:
        self._busy[target["node"]] = self._busy.get(target["node"], 0) + 1
        try:
            if target["relay"]:
                return await self.worker.relay(target["device_id"], {**payload, "kind": "agent"}, on_event=on_event)
            return await self.hub.agent(target["device_id"], payload, on_event)
        finally:
            self._busy[target["node"]] = max(0, self._busy.get(target["node"], 1) - 1)

    # --- Modelle laden, messen, löschen ----------------------------------------------------------------------
    async def start_download(self, node_id: str, model: str, user: dict | None = None, label: str = "",
                             as_name: str = "") -> dict:
        """Lädt ein Modell auf einen Rechner. Mit ``label`` entsteht ein eigenes Exemplar mit diesem Namen – so lässt
        sich dasselbe Modell mehrmals laden (z. B. eins je KI-Mitarbeiter). Liegt das Modell dort schon, ist das eine
        Kopie in Sekunden (Ollama teilt die Dateien), sonst wird es geladen und danach unter dem neuen Namen angelegt.
        ``as_name`` (die Ollama-Kennung) setzt nur der Pi, wenn er das Laden an ein Gerät weitergibt."""
        node = await self.node(node_id or "hier")
        model = model.strip()
        label = models.clean_label(label)
        if not model or len(model) > 120 or any(c.isspace() for c in model):
            raise LocalAIError("Bitte eine Modellkennung wie qwen3:8b angeben.")
        if not node["online"]:
            raise LocalAIError(f"{node['name']} ist nicht erreichbar: {node.get('error') or 'keine Antwort'}")
        if label and model in node["model_names"] and not as_name:  # liegt schon da → eigenes Exemplar per Kopie
            result = await self.copy_model(model, label, node["id"], user)
            return {"node": node["id"], "node_name": node["name"], "model": model, "status": "fertig",
                    "as_name": result["model"], "label": label, "copied": True, "completed": 0, "total": 0}
        if label and not as_name:
            as_name = models.copy_name(label, model, await self._taken_names())
        if user is not None:  # bewusst geladen: gehört (wieder) auf alle Geräte
            angleich.note_wanted(self.core, as_name or model)
        key = (node["id"], as_name or model)
        if node["kind"] == "geraet":
            await self._device_command(node, "pull", model, extra={"to": as_name, "label": label} if as_name else None)
            if as_name:  # Anzeigename gleich hier eintragen (das Register reist im Abgleich mit)
                spec = catalog.BY_TAG.get(model)
                models.register_model(self.core, as_name, "katalog" if spec else "eigen", label=label, base=model,
                                      meta={"copy_of": model})
        else:
            running = self._tasks.get(key)
            if running and not running.done():
                return self.downloads[key]
            self.downloads[key] = {"node": node["id"], "node_name": node["name"], "model": model, "status": "laedt",
                                   "completed": 0, "total": 0, "started": now(), "error": "", "phase": "startet",
                                   "as_name": as_name, "label": label}
            self._tasks[key] = asyncio.create_task(self._pull(node, model, as_name, label))
        self.core.audit("lokal_download", f"{model} auf {node['name']}" + (f" als „{label}“ ({as_name})" if as_name else ""),
                        user)
        return self.downloads.get(key) or {"node": node["id"], "model": model, "status": "laedt", "as_name": as_name,
                                           "label": label}

    async def _pull(self, node: dict, model: str, as_name: str = "", label: str = "") -> None:
        key = (node["id"], as_name or model)
        state = self.downloads[key]

        async def progress(event: dict) -> None:
            state.update(completed=event["completed"], total=event["total"], phase=event["status"])

        try:
            client = self.client_for(node)
            had = model in {m["name"] for m in await client.tags()} if as_name else True
            await client.pull(model, progress)
            spec = catalog.BY_TAG.get(model)
            if spec:  # frisch geladen: Digest des unberührten Basismodells merken (frisch/trainiert erkennen)
                try:
                    pulled = next((m for m in await client.tags() if m["name"] == model), None)
                    models.note_base_digest(self.core, model, (pulled or {}).get("digest", ""))
                except OllamaError:
                    pass
            if as_name:
                state.update(phase="legt Exemplar an")
                await client.create_model(as_name, base=model)
                known = models.get(self.core, as_name) or {}  # ein Exemplar bleibt ein Exemplar (Angleichen holt es so)
                models.register_model(self.core, as_name, known.get("source") or ("katalog" if spec else "eigen"),
                                      label=label or known.get("label", ""), base=model, meta={"copy_of": model})
                others = any(k[0] == node["id"] and v.get("model") == model and v.get("status") == "laedt"
                             for k, v in self.downloads.items() if k != key)
                if not had and not others:  # nur das benannte Exemplar behalten (die Dateien bleiben – es nutzt sie)
                    try:
                        await client.delete(model)
                    except OllamaError as exc:
                        log.info("Vorlage %s nach dem Anlegen von %s nicht entfernt: %s", model, as_name, exc)
            elif not models.get(self.core, model):
                models.register_model(self.core, model, "katalog" if spec else "eigen", label=spec.name if spec else "")
            state.update(status="fertig", phase="fertig", finished=now())
            self.note_name(as_name or model)
            if catalog.is_embedding(model):  # wartende Dokumente lokaler Datenbanken jetzt einlesen
                self.forget_nodes()
                self._resume_waiting_documents()
        except asyncio.CancelledError:
            state.update(status="abgebrochen", phase="abgebrochen")
        except OllamaError as exc:
            state.update(status="fehler", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("Download %s", model)
            state.update(status="fehler", error=f"Unerwarteter Fehler: {exc.__class__.__name__}")
        finally:
            self.forget_nodes()

    async def _taken_names(self) -> set[str]:
        nodes = await self.nodes()
        return {name for n in nodes for name in n["model_names"]} | set(models.all_models(self.core)) | {
            v.get("as_name") for v in self.downloads.values() if v.get("as_name")}

    # --- Eigene Exemplare und Anzeigenamen (2026-11-27) -----------------------------------------------------
    async def copy_model(self, source: str, label: str, node_id: str = "", user: dict | None = None,
                         with_training: bool = False) -> dict:
        """Legt ein weiteres Exemplar eines Modells an – auf jedem erreichbaren Rechner, auf dem es liegt (oder nur auf
        ``node_id``). Ollama teilt die Dateien: in Sekunden fertig, kein zusätzlicher Platz. Das Exemplar bekommt eine
        eigene Kennung und den Anzeigenamen ``label`` – z. B. eins für Vera, eins für Kai.

        Steckt im Original ein Feintuning, entsteht das neue Exemplar standardmäßig FRISCH aus dem unberührten
        Basismodell – ohne Training, zum Neuanfangen (2026-11-30). Nur mit ``with_training`` wird das trainierte
        Modell samt Training kopiert."""
        source, label = (source or "").strip(), models.clean_label(label)
        if len(label) < 2:
            raise LocalAIError("Bitte einen Namen für das neue Exemplar angeben (mindestens zwei Zeichen), z. B. „Vera“.")
        nodes = await self.nodes(fresh=True)
        holders = [n for n in nodes if source in n["model_names"] and (not node_id or n["id"] == node_id)]
        if not holders:
            raise LocalAIError(f"„{source}“ liegt auf keinem Rechner. Bitte zuerst herunterladen.", 404)
        online = [n for n in holders if n["online"]]
        if not online:
            raise LocalAIError(f"{holders[0]['name']} ist gerade nicht erreichbar – das Exemplar lässt sich anlegen, "
                               "sobald er wieder läuft.", 409)
        files = self._files(nodes)
        info = self._lineage(source, files)
        if info["trained"] and not with_training:
            return await self._fresh_copy(source, info, label, online, user, files)
        new = models.copy_name(label, source, await self._taken_names())
        done: list[str] = []
        errors: list[str] = []
        for node in online:
            try:
                await self._create_copy(node, source, new)
                done.append(node["name"])
            except (LocalAIError, OllamaError, LLMError) as exc:
                errors.append(f"{node['name']}: {exc}")
        if not done:
            raise LocalAIError("Das Exemplar ließ sich nicht anlegen – " + "; ".join(errors), 502)
        origin = models.get(self.core, source) or {}
        models.register_model(self.core, new, "kopie", label=label, base=source,
                              meta={"copy_of": source, "copy_of_label": origin.get("label") or source,
                                    "with_training": bool(info["trained"])})
        self.forget_nodes()
        self.note_name(new)
        self.core.audit("lokal_kopie", f"{source} → {new} („{label}“){' mit Training' if info['trained'] else ''} "
                                       f"auf {', '.join(done)}", user)
        return {"model": new, "label": label, "copy_of": source, "nodes": done, "errors": errors, "fresh": False,
                "with_training": bool(info["trained"]), "datasets": info["datasets"] if info["trained"] else [],
                "downloading": []}

    async def _create_copy(self, node: dict, source: str, new: str) -> None:
        if node["kind"] == "geraet":
            await self._device_command(node, "copy", source, wait=True, extra={"to": new})
        else:
            await self.client_for(node).create_model(new, base=source)

    def _files(self, nodes: list[dict]) -> dict[str, dict]:
        """Ollama-Angaben je Modell (Digest, Details) – und Digests unberührter Basismodelle merken."""
        out: dict[str, dict] = {}
        for node in nodes:
            for m in node.get("models") or []:
                item = out.setdefault(m["name"], {"digest": "", "details": {}})
                item["digest"] = item["digest"] or str(m.get("digest") or "")
                item["details"] = item["details"] or (m.get("details") or {})
        for name, item in out.items():
            if name in catalog.BY_TAG and item["digest"] and not models.lineage(self.core, name)["trained"]:
                models.note_base_digest(self.core, name, item["digest"])
        return out

    def _lineage(self, name: str, files: dict[str, dict]) -> dict:
        item = files.get(name) or {}
        return models.lineage(self.core, name, item.get("digest", ""), item.get("details"))

    async def _fresh_copy(self, source: str, info: dict, label: str, targets: list[dict], user: dict | None,
                          files: dict[str, dict] | None = None) -> dict:
        """Neues Exemplar ohne Training: aus dem Basismodell, das schon auf dem Rechner liegt (oder einem anderen
        untrainierten Exemplar davon – dieselben Dateien). Liegt dort keins, lädt Ægis das Basismodell neu."""
        origin = info["origin"]
        if not origin:
            raise LocalAIError(f"Zu „{models.display(self.core, source)}“ kennt Ægis das Basismodell nicht – ein frisches "
                               "Exemplar bitte direkt im Katalog unten herunterladen.", 409)
        new = models.copy_name(label, origin, await self._taken_names())
        done: list[str] = []
        loading: list[str] = []
        errors: list[str] = []
        for node in targets:
            files = files or {}
            clean = [n for n in node["model_names"] if n == origin] or [
                n for n in node["model_names"] if n != source and not self._lineage(n, files)["trained"]
                and self._lineage(n, files)["origin"] == origin]
            try:
                if clean:
                    await self._create_copy(node, clean[0], new)
                    done.append(node["name"])
                else:  # Basismodell liegt dort nicht mehr (nur trainierte Fassungen) → frisch laden
                    await self.start_download(node["id"], origin, user, label=label, as_name=new)
                    loading.append(node["name"])
            except (LocalAIError, OllamaError, LLMError) as exc:
                errors.append(f"{node['name']}: {exc}")
        if not done and not loading:
            raise LocalAIError("Das frische Exemplar ließ sich nicht anlegen – " + "; ".join(errors), 502)
        if done:
            models.register_model(self.core, new, "kopie", label=label, base=origin,
                                  meta={"copy_of": origin, "copy_of_label": models.display(self.core, origin),
                                        "fresh_from": source, "fresh_from_label": models.display(self.core, source)})
            self.forget_nodes()
            self.note_name(new)
        where = ", ".join(done + loading)
        self.core.audit("lokal_kopie", f"{origin} → {new} („{label}“) frisch ohne Training (statt {source}) auf {where}",
                        user)
        return {"model": new, "label": label, "copy_of": origin, "nodes": done, "errors": errors, "fresh": True,
                "fresh_from": source, "with_training": False, "datasets": [], "downloading": loading}

    def rename_model(self, model: str, label: str, user: dict | None = None) -> dict:
        """Neuer Anzeigename – überall in Ægis (Lokale KI, Chat, KI-Team, Startseite) und auf allen Geräten (das Register
        reist im Abgleich mit). Die Ollama-Kennung bleibt, damit Zuordnungen weiter stimmen. Leer = Katalogname."""
        model = (model or "").strip()
        if not model:
            raise LocalAIError("Welches Modell soll umbenannt werden?")
        clean = models.clean_label(label)
        if clean and len(clean) < 2:
            raise LocalAIError("Der Name braucht mindestens zwei Zeichen.")
        old = models.display(self.core, model)
        entry = models.set_label(self.core, model, clean)
        self.core.audit("lokal_umbenennen", f"{model}: „{old}“ → „{entry.get('label') or model}“", user)
        return {"model": model, "label": entry.get("label") or model, "previous": old}

    async def cancel_download(self, node_id: str, model: str) -> dict:
        node = await self.node(node_id or "hier")
        if node["kind"] == "geraet":
            await self._device_command(node, "cancel", model)
            return {"cancelled": True}
        keys = [(node["id"], model)] + [k for k, v in self.downloads.items()
                                        if k[0] == node["id"] and v.get("as_name") == model]
        for key in keys:
            task = self._tasks.get(key)
            if task and not task.done():
                task.cancel()
        return {"cancelled": True}

    def download_list(self) -> list[dict]:
        items = [dict(v) for v in self.downloads.values()]
        items += self.hub.downloads()
        cutoff = now() - 600
        return [d for d in items if d.get("status") == "laedt" or (d.get("finished") or d.get("started") or 0) > cutoff]

    async def delete_model(self, node_id: str, model: str, user: dict | None = None) -> dict:
        """Löscht das Modell komplett vom Rechner (alle Dateien, die kein anderes Modell braucht). Ohne Rechner: von
        jedem erreichbaren Rechner, auf dem es liegt."""
        nodes = await self.nodes(fresh=True)
        targets = [n for n in nodes if model in n["model_names"] and (not node_id or n["id"] == node_id)]
        if not targets:
            models.forget(self.core, model)
            raise LocalAIError(f"„{model}“ liegt auf keinem erreichbaren Rechner.", 404)
        removed = []
        for node in targets:
            if not node["online"]:
                continue
            if node["kind"] == "geraet":
                await self._device_command(node, "delete", model, wait=True)
            else:
                try:
                    await self.client_for(node).delete(model)
                except OllamaError as exc:
                    raise LocalAIError(str(exc), 502) from exc
            removed.append(node["name"])
        self.forget_nodes()
        left = [n for n in await self.nodes(fresh=True) if model in n["model_names"]]
        result: dict[str, Any] = {"model": model, "removed_from": removed, "still_on": [n["name"] for n in left]}
        self._warm = {k: v for k, v in self._warm.items() if k[1] != model}
        if not left:
            models.forget(self.core, model)
            try:  # KI-Mitarbeiter mit diesem Exemplar nehmen wieder das Modell von Ægis
                from ..team.service import team

                freed = team(self.core).forget_local_model(model)
                if freed:
                    result["agents"] = freed
            except Exception as exc:  # noqa: BLE001 – Löschen klappt auch ohne KI-Team
                log.info("KI-Team nach dem Löschen von %s: %s", model, exc)
            if self.model() == model:
                self.core.set("local_model", "", user["id"] if user else None)
                if active(self.core):
                    self.core.set("ai_mode", "standard", user["id"] if user else None)
                    result["mode"] = "standard"
                    result["note"] = "Das war das Modell des Lokal-Modus – Ægis arbeitet jetzt wieder im Standard-Modus."
        if user is not None:  # bewusst gelöscht: kein Gerät holt es beim Angleichen zurück
            angleich.note_removed(self.core, model)
        self.core.audit("lokal_loeschen", f"{model} von {', '.join(removed) or '–'}", user)
        return result

    # --- Modell im Speicher halten (2026-11-27) ------------------------------------------------------
    async def preload(self, model: str = "", force: bool = False) -> dict:
        """Holt ``model`` (Standard: das Modell des Lokal-Modus) schon vor der ersten Frage auf den Rechner, der es
        ausführen wird – mit demselben Kontextfenster und ``keep_alive`` wie der Chat, sodass die erste echte Antwort
        ohne Ladezeit beginnt. Liegt es dort schon im Speicher, passiert nichts."""
        from ..llm.ollama import keep_alive_value

        model = (model or self.model() or "").strip()
        if not model or catalog.is_helper(model):
            return {"ok": False, "model": model, "message": "Kein lokales Modell gewählt."}
        try:
            node = await self.target(model)
        except LLMError as exc:
            return {"ok": False, "model": model, "message": str(exc)}
        key = (node["id"], model)
        base = {"model": model, "label": models.display(self.core, model), "node": node["name"]}
        if not force and (model in node.get("running", [])
                          or time.monotonic() - self._warm.get(key, float("-inf")) < PRELOAD_PAUSE):
            return {**base, "ok": True, "already": True, "seconds": 0.0}
        self._warm[key] = time.monotonic()
        num_ctx = self.core.get_int("local_context", 16384)
        try:
            if node["kind"] == "geraet" or node.get("via_device"):
                target = {**node, "device_id": node.get("agent_device") or node.get("device_id"),
                          "relay": node.get("relay") or node.get("agent_relay")}
                result = await self._device_command(target, "preload", model, wait=True, extra={"num_ctx": num_ctx})
                seconds = float((result or {}).get("seconds") or 0) if isinstance(result, dict) else 0.0
            else:
                seconds = await self.client_for(node).preload(model, num_ctx, keep_alive_value(self.core))
        except (LocalAIError, OllamaError, LLMError) as exc:
            self._warm.pop(key, None)
            return {**base, "ok": False, "message": str(exc)}
        if model not in node.setdefault("running", []):
            node["running"].append(model)
        log.info("Lokales Modell %s auf %s vorgeladen (%.1f s)", model, node["name"], seconds)
        return {**base, "ok": True, "already": False, "seconds": seconds}

    def preload_soon(self, model: str = "") -> None:
        """Vorladen im Hintergrund (Modus gewechselt, Modell gewählt, Ægis gestartet)."""
        if not self.core.get_bool("local_preload"):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.preload(model))
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    async def warm_loop(self, delay: float = 20.0) -> None:
        """Nach dem Start: Im Lokal-Modus das gewählte Modell vorladen, damit schon die erste Frage (auch über
        Telegram) schnell beantwortet wird."""
        await asyncio.sleep(delay)
        try:
            if active(self.core) and self.core.get_bool("local_preload"):
                await self.preload()
        except Exception as exc:  # noqa: BLE001
            log.info("Vorladen nach dem Start: %s", exc)

    async def measure(self, node_id: str, model: str) -> dict:
        node = await self.node(node_id or "hier")
        if node["kind"] == "geraet":
            measured = await self._device_command(node, "measure", model, wait=True)
        else:
            try:
                measured = await self.client_for(node).measure(model, num_ctx=self.core.get_int("local_context", 16384))
            except OllamaError as exc:
                raise LocalAIError(str(exc), 502) from exc
        models.note_speed(self.core, model, node["id"], measured)
        return {**measured, "node": node["id"], "node_name": node["name"], "model": model}

    # --- Überblick für Oberfläche, Chat und Telegram -----------------------------------------------------------
    async def overview(self, fresh: bool = False) -> dict:
        nodes = await self.nodes(fresh=fresh)
        registry = models.all_models(self.core)
        files = self._files(nodes)
        installed: dict[str, dict] = {}
        for node in nodes:
            for m in node["models"]:
                item = installed.setdefault(m["name"], {"name": m["name"], "size": m["size"], "nodes": [],
                                                        "details": m.get("details") or {}})
                item["nodes"].append({"id": node["id"], "name": node["name"], "online": node["online"],
                                      "running": m["name"] in node.get("running", [])})
        for name, item in installed.items():
            reg = registry.get(name) or {}
            spec = models.spec(self.core, name)
            own = catalog.BY_TAG.get(name)
            copy_of = (reg.get("meta") or {}).get("copy_of", "")
            item.update(source=reg.get("source") or ("katalog" if own else "eigen"),
                        label=reg.get("label") or (own.name if own else name), base=reg.get("base", ""),
                        copy_of=copy_of, copy_of_label=models.display(self.core, copy_of) if copy_of else "",
                        speed=(reg.get("meta") or {}).get("speed") or {}, tools=spec.tools if spec else None,
                        vision=spec.vision if spec else None, embedding=catalog.is_embedding(name), reranker=catalog.is_reranker(name))
            origin = self._lineage(name, files)  # frisch oder trainiert? Zählt der Ollama-Digest (2026-11-30)
            item.update(trained=origin["trained"], datasets=origin["datasets"], origin=origin["origin"],
                        origin_label=models.display(self.core, origin["origin"]) if origin["origin"] else "",
                        fresh_from_label=(reg.get("meta") or {}).get("fresh_from_label", ""))
            if item["reranker"] and item["label"] == name:
                item["label"] = next((m.name for m in catalog.RERANKERS if m.tag == name), name)
            if item["embedding"] and catalog.EMBED_BY_TAG.get(name) and item["label"] == name:
                item["label"] = catalog.EMBED_BY_TAG[name].name
        fit = {}
        recommended = {}
        for node in nodes:
            hw = node.get("hardware") or {}
            if hw.get("ram_gb"):
                fit[node["id"]] = {m.tag: catalog.assess(m, hw) for m in catalog.CATALOG}
                recommended[node["id"]] = (catalog.recommend(hw) or {}).get("tag")
        embed_recommended = {n["id"]: catalog.recommend_embedding(n.get("hardware"))["tag"] for n in nodes}
        local_kbs = self.core.db.val("SELECT count(*) FROM knowledge_bases WHERE indexing = 'lokal'") or 0
        chosen = self.model()
        target = None
        if chosen:
            try:
                best = await self.target(chosen)
                target = {"id": best["id"], "name": best["name"], "fallback_for": best.get("fallback_for", "")}
            except LLMError:
                target = None
        choice = self.choice()
        public_nodes = [{k: v for k, v in n.items() if k not in ("model_names", "agent")} for n in nodes]
        try:  # Modelle angleichen: was hier fehlt und was die anderen Geräte haben (2026-12-01)
            mirror = {**await self.angleich.plan(), "status": self.angleich.status()}
        except Exception as exc:  # noqa: BLE001 – die Seite kommt auch ohne
            mirror = {"mode": angleich.mode(self.core), "missing": [], "error": str(exc)[:200]}
        finetune = getattr(self.core, "finetune", None)
        try:
            mirror["trainings"] = [t for t in finetune.training_status() if not t["here"]] if finetune else []
        except Exception:  # noqa: BLE001
            mirror["trainings"] = []
        return {
            "mode": self.mode(), "model": chosen, "model_label": models.display(self.core, chosen),
            "model_info": catalog.entry(models.spec(self.core, chosen)) if models.spec(self.core, chosen) else None,
            "target": target,
            "allow_web": self.core.get_bool("local_allow_web"), "share": self.core.get_bool("local_share"),
            "role": "mac" if self.core.sync.is_client() else ("pi" if self.core.sync.devices() else "allein"),
            "relay": self.worker.status() if self.core.sync.is_client() else None,
            "nodes": public_nodes, "installed": sorted(installed.values(), key=lambda i: i["name"]),
            "downloads": self.download_list(), "catalog": [catalog.entry(m) for m in catalog.CATALOG],
            "fit": fit, "recommended": recommended, "choice": choice,
            "rerankers": [asdict(m) for m in catalog.RERANKERS], "rerank_model": self.core.get("local_rerank_model"),
            "embeddings": [catalog.embedding_entry(m) for m in catalog.EMBEDDINGS], "embed_recommended": embed_recommended,
            "embed_model": self.core.get("local_embed_model") or catalog.DEFAULT_EMBEDDING, "local_kbs": local_kbs,
            "choice_name": next((n["name"] for n in nodes if n["id"] == choice["node"]), _stored_name(choice["stored"]))
            if choice["mode"] == "fest" else "", "last_run": self.last_run, "angleich": mirror,
        }

    async def matrix(self) -> dict:
        own = [(n["name"], n["hardware"]) for n in await self.nodes() if (n.get("hardware") or {}).get("ram_gb")]
        return catalog.matrix(own)


def _stored_name(stored: str) -> str:
    if stored == "server":
        return "der Pi"
    if stored.startswith("geraet:"):
        return "der gekoppelte Mac"
    return "ein anderer Rechner"


def _clean_hardware(info: dict) -> dict:
    """Nimmt vom Scanner nur bekannte Felder mit passenden Typen an (die Daten kommen von einem fremden Rechner)."""
    out: dict[str, Any] = {}
    for key in ("os", "os_version", "machine", "hostname", "cpu", "chip", "model_id", "accelerator", "board"):
        if isinstance(info.get(key), str):
            out[key] = info[key][:120]
    for key in ("cores", "gpu_cores"):
        if isinstance(info.get(key), int):
            out[key] = max(0, min(info[key], 4096))
    for key in ("ram_gb", "bandwidth_gbs", "disk_free_gb", "scanned_at"):
        if isinstance(info.get(key), (int, float)):
            out[key] = float(info[key])
    for key in ("apple_silicon", "unified_memory"):
        out[key] = bool(info.get(key))
    out["gpus"] = [{"name": str(g.get("name", ""))[:80], "vendor": str(g.get("vendor", ""))[:20],
                    "vram_gb": float(g.get("vram_gb") or 0), "bandwidth_gbs": float(g.get("bandwidth_gbs") or 0) or
                    hardware.gpu_bandwidth(str(g.get("name", "")), float(g.get("vram_gb") or 0))}
                   for g in (info.get("gpus") or [])[:8] if isinstance(g, dict)]
    out["source"] = "scanner"
    return hardware.finish(out)
