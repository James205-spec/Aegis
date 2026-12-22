"""Basismodelle fürs Feintuning und wie gut sie auf welche Hardware passen.

Jedes Modell gibt es zweimal: als MLX-Gewichte (zum Trainieren, von Hugging Face) und als Ollama-Modell (zum
Ausführen im Lokal-Modus, siehe ``aegis/localai``). Ægis trainiert einen LoRA-Adapter auf den MLX-Gewichten und
setzt ihn danach in Ollama auf genau dieses Basismodell. Ollama nimmt solche Adapter nur für Llama, Mistral und
Gemma 2 an. Für Qwen, Gemma 3, DoRA und Voll-Training verschmilzt Ægis Adapter und Basismodell und importiert das
Ergebnis als eigenständiges Modell (``deploy_mode`` = fused).

Alle Zahlen sind Schätzungen für 4-Bit-Gewichte (QLoRA). Sie sollen ehrlich sagen, was realistisch ist, nicht
Werbung machen: Ein Mac mit 8 GB trainiert ein 1B-Modell gut, ein 3B-Modell knapp – mehr nicht.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

# Speicherbandbreite in GB/s (Apple-Angaben) – nur falls der Hardware-Scanner sie nicht liefert.
_BANDWIDTH = [
    ("M1 Ultra", 800), ("M1 Max", 400), ("M1 Pro", 200), ("M1", 68),
    ("M2 Ultra", 800), ("M2 Max", 400), ("M2 Pro", 200), ("M2", 100),
    ("M3 Ultra", 819), ("M3 Max", 400), ("M3 Pro", 150), ("M3", 100),
    ("M4 Max", 546), ("M4 Pro", 273), ("M4", 120),
    ("M5 Max", 600), ("M5 Pro", 300), ("M5", 153),
]
# Faustformel aus veröffentlichten MLX-LoRA-Läufen: Trainings-Tokens/s ≈ 3,5 × Bandbreite ÷ Milliarden Parameter
_TPS_FACTOR = 3.5
# PyTorch mit peft nutzt die Bandbreite einer NVIDIA-Karte schlechter aus als MLX die eines Macs (Schätzung)
_CUDA_FACTOR = 0.6


@dataclass(frozen=True)
class BaseModel:
    key: str
    label: str
    family: str
    params_b: float          # Milliarden Parameter
    mlx_repo: str            # Hugging Face, 4-Bit, zum Trainieren
    ollama: str              # Ollama-Tag zum Ausführen
    weights_gb: float        # Größe der 4-Bit-Gewichte
    german: int              # 1 = schwach, 2 = ordentlich, 3 = gut
    license: str
    note: str
    full_repo: str = ""      # unquantisierte Gewichte (bf16) – nur für „Voll-Training“ kleiner Modelle
    adapter_ok: bool = True  # Ollama nimmt den LoRA-Adapter direkt an (Llama, Mistral, Gemma 2)
    vision: bool = False     # Bild-Teil wird beim Training übersprungen, nur Text wird trainiert
    hf_repo: str = ""        # unquantisierte Gewichte (Hugging Face, ohne Freigabe-Pflicht) – Training auf NVIDIA
    images: bool = False     # learns from pictures too (roadmap T16); the finished model brings its image part along
    setup: tuple = ()        # (("renderer", …), ("parser", …)) for Ollama if the base model is not installed there


BASE_MODELS: list[BaseModel] = [
    BaseModel("llama3.2-1b", "Llama 3.2 1B", "Llama", 1.2, "mlx-community/Llama-3.2-1B-Instruct-4bit", "llama3.2:1b",
              0.7, 1, "Llama 3.2 Community", "Winzig und schnell. Lernt Tonfall und feste Antwortmuster, "
              "aber kaum Wissen – Deutsch nur einfach.", full_repo="mlx-community/Llama-3.2-1B-Instruct-bf16", hf_repo="unsloth/Llama-3.2-1B-Instruct"),
    BaseModel("gemma2-2b", "Gemma 2 2B", "Gemma", 2.6, "mlx-community/gemma-2-2b-it-4bit", "gemma2:2b",
              1.5, 2, "Gemma", "Bestes kleines Modell für Deutsch. Gut für Charakter und Stil auf 8-GB-Macs.", hf_repo="unsloth/gemma-2-2b-it"),
    BaseModel("llama3.2-3b", "Llama 3.2 3B", "Llama", 3.2, "mlx-community/Llama-3.2-3B-Instruct-4bit", "llama3.2:3b",
              1.8, 2, "Llama 3.2 Community", "Guter Kompromiss für Richtlinien-Fragen auf Macs mit 8–16 GB.",
              full_repo="mlx-community/Llama-3.2-3B-Instruct-bf16", hf_repo="unsloth/Llama-3.2-3B-Instruct"),
    BaseModel("mistral-7b", "Mistral 7B v0.3", "Mistral", 7.2, "mlx-community/Mistral-7B-Instruct-v0.3-4bit",
              "mistral:7b", 4.1, 2, "Apache 2.0", "Von Mistral, frei nutzbar (Apache 2.0). Solide Grundlage ab 16 GB.", hf_repo="unsloth/mistral-7b-instruct-v0.3"),
    BaseModel("llama3.1-8b", "Llama 3.1 8B", "Llama", 8.0, "mlx-community/Meta-Llama-3.1-8B-Instruct-4bit",
              "llama3.1:8b", 4.5, 2, "Llama 3.1 Community", "Sehr verbreitet, viele Erfahrungswerte. Ab 16 GB.", hf_repo="unsloth/Meta-Llama-3.1-8B-Instruct"),
    BaseModel("gemma2-9b", "Gemma 2 9B", "Gemma", 9.2, "mlx-community/gemma-2-9b-it-4bit", "gemma2:9b",
              5.2, 3, "Gemma", "Starkes Deutsch. Mit 16 GB knapp, ab 24 GB entspannt.", hf_repo="unsloth/gemma-2-9b-it"),
    BaseModel("mistral-nemo-12b", "Mistral Nemo 12B", "Mistral", 12.2,
              "mlx-community/Mistral-Nemo-Instruct-2407-4bit", "mistral-nemo:12b", 6.9, 3, "Apache 2.0",
              "Mistral mit sehr gutem Deutsch und langem Kontext. Ab 24 GB.", hf_repo="unsloth/Mistral-Nemo-Instruct-2407"),
    BaseModel("mistral-small-24b", "Mistral Small 24B", "Mistral", 23.6,
              "mlx-community/Mistral-Small-24B-Instruct-2501-4bit", "mistral-small:24b", 13.3, 3, "Apache 2.0",
              "Nahe an Cloud-Qualität. Braucht 32 GB (knapp) bis 48 GB.", hf_repo="unsloth/Mistral-Small-24B-Instruct-2501"),
    # Diese Familien nimmt Ollama nicht als Adapter an – Ægis verschmilzt sie vor dem Bereitstellen mit dem Basismodell
    BaseModel("qwen3-4b", "Qwen3 4B", "Qwen", 4.0, "mlx-community/Qwen3-4B-4bit", "qwen3:4b", 2.3, 2, "Apache 2.0",
              "Sehr stark für seine Größe, frei nutzbar. Wird vor dem Bereitstellen verschmolzen.", adapter_ok=False, hf_repo="Qwen/Qwen3-4B"),
    BaseModel("gemma3-4b", "Gemma 3 4B", "Gemma", 4.3, "mlx-community/gemma-3-4b-it-4bit", "gemma3:4b", 3.0, 3, "Gemma",
              "Gutes Deutsch schon bei 4B. Nur der Text-Teil wird trainiert, danach verschmolzen.", adapter_ok=False,
              vision=True, hf_repo="unsloth/gemma-3-4b-it"),
    BaseModel("qwen2.5-7b", "Qwen 2.5 7B", "Qwen", 7.6, "mlx-community/Qwen2.5-7B-Instruct-4bit", "qwen2.5:7b", 4.3, 2,
              "Apache 2.0", "Stark bei strukturierten Antworten und Tabellen. Wird verschmolzen.", adapter_ok=False, hf_repo="Qwen/Qwen2.5-7B-Instruct"),
    BaseModel("qwen3-8b", "Qwen3 8B", "Qwen", 8.2, "mlx-community/Qwen3-8B-4bit", "qwen3:8b", 4.6, 2, "Apache 2.0",
              "Stärkstes freies 8B-Modell, ab 16 GB. Wird verschmolzen.", adapter_ok=False, hf_repo="Qwen/Qwen3-8B"),
    BaseModel("gemma3-12b", "Gemma 3 12B", "Gemma", 12.2, "mlx-community/gemma-3-12b-it-4bit", "gemma3:12b", 7.5, 3,
              "Gemma", "Sehr gutes Deutsch, ab 24 GB. Nur Text, wird verschmolzen.", adapter_ok=False, vision=True, hf_repo="unsloth/gemma-3-12b-it"),
    # Große Modelle (seit T3): auf dem PC mit Auslagern in den Arbeitsspeicher schon ab 16 GB Grafikspeicher
    BaseModel("qwen3-14b", "Qwen3 14B", "Qwen", 14.8, "lmstudio-community/Qwen3-14B-MLX-4bit", "qwen3:14b", 8.3, 3,
              "Apache 2.0", "Deutlich klüger als 8B, frei nutzbar. PC ab 12 GB Grafikspeicher, Mac ab 24 GB. Wird "
              "verschmolzen.", adapter_ok=False, hf_repo="Qwen/Qwen3-14B"),
    BaseModel("gemma3-27b", "Gemma 3 27B", "Gemma", 27.0, "mlx-community/gemma-3-27b-it-4bit", "gemma3:27b", 16.0, 3,
              "Gemma", "Bestes Deutsch im Katalog. PC ab 16 GB mit Auslagern, Mac ab 48 GB. Nur Text, wird verschmolzen.",
              adapter_ok=False, vision=True, hf_repo="unsloth/gemma-3-27b-it"),
    BaseModel("qwen3-32b", "Qwen3 32B", "Qwen", 32.8, "mlx-community/Qwen3-32B-4bit", "qwen3:32b", 18.4, 3,
              "Apache 2.0", "Das größte Modell für zu Hause. PC ab 16 GB mit Auslagern und viel Arbeitsspeicher, Mac ab "
              "48 GB. Wird verschmolzen.", adapter_ok=False, hf_repo="Qwen/Qwen3-32B"),
    # Models that see (roadmap T16): for click datasets, only on a PC with an NVIDIA card
    BaseModel("qwen3-vl-2b", "Qwen3-VL 2B", "Qwen", 2.1, "", "qwen3-vl:2b-instruct", 1.2, 2, "Apache 2.0",
              "Sieht Bilder und lernt daran, wohin auf dem Bildschirm geklickt wird. Klein und schnell. Trainiert nur auf einem "
              "PC mit NVIDIA-Karte ab 12 GB.", adapter_ok=False, hf_repo="Qwen/Qwen3-VL-2B-Instruct", images=True,
              setup=(("renderer", "qwen3-vl-instruct"), ("parser", "qwen3-vl-instruct"))),
    BaseModel("qwen3-vl-4b", "Qwen3-VL 4B", "Qwen", 4.4, "", "qwen3-vl:4b-instruct", 2.5, 2, "Apache 2.0",
              "Wie Qwen3-VL 2B, trifft genauer und versteht umschriebene Ziele besser. PC mit NVIDIA-Karte ab 16 GB.",
              adapter_ok=False, hf_repo="Qwen/Qwen3-VL-4B-Instruct", images=True,
              setup=(("renderer", "qwen3-vl-instruct"), ("parser", "qwen3-vl-instruct"))),
]

# Aufbau je Modell (Schichten, Breite, Wortschatz) – bestimmt den Speicher fürs Training. Der Wortschatz zählt viel:
# Für jedes Token rechnet das Modell eine Wahrscheinlichkeit je Wort aus (Gemma: 262.144 Wörter, Mistral 7B: 32.768).
ARCH = {
    "llama3.2-1b": (16, 2048, 128_256), "gemma2-2b": (26, 2304, 256_000), "llama3.2-3b": (28, 3072, 128_256),
    "mistral-7b": (32, 4096, 32_768), "llama3.1-8b": (32, 4096, 128_256), "gemma2-9b": (42, 3584, 256_000),
    "mistral-nemo-12b": (40, 5120, 131_072), "mistral-small-24b": (40, 5120, 131_072),
    "qwen3-4b": (36, 2560, 151_936), "gemma3-4b": (34, 2560, 262_144), "qwen2.5-7b": (28, 3584, 152_064),
    "qwen3-8b": (36, 4096, 151_936), "gemma3-12b": (48, 3840, 262_144), "qwen3-14b": (40, 5120, 151_936),
    "gemma3-27b": (62, 5376, 262_144), "qwen3-32b": (64, 5120, 151_936),
    "qwen3-vl-2b": (28, 2048, 151_936), "qwen3-vl-4b": (36, 2560, 151_936),
}
# Modelle, die Einbettung und Ausgabekopf teilen (eine Tabelle Wortschatz × Breite statt zwei)
TIED = {"llama3.2-1b", "llama3.2-3b", "gemma2-2b", "gemma2-9b", "gemma3-4b", "gemma3-12b", "gemma3-27b", "qwen3-4b",
        "qwen3-vl-2b", "qwen3-vl-4b"}
# So viele Tokens liest das Modell am Stück (max_position_embeddings; Llama und Gemma 3 bringen ihre RoPE-Skalierung mit).
CONTEXT = {"gemma2-2b": 8192, "gemma2-9b": 8192, "mistral-7b": 32_768, "mistral-small-24b": 32_768, "qwen2.5-7b": 32_768,
           "qwen3-4b": 40_960, "qwen3-8b": 40_960, "qwen3-14b": 40_960, "qwen3-32b": 40_960}
NF4_BYTES = 0.52         # bitsandbytes, 4 Bit mit doppelter Quantisierung: Byte je Parameter
SWAP_GBS = 12.0          # vorsichtig: so viele GB/s kommen aus dem Arbeitsspeicher in die Grafikkarte (PCIe 4/5)
SWAP_RAM_SHARE = 0.5     # höchstens so viel des Arbeitsspeichers nutzt das Auslagern

# Trainingsmethoden. LoRA trainiert kleine Zusatzmatrizen (wenige MB), DoRA zusätzlich die Richtung der Gewichte
# (oft etwas besser, ~15 % langsamer), „Voll“ trainiert die Gewichte selbst – nur für kleine Modelle sinnvoll.
METHODS = {
    "lora": {"label": "LoRA", "hint": "Standard: schnell, wenig Speicher, Adapter mit wenigen MB."},
    "dora": {"label": "DoRA", "hint": "Lernt oft etwas genauer als LoRA, braucht ~15 % mehr Zeit. Wird verschmolzen."},
    "full": {"label": "Voll-Training", "hint": "Trainiert alle Gewichte der gewählten Schichten. Nur bis 3B, braucht "
                                               "viel Speicher. Wird als eigenständiges Modell bereitgestellt."},
}
BY_KEY = {m.key: m for m in BASE_MODELS}


def find(key_or_tag: str) -> BaseModel | None:
    text = (key_or_tag or "").strip().lower()
    if text in BY_KEY:
        return BY_KEY[text]
    for model in BASE_MODELS:
        if text in (model.ollama, model.mlx_repo.lower(), model.label.lower()):
            return model
    return next((m for m in BASE_MODELS if text and text.replace(" ", "") in m.label.lower().replace(" ", "")), None)


def bandwidth(hw: dict) -> float:
    if not hw.get("apple_silicon") and hw.get("gpu_bandwidth_gbs") and hw.get("vram_gb"):
        return float(hw["gpu_bandwidth_gbs"])  # NVIDIA: Speicher der Grafikkarte, nicht der Arbeitsspeicher
    if hw.get("bandwidth_gbs"):
        return float(hw["bandwidth_gbs"])
    chip = str(hw.get("chip") or "")
    for name, value in _BANDWIDTH:
        if name.lower() in chip.lower():
            return float(value)
    return 100.0 if hw.get("apple_silicon") else float(hw.get("bandwidth_gbs") or 0) or 50.0


def usable_memory(hw: dict) -> float:
    """Speicher, den das Training auf der GPU nutzen darf (bei Apple: Anteil des gemeinsamen Speichers)."""
    if hw.get("vram_gb"):
        return float(hw["vram_gb"])
    ram = float(hw.get("ram_gb") or 0)
    return ram * (0.75 if ram > 36 else 0.66) if hw.get("apple_silicon") else 0.0


def arch(model: BaseModel) -> tuple[int, int, int]:
    if model.key in ARCH:
        return ARCH[model.key]
    hidden = int(1024 * (model.params_b ** 0.5) * 1.5) // 128 * 128  # Schätzung für unbekannte Modelle
    return 32, max(1024, hidden), 152_000


# Gestückelte Verlustberechnung auf dem PC (seit 0.54, wie Unsloth/Liger): so viele Tokens je Stück, dass die
# Wahrscheinlichkeiten eines Stücks (Tokens × Wortschatz × ~12 Byte für Werte, Softmax und Ableitung) ~1,5 GB brauchen.
LOSS_CHUNK_BYTES = 1.5e9


def context(model: BaseModel) -> int:
    """How many tokens the model was built to read in one go (roadmap T20)."""
    return CONTEXT.get(model.key, 131_072)


def loss_chunk(model: BaseModel) -> int:
    vocab = arch(model)[2]
    return int(max(128, min(2048, LOSS_CHUNK_BYTES // (vocab * 12))))


def cuda_weights(model: BaseModel) -> tuple[float, float]:
    """(4-Bit-Gewichte aller Schichten zusammen, Einbettung + Ausgabekopf) in GB auf einer NVIDIA-Karte. Die beiden
    großen Worttabellen bleiben dort in 16 Bit – bei Qwen3 32B allein 3 GB."""
    _, hidden, vocab = arch(model)
    table = vocab * hidden / 1e9
    tables = table * (1 if model.key in TIED else 2)
    return max(0.1, model.params_b - tables) * NF4_BYTES, tables * 2


def swap_gb(model: BaseModel, swap: int) -> float:
    """So viel liegt bei ``swap`` ausgelagerten Schichten im Arbeitsspeicher."""
    return cuda_weights(model)[0] * max(0, swap) / arch(model)[0]


def swap_seconds(model: BaseModel, swap: int) -> float:
    """Zusätzliche Zeit je Teil-Batch: Jede ausgelagerte Schicht kommt zweimal (vorwärts und beim Lernen)."""
    return 2 * swap_gb(model, swap) / SWAP_GBS


def train_memory(model: BaseModel, method: str = "lora", batch: int = 1, seq: int = 1024, layers: int = 16,
                 rank: int = 16, checkpoint: bool = True, cuda: bool = False, bf16: bool = False,
                 chunked: bool | None = None, swap: int = 0) -> float:
    """Grafikspeicher (GB) für einen Trainingsschritt – nicht nur die Gewichte, sondern auch das, was beim Lernen
    zwischengespeichert wird. Das wächst mit Batch × Länge der Beispiele: Je Token entsteht eine Wahrscheinlichkeit für
    jedes Wort des Wortschatzes (bei Gemma 262.144), und die Aufmerksamkeit wächst mit der Länge im Quadrat. Wer nur die
    Gewichte zählt, hält ein 12B-Modell auf 32 GB für „passt gut“ – und das Training bricht beim ersten Schritt ab,
    obwohl der Speicher davor kaum belegt war.

    Auf dem PC (``cuda``) rechnet Ægis seit 0.54 den Verlust gestückelt (``chunked``): Dann zählt statt Batch × Länge ×
    Wortschatz nur noch ein Stück davon – bei langen Beispielen und großem Wortschatz spart das mehrere GB.

    ``swap`` (nur PC, 4 Bit): so viele Schichten liegen im Arbeitsspeicher; auf der Karte ist davon immer nur eine."""
    n_layers, hidden, vocab = arch(model)
    chunked = cuda if chunked is None else chunked
    trained = n_layers if layers is None or layers < 0 else min(int(layers), n_layers)
    tokens = max(1, batch) * max(1, seq)
    heads = max(8, hidden // 128)
    if cuda and seq > 2048:  # PyTorch rechnet die Aufmerksamkeit in Stücken (SDPA): darüber wächst nur noch die Maske im Quadrat
        attention = heads * 2048 * seq * 4 + seq * seq * 4
    else:
        attention = heads * seq * seq * 4
    one_layer = tokens * hidden * 34 + max(1, batch) * attention  # Zwischenwerte einer Schicht (16 Bit)
    activations = trained * tokens * hidden * 2 + one_layer if checkpoint else trained * one_layer
    if chunked:  # ein Stück auf einmal, dazu die letzten Zustände aller Tokens
        logits = min(tokens, loss_chunk(model)) * vocab * 12 + tokens * hidden * 4
    else:
        logits = tokens * vocab * (8 if cuda else 6)  # Ausgabe, Softmax und deren Ableitung
    if method == "full":
        weights = 8.0 * model.params_b  # bf16-Gewichte, Gradienten, zwei Adam-Zustände
    else:
        if bf16:
            weights = model.params_b * 2.05
        elif cuda:
            blocks, tables = cuda_weights(model)
            weights = blocks + tables - swap_gb(model, swap) + (blocks / n_layers if swap else 0.0)
        else:
            weights = model.weights_gb
        weights += rank * trained * 7 * 2 * hidden * 16 / 1e9 * (1.15 if method == "dora" else 1.0)  # Adapter + Adam
    overhead = 1.0 + 0.05 * model.params_b
    dora = 1.1 if method == "dora" else 1.0  # DoRA hält zusätzlich die Richtung der Gewichte (Normen) vor
    return round((weights + (activations + logits) / 1e9 * dora + overhead) * 1.1 * dora, 1)


def needed_memory(model: BaseModel, method: str = "lora") -> float:
    """Speicher mit sparsamen Standardwerten (Batch 1, 1.024 Tokens, Gradient-Checkpointing, 16 Schichten)."""
    return train_memory(model, method, 1, 1024, 16, 16, True)


def choose_settings(model: BaseModel, hw: dict, method: str, want: dict, fixed: set[str] | frozenset = frozenset(),
                    bf16: bool = False) -> dict:
    """Batch, Länge, Gradient-Checkpointing und Schichten so wählen, dass das Training in den Grafikspeicher passt.

    ``want`` sind die gewünschten Werte (batch_size, max_seq_length, num_layers, rank, grad_checkpoint), ``fixed`` die,
    die der Nutzer im Expertenmodus selbst gesetzt hat – die bleiben. Ergebnis: Einstellungen, Speicherbedarf und was
    verkleinert wurde (leer = nichts)."""
    budget = usable_memory(hw) * 0.92
    cuda = is_cuda(hw)
    swappable = max_swap(model, hw) if cuda and not bf16 and method != "full" else 0
    cfg = {"batch_size": int(want["batch_size"]), "max_seq_length": int(want["max_seq_length"]),
           "num_layers": int(want["num_layers"]), "rank": int(want["rank"]),
           "grad_checkpoint": bool(want["grad_checkpoint"]), "swap": 0}

    def need(c: dict) -> float:
        return train_memory(model, method, c["batch_size"], c["max_seq_length"], c["num_layers"], c["rank"],
                            c["grad_checkpoint"], cuda, bf16, swap=c["swap"])

    steps: list[tuple[str, Any, str]] = [("grad_checkpoint", True, "Gradient-Checkpointing")]
    steps += [("batch_size", b, f"Batch {b}") for b in (2, 1) if b < cfg["batch_size"]]
    # Lange Beispiele (seit T20): erst kürzer, dann auslagern – sonst zahlt jeder Schritt für wenige lange Beispiele
    steps += [("max_seq_length", s, f"höchstens {s:,} Tokens je Beispiel".replace(",", "."))
              for s in (24_576, 16_384, 12_288, 8192, 6144, 4096, 3072, 2048) if s < cfg["max_seq_length"]]
    if swappable:  # Auslagern kostet nur etwas Zeit – kürzere Beispiele oder weniger Schichten kosten Qualität
        steps += [("swap", n, f"{n} von {arch(model)[0]} Schichten im Arbeitsspeicher")
                  for n in range(2, swappable + 1, 2)]
    steps += [("max_seq_length", s, f"höchstens {s:,} Tokens je Beispiel".replace(",", "."))
              for s in (1536, 1024, 768, 512) if s < cfg["max_seq_length"]]
    layers_now = 10 ** 6 if cfg["num_layers"] < 0 else cfg["num_layers"]
    steps += [("num_layers", n, f"{n} Schichten") for n in (16, 8, 4) if n < layers_now]
    steps += [("rank", r, f"Rang {r}") for r in (8, 4) if r < cfg["rank"]]
    reduced: list[str] = []
    for key, value, label in steps:
        if need(cfg) <= budget:
            break
        if key in fixed or cfg[key] == value:
            continue
        cfg[key] = value
        if key != "grad_checkpoint" or not want["grad_checkpoint"]:
            same = "Arbeitsspeicher" if key == "swap" else label.split(" ")[0]
            reduced = [r for r in reduced if not (r.endswith(same) if key == "swap" else r.startswith(same)
                                                  and not r.endswith("Arbeitsspeicher"))] + [label]
        if key == "swap":
            cfg["grad_checkpoint"] = True  # ausgelagerte Schichten werden beim Lernen neu gerechnet
    total = need(cfg)
    return {**cfg, "need_gb": total, "usable_gb": round(usable_memory(hw), 1), "fits": total <= budget,
            "reduced": reduced}


def max_swap(model: BaseModel, hw: dict) -> int:
    """Höchstens so viele Schichten passen in den Arbeitsspeicher des PCs (zwei bleiben immer auf der Karte)."""
    n_layers = arch(model)[0]
    room = float(hw.get("ram_gb") or 32) * SWAP_RAM_SHARE
    return max(0, min(n_layers - 2, int(room / (cuda_weights(model)[0] / n_layers))))


def method_allowed(model: BaseModel, method: str) -> str:
    """Leerer Text = erlaubt, sonst der Grund."""
    if method not in METHODS:
        return f"Unbekannte Methode: {method}"
    if method == "full" and not model.full_repo:
        return f"Voll-Training gibt es nur für kleine Modelle bis 3B – {model.label} bitte mit LoRA oder DoRA."
    return ""


def fit(model: BaseModel, hw: dict, method: str = "lora") -> dict:
    """Wie gut passt das Training dieses Modells auf den Rechner? gut | knapp | zu_gross

    gut = auch mit Batch 2 und 1.024 Tokens; knapp = nur mit Batch 1, kurzen Beispielen und weniger Schichten."""
    usable = usable_memory(hw)
    cuda = is_cuda(hw)
    if not cuda and not model.mlx_repo:
        return {"level": "zu_gross", "text": "nur auf einem PC mit NVIDIA-Grafikkarte", "need_gb": 0.0,
                "usable_gb": round(usable, 1), "tokens_per_sec": 0}
    bf16 = cuda and not cuda_quantize(model, hw, method)
    need = train_memory(model, method, 1, 1024, 16, 16, True, cuda, bf16)
    comfy = train_memory(model, method, 2, 1024, 16, 16, True, cuda, bf16)
    smallest = train_memory(model, method, 1, 512, 8, 8, True, cuda, bf16)
    swapped = 0
    if cuda and not bf16 and method != "full" and usable * 0.92 < smallest:  # nur mit Auslagern (seit T3)
        swapped = max_swap(model, hw)
        smallest = train_memory(model, method, 1, 512, 8, 8, True, cuda, bf16, swap=swapped)
    if usable * 0.92 >= comfy * 1.1:
        level, text = "gut", "passt gut"
    elif usable * 0.92 >= smallest:
        level, text = "knapp", ("knapp – ein Teil liegt im Arbeitsspeicher" if swapped else
                                "knapp – mit kleineren Schritten")
    else:
        level, text = "zu_gross", f"zu groß – braucht etwa {smallest:.0f} GB Grafikspeicher"
    return {"level": level, "text": text, "need_gb": need, "usable_gb": round(usable, 1),
            "tokens_per_sec": round(train_speed(model, hw, method))}


def train_speed(model: BaseModel, hw: dict, method: str = "lora") -> float:
    factor = {"lora": 1.0, "dora": 0.85, "full": 0.45}.get(method, 1.0)
    if is_cuda(hw):
        factor *= _CUDA_FACTOR
    return _TPS_FACTOR * bandwidth(hw) / max(model.params_b, 0.5) * factor


def is_cuda(hw: dict) -> bool:
    """Trainiert dieser Rechner mit PyTorch auf einer NVIDIA-Karte (Ægis KI-Rechner) statt mit MLX?"""
    return not hw.get("apple_silicon") and any(str(g.get("vendor", "")).lower() == "nvidia"
                                               for g in hw.get("gpus") or [])


def cuda_quantize(model: BaseModel, hw: dict, method: str = "lora") -> str:
    """Passt das Modell unquantisiert (bf16) mit Reserve auf die Grafikkarte, trainiert der PC damit – schneller und
    etwas genauer. Sonst QLoRA: beim Laden auf 4 Bit (bitsandbytes), so wie auf dem Mac."""
    if method == "full":
        return ""
    bf16 = train_memory(model, method, 2, 1024, 16, 16, True, cuda=True, bf16=True)
    return "" if usable_memory(hw) * 0.92 >= bf16 * 1.1 else "4bit"


def estimate_seconds(model: BaseModel, hw: dict, total_tokens: int, method: str = "lora") -> int:
    """Dauer des Trainings (ohne den einmaligen Download) inkl. ~12 % für Zwischenprüfungen."""
    speed = train_speed(model, hw, method)
    return int(total_tokens / max(speed, 1.0) * 1.12) if speed else 0


def deploy_mode(model: BaseModel, method: str) -> str:
    """adapter = Ollama setzt den Adapter auf das Basismodell; fused = Ægis verschmilzt und importiert das Ergebnis."""
    return "adapter" if model.adapter_ok and method == "lora" else "fused"


# Familien, deren Chat-Vorlage Werkzeugaufrufe kennt (Hugging Face und Ollama). Gemma 2/3 haben keine Werkzeug-Rolle –
# Ollama antwortet dort „does not support tools“, ein Training mit Werkzeug-Abläufen ergäbe nichts Nutzbares.
TOOL_FAMILIES = {"Qwen", "Llama", "Mistral"}


def supports_tools(model: BaseModel) -> bool:
    return model.family in TOOL_FAMILIES


def fused_disk_gb(model: BaseModel) -> float:
    """Platz für das verschmolzene Modell (fp16) während des Bereitstellens."""
    return round(model.params_b * 2.1, 1)


# Was Ollama unter „name:latest“ bzw. ohne Größe lädt – damit „mistral“ als Mistral 7B erkannt wird.
OLLAMA_DEFAULT_TAGS = {"llama3.2": "3b", "gemma2": "9b", "mistral": "7b", "llama3.1": "8b", "mistral-nemo": "12b",
                       "mistral-small": "24b", "qwen3": "8b", "gemma3": "4b", "qwen2.5": "7b", "qwen3-vl": "8b"}


def match_ollama(name: str) -> BaseModel | None:
    """Ollama-Modellname → Basismodell im Katalog („mistral:7b-instruct-q4_K_M“, „mistral:latest“ → Mistral 7B)."""
    repo, _, tag = (name or "").strip().lower().partition(":")
    repo = repo.rsplit("/", 1)[-1]  # „library/mistral“ oder „hf.co/…/mistral“
    if tag in ("", "latest"):
        tag = OLLAMA_DEFAULT_TAGS.get(repo, "")
    for model in BASE_MODELS:
        m_repo, _, m_tag = model.ollama.partition(":")
        if repo == m_repo and tag and (tag == m_tag or tag.startswith(m_tag + "-")):
            return model
    return None


def recommend(hw: dict, installed: Iterable[str] = (), images: bool = False) -> BaseModel | None:
    """Unter den Modellen, die gut passen und nicht quälend langsam trainieren (≥ 40 Tokens/s, sonst dauert schon ein
    kleiner Datensatz Stunden): zuerst schon heruntergeladene (kein Download), dann solche, die Ollama
    direkt als Adapter annimmt (kürzester, erprobter Weg), dann bestes Deutsch, dann freie Lizenz (Apache 2.0 – für
    Firmen ohne Auflagen), dann das größte. ``images``: nur Modelle, die Bilder sehen (Klick-Datensätze)."""
    have = set(installed)
    good = [m for m in BASE_MODELS if m.images == images and fit(m, hw)["level"] == "gut"]
    brisk = [m for m in good if train_speed(m, hw) >= 40] or good[:2]
    return max(brisk, key=lambda m: (m.key in have, m.adapter_ok, m.german, m.license == "Apache 2.0", m.params_b)) \
        if brisk else None


def describe(hw: dict, installed: dict[str, dict] | None = None) -> list[dict]:
    """Alle Basismodelle mit Passung – schon heruntergeladene zuerst (``installed``: key → wo es liegt)."""
    installed = installed or {}
    rec = recommend(hw, installed)
    out = []
    for model in BASE_MODELS:
        item = asdict(model)
        item.update(fit=fit(model, hw), recommended=bool(rec and rec.key == model.key),
                    installed=installed.get(model.key),
                    methods={m: {"allowed": not method_allowed(model, m), "fit": fit(model, hw, m)["level"]}
                             for m in METHODS})
        out.append(item)
    out.sort(key=lambda item: not item["installed"])  # stabil: sonst bleibt die Katalog-Reihenfolge
    return out
