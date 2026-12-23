# WhatsApp agent

The WhatsApp agent analyses your own WhatsApp chats. It answers questions such as "Do I keep in touch enough with family
and friends?", describes how you write yourself, and on request suggests messages in your style. You find it in the left
column under **WhatsApp**, in the chat and on Telegram.

## How chats get into Ægis

Through WhatsApp's official **"Export chat"** feature – or automatically (see [below](#automatic-sync--no-daily-export)).
You choose every chat yourself.

| iPhone | Android |
|---|---|
| open the chat → tap the name at the top → "Export Chat" at the very bottom → "Attach Media" → save to "Files" or AirDrop to the Mac | open the chat → ⋮ → "More" → "Export chat" → "Include media" → save to Drive or "Files" |

Then upload the ZIP or TXT file under **WhatsApp → Import chats** (several at once are possible) or send it on
Telegram with the caption `/whatsapp`. Ægis shows a preview: participants, period, message types, media. You choose which
name is you (Ægis suggests it), the contact and the relationship. Importing the same chat again only adds new messages.

Ægis reads iPhone and Android exports in German and English, with 24-hour and AM/PM times, multi-line, deleted and edited
messages, attachments, omitted media, calls, locations and polls. Group chats don't belong to one contact; Ægis assigns a
person's messages by their name.

## Automatic sync – no daily export

Under **WhatsApp → Automatic** Ægis fetches new messages itself. Reading happens only on your computer; Ægis never
connects to WhatsApp and uses no WhatsApp protocol. The sources:

