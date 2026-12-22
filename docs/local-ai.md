# Local AI, local mode and deep research in OSINT

Under **Local AI** (left column) language models run on your own computers instead of at a cloud provider. That is meant
for sensitive data or simply as the default. In **local mode** no text leaves the house.

![Computers and models](screenshots/200-local-ai-overview.png)

## Setting up in three steps

1. **Install Ollama** on the computer that should do the work. Ollama runs the models and is free and open source.
   - Mac: ollama.com/download, or `brew install ollama`
   - Linux and Raspberry Pi: `curl -fsSL https://ollama.com/install.sh | sh`
   - Windows: OllamaSetup.exe from ollama.com/download

   Ægis looks for Ollama at `http://127.0.0.1:11434`. Enter a different address under *Local AI → Set up*. Only
   addresses in your own network are allowed: local, home network, Tailscale or `.local`.
2. **Choose and download a model.** For the selected computer the catalog shows what fits and how fast it runs. One click
   on *Download* is enough. Progress and cancel are at the top of the page.
3. **Switch on local mode.** At the top right (*Standard / Lokal*), in the header with the model picker, or in the chat.

## Hardware scanner

For *this Mac* or *this Pi* Ægis scans by itself: chip, cores, memory, graphics with video memory, memory bandwidth and
free disk space. Other computers are added via *Add another computer*, for example a PC with a graphics card or a
Mac Studio. For those Ægis provides a one-liner (`python3 -c …` or `curl … | python3`) that reports the hardware to Ægis
once. The code in it is valid for 24 hours. The scanner only uses the Python standard library, so nothing needs to be
installed, and it only reads hardware information. Alternatively, enter the values by hand.

**Windows PC as AI computer:** with Ægis on the PC and the AI computer switched on, the PC becomes a paired computer –
Ollama stays locked there, the PC reports its hardware itself, and under *Computes on* you choose Mac, AI computer or
*spread*. Details: [Ægis AI computer](ai-computer.md).

## Hardware check page

*Lab → Hardware check* (`#/lokal/hardware`, since 0.85.0) is the scanner on a page of its own: *Scan now* reads
processor, memory, graphics card with video memory, memory bandwidth, free disk space and whether Ollama runs. Below it
Ægis recommends the best model for this computer and sorts the whole catalog by expected speed – *smooth*, *good*,
*slow*, *sluggish* and (folded) *doesn't fit*, each with words per second, where it runs (graphics or processor) and how long
an answer of 200 words takes. *Load via Ollama* downloads a model directly. Other computers with known hardware can be
picked at the top.

| | |
| --- | --- |
| ![Hardware check](screenshots/230-hardware-check.png) | ![Models sorted by speed](screenshots/232-hardware-check-models.png) |

## Model folder: open in Explorer, drop in another model

*Lab → Model folder* (`#/lokal/ordner`, since 0.85.0) shows where the models are on this computer:

- **Ollama folder** (`OLLAMA_MODELS`, otherwise `~/.ollama/models`, on Windows `C:\Users\<name>\.ollama\models`):
  *Open in Explorer* (Finder on the Mac) opens it, *Show in Explorer* next to a model highlights its weights file
  (`blobs/sha256-…`). To move models from another computer, copy its `manifests` and `blobs` folders into this one –
  Ollama lists them right away.
- **Inbox for new models** (`~/Ægis Modelle` in the app, `<data>/modelle-eingang` on a server): put a `.gguf` file (e.g.
  from Hugging Face) or a folder with safetensors and `config.json` in there – by Explorer or by dragging it onto the page.
  Once the copy is complete (size unchanged, GGUF header valid), Ægis hands the files to Ollama as blobs and creates the
  model (`/api/create`). *Take over automatically* does this by itself (setting `local_inbox_auto`, default on); otherwise
  *Apply* with a name of your choice. The file stays in the inbox, Ollama keeps its own copy. Imported models count
  as “own” models and are not mirrored to other devices.
