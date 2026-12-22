"""Beispieldaten für den Bereich „Befinden“: ein Chat mit einem Freund über 18 Wochen mit zwei gedrückten Phasen
und dazu passende Arbeitszeiten (in den gedrückten Wochen deutlich länger). Alles relativ zu heute."""
from __future__ import annotations

import datetime as dt
import random

from tests import social_fixtures as fx

FRIEND = "Timo"
WEEKS = 18
LOW_WEEKS = {9, 8, 7, 6, 2, 1, 0}        # Wochen zurück (0 = laufende Woche)
NEUTRAL = ["bin grad noch unterwegs", "ich meld mich später", "ok passt", "wann genau?", "kann ich dir morgen sagen",
           "hast du das spiel gesehen", "ich bring pizza mit", "bin um 8 da", "na klar", "was machst du am wochenende",
           "ruf dich nachher an", "hab den zug verpasst"]
GOOD = ["freu mich mega auf samstag 😊", "war richtig gut heute", "haha ja voll 😂", "das hat geklappt, bin echt stolz",
        "super idee 👍", "war ein schöner abend, danke dir", "endlich geschafft 🎉", "mir gehts gut, und dir?"]
LOW = ["bin so müde, hab wieder kaum geschlafen", "sorry, muss leider absagen, ich brauch einfach ruhe",
       "mir gehts grad nicht gut", "hab keine lust auf leute heute", "wieder überstunden, ich kann nicht mehr",
       "bin total fertig von der arbeit", "krieg nichts auf die reihe 😔", "lieg seit stunden wach und grüble",
       "alles nervt gerade", "bin ziemlich down ehrlich gesagt", "so viel stress auf der arbeit",
       "bleib lieber zuhause, bin kaputt"]
TIMO = ["jo", "alles klar", "kein ding", "meld dich einfach", "bin für dich da", "sollen wir telefonieren?",
        "läuft bei dir?", "haha", "bis dann", "pass auf dich auf"]


def _monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def lines() -> list[tuple[dt.datetime, str, str]]:
    rng = random.Random(42)
    today = fx.TODAY
    start = _monday(today.date()) - dt.timedelta(weeks=WEEKS - 1)
    out = []
    day = start
    while day <= today.date():
        back = (_monday(today.date()) - _monday(day)).days // 7
        low = back in LOW_WEEKS
        for index in range(rng.randint(4, 6)):
            hour = rng.choice([1, 2, 23]) if low and index == 0 and rng.random() < 0.6 else rng.randint(8, 21)
            moment = dt.datetime.combine(day, dt.time(hour, rng.randint(0, 59)))
            if moment > today:
                continue
            roll = rng.random()
            if low:
                text = rng.choice(LOW) if roll < 0.55 else rng.choice(NEUTRAL)
            else:
                text = rng.choice(GOOD) if roll < 0.3 else rng.choice(LOW) if roll < 0.34 else rng.choice(NEUTRAL)
            out.append((moment, fx.ME, text))
            out.append((moment + dt.timedelta(minutes=rng.randint(2, 40)), FRIEND, rng.choice(TIMO)))
        day += dt.timedelta(days=1)
    return sorted(line for line in out if line[0] <= today)


def export() -> tuple[str, bytes]:
    return f"WhatsApp Chat mit {FRIEND}.txt", fx._render(lines(), ios=True).encode()


def work_days() -> list[dict]:
    """Arbeitstage Mo–Fr der abgeschlossenen Wochen: üblich rund 8 Stunden, in gedrückten Wochen rund 10."""
    rng = random.Random(7)
    today = fx.TODAY.date()
    out = []
    for back in range(WEEKS - 1, 0, -1):
        monday = _monday(today) - dt.timedelta(weeks=back)
        for offset in range(5):
            begin = 8 * 60 + rng.randint(-20, 30)
            length = (10 * 60 + rng.randint(-20, 50)) if back in LOW_WEEKS else (8 * 60 + rng.randint(-30, 30))
            end = begin + length
            out.append({"day": (monday + dt.timedelta(days=offset)).isoformat(),
                        "start": f"{begin // 60:02d}:{begin % 60:02d}", "end": f"{end // 60:02d}:{end % 60:02d}"})
    return out
