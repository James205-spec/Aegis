"""Die Schritte eines Desktop-Zugriffs: prüfen, vereinheitlichen und für die Bestätigung beschreiben.

Erlaubt ist nur, was hier steht. Programme, mit denen man Befehle ausführt (Terminal, PowerShell, Eingabeaufforderung,
Skript-Editoren, Registrierungs-Editor), öffnet Ægis nie – auch nicht mit Erlaubnis. Ebenso keine Tastenkürzel, die
solche Programme oder einen Ausführen-Dialog aufrufen, und keine Programmdateien (.exe, .sh, .app …) über „Öffnen“.
"""
from __future__ import annotations

import re
from pathlib import Path


class ZugriffError(Exception):
    pass


RECHTE = {
    "sehen": "Bildschirm sehen und offene Programme auflisten",
    "programme": "Programme, Dateien und Webseiten öffnen und schließen",
    "bedienen": "Tippen, Tasten drücken und klicken",
}
# aktion: (Recht, kurze Bezeichnung)
AKTIONEN = {
    "bildschirm": ("sehen", "Bildschirmfoto"),
    "fenster": ("sehen", "Offene Programme und Fenster"),
    "programme": ("sehen", "Installierte Programme"),
    "elemente": ("sehen", "Bedienelemente des vorderen Fensters"),
    "oeffnen": ("programme", "Programm öffnen"),
    "datei": ("programme", "Datei, Ordner oder Webseite öffnen"),
    "vordergrund": ("programme", "Programm nach vorn holen"),
    "beenden": ("programme", "Programm beenden"),
    "browser": ("programme", "Webseite im Browser von Ægis öffnen"),
    "tippen": ("bedienen", "Text eintippen"),
    "tasten": ("bedienen", "Tasten drücken"),
    "klicken": ("bedienen", "Klicken"),
    "scrollen": ("bedienen", "Scrollen"),
    "ziehen": ("bedienen", "Mit der Maus ziehen"),
    "zeigen": ("bedienen", "Mit der Maus auf etwas zeigen"),
    "einfuegen": ("bedienen", "Text über die Zwischenablage einfügen"),
    "kopieren": ("bedienen", "Markierten Text kopieren und lesen"),
    "auswaehlen": ("bedienen", "Eintrag in einem Aufklappmenü wählen"),
    "seite": ("sehen", "Text der offenen Webseite lesen"),
    "zusehen": ("sehen", "Zusehen, bis sich nichts mehr ändert"),
    "warten": ("", "Kurz warten"),
    "ablauf": ("", "Gespeicherten Ablauf wiederholen"),  # first line of a repeated workflow (D16), does nothing itself
}
WEITERE_RECHTE = {"kopieren": ("sehen",)}  # reads what is on the screen
ALIASE = {
    "scroll": "scrollen", "rollen": "scrollen", "blaettern": "scrollen", "drag": "ziehen", "drag_and_drop": "ziehen",
    "verschieben": "ziehen", "hover": "zeigen", "mauszeiger": "zeigen", "paste": "einfuegen", "copy": "kopieren",
    "seitentext": "seite", "lesen": "seite", "webseite_lesen": "seite", "chrome": "browser", "edge": "browser",
    "watch": "zusehen", "beobachten": "zusehen", "warten_bis_ruhe": "zusehen",
    "select": "auswaehlen", "waehlen": "auswaehlen",
    "screenshot": "bildschirm", "bildschirmfoto": "bildschirm", "foto": "bildschirm", "ansehen": "bildschirm",
    "sehen": "bildschirm", "fenster_liste": "fenster", "laufende": "fenster", "offen": "fenster",
    "installiert": "programme", "bedienelemente": "elemente", "knoepfe": "elemente", "ui": "elemente",
    "elemente_lesen": "elemente", "apps": "programme", "programm_oeffnen": "oeffnen", "starten": "oeffnen",
    "start": "oeffnen", "open": "oeffnen", "app": "oeffnen", "url": "datei", "webseite": "datei", "ordner": "datei",
    "link": "datei", "nach_vorn": "vordergrund", "fokus": "vordergrund", "aktivieren": "vordergrund",
    "schliessen": "beenden", "quit": "beenden", "text": "tippen", "schreiben": "tippen", "eingeben": "tippen",
    "type": "tippen", "taste": "tasten", "tastenkombination": "tasten", "kuerzel": "tasten", "hotkey": "tasten",
    "klick": "klicken", "click": "klicken", "pause": "warten", "sleep": "warten",
}
MAX_SCHRITTE = 12
MAX_ABLAUF = 40  # a saved workflow; nobody but the owner saves one, and its card shows every step
# Steps that change something on the screen – after them the computer reports what changed (nightly list D7)
HANDELN = ("oeffnen", "datei", "browser", "vordergrund", "beenden", "tippen", "tasten", "klicken", "scrollen",
           "ziehen", "zeigen", "einfuegen", "auswaehlen")
