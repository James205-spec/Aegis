# Ægis roadmap – nightly build list

This is the working list for the **nightly routine** (every night at 1:42 Europe/Berlin, shortly before 2:00). Each night one session
takes the next open item from the queue below, builds it with tests and screenshots, pushes it to `main` as its own
version and ticks it off here. Items marked **(decision)** need a decision from the maintainer first and are skipped
until it is made. Anyone may add items; new ideas go to the end of their section and into the queue.

Started 2026-12-15 (version 0.87.0). Status: `[ ]` open · `[~]` started · `[x]` done (with version).

## Rules for the nightly session

1. `git fetch`, start from the latest `main`, read `CLAUDE.md`, this file and the docs of the area you touch.
2. Take the **first open item in the queue**. If it is `[~]`, continue it. If it is too big for one night, split it
   into numbered parts here, build the first part and leave the rest `[ ]`.
3. Never weaken the safety rules (hashed passwords, AES-256 databases, keys only in the settings, desktop access only
   after a button press by the owner, blocked apps, money lock, vault closed to the AI). Faster must never mean less
   safe.
4. App UI stays German until item L1 is done; after that every new string goes through the translation catalog.
5. Tests for everything (`pytest`, plus an e2e flow with screenshots for visible changes), version bump, CHANGELOG
   section, push to `main`. Never update the Pi, Mac or PC yourself.
6. Tick the item (`[x] … – 0.x.y`), add a line to the night log at the bottom, and report to the maintainer in German.

## Queue (in this order)

1. ~~D1 Live session for desktop access~~ (0.87.0)
2. ~~D2 Tool returns the result in the same turn~~ (0.87.0)
3. ~~D3 Faster hand-over between devices during a session~~ (0.87.0)
4. ~~D4 Persistent helper process instead of one process per action~~ (0.88.0)
5. ~~D5 Wait for the app instead of fixed pauses~~ (0.89.0)
6. ~~D6 Click by element name~~ (0.90.0)
7. ~~L1 Translation framework and language switch~~ (0.91.0)
8. ~~T1 Thumbs up/down in chat → training data~~ (0.92.0)
9. ~~D7 Accessibility tree first, screenshot second~~ (0.93.0)
10. ~~L2a English catalog: frame and sign-in~~ (0.94.0)
10b. ~~L2b English catalog: chat page~~ (0.95.0)
10c. ~~L2c1 English catalog: settings page, users, audit log~~ (0.96.0)
10d. ~~L2c2 English catalog: settings tabs in their own files and profile~~ (0.109.0)
11. ~~T2 Blind A/B arena → preference pairs (DPO)~~ (0.97.0)
12. ~~D8 Faster screenshots~~ (0.98.0)
13. ~~T3 QLoRA (4-bit) on the PC and the Mac~~ (0.102.0)
14. ~~L3 English catalog: all other pages, split into L3a–L3h~~ (0.119.0–0.143.0)
14a. ~~L3a English catalog: home page, widgets, lab, tasks, jobs, usage, sidebar editor~~ (0.119.0)
14b. ~~L3b English catalog: knowledge and case files~~ (0.123.0)
14c. ~~L3c English catalog: skills, skill editor, vault, terminal~~ (0.127.0)
14d. ~~L3d English catalog: AI team and projects~~ (0.131.0)
14e. ~~L3e English catalog: email, WhatsApp, wellbeing~~ (0.134.0)
14f. ~~L3f English catalog: research, traffic cameras, AI radar~~ (0.137.0)
14g. ~~L3g English catalog: local AI and trading~~ (0.140.0)
14h. ~~L3h English catalog: fine-tuning~~ (0.143.0)
15. ~~V1 English UI demo data and screenshots~~ (0.149.0, 0.151.0)
16. ~~V2 English preview video (setup + tour) with English UI~~ (0.150.0, 0.151.0)
17. ~~T4 Tool-calling benchmark with the real Ægis tools~~ (0.99.0)
18. ~~D9 Stop instantly + visible "Ægis is in control" frame~~ (0.101.0)
19. ~~T5 Checkpoint resume after crash or power loss~~ (0.107.0)
20. ~~D10 New actions: scroll, drag, clipboard, hover~~ (0.104.0)
21. ~~T6 Synthetic data with a teacher model (only non-sensitive sets)~~ (0.105.0)
22. ~~D11 Browser control via DevTools protocol~~ (0.106.0)
23. T7 Embedding and reranker fine-tuning for the knowledge bases
24. ~~D12 Latency meter and desktop benchmark~~ (0.111.0)
25. ~~L4 Server texts, Telegram, PDF reports and system prompt in English~~ (0.142.0–0.148.0)
25a. ~~L4a Server foundation and API error messages in English~~ (0.142.0)
25b. ~~L4b Error messages of all services in English~~ (0.142.0)
25c. ~~L4c Server texts on pages in English~~ (0.144.0)
25d. ~~L4d Telegram bot in the user's language~~ (0.145.0)
25e. ~~L4e1 PDF reports: frame, headings and fixed texts in English~~ (0.146.0)
25f. ~~L4e2 OSINT findings, facts and advice in English (pages and reports)~~ (0.147.0)
25g. ~~L4f AI answers in the user's language~~ (0.148.0)
26. the rest in section order

