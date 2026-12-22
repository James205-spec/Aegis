# Knowledge net

Since 0.154.0. Page `#/netz` (“Knowledge net”), start page widget, chat, Telegram. Code: `aegis/netz/`, `aegis/routers/netz.py`,
`aegis/web/js/netzgraph.js` (drawing), `aegis/web/js/views/netz.js` (page).

Everything Ægis knows as one net, in the manner of the graph view in Obsidian: the people, places, topics and companies it
remembers from your conversations, and around them your knowledge bases with their documents, chats, dossiers, projects, notes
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
first name are kept apart only if the conversation says a full name. Doubles can be merged by hand.

Tests: `tests/test_netz.py`, `node e2e/netz.mjs`.