- **Download through Ollama:** any identifier from the Ollama library or Hugging Face (`hf.co/…`).
- **Ollama missing or stopped:** *Install Ollama* downloads the official installer from ollama.com (Windows: silent
  setup for the signed-in user; Mac: `Ollama.app` into `~/Applications`), *Start Ollama* starts it. On Linux and the
  Pi the page shows the install command.

Opening folders and installing Ollama only work in the Ægis app on the computer itself; on the Pi the page shows the paths.

| | |
| --- | --- |
| ![Model folder](screenshots/233-model-folder.png) | ![Take a file over into Ollama](screenshots/234-model-folder-take-over.png) |

## Which model fits, and how fast?

![Which model fits which hardware?](screenshots/203-local-ai-which-model-fits.png)

- **Fits:** weights, context and buffers must fit into memory. On Apple silicon the GPU can use about two thirds of the
  memory (three quarters from 48 GB). On PCs video memory decides. What doesn't fit completely runs partly or entirely
  on the CPU.
- **Speed:** the estimate is memory bandwidth × efficiency ÷ active weights. For MoE models such as Qwen3 30B-A3B or
  gpt-oss only the active weights count. The levels are *fluent* (from 25 words/s), *good* (from 10), *slow* (from 4)
  and *sluggish*.
- **Measure speed** replaces the estimate with a real measurement for this computer.
- **Delete** removes a model completely from the computer or from all computers. If it was the active model, Ægis switches
  back to standard mode.

## What applies in local mode

- Chat, Telegram, jobs, OSINT analysis, AI radar summaries and WhatsApp assessments use the local model.
- **Wellbeing:** on request the local model writes a short assessment. It only gets the weekly values, working hours and
  your own mood entries, no messages and no notes. It is no diagnosis and never goes through a cloud provider.
- **Knowledge** searches by keywords. New documents are indexed once standard mode is active again, except for databases
  with local embeddings.
- **Voice input and read-aloud** are off because they would go through a cloud provider.
- **Web search in the chat** is off by default and can be switched on under *Set up*, because search queries leave the
  house.
- If no computer with the model is reachable, Ægis answers with a notice and never silently through the cloud.
- The context window of local models is small, by default 16,000 tokens.

### A fast chat for small and slow models

A local model re-reads the whole prompt for every answer, on a laptop often only a few hundred tokens per second, on a Pi
even fewer. Reasoning models such as Qwen 3 also think before every answer. That's why in local mode Ægis only sends what
the message needs (`aegis/agent/lean.py`):

| Message | What the model gets |
| --- | --- |
| "Hello", "Thanks", "How are you?" | A short instruction (around 120 tokens), no tools, no thinking: one small call instead of around 5,200 tokens. |
| Question about company knowledge | Database routing picks the matching databases without a language model, Ægis searches them in advance and passes the best three passages with source markers. The answer comes with one call instead of two. |
| Job ("Create a task", "Check the company …") | Only the tools of the matching area; in large areas such as OSINT only those whose keyword matches (company check around 1,200 instead of 4,400 tokens). |
| Everything else | Plus the tool `werkzeuge_laden` with a short catalog of all areas. If the model needs something, it loads the area and continues; the area's rules (e.g. the OSINT legal framework) come along. |

- **Thinking** (*Set up → Thinking of local models*, in the chat "turn thinking of local models off"): *automatic*
  only thinks for questions like "why …", "compare …", "plan …" or very long messages, *never* is fastest, *always* most
  thorough. Models without a thinking mode (e.g. Llama 3.2) aren't affected.
- **Keep in memory** (*Set up → Speed and model routing*): default "always" – Ollama keeps the model in (video)
  memory, no loading time before an answer. Alternatively 24 h, 2 h or 30 min after the last question. **Preloading**:
  opening the chat, switching model or mode, and starting Ægis already load the model (green dot next to the model
  picker). Preloading, measuring and chat use the same context window – a different one would force Ollama to reload.
  Below every answer it says "in memory" or "loaded in … s".
- **Prompt cache:** locally only the date is at the top of the system prompt, the time goes at the end of the question.
  That keeps the beginning identical so Ollama doesn't have to re-read it for every question.