## T – AI training (fine-tuning)

- [x] **T1 Chat feedback → training data.** (0.92.0) Thumbs up/down and "better answer" under every reply (web, iPhone,
  Telegram). Good answers become SFT examples, a bad answer with a corrected one becomes a DPO pair, collected in a
  dataset "From my feedback" per model. Sensitive by default.
- [x] **T2 Blind A/B arena.** (0.97.0) Two local models (or two variants) answer the same question side by side without names;
  the pick becomes a preference pair and an Elo table per model. Ties into the autopilot.
- [x] **T3 QLoRA.** (0.102.0) 4-bit base weights (bitsandbytes on CUDA, MLX quantized on the Mac) so 14B–32B models fit on
  the RTX 5080 (16 GB): frozen layers wait in main memory. Memory estimate in `catalog.train_memory` updated. A 16 GB Mac
  has no second memory to swap to, 14B starts at 24 GB there.
- [x] **T4 Tool-calling benchmark.** (0.99.0) Fixed test set built from the real Ægis tool schemas (right tool, right arguments,
  valid JSON, no tool when none is needed); score per model in the comparison view and before/after training.
- [x] **T5 Checkpoint resume.** (0.107.0) Training continues exactly from the last checkpoint after a crash, reboot or power
  loss, including optimizer, random state and data position – same weights at the end as without the interruption.
- [x] **T6 Synthetic data with a teacher.** (0.105.0) Self-instruct / evol-instruct with an API model for datasets that are not
  sensitive; local teacher model for sensitive ones. Diversity and duplicate checks.
- [x] **T7 Embeddings and reranker.** (0.126.0) Fine-tune the embedding model (and a small reranker) on question/passage pairs
  from the user's knowledge bases, measured with recall@k before/after.
- [x] **T8 More preference methods.** (0.130.0) ORPO, KTO and SimPO next to DPO; KTO works with plain thumbs up/down.
- [x] **T9 GRPO with checkable rewards.** (0.132.0) Tool JSON, maths, facts with a source, limits and numbers
  (`aegis/finetune/belohnung.py`), models up to 4B, template “Checkable tasks”.
- [x] **T10 Data quality.** (0.100.0) Near-duplicate detection (MinHash), test-set leakage check, language check (German/English),
  length and format outliers, one-click clean-up.
- [x] **T11 Dataset versions.** (0.108.0) Every change creates a version; compare, roll back, train on a fixed version.
- [x] **T12 LLM judge.** (0.112.0) A local judge model scores answers on the test questions (with rubric), next to the existing
  evaluation without AI.
- [x] **T13 Model merging.** (0.133.0) Finished LoRA trainings of one base model become one (average, SLERP, TIES, DARE;
  `aegis/finetune/mischen.py`), checked on the questions of all datasets.
- [x] **T14 Better export.** (0.121.0) GGUF in several quantizations (Q4_K_M, Q5_K_M, Q8_0) with importance matrix; pick per
  device. Also needed for every deployment since Ollama 0.34.1, which takes neither adapters nor weight folders any more.
- [x] **T15 Continued pre-training.** (0.136.0) A training can read knowledge bases first (raw text, whole blocks) and learn the
  examples afterwards, in one run with one optimizer; held-back texts show before and after. Rights of the person who starts it.
- [x] **T16 Vision fine-tuning for the screen.** (0.125.0) Train a small vision model (Qwen3-VL 2B/4B) on drawn desktop screens →
  click target or a reasoned refusal; feeds D13 (`aegis/finetune/klicks.py`).
- [x] **T17 Overnight training queue.** (0.138.0) Queue with order and forecast, only on power, temperature watch, pause with an exact
  checkpoint in the morning, report (Telegram too).
- [x] **T18 Hyper-parameter search.** (0.139.0) Bayesian search for learning rate, rank and length inside the autopilot, with a time budget,
  early stopping of weak trials and a chart of all trials.
- [ ] **T19 Safety regression test.** Red lines and refusals tested before and after every training; a model that got
  worse is flagged. **On hold (2026-12-22): leave it open, not part of the nightly run.**
- [x] **T20 Long context.** (0.141.0) Whole documents as examples, up to 16,384 tokens by itself and 32,768 by hand, where memory allows;
  the models' own RoPE scaling (no artificial stretching), packing of a whole step.

