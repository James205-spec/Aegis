# AI radar

The AI radar (sidebar → **AI Radar**) keeps watching what is new in the AI world and reports new models as soon as they
appear: as a notification on Mac and iPhone, in the bell and – if linked – in Telegram.

## Where the news comes from

| Kind | What Ægis reads | Interval | Key |
| --- | --- | --- | --- |
| Provider model lists | OpenRouter (almost all providers), OpenAI, Anthropic, Mistral, Google Gemini, xAI, DeepSeek | 2 minutes (adjustable, at least 1 minute) | OpenRouter none; OpenAI, Anthropic, Mistral use the keys under *AI providers*; Google, xAI, DeepSeek optional |
| Hugging Face | new model repos of 23 labs, plus “trending” | 5 minutes | none |
| GitHub | newly created AI repos that collect stars quickly; new repos of 14 labs; releases of important tools and SDKs | 15–30 minutes | optional (a token raises the limit from 60 to 5,000 requests per hour) |
| Blogs and feeds | RSS/Atom of OpenAI, Google DeepMind, Google, Mistral, Hugging Face and others, plus trade press | 5 minutes | none |
| Web pages and changelogs | pages without a feed (e.g. Anthropic news, API changelogs): Ægis remembers links or text lines and reports what is added | 10 minutes | none |
| Hacker News | AI topics from 200 points | 10 minutes | none |
| X profiles | official X API | 15 minutes (at least 5) | bearer token, paid |
| Instagram profiles | Meta’s official Instagram API (Business Discovery) | 15 minutes | access token and your own business/creator account |
| Bluesky profiles | open, public API | 5 minutes | none |

The earliest signal are the **model lists**: when a provider releases a model, its ID shows up there – usually before the
blog post. If the same model then appears in other places, it is listed under “also seen at”; only the first sighting is
reported.

Add your own sources under *AI Radar → Sources*. One field is enough: `@profile`, the address of a blog (Ægis finds
the feed itself), a GitHub repo, a Hugging Face organisation or any page.

## What counts as important

- Every new model ID in a model list – unless it is only a dated snapshot of a known model.
- New model repos of the big labs on Hugging Face.
- Articles and posts that sound like a model announcement or carry a model name with a version number in the title. Trade
  press never becomes “important” by itself.
- Everything containing one of your keywords (*Settings → AI radar*). Muted terms are not recorded at all.

The first run of every source only remembers the state and reports nothing. If many entries arrive at once there is one
combined notification. Everyone chooses in the AI radar whether they get *only important*, *everything* or *nothing*;
administrators start with “only important”, everybody else without notifications.

## X and Instagram: only the official way

Ægis never signs in to X or Instagram and never reads their web interface. Detours such as Nitter, RSSHub or other RSS
bridges violate the platforms’ terms of use and are therefore not built in.

**X.** The API is paid and billed by usage (as of August 2026 around 0.005 US dollars per post read according to price
overviews, no free tier any more; please check the developer portal). Ægis only asks for posts newer than the last one seen
– requests without new posts cost nothing. The monthly limit (*X API: at most posts read per month*, default 1,000) caps the
cost; once reached, X profiles rest until the first of the month. Replies and reposts of others are not read.

**Instagram.** Meta allows reading other profiles only through “Business Discovery”. That needs your own Instagram account
as business or creator, connected to a Facebook page, an app on developers.facebook.com and an access token with
`instagram_basic`, `instagram_manage_insights` and `pages_read_engagement`. Only public business and creator profiles can be
read. Long-lived tokens expire after 60 days; Ægis shows that as an error of the source.

Without a key, X and Instagram profiles stay in the list but rest – no request goes out.

## Notifications: continuous, evening PDF, both or off

Everyone chooses under *AI Radar → Notifications* (and on the sub-page *Evening reports*):

| Choice | What happens |
| --- | --- |
| **Off** | No notifications at all. New findings still appear in the radar. |
| **Continuous** | Every important finding (or everything) right away – push, bell, Telegram. |
| **Evening PDF** | Once a day at the chosen time a PDF with everything new since the last report. No messages during the day. |
| **Both** | Instant messages and the evening PDF. |

People who already had notifications switched on get the evening PDF from 0.84.0 on; employees stay off until they
choose. Time (default 21:00, `radar_digest_time`, time zone `radar_digest_timezone`) and comparison model can be set per
person.

