# Large displays

Ægis is designed in pixels, so on 27- and 32-inch monitors the interface used to look tiny and lost. Since 2026-11-28 it
scales itself up automatically, as if you pressed Ctrl/Cmd + “+”.

## How Ægis calculates the scale

`aegis/web/js/scale.js` runs before the first paint (a classic script in `<head>`) and sets `zoom` on `<html>`:

- Scale = screen ÷ Full HD (1920×1080), at most 200 %, in 5 % steps.
- At most so much that at least 1280×900 points remain in the window.
- Up to 820 px width (phone) always 100 %.

| Screen (as the browser sees it) | Scale |
|---|---|
| Full HD 1920×1080, laptop, phone | 100 % |
| 27-inch 1440p at 125 % (2048×1152) | 105 % |
| 27-inch 2560×1440, 27-inch Mac Retina, 4K at 150 % | 130 % |
| half a window on a 4K monitor | 150 % |
| 32-inch 3840×2160 at 100 % | 200 % |

By hand: **Profile → Display**. This applies per device (`localStorage`
`aegis.anzeige`).

If plenty of width remains after scaling (window ÷ scale ≥ 1760 px), `<html>` gets the class `breit` and the pages become
wider (see the end of `app.css`).

## Rules for new code

- **vh/vw** in CSS always as `calc(60vh * var(--vk, 1))`. Some engines scale vh/vw with `zoom`; `--vk` compensates. Full-height
  areas use `height: 100%` when scaled (`html[data-zoom]`).
- **Positioning elements at the cursor or a button:** `getBoundingClientRect()` and `clientX` return window pixels,
  `style.left/top` expects CSS pixels of the page. Convert with `zoomK()` from `js/ui.js`:
  `` pop.style.left = `${rect.left / zoomK()}px` ``. Comparing a rectangle with the cursor needs nothing.
- **Canvas:** pixel density `devicePixelRatio * zoomK()`, hit testing via `canvas.width / rect.width`.

Check: `node e2e/grosse-monitore.mjs` (all pages in 10 sizes, screenshots 670–678) and `tests/test_grosse_monitore.py`.
