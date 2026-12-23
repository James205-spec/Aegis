# Winter look

In December Ægis gets winter colours, gentle snowfall behind the content and in the [knowledge net](knowledge-graph.md), and a
small hat on its orb. It comes and goes by itself – nobody has to switch anything on or off:

| Year | From | Until |
| --- | --- | --- |
| 2026 | 24 December | 31 December |
| from 2027 on, every year | 1 December | 31 December |

The page switches at midnight of the device, also when it stays open. The chosen colour world stays stored underneath and is
back on 1 January.

![The start page in winter](screenshots/1620-winter-start-page.png)

**To change it:** Profile → Display → Color scheme → *Winter look*: with snowfall, colours only, or off. The choice belongs to
the account and applies on every device. A preview shows the look for 20 seconds at any time of the year. In the chat it works
with “turn off the snow”, on Telegram with `/startseite winter an`, `/startseite winter ohne schnee` or `/startseite winter aus`.

## For developers

- `aegis/winter.py` knows the dates and the user's choice (`ui_prefs.winter`) and sends both with `/api/auth/status`.
- `aegis/web/js/winter.js` compares them with the date of the device and draws the snow: one loop for all surfaces, 24 frames
  a second. The snow stands still without focus, behind an open window and with “reduce motion”.
- `aegis/web/css/winter.css` only sets the variables that a colour world sets too. While it snows, no surface blurs its
  background (see [A fast and frugal interface](ui-performance.md)); a new surface with `backdrop-filter` goes into the list
  there – `tests/test_winter.py` checks it.
- `AEGIS_WINTER=aus` leaves the look out. The browser tests run that way (`e2e/preload.mjs`), so their pictures and colours are
  the same all year round. The look itself is checked by `node e2e/weihnachten.mjs` with a set date.