![Notifications](screenshots/1130-ai-radar-notifications.png)
![Evening reports](screenshots/1131-ai-radar-evening-reports.png)

The report has a loop of its own, so it comes even when a source is slow or stuck, and a restart (every update restarts
the Pi) while it is being built only delays it. If images and benchmarks take longer than ten minutes, it goes out
without the rest. The **Health** page (`#/zustand`) says when the report last came, and why it doesn't: radar switched
off, or *Off*/*Continuous* chosen.

### What the evening PDF contains

1. **Page 1:** key figures, “The essentials in brief” (written by the summary model if one is set up, otherwise built from
   the entries), the image of the most important post, charts (news by kind, most active providers, last 14 days).
2. **New models** with a benchmark comparison against the comparison model: chart and table, only for benchmarks both
   models report in the same version, with the difference in percentage points and links to both sources.
3. **Important announcements** with the preview images of the blogs (`og:image` or the image in the feed), the AI short
   version and the link.
4. **Further news** as a table, every title clickable; **comparison values** of the comparison model; how the report was made.

Example: [docs/examples/ai-radar-evening-report.pdf](examples/ai-radar-evening-report.pdf) (simulated sources).

![PDF page 1](screenshots/1133-evening-report-pdf-page-1.png)

### Benchmarks and the comparison model

- **Default: Claude Opus 5.5.** Its official values (Anthropic announcement, 22 September 2026) are built in
  (`aegis/radar/benchmarks.py`). Another model can be chosen per person or as default (`radar_compare_model`); Ægis then
  reads its values from its announcement (`radar_compare_url`) or finds it via the web search, and remembers them for
  30 days (`radar_benchmarks`).
- Values come from the announcement of the new model. If a model has none, Ægis searches the web for it (at most three
  models per report, `radar_digest_search`).
- **Every value appears verbatim on the linked page.** If a language model helps reading a page, each number it returns is
  checked against the text and dropped if it is not there. Nothing is estimated or averaged.
- Images are only downloaded if `robots.txt` allows it (`radar_digest_images` switches them off); each one names its source.

## Security and consideration

- Only addresses on the public internet are fetched, also after redirects. Keys never go to any host other than the one
  they are meant for.
- All keys are stored AES-256-GCM encrypted in the settings and never shown again.
- Web pages without a feed are only read if their `robots.txt` allows it. Conditional requests (ETag) spare the sources.
- After errors the intervals grow up to six hours; the state of every source is shown under *Sources*.
- If the Mac app is paired with the Pi, only the Pi checks – the findings appear in the Mac app through the sync.

## Telegram and chat

- `/radar` – new models and important announcements of the last seven days, `/radar alle` – everything new
- `/radar quellen` – state of the sources, `/radar jetzt` – check now
- `/radar folgen address` and `/radar entfolgen name` – manage sources
- `/radar mitteilungen wichtig|alle|aus` – notifications important/all/off
- `/radar benachrichtigung aus|dauernd|abend|beides` – choose continuous notifications, evening PDF, both or nothing
- `/radar bericht` – the report of the last 24 hours as a PDF right now, `/radar uhrzeit 21:00`, `/radar vergleich GPT-6`
  (`/radar vergleich standard` resets it)
- In the chat: “Send me the AI news as a PDF”, “Compare new models with Gemini 3.5 Pro” – tool *AI radar: manage*.
- In the chat: “Is there a new model from Mistral?” or “What happened in AI this week?” – Ægis uses the *AI radar: news* tool.

## Limits

- The radar only knows what its sources report. A model first shown only on stage appears once a source mentions it.
- Pages that build their content only in the browser cannot be read; the source then shows an error.
- Addresses of the built-in sources can change. If one fails, it is listed under *Sources* with an error and can be paused or
  replaced by your own.

## Check

- `pytest tests/test_radar.py` – readers, classification, intervals, notifications, rights, Telegram, chat tool
- `pytest tests/test_radar_digest.py` – delivery choice, schedule, PDF (images, links, benchmark comparison), robots.txt,
  values checked against the page, Telegram and chat
- `node e2e/radar.mjs` – flow in the browser with simulated sources (screenshots 130–136, 1130–1133)