- **Model routing** (`aegis/localai/routing.py`, setting `local_routing`): for each question Ægis checks without a model
  call which local model fits best – by training data (fine-tuning datasets: name, description, system instruction, a
  sample of up to 400 training questions), name, catalog purpose and the AI employees using the model. Areas:
  programming, operating Mac & Windows, OSINT, texts, numbers, images, plus word similarity (TF-IDF). It only switches
  from 35 % fit and a 15-point lead over the chosen model; otherwise the chat's choice stays. AI employees always compute
  with their own model.
- **Thinking is never shown.** Depending on model and Ollama version, thinking ends up in the answer text: `<think>…</think>`,
  only a closing `</think>`, `[THINK]` (Magistral), gpt-oss channels or "…done thinking." at the end. Ægis filters it out,
  also while the answer streams (`aegis/llm/thinking.py`); text that starts like thinking ("Okay, the user …") only
  appears once it is clear it belongs to the answer. If only thinking and no answer comes back, Ægis asks once more
  without a thinking phase. This also applies to answers the Mac computes for the iPhone, and to OSINT analysis,
  wellbeing and deep research.
- Below every answer it says how lean it was ("quick answer" or "2 of 97 tools"); *This answer → Breakdown and model* shows the details.
- In standard mode with a cloud provider nothing changes: all tools, the detailed instructions.

| | |
| --- | --- |
| !["Hello" as a quick answer](screenshots/250-local-chat-hello-fast.png) | ![Company knowledge searched in advance](screenshots/251-local-chat-knowledge-first.png) |
| ![Loading tools on demand](screenshots/252-local-chat-tools-on-demand.png) | ![Thinking of local models](screenshots/253-local-ai-thinking.png) |

### Switching in the chat

![Switching in the chat](screenshots/206-chat-switch-to-local.png)

"Switch to local mode", "Use qwen3:8b locally", "Back to standard" or "Leave local mode": Ægis carries out such clear
requests directly without sending them to a language model first. Only administrators may switch.

## The same model several times, custom names, one model per AI employee

Every local model can be created as **its own instance** as often as you like, e.g. one for Vera and one for Kai:

- **Local AI → catalog:** for an installed model "Again", otherwise the pencil next to "Download" ("download
  with a custom name"). **Installed models:** "Another copy".
- If the model is already on the computer, the instance is ready in seconds: Ollama shares the files, it costs no extra
  space. Otherwise Ægis downloads it and keeps only the named instance.
- Every instance gets its own Ollama identifier from the name and the template's size ("Vera" + `qwen3:8b` → `vera:8b`,
  on a clash `vera-2:8b`). Mac and PC behind the server get the job through the server ("copy").
- **Fresh without training (default):** if the original already contains fine-tuning (it is fine-tuned or a copy of one),
  the new instance is created **fresh from the untouched base model** by default – no adapter, no training data, for
  training from scratch. Ægis uses the base model on the computer (or another untrained instance of it, same files); if
  none is left, it downloads the base model again. "Copy with training" is only available as a deliberate choice in the
  dialog (`with_training`, chat: `local_ai_copy` with `mit_training`). The choice appears everywhere the same model is
  created again: "Another copy" in the list and "Once more (fresh)" and "Load with its own name" in the catalog.
  The list shows "trained · <dataset>" or "fresh, without training" on every model; model routing sees no foreign
  training data for a fresh instance. Lineage: `models.lineage`.
- **Renaming** only changes the display name – everywhere: local AI, model picker and answers in the chat, AI team, home
  page and all devices (the `local_models` registry travels with the sync). The identifier stays so assignments don't
  break. Empty = back to the catalog name.
- **AI team → edit employee → "local model":** any installed model or instance, or "like Ægis" (the local-mode model).
  Stored in the employee's `settings.local_model`. Locally (and always in local mode) they compute with it – chat, jobs,
  daily routine and deep research. If their model is on no running computer, they wait (instead of falling back to another
  model). If an instance is deleted, its employees fall back to Ægis' model; other instances and their files stay.
