<p align="center"><img src="aegis/web/img/aegis-orb.svg" width="96" alt="Ægis"></p>
<h1 align="center">Ægis</h1>
<p align="center"><b>Your own AI agent – private, local-first, with a whole team.</b><br>
Knowledge with sources, research, AI co-workers, local models and fine-tuning – on your Mac or PC first, on a server when you need one.</p>

<p align="center">
  <a href="#getting-started">Getting started</a> ·
  <a href="#what-ægis-can-do">Features</a> ·
  <a href="#security">Security</a> ·
  <a href="docs/setup.md">Setup guide</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="#license">License</a>
</p>

<p align="center"><a href="docs/media/tour.mp4"><img src="docs/media/tour.gif" width="820" alt="Feature tour: start page, answers with sources, AI team, research, local AI"></a><br>
<sub>A 26-second preview – <a href="docs/media/tour.mp4">watch the full feature tour (1:17, MP4)</a></sub></p>

> [!NOTE]
> Ægis speaks **German and English**: each account picks its language under *Profile → Language* – the interface, the
> AI's answers, Telegram and PDF reports follow it. By default it follows the browser.

## Why Ægis

- **Yours.** Runs on your own hardware. Every database is AES-256 encrypted, passwords are stored only as Argon2id hashes,
  API keys are encrypted and never shown again.
- **Local-first.** Start with the app on your Mac or Windows PC. No server, no open port. Add a Raspberry Pi or Linux server
  later – only if you want Ægis on your phone, for a team or around the clock.
- **Cloud or offline.** Mistral is the default; OpenAI, Anthropic and any OpenAI-compatible endpoint work too. Or run
  everything with local models through Ollama – in local mode no text leaves the house.
- **One agent, everywhere.** Browser, Mac app, Windows app, phone (installable web app) and Telegram share the same agent,
  the same rights and the same data. Everything the interface can do also works in the chat.

## Getting started

<a href="docs/media/setup.mp4"><img src="docs/media/setup-poster.jpg" width="560" align="right" alt="Setup video: install the app, create the admin account, connect an AI, add a server only when needed"></a>

**Watch the setup video (2:15)** – it shows the real app on a fresh install with the English interface: install, create
the administrator account, the short guide (name, language, AI), ask the first question. The last part shows the optional server.

1. **Install on your computer** – pick one:

   ```bash
   git clone https://github.com/James205-spec/Aegis.git && cd Aegis

   desktop/macos/build.sh --install                       # macOS: builds Ægis.app (own Python inside) → /Applications
   powershell -ExecutionPolicy Bypass -File desktop/windows/build-app.ps1    # Windows: builds Aegis-Setup-<version>.exe
   pip install -r requirements.txt && python -m aegis     # any OS with Python 3.11+: open http://127.0.0.1:8000
   ```

2. **Create the administrator account** on first start.
3. **Connect an AI** under *Settings → Keys & access*: paste a Mistral, OpenAI or
   Anthropic key – or download a local model under *Lab → Local AI* – or choose the **demo mode** to look
   around offline without any key.
4. **Optional: add a server** when you need one (see below).

<br clear="right">

### Do I need a server?

**Not to get started.** The Mac and Windows apps run Ægis entirely on your computer while the app is open. Add a server
when you want:

| You want … | Then … |
|---|---|
| Ægis on your phone, also on the go | install the server and open its address on the phone (add it to the Home Screen) |
| accounts for colleagues or family | the server holds the shared data; everybody signs in there |
| scheduled jobs, Telegram and the AI radar 24/7 | the server keeps running when your computer is off |

On a Raspberry Pi 4/5, Debian or Ubuntu, one script installs everything – service, master key, HTTPS, Tailscale and
automatic updates:

```bash
git clone https://github.com/James205-spec/Aegis.git && cd Aegis
sudo ./deploy/install.sh --tailscale        # or --domain ai.example.com, or no flag for HTTPS in your home network
```

