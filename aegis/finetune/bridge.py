"""Verbindung zum Lokal-Modus (``aegis/localai``): Hardware, Ollama und Modellregister.

Der Lokal-Modus gehört einem eigenen Teil von Ægis. Feintuning nutzt nur diese vier Stellen:
``localai.hardware.cached``, ``localai.ollama.OllamaClient`` sowie ``localai.models.register_model`` /
``remove_model``. Fehlt das Paket (ältere Version), fällt die Hardware-Erkennung auf eine kleine eigene Variante
zurück und das Bereitstellen in Ollama meldet verständlich, was fehlt.
"""
from __future__ import annotations

import asyncio
import os
import platform
import shutil
import subprocess
import sys
from typing import Any


class BridgeError(Exception):
    pass


def _localai(name: str) -> Any:
    try:
        module = __import__(f"aegis.localai.{name}", fromlist=[name])
    except ImportError:
        return None
    return module


def _sysctl(key: str) -> str:
    if sys.platform != "darwin" or not shutil.which("sysctl"):
        return ""
    try:
        return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _fallback_scan() -> dict:
    machine = platform.machine().lower()
    apple = sys.platform == "darwin" and machine in ("arm64", "aarch64")
    try:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (ValueError, OSError, AttributeError):
        ram = 0.0
    chip = _sysctl("machdep.cpu.brand_string") or platform.processor() or machine
    gpus: list[dict] = []
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5).stdout
            for line in out.splitlines():
                name, _, mem = line.partition(",")
                if name.strip():
                    gpus.append({"name": name.strip(), "vendor": "NVIDIA", "vram_gb": round(float(mem or 0) / 1024, 1)})
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    vram = max((g["vram_gb"] for g in gpus), default=0.0)
    if apple:
        vram = ram * (0.75 if ram > 36 else 0.66)
    return {"os": platform.system(), "machine": machine, "chip": chip, "apple_silicon": apple,
            "cores": os.cpu_count() or 0, "ram_gb": round(ram, 1), "unified_memory": apple, "gpus": gpus,
            "vram_gb": round(vram, 1), "bandwidth_gbs": 0, "disk_free_gb": round(shutil.disk_usage(os.path.expanduser("~")).free / 1024 ** 3, 1)}


def hardware(core: Any) -> dict:
    override = getattr(getattr(core, "finetune", None), "hardware_override", None)
    if override:
        return dict(override)
    module = _localai("hardware")
    if module is not None:
        try:
            return dict(module.cached(core))
        except Exception:  # noqa: BLE001 – Scanner-Fehler dürfen das Feintuning nicht blockieren
            pass
    return _fallback_scan()


def ollama(core: Any) -> Any:
    override = getattr(getattr(core, "finetune", None), "ollama_override", None)
    if override is not None:
        return override
    service = _localai("service")
    if service is not None:  # Client mit der Ollama-Adresse aus den Einstellungen (Setting „ollama_url“)
        return service.local_ai(core).client()
    module = _localai("ollama")
    if module is None:
        raise BridgeError("Der Lokal-Modus (Ollama) ist in dieser Ægis-Version noch nicht enthalten.")
    return module.OllamaClient(core.get("ollama_url") or None, transport=getattr(core, "http_transport", None))


async def inventory(core: Any) -> list[tuple[str, str]]:
    """Alle Ollama-Modelle, die Ægis kennt, mit Rechnername: dieser Rechner, weitere Rechner und – auf dem Pi – der
    gekoppelte Mac. Fehler (Ollama aus, Lokal-Modus fehlt) ergeben eine leere Liste, nie einen Abbruch."""
    override = getattr(getattr(core, "finetune", None), "ollama_override", None)
    try:
        if override is not None:
            return [(m["name"], "dieser Rechner") for m in await override.tags()]
        service = _localai("service")
        if service is None:
            return []
        nodes = await asyncio.wait_for(service.local_ai(core).nodes(), timeout=6)
        return [(name, node.get("name") or "") for node in nodes for name in node.get("model_names", [])]
    except Exception:  # noqa: BLE001 – die Modellauswahl soll auch ohne Ollama funktionieren
        return []


def register_model(core: Any, name: str, label: str, base: str, meta: dict, source: str = "feintuning") -> Any:
    module = _localai("models")
    if module is None:
        return None
    return module.register_model(core, name, source=source, label=label, base=base, meta=meta)


def remove_model(core: Any, name: str) -> Any:
    module = _localai("models")
    override = getattr(getattr(core, "finetune", None), "ollama_override", None)
    if module is not None and override is None:
        return module.remove_model(core, name)
    if module is not None:  # nachgestelltes Ollama (Tests): dort löschen, Registereintrag vergessen
        module.forget(core, name)
    return ollama(core).delete(name)  # kann ein awaitable sein – der Aufrufer wartet darauf
