# UI guidelines: Ægis feels like an app

Take the UI layouts of big apps like WhatsApp or Instagram – nothing anyone has to get used to. Ægis must feel like an app,
not like a website, and switch pages instantly instead of reloading.

**These rules are binding for every new page, every new module and every change to the interface.** A module gets almost
all of it automatically when it uses the existing building blocks. Checked by `tests/test_ui_richtlinie.py` (rules in the
code) and `node e2e/app-gefuehl.mjs` (iPhone with a slow Pi).

## 1. Switch instantly, never wait on an empty surface

- **Pages in memory** (phone and tablet; `js/native.js`, built into `route()` in `js/app.js`): a page you leave stays in
  memory as a snapshot (at most 8, at most 20 minutes). When you come back it is there at once – including the scroll
  position – while the fresh page builds invisibly behind it and is swapped in as soon as its `render…()` function is done.
  Nothing of this is stored on the device; signing out and an expired session clear everything (`forgetPages()`).
- **Placeholder on the first visit:** if `main` is still empty after 120 ms, a skeleton appears. Therefore:
  - A page always fills `main` with `clear(main, …)` (never `main.append`), then the placeholder disappears by itself.
  - `render…()` returns its promise only when the visible content is in place (fetch data first, then draw – or draw the
    skeleton at once and fill in parts like the start page). The swap waits for it.
  - Whatever loads later draws first and loads afterwards (see [A fast and frugal interface](ui-performance.md)).
- **Don’t ask the Pi needlessly when switching pages:** the bell at most every 30 s, responses are compressed
  (`_add_compression` in `aegis/app.py`), the app shell comes from the service worker.

## 2. Familiar patterns instead of inventions

| Pattern (as in WhatsApp/Instagram/iOS) | How to get it in Ægis |
| --- | --- |
| Tab bar at the bottom, active icon filled | `TAB_IDS` in `js/app.js`, icons in `TAB_ICONS` (`js/ui.js`, each `line` + `fill`). At most 5 tabs; new areas go under “More”, never into the bar unasked. |
| Tap the active tab again → scroll to top | automatic (`tapActiveTab`) |
| Large titles, a header bar with the title while scrolling | page title as `h1` in `.page-head` (`h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, 'Titel'), …))`). The header bar (`appBar` in `js/native.js`) finds it by itself. |
| Sub-page slides in from the right, swipe back from the left edge | sub-pages have their own address (`#/area/subpage`) and a back link `h('a', { class: 'back', href: '#/area' }, icon('chevron', 14), 'Übersicht')`. Swiping and the back arrow of the header bar use it. |
| Pull to refresh | automatic. Areas where dragging means something else (canvas, map, sortable list) get `data-no-pull`. |
| Sheet from the bottom instead of a popup | `modal()`, `confirmDialog()`, `promptDialog()` from `js/ui.js` – automatically a sheet with a grabber on the phone; dragging down closes it. Own sheets: `dragToClose(el, close)`. |
| Long press → actions | `onLongPress(el, fn)` from `js/native.js` + `actionSheet({ title, actions })` from `js/ui.js` (like the chats in the history). Small edit/delete buttons only on the computer. |
| “More” menu as a list with coloured icons | new entry in the catalogue (`aegis/navigation.py`) + colour `--tile` in `css/native.css` |
| Swipe a row sideways → actions | `swipeActions(row, actions)` from `js/native.js` returns the element for the list (phone only; like the chats in the history). |
| Closing a window | the X comes from `modal()` itself (round button top right, hit area ≥ 44 pt), plus tapping beside it, dragging down, Escape, switching pages. The second tap of a double tap hits nothing underneath (`swallowGhostTaps()`, also for own sheets like the bell). |

**Never:** home-made windows (`h('div', { class: 'overlay' })` – the fine-tuning windows used to be like that and could not
be closed on the phone), the browser’s `alert()`, `confirm()`, `prompt()`, own fixed-position popups on the phone, links that
open a new browser page to navigate inside Ægis, hover as the only way to reach an action.

## 3. Touch like an app

- **Tap feedback:** buttons (`.btn`, `.icon-btn`, `.chip`) and list rows (`.nav-item`, `.conv`, `.menu-row`, `.action-row`)
  react when tapped (smaller/paler or highlighted). New tappable elements use these classes or go into the list in
  `css/native.css`.
- **No text selection and no system menu on controls** (buttons, tabs, menus, titles). Content (chat answers, documents,
  tables) stays selectable.
- **The app stands still:** no rubber band of the whole page and no double-tap zoom (`html` in `css/native.css`). Dragging
  only works in areas that scroll.
- **Keyboard goes away while scrolling** (like WhatsApp): automatic (`dismissKeyboardOnDrag()`).
- **No zoom:** input fields on touch devices at least 16 px (otherwise iOS zooms), `maximum-scale=1`, no pinch zoom of the
  interface in the Home Screen app (`lockZoom()`).