# Input goes to whatever is in front – never into a blocked program that happens to be open there (0.104.0)
EINGABEN = ("tippen", "tasten", "klicken", "scrollen", "ziehen", "zeigen", "einfuegen", "kopieren", "auswaehlen")
MAX_TEXT = 2000
MAX_EINFUEGEN = 20000
MAX_WARTEN = 10
MAX_ZUSEHEN = 20

# Programme, die Befehle ausführen oder das System umbauen – nie, auch nicht mit Erlaubnis
GESPERRT = re.compile(
    r"terminal|iterm|warp\b|alacritty|kitty\b|hyper\b|powershell|pwsh|\bcmd\b|cmd\.exe|eingabeaufforderung|"
    r"command prompt|windows ?terminal|^wt(?:\.exe)?$|conhost|regedit|registrier|skript.?editor|script ?editor|"
    r"automator|osascript|\bbash\b|\bzsh\b|\bsh\b|wscript|cscript|mshta|rundll32|wsl\b|ubuntu|gpedit|"
    r"gruppenrichtlinie|\bdiskpart\b|festplattendienstprogramm|disk utility|kurzbefehle|shortcuts|"
    r"taskschd|aufgabenplanung|ghostty|wezterm|mintty|putty|git.?bash|termius|cygwin", re.IGNORECASE)
# Tastenkürzel, die einen Ausführen-Dialog, Spotlight (startet beliebige Programme) oder ein Terminal öffnen
GESPERRTE_TASTEN = {("win", "r"), ("win", "x"), ("cmd", "space"), ("alt", "ctrl", "t"),
                    ("ctrl", "shift", "esc"), ("alt", "ctrl", "delete")}
# Programmdateien und Skripte öffnet „datei“ nie
PROGRAMM_ENDUNGEN = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".msi",
                     ".msp", ".scr", ".lnk", ".reg", ".hta", ".cpl", ".sh", ".command", ".tool", ".zsh", ".bash",
                     ".py", ".pl", ".rb", ".app", ".pkg", ".dmg", ".scpt", ".applescript", ".workflow", ".jar",
                     ".terminal", ".url", ".webloc", ".shortcut"}
TASTEN = {
    "cmd": "cmd", "command": "cmd", "⌘": "cmd", "befehl": "cmd", "ctrl": "ctrl", "control": "ctrl", "strg": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt", "⌥": "alt", "shift": "shift", "umschalt": "shift", "⇧": "shift",
    "win": "win", "windows": "win", "super": "win", "meta": "win",
    "enter": "enter", "return": "enter", "eingabe": "enter", "tab": "tab", "esc": "esc", "escape": "esc",
    "space": "space", "leertaste": "space", "leer": "space", "backspace": "backspace", "rueck": "backspace",
    "delete": "delete", "entf": "delete", "del": "delete", "up": "up", "hoch": "up", "oben": "up", "down": "down",
    "runter": "down", "unten": "down", "left": "left", "links": "left", "right": "right", "rechts": "right",
    "home": "home", "pos1": "home", "end": "end", "ende": "end", "pageup": "pageup", "bildauf": "pageup",
    "pagedown": "pagedown", "bildab": "pagedown",
}
MODIFIER = ("cmd", "ctrl", "alt", "shift", "win")
ANZEIGE = {"cmd": "Cmd", "ctrl": "Strg", "alt": "Alt", "shift": "Umschalt", "win": "Win", "enter": "Enter",
           "tab": "Tab", "esc": "Esc", "space": "Leertaste", "backspace": "Rücktaste", "delete": "Entf",
           "up": "↑", "down": "↓", "left": "←", "right": "→", "home": "Pos1", "end": "Ende", "pageup": "Bild ↑",
           "pagedown": "Bild ↓"}


