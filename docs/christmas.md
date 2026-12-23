# Christmas: advent calendar, gift ideas, greetings

In December a page **Christmas** (`#/weihnachten`) appears in the sidebar and the advent calendar on the start page. Both leave
by themselves on 1 January. The address, the chat and the Telegram command work all year, because birthdays do too. The colours
and the snow are a separate part, see [Winter look](winter.md).

![The advent calendar](screenshots/1628-christmas-calendar.png)

## Advent calendar

24 doors, each with one thing Ægis can do and a button to try it. A door opens on its day and stays open afterwards, so whoever
starts on 23 December opens the missed ones then. Every year starts with closed doors. A tip about an area the user can't use is
replaced by another one. The server does not send the content of a door that is still closed. Doors 6 and 24 hide something else.

## Gift ideas

Pick a person from the [knowledge net](knowledge-graph.md), optionally with a budget, an occasion and a hint. Ægis suggests five
gifts and says why each of them fits.

- Every idea names the facts it rests on. Ideas without a valid fact are dropped, so nothing is made up about a person.
- Prices are rough estimates of the AI. There are no shops and no links.
- Illness, grief, separation and money worries are never shown to the model that writes ideas and greetings.
- Facts marked “local AI only” go to a local model. Without one they are left out, and the page says so.
- Ideas can be marked as bought or given and are not suggested again. *Gift ideas* is also in the menu of a person in the net.

## Greetings

Ægis writes a draft in the chosen tone, the user changes it and confirms. Nothing goes out by itself.

- The Telegram bot can only write to people who connected their own Ægis account with it. The message starts with who it is from.
- For everybody else the bot sends the finished text to the user's own chat, ready to forward. Copying and sharing work too.
- A greeting can wait for a chosen time. If the bot was off for more than twelve hours after that, the greeting is not sent any
  more and shows up as missed.
- At most 30 greetings per user and day.

## Chat and Telegram

In the chat it works in plain words: “open today's door”, “gift ideas for Lukas up to 50 euros”, “write Mara a Christmas
greeting”. Before a greeting is sent, the chat shows the text and waits for a yes in a new message.

| Telegram | |
| --- | --- |
| `/weihnachten`, `/weihnachten 5` | opens the next door or a certain one |
| `/weihnachten gift Lukas 50 €` | gift ideas |
| `/weihnachten greeting Lukas: see you on New Year's Eve` | writes a draft |
| `/weihnachten send` | delivers the last draft |

## For developers

- `aegis/weihnachten/`: `kalender.py` (tips and doors), `geschenke.py`, `gruesse.py` (drafts, queue, delivery), `telegram.py`. Routes in
  `aegis/routers/weihnachten.py`, chat tool in `aegis/agent/weihnachten_tools.py`, page in `aegis/web/js/views/weihnachten.js`.
- Tables `advent_doors`, `gift_ideas`, `greetings`; all three sync. Only the device that runs the bot delivers. The step to
  “sending” happens once, so a greeting goes out at most once.
- `AEGIS_HEUTE=2026-12-06` pins the date of the server for tests, `AEGIS_WINTER=aus` keeps the sidebar and the start page free of it.
- Checks: `tests/test_weihnachten.py`, `node e2e/weihnachten-seiten.mjs`.
