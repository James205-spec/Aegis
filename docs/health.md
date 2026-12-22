# Health page

One page shows the state of every device, service and background loop, with a button for whatever Ægis can repair itself.
Administrators open it under **Health** (`#/zustand`); in the chat and on Telegram the same comes from questions like
"Is everything running?". The code is in `aegis/zustand.py` and `aegis/hintergrund.py`.

## What it checks

| | |
| --- | --- |
| Devices | Free disk space, memory and temperature of this device, paired Mac, PC and iPhone, the connection to the server, AI computers |
| Services | Unfinished first setup, AI provider or local model, API keys, Telegram, backups, updates, knowledge bases, AI radar |
| Background | Every endless loop: reminders, sync, radar, training queue, team, … |
| Last errors | What any part of Ægis last wrote to its error log, without secrets, only in memory |

Each line is **fine**, **needs a look** or **doesn't work**. A Mac with its lid closed is "asleep", and something that was
switched off on purpose is "off"; neither counts as a problem. On a Mac or PC paired with the Pi the page shows both: this
device and the server.

## What the button repairs

Restart a loop that is stuck or has crashed, restart the Telegram bot, back up again, look for updates again, reconnect
the sync, check an API key again, start Ollama, read failed documents again. For everything else the line links to the
place where a person can fix it. Every repair is in the audit log. Only administrators can use the page and the repairs.

## Background loops

Loops start through `core.loops.start(key, factory, idle=…)`:

- A loop that crashes starts again by itself, after 5 seconds at first and at most 5 minutes later.
- `idle` is the longest silence in seconds that is still normal. Beyond it the page calls the loop stuck.

A repeated crash is only shown here; there is no notification for it yet.

## Adding a check

New parts of Ægis add one function to `aegis/zustand.py`:

```python
@check
async def printer(core):
    if not core.get("printer"):
        return []
    return [finding("printer", "dienste", "fehler", "printerOff", fix="printer", link="#/einstellungen?tab=printer")]
```

The sentence is `health.printerOff` in `aegis/web/i18n/de.json` and `en.json`, the name `health.name.printer`. `fix` is an
entry in `FIXES`. A new loop also needs its key in `LOOP_NAMES` and a name in `health.loop.<key>`. A check that fails or
takes longer than 8 seconds becomes a line of its own and never hides the others.

Tests: `tests/test_zustand.py`, `node e2e/zustand.mjs`.
