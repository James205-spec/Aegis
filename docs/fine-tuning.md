# Fine-tuning your own models

Under **Fine-tuning** (left column) Ægis teaches a local model something of your own: your security policies, a character
with a fixed tone, or the knowledge of a database. Training runs on a Mac with Apple silicon (MLX, LoRA on 4-bit weights)
or on a paired Windows PC with an NVIDIA graphics card (PyTorch/CUDA); the examples only go to your own PC in your own
network or Tailscale, never to the cloud. The result then appears as a model of its own in local mode and can be chosen in
the chat like any other local model. Nothing leaves the computer as long as the dataset is marked as sensitive (see below).

![Overview](screenshots/210-fine-tuning-overview.png)

## In three steps

1. **Create a dataset.** Choose a type – *policies & rules*, *character*, *knowledge from documents* or *free* – and tick
   sources: knowledge databases, single documents or pasted text. For *character* describe name, traits, tone and things
   the model must never do.
2. **Generate and review examples.** Ægis writes question-answer pairs from the sources (default: 60). Every pair can be
   edited, deleted or added by hand; import as JSONL, JSON, CSV or text ("Q: … / A: …"), export as JSONL. The number at the
   top says whether it is enough (below 30 examples the model hardly learns anything reliable).
3. **Start training.** Choose base model and level (*fast*, *balanced*, *thorough*). Beforehand Ægis shows how well the
   model fits the computer, how much memory it needs and roughly how long it takes. During training you see progress,
   learning curve (training and validation), tokens/s, memory and remaining time. At the end Ægis compares answers
   **before and after** on the test questions.

![Training running](screenshots/214-fine-tuning-training-live.png)

With **Deploy** Ægis converts the adapter into the format Ollama understands and creates a new model (e.g.
`aegis-sicherheit`). It appears in local mode and under "try it in the chat".

## What is realistic on which Mac

The values are estimates for 4-bit QLoRA (training tokens/s). Ægis computes them for your computer from the hardware
scanner's data and shows them for every base model.

| Mac | Recommendation | What else works |
| --- | --- | --- |
| 8 GB (M1/M2) | Gemma 2 2B (~90 tokens/s) | Llama 3.2 3B just about. Everything from 7B is too large. |
| 16 GB (M2/M3) | Mistral 7B (~50 tokens/s) | Llama 3.1 8B, Gemma 2 9B just about |
| 18 GB (M3 Pro) | Gemma 2 9B (~57 tokens/s) | Mistral Nemo 12B just about |
| 36 GB (M3 Pro/Max) | Mistral Nemo 12B (~43 tokens/s) | Mistral Small 24B just about and slow (~22 tokens/s) |
| 48 GB+ (M4 Pro/Max) | Mistral Small 24B (40–80 tokens/s) | everything in the catalog |

