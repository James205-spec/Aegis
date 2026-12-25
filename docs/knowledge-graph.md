# Knowledge net

Since 0.154.0. Page `#/netz` (“Knowledge net”), start page widget, chat, Telegram. Code: `aegis/netz/`, `aegis/routers/netz.py`,
`aegis/web/js/netzgraph.js` (drawing), `aegis/web/js/views/netz.js` (page).

Everything Ægis knows as one net, in the manner of the graph view in Obsidian: the people, places, topics, events and companies it
remembers from your conversations, recordings and WhatsApp chats, and around them your knowledge bases with their documents, chats, recordings, dossiers, projects, notes
and the AI team. A line means “belongs together”, often with a word for it (“brother”, “lives in”).

![The knowledge net](screenshots/1610-knowledge-net.png)

## What Ægis remembers

Three minutes after the last message (or after twelve new ones) Ægis reads the new part of a conversation once and notes what is
still useful in weeks: up to eight entries with short facts and their links. That is one small request to the chat model per
conversation; it shows up under *Usage & costs* as “Knowledge net”.

- **Never stored:** passwords, PINs, account and card numbers (checked in code). The model is also told to leave out health, religion,
  and political opinion.
- **Private stays private:** what comes from a conversation with a “local only” knowledge base is read only by a local model,
  marked with a lock, and never shown to a cloud model.
- **Nothing is read twice, nothing gets lost:** without a key or budget Ægis waits and says so on the page.
- Conversations from before the net existed are read only on request (*Read earlier conversations*).
- With several devices the Pi does the reading; the entries reach Mac and PC with the sync.
- *Remember automatically* switches it off. *Forget* deletes an entry, on request for good. *Forget everything* empties the memory.

## Reading recordings

Since 0.167.0. [Recordings](plaud.md) are read through for the net as well: who was on the phone, for which company, which places, events
and projects came up, and how they are connected.

- **By itself, once Ægis analyses your recordings.** It is the same model that already tells calls and meetings apart. It costs one small request per
  recording, several for long ones, under *Usage & costs* as “Knowledge net”. Recordings older than 30 days are read only on request.
- **A folder is a topic.** If a recording is in the folder “Café in the hall”, everything learned from it hangs on the topic of the same name,
  and so do the recordings. If the net already knows that topic, both become one. Rename the folder or move a recording, and the net follows.
  When Ægis makes new folders, it is given the names of the topics the net already knows.
- **Every fact leads back to the place:** a tap on the recording below a fact opens the transcript where it was said.

![A topic with its recordings and what was learned from them](screenshots/1675-knowledge-net-topic-with-recordings.png)

- **Evidence:** people, companies and places count only if their name was said. “Speaker 1” is nobody. Your own surname means you.
  A fact that shares no word with the transcript is left out.
- **Deleting a recording** also removes what was learned only from it. *Delete what came from recordings* removes all of it, keeps the
  recordings and stops the reading.
- The same limits apply as for WhatsApp chats: no passwords or numbers, no health, religion, politics, sexuality or origin.
- Switch: *Knowledge net → Settings → Read recordings*. In the chat: “read my older recordings into the knowledge net”. Telegram:
  `/gedaechtnis aufnahmen`, also with `an`, `aus` or `alle` (the older ones too).

## Reading WhatsApp chats

Since 0.158.0. Imported [WhatsApp chats](whatsapp.md) are read through by content, not only counted: what the talk is about (hobbies,
trips, plans, work, music, games …), who and which places are mentioned, events with their date, companies, and how all of this is
connected.

- **One tap starts it.** The page says how many chats and messages wait and what it costs at your AI provider; nothing is read before
  you agree. After that new messages follow by themselves after each sync. With a local model it costs nothing and takes longer.
- **Whole history, oldest first,** in portions of up to 400 messages, cut at pauses. A few chats are read at the same time, the bar on
  the page shows how far it is. Older messages that arrive later with a full export are read too.
![An event found in a WhatsApp chat](screenshots/1619-knowledge-net-from-whatsapp.png)

- **Evidence:** an entry counts only if its name occurs in the messages (topics may be named by the model). Every fact shows the date of
  the message and the chat it comes from.
- **Groups** appear as entries of their own, linked to the members Ægis knows and to what was talked about.
- **Deleting:** delete a contact or a chat, and what was learned only from it disappears from the net. *Delete what came from WhatsApp*
  removes all of it and keeps the chats.
- The same rules apply as for conversations: no passwords or numbers, no health, religion, politics, sexuality or origin, no
  judgements about other people. A contact with a “local only” knowledge base is read by a local model only.
- Model: the one chosen under *Settings → WhatsApp*. In the chat: “read my WhatsApp chats into the knowledge net”. Telegram:
  `/gedaechtnis whatsapp`, `/gedaechtnis whatsapp an`, `/gedaechtnis whatsapp aus`.

Each user has their own net. The entries lie in the encrypted main database. Everything else in the picture follows the rights of
the page it comes from: a knowledge base you cannot open is not in your net.

## Using it

- **Before every answer** Ægis looks for entries that fit the message: names first, then rare words from stored facts (“who was
  the one with the bakery?”), then the names from the last questions. This takes milliseconds and no model. The matching facts go
  into the prompt; the line *Remembered: …* below the answer shows which ones and leads into the net.
- **Tool `wissensnetz`** in the chat: “remember that …”, “forget …”, “how are A and B connected?”.
- **Telegram:** `/gedaechtnis` (memory), `/gedaechtnis Name`, `/gedaechtnis vergiss Name` (forget), `/gedaechtnis aus` (off).
- The global search (Ctrl K) finds the entries too.

## The page

The colors come from the color world chosen under *Profile → Display*; the net stands on the same dark sky as the 3D widgets of the
start page. Shape and symbol tell the kinds apart, never color alone.

![A person with facts and connections](screenshots/1611-knowledge-net-person.png)

- Click an entry: facts with date and conversation, connections, *Ask in chat*. Point at one: only its links stay bright.
  Double-click opens the document, chat or knowledge base. Right-click or a long press: menu (edit, link, merge doubles, local AI
  only, forget).
- *Show surroundings* 1–3 shows only the surroundings of an entry (Obsidian's local graph).
- Wheel or two fingers zoom, dragging moves the net or a single entry, arrow keys and +/− work as well.
- Chips at the bottom switch kinds on and off. The settings hold display (arrows, names, sizes) and the four forces.
- The time lapse shows how the net grew.
- *List* shows the same as text, also for screen readers. With “reduce motion” the net stands still at once.

## The widget

![Start page with the knowledge net](screenshots/1616-start-page-knowledge-net.png)

The widget *Knowledge net* shows the best connected part. A tap on an entry opens it on the page. It appears once on existing start
pages; whoever removes it does not get it back.

## Limits

The quality of the entries depends on the chat model; small local models remember less and link less. Two people with the same
first name are kept apart only if the conversation says a full name. Doubles can be merged by hand. The reader was tried with
Ministral 3 8B on an invented chat; statements about others can still be wrong, so check what matters to you.

Tests: `tests/test_netz.py`, `tests/test_netz_whatsapp.py`, `tests/test_netz_aufnahmen.py`, `node e2e/netz.mjs`, `node e2e/aufnahmen.mjs`.
