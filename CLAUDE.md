# Notes for Claude

- Reply to the maintainer in German. Pushing directly to `main` is allowed.
- **Everything on GitHub is in English** (since 2026-12-12 – the repository is about to go public): README, files in
  `docs/`, new `CHANGELOG.md` sections, commit messages, code comments in new files, captions of videos and screenshots.
  The app's interface stays German until the maintainer decides otherwise.
- **Nothing private in the repository:** no names, quotes, device names or addresses of real people in code, comments,
  docs, test data or screenshots; write "the maintainer" or leave it out. The demo person is Robin Falk (German) or Alex
  (English). Only commit screenshots a page links to, always in English and with
  an English file name (`AEGIS_E2E_ENGLISH=1`, see [docs/testing.md](docs/testing.md#screenshots-for-the-documentation)).
  Check: `tests/test_public.py`.
- **Bump the version on every push** (since 2026-11-28), so the states can be told apart: increase `__version__` in
  `aegis/__init__.py` (fixes = patch, new features = minor) and add a section `## X.Y.Z – date` to `CHANGELOG.md`.
  No git tags on a push (since 2026-12-22, the old ones are deleted). Run `git fetch` before committing and take the next
  free version (parallel threads).
- **No GitHub build:** the Pi pulls every new state of `main` by itself, Mac and PC fetch it from the Pi – without a
  server straight from GitHub – and rebuild themselves (Settings → Updates). Details: [docs/builds.md](docs/builds.md).
- **GitHub runs no tests on a push** (since 2026-12-22 – every blocked run sent an e-mail): run them locally before pushing,
  see [docs/testing.md](docs/testing.md). Never add `push` or `schedule` triggers to a workflow.
- Never update devices (Pi, Mac, PC) on your own.
- **UI guideline (since 2026-12-01):** on the phone Ægis must feel like a native app (WhatsApp/Instagram), not like a
  website, and pages must switch instantly. Every new page and module follows
  [docs/ui-guidelines.md](docs/ui-guidelines.md): title as `h1` in `.page-head`, sub-pages with a `.back` link, fill
  `main` only via `clear(main, …)`, dialogs via `modal()`/`confirmDialog()`/`actionSheet()` (never `alert`/`confirm`),
  list actions by long press. Check: `tests/test_ui_richtlinie.py`, `node e2e/app-gefuehl.mjs`.
- **GitHub page media:** `node e2e/record_setup_video.mjs` and `node e2e/record_tour_video.mjs` re-record the English
  videos in `docs/media/` (setup: first the app on your own computer, the server only when needed);
  `node e2e/record_clips.mjs` the short README clips (`docs/media/clip-*`).
