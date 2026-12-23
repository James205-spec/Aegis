# AI team

AI employees with their own personality, their own knowledge database and their own tools. They work whenever the
computer is on and hand in a **case file** at the end (Markdown + PDF in the report design).

## Using it

- **Home page** (`#/start`): question field (sends straight into a new chat), team with status, newest case files,
  watches, all areas. **Lab** (`#/labor`) bundles local AI, fine-tuning and the AI computer; the old addresses `#/lokal`
  and `#/feintuning` still work.
- **AI team** (`#/team`): a card per employee, "give a job", "running now", "watching". Profile `#/team/<id>`, editor
  `#/team/neu` or `#/team/<id>/bearbeiten` with avatar studio.
- **Case files** (`#/akten`): filter by type, employee, watch, unread; detail with short conclusion, key figures,
  history across all rounds, findings, PDF, "send to Telegram", "keep watching".
- **Telegram**: "Find person X, you have four hours" / "Vera, check company Y" / "… and keep watching it". A long job is
  only created with a time budget, a name or "keep watching" – otherwise it stays Ægis' quick check. People need a
  business reason (Ægis asks). After the case file: "Keep watching?" → "Yes". Ending: "Stop watching X". `/team` shows
  the overview. Voice messages are transcribed and routed the same way.
- **Chat tools**: `team_auftrag`, `team_status`, `team_im_blick`, `team_akten`, `team_akte_lesen`, `team_vergleich`,
  `team_zeitleiste`, `team_mitarbeiter`, `team_notiz`, `team_notizen`, `team_kollege`, `fortschritt`, code:
  `code_datei_schreiben`, `code_datei_lesen`, `code_dateien`, `code_ausfuehren`, `code_datei_loeschen`,
  `code_projekt_laden`.

## Mascots, "ask your team", connectors

- **Mascots** (`js/mascots.js`, server `avatars.MASCOTS`): cloud, drop, spark, pebble, jelly, ghost, cube, moon, planet –
  soft, glossy figures with a face and accessories matching the role (original figures). They show their state: **ready**
  floats and blinks, **working** types faster, looks around and has thinking dots, **waiting** dozes with a "z". Avatar
  `{"mascot": "wolke", "background": "ozean", "badge": ""}`, color = background. Every template has a matching mascot
  (`ROLES[…]["mascot"]`).
- **Look** (AI team → ✦): "mascots" (default) also shows older figures and characters as a matching mascot
  (`mascotFor()`, hacker → ghost, coder → pebble …), "figures" shows the stored avatar. Per device
  (`localStorage aegis.team.look`). Custom images stay images. The studio always shows the stored avatar.
- **Ask your team**: input line at the top of `#/team`. "Automatic" calls `POST /api/team/zuordnen` (`match_agent`: name,
  research job, keywords) – a unique match → that employee's chat, otherwise Ægis. Every card and profile has its own
  field ("Ask Vera …"). More via "…" or long press.
- **Connectors per employee**: editor → connectors (`#/team/<id>/bearbeiten?abschnitt=konnektoren`). Stored in
  `settings.connectors` (IDs, unknown ones are dropped). If any are assigned, the employee automatically gets the
  `konnektor` tool and only sees those (`ToolContext.agent_connectors`); without an assignment the previous behaviour
  applies. Credentials stay in the vault. Templates recommend services (`ROLES[…]["connectors"]`, e.g. coding → GitHub,
  GitLab, Jira, Linear); services not yet connected lead to Skills → connect connector. In the chat:
  `team_mitarbeiter(aktion="ändern", name="Vera", konnektoren=["Gmail", "Kalender"])`, `["keine"]` removes all.
- **Left column**: team bar "Your team" (`GET /api/team/kurz`, lightweight: no case files, no computer) with status.
- Tests: `tests/test_glas_team.py`, `node e2e/glas-team.mjs` (screenshots 1100–1111).

## Delegation, Kai, collaboration, notebook, /status

