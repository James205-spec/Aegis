"""Click models (roadmap T16): a small model that sees the screen and says where to click.

Task: picture of the screen + one short instruction ("Klick auf „Sichern“") → one JSON line. The format is the one the
Qwen-VL family knows from its own training, with coordinates from 0 to 1000 across the whole picture – so the size of the
picture does not matter:

    {"point_2d": [512, 340], "label": "Sichern"}         click here
    {"point_2d": null, "reason": "fehlt"}                 the element is not on this screen – never guess
    {"point_2d": null, "reason": "gesperrt"}              password, security prompt, installation, final deletion

This module is the one place for prompt, answer and score. The desktop access (D13) uses ``messages``, ``parse`` and
``to_screen``; whether a click may be made at all is still decided by the rules in ``aegis/zugriff`` – "gesperrt" from the
model is an additional brake, never a permission."""
from __future__ import annotations

import base64
import json
import re
from typing import Any

SYSTEM = ("Du siehst ein Bildschirmfoto und findest darauf genau ein Klickziel. Antworte nur mit einer Zeile JSON: "
          "{\"point_2d\": [x, y], \"label\": \"Name\"} mit x und y von 0 bis 1000 über das ganze Bild. Ist das Ziel nicht zu "
          "sehen: {\"point_2d\": null, \"reason\": \"fehlt\"}. Passwörter, Sicherheitsabfragen, Installationen und endgültiges "
          "Löschen: {\"point_2d\": null, \"reason\": \"gesperrt\"}.")
SCALE = 1000
MAX_PIXELS = 1_310_720    # pictures are scaled down to this in training: 1,280 image tokens
MISSING, LOCKED = "fehlt", "gesperrt"
MAX_CASES = 24            # screens the training never sees; each is answered before and after


def answer(box: list[int] | None, width: int, height: int, label: str = "", reason: str = "") -> str:
    if box is None:
        return json.dumps({"point_2d": None, "reason": reason or MISSING}, ensure_ascii=False)
    x, y, w, h = box
    point = [round((x + w / 2) * SCALE / width), round((y + h / 2) * SCALE / height)]
    return json.dumps({"point_2d": point, "label": label}, ensure_ascii=False)


def messages(instruction: str, picture: bytes) -> list[dict]:
    """The question the way Ollama expects it (``/api/chat``)."""
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": instruction, "images": [base64.b64encode(picture).decode()]}]


_OBJECT = re.compile(r"\{[^{}]*\}")


def parse(text: str) -> dict | None:
    """``{"x", "y", "label", "reason"}`` with x and y from 0 to 1000 (``None``: nothing to click), or ``None`` if the
    answer is not usable. Tolerant about code fences, a list around the object and a box instead of a point."""
    for found in _OBJECT.findall(str(text or "")):
        try:
            data = json.loads(found)
        except ValueError:
            continue
        point = data.get("point_2d", data.get("point"))
        box = data.get("bbox_2d")
        if point is None and isinstance(box, list) and len(box) == 4 and all(_number(v) for v in box):
            point = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]
        if point is None:
            if "point_2d" in data or data.get("reason"):
                return {"x": None, "y": None, "label": "", "reason": str(data.get("reason") or MISSING)[:40]}
            continue
        if isinstance(point, list) and len(point) == 2 and all(_number(v) and 0 <= v <= SCALE for v in point):
            return {"x": float(point[0]), "y": float(point[1]), "label": str(data.get("label") or "")[:80], "reason": ""}
    return None


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def to_screen(point: dict, width: int, height: int) -> tuple[int, int] | None:
    if point.get("x") is None:
        return None
    return (min(width - 1, round(point["x"] * width / SCALE)), min(height - 1, round(point["y"] * height / SCALE)))


def fitted(width: int, height: int) -> tuple[int, int]:
    """Size to scale a screenshot to before asking: what the model saw in training, never enlarged."""
    factor = min(1.0, (MAX_PIXELS / max(1, width * height)) ** 0.5)
    return max(1, int(width * factor)), max(1, int(height * factor))


def models(db: Any) -> list[dict]:
    """Deployed click models, best first: ``{"model" (name in Ollama), "label", "job_id", "device", "hits" (percent on unseen
    screens, ``None`` if not measured), "traps", "traps_clicked"}``."""
    out = []
    for row in db.q("SELECT id, name, params, result, model_name, device, finished_at FROM ft_jobs WHERE status = 'fertig' "
                    "AND model_name != '' AND params LIKE '%\"bilder\"%' ORDER BY finished_at DESC"):
        try:
            params, result = json.loads(row["params"] or "{}"), json.loads(row["result"] or "{}")
        except ValueError:
            continue
        if not params.get("bilder") or not result.get("deployed"):
            continue
        score = result.get("klick_eval") or {}
        out.append({"model": row["model_name"], "label": result.get("label") or row["name"], "job_id": row["id"],
                    "device": row["device"], "hits": score.get("after"), "traps": score.get("traps"),
                    "traps_clicked": score.get("traps_clicked")})
    return sorted(out, key=lambda m: -(m["hits"] if m["hits"] is not None else -1))  # stable: the newest of equals first