## D – Desktop access (faster, inspired by OpenAI Skydive)

Skydive (OpenAI, 2026-12-14) is 17–26× faster than screenshot-based computer use because the model keeps watching a
live stream of the screen while it acts, instead of the loop "screenshot → model → one action → new screenshot", and
because the user can talk and interrupt at any time. Codex' computer use reads the accessibility tree first and works
in the background. In Ægis the slow parts today are: a new "Allow" card for every request, the result arrives only as a
later chat message (the model cannot continue in the same turn), one PowerShell/osascript process per action, fixed
pauses, polling between Pi and computer every 2–3 s, and clicks by coordinates that need a screenshot first.

- [x] **D1 Live session.** (0.87.0) On the "Allow" card the owner can choose "Allow for 15 minutes in this chat". During that
  time further requests from the same chat run without a new card, only with the rights shown on the card, never for
  background jobs. Stop button in chat, `/stop` in Telegram and on the computer itself end it at once. Everything stays
  in the log; the computer checks the session again before every step.
- [x] **D2 Result in the same turn.** (0.87.0) When a request is already allowed (session or safety override), the tool waits
  for the result (up to ~25 s) and hands it straight back to the model, so it can take the next step without waiting
  for a new message.
- [x] **D3 Faster hand-over.** (0.87.0) During a live session the computer asks the Pi every second (instead of every 3 s) and
  the chat side wakes the computer right away; when chat and computer are the same machine, no round trip at all.
- [x] **D4 Persistent helper.** (0.88.0) One long-running helper per computer (Windows: Python + ctypes `SendInput`/UIA instead
  of a new PowerShell per action; Mac: one JXA/Swift helper) – saves 0.3–1 s per action.
- [x] **D5 Wait for the app.** (0.89.0) Replace the fixed 0.8 s pauses with "wait until the window/element is there" (max 5 s).
- [x] **D6 Click by name.** (0.90.0) New step `klicken {element: "Speichern"}`: the computer finds the element in the
  accessibility tree itself – no screenshot, no coordinates, no miss-clicks.
- [x] **D7 Accessibility first.** (0.93.0) After each action a compact change list of the accessibility tree goes back to the
  model; screenshots only when the tree is empty (games, canvas apps).
- [x] **D8 Faster screenshots.** (0.98.0) Capture in-process (no `screencapture`/PowerShell start), scaled to what the model
  needs, JPEG quality tuned, only the active window when that is enough.
- [x] **D9 Stop instantly.** (0.101.0) Hotkey (Esc twice) and moving the mouse stop a session; a thin coloured frame and
  "Ægis is in control" banner show while it runs.
- [x] **D10 New actions.** (0.104.0) Scroll, drag, clipboard copy/paste (fast for long text), hover, select.
- [x] **D11 Browser via DevTools.** (0.106.0) If the target is Chrome/Edge started by Ægis, use the DevTools protocol – far faster
  and more exact than pixels.
- [x] **D12 Latency meter.** (0.111.0) Milliseconds per step in the log, a small benchmark of standard tasks (calculator, text
  editor, settings) in demo mode, numbers before/after each speed item.
- [x] **D13 Fast model for actions.** (0.128.0) A small local (fine-tuned, T16) model chooses the next click; the big model only
  plans. Routing automatic.
- [x] **D14 Live view.** (0.114.0) Low-frame-rate screen stream (1–4 fps, only on change) to the model during a session – the
  Skydive idea of watching instead of polling.
- [x] **D15 Voice control.** (0.117.0) Push-to-talk in the Mac/PC app: speak, Ægis acts, interrupt by voice ("stopp").
- [x] **D16 Recorded workflows.** (0.118.0) Record a sequence once, replay it later without the model (with the same approval).
- [x] **D17 Multiple screens and Retina.** (0.120.0) Correct coordinates on every monitor and scale factor.
- [x] **D18 Watch from the phone.** (0.124.0) iPhone/Telegram show the live session with thumbnails and a stop button.

## L – Multilingual UI

- [x] **L1 Translation framework.** (0.91.0) `t('key')` in the web app, JSON catalogs per language, language switch in Profile,
  browser language as default, `lang` attribute, date/number formats per language, test that new pages use the catalog.