- **Ægis delegates.** In the chat (web and Telegram) `runner._delegation()` appends the team
  (`TeamService.roster_prompt()`) to Ægis' system prompt and, if `match_agent()` finds a unique match, a hint "X could
  take this over". Ægis then hands over with `team_auftrag`. Matches: addressed name (10), research job → Vera (9),
  otherwise keywords of the employee and their role; a tie → Ægis keeps it. If the team has a coder, Ægis itself gets no
  code tools. Telegram: research job → Vera, unless "a quick search is enough" without a name or Ægis has an open
  question.
- **Kai (coding agent, `presets.KAI`, id `kai`)**: code workspace `aegis/team/code.py` – table `team_code` (in
  `aegis.db`, encrypted, synced), workspace `c-<conversation>` (chat) or a separate conversation per job. Runs in a temp
  folder with a time limit (default 60 s, max 300 s), rlimits, empty environment, in the sandbox of the system (see
  [below](#sandbox)). At most 80 files, 400 KB per file, 4 MB per workspace. Preview: signed address
  `/api/team/code/view/<ws>/<expiry>/<signature>/<path>` (valid 6 h, CSP `sandbox` without `allow-same-origin`),
  files/ZIP under `/api/team/code/<ws>` only for the requester and admins. Setting `team_code_exec`.
- **Collaboration**: `mission.delegate()` creates a sub-job (status in `state.parent`, at most two levels) and runs it
  right away; the handover is recorded in the requester's `state.handoffs`. After an OSINT case file, Vera (setting
  `handoff_html`) passes the findings as JSON to Kai (`mission.html_handoff`), and the case file is rewritten with
  "interactive overview", "files in the project" and "collaboration".
- **Notebook**: `add_note()`/`notes()` store Markdown in the employee's database – `Wissen/<title>.md` (same title
  replaces), `Gedanken/…`, `Mitschriften/<date> …` (automatically after every job). Case files are under
  "Von Ægis/Akte …". API `GET/POST /api/team/agents/<id>/notes`.
- **Quick search**: `intent.wants_quick()`; `state.quick` → case file after the standard check. Otherwise the case file
  only comes after the deep research (a budget that is too tight is extended to `MIN_DEEP_MINUTES`).
- **Progress**: `aegis/progress.py` – `register(key, label, fn, keywords)`; sources: team, training, deep research, OSINT,
  downloads. Telegram `/status [area]`, chat tool `fortschritt`. New background features register here so Telegram
  stays complete.
- **Telegram personas**: `persona_prompt(agent, channel="telegram")` requires "Name:" at the start and hardly any emojis.
- **Avatars**: characters in `aegis/web/js/avatar-chars.js` (`{character, background, badge}`), validated on the server in
  `avatars.clean()`; animations in `aegis/web/css/team-plus.css` only from 64 px and without "reduce motion".

## Projects, localhost, auto mode, work report

Kai can work in a project folder (shared from the computer or virtual), run the app on a localhost inside Ægis, keep
working in an auto mode, write tests and ask questions on Telegram.

- **Preview in the chat**: when Kai (or Ægis) writes an HTML file in the chat, `code_datei_schreiben` attaches a preview
  (`ToolContext.previews` → `meta.previews`). The card (`previewCard` in `team-plus.js`) shows the page in an isolated
  frame, "open large", "new tab", "as ZIP" and "save as project" (`POST /api/team/projekte/aus-arbeitsplatz`). Finished
  jobs that Ægis delegated from a chat report back there with a preview and a link to the case file
  (`mission._back_to_chat`).
- **Projects** (`aegis/team/projects.py`, table `team_projects`): workspace `p-<id>` (encrypted in `team_code`, up to
  1,500 files, 2 MB per file, 60 MB per project), `PROJEKT.md` as memory (state, ideas, open points). Optionally a shared
  folder on the Ægis computer (admins only, no system, home or Ægis folders): read before every task, written back
  afterwards (only changed files, nothing deleted, without `node_modules`, `.git`, hidden files). From any device: upload
  a folder or ZIP. Conversations that work in a project are recorded in `team_project_links` – the code tools then write
  into the project folder (`code.workspace_for`).
- **Tasks**: `projects.give_task()` creates a `code` job with `state.project_id`; the prompt (`task_prompt`) contains work
  rules (read PROJEKT.md, write tests and run them with `code_tests`, ask with `team_frage`, fill knowledge gaps with
  `team_kollege`), the last rounds and new answers from the user. After the task: history, tests, writing the folder back;
  a running test server restarts with the new files.
