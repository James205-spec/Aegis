# Ægis as a Mac app

On the Mac, Ægis runs as a real app: `Ægis.app` in *Applications*, with its own Dock icon, native menus and dialogs.
There is **no permanent server**: the backend starts when the app opens and ends with it. Everything inside the window
follows the language of your account. The menu bar and the app's own dialogs follow macOS: German on a German Mac, English
everywhere else. To choose another language just for Ægis: *System Settings → General → Language & Region → Applications*.

![The window shows the same interface as in the browser](screenshots/1430-readme-start.png)

## What happens when it opens

1. The app creates a new random **access key** (256 bit) and starts the bundled backend (`python -m aegis.desktop`).
2. The backend binds to **127.0.0.1** only – no port is reachable from the network, not even in your own Wi-Fi. If the
   last used port is taken, it picks a free one.
3. Every request must carry the access key. The app puts it into its own window as a cookie; other programs on the Mac
   and websites in the browser only get `403` without it. Requests with a foreign host name (DNS rebinding) are
   rejected as well.
4. On quit (⌘Q) the app stops the backend cleanly and the databases are closed. If the app
   crashes, the backend notices that its app is gone and exits within a second. Closing the window doesn't quit Ægis: running
   answers, research and trainings go on, a click on the Dock icon brings the window back.

Telegram (long polling, no open port) and scheduled jobs run while the app is open.

## Data and security

| | |
|---|---|
| Data | `~/Library/Application Support/Aegis/data` (folder mode 700) |
| Encryption | every database SQLCipher with **AES-256**, API keys additionally AES-256-GCM |
| Master key | `…/Aegis/data/master.key` (mode 600) – **back it up separately**, without it the data is lost |
| Passwords | Argon2id hashes only |
| Logs | `~/Library/Logs/Aegis/backend.log` and `app.log` (menu *Help → Open log*) |

A second backend on the same data is refused. Downloads (reports, charts, appointments) are saved via "Save as",
links to the internet open in the default browser.

## Saving files on the Mac (Ægis folder)

Ægis can put files it creates for you straight onto the Mac – without "Save as". Say in the chat or on Telegram, for
example, "Create the offer as a Word file and put it on my computer" or "Put the notes under *Customers/Miller* on my Mac".
The tool behind it is called **Save on the computer**.

![File saved in the Ægis folder](screenshots/70-files-mac-chat.png)

| | |
|---|---|
| Folder | `~/Documents/Ægis` (on the first save macOS asks once for access to "Documents") |
| Other folder | menu *File → Choose Ægis folder …* or *Profile → Storage on the computer* – takes effect immediately |
| Open | menu *File → Open Ægis folder* (⇧⌘O), "Show in Finder" in the answer |
| Allowed | documents, spreadsheets, presentations, images, appointments (pdf, docx, xlsx, pptx, csv, md, txt, json, html, ics, png, jpg, svg …) |
| Never | programs, scripts, installer packages, macro files (`.app`, `.command`, `.sh`, `.pkg`, `.docm` …) |

Ægis writes **only into the Ægis folder** and its subfolders (at most three levels): paths, `..`, hidden file names and
links leading out of the folder are rejected. Existing files are **never overwritten** – `Angebot.docx` becomes
`Angebot 2.docx`. Every saved file is listed under *Profile → Storage on the computer* with path and time.

![Saved files in the profile](screenshots/71-files-profile.png)

**Ægis on a Raspberry Pi or another server:** then the backend doesn't run on the Mac. The file waits until a device
picks it up: the Mac app quietly saves it in the Ægis folder as soon as it is open (including files from scheduled jobs
that ran at night). In the browser and on the phone a card "Ægis has a file for you" appears with **Save** and
**Discard**.

| | |
|---|---|
| ![Card in the browser](screenshots/72-files-browser.png) | ![Card on the iPhone](screenshots/73-files-phone.png) |

## Connecting to the Raspberry Pi (or another Ægis server)

Instead of its own backend, the app can show Ægis from a server – typically the Raspberry Pi in the Tailscale network.
The data then lives on the Pi, and Mac and iPhone see the same Ægis.

