"""Modellkatalog für den Lokal-Modus: Welche offenen Modelle gibt es, was brauchen sie, wie schnell laufen sie?

Größen gelten für die 4-Bit-Fassung (Q4_K_M), die Ollama standardmäßig lädt. Die Tempo-Schätzung folgt der
Faustregel für Sprachmodelle: Wörter je Sekunde ≈ nutzbare Speicherbandbreite ÷ Größe der aktiven Gewichte.
Mixture-of-Experts-Modelle (z. B. qwen3:30b, gpt-oss) lesen je Wort nur einen Teil ihrer Gewichte und sind darum
schneller, als ihre Größe vermuten lässt. Die Werte sind Schätzungen; Ægis misst nach dem Laden nach (``service``).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from . import hardware


@dataclass(frozen=True)
class Model:
    tag: str                 # Ollama-Kennung
    name: str
    maker: str
    params_b: float          # Parameter insgesamt (Milliarden)
    size_gb: float           # Download/Speicher der 4-Bit-Fassung
    quality: int             # 1–10, grobe Einordnung für Firmenaufgaben auf Deutsch
    german: int              # 1–3 Sterne
    context_k: int = 32
    active_b: float = 0.0    # aktive Parameter je Wort (nur Mixture of Experts)
    tools: bool = False      # kann Ægis-Werkzeuge aufrufen
    vision: bool = False     # versteht Bilder
    thinking: bool = False   # denkt vor der Antwort (Reasoning)
    finetune: bool = False   # Basis für „Lokale Modelle feintunen“
    license: str = ""
    note: str = ""
    uses: tuple[str, ...] = field(default_factory=tuple)

    @property
    def active_gb(self) -> float:
        return self.size_gb * (self.active_b / self.params_b) if self.active_b else self.size_gb

    @property
    def need_gb(self) -> float:
        """Speicherbedarf beim Ausführen: Gewichte + Zwischenspeicher für rund 8.000 Token Gespräch."""
        return round(self.size_gb + 0.6 + 0.08 * min(self.params_b, 80), 1)


CATALOG: tuple[Model, ...] = (
    Model("llama3.2:1b", "Llama 3.2 1B", "Meta", 1.2, 1.3, 2, 1, 128, tools=True, finetune=True,
          license="Llama 3.2 Community", note="Winzig – für kurze, einfache Aufgaben und schwache Hardware.",
          uses=("Kurze Antworten", "Raspberry Pi")),
    Model("gemma2:2b", "Gemma 2 2B", "Google", 2.6, 1.6, 2, 2, 8, finetune=True, license="Gemma",
          note="Kleine Feintuning-Basis.", uses=("Feintuning",)),
    Model("qwen3:1.7b", "Qwen 3 1.7B", "Alibaba", 1.7, 1.4, 3, 2, 40, tools=True, thinking=True, license="Apache 2.0",
          note="Klein, kann trotzdem Werkzeuge nutzen.", uses=("Raspberry Pi", "Werkzeuge")),
    Model("llama3.2:3b", "Llama 3.2 3B", "Meta", 3.2, 2.0, 3, 2, 128, tools=True, finetune=True,
          license="Llama 3.2 Community", note="Guter Allrounder für 8 GB.", uses=("Zusammenfassen", "Feintuning")),
    Model("phi4-mini:3.8b", "Phi-4 mini", "Microsoft", 3.8, 2.5, 3, 1, 128, tools=True, license="MIT",
          note="Stark in Logik und Rechnen, schwächer auf Deutsch.", uses=("Rechnen", "Logik")),
    Model("qwen3:4b", "Qwen 3 4B", "Alibaba", 4.0, 2.5, 4, 2, 40, tools=True, thinking=True, license="Apache 2.0",
          note="Bestes kleines Modell mit Werkzeugen.", uses=("Werkzeuge", "Chat")),
    Model("gemma3:4b", "Gemma 3 4B", "Google", 4.3, 3.3, 4, 2, 128, vision=True, license="Gemma",
          note="Versteht Bilder, ruft aber keine Werkzeuge auf.", uses=("Bilder",)),
    Model("mistral:7b", "Mistral 7B", "Mistral AI", 7.2, 4.4, 4, 2, 32, tools=True, finetune=True, license="Apache 2.0",
          note="Klassiker, gute Feintuning-Basis.", uses=("Feintuning", "Chat")),
    Model("llama3.1:8b", "Llama 3.1 8B", "Meta", 8.0, 4.9, 5, 2, 128, tools=True, finetune=True,
          license="Llama 3.1 Community", note="Bewährt, viele Feintunings.", uses=("Chat", "Feintuning")),
    Model("qwen3:8b", "Qwen 3 8B", "Alibaba", 8.2, 5.2, 6, 2, 40, tools=True, thinking=True, license="Apache 2.0",
          note="Sehr gut mit Werkzeugen, denkt bei Bedarf nach.", uses=("Werkzeuge", "Analyse")),
    Model("deepseek-r1:8b", "DeepSeek R1 8B", "DeepSeek", 8.2, 5.2, 5, 2, 128, tools=True, thinking=True,
          license="MIT", note="Denkt ausführlich – langsamer, dafür gründlich.", uses=("Analyse", "Rechnen")),
    Model("ministral-3:8b", "Ministral 3 8B", "Mistral AI", 8.9, 6.0, 6, 3, 128, tools=True, vision=True,
          license="Apache 2.0", note="Mistral für den eigenen Rechner: sehr gutes Deutsch, Bilder und Werkzeuge.",
          uses=("Chat", "Werkzeuge", "Bilder")),
    Model("gemma2:9b", "Gemma 2 9B", "Google", 9.2, 5.4, 5, 2, 8, finetune=True, license="Gemma",
          note="Feintuning-Basis, ohne Werkzeuge.", uses=("Feintuning",)),
    Model("mistral-nemo:12b", "Mistral Nemo 12B", "Mistral AI", 12.2, 7.1, 6, 3, 128, tools=True, finetune=True,
          license="Apache 2.0", note="Mehrsprachig, langer Kontext, gute Feintuning-Basis.",
          uses=("Lange Dokumente", "Feintuning")),
    Model("gemma3:12b", "Gemma 3 12B", "Google", 12.2, 8.1, 6, 3, 128, vision=True, license="Gemma",
          note="Gutes Deutsch und Bilder, keine Werkzeuge.", uses=("Bilder", "Texte")),
    Model("ministral-3:14b", "Ministral 3 14B", "Mistral AI", 14.0, 9.1, 7, 3, 128, tools=True, vision=True,
          license="Apache 2.0", note="Größerer Mistral für 16–24 GB.", uses=("Chat", "Werkzeuge", "Bilder")),
    Model("qwen3:14b", "Qwen 3 14B", "Alibaba", 14.8, 9.3, 7, 3, 40, tools=True, thinking=True, license="Apache 2.0",
          note="Stark mit Werkzeugen und beim Auswerten.", uses=("Werkzeuge", "Analyse")),
    Model("phi4:14b", "Phi-4 14B", "Microsoft", 14.7, 9.1, 6, 2, 16, license="MIT",
          note="Logik und Mathematik, ohne Werkzeuge.", uses=("Logik",)),
    Model("gpt-oss:20b", "gpt-oss 20B", "OpenAI", 21.0, 14.0, 8, 3, 128, active_b=3.6, tools=True, thinking=True,
          license="Apache 2.0", note="Offenes OpenAI-Modell, schnell dank Mixture of Experts.",
          uses=("Werkzeuge", "Analyse", "Chat")),
    Model("mistral-small:24b", "Mistral Small 3 24B", "Mistral AI", 23.6, 14.0, 7, 3, 32, tools=True, finetune=True,
          license="Apache 2.0", note="Feintuning-Basis der Mistral-Small-Reihe.", uses=("Feintuning",)),
    Model("mistral-small3.2:24b", "Mistral Small 3.2 24B", "Mistral AI", 24.0, 15.0, 8, 3, 128, tools=True,
          vision=True, license="Apache 2.0",
          note="Am nächsten an Mistral aus der Cloud: sehr gutes Deutsch, Werkzeuge, Bilder.",
          uses=("Firmenalltag", "Werkzeuge", "Bilder")),
    Model("magistral:24b", "Magistral Small 24B", "Mistral AI", 23.6, 14.0, 8, 3, 40, tools=True, thinking=True,
          license="Apache 2.0", note="Mistrals Denkmodell – gründliche Analysen auf Deutsch.", uses=("Analyse",)),
    Model("gemma3:27b", "Gemma 3 27B", "Google", 27.4, 17.0, 8, 3, 128, vision=True, license="Gemma",
          note="Sehr gute Texte und Bilder, keine Werkzeuge.", uses=("Texte", "Bilder")),
    Model("qwen3:30b", "Qwen 3 30B-A3B", "Alibaba", 30.5, 19.0, 8, 3, 40, active_b=3.3, tools=True, thinking=True,
          license="Apache 2.0", note="Groß und trotzdem schnell (nur 3 Mrd. Parameter je Wort aktiv).",
          uses=("Werkzeuge", "Analyse", "Chat")),
    Model("qwen3:32b", "Qwen 3 32B", "Alibaba", 32.8, 20.0, 9, 3, 40, tools=True, thinking=True, license="Apache 2.0",
          note="Sehr stark, braucht 32 GB oder mehr.", uses=("Analyse", "Werkzeuge")),
    Model("deepseek-r1:32b", "DeepSeek R1 32B", "DeepSeek", 32.8, 20.0, 8, 2, 128, thinking=True, license="MIT",
          note="Gründliches Denkmodell, ohne Werkzeuge.", uses=("Analyse",)),
    Model("llama3.3:70b", "Llama 3.3 70B", "Meta", 70.6, 43.0, 9, 3, 128, tools=True, license="Llama 3.3 Community",
          note="Großes Modell für 64 GB und mehr.", uses=("Firmenalltag", "Lange Texte")),
    Model("gpt-oss:120b", "gpt-oss 120B", "OpenAI", 117.0, 65.0, 10, 3, 128, active_b=5.1, tools=True, thinking=True,
          license="Apache 2.0", note="Spitzenklasse für Rechner mit 96 GB und mehr.", uses=("Analyse", "Werkzeuge")),
)
BY_TAG = {m.tag: m for m in CATALOG}

# Vergleichsrechner für die Übersicht „Welches Modell passt zu welcher Hardware?“
REFERENCE_HARDWARE: tuple[tuple[str, dict], ...] = (
    ("Raspberry Pi 5 · 8 GB", {"chip": "Raspberry Pi 5", "ram_gb": 8, "bandwidth_gbs": 17, "board": "Raspberry Pi 5"}),
    ("MacBook Air M2 · 16 GB", {"chip": "M2", "ram_gb": 16, "apple_silicon": True, "bandwidth_gbs": 100}),
    ("Mac mini M4 · 24 GB", {"chip": "M4", "ram_gb": 24, "apple_silicon": True, "bandwidth_gbs": 120}),
    ("MacBook Pro M3 Pro · 36 GB", {"chip": "M3 Pro", "ram_gb": 36, "apple_silicon": True, "bandwidth_gbs": 150}),
    ("Mac Studio M4 Max · 64 GB", {"chip": "M4 Max", "ram_gb": 64, "apple_silicon": True, "bandwidth_gbs": 546}),
    ("Mac Studio M3 Ultra · 192 GB", {"chip": "M3 Ultra", "ram_gb": 192, "apple_silicon": True, "bandwidth_gbs": 819}),
    ("PC · RTX 4070 12 GB · 32 GB", {"chip": "PC", "ram_gb": 32, "bandwidth_gbs": 60,
                                     "gpus": [{"name": "RTX 4070", "vendor": "nvidia", "vram_gb": 12, "bandwidth_gbs": 504}]}),
    ("PC · RTX 4090 24 GB · 64 GB", {"chip": "PC", "ram_gb": 64, "bandwidth_gbs": 70,
                                     "gpus": [{"name": "RTX 4090", "vendor": "nvidia", "vram_gb": 24, "bandwidth_gbs": 1008}]}),
)

RATINGS = (  # ab Wörtern je Sekunde
    (25.0, "flüssig", "Schneller, als man liest"),
    (10.0, "gut", "Etwa Lesetempo"),
    (4.0, "langsam", "Merklich langsamer als Lesen"),
    (0.0, "zäh", "Nur für Aufgaben im Hintergrund"),
)


def _reference(spec: dict) -> dict:
    return hardware.finish({"gpus": [], **spec, "unified_memory": bool(spec.get("apple_silicon"))})


def assess(model: Model, hw: dict) -> dict:
    """Passt das Modell auf diese Hardware, wo läuft es (Grafik/teilweise/Prozessor) und wie schnell ungefähr?"""
    need = model.need_gb
    ram = float(hw.get("ram_gb") or 0)
    active = model.active_gb
    cpu_bw = float(hw.get("bandwidth_gbs") or 40) * 0.5
    place, speed = "", 0.0
    reserve = 1.5 if str(hw.get("board", "")).startswith("Raspberry") else 3.0
    if hw.get("apple_silicon"):
        gpu_mem = float(hw.get("vram_gb") or hardware.apple_gpu_share(ram))
        bandwidth = float(hw.get("bandwidth_gbs") or 100) * 0.65
        if need <= gpu_mem:
            place, speed = "grafik", bandwidth / active
        elif need <= ram - reserve:
            place, speed = "teilweise", bandwidth / active * 0.45  # Teil der Schichten auf dem Prozessor
    elif float(hw.get("vram_gb") or 0) > 0:
        vram = float(hw["vram_gb"])
        gpu_bw = float(hw.get("gpu_bandwidth_gbs") or 400) * 0.65
        if need <= vram:
            place, speed = "grafik", gpu_bw / active
        elif need <= vram + ram - reserve - 1:
            share = vram / need
            place, speed = "teilweise", 1.0 / (share * active / gpu_bw + (1 - share) * active / cpu_bw)
    elif need <= ram - reserve:
        place, speed = "prozessor", cpu_bw / active
    fits = bool(place)
    rating, label = ("passt nicht", "Zu wenig Speicher")
    if fits:
        rating, label = next((r, l) for limit, r, l in RATINGS if speed >= limit)
    warn = ""
    if fits and hw.get("disk_free_gb") and model.size_gb > float(hw["disk_free_gb"]) - 2:
        warn = f"Zu wenig freier Speicherplatz ({float(hw['disk_free_gb']):g} GB frei)."
    elif place == "teilweise":
        warn = "Passt nur zum Teil in den Grafikspeicher – läuft deutlich langsamer."
    return {"tag": model.tag, "fits": fits, "place": place, "need_gb": need, "speed_tps": round(speed, 1) if fits else 0,
            "rating": rating, "rating_label": label, "warn": warn}


def entry(model: Model) -> dict:
    data = asdict(model)
    data.update(need_gb=model.need_gb, active_gb=round(model.active_gb, 1), moe=bool(model.active_b),
                uses=list(model.uses))
    return data


def recommend(hw: dict, *, need_tools: bool = True) -> dict | None:
    """Das beste Modell, das auf dieser Hardware mindestens in Lesetempo läuft (sonst das beste, das überhaupt läuft)."""
    candidates = [(m, assess(m, hw)) for m in CATALOG if (m.tools or not need_tools) and not m.tag.startswith("gemma2")]
    for minimum in (10.0, 4.0, 0.1):
        fitting = [(m, a) for m, a in candidates if a["fits"] and a["place"] != "teilweise" and a["speed_tps"] >= minimum]
        if fitting:
            model, verdict = max(fitting, key=lambda pair: (pair[0].quality, pair[0].german, pair[1]["speed_tps"]))
            return {**entry(model), **verdict}
    return None


def matrix(extra: list[tuple[str, dict]] | None = None) -> dict:
    """Übersicht Modelle × Rechner: eigene Rechner zuerst, dann die Vergleichsrechner."""
    columns = [(name, hw, True) for name, hw in (extra or [])]
    columns += [(name, _reference(spec), False) for name, spec in REFERENCE_HARDWARE]
    rows = []
    for model in CATALOG:
        if model.tag in ("gemma2:2b", "mistral-small:24b"):  # reine Feintuning-Basen – nicht in der Übersicht
            continue
        cells = []
        for _, hw, _ in columns:
            verdict = assess(model, hw)
            cells.append({k: verdict[k] for k in ("fits", "place", "speed_tps", "rating")})
        rows.append({"tag": model.tag, "name": model.name, "maker": model.maker, "size_gb": model.size_gb,
                     "need_gb": model.need_gb, "cells": cells})
    return {"columns": [{"name": name, "own": own, "summary": hw.get("summary", "")} for name, hw, own in columns],
            "rows": rows}


# --- Embedding-Modelle: machen aus Text Vektoren für die Bedeutungssuche der Wissensdatenbanken ------------------------
# Ein Chat-Modell (z. B. Qwen 3) kann das nicht selbst: Fürs Indexieren braucht es ein eigenes, kleines Embedding-Modell.
# Qwen3-Embedding stammt aus derselben Familie wie Qwen 3, versteht über 100 Sprachen (sehr gut Deutsch) und führt die
# mehrsprachige MTEB-Bestenliste an. Größen: Download der Ollama-Fassung.
@dataclass(frozen=True)
class EmbeddingModel:
    tag: str
    name: str
    maker: str
    size_gb: float
    dims: int
    quality: int          # 1–10, Treffsicherheit beim Suchen auf Deutsch
    german: int           # 1–3 Sterne
    context_k: int = 32
    min_ram_gb: float = 2.0
    license: str = ""
    note: str = ""


EMBEDDINGS: tuple[EmbeddingModel, ...] = (
    EmbeddingModel("qwen3-embedding:0.6b", "Qwen3-Embedding 0.6B", "Alibaba", 0.64, 1024, 7, 3, 32, 2.0,
                   "Apache 2.0", "Klein und schnell, sehr gutes Deutsch – läuft sogar auf dem Raspberry Pi."),
    EmbeddingModel("qwen3-embedding:4b", "Qwen3-Embedding 4B", "Alibaba", 2.5, 2560, 9, 3, 32, 12.0,
                   "Apache 2.0", "Deutlich treffsicherer, für Mac oder PC mit 16 GB und mehr."),
    EmbeddingModel("qwen3-embedding:8b", "Qwen3-Embedding 8B", "Alibaba", 4.7, 4096, 10, 3, 32, 24.0,
                   "Apache 2.0", "Spitzenklasse der mehrsprachigen Suche – für starke Rechner, Indexieren dauert länger."),
    EmbeddingModel("embeddinggemma:300m", "EmbeddingGemma 300M", "Google", 0.62, 768, 6, 2, 2, 2.0,
                   "Gemma", "Sehr klein, gut mehrsprachig, liest aber nur kurze Abschnitte."),
    EmbeddingModel("nomic-embed-text", "Nomic Embed Text", "Nomic AI", 0.27, 768, 4, 1, 8, 1.0,
                   "Apache 2.0", "Winzig, vor allem für Englisch."),
)
EMBED_BY_TAG = {m.tag: m for m in EMBEDDINGS}
DEFAULT_EMBEDDING = "qwen3-embedding:0.6b"


def is_embedding(name: str) -> bool:
    """Ein Embedding-Modell (keins zum Chatten) – an der Kennung erkennbar."""
    low = (name or "").lower()
    return "embed" in low or low.split(":")[0] in EMBED_BY_TAG or low.startswith(("bge-", "mxbai-", "snowflake-arctic-embed"))


# Rerankers read question and passage together and sort the best hits of the knowledge search again
# (aegis/rag/nachsortieren.py). Checked with Ollama 0.40: needs a version of the model that can write text.
@dataclass(frozen=True)
class RerankModel:
    tag: str
    name: str
    maker: str
    size_gb: float
    note: str = ""


RERANKERS: tuple[RerankModel, ...] = (
    RerankModel("dengcao/Qwen3-Reranker-0.6B:Q8_0", "Qwen3-Reranker 0.6B", "Alibaba", 0.64,
                "Liest die besten zehn Treffer noch einmal zusammen mit der Frage. Auf Mac und PC mit Grafik in unter "
                "einer Sekunde, für den Pi allein zu langsam."),
)


def is_reranker(name: str) -> bool:
    return "rerank" in (name or "").lower()


def is_helper(name: str) -> bool:
    """Embedding model or reranker: works for the knowledge search and cannot chat."""
    return is_embedding(name) or is_reranker(name)


def embedding_entry(model: EmbeddingModel) -> dict:
    return asdict(model)


def recommend_embedding(hw: dict | None) -> dict:
    """Das Qwen3-Embedding-Modell, das zu diesem Rechner passt: 4B auf Mac/PC mit 16 GB und Grafik, sonst 0.6B."""
    hw = hw or {}
    ram = float(hw.get("ram_gb") or 0)
    gpu = bool(hw.get("apple_silicon")) or float(hw.get("vram_gb") or 0) >= 6
    tag = "qwen3-embedding:4b" if ram >= 16 and gpu and not str(hw.get("board", "")).startswith("Raspberry") \
        else DEFAULT_EMBEDDING
    model = EMBED_BY_TAG[tag]
    why = ("Genauer beim Suchen und auf diesem Rechner schnell genug." if tag != DEFAULT_EMBEDDING else
           "Klein, schnell und sehr gutes Deutsch – passt auf jeden Rechner, auch auf den Pi.")
    return {**embedding_entry(model), "why": why}
