# Release notes

Every push to `main` gets its own version (since 0.50.0), so the states can be told apart. The Pi pulls every state
itself; Mac and PC fetch it from the Pi – or, without a server, from GitHub – and rebuild themselves (see
[Updates](docs/builds.md)). There is no GitHub build.
The entries up to 0.82.2 are short summaries.

## 0.167.0 – 2026-12-25

### Recordings in the knowledge net

- **Ægis reads your recordings into the [knowledge net](docs/knowledge-graph.md#reading-recordings):** people, companies, places, events and
  topics from calls, meetings and notes, connected with what it already knows. Each fact leads back to the place in the recording.
- **Folders are topics:** everything learned from a recording hangs on the topic of its folder, recordings included. Renaming a folder or
  moving a recording changes the net too, and new folders take their names from topics the net already knows.
- **On the pages of recordings and topics** a new panel shows what they have to do with in the net.
- Recordings of the last 30 days are read by themselves, older ones on request. Switch, chat and Telegram (`/gedaechtnis aufnahmen`)
  included. Deleting a recording takes back what was learned only from it.
- An entry of the net opened by a link now stands in the middle of the picture.

## 0.166.0 – 2026-12-25

### Recordings: topics with a mind map

- **Recordings about the same project or subject come together in one folder** by themselves. New ones join after they have been fetched.
- **A mind map puts the thoughts in order:** branches, thoughts and open questions from all recordings of the topic. A tap opens the
  recording at that place.
- **Next steps:** suggestions drawn from what was said; one click puts one or all of them on the task board.
- Rename topics, make your own, choose the recordings, dissolve a folder. Ægis respects what you have decided.
- Also in the chat, in Telegram (`/aufnahmen topics`), in the search everywhere and as a PDF. New setting: *Bring recordings together into
  topics* (on).

## 0.165.0 – 2026-12-25

### Recordings: to-dos, calls and meetings

- **Ægis recognises what a recording is:** your own to-dos, a phone call, a meeting or a note – from what is said, not only from the number
  of speakers.
- **Something useful comes out of each:** to-dos you dictate go straight to the task board; a call becomes a call note (agreed, left open);
  a meeting becomes minutes (topics, decisions, open points); a note gets its key points. Tasks from calls and meetings stay
  suggestions, yours apart from those of others.
- **Correct the kind with one tap**, in the chat or in Telegram (`/aufnahmen 1 call`). Ægis reads the recording again, takes back to-dos it
  had put on the board by mistake and learns from the correction.
- **Nothing made up:** agreements, decisions, open points and tasks need a quote that is really in the transcript.
- Filter by kind, PDF of call notes and minutes, notifications that say what became of a recording.
- Recordings from the last 30 days are sorted by themselves after the update. New setting: *Put your own to-dos on the task board right
  away* (on).
- Weekdays (“until Tuesday”) are now looked up in a calendar instead of being left to the model.

## 0.164.1 – 2026-12-24

- **New address on GitHub:** the repository is now at [James205-spec/Aegis](https://github.com/James205-spec/Aegis). Updates,
  installer, Docker, documentation and both videos use it. GitHub forwards the old address only as long as nobody else takes the
  old name.
- **Existing installations move by themselves:** after this update a server points its clone to the new address, Mac and PC get it
  with the new build. A clone of your own: `git remote set-url origin https://github.com/James205-spec/Aegis.git`.

## 0.164.0 – 2026-12-24

### Recordings from a Plaud recorder

- **New page Recordings** (`#/aufnahmen`): connect a Plaud Note, Note Pro or NotePin, and Ægis fetches new recordings by itself every
  15 minutes, with transcript, summary and marks. You sign in on Plaud's own page; Ægis can only read and never sees the password.
- **Tasks from conversations:** a language model finds what somebody promised or was asked to do. Every task needs a quote that is
  really in the transcript, and one click puts it on the task board.
- **Listening:** tap a time in the transcript and the sound jumps there. If Plaud has no transcript, Ægis can write one itself.
- Search over all recordings, also in the search everywhere; add one to a knowledge base; two chat tools; `/aufnahmen` in Telegram.
- Private Cloud Sync has to be on in the Plaud app. Details: [docs/plaud.md](docs/plaud.md).

## 0.163.1 – 2026-12-23

### The AI team speaks English all the way through

- With the app set to English, parts of the AI team were still German: the lines on what a team member is doing, the number of failed
  tests on the project page, tool names in the work report, whole sections of a case file and labels in its PDF. They are English
  now, also in case files that already exist. A PDF that was made earlier stays as it is.
- **What people and models wrote stays untouched:** only the text Ægis adds itself is translated (`aegis/team/case_text.py`).
- Case file summaries, the message in the chat, the notebook title and a new project's `PROJEKT.md` are written in the language of
  the account.
- Numbers in charts and reports follow the language (34.78 % instead of 34,78 %).
- **Fixed:** the bar for a lost connection showed a technical key instead of its text, in German too.

## 0.163.0 – 2026-12-23

### Christmas: advent calendar, gift ideas, greetings

- **Advent calendar** with 24 tips about Ægis to try right away, in the sidebar and on the start page in December. Missed doors can be
  opened later, so it is worth starting on 23 December too.
- **Gift ideas** for people in the knowledge net, with budget, occasion and the facts each idea rests on. Facts marked “local AI
  only” stay with a local model.
- **Greetings:** Ægis writes a draft, the user changes and confirms it, the Telegram bot delivers it, now or at a chosen time – to
  connected Ægis accounts, for everybody else to the own chat for forwarding.
- All three also in the chat and on Telegram with `/weihnachten`. Details: [docs/christmas.md](docs/christmas.md).
- **Left out on purpose:** illness, grief, separation and money worries are never shown to the model that writes ideas and greetings.

## 0.162.0 – 2026-12-23

### Programs run in a sandbox on Windows too

- **Programs of the AI team on Windows** (code, its tests, test servers) run in an AppContainer: no access to the data and keys
  of Ægis, the home folder or other drives, no network and no access to other processes. If a manipulated web page or message
  talks the AI into running something, the damage stays small. Test servers in projects of administrators and `npm install`
  reach the internet, but neither this computer nor the home network.
- **Two things Windows leaves open:** a program can take a picture of the screen and read most settings of the account in the
  registry, its environment variables among them. So on Windows running code stays with administrators.
- **Memory and the number of processes** are limited now, and the time limit also ends what a program has started.
- **Fixed on the way:** `npm install` and `npm start` did not start in projects on Windows.
- **Different inside:** Bash (Git) and Go don't run and say so. The installer lets containers read the Python runtime of Ægis
  when it lies outside `C:\Program Files`.
- Checked on a real Windows (workflow **Sandbox**), also with an account without administrator rights. Details:
  [docs/ai-team.md](docs/ai-team.md#sandbox).

## 0.161.0 – 2026-12-23

### Winter look with snowfall

- **Winter colours and gentle snowfall** behind the content and in the knowledge net, and a small hat on the orb. In 2026 from 24 to 31
  December, from 2027 on every year from 1 to 31 December. It comes and goes by itself, also in a page that stays open; after
  that the chosen colour world is back.
- **Colours only, or off:** Profile → Display → Color scheme → Winter look, in the chat, or on Telegram with `/startseite winter aus`.
  There is a preview too.
- **Frugal:** the snow stands still without focus, behind an open window and with “reduce motion”; while it snows no surface blurs its
  background. Details: [docs/winter.md](docs/winter.md).

## 0.160.0 – 2026-12-23

### Programs run in a sandbox on the Mac too

- **Programs of the AI team on macOS** (code, its tests, test servers) only see their own folder: no access to the data and
  keys of Ægis, the home folder, the keychain, the clipboard or other apps, no network and no signals to other processes. If a
  manipulated web page or message talks the AI into running something, the damage stays small. Test servers in projects of
  administrators keep the network, but not the access to data.
- **It is tried out, not just switched on:** before the first program Ægis attempts all of that itself in the sandbox. Only if
  every attempt fails may other accounts run code on the Mac as well; otherwise that stays with administrators.
- **The environment of other processes** needs a rule of its own on macOS. Without it a program could have read the access key
  that the Mac app hands to its backend.
- A limit on the number of processes now applies on macOS too. Swift keeps its module cache in the temporary folder.
- A tool in `~/.local/bin` or `~/.cargo/bin` no longer opens up the folder next to it (Linux too).
- Checked on real macOS 15 and 26 (workflow **Sandbox**). Details: [docs/ai-team.md](docs/ai-team.md#sandbox).

## 0.159.1 – 2026-12-23

### Sandbox: room for macOS and Windows

- `aegis/sandbox.py` picks the part that fits the system. macOS and Windows get a module of their own each; until then
  nothing changes there: only administrators may run code.
- The message for everybody else no longer claims that only Linux can isolate programs.
- New workflow **Sandbox**, only started by hand: runs the sandbox tests on a real macOS or Windows.

## 0.159.0 – 2026-12-23

### Security audit

The whole app was checked: access rights of all routes, login, uploads, web fetches, tools of the AI, terminal, desktop
access, Telegram, sync, interface, dependencies and installers. These gaps are closed:

- **Programs of the AI team run in a sandbox (Linux).** Code from a workspace, its tests and the test servers of projects
  ran under the same system account as Ægis, so any account could have used them to read keys and databases. Now they only
  see their own folder, have no network and can't touch other processes. Where the system can't isolate them completely
  (Linux before 6.12, macOS, Windows), only administrators may run code. Files a program leaves behind are only taken over
  if they really are in its folder. See [docs/ai-team.md](docs/ai-team.md#sandbox).
- **Web fetches can't reach the own network by detours:** the address is checked at the moment of connecting, so a name that
  changes its address in between leads nowhere. Addresses of a Tailscale network count as internal now. Pages, feeds and
  research answers stop at a size limit while they load.
- **Without a login the server accepts only small requests** (1 MB). Before, large bodies were read before the login was
  checked.
- **Passwords:** attempts are counted before the check, so many guesses at the same time no longer slip through; changing
  the own password has a lock-out too; overlong input is refused; only a few password checks run at once.
- **Linux installer:** the first account of a new installation needs the setup code that the script prints, as with Docker.
- **Smaller things:** employees no longer see names of knowledge bases and connectors that are closed to them (AI team
  editor); project ZIPs have a limit for the unpacked size; links from web pages can never run a script; Caddy no longer
  passes on `Tailscale-…` headers from outside; the training on the PC loads its checkpoint without executing code.
- **New:** [SECURITY.md](SECURITY.md) – how to report a vulnerability and what Ægis protects against.

## 0.158.0 – 2026-12-23

### Knowledge net: WhatsApp chats are read through, colors of Ægis

- **WhatsApp chats by content:** until now a chat only added its contact to the net. Now Ægis reads the imported chats through from
  the first message on and remembers what they are about: topics, people, places, events with their date and companies, and how they
  are connected. One tap on the page starts it, with the number of messages and the cost beforehand; new messages then follow by
  themselves. Also in the chat and as `/gedaechtnis whatsapp` on Telegram.
- **Where it comes from:** every fact names the date and the chat. Names nobody has written are thrown out. Deleting a contact or a
  chat takes back what was learned only from it; everything from WhatsApp can be deleted at once.
- **New kinds:** events and WhatsApp groups with their members.
- **Colors:** the net and its start page widget take their colors from the chosen color world and stand on the same dark sky as the
  other 3D widgets, in the light theme too.
- Details: [docs/knowledge-graph.md](docs/knowledge-graph.md#reading-whatsapp-chats).

## 0.157.1 – 2026-12-23

### Roadmap housekeeping

- The parent items L2 (English catalog part 1) and L4 (server side) are ticked in `docs/roadmap.md`; all their
  parts were already done. The language and video part of the list is complete.

## 0.157.0 – 2026-12-22

### Mac and PC update themselves without a server

- **Until now updates only came through a paired server.** A Mac or PC without a Raspberry Pi stayed on its version for good.
  Now it looks for a new version on GitHub itself, downloads the source, builds the app in the background, swaps it when
  nothing is running and goes back to the old one if the new one doesn't start. The same applies when the server hands out no
  source, as with Docker. With a Raspberry Pi nothing changes.
- **By itself at most once a day**, and never to a commit younger than ten minutes; *Update now* works any time.
  This needs the repository to be public. As long as it isn't, the page says so instead of claiming to be up to date.
- **An app built from changed source is not replaced unasked.** Apps built from a clone now know their commit and whether it
  is on GitHub's `main`.
- **Missing build tools:** the Mac names Apple's Command Line Tools and opens their installation; the Windows build
  fetches Inno Setup by itself (pinned checksum, no administrator rights) and no longer needs `-Version`.
- **Mac app:** it no longer asks new users for a GitHub token at the first start.
- **Smaller downloads:** GitHub's source archive leaves out pictures, videos and tests – about 8 instead of over 400 MB,
  also for the Docker installation.
- The messages on the update page are available in English.

## 0.156.0 – 2026-12-22

### Mac menu bar and Windows installer in German and English

- **Mac app:** the menu bar, all dialogs and messages and the permission questions of macOS follow the language of the
  Mac: German on a German Mac, English everywhere else. Another language just for Ægis can be set under *System Settings →
  General → Language & Region → Applications*.
- **Windows:** the installer follows the language of Windows, start menu entries included. Existing installations keep
  their language when they update.
- **Fixed:** the Mac menu entry for ⌘W said that it quits Ægis. It only closes the window, Ægis keeps running; the entry
  and the guide now say so.

## 0.155.2 – 2026-12-22

- The picture of the move to the Raspberry Pi shows the example IP address correctly.

## 0.155.1 – 2026-12-22

- The *Features* link at the top of the README jumps to its section again.

## 0.155.0 – 2026-12-22

### The whole GitHub page is in English

- **Menu names:** the README and all guides call every page, setting and button by its English name, exactly as the English
  interface shows it. The menu bar of the Mac app and the Windows installer are still German; the guides say so.
- **Pictures:** all screenshots on the pages show the English interface and have English file names. The setup video is
  re-recorded with an English terminal. The pictures take less than half the space, so the pages load faster. Three pictures that only exist in German are gone.
- **Setup:** the installer and the backup script for the Raspberry Pi, the build scripts for Mac and Windows and the
  workflows on GitHub print English. The installer's option is now called `--transfer`; `--uebernahme` keeps working.
- **These notes:** the entries up to 0.82.2 are now short English summaries.
- **For developers:** `AEGIS_E2E_ENGLISH=1` turns every browser flow into English screenshots (`e2e/lib-english.mjs`), and a
  test keeps German out of the documentation.

## 0.154.0 – 2026-12-22

### Knowledge net: everything Ægis knows, to click through

- **New page *Knowledge net***, in the manner of Obsidian's graph view: people, places, topics and companies, and around them
  knowledge bases, documents, chats, dossiers, projects, notes and the AI team. Click for facts and connections, search,
  filter, show only the surroundings of an entry, adjust the forces, play how the net grew. As a list, too.
- **Ægis remembers by itself** who and what your conversations are about, with links such as “brother” or “lives in”. Never
  passwords or account numbers; what comes from “local only” knowledge is read by the local AI only. Earlier
  conversations are read on request. Everything can be corrected, merged and forgotten, and the whole thing switched off.
- **Used in the chat:** what fits a message is there before the answer; *Remembered: …* below it shows what. “Remember that …”
  and “forget …” work in the chat, `/gedaechtnis` in Telegram.
- **Widget *Knowledge net*** for the start page; it appears once on existing pages.
- How it works: [docs/knowledge-graph.md](docs/knowledge-graph.md).

## 0.153.3 – 2026-12-22

- The old version tags are gone from GitHub, and a push no longer creates one. The version number and these notes tell
  the states apart.

## 0.153.2 – 2026-12-22

### No more links to the GitHub releases

- The last two old app packages are gone from GitHub, so nothing points there any more: the dialog for pairing
  a Windows PC says that the installer is built from the repository, the release notes in the Help menu of the Mac app
  open the changelog, and the Mac guide explains where updates come from. A test keeps it that way.

## 0.153.1 – 2026-12-22

- Brings back 0.152.4 and 0.152.5 (AI radar widget and evening PDF), which 0.153.0 had overwritten by mistake.

## 0.153.0 – 2026-12-22

### Current state cleaned up for a public repository

- **No private names, quotes or device names** in code, comments, docs, release notes, test data, screenshots and example
  reports. The demo person is Robin Falk; `tests/test_public.py` watches over it. A scan of the current state and the
  whole history found no real keys.
- **Team reports and prompts** no longer address a fixed name: the section is called *Questions*, and
  without a name the report says *Client*.
- **Traffic cameras:** the quick picks of a new installation are eight large German cities. An installation already in use
  keeps the list it had (Settings → OSINT → “Traffic cameras: quick picks”).
- **Screenshots:** 724 pictures no page links to are gone, which makes the checkout about 1 GB smaller. The ones that
  showed a private name are recorded again.

## 0.152.5 – 2026-12-22

### AI radar: widget and evening PDF come reliably again

- **Widget:** saving the home page while the AI radar was switched off removed its widget for good. Widgets of an area
  that is off now keep their place, like the entries of the left column always did. The radar widget comes back once onto
  existing home pages and is part of the standard page; whoever takes it off again keeps it off.
- **Evening PDF:** the day counted as done before the report was built. If the Pi restarted in that moment – every update
  restarts it – the PDF was lost without a word. Now the day only counts once the report exists.
- The evening report runs in a loop of its own. Before, one source that kept its line open could hold up the whole radar
  and with it the report. A source now gets three minutes, and an error in one no longer costs the others their turn.
- If blog images and benchmarks take longer than ten minutes or fail, the PDF goes out without them.
- Page links longer than 400 characters no longer cause an error on every check.
- **Health page:** says when the radar is switched off (then page, widget and PDF are all gone) and whether the evening
  PDF comes, is not wanted or has been missing.

## 0.152.4 – 2026-12-22

### A steadier test

- The test for copying a model trained on the Mac to the PC no longer fails when the copy is quicker than the check.
  Nothing changes in the app.

## 0.152.3 – 2026-12-22

### No more test e-mails on every push

- The *Tests* workflow no longer starts on every push or once a week. The Actions budget was used up, so GitHub refused
  every run and sent an e-mail each time. It still runs by hand (Actions → Tests → Run workflow) and for pull requests;
  before a push the tests run locally ([Tests](docs/testing.md)). A new test keeps it that way.
- The test for installing Ollama on Windows no longer fails on fast machines. Nothing changes in the app.

## 0.152.2 – 2026-12-22

### MIT License

- Ægis is now released under the [MIT License](LICENSE). The README names the third-party parts that keep their own
  license, including the two GPL packages (`hachoir`, `pillow-heif`) that matter when a built app is passed on. Nothing
  changes in the app.

## 0.152.1 – 2026-12-22

### No GitHub build on its own

- A test now makes sure that every workflow that builds the apps or publishes a release (*Mac app*, *Windows
  app* and any future one) can only be started by hand (Actions → Run workflow). Nothing changes in the app.

## 0.152.0 – 2026-12-22

### Short clips for the README (nightly list V3)

- Three clips of 12–20 seconds, recorded from the running app with the English interface and the demo company:
  desktop access with a live session (one *Allow*, the next step runs without a new card), a company check from the
  name to risk score and leads, and fine-tuning on the office PC with the learning curve growing live. The README
  shows them as GIFs next to the matching features; each links to its MP4.
- New `e2e/record_clips.mjs` records them. Every clip is also a check: it fails when a step does not happen or when
  German shows up on the screen.
- Desktop access follows the user's language: the request card (steps, rights, states), the result in the chat, the
  demo answers and the live session line. The demo model understands “Open Calculator on my Mac and type 12*7=”,
  “Click “Full screen” on my Mac” and “Which apps are running on my Mac?”, and keeps the reason in the user's words.
- Server texts: numbered result lines (“1. ✓ …”) are translated, and a value in the middle of a template no longer
  runs across “ – ” into the next part of a line.

## 0.151.0 – 2026-12-22

### English tour video and README screens (nightly list V2, part b; V1, parts b and c)

- `docs/media/tour.mp4` (+ GIF and poster) is recorded again with the English interface and English captions. Every
  scene shows the demo company Northwind Ltd: company check, headquarters in 3D, AI investigator, local AI,
  fine-tuning, inbox, skills and connectors, terminal, WhatsApp, camera wall, costs and AI radar.
- All README screenshots are now English (new flow `e2e/tour-englisch.mjs`, screens 1436–1449, with English mails
  and WhatsApp exports from `e2e/make_mails_en.py` and `e2e/make_whatsapp_en.py`). The note about German screens is
  gone. The research targets stay German register companies, because the company check reads the German register.
- More server texts follow the language: the `run` commands in the terminal (help, `run system`, `run server`),
  mail summaries (“1 request for you: …”, invoice lines), WhatsApp contact hints, hardware summaries (“This Mac”),
  authority kinds and findings in the AI investigator, and money amounts (k/m/bn).
- Fact values next to a label and texts like “Name (role)” are translated piece by piece; place names and labels the
  user typed (`ort`, `label_raw`) stay as they are, so “Garching bei München” keeps its name.
- Counts and optional parts in these texts are now whole sentences instead of glued pieces, so each one has a
  clean translation.

## 0.150.0 – 2026-12-22

### English setup video (nightly list V2, part a)

- `docs/media/setup.mp4` is recorded again with the English interface and the demo company Northwind Ltd. It now
  shows the guided first start – name, language and the three AI choices (own key, local model, demo mode) – instead
  of the settings pages, and ends on the phone in English. 3:10 instead of 2:10.
- The step note of a web search reads “3 hits from …” in English (the German wording is now “3 Treffer von …”), and
  the default company name shows as “My company”.
- The setup guide (`docs/setup.md`) and the README describe the language choice.

## 0.149.0 – 2026-12-22

### English demo world and the first English README screens (nightly list V1, part a)

- The demo model now follows the language note like a real model: with English chosen it understands English prompts
  (“Search online for …”, “Add a task: …”, “Remember that …”, “Show my open tasks”, “Check the company …”) and answers
  in English – knowledge answers, web search, tasks, memory, schedules, files, research files and WhatsApp summaries.
- English demo company Northwind Ltd with an English employee handbook, travel expense policy and IT security policy
  (`e2e/make_docs_en.py`).
- New flow `e2e/readme-englisch.mjs`: start page, answer with sources, “Ask your team” and three phone screens with the
  English interface (screenshots 1430–1435). The README now shows them.
- Chat stream events are translated for English users too: step notes (“3 hits in …”), the database choice (“general
  database”, “only for matching keywords”) and the sources appear in English while the answer is still running.
  Quoted step arguments use English quotation marks.
- The language setting on the profile page no longer says that pages are missing.
- Two UI checks wait for the page to redraw instead of reading it at once (saved model ID in the OSINT settings,
  navigation after switching the language).
- New tests: `tests/test_demo_englisch.py`.

## 0.148.0 – 2026-12-22

### AI answers in the user's language (nightly list L4, part f)

- When the app, the Telegram chat or a job runs in English, the AI answers in English: in the chat, in Telegram,
  in the AI team, in OSINT analyses and image descriptions, in the AI radar and in mail drafts. Every model call
  made through `llm.get_provider()` gets one closing line in its system message; the German prompts stay as they
  are, so fine-tuned local models keep working.
- A background job keeps the language of the request that started it.
- Training data for fine-tuning and the questions for search training are always written in German.
- New tests: `tests/test_ki_sprache.py`.

## 0.147.0 – 2026-12-22

### OSINT findings in English (nightly list L4, part e2)

- Company checks, domain checks and person checks show their findings – title, detail and advice – in English when
  the app is set to English, on the pages and in the PDF reports. The same goes for facts, leads, building types,
  family relations, source descriptions and the steps of the AI investigator. About 1,300 texts were added to
  `aegis/i18n/en.json`.
- New `servertext.compose()`: a text the server put together from several sentences, labels or list items is
  translated part by part, so a known sentence is translated even when a name or another sentence is glued to it.
  Names, addresses and quotes from the sources stay as they are.
- A template no longer swallows neighbouring list items at its edge (`"A (seit …); B (seit …)"`), a known text
  with an extra full stop is still found, and lists of known labels inside a value are translated item by item.
- Plurals and conditional words in OSINT texts are now written as whole sentences.
- Still German: text written by the AI (image descriptions, assessments) – that follows in L4f.
- New tests: `tests/test_osint_sprache.py`.

## 0.146.0 – 2026-12-22

### PDF reports in English (nightly list L4, part e1)

- Every PDF report – OSINT case and person file, research case file, AI team case file, WhatsApp profiles and the
  AI radar evening report – is made in the user's language: in the web app the language of the request, in Telegram
  the chat's language, and for reports made in the background (team jobs, evening report) the user's setting.
- `reports/design.py` translates cover, headings, labels, table heads, captions and the page footer; report modules
  build their paragraphs with its translating `Paragraph`. Dates are written as ISO dates in English.
- About 700 report texts are in `aegis/i18n/en.json`. The OSINT findings themselves (title, text, advice) and the
  AI's own assessments are still German; they follow in L4e2 and L4f.
- A few sentences are now written whole instead of being put together (verdict, dropped AI statements, candidates).
- New tests: `tests/test_pdf_sprache.py`.

## 0.145.0 – 2026-12-22

### Telegram in the user's language (nightly list L4, part d)

- The Telegram bot writes in the language of the linked account; with "automatic" it follows the language of the
  Telegram app, and German stays the default. Help (`/hilfe`), all commands, status and usage overviews,
  notifications, the AI team's replies, desktop access requests and the labels of their buttons are in English when
  English is chosen. Commands and phrases the server recognizes stay German (`/stopp`, `/ueberschreibung beenden`).
- Messages are translated line by line (`servertext.translate_message`): bullets, emoji and bold headings stay in
  place, and lines put together from labels are translated piece by piece. What the AI answers is left as it is.
- A template with a single fixed word (`Modell {name}`) now only matches values without spaces, so it can't turn
  "Model for Telegram" into a half-English label. A few plurals are written as two whole sentences.
- New tests: `tests/test_telegram_sprache.py`.

## 0.144.0 – 2026-12-22

### Server texts on pages in English (nightly list L4, part c)

- Every JSON answer is translated on its way out when the user has chosen English (`servertext.translate_json` in
  `SafeJSONResponse`): labels, hints, notes and option labels whose German wording is in `aegis/i18n/en.json`. Values
  the program reads (`id`, `status`, `kind`, `slug`, `value` …, single lower-case words) and user content stay as
  they are, so nothing that is saved or compared changes.
- The catalog now holds about 2,040 texts: the model catalog with notes and tags, training levels and advice, all
  19 connectors with their fields and hints, the built-in skills, team role templates, OSINT findings and sources,
  WhatsApp statistics and the trading model notes.
- `tests/test_servertext.py` checks that labels are translated and values are not, and that `/api/finetune/meta`
  answers in English.

## 0.143.0 – 2026-12-22

### English fine-tuning page (nightly list L3, part h – L3 complete)

- The fine-tuning page (`views/finetune.js`, about 870 texts) is in English when English is chosen: overview and
  hardware, datasets and examples, quality check, setting up a training, the live training, before/after, deployment,
  autopilot and the expert settings. Numbers use the user's locale (hours, seconds, learning rate).
- Training levels, methods, durations, states and phases come from the server's tables and are translated by key
  (`ftpreset`, `ftmethod`, `ftduration`, `ftstatus`, `ftphase`); `tests/test_i18n.py` checks that the German catalog
  matches the server. Model notes, plan notes and training advice written by the server stay German until L4c.
- New UI test `e2e/sprache-feintuning.mjs` (screenshots 1422–1426) opens all of it in English, with an English dataset.

## 0.142.0 – 2026-12-22

### The server answers in the user's language (nightly list L4, parts a and b)

- New `aegis/servertext.py`: texts stay German in the code; `aegis/i18n/en.json` holds the English text for every
  German one, including templates with variable parts (`"Unknown setting: {key}"`), which are matched against the
  finished German message. A variable part that is itself a known message is translated too.
- The web app sends the language the user sees in the header `X-Aegis-Lang`; without it the server follows
  `Accept-Language` and otherwise stays German, so Telegram, scripts and older apps are unchanged.
- Every error message Ægis raises – API routers and all services (fine-tuning, desktop access, local AI, vault,
  team, OSINT, radar, mail, WhatsApp, backups, …), 1412 texts in all – comes back in English when English is chosen.
  Template parts may be empty, and sentence parts filled in by the code (“Speech output”, “can't be reached right
  now”) are translated as well. The pairing code's “1 attempt / 2 attempts” is now two whole sentences.
- `tests/test_servertext.py` checks that every message raised anywhere in `aegis/` has an English text with the same
  placeholders and that no catalog entry is left over after a message changed.

### Long context (nightly list T20)

- **Whole documents stay whole while learning:** the length follows your examples, up to 16,384 tokens by itself and 32,768 by hand, where
  memory and the model allow it. The summary shows the length and how many examples are long.
- **Fixed: questions over 4,000 and answers over 8,000 characters were cut silently** when saved, and CSV imports dropped long rows. Now
  120,000 characters are kept.
- **Little memory:** smaller batches first, then shorter examples, with a note. Gemma 2 ends at its own 8,192 tokens.
- **Packing on the PC** fills the space next to a long example with short ones. Real PyTorch check with 9,000 tokens: same gradients, nothing
  cut. MLX was checked with 3,000 tokens. The memory estimate has not been measured on a real card yet.
- Long examples are folded in the list. On the PC this needs Ægis AI computer 0.141.0.

## 0.140.0 – 2026-12-22

### English local AI and trading (nightly list L3, part g)

- With English chosen, local AI is in English: computers and their models, "Which model fits?", setup, model
  routing, the hardware check and the model folder. The computer Ægis runs on is "This Mac", "This PC" and so on.
- Trading is in English too: overview with limits ("0 of 3"), charts, trial runs, settings and the whale radar.
- Leftover German words in already translated pages were fixed (research, deep research, AI radar), found by a new
  scan for German function words in strings.
- Still German until L4: model descriptions from the model catalog, hardware summaries and error messages the
  server writes.
- e2e `e2e/sprache-seiten-daten.mjs` covers local AI, the hardware check, the model folder and trading
  (screenshots 1418–1421).

## 0.139.0 – 2026-12-22

### Settings search in the autopilot (nightly list T18)

- **Learning rate, rank and length are searched for**, not only three fixed learning rates: after every trial run a statistical model works
  out which settings promise most (Bayesian optimization). Up to 8, 12 or 16 trials by goal, within a time budget.
- **Saves time:** a trial that falls behind is stopped, the search ends when more trials would hardly gain points, and a winner that already
  was as long as the main training is taken over.
- **On the page:** every trial by learning rate and points, what each setting is worth, a table with all results.
- On made-up training landscapes the search ends about half as far from the best settings as before. Real data has not been measured yet.

## 0.138.0 – 2026-12-22

### Overnight queue for trainings (nightly list T17)

- **New page "Night plan":** trainings run one after the other at night, one per computer, in the order you choose, with a forecast of what
  is finished by when. "Tonight (11 pm)" on the training page became "Night plan" with the window from the settings (10 pm to 6 am).
- **In the morning a training pauses** with its exact checkpoint and continues the next night. Real PyTorch and MLX check: the same weights
  as in one go.
- **Only on power:** if a MacBook is unplugged at night, the training pauses and goes on once it is plugged in.
- **Temperature watch, by day too:** from 84 °C the training rests until the graphics card has cooled down; on a Mac while macOS throttles.
- **Morning report** on the page, as a notification and on Telegram: finished with scores, paused, failed and why, cooling breaks.
- In the chat: "train this tonight", "what is in the night plan?". On the PC this needs Ægis AI computer 0.138.0.

## 0.137.0 – 2026-12-22

### English research, traffic cameras and AI radar (nightly list L3, part f)

- With English chosen, OSINT research is in English: the start page with all check kinds and purposes, the case
  page of a company, domain or person check, person files, deep research with local AI and the AI investigator.
- Traffic cameras and the AI radar are in English too, including source groups, built-in source names, delivery
  options and the time of the next evening report.
- Check kinds, purposes, radar kinds, built-in source names and delivery options come from the server and are
  translated by key; tests check that the German catalog still matches the server.
- Counts use proper singular and plural ("1 public camera", "3 saved cameras").
- Still German until L4: findings, risk explanations, the consistency table and error messages the server writes.
- e2e `e2e/sprache-seiten-daten.mjs` runs a real company check against the simulated internet and covers research,
  traffic cameras and the radar (screenshots 1413–1417).

## 0.136.0 – 2026-12-22

### Reading knowledge bases before learning (nightly list T15)

- **A training can read first.** Choose knowledge bases on the training page: the model reads whole documents and gets to know the words,
  abbreviations and style of the company, then it learns the examples. One training, 0.5 to 3 passes.
- **Before and after, measured on texts it never read:** between how many next word parts the model hesitates before reading, after
  reading and in the finished model. The learning curve marks the reading part.
- Only knowledge bases the person may read; texts lie in the job folder only while the training runs. The page says that users of the
  finished model can learn what it has read. Exact facts still come from the knowledge search.
- Works on the Mac and on the Ægis AI computer (which needs this version), in the chat (`einstellungen.texts`, `text_passes`), with the
  phase "Reading knowledge bases" in the chat and on Telegram.
- Tested with a real mini model on the PC and the Mac path, including a power cut while reading.

## 0.135.1 – 2026-12-22

- `docs/roadmap.md`: four entries stood there twice after a merge, three of them as open although they are done.

## 0.135.0 – 2026-12-22

### Screen reader, keyboard, contrast

- **Screen reader:** every button, field, switch and tab has a name and a state, headings have no gaps, the open page is marked. A
  page change is announced by its title, an answer in the chat is read out once when it is complete.
- **Keyboard:** a link past the sidebar as the first stop, arrow keys in tabs, menus and the sidebar, <kbd>?</kbd> shows the
  shortcuts. Dialogs keep the focus and give it back; a page that redraws itself keeps it on the same button.
- **Contrast:** all texts reach WCAG AA in the light and the dark theme; grey text, status colours and the main buttons are a little
  stronger for it. New under *Profile → Display*: high contrast, automatic with the system setting.
- `node e2e/zugang.mjs` checks 29 pages and measures the contrast on the picture. New: `docs/accessibility.md`.
- Fix: the "new version" bar could show the internal names of its texts when it came up before the language had loaded.
- Fix: light status colours on some pages only applied when the theme was chosen by hand, not when it followed the system.
- Fix: name and picture stand side by side again at the top of the profile.

## 0.134.0 – 2026-12-22

### English email, WhatsApp and wellbeing (nightly list L3, part e)

- With English chosen, the email pages are in English: overview, inbox, a mail with its invoice and tasks, invoices,
  tasks, drafts with the draft editor, and the mail sources.
- WhatsApp is in English too: overview, own profile, contacts and a contact's page, drafts, chat import and the
  automatic sync from Mac, PC, iPhone backup or an inbox folder.
- The wellbeing page is in English, including the helplines (the numbers stay the German services).
- Invoice, task and draft states, relation names, sync sources, contact states and the rule-based measured values
  come from the server and are translated by key; tests check that the German catalog still matches the server.
- Day counts use proper singular and plural ("1 day", "every 14 days").
- Still German until L4: the WhatsApp charts, the weekly suggestions and the explanations under measured values,
  which the server writes.
- e2e `e2e/sprache-seiten-daten.mjs` covers email, drafts, WhatsApp and wellbeing with real data (screenshots
  1406–1412).

## 0.133.0 – 2026-12-22

### Merging trainings (nightly list T13)

- **Several finished trainings become one model**, in minutes and without learning anew: average, SLERP, TIES or DARE, with a share per
  training. Ægis suggests the recipe: a vote (TIES) for different subjects, SLERP for two runs on the same data.
- **Checked on every subject.** The merged model answers the questions of all datasets involved, each with its own system prompt. The page
  shows the points of every training alone next to those of the merged model.
- Several recipes at once give one model each and a comparison. The result is a normal training: continue it, test it, merge it again.
- Works on the Mac and on the Ægis AI computer (which needs this version), in the chat (`finetune_train`, action `zusammenfuehren`), with
  progress in the chat and on Telegram.
- Tested with real mini models: two trainings that each know half of the answers know all of them after merging, on PC and Mac path.

## 0.132.0 – 2026-12-22

### Training with rewards: GRPO on checkable tasks (nightly list T9)

- **A small model learns from its own attempts.** It tries each task six times, a program gives 0 to 100 points, and the better attempts
  win through. Checked are tool calls, calculations, facts with a source, honest "not in the sources" and numbers. No AI judge.
- New template **Verifiable tasks** (200 to 1,500 tasks), goal *GRPO* in expert mode, in the chat and in the advice after a training.
- The training page shows the points of every attempt and the best and weakest answer. If nothing got better, the starting state stays.
- Only for models up to 4B. Trained for real on mini models with PyTorch and MLX; not yet on the RTX or a Mac.
- **Fairer tool scores:** the calculator check compares the value, so `1.19 * 1250` counts as `1250 * 1.19`.

## 0.131.0 – 2026-12-22

### English AI team and projects (nightly list L3, part d)

- With English chosen, the AI team speaks English: overview with "Ask your team", running tasks, member cards, a
  member's page with tasks, history, collaboration and notebook, and the form for a new or edited team member
  (look, mascots, tools by category, connectors, runtime).
- The coding agent's projects are in English too: list, project page with preview, tests, auto mode and questions.
- Tool names and categories in the team form come from the catalog.
- Still German until L4: role templates, personality traits and task kinds, which the server sends.
- e2e `e2e/sprache-seiten-daten.mjs` covers the team pages and projects (screenshots 1402–1405).

## 0.130.0 – 2026-12-22

### ORPO, SimPO and KTO next to DPO (nightly list T8)

- **KTO learns from plain thumbs.** A thumbs down without a better answer used to teach nothing. Now the advice after a training
  offers *Learn from the thumbs* as soon as a model has three of them.
- **ORPO** learns answers and preferences in one pass, also straight from the base model. **SimPO** works like DPO, but the length
  of an answer does not count and the reference pass is saved.
- Choose the method in expert mode under *Training goal* or in the chat. Mac and PC compute the same formulas.
- **Fixed:** at every checkpoint the PC asked huggingface.co about the vocabulary and waited for minutes when it was offline.
- Trained for real on mini models with PyTorch and MLX; not yet on the RTX or a Mac.
- **Fixed:** on the phone the back button of sub-pages showed `native.zurueck` instead of *Back* (since 0.119.0).

## 0.129.0 – 2026-12-22

### Answers read aloud by a voice on your own device

- **Local voice (Piper):** free, without a key and without the internet, also in local mode. *Settings → Voice → Local voice* loads it with one button, about 180 MB the first time. Three German voices and an
  English one that reads English answers, speed 60 to 160 %. Also in the chat and on Telegram ("Use the local voice, a bit
  faster").
- **Everywhere:** Mac and PC speak by themselves, iPhone, browser and Telegram get the sound from the server. A paired device that
  has no voice yet loads it when it is asked to speak.
- **Safe:** Piper is a separate program in its own environment and never sees a key or setting. Voices are checked against the size
  and checksum published with them.
- The health page shows whether the voice is there and can load it again. New: `docs/voice.md`.

## 0.128.0 – 2026-12-22

**The big model plans, a small local model finds the place to click** (nightly list D13).

- When the front window does not know a button by name, the click model (0.125.0, trained in the lab) looks at the picture and says where.
  Chosen automatically: the best one in Ollama on this very computer, only with at least 60 % hits on unseen screens and at most one in
  ten traps clicked. Settings → Desktop access shows which one, with a switch.
- The picture never leaves the computer. The point must lie in the front window, and the list of controls has a veto: nothing
  greyed out or blocked, and no button that sends, pays, deletes or resets unless the step names it. Esc stops the search, too.
- Fixed: when a step brought a window on another monitor to the front during a live session, the reported coordinates still
  counted in the previous monitor. A click by coordinates right after that could miss.
- Not yet tested with a really trained model, a real Mac or a real Windows PC.

## 0.127.0 – 2026-12-22

### English skills, vault and terminal (nightly list L3, part c)

- With English chosen, the skills page speaks English: own skills, connectors, money and wallets, built-in skills and
  the tool list with English tool names and categories.
- The skill editor is in English, including its templates ("Step by step", "Checklist" …), formatting samples,
  inputs and rights; server skills and the vault (unlock, wallets, private keys, watch-only addresses) too.
- The terminal window: lock screen, status bar, phone key bar ("Ctrl") and the quick command "run help".
- New helpers in `js/i18n.js`: `fromServer()` for names the server sends in German and `localTools()` for tool lists.
- Still German until L4: descriptions of the connectors and their actions, and the terminal's own command list, which
  the server sends.
- e2e `e2e/sprache-seiten-daten.mjs` covers skills, editor, vault and terminal (screenshots 1198, 1199, 1400, 1401).

## 0.126.0 – 2026-12-22

### Search quality per knowledge base: test questions, measurement, training (roadmap T7)

- New page Knowledge → a knowledge base → “Search quality” (administrators): type your own questions and tap the right passage, or
  let a model write questions from the documents. Then measure how often the right passage comes first, among the first 3 and
  among the first 6.
- “Train the search” learns from these questions: an adapter that turns the vector of the question, and a small reranker over
  six features. The embedding model stays, nothing is indexed again, it works with API models and without a graphics card.
- What was learned is only switched on if control questions about other passages improve by more than luck. It can be switched
  off at any time, travels to the other devices with the sync and is ignored after a change of the embedding model.
- Local-only knowledge bases are only read by a model on your own computers.
- Tool `search_quality` in the chat and in Telegram, progress in `/status`.
- Measured with the real Qwen3-Embedding 0.6B: a small gain only, because the search is good already (446 control questions
  written by people: right passage first 91.9 % → 92.6 %). On the bundled test set nothing improved, so nothing was switched on.
- Docs: `docs/search-training.md`. Tests: `tests/test_suchtraining.py`, `node e2e/suchqualitaet.mjs` (screenshots 1328–1331).
- Fixed: two new windows (live view on the phone, click pictures) did not follow the enlargement on large displays.

## 0.125.0 – 2026-12-22

### A model that sees where to click (nightly list T16)

- **New template "Click targets on the screen":** 1,000 to 12,000 drawn Mac and Windows screens, each with a short instruction
  and the right point. About a fifth has no point on purpose: the target is missing, or it is a password, a security prompt or
  a final deletion.
- **Qwen3-VL 2B and 4B as base models**, trained with real pictures on a PC with an NVIDIA card. The PC draws each screen itself
  just before it needs it.
- **Clicks before and after** on the page of the training: hit rate on screens the model has never seen, clicks where it should
  have stayed away, and every test screen with the points drawn in. Also in the chat and in the advice.
- Fixed: the button "Open dataset" in the advice led to the overview instead of the data set.
- Checked with a tiny Qwen3-VL and real PyTorch on a processor; a full training on a graphics card has not run yet.

## 0.124.0 – 2026-12-22

**Watch a live session from the phone and stop it there** (nightly list D18).

- The band in the chat shows a small live picture; a tap opens the page „Live“: the screen (tap to enlarge), the program in
  front, the last steps, the remaining time and a large stop button.
- Telegram: after “Allow + 15 min live session” the buttons “Watch live” and “Stop”, later `/live`. The picture renews
  itself in one message, at most every five seconds, and is sent only after you ask for it.
- Stopping from afar now reaches the computer with the next live picture and interrupts the running step.
- Running live sessions appear in `/status` and in the control centre. On the phone the band takes three lines at most.
- Only the owner of the session sees the picture; nothing is stored. Not yet tested on a real iPhone, Mac or Windows PC.

## 0.123.0 – 2026-12-22

### English knowledge databases and case files (nightly list L3, part b)

- With English chosen, the knowledge pages speak English: overview, a database with its documents, upload, search,
  routing to people and topics, and the source view.
- Case files are in English too: the list with filters and search, a case file with key figures, findings, history and
  watch, and the shared building blocks of the AI team (status, task rows, watches, the "give a task" dialog).
- The English catalog says "case file" everywhere; counts use proper singular and plural forms.
- Fix: the record dialog of desktop workflows (0.118.0) used a viewport height that ignored the display zoom.
- New e2e `e2e/sprache-seiten-daten.mjs` on a seeded server (screenshots 1194–1197); `e2e/serve_startseite.py` now
  seeds documents as indexed.

## 0.122.0 – 2026-12-22

### Installing Ægis for other people

- **One line with Docker:** `deploy/docker.sh` downloads Ægis, creates the master key and a setup code, builds the image,
  starts it and prints a link. Options for Ollama, the home network, an own domain with HTTPS, another port, a smaller image
  and stopping. Running it again updates Ægis and keeps the data. Works on macOS, Linux and Windows (WSL). `curl … | sh`
  needs a public repository; until then clone it and run `./deploy/docker.sh`.
- **Setup code:** with `AEGIS_SETUP_CODE` set, only someone with the code can create the first administrator. Ten wrong tries
  lock it for 15 minutes. Docker sets one by itself, other installations are unchanged.
- **Guided start** after the first sign-in: name and language, an AI (key, local model with download, or demo), a first
  question. It finds an Ollama next to the container, switches by itself when the download is done, can be left at any point
  and reopened at `#/einrichten`. Existing installations never see it.
- **Safer container:** reachable only from the same computer unless you ask for more, no extra privileges.
- The health page shows an unfinished first setup. New: `docs/setup.md` → Docker, `deploy/test-docker.sh`.
- Fix: a link named `.venv` was in the repository since 0.121.0 and replaced the Python environment of whoever pulled it. It is
  gone and ignored now. If your `.venv` was replaced, delete the link and create the environment again.

## 0.121.0 – 2026-12-22

### Model files with an importance matrix, and deployment on current Ollama versions (nightly list T14)

- **Fixed: finished trainings could not be deployed on a current Ollama.** From 0.34.1 on Ollama accepts neither LoRA adapters
  nor plain weight folders any more. Ægis now builds the model file (GGUF) itself with llama.cpp and hands Ollama only the
  finished file. Checked with Ollama 0.40.21; older versions keep working.
- **Importance matrix:** before compressing, Ægis measures with your training data and general text which weights matter and
  stores those more precisely.
- **Q4_K_M, Q5_K_M or Q8_0**, picked to fit the memory of the device or chosen in expert mode. "Compress again" on the page of
  a finished training (or in the chat) builds the file again with another choice; the current model stays until the new one is
  ready.
- Models with built-in renderer and parser (newer families such as Qwen3-VL) keep them, so tool calls and images still work.
- The llama.cpp tools come in one fixed version and every file is checked against its SHA-256 value.

## 0.120.1 – 2026-12-22

- **Fixed:** in the first 0.7 s after a program opened on another monitor, the live picture for the model still showed the
  old monitor (since 0.120.0).

## 0.120.0 – 2026-12-22

- **Several monitors and Retina** (nightly list D17): pictures and the live view show the monitor with the front window,
  `nummer` or “all” pick others, and clicks land in the right place on every monitor and scale factor.
- Fixed: a window on a second monitor could not be photographed (Ægis showed the main monitor instead), and controls to
  the left of or above the main monitor were missing from the list.
- The frame and the stop banner appear on every monitor.
- Details: [docs/desktop-access.md](docs/desktop-access.md). Not yet tried on real hardware with two monitors.

## 0.119.1 – 2026-12-22

### Fix: description of the health page in the English catalog

- The new health page (0.116.0) and the English page descriptions (0.119.0) arrived at the same time; the description of
  the health page was missing in the catalog, which the test caught. Now the sidebar editor shows it in English too.
- Roadmap: version numbers of D16 and L3a put right.

## 0.119.0 – 2026-12-22

### English home page, widgets and everyday pages (nightly list L3, part a)

- With English chosen, the home page speaks English: greeting, example questions, every widget (AI brain, team orbit,
  costs, tasks, activity, case files, knowledge, radar, key figures, traffic cameras, address in 3D) and the widget
  catalog with its categories, sizes, chart types, colors and templates.
- Also in English: the lab, tasks, jobs (with the job templates), usage & costs, the sidebar editor with the
  descriptions of every page, the iPhone widget page, the "running now" panel, files offered for download, push
  notifications, voice input and the 3D views.
- The server still sends widget and page names in German; the app translates them by key and shows a name it doesn't
  know in exactly that wording as sent. Tests check that the German catalog matches the server word for word.
- Amounts follow the language: the monthly budget and model prices accept "1,250.50" in English and "1.250,50" in
  German, and small amounts read "< 0.01 €" or "< 0,01 €".
- Files marked as translated may no longer use a fixed `'de-DE'` for numbers and dates (checked by the test).
- Spelling in the English catalog is American English throughout.
- New e2e `e2e/sprache-seiten.mjs` (screenshots 1188–1193).
- Still German: texts written by the server itself, such as the roles of the AI team members (L4), and the pages of
  L3b–L3h.

- **Recorded workflows** (nightly list D16): save what Ægis has just done on the Mac or PC under a name and repeat it later
  without a language model – from the settings, the chat or with `/ablauf Name` in Telegram. Every repetition asks again
  with the same card.
- A repeated step runs only in the program it was recorded in, clicks on points only in a window of the same size;
  otherwise the workflow stops and says why.
- Details: [docs/desktop-access.md](docs/desktop-access.md).

## 0.117.0 – 2026-12-22

- **Push-to-talk on Mac and PC** (nightly list D15): hold the right ⌘ or right Ctrl key in any program, speak, let go – the
  words become the next chat message. Off by default, switch under Settings → Desktop access.
- Running steps wait while you speak. “Stop” ends steps, live sessions and the answer in the open chat; the voice
  conversation in the chat understands it as well. A spoken yes still allows nothing.
- Details: [docs/desktop-access.md](docs/desktop-access.md). The key itself is untested on a real Mac and a real Windows PC.

## 0.116.0 – 2026-12-22

### Health page (nightly list P2)

- **New page "Health" for administrators:** the state of every device, service and background loop at a glance, on a paired
  Mac or PC for the server too. Problems come first, with a button for whatever Ægis can repair itself and a link otherwise.
- **Background loops look after themselves:** a crashed loop starts again on its own, a stuck one is shown and can be
  restarted. Until now both stayed silent.
- The last errors from the log are on the same page, with keys, tokens and e-mail addresses blacked out.
- Works in the chat and on Telegram too ("Is everything running?"). Details: [docs/health.md](docs/health.md).

## 0.115.0 – 2026-12-22

### Encrypted backups with a weekly restore test (nightly list P1)

- **Settings → Backup:** choose an external disk, write down the backup code once, done. Ægis then writes one complete
  encrypted backup every night (7 daily, 4 weekly and 6 monthly ones are kept) and retries every hour if the disk was missing.
- **Once a week it proves the backup works:** every file is read back, the databases are restored into an empty folder,
  opened and counted. Administrators are told after 2 days without a backup or after a failed test.
- **Restore** on a new device from the first-setup page, or on an existing Ægis with the backup code and the admin password.
- **Raspberry Pi:** `sudo ./deploy/install.sh --sicherung /dev/sda1` connects a USB disk. It never formats anything.
- Works in the chat and on Telegram too ("Is the backup okay?", "Back up now"). Details: [docs/backups.md](docs/backups.md).
- Not yet tried on a real Raspberry Pi with a USB disk.

## 0.114.0 – 2026-12-22

### Desktop access: live view during a live session (nightly list D14)

- While a live session runs, the computer keeps looking at its screen by itself – up to four times a second, a new picture only
  when something has changed. **Models that understand pictures get the newest one with every turn** instead of asking for a
  screenshot, waiting and asking again.
- **New step `zusehen`:** wait until something has changed and the screen is quiet again, instead of guessing a pause.
- Pictures stay in memory only and are gone when the session ends; none while a password manager or a terminal is in front.
  The card says before the start that the picture goes to the chosen language model, and a switch on the computer turns the
  live view off (Settings → Desktop access).
- If a provider refuses a picture, the question goes out again without it.
- The tool description of the desktop access is about 60 tokens shorter in every chat.
- Tests `tests/test_zugriff_livebild.py`, e2e `e2e/zugriff-tempo.mjs` (screenshot 1206). Not yet tested on a real Mac or
  Windows PC, nor with a real provider.

## 0.113.0 – 2026-12-22

### Every sentence with a source is checked against that source (roadmap R2)

- Before the finished answer appears, Ægis compares each sentence with a source mark with the original passage: numbers,
  amounts and dates, words, negations and whether the source exists at all. Marks now show the result: solid = confirmed,
  dashed = undecided, red with “!” = not in the source. A line below the answer lists the sentences and the reason.
- A right statement with the wrong source number gets the right number. The wording of an answer is never changed.
- API models read unclear sentences once more (one extra call, only if needed); models on an own computer use the fixed
  rules. New setting Knowledge → “Check sources”, button “Check closely” below an answer, tool `check_citations` in the chat,
  note in Telegram.
- Measured on 78 invented statements: no right statement was called wrong, one wrong statement was confirmed by the rules.
  With a real Qwen3 4B as second look 34 of 36 wrong statements were found, 4 of 42 right ones wrongly rejected.
- Docs: `docs/citation-check.md`. Tests: `tests/test_belege.py`, `node e2e/belege.mjs` (screenshots 1324–1327).
- Fixed: since 0.103.0 a passage could count as a hit because it only shared a filler verb or a small number with the
  question (for the salary bands of level 3, in German). Now that is “nothing found” again.

## 0.112.0 – 2026-12-22

### A local model as judge of a training

- **A second local model reads the answers.** On the page of a finished training, *Start judging* grades every answer to the
  test questions before and after the training against the expected one – content, completeness, language – with a reason per
  answer, next to the evaluation without AI.
- **Fair and honest:** blind and in random order, with hidden control answers. A judge that cannot tell right from wrong is
  reported as unreliable, and questions where the two evaluations disagree are pointed out.
- **Local only**, never the trained model itself. Optionally after every training, with a message if the answers got worse.
- Chat and Telegram: *Have a training judged*; running judges appear in the control room and in `/status`.

## 0.111.0 – 2026-12-22

### Desktop access: how long the steps take (nightly list D12)

- The card shows the duration behind every step; Settings → Desktop access has a new section **Speed** with the typical
  duration per kind of step from the log. Also in the chat (`action=geraete`) and in Telegram (`/zugriff`, result messages).
- **Measure now** measures this computer: five looks each at the picture, the front window and its controls. Only the
  owner, only on the computer itself; nothing is typed, clicked or stored.
- `python -m aegis.zugriff.messung`: benchmark of three everyday tasks, the way before 0.88 against today (table in
  `docs/desktop-access.md`).
- Tests `tests/test_zugriff_messung.py`, e2e `e2e/zugriff-tempo.mjs` (screenshot 1205).

## 0.110.0 – 2026-12-22

### Faster tests (nightly list Q1)

- **`node e2e/changed.mjs` runs only the browser flows a change touches**, several at a time. `e2e/flows.json` maps files to
  flows; changed core files and files the map doesn't know run the core flows. `--list` shows what would run.
- `e2e/run.mjs` is split into eight parts that run on their own. Checks render at normal size and write images and logs to
  a temporary folder, so a check no longer changes `docs/screenshots`.
- **The Python tests run side by side:** about 5 instead of 16 minutes (`pytest -n auto --dist loadfile`). Password hashes are
  cheap in tests only; one test makes sure the app itself keeps the full cost.
- GitHub runs the touched flows on every push, the container and installer checks only when their files changed, and
  everything once a week.
- Eight older flows that no longer matched the interface are fixed. New: [docs/testing.md](docs/testing.md).
- Two shell scripts no longer stumble over `pipefail` with `grep -q`.

## 0.109.0 – 2026-12-22

### English settings tabs and profile (nightly list L2, part c2)

- The remaining settings tabs follow the interface language: keys & access (summary, filters, key cards, saving and
  checking), desktop access (cards, rights, log, live sessions), AI computer on the PC, server & sync (move to the Pi,
  sync, paired devices), updates (Pi, Mac and PC), system prompt (base instruction, building blocks, tools) and the
  safety override.
- The profile is in English too: details, password, memory, Telegram, notifications, storage on the computer, display
  and color scheme.
- New `lazy()` in `js/i18n.js` for module-level tables of texts (states, filters, steps): they are built when first
  used and again after a language switch, because module code runs before the catalogs are loaded.
- The phrases typed to lift or end the safety override stay German, because the server recognizes exactly them.
- Still German: names and descriptions of the keys and other texts that the server sends (L4).
- e2e `e2e/sprache-einstellungen.mjs` covers the new tabs and the profile (screenshots 1184–1187).

## 0.108.0 – 2026-12-22

### Dataset versions: compare, go back, train on a fixed state

- **Every change to a dataset is a version.** The new page *Versions* shows what was added, removed, edited or blocked,
  compares any version with the one before it or with today, and brings an earlier state back. Going back can be undone.
- **Train on a fixed version:** the training setup offers the versions of the dataset, and every training names the state it
  used.
- Named states ("before the big training") are kept; otherwise the latest 60. Only new contents are stored, compressed, and
  versions are synced between Mac, PC and Pi.
- *Delete history* removes deleted examples for good.
- Chat and Telegram: list, compare and restore versions, and train on one.

## 0.107.0 – 2026-12-22

### Trainings continue exactly after a crash or power cut (roadmap T5)

- A checkpoint now holds everything the next step depends on: weights in full precision, optimizer, learning-rate schedule,
  random state, position in the examples and the best value so far. A training that was killed in the middle ends with the
  same weights, bit for bit, as one that ran through – LoRA, DoRA, full training and DPO, on the PC and on the Mac.
- Checkpoints are written completely or not at all; a power cut while saving leaves the previous one intact.
- If the training process dies or the graphics driver gives up, Ægis continues by itself. The limit of three automatic
  restarts only counts restarts without progress in between.
- A PC that was away for more than 30 minutes is picked up again as soon as it is back.
- Fixed: a continued training (with a parent) that was interrupted on the PC started again from the parent's adapter, and a
  preference training compared itself with its own checkpoint instead of the original model.
- Fixed: on the Mac the cosine schedule ended too late when small steps were gathered (gradient accumulation).
- Examples in clear text no longer stay on the disk after a crash.
- Validation on the Mac always uses the same batches, so its values can be compared with each other.
- Tests: `tests/test_finetune_weiter.py`, real proof `tests/torch_weiter.py` and `tests/mlx_weiter.py`, e2e
  `e2e/feintuning-weiter.mjs` (screenshots 1283–1284). Not yet tried on a real RTX 5080 or Mac.

## 0.106.1 – 2026-12-22

### Desktop access: fix for the DevTools steps

- After a page that could not be opened, the next step could meet the half-built error page and fail with “The web page
  could not be read”. Ægis now waits until the browser has finished it.

## 0.106.0 – 2026-12-22

### Desktop access: web pages through DevTools (nightly list D11)

- **New step `browser`:** opens a web page in Chrome or Edge and from then on talks to the page itself instead of the
  screen. Names, positions and states come from the page, elements scrolled out of view are found and clicked, and the next
  step starts as soon as the page has loaded.
- **New step `seite`:** the text of the open page, without a picture.
- The browser runs with a profile of its own – none of the user's tabs, passwords or sign-ins. Password fields are never
  read, only http(s) pages open, the DevTools port is reachable from this computer only.
- **Safer:** Ægis no longer types or clicks while its own window is in front – the “Allow” buttons are there.
- Tests `tests/test_zugriff_browser.py` (13, with a real Chromium), e2e `e2e/zugriff-tempo.mjs` (screenshot 1204). Not yet
  tested on a real Mac or Windows PC.

## 0.105.0 – 2026-12-22

### New training examples from a teacher model

- **Teacher model** on every dataset page: a larger model writes new questions in the same style and harder versions of the
  existing ones, up to 1,000 at a time in the background, with progress, a stop button and a report.
- **Sensitive datasets only use a local teacher**, checked before every request. A cloud teacher never gets examples with
  personal data or possible passwords, and no teacher sees test questions.
- **Sorted out automatically:** too similar (compared with the whole dataset including test questions), format errors, wrong
  language, possible secrets. The report names a diversity figure.
- In datasets made from documents, answers with numbers that are not in the shown examples are blocked for review.
- Chat and Telegram: `lehrer` in the dataset tool, asks before using a cloud model; `/status` lists datasets being written.

## 0.104.0 – 2026-12-22

### Desktop access: new steps (nightly list D10)

- **Scroll, drag, hover, paste, copy, choose from a pop-up menu** – by element name or by point, like clicking.
- `einfuegen` puts up to 20,000 characters in at once instead of typing them one by one. The clipboard is only borrowed:
  its old content comes back, and clipboard histories skip the pasted text.
- `kopieren` hands the marked text to the model. Only what its own copy command brought – never what the clipboard held
  before. It needs the right “See the screen” as well.
- Safer: Ægis no longer types, pastes or clicks while a terminal or another blocked program is in front, even if the
  user opened it. Ghostty, WezTerm, PuTTY, Git Bash, Termius and Cygwin join the block list.
- Mouse moves on Windows now arrive as real mouse input, so drag and hover work in programs that wait for it.
- Tests `tests/test_zugriff_aktionen.py`, e2e `e2e/zugriff-tempo.mjs` (screenshot 1203). Scroll, drag, paste, copy and
  the returned clipboard ran for real under Wine; not yet tested on a real Mac or Windows PC.

## 0.103.0 – 2026-12-22

### Knowledge search finds the right passage far more often (roadmap R1)

- **Measured test set:** an invented company with 40 documents that are easy to mix up, 84 questions and 28 control
  questions (`python -m aegis.rag.messen`). With Qwen3-Embedding 0.6B the right passage now comes first in 88 % of the
  questions instead of 51 %, and is among the first three in all of them instead of 81 %. Control questions, written
  after the weights were set: 86 % instead of 61 %. Not measured with `mistral-embed` yet.
- **One common ranking over all databases.** So far the best passage of every database counted the same, even if that
  database had nothing to do with the question. Now similarity and keywords are compared across all databases.
- **German words:** compounds, inflected forms and typing errors (“Jahresumsatz” finds “Umsatz”, “Mahngebühr” finds
  “Mahnung”, “Defibrilator” finds “Defibrillator”), taken from the words of the knowledge base itself, without AI. The
  matching forms are highlighted.
- Qwen3-Embedding gets its instruction in front of the question. Nothing has to be indexed again.
- **Optional: sort hits again** with Qwen3-Reranker on an own computer (Local AI → “Sort hits again”, or Settings →
  Knowledge). Off by default because the gain is small; if the computer is off, the normal order stays.
- Embedding models and rerankers no longer appear among the chat models.
- Docs: `docs/knowledge-search.md`. Tests: `tests/test_kb_treffer.py`, `node e2e/wissenssuche.mjs` (screenshots 1320–1323).

## 0.102.0 – 2026-12-22

### 14B to 32B models on a 16 GB graphics card (roadmap T3)

- New base models: **Qwen3 14B**, **Gemma 3 27B** and **Qwen3 32B**. An RTX 5080 (16 GB) trains all of them.
- **Swapped layers (PC).** Frozen 4-bit layers that don't fit on the card wait in main memory and are copied over one at a
  time while they compute. Adapter, gradients and optimizer stay on the card; loss and gradients are the same as without
  swapping. Ægis swaps only as many layers as needed, and does so before shortening examples or training fewer layers.
- **Merging file by file.** The adapter is merged into the weights without loading the whole 16-bit model into the card,
  and the merged files are deleted while Ollama takes them over. Merging on the Mac peaks lower, too.
- Honest numbers: steps, repeats and duration of PC trainings count gathered batches as one step; the plan includes the
  waiting time for swapped layers and the disk space for merging. The word tables (3 GB for Qwen3 32B) now count in 16 bit.
- If memory still overflows, the automatic second try swaps more layers instead of training fewer ones.
- Fixed: a model card in the training setup was disabled when the model was too large for the Mac, even with the AI
  computer selected. The card now rates the chosen computer.
- On a Mac there is no second memory to swap to: 14B starts at 24 GB, 27B and 32B at 48 GB.
- Checked with real PyTorch and bitsandbytes on a mini model (`tests/torch_gross.py`); not yet on a real RTX 5080.
- e2e `e2e/feintuning-gross.mjs` (screenshots 1280–1282), shared harness `e2e/training-helfer.mjs`.

## 0.101.0 – 2026-12-22

### Desktop access: stop at once and see who is in control (nightly list D9)

- **Esc twice** on the computer ends the live session and stops the running request, also in the middle of typing a long
  text or waiting. **Moving the mouse** does the same while Ægis opens, types or clicks; Settings → Desktop access has a
  switch for that on each computer.
- A thin violet **frame with a banner** shows while Ægis is in control: during a whole live session and while a single
  request acts. Clicks go through it, it never takes the focus and stays out of screenshots.
- The stop is shown in the chat (“stopped with Esc on the computer”), the model is told which step was stopped, and the next
  request needs a card again.
- No keyboard hook: Ægis only asks whether Esc is down and where the pointer is. Its own input never counts as the user's.
- Tests `tests/test_zugriff_waechter.py`, e2e `e2e/zugriff-tempo.mjs` (screenshots 1201, 1202). Frame, Esc and mouse ran
  for real under Wine; the Mac part is not yet tested on a real Mac.

## 0.100.0 – 2026-12-22

### Data quality: near-duplicates, leaked test questions, language and format

- **Near-duplicates:** MinHash finds examples that say the same with a few letters changed. Examples with other numbers,
  codes or names are other facts and are left alone.
- **Test questions in the training:** (almost) equal questions, or the same answer to a reworded one, are reported and the
  training side is blocked. The autopilot checks it again after picking its test questions.
- **Language, length, format:** English answers in a German dataset (and the reverse), unusually long answers, chat markers,
  HTML, open code blocks, placeholders and answers cut off mid-sentence.
- **One click:** *Clean up* has the usual ones ticked already; everything except exact duplicates is only blocked. The chat
  tool cleans up the same kinds.
- The report is only computed again when the data changed.

## 0.99.0 – 2026-12-22

### Tool-calling benchmark for local models (roadmap T4)

- **Fine-tuning → Model tests:** a fixed **tool-calling benchmark** for any local model. 24 questions with the real Ægis tool
  schemas check the right tool, the right arguments, a valid call and no call when none is needed. Score 0–100, ranking,
  detail page with every question. Runs in the background, one model after the other, and continues after a restart.
- **Before and after every training** twelve of these questions ride along with the comparison run (Mac and PC, no new
  worker needed). Shown on the training page, in the comparison of variants and in the chat. Autopilot probe runs skip it.
- Chat and Telegram: tool `model_test`; `/status` shows the progress.
- Table `ft_tests` (synced), `aegis/finetune/toolbench.py`, `modeltests.py`, `checks.py`, `js/views/modelltests.js`.
- Tests `tests/test_finetune_toolbench.py` (checks every reference call against the current tool schemas), e2e
  `e2e/modelltests.mjs` (screenshots 1243–1246).

## 0.98.0 – 2026-12-22

### Faster screenshots (nightly list D8)

- Screenshots are taken inside the Ægis process instead of starting `screencapture` or drawing in PowerShell and going
  through a full-size PNG on disk: Windows through GDI, Mac through CoreGraphics with one pixel per point.
- Smaller pictures: at most 1,600 points on the longest edge, faster scaling and encoding (about 30 instead of 66 ms for
  a Retina-sized picture, plus about 235 ms for the PNG file that is no longer written).
- New: only the front window – `{"aktion": "bildschirm", "bereich": "fenster"}`. The automatic look at a window without
  controls (D7) uses it too.
- Every picture remembers its place on the screen. Clicks and the list of controls count in points of the last picture,
  and a change of scale in between no longer makes controls look as if they had moved.
- If macOS hands out no picture this way, `screencapture` takes over as before.
- Demo mode understands `Desktop-Schritte auf dem Mac: [...]` (steps as JSON) for trying things out.
- Tests `tests/test_zugriff_schirm.py`, e2e `e2e/zugriff-tempo.mjs` (screenshot 1200). The Windows part ran for real
  under Wine; not yet tested on a real Mac or Windows PC.

## 0.97.0 – 2026-12-22

### Blind A/B arena for local models (roadmap T2)

- **Fine-tuning → Model arena:** two local models answer the same question side by side. Names and times stay on the
  server until the pick; sides are random, with more than two models the pairing that met least often goes first.
- The pick (A, B, tie, both bad with an optional better answer) moves an **Elo ranking** and becomes a **preference pair**:
  own questions go to the sensitive dataset “From the model arena”, training questions get the loser as the rejected answer
  next to their existing model answer. Test questions only count for the ranking. A pick can be taken back.
- **Autopilot:** real pairs (arena, chat feedback) come first in preference training and are counted in the log; a finished
  run and the comparison view have a “Blind test” button.
- Chat and Telegram: tool `model_arena`. Questions from sensitive datasets are shown only in the app. `/status` lists a
  running round.
- The origin filter for chat feedback in a dataset now works (it showed everything before).
- Table `ft_duels` (synced), `aegis/finetune/arena.py`, `js/views/arena.js` (texts from the catalog, German and English).
- Tests `tests/test_finetune_arena.py`, e2e `e2e/arena.mjs` (screenshots 1240–1242).

## 0.96.0 – 2026-12-21

### English settings page (nightly list L2, part c1)

- L2c is split into two nights: **L2c1** the settings page itself, users and audit log (this version), **L2c2** the
  settings tabs that live in their own files (keys & access, desktop access, AI computer, server & sync, updates,
  system prompt, safety override) and the profile.
- The settings page follows the interface language: navigation groups and tabs, section intros, provider cards
  (“Test connection”, available models), the save bar, the model check, voice test, Telegram status, OSINT sources and
  sanctions lists, WhatsApp, AI radar, email and the encryption facts under Security.
- All 146 setting labels and help texts come from the catalog (`setting.<key>`, `setting.<key>.help`), and so do the
  choices in the drop-downs (roles, providers, search services, follow-up depth …). The server keeps sending German;
  a test keeps the German catalog equal to `aegis.core.SETTINGS`, so a new setting needs its English text. A text the
  catalog doesn't know in exactly that wording is shown as sent instead of an outdated translation.
- Users (list, count, account dialog with the role help) and the audit log (all event names) are in English too.
- `js/views/admin.js` carries the marker `// i18n: all texts from the catalog`.
- e2e `e2e/sprache-einstellungen.mjs` (screenshots 1180–1183).

## 0.95.0 – 2026-12-20

### English chat page (nightly list L2, part b)

- The whole chat page follows the interface language: greeting and idea cards, first steps, composer (placeholder,
  file, knowledge choice, commands), the “/” command menu with English names and English prompts, the talk mode, the
  answer footer (copy, regenerate, read aloud, tokens, local model badges), source cards and source dialogs, the
  database and model routing lines, the workspace (“My day”, “This answer”) and the context window card.
- Tool names in the steps and in the abilities list come from the catalog: 157 tools (`tool.<name>`) and 26
  categories (`toolcat.<category>`). A special step label sent by the server stays as sent until L4. A test keeps the
  German catalog equal to the server's tool labels, so a new tool needs its English name.
- New helpers in `js/i18n.js`: `tn(key, n)` for count-dependent texts (`.one`/`.other`), `tNodes(key, nodes)` for
  texts with highlighted parts, `sourceText(key)`. German now says singular and plural correctly.
- Dates and percentages on the chat page use the interface locale instead of a fixed `de-DE`.
- `js/views/chat.js` carries the marker `// i18n: all texts from the catalog`.
- Still German: answer texts of the demo model, tool results and error messages from the server (L4).
- e2e `e2e/sprache-chat.mjs` (screenshots 1175–1178).

## 0.94.0 – 2026-12-19

### English frame and sign-in (nightly list L2, part a)

- L2 is split into three nights: **L2a** frame and sign-in (this version), **L2b** the chat page, **L2c** settings and
  profile.
- Translated: first setup, sign-in and registration; the frame around every page (sidebar with editing hints, team
  strip, history with its day groups, rename/delete, notifications, the push and device-update bars, the offline page,
  “session expired”); the command palette with all its actions; the shared dialogs (Cancel, Delete, Save, Close),
  chart tables and source buttons; role names everywhere they are shown.
- The sign-in page has its own language switch (German · English): before sign-in there is no profile to pick the
  language in. A language picked there becomes the account's choice if the account has none yet; an account with its
  own choice keeps it.
- `js/app.js`, `js/ui.js` and `js/views/auth.js` now carry the marker `// i18n: all texts from the catalog`, so the
  test refuses German literals in them. The fallback navigation takes its labels from the catalog as well.
- Fix: after pinning or unpinning a sidebar entry the labels fell back to German until the next reload.
- e2e flows that look at German texts pin the browser to `de-DE` (also the tour video until V2 re-records it in English).
- Server messages (e.g. a wrong password) stay German until L4.
- e2e `e2e/sprache-rahmen.mjs` (screenshots 1164–1167).

## 0.93.0 – 2026-12-18

### Desktop access: controls first, screenshot only when needed (nightly list D7)

- After steps that change the screen, a request gets one more step, visible on the card: *Then: report what changed in
  buttons and fields*. Only with the right “See the screen” (and inside a live session only if the
  session has it), so it never turns a request into one that needs more rights or a new card.
- The computer compares the controls of the front window with its last look in the same program (per user, 15 minutes)
  and reports only new, gone, changed (`an` → `aus`, field contents) and moved elements; unchanged ones are counted.
  “No change” is reported too – a hint that the step did nothing visible. Another program in front gives the full list.
- Only when the window reports no controls (games, canvas apps) a screenshot is taken instead.
- The executing computer checks the extra step like every other (it may be a 13th step only as this automatic look).
- Chat: indented lines under a list item keep their line breaks, so element lists and change lists are readable.
- Tests `tests/test_zugriff_rueckblick.py`, e2e `e2e/zugriff-live.mjs` (screenshot 1156). Not yet tested on a real Mac
  or Windows PC.

## 0.92.0 – 2026-12-17

### Thumbs up/down in the chat become training data (nightly list T1)

- Every answer has a thumbs up and a thumbs down next to *Copy* (web and iPhone). Up keeps question + answer as a
  training example. Down opens a sheet for the better answer: it becomes the example and the old answer the rejected
  one – a real pair that preference training (DPO) now uses first (pair type *from chat feedback*). Without a better
  answer only the vote is stored. The same thumb again takes the vote back.
- Examples land in “From my feedback – <model>”, one dataset per model, created on the first vote, **sensitive** by
  default, origin *Chat feedback* (new filter in the dataset). Accounts without fine-tuning rights only store the vote.
- Chat tool `chat_feedback` (only when the user says so) and Telegram `/gut`, `/schlecht <better answer>`, `/feedback`.
  API `POST /api/messages/{id}/feedback`, `GET /api/feedback`; votes come with the conversation. New table
  `chat_feedback` (synced).
- All new texts come from the translation catalog (German and English) – the first feature built that way.
- Tests `tests/test_feedback.py`, e2e `e2e/feedback.mjs` (screenshots 1170–1173). Docs:
  [Training data from chat feedback](docs/fine-tuning.md#training-data-from-chat-feedback).

## 0.91.0 – 2026-12-17

### Translation framework and language switch (nightly list L1)

- New `js/i18n.js`: `t('key', {vars})` with flat JSON catalogs in `aegis/web/i18n/` (`de.json`, `en.json`). German is the
  source language and the fallback; `<html lang>` follows the language.
- **Profile → Language**: Automatic (browser language), German or English. Stored per account in `ui_prefs.sprache`
  (synced like the colour world), so every device shows the same language; the login page remembers the last choice
  on the device. Switching redraws the frame and the open page at once. Also in the chat (`startseite`
  `action=sprache`) and in Telegram (`/startseite sprache englisch`); API `GET/PUT /api/sprache`, `sprache` in
  `/api/auth/status`.
- Dates and numbers (`num`, `compact`, `dateTime`, `relTime`, `whenLabel`, `isoDateLabel`) follow the language and the
  browser's English variant (en-US/en-GB).
- Already translated: navigation and its categories, search, “New chat”, history, phone tab bar, relative times and
  the language panel. All other pages stay German until L2/L3.
- Rule for new code in [UI guidelines](docs/ui-guidelines.md#5-texts-and-languages-since-0910); `tests/test_i18n.py`
  checks that both catalogs have the same keys and placeholders, that every `t()` key exists and that files marked as
  translated contain no German literals. e2e `e2e/sprache.mjs` (screenshots 1160–1163).

## 0.90.0 – 2026-12-17

### Desktop access clicks by element name (nightly list D6)

- New form of the click step: `{"aktion": "klicken", "element": "Speichern"}`. The Mac/PC looks the element up in the
  accessibility tree of the front window and clicks its centre – one request instead of screenshot → element list →
  second request with coordinates, and no miss-clicks from wrong numbers.
- Ranking: exact name, then “starts with”, then “contains”; clickable roles first; case, quotes and “…” ignored;
  optional `rolle` narrows it down. Several equally good hits are never guessed – the step fails with a numbered list and
  `nummer` picks one. Greyed-out elements are not clicked.
- Safety: the step needs the same right as any click (“Type and click”), the card says what will be clicked
  (“Click on ‘Save’ in the front window”), and names of blocked programs are refused both in the request and when
  the found element turns out to be one (e.g. “Term” → Dock icon “Terminal”).
- The result says which element was clicked and where. The tool description now recommends clicking by name; `x`/`y`
  still work.
- Tests in `tests/test_zugriff_element.py`, e2e `e2e/zugriff-live.mjs` (screenshot 1155). Not yet tested on a real Mac
  or Windows PC.

## 0.89.0 – 2026-12-17

### Desktop access waits for the program instead of a fixed pause (nightly list D5)

- After *open program*, *open file* and *bring to front* Ægis used to wait a fixed 0.8 s. Now it checks every 80 ms which
  program is in front and goes on as soon as the right one is there (or the front window changed, e.g. “Calculator”
  asked, “Computer” shown). Fast programs no longer lose 0.8 s; slow ones get up to 5 s (files 3 s) instead of being
  typed into too early.
- Windows reads the front window straight from `user32` (no PowerShell); the Mac asks its helper, which now lets AppKit
  refresh before every request so the front app and the running apps are never stale (also fixes a possible stale
  window list in the 0.88.0 helper).
- Where the front program cannot be read, the old 0.8 s pause stays.
- Every step records its duration (`ms`, and `bereit_ms` for the wait) in the access log – groundwork for the latency
  meter (D12). The chat message is unchanged.
- Tests in `tests/test_zugriff_helfer.py`. Not yet tested on a real Mac or Windows PC.

## 0.88.0 – 2026-12-16

### Desktop access: one helper process instead of a new one for every action (nightly list D4)

- Each Mac/PC now keeps **one helper process** running (PowerShell on Windows, `osascript` with JavaScript for Automation
  on the Mac) and sends it request after request, instead of starting a new process for every screenshot, window list,
  key press or click. In the sandbox with PowerShell 7: about **13 ms per action instead of 430 ms**; on Windows, where
  each new PowerShell also loads Windows Forms and UI Automation, the saving per action should be larger.
- The helper starts in advance when a live session begins and ends after 10 idle minutes. It only knows a fixed list of
  operations written by Ægis; requests carry plain values, never code. If it cannot start or dies, Ægis falls back to
  one process per action automatically (`AEGIS_ZUGRIFF_HELFER=aus` forces that).
- Windows: the start-menu list is cached for two minutes, so opening a program no longer starts PowerShell at all.
- Every operation is written once and used both in the helper and in the fallback (`_PS_OPS`, `_JXA_OPS` in
  `aegis/zugriff/plattform.py`); new module `aegis/zugriff/helfer.py`.
- Tests `tests/test_zugriff_helfer.py` (protocol, timeouts, crashes, idle end, fallback, and the real PowerShell loop
  when `pwsh` is installed). Not yet tested on a real Mac or Windows PC.

## 0.87.0 – 2026-12-15

### Live session for desktop access – much faster, still only after a button press

- **Nightly build list** [docs/roadmap.md](docs/roadmap.md): AI training (T1–T20), desktop access (D1–D18), multilingual
  UI (L1–L5), English preview video (V1–V3) and further areas, with the order the nightly routine follows.
- **Live session** (D1): the access card has a third button *Live-Sitzung · 15 Min.*. Further requests from the same chat
  then run without a new card for 15 minutes – only with the rights granted at the start, never for background jobs,
  checked again by the computer before every step. Ends with *End* (band above the chat input), `/stopp` in
  Telegram, switching access off on the computer, or after 15 minutes. New table `desktop_sitzungen`.
- **Result in the same turn** (D2): when a request is already allowed (live session or safety override), the tool waits
  for the result and returns it to the model, which can take the next step right away. In the demo a follow-up
  screenshot came back in about 0.1 s instead of a new card and a later message.
- **Faster hand-over** (D3): during a session the computer asks the Pi every second instead of every 3 s and its loop
  wakes every 0.5 s.
- Telegram: extra button *Allow + 15 min live session*; `/stopp` (and a plain “stop”) also ends live sessions.
- Settings → Desktop access: new section *Live sessions*; the log marks requests allowed by a session.
- Tests `tests/test_zugriff_live.py`, e2e `node e2e/zugriff-live.mjs` (screenshots 1150–1154). Not yet tested live on a
  real Mac/PC.

## 0.86.0 – 2026-12-15

### iPhone widget: the AI brain at rest, running tasks when something runs

- **Widget in the Claude app** (*Ægis KI-Gehirn*): at rest only the brain, painted by Ægis like the 3D brain on the
  start page; while something runs, the tasks with their progress (brain beside or above them). Lock screen: count,
  first task and its percent. See [iPhone widget](docs/iphone-widget.md).
- **No key in the widget:** Ægis recognises the iPhone by its Tailscale login (`Tailscale-User-Login` from
  `tailscale serve`, trusted only on loopback). Allow it once under *Profile → iPhone widget*; it can read the brain and
  the running tasks, nothing else. New table `widget_access`.
- New endpoints `/api/widget/daten`, `/api/widget/gehirn.png`, `/api/widget/bild`; chat tool `iphone_widget`;
  Telegram `/widget`.

## 0.85.0 – 2026-12-15

### Hardware check, model folder and Ollama straight from the installer

- **Hardware check** (`#/lokal/hardware`, Lab and sidebar shop): scan with live steps, tiles for processor, memory,
  graphics, bandwidth, disk and Ollama, recommendation with words per second and the time for a 200-word answer, all
  catalog models grouped by speed, *Load via Ollama*.
- **Model folder** (`#/lokal/ordner`): Ollama folder and inbox with *Open in Explorer* / *Open in Finder*, the weights
  file of each model highlighted in Explorer, `.gguf` files and safetensors folders in the inbox become Ollama models
  (by themselves or by click, with a name), drag and drop onto the page, download through Ollama, install or start
  Ollama. New: `aegis/localai/ordner.py`, routes `/api/lokal/ordner…`, setting `local_inbox_auto`,
  `OllamaClient.import_files` (blob upload with progress).
- **Windows installer:** the pre-selected task now downloads, installs *and starts* Ollama; error hints point to
  *Lab → Model folder*, which can install Ollama later.
- Tests: `tests/test_lokal_ordner.py`, UI test `node e2e/modellordner.mjs` (screenshots 230–237).

## 0.84.0 – 2026-12-13

### AI radar: evening PDF instead of (or next to) continuous notifications

- **Choose per person:** *Off*, *Continuous*, *Evening PDF* or *Both* – in the radar, on the new
  sub-page *Evening reports*, via Telegram (`/radar benachrichtigung …`) and in the chat. Whoever had notifications so far
  gets the evening PDF from now on.
- **Evening PDF** at a chosen time (default 21:00, Europe/Berlin): key figures, “The essentials in brief”, the preview
  images of the blogs that were read, charts, new models, important announcements, further news as a clickable table.
  It arrives as push, in the bell and – if linked – as a PDF in Telegram; all reports stay under *Evening reports*.
  *Create now* / `/radar bericht` makes one for the last 24 hours right away.
- **Benchmarks:** values are read from the announcements (comparison tables included), looked up via the web search if a
  model has none, and compared with the comparison model – default **Claude Opus 5.5** with its official values built in,
  adjustable per person. Only the same benchmark in the same version is compared; every value appears verbatim on the
  linked page (numbers from a language model are checked against the text).
- Feeds now keep the image of a post (`media:content`, enclosure, first image); images are only downloaded if
  `robots.txt` allows it.
- New settings: `radar_digest_time`, `radar_digest_timezone`, `radar_compare_model`, `radar_compare_url`,
  `radar_digest_images`, `radar_digest_search`. New tables `radar_digests`, `radar_benchmarks`.
- Tests: `tests/test_radar_digest.py` (13), `node e2e/radar.mjs` (11 flows, screenshots 1130–1135), example PDF
  `docs/examples/ai-radar-evening-report.pdf`. Not tested live: real blogs, images and the web search (the sandbox blocks
  them).

## 0.83.0 – 2026-12-13

### New GitHub page in English, with a setup video and a feature tour

- **README rewritten in English** around what Ægis can do today: chat and knowledge, the AI team, research, local AI and
  fine-tuning, e-mail, WhatsApp, AI radar, skills and connectors, desktop access, terminal, trading lab, traffic cameras,
  the phone app and the desktop apps – plus security, the legal framework for research, docs and tests.
- **Setup video** (`docs/media/setup.mp4`, 2:10): the real app on a fresh install – install, administrator account,
  API key or local model or demo mode, first answer with sources. Then the optional part: “Do I need a server?”, the
  installer, and a real data move with the one-time code between two running Ægis servers, ending on the phone.
- **Feature tour** (`docs/media/tour.mp4`, 1:17) from the current screenshots, with a 26-second GIF preview at the top of
  the README.
- **New setup guide** `docs/setup.md`: computer first (Mac, Windows, Python, Docker), then the AI, then – only when
  needed – the server and the phone; configuration of every area and what to back up.
- Both videos are recorded by scripts (`node e2e/record_setup_video.mjs`, `node e2e/record_tour_video.mjs`): Chromium
  screencast in 1080p, English captions and title cards drawn over the unchanged German interface, ffmpeg for MP4/GIF.
  No network or API key needed (`e2e/serve_video.py` simulates Ollama, the hardware scan and the web search).
- **Fix:** the demo mode showed a 16,000-token context window, so the context meter in the chat stood at “100 % full”
  right away. It now assumes 128,000 tokens like the default cloud models.
- **All docs in `docs/` translated to English.** German file names were renamed: `lokal.md` → `local-ai.md`,
  `feintuning.md` → `fine-tuning.md`, `ki-rechner.md` → `ai-computer.md`, `befinden.md` → `wellbeing.md`, `ki-radar.md` →
  `ai-radar.md`, `desktop-zugriff.md` → `desktop-access.md`, `mitteilungen.md` → `notifications.md`, `wissen-routing.md` →
  `knowledge-routing.md`, `grosse-monitore.md` → `large-displays.md`, `sicherheits-ueberschreibung.md` →
  `safety-override.md`, `ui-richtlinie.md` → `ui-guidelines.md`, `oberflaeche-tempo.md` → `ui-performance.md`. Links
  in older release notes point to the new names.
- `CLAUDE.md` in English, with the new rule: everything on GitHub in English, the app's interface stays German for now.

## 0.82.2 – 2026-12-13

- The UI test for the setting "Thinking of local models" waits until saving has reached the server (it was a race on slow CI runners).

## 0.82.1 – 2026-12-12

- The tests on GitHub are green again: Python 3.11 on Raspberry Pi OS Bookworm (an f-string needed 3.12), the traffic cameras page on large displays, UI tests brought in line with the current interface.
- Command palette: what starts with the search word is on top as the best match.
- WhatsApp hints: with equal weight, whoever has waited longest against their own target comes first.

## 0.82.0 – 2026-12-12

- **New glass interface:** light edge, gloss and three levels of depth for cards, buttons and sidebar, in light mode too.
- **New sidebar:** search field with shortcut, coloured icon tiles per area, a glowing marker for the active page.
- **Mascots for the AI team** and "Ask your team" on top of the AI Team page: Ægis finds the right team member for a job.
- **Connectors per AI team member**, in the editor, the profile, the chat and Telegram.

## 0.81.0 – 2026-12-12

- **Traffic cameras: as many as possible.** All public webcams by default, up to 1,500 from Windy per search and 2,000 in total, more spellings in OpenStreetMap, duplicates recognised by a grid.
- Cameras of the Autobahn GmbH appear as "location only" (no pictures have been published there since 2022).

## 0.80.0 – 2026-12-12

- **Seven more official camera sources** and presets for the search; the documentation says honestly which authorities publish nothing.
- **Camera wall** with live pictures (renewed every 30 seconds), **slide show** and a **watch list** of up to 24 cameras with its own widget.
- New keys: Trafikverket (Sweden) and Transport for NSW (Sydney).

## 0.79.0 – 2026-12-12

- **New: traffic cameras** around an address (500 m to 50 km) or in a whole town, as a 3D map with numbered points; opening one shows the current picture, renewed every 20 seconds.
- Only officially published cameras, never private or open surveillance cameras.
- Also in the chat (tool `verkehrskameras`) and in Telegram.

## 0.78.0 – 2026-12-11

- **Trading sniper with a new practice market:** Pump.fun curve with developers, bundles, wallet clusters, sniper bots and whales, based on research into the Solana meme market ([docs/trading.md](docs/trading.md)).
- **Chain scan before every purchase:** largest holders, common funders, money moved in circles.
- **Three kinds of entry** (sniper, curve momentum, whale signal), **whale radar** with evidence per wallet, **parameter search** that is tested on fresh markets and never touches the limits.
- Not tested live: PumpPortal, chain scan over Solana RPC, Jito.

## 0.77.1 – 2026-12-10

- Wallet import accepts the **recovery phrase** (12 or 24 words, derived like the common wallet apps, words and checksum checked). Only the key of the chosen account is stored, never the words.

## 0.77.0 – 2026-12-10

- **New trading page** (administrators only) with a meme coin sniper for Solana: signals from watched accounts, checks for scams and rug pulls, a selectable AI model that may only refuse or reduce, many charts, limits, trial runs.
- **Paper trading is the default.** Real trading only after it is unlocked with password and wallet, and every real purchase passes the spending lock.
- **Solana wallet and exchange account** under Skills → Money; new fine-tuning template on risk discipline and recognising scams.

## 0.76.0 – 2026-12-10

- **20 new connectors (39 in all):** Microsoft Teams, Mattermost, Matrix, Signal, Nextcloud, Paperless, Lexware Office, sevDesk, Pipedrive, WooCommerce, Jira, Linear, GitLab and others.
- Fixed: the connector "Email (IMAP/SMTP)" stopped at every action.

## 0.75.2 – 2026-12-10

- The skills page can no longer be pushed sideways on the phone.

## 0.75.1 – 2026-12-10

- Skills page: connector icons centred, cards no longer cut off tags.

## 0.75.0 – 2026-12-10

- **New skills page** with a full-screen skill editor (Markdown, templates, live preview).
- **19 connectors**, among them Gmail, Slack, Discord, Notion, GitHub, Todoist, Trello, Home Assistant and Google Calendar.
- **Wallets and account** with a **spending lock in the code**: the server checks the limits per payment, day and month before anything is signed.
- **Vault:** all credentials encrypted with AES-256-GCM, synced between Pi, Mac and PC, out of reach for the AI.

## 0.74.0 – 2026-12-10

- **Terminal much faster:** about 20 ms from key press to echo instead of 60–170 ms. It has its own window that can be moved, resized and minimised.
- **Server skills:** servers with user and password (encrypted, never given to the AI) and a fixed list of commands. A free terminal skill exists, is off by default, for administrators only and asks before every command.
- Server keys are remembered on first contact, a changed key is refused.

## 0.73.1 – 2026-12-09

- Terminal on Windows: `run` works in PowerShell; no stray control characters when a running session is shown again.

## 0.73.0 – 2026-12-09

- **Terminal on the home page:** a real shell of the device Ægis runs on, `run <tool>` for Ægis tools, servers with a name for `ssh`, a key bar on the phone.
- Only for administrators and only after entering the password again; everything is in the audit log. See [docs/terminal.md](docs/terminal.md).

## 0.72.1 – 2026-12-09

- After an update on the PC the window comes back: a silent installation no longer starts Ægis itself, only the swap script does.

## 0.72.0 – 2026-12-09

- **"Address in 3D":** the widget builds a 3D model from any address, without a company check, a key or AI costs. The last eight addresses are remembered. Also in the chat and in Telegram.

## 0.71.1 – 2026-12-09

- Ægis recognises a half-finished installation on the PC and repairs it, does not start while the installer runs, and says so when files are missing instead of ending silently.

## 0.71.0 – 2026-12-09

- **No more overlapping icons** on the home page, plus a fixed rule for it in the [UI guidelines](docs/ui-guidelines.md).
- **Chart types, colours and 36 icons per widget**, a new widget for key figures with their trend, **colour worlds** for the whole interface.

## 0.70.0 – 2026-12-09

- **Automatic updates heal themselves.** Pi: failed states are tried again, stale Git locks removed, local changes put aside, interrupted updates checked and rolled back, a watchdog reports an update that no longer looks.
- Mac and PC: failed builds are repeated, swapping has a time limit, and if the new app does not start the previous one comes back. Windows installs without asking and also while the app is closed.

## 0.69.0 – 2026-12-09

- **Phone app:** windows close reliably, one close button everywhere, double taps no longer zoom, the page can't be dragged around.
- **Gestures as in native apps:** swipe chats to rename or delete, the keyboard goes away while scrolling, messages can be swiped away.

## 0.68.0 – 2026-12-09

- **Training packages through the Pi:** the newest training of every model reaches all computers, as an adapter or merged; adopting also works during a training.
- **AI brain:** new area "OSINT & research"; "Running now" and Telegram show what is being adopted.

## 0.67.0 – 2026-12-09

- **AI agents stop reliably.** Cancel ends the whole run at once, "Finish now" really finishes, also from Mac and PC through the Pi; in Telegram the stop command halts everything Ægis is doing for you.

## 0.66.0 – 2026-12-09

- **OSINT report with real content:** page 1 is a situation picture, findings as cards with verbatim quote and link, sources bundled, a chapter for further research.
- **New design for all PDFs** (Inter, own line icons).
- **The AI investigator keeps what it finds:** quotes are located even when quotation marks or dashes differ.

## 0.65.0 – 2026-12-08

- **System prompt completely open:** besides the base instructions the settings show the seven building blocks and all tools with description and parameters, and they can be changed. "Show the complete request" shows exactly what the model gets.

## 0.64.1 – 2026-12-08

- The self-update of Mac and PC no longer hangs at "loading" after Ægis was quit during the download.

## 0.64.0 – 2026-12-08

- **End a training early** and still get the best checked state, merged and made available.
- **Watchdog against hangs** that continues from the last checkpoint; the training page shows all datasets inside a model and where its files are on the computer.

## 0.63.0 – 2026-12-08

- **Administrators can see and change the system prompt**, with placeholders, a preview with real values and a way back to the default. Confirmations and permissions stay enforced independently of the prompt.

## 0.62.1 – 2026-12-02

- No black bar above the tab bar on the iPhone any more.

## 0.62.0 – 2026-12-01

- **The phone app feels like an app:** pages switch at once and stay in memory, tab bar and large titles as in iOS, swipe back from the edge, pull to refresh, dialogs as sheets from below, long press for actions.
- Binding [UI guidelines](docs/ui-guidelines.md) for all new modules.

## 0.61.0 – 2026-12-01

- **All devices alike:** models and trainings can be aligned between Mac, PC and Pi; costs are the same everywhere because the Pi calculates them.

## 0.60.3 – 2026-12-01

- Icons in the chat no longer cover the text.

## 0.60.2 – 2026-12-01

- The strip at the bottom of the iPhone app is gone; Profile → Display shows what iOS reports.

## 0.60.1 – 2026-12-01

- Phone without empty areas: corrected page height in the home screen app, offline message fully hidden.

## 0.60.0 – 2026-11-30

- **Every copy of a model trains on its own.** The fine-tuning page lists your copies as fresh or trained; Ægis recognises that from the model itself.

## 0.59.1 – 2026-11-30

- The choice "fresh" or "with training" also appears when a model is downloaded again.

## 0.59.0 – 2026-11-30

- **Hugging Face: tool runs and research runs can be trained.** Many chat and tool formats are understood, foreign tool names are mapped to Ægis tools, and there are checked recommendations. Own files may be `.parquet` and `.gz`.

## 0.58.0 – 2026-11-30

- Another copy of a trained model starts fresh by default; copying with training has to be chosen.

## 0.57.0 – 2026-11-30

- **AI investigator:** the deep person and company checks search on their own, with or without AI, within the chosen radius. Every AI statement needs a verbatim quote. Only public pages, never social networks, phone books or people search engines.

## 0.56.0 – 2026-11-30

- **Telegram requests appear under "Running now"** on all devices and can be followed live in the web chat.
- Ministral 3 14B is the default model for chat and Telegram; an own choice stays.

## 0.55.0 – 2026-11-30

- **Fine-tuning autopilot:** one button, and Ægis searches settings, trains, works on weak spots and picks the best model. It continues when a device fails.
- **Preference training (DPO)** on Mac and PC.

## 0.54.0 – 2026-11-29

- **Fine-tuning on the level of Unsloth, Axolotl and LLaMA-Factory:** LoRA on all seven modules in all layers, packing, loss calculation in chunks, correct averaging while accumulating, check of the end marker, NEFTune and LoRA+. At the start the PC verifies that all this calculates the same as the classic way.

## 0.53.0 – 2026-11-29

- Fine-tuning shows size, speed and remaining time while the base model is downloaded; the download survives interruptions.

## 0.52.2 – 2026-11-28

- Fine-tuning on the PC with 4-bit (QLoRA) works again.

## 0.52.1 – 2026-11-28

- Updates on Mac and PC never install an older setup, and a refused swap is reported at once.

## 0.52.0 – 2026-11-28

- **Email: inbox and drafts.** Three columns as in a mail program, drafts with wish and tone in two versions, local or API model depending on the mode. Nothing is sent by itself: check, approve, then open it in the mail program.

## 0.51.0 – 2026-11-28

- **Index knowledge bases locally or through the API**, selectable per knowledge base. "Local only" stays local: before every answer through an API Ægis keeps such databases out.

## 0.50.0 – 2026-11-28

Everything collected on `main` since 0.49.2.

- **Desktop access:** Ægis can operate the Mac or PC when a task needs it, always after "Allow", released only on the computer itself. Terminal and script editors stay locked. See [docs/desktop-access.md](docs/desktop-access.md).
- **Emails from the Mac or PC**, sorted into invoices and tasks (Apple Mail, Thunderbird, Outlook). See [docs/email.md](docs/email.md).
- **Home page to design yourself** with 3D views, charts and templates; sidebar to put together yourself.
- **Usage & costs** with a monthly budget, **"Running now"**, **search everywhere** (Ctrl/⌘ K).
- **AI team:** Ægis hands jobs to the right team member; Kai, the coding agent, with projects, preview, local test server, auto mode and work report; notebook per member; one entry point for team, projects and case files.
- **Local models:** several copies of one model with names of their own, one model per team member, model routing by training data, models stay in memory.
- **Fine-tuning templates** for OSINT and for operating Mac and Windows safely, both with pictures.
- **WhatsApp sync on Windows** through iPhone backups or an inbox folder; WhatsApp for Windows itself is encrypted, and Ægis says so.
- **Updates without GitHub builds:** the Pi follows `main`, Mac and PC build themselves.
- **Large displays**, a faster interface, **safety override** with an administrator password for a few minutes, AI jobs continue when the window is closed, switch API ↔ local right in the chat.

## 0.49.2 – 2026-11-21

- The sidebar fits into small windows again. Telegram is linked with an 8-digit security code.

## 0.49.1 – 2026-11-21

- AI team members arrive on all devices, one Vera instead of one per device, Telegram status on Mac and PC, updates of the Pi no longer wait for hours.

## 0.49.0 – 2026-11-21

- **New home page** with one field for questions and jobs.
- **AI team:** members with name, avatar, role, personality and tools of their own. Vera, the research agent, is there from the start.
- **Keep an eye on it** (repeated searches), **case files** with filters and PDF, voice messages in Telegram, everything also in the chat.

## 0.48.1 – 2026-11-21

- Drop-down menus stay open; the page for local AI only redraws when something has changed.

## 0.48.0 – 2026-11-21

- A training starts only once, and cancelling really stops it.

## 0.47.0 – 2026-11-18

- **New design for all PDF exports:** summary with rating and scale first, clickable source numbers, real charts instead of screenshots.

## 0.46.0 – 2026-11-18

- **Deep research writes down what it finds:** findings live with their source, an interim report in the PDF, further findings per sub-question.

## 0.45.0 – 2026-11-18

- **Training advice:** after every training Ægis says what the result means and what helps next. Tool calling is measured, a trial run follows, and a refused adapter is merged automatically.

## 0.44.0 – 2026-11-18

- **Fine-tuning can train tool calls**, with a ready-made dataset "German and tools".

## 0.43.0 – 2026-11-18

- **All devices see each other** under *Local AI*, the PC appears only once, and the Mac can let the PC compute. Ægis on the PC keeps running after its window is closed.

## 0.42.0 – 2026-11-18

- Fixed: fine-tuning opens again (an invalid loss value caused an error 500). Every computer appears only once.

## 0.40.2 – 2026-11-18

- Phone: "Jobs" is back in the tab bar.

## 0.40.1 – 2026-11-14

- The Windows installer with the built-in AI computer is built.

## 0.40.0 – 2026-11-14

- **The AI computer is part of Ægis:** one installation on the Windows PC is enough. The former separate program is removed silently, pairings stay.

## 0.39.0 – 2026-11-14

- **All WhatsApp chats reach the Pi completely**, with a one-time comparison of every entry. An unknown knowledge base no longer blocks the sync.

## 0.38.0 – 2026-11-14

- Memory planning for trainings counts what learning really needs; an overflow restarts the training once with smaller settings. Datasets are cleaned before every training.

## 0.37.3 – 2026-11-14

- The Windows app opens from the start menu again.

## 0.37.2 – 2026-11-14

- The Windows installer is attached to the release.

## 0.37.1 – 2026-11-14

- Windows: merged models with subfolders reach Ollama with correct paths.

## 0.37.0 – 2026-11-14

- **The Pi updates itself** every 15 minutes, backs up the databases first and rolls back when something goes wrong. See [Raspberry Pi](docs/raspberry-pi.md).

## 0.36.1 – 2026-11-14

- The Windows app also pairs its AI computer right after the PC has started.

## 0.36.0 – 2026-11-14

- **Ægis on the Windows PC** as an app with its own window. The PC is Ægis and AI computer at once, and a model can be trained on Mac and PC in turn.

## 0.35.0 – 2026-11-14

- **Choose the training time** from 15 minutes to overnight; trainings no longer end after seconds.
- **Public datasets from Hugging Face** can be searched and adopted in Ægis.

## 0.34.0 – 2026-11-14

- The thinking of local reasoning models no longer appears in the chat.

## 0.33.1 – 2026-11-14

- Training on Windows writes its progress in UTF-8.

## 0.33.0 – 2026-11-14

- **Fine-tuning on the Windows PC** with an NVIDIA card (from 6 GB): LoRA, DoRA and full training, at the same time as on the Mac and independent of it.

## 0.32.0 – 2026-11-14

- **A Windows PC as AI computer:** installer, pairing with a code instead of an open Ollama, compute on the Mac, on the AI computer or distributed.

## 0.31.0 – 2026-11-14

- **Ready-made datasets**, **training data from the web** (reads single pages or a section of a website, respects robots.txt), models can be renamed.

## 0.30.0 – 2026-11-14

- **Local chat much faster:** the model only gets what the message needs, thinks only when it helps, and gets tools on demand.

## 0.29.0 – 2026-11-14

- Fine-tuning lists base models that are already downloaded first.

## 0.28.0 – 2026-11-13

- **Deep research belongs to the OSINT research:** it always hangs on a company, domain or person check, follows its rules and always runs on the local model.

## 0.27.0 – 2026-11-13

- **Fine-tuning for advanced users:** DoRA and full training, expert mode, continue training, schedule and queue, test questions with a score, five new base models, import from JSONL, JSON, CSV and text.

## 0.26.0 – 2026-11-13

- **Local AI:** hardware scan, matching models, download, measure and delete right in Ægis.
- **Local mode**, the iPhone uses the model of the Mac, and **deep research** for hours on its own.

## 0.25.0 – 2026-11-13

- **Fine-tune your own local models** with datasets made from your documents, an honest estimate of what the hardware can do, live progress and a comparison before and after.

## 0.24.0 – 2026-11-13

- **Everything Ægis can do also works in the chat and in Telegram** (35 new tools). It asks before anything that can't be undone; keys and passwords stay out of the chat.

## 0.23.0 – 2026-11-13

- **Database routing in the chat:** Ægis picks the knowledge bases that fit the person or topic, follow-up questions stay with the person, contacts can be linked to databases, created documents go to the right one.

## 0.22.0 – 2026-11-13

- **New settings page** with navigation by topic, and **all API keys in one place**, checked with one click.

## 0.21.0 – 2026-11-13

- **Cross-connections in the company check:** every finding starts the next tools. Ægis finds the website itself and reads the legal notice more reliably.

## 0.20.0 – 2026-11-13

- **Person check with public pictures** and a reverse image search for the same picture. No face matching.

## 0.19.0 – 2026-11-13

- **WhatsApp chats sync automatically** from the Mac, an iPhone backup or an inbox folder. You choose which chats Ægis takes over.

## 0.18.0 – 2026-11-13

- **People are found in more ways**, their active companies are checked too, and follow-up research digs into parent companies.
- New research page with one search field; the 3D model uses further map servers when one does not answer.

## 0.17.0 – 2026-11-12

- **AI Radar:** Ægis watches the model lists of the providers and more than 80 other sources and reports new models. X and Instagram only through the official interfaces. See [AI Radar](docs/ai-radar.md).

## 0.16.0 – 2026-11-12

- **Wellbeing:** a weekly value from your own messages, working hours from the iPhone without location data, gentle suggestions, help in a crisis. Only with consent and visible to you alone.

## 0.15.0 – 2026-11-12

- **The Mac computes itself, the Pi serves the iPhone:** the databases sync in the background, the newest change of an entry counts, reminders and jobs run only on the Pi.

## 0.14.0 – 2026-11-12

- **Aerial and street photos in the 3D model**, with camera points and a comparison between map and pictures.

## 0.13.0 – 2026-11-12

- **Pictures of the location in the company check:** official aerial photo and open street photos, compared by an AI with what the company says it does.

## 0.12.0 – 2026-11-12

- **WhatsApp agent:** import your own chats, contact balance, style profile, transcribed voice messages, drafts in your style that are never sent without approval. Encrypted, private per person, can be deleted.

## 0.11.0 – 2026-11-12

- **Person check** for business partners with a stated reason and a radius on the map, candidates kept apart, local newspapers, everything in the audit log. No face recognition, no social networks.

## 0.10.0 – 2026-11-11

- **Company check:** EU tenders (TED), legal notice always read, profiles the company links itself, pictures of the website described by a vision model, reverse image search.

## 0.9.0 – 2026-11-11

- **Talk to Ægis:** speak, listen, interrupt. Voice messages of any kind are transcribed, Telegram answers voice messages too, every answer can be read aloud.

## 0.8.0 – 2026-11-11

- **Notifications on iPhone and Mac**, end-to-end encrypted; Ægis can be added to the iPhone's home screen as an app; the Mac app can connect to an Ægis server.

## 0.7.0 – 2026-11-11

- **Raspberry Pi as the central server**, reachable only in your own Tailscale network. The data moves from the Mac with a transfer code, end-to-end encrypted.

## 0.6.0 – 2026-11-11

- **Search company knowledge** across all shared knowledge bases and inside a document; whole folders can be uploaded as ZIP.

## 0.5.0 – 2026-11-11

- **Ægis puts files on your Mac**, only into the Ægis folder, never overwriting, no programs or scripts.

## 0.4.0 – 2026-11-11

- **Company register instead of Eulerpool:** register extract, balance sheets, registered office in 3D, comparison of the sources, AI analysis, PDF report.

## 0.3.0 – 2026-11-11

- Company data from Eulerpool, files in research cases, photo and video metadata for all common formats, new legal sources, new PDF report.

## 0.2.0 – 2026-11-11

- **Ægis as a Mac app** with automatic updates. The backend listens only on 127.0.0.1 and asks for an access key.
- All databases stay encrypted with AES-256, passwords are stored only as Argon2id hashes.
