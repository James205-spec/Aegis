# Recordings from a Plaud recorder

Ægis fetches the recordings of a Plaud Note, Note Pro or NotePin by itself: transcript, summary, marks and sound. They become
searchable, and Ægis works out what kind of recording it is and makes something useful of it. The page is called **Recordings**
(`#/aufnahmen`).

![A meeting with its minutes, tasks and transcript](screenshots/1643-recording.png)

## To-dos, calls and meetings

| You record | Ægis makes of it |
|---|---|
| **Your own to-dos** (“I still have to …”, a shopping list) | A task for every item, right on the task board, with the date if you say one |
| **A phone call** | A call note: what it was about, with whom, what was agreed, what stayed open. Tasks as suggestions |
| **A meeting** | Minutes: topics, decisions, open points, who was there. Tasks as suggestions, yours apart from those of others |
| **Anything else** (an idea, a talk) | A note with the key points |

- A language model recognises the kind from what is said, not only from the number of speakers. The page shows what it went by.
- **Wrong kind?** Tap the kind on the recording and choose another one. Ægis reads the recording again, takes to-dos it had put on the
  board by mistake off again (unless somebody has already worked on them), and uses your last corrections as examples for new recordings.
- **Nothing made up:** every task, agreement, decision and open point needs a word-for-word quote, and Ægis checks that the quote is
  really in the transcript. Without one it is left out. The time next to it plays that place. The short text at the top, the topics and the
  key points are the model's own words; they carry no quote.
- Only to-dos from the last three days go to the board by themselves, and only those you dictate for yourself. This can be turned off under
  Settings → Recordings; then they stay suggestions, with one button for all of them.
- Call notes and minutes can be downloaded as a PDF, without the transcript.
- Recordings from the last 30 days that were fetched before this existed are sorted by themselves, 25 per run. Older ones on request
  (*Analyse*).

## Connect

1. In the Plaud app, turn on **Private Cloud Sync**. Without it the recordings stay on the phone, and Plaud has nothing to hand out.
2. In Ægis open **Recordings → Connect Plaud** and sign in on Plaud's own page. Ægis never sees the password.
3. The first recordings arrive within a minute.

Plaud only sends the browser back to `https` addresses or to the same computer. If Ægis runs under a plain `http` address in the home
network, the dialog asks you to copy the address of the last page into Ægis instead.

Ægis uses Plaud's official read access for other programs ([Plaud MCP](https://support.plaud.ai/hc/en-us/articles/57751078986265-Plaud-MCP)).
It can only read: nothing changes in Plaud, whatever you do in Ægis. Recordings in shared team workspaces are not included. The USB
cable is no alternative, because Plaud blocks access to the files on newer devices.

## What happens then

- **Fetching:** every 15 minutes (adjustable), on the device where you signed in, as long as Ægis runs there. Connected on the server, it
  also works while the computer is off. The recordings [sync](raspberry-pi.md) to your other devices; the sign-in does not.
- **Transcripts come from Plaud** and use up Plaud's minutes. If Plaud has none, *Transcribe with Ægis* uses the
  [speech recognition](voice.md) set up in Ægis.
- **Summary:** Plaud's own stays below the call note or the minutes.
- **Sound** is passed through from Plaud while you listen; Ægis does not store it. It only plays on the device with the sign-in.

A task can go to the task board, where it links back to the place in the recording. A recording can be added to a knowledge base; then
everyone with access to that knowledge base can read it. Deleting a recording in Ægis leaves it in Plaud, and Ægis does not fetch it again.

## In the chat and over Telegram

- Chat: “What did we agree on with Henry?”, “Show me my calls from this week”, “Put the task with the quote on the board”, “That was a phone
  call, not a meeting”, “Fetch my new recordings”.
- Telegram: `/aufnahmen` lists the latest ones, `/aufnahmen 1` reads the first, `/aufnahmen suche floor` searches,
  `/aufnahmen calls` shows one kind (`todos`, `calls`, `meetings`, `notes`), `/aufnahmen 1 call` corrects the kind,
  `/aufnahmen aufgaben` shows open tasks, `/aufnahmen abrufen` fetches now. A new recording is announced by itself, with what became of it.

## Privacy

- Every user connects their own account. Nobody else sees the recordings, not even administrators.
- The sign-in is stored encrypted and never leaves the device. Transcripts are in the encrypted database.
- Analysing sends the transcript to the AI provider of the chat. In local mode the local model does it. It can be turned off under
  Settings → Recordings.
- **Only record people who have agreed.** In Germany, secretly recording a conversation is a criminal offence (§ 201 StGB).

## For developers

- `aegis/plaud/client.py` sign-in (OAuth 2.1 with PKCE and dynamic registration) and reading, `abruf.py` fetching, `arten.py` the kinds,
  `auswerten.py` what is made of them,
  `store.py` data, `telegram.py`; tools in `aegis/agent/plaud_tools.py`, API in `aegis/routers/plaud.py`.
- Plaud has two kinds of accounts with different tools. `Reader` finds out which one it is.
- Tests: `tests/test_plaud.py` and `node e2e/aufnahmen.mjs` (screenshots 1640–1649 and 1660–1664) run against a stand-in (`tests/plaud_server.py`).
  The sign-in and the older kind of account were also checked against Plaud's published server (`@plaud-ai/mcp` 0.3.20) with made-up data. A
  real Plaud account and the newer kind of account have not been tried yet.
