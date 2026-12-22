# Desktop access

When needed, Ægis can operate your Mac or Windows PC – but **never without your “Allow”**.

## How an access works

1. You ask Ægis for something that needs the computer (“take a screenshot of the Mac”, “open Excel on my PC”).
2. Ægis creates a **request** with all steps. A card with **Allow** and **Deny** appears in the chat,
   optionally also in Telegram (buttons below the message).
3. Only after the button is pressed does the target computer fetch the request, check it once more against its own
   permission and run the steps. The result (screenshot, list of programs …) arrives as a message in the conversation and –
   for Telegram – in the Telegram chat.

A request is valid for 10 minutes and exactly once. A “yes” in the text allows nothing; the language model has no tool to
allow anything.

## Live session (faster)

Since 0.87.0 the card also has **Live session · 15 min** next to *Allow*. Inspired by OpenAI's Skydive, which is
fast because the model keeps working instead of waiting for a new screenshot round each time:

- One press allows this request **and** starts a session for this chat and this computer. For 15 minutes further
  requests from the same chat run at once, without a new card.
- The tool waits for the result (up to 25 s) and hands it straight back to the model, so it can plan the next step in
  the same answer instead of waiting for a later message. During the session the computer asks the Pi every second.
- Only with the rights the computer granted when the session started; a step that needs more gets a normal card.
- Never for background jobs or AI co-workers working on their own, never for another chat.
- Ends at once with **End** (band above the chat input, the card, Settings → Desktop access), `/stop` or a plain
  “Stop” in Telegram, switching access off or removing a right on the computer, or after 15 minutes.
- The computer checks the session before **every single step**; ending it stops the rest of a running request.
- Every request of a session is in the log (*Live session*), the session itself too (`zugriff_sitzung`,
  `zugriff_sitzung_ende`).

## Stop at once, and see who is in control

Since 0.101.0 a thin violet frame with the banner *Ægis is controlling this PC* lies around the
screen during a live session and while a single request types or clicks. It lets clicks through, never takes the
keyboard focus and does not appear in screenshots (Windows 10 2004 or newer, macOS up to 14). On the computer itself:

- **Esc twice** (within 0.7 s) ends the live session and stops the running request in the middle of a step.
- **Moving the mouse** does the same while Ægis opens, types or clicks. It counts once the mouse lay still for a moment –
  the hand that just pressed *Allow* does not stop anything – and after two seconds in any case. Settings →
  Desktop access → *Moving the mouse stops Ægis* switches this off on that computer.

After a stop Ægis asks with a card again. Ægis only asks the system whether Esc is down and where the pointer is; there is
no keyboard hook and nothing is recorded. Its own clicks and key presses do not count. Code: `aegis/zugriff/waechter.py`.

## Granting permission

Only on the computer itself: Ægis app → **Settings → Desktop access**. There you choose
what Ægis may do at all:

| Right | Steps |
|---|---|
| See the screen | screenshot, list open and installed programs, controls of the front window |
| Open programs | open a program, a file (in the user folder) or a web page, bring to front, quit |
| Type and click | type text, press keys, click, scroll, drag, hover, paste, choose from a pop-up menu; copy (also needs “See the screen”) |

The permission is stored in `desktop-zugriff.json` in this computer’s data folder and is not synced. Other devices only see
that the computer is enabled. Only the person who enabled it can allow requests.

**macOS** asks for “Screen & System Audio Recording” at the first screenshot and for “Accessibility” at the first typing or
click (System Settings → Privacy & Security). **Windows** does not ask; programs running as administrator cannot be
operated.

## Controls and clicking

A text-only model cannot see the screenshot. The step `elemente` (elements) therefore reads the buttons, fields, menus and
lists of the front window through the accessibility APIs (macOS: System Events, Windows: UI Automation) and writes them into
the result with their **centre in points of the screenshot**:

```
Front window: TextEdit – “Letter”
Controls (centre, in points of the 1440 × 900 screenshot):
- Button “Save” at x 808, y 357
- Text field “Save as” at x 720, y 214 (content “Letter”)
```

