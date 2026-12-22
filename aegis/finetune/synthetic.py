"""New training examples from a teacher model (roadmap T6): self-instruct and evol-instruct.

- **Self-instruct** (``neu``): the teacher sees a handful of examples and writes new questions with answers in the same style.
- **Evol-instruct** (``schwerer``): the teacher takes existing questions and makes them harder – one more condition, a
  concrete case, several steps, a rarer situation – and answers the new version.

Sensitive datasets only ever go to a local teacher (``FinetuneService.require_teacher``, checked again before every
request). Examples with possible secrets or personal data are never shown to a cloud teacher, even in a dataset that is not
sensitive. Test questions are never shown to any teacher.

Every answer passes the filter before it is stored: format, language, length, secrets, too close to an existing question
(MinHash estimate against the whole dataset, test questions included). In datasets made from documents, answers with numbers
that none of the shown examples contain are stored blocked, for the user to check.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from typing import Any

import numpy as np

from ..db import now
from . import dataquality as dq
from . import dataset as ds

log = logging.getLogger("aegis.finetune.synthetic")

ORIGIN = "lehrer"
METHODS = ("neu", "schwerer")
MAX_COUNT = 1000
BATCH = 6            # new pairs per request
SEEDS = 5            # examples shown for self-instruct
HARDER = 3           # questions per evol request
TOO_ALIKE = 0.6      # question against question; above this the new one teaches nothing new
EMPTY_ROUNDS = 4     # that many requests in a row without a usable pair → stop
MIN_SEEDS = 3
GROUNDED = ("richtlinien", "wissen")  # datasets whose answers must come from documents
REASONS = {"aehnlich": "zu ähnlich", "format": "Formatfehler", "sprache": "falsche Sprache", "laenge": "zu kurz oder zu lang",
           "geheimnis": "mögliches Geheimnis", "echo": "Antwort wiederholt die Frage"}

NEW_PROMPT = """Du erstellst Trainingsdaten für ein KI-Modell. Hier sind Beispiele aus dem Datensatz „{name}“:

{beispiele}

Schreibe {n} NEUE Beispiele, die gut dazu passen. Regeln:
- Andere Themen, Situationen und Satzanfänge als oben und untereinander. Keine bloßen Umformulierungen.
- Mischung aus kurz und ausführlich, direkt und umgangssprachlich, leicht und schwer.
- Antworten im selben Stil und in ähnlicher Länge wie oben{stil}. Vollständig und richtig.
- {fakten}
- Sprache: {sprache}. Keine Platzhalter, keine Hinweise auf eine KI.
Antworte ausschließlich mit JSON: [{{"frage": "...", "antwort": "..."}}, ...]"""

HARDER_PROMPT = """Du erstellst Trainingsdaten für ein KI-Modell. Mache jede der folgenden Fragen anspruchsvoller und beantworte
die neue Fassung. So sollst du sie verändern: {wie}

{beispiele}

Regeln:
- Je Vorlage genau eine neue Frage, die jemand wirklich so stellen würde, höchstens 60 Wörter länger als die Vorlage.
- Die Antwort geht auf die neue Fassung ein, im selben Stil wie die Vorlage{stil}. Vollständig und richtig.
- {fakten}
- Sprache: {sprache}. Keine Platzhalter, keine Hinweise auf eine KI, die Worte „Vorlage“ und „neue Fassung“ kommen nicht vor.
Antworte ausschließlich mit JSON: [{{"frage": "...", "antwort": "..."}}, ...]"""

WAYS = (
    "Füge eine weitere Bedingung oder Einschränkung hinzu, die man beachten muss.",
    "Ersetze Allgemeines durch einen konkreten Fall aus dem Alltag mit einer Person in einer bestimmten Lage.",
    "Verlange eine Antwort, die mehrere Schritte oder eine Abwägung braucht.",
    "Wähle einen selteneren Sonderfall aus demselben Gebiet, an den kaum jemand denkt.",
    "Verbinde zwei Dinge, die sonst getrennt gefragt werden, zu einer Frage.",
)
FACTS_OPEN = "Nur Angaben, bei denen du sicher bist. Lieber allgemein richtig als genau und falsch."
FACTS_GROUNDED = ("Nur Fakten, die in den Beispielen oben stehen (Zahlen, Fristen, Namen, Regeln). Was dort nicht steht, "
                  "gehört nicht in die Antwort.")


def has_secret(text: str) -> bool:
    return any(pattern.search(text) for _, pattern in ds.SECRET_PATTERNS)


def private(row: dict) -> bool:
    """Not for a cloud teacher: possible passwords, keys, IBAN, phone numbers or e-mail addresses."""
    text = f"{row['prompt']}\n{row['response']}"
    return has_secret(text) or bool(ds._personal(text))


def parse(text: str) -> list[dict]:
    """Question/answer pairs from the teacher's reply – also from models that think aloud first."""
    text = re.sub(r"<think>.*?</think>", " ", text or "", flags=re.S)
    return ds.parse_pairs(text.rsplit("</think>", 1)[-1])