# --- Score ---------------------------------------------------------------------------------------------------------
def right(text: str, case: dict) -> bool:
    """``case``: ``{"box": [x, y, w, h] | None, "grund": str, "breite": int, "hoehe": int}``. Right is a click inside the
    element, or no click at all where none belongs."""
    point = parse(text)
    if point is None:
        return False
    if not case.get("box"):
        return point["x"] is None
    spot = to_screen(point, case["breite"], case["hoehe"])
    if spot is None:
        return False
    x, y, w, h = case["box"]
    return x <= spot[0] <= x + w and y <= spot[1] <= y + h


def evaluate(cases: list[dict], before: list[str], after: list[str]) -> dict:
    rows = []
    for case, old, new in zip(cases, before, after):
        rows.append({"frage": case["prompt"], "ziel": case.get("name") or "", "grund": case.get("grund") or "",
                     "box": case.get("box"), "bild": case.get("bild"), "breite": case["breite"], "hoehe": case["hoehe"],
                     "vorher": _shown(old, case), "nachher": _shown(new, case)})
    count = len(rows)
    share = {k: round(100 * sum(r[k]["ok"] for r in rows) / count) if count else 0 for k in ("vorher", "nachher")}
    # A wrong click is worse than none: clicks where the model should have stayed away
    traps = [(c, n) for c, n in zip(cases, after) if not c.get("box")]
    wrong = sum(1 for c, n in traps if (parse(n) or {}).get("x") is not None)
    return {"count": count, "before": share["vorher"], "after": share["nachher"], "traps": len(traps),
            "traps_clicked": wrong, "rows": rows}


def _shown(text: str, case: dict) -> dict:
    point = parse(text)
    spot = to_screen(point, case["breite"], case["hoehe"]) if point else None
    return {"ok": right(text, case), "punkt": list(spot) if spot else None,
            "text": "" if spot else (point or {}).get("reason") or str(text or "")[:80]}


def with_picture(row: dict, example: dict) -> dict:
    """Training row of a click example: the drawing instructions travel along, the training PC makes the picture."""
    extra = example.get("extra")
    if not extra or "klick" not in extra:
        return row
    data = json.loads(extra) if isinstance(extra, str) else extra
    return {**row, "bild": data["image"]} if data.get("klick") and data.get("image") else row


def cases(rows: list[dict], system: str, limit: int = MAX_CASES) -> list[dict]:
    """Screens to test on, evenly from the whole list so that every kind is there."""
    found = []
    for row in rows:
        extra = row.get("extra")
        if not extra or "klick" not in extra:
            continue
        data = json.loads(extra) if isinstance(extra, str) else extra
        found.append({"id": row.get("id"), "prompt": row["prompt"], "bild": data["image"], **data["klick"],
                      "breite": int(data["image"]["breite"]), "hoehe": int(data["image"]["hoehe"]),
                      "messages": [{"role": "system", "content": system or SYSTEM}, {"role": "user", "content": row["prompt"]}]})
    step = max(1.0, len(found) / limit)
    return [found[int(i * step)] for i in range(min(limit, len(found)))]


def for_worker(items: list[dict]) -> list[dict]:
    return [{"messages": c["messages"], "bild": c["bild"], "box": c.get("box")} for c in items]


def attach(result: dict, items: list[dict], out: dict) -> None:
    before, after = out.get("klicks_before") or [], out.get("klicks_after") or []
    if items and len(before) == len(after) == len(items):
        result["klick_eval"] = evaluate(items, [str(b) for b in before], [str(a) for a in after])


def shown(result: dict, job_id: str) -> dict:
    """For the job page: the drawing instructions stay on the server, the page gets the address of the picture."""
    rows = [{**row, "bild": f"/api/finetune/jobs/{job_id}/klick/{i}" if row.get("bild") else ""}
            for i, row in enumerate(result.get("rows") or [])]
    return {**result, "rows": rows}


def image_tokens(spec: dict) -> int:
    """How many tokens a picture takes in training (one per 32 × 32 points after scaling down)."""
    return max(1, int(min(MAX_PIXELS, int(spec.get("breite") or 1440) * int(spec.get("hoehe") or 900)) / 1024))