**Click by name (0.90.0).** The quickest way is to name the element: `{"aktion": "klicken", "element": "Sichern"}`.
The computer reads the accessibility tree of the front window itself and clicks the centre of that element – no
screenshot, no coordinates, no second request. Exact names win over names that start with the text, those over names
that only contain it; clickable roles (buttons, menu items, fields) win over plain text. Case, spaces, quotes and “…”
do not matter, and `rolle` (e.g. `Knopf`/`button`) narrows the search. If several elements fit equally well, Ægis does
not guess: the step fails with a numbered list, and the model repeats it with `nummer`. Greyed-out elements are never
clicked, and an element whose name is a blocked program (e.g. a Dock icon “Terminal”) is refused even when only part of
the name was given. The result names what was clicked: `Button “Save” at x 808, y 357 clicked`.

**Accessibility first (0.93.0).** After steps that change the screen (open, type, keys, click …) Ægis adds one more
step to the request: *Afterwards: report what changed in buttons and fields*. It is on the card like every other
step and needs the right “See the screen” – without that right, or inside a live session started without it, it is
simply left out. The computer reads the controls of the front window again and compares them with its last look in
the same program: only new, gone, changed (a switch “on” → “off”, the content of a field) and moved elements go back to
the model, the rest is counted. A different program in front, or no look in the last 15 minutes, gives the full list.
Only when the window reports no controls at all (games, drawing surfaces) does it take a screenshot instead. A text of a
few lines replaces a screenshot the model would have had to look at – faster, and it works with text-only models.

```
Front window: TextEdit – “Letter” (same as at the last look)
Changed since the last look (centre, in points of the screenshot): 1 new, 0 gone, 1 changed, 0 moved, 14 the same.
+ Button “Replace” at x 400, y 300
~ Text field “Name”: content “Letter” → content “Letter to Mia”
```

