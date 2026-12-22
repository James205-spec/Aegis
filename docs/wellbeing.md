# Well-being – how am I doing?

An area of the [WhatsApp agent](whatsapp.md) (*WhatsApp → Wellbeing*). It shows how the tone of your **own** messages changes
over the weeks and puts it next to your working hours.

**This is self-observation, not a diagnosis.** Ægis counts words. It cannot judge how you are really doing and does not
replace a conversation with people close to you or with professionals.

> **If you are not doing well:** in Germany TelefonSeelsorge **0800 111 0 111** or **0800 111 0 222** (free, anonymous,
> around the clock), medical on-call service **116 117**, in an emergency **112**. Elsewhere, call your local emergency
> number or a crisis line.

## What Ægis calculates

- **Weekly score (0–100).** In your own messages of a week Ægis counts words and emojis that sound light (“looking forward”,
  “it worked”) and ones that sound heavy (“tired”, “can’t be bothered”, “have to cancel”) – with German word lists. 50 means
  balanced. A week needs at least five of your own messages. Negations (“not tired any more”) are taken into account, irony
  is not.
- **Your usual range.** You are only compared with yourself: the median of your weeks (from four weeks on). If a week is
  clearly below, it counts as “lower than usual”; two such weeks in a row are a phase.
- **Topics:** exhaustion, sleep, drive, low mood, withdrawal, work pressure, tension & worries.
- **Your own assessment** (five levels, once a day, with a note) appears in the history as a diamond. It counts more than
  any word count – and is current even if the last export is older.
- **Suggestions:** at most five, concrete and gentle – about sleep, breaks, contact and small steps. If lower weeks
  persist, Ægis suggests talking to someone you trust or to professionals.
- **Help in a crisis:** if your messages of the last 30 days contain sentences that may sound like great distress, Ægis
  shows the support services at the very top. It does not quote the sentences back to you.

If your last own message is older than 14 days, Ægis says so and holds back suggestions that refer to “recently”. For a
current picture, export the most important chats again.

## Working hours from the iPhone

Your iPhone detects by itself when you arrive at and leave your workplace and reports only that event. **Coordinates never
reach Ægis** – the place stays in the Shortcuts app on the iPhone.

1. In Ægis turn on *WhatsApp → Wellbeing → Record working time from the iPhone*. Ægis shows
   two addresses – only this once. They contain your personal access code; only its hash is stored.
2. On the iPhone: *Shortcuts → Automation → New Automation → Arrive*, choose the work address as the place, “Run
   Immediately”.
3. Action *Get Contents of URL*: paste the address for “arrive”, method **POST**.
4. The same with *Leave* and the second address.

The iPhone must reach the Ægis server (Pi, Tailscale on). The Mac app is not reachable from outside; it receives the times
through the encrypted sync with the Pi.

Good to know: if “leave” is not reported (no signal), Ægis discards the open start after 18 hours instead of guessing an end.
Times can be added by hand and deleted one by one. “Create new addresses” invalidates the old access
code; so does switching off.

## Working hours and mood

Once Ægis knows both working hours and enough messages for four weeks, a sentence appears below the chart, for example:
“In weeks with more working hours your messages sounded lower on average.” This is an observation from a few weeks and says
nothing about cause and effect.

## Privacy

- **Only with consent.** Before that Ægis calculates nothing. “Withdraw consent” deletes working
  hours, self-assessments and the iPhone’s access.
- **Only your own messages, only for you.** Not even administrators see anybody else’s area.
- **Without an AI provider.** Everything is calculated with fixed word lists on your own device. No text and no value goes
  to a language model. The chat assistant has no tool for this area.
- **Not via Telegram.** `/whatsapp befinden` only points to the app and lists the support services.
- **Notifications:** optional, on Sunday evenings, without score or assessment (“your weekly review is ready”).
- Stored in the encrypted database (AES-256); between Mac and Pi only through the existing sync.
- Administrators can switch the area off for everybody under *Settings → WhatsApp → Wellbeing*.

## Check

`pytest tests/test_wellbeing.py` (20 tests) and `node e2e/befinden.mjs` (screenshots 110–117).
