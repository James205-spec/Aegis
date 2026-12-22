# Updates: Mac and PC rebuild themselves, with or without a server

There are no GitHub builds. With a server (typically a Raspberry Pi), the server fetches the newest state of the
repository by itself, and Mac and PC fetch it from there and build themselves from it. Without a server, Mac and PC fetch it
[straight from GitHub](#without-a-server). Every push to `main` gets its own version number so
the states can be told apart; for comparing server, Mac and PC the commit is what counts.

## In short

1. **Commits land on `main`.** Every push raises `__version__` (fixes = patch, new features = minor) and adds a section
   `## X.Y.Z – date` to `CHANGELOG.md`.
2. **The server pulls the state.** Every 15 minutes it checks GitHub (`deploy/selbst_update.py`, default
   `QUELLE=zweig`), waits until the newest commit is a few minutes old and Ægis is idle, installs it and rolls back to
   the previous version by itself if anything goes wrong. `install.sh` places the source bundle next to the program
   (`quellstand.tar.gz` with `aegis/STAND` = commit and time). Git fetches cost nothing.
3. **Mac and PC rebuild themselves.** When they see a different state on the server, they download the source bundle
   with their device access, verify its SHA-256 checksum and build in the background with the regular scripts
   (`desktop/macos/build.sh`, `desktop/windows/build-app.ps1`). When nothing is running, Ægis swaps the app and
   restarts. The result arrives as a notification, also on Telegram. If a device is already newer than the server
   (updated by hand), it waits until the server catches up – it never builds backwards.

## Without a server

A Mac or PC that isn't paired asks GitHub itself (`aegis/github_stand.py`, since 0.157.0); nothing has to be set up. The same
happens when the paired server hands out no source, such as the Docker installation. Building, swapping, retries and fallback
are exactly the same as with a server. The differences:

![Updates without a server](screenshots/1500-update-without-server.png)

- **How often:** Ægis asks GitHub at most every 15 minutes. By itself it updates at most once a day and only to commits older
  than ten minutes, because `main` often moves several times a day. *Update now* doesn't wait.
- **What is downloaded:** the source archive of exactly that commit, over HTTPS, without an account or token. An archive that
  names another commit is thrown away. `.gitattributes` keeps pictures, videos and tests out of it. Nothing from Ægis is sent.
- **The repository must be public.** Otherwise the page says *Not checked* and Ægis looks again later.
- **Your own changes stay:** an app built from edited files or from commits that aren't on GitHub's `main` is marked
  (`eigenbau` in `aegis/STAND`, written by `desktop/stand.py`) and only replaced when you click *Update now*.
- **Forks:** set `AEGIS_UPDATE_REPOSITORY=owner/name` in the environment of the app to follow another repository.

Started with `python -m aegis` or Docker, Ægis doesn't update itself: run `git pull` or the Docker command again.

## Where to see it

- **Settings → Updates** (Mac, PC and server): state here and on the server, "update now", "restart now",
  "only on request", history, and the server's self-update. On the Mac the menu item "Check for updates …" leads
  there too.
- **Banner at the top** on Mac and PC as soon as the server has a new state, a build is running, finished or failed.
- **Chat:** "How is the update on this Mac doing?" (tool `device_update`), "How is the server update doing?"
  (`server_update`).

The build log is in the data folder under `geraete-update/stand-<commit>/bau.log`. Its first line shows that the build
script started; if the build fails, the reason is in the last line (`ERROR: …`). On the PC `build-app.ps1` runs in its
own PowerShell process, and warnings on stderr don't count as errors – only the exit code does. If the build process
disappears without finishing, or there is still no log after ten minutes, Ægis reports it right away. If anything goes
wrong, the current app stays untouched.

## Self-healing

Nothing may stop automatic updates for good:

- **Retries:** a failed state is retried on Mac and PC after 10 minutes, 1, 4 and 12 hours and then daily (not in
  "only on request" mode), on the server after one and after six hours. Only the first failure is reported.
- **Deadlines:** download (30 min), build (3 h) and swap (40 min) each have a deadline; after it the attempt counts as
  failed and is retried instead of hanging.
- **Fallback:** every app checks in at start (`geraete-update/gestartet.json`). If the new one doesn't check in within
  ten minutes after the swap, the swap script restores the previous one (Mac: `Ægis.app.alt`, PC:
  `geraete-update/letztes-setup`).
- **PC without prompts:** the installer creates the scheduled task `\Aegis\Update installieren` (highest privileges of
  the signed-in user, no schedule, only runs an Ægis installer from `%LOCALAPPDATA%\Aegis\data\geraete-update`). If
  the task is missing, Windows asks once for administrator rights as before.
- **PC with the app closed:** the app creates `\Aegis\Updates pruefen` (every two hours, no administrator rights). It
  starts Ægis invisibly with `--update-lauf`, which exits by itself when there is nothing left to do. The Mac updates
  itself while the app is running (closing the window doesn't quit it).
- **Server:** stale Git locks are removed, local changes in the clone go into `git stash`, an interrupted update is
  checked on the next run and rolled back if needed, a missing `app` folder is restored from `app.alt`. Running
  `install.sh` from a folder without Git no longer disables updates; they continue from the previous clone (disable
  only with `--no-auto-update`).
- **Watchdog:** if the server's self-update hasn't checked in for three hours or has been stuck on the same error for
  six hours, administrators get a notification, also on Telegram.
- **Interrupted installer:** if the Windows installer aborts halfway (exit code 5), Inno Setup only removes newly
  created files; replaced files stay new. The installer therefore keeps the marker `{app}\INSTALLIERT` ("laeuft"
  during installation, afterwards the installed state). If it doesn't match `aegis/STAND`, Ægis reports no state of its
  own and reinstalls the server's state, even in "only on request" mode. While "laeuft" is fresh (15 min), Ægis doesn't
  start. The swap script ends everything running from the program folder before each attempt, tries up to three times
  and writes the installer log to `%LOCALAPPDATA%\Aegis\data\geraete-update\setup.log`. If Ægis files are missing at
  start, the app says so and offers to repair itself with `letztes-setup` instead of quitting silently.
- **Restart after the update:** a silent installation doesn't start Ægis itself (it would run invisibly with the task's
  administrator rights); only the swap script does that. A window request that arrives during the update (such as a
  click) is kept for 15 minutes and opened at the next start.

## Why doesn't the server build the apps?

The Mac app is a native Swift app and can only be built on macOS (Swift compiler with the macOS SDK, AppKit, signing).
The Windows installer needs Windows (Inno Setup, Windows Python). A Raspberry Pi (ARM Linux) can't do either reliably.
It can distribute, though – and Mac and PC have the tools anyway.

## What the devices need

| Device | Requirement | Restart |
|---|---|---|
| Server | Git clone with deploy key, self-update set up (`sudo ./deploy/install.sh`) | service, about one minute |
| Mac | Command Line Tools (`xcode-select --install`; Ægis says so if they are missing) | app quits and reopens; the old one stays as `Ægis.app.alt` |
| PC | nothing – the build fetches Inno Setup 6 by itself if it is missing | silently via the installer's scheduled task (asks only if it is missing) |

## Releases (optional)

To have the server install explicit releases only, add `QUELLE=freigabe` to `/etc/aegis/update.conf` (`install.sh`
keeps the line on every update). The server then only installs tags `vX.Y.Z` created by `scripts/build-machen.py`
(version, changelog, tag, push):

```bash
python3 scripts/build-machen.py --trocken   # only shows what would happen
python3 scripts/build-machen.py             # release (minor version)
python3 scripts/build-machen.py --patch     # release (patch version)
```

## GitHub Actions

Nothing runs on a push. The workflows *Mac app* and *Windows app* only run by hand (Actions → Run workflow). The
*Tests* workflow runs by hand as well, and for pull requests. Run the tests locally before every push
([Tests](testing.md)).

## For contributors

- Raise the version on every push (run `git fetch` first and take the next free version), add a `## X.Y.Z – date`
  section to the changelog.
- No GitHub build: whatever lands on `main` is picked up by the server and distributed to Mac and PC, and
  by devices without a server directly.
- Never update devices on your own.