At the end the installer prints the server address and a **one-time transfer code**. Enter both in the app under
*Settings → Server & sync*: your data moves to the server end-to-end encrypted, and
your Mac or PC keeps computing locally and syncs in the background – API keys and settings included.

Docker works too, in one line: `./deploy/docker.sh` creates the keys, starts Ægis and prints a link to a guided first start
(x86-64 and ARM64, [options](docs/setup.md#docker)). All options, the step-by-step guide and the configuration
of every area: **[docs/setup.md](docs/setup.md)**.

## What Ægis can do

### Chat and knowledge
- **Answers with sources.** Admins create knowledge bases and upload PDF, Word, Excel, CSV, text, HTML and images – one by one
  or as ZIP archives that Ægis unpacks safely. Scanned pages go through OCR. Every answer from your knowledge cites `[1]`
  the exact page – in the browser and in Telegram.
- **Search across all knowledge bases:** semantic, keyword or exact phrase, with filters and highlighted hits.
- **Web search with evidence** via DuckDuckGo (no key), Brave, Tavily or your own SearXNG. Web sources are marked as such.
- **A memory you can look at.** Ægis remembers people, places, topics and companies from your conversations, uses them in
  later answers and shows how everything is connected as a [clickable net](docs/knowledge-graph.md).
- **The right knowledge base per person or topic.** Ægis picks the matching database automatically and files what it
  writes for you.
- **Memory and scheduled jobs.** “Remember that I want reports as PDF.” – “Summarize my tasks every Monday at 8.”
- **Data and documents.** Exact spreadsheet analysis (calculated, not guessed), charts in the chat, PDF/Word/Excel/PowerPoint
  files and calendar invites. Ægis can drop finished files straight into an *Ægis* folder on your Mac or PC.
- **Talk to Ægis.** Voxtral transcribes, a reasoning model thinks and uses every tool, Voxtral TTS answers – hands-free
  conversation mode included. Or free and offline: a [local voice](docs/voice.md) reads the answers aloud.
- **Everything works in the chat.** Settings, users, keys, updates, research, the team: 155 tools. Anything that cannot be
  undone needs your “yes” in a new message – checked by the server, not by the language model.

### AI team
- **AI co-workers with a character:** Vera researches, Kai writes code – plus any agents you create from role templates,
  each with its own model (cloud or local), knowledge base, tools and **connectors**.
- **“Ask your team”** – one input field; Ægis hands the job to the right agent. Long jobs keep running when you close
  the window and end with a **case file** (Markdown + designed PDF). “Keep an eye on it” turns a job into a watch.
- **Kai’s projects:** a coding agent with its own workspace, live preview and guard rails for small local models.
- Orders, progress and results also via **Telegram** (`/team`, `/status`, `/stop`).

### Research (OSINT)
- **Company due diligence** from public sources: commercial register (via OpenRegister), managing directors and all
  changes, shareholders, insolvency notices, financial statements – 40+ rules spot shell companies, offshore owners,
  frequent director changes, late filings and implausible figures. Risk score, findings with recommendations,
  relationship graph and a designed **PDF report**.
- **Source cross-check:** name, register number, VAT ID, address, website, staff, revenue and parent company from register,
  LEI, VIES, Wikidata, the website and the map side by side – every mismatch is flagged.
- **Domains and e-mail security**, certificates, look-alike phishing domains, known breaches of a service, sanctions lists
  (EU, UN, OFAC – matched locally), negative press, EU tenders, imprint and website images.
- **Headquarters and any address in 3D** from OpenStreetMap, with aerial and street photos.
- **Person check for business partners** – only with a business reason and documented legitimate interest; every
  statement with source and confidence level. No face recognition, no social networks.
- **Deep research with a local model** and the **AI investigator**: sub-agents follow leads for hours; every finding is
  kept with its quote and source.
- **Case files** collect research, notes, links, photos and documents – including the metadata of almost any photo, video
  or audio format.

<p align="center"><a href="docs/media/clip-research.mp4"><img src="docs/media/clip-research.gif" width="720" alt="Clip: a company check from the name to risk score, owners and leads"></a></p>

<sub>Ægis researches only passively in publicly accessible sources – see <a href="#research-legal-framework">legal framework</a>.</sub>

### Local AI and fine-tuning
- **Hardware scan** for Mac, PC and Pi: which models fit and how fast they run (own page *Hardware check*). Ægis downloads
  and manages models (Ollama).
- **Model folder:** open the models in Explorer/Finder, drop in a `.gguf` file or a safetensors folder and Ægis turns it
  into an Ollama model; the Windows installer downloads and starts Ollama right away.
- **Local mode** for chat, Telegram and everything else – switch by hand or in the chat (“switch to local mode”).
- **A Windows PC with an NVIDIA GPU as the “AI computer”** for every device; or *distribute* each request to whichever
  machine is free. Several copies of a model, a model per AI co-worker, model routing by training data.
- **Fine-tune your own models** on a Mac (MLX) or an NVIDIA PC (CUDA) – LoRA, DoRA or full training, both machines in
  parallel. Live learning curve, before/after evaluation, variant comparison, an **autopilot** that searches settings, and
  **preference training (DPO)**. Ready-made datasets (e.g. research, tool use, safe desktop control), import from
  Hugging Face, stop early and merge.
- A **3D brain** on the start page grows with every training and shows what your local AI has learned.

<p align="center"><a href="docs/media/clip-finetune.mp4"><img src="docs/media/clip-finetune.gif" width="720" alt="Clip: fine-tuning on the office PC with a live learning curve"></a></p>

### Your daily work
- **E-mail** from Apple Mail, Outlook or Thunderbird on your Mac/PC: invoices and tasks extracted, an inbox with search,
  drafts in your style – sent only by you.
- **Tasks** (kanban with assignees and due dates), **scheduled jobs**, “My day” and a daily briefing.
- **Recordings from a Plaud recorder:** Ægis tells your own to-dos, phone calls and meetings apart. To-dos go to the task board, a
  call becomes a call note, a meeting becomes minutes, each point with the quote it rests on. Recordings about the same project come together in one topic,
  with a mind map of your thoughts and next steps, and what was said becomes part of the [knowledge net](docs/knowledge-graph.md#reading-recordings)
  ([details](docs/plaud.md)).
- **WhatsApp agent:** from your *own* exported chats – who you have not heard from in a while, your writing style, drafts
  in your style on request (Ægis never sends). Optional **well-being** self-check, only for yourself.
- **AI radar:** new models from the providers, Hugging Face, GitHub and blogs – checked every minute, pushed to your phone.
- **Costs & usage** per provider, model, area and device, with a monthly budget and alerts.

### Tools and automation
- **Skills and connectors.** A skill editor (inputs, steps, tools, resources, versions, import/export) and 39 connectors –
  Gmail, calendars, GitHub, GitLab, Slack, Teams, Notion, Jira, Linear, Nextcloud, Paperless-ngx, Signal, ntfy and more.
  Credentials live in a **vault the AI can never read**.
- **Desktop access:** Ægis can operate your Mac or PC – but only after you press *Allow* in the chat or in Telegram.
  One tap can start a 15-minute **live session** for the next steps. Terminal, scripts and system shortcuts are always
  blocked.
- **Terminal:** a real shell of the Pi, Mac or PC inside Ægis, every Ægis tool via `run …`, saved SSH servers and
  **server skills** that allow exactly the commands you defined. Admins only, after the password.
- **Wallets with a money lock** enforced in code, and a **trading lab**: paper trading by default with a realistic practice
  market, chain scan, whale radar and parameter search; real trading only after an explicit unlock. Not financial advice –
  most meme coins lose money, and the numbers in the app say so.
- **Public traffic cameras** around an address or for a whole city – official sources only, as a camera wall or slideshow.

<p align="center"><a href="docs/media/clip-desktop.mp4"><img src="docs/media/clip-desktop.gif" width="720" alt="Clip: desktop access with one Allow for a live session, the next step runs without a new card"></a></p>

### Feels like an app – everywhere
- **Start page you design yourself:** widgets, 3D views, charts, color themes, light and dark, big-screen scaling.
- **Glass interface** that switches pages instantly, a sidebar you can collapse, a control center for everything running
  in the background and **search everywhere** (`Ctrl/⌘ K`).
- **Phone:** install from the browser – full screen, tab bar, swipe back, long-press actions, share sheet, badges and push
  notifications (end-to-end encrypted Web Push, no Apple or Google account needed).
- **Mac app** (native Swift shell) and **Windows app** (with the AI computer built in) – the backend only listens on
  127.0.0.1 with a new key at every start.
- **Telegram:** the same agent with the same rights – questions with source links, files, voice messages, team jobs.
- **Updates without CI:** the server follows `main` by itself; Mac and PC fetch the new version from the server or, without
  one, from GitHub and rebuild themselves, with automatic rollback (*Settings → Updates*).

## Screenshots

> All screenshots show the English interface and a fictional company, Northwind Ltd.

| | |
|---|---|
| ![Start page with widgets, 3D brain and the AI team](docs/screenshots/1430-readme-start.png)<br><sub>Start page you design yourself</sub> | ![AI team with mascots and “Ask your team”](docs/screenshots/1432-readme-ask-your-team.png)<br><sub>AI team – “Ask your team”</sub> |
| ![Answer with sources from the knowledge base](docs/screenshots/1431-readme-chat-sources.png)<br><sub>Answers cite the exact page</sub> | ![Company check with risk score and leads](docs/screenshots/1436-tour-company-check.png)<br><sub>Company due diligence</sub> |
| ![AI investigator with sub-agents and findings](docs/screenshots/1438-tour-ai-investigator.png)<br><sub>AI investigator</sub> | ![Headquarters as a 3D model](docs/screenshots/1437-tour-registered-office-3d.png)<br><sub>Headquarters in 3D</sub> |
| ![Local AI: hardware and models](docs/screenshots/1439-tour-local-ai.png)<br><sub>Local AI</sub> | ![Fine-tuning with live learning curve](docs/screenshots/1440-tour-fine-tuning-live.png)<br><sub>Fine-tuning</sub> |
| ![Inbox with drafts](docs/screenshots/1441-tour-inbox.png)<br><sub>E-mail inbox and drafts</sub> | ![Skills and connectors](docs/screenshots/1442-tour-skills-connectors.png)<br><sub>Skills and connectors</sub> |
| ![Terminal inside Ægis](docs/screenshots/1443-tour-terminal.png)<br><sub>Built-in terminal</sub> | ![Costs and usage](docs/screenshots/1446-tour-costs.png)<br><sub>Costs & usage</sub> |
| ![Traffic camera wall](docs/screenshots/1445-tour-camera-wall.png)<br><sub>Public traffic cameras</sub> | ![Trading lab overview](docs/screenshots/1448-tour-trading.png)<br><sub>Trading lab (paper trading by default)</sub> |
| ![WhatsApp contact balance](docs/screenshots/1444-tour-whatsapp.png)<br><sub>WhatsApp agent</sub> | ![AI radar](docs/screenshots/1447-tour-ai-radar.png)<br><sub>AI radar</sub> |

| | | | |
|---|---|---|---|
| ![Phone: start page with tab bar](docs/screenshots/1433-readme-phone-start.png) | ![Phone: AI team](docs/screenshots/1434-readme-phone-team.png) | ![Phone: answer with sources](docs/screenshots/1435-readme-phone-answer.png) | ![Phone: terminal](docs/screenshots/1449-tour-phone-terminal.png) |

More screenshots for every area are in [`docs/screenshots`](docs/screenshots).

## Security

| Topic | Implementation |
|---|---|
| Passwords | Stored only as **Argon2id** hashes. Minimum length 10, lock-out after five failed attempts. Without a login the server accepts only small requests. |
| Databases | **Every** database is an SQLCipher file with **AES-256** (CBC, HMAC-SHA512 per page): the main database and each knowledge base separately, each with its own 256-bit key. |
| Keys | One 256-bit master key (`AEGIS_MASTER_KEY` or `data/master.key`, mode 600); HKDF-SHA256 derives the key of each database. |
| API keys, tokens | Additionally encrypted per field with **AES-256-GCM**; never shown again after saving, never in the log, never sent to the language model. |
| Vault | Connector and wallet credentials are redacted before anything reaches a model. Payments pass a money lock in code; a breach locks the wallet. |
| Sessions | HttpOnly cookie (`SameSite=Lax`); the database holds only the SHA-256 hash of the token. Cross-origin writes are rejected, strict Content Security Policy. |
| Apps | Mac and Windows apps bind the backend to 127.0.0.1 only, with a fresh access key at every start. |
| Programs of the AI team | On Linux (**Landlock**), macOS (**Seatbelt**) and Windows (**AppContainer**) they run in a sandbox: no access to databases, keys or other processes, no network connections. Where the system can't isolate them completely, only administrators may run code. |
| Agent | Tools run with the rights of the requesting account. Web fetches cannot reach the internal network – the address is checked when connecting, not only before. Risky actions need a confirmation in a new message; desktop access needs the *Allow* button. |

> [!IMPORTANT]
> Back up the master key separately from the databases. Without it the data cannot be recovered.

Found a vulnerability? Please report it privately, see [SECURITY.md](SECURITY.md).

## Research: legal framework

Ægis researches **only passively in publicly accessible sources** and follows their terms of use: no port scanning, no
bypassing of access controls, no scraping of sites that forbid it and no profiling of people from circumstantial evidence.

| Principle | Implementation |
|---|---|
| Purpose limitation | Every research needs a purpose (e.g. supplier check, own attack surface); “other” only with a reason. Purpose, person and time are logged. |
| Data minimisation | Personal registration data (RDAP) is discarded. Names of people are matched only locally against the official sanctions lists. From managers and shareholders Ægis keeps only what the commercial register states; of a birth date only the year, for the sanctions match. |
| Traceability | Every statement carries a source with retrieval time; every outgoing request is in the request log (keys never). |
| Storage limitation | Research is deleted after 90 days, case files after 365 days without changes (both adjustable). |
| Person check | Only with a business reason, purpose and confirmed legitimate interest (Art. 6(1)(f) GDPR). Family status and relatives only if a source states them literally. Deliberately not: face recognition, social networks, people-search engines, private address and phone, sensitive data (Art. 9 GDPR), full birth date. |
| Images | The vision model describes images but never identifies people. Reverse image search only lists pages with the **same** photo. |
| Location images | Only stored street photos (Mapillary, Panoramax) and official aerial images – no live or traffic cameras in research, so nobody can be watched. |
| Access | Only permitted roles; everyone sees only their own research, admins see all. |

**Sources:** DNS over HTTPS, RDAP, certificate transparency (crt.sh), the target’s own website, Internet Archive, GLEIF,
VIES, commercial register, federal gazette and insolvency notices (via the OpenRegister API with your own key),
OpenStreetMap, Mapillary and Panoramax, official aerial images of the German states, Wikidata, Have I Been Pwned, GDELT,
the configured search service, and the EU, UN and OFAC sanctions lists.

Findings are indications, not legal advice. Possible sanctions hits are based on name similarity and must be confirmed
manually before any decision.

## Documentation

| | |
|---|---|
| [Setup guide](docs/setup.md) | Install, first start, AI providers, every setting, server and phone |
| [Raspberry Pi and phone](docs/raspberry-pi.md) | Server install, certificate, updates, backup |
| [Mac app](docs/mac-app.md) · [Windows app](docs/windows-app.md) | Desktop apps, files in the Ægis folder |
| [Updates](docs/builds.md) · [Backups](docs/backups.md) · [Health page](docs/health.md) | Server follows `main`, Mac and PC rebuild themselves; encrypted backups with a weekly restore test |
| [AI team](docs/ai-team.md) | Co-workers, case files, Kai’s projects, connectors |
| [Local AI](docs/local-ai.md) · [AI computer](docs/ai-computer.md) · [Fine-tuning](docs/fine-tuning.md) | Models on your own hardware |
| [E-mail](docs/email.md) · [Plaud recordings](docs/plaud.md) · [WhatsApp agent](docs/whatsapp.md) · [Well-being](docs/wellbeing.md) · [AI radar](docs/ai-radar.md) | Daily work |
| [Terminal](docs/terminal.md) · [Desktop access](docs/desktop-access.md) · [Safety override](docs/safety-override.md) · [Trading](docs/trading.md) | Tools |
| [Notifications](docs/notifications.md) · [iPhone widget](docs/iphone-widget.md) · [Knowledge net](docs/knowledge-graph.md) · [Knowledge routing](docs/knowledge-routing.md) · [Knowledge search](docs/knowledge-search.md) · [Citation check](docs/citation-check.md) · [Search training](docs/search-training.md) · [Large displays](docs/large-displays.md) · [Winter look](docs/winter.md) · [Christmas](docs/christmas.md) | More |
| [UI guidelines](docs/ui-guidelines.md) · [UI performance](docs/ui-performance.md) · [Accessibility](docs/accessibility.md) · [Tests](docs/testing.md) | For contributors |

## Development and tests

```bash
pip install -r requirements-dev.txt
python -m pytest -n auto --dist loadfile   # ~1,820 tests: security, roles, RAG, agent, providers, tools, research, team, sync …
node e2e/changed.mjs                  # only the browser flows (Playwright) your change touches; --all for every flow
node e2e/run.mjs                      # the main flow, also as phone app; renders the screenshots
node e2e/record_setup_video.mjs       # records docs/media/setup.mp4 (two real servers, needs ffmpeg)
node e2e/record_tour_video.mjs        # records docs/media/tour.mp4 and tour.gif from the screenshots
node e2e/record_clips.mjs             # records the short clips docs/media/clip-*.mp4/.gif from the running app
deploy/test-install.sh                # installer in a fresh Debian container (needs Docker)
deploy/test-docker.sh                 # one-line Docker install: build, setup code, update, stop
```

There are about 80 browser flows in [`e2e/`](e2e), one per area ([Tests](docs/testing.md)). The tests need no network: all external APIs – AI
providers, Telegram, search services and every research source – are simulated from their documented response formats.

```
aegis/
  app.py, core.py     FastAPI app, security headers, background services, settings
  crypto.py, db.py    master key, HKDF, AES-256-GCM, SQLCipher
  routers/            REST API
  agent/              agent loop, 155 tools, skills, web search, tables, charts, documents
  llm/                providers: Mistral, OpenAI, Anthropic, OpenAI-compatible, Ollama, demo
  rag/                text extraction, OCR, chunking, vector and keyword search
  osint/              research: sources, rules, register, 3D site, AI analysis, reports, case files
  team/               AI co-workers, case files, Kai's code workspace
  finetune/, localai/ fine-tuning (MLX/CUDA) and local models
  tresor/, trading/   vault, connectors, wallets, money lock, trading lab
  web/                interface without build step (HTML, CSS, ES modules), PWA
desktop/              Mac app (Swift) and Windows app (Inno Setup)
deploy/               Raspberry Pi / Linux installer, systemd, Caddy, self-update
tests/, e2e/          pytest and Playwright
```

## License

Ægis is released under the [MIT License](LICENSE). Third-party parts keep their own licenses:

- **Bundled in this repository:** the fonts in [`aegis/assets/fonts`](aegis/assets/fonts) (Inter and IBM Plex under the SIL
  Open Font License, DejaVu under the Bitstream Vera license) and [xterm.js](aegis/web/vendor/xterm/LICENSE) (MIT).
- **Installed from `requirements.txt`:** every package under its own license. Two need attention: `hachoir` (metadata of audio and
  video files) is GPL-2.0, and the ready-made `pillow-heif` wheels (HEIC photos) contain the GPL-2.0 library x265. Anyone who
  passes on a **built app or image** that includes them has to follow the GPL for that package as a whole.
