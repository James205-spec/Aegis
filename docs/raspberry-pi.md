# Ægis on a Raspberry Pi – and as an app on the phone

A Raspberry Pi is enough as an Ægis server for a small team. The language models run at Mistral (or another provider) in
the cloud, or on your own computers; the Pi holds the encrypted databases, searches the company knowledge and serves the
web interface, the phone app and the Telegram bot.

You only need a server once several devices should share the same Ægis – see [Getting started](setup.md).

## What you need

| | Recommendation |
|---|---|
| Device | Raspberry Pi 4 or 5 with **2 GB RAM or more**. Pi 3 and Zero 2 W work too but are slow at reading large PDFs. |
| System | **Raspberry Pi OS Lite (64-bit)** – choose it in the [Raspberry Pi Imager](https://www.raspberrypi.com/software/) and set up SSH, user and Wi-Fi there right away. 32-bit systems aren't supported. |
| Storage | A good microSD card (A2) is enough; an SSD on the USB 3 port is faster and lasts longer. |
| Network | Cable or Wi-Fi. For access on the go: Tailscale or your own domain (see below). |

Idle, Ægis needs about 100 MB of memory. All Python packages are available prebuilt for ARM64 – nothing is compiled on the
Pi. Any other 64-bit Debian or Ubuntu machine works the same way.

## The Pi as central server for Mac and iPhone

This turns the Pi into the Ægis server for all devices – reachable only through your Tailscale network, with the data that
used to live in the Mac app:

1. **Install on the Pi** (Tailscale variant, see below):

   ```bash
   sudo apt install -y git
   git clone https://github.com/jamiefrenzel05-spec/Aegis.git && cd Aegis
   sudo ./deploy/install.sh --tailscale
   ```

   If Tailscale isn't on the Pi yet, the script offers to install it and shows a sign-in link for your tailnet. At the end
   it shows the **address** (e.g. `https://aegis-pi.tail1234.ts.net`) and a **transfer code** like
   `K7QM-2XPA-9RTF-WD4H-NB3E`.

2. **Transfer the data from the Mac:** in the Mac app *Settings → Server → "Move to the Raspberry Pi"*, enter
   address and code, *Transfer data*. Accounts, passwords, settings and API keys, knowledge databases with all
   documents, conversations, tasks, jobs and research case files land on the Pi. Everything stays as it was on the Mac.
   *Keep syncing afterwards* is preselected: the Mac app is then paired with the Pi (see
   [The Mac computes itself, the Pi serves the iPhone](#the-mac-computes-itself-the-pi-serves-the-iphone-sync)).

   ![Migration with sync](screenshots/120-move-with-sync.png)
   ![Migration done, sync set up](screenshots/121-move-sync-set-up.png)

3. **Connect the iPhone:** open the address in Safari, sign in and add it via *Share → Add to Home Screen* as an app. If
   you'd rather have the Mac app work directly against the Pi (without its own backend), untick *Keep syncing afterwards*
   and then choose *Connect the Mac app to the server now*.

   ![The same data on the iPhone](screenshots/83-phone-pi.png)

Without Mac data, simply open the address and set up Ægis from scratch; the code then expires unused.

### The Mac computes itself, the Pi serves the iPhone (sync)

The paired Mac app works with its **own backend** – chat, knowledge search, research and voice compute on the Mac, which
is much faster than over the network and also works on the go without a connection. The iPhone (and any browser) uses the
Pi, which computes for them. Both sides stay in the same state:

- **What is synced:** conversations, tasks, jobs, reminders, knowledge databases (documents including text chunks and
  vectors – nothing is indexed twice), research case files, WhatsApp analyses, accounts (passwords only as Argon2id hashes),
  all settings and **API keys**. Change a key in one place and it applies everywhere shortly after.
- **When:** a few seconds after every change on the Mac and every 15 seconds (fetching changes from the Pi).
  *Settings → Server → Sync now* syncs immediately.
- **Conflicts:** per entry the newest change wins. New entries from both sides are both kept.
- **Pi unreachable:** Ægis keeps working normally on the Mac; the settings show how many changes are waiting, and sync
  catches up as soon as the Pi is back.
- **Only on the Pi:** reminders, scheduled jobs and the Telegram bot – otherwise they would run twice. The Pi sends
  notifications from the Mac app to the iPhones.
- **Stays on each device:** sign-ins, push subscriptions and the Pi's notification key, sanctions lists (each side
  downloads them itself).
- **Large WhatsApp chats arrive completely:** parents travel before their children – the chat before its messages, the
  message before its image. Anything that still has to wait for its chat waits up to 14 days instead of being discarded.
- **Catch up on everything:** daily and on request (*Settings → Server → Catch up on everything*, in the chat "Please catch
  up on everything missing on the Pi") the Mac app compares every entry of all databases with the Pi. What the Pi is
  missing it sends again; what the Mac is missing it fetches specifically.

![Sync in the Mac app](screenshots/124-mac-sync-status.png)

| iPhone (Pi): messages missing | Mac: catch up on everything | iPhone (Pi): complete again |
|---|---|---|
| ![](screenshots/340-phone-whatsapp-something-missing.png) | ![](screenshots/342-mac-caught-up.png) | ![](screenshots/343-phone-whatsapp-complete.png) |

| Mac: task from the iPhone | iPhone: task from the Mac | Pi: paired Mac apps |
|---|---|---|
| ![](screenshots/122-mac-task-from-iphone.png) | ![](screenshots/123-iphone-task-from-mac.png) | ![](screenshots/125-pi-paired-devices.png) |

**Ægis already runs on the Pi** (without migration)? In the Mac app *Settings → Server → Sync with an existing Pi*: address, e-mail and password of an **administrator on the Pi**. The Mac app takes over the Pi's state; its
previous data stays as a backup in the data folder (`vor-uebernahme-…`). Then sign in with your account from the Pi. Further
Macs are paired the same way – all of them sync with each other through the Pi.

**Sync security:** pairing requires an administrator account (the device receives all data); failed attempts lock like at
sign-in. Every Mac app gets its own random secret – stored on the Pi only as a SHA-256 hash for verification, on the Mac
AES-256-GCM encrypted. Under *Settings → Server* on the Pi every device can be unpaired. API keys and other encrypted
fields additionally travel with AES-256-GCM under a key derived from this secret and are stored on each side with that
side's own master key. Sync requires HTTPS; unencrypted HTTP only to Tailscale IP addresses (WireGuard encrypts there
anyway). *Disconnect* ends the sync; the data stays on both sides.

### How secure the migration is

| | |
|---|---|
| Transfer code | 20 characters from 32 letters and digits (100 bits of randomness), valid for 24 hours, usable only once, locked after 5 wrong attempts. Readable only by the `aegis` account in `/var/lib/aegis/uebernahme.json`. |
| Only onto fresh servers | If the Pi already has accounts, it refuses. Replacing only works with `sudo ./deploy/install.sh --transfer`; the previous data then stays in `/var/lib/aegis/vor-uebernahme-…`. |
| End-to-end encrypted | The Mac app copies every database with SQLCipher into a new file encrypted with a **one-time key** (AES-256). This key and the SHA-256 checksums are in an envelope sealed with AES-256-GCM under a key derived from the code with scrypt. Anyone reading the connection – even with an unverified certificate – can't open any of it. |
| On the Pi | Verifies every file, re-encrypts every database with **its own** master key (`/etc/aegis/master.key` stays unchanged) and API keys field by field with AES-256-GCM. Nothing is stored in plain text on the card. The Pi takes over the data without a restart. |
| Sign-ins | Aren't transferred. On the Pi everyone signs in once with their existing password. |

New code, e.g. because the old one expired: `sudo ./deploy/install.sh --transfer` (replaces existing data with a backup)
or only the code: `cd /opt/aegis/app && sudo -u aegis AEGIS_DATA_DIR=/var/lib/aegis /opt/aegis/venv/bin/python -m aegis.migration code`.

### Only within the Tailscale network

With `--tailscale` Ægis is reachable exclusively for devices in your tailnet:

- Ægis listens only on `127.0.0.1`. `tailscale serve` (deliberately **not** Funnel) accepts requests from your Tailscale
  devices and passes them on – no port is open in the home network or on the internet.
- If the home-network variant with Caddy was set up before, the script switches it off.
- The connection is encrypted by Tailscale (WireGuard) and additionally HTTPS with a valid certificate for the `*.ts.net`
  name. Use the name rather than the bare `100.x` IP: only the name has a certificate, and only then do app installation
  and notifications work on the iPhone.
- Every device signs in with account and password as usual; roles and permissions apply unchanged.
- Mac and iPhone need the Tailscale app and must be signed in to the same tailnet.

To check whether a device reaches the Pi: open `https://<name>.<tailnet>.ts.net/api/server-info` in the browser – it says
`"app": "aegis"`.

## Installation in three commands

Sign in to the Pi via SSH, then:

```bash
sudo apt install -y git
git clone https://github.com/jamiefrenzel05-spec/Aegis.git && cd Aegis
sudo ./deploy/install.sh
```

The script

- installs Python, Caddy (for HTTPS) and local text recognition for scans,
- creates the system account `aegis` and copies Ægis to `/opt/aegis`,
- creates the **master key** in `/etc/aegis/master.key` (readable only by root, separate from the data in `/var/lib/aegis`),
- sets Ægis up as a hardened systemd service that starts at boot,
- provides HTTPS and finally shows the addresses at which Ægis is reachable.

Then open `https://raspberrypi.local` (or your Pi's name) in the browser and create the administrator account. This takes
the **setup code** the script prints at the end – so nobody else in the network can become the administrator first. It is
also in `/etc/aegis/aegis.env` (`sudo grep SETUP /etc/aegis/aegis.env`) and has no meaning once the account exists.

> **Back up the master key!** Show it with `sudo cat /etc/aegis/master.key` and keep it in a safe place, e.g. your
> password manager. Without it the encrypted databases can't be restored.

### HTTPS: which variant?

For Ægis to be installable as an app on the phone, all browsers require a secure connection. The script offers four
variants:

| Command | For | What to do |
|---|---|---|
| `sudo ./deploy/install.sh` | Only within the company or home network | Every device trusts the Pi's certificate once (see below). |
| `sudo ./deploy/install.sh --tailscale` | Also on the go, without port forwarding | Set up [Tailscale](https://tailscale.com) on the Pi and phones, switch on MagicDNS and HTTPS in the Tailscale admin console. Valid certificate, nothing to install. |
| `sudo ./deploy/install.sh --domain ai.example.com` | Publicly reachable | The domain points to your connection, ports 80 and 443 are forwarded to the Pi. Caddy gets the certificate from Let's Encrypt. |
| `sudo ./deploy/install.sh --http-only` | Just for trying out | Without HTTPS – usable in the browser but not installable as an app. |

More options: `--no-ocr` (no local text recognition, saves ~60 MB; scans are then read by Mistral OCR), `--port 8000`,
`--transfer` (new transfer code to take over data from the Mac again).

### Trusting the certificate (home network variant)

Caddy runs its own small certificate authority on the Pi. Every device has to trust it once:

**iPhone / iPad**
1. In Safari open `http://raspberrypi.local/certificate` and tap "Allow".
2. *Settings → Profile Downloaded → Install.*
3. *Settings → General → About → Certificate Trust Settings*: switch on the certificate "Caddy Local Authority".

**Android**
1. Open `http://raspberrypi.local/certificate`; the file is downloaded.
2. *Settings → Security → Encryption & credentials → Install a certificate → CA certificate* and choose the file.

**Windows / macOS**: open the file by double-clicking and install it as a trusted root certification authority (macOS: set
"Always Trust" in Keychain Access).

At the end of the installation the script shows the certificate's fingerprint – compare it on the device before trusting
it. If the phone doesn't find `raspberrypi.local`, the IP address the script shows works too
(`http://192.168.…/certificate`).

## Ægis as an app on the phone

1. Open Ægis in the browser and sign in.
2. **iPhone (Safari):** share icon → *Add to Home Screen* → *Add*.
   **Android (Chrome, Samsung Internet):** Ægis shows "Install Ægis as an app"; alternatively menu ⋮ → *Install app*.
   **PC (Chrome, Edge):** the "Install" icon in the address bar or *Profile → Ægis as an app*.

As an app, Ægis starts full screen from the home screen – without the browser bar, with its own tab bar (chat, knowledge,
tasks, jobs, more), a swipe gesture for the menu and a badge on the app icon for new notifications. Via *Share*, texts,
links, PDFs, Word, Excel and image files can be sent to Ægis straight from other apps; they land in the input field of a
new chat.

**Notifications:** open Ægis from the home screen and tap "Turn on" (iPhone from iOS 16.4) – then Ægis reaches you when
it needs you. Details: [Notifications and iPhone](notifications.md). On the Mac you enter the Pi in the app under *Ægis →
Connect to an Ægis server …* ([Mac app](mac-app.md)).

The app shell is stored on the device, so Ægis starts immediately even on a bad network and shows a notice instead of an
error page when offline. **Company data is never cached on the device** – answers, documents and tasks always come fresh
and encrypted from the Pi. When there is a new version, Ægis offers "Update".

## Operation

| Task | Command |
|---|---|
| Status | `systemctl status aegis` |
| Live log | `journalctl -u aegis -f` |
| Restart | `sudo systemctl restart aegis` |
| Update | automatic, see below. By hand: `cd Aegis && git pull && sudo ./deploy/install.sh` – data, keys and HTTPS choice stay |
| Check for updates now | in Ægis *Settings → Server & sync → Check for updates now* or `sudo systemctl start aegis-update` |
| Update log | `journalctl -u aegis-update` |
| Custom settings | in `/etc/aegis/aegis.local.env`, e.g. `AEGIS_MAX_UPLOAD_MB=100`, then restart |
| Remove | `sudo ./deploy/install.sh --uninstall` – data and keys are kept |

**Backup:** connect a USB disk once with `sudo ./deploy/install.sh --backup-disk /dev/sda1` and choose it in *Settings → Backup*. From then on Ægis writes an encrypted backup every night and proves once a week that it can be restored:
[backups.md](backups.md).

**Service security:** Ægis runs as its own account without login rights, may only write its data directory
(`ProtectSystem=strict`) and receives the master key via systemd credentials in memory only. Behind HTTPS Ægis listens
exclusively on `127.0.0.1`; session cookies are only sent over encrypted connections.

## Automatic updates

If you install Ægis from a Git clone (`git clone …` and `sudo ./deploy/install.sh`), there is nothing more to do: the Pi
fetches new versions by itself.

**Flow** (`deploy/selbst_update.py`, started by `aegis-update.timer`):

1. **Every 15 minutes** (and 5 minutes after boot) the Pi asks GitHub for the newest state of its branch (`main`) – without
   a GitHub build, see [Updates](builds.md). Only what changed is downloaded; a shallow clone (`--depth=1`) stays shallow.
   Git runs as the owner of the clone – their deploy key and `~/.ssh/config` apply as with a manual `git pull`. Very fresh
   commits get 10 minutes so that related pushes arrive together. To install only explicit releases (tags `vX.Y.Z`), add
   `QUELLE=freigabe` to `/etc/aegis/update.conf`.
2. **Wait briefly:** if Ægis is writing an answer, or a scheduled job, an OSINT research, a training on the Pi or a longer
   transfer is running, the update waits – at most 6 hours.
3. **Install:** clone to the new state, then `install.sh --auto`. The installer also places the source bundle
   (`quellstand.tar.gz` with SHA-256 and `aegis/STAND` = commit) next to the program – Mac and PC fetch it and build
   themselves from it. System and Python packages are only touched when something changed (saves time and data). Right
   before the restart the installer stops Ægis and backs up the databases (`aegis.db`, `kb/*.db`) to
   `/var/lib/aegis-update/sicherung` (root only). The previous program version stays as `/opt/aegis/app.alt`. Ægis runs
   database migrations at start as always.
4. **Check:** does Ægis report the new version and does the service then run stably for 20 seconds (no crash, no restarts
   by systemd)?
5. **Roll back if not:** if the new version doesn't compile, doesn't install or doesn't start cleanly, the Pi rolls back by
   itself – old program version, databases from the backup, unit and settings –, restarts Ægis and resets the clone. The
   faulty version is skipped until a newer one appears.

Administrators get a notification after every update ("updated to …" or "update failed, old version keeps running"). The
state is shown under *Settings → Server & sync → Automatic updates*: installed and newest version, last check,
next check, history, error reason. Updates can also be **triggered now** or **paused** there. In the Mac app paired with the
Pi the same place shows the Pi's state, and the chat works too: "Is the Pi up to date?", "Check for updates now", "Pause
updates".

| What | Where |
|---|---|
| Update settings | `/etc/aegis/update.conf` (clone, branch, port – written by `install.sh`) |
| Status for Ægis | `/var/lib/aegis/selbst-update/status.json` |
| Backup, internal state | `/var/lib/aegis-update/` (root only) |
| Switch off | `sudo ./deploy/install.sh --no-auto-update` (back on: `--auto-update`) |

**Security:** the update runs as root; Ægis itself gets no additional rights for it. The service account `aegis` can only
create a file that requests a check (`aegis-update.path`) or pauses – *what* gets installed is decided solely by the branch
on GitHub. Root writes the status so that planted links aren't followed. Local changes in the clone are stashed instead of
being overwritten.

## Alternative: Docker

On a Pi with Docker the container works too – the image is built for ARM64:

```bash
./deploy/docker.sh --domain raspberrypi.local     # with HTTPS (own certificate)
./deploy/docker.sh --network                      # HTTP only on port 8000
```

The script creates the keys in `~/aegis/.env` (keep a copy) and prints a link with the setup code; see
[Setup guide](setup.md#docker). By hand: `AEGIS_MASTER_KEY=… docker compose up -d`.

The image can also be built for the Pi on a faster machine: `docker buildx build --platform linux/arm64 -t aegis .` Without
local text recognition it gets smaller: `--build-arg OCR=0`.

## Local language models?

On the Pi itself language models are very slow. Run Ollama on a computer with a graphics card in the same network instead –
see [Local AI](local-ai.md) and [AI computer](ai-computer.md) – or enter any OpenAI-compatible endpoint under *Settings → Keys & access → Own provider*.

## Verified

- All tests run on ARM64 (emulated, Python 3.11 as on Raspberry Pi OS Bookworm): `python -m pytest`.
- `deploy/test-install.sh` runs installation, HTTPS with its own certificate, migration from a second Ægis onto the
  installed service, update and uninstall in a fresh container.
- `python -m pytest tests/test_migration.py` checks the migration (code, envelope, wrong codes, tampered files,
  re-encryption, crash in the middle of the migration); `node e2e/umzug.mjs` runs it in the browser with two real servers.
- `python -m pytest tests/test_sync.py` checks sync with two Ægis instances (both directions, same IDs on both sides, newest
  change wins, deleting, API keys only encrypted in transit, knowledge databases, pairing with an existing Pi, unpairing,
  Pi offline); `node e2e/abgleich.mjs` shows background sync Mac ↔ Pi ↔ iPhone with two real servers.
- `deploy/test-selbst-update.sh` checks the self-update in a container with real systemd: shallow clone of a normal user,
  installation, new version via "check now" in Ægis and via the timer, a version with a syntax error and a crashing version
  (both are rolled back, the data stays), pausing, switching off. `python -m pytest tests/test_selbst_update.py
  tests/test_server_update.py` covers the individual cases.
- Not yet verified: real Raspberry Pi hardware, Tailscale and Let's Encrypt (they need a real network).