1. Menu *Ægis → Connect to an Ægis server …*
2. Enter the address, e.g. `raspberrypi.tail1234.ts.net` (without `https://` works too) → *Connect*.
3. The app checks that Ægis really answers at the address, remembers it in
   `~/Library/Application Support/Aegis/server.json` (mode 600) and from then on starts **no backend of its own**. You
   sign in with your Ægis account on the Pi, as in the browser.

Back: *Ægis → Use Ægis on this Mac*. The data on the Mac stays unchanged either way.

**Recommended instead of switching: sync.** After moving to the Pi, the app keeps its own backend and syncs its data
with the Pi in the background – the Mac computes itself (faster, also offline), the iPhone goes through the Pi, API keys
and settings apply everywhere. Set it up under *Settings → Server* ("keep syncing afterwards" during the migration,
or "sync with an existing Pi") – details in [Raspberry Pi and phone](raspberry-pi.md#the-mac-computes-itself-the-pi-serves-the-iphone-sync).

> **Tailscale:** enter the `….ts.net` name rather than the bare `100.x.y.z` IP – only the name has a valid HTTPS
> certificate. If the Pi can't be reached, the app says why and asks whether Tailscale is connected on the Mac.

## Notifications

When Ægis needs you, a notification appears in the macOS Notification Center – even while Ægis is in the foreground. A
click opens the matching page (task, conversation, job). The first time, macOS asks whether Ægis may send notifications;
change it under *System Settings → Notifications → Ægis* or in Ægis under *Profile → Notifications*. Notifications arrive
while the app is running, also in the background; even with the window closed. On the go the iPhone takes
over: see [Notifications and iPhone](notifications.md).

## Updates

The Mac app updates itself: it fetches the new source from the paired server or, without one, straight from GitHub, builds
itself in the background and restarts when nothing is running. State and buttons: *Settings → Updates*, also via
*Ægis → Check for updates …*, the command palette (⌘K) or *Profile → Ægis for Mac*. Details: [Updates](builds.md).

The older updater for published GitHub releases is still in the code, but only runs against a test server
(`desktop/macos/scripts/update-test.sh`), because there are no releases.

## Building it yourself

All you need are Xcode's Command Line Tools (`xcode-select --install`).

```bash
desktop/macos/build.sh             # → dist/mac/Ægis.app and dist/mac/Aegis-macOS-arm64.zip
desktop/macos/build.sh --install   # also copy it to /Applications
```

The app brings everything along: a standalone Python runtime
([python-build-standalone](https://github.com/astral-sh/python-build-standalone), pinned and verified by SHA-256), the
packages from `requirements.txt` (including SQLCipher) and the backend. Nothing – not even Python – needs to be
installed on the Mac. Supported: Macs with Apple silicon, macOS 14 or newer.

The app is ad-hoc signed, not notarized by Apple. If you copy it from another Mac, confirm it on first open with
right-click → *Open*; updates from within the app don't need that.

## Tests

```bash
desktop/macos/scripts/test-swift.sh                 # app compiles without warnings, checks of the update logic and the Ægis folder
desktop/macos/scripts/smoke-test.sh                 # start the built app: 127.0.0.1, access key, AES-256, quit, crash
desktop/macos/scripts/update-test.sh                # updater against a mocked GitHub API: install, reject a wrong checksum
python -m pytest tests/test_desktop.py tests/test_drops.py   # desktop backend, build script, workflow, file drops
node e2e/drops.mjs                                  # file drops in the browser: Mac, Pi + browser, iPhone, Mac + Pi
```

## Layout

```
desktop/macos/
  Sources/        Swift: app, window (WebKit), backend control, updater
  Tests/          tests of the update logic (run without Xcode)
  Resources/      Info.plist, app icon
  scripts/        tests, mocked GitHub API, icon generation
  build.sh        builds the app and the release package
aegis/desktop.py  backend start for the app (port, lock, watching the app)
aegis/drops.py    saving files on the computer (Ægis folder, queue for Ægis on the Pi)
```