def _norm(text: object) -> str:
    out = str(text or "").strip().lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), (" ", "_"), ("-", "_")):
        out = out.replace(a, b)
    return out


def tasten(spec: object) -> list[str]:
    """„Cmd+S“, „strg + umschalt + n“, ["ctrl", "c"] → ["cmd", "s"]. Buchstaben, Ziffern, F1–F12 und benannte Tasten."""
    parts = spec if isinstance(spec, list) else re.split(r"\s*\+\s*|\s+", str(spec or "").strip())
    out: list[str] = []
    for raw in parts:
        part = str(raw).strip().lower()
        if not part:
            continue
        key = TASTEN.get(part) or (part if re.fullmatch(r"[a-z0-9]|f(?:[1-9]|1[0-2])", part) else "")
        if not key:
            raise ZugriffError(f"Unbekannte Taste „{raw}“. Möglich: Cmd, Strg, Alt, Umschalt, Win, Enter, Tab, Esc, "
                               "Leertaste, Pfeiltasten, F1–F12, Buchstaben und Ziffern.")
        if key not in out:
            out.append(key)
    if not out:
        raise ZugriffError("Welche Tasten? Zum Beispiel „Cmd+S“ oder „Strg+C“.")
    if len(out) > 4:
        raise ZugriffError("Höchstens vier Tasten auf einmal.")
    mods = sorted(k for k in out if k in MODIFIER)
    rest = [k for k in out if k not in MODIFIER]
    combo = tuple(sorted(mods + rest))
    if any(tuple(sorted(block)) == combo for block in GESPERRTE_TASTEN):
        raise ZugriffError("Diese Tastenkombination öffnet einen Ausführen-Dialog, Spotlight oder ein Terminal – das "
                           "macht Ægis nicht. Programme öffnet Ægis mit dem Schritt „oeffnen“.")
    return mods + rest


def _programm(name: object) -> str:
    name = str(name or "").strip().strip("„“\"'")
    if not name:
        raise ZugriffError("Welches Programm? Zum Beispiel „Rechner“, „Safari“, „Excel“ oder „Notepad“.")
    if len(name) > 80 or re.search(r"[\\/;&|`$<>\n]", name):
        raise ZugriffError("Programme gibt Ægis nur mit ihrem Namen an, ohne Pfad oder Sonderzeichen.")
    if GESPERRT.search(name):
        raise ZugriffError(f"„{name}“ führt Befehle aus oder verändert das System – solche Programme öffnet Ægis nie, "
                           "auch nicht mit Erlaubnis.")
    return name


def _ziel(value: object) -> str:
    ziel = str(value or "").strip().strip("„“\"'")
    if not ziel:
        raise ZugriffError("Was soll geöffnet werden? Ein Pfad im Benutzerordner oder eine Webadresse (https://…).")
    if len(ziel) > 600 or "\n" in ziel:
        raise ZugriffError("Der Pfad oder die Adresse ist zu lang.")
    if re.match(r"^[a-z][a-z0-9+.-]*://", ziel, re.IGNORECASE) or ziel.lower().startswith("www."):
        if ziel.lower().startswith("www."):
            ziel = "https://" + ziel
        if not re.match(r"^https?://[^\s]+$", ziel, re.IGNORECASE):
            raise ZugriffError("Webseiten öffnet Ægis nur mit http:// oder https://.")
        return ziel
    if re.match(r"^[a-z][a-z0-9+.-]*:", ziel, re.IGNORECASE) and not re.match(r"^[a-z]:[\\/]", ziel, re.IGNORECASE):
        raise ZugriffError("Nur Dateien, Ordner und Webseiten (http/https) – keine anderen Adressarten.")
    if Path(ziel.rstrip("/\\")).suffix.lower() in PROGRAMM_ENDUNGEN:
        raise ZugriffError("Programmdateien und Skripte öffnet Ægis nicht. Programme startet der Schritt „oeffnen“.")
    return ziel