- [x] **L2 English catalog part 1.** (0.94.0–0.109.0) App shell, navigation, login and first setup, chat, settings. Split into three nights:
  - [x] **L2a Frame and sign-in.** (0.94.0) First setup, sign-in with its own language switch, sidebar, history,
    notifications, command palette, shared dialogs, role names.
  - [x] **L2b Chat page.** (0.95.0) Composer, messages, tool steps (157 tool names), attachments, model picker,
    workspace and context window.
  - [x] **L2c Settings and profile.** (0.96.0, 0.109.0) Split into two nights:
    - [x] **L2c1 Settings page, users, audit log.** (0.96.0) `views/admin.js` in full and the 146 setting labels and
      help texts sent by the server (`setting.<key>`).
    - [x] **L2c2 Settings tabs in their own files and profile.** (0.109.0) Keys & access (`keys.js`), desktop access, AI
      computer, server & sync, updates, system prompt, safety override, profile and memory. Key names and descriptions
      sent by the server follow in L4.
- [x] **L3 English catalog part 2.** All other pages (knowledge, OSINT, team, fine-tuning, local AI, radar, trading …),
  split into parts of a few thousand texts each:
    - [x] **L3a Home page and shared parts.** (0.119.0) Home page with all widgets and the widget catalog, lab, tasks, jobs,
      usage & costs, sidebar editor, iPhone widget page, live panel, drops, push, voice and 3D scenes. Widget and
      navigation names sent by the server are translated by key (`wid.*`, `navdesc.*`, German checked against the server).
    - [x] **L3b Knowledge and case files.** (0.123.0) Knowledge databases, documents and search, case files with history,
      and the shared team building blocks (`team-parts.js`). "Case file" is "case file" everywhere in English.
    - [x] **L3c Skills, vault, terminal.** (0.127.0) Skills page, skill editor with templates, server skills, vault,
      wallets and money, terminal window. Tool names come from the catalog (`localTools()`); connector descriptions and
      the terminal's command list are server texts (L4).
    - [x] **L3d AI team and projects.** (0.131.0) Team overview, member pages, the new/edit member form, collaboration
      and notebook, projects of the coding agent. Role templates, personality traits and task kinds are server texts (L4).
    - [x] **L3e Email, WhatsApp, wellbeing.** (0.134.0) Mail overview, inbox, invoices, tasks, drafts and sources,
      WhatsApp contacts, drafts, import and automatic sync, the wellbeing page with its helplines. Status, relation and
      source names sent by the server are translated by key (German checked against the server); the WhatsApp charts,
      weekly suggestions and explanations under the measured values are written by the server (L4).
    - [x] **L3f Research, traffic cameras, AI radar.** (0.137.0) OSINT research with all check kinds, case and person
      pages, deep research, the AI investigator, traffic cameras and the AI radar with sources and reports. Check kinds,
      purposes, radar source kinds, built-in source names and delivery options are translated by key (German checked
      against the server); findings, explanations and error texts the server writes stay German until L4.
    - [x] **L3g Local AI and trading.** (0.140.0) Local AI with computers, models, routing and setup, the hardware check,
      the model folder and trading with limits, trial runs and the whale radar. The name of the computer Ægis runs on
      is translated; model descriptions from the model catalog are server texts (L4).
    - [x] **L3h Fine-tuning.** (0.143.0) `views/finetune.js` marked, ~870 texts. Training levels, methods, durations,
      states and phases from the server are translated by key (`ftpreset/ftmethod/ftduration/ftstatus/ftphase`, German
      equal to the server tables, checked by `tests/test_i18n.py`). Model notes, plan notes and training advice the
      server writes stay German until L4c. e2e `sprache-feintuning.mjs`.
