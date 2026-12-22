"""Skill-Editor (2026-12-10).

Ein Skill besteht aus Name, Kurzbeschreibung (steht im Systemprompt) und Anleitung (wird erst bei Bedarf geladen) –
dazu jetzt in ``skills.extra`` (JSON):

* ``inputs``: Eingaben, die der Skill braucht (Name, Typ, Pflicht, Vorgabe, Auswahl) – Ægis fragt fehlende nach.
* ``steps``: Ablauf in nummerierten Schritten.
* ``tools``: Werkzeuge, die der Skill benutzt (Hinweis an das Modell und Prüfung „ist eingeschaltet?“).
* ``connectors`` / ``wallets``: Konnektoren und Wallets, mit denen der Skill arbeitet (Zugangsdaten bleiben im Tresor).
* ``resources``: beliebig viele Zusatztexte (Preislisten, Vorlagen, Beispiele), die Ægis einzeln nachlädt.
* ``triggers``: Beispielsätze, wann der Skill passt. ``output``: wie das Ergebnis aussehen soll.
* ``access``: wer ihn benutzen darf (alle oder nur Admins), über Telegram ja/nein, vorher nachfragen.
* ``color``, ``category``: Darstellung auf der Skills-Seite.

Grenzen sind großzügig (Anleitung und jede Ressource bis 200.000 Zeichen, 40 Ressourcen, 40 Eingaben, 60 Schritte),
damit auch lange Handbücher hineinpassen – im Systemprompt steht weiterhin nur die Kurzbeschreibung.
Jede gespeicherte Fassung landet in ``skill_versions`` und lässt sich zurückholen. Export/Import als ZIP mit
``SKILL.md`` (Frontmatter name/description wie Agent Skills), ``resources/*.md`` und ``aegis.json``.
"""
from __future__ import annotations

import io
import json
import re
import secrets
import zipfile
from typing import Any

from ..core import Core
from ..db import now

MAX_TEXT = 200_000
MAX_RESOURCES = 40
MAX_INPUTS = 40
MAX_STEPS = 60
KEEP_VERSIONS = 60
INPUT_TYPES = {"text": "Text", "text_lang": "Langer Text", "zahl": "Zahl", "datum": "Datum", "auswahl": "Auswahl",
               "ja_nein": "Ja/Nein", "email": "E-Mail-Adresse", "link": "Link", "betrag": "Geldbetrag"}
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


class SkillEditError(Exception):
    pass