| Source | What Ægis reads | Interval (default) |
|---|---|---|
| **WhatsApp for Mac** (recommended) | The official app stores all chats unencrypted in `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite`. It is a linked device of your phone and receives every new message in real time. | every 5 minutes while the Ægis app is running |
| **WhatsApp for Windows** | Ægis finds the app itself: Microsoft Store (`%LOCALAPPDATA%\Packages\5319275A.WhatsAppDesktop_…`), beta (`5319275A.51895FA4EA97F_…`) and the old installation (`%APPDATA%\WhatsApp`). **Honestly:** this app stores chats encrypted (its own encrypted databases or WhatsApp Web's encrypted storage). Ægis doesn't get around that, says so on the page and offers the iPhone backup or the inbox folder instead. Only if a readable database in the known format exists there does Ægis sync it like on the Mac. | every 5 minutes (only if readable) |
| **iPhone backup** (Finder; on Windows "Apple Devices"/iTunes) | The same database in an **unencrypted** backup, with the whole history. Ægis looks in `~/Library/Application Support/MobileSync/Backup`, `%USERPROFILE%\Apple\MobileSync\Backup` (Apple Devices, iTunes from the Store) and `%APPDATA%\Apple Computer\MobileSync\Backup` (classic iTunes). Ægis doesn't read encrypted backups. | checks hourly |
| **Inbox folder** | Exports (ZIP/TXT) you put into `Ægis/WhatsApp-Eingang`, e.g. via "Export chat" → "Save to Files" in iCloud Drive or Google Drive. For Android or without a Mac. If Ægis finds iCloud Drive or OneDrive on the computer, it suggests a folder there. | every 10 minutes |

**With the Mac:** install WhatsApp for Mac (App Store or whatsapp.com/download) and link it under *WhatsApp on the iPhone →
Settings → Linked Devices*. In Ægis on the Mac: *WhatsApp → Automatic → Connect WhatsApp for Mac*. Ægis lists all
chats; those already imported are preselected. Tick more chats, choose the relationship, *Sync now*. After that
it runs by itself. If macOS asks "Ægis would like to access data from other apps", allow it – for background sync it is
best to enable Ægis under *System Settings → Privacy & Security → Full Disk Access*. Because the Ægis app isn't signed
through the App Store, macOS may forget this permission after an update; then a notice appears under *Automatic* and
enabling it again is enough.

**With the Windows PC:** in Ægis on the PC open *WhatsApp → Automatic*. Ægis shows whether and where WhatsApp for
Windows is installed and whether the chats are readable. Usually it says "encrypted" – then connect the iPhone by cable,
create a backup *on this PC* in the "Apple Devices" app (or iTunes) without "Encrypt local backup", and tap *Use iPhone backup*. Without a cable: save exports from the phone to iCloud Drive or OneDrive and let Ægis watch the suggested
inbox folder. If sync already runs on the Mac, the chats reach the PC through the server anyway.

![WhatsApp for Windows found – encrypted, backup instead](screenshots/680-wa-windows-found.png)

![Automatic sync: choosing chats](screenshots/171-wa-auto-choose-chats.png)
![After syncing](screenshots/172-wa-auto-synced.png)

- **Nothing twice:** for each chat Ægis remembers the last message it read. Messages already present from an export are
  recognised (same time ±2 minutes, sender, type, text). If WhatsApp hasn't written anything since last time, Ægis doesn't
  even read the database.
- **A copy is read** (with its WAL file, so the very newest messages are included) in a private temp folder and deleted
  immediately. The running WhatsApp app doesn't notice.
- **New contacts** are only created for chats you select – with the phone number, so "open in WhatsApp" opens the right
  chat directly. Optional: *automatically add new one-to-one chats* (as "other"). Groups only by hand. Status, broadcast
  lists and channels stay out.
- **Voice messages and images** in new messages are analysed as on import (limits per run under *Settings → WhatsApp*).
- **Mac and server:** a source only runs on the computer where it was set up. What the Mac takes in reaches the server and
  the iPhone through sync (see [Raspberry Pi](raspberry-pi.md)). On the server or in the browser on the iPhone the page
  shows the state and points to the Mac or PC for setup.
- **Deleting:** sync doesn't bring back a deleted chat; it removes it from the selection. *Remove source* ends sync;
  imported chats stay. *Delete all WhatsApp data* also removes the sources.
- **Permissions:** sources can only be set up in the Ægis app on your own computer or by an administrator (otherwise
  someone could read folders of the server). Admins turn sync off under *Settings → WhatsApp → Sync chats automatically*.
- **Telegram:** `/whatsapp abgleich` fetches new messages right away (if the bot runs on the same computer) and shows the
  state of all sources. In the chat: "Fetch my new WhatsApp messages" (tool `whatsapp_sync`).

Tests: `tests/test_social_auto.py` (with a rebuilt `ChatStorage.sqlite` and rebuilt WhatsApp-for-Windows folders in
`tests/wadb_fixtures.py`), `node e2e/whatsapp-auto.mjs` (screenshots 170–175) and `node e2e/whatsapp-windows.mjs`
(680–683). Not yet checked with a real WhatsApp database; Windows detection is only tested with rebuilt folders. The Mac
schema comes from public descriptions of the app; Ægis skips missing columns.

### Why no direct connection to WhatsApp?

- There is no official API for reading chats of private numbers. Unofficial clients (rebuilt WhatsApp Web, libraries such
  as "whatsapp-web.js" or "Baileys") violate the terms of service. WhatsApp bans such numbers, sometimes permanently.
- Meta's **WhatsApp Business Cloud API** is official but only for business numbers, only for new messages from the time
  of connection, and needs a verified Meta business account. It isn't meant for private chats with family and friends.
- Hence: **export for reading, "Click to Chat" for sending.** Both are official and need no account, key or risk to your
  number.

## What Ægis makes of it

**Overview – do I keep in touch enough?** The contact score (0–100) is made up per person of 60 % contact days in the
last 90 days relative to the desired rhythm and 40 % of the current state (on rhythm, due, overdue, dormant). Partners
count triple, family and friends double. Default rhythm: partner daily, family weekly, friends every 14 days, work
monthly, acquaintances every 60 days – changeable per contact. On top: suggestions ("Get in touch with grandma again",
"Mum almost always writes first", "You write much less with Lukas"), cards by relationship and person, charts (contact
days per week, shares, ranking, initiative), a weekly heatmap and a search across all chats.

**My profile.** Your communication behaviour across all chats: message length, response time, time-of-day type and most
active hour, initiative, emojis, questions, voice messages, topics, differences per relationship. A radar chart shows
measured values (blue) and the AI assessment (violet). The AI describes your "type in chat", roles per relationship,
patterns, strengths and areas to develop.

**Writing style.** Rules Ægis measures from your messages (lowercase, end punctuation, length, several messages in a row,
emojis, laughter, abbreviations, greetings and goodbyes, typical phrases, formal or informal address), distributions and
typical example messages. Exactly these rules and examples are given to the language model when it writes drafts.

**Contact.** Key figures (messages, contact days, usual gap, longest pause, response times on both sides, who starts,
longest streak), traits as a radar chart, AI assessment (tone, topics, what matters to the person, dynamics, open
threads such as promises, occasions and dates, ideas), charts (history, time of day, weekday, response time, message
types), heatmap, language comparison, transcribed voice messages, described images, history and the contact's chats.

**Voice messages and images.** For exports with media, Voxtral (Mistral) transcribes voice messages and the audio of
videos, an image model (default `mistral-medium-latest`) describes photos: type, scene, occasion, text in the image, mood.
People are never identified. Stored are text, description and optionally a downscaled preview without metadata, not the
recording. This runs in the background after the import, newest media first (limits adjustable).

**Talking about a person.** "Talk to Ægis about Mum" opens a chat in which Ægis knows key figures, assessment and
history and searches the messages ("When did she suggest meeting?"). On Telegram: `/kontakt Mama`.

**Knowledge net.** On request Ægis reads all chats through and puts topics, people, places, events and companies into the
[knowledge net](knowledge-graph.md#reading-whatsapp-chats). Off until you switch it on there.

**PDF reports.** Behaviour profile and contact profile with score ring, trait bars, heatmap, charts, writing style and
method.

## Wellbeing

Self-observation from your own messages and your own working hours – only after consent, without AI provider, no
diagnosis. See [Wellbeing](wellbeing.md).

## Drafts – only with your approval

Ægis never writes a message to anyone by itself. Drafts are only created when you ask: on the contact page, via a
suggestion in the overview or in the chat ("Write Mum that I'm coming on Sunday"). Ægis suggests three variants (short,
warm, detailed), each with a style match in percent and notes where it deviates from your style. You edit the text and
approve it – then it is copied, and "open in WhatsApp" starts WhatsApp via the official `wa.me` link with the text. You
send it yourself. If the contact has a phone number, the right chat opens directly.

## Limits of the assessment

- The assessment describes **communication behaviour in a chat** – no personality, no diagnosis. It is labelled as an AI
  assessment.
- **Every statement needs a verbatim quote** that Ægis finds in the chat. Unsupported statements are discarded and counted
  ("discarded: 1 without verbatim evidence").
- **No sensitive traits:** statements about health, religion, politics, sexuality or origin are discarded, even if they
  were supported.
- Measured values (response times, initiative, length) are rules, not AI.

## Privacy

- Everyone only sees their own chats; administrators can't see anyone else's either. Admins decide under *Settings → WhatsApp* which roles may use the agent.
- Everything is stored AES-256 encrypted in the Ægis database on your computer or server. The AI provider only receives
  excerpts for assessments and drafts, plus voice messages and images for analysis, and only if the respective feature is
  switched on.
- **Deleting:** single chats, a contact with everything (one-to-one chats, their messages in groups, transcripts, images,
  assessment, drafts, conversations about them, what the knowledge net learned from them) or all WhatsApp data at once. The log only records that something was
  deleted, with counts, without contents.
- You are analysing chats that involve other people. Use it for yourself, in a private context, and don't pass on
  assessments about others.

## Settings

*Settings → WhatsApp*: agent on/off, roles, automatic sync on/off, transcription and maximum per import, image
description with model and maximum, store previews, AI assessment and drafts with model (empty: the chat's default model;
for the best style imitation a large model, e.g. `mistral:mistral-large-latest`). For Voxtral the Mistral key under
*AI provider* is enough.

## Telegram

| Command | Effect |
|---|---|
| export as a file with `/whatsapp` (optionally `/whatsapp familie` or `/whatsapp YourName`) | imports the chat, analyses voice messages and images and reports the result |
| `/whatsapp` | contact score with suggestions |
| `/whatsapp ich` | your communication profile and writing style |
| `/whatsapp abgleich` | fetch new messages from WhatsApp for Mac, iPhone backup or inbox folder, state of the sources |
| `/kontakte` | contacts with rhythm |
| `/kontakt Name` | conversation about this person – then questions and drafts on request |
