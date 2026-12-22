"""Textwerkzeuge für Chats: Wörter, Emojis, Lachen, Abkürzungen, Stoppwörter, Zeitangaben."""
from __future__ import annotations

import re
from collections import Counter

EMOJI = re.compile(
    "(?:[\U0001F1E6-\U0001F1FF]{2})|"                       # Flaggen
    "(?:[\U0001F300-\U0001FAFF☀-➿⭐⭕❣❤⤴⤵〰〽㊗㊙]"
    "[\U0001F3FB-\U0001F3FF]?️?(?:‍[\U0001F300-\U0001FAFF☀-➿♀♂❤][️]?)*)")
SKIN = re.compile("[\U0001F3FB-\U0001F3FF️]")
WORD = re.compile(r"[a-zA-ZäöüÄÖÜßéèáàçñ]+(?:'[a-z]+)?")
LAUGH = re.compile(r"\b(?:(?:ha){2,}h?|(?:he){2,}h?|(?:hi){2,}h?|lol+|lmao|rofl|x+d+|😂|🤣|😆|😹)\b|😂|🤣|😆|😹", re.I)
URL = re.compile(r"https?://\S+|www\.\S+")

STOP = set("""
aber alle allem allen aller alles als also am an ander andere anderem anderen anderer anderes anders auch auf aus bei
beim bin bis bist da dabei dadurch dafür dagegen daher dahin damals damit danach dann daran darauf daraus darf darfst
darin darum darunter das dass dasselbe dazu dein deine deinem deinen deiner dem den denn der deren des deshalb dessen
dich die dies diese dieselbe diesem diesen dieser dieses dir doch dort du durch ein eine einem einen einer eines
einfach einig einige einmal er es etwas euch euer eure für gab ganz gar gegen gehabt gehen geht gewesen gibt ging
habe haben hab hast hat hatte hätte hatten her hier hin hinter ich ihm ihn ihnen ihr ihre ihrem ihren ihrer im immer
in ins ist ja jede jedem jeden jeder jedes jetzt kann kannst kein keine keinem keinen keiner kommt können könnte machen
macht mal man manche mehr mein meine meinem meinen meiner mich mir mit muss musst nach nachdem nein nicht nichts noch
nun nur ob oder ohne schon sehr sein seine seinem seinen seiner seit selbst sich sie sind so solche soll sollte sondern
sonst über um und uns unser unsere unter viel vom von vor wann war waren warst was weg weil weiter welche welchem
welchen welcher wenn wer werde werden wie wieder will wir wird wirst wo wollen wollte würde würden zu zum zur zwar
zwischen eben halt eh echt ok okay oki jo ne nee jap jaa jaaa ah oh achso ach hm hmm na naja so ja gut schon bzw
morgen heute gestern gleich grad gerade mal mehr wohl dir dich mich mir uns euch the and you to it is of that in for
on me my i be have are was this with just so not but what all can your do if get no yes we at about haha hahaha hihi
hehe lol xd ganz klar eig eigentlich vllt vielleicht einfach wirklich bisschen kurz noch nochmal wieder dann denn
""".split())

ABBREVIATIONS = {
    "vllt": "vielleicht", "viell": "vielleicht", "kp": "kein Plan", "ka": "keine Ahnung", "hdl": "hab dich lieb",
    "hdgdl": "hab dich ganz doll lieb", "lg": "liebe Grüße", "glg": "ganz liebe Grüße", "mfg": "mit freundlichen Grüßen",
    "omg": "oh mein Gott", "btw": "übrigens", "idk": "weiß nicht", "np": "kein Problem", "thx": "danke", "dnk": "danke",
    "bzw": "beziehungsweise", "evtl": "eventuell", "jz": "jetzt", "jtz": "jetzt", "wg": "wegen", "nen": "einen",
    "ne": "eine/nicht wahr", "nö": "nein", "jo": "ja", "jap": "ja", "oki": "okay", "ok": "okay", "kk": "okay",
    "sry": "sorry", "gn8": "gute Nacht", "gn": "gute Nacht", "bb": "bis bald", "cu": "bis dann", "wtf": "was zur Hölle",
    "gz": "glückwunsch", "gg": "gut gemacht", "hab": "habe", "nix": "nichts", "grad": "gerade", "bissl": "bisschen",
    "aufm": "auf dem", "uff": "uff", "safe": "sicher", "digga": "Kumpel", "bro": "Kumpel",
}
GREETINGS = ("guten morgen", "guten abend", "guten tag", "moin moin", "moinsen", "moin", "servus", "hallöchen",
             "hallo", "hello", "hey", "heyy", "hi", "huhu", "na du", "na", "yo", "grüß dich", "morgen")
