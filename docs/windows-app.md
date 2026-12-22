# Ægis on a Windows PC

Since 0.36.0 Ægis also runs on a Windows PC as an app – just like on the Mac: chat, knowledge bases, research, fine-tuning
and everything else, with the data encrypted on the PC. The PC is then both **Ægis** and the **AI computer**: it computes
with its graphics card for itself and for Mac, Pi and iPhone.

![The PC appears once, as “This PC”](screenshots/304-windows-app-this-pc.png)

## Installing

1. **Build the installer** `Aegis-Setup-<version>.exe` from the repository (see [Setup guide](setup.md)):
   `pwsh desktop/windows/build-app.ps1 -Version <version>` – fetches Inno Setup 6 by itself if it is missing. Once installed,
   the PC builds new versions itself, with or without a server (see [Updates](builds.md)). The installer is not signed: Windows SmartScreen asks
   at the first start (“More info → Run anyway”).
2. The installer speaks German or English, whichever Windows uses (`/LANG=english` or `/LANG=german` sets it). It puts
   Ægis into `C:\Program Files\Aegis` – with its own Python runtime, nothing else needs to be installed.
   The **AI computer is built in** (see below); **“Download, install and start Ollama”**,
   the runtime for the models, is ticked as well: the installer fetches the official `OllamaSetup.exe` from
   ollama.com, installs it silently for the signed-in user and starts it, so *Lab → Hardware check* and *Model folder*
   can download models right away. If Ollama is still missing (unticked, no internet), *Lab → Model folder* installs it. A separately installed older “Ægis AI computer” is removed silently – the
   built-in one takes over its ID and pairings.
3. Open Ægis from the Start menu (“Ægis”), optionally from the desktop. At the first start you create the administrator
   account – or you pair the PC with your Pi under *Settings → Server & sync* and take over its state.
   After that the PC syncs with the Pi like the Mac.

An update is a new installer over the old one: an open Ægis and its AI computer are closed for it, the data stays, and the
AI computer runs again right afterwards. Uninstalling removes the program, the firewall rule and the autostart; the data
stays in `%LOCALAPPDATA%\Aegis` and `%LOCALAPPDATA%\Aegis KI-Rechner`.

## The AI computer is built in

Since 0.40.0 the PC needs no second program: the AI computer belongs to Ægis and is controlled under
**Settings → AI computer** (the tab exists only in the Windows app).

- **Switch on the AI computer** – default: on. The PC then computes with its graphics card for itself
  and for Mac, Pi and iPhone. Since 0.43.0 Ægis then **keeps running invisibly in the background** after the window is
  closed: the PC stays connected to the Pi, all devices see it, it accepts whole chat runs and keeps training. Nobody has to
  install or start a server program for that. Off: Ægis ends with the window, the PC only computes for itself.
- **Start when signing in to Windows** – default: on. Ægis then starts without a window
  at sign-in (`aegis.windows_app --hintergrund`), so the PC is available even if nobody opens Ægis. Off: only after Ægis has
  been opened once (and then until signing out).
- **Via the Pi** shows whether the PC is connected to the Pi and which devices it sees there.
- Below: hardware, Ollama (with *Install Ollama* / *Start Ollama* if needed), whether fine-tuning works, how many
  devices are paired – and the **address and pairing code** to add the Mac or Pi.

In the chat: “Is the AI computer running on this PC?”, “Turn off the AI computer”, “Don’t start the AI computer at sign-in
any more”, “Install Ollama”.

![Settings → AI computer](screenshots/320-windows-app-ai-computer-settings.png)

