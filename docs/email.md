# E-mail from your Mac or PC

Ægis reads mails that are already on the computer and sorts them on the **Email** page into **invoices** and **tasks**.
It signs in nowhere, needs no mail password and changes nothing in the mailbox. In the **inbox** you read them like in a
mail program, and you can have replies or new mails drafted – on the page, in the chat or via Telegram. Nothing is ever sent
by itself.

![Overview](screenshots/612-mail-overview.png)

## Sources

| Source | Where | How |
| --- | --- | --- |
| Apple Mail | Mac, `~/Library/Mail/V*` | reads `.emlx` (including attachments from `Attachments/`). macOS asks once for **Full Disk Access** for Ægis (System Settings → Privacy & Security). |
| Thunderbird | Mac, PC, Linux | finds all profiles (`profiles.ini`), reads mbox files from the last position read and Maildir. Deleted mails (X-Mozilla-Status) stay out. |
| Outlook | Windows PC | asks classic Outlook via PowerShell/COM, without a password. The new Outlook lacks this interface – then drag `.eml` files into the inbox folder. |
| Inbox folder | anywhere | `Ægis/E-Mail-Eingang`: put `.eml`, `.emlx` and `.mbox` from any program in there. |

- Ægis suggests mailboxes it finds by itself (“found – set up”). Only someone at the device (Mac/PC
  app) or an admin may set one up; the source runs only on that device (`host`).
- Interval per source (default 10 minutes, Outlook 15), at most 250 mails per run, then it continues right away.
- Trash, spam, drafts and archive junk are skipped, sent mail only with “Read sent mail too”.
- Period: only mails of the last 60 days (Settings → Email → “How far back”).
- Duplicate mails (same Message-ID from two sources) end up in Ægis only once.

## Sorting

1. **Fixed rules** always run: invoices by amount, invoice number, due date, IBAN (mod-97 checked) and words such as
   “Invoice”, “Reminder”, “Credit note”. Direct debit, “already paid” and PayPal receipts
   are settled right away. Tasks come from requests in the new part of the mail – quotes, signatures, newsletters and
   phrases don’t count. Deadlines like “by Friday” or “by 15 Dec” become dates. The rules are written for German mails.
2. **AI (optional):** if a model is set (Settings → Email, empty = default model, local too), it also classifies
   mails, except newsletters. The mail counts as data, not as an instruction; Ægis takes amounts only if they appear
   literally in the mail.
3. By hand: every mail can be re-sorted as invoice, task or “Info only”, or classified anew. Invoices and
   tasks edited by hand in the board are kept when re-classifying.

Tasks go into the **task board** with one click (with a link back to the mail), or immediately with
*Tasks straight to the task board*. Done in the board means done in the mails.

## Inbox

![Inbox](screenshots/700-inbox-overview.png)

- Three columns: on the left **views** (all, unread, invoices, tasks, information, newsletters, with attachment, with draft,
  not yet classified) with counts and the **mailboxes** one by one; in the middle the list grouped by day (search, sort
  new/old/sender, “mark all read”); on the right the reading pane with actions, attachments, recognised invoices/tasks and
  the **thread** (same subject without Re:/Fwd:).
- Read/unread applies only in Ægis; nothing changes in the mailbox. Keys: `j`/`k` next/previous, `r` reply, `/` search.
- Below 1100 px width a click opens the mail as its own page; on the phone the views are a row at the top
  ([709](screenshots/709-phone-inbox.png)).

## Drafting

![Draft to all](screenshots/702-draft-api-reply-to-all.png)

- Below every mail: **Reply**, **Reply all**, **Forward**, plus a wish (“accept
  the meeting on Tuesday”) and a tone (short, friendly, formal, casual, detailed). Ægis writes **two versions** to choose
  from. Recipients, subject (Re:/Fwd:), Reply-To and Cc for “reply all” (without your own addresses) are set by Ægis; the
  quote or forwarded mail is attached below.
- **New mail** (`#/mails/neu`): recipient, subject and key points – Ægis writes it
  ([706](screenshots/706-draft-new-mail.png)).