def _zahl(value: object, name: str, low: int, high: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        raise ZugriffError(f"{name} muss eine Zahl sein.") from None
    if not low <= number <= high:
        raise ZugriffError(f"{name} muss zwischen {low} und {high} liegen.")
    return number


def _element(name: object, rolle: object = None, nummer: object = None) -> dict:
    """Click by element name (nightly list D6): the target computer looks the name up in the accessibility tree of the
    front window and clicks its centre – no screenshot and no coordinates needed."""
    name = re.sub(r"\s+", " ", str(name or "")).strip().strip("„“\"'")
    if not name:
        raise ZugriffError("Welcher Knopf? Zum Beispiel {\"aktion\": \"klicken\", \"element\": \"Speichern\"}.")
    if len(name) > 120:
        raise ZugriffError("Der Name des Elements ist zu lang (höchstens 120 Zeichen).")
    if GESPERRT.search(name):
        raise ZugriffError(f"„{name}“ führt Befehle aus oder verändert das System – darauf klickt Ægis nie, auch nicht "
                           "mit Erlaubnis.")
    out: dict = {"element": name}
    if rolle is not None and str(rolle).strip():
        out["rolle"] = re.sub(r"\s+", " ", str(rolle)).strip()[:40]
    if nummer is not None and str(nummer).strip():
        out["nummer"] = _zahl(nummer, "nummer", 1, 60)
    return out


RICHTUNGEN = {"up": "hoch", "oben": "hoch", "down": "runter", "unten": "runter", "left": "links", "right": "rechts"}


def _nach(raw: dict) -> dict:
    """Where to drag: „nach“ is a name or „x,y“; ``nach_x``/``nach_y`` work as well."""
    target = raw.get("nach") if raw.get("nach") is not None else raw.get("ziel")
    point = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[,;x ]\s*(-?\d+(?:\.\d+)?)\s*", str(target or ""))
    if point or raw.get("nach_x") is not None:
        x, y = point.groups() if point else (raw.get("nach_x"), raw.get("nach_y"))
        return {"nach_x": _zahl(x, "nach x", -20000, 20000), "nach_y": _zahl(y, "nach y", -20000, 20000)}
    if target is None or not str(target).strip():
        raise ZugriffError("Wohin ziehen? „nach“ ist der Name eines Elements oder „x,y“.")
    return {"nach": _element(target)["element"]}


def _stelle(raw: dict, act: str) -> dict:
    """Where: an element by name, or a point of the last screenshot."""
    name = raw.get("element") if raw.get("element") is not None else raw.get("knopf")
    if name is not None and str(name).strip() and raw.get("x") is None:
        return _element(name, raw.get("rolle"), raw.get("nummer"))
    if raw.get("x") is None and raw.get("y") is None and act == "scrollen":
        return {}  # where the pointer is
    # negative: a control beside the picture when the last screenshot showed only the front window
    return {"x": _zahl(raw.get("x"), "x", -20000, 20000), "y": _zahl(raw.get("y"), "y", -20000, 20000)}


def _text(raw: dict, limit: int, what: str) -> str:
    text = str(raw.get("text") if raw.get("text") is not None else "")
    if not text:
        raise ZugriffError(f"Welcher Text soll {what} werden?")
    if len(text) > limit:
        raise ZugriffError(f"Höchstens {limit} Zeichen auf einmal" +
                           (" eintippen – längere Texte mit „einfuegen“." if limit == MAX_TEXT else " einfügen."))
    return text


def _merkmale(raw: dict) -> dict:
    """What a recorded step knows about its place (nightly list D16): the program that was in front, the size of its
    window (then ``x``/``y`` count from the corner of the window), and whether to wait for a quiet screen first. All of
    it only makes a step stricter."""
    out: dict = {}
    if name := str(raw.get("in") or "").strip()[:120]:
        out["in"] = name
    if frame := raw.get("rahmen"):
        if not isinstance(frame, list) or len(frame) != 2:
            raise ZugriffError("„rahmen“ ist [Breite, Höhe].")
        out["rahmen"] = [_zahl(frame[0], "rahmen", 1, 20000), _zahl(frame[1], "rahmen", 1, 20000)]
    if raw.get("ruhe"):
        out["ruhe"] = True
    return out


def schritt(raw: dict) -> dict:
    """Einen Schritt prüfen und in die feste Form bringen."""
    if not isinstance(raw, dict):
        raise ZugriffError("Jeder Schritt ist ein Objekt mit „aktion“.")
    act = _norm(raw.get("aktion") or raw.get("action") or raw.get("art"))
    act = ALIASE.get(act, act)
    if act not in AKTIONEN:
        raise ZugriffError(f"Unbekannter Schritt „{raw.get('aktion')}“. Möglich: " + ", ".join(AKTIONEN) + ".")
    out: dict = {"aktion": act}
    if act == "bildschirm":
        if _norm(raw.get("bereich")) in ("fenster", "vorderes_fenster", "window", "programm"):
            out["bereich"] = "fenster"
        elif _norm(raw.get("bereich")) in ("alle", "alles", "gesamt", "alle_bildschirme", "all"):
            out["bereich"] = "alle"
        elif raw.get("nummer"):  # which monitor (nightly list D17); without: the one with the front window
            out["nummer"] = _zahl(raw["nummer"], "nummer", 1, 16)
    elif act in ("oeffnen", "vordergrund", "beenden"):
        out["programm"] = _programm(raw.get("programm") or raw.get("name") or raw.get("app"))
        if act == "oeffnen" and (raw.get("ziel") or raw.get("datei")):
            out["ziel"] = _ziel(raw.get("ziel") or raw.get("datei"))
    elif act == "datei":
        out["ziel"] = _ziel(raw.get("ziel") or raw.get("pfad") or raw.get("url") or raw.get("datei"))
    elif act == "browser":
        address = str(raw.get("ziel") or raw.get("url") or "").strip().strip("„“\"'")
        if address:  # empty: back to the page that is open there
            if "://" not in address and re.match(r"^(?:[\w-]+\.)+[a-z]{2,}(?:[:/?#]|$)", address, re.IGNORECASE):
                address = "https://" + address
            out["ziel"] = _ziel(address)
            if not out["ziel"].lower().startswith("http"):
                raise ZugriffError("„browser“ öffnet nur Webseiten (http/https), Dateien öffnet „datei“.")
    elif act == "tippen":
        out["text"] = _text(raw, MAX_TEXT, "eingetippt")
    elif act == "einfuegen":
        out["text"] = _text(raw, MAX_EINFUEGEN, "eingefügt")
    elif act == "auswaehlen":
        out |= _element(raw.get("element"), raw.get("rolle"), raw.get("nummer"))
        option = _element(raw.get("text") if raw.get("text") is not None else raw.get("option"))
        out["text"] = option["element"]
    elif act in ("ziehen", "zeigen", "scrollen"):
        out |= _stelle(raw, act)
        if act == "scrollen":
            amount = _zahl(raw.get("menge") if raw.get("menge") is not None else 5, "menge", -50, 50) or 5
            way = _norm(raw.get("richtung"))
            way = RICHTUNGEN.get(way, way) or ("hoch" if amount < 0 else "runter")
            if way not in ("hoch", "runter", "links", "rechts"):
                raise ZugriffError("„richtung“ ist hoch, runter, links oder rechts.")
            out |= {"richtung": way, "menge": abs(amount)}
        elif act == "ziehen":
            out |= _nach(raw)
    elif act == "tasten":
        out["tasten"] = tasten(raw.get("tasten") or raw.get("taste") or raw.get("keys"))
    elif act == "klicken":
        out |= _stelle(raw, act)
        if raw.get("doppelt"):
            out["doppelt"] = True
        if raw.get("rechts"):
            out["rechts"] = True
    elif act == "zusehen":
        out["sekunden"] = _zahl(raw.get("sekunden") or 10, "sekunden", 1, MAX_ZUSEHEN)
    elif act == "warten":
        out["sekunden"] = _zahl(raw.get("sekunden") or 1, "sekunden", 1, MAX_WARTEN)
    elif act == "elemente" and raw.get("nachher"):
        out["nachher"] = True
    elif act == "ablauf":
        out |= {"name": str(raw.get("name") or "").strip()[:80], "id": str(raw.get("id") or "")[:40]}
    if act in EINGABEN:
        out |= _merkmale(raw)
    return out


def schritte(raw: object) -> list[dict]:
    items = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    if not items:
        raise ZugriffError("Welche Schritte? Zum Beispiel [{\"aktion\": \"bildschirm\"}].")
    last = items[-1] if items else None
    extra = 1 if isinstance(last, dict) and last.get("nachher") else 0  # the automatic look afterwards (D7)
    # a computer with a version before D16 does not know „ablauf“ and refuses the whole request – it must not run the
    # steps without their checks
    recorded = isinstance(items[0], dict) and items[0].get("aktion") == "ablauf"
    limit = MAX_ABLAUF + 1 if recorded else MAX_SCHRITTE
    if len(items) > limit + extra:
        raise ZugriffError(f"Höchstens {limit} Schritte je Anfrage – für mehr eine zweite Anfrage stellen.")
    out = [schritt(item) for item in items]
    if any(s["aktion"] == "ablauf" for s in out[1:]):
        raise ZugriffError("Ein Ablauf enthält keinen anderen Ablauf.")
    if all(s["aktion"] in ("warten", "ablauf") for s in out):
        raise ZugriffError("Nur zu warten ist kein Zugriff.")
    return out


def mit_rueckblick(steps: list[dict], rechte: list[str] | tuple[str, ...]) -> list[dict]:
    """Accessibility first (nightly list D7): after steps that change the screen, add one look at the controls of the
    front window. The computer then reports what changed – compact, as text – and takes a screenshot only when the
    window reports no controls (games, canvas apps). Only with the right „Bildschirm sehen“, and only when the model
    did not end with a look of its own; the step is on the card like every other step."""
    if "sehen" not in rechte or not any(s["aktion"] in HANDELN for s in steps):
        return steps
    acting = [s for s in steps if s["aktion"] != "warten"]
    if acting and acting[-1]["aktion"] in ("elemente", "bildschirm"):
        return steps
    return [*steps, {"aktion": "elemente", "nachher": True}]


def rechte_fuer(steps: list[dict]) -> list[str]:
    needed = {r for s in steps for r in (AKTIONEN[s["aktion"]][0], *WEITERE_RECHTE.get(s["aktion"], ()))} - {""}
    return [r for r in RECHTE if r in needed]


def tasten_text(keys: list[str]) -> str:
    return "+".join(ANZEIGE.get(k, k.upper()) for k in keys)


def _stelle_text(step: dict) -> str:
    if step.get("element"):
        which = f" (Treffer {step['nummer']})" if step.get("nummer") else ""
        role = f"{step['rolle']} " if step.get("rolle") else ""
        return f"{role}„{step['element']}“{which}"
    return f"x {step['x']}, y {step['y']}" + (" im Fenster" if step.get("rahmen") else "")


def _kurz(text: str) -> str:
    text = text.replace("\n", " ⏎ ")
    return f"{text[:160]}{'…' if len(text) > 160 else ''}"  # the quotes belong to the sentence (translated as a whole)


def beschreiben(step: dict) -> str:
    """Eine Zeile für die Bestätigungskarte – so konkret, dass der Nutzer genau weiß, was passiert."""
    return _beschreiben(step) + (f" – nur in „{step['in']}“" if step.get("in") else "")


def _beschreiben(step: dict) -> str:
    act = step["aktion"]
    if act == "bildschirm":
        if step.get("nummer"):
            return f"Bildschirmfoto von Bildschirm {step['nummer']} machen"
        return {"fenster": "Bildschirmfoto nur vom vorderen Fenster machen",
                "alle": "Bildschirmfoto von allen Bildschirmen machen"}.get(step.get("bereich", ""), "Bildschirmfoto machen")
    if act == "fenster":
        return "Offene Programme und Fenster auflisten"
    if act == "programme":
        return "Installierte Programme auflisten"
    if act == "elemente" and step.get("nachher"):
        return "Danach: melden, was sich an Knöpfen und Feldern geändert hat (Bildschirmfoto nur, wenn das Fenster keine meldet)"
    if act == "elemente":
        return "Knöpfe, Felder und Menüs des vorderen Fensters mit Position auflisten"
    if act == "oeffnen":
        return f"Programm „{step['programm']}“ öffnen" + (f" mit „{step['ziel']}“" if step.get("ziel") else "")
    if act == "datei":
        kind = "Webseite" if step["ziel"].lower().startswith("http") else "Datei/Ordner"
        return f"{kind} „{step['ziel']}“ öffnen"
    if act == "browser":
        return (f"Webseite „{step['ziel']}“ im Browser von Ægis öffnen (eigenes Profil, ohne Ihre Anmeldungen)"
                if step.get("ziel") else "Mit der offenen Webseite im Browser von Ægis weitermachen")
    if act == "seite":
        return "Den Text der offenen Webseite lesen"
    if act == "vordergrund":
        return f"„{step['programm']}“ nach vorn holen"
    if act == "beenden":
        return f"Programm „{step['programm']}“ beenden (ungespeicherte Änderungen fragt das Programm selbst ab)"
    if act == "tippen":
        return f"Text eintippen: „{_kurz(step['text'])}“ ({len(step['text'])} Zeichen)"
    if act == "einfuegen":
        return f"Text einfügen (über die Zwischenablage): „{_kurz(step['text'])}“ ({len(step['text'])} Zeichen)"
    if act == "kopieren":
        return "Den markierten Text kopieren und lesen"
    if act == "auswaehlen":
        return f"Im Aufklappmenü {_stelle_text(step)} den Eintrag „{step['text']}“ wählen"
    if act == "scrollen":
        where = "" if not step.get("element") and step.get("x") is None else f" über {_stelle_text(step)}"
        return f"{step['menge']} Schritte nach {step['richtung'].replace('hoch', 'oben').replace('runter', 'unten')} scrollen{where}"
    if act == "zeigen":
        return f"Mit der Maus auf {_stelle_text(step)} zeigen, ohne zu klicken"
    if act == "ziehen":
        target = f"„{step['nach']}“" if step.get("nach") else f"x {step['nach_x']}, y {step['nach_y']}"
        return f"Von {_stelle_text(step)} nach {target} ziehen"
    if act == "tasten":
        return f"Tasten {tasten_text(step['tasten'])} drücken"
    if act == "klicken":
        kind = "Doppelklick" if step.get("doppelt") else "Rechtsklick" if step.get("rechts") else "Klick"
        if step.get("element"):
            return f"{kind} auf {_stelle_text(step)} im vorderen Fenster"
        if step.get("rahmen"):
            return f"{kind} bei {_stelle_text(step)}"
        return f"{kind} bei x {step['x']}, y {step['y']} (Punkt auf dem letzten Bildschirmfoto)"
    if act == "ablauf":
        return f"Gespeicherten Ablauf „{step.get('name')}“ wiederholen"
    if act == "zusehen":
        return f"Zusehen, bis sich etwas geändert hat und Ruhe ist (höchstens {step['sekunden']} Sekunden)"
    if act == "warten":
        return f"{step['sekunden']} Sekunde{'n' if step['sekunden'] != 1 else ''} warten"
    return act