- **Tests**: `code.test_plan()` detects `tests/test_*.py` (pytest, otherwise unittest) and `*.test.js` (`node --test`),
  `code.run_tests()` runs them isolated and counts green/red.
- **Localhost** (`aegis/team/live.py`): start command set by hand or detected (package.json `start/dev/serve`, Node/Python
  server, otherwise static `index.html`). The server runs in a temp folder on `127.0.0.1` with a free port (`PORT`),
  rlimits, empty environment, in the [sandbox](#sandbox); after 30 minutes without access the scheduler stops it.
  In projects of an administrator it may use the network, also for `npm install`; in other projects it may only listen on
  its port. Ægis proxies it under
  `/api/team/live/<id>/<expiry>/<signature>/` (signed, 6 h, CSP `sandbox` without `allow-same-origin`, CORS `*` without
  cookies, exception in the origin check). Absolute paths in HTML and in `fetch`/`XMLHttpRequest` are rewritten. Can be
  turned off: setting `team_live_servers`. A project's preview (tiles, case files) uses the same address – with a running
  server including its own API.
- **Auto mode**: `projects.auto_tick()` in the scheduler starts a round (default every 4 h, up to 12 h) when none is
  running and the 15-minute pause is over. Kai picks a work package towards the project's goal. After three failed rounds
  auto mode pauses and Telegram reports it.
- **Questions** (`aegis/team/questions.py`, table `team_questions`): `team_frage` sends "Kai (project "X") asks: …" via
  Telegram; Telegram's reply feature (or the field in Ægis) answers it, and the answer flows into the next round. At most
  five open questions per hour.
- **Work report**: `mission.work_log()` collects all tool calls of the job, `work_summary()` the requester (user,
  colleague or auto mode), colleagues called in with job and result, tools, tests, questions. The case file shows it as a
  panel (`workReportPanel`), the PDF (`aegis/team/pdf_work.py`) with a cover including the profile picture, a team graphic
  with arrows, colleague cards, tool chart, test ring, step list and files by language. The interface renders profile
  pictures as PNG (`PUT /api/team/agents/<id>/bild`, table `team_avatar_png`).
- **Tools**: `projekte` (list, create, task, auto, pin, status), `projekt_arbeiten`, `projekt_server`, `code_tests`,
  `team_frage`. Telegram `/status projekte` lists auto mode, rounds, tests and open questions
  (`progress.register("projekte", …)`).
- **Interface**: `#/projekte` (`views/projekte.js`, `css/projekte.css`), pinned projects on the home page.

## Kai with small local models: real files, rounds, an honest report

Small local models like to claim "file created" without saving anything. Ægis therefore doesn't rely on the claim but on
the project folder (`aegis/team/coder.py`):

- **Code tools always loaded**: locally every model only gets the tools that match the message. For the coding agent the
  "programming" area is always loaded.
- **Files from the answer**: code blocks (```` ```html index.html ````, file name as a comment or as a heading before it,
  unnamed HTML/CSS/JS/Python blocks get a fitting name) and tool calls written as JSON in the text are saved by Ægis
  itself. Excerpts with "…" never overwrite a complete file.
- **Asking again**: if nothing arrives in the folder, Ægis asks up to twice more. If it stays empty, the answer is headed
  "Note from Ægis: … no file created"; a job then ends as an error instead of a success.
- **Rounds without a time budget**: Kai builds, Ægis checks by itself (page too short, viewport/title/CSS missing, linked
  file missing, placeholders, syntax errors, in auto mode also missing tests) and runs existing tests. Only hard defects or
  red tests trigger a review round (at most `MAX_CHECK_ROUNDS` = 5, stop after two rounds without changes). Then a self
  check ("FERTIG" or last fixes), then the report. Setting "coding agent works in rounds" (`team_code_rounds`).
- **Honest report**: the section with the files comes from the real folder, plus "Re-checked by Ægis" (every round with its
  changes, tests run by Ægis). If Kai's report names files or test counts that don't exist, that is noted in the short
  conclusion.
- **Preview**: the built page appears in the case file (at the top, with key figures files/rounds/tests) and as a live
  preview on the card in the case file overview.

## Simpler: one entry point, projects directly, cancel and finish now

- **One entry point**: everything about the AI team is under "AI Team" with the tabs Team · Projects · Case files
  (`teamTabs` in `views/team-parts.js`). Case files and projects no longer appear separately in the sidebar
  (`navigation.py`: `default=False`; old links `#/akten`, `#/projekte` keep working).
- **Create a project directly**: button "New project" at the top of the team page, on Kai's card, in his profile and in
  the job dialog (`newProjectDialog`, optionally with a first task). In the job dialog for Kai you choose a project (or
  none) instead of "how long?".
- **No time budget for coding**: jobs for Kai have `budget_minutes = 0`; progress comes from the rounds
  (`state.progress`), Telegram/status show "working for X min". Only OSINT research has a time budget. Emergency brake:
  `SAFETY_SECONDS` (3 h), each model round at most `ROUND_SECONDS` (30 min).
- **Cancel / finish now** take effect immediately: every model round runs as a cancellable task (`coder.turn`,
  `TeamService._turns`). "Finish now" ends the running round, Ægis writes the report from the project folder and there is a
  case file. "Cancel" ends without a case file. In the chat: `team_auftrag_beenden`.
- **The work really stops** (`TeamService.apply_stop`): cancelling ends the whole job flow (standard check, tools,
  programs, the running model call of the deep research), all sub-jobs for colleagues and pauses a project's auto mode. A
  cancelled job never becomes "done" or "error" afterwards. "Finish now" lets a running standard check finish within at
  most 45 seconds, waits at most 10 minutes for the deep research report and then hands in the case file. On Mac and PC the
  request goes to the server immediately (`POST /api/sync/team-stop`), otherwise via the synced table `team_stops`; until
  the server has applied it, the interface shows "cancelling …". On Telegram `/stop` stops everything (running answer,
  jobs, deep research), `/stopp Vera` only her jobs, a plain "stop" during an answer only that answer. In the chat
  `team_auftrag_beenden` with `auftrag=alle` ends all running jobs.

## Technical notes

- Code: `aegis/team/` (service, mission, intent, telegram, pdf, avatars, presets), API `aegis/routers/team.py`, tools
  `aegis/agent/team_tools.py`, interface `aegis/web/js/views/{start,team,akten,labor,team-parts}.js`,
  `aegis/web/js/avatar.js`, `aegis/web/css/team.css`.
- Tables `team_agents`, `team_tasks`, `team_watches`, `team_akten`, `team_pending` (in `aegis.db`, SQLCipher). Every
  employee gets their own knowledge database "Team · Name" (its own encrypted file).
- Scheduler `TeamService.loop()` (every 20 s or on demand): waiting jobs start once `ready()` (local: a computer with the
  local model is online); flow standard check (OSINT) → deep research (`aegis/localai/research.py`, also via the API with
  `api:provider:model`) → case file. Survives restarts via `status`/`phase` in `team_tasks`.
- Watches: staggered 1, 3, 7, 14, then 30 days; each round takes the next approach from `mission.APPROACHES`; "new" =
  findings whose keys aren't in `team_watches.known`. Follow-up rounds without news stay silent (`quiet_rounds`).
- Conversations with an employee: `conversations.agent_id`; `run_agent` applies the employee's personality, tools, model
  and databases.

## Tests

`tests/test_team.py` (job understanding, employees, the whole flow with a fake model up to the case file and a follow-up
round, Telegram with a voice message, tools) and `node e2e/team.mjs` (screenshots 450–461). Extensions: `tests/test_team_plus.py` and `node e2e/team-plus.mjs`
(screenshots 510–517; Kai builds via `e2e/kai_stub.py` instead of a model). Projects: `tests/test_projects.py` and
`node e2e/projekte.mjs` (screenshots 520–529; Kai and Vera work via `e2e/kai_projekt_stub.py` with the real tools, tests,
the real test server and the real PDF). Weak models: `tests/test_coder.py` and `node e2e/kai_schwach.mjs` (screenshots
530–533; a deliberately bad model from `e2e/kai_schwach_stub.py` only claims, writes code as a code block or JSON text and
invents files in its report). Entry point: `node e2e/team-einstieg.mjs` (screenshots 534–538). Own local model per
employee (instances, renaming, see [Local AI](local-ai.md)): `tests/test_lokal_exemplare.py` and `node e2e/exemplare.mjs`
(screenshots 590–597).

## Sandbox

Programs from a workspace – run by Kai, by the tests or as a test server – run under the same system account as Ægis. The
empty environment alone would not keep them away from the databases and the master key. `aegis/sandbox.py` therefore puts
them into the sandbox of the system. It limits the damage when a manipulated web page or message talks the AI into running
something.

### Linux: Landlock

Needs neither root nor user namespaces, so it also works inside the hardened systemd service and in Docker.

| | |
|---|---|
| Files | System programs and libraries are readable, only the temporary folder is writable. Data folder, credentials, home folders and other processes under `/proc` can't be opened. |
| Network | No TCP connections (Linux 6.7 or newer), plus an empty network namespace where the system allows one. |
| Processes | No signals to other processes (Linux 6.12 or newer), no tracing; a limit on the number of processes. |
| Not covered | Changing the mode of files (`chmod`) and, without a network namespace, UDP. A program can disturb the service that way, but not read or change its data. |

### macOS: Seatbelt

`aegis/sandbox_mac.py` starts programs with `/usr/bin/sandbox-exec` under a profile that forbids everything except:

| | |
|---|---|
| Files | System programs, Homebrew (without its `etc` and `var`), the developer tools and the Python of Ægis are readable, only the temporary folder is writable. Data folder, home folder and other volumes can't be opened. |
| Network | None, not even UDP or the sockets of other programs. |
| Processes and apps | No signals to other processes, no look at their environment. No keychain, clipboard, screen, Apple events, `open` or `launchctl`; a limit on the number of processes. |
| Not covered | macOS has no working limit on memory; only the time limit stops a program that uses too much. |

Apple calls `sandbox-exec` deprecated, and a future macOS could change it. So Ægis tries the sandbox out before the first
program: a small one attempts all of the above. If anything gets through, only administrators may run code (still in the
sandbox); if the sandbox doesn't start at all, their programs run without one, and the log says so.

### Windows: AppContainer

`aegis/sandbox_windows.py` starts programs in an AppContainer, the mechanism behind Store apps and the tabs of Edge. It
needs no administrator rights.

| | |
|---|---|
| Files | Windows, `C:\Program Files` and the folder of the language are readable, only the temporary folder is writable. Data folder, home folder and other drives can't be opened (untested: drives without permissions, such as exFAT). |
| Network | None. Test servers in projects of administrators and `npm install` reach the internet, but neither this computer nor the home network. |
| Processes | Other processes can't be opened or ended, no scheduled tasks, no autostart. A job object limits memory (3 GB) and the number of processes and ends everything together with the program. |
| Not covered | A program can take a picture of the screen and read most settings of the account in the registry, **its environment variables among them** (Ægis keeps none of its keys there). Closing both was tried: without windows neither Python nor Node starts, without the settings PowerShell doesn't. |

Because of the last row the sandbox does not count as complete on Windows: only administrators may run code, but theirs runs
in the container too. As on macOS Ægis tries it out before the first program; if it doesn't start at all, programs run without
one, and the log says so.

What is different inside: Bash (Git) and Go don't run and say so. Node can't read the output of other programs it starts
(an error instead of waiting for ever); `node --test` runs all files in one process. A language outside `C:\Program Files`
gets one lasting entry in the permissions of its folder, so that containers of Ægis may read it. Windows lets nobody
outside connect to a port in a container, so a small helper passes the connections to a test server through.

### Tests on a real system

The workflow **Sandbox** (GitHub → Actions, by hand) runs `tests/test_sandbox*.py` on a real macOS or Windows (there also
with an account without administrator rights): ways out, and whether Python, Node, compilers and the like still work inside.

### Who may run code

Where everything is isolated (Linux 6.12 or newer with Landlock, e.g. Raspberry Pi OS based on Debian 13; macOS if the
trial run holds) everyone who may use the team. Otherwise – Windows or e.g. older Linux – only administrators, who can open
a terminal on the server anyway. For a test server it counts whose project it is. Everybody else gets a message that says why; static
pages work everywhere.
