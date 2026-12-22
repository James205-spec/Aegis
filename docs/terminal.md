# Terminal

A real terminal inside Ægis: a window with a full shell of the device Ægis runs on, Ægis tools as `run` commands,
named SSH servers, and server skills that let the AI run exactly the commands you allow – nothing else.

![Shell with run help](screenshots/982-terminal-shell-run-help.png)

## Window

- The terminal is **its own window above the app** and opens full screen. Buttons at the top right: shrink (drag the
  window by its title bar, resize at the bottom right), dock (a small bar at the bottom, one tap brings it back), real
  screen full screen, close. Double-clicking the title bar toggles full screen/window. The device remembers position,
  size and the sidebar.
- Closing doesn't end a session; the app behind stays usable, and links from the output shrink the window.
- `#/terminal` still opens the terminal (bookmarks, sidebar), as a window above the current page.

![Terminal as a free window](screenshots/990-terminal-window-free.png)

## Speed

Measured: a keystroke took 60–170 ms to echo on screen although the server answered after ~18 ms. The brakes were
endless animations (rotating color border, scan line, pulsing dot) and blur effects behind the terminal that made the
browser recompose every frame. Now: echo in ~20 ms, 200,000 lines of output in half the time. Rules for later (test
`test_window_states_and_speed_rules`): no endless animation in the terminal except the lock ring, no `backdrop-filter`;
the app behind the full-screen window isn't painted. With a real GPU, xterm.js draws through WebGL, otherwise through
the DOM. Server side: output is batched for only 3 ms, the ring buffer reads only its tail. xterm.js is part of the
app's offline cache (instantly available).

## Server skills

Under **Skills → New skill → Server commands** an admin defines: a server (name, IP, user and **password** or Ægis key),
a command sequence (one command per line) and the mode ("always all" or "Ægis picks individual steps"). With the skill
Ægis can run **only exactly these commands** on exactly this server – the `server_skill` tool doesn't even accept command
text, only the skill, step numbers and values for placeholders. Placeholders such as `{dienst}` are filled by Ægis with a
single word (letters, digits, `.,:@%+=/-`, never starting with `-`), and Ægis quotes it as well. "Test now" runs the
skill right away. By default only admins may use server skills; "Employees may use it too" opens them to everyone. They also work
over Telegram, because nothing but the stored commands is possible.

![Creating a server skill](screenshots/993-server-skill-form.png)

**Free terminal skill "Terminal & Server (frei)"**: built in, ships **switched off**. When switched on, Ægis may run any
command on saved servers and on this device with `server_befehl` – admins only, never over Telegram, and by default with
a confirmation before every command. It can only be switched on and off on the Skills page, not via chat (Ægis can't
grant itself the right).

- Passwords are only entered through the interface (never through the chat, where they would reach the AI provider),
  stored encrypted with AES-256-GCM, never returned, and synced encrypted between server, Mac and PC.
- Server host keys are remembered on first contact (same `known_hosts` as the terminal); if one changes, Ægis refuses
  the connection.
- Every run is logged (`server_skill` / `server_befehl`) with commands and exit codes.

## What it can do

- **A real shell** of the device Ægis runs on (Pi: bash, Mac: zsh, PC: PowerShell) in a pseudo terminal: colors, `vim`,
  `htop`, `top`, Ctrl+C, tab completion, window size. Several tabs. If you close the page, the session keeps running and
  is there with its history when you return (after 12 hours without a window, Ægis ends it).