Technically the AI computer is the same as before (`aegis.rechner`, port 11435, for the direct connection in the home
network), only started with the app’s Python runtime (`pythonw.exe -I -m aegis.rechner --hintergrund`, its own invisible
process). The autostart is an entry “Aegis KI-Rechner” under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`; since
0.43.0 it starts Ægis without a window, and Ægis starts the AI computer. The setting applies only to this PC
(`%LOCALAPPDATA%\Aegis\ki-rechner.json`) and does not travel to Mac and Pi through the sync.

## How the app is built

- **Window:** Ægis opens in its own Microsoft Edge window (without an address bar, with its own profile under
  `%LOCALAPPDATA%\Aegis\fenster`, separate from the normal browser). Without Edge, Ægis uses Chrome.
- **No open port:** the backend only listens on `127.0.0.1`. Every request needs a key that the app creates anew at every
  start. The window receives it via a one-time code as a cookie (HttpOnly, SameSite=Strict) – the key never appears in an
  address, and other programs or web pages on the PC cannot reach Ægis.
- **Lifetime:** if the AI computer is on (default), Ægis keeps running in the background after the window is closed, so Mac,
  Pi and iPhone can use the PC. If it is off, Ægis ends with the window. Starting from the Start menu opens a window to the
  running Ægis (with a fresh one-time code, even if Ægis was started without a window at sign-in). To quit completely:
  turn off the AI computer and close the window.
- **Data:** `%LOCALAPPDATA%\Aegis\data`, every database AES-256 encrypted (SQLCipher). The log is under
  `%LOCALAPPDATA%\Aegis\logs` (Start menu → *Ægis log*).

## The PC as Ægis and AI computer at once

Ægis recognises the AI computer on the same PC and pairs it by itself at the first start – without typing a code, under the
address in the home network, so the pairing also applies to Mac, Pi and iPhone. Under *Local AI* the PC then
appears **once**, as “This PC” with its graphics card and its models. If the same AI computer was accidentally
paired twice, Ægis shows it only once as well.

In fine-tuning the app trains with its own graphics card (through the AI computer, PyTorch with CUDA). On the Mac and the Pi
the same PC keeps the name you gave it when pairing.

![Fine-tuning on the PC](screenshots/305-windows-app-fine-tuning.png)

## The same model on Mac and PC

Mac and PC can train two different models at the same time – or the same one:

- **Continue training across machines.** A LoRA model from the Mac can be trained further on the PC and vice versa. Ægis
  fetches the adapter from the machine that trained it and converts it (MLX ↔ PEFT, lossless). DoRA and full training stay
  on the machine that trained them.
- **Finished models everywhere.** When a training is finished, the model automatically goes to the other machine as well –
  from the Mac into the PC’s Ollama and from the PC into the Mac’s Ollama. The training page shows under *Also on*
  where the model is already available. To turn off: *Fine-tuning → Finished models on all computers*.
- **Using the PC’s model on the Mac.** Under *Local AI → Computes on* choose the PC: the whole chat then runs
  on the PC and only the answer comes back (see [Computer network](ai-computer.md#computer-network-all-devices-see-each-other)).

More: [Fine-tuning → The same model on Mac and PC](fine-tuning.md#the-same-model-on-mac-and-pc).

## For developers

- Start: `pythonw.exe -I -m aegis.windows_app` (shortcut from the installer). `--ohne-fenster` starts only the backend and
  writes the start link into `app.json` (for the test in the Windows workflow).
- Build: `pwsh desktop/windows/build-app.ps1 -Version <v>` (own Python runtime from python-build-standalone with a verified
  checksum, all packages as ready-made wheels, self-test of SQLCipher and the AI computer, Inno Setup; `build.ps1` installs
  Inno Setup). The workflow first installs the former separate AI computer, then Aegis-Setup, checks the switch-over (old
  program gone, ID kept), the firewall, that the app starts and pairs its AI computer by itself, the switch in the settings,
  the encrypted database, that the AI computer survives the window, and uninstalling.
- Tests: `tests/test_windows_app.py`, `tests/test_rechner_eingebaut.py` (built-in AI computer, switch, chat),
  `tests/test_rechner.py` (self-pairing), `tests/test_adapters.py`, `tests/test_rechner_training.py` (models across
  machines), interface: `node e2e/windows-app.mjs`.