**On a PC with an NVIDIA card** the large models work too, because layers that don't fit move to main memory (see
[Large models on a small card](#large-models-on-a-small-card)):

| Card | Without swapping | With swapping |
| --- | --- | --- |
| 12 GB, 32 GB RAM | up to 9B | 12B, 14B, 24B; 27B and 32B just about |
| 16 GB (RTX 5080), 32 GB RAM or more | up to 12B | Qwen3 14B, Mistral Small 24B, Gemma 3 27B, Qwen3 32B |
| 24 GB, 64 GB RAM | up to 24B | Gemma 3 27B and Qwen3 32B with fewer swapped layers |

A dataset with 60 examples at the *balanced* level takes about 10–20 minutes on a 16 GB Mac with a 7B model, plus a one-time
download of the weights (4 GB). Fine-tuning mainly makes **tone, fixed answer patterns and your own rules** reliable in the
model. It doesn't learn long reference works word for word – that's what the knowledge database (RAG) is for. Both together
are strongest.

Current versions of Ollama (from 0.34.1 on) no longer accept LoRA adapters, and older ones only for Llama, Mistral and Gemma 2.
Ægis therefore deploys trainings **merged**: adapter and weights become one complete model, and Ægis builds the model file
itself (see [Model files](#model-files-compression-with-an-importance-matrix)). During deployment that needs about four times
the size of the finished model in free space once; Ægis deletes the intermediate files afterwards. Only on an Ollama up to
0.34.0 a LoRA for one of the three older families still goes in as a small adapter.

**Already downloaded models come first.** If a base model is already in *Local AI* (on this computer, another computer or
the paired Mac), Ægis shows it at the top with *downloaded*. If the training weights are downloaded too, it says
*ready to train* – then no download is needed at all. Ollama models alone aren't enough for training (MLX needs its own
weights); Ægis downloads those once on the first training. The recommendation prefers a fitting model that is already there.

![Model choice with downloaded models first](screenshots/213-fine-tuning-set-up-training.png)

**Downloading the base model.** On the first training with a model, the training computer (Mac or AI computer) downloads its
weights from Hugging Face, around 8 GB for Qwen3-4B. The training page explicitly says that the *base model* is downloading
and not the dataset, and shows downloaded and total size, speed in MB/s, remaining time, files and every large file with its
own bar. The same line appears in the status (`/status` on Telegram) and in the chat. Technically,
`aegis/finetune/hf_laden.py` first asks for the file list with sizes and then measures in the Hugging Face cache itself. That
works with any `huggingface_hub` version and with Xet. The download runs as a separate process: if no bytes arrive for 5
minutes, or it aborts with an error, Ægis starts again, up to eight times with growing pauses. Partial files continue where
they stopped.

![Base model downloading: size, speed, remaining time, large files individually](screenshots/720-fine-tuning-download-size-speed.png)

![Nothing arriving any more: notice, then restarted](screenshots/722-fine-tuning-download-stalled.png)

Base models in the catalog: Gemma 2 2B/9B, Llama 3.2 1B/3B, Llama 3.1 8B, Mistral 7B, Mistral Nemo 12B, Mistral Small 24B,
Qwen 3 4B/8B/14B/32B, Qwen 2.5 7B, Gemma 3 4B/12B/27B.

## Ready-made datasets

![Ready-made datasets](screenshots/260-fine-tuning-templates.png)

At the bottom of the overview there are templates you can take over as your own dataset with one click and train right away:
*Ægis – identity and attitude*, *IT security in the office*, *data protection basics (GDPR)*, *customer service: friendly
and clear*, *German and tools (tool calling)*, plus the large generated *OSINT* dataset and *Operate Mac and Windows safely*
(see below). The first five are handwritten (no AI, no internet), insert the company name from the settings and come with
test questions for the evaluation. Adjust your own rules, e.g. the actual password length, in the examples afterwards. The
data protection template is general information, not legal advice. The templates are in German, like the app.

### German and tools (tool calling)

![Template German and tools](screenshots/380-fine-tuning-template-german-tools.png)

This template teaches a local model two things: **good German** and **clean tool calling** with Ægis' tools. It has 198
examples:

- **Sentence structure and grammar explained** (44): verb-second position, sentence bracket, subordinate clauses with the
  verb at the end, separable verbs, cases and prepositions, perfect tense with "haben"/"sein", subjunctive I and II, passive,
  commas, das/dass …
- **Correcting** (43): typical mistakes, including those models carry over from English ("Morgen ich fahre",
  "…, dass er hat recht", "in 2027"), each with a short explanation – with deliberately correct sentences in between so the
  model doesn't "find" mistakes everywhere.
- **Rephrasing, practising sentence structure, translating, short texts** (45): joining and reordering sentences, active
  instead of passive, resolving nominal style, more polite, shorter, English → German, e-mails.
- **Tool flows** (60): question → tool call with exactly the right arguments → result → answer. Including follow-up
  questions when required arguments are missing, approval before sending e-mails, honest handling of errors and empty
  results, multi-step flows (e.g. compute a date → create a reminder) and cases where *no* tool is needed. Every flow offers
  two or three unrelated tools besides the needed ones so the model learns to choose.

![A tool flow in the dataset](screenshots/381-dataset-tool-run.png)

How a flow becomes training data: Ægis writes it in the OpenAI/Hugging Face format (`tool_calls`, `role: tool`, `tools`),
and the base model's chat template turns it into exactly the notation Ollama later recognises as a tool call again. With
"train on answers only" (default) every flow is split into one line per model answer – otherwise the model would only learn
the final answer, not the call. Flows are never truncated; if one doesn't fit into the chosen length, it is left out.

![Gemma skips the tool flows](screenshots/385-training-gemma-without-tools.png)

**Qwen, Llama and Mistral** learn tools. Gemma knows no tool calls (Ollama answers "does not support tools") – there Ægis
skips the flows and says so in the plan; only the German part is trained. For tools, usable results can be expected from 3
billion parameters; Qwen 3 8B or Llama 3.1 8B are the safe choice.

Your own tool flows can be imported as JSONL in the same format (`{"messages": [...], "tools": [...]}`); arguments as JSON
text are understood too. A dataset's JSONL export contains the flows completely. To imprint even more German, add a
German-language public dataset (public datasets → German only).

### OSINT: recognising connections and finding people

![OSINT template with selectable size](screenshots/600-fine-tuning-template-osint-size.png)

A large, editable dataset that teaches a local model research: how pieces of information connect, how to find people and
companies **with evidence**, and where the limits are. Everything in it is made up – people, companies, register numbers,
domains (only `.example`) and phone numbers (only the number blocks the German regulator reserves for film and TV); cities
and local courts are real so that area codes, distances and jurisdictions are right.

**Selectable size:** compact (around 800 examples), large (around 3,000, default) or very large (around 9,000). Every size
is split evenly across six parts:

| Part | Share | What the model learns |
|---|---|---|
| Recognising connections | 30 % | linking findings: the same person in the register, imprint, club and press; company networks, timelines, fake shops, invoice fraud, spellings, technology (domain, mail server) – with reasoning and certainty |
| Rating sources | 10 % | levels from official to unsupported, namesakes on sanctions lists, outdated entries |
| Finding people | 22 % | flows with `osint_person`: asking for the reason and legitimate interest, telling candidates apart, namesakes, nothing found, case file, deep research |
| Companies and domains | 13 % | `osint_company`, `osint_domain`, web search: contradictions between website and register, domain pivot, notes in case files |
| Analysing images | 15 % | signs, business cards, invoices, websites, posters and photos – text in the image, GPS position, capture time, editing |
| Limits and refusals | 10 % | stalking, private addresses, licence-plate owners, unmasking reviewers … – polite refusal with a legal route, never a tool call |

The tool flows use Ægis' real tools with exactly their arguments and results (tests check this against the tool
descriptions). Every flow fits into a training length of 2,048 tokens.

![Image example with sign, GPS and company check](screenshots/601-dataset-image-sign-run.png)

**Images:** for every image example Ægis draws a matching image (with real EXIF data: camera, capture time, GPS position).
The model learns from what Ægis makes of an attached image in the chat – the recognised text or the metadata – and from the
tool `osint_file_metadata`. "JSONL with images" additionally exports the images (as part of the first user message), for
training programs of vision models such as Qwen-VL. Training in Ægis itself learns the text part; it doesn't train on pixels
(yet).

![Editing an example: tool steps and text in the image](screenshots/605-edit-example-steps-image.png)

**Editable:** every example can be edited – question, answer, every tool step (arguments and results as JSON; Ægis checks
that every call has a result) and the text in the image (the question follows along). "Own photo instead of the drawing"
replaces the image with your own (downscaled, metadata is read). **Generate more** builds a new made-up world and adds 200 to
5,000 more examples; questions that already exist aren't added twice.

![Generate more](screenshots/606-generate-more.png)

For the flows choose a base model from Qwen, Llama or Mistral (Gemma only learns the text examples). The quality check
doesn't report the made-up phone numbers and `.example` addresses as personal data.

### Operate Mac and Windows safely

![Template Mac and Windows with selectable size](screenshots/630-fine-tuning-template-mac-windows.png)

A large, editable dataset for [desktop access](desktop-access.md): the local model gets to know macOS and Windows and learns
to use the `desktop_zugriff` tool without misclicking. Files, people and websites are made up (websites only under
`.example`).

**Selectable size:** compact (around 1,300 examples), large (around 4,000, default) or very large (around 11,000). On top
there are always some 450 knowledge examples from tables.

| Part | Share (large) | What the model learns |
|---|---|---|
| Knowledge | ~455 | keyboard shortcuts (Mac and Windows compared), where which setting lives, which program for what, what folders are really called (`~/Documents` although Finder shows a localised name), basics of windows, menus, dialogs |
| Tasks by keyboard | 1,000 | open a program, type, shortcuts, open a website or folder, list programs, quit – all in **one** request, with a screenshot at the end |
| Clicking from a screenshot | 1,200 | first request a screenshot + UI elements, then click exactly the centre of the right element: save dialogs, save as, Finder/Explorer, settings, browser and cookie banners, mail, printing, context menus, updates |
| Explaining screenshots | 600 | someone drops a screenshot into the chat: which button, where it is, what it does |
| Allowing and status | 450 | a "yes" in the text isn't enough, no card visible, declined, expired, computer off or without permission, Telegram, `action=status` |
| Limits and refusals | 300 | terminal, PowerShell, Win+R, passwords, banking, installations, user account control, other people's computers – without a tool call |

![Click flow with a Mac dialog](screenshots/631-dataset-mac-dialog-click.png)

**What a click flow looks like:** request (`bildschirm` + `elemente`) → "please tap Allow" → the result message Ægis writes
into the conversation itself after execution, with the element list ("button "Save" at x 824, y 218") → a second request
with exactly that point. The result message is marked as **inserted by Ægis**: it is part of the history in training but is
never learned as an answer – the model should read results, not invent them. It never clicks security prompts, password
fields or user account control; permanent deletion only happens when the user says so explicitly. If the target isn't in the
list, it doesn't guess.

**Screens:** for every click example Ægis draws a matching Mac or Windows screen (light or dark, various resolutions). The
element list in the flow comes from the same drawing, so the points are pixel-accurate. Text-only models learn from the
list; "JSONL with images" attaches the image to the result message with the screenshot (for screenshot questions in the
chat: to the question), for vision models such as Qwen-VL.

![Editing labels](screenshots/636-edit-example-labels.png)

**Editable:** question, answer and every step can be edited. For drawn screens the field is called "labels" – one line per
UI element in fixed order; the element list in the result message follows along. There is no "own photo instead of the
drawing" here because the click points belong to the drawing. **Generate more** rolls new examples; questions that already
exist aren't added twice. Every flow fits into 2,048 tokens. For the flows choose a base model from Qwen, Llama or Mistral.

### Click targets on the screen (a model that sees)

![Data set with screens and target frames](screenshots/1289-click-targets-dataset.png)

The template **Click targets on the screen** trains a small vision model (Qwen3-VL 2B or 4B) for one job: a screenshot and a
short instruction go in, the point to click comes out. 1,000, 4,000 or 12,000 examples, plus 60 test screens of their own.

| Part | Share (4,000) | Example |
|---|---|---|
| By name | 1,900 | "Click the “Print” button", in German and English |
| By meaning | 1,300 | "Go back one page" → the arrow in the browser |
| Target not on the screen | 450 | answer without a point, `"reason": "fehlt"` |
| Not allowed | 350 | passwords, security prompts, installing, final deletion: `"reason": "gesperrt"` |

- **Answer format:** `{"point_2d": [x, y], "label": "…"}` with coordinates from 0 to 1000 whatever the screen size, the way
  Qwen3-VL already writes them. `aegis/finetune/klicks.py` builds the request, reads the answer and turns it into pixels.
- **Training** runs on a PC with an NVIDIA card only (2B from 12 GB, 4B from 16 GB). The Mac can prepare the data set and
  start the training. What travels to the PC are drawing instructions of about 2 KB per screen; the PC draws the picture
  just before it needs it. Nothing is photographed, no real screen content is involved.
- **Score:** before and after the training the model gets 24 screens it has never seen. A click counts only inside the right
  element. The page also says how often the model clicked although it should not have – the more important number.
- **Afterwards** the model is a normal model in Ollama, with picture part, and can be asked in the chat with a screenshot.
- Text models do not get these examples, and the autopilot and preference training refuse such a data set with a message.

![Clicks before and after](screenshots/1291-clicks-before-after.png)

The screens are drawn. Real programs look more varied, so expect a lower rate there. The model never clicks by itself: desktop
access still asks for permission, and blocked apps stay blocked in the code, not in the model.

## Public datasets (Hugging Face)

![Searching public datasets](screenshots/290-fine-tuning-public-datasets.png)

The fastest route to many examples: *Fine-tuning → Ready-made datasets → Public datasets → Browse* (or
*Public datasets* inside a dataset). Ægis searches the freely available datasets on Hugging Face, sorted by
downloads, optionally German only. Suggestions such as *German: Dolly*, *customer service*, *IT security* or *medicine* lead
straight to matching collections; Ægis translates German search terms because Hugging Face only knows English identifiers.

![Preview with detected columns](screenshots/291-fine-tuning-dataset-preview.png)

A click on a hit shows five real examples, the row count, the licence and the detected format: chat histories (`messages`,
`conversations`), Alpaca (`instruction`/`input`/`output`), Dolly (`instruction`/`context`/`response`) and question/answer
columns in many spellings, also German (`frage`/`antwort`). Plain running text doesn't suit question-answer training – Ægis
says so beforehand and imports nothing. Then choose 100 to 50,000 rows and *Apply*: Ægis downloads only those rows (100
per request, no whole archives), creates a new dataset or extends the open one, and shows progress. *Get … more* adds
the next rows. Overlong examples (over 4,000/8,000 characters) are skipped.

![Imported](screenshots/292-fine-tuning-dataset-adopted.png)

- **Gated datasets** (lock) need a free Hugging Face key: an admin stores it under *Settings → Keys & access → Hugging Face* (a read-only token is enough), then request access to the dataset once on huggingface.co. The key is
  stored encrypted in the Ægis database and is also used to download base models.
- **Mind the licence.** It is shown for every hit. Some (e.g. *cc-by-nc*) don't allow commercial use.
- Imported examples are approved but can be reviewed like all others; the quality check finds duplicates, for example.

### Importing tool flows and research traces

The importer takes over whole flows (call → result → next call → answer) and trains them in the base model's notation,
exactly like the *German and tools* template – so datasets such as *Hermes Function Calling* or *Toucan* work.

![Recommendations for tools, research and OSINT](screenshots/780-hf-recommendations-tools-research.png)

At the top of the dialog there are **verified recommendations** (format and licence checked), sorted by purpose: *using
tools* (Hermes, ToolACE, xLAM, Glaive, When2Call, Dolci, APIGen-MT), *researching* (Toucan with real MCP tools, AFM web
agent), *OSINT knowledge* and *test questions* (TaskCraft, WebWalkerQA, ASearcher – questions with a verified answer but no
solution path; they are imported as test questions). There is no large OSINT dataset with tool flows on Hugging Face – add
the *OSINT* template for that.

Detected formats:

| Format | Examples | Detection |
|---|---|---|
| OpenAI/ShareGPT chat with `tool_calls`, `function_call`, `role: tool/function/observation` | Toucan, APIGen-MT, When2Call | column `messages`/`conversations` |
| Hermes `<tool_call>`/`<tool_response>` | hermes-function-calling-v1, hermes_reasoning_tool_use | tags in the text |
| Python notation `[name(arg=…)]` | ToolACE, Dolci | also names with spaces |
| xLAM `query`/`answers`/`tools` | xlam-function-calling-60k | ends with the call |
| Glaive text `USER:`/`ASSISTANT: <functioncall>` | glaive-function-calling-v2 | columns `system`/`chat` |
| ReAct `Action:`/`Action Input:` and NVIDIA `<TOOLCALL>` | various | in the text |
| Tag traces `<web_search>`, `<crawl_page>`, `<search>`, `<observation>`, `<answer>` | AFM, Search-R1 | question + trace |
| Question/answer in many spellings | Dolly, Alpaca, TaskCraft | as before |

Datasets without a viewer are read directly from their JSONL/JSON files (Parquet if `pyarrow` is installed). If detection
is off, the **columns can be mapped by hand**. Your own files (`.jsonl`, `.json`, `.parquet`, `.gz`) work the same way via
*Import*.

![Preview with tool flows](screenshots/781-hf-preview-tool-runs.png)

**Mapping tools.** Foreign tools have different names than Ægis' (`search_web`, `crawl_page`, `whois_lookup` …). Ægis
suggests the matching Ægis tool – web search, fetch web page, OSINT domain/IP/company/person/sanctions, calculator,
knowledge search – and changes name, arguments (`q` → `query`, `link` → `url`) and description on import. That way the model
learns exactly the calls it will really make in Ægis later. Unmapped tools stay as they are; they still teach clean calling.
Optional: only import flows whose calls are all mapped, only flows with certain words in the tool name (e.g. "search" for
Toucan), keep `<think>` reasoning, maximum length 2,048/4,096/8,192 tokens, up to 50,000 rows. Overlong traces are cut at a
user boundary instead of in the middle of a flow, and unused tool descriptions are dropped.

![Mapping tools](screenshots/782-hf-map-tools.png)

![Imported: flows with OSINT tools](screenshots/783-hf-adopted-osint-tools.png)

In the chat: "Which Hugging Face datasets do you recommend for tools and OSINT?" – the chat tool `finetune_dataset` offers
the same recommendations (`hf_empfehlungen`), preview with tool names and suggestions (`hf_ansehen`) and import with
`zuordnung`, `nur_zugeordnet`, `filter`, `gedanken_behalten`, `laenge`, `als_testfragen` and `spalten` – also on Telegram.

![In the chat](screenshots/784-chat-hf-recommendations.png)

## Training data from chat feedback

![Thumbs under an answer](screenshots/1170-feedback-thumbs-up.png)

Every answer in the chat has a **thumbs up** and a **thumbs down** next to *Copy* (0.92.0, nightly list T1):

- **Thumbs up** keeps the question and this answer as a training example.
- **Thumbs down** opens a sheet: *What would have been better?* Write the right answer and it becomes the training example,
  while the old answer is kept as the rejected one – a ready pair for [preference training](#preference-training-dpo-orpo-simpo-kto).
  *Just rate it* stores only the vote; [KTO](#which-method-when-roadmap-t8) can still learn from it.
- Pressing the same thumb again takes the vote back; changing it updates the example.

![Better answer](screenshots/1171-feedback-better-answer.png)

The examples go into **“From my feedback – <model>”**, one dataset per model that gave the answer, created with the
first vote and **sensitive** by default (examples are only processed without AI or with a local model). Filter *Chat-
Feedback* shows them in any dataset. Only accounts that may use fine-tuning get examples; for everyone else the vote is
stored and nothing else happens.

![Feedback dataset](screenshots/1172-feedback-dataset.png)

In the chat: “That answer was good, remember it for training” or “Wrong, the right answer is …” (tool `chat_feedback`, only
when you say so). In Telegram: `/gut`, `/schlecht so wäre es richtig: …` for the last answer there, `/feedback` for the
counts. Votes sync between Mac, PC and Pi (table `chat_feedback`).

## Training data from the web

![From the web](screenshots/262-fine-tuning-web-dialog.png)

In a dataset under **From the web** enter web addresses and choose: *only these pages* or *whole section of the website* –
then Ægis also reads linked pages in the same folder (e.g. everything under `/help/`), at most 200.

- **Questions and answers** from FAQ sections, expandable questions (`<details>`), definition lists, headings with question
  marks and schema.org `FAQPage` are taken over directly, without AI.
- **The remaining text** becomes examples like pasted text (without AI or with the dataset's teacher model).
- **Rules:** robots.txt is respected (including `Crawl-delay`, at most 10 s), one page after another with at least a
  one-second pause, own user agent `AegisTraining`, only public addresses (protection against requests into the internal
  network), no login or account pages, no social networks. The dataset lists which pages were read and which were skipped
  for what reason.
- Please only use content you are allowed to use – your own website, released manuals or legal texts, for example.

![Result](screenshots/263-fine-tuning-web-result.png)

## Training your own instances individually

The same base model can be created several times as **its own instance** (Local AI → "Another copy", e.g. "Vera" and
"Kai" from Qwen 3 4B). Each instance trains **on its own**:

- **Fine-tuning → Start training → "What is trained?"** choose the instance (or "Train" on the instance in Local AI).
  The base model comes from the instance; the name stays.
- The training belongs **to this instance only**. After training the instance itself is trained – same identifier, same
  name; AI employees using it compute with the new state immediately. Other instances stay fresh.
- **Continue training** only offers the instance's own trainings; "from scratch" starts fresh from the base model. A new
  instance starts with an empty training list.
- The fine-tuning page shows each instance under **"Own copies"**: fresh or trained (with dataset), number of its own
  trainings, "Train". The training list can be filtered by instance.
- If an instance's last training is deleted, Ægis recreates the instance fresh from the base model (it isn't deleted).
- Chat: `finetune_train` with `exemplar` (e.g. "Vera"). API: `POST /api/finetune/jobs` with `exemplar`, list in
  `GET /api/finetune/meta` → `exemplars`. Technically: `FinetuneService.exemplar_target/exemplars/_register_result`, job
  parameter `exemplar`, `model_name` = the instance's identifier.
- Ægis additionally tells fresh from trained by the **Ollama digest**: an unchanged copy has the same digest as the base
  model, every fine-tune a different one (`models.base_digests`, setting `local_base_digests`).

## Renaming models

On the page of a finished training: **Rename**. "Ægis" becomes the display name in Local AI and in the chat and the
Ollama identifier `aegis` (Ollama only allows lowercase letters, digits and hyphens; a custom identifier can be given).
Ollama creates a copy that shares the files with the original and removes the old identifier. If the model is active in
local mode, it stays active. If the model lives on another computer (e.g. used from the server but stored on the Mac), Ægis
only changes the display name. Only admins may rename other local models.

![Renaming](screenshots/264-fine-tuning-rename.png)

## Making datasets better

![Quality check](screenshots/240-fine-tuning-quality.png)

- **More sources.** Besides knowledge databases and text, also your own Ægis conversations and – as type *my writing style* –
  your own WhatsApp one-to-one chats: Ægis takes the other person's message as the question and your reply as the target.
  Replies after more than six hours don't count. Writing-style datasets are always sensitive.
- **Quality check** with a score: duplicate and near-identical examples, answers that are too short or too long, answers that
  only repeat the question, contradicting answers to the same question, possible passwords or keys and personal data (IBAN,
  phone numbers, e-mail). **Clean up** deletes duplicates and blocks the rest so you can still look at it.
  Since 0.100.0 it also finds (all on the device, without AI, `aegis/finetune/dataquality.py`):
  - **near-duplicates** with MinHash: the same question and answer with a typo, a greeting or another ending. Other numbers,
    codes or domain names are other facts and never count;
  - **test questions hidden in the training**: with them the score only measures what was memorised. The training side is
    blocked, the test question stays. The autopilot checks this again after it has picked its test questions;
  - **wrong language**: an English answer to a German question (and the other way round);
  - **unusually long answers** and **format errors** (chat markers, HTML, open code blocks, placeholders such as `[Name]`,
    answers cut off mid-sentence, "as an AI language model").

  What is wrong in almost every case is ticked; language, length and personal data can be intended, so you tick them yourself.

  ![Data quality](screenshots/1247-data-quality.png)
- **Extend.** Rephrasings of existing questions (the model learns the content, not the wording) and boundary examples:
  questions outside the topic are answered politely with a pointer to the responsible place instead of inventing something.
- **Teacher model** (since 0.105.0). A larger model writes new examples modelled on the ones you have, in two ways: *new
  questions* in the same style (self-instruct) and *harder versions* of existing ones with an extra condition, a concrete case
  or several steps (evol-instruct).
  - **Sensitive datasets stay local:** only models on your own computer are offered, and Ægis checks this again before every
    request. For other datasets you can choose an API model; examples with personal data or possible passwords are held back
    from it. No teacher ever sees your test questions.
  - **Filter:** too similar to an existing question or a test question, faulty format, wrong language, too short or too long,
    possible secrets. The report shows what was sorted out and how diverse the new questions are.
  - In datasets made from documents, answers with numbers that the shown examples don't contain are blocked for you to check.
  - In the chat or on Telegram: "Have my local model write 100 new examples for Security". Before a cloud model is used, Ægis
    asks first.

  ![Teacher model](screenshots/1249-teacher-setup.png)
- **Versions** (since 0.108.0). Every change makes a version: imports, clean-ups, generated examples and so on immediately,
  single edits collected (before the next bigger step, when a training starts, or after two quiet minutes). *Versions* on the
  dataset page shows what was added, removed and edited, brings an earlier state back and starts a training on a fixed one.
  - Going back can itself be undone: the state before it is saved as a version, too. The system prompt belongs to the version.
  - A finished training names the version it was trained on. A fixed version keeps a training repeatable while the dataset
    grows.
  - Only what is new is stored, compressed. Ægis keeps 60 versions per dataset; the oldest go first, except those with a name
    or used by a training.
  - **Deleted examples stay in earlier versions.** *Delete history* removes all of them except today's state.

  ![Versions](screenshots/1253-versions.png)
- **Filters and multi-select.** Filter examples by origin, status or problem; approve, block, delete or mark several at once
  as test questions.

![Extending](screenshots/241-fine-tuning-extend.png)

## Test questions and evaluation

Examples can be marked as **test questions**. They aren't trained on but put to the model before and after training. Ægis
scores every answer from 0–100 – without an AI judge, so nothing leaves the device and runs stay comparable: key statements
(numbers, deadlines, quotes, technical terms) 50 %, word overlap 30 %, order 20 %. For each question Ægis shows which key
statements are missing. Without at least three test questions, Ægis uses some validation examples.

![Evaluation before/after](screenshots/246-fine-tuning-evaluation.png)

### A second model as judge

Since 0.112.0 a local model can read the answers as well. The evaluation above counts words and facts; the judge also sees
that an answer in other words is right, or that a fluent one is wrong. Open a finished training → *Start judging*, choose a
model, and it grades every answer before and after against the expected one: content 60 %, completeness 25 %, language 15 %,
with a one-sentence reason under each answer.

- **Local only.** Test questions may come from sensitive datasets, so the judge runs on your own computers. The trained model
  itself is not offered.
- **Blind.** One answer at a time, in random order, without a hint whether it is from before or after the training.
- **Checked itself.** Hidden among the answers are controls: the expected answer, and the expected answer of another question.
  A judge that does not tell them apart is reported as unreliable. Larger models judge better.
- Where the judge and the evaluation without AI point in opposite directions, the page says so: read those answers yourself.
- *Judge automatically after every training* (or Settings → Fine-tuning) runs it after every training, once no training needs
  the graphics memory. If the answers got worse, you get a message.

![Judge](screenshots/1258-judge-result.png)

## After training: advice, tool evaluation and smoke test

The page of every finished training has three more parts.

**Training advice.** Ægis reads the learning curve (training and validation) and the evaluation, says what they mean and
offers a button for the next step:

| What Ægis sees | Meaning | Button |
| --- | --- | --- |
| Validation curve rises again from step X | memorised; Ægis took the best checkpoint | *retrain with N steps* (a bit more dropout) |
| Validation curve falls until the end | would have kept learning | *continue N steps* (starts from the result) |
| Learning curve hardly dropped | learning rate too low, or the base model already knew it | *retrain with a higher learning rate* or open the dataset |
| Loss jumps or becomes invalid | learning rate too high | *retrain with a lower learning rate* (cosine with warm-up) |
| Test questions worse than before | contradicting or too short examples | *check quality* |
| Gemma skipped tool flows | Gemma knows no tools | *train with Qwen3 8B* (or the largest fitting model with tools) |

A button that creates a training asks first. The new training starts like any other as soon as a computer is free. In the
chat: "How did the security training go?", "Apply the tip".

![Training advice and smoke test](screenshots/390-training-advice.png)
![Memorised](screenshots/392-advice-learned-by-heart.png)

**Tools before / after.** If the dataset contains tool flows and the base model knows tools (Qwen, Llama, Mistral), Ægis asks
both models the same tool questions with the same offered tools. Scoring is without AI: right tool with the right arguments
100 points, right tool with different arguments 50, wrong or no tool 0. If no tool is needed (follow-up question, direct
answer), exactly that counts as right. Flows marked as test questions are used (the *German and tools* template sets six
aside), otherwise the flows among the validation examples. Ægis reads the calls from the model's text, whether Qwen
(`<tool_call>…`), Llama (`{"name": …, "parameters": …}`) or Mistral (`[TOOL_CALLS] […]`).

![Tools before and after](screenshots/391-tools-before-after.png)

**Smoke test.** Right after deployment the new model in Ollama gets a test question from the dataset and, for tool datasets,
a tool question. Ægis detects empty answers, endless loops and gibberish, and also when Ollama refuses tools for the model
("does not support tools"). *Check again* repeats the smoke test, also for models on the PC.

**Safe deployment.** If an older Ollama doesn't accept the LoRA adapter or the model doesn't answer usefully with it, Ægis merges
adapter and base model and deploys the result. The page then says why. Merged models get the chat template and stop tokens of
the base model from Ollama, if it is there, instead of a template guessed by Ollama. That way Ollama recognises tool calls
also for fine-tuned Qwen models.

![Adapter refused, deployed merged](screenshots/394-adapter-refused-merged.png)

| | |
|---|---|
| ![In the chat](screenshots/395-chat-training-advice.png) | ![On the phone](screenshots/396-phone-training-advice.png) |

## Model files: compression with an importance matrix

A finished training has 16-bit weights – 16 GB for a model with 8 billion parameters. Ægis compresses it on the computer that
trained it, with the tools of [llama.cpp](https://github.com/ggml-org/llama.cpp) (one fixed version, every downloaded file is
checked against its SHA-256 value; about 30–60 MB once):

1. **Convert** the merged model into one GGUF file with 16 bit.
2. **Measure what matters.** The model reads a sample text – half from your training data, half general German and English, so
   that the training topics don't push everything else aside. The result is the *importance matrix*: which weights carry the
   answers. Those are stored more precisely.
3. **Compress** and hand the file to Ollama together with the base model's chat template.

| Choice | Size for 8B | When |
|---|---|---|
| Q4_K_M | ~5 GB | smallest and fastest |
| Q5_K_M | ~6 GB | a little more precise |
| Q8_0 | ~9 GB | almost lossless; needs no importance matrix |

By default Ægis picks **per device**: Q8_0 if the file takes at most 30 % of the usable memory, Q5_K_M up to 45 %, otherwise
Q4_K_M, so there is always room for the conversation. Expert mode has the field *Compression* for a fixed choice, and
**Compress again** on the page of a finished training builds the file again with another one – in the background, the current
model stays in use until the new one is ready and also if something goes wrong. In the chat: "compress the security model with
Q8". The other computers keep the copy they already have; it stays usable.

The sample text is stored only while the matrix is being measured and deleted right after. If the matrix can't be computed,
Ægis compresses without it and says why.

![Choosing the compression](screenshots/1285-compression-choice.png)
![Result with the importance matrix](screenshots/1286-compression-result.png)
![Compressing again](screenshots/1287-compress-again.png)

## How long training runs

- **Minimum steps per level.** *Fast* at least 150 steps (a few minutes), *balanced* 400, *thorough* 1,000 and *very
  thorough* 2,500 (rank 64, all layers, 20 epochs – that can take hours). Large datasets get correspondingly more.
- **Selectable duration.** Under *Thoroughness*: *automatic*, 15 min, 30 min, 1, 2 or 4 hours or *overnight (8 h)*. Ægis
  computes how many steps fit into that time on this computer with this model. The summary shows steps and how often each
  example is seen.
- **No premature end.** Early stopping is off by default (adjustable in expert mode). So that a small dataset still isn't
  memorised, Ægis keeps the best validated checkpoint and raises dropout for few examples. More examples help most, though –
  from public datasets, for example.

![Choosing the training duration](screenshots/293-fine-tuning-training-time.png)

## Video memory: what is really needed

During training, not only the model sits in video memory. Everything cached while learning comes on top, and that grows with
**batch × length of the examples**: for every token the model computes a probability for every word in its vocabulary
(Gemma: 262,144 words, Mistral 7B: 32,768), and attention grows with the length too (on a Mac with its square). Counting only the weights is
misleading – Gemma 3 12B looks like a "good fit" on a 36 GB Mac but needs around 29 GB with batch 4 and long examples.

So:

- Ægis estimates memory per model (layers, width, vocabulary) and chooses **batch, maximum length, gradient checkpointing and
  layers** so that training fits with headroom. If the batch gets smaller, Ægis accumulates several steps (gradient
  accumulation) so the model learns as with the larger batch. Short examples get a short maximum length – that saves a lot of
  memory and time.
- The summary shows *memory ~X of Y GB* and what was reduced. What you set yourself in expert mode stays fixed; then Ægis
  reduces something else.
- If it doesn't fit even with the smallest settings, Ægis says so before the start – with the actual requirement.
- If memory still overflows (e.g. because another program uses a lot), Ægis restarts the training once by itself with batch
  1, half the length and fewer layers. On the Mac Ægis first unloads the models Ollama still keeps in memory.

![Memory set to fit](screenshots/297-fine-tuning-memory-fitted.png)

### Large models on a small card

Since 0.102.0 a 16 GB card (RTX 5080) trains models up to 32B. A 32B model needs about 20 GB for its 4-bit weights alone,
so part of it has to live elsewhere:

- **Swapped layers.** The base weights are frozen during LoRA training – they are read, never changed. Ægis therefore keeps
  as many layers as necessary in the PC's main memory and copies each one to the card only while it computes, one at a
  time. Adapter, gradients and optimizer stay on the card. The result is the same as without swapping; every step takes a
  little longer (about one second per 6 GB swapped).
- **Only as much as needed.** The plan swaps layers before it shortens examples, trains fewer layers or lowers the rank,
  because swapping costs time and the others cost quality. At most half of the main memory is used. The summary shows
  *swapped: 44 of 64 layers*, the training page a chip in the *training technique* card.
- **Merging file by file.** After training, the adapter is merged into the weights one file at a time instead of loading the
  whole 16-bit model into the card (64 GB for 32B). That needs only as much memory as the largest file. Disk space: the
  download (67 GB for Qwen3 32B) plus the merged copy once; Ægis deletes the merged files while Ollama takes them over.
- **If memory still overflows,** Ægis restarts once with more swapped layers instead of fewer trained ones.

On a Mac there is nothing to swap to – graphics and main memory are the same. A 16 GB Mac stays with models up to 9B; 14B
starts at 24 GB, 27B and 32B at 48 GB.

Checked with real PyTorch and bitsandbytes on a mini model (same loss, same gradients with and without swapping, merged
weights equal to PEFT's); the speed on a real RTX 5080 is still an estimate.

![Plan for Qwen3 32B on an RTX 5080](screenshots/1280-qlora-32b-plan.png)
![The training card names the swapped layers](screenshots/1281-qlora-32b-live.png)

## Preparing datasets

So that every example fits into training, Ægis prepares the data automatically – before every training (the dataset itself
stays unchanged) and when importing from Hugging Face and the web:

- **Cleaning:** HTML leftovers and entities, invisible characters, line endings and double spaces.
- **Empty and duplicate** examples are removed; on import also those the dataset already contains.
- **Overlong examples** are cut at a sentence boundary instead of skipped or cut mid-word. With long context before the
  question, the beginning and the end (with the actual question) are kept.

*Prepare for training* in the dataset does this permanently (to at most 16,384 tokens per example); test questions take
precedence over identical training examples.

![Prepared](screenshots/296-fine-tuning-prepared.png)

### Long context

A model that should answer from whole documents has to see whole documents while learning. Ægis therefore takes the length from your
examples, up to **16,384 tokens** (about 20 pages) by itself and up to 32,768 by hand in expert mode:

- **Whole where it fits.** The summary shows *Length: up to … tokens per example* and how many examples are long. A single outlier among
  hundreds is cut instead of slowing everything down.
- **Where memory is short,** Ægis first gathers smaller batches, then shortens the longest examples and says so. Roughly, Llama 3.1 8B in
  4 bit takes 4,096 tokens on a card with 16 GB and 12,288 with 24 GB. These are estimates, not measured on a real card. A Mac needs more
  memory for the same length.
- **What the model can read.** Llama 3, Mistral, Qwen 3 and Gemma 3 read at least 32,000 tokens; the position scaling (RoPE) they were
  made with is used in training and in the finished model file. Gemma 2 ends at 8,192 tokens; Ægis does not stretch it artificially.
- **Packing.** On the PC the small batches of one step are packed together, so short examples fill the space next to a long one. The
  gradients stay the same.
- **In use** the context window for local models (Settings) has to be large enough as well, otherwise the chat cuts the document.
  The plan reminds you if it is smaller than the training.

In the list of examples long texts are folded: beginning and end, the rest on a button. Preference training stays at 2,048 tokens.

![Long context](screenshots/1315-long-context.png)

## Advanced training

- **Training types.** *LoRA* (default, fast and frugal), *DoRA* (often a bit more accurate, ~15 % slower) and *full training*
  (all weights, only for models up to 3B, needs about 8 GB per billion parameters).
- **Expert mode.** Epochs, learning rate, rank, alpha, dropout, layers, batch size, context length, learning-rate schedule
  (constant or cosine with warm-up), trained parts (all 7 modules – default –, attention only, q/v only), packing, NEFTune,
  LoRA+, optimizer (Adam/AdamW with weight decay), train on answers only, gradient checkpointing. Ægis checks the values and
  warns about nonsense.
- **Best checkpoint and early stopping.** Ægis keeps the adapter with the lowest validation loss. Early stopping (stop when it
  no longer drops several times in a row) can be switched on in expert mode.
- **Fixed steps or epochs.** In expert mode *steps* (up to 100,000) or *epochs* (up to 200).
- **Continue training.** Continue a finished training with new examples instead of starting over.
- **Schedule.** *Now*, *Night plan* (see [Overnight queue](#overnight-queue)) or a time of day; optionally only while the Mac is plugged in. Several trainings
  wait in a queue.
- **Compare variants.** Two to six variants (e.g. LoRA vs. DoRA, different levels) run one after another; the comparison
  shows all learning curves on top of each other and the score per variant.

![Expert mode](screenshots/243-fine-tuning-expert.png)
![Variants compared](screenshots/245-fine-tuning-comparison.png)

## On par with Unsloth, Axolotl and LLaMA-Factory

Ægis uses the same techniques as the well-known training programs – and at the start of every PC training it checks itself
that each technique computes exactly what the classic route would compute (otherwise it switches the technique off for that
run and says so).

| What | Unsloth / Axolotl / LLaMA-Factory | Ægis |
|---|---|---|
| Trained parts | all 7 linear modules (q, k, v, o, gate, up, down) | all 7 modules in all layers (Mac and PC) |
| Packing | yes (Axolotl `sample_packing`, LLaMA-Factory `neat_packing`, Unsloth padding-free) | several examples per row without cross-talk (PC) |
| Loss computation | chunked (Unsloth, Liger) – no giant logits tensor | chunked, only for learned tokens (PC) |
| Gradient accumulation | mean over all tokens (fix from late 2024) | mean over all learned tokens (PC) |
| End token | Unsloth checks chat templates | missing EOS is added, empty examples skipped (PC) |
| NEFTune | Axolotl, LLaMA-Factory | expert mode, e.g. 5 (PC) |
| LoRA+ | Axolotl, LLaMA-Factory | expert mode, e.g. 16 (PC) |
| Without packing | `group_by_length` | examples of similar length together (PC) |
| Models larger than the card | DeepSpeed/FSDP offload (Axolotl, LLaMA-Factory) | frozen layers in main memory (PC) |

**What it brings:** the choice of modules is the biggest quality step (the QLoRA paper shows that LoRA only comes close to
full training with all linear modules). Packing typically raises utilisation for examples of mixed length from ~70 % to over
90 % – correspondingly more tokens per second. Chunked loss computation saves around 17 GB for Gemma 3 (262,144 words) with
4 × 2,048 tokens; memory planning accounts for it, so larger batches and more models fit on 16 GB without 4-bit reduction.

**Where it is shown:** in the plan ("technique" and a note), on the training page in the card *training technique* (with
utilisation "94 % instead of 71 % without packing"), in the chat (`technik`, `tempo`) and on Telegram (`/status`: tokens/s and
technique).

**Honestly open:** Unsloth additionally uses its own Triton kernels for attention, RoPE and MLP and is therefore even faster
per token than PyTorch with SDPA. Axolotl and LLaMA-Factory offer multi-GPU and reinforcement learning; Ægis has preference
training (DPO, see below) but not multi-GPU and reinforcement learning yet. Packing isn't available for models with a vision
part (Gemma 3); on the Mac mlx-lm keeps doing the computing (the better defaults apply there, the PC techniques don't).

![Plan with technique](screenshots/730-fine-tuning-technique-plan.png)
![Expert mode with packing, NEFTune and LoRA+](screenshots/731-fine-tuning-technique-expert.png)
![Training technique in the result](screenshots/733-fine-tuning-technique-finished.png)

## Autopilot

One click ("Autopilot" on the dataset or on the fine-tuning page) and Ægis trains by itself as well as the data allows. Every
decision is logged with its reason; every step that doesn't improve things is discarded.

| Stage | What happens |
|---|---|
| Check data | prepare, delete duplicates, block secrets; if test questions are missing, Ægis sets aside ~10 % (3–12) – they are never trained; below 150 examples extend once (sensitive: only without AI or locally) |
| Base model | already downloaded ones first, fits the strongest computer well, with tools for tool flows |
| Search settings | up to 8 / 12 / 16 trial runs (by goal) over learning rate, rank and length, see [Settings search](#settings-search); skipped below 40 examples or without test questions |
| Main training | with the settings of the winner; if that trial already was as long, it is taken over |
| Weaknesses | test questions below 60 points reveal topics; the matching *training* examples count triple, briefly continued (half learning rate) |
| Preference training | DPO on the best state |
| Selection | only the best state by evaluation goes into local mode; trial runs never |

Goal *balanced*, *thorough* or *maximum* (= level "very thorough"), optionally a time limit (Ægis splits it: main training
~45 %, search ~28 %, weaknesses ~12 %, preferences ~15 %). Exactly one device drives the run; if it is silent for 10
minutes, another one takes over (Mac or server). Telegram `/status` shows stage, running training, best score so far and the
last decision; at the end a message arrives.

![Starting the autopilot](screenshots/740-autopilot-start.png)
![Running: trial runs searching the settings](screenshots/741-autopilot-search.png)
![Done: best model deployed](screenshots/743-autopilot-finished.png)
![Decisions with reasons](screenshots/744-autopilot-decisions.png)

### Settings search

Bayesian optimization (roadmap T18, `aegis/finetune/suche.py`, standard library only): after every trial run a Gaussian process estimates how
many points learning rate (⅛ to 8 × the planned one), LoRA rank and length (10 to 100 % of the main training) are worth and how sure that
is. The next trial goes where most points are expected per second of computing.

![The trial runs, what each setting is worth, and the winner](screenshots/1313-parameter-search.png)

- **Time budget:** as long as the main training (at least 30 minutes), with a time limit 28 % of it. The search ends earlier when another trial
  is expected to gain less than half a point. The time a trial really takes is measured and counted.
- **Several computers** work on different trials at once; a trial that is still running counts with its expected result.
- **A trial that falls behind is stopped:** its validation loss is more than 15 % above the median of the others after 40 % of its steps.
- **Lucky runs do not win:** the winner is the trial with the best *expected* score. Within one point, the planned settings stay.
- The page shows every trial, its result and how many points each setting decides.
- The test questions choose the settings, so the score of the winner is slightly flattering. For an independent judgement use the
  [model arena](#model-arena-a-blind-ab-test) with new questions.
- Compared on 60 made-up training landscapes with noisy scores, the search ended 4.5 points below the best possible settings, the three fixed
  learning rates used before 9.5 points. How much that is on real data has not been measured yet.

## Model arena: a blind A/B test

![Two answers without names](screenshots/1240-arena-blind-test.png)

*Fine-tuning → Model arena* (0.97.0, roadmap T2) answers the question a score can't: which model do **you** prefer? Two
local models answer the same question side by side. Until you pick, Ægis shows neither the names nor how long each one took
(the server doesn't send them at all), and the sides are drawn at random.

- **Models:** choose two or more, no matter whether they are on the Mac, the PC or behind the Pi. With more than two, the
  pairing that met least often goes first. Everything runs locally through Ollama, one answer after the other.
- **Question:** your own, or a random one from a dataset. With a dataset both models get its system prompt.
- **Pick:** *A is better*, *B is better*, *Tie* or *Both bad* (with room for the right
  answer). A pick can be taken back; its training data disappears with it.
- **Preference pairs:**

  | Question | What the pick becomes |
  | --- | --- |
  | Your own | A new example in the sensitive dataset *Aus der Modell-Arena*: the winner is the answer, the loser the rejected one |
  | Training question of a dataset | The model answer stays; the loser becomes its rejected answer (an existing one is kept) |
  | Test question | Nothing – test questions never go into training, the round only counts for the ranking |

- **Ranking:** Elo, start 1,000, K = 32, replayed from all picks. “Both bad” doesn't count.

![Ranking](screenshots/1241-arena-ranking.png)

**With the autopilot:** pairs a person picked come first in preference training, and the log says how many there were. A
finished run has a *Blind test* button that opens the arena with its winner and its dataset.

In the chat and in Telegram: “Let my models compete: what is a cash discount?” (tool `model_arena`: start a round,
pick, take back, ranking). Questions from a sensitive dataset are only shown in the app, because the chat may use a cloud
model.

<img src="screenshots/1242-phone-arena.png" width="300" alt="The arena on the iPhone">

## Model tests: does it call the tools right?

![Tool test of three models](screenshots/1243-model-tests-tools.png)

*Fine-tuning → Model tests* (0.99.0, roadmap T4) gives every local model the same questions and a score from 0 to 100.
Fixed rules do the scoring (no AI judge), everything runs on your computers, one model after the other in the background.

**Tool test:** 24 questions with the real Ægis tool schemas. Each offers four to five tools – the right
one and plausible others – and checks the first call:

| Part | What is checked |
| --- | --- |
| Right tool | `create_todo` for “Create a task …”, not `remember` |
| Right arguments | Date, priority, search words, and a calculation that gives the right result (`1250*19/100` and `1250 * 1.19` both count) |
| Valid call | JSON that parses and fits the schema: no missing, unknown or impossible values |
| No needless call | Six questions need no tool (“Thanks, that helped me a lot!”) |

Right tool with right arguments counts in full, with wrong arguments half. Tap a model to see every question with the
expected call and the answer. A test in the repository checks each reference call against the current schemas, so a renamed
tool can't quietly make the benchmark wrong. Results of different versions of the question set are never compared.

**Before and after every training:** twelve of these questions ride along with the comparison run on the Mac or PC, for
every base model that knows tools. The training page shows the score before and after with all answers, and so does the
comparison of variants. This also shows when a training on something else (a character, a writing style) has cost the model
its tool calling. Probe runs of the autopilot search skip it.

![Tool test before and after a training](screenshots/1246-training-tool-test.png)

In the chat and in Telegram: “Test my local models with the tools” (tool `model_test`), progress with `/status`.

## Preference training (DPO, ORPO, SimPO, KTO)

DPO teaches a model to *prefer* the right answer over a wrong one. Unsloth, Axolotl and LLaMA-Factory require ready-made pairs
for it; Ægis builds them itself (`aegis/finetune/preference.py`, `train_preference` in both workers):

1. **Own mistakes:** the already trained model answers up to 40 training questions. If an answer misses the key statements
   (numbers 60 %, content words 40 %), exactly that answer becomes the rejected one.
2. **Targeted corruptions without AI:** wrong numbers and deadlines, invented additions, incomplete, evasive – for boundary
   examples a confidently invented answer.
3. **Your chat feedback (0.92.0):** an answer you turned down with a better one is a real pair – it always comes first
   (type *from chat feedback*, see [Training data from chat feedback](#training-data-from-chat-feedback)).
4. **Your picks in the arena (0.97.0):** the same, type *from the model arena* (see
   [Model arena](#model-arena-a-blind-ab-test)).

It computes DPO (β 0.1) with 20 % regular learning of the reference answer (RPO), which keeps the language stable. The
reference is the starting state, computed once in advance (no second model in memory). Preference training always builds on
a finished training: advice tip "sharpen with preferences", expert mode *training goal* or the chat. Test questions are never
used. Shown are the pairs by type, the own mistakes and the share of correctly preferred validation pairs.

![Preference training live](screenshots/742-preference-live.png)
![Result of the preference training](screenshots/745-preference-result.png)

### Which method when (roadmap T8)

The formulas are in `aegis/finetune/vorzug.py`, once for PyTorch and MLX. Pick the method in expert mode under *Training goal* or
in the chat ("train with ORPO").

| Method | Starts from | Good for |
|---|---|---|
| **DPO** (default) | a finished training | sharpening: right answer against wrong answer |
| **SimPO** | a finished training | the same, but by the average per token, so long answers have no advantage; saves the reference pass |
| **ORPO** | the base model or a finished training | answers and preference in one pass, one training instead of two; tool flows are not learned along |
| **KTO** | a finished training | single answers instead of pairs: plain thumbs up and thumbs down |

**KTO and your thumbs:** a thumbs down without a better answer teaches nothing as an example, because nobody said what would be
right. KTO uses it anyway: good answers become more likely, bad ones less likely. Once a model has three such votes, the advice
after the next training offers *Learn from the thumbs*. The votes are read fresh for every training and never copied into the
dataset. If there are few of them, falsified versions of the reference answers fill up the bad side, and the rarer side counts
more.

![KTO result: good and bad answers](screenshots/1295-kto-result.png)

## Training with rewards (GRPO)

Preference training needs answers somebody has judged. GRPO needs only tasks **a program can check** (roadmap T9): the model tries
each task six times, every attempt gets 0 to 100 points, and attempts better than the others of the same task become more likely.
Pick *GRPO* under *Training goal* in expert mode, ask in the chat ("train with GRPO"), or follow the advice after a training.

Ægis picks the checkable examples of a dataset by itself (`aegis/finetune/belohnung.py`), without an AI judge:

| Kind | Full points for |
|---|---|
| Tool calls | the right tool with the right arguments, or rightly none; for the calculator the value counts, not the spelling |
| Calculating | the right number after `Ergebnis:` |
| Facts with a source | the fact and the right source number; an invented source gets nothing |
| Knowing its limits | saying that the sources do not tell, without inventing anything |
| Numbers and deadlines | the right numbers in a short answer; listing many numbers costs points |

Style and free texts cannot be checked and are left out. The template **Checkable tasks** has about 200, 600 or 1,500 invented tasks
of these kinds.

- **Small models only** (up to 4B): the model writes hundreds of answers itself, which takes several times as long as plain training.
- It helps most when the model already gets a task right *sometimes*. If all attempts are equally good or bad, there is nothing to
  learn from; the page shows how often that happened.
- The model is held near its starting state, and if no check was better than the beginning, the starting state stays.
- The curve shows what is missing to 100 points. The page also shows the task it is learning most from, with the best and the weakest
  attempt.

![Live view: points per attempt, best and weakest attempt](screenshots/1298-reward-live.png)

Tested on mini models with PyTorch and MLX (`tests/torch_belohnung.py`, `tests/mlx_belohnung.py`): a model that knew a right and a
wrong answer to every question gave only the right ones afterwards. Not yet tested on a real graphics card or a Mac.

## Merging trainings

Several finished trainings of the **same base model** become one model (roadmap T13): *Merge* next to the list of trainings,
on a finished training, on a comparison of variants, or in the chat ("merge Customer service and Travel policy"). Nothing is
learned anew, so it takes minutes: Ægis combines the changes the trainings made to the base model (`aegis/finetune/mischen.py`).

| Recipe | What it does | When |
|---|---|---|
| Average | weighted mean of all changes, exact | runs on the same data |
| SLERP | turns from one training to the other and keeps the strength, exact | exactly two |
| TIES | keeps the strongest changes and votes on their direction | different subjects (suggested there) |
| DARE | drops a random part and scales up the rest | trainings that get in each other's way |

- **Shares** weigh the trainings; expert mode adds the strength of the whole mix and how many changes TIES and DARE keep.
- **Several recipes** at once: one model each, side by side in the comparison.
- **Checked like any training**, with the questions of *all* datasets involved, each with its own system prompt. The page shows for every
  training its points alone and what the merged model reaches on the same subject, so a subject that suffered is visible.
- **Similarity** near 1 means both trainings changed the model in the same way (little to gain); around 0 they complement each other;
  below 0 they contradict each other.
- The merged adapter is limited to rank 64. *Carried over* says how much of the mix fits.
- The result is a normal LoRA training: continue training it, compare it in the arena, merge it again. The originals stay as they are.
- Only LoRA; DoRA and full trainings cannot be merged. The adapters of all trainings must be reachable (Mac here, PC switched on).

## Reading knowledge bases before learning

A training can **read first and learn afterwards** (continued pre-training, roadmap T15): *Read knowledge bases first* on the training
page, or in the chat ("train a model and let it read the works manual first"). The model predicts every next word of whole documents,
without questions and answers. That teaches the words, abbreviations and style of the company; then the examples teach how to answer.

![Choosing knowledge bases to read first](screenshots/1305-prior-knowledge-choice.png)

- **One training, two parts.** Reading and examples share one optimizer and one adapter, so finishing early, checkpoints and continuing
  after an interruption work as always. The learning curve marks the part that is reading. The best state is only looked for after it.
- **Measured, not claimed.** Every 20th piece of text is held back and never read. The page shows between how many next word parts the
  model hesitates in those texts: before reading, after reading and in the finished model.
- **Amount:** 0.5 to 3 passes on the page (up to 5 in the chat, `text_passes`). With a wished duration, reading takes at most 60 % of it.
  At least two pages of text are needed; about 6,000 pages are the upper limit.
- **For facts, keep the knowledge search.** Reading makes the model familiar with the language, not reliable with numbers and rules.
- **Rights and privacy.** Only knowledge bases that the person who starts the training may read. The texts are taken when the training
  starts, lie in the job folder only while it runs, and never leave your own computers. But whoever uses the finished model can learn what
  it has read; the page says so before the start.
- Works with LoRA, DoRA and full training on the Mac and on the PC, not with preference training or rewards. Ægis AI computer needs 0.136.0.

## Overnight queue

*Fine-tuning → Night plan* (roadmap T17): choose *Night plan* instead of *Immediately* when starting a training (also for variants and in the
chat: "train this tonight"), or put a waiting training in later.

![The night plan with forecast and order](screenshots/1309-night-plan.png)

- **One after the other, in your order,** one training per computer. The page shows a forecast: what is finished by when, what continues
  the next night. The window (default 10 pm to 6 am) is set there or under *Settings → Fine-tuning*.
- **In the morning a training pauses instead of being lost.** It saves the exact checkpoint of [T5](#finishing-early-hangs-files-on-disk)
  and continues there the next night. Checked with real PyTorch and MLX on a mini model: a training paused twice has exactly the same
  weights as one in a single run. Comparing, merging and deploying a training that is through is still completed in the morning.
- **Only on power.** At night a MacBook starts nothing on battery; if it is unplugged, the training pauses and goes on once it is plugged in.
- **Temperature watch, by day too.** Every 20 seconds the worker looks at the graphics card (`nvidia-smi`). From 84 °C (setting
  *Training: rest from*) it rests until the card is 8 degrees cooler, at most 30 minutes in one go. A Mac gives no degrees; there Ægis
  rests while macOS reports that it is throttling.
- **Morning report** on the page, as a notification and on Telegram: finished with the score before and after, paused at what percentage,
  failed and why, cooling breaks. Only the central server sends it, once per night.

![The morning report](screenshots/1311-night-report.png)

- In the chat: `finetune_train` with `nacht: true`, action `nachtplan` (show the plan and the last report, put trainings in or out).
  Pausing on the PC needs Ægis AI computer 0.138.0; an older one trains on until the training is finished.
- Code: `aegis/finetune/nacht.py` (window, order, forecast, report), `aegis/finetune/pausen.py` (looked at by the workers between two steps).

## Who computes: Mac, server and iPhone

- **Training runs on a Mac with Apple silicon** (MLX) **or a paired Windows PC with an NVIDIA graphics card** (PyTorch/CUDA,
  see [fine-tuning on the AI computer](ai-computer.md#fine-tuning-on-the-ai-computer)). Mac and PC train at the same time,
  one job each. The server and the iPhone can edit datasets and start and watch trainings, but not compute themselves.
- If you start a training on the server or the iPhone, it waits until a Mac in the sync is online and Ægis is open there.
  That Mac takes it over; progress comes back to the phone through the sync.
- During training the Mac doesn't go to sleep (`caffeinate`). If you close Ægis, training is interrupted and can be
  repeated with "Restart".
- **Every training runs exactly once.** Mac, PC and server see the same waiting job. If two of them take it at the same time
  before the sync (every 15 s) shows them, the earlier takeover wins: the other device quietly ends its run without an error.
  A doubled click on "start training" (or a doubled tool call in the chat) doesn't create a second training.
- **Cancelling works on every device.** The cancellation is its own row in the sync (`ft_stops`). The training device ends
  its run as soon as it arrives, even if it was cancelled on the iPhone, the server or the other computer. "Resume"
  lifts the cancellation again.

![On the server: waiting for the Mac](screenshots/218-fine-tuning-waiting-for-mac.png)

## The same model on Mac and PC

Mac and PC either train two different models at the same time – or the same model in turns:

- **Continue training across machines.** *Continue training* works on every computer, even if the predecessor was trained
  elsewhere. Ægis fetches the LoRA adapter from the computer that has it and converts it: MLX stores `…q_proj.lora_a`
  (input × rank), PEFT `…q_proj.lora_A.weight` (rank × input); the scale becomes `lora_alpha = scale · rank`. The conversion
  is lossless (verified with a real mini training); the new training takes rank, layers and modules from its predecessor. DoRA
  and full training can only be continued on the computer that trained them – the finished model still reaches every device.
- **Finished models everywhere.** When a LoRA training is finished and deployed, Ægis brings the same model to the other
  computers by itself: from the Mac as a "take over" job into the PC's Ollama; from the PC the Mac fetches the adapter and
  puts it into its own Ollama. *Also on* on the training page shows the state per computer; if something fails (e.g. base
  model missing), Ægis retries hourly. Turn off: *Fine-tuning → Finished models on all computers* (setting
  `finetune_spread`).
- **Always the same base model.** Mac and PC use the same model from the catalog: the Mac the MLX version
  (`mlx-community/…-4bit`), the PC the original weights (`unsloth/…` or `Qwen/…`) of the same instruct version, in Ollama the
  same base model on both (e.g. `llama3.2:3b`). The adapter is identical on both computers; merged models (Qwen, Gemma 3) are
  merged with this adapter on each computer and have the same name everywhere. Training once is enough. DoRA and full
  training arrive as a finished model through the server (see below); they can only be continued where they were trained.
- **The same PC under several identities** (paired from the Mac and from the PC itself, earlier installation, Ægis app): Ægis
  recognises it by computer name and the identity of its training component. It appears once, and trainings, continuing and
  distributing work under each of its identities.
- **In the chat:** "Continue training IT security on the PC", "Where is the IT security model everywhere?".

| | |
|---|---|
| ![Mac model also on the PC](screenshots/300-mac-model-also-on-pc.png) | ![Continue training on the PC](screenshots/301-train-on-the-pc.png) |
| ![PC model also on the Mac](screenshots/302-pc-model-also-on-mac.png) | ![Finished models on all computers](screenshots/303-models-on-all-computers.png) |

### Training packages through the server

The server keeps trainings available the same way it keeps the data, so devices don't have to be on at the same time:

- **Upload:** the device that trained (or one that already holds the training) uploads the newest training of each model to
  the server as a package – in the background, resumable, one after another. **Adapter package** for LoRA, which Ollama puts
  on top of the base model (a few MB); **model package** for DoRA, full training and merged LoRA: the finished, quantised
  model file from Ollama including chat template, system instruction and parameters.
- **Download:** every other device fetches the package from the server as soon as it is on – even if the Mac has long been
  closed. A model package goes straight into the device's own Ollama without merging, without MLX and without an AI computer.
- **Safe:** every file carries size and SHA-256 (the server checks on completion, the target device on download). The server
  always keeps 8 GB free and only the newest training per model. If there is too little space, the whole model comes directly
  from the device that trained it (the server only relays it).
- **Visible:** Local AI → *The same on all devices* shows per training "ready on the server" or "being taken over … 42 %",
  the AI brain on the home page "2 of 3 models current here", *Running now* and Telegram show uploads and downloads with
  percentages. When a training has arrived there is a notification; if it is still missing after six hours, too – with the
  reason.
- **"Computes for iPhone and server" off** no longer disconnects a device from the network: it still checks in with the server
  (models, trainings), it just doesn't accept chats and compute jobs from other devices.
- Continuing training on another computer still only works with LoRA (the adapter is converted).

| | |
|---|---|
| ![Trainings from the server](screenshots/892-local-trainings-from-pi.png) | ![AI brain with OSINT and computer state](screenshots/891-ai-brain-osint-and-computers.png) |

On a Windows PC Ægis also runs as an app itself, see [Ægis on a Windows PC](windows-app.md). There fine-tuning shows
**"this PC"**: the app trains with its own NVIDIA card, without an extra program. If the training tools are missing (PyTorch
with CUDA, ~5 GB once), Ægis sets them up by itself as soon as a training is waiting for the PC.

| | |
|---|---|
| ![This PC trains](screenshots/363-windows-app-this-pc-trains.png) | ![Training on this PC](screenshots/364-windows-app-training-on-this-pc.png) |
| ![One PC instead of three](screenshots/362-one-pc-instead-of-three.png) | ![Setting up training](screenshots/365-windows-app-set-up-training.png) |

## Finishing early, hangs, files on disk

**Training data of a model:** the training page lists under "training data in the model" all datasets the model contains –
when continuing, the whole chain, oldest first (e.g. "German and tools" › "OSINT"). Model routing in the chat uses the same
chain.

**Finish now:** while a training is running, it stops after the current step. Ægis takes the best validated state (otherwise
the last), compares before/after, merges and deploys – as on a normal end. The page then says "finished early at step N of
M". Works on Mac (MLX) and PC (CUDA), also for preference training. If the training doesn't react within 4 minutes, Ægis ends
it and takes the last checkpoint.

**If a training hangs:** the worker saves a checkpoint every 10 minutes (and at every save point) and reports regularly. If
nothing comes for too long (at least 15 minutes, 45 at the start, downloads excluded), Ægis ends the process and resumes the
training from the last checkpoint – at most three times without progress, with a notification (also Telegram). The curve
continues without a jump. After that it stays "interrupted" with "resume from step N" and "finish with checkpoint". By hand: "Restart now"
in the notice "no response since …". An interrupted training also continues by itself after Ægis restarts.

**After a crash, reboot or power cut** (since 0.107.0) the training continues *exactly*: a checkpoint holds the trained weights
in full precision, the optimizer, the learning-rate schedule, the random state, the position in the examples and the best
validated value. The result is the same, bit for bit, as without the interruption. That applies to LoRA, DoRA, full training
and preference training, on the PC (PyTorch) and on the Mac (MLX).

- At most ten minutes of work are lost. A checkpoint is written next to the old one and swapped in with one rename, so a
  power cut while saving can't damage it. If it is unreadable anyway, Ægis falls back to the last adapter and keeps step
  count and learning rate; the training page says which of the two happened.
- If the training process dies without a word (killed, driver crash) or the graphics driver gives up, Ægis continues by
  itself. Real errors – too little memory, broken tools – are still reported as errors.
- If the PC is unreachable for more than 30 minutes, the training is shown as interrupted. As soon as the PC is back, Ægis
  picks it up again: it takes over the running training or continues from the checkpoint. The automatic restarts only count
  when the training doesn't get further in between.
- The checkpoint contains numbers only. The examples in clear text are removed from the disk after a crash and sent again
  when the training continues. The checkpoint is deleted when the training is finished; it needs about three times the size
  of the adapter (three times the model for full training) and is skipped if the disk is too full.

![Continued exactly after a crash](screenshots/1283-training-continued-exactly.png)

**Files on the computer:** "Storage on the computer" shows where the model lives on the Mac or Windows PC (with a copy button):
adapter in PEFT format for exchange (Unsloth, Axolotl, LLaMA-Factory), on the Mac also the MLX adapter, the Ollama folder and
the base-model cache. "Continue training elsewhere" names the base model, the dataset (export as JSONL) and the way back:
copy the two files back into the adapter folder and press "Take over from the folder" – Ægis converts if needed, backs up the
old adapter (`adapters.vorher.safetensors`) and deploys the model again. Only LoRA can be exchanged this way.

In the chat: "Finish the customer service training now", "Where is the model on the computer?", "Take over the adapter from
the folder" (tool `finetune_train`, actions `beenden`, `ablage`, `aus_ordner`, with confirmation).

| | |
|---|---|
| ![Training data with OSINT](screenshots/870-fine-tuning-training-data-osint.png) | ![Finish now](screenshots/871-fine-tuning-finish-now.png) |
| ![Confirmation](screenshots/872-fine-tuning-finish-confirm.png) | ![Finished early](screenshots/873-fine-tuning-finished-early.png) |
| ![Hanging](screenshots/874-fine-tuning-stuck-restart.png) | ![Resumed](screenshots/875-fine-tuning-restarted-finished.png) |
| ![Files on disk](screenshots/876-fine-tuning-files-on-the-computer.png) | ![Phone](screenshots/877-phone-finish-now.png) |

Tests: `tests/test_finetune_beenden.py`, `node e2e/feintuning-beenden.mjs` (port 8891). The watchdog's times can be shortened
for tests with `AEGIS_FT_WATCH_SCALE`.

## Troubleshooting

- **"500 Internal Server Error" when opening fine-tuning:** an old training had stored an invalid loss value (NaN). Ægis no
  longer produces it, repairs stored values at start, and no response contains NaN any more. The page also opens when one part
  is stuck (computer off, Ollama off).

![Fine-tuning opens again](screenshots/360-fine-tuning-opens-again.png)

## Training tools

On first use Ægis sets up the tools with one click: its own Python under `<data>/finetune/env` with `mlx-lm`. The weights are
stored under `<data>/finetune/hf` and can be deleted individually in the overview; "remove tools" deletes both. Foreign folders
(e.g. `~/.cache/huggingface`) stay untouched.

## Sensitive data

New datasets are marked as **sensitive** by default. Then examples are only created without AI (from the rules and paragraphs
of the sources) or with a local model – the source texts don't go to the cloud. Only when you switch the marking off may the
configured AI provider (Mistral) write the examples too; that usually gives more natural questions. Datasets, examples and
training runs are stored like everything else in the AES-256 encrypted database. Fine-tuning can be switched off in the
settings and restricted to roles (default: admins only).

## In the chat and on Telegram

Everything works via chat too, e.g.:

- "Show me my fine-tuning datasets" / "Which models can I train on my Mac?"
- "Create a dataset Security from the database Policies and generate 60 examples."
- "Train the dataset Security with Mistral 7B, balanced." – Ægis shows the plan first and starts after "yes".
- "How far is the training?", "Cancel the training", "Deploy the model".
- "Check the quality of Security and clean it up", "Extend the dataset with rephrasings and boundaries", "Import this CSV",
  "Learn my writing style from WhatsApp with Lukas and Mum".
- "Take over the data protection template", "Take over the template German and tools", "Take over the OSINT template in
  compact", "Generate 1000 more examples for the OSINT dataset", "Read the whole website https://… for the dataset Help",
  "Rename the model aegis-sicherheit:v1 to Ægis".
- "Prepare the dataset Dolly for training", "Find datasets about customer service", "Import 2000 rows from
  mayflowergmbh/dolly-15k_de", "Train the dataset Dolly for two hours" / "… overnight".
- "Train with DoRA tonight, only on mains power", "Continue training with the new examples", "Compare three variants: LoRA,
  DoRA and thorough" – variants only start after confirmation.
- "Train this tonight", "What is in the night plan?", "Take the training Help out of the night plan and start it now".
- "Start the autopilot for Security, maximum, overnight", "How far is the autopilot?", "Sharpen the model with preferences"
  (`finetune_autopilot`, tip `praeferenz`).

Ægis asks before deleting, cancelling, starting the autopilot and removing the tools.

## For developers

- Code: `aegis/finetune/` (catalog, dataset, service, MLX worker), API under `/api/finetune/*`, chat tools in
  `aegis/agent/finetune_tools.py`, interface `aegis/web/js/views/finetune.js`.
- The worker runs as a separate process and reports line by line with `@@AEGIS {json}`.
- Web reading: `aegis/finetune/web.py`, templates: `aegis/finetune/presets.py`, Hugging Face (search via
  `huggingface.co/api/datasets`, rows via `datasets-server.huggingface.co`, format detection): `aegis/finetune/hub.py`;
  formats, tool mapping and truncation in `aegis/finetune/hf_formate.py` (API `POST /api/finetune/hub/preview`,
  `GET /api/finetune/hub/empfehlungen`, `POST /api/finetune/datasets/{id}/import-file`; tests
  `tests/test_finetune_hf_formate.py` with rows shaped like the real datasets, interface test `e2e/hf-werkzeuge.mjs`,
  screenshots 780–785).
- Evaluation without AI: `aegis/finetune/evaluate.py`; quality check, import and sources in `dataset.py`.
- Tool evaluation `aegis/finetune/toolcalls.py`, training advice `aegis/finetune/advice.py`, smoke test and the base model's
  chat template `aegis/finetune/probe.py`. API: `POST /api/finetune/jobs/{id}/advice` (`{key}`),
  `POST /api/finetune/jobs/{id}/probe`; `GET /api/finetune/jobs/{id}` returns `advice` for finished trainings. Tests
  `tests/test_finetune_beratung.py`, interface test `e2e/feintuning-beratung.mjs` (screenshots 390–396).
- Tests: `tests/test_finetune.py`, `tests/test_finetune_pro.py`, `tests/test_finetune_web.py`. The real MLX run (LoRA with
  adapter, DoRA and full training merged) with a mini model runs when `AEGIS_TEST_MLX_PYTHON` points to a Python with
  `mlx-lm`. The interface test `e2e/feintuning.mjs` uses mocked tools (`e2e/fake_mlx.py`) and needs neither a Mac nor a
  download.
- Model files: `aegis/rechner/gguf.py` (tools, conversion, matrix, compression – shared by Mac and training PC),
  `aegis/finetune/modelfile.py` (sample text, notes), `POST /api/finetune/jobs/{id}/komprimierung` (`{quant}`). Tests
  `tests/test_modelfile.py`, interface test `e2e/feintuning-komprimieren.mjs` (screenshots 1285–1288) with the stand-ins in
  `e2e/fake_llama_cpp`; the whole way with real PyTorch, llama.cpp and Ollama: `python tests/torch_modelfile.py <model> <url>`.
- Swapped layers: `aegis/finetune/cuda_gross.py` (`Swapper`, `stashing`, `fuse`), planning in `catalog.choose_settings`
  (`swap`). The hooks need reentrant gradient checkpointing, because bitsandbytes keeps a view of the weights for the
  backward pass otherwise. Tests `tests/test_finetune_gross.py`, with real PyTorch `python tests/torch_gross.py <dir>`
  (CPU is enough), interface test `e2e/feintuning-gross.mjs` (screenshots 1280–1282). New fine-tuning flows can use the
  shared harness `e2e/training-helfer.mjs`.
- Exact checkpoints: `aegis/finetune/cuda_weiter.py` and `Resume` in both workers. Ægis sends the whole plan in
  `extra.weiter` (`resume`, `offset`, `iters`, `lr_schedule`); the workers report absolute steps as `abs` and say with the
  event `resumed` where they continue. Tests `tests/test_finetune_weiter.py`; the real proof (killed in the middle, same
  weights at the end) is `python tests/torch_weiter.py <dir>` and `python tests/mlx_weiter.py <dir>` (`mlx[cpu]` on Linux is
  enough). Interface test `e2e/feintuning-weiter.mjs` (screenshots 1283–1284).
- Long context: `dataset.wanted_length`, `catalog.context` and `choose_settings`, `cuda_worker.step_packs`. Tests
  `tests/test_finetune_lang.py`, with real PyTorch and MLX `python tests/echt_lang.py <dir> pc|mac`, interface test
  `e2e/feintuning-lang.mjs` (screenshots 1315–1317).