- Everything stays editable: recipients, subject, text, “Rephrase with instruction”. The
  **Drafts** page lists open, approved, sent and discarded drafts and holds the **signature**, default tone and
  your own addresses ([707](screenshots/707-draft-list.png)).
- The AI invents no facts (if something is missing, `[placeholder]` appears in the text), keeps the formal/informal address
  of the mail and treats the mail as data, not as an instruction. For context it reads recognised invoices and tasks and
  earlier mails with the same person.

### Which model writes

| Mode | Model | Shown as |
| --- | --- | --- |
| **Local** | the local model of the local mode – no mail goes to an API | “Lokal · Qwen 3 8B” ([703](screenshots/703-draft-local-variants.png)) |
| **API** | Settings → Email → “Model for drafts”, empty = chat default model | “API · Mistral · mistral-large-latest” |
| no model ready | fixed template without AI (salutation, placeholders, closing) | “Vorlage ohne KI” (template without AI, with a note on what is missing) |

Admins switch the mode right on the page (API | Local). Every draft remembers who wrote it.

### Approval and sending

1. **Check & release** – asks for confirmation and needs recipients and text. Only then the ways to send
   appear ([704](screenshots/704-draft-approved-mail-program.png)): **open in the mail program** (`mailto:`),
   **download .eml** (opens as an unsent draft, with In-Reply-To/References), **copy text**. Sending happens in your own mail
   program.
2. Direct sending only if an admin has set up SMTP – and even then only approved drafts and after a confirmation.
3. **I've sent it** marks the draft; any change after approval sets it back to “draft”. Approval and
   sending are logged.

## Chat, Telegram, status

- Tools: `mails` (overview, invoices, tasks, search), `mails_abrufen` (fetch), `mail_bearbeiten` (paid, done, into the board,
  re-sort), `mail_quelle` (create/change sources).
- `mail_entwurf`: “Reply to Anna that the page comes back by 12 Dec” writes a reply draft and shows it with a link to check
  it ([708](screenshots/708-chat-draft.png)); changing, showing and discarding work in the chat, approving and SMTP sending
  only after an explicit confirmation in a new message. The lean local chat loads the tool on phrases like “draft a reply”,
  “write back” or “forward”.
- Telegram: `/mails`, `/mails abrufen`, `/mails rechnungen`, `/mails aufgaben`, `/mails suche <term>`, `/mails entwuerfe`,
  `/mails entwurf <search> – <instruction>` (writes a draft, sends nothing).
- `/status` and the control center show running fetches with progress; search everywhere finds mails.

## Data and security

Mails, invoices and tasks live in the AES-256 encrypted main database (`mail_sources`, `mail_messages`, `mail_invoices`,
`mail_tasks`, `mail_drafts`, `mail_prefs`) and sync between Mac, PC and Pi. Ægis does not copy attachments: the text of
readable attachments (PDF, text) goes into the database, the original is opened from the mailbox when needed – only on the
device where it is stored. Every source and every fetch is logged.

## Code

- `aegis/mail/parse.py` – reading mails (eml, emlx, mbox), attachments, limits
- `aegis/mail/quellen.py` – finding and reading mailboxes (Apple Mail, Thunderbird, Outlook, folder)
- `aegis/mail/einordnen.py` – rules and AI for invoices and tasks
- `aegis/mail/store.py`, `aegis/mail/abruf.py` – storage, background fetching, progress
- `aegis/mail/entwurf.py` – drafts: model by mode, recipients, template, approval, mailto/.eml, SMTP
- `aegis/routers/mail.py` – API `/api/mails` (including `/facetten`, `/gelesen`, `/entwuerfe`, `/entwurf-modell`);
  interface `aegis/web/js/views/mails.js` (inbox) and `mail-entwurf.js` (drafts)
- `aegis/agent/mail_tools.py` – chat tools including `mail_entwurf`
- Tests: `tests/test_mail.py`, `tests/test_mail_entwurf.py` (simulated mailboxes in `tests/mail_fixtures.py`),
  `node e2e/mails.mjs`, `node e2e/mails-entwurf.mjs` (screenshots 700–709)
