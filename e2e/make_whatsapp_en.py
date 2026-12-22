"""English WhatsApp exports for the tour video and the English screenshots (Alex Morgan and four contacts).

    python e2e/make_whatsapp_en.py <folder>

Built like the German exports in ``tests/social_fixtures.py`` (same rhythm of contact, same export format), with
English messages, so the contact balance and its hints look the same.
"""
from __future__ import annotations

import io
import random
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import social_fixtures as fx  # noqa: E402

fx.ME = "Alex"
fx.ME_LINES = [
    "hey how are you", "haha yes totally 😂", "maybe at the weekend?", "ok sounds good", "still out and about",
    "I'll get back to you later", "sounds great 👍", "yes love it", "no idea, let's see", "see you", "love you ❤️",
    "haha no 😂😂", "let's have a call", "won't make it today", "thank you!!", "I can tell you tomorrow",
    "how was your day", "of course", "oh no", "can't wait 😊",
]
MUM = ["Good morning love! Did you sleep well?", "Give me a call when you have time.",
       "Dad says hello. We spent the day in the garden.", "Don't forget Grandma's birthday on Sunday!",
       "Have you eaten yet? I made lasagne.", "I'm so proud of you.", "When are you coming to visit?",
       "Send me a photo of your new flat.", "We're going to the coast in May, want to come?", "Good night, sleep well 😘"]
LEO = ["yo", "all good", "I'm in", "not today sorry", "haha", "nice", "when exactly?", "have to work", "next week maybe", "👍"]
GRANDMA = ["Thank you for calling, my dear.", "I'm fine. The garden is in bloom.",
           "Are you coming to my birthday? There will be cheesecake.", "Take good care of yourself."]
EMMA = ["morning ☀️", "I miss you", "what are we having for dinner?", "haha you're so sweet", "home at 6",
        "did you remember the concert tickets?", "sleep well ❤️", "can't wait to see you", "cinema tomorrow?",
        "I got so much done today"]


def mum() -> tuple[str, bytes]:
    rng = random.Random(1)
    schedule = [(days, rng.choice([8, 12, 19, 21]), days % 5 == 0) for days in range(300, 0, -1)
                if days % 3 == 0 or days < 10]
    lines = fx._chat_lines("Mum", schedule, MUM, 11, me_reply=(5, 90), their_reply=(1, 15))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("_chat.txt", fx._render(lines, ios=True).encode("utf-8"))
    return "WhatsApp Chat - Mum.zip", out.getvalue()


def leo() -> tuple[str, bytes]:
    schedule = [(days, 20, True) for days in range(202, 25, -4)]
    schedule[3] = (schedule[3][0], 21, False)
    lines = fx._chat_lines("Leo", schedule, LEO, 22, me_reply=(1, 10), their_reply=(30, 300), length=(2, 5))
    return "WhatsApp Chat with Leo.txt", fx._render(lines, ios=False).encode("utf-8")


def grandma() -> tuple[str, bytes]:
    schedule = [(days, 16, days % 2 == 0) for days in (200, 170, 140, 110, 85, 60, 45, 23)]
    lines = fx._chat_lines("Grandma Rose", schedule, GRANDMA, 33, me_reply=(30, 300), their_reply=(60, 500), length=(2, 4))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("_chat.txt", fx._render(lines, ios=True).encode("utf-8"))
    return "WhatsApp Chat - Grandma Rose.zip", out.getvalue()


def emma() -> tuple[str, bytes]:
    schedule = [(days, hour, days % 2 == 0) for days in range(120, -1, -1) for hour in (8, 22)]
    lines = fx._chat_lines("Emma", schedule, EMMA, 44, me_reply=(1, 5), their_reply=(1, 6), length=(2, 5))
    return "WhatsApp Chat with Emma.txt", fx._render(lines, ios=False).encode("utf-8")


# contact name → relationship, as Ægis offers it on import
RELATIONS = {"Mum": "familie", "Leo": "freunde", "Grandma Rose": "familie", "Emma": "partner"}


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for make in (mum, leo, grandma, emma):
        name, data = make()
        (folder / name).write_bytes(data)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
