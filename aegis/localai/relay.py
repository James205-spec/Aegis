"""Rechnen über den gekoppelten Mac: Das iPhone fragt den Pi, der Pi reicht die Anfrage an den Mac weiter.

Ablauf
1. Die Mac-App (gekoppelt, siehe aegis/sync.py) fragt den Pi laufend „Gibt es Arbeit für mich?“
   (``POST /api/lokal/knoten/poll``, wartet bis zu 25 Sekunden). Dabei meldet sie Hardware, Modelle und Downloads.
2. Kommt eine Chat-Anfrage für ein Modell, das nur auf dem Mac liegt, legt der Pi sie in die Warteschlange; der
   wartende Abruf des Macs bekommt sie sofort.
3. Der Mac rechnet mit seinem Ollama und schickt den Text stückweise zurück (``POST /api/lokal/knoten/jobs/<id>``),
   der Pi reicht die Stücke an das iPhone weiter.

Der Mac baut jede Verbindung selbst auf (wie beim Abgleich) – auf dem Mac ist kein Port offen. Meldet er sich
40 Sekunden nicht, gilt er als aus; dann antwortet Ægis mit einem Hinweis statt mit der Cloud.

Rechner-Verbund (seit 0.43.0)
- Jeder Abruf bekommt die Liste der übrigen gekoppelten Geräte mit (``verbund``): So sehen Mac und PC einander,
  nicht nur der Pi sie.
- Ein Gerät kann über den Pi einem anderen Gerät einen Auftrag geben (``POST /api/lokal/knoten/auftrag``, die Antwort
  kommt als Strom zurück) – ein einzelner Modellaufruf oder ein **ganzer Chat-Lauf** (``kind: agent``): Frage hin,
  Wissenssuche, Werkzeuge und Nachdenken laufen auf dem anderen Gerät mit dessen (abgeglichenen) Datenbanken,
  zurück kommen nur die Schritte und die Antwort.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from ..db import now
from ..llm.base import ChatResult, LLMError, ToolCall

if TYPE_CHECKING:  # pragma: no cover
    import httpx

    from .service import LocalAI

log = logging.getLogger("aegis.localai.relay")

ONLINE_SECONDS = 40.0
POLL_WAIT = 25.0
PICKUP_SECONDS = 30.0
JOB_SECONDS = 900.0


def wire_messages(messages: list[dict]) -> list[dict]:
    """Nachrichten JSON-fähig machen (ToolCall-Objekte → dict)."""
    out = []
    for m in messages:
        item = dict(m)
        if item.get("tool_calls"):
            item["tool_calls"] = [{"id": c.id, "name": c.name, "arguments": c.arguments} if isinstance(c, ToolCall)
                                  else c for c in item["tool_calls"]]
        out.append(item)
    return out


def unwire_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        item = dict(m)
        if item.get("tool_calls"):
            item["tool_calls"] = [ToolCall(str(c.get("id", "")), str(c.get("name", "")), dict(c.get("arguments") or {}))
                                  for c in item["tool_calls"]]
        out.append(item)
    return out


def result_to_wire(result: ChatResult) -> dict:
    return {"text": result.text, "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
            "load_seconds": result.load_seconds,
            "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in result.tool_calls]}


def result_from_wire(data: dict) -> ChatResult:
    load = data.get("load_seconds")
    return ChatResult(text=str(data.get("text") or ""), prompt_tokens=data.get("prompt_tokens"),
                      completion_tokens=data.get("completion_tokens"),
                      load_seconds=float(load) if isinstance(load, (int, float)) else None,
                      tool_calls=[ToolCall(str(c.get("id", "")), str(c.get("name", "")), dict(c.get("arguments") or {}))
                                  for c in data.get("tool_calls") or []])


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


# --- Pi -------------------------------------------------------------------------------------------------------
class ComputeHub:
    """Pi-Seite: gekoppelte Macs, ihre letzten Meldungen und die Aufträge an sie."""

    def __init__(self, service: "LocalAI"):
        self.service = service
        self._nodes: dict[str, dict] = {}
        self._queues: dict[str, asyncio.Queue] = {}
        self._jobs: dict[str, dict] = {}

    def _queue(self, device_id: str) -> asyncio.Queue:
        return self._queues.setdefault(device_id, asyncio.Queue())

    def online(self, device_id: str) -> bool:
        node = self._nodes.get(device_id)
        return bool(node) and (time.monotonic() - node["seen"] < ONLINE_SECONDS)

    def computes(self, device_id: str) -> bool:
        """Erreichbar UND rechnet für andere Geräte. Seit 0.68.0 meldet sich jedes gekoppelte Gerät beim Pi, auch mit
        „rechnet für iPhone und Pi“ aus – sonst sah kein anderes Gerät seine Modelle, und Trainings kamen nie an."""
        node = self._nodes.get(device_id)
        return self.online(device_id) and node["report"].get("share", True) is not False

    def nodes(self, skip: str = "") -> list[dict]:
        out = []
        for device_id, node in self._nodes.items():
            if device_id == skip:
                continue
            report = node["report"]
            out.append({"id": f"geraet:{device_id}", "kind": "geraet", "device_id": device_id,
                        "agent_id": str(report.get("agent_id") or "")[:40], "agent_runs": bool(report.get("agent_runs")),
                        "node": str(report.get("node") or "")[:40],  # Gerätekennung im Abgleich (Trainings angleichen)
                        "name": report.get("name") or node["device_name"], "url": "",
                        "hardware": report.get("hardware") or {},
                        "online": self.computes(device_id) and bool(report.get("ollama")),
                        "reachable": self.online(device_id), "ollama": report.get("ollama", ""),
                        "models": [m for m in report.get("models") or [] if isinstance(m, dict) and m.get("name")],
                        "running": report.get("running") or [], "last_seen": node["last_seen"], "via": "mac",
                        "busy": max(_int(report.get("busy")), sum(1 for j in self._jobs.values()
                                                                  if j["device"] == device_id and j.get("chat"))),
                        "error": "" if self.computes(device_id) and report.get("ollama") else
                        (f"{report.get('name') or 'Der Mac'} rechnet nicht für andere Geräte (dort in den "
                         "Einstellungen abgeschaltet)." if self.online(device_id) and report.get("share") is False else
                         f"Ollama läuft auf {report.get('name') or 'dem Mac'} nicht." if self.online(device_id) else
                         f"{report.get('name') or 'Der Mac'} ist aus oder Ægis ist dort geschlossen.")})
        return out

    def verbund(self, device_id: str) -> list[dict]:
        """Was ein gekoppeltes Gerät über die anderen wissen muss, um sie anzuzeigen und zu nutzen."""
        keep = ("id", "kind", "device_id", "agent_id", "agent_runs", "name", "hardware", "online", "reachable",
                "ollama", "models", "running", "last_seen", "busy", "error", "node")
        return [{k: n.get(k) for k in keep} for n in self.nodes(skip=device_id) if n["reachable"]]

    def downloads(self) -> list[dict]:
        out = []
        for device_id, node in self._nodes.items():
            for item in node["report"].get("downloads") or []:
                if isinstance(item, dict):
                    out.append({**item, "node": f"geraet:{device_id}", "node_name": node["report"].get("name", "Mac")})
        return out

    async def poll(self, device: dict, report: dict, wait: float) -> dict | None:
        before = self._nodes.get(device["id"])
        self._nodes[device["id"]] = {"report": report, "seen": time.monotonic(), "last_seen": now(),
                                     "device_name": device.get("name") or "Mac"}
        if not before or before["report"].get("models") != report.get("models"):
            self.service.forget_nodes()
        queue = self._queue(device["id"])
        try:
            job = await asyncio.wait_for(queue.get(), timeout=max(0.0, min(wait, POLL_WAIT))) if wait > 0 \
                else queue.get_nowait()
        except (asyncio.TimeoutError, asyncio.QueueEmpty):
            return None
        entry = self._jobs.get(job["id"])
        if entry:
            entry["picked"] = True
        return job

    def _new_job(self, device_id: str, payload: dict, on_delta=None) -> tuple[dict, asyncio.Future]:
        job = {"id": secrets.token_urlsafe(12), **payload}
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._jobs[job["id"]] = {"device": device_id, "future": future, "on_delta": on_delta, "picked": False}
        self._queue(device_id).put_nowait(job)
        return job, future

    async def _await(self, job: dict, future: asyncio.Future, timeout: float) -> Any:
        started = time.monotonic()
        try:
            while True:
                try:
                    return await asyncio.wait_for(asyncio.shield(future), timeout=1.0)
                except asyncio.TimeoutError:
                    entry = self._jobs.get(job["id"]) or {}
                    name = (self._nodes.get(entry.get("device", "")) or {}).get("report", {}).get("name") or "Der Mac"
                    if not entry.get("picked") and time.monotonic() - started > PICKUP_SECONDS:
                        raise LLMError(f"„{name}“ hat die Anfrage nicht abgeholt – ist das Gerät an und Ægis dort "
                                       "geöffnet? Im Lokal-Modus schickt Ægis nichts in die Cloud.") from None
                    if time.monotonic() - started > timeout:
                        raise LLMError(f"„{name}“ antwortet nicht mehr (Zeitüberschreitung).") from None
        finally:
            self._jobs.pop(job["id"], None)

    async def chat(self, device_id: str, model: str, messages: list[dict], tools: list[dict] | None, on_delta,
                   temperature: float, num_ctx: int = 16384, think: bool | None = None) -> ChatResult:
        if not self.computes(device_id):
            raise LLMError("Das lokale Modell läuft auf dem Mac – der ist gerade nicht erreichbar. Der Mac muss an sein "
                           "und Ægis geöffnet haben. Im Lokal-Modus schickt Ægis nichts in die Cloud.")
        job, future = self._new_job(device_id, {"kind": "chat", "model": model, "messages": wire_messages(messages),
                                                "tools": tools, "temperature": temperature,
                                                "num_ctx": num_ctx, "think": think}, on_delta)
        self._jobs[job["id"]]["chat"] = True
        return result_from_wire(await self._await(job, future, JOB_SECONDS))

    async def embed(self, device_id: str, model: str, texts: list[str]) -> list[list[float]]:
        """Lokale Datenbank indexieren: Vektoren rechnet das gekoppelte Gerät (Mac/PC) mit seinem Embedding-Modell."""
        if not self.computes(device_id):
            raise LLMError("Der Rechner mit dem Embedding-Modell ist gerade nicht erreichbar – er muss an sein und Ægis "
                           "geöffnet haben. Lokale Datenbanken gehen nicht an eine API.")
        job, future = self._new_job(device_id, {"kind": "embed", "model": model, "texts": [str(t) for t in texts]})
        result = await self._await(job, future, JOB_SECONDS)
        return (result or {}).get("vectors") or []

    async def rerank(self, device_id: str, model: str, query: str, texts: list[str]) -> list[float]:
        """Treffer der Wissenssuche nachsortieren: gerechnet auf dem gekoppelten Gerät (Mac/PC)."""
        if not self.computes(device_id):
            raise LLMError("Der Rechner mit dem Modell ist gerade nicht erreichbar.")
        job, future = self._new_job(device_id, {"kind": "rerank", "model": model, "query": str(query),
                                                "texts": [str(t) for t in texts]})
        return ((await self._await(job, future, JOB_SECONDS)) or {}).get("scores") or []

    async def agent(self, device_id: str, payload: dict, on_event) -> dict:
        """Ganzer Chat-Lauf auf einem gekoppelten Gerät: Ereignisse (Schritte, Text) kommen laufend über ``on_event``."""
        if not self.computes(device_id):
            raise LLMError("Das gewählte Gerät ist gerade nicht erreichbar – es muss an sein und Ægis geöffnet haben.")
        job, future = self._new_job(device_id, {**payload, "kind": "agent"})
        self._jobs[job["id"]].update(chat=True, on_event=on_event)
        return await self._await(job, future, JOB_SECONDS)

    async def forward(self, device_id: str, job: dict, on_delta=None, on_event=None) -> Any:
        """Auftrag eines anderen Geräts (über ``/knoten/auftrag``) an ``device_id`` weiterreichen."""
        kind = str(job.get("kind") or "")
        if kind == "agent":
            return await self.agent(device_id, job, on_event)
        if kind == "chat":
            if not self.computes(device_id):
                raise LLMError("Das gewählte Gerät ist gerade nicht erreichbar.")
            queued, future = self._new_job(device_id, {k: job.get(k) for k in (
                "kind", "model", "messages", "tools", "temperature", "num_ctx", "think")}, on_delta)
            self._jobs[queued["id"]]["chat"] = True
            return await self._await(queued, future, JOB_SECONDS)
        if kind == "embed":
            return {"vectors": await self.embed(device_id, str(job.get("model") or ""),
                                                [str(t) for t in (job.get("texts") or [])][:64])}
        if kind == "rerank":
            return {"scores": await self.rerank(device_id, str(job.get("model") or ""), str(job.get("query") or ""),
                                                [str(t) for t in (job.get("texts") or [])][:32])}
        if kind in ("pull", "cancel", "delete", "measure", "copy", "preload"):
            extra: dict = {k: str(job[k])[:120] for k in ("to", "label") if job.get(k)}
            if isinstance(job.get("num_ctx"), int):
                extra["num_ctx"] = job["num_ctx"]
            return await self.command(device_id, kind, str(job.get("model") or ""), wait=True, extra=extra or None)
        if kind == "ft_adapter":  # Trainings angleichen: Adapter stückweise vom Gerät holen, das trainiert hat
            if not self.online(device_id):
                raise LLMError("Das Gerät, das trainiert hat, ist gerade nicht erreichbar.")
            queued, future = self._new_job(device_id, {"kind": "ft_adapter", "job": str(job.get("job") or "")[:64],
                                                       "file": str(job.get("file") or "")[:64],
                                                       "offset": max(0, int(job.get("offset") or 0)),
                                                       "paket": "1" if job.get("paket") else ""})
            return await self._await(queued, future, 600)
        raise LLMError(f"Unbekannter Auftrag {kind}")

    async def command(self, device_id: str, kind: str, model: str, wait: bool = False,
                      extra: dict | None = None) -> Any:
        """``extra``: ``to`` (Kennung des eigenen Exemplars) und ``label`` (Anzeigename) für „pull“ und „copy“."""
        if not self.online(device_id):
            raise LLMError("Der Mac ist gerade nicht erreichbar.")
        job, future = self._new_job(device_id, {"kind": kind, "model": model, **{
            k: str(v)[:120] for k, v in (extra or {}).items() if k in ("to", "label") and v},
            **({"num_ctx": int(extra["num_ctx"])} if isinstance((extra or {}).get("num_ctx"), int) else {})})
        if not wait:
            self._jobs[job["id"]]["fire_and_forget"] = True
            future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            return {"queued": True}
        return await self._await(job, future, 900 if kind == "measure" else 120)

    async def deliver(self, device: dict, job_id: str, body: dict) -> bool:
        entry = self._jobs.get(job_id)
        if not entry or entry["device"] != device["id"]:
            return False
        future: asyncio.Future = entry["future"]
        if body.get("delta") and entry.get("on_delta"):
            await entry["on_delta"](str(body["delta"]))
        if isinstance(body.get("event"), dict) and entry.get("on_event"):
            await entry["on_event"](body["event"])
        if future.done():
            return True
        if body.get("error"):
            name = (self._nodes.get(device["id"]) or {}).get("report", {}).get("name") or "Mac"
            future.set_exception(LLMError(f"{name}: {str(body['error'])[:300]}"))
        elif body.get("done"):
            future.set_result(body.get("result") or {})
        if entry.get("fire_and_forget") and future.done():
            self._jobs.pop(job_id, None)
        return True


# --- Mac ------------------------------------------------------------------------------------------------------
class ComputeWorker:
    """Mac-Seite: fragt den Pi nach Arbeit, rechnet mit dem eigenen Ollama und schickt die Antwort zurück."""

    def __init__(self, service: "LocalAI"):
        self.service = service
        self.client_factory = None  # Tests: (Basis-URL) -> httpx.AsyncClient
        self.state: dict[str, Any] = {"connected": False, "last_poll": None, "jobs": 0, "error": ""}
        self._jobs: set[asyncio.Task] = set()
        self.verbund: list[dict] = []        # die übrigen Geräte am Pi (aus dem letzten Abruf)
        self.verbund_at = float("-inf")

    def status(self) -> dict:
        return {**self.state, "share": self.service.core.get_bool("local_share")}

    def _http(self, base: str) -> "httpx.AsyncClient":
        if self.client_factory:
            return self.client_factory(base)
        import httpx

        from .. import __version__
        from ..sync import _tailnet_ip

        verify = not _tailnet_ip(urlparse(base).hostname or "")
        return httpx.AsyncClient(base_url=base, verify=verify, follow_redirects=False,
                                 timeout=httpx.Timeout(15.0, read=POLL_WAIT + 15),
                                 headers={"User-Agent": f"Aegis/{__version__} (Lokale KI)"})

    def _headers(self) -> tuple[str, dict] | None:
        sync = self.service.core.sync
        row = sync.client() if sync.is_client() else None
        if not row:
            return None
        headers, _ = sync._auth(row)  # noqa: SLF001 – dieselbe Geräte-Anmeldung wie der Abgleich
        return row["url"], headers

    async def report(self) -> dict:
        service = self.service
        probe = await service._probe(service.core.get("ollama_url"))  # noqa: SLF001
        from . import hardware

        info = hardware.cached(service.core)
        fallback = "PC" if info.get("os") == "windows" else "Mac"
        me = await service.self_agent()
        from .. import __version__

        return {"name": (info.get("hostname") or fallback).replace("-", " "), "hardware": info, "ollama": probe["ollama"],
                "models": probe["models"], "running": probe["running"], "busy": service.busy_count("hier"),
                "downloads": [d for d in service.download_list() if d["node"] == "hier"],
                "agent_id": me.get("id", ""), "agent_runs": service.core.get_bool("local_share"), "version": __version__,
                "share": service.core.get_bool("local_share"),
                "node": service.core.sync.node() if service.core.sync.enabled() else ""}

    async def poll_once(self, wait: float = POLL_WAIT) -> dict | None:
        target = self._headers()
        if not target:
            return None
        base, headers = target
        report = await self.report()
        async with self._http(base) as client:
            response = await client.post("/api/lokal/knoten/poll", headers=headers,
                                         json={"report": report, "wait": wait})
        if response.status_code >= 400:
            raise RuntimeError(f"Pi antwortet mit {response.status_code}: {response.text[:200]}")
        self.state.update(connected=True, last_poll=now(), error="")
        data = response.json() or {}
        if isinstance(data.get("verbund"), list):
            fresh = [n for n in data["verbund"] if isinstance(n, dict) and n.get("device_id")]
            if [(n["device_id"], n.get("online"), n.get("models")) for n in fresh] != \
                    [(n["device_id"], n.get("online"), n.get("models")) for n in self.verbund]:
                self.service.forget_nodes()
            self.verbund, self.verbund_at = fresh, time.monotonic()
        job = data.get("job")
        if job:
            task = asyncio.create_task(self.run_job(base, headers, job))
            self._jobs.add(task)
            task.add_done_callback(self._jobs.discard)
        return job

    async def _send(self, base: str, headers: dict, job_id: str, body: dict) -> None:
        async with self._http(base) as client:
            await client.post(f"/api/lokal/knoten/jobs/{job_id}", headers=headers, json=body)

    async def run_job(self, base: str, headers: dict, job: dict) -> None:
        from ..llm.ollama import OllamaChat, keep_alive_value

        self.state["jobs"] += 1
        service = self.service
        kind, model = job.get("kind"), str(job.get("model") or "")
        try:
            if kind in ("chat", "agent", "embed", "rerank", "preload", "measure") and not service.core.get_bool("local_share"):
                raise ValueError(f"{service.device_label()} rechnet nicht für andere Geräte (in den Einstellungen "
                                 "abgeschaltet).")
            if kind == "chat":
                buffer: list[str] = []
                last = time.monotonic()

                async def on_delta(text: str) -> None:
                    nonlocal last
                    buffer.append(text)
                    if time.monotonic() - last >= 0.25:
                        chunk = "".join(buffer)
                        buffer.clear()
                        last = time.monotonic()
                        await self._send(base, headers, job["id"], {"delta": chunk})

                provider = OllamaChat(service.core.get("ollama_url"), transport=service.core.http_transport,
                                      num_ctx=int(job.get("num_ctx") or 16384), think=job.get("think"),
                                      keep_alive=keep_alive_value(service.core))
                service._busy["hier"] = service._busy.get("hier", 0) + 1  # noqa: SLF001 – Auslastung fürs Verteilen
                try:
                    result = await provider.chat(model, unwire_messages(job.get("messages") or []), job.get("tools"),
                                                 on_delta, float(job.get("temperature") or 0.3))
                finally:
                    service._busy["hier"] = max(0, service._busy.get("hier", 1) - 1)  # noqa: SLF001
                if buffer:
                    await self._send(base, headers, job["id"], {"delta": "".join(buffer)})
                await self._send(base, headers, job["id"], {"done": True, "result": result_to_wire(result)})
            elif kind == "agent":
                await self._run_agent(base, headers, job)
            elif kind == "pull":
                await service.start_download("hier", model, label=str(job.get("label") or ""),
                                             as_name=str(job.get("to") or ""))
                await self._send(base, headers, job["id"], {"done": True, "result": {"queued": True}})
            elif kind == "copy":  # eigenes Exemplar (Ollama teilt die Dateien)
                target = str(job.get("to") or "")
                if not target or target == model:
                    raise ValueError("Für die Kopie fehlt der neue Name.")
                await service.client().create_model(target, base=model)
                service.forget_nodes()
                await self._send(base, headers, job["id"], {"done": True, "result": {"copied": target}})
            elif kind == "cancel":
                await service.cancel_download("hier", model)
                await self._send(base, headers, job["id"], {"done": True, "result": {"cancelled": True}})
            elif kind == "delete":
                await service.client().delete(model)
                service.forget_nodes()
                await self._send(base, headers, job["id"], {"done": True, "result": {"deleted": model}})
            elif kind == "preload":  # Modell schon vor der ersten Frage in den (Grafik-)Speicher holen
                seconds = await service.client().preload(model, int(job.get("num_ctx") or 16384),
                                                         keep_alive_value(service.core))
                await self._send(base, headers, job["id"], {"done": True, "result": {"seconds": seconds}})
            elif kind == "embed":  # Vektoren für eine lokale Wissensdatenbank (Text bleibt im eigenen Netz)
                vectors = await service.client().embed(model, [str(t) for t in (job.get("texts") or [])][:64],
                                                       keep_alive_value(service.core))
                await self._send(base, headers, job["id"], {"done": True, "result": {"vectors": vectors}})
            elif kind == "rerank":
                scores = await service.client().rerank(model, str(job.get("query") or ""),
                                                       [str(t) for t in (job.get("texts") or [])][:32],
                                                       keep_alive_value(service.core))
                await self._send(base, headers, job["id"], {"done": True, "result": {"scores": scores}})
            elif kind == "measure":
                measured = await service.client().measure(model, num_ctx=service.core.get_int("local_context", 16384))
                await self._send(base, headers, job["id"], {"done": True, "result": measured})
            elif kind == "ft_adapter":  # Trainings angleichen: Adapter eines hier trainierten Modells stückweise abgeben
                piece = await service.core.finetune.adapter_piece(str(job.get("job") or ""), str(job.get("file") or ""),
                                                                  int(job.get("offset") or 0),
                                                                  whole=bool(job.get("paket")))
                await self._send(base, headers, job["id"], {"done": True, "result": piece})
            else:
                await self._send(base, headers, job["id"], {"error": f"Unbekannter Auftrag {kind}"})
        except Exception as exc:  # noqa: BLE001 – Fehler gehen als Meldung an den Pi
            log.info("Auftrag vom Pi fehlgeschlagen: %s", exc)
            try:
                await self._send(base, headers, job["id"], {"error": str(exc) or exc.__class__.__name__})
            except Exception:  # noqa: BLE001
                pass

    async def _run_agent(self, base: str, headers: dict, job: dict) -> None:
        """Ganzer Chat-Lauf für ein anderes Gerät: hier rechnen, mit den Datenbanken dieses Geräts, nur Ereignisse und
        Antwort zurückschicken. Gespeichert wird das Gespräch auf dem Gerät, das gefragt hat (der Abgleich bringt es
        hierher) – hier entsteht kein zweites."""
        from ..agent.runner import run_remote_turn

        pending: list[dict] = []
        last = time.monotonic()

        async def flush() -> None:
            nonlocal last
            if pending:
                batch = list(pending)
                pending.clear()
                last = time.monotonic()
                for event in batch:
                    await self._send(base, headers, job["id"], {"event": event})

        async def on_event(event: dict) -> None:
            if event.get("type") == "delta" and pending and pending[-1].get("type") == "delta":
                pending[-1] = {"type": "delta", "text": pending[-1]["text"] + event["text"]}  # Text bündeln
            else:
                pending.append(event)
            if event.get("type") != "delta" or time.monotonic() - last >= 0.25:
                await flush()

        self.service._busy["hier"] = self.service._busy.get("hier", 0) + 1  # noqa: SLF001
        try:
            result = await run_remote_turn(self.service.core, job, on_event)
        finally:
            self.service._busy["hier"] = max(0, self.service._busy.get("hier", 1) - 1)  # noqa: SLF001
        await flush()
        await self._send(base, headers, job["id"], {"done": True, "result": result})

    # --- Aufträge an andere Geräte (über den Pi) ------------------------------------------------------------------
    async def relay(self, device_id: str, job: dict, on_delta=None, on_event=None, timeout: float = JOB_SECONDS) -> Any:
        """Einem anderen Gerät am Pi einen Auftrag geben; Antwort kommt als Strom (Zeilen mit JSON)."""
        import json

        import httpx

        target = self._headers()
        if not target:
            raise LLMError("Dieses Gerät ist mit keinem Pi gekoppelt.")
        base, headers = target
        result: Any = None
        try:
            async with self._http(base) as client:
                async with client.stream("POST", "/api/lokal/knoten/auftrag", headers=headers,
                                         json={"device_id": device_id, "job": job},
                                         timeout=httpx.Timeout(15.0, read=timeout)) as response:
                    if response.status_code >= 400:
                        text = (await response.aread()).decode("utf-8", "replace")
                        try:
                            text = json.loads(text).get("detail") or text
                        except ValueError:
                            pass
                        raise LLMError(str(text)[:300])
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        item = json.loads(line)
                        if item.get("delta") and on_delta:
                            await on_delta(str(item["delta"]))
                        elif isinstance(item.get("event"), dict) and on_event:
                            await on_event(item["event"])
                        elif item.get("error"):
                            raise LLMError(str(item["error"])[:300])
                        elif item.get("done"):
                            result = item.get("result")
        except httpx.HTTPError as exc:
            raise LLMError(f"Der Pi ist nicht erreichbar ({exc.__class__.__name__}).") from exc
        if result is None:
            raise LLMError("Die Verbindung über den Pi ist abgebrochen, bevor die Antwort kam.")
        return result

    async def loop(self) -> None:
        """Solange die App läuft und mit dem Pi gekoppelt ist: beim Pi melden (Modelle, Trainings, Aufträge). Rechenzeit
        für andere Geräte gibt es nur mit „rechnet für iPhone und Pi“ (seit 0.68.0 meldet sich das Gerät trotzdem)."""
        pause = 0.0
        while True:
            try:
                core = self.service.core
                # Auch ein PC, der zugleich KI-Rechner ist, meldet sich: So sehen ihn alle Geräte, und er nimmt ganze
                # Chat-Läufe an. Doppelt erscheint er nicht – die Liste führt beide über die Kennung zusammen.
                if not core.sync.is_client():
                    self.state["connected"] = False
                    await asyncio.sleep(10)
                    continue
                busy = any(d.get("status") == "laedt" for d in self.service.download_list() if d["node"] == "hier")
                await self.poll_once(wait=0 if busy else POLL_WAIT)
                pause = 0.0
                if busy:
                    await asyncio.sleep(1.5)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 – Pi nicht erreichbar: später wieder versuchen
                self.state.update(connected=False, error=str(exc)[:200])
                pause = min(max(pause * 2, 5.0), 120.0)
                await asyncio.sleep(pause)
