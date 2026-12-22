"""Erfundene WhatsApp-Exporte und ein nachgestelltes Sprachmodell für den WhatsApp-Agenten.

Die Chats liegen relativ zu „heute“, damit Rhythmus und Hinweise im Test immer gleich ausfallen:

* Mama (Familie, iPhone-Export als ZIP mit Sprachnachrichten und Fotos) – regelmäßig, bis gestern
* Lukas (Freunde, Android-Export) – Robin meldet sich fast immer zuerst, letzter Kontakt vor 26 Tagen (sicher „fällig“, nicht „überfällig“ – egal zu welcher Uhrzeit)
* Oma Hilde (Familie, iPhone) – selten, letzter Kontakt vor 23 Tagen
* Sophie (Partnerschaft, Android) – täglich
* Familie ❤️ (Gruppe, iPhone) – Mama, Papa und Robin

Robin schreibt immer gleich: klein, ohne Punkt, „haha“, 😂, „vllt“, „hey“, „bis dann“ – daran prüfen die Tests
den Schreibstil.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import random
import re
import zipfile

ME = "Robin"
TODAY = dt.datetime.now().replace(second=0, microsecond=0)

ME_LINES = [
    "hey wie gehts dir", "haha ja voll 😂", "vllt am wochenende?", "ok passt", "bin grad noch unterwegs",
    "ich meld mich später", "klingt gut 👍", "ja mega", "kp, mal schauen", "bis dann", "hab dich lieb ❤️",
    "haha nein 😂😂", "lass uns telefonieren", "ich schaff das heute nicht mehr", "danke dir!!",
    "kann ich dir morgen sagen", "wie war dein tag", "na klar", "oh nein", "freu mich 😊",
]
MAMA_LINES = [
    "Guten Morgen mein Schatz! Hast du gut geschlafen?", "Ruf doch mal an, wenn du Zeit hast.",
    "Papa lässt grüßen. Wir waren heute im Garten.", "Denk an Omas Geburtstag am Sonntag!",
    "Hast du schon gegessen? Ich hab Lasagne gemacht.", "Ich bin so stolz auf dich.",
    "Wann kommst du uns mal wieder besuchen?", "Schick mir doch ein Foto von deiner neuen Wohnung.",
    "Wir fahren im Mai an die Ostsee, kommst du mit?", "Gute Nacht und schlaf schön 😘",
]
LUKAS_LINES = ["jo", "läuft", "bin dabei", "heute nicht sorry", "haha", "geil", "wann genau?", "muss arbeiten",
               "nächste woche vllt", "👍"]
OMA_LINES = ["Danke für deinen Anruf, mein Lieber.", "Mir geht es gut. Der Garten blüht.",
             "Kommst du zu meinem Geburtstag? Es gibt Käsekuchen.", "Pass gut auf dich auf."]
SOPHIE_LINES = ["guten morgen ☀️", "ich vermiss dich", "was essen wir heute abend?", "haha du bist so süß",
                "bin um 18 uhr zuhause", "hast du an die karten fürs konzert gedacht?", "schlaf gut ❤️",
                "freu mich auf dich", "kino morgen?", "ich hab heute so viel geschafft"]
PAPA_LINES = ["Schönes Wochenende euch allen!", "Das Auto ist wieder repariert.", "Wer kommt Sonntag zum Grillen?"]

TRANSCRIPTS = {
    "AUDIO-1": "Hallo Schatz, ich wollte nur kurz sagen, dass wir am Sonntag um drei bei Oma sind. Bring bitte den Kuchen mit.",
    "AUDIO-2": "hey mama, ja klar bring ich mit, bis sonntag",
    "AUDIO-3": "Ich hab dir die Bilder vom Urlaub geschickt, schau mal rein.",
}


def _ts_ios(moment: dt.datetime) -> str:
    return moment.strftime("[%d.%m.%y, %H:%M:%S]")


def _ts_android(moment: dt.datetime) -> str:
    return moment.strftime("%d.%m.%y, %H:%M -")


def _jpeg(color: tuple[int, int, int]) -> bytes:
    """Ein gemalter Strand: Himmel mit Verlauf, Sonne, Meer mit Wellen, Sand und zwei Strandkörbe."""
    from PIL import Image, ImageDraw

    width, height = 640, 480
    image = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(image)
    for y in range(230):  # Himmel
        t = y / 230
        draw.line((0, y, width, y), fill=(int(110 + 120 * t), int(170 + 60 * t), int(235 - 10 * t)))
    draw.ellipse((450, 50, 540, 140), fill=(255, 224, 130))
    for y in range(230, 330):  # Meer
        t = (y - 230) / 100
        draw.line((0, y, width, y), fill=(int(30 + 40 * t), int(110 + 50 * t), int(170 + 20 * t)))
    for row in range(5):
        y = 245 + row * 18
        for x in range(-20 + row * 13, width, 70):
            draw.arc((x, y, x + 40, y + 10), 200, 340, fill=(220, 240, 250), width=2)
    draw.polygon([(0, 330), (width, 312), (width, height), (0, height)], fill=(236, 214, 170))
    for x0 in (150, 300):  # Strandkörbe
        draw.rectangle((x0, 300, x0 + 70, 380), fill=(250, 250, 245), outline=(120, 90, 60), width=3)
        draw.pieslice((x0, 270, x0 + 70, 340), 180, 360, fill=(52, 120, 200), outline=(120, 90, 60), width=3)
        for stripe in range(x0 + 10, x0 + 70, 14):
            draw.line((stripe, 305, stripe, 378), fill=(52, 120, 200), width=5)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def _conversation(rng: random.Random, start: dt.datetime, me_first: bool, theirs: list[str], length: int,
                  me_reply_minutes: tuple[int, int], their_reply_minutes: tuple[int, int]) -> list[tuple[dt.datetime, bool, str]]:
    out = []
    moment = start
    me = me_first
    for _ in range(length):
        burst = rng.choice([1, 1, 2, 2, 3]) if me else rng.choice([1, 1, 2])
        for _b in range(burst):
            out.append((moment, me, rng.choice(ME_LINES if me else theirs)))
            moment += dt.timedelta(seconds=rng.randint(10, 70))
        me = not me
        low, high = me_reply_minutes if me else their_reply_minutes
        moment += dt.timedelta(minutes=rng.randint(low, high))
    return out


def _chat_lines(name: str, schedule: list[tuple[int, int, bool]], theirs: list[str], seed: int,
                me_reply=(1, 20), their_reply=(1, 30), length=(3, 8)) -> list[tuple[dt.datetime, str, str]]:
    """schedule: (Tage zurück, Stunde, beginnt Robin?)"""
    rng = random.Random(seed)
    out = []
    for days_back, hour, me_first in schedule:
        start = (TODAY - dt.timedelta(days=days_back)).replace(hour=hour, minute=rng.randint(0, 50))
        for moment, me, text in _conversation(rng, start, me_first, theirs, rng.randint(*length), me_reply, their_reply):
            if moment <= TODAY:
                out.append((moment, ME if me else name, text))
    return out


def _render(lines: list[tuple[dt.datetime, str, str]], ios: bool) -> str:
    stamp = _ts_ios if ios else _ts_android
    head = (f"{stamp(lines[0][0] - dt.timedelta(minutes=5))} {lines[0][1]}: ‎Nachrichten und Anrufe sind "
            "Ende-zu-Ende-verschlüsselt. Nur Personen in diesem Chat können sie lesen, anhören oder teilen."
            if ios else f"{stamp(lines[0][0] - dt.timedelta(minutes=5))} Nachrichten und Anrufe sind "
            "Ende-zu-Ende-verschlüsselt. Tippe, um mehr zu erfahren.")
    rows = [head]
    for moment, sender, text in lines:
        rows.append(f"{stamp(moment)} {sender}: {text}")
    return "\n".join(rows) + "\n"


def mama_export() -> tuple[str, bytes]:
    rng = random.Random(1)
    schedule = []
    for days_back in range(300, 0, -1):
        if days_back % 3 == 0 or days_back < 10:
            schedule.append((days_back, rng.choice([8, 12, 19, 21]), days_back % 5 == 0))
    lines = _chat_lines("Mama", schedule, MAMA_LINES, 11, me_reply=(5, 90), their_reply=(1, 15))
    yesterday = (TODAY - dt.timedelta(days=1)).replace(hour=18, minute=2)
    extra = [
        (yesterday, "Mama", "‎<Anhang: 00000101-AUDIO-1.opus>"),
        (yesterday + dt.timedelta(minutes=9), ME, "‎<Anhang: 00000102-AUDIO-2.opus>"),
        (yesterday + dt.timedelta(minutes=11), "Mama", "‎<Anhang: 00000103-PHOTO-ostsee.jpg>"),
        (yesterday + dt.timedelta(minutes=12), "Mama", "Schau mal, so schön war es an der Ostsee!"),
        (yesterday + dt.timedelta(minutes=14), ME, "wow mega schön 😍"),
        (yesterday + dt.timedelta(minutes=15), ME, "ich bring den kuchen mit versprochen"),
        (yesterday + dt.timedelta(minutes=16), "Mama", "Diese Nachricht wurde gelöscht."),
        (yesterday + dt.timedelta(minutes=17), "Mama", "Wie läuft es eigentlich mit der Prüfung am 3.12.?\nDrück dir die Daumen!"),
        (yesterday + dt.timedelta(minutes=20), ME, "danke!! bin aufgeregt <Diese Nachricht wurde bearbeitet.>"),
        (yesterday + dt.timedelta(minutes=21), "Mama", "‎Bild weggelassen"),
    ]
    text = _render(sorted(lines + extra), ios=True)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("_chat.txt", text.encode("utf-8"))
        archive.writestr("00000101-AUDIO-1.opus", b"OggS-fake-voice-1" * 20)
        archive.writestr("00000102-AUDIO-2.opus", b"OggS-fake-voice-2" * 20)
        archive.writestr("00000103-PHOTO-ostsee.jpg", _jpeg((70, 140, 210)))
    return "WhatsApp Chat - Mama.zip", out.getvalue()


def lukas_export() -> tuple[str, bytes]:
    schedule = [(days, 20, True) for days in range(202, 25, -4)]
    schedule[3] = (schedule[3][0], 21, False)
    lines = _chat_lines("Lukas", schedule, LUKAS_LINES, 22, me_reply=(1, 10), their_reply=(30, 300), length=(2, 5))
    return "WhatsApp Chat mit Lukas.txt", _render(lines, ios=False).encode("utf-8")


def oma_export() -> tuple[str, bytes]:
    schedule = [(days, 16, days % 2 == 0) for days in (200, 170, 140, 110, 85, 60, 45, 23)]
    lines = _chat_lines("Oma Hilde", schedule, OMA_LINES, 33, me_reply=(30, 300), their_reply=(60, 500), length=(2, 4))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("_chat.txt", _render(lines, ios=True).encode("utf-8"))
    return "WhatsApp Chat - Oma Hilde.zip", out.getvalue()


def sophie_export() -> tuple[str, bytes]:
    schedule = [(days, hour, days % 2 == 0) for days in range(120, -1, -1) for hour in (8, 22)]
    lines = _chat_lines("Sophie", schedule, SOPHIE_LINES, 44, me_reply=(1, 5), their_reply=(1, 6), length=(2, 5))
    return "WhatsApp Chat mit Sophie.txt", _render(lines, ios=False).encode("utf-8")


def family_export() -> tuple[str, bytes]:
    rng = random.Random(5)
    lines = []
    for days_back in range(90, 1, -6):
        start = (TODAY - dt.timedelta(days=days_back)).replace(hour=19, minute=0)
        for i, sender in enumerate(rng.sample(["Mama", "Papa", ME, "Papa"], 4)):
            pool = {"Mama": MAMA_LINES, "Papa": PAPA_LINES, ME: ME_LINES}[sender]
            lines.append((start + dt.timedelta(minutes=7 * i), sender, rng.choice(pool)))
    head = f"{_ts_ios(lines[0][0] - dt.timedelta(minutes=9))} Familie ❤️: ‎Papa hat die Gruppe „Familie ❤️“ erstellt."
    text = head + "\n" + "\n".join(f"{_ts_ios(m)} {s}: {t}" for m, s, t in lines) + "\n"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("_chat.txt", text.encode("utf-8"))
    return "WhatsApp Chat - Familie ❤️.zip", out.getvalue()


EXPORTS = {"Mama": (mama_export, "familie"), "Lukas": (lukas_export, "freunde"), "Oma Hilde": (oma_export, "familie"),
           "Sophie": (sophie_export, "partner"), "Familie ❤️": (family_export, None)}


# --- Nachgestelltes Sprachmodell -----------------------------------------------------------
CALLS: list[str] = []


def _content_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content or ""


def llm_answer(body: dict) -> str | None:
    """Antworten für die Prompts des WhatsApp-Agenten – sonst ``None`` (dann antworten andere Fixtures)."""
    messages = body.get("messages") or []
    system = _content_text(messages[0]) if messages else ""
    last = _content_text(messages[-1]) if messages else ""
    if "Beschreibe dieses Foto aus einem privaten Chat" in last:
        CALLS.append("vision")
        return json.dumps({"art": "landschaft", "beschreibung": "Ein Strand an der Ostsee bei Sonnenschein mit Strandkörben.",
                           "anlass": "Urlaub", "text_im_bild": "", "stimmung": "fröhlich"}, ensure_ascii=False)
    if "Du wertest einen privaten WhatsApp-Chat aus" in system:
        CALLS.append("kontakt")
        name = re.search(r"mit „([^“]+)“", system).group(1)
        if name == "Mama":
            return json.dumps({
                "kurzbild": "Mama schreibt herzlich und fürsorglich, fragt viel nach und hält die Familie zusammen. "
                            "Robin antwortet kürzer und lockerer, bleibt aber zugewandt.",
                "ton": {"label": "herzlich-fürsorglich", "erklaerung": "Viele liebevolle Anreden und Nachfragen.",
                        "beleg": "Guten Morgen mein Schatz! Hast du gut geschlafen?"},
                "dimensionen": [
                    {"key": "waerme", "wert": 92, "beleg": "Ich bin so stolz auf dich.", "begruendung": "Zeigt offen Zuneigung."},
                    {"key": "humor", "wert": 35, "beleg": "Papa lässt grüßen.", "begruendung": "Eher warm als witzig."},
                    {"key": "offenheit", "wert": 74, "beleg": "Wir waren heute im Garten.", "begruendung": "Erzählt vom Alltag."},
                    {"key": "verbindlichkeit", "wert": 88, "beleg": "Denk an Omas Geburtstag am Sonntag!", "begruendung": "Plant und erinnert."},
                    {"key": "positivitaet", "wert": 85, "beleg": "Drück dir die Daumen!", "begruendung": "Ermutigt."},
                    {"key": "unterstuetzung", "wert": 90, "beleg": "Hast du schon gegessen? Ich hab Lasagne gemacht.", "begruendung": "Kümmert sich."},
                ],
                "themen": [{"thema": "Familienbesuche", "haeufigkeit": "oft", "beleg": "Wann kommst du uns mal wieder besuchen?"},
                           {"thema": "Urlaub an der Ostsee", "haeufigkeit": "manchmal", "beleg": "Wir fahren im Mai an die Ostsee, kommst du mit?"},
                           {"thema": "Essen", "haeufigkeit": "manchmal", "beleg": "Ich hab Lasagne gemacht."},
                           {"thema": "Arzttermine", "haeufigkeit": "selten", "beleg": "Ich war beim Arzt, alles krank"}],
                "wichtig": [{"punkt": "Dass Robin sich regelmäßig meldet", "beleg": "Ruf doch mal an, wenn du Zeit hast."},
                            {"punkt": "Gemeinsame Zeit als Familie", "beleg": "Wann kommst du uns mal wieder besuchen?"}],
                "dynamik": [{"punkt": "Mama beginnt die meisten Gespräche und fragt nach, Robin antwortet kurz.",
                             "beleg": "Guten Morgen mein Schatz! Hast du gut geschlafen?"},
                            {"punkt": "Erfundene Aussage ohne echten Beleg", "beleg": "Das hat sie nie geschrieben"}],
                "offene_faeden": [{"punkt": "Robin hat versprochen, den Kuchen mitzubringen.", "beleg": "ich bring den kuchen mit versprochen", "datum": ""},
                                  {"punkt": "Foto der neuen Wohnung schicken", "beleg": "Schick mir doch ein Foto von deiner neuen Wohnung.", "datum": ""}],
                "anlaesse": [{"anlass": "Prüfung", "datum": "3.12.", "beleg": "Wie läuft es eigentlich mit der Prüfung am 3.12.?"},
                             {"anlass": "Omas Geburtstag", "datum": "Sonntag", "beleg": "Denk an Omas Geburtstag am Sonntag!"}],
                "tipps": ["Rufen Sie Mama ab und zu von sich aus an – sie wünscht sich das ausdrücklich.",
                          "Schicken Sie ihr das versprochene Foto Ihrer Wohnung.",
                          "Fragen Sie nach dem Garten oder der Ostsee-Reise, das sind ihre Herzensthemen."],
            }, ensure_ascii=False)
        return json.dumps({"kurzbild": f"{name} schreibt knapp und locker.",
                           "ton": {"label": "locker", "erklaerung": "Kurze Nachrichten.", "beleg": "haha"},
                           "dimensionen": [{"key": "humor", "wert": 70, "beleg": "haha", "begruendung": "Lacht viel."}],
                           "themen": [], "wichtig": [], "dynamik": [], "offene_faeden": [], "anlaesse": [],
                           "tipps": ["Melden Sie sich ruhig auch mal ohne Anlass."]}, ensure_ascii=False)
    if "eigenen WhatsApp-Chats gegeben" in system:
        CALLS.append("ich")
        return json.dumps({
            "kurzbild": "Sie schreiben kurz, locker und herzlich. In der Familie sind Sie der Zuhörer, bei Freunden der, "
                        "der Treffen anstößt. Humor ist Ihr wichtigstes Werkzeug.",
            "typ": {"label": "der lockere Kümmerer", "erklaerung": "Kurz angebunden, aber verlässlich und warm."},
            "dimensionen": [{"key": "humor", "wert": 81, "beleg": "haha ja voll 😂", "begruendung": "Lacht viel mit."},
                            {"key": "waerme", "wert": 76, "beleg": "hab dich lieb ❤️", "begruendung": "Zeigt Zuneigung."},
                            {"key": "verbindlichkeit", "wert": 58, "beleg": "ich meld mich später", "begruendung": "Verschiebt gern."}],
            "rollen": [{"beziehung": "Familie", "beschreibung": "Antwortet freundlich, aber knapp und mit Verzögerung.", "beleg": "kann ich dir morgen sagen"},
                       {"beziehung": "Freunde", "beschreibung": "Schlägt Treffen vor und bleibt dran.", "beleg": "vllt am wochenende?"}],
            "muster": [{"titel": "Verschieben statt absagen", "beschreibung": "Sie vertagen Antworten gern.", "beleg": "ich meld mich später"},
                       {"titel": "Lachen als Antwort", "beschreibung": "Viele Antworten bestehen nur aus Lachen.", "beleg": "haha nein 😂😂"}],
            "staerken": [{"punkt": "Herzlich in wenigen Worten", "beleg": "hab dich lieb ❤️"}],
            "entwicklungsfelder": [{"punkt": "Öfter von sich aus anrufen", "beleg": "lass uns telefonieren"}],
            "schreibstil": {"beschreibung": "Kurz, klein geschrieben, ohne Punkt, mit Emojis und „haha“.",
                            "regeln": ["immer kleinschreiben", "kein Punkt am Ende", "gern 😂 oder 👍", "Abkürzungen wie vllt und kp"],
                            "typische_formulierungen": ["ich meld mich später", "klingt gut", "erfunden und nie geschrieben"],
                            "vermeiden": ["förmliche Anreden", "lange Absätze"]},
        }, ensure_ascii=False)
    if "Du schreibst WhatsApp-Nachrichten im Namen des Nutzers" in system:
        CALLS.append("entwurf")
        return json.dumps({"entwuerfe": [
            {"ton": "kurz", "text": "klar bin dabei 👍"},
            {"ton": "herzlich", "text": "hey mama, ja klar komm ich sonntag\nfreu mich 😊"},
            {"ton": "ausführlich", "text": "Liebe Mama, sehr gerne komme ich am Sonntag. Ich bringe den Kuchen mit. Viele Grüße."},
        ]}, ensure_ascii=False)
    return None


def transcript_for(request_content: bytes) -> str | None:
    for key, text in TRANSCRIPTS.items():
        if key.encode() in request_content:
            return text
    return None