- **Targets big enough:** at least 40 × 40 pt, list rows ≥ 44 pt.
- **No “sticky” hover:** don’t use hover backgrounds as a state – `css/native.css` resets them on touch devices.

## 4. Look

- Phone (≤ 820 px): content edge to edge, page margins 16 px (`.page` does that), cards with round corners inside.
- Motion only for orientation: switching tabs without motion, deeper from the right, back from the left, sheets from the
  bottom. Only `transform`/`opacity`, short (≤ 0.35 s), `prefers-reduced-motion` is respected.
- Always check light and dark. Colours from the variables (`--text`, `--accent`, `--chart-surface`, `--series-1` …), never
  hard-coded: since 0.69.0 every user picks a **colour theme** (`js/farben.js`, Profile → Display) that replaces `--accent`,
  `--grad`, `--blob-*` and the first chart colours. Chart widgets get their own colours via `--series-*` on the frame.
- **Nothing overlaps:** tool buttons, badges and counters never float over titles or icons (own row or own space). Shorten
  long titles with `…` (text in its own `span` with `text-overflow`). Axis labels in charts only via `xLabels()` in
  `js/widgets.js` (measures the width, leaves out what does not fit). Always look at small sizes (widget “Small”,
  1180–1366 px width, phone) – that is where it showed first.
- **Glass 2.0 (0.82.0, `css/glas.css`, loaded last):** depth through the glossy edge `--edge`, the light gradient `--sheen`
  and shadows `--depth-1…3`; background blur only on floating surfaces (see [A fast and frugal interface](ui-performance.md)).
  Sidebar areas have colour tiles (`--tile` per `data-nav` in `css/glas.css` – a new area needs a new colour there). The
  sidebar can be collapsed to icons on the computer (`.layout.schmal`), “Administration” can be folded, and it
  shows “Your team”.
- On the computer the familiar picture stays (sidebar, dialogs in the centre). Phone rules live under
  `@media (max-width: 820px)` or `(hover: none) and (pointer: coarse)`.

## 5. Texts and languages (since 0.91.0)

- Every **new** visible text goes through the catalog: `t('area.key')` from `js/i18n.js`, with the text in
  `aegis/web/i18n/de.json` **and** `en.json` (same keys, same `{placeholders}`). German is the source and the fallback.
- Dates and numbers: use `num`, `dateTime`, `relTime`, `whenLabel` from `js/ui.js` or `toLocale…(locale())` – never a
  fixed `'de-DE'` in new code.
- A file whose texts are all in the catalog gets the comment `// i18n: all texts from the catalog`; the test then
  refuses German literals in it.
- The user picks the language in Profile → Sprache (stored per account, the same on every device); without a choice
  the browser language decides. Switching fires `aegis:lang`, the frame and the open page are drawn again.
- Before sign-in the language switch sits on the sign-in page itself; a language picked there becomes the account's
  choice if it has none yet (`LOGIN_LANGUAGE` in `js/views/auth.js`, taken over in `app.js` → `adoptLanguage`).
- Shared words have shared keys: `common.cancel`, `common.delete`, `common.save`, `common.close`, `common.open`,
  `common.rename`, `common.done`, `common.retry`. Role names come from `ROLE_LABELS` (catalog `role.<id>`).
- Counts: `tn('area.key', n)` with `area.key.one` and `area.key.other` in every catalog. Text with highlighted parts:
  `tNodes('area.key', { name: h('strong', {}, name) })` keeps the word order of each language.
- Tool names: `tool.<name>` and `toolcat.<category>` (German equal to the server label, checked by the test).
- Module-level tables with texts (tabs, states, filters) are built with `lazy(() => …)` from `js/i18n.js`: module code
  runs before the catalogs are loaded, and the table is built again after a language switch.
- Names sent by the server are translated by key with the server text as fallback: navigation `nav.<id>` and
  `navdesc.<id>`, start page widgets `wid.<id>`, `widdesc.<id>`, `widvar.<key>`, `widcat.*`, `widsize.*`, `widcolor.*`,
  `widpreset.*` (German equal to the server, checked by the test). A renamed widget or page needs both catalogs.
- Tools from `/api/tools`: `localTools(list)` from `js/i18n.js` translates name and category; `fromServer(key, text)`
  translates any server text that is exactly the catalog's German wording and shows anything else as sent.
- Server label tables (states, kinds, relations) are translated by their key with a fallback, e.g.
  ``t(`warel.${key}`, null, label)``; a test compares the German catalog with the server's table.
- Messages from the server (every error raised in `aegis/`): write them in German
  as before and add the English text to `aegis/i18n/en.json` (same `{placeholders}`, a variable part becomes a
  placeholder named after the expression). `tests/test_servertext.py` lists every message that has none.
