"""Modelle angleichen: Jedes Gerät hat dieselben lokalen Modelle (2026-12-01).

„Wenn ich ein neues Modell kopiere oder auch ein neues herunterlade, muss das auf den anderen Geräten zum Download
angeboten werden, damit alle Geräte immer dieselben Modelle haben.“

Jedes Gerät (Mac, PC, Pi) kümmert sich um sich selbst: Es vergleicht sein Ollama mit dem, was die anderen Geräte haben
(Rechner-Verbund über den Pi, gekoppelte KI-Rechner) und was im abgeglichenen Register steht, und holt Fehlendes:

- **Katalog-/Ollama-Modelle** lädt es selbst (``ollama pull``).
- **Eigene Exemplare ohne Training** (z. B. „Vera“ aus qwen3:8b) legt es aus dem Basismodell an – liegt das Basismodell
  nicht da, lädt es dieses und behält nur das Exemplar (wie beim Laden mit eigenem Namen).
- **Trainierte Modelle** bringt das Feintuning auf alle Geräte (``FinetuneService`` → „Trainings angleichen“), weil
  dafür der Adapter des Trainings reisen muss.

Einstellung ``local_mirror`` (gilt je Gerät): ``auto`` holt im Hintergrund, ``fragen`` bietet nur an (Lokale KI, Chat,
Telegram), ``aus`` schaltet es ab. Modelle, die auf diesem Gerät nicht in den Speicher passen oder für die der
Plattenplatz fehlt, werden nie von selbst geladen – nur angeboten, mit Grund.

Gelöscht wird nicht automatisch. Wer ein Modell über Ægis löscht, trägt es in ``local_mirror_removed`` ein (gleicht sich
ab): Kein Gerät holt es danach von selbst zurück. Wer es später wieder lädt oder kopiert, nimmt den Eintrag zurück.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import TYPE_CHECKING, Any

from ..db import now
from . import catalog, models

if TYPE_CHECKING:  # pragma: no cover
    from .service import LocalAI

log = logging.getLogger("aegis.localai.angleich")

MODES = ("auto", "fragen", "aus")
EVERY = 60.0              # so oft schaut jedes Gerät nach
FIRST_DELAY = 45.0        # nach dem Start erst die Rechner kennenlernen
RETRY_SECONDS = 6 * 3600  # fehlgeschlagenes Laden erst nach 6 Stunden wieder versuchen
SPARE_DISK_GB = 5.0       # so viel Platz bleibt mindestens frei


def mode(core: Any) -> str:
    value = (core.get("local_mirror") or "auto").strip().lower()
    return value if value in MODES else "auto"


def removed(core: Any) -> dict[str, float]:
    try:
        data = json.loads(core.get("local_mirror_removed") or "{}")
    except (ValueError, TypeError):
        return {}
    return {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float))} if isinstance(data, dict) else {}


def note_removed(core: Any, name: str) -> None:
    """Über Ægis gelöscht: kein Gerät holt es von selbst zurück."""
    if not name:
        return
    data = removed(core)
    data[name] = now()
    try:
        core.set("local_mirror_removed", json.dumps(dict(list(data.items())[-200:])))
    except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
        pass


def note_wanted(core: Any, name: str) -> None:
    """Wieder geladen oder kopiert: das Modell gehört wieder auf alle Geräte."""
    data = removed(core)
    if name in data:
        data.pop(name)
        try:
            core.set("local_mirror_removed", json.dumps(data))
        except Exception:  # noqa: BLE001
            pass


def _same(a: str, b: str) -> bool:
    return a.removesuffix(":latest") == b.removesuffix(":latest")


class Angleich:
    """Hängt an :class:`LocalAI` (``service.angleich``)."""

    def __init__(self, service: "LocalAI"):
        self.service = service
        self.core = service.core
        self.state: dict[str, Any] = {"checked_at": None, "missing": [], "loading": [], "error": ""}
        self._failed: dict[str, float] = {}   # Modell → Zeitpunkt des letzten Fehlschlags (nur im Speicher)
        self._lock = asyncio.Lock()

    # --- Was fehlt hier? ---------------------------------------------------------------------------------------
    async def plan(self, fresh: bool = False) -> dict:
        """Was die anderen Geräte haben und hier fehlt – mit Art (laden/exemplar/trainiert) und ob es hierher passt."""
        service = self.service
        nodes = await service.nodes(fresh=fresh)
        here = next((n for n in nodes if n["id"] == "hier"), None)
        others = [n for n in nodes if n["id"] != "hier" and not n.get("hidden")]
        mine = {m["name"] for m in (here or {}).get("models") or []}
        gone = removed(self.core)
        registry = models.all_models(self.core)
        seen: dict[str, dict] = {}
        for node in others:
            for m in node.get("models") or []:
                item = seen.setdefault(m["name"], {"name": m["name"], "size": int(m.get("size") or 0),
                                                   "digest": str(m.get("digest") or ""),
                                                   "details": m.get("details") or {}, "on": []})
                if node["name"] not in item["on"]:
                    item["on"].append(node["name"])
        # Im Register (gleicht sich ab), auch wenn das Gerät, das es hat, gerade aus ist
        for name, entry in registry.items():
            if name in seen or entry.get("source") not in ("katalog", "kopie"):
                continue
            meta = entry.get("meta") or {}
            if entry.get("source") == "kopie" and not meta.get("copy_of"):
                continue
            seen[name] = {"name": name, "size": 0, "digest": "", "details": {}, "on": []}
        hw = (here or {}).get("hardware") or {}
        missing = []
        for name, item in sorted(seen.items()):
            if any(_same(name, m) for m in mine) or name in gone:
                continue
            missing.append(self._classify(item, registry.get(name), hw, mine))
        return {"mode": mode(self.core), "ollama": bool(here and here.get("online")),
                "device": (here or {}).get("name") or service.device_label(), "missing": missing,
                "removed": sorted(gone)}

    def _classify(self, item: dict, entry: dict | None, hw: dict, mine: set[str]) -> dict:
        name = item["name"]
        info = models.lineage(self.core, name, item["digest"], item["details"])
        meta = (entry or {}).get("meta") or {}
        label = models.display(self.core, name)
        out = {"name": name, "label": label, "on": item["on"], "size": item["size"], "kind": "laden", "base": "",
               "fits": True, "reason": "", "auto": True}
        copy_of = meta.get("copy_of") or ""
        origin = info["origin"] if info["origin"] and info["origin"] != name else copy_of
        if info["trained"]:
            # Kommt samt Training über das Feintuning (Adapter vom Gerät, das trainiert hat) – im Modus „auto“ von
            # selbst, sonst mit „Holen“
            out.update(kind="trainiert", base=origin, auto=False, datasets=info["datasets"],
                       reason=(f"Trainiert mit {', '.join(info['datasets'])} – " if info["datasets"] else "Trainiert – ")
                       + "kommt samt Training auf dieses Gerät.")
        elif (entry or {}).get("source") == "kopie" or (copy_of and name not in catalog.BY_TAG):
            out.update(kind="exemplar", base=origin)
            if not origin:
                out.update(auto=False, reason="Das Basismodell dieses Exemplars ist unbekannt.")
                return out
        spec = models.spec(self.core, out["base"] or name)
        size_gb = (spec.size_gb if spec else item["size"] / 1024 ** 3) or 0.0
        if out["kind"] == "exemplar" and any(_same(out["base"], m) for m in mine):
            size_gb = 0.0  # Basismodell liegt schon hier: das Exemplar kostet keinen Platz
        if spec and hw.get("ram_gb"):
            fit = catalog.assess(spec, hw)
            if not fit["fits"]:
                out.update(fits=False, auto=False, reason=f"Passt nicht in den Speicher dieses Geräts "
                                                          f"(braucht ~{fit['need_gb']:g} GB).")
        free = float(hw.get("disk_free_gb") or 0)
        if out["fits"] and free and size_gb and size_gb > free - SPARE_DISK_GB:
            out.update(fits=False, auto=False, reason=f"Zu wenig freier Speicherplatz ({free:g} GB frei, "
                                                      f"{size_gb:.1f} GB nötig).")
        if out["auto"] and name in self._failed and time.time() - self._failed[name] < RETRY_SECONDS:
            out.update(auto=False, reason="Laden ist vorhin fehlgeschlagen – Ægis versucht es später wieder.")
        return out

    # --- Holen ----------------------------------------------------------------------------------------------
    async def fetch(self, name: str, user: dict | None = None) -> dict:
        """Ein fehlendes Modell auf dieses Gerät holen (Knopf „Holen“, Chat, Telegram – oder im Hintergrund)."""
        plan = await self.plan(fresh=True)
        item = next((m for m in plan["missing"] if _same(m["name"], name)), None)
        if item is None:
            return {"model": name, "status": "schon_da"}
        return await self._fetch(item, user)

    async def _fetch(self, item: dict, user: dict | None) -> dict:
        service = self.service
        name = item["name"]
        if item["kind"] == "trainiert":
            finetune = getattr(self.core, "finetune", None)
            if finetune is None:
                raise ValueError("Trainierte Modelle bringt das Feintuning – es ist auf diesem Gerät aus.")
            task = asyncio.get_running_loop().create_task(finetune.sync_trainings(force=True, only=name))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self.core.audit("lokal_angleichen", f"{name} auf {service.device_label()} (Training übernehmen)", user)
            return {"model": name, "label": item["label"], "status": "laedt", "kind": "trainiert"}
        try:
            if item["kind"] == "exemplar":
                here = await service.node("hier")
                base = next((m for m in here["model_names"] if _same(item["base"], m)), "")
                if base:
                    await service.client_for(here).create_model(name, base=base)
                    models.register_model(self.core, name, "kopie", label=item["label"],
                                          base=item["base"], meta={"copy_of": item["base"]})
                    service.forget_nodes()
                    service.note_name(name)
                    status = "fertig"
                else:
                    await service.start_download("hier", item["base"], user, label=item["label"], as_name=name)
                    status = "laedt"
            else:
                await service.start_download("hier", name, user)
                status = "laedt"
        except Exception:  # noqa: BLE001 – Fehler merken, später wieder versuchen
            self._failed[name] = time.time()
            raise
        self._failed.pop(name, None)
        self.core.audit("lokal_angleichen", f"{name} auf {service.device_label()} ({item['kind']})", user)
        return {"model": name, "label": item["label"], "status": status, "kind": item["kind"]}

    async def fetch_all(self, user: dict | None = None, only_auto: bool = False) -> dict:
        plan = await self.plan(fresh=True)
        started, skipped = [], []
        for item in plan["missing"]:
            if (only_auto and not item["auto"]) or not item["fits"]:
                skipped.append({"model": item["name"], "label": item["label"], "reason": item["reason"]})
                continue
            try:
                started.append(await self._fetch(item, user))
            except Exception as exc:  # noqa: BLE001
                skipped.append({"model": item["name"], "label": item["label"], "reason": str(exc)[:200]})
        return {"started": started, "skipped": skipped}

    # --- Im Hintergrund ----------------------------------------------------------------------------------------
    async def tick(self) -> dict | None:
        if mode(self.core) == "aus":
            self.state.update(checked_at=now(), missing=[], error="")
            return None
        if self._lock.locked():
            return None
        async with self._lock:
            plan = await self.plan()
            if not plan["ollama"]:
                self.state.update(checked_at=now(), missing=plan["missing"], error="Ollama läuft hier nicht.")
                return plan
            loading = {d.get("as_name") or d.get("model") for d in self.service.download_list()
                       if d.get("node") == "hier" and d.get("status") == "laedt"}
            if mode(self.core) == "auto" and not loading:  # eins nach dem anderen – nie mehrere große Downloads
                item = next((m for m in plan["missing"] if m["auto"]), None)
                if item:
                    try:
                        await self._fetch(item, None)
                        log.info("Modelle angleichen: %s wird auf %s geholt", item["name"], plan["device"])
                    except Exception as exc:  # noqa: BLE001
                        log.info("Modelle angleichen: %s nicht geholt: %s", item["name"], exc)
            self.state.update(checked_at=now(), missing=plan["missing"], error="",
                              loading=sorted(n for n in loading if n))
            return plan

    async def loop(self) -> None:
        await asyncio.sleep(FIRST_DELAY)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 – darf nie etwas anderes aufhalten
                self.state["error"] = str(exc)[:200]
                log.info("Modelle angleichen: %s", exc)
            await asyncio.sleep(EVERY)

    def status(self) -> dict:
        return {"mode": mode(self.core), **self.state}


def text(plan: dict) -> str:
    """Kurzfassung für Chat und Telegram."""
    missing = plan.get("missing") or []
    labels = {"auto": "holt fehlende Modelle im Hintergrund", "fragen": "bietet fehlende Modelle nur an",
              "aus": "gleicht Modelle nicht an"}
    head = f"{plan.get('device') or 'Dieses Gerät'} {labels.get(plan.get('mode', 'auto'))}."
    if not missing:
        return head + " Es fehlt nichts – hier liegen dieselben Modelle wie auf den anderen Geräten."
    lines = [head, "Fehlt hier:"]
    for m in missing:
        where = f" (auf {', '.join(m['on'])})" if m.get("on") else ""
        note = f" – {m['reason']}" if m.get("reason") else ""
        lines.append(f"• {m['label']}{where}{note}")
    return "\n".join(lines)
