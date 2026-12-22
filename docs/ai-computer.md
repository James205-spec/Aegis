# Ægis AI computer – a Windows PC computes for Ægis

With the **Ægis AI computer**, a PC – typically a Windows machine with an NVIDIA graphics card – becomes the computer for
the local language models. Mac app, server, iPhone and Telegram use the models on the PC; under *Local AI* you choose
whether the model comes from the Mac, from the AI computer or from whichever computer is free right now.

![Status page on the PC](screenshots/270-ai-computer-status-page.png)

> **The AI computer is built into Ægis.** There is no separate program: install Ægis on the PC
> (`Aegis-Setup-<version>.exe`) and switch the AI computer on or off under *Settings → AI computer* – see
> [Ægis on a Windows PC](windows-app.md#the-ai-computer-is-built-in). A previously installed standalone AI computer is
> removed during installation; its identity and pairings stay.

## Setting up in three steps

1. **Install Ægis on the PC:** `Aegis-Setup-<version>.exe` (or build it yourself, see [Windows](windows-app.md)). The
   installer
   - installs Ægis with its own Python runtime to `C:\Program Files\Aegis` (no Python needed),
   - optionally downloads **Ollama** from ollama.com and installs it for the signed-in user,
   - opens port **11435** in the Windows firewall – only for the app's AI computer and only from your own network and
     from Tailscale.

   On first start Ægis switches the AI computer on and adds it to autostart (both can be turned off). The installer isn't
   signed: Windows SmartScreen asks on first start ("More info → Run anyway").
2. **Address and code on the PC:** in Ægis under *Settings → AI computer → Add the Mac, Pi or iPhone*
   (*Show code*). The older status page is still available at `http://127.0.0.1:11435/` on the PC.
3. **Pair in Ægis:** *Local AI → Add another computer → Ægis AI computer*, enter address and code. Mac, server and
   iPhone share the pairing through sync – pairing once is enough. It also works in the chat: "Pair the AI computer
   192.168.178.40 with the code K7QX-M2PA".

| | |
|---|---|
| ![Add a computer](screenshots/271-ai-computer-add.png) | ![Enter address and code](screenshots/272-ai-computer-pair.png) |
| ![Paired](screenshots/273-ai-computer-paired.png) | ![Status page with paired device](screenshots/279-ai-computer-status-page-paired.png) |

Afterwards the PC appears under *Computers & models* with its hardware. Ægis downloads and deletes models there just like
on the Mac – the catalog shows what fits on the graphics card and how fast it runs.

## Who computes? Mac, AI computer or spread

The header of *Local AI* shows **Computes on**:

| Choice | What happens |
|---|---|
| **Automatic** | The fastest reachable computer with the chosen model (measured, otherwise estimated). |
| **Spread** | Every request goes to the computer with the least to do right now (on a tie the faster one). If the iPhone asks while the Mac is already writing an answer or running a deep research, the AI computer answers – both work at the same time. The model has to be on both computers; Ægis offers "load onto …". |
| **This Mac / AI PC / …** | A fixed computer. You choose the model from that computer's models. If it is off, *fallback computer* lets another one of your own computers with the same model step in (can be turned off) – never the cloud. |

![Fixed on the AI PC](screenshots/275-ai-computer-runs-on-pc.png)

![Spread: the PC is busy, the next request goes to the Mac](screenshots/277-ai-computer-distribute.png)

The choice applies to all devices (it travels with the sync): choose the AI PC on the iPhone and the Mac app computes
there too. Below every answer in the chat it says which computer produced it.

![Answer from the AI computer](screenshots/276-chat-answer-from-ai-computer.png)

In the chat: "From now on compute on the AI computer with qwen3:32b", "Spread the requests across both computers", "Use
the Mac again", "What's the state of the local AI?".

## Computer network: all devices see each other

When Mac, PC (Windows app) and other devices are connected to the server, **every device sees all the others** – not
only the server. Under *Local AI* the Mac therefore also lists the PC (subtitle "connected via the server"), and the PC
lists the Mac, each with hardware and models. A PC that is paired as AI computer and also connected to the server as an
Ægis app appears only **once**: as AI computer (directly in the home network). If it can't be reached there (on the go),
it computes via the server.

**The whole chat on the PC.** If you work on the Mac and chose the PC under *Computes on*, the Mac only sends the
question (with the conversation so far) to the PC. Knowledge search, tools, thinking and all model calls run there, with
the PC's databases (the same as on the Mac, thanks to sync). Only the steps (for display) and the finished answer come
back; the conversation is stored on the Mac. That saves a lot of time because the many intermediate steps no longer travel
back and forth one by one. Below the answer it says "on <PC name>", during the answer "computing on <PC name>". The
choice of where to compute (automatic, spread, a fixed computer) stays; whole chat runs happen with a fixed device running
Ægis. With *automatic* and *spread* your own Ægis computes and only forwards individual model calls.

Requirements: both devices sync with the server, *Local AI → Set up → Compute for iPhone and Pi* is on for both
(default), and Ægis runs on the PC (with the AI computer switched on, also with the window closed). If the PC doesn't have
the account yet (sync running), Ægis says so.

In the chat: "Compute on the PC from now on", "What's the state of the local AI?" (also shows which devices take over
whole chats).

![The Mac sees the PC via the server; fixed choice: the whole chat runs there](screenshots/321-group-mac-sees-pc.png)

![During the answer: computing on the PC](screenshots/322-group-chat-runs-on-pc.png)

![Answer from the PC, stored on the Mac](screenshots/323-group-answer-from-pc.png)

### Why not split one model across both computers?

Technically a single model can be split across several computers (each holds some of the layers). Over the network that
is almost always **slower** than one computer alone: for every generated token, intermediate results must travel between
the computers, and even a fast home network is many times slower than memory inside one machine. It only pays off when a
model fits on no single computer. Ægis gets faster by **spreading requests**: two computers answer two requests at once.

## Fine-tuning on the AI computer

If the PC has an NVIDIA graphics card with at least 6 GB, it trains too – with PyTorch and CUDA instead of MLX, otherwise
just like the Mac: LoRA, DoRA or full training, learning curve, before/after evaluation, best checkpoint, early stopping.
If the model doesn't fit into video memory at full precision, the PC automatically trains with 4-bit QLoRA.

1. **Set up the tools.** *Fine-tuning* shows the AI computer with its graphics card. *Set up* downloads Python 3.12,
   PyTorch (matching the card, RTX 50 included), Transformers and PEFT once on the PC – around 3–4 GB in
   `%LOCALAPPDATA%\Aegis KI-Rechner\training`. Ægis itself downloads nothing for this.
2. **Train.** At start, choose under *Trains on*: automatic (the first free computer the model fits on), the Mac or the
   AI computer. Ægis computes the plan for the chosen hardware.
3. **In parallel.** Each computer takes one training. Start two and the Mac trains one while the PC trains the other.

![Setting up the tools](screenshots/280-ai-computer-set-up-training.png)
![Trains on: AI PC with NVIDIA](screenshots/282-ai-computer-train-on.png)
![Mac and PC training at the same time](screenshots/283-mac-and-pc-train-at-once.png)

**How it runs.** Ægis (Mac or server) prepares the job completely – examples, settings, test questions – and sends it to
the PC. The PC downloads the base model from Hugging Face, trains, compares before and after and puts the result into its
own Ollama (adapters directly, merged models as q4_K_M). Then it deletes the example data. Progress comes back live; if
the Mac is off in between, the PC keeps training and Ægis catches up later. Before training, the PC unloads loaded Ollama
models to free video memory. The status page on the PC shows the running training.

![Live state from the AI computer](screenshots/284-training-live-from-ai-computer.png)
![Status page on the PC](screenshots/285-ai-computer-status-page-training.png)
![Done, model in the PC's Ollama](screenshots/286-training-finished-on-ai-computer.png)

**The same model on Mac and PC.** The PC continues training a LoRA model from the Mac and vice versa; finished models
reach both computers by themselves – see [Fine-tuning](fine-tuning.md#the-same-model-on-mac-and-pc).

**Why not split one training across both computers?** During training the gradients of all computers must be synchronized
after every step. Over a home network that takes longer than the step itself. Two trainings at once, one per computer,
achieve much more – for example two variants to compare.

In the chat: "Set up the training tools on the AI computer", "Train the IT security dataset on the AI computer", "What is
training where right now?".

## Security

| | |
|---|---|
| Ollama | stays on `127.0.0.1` on the PC – unreachable from the network. The status page warns if `OLLAMA_HOST` opens Ollama itself to the network. |
| Network | The AI computer only accepts requests from your own network (home network, link-local, Tailscale 100.64.0.0/10); the firewall rule is restricted the same way. |
| Pairing | 8-character code (without easily confused characters), valid for 30 minutes, usable **once**, locked after 5 failed attempts. Ægis receives an access key (256 bit). |
| Access key | The PC stores only its SHA-256. Ægis stores it AES-256-GCM encrypted (`local_hosts.token`); it travels sealed in the sync. It appears in no API response. |
| Allowed | only the Ollama endpoints Ægis needs (download, delete, list, generate, measure speed, create custom models). The AI computer refuses everything else. |
| Status page | only on the PC itself (`http://127.0.0.1:11435`), with host-name checking (against DNS rebinding); actions need a custom header (against foreign websites). |
| Unpairing | On the PC under *Paired devices* – the key stops working immediately. Ægis then reports "please pair again". |

Settings and log of the AI computer are in `%LOCALAPPDATA%\Aegis KI-Rechner` (`rechner.json`, `rechner.log`).
Uninstall via *Settings → Apps*: program, firewall rules and autostart disappear; Ollama and the models stay.

## Technical notes

- Service: `aegis/rechner/agent.py` (Python standard library only plus `aegis/localai/hardware.py`), status page
  `aegis/rechner/page.py`. Also runs on Linux and macOS: `python -m aegis.rechner`.
- API: `GET /aegis/rechner` (discover), `POST /aegis/koppeln` (code → key), with key `GET /aegis/info` (hardware, Ollama,
  load), `GET /aegis/last` (load) and the allowed Ollama `/api/*` paths (streamed).
- Ægis: `aegis/localai/service.py` (`pair_host`, settings `local_node` = `auto` | `verteilen` | computer,
  `local_fallback`), router `/api/lokal/rechner/koppeln`, chat tools `local_ai_pair` and `local_ai_choose`. The stored
  choice is device-independent: `rechner:<id>`, `geraet:<Mac>` (on the Mac itself "this Mac") or `server` (the server
  itself).
- Windows package: `desktop/windows/` (PyInstaller + Inno Setup); workflow `windows-rechner.yml` tests on real Windows:
  self-test (`--selbsttest`), silent installation with firewall rules and autostart, start, pairing, protection without a
  key, uninstall.
- Training: `aegis/rechner/training.py` (tools with uv, jobs under `/aegis/training/*`, deployment into Ollama), worker
  `aegis/finetune/cuda_worker.py` (PyTorch/PEFT, same events as MLX). Ægis distributes waiting trainings in
  `FinetuneService._dispatch_remote`; models need an `hf_repo` in the catalog.
- Tests: `tests/test_rechner.py`, `tests/test_rechner_training.py`, a real mini training `tests/torch_smoke.py` (also in
  the Windows workflow), interface `node e2e/ki-rechner.mjs` (screenshots 270–279) and `node e2e/ki-rechner-training.mjs`
  (280–287).
