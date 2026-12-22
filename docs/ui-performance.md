# A fast and frugal interface

In November 2026 some pages took far too long to load when switching between them – above all the start page and the page
for new co-workers – and the interface needed too much computing power, even on an M5 Mac. This was measured, fixed and is
guarded by `node e2e/tempo.mjs`. These rules apply to everything new.

## What was measured

| Page (AI computer off, 12,000 training examples) | before | now |
| --- | --- | --- |
| Start page, returning | 4.3 s | 0.06 s |
| Start page, first visit | 4.3 s | 0.04 s visible, 1.3 s complete |
| AI team | 4.3 s | 0.06 s |
| New AI co-worker | 4.3 s | 0.07 s |
| Lab | 4.0 s | instant (computer status follows) |
| AI brain data per request (every 15 s) | 250 ms | 13 ms |
| 3D scenes | up to 120 fps (ProMotion), even without focus | 30, without focus 8, invisible 0 |

## Rules

- **Never wait for computers.** Interface and planning ask `local_ai(core).nodes(stale_ok=True)`: the last view at once,
  a fresh check runs alongside; simultaneous requests share one round; an older round never overwrites a newer one. Only
  an explicit “check” waits (`fresh=True`, `/api/team/rechner?frisch=1`). `team(core).compute()` and `local_models()`
  already do this, `warm_names()` only waits the very first time.
- **Cache expensive start-page data.** Whatever is requested every 15 seconds must not read big tables every time – like
  `_brain_areas` in `aegis/dashboard.py` (key from count, last ID, modification time).
- **Draw first, then load.** Pages show their skeleton at once and fill parts as soon as their data is there. The start
  page remembers the last state in memory (`memo` in `views/start.js`, never on the device).
- **3D only via `stage()`** (`js/widgets3d.js`): limited frame rate (30, without focus 8), size from the ResizeObserver,
  tooltips only with the mouse over the scene, observers are released.
- **No continuous motion behind glass.** Anything moving behind `.glass` (backdrop-filter) makes every glass re-blur in
  every frame – the background (`.aurora`) therefore stands still. Continuous animations only via `transform` and
  `opacity` (no growing shadows); SVG content in steps (`steps(…)`), because the browser repaints it on the CPU.
- **Blur only on floating surfaces (since 0.82.0).** Cards in the content (`.main .glass`) no longer have a
  `backdrop-filter`: over the static background it looks the same, but while scrolling the browser does not have to re-blur
  every card in every frame. Depth comes from the glossy edge (`--edge`), a light gradient (`--sheen`) and staggered
  shadows (`--depth-1…3` in `css/glas.css`). If a part of the content floats above others (menu, bar, sticky column), it
  gets the class `floating` or is listed in the exception list in `css/glas.css`. Measured in the sandbox (software
  graphics, CPU throttled 4×): AI team while scrolling 29 instead of 22 frames in 2.5 s; on 24 pages no positioned element
  moves.
- **Mascots move the whole `<svg>`** (`transform`, one layer for the GPU); inside the SVG only blinking and gaze change, in
  steps (`steps(1)`). Motion only from 40 px size.
- **Calm without focus.** Add new decorative motion to the `html.ruhig` list at the end of `css/app.css`. Progress
  indicators always run.

## Check

`.venv/bin/python -m pytest tests/test_tempo.py` (computer off, shared round, AI brain cache) and `node e2e/tempo.mjs`
(server `e2e/serve_tempo.py`: PC `pc-aus.tailnet` hangs for 6 s, 12,000 examples; screenshots 660–663). The real CPU load on
the Mac is shown by Activity Monitor (process “Ægis” or “WebContent”) – the sandbox has no GPU, so it cannot be measured
there.
