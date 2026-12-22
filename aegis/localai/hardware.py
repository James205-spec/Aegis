"""Hardware-Scanner: Was steckt in diesem Rechner, und wie viel davon kann ein Sprachmodell nutzen?

Nur Standardbibliothek: Ægis liefert genau diese Datei auch als Scanner für andere Rechner aus
(``GET /api/lokal/scanner/<code>``). Dort läuft sie mit ``python3`` und schickt das Ergebnis an Ægis zurück.

Für die Tempo-Schätzung zählt vor allem die Speicherbandbreite: Ein Sprachmodell liest für jedes erzeugte Wort
(Token) einmal alle aktiven Gewichte aus dem Speicher. Darum führt der Scanner Tabellen mit den Bandbreiten der
Apple-Chips und gängiger Grafikkarten.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time

# Apple Silicon: Speicherbandbreite in GB/s (Herstellerangaben). Für Max-Chips mit weniger GPU-Kernen gilt der
# zweite Wert (Teilaktivierung, z. B. M3 Max mit 30 statt 40 Kernen).
APPLE_BANDWIDTH = {
    "M1": 68, "M1 Pro": 200, "M1 Max": 400, "M1 Ultra": 800,
    "M2": 100, "M2 Pro": 200, "M2 Max": 400, "M2 Ultra": 800,
    "M3": 100, "M3 Pro": 150, "M3 Max": (400, 300), "M3 Ultra": 819,
    "M4": 120, "M4 Pro": 273, "M4 Max": (546, 410), "M4 Ultra": 1092,
    "M5": 153, "M5 Pro": 307, "M5 Max": (614, 460),
}
_APPLE_FULL_GPU = {"M3 Max": 40, "M4 Max": 40, "M5 Max": 40}

# Grafikkarten (NVIDIA/AMD): Bandbreite in GB/s; Schlüssel ohne Herstellernamen, klein geschrieben.
GPU_BANDWIDTH = {
    "rtx 5090": 1792, "rtx 5080": 960, "rtx 5070 ti": 896, "rtx 5070": 672, "rtx 5060 ti": 448, "rtx 5060": 448,
    "rtx 4090": 1008, "rtx 4080 super": 736, "rtx 4080": 717, "rtx 4070 ti super": 672, "rtx 4070 ti": 504,
    "rtx 4070 super": 504, "rtx 4070": 504, "rtx 4060 ti": 288, "rtx 4060": 272,
    "rtx 3090 ti": 1008, "rtx 3090": 936, "rtx 3080 ti": 912, "rtx 3080": 760, "rtx 3070 ti": 608, "rtx 3070": 448,
    "rtx 3060 ti": 448, "rtx 3060": 360, "rtx 2080 ti": 616, "rtx 2080": 448, "rtx 2070": 448, "rtx 2060": 336,
    "rtx a6000": 768, "rtx 6000 ada": 960, "a100": 1555, "h100": 3350, "l40s": 864, "l4": 300, "t4": 320,
    "rx 7900 xtx": 960, "rx 7900 xt": 800, "rx 7800 xt": 624, "rx 7600": 288, "rx 6900 xt": 512, "rx 6800": 512,
}


def _run(*args: str, timeout: float = 6.0) -> str:
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False,
                             creationflags=0x08000000 if os.name == "nt" else 0)  # Windows: kein Konsolenfenster
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _gb(value: float) -> float:
    return round(value / 1024 ** 3, 1)


def apple_chip(brand: str) -> str:
    """„Apple M3 Pro“ → „M3 Pro“ (leer, wenn es kein Apple-Chip ist)."""
    match = re.search(r"\b(M\d+)(?:\s+(Pro|Max|Ultra))?\b", brand or "")
    return f"{match.group(1)} {match.group(2)}".strip() if match and match.group(2) else (match.group(1) if match else "")


def apple_bandwidth(chip: str, gpu_cores: int = 0) -> float:
    value = APPLE_BANDWIDTH.get(chip)
    if isinstance(value, tuple):
        full = _APPLE_FULL_GPU.get(chip, 40)
        return float(value[0] if not gpu_cores or gpu_cores >= full else value[1])
    if value:
        return float(value)
    generation = re.match(r"M(\d+)", chip or "")
    return 100.0 + 15 * (int(generation.group(1)) - 2) if generation else 100.0  # unbekannter, neuerer Chip


def gpu_bandwidth(name: str, vram_gb: float = 0) -> float:
    low = (name or "").lower()
    for key in sorted(GPU_BANDWIDTH, key=len, reverse=True):
        if key in low:
            return float(GPU_BANDWIDTH[key])
    # Unbekannte Karte: grob nach Speichergröße
    return 250.0 if vram_gb < 10 else 450.0 if vram_gb < 20 else 800.0


def apple_gpu_share(ram_gb: float) -> float:
    """macOS gibt der Grafik standardmäßig rund zwei Drittel (bis 36 GB) bzw. drei Viertel des Arbeitsspeichers frei."""
    return round(ram_gb * (0.67 if ram_gb <= 36 else 0.75), 1)


# --- Betriebssysteme ------------------------------------------------------------------------------------------
def _scan_mac(info: dict) -> None:
    brand = _run("sysctl", "-n", "machdep.cpu.brand_string")
    mem = _run("sysctl", "-n", "hw.memsize")
    info["cpu"] = brand or platform.processor() or "Mac"
    info["model_id"] = _run("sysctl", "-n", "hw.model")
    info["cores"] = int(_run("sysctl", "-n", "hw.ncpu") or os.cpu_count() or 0)
    info["ram_gb"] = _gb(int(mem)) if mem.isdigit() else 0.0
    info["os_version"] = "macOS " + (platform.mac_ver()[0] or "")
    chip = apple_chip(brand)
    gpu_cores = 0
    raw = _run("system_profiler", "SPDisplaysDataType", "-json", timeout=10)
    if raw:
        try:
            for item in json.loads(raw).get("SPDisplaysDataType", []):
                cores = str(item.get("sppci_cores") or "")
                gpu_cores = int(cores) if cores.isdigit() else gpu_cores
        except ValueError:
            pass
    if chip:
        info.update(chip=chip, apple_silicon=True, unified_memory=True, gpu_cores=gpu_cores,
                    bandwidth_gbs=apple_bandwidth(chip, gpu_cores), accelerator="metal")
        info["gpus"] = [{"name": f"Apple {chip} ({gpu_cores} GPU-Kerne)" if gpu_cores else f"Apple {chip}",
                         "vendor": "apple", "vram_gb": apple_gpu_share(info["ram_gb"])}]
    else:  # Intel-Mac: Modelle laufen auf dem Prozessor
        info.update(chip=brand or "Intel", bandwidth_gbs=35.0, accelerator="cpu")


def _nvidia(info: dict) -> None:
    raw = _run("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits")
    for line in raw.splitlines():
        name, _, mem = line.partition(",")
        if name.strip():
            vram = round(float(mem.strip() or 0) / 1024, 1)
            info["gpus"].append({"name": name.strip(), "vendor": "nvidia", "vram_gb": vram,
                                 "bandwidth_gbs": gpu_bandwidth(name, vram)})


def _amd(info: dict) -> None:
    raw = _run("rocm-smi", "--showproductname", "--showmeminfo", "vram", "--json")
    if not raw:
        return
    try:
        data = json.loads(raw)
    except ValueError:
        return
    for card in data.values():
        if not isinstance(card, dict):
            continue
        name = card.get("Card Series") or card.get("Card series") or "AMD-Grafikkarte"
        total = card.get("VRAM Total Memory (B)") or 0
        vram = _gb(int(total)) if str(total).isdigit() else 0.0
        info["gpus"].append({"name": name, "vendor": "amd", "vram_gb": vram, "bandwidth_gbs": gpu_bandwidth(name, vram)})


def _scan_linux(info: dict) -> None:
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    info["ram_gb"] = round(int(line.split()[1]) / 1024 ** 2, 1)
                    break
    except OSError:
        pass
    cpu = ""
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            for line in handle:
                if line.lower().startswith(("model name", "hardware")) and ":" in line:
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    board = ""
    try:
        with open("/proc/device-tree/model", encoding="utf-8", errors="ignore") as handle:
            board = handle.read().strip("\x00 \n")
    except OSError:
        pass
    info["cpu"] = cpu or board or platform.processor() or platform.machine()
    info["cores"] = os.cpu_count() or 0
    try:
        release = dict(line.rstrip().split("=", 1) for line in open("/etc/os-release", encoding="utf-8") if "=" in line)
        info["os_version"] = release.get("PRETTY_NAME", "Linux").strip('"')
    except OSError:
        info["os_version"] = "Linux"
    if board.startswith("Raspberry Pi"):
        info["chip"] = board
        info["board"] = board
        info["bandwidth_gbs"] = 17.0 if " 5 " in f" {board} " or "Pi 5" in board else 8.0
    else:
        info["chip"] = cpu or platform.machine()
        ddr5 = "ddr5" in _run("sh", "-c", "cat /sys/devices/system/edac/mc/mc*/dimm*/dimm_mem_type 2>/dev/null").lower()
        info["bandwidth_gbs"] = 70.0 if ddr5 else 45.0
    _nvidia(info)
    _amd(info)


def _scan_windows(info: dict) -> None:
    try:
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = Status()
        status.dwLength = ctypes.sizeof(Status)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
        info["ram_gb"] = _gb(status.ullTotalPhys)
    except Exception:  # noqa: BLE001
        pass
    info["cpu"] = _windows_cpu() or platform.processor() or "PC"
    info["chip"] = info["cpu"]
    info["cores"] = os.cpu_count() or 0
    info["os_version"] = f"Windows {_windows_release()}"
    info["bandwidth_gbs"] = 55.0
    _nvidia(info)
    if not info["gpus"]:  # AMD (und NVIDIA ohne nvidia-smi): Name und Grafikspeicher aus der Registry
        info["gpus"].extend(_windows_gpus())


def _windows_cpu() -> str:
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return " ".join(str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).split())
    except Exception:  # noqa: BLE001
        return ""


def _windows_release() -> str:
    """„11“ statt „10“: Windows 11 meldet sich als 10 mit Build ab 22000."""
    release = platform.release()
    try:
        if release == "10" and int(platform.version().split(".")[2]) >= 22000:
            return "11"
    except (IndexError, ValueError):
        pass
    return release


def windows_gpu_entry(name: str, memory: int) -> dict | None:
    """Ein Eintrag aus der Registry → Grafikkarte (nur NVIDIA/AMD; Intel-Grafik rechnet für Ollama nicht mit)."""
    low = (name or "").lower()
    vendor = "nvidia" if re.search(r"nvidia|geforce|rtx|quadro|tesla", low) else \
        "amd" if re.search(r"\bamd\b|radeon|\brx\b", low) else ""
    if not vendor:
        return None
    vram = _gb(memory) if memory else 0.0
    return {"name": " ".join(name.split()), "vendor": vendor, "vram_gb": vram, "bandwidth_gbs": gpu_bandwidth(name, vram)}


def _windows_gpus() -> list[dict]:
    out: list[dict] = []
    try:
        import winreg  # type: ignore[import-not-found]

        root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as cls:
            for index in range(64):
                try:
                    sub = winreg.EnumKey(cls, index)
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(cls, sub) as key:
                        name = str(winreg.QueryValueEx(key, "DriverDesc")[0])
                        try:
                            memory = int(winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0])
                        except OSError:
                            raw = winreg.QueryValueEx(key, "HardwareInformation.MemorySize")[0]
                            memory = int.from_bytes(raw, "little") if isinstance(raw, bytes) else int(raw)
                except (OSError, ValueError):
                    continue
                entry = windows_gpu_entry(name, memory)
                if entry and entry["name"] not in {g["name"] for g in out}:
                    out.append(entry)
    except Exception:  # noqa: BLE001 – ein Scanner darf nie abstürzen
        pass
    return out


def scan(disk_path: str | None = None) -> dict:
    """Hardware dieses Rechners. Schlüssel siehe unten; fehlende Angaben bleiben 0 bzw. leer."""
    system = platform.system()
    info: dict = {
        "os": {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(system, system.lower()),
        "os_version": "", "machine": platform.machine(), "hostname": platform.node().split(".")[0],
        "cpu": "", "chip": "", "model_id": "", "cores": 0, "ram_gb": 0.0,
        "apple_silicon": False, "unified_memory": False, "gpu_cores": 0, "gpus": [],
        "accelerator": "cpu", "bandwidth_gbs": 40.0, "vram_gb": 0.0, "disk_free_gb": 0.0,
        "scanned_at": time.time(), "source": "scanner",
    }
    try:
        if system == "Darwin":
            _scan_mac(info)
        elif system == "Linux":
            _scan_linux(info)
        elif system == "Windows":
            _scan_windows(info)
    except Exception as exc:  # noqa: BLE001 – ein Scanner darf nie abstürzen
        info["error"] = f"{exc.__class__.__name__}: {exc}"[:200]
    try:
        info["disk_free_gb"] = _gb(shutil.disk_usage(disk_path or os.path.expanduser("~")).free)
    except OSError:
        pass
    return finish(info)


_CACHE: dict = {}


def cached(core=None, refresh: bool = False, max_age: float = 600.0) -> dict:
    """Scan dieses Rechners, höchstens alle zehn Minuten neu (system_profiler braucht etwa eine Sekunde).

    ``AEGIS_HARDWARE_FIXTURE`` (Pfad zu einer JSON-Datei) ersetzt den Scan – für Tests und Bildschirmfotos."""
    fixture = os.environ.get("AEGIS_HARDWARE_FIXTURE")
    if fixture:
        with open(fixture, encoding="utf-8") as handle:
            return finish({**json.load(handle), "scanned_at": _CACHE.setdefault("fixture_at", time.time())})
    hit = _CACHE.get("scan")
    if hit and not refresh and time.time() - hit["scanned_at"] < max_age:
        return hit
    disk = str(core.config.data_dir) if core is not None and getattr(core, "config", None) else None
    _CACHE["scan"] = scan(disk)
    return _CACHE["scan"]


def finish(info: dict) -> dict:
    """Ergänzt abgeleitete Werte: größter Grafikspeicher, Beschleuniger, Bandbreite der stärksten Grafikkarte."""
    gpus = [g for g in info.get("gpus") or [] if isinstance(g, dict)]
    info["gpus"] = gpus
    discrete = [g for g in gpus if g.get("vendor") in ("nvidia", "amd")]
    if info.get("apple_silicon"):
        info["vram_gb"] = apple_gpu_share(float(info.get("ram_gb") or 0))
        info["accelerator"] = "metal"
    elif discrete:
        best = max(discrete, key=lambda g: g.get("vram_gb") or 0)
        info["vram_gb"] = float(best.get("vram_gb") or 0)
        info["gpu_bandwidth_gbs"] = float(best.get("bandwidth_gbs") or gpu_bandwidth(best.get("name", ""), info["vram_gb"]))
        info["accelerator"] = "cuda" if best.get("vendor") == "nvidia" else "rocm"
    else:
        info["vram_gb"] = 0.0
        info["accelerator"] = "cpu"
    info["summary"] = summary(info)
    return info


def manual(name: str, ram_gb: float, gpu: str = "", vram_gb: float = 0.0, chip: str = "") -> dict:
    """Von Hand eingetragene Hardware (wenn auf dem Rechner kein Scanner laufen kann)."""
    chip = (chip or "").strip()
    info: dict = {"os": "", "os_version": "", "machine": "", "hostname": name, "cpu": chip, "chip": chip,
                  "model_id": "", "cores": 0, "ram_gb": float(ram_gb or 0), "apple_silicon": False,
                  "unified_memory": False, "gpu_cores": 0, "gpus": [], "accelerator": "cpu", "bandwidth_gbs": 45.0,
                  "vram_gb": 0.0, "disk_free_gb": 0.0, "scanned_at": time.time(), "source": "manuell"}
    apple = apple_chip(chip if chip.lower().startswith(("apple", "m")) else "")
    if apple:
        info.update(chip=apple, apple_silicon=True, unified_memory=True, os="macos",
                    bandwidth_gbs=apple_bandwidth(apple))
    if gpu.strip() and vram_gb:
        info["gpus"].append({"name": gpu.strip(), "vendor": "amd" if re.search(r"\brx\b|radeon", gpu, re.I) else "nvidia",
                             "vram_gb": float(vram_gb), "bandwidth_gbs": gpu_bandwidth(gpu, float(vram_gb))})
    return finish(info)


def summary(info: dict) -> str:
    ram = info.get("ram_gb") or 0
    if info.get("apple_silicon"):
        chip, cores = info.get("chip"), info.get("gpu_cores")
        if cores:  # whole sentences, so the line can be shown in the reader's language (aegis/i18n)
            return f"Apple {chip} · {ram:g} GB gemeinsamer Speicher, {cores} GPU-Kerne"
        return f"Apple {chip} · {ram:g} GB gemeinsamer Speicher"
    gpus = [g for g in info.get("gpus") or [] if g.get("vendor") in ("nvidia", "amd")]
    if gpus:
        best = max(gpus, key=lambda g: g.get("vram_gb") or 0)
        return f"{best['name']} ({best.get('vram_gb', 0):g} GB) · {ram:g} GB Arbeitsspeicher"
    return f"{info.get('chip') or info.get('cpu') or 'Prozessor'} · {ram:g} GB Arbeitsspeicher, ohne Grafikkarte"


def main(send_to: str = "") -> None:  # pragma: no cover – läuft auf fremden Rechnern
    """Als Scanner auf einem anderen Rechner: scannen, anzeigen und an Ægis zurückschicken."""
    info = scan()
    print("Ægis Hardware-Scanner")
    print("  " + info["summary"])
    print(f"  Speicherbandbreite ≈ {info.get('gpu_bandwidth_gbs') or info['bandwidth_gbs']:g} GB/s, "
          f"frei auf der Festplatte: {info['disk_free_gb']:g} GB")
    if not send_to:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return
    import urllib.request

    request = urllib.request.Request(send_to, data=json.dumps(info).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            print("  ✓ An Ægis übertragen." if response.status < 300 else f"  Ægis antwortet mit {response.status}.")
    except Exception as exc:  # noqa: BLE001
        print(f"  Übertragung fehlgeschlagen: {exc}")


if __name__ == "__main__":  # pragma: no cover
    import sys

    main(sys.argv[1] if len(sys.argv) > 1 else "")