- [x] **L4 Server side.** (0.142.0–0.148.0) API error messages, Telegram bot, PDF reports, e-mails and the system prompt follow the
  user's language. Split into parts:
    - [x] **L4a Foundation and API errors.** (0.142.0) `aegis/servertext.py`: German stays the source in the code,
      `aegis/i18n/en.json` maps every German text (templates with `{placeholders}` included) to English. The web app
      sends its language in `X-Aegis-Lang`; every error message the routers raise comes back in that language.
    - [x] **L4b Service errors.** (0.142.0) Every message raised anywhere in `aegis/` has its English text; the test
      now covers all modules.
    - [x] **L4c Server texts on pages.** (0.144.0) Every JSON answer is translated on its way out
      (`servertext.translate_json` in `SafeJSONResponse`): labels, notes, hints and options whose German wording is in
      the catalog; values under program keys (`id`, `status`, `kind`, `slug`, `value` …), single lower-case words and
      user content stay as they are. Catalog grown to about 2,040 texts: model catalog and training advice, connectors,
      built-in skills, team roles, OSINT findings and sources, WhatsApp statistics, trading model notes.
    - [x] **L4d Telegram bot.** (0.145.0) The bot writes in the account's language (with "automatic": the language of
      the Telegram app). Help, every command, notifications, desktop access prompts and the labels of inline buttons
      are translated line by line (`servertext.translate_message`); answers of the AI are left as they are (L4f).
      Commands and phrases the server recognizes stay German (`/stop`, `/ueberschreibung beenden`).
    - [x] **L4e1 PDF reports.** (0.146.0) Every report (OSINT case and person file, research case file, AI team
      case file, WhatsApp profiles, AI radar evening report) is made in the language of the request, the Telegram chat
      or – for reports made in the background – of the user. `reports/design.py` translates headings, labels, table
      heads, cover and footer (`tr()`, a translating `Paragraph`); dates are ISO in English. E-mails need nothing: Ægis
      sends only what the user or the AI wrote.
    - [x] **L4e2 Findings.** (0.147.0) About 1,300 texts of `aegis/osint/` – findings (title, detail, advice), facts,
      leads, building and relation labels, source descriptions, AI-investigator steps – are in the catalog. Texts the
      checks glue together are translated by `servertext.compose()` sentence by sentence, piece by piece and item by
      item; a template may not swallow a list at its edge. Composed plurals and conditional words were rewritten as
      whole sentences. What stays German: names, addresses and quotes from the sources, and text the AI wrote (L4f).
    - [x] **L4f AI answers.** (0.148.0) Every model call made through `llm.get_provider()` – chat, Telegram, AI team,
      OSINT analyses and image descriptions, AI radar, mail drafts – gets one closing line in its system message
      when the language is not German (`servertext.with_language_note`). The prompts stay German: the models read
      them fine, and fine-tuned local models were trained on them. The language comes from the request, the
      Telegram chat or the job that started the call; tool names, parameters and fixed values stay as they are.
      Training data and search-training questions are always made in German.
- ~~**L5 More languages.**~~ Dropped (2026-12-22): Ægis stays German and English.

## V – Media for the GitHub page

- [x] **V1 English demo data and screenshots.** (0.149.0, 0.151.0) Demo mode with English example company, people and chats; README
  screenshots in English. Split into three parts:
  - [x] **V1a Demo model in English, chat and team screens.** (0.149.0) The demo model follows the language note:
    it understands English prompts for tasks, memory, web search, company checks and research files and answers through
    the English catalog. English demo company Northwind Ltd with English documents (`e2e/make_docs_en.py`); flow
    `e2e/readme-englisch.mjs` makes the README screens 1430–1435 (start page, answer with sources, “Ask your team”,
    three phone screens). Chat stream events (steps, sources, database choice) are now translated too.
  - [x] **V1b Research screens in English.** (0.151.0) Company check with risk score and leads, AI investigator,
    headquarters in 3D, all with English findings. The target companies stay German register companies on purpose:
    the company check reads the German commercial register, so an English company would show nothing.
  - [x] **V1c Remaining README screens in English.** (0.151.0) Local AI, fine-tuning, inbox, skills, terminal, costs,
    cameras, trading, WhatsApp, AI radar (`e2e/tour-englisch.mjs`, screens 1436–1449); the README note about German
    screens is gone.
- [x] **V2 English preview video.** (0.150.0, 0.151.0) Re-record `setup.mp4` and `tour.mp4` (+ GIF and posters) with the English UI and
  English captions (`e2e/record_setup_video.mjs`, `e2e/record_tour_video.mjs`). Split into two parts
  (2026-12-22: the video comes before the rest of V1):
  - [x] **V2a Setup video in English.** (0.150.0) Recorded with the English interface; it now shows the guided first
    start (name, language, the three AI choices) instead of the settings pages. 2:18.
  - [x] **V2b Tour video in English.** (0.151.0) Every scene of the tour as an English screenshot with the demo
    company, then `e2e/record_tour_video.mjs` again (1:17, English captions and interface).

- [x] **V3 Short clips per feature.** (0.152.0) 10–20 s clips (desktop live session, fine-tuning, OSINT) for the README,
  recorded from the running app with the English interface by `e2e/record_clips.mjs` (`docs/media/clip-*.mp4/.gif`).
  Each clip is also a check: it fails when a step does not happen or German shows up. The desktop access card,
  its steps and results now follow the user's language.

## Further areas

- [x] **R1 Knowledge search quality.** (0.103.0) Hybrid search (BM25 + vectors), reranker, a small measured test set.
- [x] **R2 Citations check.** (0.113.0) Every sentence with a source is checked against the source text before it is shown.
- [x] **A1 Accessibility of the app.** Screen-reader labels, keyboard navigation, contrast – fits the desktop voice work. (Done in 0.135.0.)
- [x] **A2 Voice output.** Answers read aloud with a local voice (Piper) on Mac/PC/iPhone. (Done in 0.129.0.)
- [x] **P1 Backups.** Automatic encrypted backups of the Pi (external disk), restore test once a week. (Done in 0.115.0.)
- [x] **P2 Health page.** One page with the state of every device, service and background loop, with a fix button. (Done in 0.116.0.)
- [x] **Q1 Test speed.** Split the e2e flows so a change only runs the flows it touches. (Done in 0.110.0.)
- [ ] **S1 Before going public.** **(decision, later: the repository goes public at a later date)** ~~licence choice~~ (MIT since 0.152.2; `hachoir` and `pillow-heif` stay GPL in built apps), ~~private names out of screenshots and old
  changelog entries~~ and ~~secret scan of the history~~ (0.153.0), `SECURITY.md`, `CONTRIBUTING.md`.
