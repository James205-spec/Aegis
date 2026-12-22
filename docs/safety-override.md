# Safety override

With a separate **admin password**, administrators can lift Ægis’ safety rules for a short time – for example so that Ægis
does not ask before every single deletion while tidying up, or does not wait for “Allow” at every step of a desktop access.

## How it works

1. **Settings → Security → Safety override**: enter your login
   password and set the admin password (at least 10 characters, letters and digits, not the login password). Only the
   Argon2id hash is stored.
2. Type it in the chat yourself: `Überschreibe Sicherheitsrichtlinie, Passwort …` (“override the safety policy,
   password …”). This sentence has to be German so far; small typos and “ue” instead of “ü” don’t matter.
3. A red banner with the remaining time appears at the top. After the configured duration (default 15 minutes, 5–60) the
   rules apply again by themselves. To end earlier: write `Überschreibung beenden` (end the override), tap “End now”
   in the banner or send `/ueberschreibung beenden` in Telegram.

## What is lifted

| Rule | During the override |
|---|---|
| Confirmation before deleting and changing (tasks, conversations, accounts, settings, skills, mails, models, datasets …) | Ægis acts immediately |
| “Allow” card for desktop access | accesses to your own Mac/PC run without a button press |

## What is never lifted – and why

- **Passwords and API keys** are never shown in plain text, never accepted in the chat (they would go to the AI provider)
  and only stored hashed or AES-256 encrypted. Databases stay encrypted.
- **Command programs during desktop access** (Terminal, PowerShell, scripts, registry, Run dialog, program files). Without
  a confirmation, an instruction hidden in a web page or mail could otherwise run commands on the computer.
- **Permission on the computer itself:** whether and what Ægis may do on a Mac/PC remains a setting on exactly that computer.
- **Background jobs and the AI team:** nobody is watching there – the override applies only to the chat and Telegram.
- **Other accounts:** it applies only to the admin who entered it and only on the device where it was entered (state in
  `<data>/sicherheits-ueberschreibung.json`, not synced). If an answer runs on another computer of the network, Ægis keeps
  asking there.
- **Protection of third parties:** the rules for research about people remain.
- **Logging and notifications.**

## Guard rails against misuse

- **Typed only:** only text that a human sends in the chat or writes in Telegram is checked. Model answers, tool results,
  e-mails, WhatsApp, web pages, attachments, scheduled jobs and the AI team cannot trigger it. Spoken and forwarded
  messages and image captions don’t count.
- **No tool to switch it on:** the chat tool `sicherheits_ueberschreibung` can only do `status` and `beenden` (end). The
  settings (password hash, duration, Telegram) cannot be changed through the settings tool in the chat.
- **Password never in plain text:** the command never reaches the language model. The history shows “password ••••••••”,
  and Ægis deletes the Telegram message. Even your own window shows it only masked.
- **Failed attempts:** after 5 wrong passwords within 15 minutes it is locked for 15 minutes. Every failed attempt is
  reported.
- **Telegram:** switching on there only if “Also switch on via Telegram” is on (default: off). Ending
  always works.
- **Log:** start, end, every skipped rule, failed attempts, locks and password changes are in the log and under
  Settings → Security; start, end (with the number of skipped rules) and failed attempts also arrive as a
  notification and in Telegram. `/status` shows a running override too.

## For developers

A new safety rule that may be lifted: ask `ueberschreibung.erlaubt(core, user, channel)` at that point, log it with
`ueberschreibung.genutzt(core, user, "…")` and add it to `AUFHEBBAR` (`aegis/ueberschreibung.py`). Tests:
`tests/test_ueberschreibung.py`, interface: `node e2e/ueberschreibung.mjs` (screenshots 650–657).
