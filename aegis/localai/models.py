"""Register der lokalen Modelle (Tabelle ``local_models``).

Ollama weiß, welche Modelle auf einem Rechner liegen. Das Register ergänzt, was Ollama nicht kennt: woher ein Modell
stammt (Katalog, Feintuning, von Hand), einen lesbaren Namen, das Basismodell und gemessene Geschwindigkeiten. Es
reist im Abgleich Mac ↔ Pi mit, damit das iPhone feingetunte Modelle des Macs mit Namen sieht.

Schnittstelle für den Feintuning-Thread: ``register_model`` nach dem Anlegen in Ollama, ``remove_model`` zum Löschen.

Eigene Exemplare (2026-11-27): Dasselbe Modell lässt sich mehrfach anlegen – jede Kopie bekommt eine eigene
Ollama-Kennung (``copy_name``, z. B. „vera:8b“) und einen frei wählbaren Anzeigenamen. Ollama teilt die Dateien, eine
Kopie kostet also keinen zusätzlichen Platz. Überall in der Oberfläche steht der Anzeigename (``display``); die
Kennung bleibt beim Umbenennen gleich, damit Zuordnungen (KI-Mitarbeiter, Lokal-Modus) nicht brechen.
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from ..db import now

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

SOURCES = ("katalog", "feintuning", "eigen", "kopie")
LABEL_MAX = 40


def _meta(row: dict | None) -> dict:
    try:
        return json.loads(row["meta"]) if row and row.get("meta") else {}
    except ValueError:
        return {}


def get(core: "Core", name: str) -> dict | None:
    row = core.db.one("SELECT * FROM local_models WHERE name = ?", (name,))
    return {**row, "meta": _meta(row)} if row else None


def all_models(core: "Core") -> dict[str, dict]:
    return {r["name"]: {**r, "meta": _meta(r)} for r in core.db.q("SELECT * FROM local_models ORDER BY created_at")}


def register_model(core: "Core", name: str, source: str = "feintuning", label: str = "", base: str = "",
                   meta: dict | None = None) -> dict:
    """Trägt ein Modell ein (oder ergänzt es). Bestehende Messwerte und Angaben bleiben erhalten."""
    if source not in SOURCES:
        raise ValueError(f"Unbekannte Quelle {source!r}")
    old = get(core, name)
    merged = {**(old["meta"] if old else {}), **(meta or {})}
    core.db.x("INSERT INTO local_models(name, source, label, base, meta, created_at) VALUES(?,?,?,?,?,?) "
              "ON CONFLICT(name) DO UPDATE SET source = excluded.source, label = excluded.label, "
              "base = excluded.base, meta = excluded.meta",
              (name, source, label or (old["label"] if old else ""), base or (old["base"] if old else ""),
               json.dumps(merged, ensure_ascii=False), old["created_at"] if old else now()))
    return get(core, name) or {}


def note_speed(core: "Core", name: str, node: str, measured: dict) -> None:
    """Merkt sich die gemessene Geschwindigkeit je Rechner."""
    entry = get(core, name)
    meta = entry["meta"] if entry else {}
    meta.setdefault("speed", {})[node] = {**measured, "at": now()}
    if entry:
        core.db.x("UPDATE local_models SET meta = ? WHERE name = ?", (json.dumps(meta, ensure_ascii=False), name))
    else:
        register_model(core, name, "katalog" if _in_catalog(name) else "eigen", meta=meta)


def forget(core: "Core", name: str) -> None:
    core.db.x("DELETE FROM local_models WHERE name = ?", (name,))


def _in_catalog(name: str) -> bool:
    from .catalog import BY_TAG

    return name in BY_TAG


async def remove_model(core: "Core", name: str, node: str = "") -> dict:
    """Löscht ein Modell komplett: in Ollama (auf dem angegebenen oder jedem Rechner, auf dem es liegt) und im Register.
    Ist es das aktive Modell des Lokal-Modus, schaltet Ægis auf Standard zurück."""
    from .service import local_ai

    return await local_ai(core).delete_model(node or "", name)


# --- Anzeigenamen und eigene Exemplare ------------------------------------------------------------------------------
def clean_label(label: str | None) -> str:
    """Anzeigename: Leerraum zusammenfassen, höchstens 40 Zeichen, keine Steuerzeichen."""
    text = re.sub(r"\s+", " ", "".join(c for c in (label or "") if c.isprintable())).strip()
    return text[:LABEL_MAX].strip()


def display(core: "Core", name: str) -> str:
    """Der Name, unter dem ein Modell in der Oberfläche erscheint: eigener Anzeigename, sonst der Katalogname (wie auf
    der Seite Lokale KI), sonst die Ollama-Kennung."""
    if not name:
        return ""
    from .catalog import BY_TAG

    try:
        entry = get(core, name)
    except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
        entry = None
    return (entry or {}).get("label") or (BY_TAG[name].name if name in BY_TAG else name)


def labels(core: "Core") -> dict[str, str]:
    """Kennung → Anzeigename (Register und Katalog)."""
    from .catalog import CATALOG

    out = {m.tag: m.name for m in CATALOG}
    try:
        out.update({r["name"]: r["label"] for r in core.db.q("SELECT name, label FROM local_models WHERE label != ''")})
    except Exception:  # noqa: BLE001
        pass
    return out


def spec(core: "Core", name: str):
    """Katalogeintrag eines Modells – auch für Kopien und feingetunte Modelle (über das Basismodell im Register)."""
    from .catalog import BY_TAG

    seen: set[str] = set()
    current = name or ""
    while current and current not in seen:
        if current in BY_TAG:
            return BY_TAG[current]
        seen.add(current)
        try:
            entry = get(core, current)
        except Exception:  # noqa: BLE001
            entry = None
        current = (entry or {}).get("base") or ""
    return None


_UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "æ": "ae", "ø": "oe", "å": "aa"})


def copy_name(label: str, source: str, taken: set[str]) -> str:
    """Ollama-Kennung für ein eigenes Exemplar: Name aus dem Anzeigenamen, Größe aus der Vorlage („Vera“ + qwen3:8b →
    „vera:8b“). Ist sie vergeben, kommt eine Zahl dazu („vera-2:8b“)."""
    stem = re.sub(r"[^a-z0-9]+", "-", clean_label(label).lower().translate(_UMLAUTE)).strip("-")[:40] or "kopie"
    tag = (source.partition(":")[2] or "latest").lower()
    tag = re.sub(r"[^a-z0-9._-]+", "-", tag)[:30] or "latest"
    used = {t if ":" in t else f"{t}:latest" for t in taken}
    name, n = f"{stem}:{tag}", 2
    while name in used:
        name, n = f"{stem}-{n}:{tag}", n + 1
    return name


def set_label(core: "Core", name: str, label: str) -> dict:
    """Neuer Anzeigename (leer = zurück zum Katalognamen bzw. zur Kennung)."""
    entry = get(core, name)
    fallback = getattr(spec(core, name), "name", "") if (entry or {}).get("source", "katalog") == "katalog" else ""
    new = clean_label(label) or fallback
    if entry:
        core.db.x("UPDATE local_models SET label = ? WHERE name = ?", (new, name))
    else:
        register_model(core, name, "katalog" if _in_catalog(name) else "eigen", label=new)
    return get(core, name) or {}


# --- Frisch oder trainiert? (2026-11-30) ---------------------------------------------------------------------
FINETUNE_NAME = re.compile(r"^aegis-[a-z0-9._-]+:v\d+$")  # Kennungen, die das Feintuning vergibt (aegis-vera:v1)


def base_digests(core: "Core") -> dict[str, list[str]]:
    """Ollama-Digests unberührter Basismodelle (Katalog-Kennung → Digests). Ollama vergibt einer unveränderten Kopie
    denselben Digest wie dem Original; ein Feintuning (Adapter, verschmolzene Gewichte, eigener Systemprompt) ändert
    ihn. So erkennt Ægis an den Dateien selbst, ob ein Modell frisch ist – auch ohne Eintrag im Register."""
    try:
        data = json.loads(core.get("local_base_digests") or "{}")
    except (ValueError, KeyError, Exception):  # noqa: BLE001
        return {}
    return {str(k): [str(d) for d in v if d] for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}


def note_base_digest(core: "Core", tag: str, digest: str) -> None:
    """Merkt sich den Digest eines frisch geladenen Basismodells (bleibt, auch wenn die Kennung gelöscht wird)."""
    if not tag or not digest:
        return
    known = base_digests(core)
    if digest in known.get(tag, []):
        return
    known.setdefault(tag, []).append(digest)
    known[tag] = known[tag][-8:]
    try:
        core.set("local_base_digests", json.dumps(known))
    except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
        pass


def lineage(core: "Core", name: str, digest: str = "", details: dict | None = None) -> dict:
    """Woher ein Modell stammt. ``trained``: in ihm steckt ein Feintuning (es ist selbst feingetunt oder eine Kopie davon).
    ``origin``: das unberührte Basismodell dahinter (Ollama-Kennung, z. B. qwen3:8b) – daraus entsteht ein frisches
    Exemplar ohne Training. ``datasets``: Namen der Trainingsdaten, die schon in ihm stecken.

    Mit ``digest`` (aus Ollama) zählen die Dateien selbst: gleicher Digest wie das unberührte Basismodell = frisch,
    anderer Digest = trainiert – egal, was im Register steht (2026-11-30: Kopie stand als „frisch“ da, hatte
    aber das Training)."""
    chain: list[str] = []
    trained, origin, job_ids = False, "", []
    current = (name or "").strip()
    while current and current not in chain and len(chain) < 8:
        chain.append(current)
        try:
            entry = get(core, current) or {}
        except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
            entry = {}
        meta = entry.get("meta") or {}
        job = _job_for(core, current, str(meta.get("job_id") or ""))
        if entry.get("source") == "feintuning" or job or FINETUNE_NAME.match(current):
            trained = True
            if job:
                job_ids.append(job["id"])
            current = entry.get("base") or _ollama_base(job.get("base_key", "") if job else meta.get("base", ""))
            continue
        if meta.get("copy_of"):
            current = meta["copy_of"]
            continue
        origin = current
        break
    datasets = _dataset_names(core, job_ids)
    if digest:
        known = base_digests(core)
        same = next((tag for tag, digests in known.items() if digest in digests), "")
        if same:  # dieselben Dateien wie ein unberührtes Basismodell → frisch
            return {"trained": False, "origin": same, "chain": chain, "datasets": [], "by": "digest"}
        if origin and origin != name and known.get(origin):  # stammt von dort, Dateien aber verändert → trainiert
            trained = True
    if trained and not origin and details:
        origin = _guess_origin(details)
    return {"trained": trained, "origin": origin, "chain": chain, "datasets": datasets, "by": "register"}


def _guess_origin(details: dict) -> str:
    """Basismodell aus Ollamas Angaben (Familie, Größe) schätzen – für feingetunte Modelle ohne Registereintrag."""
    from .catalog import CATALOG

    family = str(details.get("family") or "").lower()
    match = re.search(r"([\d.]+)\s*([BM])", str(details.get("parameter_size") or ""), re.I)
    if not family or not match:
        return ""
    size = float(match.group(1)) / (1000 if match.group(2).upper() == "M" else 1)
    fits = [m for m in CATALOG if m.tag.split(":")[0].lower().startswith(family)]
    fits = [m for m in fits if abs(m.params_b - size) <= max(0.6, 0.15 * size)]
    return min(fits, key=lambda m: abs(m.params_b - size)).tag if fits else ""


def _job_for(core: "Core", name: str, job_id: str) -> dict | None:
    """Das Training, das in einem Modell steckt: laut Register (``job_id``) oder ein fertiges, bereitgestelltes Training
    unter dieser Kennung. Ein Training, das für ein Exemplar nur geplant ist oder noch läuft, zählt nicht."""
    try:
        if job_id:
            row = core.db.one("SELECT id, dataset_id, base_key FROM ft_jobs WHERE id = ?", (job_id,))
            if row:
                return dict(row)
        rows = core.db.q("SELECT id, dataset_id, base_key, status, result FROM ft_jobs WHERE model_name = ? "
                         "AND status = 'fertig' ORDER BY finished_at DESC", (name,))
    except Exception:  # noqa: BLE001 – ohne Feintuning-Tabellen
        return None
    for row in rows:
        try:
            result = json.loads(row["result"] or "{}")
        except ValueError:
            result = {}
        if result.get("deployed") or FINETUNE_NAME.match(name):
            return {"id": row["id"], "dataset_id": row["dataset_id"], "base_key": row["base_key"]}
    return None


def _ollama_base(key: str) -> str:
    """Ollama-Kennung eines Feintuning-Basismodells (Katalogschlüssel → Tag)."""
    if not key:
        return ""
    try:
        from ..finetune import catalog as ft_catalog
    except Exception:  # noqa: BLE001
        return ""
    model = ft_catalog.find(key)
    return getattr(model, "ollama", "") or ""


def training_chain(core: "Core", job_id: str) -> list[dict]:
    """Ein Training und alle, auf denen es aufbaut (Weitertrainieren: ``params.parent_id``) – ältestes zuerst. In
    einem weitertrainierten Modell steckt jeder Datensatz dieser Kette (2026-12-08: der OSINT-Datensatz fehlte
    bei den Trainingsdaten, weil nur das letzte Training zählte)."""
    chain: list[dict] = []
    seen: set[str] = set()
    todo = [job_id]
    while todo and len(chain) < 12:
        current = todo.pop(0)
        if not current or current in seen:
            continue
        seen.add(current)
        try:
            row = core.db.one("SELECT j.id, j.dataset_id, j.params, d.name, d.kind FROM ft_jobs j LEFT JOIN ft_datasets d "
                              "ON d.id = j.dataset_id WHERE j.id = ?", (current,))
        except Exception:  # noqa: BLE001 – ohne Feintuning-Tabellen
            row = None
        if not row:
            continue
        try:
            params = json.loads(row["params"] or "{}") or {}
        except ValueError:
            params = {}
        sources = (params.get("merge") or {}).get("sources")  # merged from several trainings (roadmap T13)
        if not sources:
            chain.append(dict(row))
        todo += reversed(sources or [str(params.get("parent_id") or "")])
    return list(reversed(chain))


def _dataset_names(core: "Core", job_ids: list[str]) -> list[str]:
    out: list[str] = []
    for job_id in job_ids:
        for row in training_chain(core, job_id):
            if row.get("name") and row["name"] not in out:
                out.append(row["name"])
    return out
