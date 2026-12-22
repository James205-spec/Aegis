# iPhone widget

A home screen widget for the iPhone that shows your Ægis at a glance:

- **Nothing running:** only the AI brain – the same neural network as the 3D brain on the start page, coloured by what
  the local models have learned, growing with every training.
- **Something running:** the running tasks with their progress – trainings, jobs of the AI team, deep research, OSINT
  checks, model downloads, Kai's projects (everything that “Running now” / `/status` knows).

The widget lives in the **Claude app** (iOS 26.4 or later), so Ægis needs no app of its own in the App Store. It talks to
your Pi over **Tailscale** and holds no password and no key.

| Phone: profile | Phone: widget page | Allowed |
| --- | --- | --- |
| ![Profile panel](screenshots/1140-phone-profile-iphone-widget.png) | ![Widget page](screenshots/1141-phone-iphone-widget-page.png) | ![Login allowed](screenshots/1142-phone-iphone-widget-allowed.png) |

| Brain picture for the widget | Medium while tasks run | Large while tasks run |
| --- | --- | --- |
| ![Brain](screenshots/1144-widget-brain-picture.png) | ![Medium](screenshots/1145-widget-medium-tasks.png) | ![Large](screenshots/1146-widget-large-tasks.png) |

## Set it up

1. On the iPhone (Tailscale switched on) open Ægis at its Tailscale address, e.g. `https://aegis.tailXXXX.ts.net`, and
   go to **Profile → iPhone widget**. Ægis shows the Tailscale login of this device – tap **Give this Tailscale login access**. From another computer you can type the login instead.
2. In the Claude app add the widget **Ægis KI-Gehirn** to the home screen (or the lock screen).
3. Keep Tailscale on. The widget asks for new data about every 15 minutes; iOS decides the exact time.

## How the access works

On the Pi, Ægis listens on `127.0.0.1` only; `tailscale serve` is the only way in. For a request from a device of a
tailnet user, Tailscale adds the header `Tailscale-User-Login`. Ægis trusts that header only when the request comes
from loopback (i.e. through `tailscale serve`), and only for logins that a user allowed on the widget page. Such a request
can read two things and nothing else:

| Endpoint | Returns |
| --- | --- |
| `GET /api/widget/daten` | brain numbers (neurons, trainings, learned areas) and the running tasks |
| `GET /api/widget/gehirn.png?b=342&h=162&s=3` | the brain as PNG, `b` × `h` points at scale `s` |
| `GET /api/widget/bild?groesse=small\|medium\|large` | the whole widget as a picture (preview, Telegram, chat) |

Allowed logins are stored per user (table `widget_access`) and sync to the Pi like everything else, so allowing one on
the Mac works too. Removing a login on the widget page cuts the widget off at once.

## Chat and Telegram

- Chat: *“What does my iPhone widget look like right now?”* – tool `iphone_widget` attaches the current picture; it can also
  allow or remove a Tailscale login.
- Telegram: `/widget` sends the current picture (`/widget gross` for the large one).

## Tests

- `tests/test_iphone_widget.py` – access only through `tailscale serve` with an allowed login, revoking, pictures,
  chat tool, Telegram, sync.
- `node e2e/iphone-widget.mjs` – the page on a phone and on the desktop, screenshots 1140–1146.
