# Setup guide

Ægis starts on your own computer. A server is optional and only needed for the phone on the go, for several people or
for things that should run around the clock. This guide follows the same order as the
[setup video](media/setup.mp4) (2:18).

> The interface speaks English and German: each account picks its language, and the first start asks for it. This guide
> uses the English menu names.

[![Setup video](media/setup-poster.jpg)](media/setup.mp4)

## 1. Install the app on your computer

Clone the repository once:

```bash
git clone https://github.com/jamiefrenzel05-spec/Aegis.git && cd Aegis
```

| Platform | Command | Result |
|---|---|---|
| **macOS** (Apple silicon or Intel) | `desktop/macos/build.sh --install` | `Ægis.app` in */Applications* with its own Python runtime. Needs only the Xcode Command Line Tools (`xcode-select --install`). Details: [Mac app](mac-app.md) |
| **Windows 10/11** | `powershell -ExecutionPolicy Bypass -File desktop/windows/build-app.ps1` | `dist\windows\Aegis-Setup-<version>.exe`; run it to install Ægis with its own Python runtime and Ollama. Fetches [Inno Setup 6](https://jrsoftware.org/isinfo.php) by itself if it is missing. Details: [Windows app](windows-app.md) |
| **Any OS with Python 3.11+** | `python -m venv .venv && source .venv/bin/activate`<br>`pip install -r requirements.txt && python -m aegis` | Ægis in your browser at <http://127.0.0.1:8000> |
| **Docker** (x86-64, ARM64) | `curl -fsSL https://raw.githubusercontent.com/jamiefrenzel05-spec/Aegis/main/deploy/docker.sh \| sh`<br>or from the clone: `./deploy/docker.sh` | Ægis at <http://localhost:8000>, reachable only from this computer. Prints a link with a one-time setup code. [Options](#docker) |

The Mac and Windows apps start the backend only while the app is open, bind it to `127.0.0.1` and use a new access key
at every start – nothing is reachable from the network. All environment variables are listed in
[`.env.example`](../.env.example).

**Updates:** the Mac and Windows apps update themselves, with or without a server (see [Updates](builds.md)). With plain
Python run `git pull` and start Ægis again.

### Docker

`deploy/docker.sh` works on macOS, Linux and Windows (inside WSL). It needs Docker with Compose, nothing else. It downloads
Ægis to `~/aegis`, creates the master key and a setup code in `~/aegis/.env`, builds the image and starts it. **Keep a copy
of that `.env` file:** without the key in it nobody can open your data. Run the same command again to update.

| Option | |
|---|---|
| `--ollama` | also run Ollama for local models in its own container (processor only) |
| `--network` | reachable from the whole home network, but unencrypted |
| `--domain ai.example.com --mail it@example.com` | HTTPS with a Let's Encrypt certificate; without `--mail` with an own certificate |
| `--port 9000` · `--slim` · `--stop` | other port · smaller image without OCR and ffmpeg · stop Ægis, data stays |

With `curl … | sh` options go behind `sh -s --`. The one-line download needs a public repository; while it is private, clone it
and run `./deploy/docker.sh`. An Ollama that already runs on the same computer is found by itself on macOS and Windows. On
Linux it only answers containers when started with `OLLAMA_HOST=0.0.0.0`, which also opens it to the network.

## 2. Create the administrator account

Whoever opens a fresh Ægis first becomes its administrator. With Docker and the Linux installer that takes the setup code
from the end of the installation (Docker prints a link that fills it in; ten wrong tries lock it for 15 minutes).

On first start Ægis asks for name, e-mail address and a password (at least 10 characters, letters plus digits or symbols).
Only an Argon2id hash of the password is stored. This first account is the administrator; more accounts and roles
(*Administrator*, *Team lead*, *Employee*) are managed under *Users*.

After that a **guided start** opens: name and language, an AI (key, local model or demo mode), and a first question to try.
Choosing an AI also sets the matching models for knowledge search and voice. You can leave it at any point and reopen it at
`#/einrichten`. The next section describes the same choices in detail.

![Guided start: choosing an AI](screenshots/1366-setup-ai.png)

## 3. Connect an AI

Choose one – you can change it any time and combine them.

**An API key.** *Settings → Keys & access* holds every key in one place, grouped
by purpose. Open **Mistral AI** (the default: chat, embeddings, OCR, voice and image analysis), **OpenAI**, **Anthropic**
or **Own provider** (any OpenAI-compatible endpoint such as vLLM or Azure), paste the key and click
*Save & check*. Each key shows its state – checked, saved but unchecked, not working, service
unreachable or missing – what it is for, where to get it and what it costs. Keys are stored AES-256-GCM encrypted, never
shown again and only sent in headers. The default model is set under *Settings → Models & providers*; Ægis uses
`ministral-14b-2512` unless you change it.

**A local model.** *Lab → Local AI* scans your hardware, shows which models fit and how fast they run,
installs Ollama if needed and downloads models. Switch to **Local** and chat, Telegram and all evaluations run
on your own machine. Details: [Local AI](local-ai.md), [AI computer](ai-computer.md), [Fine-tuning](fine-tuning.md).

**The demo mode.** Under *Models & providers* choose *Demo mode* as the default provider and under *Knowledge & OCR* the
embedding *Local*. Everything then runs offline and free. The demo mode is not a language model: it searches your knowledge bases and the web and returns the matching passages verbatim with sources. Most screenshots in this
repository were made this way.

That is all you need. The sections below configure the individual areas – do them when you use the area.

## 4. Optional: add a server

Add a server when you want Ægis on your phone on the go, accounts for other people, or scheduled jobs, Telegram and the AI
radar to keep running while your computer is off. A Raspberry Pi 4 or 5 is enough for a small team.

On Raspberry Pi OS (64-bit), Debian or Ubuntu:

```bash
git clone https://github.com/jamiefrenzel05-spec/Aegis.git && cd Aegis
sudo ./deploy/install.sh --tailscale        # reachable only inside your tailnet (recommended)
sudo ./deploy/install.sh                    # HTTPS in your home network
sudo ./deploy/install.sh --domain ai.example.com   # public domain with a certificate
```

The installer sets up the service, the master key, HTTPS, automatic updates from `main` and – with `--tailscale` –
Tailscale. At the end it prints the address and a **one-time transfer code** (valid for 24 hours).

In the app open *Settings → Server & sync*, enter the address and the code and click
*Transfer data*. Every database travels AES-256 encrypted with a one-time key that is itself protected
by the code; the server re-encrypts everything with its own master key. Leave *Keep syncing afterwards*
on: your Mac or PC keeps computing locally and syncs with the server in the background – API keys and settings included.
A Windows PC can also join an existing server under *Settings → Sync*.

**Phone:** open the server address in Safari or Chrome and add Ægis to the Home Screen. It then runs full screen like a
native app; notifications can be turned on under *Profile*. Details, certificates, updates and backups:
[Raspberry Pi and phone](raspberry-pi.md), [Notifications](notifications.md).

## Configure the areas

**Knowledge bases.** *Knowledge → New knowledge base*, grant roles, drop files. The state
changes from *Indexing …* to *Indexed*. ZIP archives are unpacked; skipped files (programs,
empty or password-protected files) are listed afterwards and a whole archive can be removed with one click. Limits:
`AEGIS_MAX_UPLOAD_MB` per file (default 50) and `AEGIS_MAX_UNZIP_MB` for the unpacked content of an archive (default 500).
After changing the embedding model, *Re-index* converts the database. Details:
[Knowledge routing](knowledge-routing.md).

**OCR.** Scanned PDFs and images are read with Mistral OCR (`mistral-ocr-latest`). Without a Mistral key Tesseract is
used if installed (included in the Docker image).

**Telegram.** Create a bot with `@BotFather` (`/newbot`), enter the token under *Keys & access → Telegram bot* and
activate it. Users link their account under *Profile → Connect Telegram* with a one-time code. Set *Public address*
to the URL of your Ægis – it is used for source links. The commands have German names,
for example `/neu` (new chat), `/todos`, `/auftraege` (jobs), `/gedaechtnis` (memory), `/wissen` (knowledge),
`/suche term` (search), `/akten` (case files), `/team`, `/status` and `/stop`; `/help` explains them all. Admins upload
documents with the caption `/wissen <knowledge base>`. Telegram runs while the app is open – or always, on a server.

**Web search.** *Settings → Web search*: DuckDuckGo works without a key; Brave Search and Tavily need one, SearXNG the
address of your own instance (then no search leaves your network). Only the search term is sent.

**Research (OSINT).** *Settings → Research (OSINT)* decides which roles may research (default: administrators and
team leads), when results and case files are deleted, and loads the sanctions lists. For the commercial register, add the
key of your [OpenRegister](https://openregister.de) account (free tier with 500 query points a month; a full company check
costs 31 points, 21 without financial statements). Without it the company check runs with the other sources. Optional:
an AI analysis model (empty = chat model), a vision model for website images, a Google Cloud Vision key for reverse image
search (1,000 images a month free), a free Mapillary token for street photos, and how far Ægis follows leads
(*Follow-up research*: off, normal, thorough). Every source can be switched off. Legal framework: see the
[README](../README.md#research-legal-framework).

**Voice.** *Settings → Voice* picks the models for listening (`voxtral-mini-latest`), thinking
(`magistral-medium-latest` or the chat model) and speaking (`voxtral-mini-tts-3-0` with a built-in or your own voice).
The Mistral key is enough. A free [local voice](voice.md) reads answers aloud without any key. The microphone works in the browser only over HTTPS (the server installer sets it up) or in the
apps. Recordings are only sent for transcription and never stored.

**E-mail.** With SMTP credentials (*Keys & access → Email*) Ægis gets the *send e-mail* tool; otherwise it only
writes drafts. Mails from Apple Mail, Outlook or Thunderbird on your computer: see [E-mail](email.md).

**More areas:** [AI team](ai-team.md), [WhatsApp agent](whatsapp.md), [Well-being](wellbeing.md), [AI radar](ai-radar.md),
[Terminal](terminal.md), [Desktop access](desktop-access.md), [Trading](trading.md),
[Safety override](safety-override.md).

## Back up

Back up the master key **separately** from the data folder. Without it the encrypted databases cannot be recovered.

| | Data | Master key |
|---|---|---|
| Mac app | `~/Library/Application Support/Aegis/data` | `master.key` in the data folder |
| Windows app | `%LOCALAPPDATA%\Aegis\data` | `master.key` in the data folder |
| Python / Docker | `AEGIS_DATA_DIR` (default `./data`) | `data/master.key` or `AEGIS_MASTER_KEY` |
| Server | `/var/lib/aegis` | `/etc/aegis/master.key` |

On the server, stop Ægis briefly for a consistent copy:
`sudo systemctl stop aegis && sudo tar czf aegis-$(date +%F).tar.gz -C /var/lib aegis && sudo systemctl start aegis`.