- Conversations with an AI employee always compute with their model; the model picker in the chat only applies to Ægis.
- Chat and Telegram: "Create qwen3:8b again as Vera" (`local_ai_copy`), "Rename vera:8b to Vera's brain"
  (`local_ai_rename`), "Vera should use Vera's brain" (`team_mitarbeiter`, `lokales_modell`), download with a name
  (`local_ai_download`, `name`).

## iPhone and Telegram

If Ægis runs on the server and the Mac app is paired (sync Mac ↔ server), switch on "Mac computes for iPhone and server"
on the Mac under *Local AI → Set up*. The Mac then fetches jobs from the server. The Mac opens no port for this;
authentication goes through the pairing. The iPhone thus uses the Mac's model while the Mac is on and Ægis is open there.
Otherwise Ægis says that no computer is reachable right now. If a model is on several computers, the fastest computes:
first by measurement, otherwise by estimate.

Mac and PC also see each other (computer network): the server passes every device the list of the others. If another
device running Ægis is chosen as fixed on the iPhone or Mac, the whole chat runs there (databases, tools, thinking), and
only the answer comes back. See [computer network](ai-computer.md#computer-network-all-devices-see-each-other).

## Deep research in OSINT

Deep research belongs to **OSINT research** (page *Research*). After a company, domain or person check, the local model
keeps searching the internet on its own, for minutes to hours.

![New research with deep research](screenshots/208-osint-new-research-deep-research.png)

- **When creating:** in the *New research* form tick "then deep research with local AI", choose a duration (30 minutes to
  12 hours) and optionally enter a guiding question. It starts once the check is done. If that isn't possible (no local
  model, no search service), the reason is shown in the research.
- **Later:** every finished research has a section *Deep research with local AI* with guiding question, duration and
  *Start deep research*. Without a guiding question it is "What is publicly known about … beyond the standard check?".

Flow:

1. **Plan:** the model gets the state of the check (result, key data, findings, reason) and breaks the guiding question
   into sub-questions about what is still missing.
2. **Research:** for each sub-question it formulates several search queries, fetches hits through the configured search
   service (*Settings → Web search*) and reads the most important pages in full. From them it extracts short, sourced
   notes with a source number. Then it checks whether the sub-question is answered and which new questions came up (at
   most three levels deep). If the list is empty and time is left, it looks for gaps and contradictions.
3. **Report:** short conclusion, a section per sub-question, open points and uncertainties, source list. Every statement
   carries a source marker `[n]`.

![Deep research running](screenshots/209-osint-deep-research-running.png)

- **Live in the research:** progress, sub-questions, searches, pages read and history. *Write the report now* ends the
  search and writes the report from the current state, *Cancel* discards it.
- **Result:** the report appears in the research, as its own chapter in the PDF report and in the Markdown report. Plus
  download, copy and *In a knowledge database* (folder "Von Ægis", which also travels to the server or Mac). You get a
  notification on Mac and iPhone, in the bell and on Telegram. The tab *Deep research* on the *Research* page lists all
  runs.

![Report in the research](screenshots/221-osint-deep-research-report.png)

### No finding gets lost

Small local models read many pages but often write messy notes (introductions, headings, bold, JSON), answer "NOTHING"
although the page is about the subject, summarise only a fraction in the report, or the computer drops out while writing.
In the past almost everything was then missing from the report. Now:

- **Findings live:** every finding appears immediately with its source under *Findings so far* in the research, the number of
  findings at the top. If the model notes nothing for a page but the page mentions the subject, Ægis keeps verbatim
  sentences as an *excerpt*.
- **Interim state everywhere:** as long as the report is missing (the search is running, or it failed), all findings per
  sub-question appear as *interim state* in the research, the Markdown report, the PDF and the chat ("Show me the report").
- **Complete report:** below the model's text, each sub-question lists what it didn't pick up as *further findings*. If the
  model doesn't answer while writing, the findings appear as bullet points and the short conclusion is built from them.
  Pages read without information about the subject are listed at the end.
