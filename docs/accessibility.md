# Accessibility

Ægis can be used with a screen reader, with the keyboard alone and with stronger contrast. This page describes what is there and
what a new page has to do for it.

## For people

- **Screen reader** (VoiceOver, NVDA, TalkBack): every button, field and switch has a name and a state, headings have no gaps,
  the open page is marked in the sidebar. A page change is announced by its title; an answer in the chat is read out once, when
  it is complete.
- **Keyboard:** <kbd>Tab</kbd> reaches everything, the first stop is a link past the sidebar. <kbd>?</kbd> shows the shortcuts.

  | Key | |
  | --- | --- |
  | <kbd>Ctrl</kbd>/<kbd>⌘</kbd> + <kbd>K</kbd> | Search everywhere and run commands |
  | Arrow keys, <kbd>Home</kbd>, <kbd>End</kbd> | Move between tabs, menu items and sidebar entries |
  | <kbd>Enter</kbd> · <kbd>Esc</kbd> | Select · close a dialog or menu |
  | <kbd>/</kbd> | In an empty chat field: commands and skills |

- **Contrast:** all texts reach WCAG AA (4.5:1) in the light and the dark theme. *Profile → Display → Contrast* switches to high contrast: stronger text, clear borders, no transparency. "Automatic" follows the system
  (*Increase contrast* on Mac and iPhone, contrast themes on Windows).
- **Less motion** follows the system setting, larger text on a computer is under *Profile → Display*.
- **Reading aloud** without the cloud: [local voice](voice.md).

![High contrast](screenshots/1377-access-high-contrast.png)

**Known limits.** Zooming with two fingers is off in the phone app, because it should behave like an app; the zoom of the system
(iPhone: *Settings → Accessibility → Zoom*) works. The 3D views and the terminal are pictures for a screen reader.

## For developers

`aegis/web/js/zugang.js` and `css/zugang.css` work for the whole interface from the outside, so new pages get this for free:
states for `.segmented`, tabs and radio groups, names for switches whose text stands beside them, heading levels, arrow keys,
announcements, the focus after a page change and after a page has redrawn itself. Dialogs from `modal()` keep the focus inside and give
it back.

What a page has to do itself:

- A button with only an icon needs a `title` or `aria-label`.
- Clickable things are `<button>` or `<a href>`, not a `<div>` with a click handler.
- Pictures need `alt`; decoration gets `aria-hidden="true"`.
- Text colours come from the tokens (`--text`, `--text-2`, `--text-3`, `--ok`, `--warn`, `--danger`, `--accent`). White text on the
  colour gradient uses `--grad-text` instead of `--grad`. Do not make text paler with `opacity`.
- Something that happens without a click and matters: `announce(text)` from `zugang.js`.

`node e2e/zugang.mjs` checks every page in both themes, on the phone and in high contrast. It measures the contrast on the picture, so
glass and glows count as they are seen. New pages go into its list `PAGES`.