class Known:
    """All questions of the dataset as MinHash signatures; compares a new one with every single one."""

    def __init__(self, prompts: list[str]):
        grams = [g for g in map(dq.shingles, prompts) if g]
        self.sigs = np.array([dq.signature(g) for g in grams], dtype=np.int64).reshape(-1, dq.HASHES)
        self.fresh: list[np.ndarray] = []
        self.nearest: list[float] = []  # of the accepted ones, for the diversity figure

    def closest(self, prompt: str) -> tuple[float, np.ndarray | None]:
        grams = dq.shingles(prompt)
        if not grams:
            return 1.0, None
        sig = dq.signature(grams)
        best = float((self.sigs == sig).mean(axis=1).max()) if len(self.sigs) else 0.0
        if self.fresh:
            best = max(best, float((np.array(self.fresh) == sig).mean(axis=1).max()))
        return best, sig

    def accept(self, near: float, sig: np.ndarray) -> None:
        self.fresh.append(sig)
        self.nearest.append(near)

    def diversity(self) -> int:
        """0–100: how far the accepted questions are from their nearest neighbour on average."""
        return round(100 * (1 - sum(self.nearest) / len(self.nearest))) if self.nearest else 0


def reject_reason(pair: dict, language: str, longest: int) -> str:
    """Why a pair is unusable („“ = fine), apart from the similarity."""
    q, a = pair["prompt"], pair["response"]
    if len(a) < 15 or len(q) < 8 or len(a) > longest:
        return "laenge"
    if has_secret(q + "\n" + a):
        return "geheimnis"
    if dq.format_error(q, a):
        return "format"
    if language and dq.language(a) not in ("", language):
        return "sprache"
    if ds._key(q) in ds._key(a) and len(a) < len(q) * 1.4:
        return "echo"
    return ""


def unknown_numbers(pair: dict, seeds: list[dict]) -> list[str]:
    """Numbers in the answer that appear neither in the shown examples nor in the question."""
    known = set(re.findall(r"\d+", " ".join(f"{s['prompt']} {s['response']}" for s in seeds) + " " + pair["prompt"]))
    # "1." at the start of a line only counts the steps
    answer = re.sub(r"^\s*\d+[.)]\s", " ", pair["response"], flags=re.M)
    return [n for n in dict.fromkeys(re.findall(r"\d+", answer)) if n not in known]