- [x] **S2 Install for others.** One-line Docker install and a guided first start for other people. (Done in 0.122.0.)

## Night log

- 2026-12-15 – list created; D1 live session, D2 result in the same turn, D3 faster hand-over done in
  0.87.0 (tested with the simulated Mac; not yet on a real Mac/PC). Next: D4.
- 2026-12-16 – D4 persistent helper done in 0.88.0 (PowerShell loop tested with pwsh 7 on Linux: ~13 ms instead of
  ~430 ms per action; not yet on a real Mac/PC). Next: D5.
- 2026-12-17 – D5 wait for the app done in 0.89.0 (front program polled every 80 ms, max 5 s; step durations logged;
  not yet on a real Mac/PC). Next: D6.
- 2026-12-17 (extra run, three more items) – D6 click by name done in 0.90.0 (name lookup with ranking,
  ambiguity list with `nummer`, blocked names refused; tested with the simulated Mac/PC). Next: L1.
- 2026-12-17 (extra run) – L1 translation framework done in 0.91.0 (`t()`, catalogs de/en, Profile → Sprache per
  account, browser default, `<html lang>`, formats; frame and navigation already in English). Next: T1.
- 2026-12-17 (extra run) – T1 chat feedback done in 0.92.0 (thumbs under every answer, better answer → DPO pair,
  dataset per model, sensitive; chat tool and Telegram `/gut` `/schlecht`; texts from the catalog). Next: D7.
- 2026-12-18 – D7 accessibility first done in 0.93.0 (automatic look afterwards on the card, change list against the
  last look, screenshot only for an empty tree; tested with the simulated Mac). Next: L2.
- 2026-12-19 – L2 split into L2a/L2b/L2c; L2a frame and sign-in done in 0.94.0 (setup, sign-in with language switch
  that the account takes over, sidebar, history, palette, shared dialogs, role names; three files marked as fully
  translated). Next: L2b.
- 2026-12-20 – L2b chat page done in 0.95.0 (all chat texts, command menu with English prompts, tool names and
  categories from the catalog, `tn`/`tNodes` helpers). Next: L2c.
- 2026-12-21 – L2c split into L2c1/L2c2; L2c1 done in 0.96.0 (settings page, users, audit log, all 146 setting labels
  and help texts from the catalog, checked against the server texts by a test). Next: L2c2.
- 2026-12-22 (parallel thread) – T2 blind A/B arena done in 0.97.0 (Elo ranking, preference pairs, chat tool; tested with a simulated Ollama).
- 2026-12-22 – (finish the list, split over several threads; D8–D18 in one of them) D8 faster screenshots done
  in 0.98.0 (in-process capture, small JPEG, front window only; run for real under Wine, not yet on a real Mac/PC).
  Next in this thread: D9.
- 2026-12-22 (parallel thread) – T4 tool-calling benchmark done in 0.99.0 (24 fixed questions with the real tool schemas; before/after every training; simulated workers).
- 2026-12-22 (parallel thread) – T10 data quality done in 0.100.0 (MinHash near-duplicates, test-set leakage, language, length and format outliers; calibrated on the shipped presets).
- 2026-12-22 – D9 stop at once and visible frame done in 0.101.0 (Esc twice, mouse movement, violet frame with banner;
  run for real under Wine, the Mac part not yet on a real Mac). Next in this thread: D10.
- 2026-12-22 (parallel thread, training technique) – T3 done in 0.102.0 (Qwen3 14B/32B and Gemma 3 27B in the catalog,
  layers swapped to main memory, merge file by file; real PyTorch on a mini model, not yet on a real RTX 5080).
- 2026-12-22 (parallel thread, knowledge search) – R1 done in 0.103.0 (right passage first in 88 % instead of 51 % of the test
  questions, control questions 86 % instead of 61 %; measured with real Qwen3 models, not with mistral-embed). Next: R2.
- 2026-12-22 – D10 new steps: scroll, drag, hover, paste, copy, choose (clipboard borrowed and given back; no input
  into a blocked program that is in front). Next in this thread: D11.
