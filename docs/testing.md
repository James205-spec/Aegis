# Tests

No test needs the network or a real key: every external service is simulated from its documented response format.

## Quick check while you work

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -n auto --dist loadfile    # all Python tests side by side (about 5 instead of 16 minutes)
node e2e/changed.mjs --list                           # which browser flows does my change touch?
node e2e/changed.mjs                                  # run exactly those, several at a time
```

`e2e/changed.mjs` compares with `origin/main` (including files you have not committed yet), looks up the touched areas
in [`e2e/flows.json`](../e2e/flows.json) and starts only their flows. A flow also runs when its own script, its test
server or its fixtures change. Changes to the core (`app.py`, `ui.js`, `app.css` …) and files the map does not know
start the core flows.

| Command | What it does |
|---|---|
| `node e2e/changed.mjs --base HEAD~1` | changes since a certain state |
| `node e2e/changed.mjs --files aegis/osint/person.py` | as if only this file had changed |
| `node e2e/changed.mjs --flows team,run:osint` | exactly these flows |
| `node e2e/changed.mjs --all` | every flow |
| `--jobs 2` | how many run at the same time (default: one per CPU core, at most 4) |
| `--screenshots` | write `docs/screenshots` at full size |

A check changes nothing in the repository: images and logs go to a temporary folder, and pages render at normal instead
of double resolution, which the software renderer finishes much faster (`e2e/preload.mjs`). A flow that fails while
others run beside it gets one more try; only a second failure counts.

## Screenshots for the documentation

Start the flow directly with `AEGIS_E2E_ENGLISH=1`. It renders at double resolution into `docs/screenshots`:

```bash
AEGIS_E2E_ENGLISH=1 node --import ./e2e/preload.mjs e2e/iphone-widget.mjs
AEGIS_E2E_ENGLISH=1 AEGIS_E2E_PARTS=osint,person node --import ./e2e/preload.mjs e2e/run.mjs    # only some parts
```

**All pictures in the documentation are in English**, although most flows click through the German interface. Right before
a picture is taken, `e2e/lib-english.mjs` replaces every text on the page by its English version and puts the German one
back afterwards. It uses the app's own catalogs (`aegis/web/i18n`, `aegis/i18n`); names, questions and answers of the demo
world are in `e2e/english-demo.json`. After adding demo data, look for gaps:

```bash
AEGIS_E2E_ENGLISH=1 AEGIS_E2E_MISSING=/tmp/missing.jsonl node --import ./e2e/preload.mjs e2e/iphone-widget.mjs
```

Each line of that file is a picture, a text without a translation and what the picture shows instead.

Shrink new pictures before you commit them, for example with `pngquant --quality 80-95 --ext .png --force <files>`: it cuts
them to about a third without a visible difference, and the pages load faster.

Only commit the pictures a page links to (`tests/test_public.py` checks that); `git clean -n docs/screenshots` lists the
others.

`e2e/run.mjs` consists of a short start (setup, knowledge base, first chat) and the parts `chat`, `wissen`, `osint`,
`sprache`, `person`, `whatsapp`, `steuerung` and `app`. Each part only needs the start, so they can run on their own.

## Adding a flow

1. Take the port from `AEGIS_E2E_PORT` (up to 20 ports from there on belong to the flow) and Python from `AEGIS_PYTHON`.
2. Write files only below a temporary folder, never into `aegis/`.
3. Add the flow and the files it checks to an area in `e2e/flows.json`.

## GitHub

Pushes to `main` start no tests on GitHub, so run them locally before each push. The *Tests* workflow runs

- **by hand** (Actions → Tests → Run workflow): everything – Python tests, all browser flows, container and installer;
- **for pull requests:** the Python tests, the browser flows the change touches, and the container and installer checks
  only when `deploy/`, the Docker files, the requirements or the server's core changed.