FAREWELLS = ("gute nacht", "schlaf gut", "bis morgen", "bis später", "bis bald", "bis dann", "bis gleich", "tschüss",
             "tschau", "ciao", "hdgdl", "hdl", "lg", "glg", "liebe grüße", "bye", "cu", "gn8", "gn", "dicken kuss",
             "kuss", "drück dich")


def emojis(text: str) -> list[str]:
    return [SKIN.sub("", match) for match in EMOJI.findall(text or "") if SKIN.sub("", match)]


def strip_emojis(text: str) -> str:
    return EMOJI.sub("", text or "")


def words(text: str) -> list[str]:
    return WORD.findall(URL.sub(" ", text or ""))


def content_words(text: str) -> list[str]:
    return [w.lower() for w in words(text) if len(w) > 2 and w.lower() not in STOP]


def laughs(text: str) -> list[str]:
    out = []
    for match in LAUGH.findall(text or ""):
        low = match.lower()
        if low.startswith("ha"):
            low = "haha" if len(low) <= 5 else "hahaha+"
        elif low.startswith("he"):
            low = "hehe"
        elif low.startswith("hi"):
            low = "hihi"
        elif low.startswith("x"):
            low = "xD"
        elif low.startswith("lol"):
            low = "lol"
        out.append(low)
    return out


def abbreviations(text: str) -> list[str]:
    return [w.lower() for w in words(text) if w.lower() in ABBREVIATIONS and w.lower() not in ("hab", "ne")]


def starts_with(text: str, phrases: tuple[str, ...]) -> str:
    low = re.sub(r"[^\wäöüß ]", " ", (text or "").lower()).strip()
    low = re.sub(r"\s+", " ", low)
    for phrase in phrases:
        if low == phrase or low.startswith(phrase + " "):
            return phrase
    return ""


def contains_phrase(text: str, phrases: tuple[str, ...]) -> str:
    low = " " + re.sub(r"\s+", " ", re.sub(r"[^\wäöüß ]", " ", (text or "").lower())) + " "
    for phrase in phrases:
        if f" {phrase} " in low:
            return phrase
    return ""


def ngrams(texts: list[str], n: int, minimum: int = 3, top: int = 12) -> list[tuple[str, int]]:
    counter: Counter = Counter()
    for text in texts:
        tokens = [w.lower() for w in words(text)]
        for i in range(len(tokens) - n + 1):
            gram = tokens[i:i + n]
            if all(t in STOP for t in gram) or any(len(t) < 2 for t in gram):
                continue
            counter[" ".join(gram)] += 1
    return [(g, c) for g, c in counter.most_common(top * 3) if c >= minimum][:top]


def human_duration(seconds: float | None) -> str:
    if seconds is None:
        return "–"
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{round(seconds)} Sek."
    if seconds < 3600:
        return f"{round(seconds / 60)} Min."
    if seconds < 86400 * 1.5:
        value = seconds / 3600
        return f"{value:.1f}".replace(".", ",").replace(",0", "") + " Std."
    value = seconds / 86400
    return f"{value:.1f}".replace(".", ",").replace(",0", "") + " Tage"


def percent(part: float, whole: float) -> int:
    return round(100 * part / whole) if whole else 0