- 2026-12-22 (parallel thread) – T6 teacher model done in 0.105.0 (self-instruct and evol-instruct, local only for sensitive data, MinHash filter, diversity figure; teacher simulated).
- 2026-12-22 – D11 web pages through DevTools: steps browser and seite, Chrome/Edge with its own profile
  (aegis/zugriff/browser.py). Next in this thread: D12.
- 2026-12-22 (parallel thread, training technique) – T5 exact checkpoint resume done in 0.107.0 (PC and Mac, also DPO and full
  training; proven with real PyTorch and MLX on mini models by killing the process). Next: T16.
- 2026-12-22 (parallel thread) – T11 dataset versions done in 0.108.0 (content-addressed, synced, restore and training on a fixed version).
- 2026-12-22 (finish the list, split across threads; this thread does language and video) – L2c2 done in
  0.109.0 (settings tabs in their own files and the profile; new `lazy()` for module-level text tables). Next: L3.
- 2026-12-22 (parallel thread) – Q1 done in 0.110.0: `node e2e/changed.mjs` runs only the touched flows, pytest runs in parallel (5 instead of 16 minutes).
- 2026-12-22 – D12 latency meter: duration per step on the card, in Settings, chat and Telegram; measure button;
  benchmark (aegis/zugriff/messung.py). Next in this thread: D14.
- 2026-12-22 (parallel thread) – T12 LLM judge done in 0.112.0 (rubric, blind, control answers, optional after every training; judge simulated in the tests).
- 2026-12-22 (parallel thread, knowledge search) – R2 done in 0.113.0 (sentences with a source are checked against the passage;
  78 measured statements, real Qwen3 4B as second look, no API model measured). Next: T7.
- 2026-12-22 – D14 live view: changes within half a second, step `zusehen`, newest picture for vision models
  (aegis/zugriff/live.py). Next in this thread: D15.
- 2026-12-22 (parallel thread) – P1 done in 0.115.0: nightly encrypted backups to an external disk, weekly restore test, restore on a new device; not yet tried on a real Pi.
- 2026-12-22 (parallel thread) – P2 done in 0.116.0: health page for devices, services and background loops with repair buttons; crashed loops start again by themselves.
- 2026-12-22 – D15 push-to-talk: right Cmd / right Ctrl, steps wait while speaking, spoken stop
  (aegis/zugriff/sprechtaste.py). Next in this thread: D16.
- 2026-12-22 – D16 recorded workflows: save finished steps, repeat them without the model, same approval
  (aegis/zugriff/ablauf.py). Next in this thread: D17.
- 2026-12-22 (language and video thread) – L3 split into L3a–L3h; L3a done in
  0.119.0 (home page, widgets and widget catalog, lab, tasks, jobs, usage, sidebar editor). Next: L3b.
- 2026-12-22 – no more languages: L5 dropped, Ægis stays German and English. S1 (public repository, licence)
  later. T19 stays open and is skipped by the nightly run.
- 2026-12-22 – D17 several monitors: picture and live view follow the front window, per-monitor DPI on Windows, frame
  on every monitor (aegis/zugriff/schirm.py). Next in this thread: D18.
- 2026-12-22 (parallel thread) – T14 done in 0.121.0, pulled forward: Ollama from 0.34.1 on refuses adapters, so Ægis builds the model
  file itself (llama.cpp, importance matrix, Q4/Q5/Q8 per device); proven with real PyTorch, MLX weights, llama.cpp and Ollama 0.40.21.
- 2026-12-22 (parallel thread) – S2 done in 0.122.0: `deploy/docker.sh`, a setup code for the first account, and a guided start. The one-line `curl` works once the repository is public (S1); the setup video still shows the old first start.
- 2026-12-22 (language and video thread) – L3b done in
  0.123.0 (knowledge, case files, shared team building blocks). Next: L3c.
- 2026-12-22 – 0.124.0 **D18** watch a live session from the phone (thumbnail in the chat band, page with last steps
  and stop button, the same in Telegram with /live; stopping interrupts the running step). Tested with the simulated
  computer and Telegram. D13 waits for T16.
- 2026-12-22 (parallel thread) – T16 done in 0.125.0: click data set, training with pictures on the PC, clicks before/after. Proven with
  a mini Qwen3-VL and real PyTorch; not yet run on a real card. D13 can start. Next: T8.
- 2026-12-22 (parallel thread, knowledge search) – T7 done in 0.126.0 (adapter and small reranker per knowledge base instead of new
  model weights; real Qwen3-Embedding: 91.9 % → 92.6 % on 446 control questions; API embeddings not measured). R1, R2, T7 complete.
- 2026-12-22 (language and video thread) – L3c done in
  0.127.0 (skills, skill editor, vault, terminal). Next: L3d.