- Display texts in API answers (labels, hints, notes, options) are translated on the way out by
  `servertext.translate_json`: add their English to `aegis/i18n/en.json` too. Values the program reads go under a key
  from `servertext.MACHINE_KEYS` (`id`, `status`, `kind`, `slug`, `value` …) or are single lower-case words, so they
  never change; options are `[value, label]` pairs.
- Telegram: write the bot's texts in German with `bot.send_text` as before and add each line to `aegis/i18n/en.json`;
  `send_text` translates line by line for the chat's language (`bot.say(chat_id, text)` for texts sent another way).
  A plural is two whole sentences, not `Schritt{'e' if …}`; a template with a single fixed word only matches values
  without spaces. AI answers go out with `translate=False`.
- PDF reports: build paragraphs with `Paragraph` from `reports/design.py` (it translates) and pass labels through
  `D.tr()` before `.upper()`. A report made outside a request runs inside
  `servertext.using(servertext.user_language(core, user))`.
- Model calls: always get the provider with `llm.get_provider()` – it adds the note on the answer language. A call
  that must stay German (training data, questions about German documents) runs inside `servertext.using("de")`.
- Demo model (`aegis/llm/local.py`): its answers are German texts like any other server text – a new answer needs its
  lines in `aegis/i18n/en.json`. It answers in English when the language note is in the system message; a new English
  prompt goes into `_ENGLISH_PROMPTS` (rewritten to the German wording its patterns know). Chat stream events other
  than the answer text are translated like JSON answers (`_sse()` in `routers/chat.py`).
- Quotation marks in CSS (`::before`/`::after`): add an `html:lang(en)` rule with “…”.
- Findings and other texts the server shows: write each variant as a whole sentence (`"1 Firma"` / `f"{n} Firmen"`,
  never `Firma{'en' if …}`), and prefer one f-string over gluing pieces with `+`. Where pieces are glued anyway
  (`". Beispiel: …"`), `servertext.compose()` translates them sentence by sentence for the keys `title`, `detail`
  and `advice`, and the catalog holds each piece without its leading punctuation.
- Amounts typed by the user: `parseAmount()` from `views/verbrauch.js` reads "1.234,50" as well as "1,234.50".
- Settings: label and help text of every setting come from `setting.<key>` and `setting.<key>.help` (German equal to
  `aegis.core.SETTINGS`, checked by the test). A new or reworded setting needs both catalog entries; `settingSpec()` in
  `views/admin.js` shows a server text the catalog doesn't know in exactly that wording as sent.
- Translated so far: the frame (`app.js`), the shared helpers (`ui.js`) and sign-in (`views/auth.js`) since 0.94.0, the
  chat page (`views/chat.js`) since 0.95.0, the settings page, users and audit log (`views/admin.js`) since 0.96.0, the other settings tabs (`keys.js`, `zugriff.js`,
  `kirechner.js`, `server.js`, `systemprompt.js`, `ueberschreibung.js`) and the profile since 0.109.0; the home page
  with its widgets, the lab, tasks, jobs, usage & costs, the sidebar editor and shared parts (L3a), knowledge,
  case files and the team building blocks (L3b), skills, vault and terminal (L3c), the AI team and projects
  (L3d), email, WhatsApp and wellbeing (L3e), research, traffic cameras and the AI radar (L3f), local AI and trading (L3g) after that. The safety override
  keeps its typed phrases German (the server matches them), so `ueberschreibung.js` has no marker.
  Pages that are not translated yet stay German until the English catalog covers them (nightly list L2b/L2c/L3).

## 6. Check

- `.venv/bin/python -m pytest tests/test_ui_richtlinie.py tests/test_i18n.py`
- `node e2e/sprache.mjs` – language switch, English frame, automatic language (screenshots 1160–1163)
- `node e2e/sprache-rahmen.mjs` – English first setup, sign-in, frame, palette and dialogs (screenshots 1164–1167)
- `node e2e/sprache-seiten.mjs` – English home page, widget catalog, lab, tasks, jobs, usage, sidebar (screenshots 1188–1193)
- `node e2e/sprache-seiten-daten.mjs` – English pages with seeded content: knowledge, case files … (screenshots 1194–)
- `node e2e/sprache-chat.mjs` – English chat page, command menu, answer and workspace (screenshots 1175–1178)
- `node e2e/zugang.mjs` – screen reader names, keyboard, contrast on every page; add new pages to its list `PAGES`. What a page has to
  do for it: [Accessibility](accessibility.md#for-developers) (screenshots 1375–1378)
- `node e2e/handy-bedienung.mjs` – windows, double tap, swiping (screenshots 950–957)
- `node e2e/app-gefuehl.mjs` – iPhone 16 Pro as a Home Screen app, every API response delayed by 900 ms (Pi), screenshots
  840–851. New modules: look at the page once at 402 × 874 (light + dark) and deliver a screenshot.
