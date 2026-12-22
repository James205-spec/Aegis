"""Telegram in the user's language (nightly list L4d): the bot's own texts, buttons and notifications."""
from __future__ import annotations

import asyncio

from aegis import sprache
from aegis.telegram import HELP, MAX_MESSAGE

from .test_telegram import env, link, update  # noqa: F401 – the fixture and helpers of the Telegram tests


def english(core, email: str = "admin@firma.de") -> dict:
    user = core.db.one("SELECT * FROM users WHERE email = ?", (email,))
    sprache.set_language(core, user, "en")
    return user


def test_help_and_commands_follow_the_account_language(env):  # noqa: F811
    core, fake = env
    link(core, "admin@firma.de", 111)
    link(core, "max@firma.de", 222)
    english(core)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/hilfe"))
        await core.telegram.handle_update(update("/neu"))
        await core.telegram.handle_update(update("/hilfe", chat_id=222))

    asyncio.run(scenario())
    help_en, new_en, help_de = fake.texts
    assert help_en.startswith("I'm Ægis, your AI agent.") and "/stopp – stop everything" in help_en
    assert "Ihr KI-Agent" not in help_en and len(help_en) <= MAX_MESSAGE
    assert "New conversation started" in new_en
    assert "Ihr KI-Agent" in help_de  # German stays German
    english_help = "\n".join(core.telegram.say(111, HELP).split("\n"))
    assert all(not line or line != german for line, german in zip(english_help.split("\n"), HELP.split("\n"))
               if german.strip() and not german.startswith("/verbinden"))


def test_unlinked_chat_follows_the_telegram_app_language(env):  # noqa: F811
    core, fake = env

    async def scenario():
        await core.telegram.start(poll=False)
        message = update("Hello")
        message["message"]["from"]["language_code"] = "en-GB"
        await core.telegram.handle_update(message)
        await core.telegram.handle_update(update("Hallo", chat_id=333))

    asyncio.run(scenario())
    assert fake.texts[0].startswith("Welcome to Ægis! This Telegram account isn't linked yet.")
    assert fake.texts[1].startswith("Willkommen bei Ægis!")


def test_notifications_and_buttons_are_translated_but_ai_answers_are_not(env):  # noqa: F811
    core, fake = env
    link(core, "admin@firma.de", 111)
    user = english(core)

    async def scenario():
        await core.telegram.start(poll=False)
        core.notify(user["id"], "⏰ Erinnerung: Zahnarzt")
        await asyncio.sleep(0.1)
        await core.telegram.api("sendMessage", chat_id="111", text="x", reply_markup={
            "inline_keyboard": [[{"text": "Erlauben", "callback_data": "zg:ja:7"},
                                 {"text": "Ablehnen", "callback_data": "zg:nein:7"}]]})
        await core.telegram.deliver({**user, "telegram_chat_id": "111"},
                                    {"content": "Abgebrochen", "meta": {"sources": []}})

    asyncio.run(scenario())
    assert fake.texts[0] == "🔔 ⏰ Reminder: Zahnarzt"
    buttons = fake.sent[1]["reply_markup"]["inline_keyboard"][0]
    assert [b["text"] for b in buttons] == ["Allow", "Decline"]
    assert [b["callback_data"] for b in buttons] == ["zg:ja:7", "zg:nein:7"]
    assert fake.texts[2] == "Abgebrochen"  # what the AI wrote is left as it is


def test_messages_are_translated_line_by_line_and_piece_by_piece():
    from aegis.servertext import translate_message

    text = ("Verbrauch & Kosten – Dezember 2026\nBeträge sind Näherungen nach Listenpreisen.\n"
            "1. Begrüßung & Frage – Breit\n**Ægis** · Desktop-Zugriff\nÆgis: KI-Gehirn: 90 Neuronen\nirgendwas anderes")
    assert translate_message(text, "en").split("\n") == [
        "Usage & costs – Dezember 2026", "Amounts are estimates based on list prices.",
        "1. Greeting & question – Wide", "**Ægis** · Desktop access", "Ægis: AI brain: 90 neurons", "irgendwas anderes"]
    assert translate_message(text, "de") == text