- 2026-12-22 – 0.128.0 **D13** a small local model finds the place to click when no control has that name; the big
  model only plans. Chosen automatically, picture stays on the computer, veto by the list of controls. Fixed on the
  way: coordinates after a change of monitor in a live session. Tested with a simulated computer and a simulated
  Ollama. All desktop items (D1–D18) are done.
- 2026-12-22 (parallel thread) – A2 done in 0.129.0: Piper as a local voice on Mac, PC and server, the iPhone gets the sound from the server. Tried with the real program; the download from Hugging Face is blocked in the sandbox and only tested with a stand-in.
- 2026-12-22 (parallel thread) – T8 done in 0.130.0: ORPO, SimPO, KTO (`aegis/finetune/vorzug.py`), KTO from thumbs down without a
  better answer. Trained on mini models with PyTorch and MLX. Next: T9.
- 2026-12-22 (language and video thread) – L3d done in
  0.131.0 (AI team, member pages and form, projects). Next: L3e.
- 2026-12-22 (parallel thread) – T9 done in 0.132.0: GRPO for PC and Mac, rewards without AI. Trained on mini models with PyTorch and
  MLX. Next: T13.
- 2026-12-22: T13 merging (0.133.0). Real check: two mini trainings that each know half of the answers know all of them after merging
  (average and TIES), on the PyTorch and the MLX path. Next: T15.
- 2026-12-22 (language and video thread) – L3e done in
  0.134.0 (email, drafts, WhatsApp, wellbeing). Next: L3f.
- 2026-12-22 (parallel thread) – A1 done in 0.135.0: names, states, arrow keys and focus on every page from js/zugang.js, WCAG AA contrast measured on the picture, high contrast. With it Q1, P1, P2, S2, A2 and A1 are finished; not tested with a real VoiceOver or NVDA.
- 2026-12-22: T15 reading before learning (0.136.0). Real check on PyTorch and MLX with a mini model: held-back texts are clearly less
  surprising afterwards, and a training killed while reading or learning ends with the same weights. Next: T17.
- 2026-12-22 (language and video thread) – L3f done in
  0.137.0 (research, traffic cameras, AI radar). Next: L3g.
- 2026-12-22: T17 overnight queue (0.138.0). Real check on PyTorch and MLX: a training paused twice has the same weights as in one go. Not
  tested: real temperatures of an RTX card and the thermal pressure of a real Mac. Next: T18.
- 2026-12-22: T18 settings search (0.139.0). Checked on made-up landscapes and the simulated trainings; not measured with a real model on a
  real data set. Next: T20.
- 2026-12-22 (language and video thread) – L3g done in
  0.140.0 (local AI, hardware check, model folder, trading). Next: L3h.
- 2026-12-22: T20 long context (0.141.0). Checked with real PyTorch (9,000 tokens) and MLX (3,000 tokens) on mini models; the memory estimate is
  not measured on a real RTX card or Mac. The training technique part (T3–T20 without T19) is done.
- 2026-12-22 (language and video thread) – L3h waits until the training thread is done with `finetune.js`.
  L4 split into L4a–L4f; L4a and L4b done in 0.142.0 (server texts foundation, every raised error message). Next: L4c.
- 2026-12-22 (language and video thread) – L3h done in 0.143.0 (fine-tuning page); L3 is complete. Next: L4c.
- 2026-12-22 (language and video thread) – L4c done in 0.144.0 (server texts on pages via every JSON answer). Next: L4d.
- 2026-12-22 (language and video thread) – L4d done in 0.145.0 (Telegram bot in the user's language). Next: L4e.
- 2026-12-22 (language and video thread) – L4e split into L4e1/L4e2; L4e1 done in 0.146.0 (PDF reports). Next: L4e2.
- 2026-12-22 (language and video thread) – L4e2 done in 0.147.0 (OSINT findings in English). Next: L4f.
- 2026-12-22 (language and video thread) – L4f done in 0.148.0 (AI answers in the user's language); L4 complete. Next: V1.
- 2026-12-22 (language and video thread) – V1 split into V1a/V1b/V1c; V1a done in 0.149.0 (English demo model, Northwind Ltd, README screens 1430–1435). Next: V1b.
- 2026-12-22 (language and video thread) – the video was moved forward. V2 split; V2a done in 0.150.0 (English setup video with the guided first start). Next: V2b.
- 2026-12-22 (language and video thread) – V2b, V1b and V1c done in 0.151.0 (English tour video, all README screens in English). V1 and V2 complete. Next: V3.
- 2026-12-22 (language and video thread) – V3 done in 0.152.0 (three English README clips: desktop live session, company check, fine-tuning). The language and video part of the list is complete (L5 dropped).
- 2026-12-23 (language and video thread) – Nightly run: no open L or V item left. Ticked the parent items L2, L2c and L4, whose parts were all done.