class Synthesis:
    def __init__(self, ft: Any):
        self.ft = ft

    @property
    def db(self):
        return self.ft.db

    def _seeds(self, dataset_id: str, local: bool) -> tuple[list[dict], int]:
        """Examples the teacher may see, and how many were held back from a cloud teacher."""
        rows = [r for r in self.db.q("SELECT prompt, response, extra, origin FROM ft_examples WHERE dataset_id = ? AND "
                                     "approved = 1 AND split != 'test' ORDER BY id", (dataset_id,))
                if not ds.is_flow(r) and not ds.extra_image(r["extra"]) and len(r["response"]) <= 3000]
        allowed = rows if local else [r for r in rows if not private(r)]
        return allowed, len(rows) - len(allowed)

    async def start(self, user: dict, dataset_id: str, count: int = 50, methods: list[str] | None = None,
                    teacher: str = "", review: bool = False) -> dict:
        from .service import FinetuneError

        ft = self.ft
        ft.require(user)
        current = ft.dataset(dataset_id)
        if current["generating"]:
            raise FinetuneError("Für diesen Datensatz entstehen gerade schon Beispiele.")
        spec = (teacher or current["teacher"] or "").strip()
        if spec in ("", "ohne"):
            raise FinetuneError("Dafür braucht es ein Lehrer-Modell: ein lokales Modell oder – bei nicht sensiblen "
                                "Datensätzen – eines von einem Anbieter.")
        ft.require_teacher(current, spec)
        methods = [m for m in METHODS if m in (methods or METHODS)]
        if not methods:
            raise FinetuneError("Bitte mindestens eine Art wählen: neue Fragen oder schwerere Fassungen.")
        count = max(1, min(int(count or 50), MAX_COUNT))
        seeds, held = self._seeds(current["id"], ft._is_local_teacher(spec))
        if len(seeds) < MIN_SEEDS:
            raise FinetuneError(f"Das Lehrer-Modell braucht mindestens {MIN_SEEDS} freigegebene Beispiele als Vorbild" + (
                f" ({held} mit persönlichen Daten oder möglichen Geheimnissen bekommt ein Cloud-Modell nicht zu sehen)."
                if held else "."))
        call = ft._teacher(spec)
        self.db.x("UPDATE ft_datasets SET status = 'erzeugt', error = '', progress = ?, updated_at = ? WHERE id = ?",
                  (json.dumps({"phase": "lehrer", "done": 0, "total": count, "examples": 0, "teacher": spec}), now(),
                   current["id"]))
        ft.core.audit("finetune_synthetic", f"{current['name']}: {count} mit {spec}", user)
        ft._gen_tasks[current["id"]] = asyncio.get_running_loop().create_task(ft._recorded(
            self._run(user, current, call, spec, count, methods, review, seeds, held), current["id"], "lehrer",
            spec.partition(":")[2] or spec, user))
        return ft.dataset(current["id"])

    def stop(self, user: dict, dataset_id: str) -> dict:
        """Stop writing new examples; everything stored so far stays."""
        self.ft.require(user)
        current = self.ft.dataset(dataset_id)
        task = self.ft._gen_tasks.pop(current["id"], None)
        if task:
            task.cancel()
            self.db.x("UPDATE ft_datasets SET status = 'bereit', updated_at = ? WHERE id = ?", (now(), current["id"]))
        return self.ft.dataset(current["id"])

    def _prompt(self, method: str, current: dict, shown: list[dict], n: int, language: str, rng: random.Random) -> str:
        listing = "\n\n".join(f"Frage: {s['prompt'][:1200]}\nAntwort: {s['response'][:1600]}" for s in shown)
        common = {"beispiele": listing, "stil": f" ({current['style']})" if current["style"] else "",
                  "fakten": FACTS_GROUNDED if current["kind"] in GROUNDED else FACTS_OPEN,
                  "sprache": "Englisch" if language == "en" else "Deutsch"}
        if method == "neu":
            return NEW_PROMPT.format(name=current["name"], n=n, **common)
        return HARDER_PROMPT.format(wie=rng.choice(WAYS), **common)

    async def _run(self, user: dict, current: dict, call: Any, spec: str, count: int, methods: list[str], review: bool,
                   seeds: list[dict], held: int) -> None:
        ft, dataset_id = self.ft, current["id"]
        rng = random.Random()
        rejected: dict[str, int] = {}
        added = checked = blocked = empty = calls = 0
        error = ""
        try:
            prompts = [r["prompt"] for r in self.db.q("SELECT prompt FROM ft_examples WHERE dataset_id = ?", (dataset_id,))]
            known = await asyncio.to_thread(Known, prompts)  # thousands of examples: seconds on the Pi
            spoken = [dq.language(s["response"]) for s in seeds]
            language = next((lang for lang in ("de", "en") if spoken.count(lang) > 0.7 * len(seeds)), "")
            longest = max(1500, 3 * sorted(len(s["response"]) for s in seeds)[int(0.95 * (len(seeds) - 1))])
            grown: list[dict] = []
            most = 4 + 4 * -(-count // HARDER)
            while added < count and calls < most:
                row = self.db.one("SELECT * FROM ft_datasets WHERE id = ?", (dataset_id,))
                if not row:
                    return
                fresh = ft._dataset_out(row, counts=False)  # marked sensitive meanwhile → a cloud teacher gets nothing more
                ft.require_teacher(fresh, spec)
                method = methods[calls % len(methods)]
                calls += 1
                # A few of the accepted ones join the examples, so the topics spread (self-instruct mixes 3 : 1)
                size = min(SEEDS if method == "neu" else HARDER, len(seeds))
                own = rng.sample(grown, min(len(grown), size // 3)) if method == "neu" else []
                shown = rng.sample(seeds, size - len(own)) + own
                wanted = min(BATCH, count - added + 2) if method == "neu" else len(shown)
                try:
                    reply = await call([{"role": "user", "content": self._prompt(method, fresh, shown, wanted, language, rng)}])
                    error = ""
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 – overloaded for a moment: the next round tries again
                    log.info("Lehrer-Modell: %s", exc)
                    reply, error = "", str(exc)[:300] or type(exc).__name__
                    await asyncio.sleep(min(2 ** empty, 8) * ft.teacher_pause)
                items = []
                for pair in parse(reply):
                    if added + len(items) >= count:
                        break
                    checked += 1
                    pair = {"prompt": ds.clean_text(pair["prompt"]), "response": ds.clean_text(pair["response"])}
                    reason = reject_reason(pair, language, longest)
                    near, sig = known.closest(pair["prompt"]) if not reason else (0.0, None)
                    if not reason and (sig is None or near >= TOO_ALIKE):
                        reason = "aehnlich"
                    if reason:
                        rejected[reason] = rejected.get(reason, 0) + 1
                        continue
                    known.accept(near, sig)
                    odd = unknown_numbers(pair, shown) if current["kind"] in GROUNDED else []
                    blocked += bool(odd)
                    source = f"Lehrer-Modell {spec.partition(':')[2] or spec}" + (
                        f" – bitte prüfen: {', '.join(odd[:4])} steht nicht in den Vorbildern" if odd else "")
                    items.append({**pair, "origin": ORIGIN, "source": source, "approved": not (odd or review)})
                    if not odd:
                        grown.append(pair)
                added += ft.add_examples(user, dataset_id, items, origin=ORIGIN) if items else 0
                empty = 0 if items else empty + 1
                self.db.x("UPDATE ft_datasets SET progress = ? WHERE id = ?", (json.dumps(
                    {"phase": "lehrer", "done": added, "total": count, "examples": added, "checked": checked,
                     "rejected": sum(rejected.values()), "teacher": spec}), dataset_id))
                if empty >= EMPTY_ROUNDS:
                    break
            if not added:
                from .service import FinetuneError
                raise FinetuneError(f"Das Lehrer-Modell hat nicht geantwortet: {error}" if error else
                                    "Das Lehrer-Modell lieferte nichts Brauchbares (" + (", ".join(
                                        f"{n} {REASONS[k]}" for k, n in rejected.items()) or "keine lesbaren Beispiele")
                                    + "). Ein größeres Modell schafft das meist.")
            fresh = ft.dataset(dataset_id)
            report = {"teacher": spec, "requested": count, "added": added, "checked": checked, "blocked": blocked,
                      "rejected": rejected, "held_back": held, "diversity": known.diversity(), "methods": methods,
                      "requests": calls, "at": now()}
            self.db.x("UPDATE ft_datasets SET status = 'bereit', sources = ?, updated_at = ? WHERE id = ?", (json.dumps(
                {**fresh["sources"], "lehrer": report}, ensure_ascii=False), now(), dataset_id))
            ft.core.notify(user["id"], f"Datensatz „{current['name']}“: {added} neue Beispiele vom Lehrer-Modell – bitte prüfen.",
                           f"#/feintuning/daten/{dataset_id}", push=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 – show the teacher's error in plain words
            log.warning("Lehrer-Modell für %s: %s", dataset_id, exc)
            self.db.x("UPDATE ft_datasets SET status = 'fehler', error = ? WHERE id = ?", (str(exc)[:500], dataset_id))
        finally:
            if ft._gen_tasks.get(dataset_id) is asyncio.current_task():
                ft._gen_tasks.pop(dataset_id, None)


def running(core: Any, user: dict) -> list[dict]:
    """Datasets that are being written right now, for /status and the control room (``progress.register``)."""
    ft = getattr(core, "finetune", None)
    if ft is None or not ft.allowed(user):
        return []
    out = []
    for dataset_id, task in list(ft._gen_tasks.items()):
        row = core.db.one("SELECT name, progress FROM ft_datasets WHERE id = ?", (dataset_id,))
        if task.done() or not row:
            continue
        state = json.loads(row["progress"] or "{}")
        total = state.get("total") or 0
        out.append({"titel": f"Datensatz: {row['name']}", "prozent": round(100 * state.get("done", 0) / total, 1) if total else None,
                    "stand": f"{state.get('examples', 0)} neue Beispiele", "link": f"#/feintuning/daten/{dataset_id}"})
    return out