def extra_of(skill: dict) -> dict:
    try:
        data = json.loads(skill.get("extra") or "{}")
    except (TypeError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def access_of(skill: dict) -> dict:
    access = extra_of(skill).get("access") or {}
    return {"everyone": access.get("everyone", True), "telegram": access.get("telegram", True),
            "confirm": bool(access.get("confirm", False))}


def may_use(skill: dict, user: dict | None, channel: str = "web") -> bool:
    if user is None:
        return True
    access = access_of(skill)
    if user.get("role") != "admin" and not access["everyone"]:
        return False
    if channel == "telegram" and not access["telegram"]:
        return False
    return True


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return str(value or "").replace("\r\n", "\n").strip()[:limit]


def clean_extra(core: Core, raw: dict | None) -> dict:
    raw = raw or {}
    out: dict[str, Any] = {}
    if raw.get("color") and _COLOR.match(str(raw["color"])):
        out["color"] = str(raw["color"]).lower()
    if raw.get("category"):
        out["category"] = _text(raw["category"], 40)
    out["triggers"] = [_text(t, 300) for t in (raw.get("triggers") or []) if _text(t, 300)][:20]
    out["output"] = _text(raw.get("output"), 4000)
    inputs, seen = [], set()
    for item in (raw.get("inputs") or [])[:MAX_INPUTS]:
        name = re.sub(r"[^a-z0-9_]", "_", _text(item.get("name"), 40).lower().replace("ä", "ae").replace("ö", "oe")
                      .replace("ü", "ue").replace("ß", "ss")).strip("_")
        if not name or not _NAME.match(name) or name in seen:
            continue
        seen.add(name)
        kind = item.get("type") if item.get("type") in INPUT_TYPES else "text"
        entry = {"name": name, "label": _text(item.get("label"), 80) or name, "type": kind,
                 "required": bool(item.get("required")), "default": _text(item.get("default"), 500),
                 "help": _text(item.get("help"), 300)}
        if kind == "auswahl":
            entry["options"] = [_text(o, 80) for o in (item.get("options") or []) if _text(o, 80)][:40]
        inputs.append(entry)
    out["inputs"] = inputs
    out["steps"] = [{"title": _text(s.get("title"), 120), "text": _text(s.get("text"), 8000)}
                    for s in (raw.get("steps") or [])[:MAX_STEPS] if _text(s.get("title"), 120) or _text(s.get("text"), 8000)]
    from .tools import TOOLS_BY_NAME

    out["tools"] = [t for t in dict.fromkeys(raw.get("tools") or []) if t in TOOLS_BY_NAME][:80]
    known_c = {r["id"] for r in core.db.q("SELECT id FROM connectors")}
    known_w = {r["id"] for r in core.db.q("SELECT id FROM wallets")}
    out["connectors"] = [c for c in dict.fromkeys(raw.get("connectors") or []) if c in known_c]
    out["wallets"] = [w for w in dict.fromkeys(raw.get("wallets") or []) if w in known_w]
    resources, names = [], set()
    for item in (raw.get("resources") or [])[:MAX_RESOURCES]:
        name = _text(item.get("name"), 80)
        content = _text(item.get("content"))
        if not name or name.lower() in names:
            continue
        names.add(name.lower())
        resources.append({"name": name, "content": content})
    out["resources"] = resources
    access = raw.get("access") or {}
    out["access"] = {"everyone": bool(access.get("everyone", True)), "telegram": bool(access.get("telegram", True)),
                     "confirm": bool(access.get("confirm", False))}
    return out


def snapshot(core: Core, skill: dict, user: dict | None) -> None:
    """Die bisherige Fassung sichern (vor jeder Änderung)."""
    data = {k: skill.get(k) for k in ("name", "description", "instructions", "icon", "enabled", "kind", "config", "extra")}
    core.db.x("INSERT INTO skill_versions(id, skill_id, ts, user_id, snapshot) VALUES(?,?,?,?,?)",
              (secrets.token_hex(8), skill["id"], now(), (user or {}).get("id"), json.dumps(data, ensure_ascii=False)))
    old = core.db.q("SELECT id FROM skill_versions WHERE skill_id = ? ORDER BY ts DESC LIMIT -1 OFFSET ?",
                    (skill["id"], KEEP_VERSIONS))
    for row in old:
        core.db.x("DELETE FROM skill_versions WHERE id = ?", (row["id"],))


def versions(core: Core, skill_id: int) -> list[dict]:
    out = []
    for row in core.db.q("SELECT v.id, v.ts, v.snapshot, u.name AS user_name FROM skill_versions v LEFT JOIN users u "
                         "ON u.id = v.user_id WHERE v.skill_id = ? ORDER BY v.ts DESC", (skill_id,)):
        data = json.loads(row["snapshot"])
        out.append({"id": row["id"], "ts": row["ts"], "user": row["user_name"] or "", "name": data.get("name"),
                    "chars": len(data.get("instructions") or ""),
                    "resources": len((json.loads(data.get("extra") or "{}") or {}).get("resources") or [])})
    return out


def restore(core: Core, skill: dict, version_id: str, user: dict) -> dict:
    row = core.db.one("SELECT snapshot FROM skill_versions WHERE id = ? AND skill_id = ?", (version_id, skill["id"]))
    if not row:
        raise SkillEditError("Diese Fassung gibt es nicht.")
    data = json.loads(row["snapshot"])
    snapshot(core, skill, user)
    core.db.x("UPDATE skills SET name = ?, description = ?, instructions = ?, icon = ?, extra = ?, updated_at = ? "
              "WHERE id = ?", (data["name"], data["description"], data["instructions"], data["icon"],
                               data.get("extra") or "", now(), skill["id"]))
    core.audit("skill_wiederhergestellt", f"{data['name']} ({version_id})", user)
    return core.db.one("SELECT * FROM skills WHERE id = ?", (skill["id"],))


# --- Für das Modell ------------------------------------------------------------------------------------------------
def instructions_for(core: Core, skill: dict, resource: str = "") -> dict:
    """Was ``load_skill`` zurückgibt: Anleitung + Eingaben, Ablauf, Werkzeuge, Konnektoren, Wallets, Ressourcen."""
    extra = extra_of(skill)
    if resource:
        for item in extra.get("resources") or []:
            if item["name"].lower() == resource.strip().lower():
                return {"skill": skill["name"], "ressource": item["name"], "inhalt": item["content"]}
        return {"fehler": f"Der Skill „{skill['name']}“ hat keine Ressource „{resource}“.",
                "ressourcen": [r["name"] for r in extra.get("resources") or []]}
    out: dict[str, Any] = {"skill": skill["name"], "anleitung": skill["instructions"]}
    if extra.get("inputs"):
        out["eingaben"] = [{"name": i["name"], "bedeutung": i["label"], "typ": INPUT_TYPES[i["type"]],
                            **({"pflicht": True} if i["required"] else {}), **({"vorgabe": i["default"]} if i["default"] else {}),
                            **({"auswahl": i["options"]} if i.get("options") else {}), **({"hinweis": i["help"]} if i["help"] else {})}
                           for i in extra["inputs"]]
        out["eingaben_hinweis"] = ("Fehlt eine Pflicht-Eingabe in der Nachricht des Nutzers, frag einmal gezielt danach "
                                   "(alle fehlenden in einer Frage). Vorgaben nimmst du, wenn nichts gesagt wurde.")
    if extra.get("steps"):
        out["ablauf"] = [f"{n}. {s['title']}" + (f": {s['text']}" if s["text"] else "") for n, s in enumerate(extra["steps"], 1)]
    if extra.get("output"):
        out["ergebnis"] = extra["output"]
    if extra.get("tools"):
        from .tools import TOOLS_BY_NAME

        disabled = core.disabled_tools()
        out["werkzeuge"] = [f"{t} ({TOOLS_BY_NAME[t].label})" + (" – AUSGESCHALTET, sag dem Nutzer Bescheid" if t in disabled else "")
                            for t in extra["tools"] if t in TOOLS_BY_NAME]
    if extra.get("connectors"):
        from ..tresor import connectors

        rows = [r for r in core.db.q("SELECT * FROM connectors WHERE enabled = 1") if r["id"] in extra["connectors"]]
        out["konnektoren"] = connectors.describe_for_model(core, rows)
        out["konnektoren_hinweis"] = "Aufruf mit dem Werkzeug konnektor (konnektor=Name, befehl=…, werte={…})."
    if extra.get("wallets"):
        from ..tresor import geldsperre

        rows = [r for r in core.db.q("SELECT * FROM wallets") if r["id"] in extra["wallets"]]
        out["wallets"] = [{"wallet": r["name"], "gesperrt": bool(r["locked"]), "aus": not r["enabled"],
                           "grenze_je_zahlung_eur": geldsperre.limits_of(r)["pro_zahlung"],
                           "grenze_heute_eur": geldsperre.limits_of(r)["pro_tag"]} for r in rows]
        out["wallets_hinweis"] = ("Zahlungen nur mit dem Werkzeug wallet (aktion=zahlen). Die Geldsperre prüft im Code; "
                                  "wird eine Grenze gerissen, sperrt sie die Wallet – versuche nie, Grenzen zu umgehen.")
    if extra.get("resources"):
        out["ressourcen"] = [{"name": r["name"], "zeichen": len(r["content"])} for r in extra["resources"]]
        out["ressourcen_hinweis"] = "Eine Ressource liest du mit load_skill(slug, ressource=Name), wenn du sie brauchst."
    if access_of(skill)["confirm"]:
        out["vorher_fragen"] = "Bevor du mit diesem Skill etwas veränderst oder verschickst, frag den Nutzer einmal kurz."
    return out


# --- Export / Import -----------------------------------------------------------------------------------------------
def _slugify(text: str) -> str:
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
    return re.sub(r"[^a-z0-9]+", "-", text.lower().translate(table)).strip("-")[:60] or "ressource"


def export_zip(skill: dict) -> bytes:
    extra = extra_of(skill)
    desc = skill["description"].replace("\n", " ")
    md = f"---\nname: {skill['slug']}\ndescription: {desc}\n---\n\n# {skill['name']}\n\n{skill['instructions']}\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{skill['slug']}/SKILL.md", md)
        for item in extra.get("resources") or []:
            archive.writestr(f"{skill['slug']}/resources/{_slugify(item['name'])}.md", f"# {item['name']}\n\n{item['content']}\n")
        meta = {"aegis": 1, "name": skill["name"], "icon": skill["icon"],
                **{k: v for k, v in extra.items() if k not in ("resources", "connectors", "wallets")}}
        archive.writestr(f"{skill['slug']}/aegis.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return buffer.getvalue()


def _frontmatter(text: str) -> tuple[dict, str]:
    text = text.lstrip("﻿")
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    head, body = text[3:end], text[end + 4:]
    meta = {}
    for line in head.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() and not line.startswith(" "):
            meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body.lstrip("\n")


def parse_import(filename: str, data: bytes) -> dict:
    """Liefert die Felder für einen neuen Skill aus einer SKILL.md oder einem ZIP (Ægis- oder Agent-Skills-Format)."""
    resources, meta_json, md = [], {}, ""
    if filename.lower().endswith(".zip") or data[:2] == b"PK":
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise SkillEditError("Das ZIP lässt sich nicht öffnen.") from exc
        names = [n for n in archive.namelist() if not n.endswith("/") and "__MACOSX" not in n]
        if sum(archive.getinfo(n).file_size for n in names) > 20 * 1024 * 1024:
            raise SkillEditError("Das ZIP ist zu groß (höchstens 20 MB entpackt).")
        skill_md = next((n for n in names if n.rsplit("/", 1)[-1].upper() == "SKILL.MD"), None)
        if not skill_md:
            raise SkillEditError("Im ZIP fehlt eine SKILL.md.")
        md = archive.read(skill_md).decode("utf-8", "replace")
        root = skill_md.rsplit("/", 1)[0] + "/" if "/" in skill_md else ""
        for name in names:
            if name == skill_md or not name.startswith(root):
                continue
            rel = name[len(root):]
            if rel == "aegis.json":
                try:
                    meta_json = json.loads(archive.read(name))
                except ValueError:
                    meta_json = {}
                continue
            if rel.lower().endswith((".md", ".txt", ".csv", ".json", ".py", ".js", ".html", ".yaml", ".yml", ".sh", ".sql")):
                content = archive.read(name).decode("utf-8", "replace")
                title = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                first = content.lstrip().splitlines()[0] if content.strip() else ""
                if first.startswith("# ") and rel.lower().endswith(".md"):
                    title = first[2:].strip()
                    content = content.lstrip()[len(first):].lstrip("\n")
                resources.append({"name": title[:80], "content": content[:MAX_TEXT]})
    else:
        md = data.decode("utf-8", "replace")
    meta, body = _frontmatter(md)
    title = meta_json.get("name") or ""
    lines = body.splitlines()
    if lines and lines[0].startswith("# "):
        title = title or lines[0][2:].strip()
        body = "\n".join(lines[1:]).lstrip("\n")
    name = title or meta.get("name", "").replace("-", " ").strip().capitalize() or "Importierter Skill"
    description = meta.get("description") or (body.strip().splitlines() or [""])[0][:240]
    if not body.strip():
        raise SkillEditError("Die SKILL.md enthält keine Anleitung.")
    extra = {k: v for k, v in meta_json.items() if k in ("color", "category", "triggers", "inputs", "steps", "tools",
                                                         "output", "access")}
    extra["resources"] = resources[:MAX_RESOURCES]
    return {"name": name[:80], "description": description[:500], "instructions": body.strip()[:MAX_TEXT],
            "icon": meta_json.get("icon") or "spark", "extra": extra}