- **`run <tool>`**: Ægis tools straight from the shell, with live progress and a colored summary:

  | Command | What happens |
  | --- | --- |
  | `run osint polarstern-logistik.de` | check a domain, IP or company (type is detected). `--zweck`, `--phishing`, `--tief 30` |
  | `run person "First Last" --anlass "…" --berechtigt` | person check (the legitimate interest is logged) |
  | `run sanktion "Name"` | sanctions lists |
  | `run adresse3d Kiellinie 1, 24105 Kiel` (also `run 3d …`) | 3D model, preview next to the terminal, also placed on the home page |
  | `run system` | version, load, memory, disks, temperature (Pi) |
  | `run server` | saved SSH servers with reachability |
  | `run werkzeuge` | all chat tools |
  | `run <tool> key=value …` | any chat tool directly, e.g. `run calculate (17+4)*2`; help with `--hilfe` |

  Links in the output ("open full report") open the page in Ægis. `run` also works in scripts and pipes because it is a
  normal program on the shell's `PATH`.
- **Named servers**: "Server" → name, IP/hostname, user, port. Afterwards `ssh pi-im-wohnzimmer` (short name derived from
  the name) or a tap on the server on the right is enough. Green dot = SSH port reachable. `scp`/`sftp` know the short
  names too, your own `~/.ssh/config` still applies. The list syncs between server, Mac and PC.
- **Ægis key**: menu "…" → "Ægis SSH key" creates an ed25519 key (on this device only). "Transfer the Ægis
  key" on a server installs it there with a one-time password prompt; afterwards no password is needed.
- **Phone**: key bar with Esc, Tab, Ctrl (tap once, then a letter), arrows and `| ~ / -`, quick commands above it. The 3D
  preview opens as a sheet.
- **Ægis console**: users who aren't admins (or when the shell is switched off) get a terminal with `run` commands only,
  with their own permissions as in the chat.

## Security

- Shell for **administrators** only and only after entering the **login password** ("Unlock the terminal", valid for 8
  hours for this login, 5 failed attempts → locked for 15 minutes). Every start, every `run`, unlocking and server changes
  are logged.
- "…" → "Switch off the shell for everyone" ends all sessions; this deliberately can't be toggled via chat.
- The shell inherits no Ægis secrets from the environment (desktop key, master key path, `AEGIS_*`).
- **Pi:** the shell runs as the restricted service user `aegis` (no `sudo`, only the data directory is writable, like
  the service itself). For full rights on the Pi, save the Pi itself as a server: `127.0.0.1`, user `pi`.
- Server passwords (only for server skills) are stored AES-256 encrypted in the database; the shell doesn't use them.
  The private Ægis key is in the data folder (`terminal/`, mode 600).
- The chat can manage servers (tool `terminal_server`) and run commands only through server skills or the free terminal
  skill (see above).

## Technical notes

- Backend `aegis/terminal/`: `sessions.py` (PTY/ConPTY/pipes, ring buffer of 400,000 characters, NDJSON output from an
  offset), `befehle.py` (run commands as ANSI text), `hosts.py` (table `terminal_hosts`, `ssh_config`, wrapper, keys). API
  `aegis/routers/terminal.py` under `/api/terminal`. `bin/run` calls Ægis via `curl` with the session's key (on the Mac
  without the window cookie, so it is exempted in the desktop guard); on Windows `run` is a PowerShell function.
- Windows needs `pywinpty` (in `requirements.txt` for Windows only). Without it there is a line shell (`cmd.exe`).
- Interface `js/views/terminal.js` (window `openTerminal()`/`closeTerminal()`) + `css/terminal.css`, xterm.js 6 and
  addon-webgl (MIT) under `web/vendor/xterm`. The control sequence `OSC 7777;aegis-3d;<id>` shows the 3D preview, links
  use OSC 8 `aegis:#/…`.
- Server skills: `aegis/agent/server_skills.py` (validation, placeholders, instructions), `aegis/terminal/fernbefehl.py`
  (asyncssh, EPL-2.0, pure Python), table `skills` with `kind`/`config`, `terminal_hosts.password`.
- Tests: `tests/test_terminal.py`, `tests/test_server_skills.py` (with a built-in SSH server), `node e2e/terminal.mjs`
  (screenshots 980–997; with `AEGIS_E2E_SSH_PORT=2222` and a local sshd also real SSH including key transfer).