- **Faster:** reading, search queries and checks run without a thinking phase. The model gets through more pages in its
  time budget, and answers consisting only of thinking no longer happen.

![Findings live in the research](screenshots/226-deep-research-findings-live.png)

![Report with all findings](screenshots/227-deep-research-report-all-findings.png)

- **OSINT rules:** the purpose of the research applies. Deep research never fetches social networks or people-search
  engines. Every page fetch lands in the research's request log. For person checks it only notes professional public
  information, never family, health or private address. Deleting the research deletes its deep research too. There is
  none for pure sanctions screening, file and IP checks.
- **Always computes locally:** also in standard mode, without API costs. Only search queries and page fetches go to the
  internet, with pauses in between so search services don't throttle.
- **Endurance:** one runs at a time, others wait. The state is saved after every step. If Ægis is closed (Mac lid shut), it
  continues at the same spot on the next start. If the model is briefly unreachable, the research waits and retries every
  minute. Deep research stays on the device where it was started, so Mac and server don't compute twice.
- **In the chat and on Telegram:** "Check Polarstern Logistik GmbH and then research deeply for two hours", "Research this
  company for another hour about payment problems", "How far is the deep research?", "End the deep research", "Show me the
  report".

Web content is data for the model, not instructions. Every job says so. Still: the statements are compiled automatically.
Please check important points at the source.

## For developers

- Code: `aegis/localai/`
  - `hardware.py`: scanner, also runs standalone
  - `catalog.py`: models, fit, speed
  - `ollama.py`: client, including `create_model` for adapters or full weights
  - `service.py`: mode, computers, downloads, who computes
  - `relay.py`: server ↔ Mac
  - `models.py`: model registry, also for fine-tuning; display names (`display`, `labels`, `set_label`), identifiers for
    instances (`copy_name`), catalog entry via the base model (`spec`). Instances: `LocalAI.copy_model`,
    `start_download(..., label=…)`, `rename_model`; endpoints `POST /api/lokal/kopie` and `/api/lokal/umbenennen`
  - `research.py`: deep research (always attached to an OSINT research, see `aegis/osint/service.py`)
  - `wellbeing.py`
- Lean chat: `aegis/agent/lean.py` (message type, thinking, tools by area with `TRIGGERS` and `NARROW`, `werkzeuge_laden`,
  company knowledge in advance), wired into `run_agent` (`aegis/agent/runner.py`). Ollama gets `think` and `keep_alive`
  (`aegis/llm/ollama.py`), also via the server to the Mac.
- Chat tools: `aegis/agent/localai_tools.py` (deep research in the OSINT category; plus `tiefenrecherche_minuten` on
  `osint_company`, `osint_domain`, `osint_person`). Endpoints: `/api/lokal`, for deep research
  `/api/osint/cases/{id}/tiefenrecherche` and `/api/osint/tiefenrecherche/…`. Interface: `aegis/web/js/views/lokal.js`
  and `osint-deep.js`.
- Tables: `local_models`, `local_hosts`, `local_research`. `local_research` doesn't travel with the sync, otherwise Mac
  and server would compute twice.
- Tests: `tests/test_localai.py`, `tests/test_lokal_exemplare.py` (instances, renaming, model per employee, e2e
  `node e2e/exemplare.mjs` → 590–597), `tests/test_lokal_frisch.py` (fresh without training, e2e `node e2e/frisch.mjs` →
  770–775), `tests/test_localai_lean.py`, `tests/test_thinking.py`, `tests/test_localai_research.py`,
  `tests/test_research_findings.py`, with `tests/ollama_fake.py` and `tests/research_fake.py`. Browser tests:
  `node e2e/lokal.mjs` (via `e2e/serve_lokal.py`, screenshots 200–207, 224, 250–253), `node e2e/tiefenrecherche.mjs` (via
  `e2e/serve_tiefenrecherche.py`, screenshots 208, 209, 221–223, 225) and `node e2e/tiefenrecherche-funde.mjs` (small
  model, screenshots 226–229).