`klicken` with `x`/`y` still works and expects exactly the numbers of the list; keyboard shortcuts are still safer than
clicks. At most 60 elements,
clickable ones first. Some programs report no elements – then the screenshot or a shortcut helps. The fine-tuning dataset
[Operate Mac and Windows safely](fine-tuning.md#operate-mac-and-windows-safely) trains exactly this format.

**More steps (0.104.0).**

| Step | What it does |
|---|---|
| `scrollen` (`menge`, minus = up; optional `element` or `x`/`y`, `richtung`) | turns the mouse wheel, 1–50 notches |
| `ziehen` (`element` or `x`/`y`, `nach` = name or `x,y`) | drags with the mouse button held down |
| `zeigen` (`element` or `x`/`y`) | hovers – for tooltips and fly-out menus |
| `einfuegen` (`text`, up to 20,000 characters) | pastes instead of typing: long texts arrive at once, line breaks do not press Enter |
| `kopieren` | copies what is marked and hands the text to the model |
| `auswaehlen` (`element` = pop-up menu, `text` = entry) | opens the menu and picks the entry |

Pasting and copying borrow the clipboard: what was in it (text, pictures, files) is put back afterwards. Pasted text is
marked so that the Windows clipboard history and Mac clipboard managers skip it. `kopieren` only returns what its own copy
command brought; if nothing is marked it fails and never shows what the clipboard held before – that could be a password.

## Web pages through DevTools

Chrome, Edge, Chromium and Brave can be asked directly instead of over the screen (0.106.0). The step
`{"aktion": "browser", "ziel": "https://…"}` starts the first of them it finds and opens the page. From then on the other
steps go to that page: `elemente`, `klicken`, `tippen`, `tasten`, `scrollen`, `ziehen`, `zeigen`, `einfuegen`, `kopieren`,
`auswaehlen` and `bildschirm` with `bereich: fenster`. `seite` returns the text of the page. `browser` without `ziel` goes
on with the page that is open; `beenden` with `Browser` closes it.

- **By name, wherever it is.** Names, roles and states come from the page itself (labels, `aria-…`, frames of the same
  site, open shadow roots). An element that is scrolled out of view is brought into view and clicked.
- **No fixed pauses.** The next step starts as soon as the page has loaded. A new tab is followed. A message box of the
  page (`alert`, `confirm`) shows up as text with the buttons “OK” and “Cancel”.
- **A profile of its own** in `<data folder>/browser`: your tabs, passwords and sign-ins are not in it. If you sign in
  somewhere in that window, the sign-in stays there.
- The content of password fields is never read; only “filled in” is reported. Steps never reach the address
  bar, and only http(s) pages open.
- The DevTools port listens on 127.0.0.1 only and gets a new random number at every start.
- The steps leave the page as soon as a step opens or brings up another program, when you turned to another program
  yourself, or after 15 minutes without use. Points (`x`/`y`) of a picture of the whole screen always mean the screen.

Tested with a real Chromium on Linux; not yet on a real Mac or Windows PC. Code: `aegis/zugriff/browser.py`.

## Live view during a live session

While a live session with the right “See the screen” runs, the computer keeps looking at its screen by itself (0.114.0):
four times a second while Ægis works, once a second otherwise. A new picture is kept only when something has changed; a
blinking cursor does not count. **The model gets the newest picture with every turn**, so it no longer has to ask for a
screenshot, wait and ask again.

- For models that understand pictures: Claude, GPT-4o and later, Mistral Small/Medium/Large, Ministral, Pixtral, and local
  models marked with pictures in the model list. All others work with the list of controls as before. If a provider refuses
  a picture, Ægis repeats the question without it and does not try that model again until the next start.
- **Where the picture goes:** to the language model of the chat. With a provider on the internet it leaves the computer, with a
  local model it does not. The card says so before you start a session. **Settings → Desktop access → Watch during a live session** switches it off on the computer itself.
- Pictures stay in memory, one per session, and are gone when the session ends. If the chat runs on the Pi, the computer
  hands them over through the paired connection; the Pi, too, keeps only the newest one in memory.
- No picture while a password manager or a blocked program (terminal …) is in front.
- `x`/`y` on the live picture and in the list of controls are the same numbers.
- The step `zusehen` (`sekunden`, at most 20) waits until something has changed and the screen is quiet again – for
  downloads, long loading, a calculation. It works with every model.

Code: `aegis/zugriff/live.py`. Tested with the simulated computer; not yet on a real Mac or Windows PC.

## How fast is it?

Every step stores how long it took on the computer (`ms`). The card in the chat shows it behind each step, and
**Settings → Desktop access → Speed** (0.111.0) turns the last 300 accesses into a table: typical (median) and “9 out of 10
faster than”. **Measure now** looks at this computer five times – picture, front window, controls – without
typing or clicking anything. In the chat `action=geraete` reports the same numbers, in Telegram `/zugriff`.

`python -m aegis.zugriff.messung` compares the way before 0.88 with today for three everyday tasks:

| Task | Turns of the model | Computer | Data to the model | Total at 3 s per turn |
|---|---|---|---|---|
| Calculator: 12 × 7 | 3 → 2 | 1,733 → 472 ms | 51 → 0.4 KB | 10.7 → 6.5 s |
| Text editor: write and save a letter | 6 → 2 | 2,310 → 872 ms | 103 → 0.2 KB | 20.3 → 6.9 s |
| Settings: change a switch | 4 → 2 | 1,775 → 472 ms | 69 → 0.3 KB | 13.8 → 6.5 s |

Measured on a simulated Mac on the build machine, whose programs need 0.25 s until their window is there. Real numbers for
the parts that belong to Ægis: pictures, waiting, requests. The 3 seconds per turn of the model are an assumption
(`--antwort` changes it); most of the gain comes from the turns that are no longer needed. The four numbers after “Measure now” are the ones that count on your own computer.

## Always blocked

Terminal, iTerm, PowerShell, Command Prompt, Windows Terminal, Script Editor, Automator, Shortcuts, Registry Editor; program
files and scripts via “open”; since 0.104.0 also typing, pasting and clicking while such a program is in front (you left a
terminal open), and since 0.106.0 while the Ægis app itself is in front (its “Allow” buttons are there); shortcuts for the Run dialog (Win+R, Win+X), Spotlight (Cmd+Space) and Terminal. Files only
in the user folder, web pages only via http(s).

## Telegram

- Requests from Telegram and from AI co-workers in the background always come with buttons in Telegram.
- Requests from the chat as well, as long as **Ask in Telegram too** is on (default). The
  first button press counts.
- `/zugriff` shows your computers and the latest accesses, `/status` open requests.
- A third button **Allow + 15 min live session** starts a live session for the Telegram chat; `/stop` ends it, `/live` shows the screen.

## Push-to-talk (0.117.0)

Settings → Desktop access → **Push-to-talk** (off by default, set on the computer itself): hold the right ⌘ key on the Mac
or the right Ctrl key on Windows, speak, let go – in any program. What you said becomes the next message in the chat with
the running live session, otherwise in the open chat or a new one.

- While you speak and until the words are understood (at most 15 s) running steps wait before their next action.
- “**Stop**” (also cancel, and the German words) ends the running steps, every live session and the answer in the
  open chat. Only a sentence that consists of such words counts: “Stop the clock” is a message. A spoken stop in the voice
  conversation of the chat ends live sessions too, also from the phone.
- “Yes, allow it” allows nothing. Only the button does.
- The microphone is on only while the key is held. Ægis asks for the state of this one key and records no other; on the Mac
  it also counts key presses to tell ⌘C from speaking.
- Speech is turned into text by the provider chosen under Settings → Sprache, so the recording goes there. The window of
  Ægis has to be open (it may be in the background); with several windows open only one listens.
- `GET /api/zugriff/sprechtaste` (long poll) and `POST /api/zugriff/gesprochen`; code in `aegis/zugriff/sprechtaste.py` and
  `aegis/web/js/sprechtaste.js`.

## Recorded workflows (0.118.0)

What Ægis has done on the computer once can be saved under a name and repeated later – without a language model planning it
again. Only steps of Ægis are recorded, never your own typing and clicking.

- **Save:** “Save as workflow” on the card of a finished access, or in the chat “Save this as the workflow …”. Inside a
  live session the recording holds all its requests so far; pictures and lists are left out unless you tick them.
- **Repeat:** Settings → Desktop access → **Workflows**, in the chat “Start the workflow …”, or `/ablauf Name` in Telegram
  (no model involved there). Every repetition is an ordinary request: the card shows every step and waits for “Allow”;
  only inside a running live session of the same chat it starts at once, like any other request.
- **Stricter than planned steps**, because nobody looks at the screen meanwhile: input goes only to the program that was
  in front when recording. A click on a point counts from the corner of the window and needs a window of the same size. A
  click by name waits up to 8 s for the element. If something does not fit, the workflow stops and says why.
- A click outside the front window (menu bar, dock) by coordinates cannot be recorded; by name it can.
- Up to 40 steps, saved per user in the encrypted database and synced. A workflow belongs to the computer it was recorded
  on. A computer with an older version refuses the whole request.
- `GET/POST /api/zugriff/ablaeufe`, `GET /api/zugriff/{id}/ablauf`, `POST /api/zugriff/ablaeufe/{id}/starten`, chat tool
  `desktop_ablauf`; code in `aegis/zugriff/ablauf.py`.

## Several monitors and Retina (0.120.0)

- A picture shows the monitor with the front window. `nummer` picks another one (1 = main monitor, then from left to
  right), `"bereich": "alle"` takes all of them in one picture. The result says which one it was. The live view follows
  the front window from monitor to monitor.
- `x`/`y` still count in points of the last picture; Ægis converts them, also to monitors left of or above the main one,
  where the system counts with negative numbers. Controls there are listed and can be clicked by name.
- Different scaling per monitor (Retina next to an ordinary display, 150 % next to 100 %) does not matter: on the Mac
  everything counts in points, on Windows every thread and the helper ask for real pixels per monitor
  (`SetThreadDpiAwarenessContext`, per monitor v2).
- The coloured frame and the banner appear on every monitor.
- The settings list the monitors as soon as there are two. Code: `Schirm` in `aegis/zugriff/schirm.py`.
- Not yet tried on real hardware with two monitors; the Windows calls were checked under Wine with one monitor, the arithmetic for several on the
  simulated computer.

## Watch from the phone (0.124.0)

While a live session runs you can look at the computer from anywhere and stop it there.

- **In the chat** the band “Live session running” carries a small live picture. A tap opens the page to watch: the screen, the
  program in front, the remaining time, the last steps and a large **Stop** button. A tap on the picture enlarges it. The
  computer whose screen it is does not show itself its own picture.
- **In Telegram** the button **Allow + 15 min live session** is followed by **Watch live** and **Stop**; `/live` does the
  same later. The picture renews itself in the same message, at most every five seconds. It is sent to Telegram only after
  you ask for it; with the end of the session the renewing ends (the last picture stays in your chat until you delete it).
- `/status` and the control centre list running live sessions, and Ægis can tell you the link in the chat.
- Only the owner of the session sees the picture, administrators do not. The Pi keeps only the newest one in memory; another
  paired computer fetches it from there. With a password manager in front there is no picture.
- **Stopping is quick:** the Pi answers the next picture of the computer (at most five seconds apart, half a second while somebody
  watches) with “ended”, and the computer stops in the middle of the step. Without pictures it takes until the next sync.
- Needed: the right “See the screen” and the switch **Watch during a live session** on that computer.

Code: `aegis/zugriff/fernblick.py`, `aegis/web/js/views/live.js`. Tested with the simulated computer and a simulated Telegram;
not yet with a real iPhone, Mac or Windows PC.

## Click model: the big model plans, a small one finds the place (0.128.0)

Some programs do not tell the system what their buttons are called (drawing areas, games, older business software). Until now
that meant: send a picture to the big model, wait for coordinates, click. Now a small model on the computer itself can do this part.

- **Routing is automatic.** The big model says what to click (`element` = the visible label). First the list of controls is
  asked: exact and done in milliseconds. Only if it does not know the name does the click model look at the picture. If it does not see
  the target either, the big model gets the usual answer and looks itself.
- **Where the model comes from:** you train it under Lab → Fine-tuning (a small Qwen-VL on desktop screens). The best one
  installed in Ollama **on this very computer** is used, and only if it was tested: at least 60 % hits on screens it had never
  seen, and at most one in ten traps clicked. Settings → Desktop access says which one it is, or why none is used.
- **The picture stays on the computer.** There is no way to the cloud or to another machine. Needed is the right “See the screen”; with a password manager in front there is no picture. A switch turns the click model off.
- **It only answers “where”.** Permission, blocked programs, the stop with Esc and the check after the click stay as they are. In
  addition: the point must lie in the front window, this window must still be in front, and what the list of controls (or the
  model itself) reads at that point has a veto. Greyed-out and blocked controls are never clicked; a button that sends, pays,
  deletes or resets only when the step names it.
- The result says when a place was found this way, and the log keeps it.

Limits: such models are trained on drawn screens, so they will hit less often in real programs. No model has been trained on a real
graphics card and none has been used on a real Mac or PC yet. Code: `aegis/zugriff/klickmodell.py`.

## Technical details

**Helper process (0.88.0):** instead of a new PowerShell or `osascript` for every action, each computer keeps one
helper running (`aegis/zugriff/helfer.py`). It starts once (also in advance when a live session begins), answers request
after request over its standard input/output and ends after 10 idle minutes. It only knows a fixed list of operations
written into its script by Ægis; requests pass plain values, never code. If it cannot start or dies, Ægis falls back to
one process per action (`AEGIS_ZUGRIFF_HELFER=aus` forces that). On Windows the start-menu list is cached for two minutes,
so opening a program no longer starts PowerShell at all.

**Waiting for the program (0.89.0):** after opening a program, a file or bringing one to the front, Ægis no longer
pauses a fixed 0.8 s. It checks every 80 ms which program is in front (Windows: straight from `user32`, Mac: in the
helper) and goes on as soon as the program is there – or as soon as the front window changed, if the program shows
another name than the one asked for. At most 5 s (files 3 s), then it carries on as before. Where the front program
cannot be read, the old 0.8 s pause stays. Each step's duration is stored in the log (`ms`, `bereit_ms`).

**Screenshots (0.98.0):** taken inside the Ægis process (`aegis/zugriff/schirm.py`) – Windows: GDI, Mac: CoreGraphics
with one pixel per point – instead of starting a program that writes a full-size PNG to disk. The picture is stored as
JPEG, at most 1,600 points on its longest edge. `{"aktion": "bildschirm", "bereich": "fenster"}` takes only the front
window; the automatic look at a window without controls does the same. Every picture remembers its place on the screen
(`Abbild`: factor and corner), so `x`/`y` always count in points of the last picture, whatever it showed; controls beside a
window picture then have negative or larger numbers. If macOS hands out no picture this way (permission missing, call
removed in a later version), `screencapture` takes over as before.

`aegis/zugriff/` (aktionen, plattform, browser, schirm, helfer, service, elemente), router `/api/zugriff`, chat tool `desktop_zugriff`. The tables
`desktop_geraete`, `desktop_zugriffe` and `desktop_sitzungen` (live sessions) sync through the Pi; a request allowed by a
session carries `decided_via = "sitzung:<id>"`, which older versions refuse to run; the Telegram messages (`desktop_zugriff_tg`) stay on the Pi.
On the Mac Ægis uses CoreGraphics (`screencapture` as a fallback), `open` and JavaScript for Automation, on Windows PowerShell and `user32.dll` – always
without a shell; values are passed as JSON (helper) or an environment variable (fallback), never as part of a script.
