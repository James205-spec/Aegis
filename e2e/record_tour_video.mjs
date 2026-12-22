// Records the English feature tour for the GitHub page from the real screenshots in docs/screenshots
// (each one made by an e2e run of the app). Captions and the app's interface in English
// (shots from e2e/readme-englisch.mjs and e2e/tour-englisch.mjs).
//
//   node e2e/record_tour_video.mjs     → docs/media/tour.mp4, docs/media/tour.gif (first 26 s), docs/media/tour-poster.jpg
//
// Needs ffmpeg.
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { execFileSync as run } from 'node:child_process';
import { ORB, SCALE, VIEW, assemble, playPoster, cardHtml, sleep, startRecording } from './video/lib.mjs';

const require = createRequire(import.meta.url);
const videoLength = (file) => { const s = Math.round(Number((run('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file])).toString())); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const { chromium } = require('playwright');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const SHOTS = join(ROOT, 'docs/screenshots');
const OUT = join(ROOT, 'docs/media');
const work = mkdtempSync(join(tmpdir(), 'aegis-tour-'));

// [screenshot, kicker, title, text]
const SLIDES = [
  ['1430-readme-start', 'Home', 'A start page you design yourself', 'Widgets, a 3D brain that grows with every training, live status of everything running in the background.'],
  ['1431-readme-chat-sources', 'Knowledge', 'Answers with sources', 'Upload PDFs, Office files, images or whole ZIP archives. Every answer cites the exact page.'],
  ['1432-readme-ask-your-team', 'AI team', 'A team of AI co-workers', '“Ask your team” – Ægis hands the job to the right agent: research, code, assistant. Each with its own model and connectors.'],
  ['1436-tour-company-check', 'Research', 'Due diligence from public sources', 'Company register, sanctions lists, domains, imprint, press – risk score, findings and a designed PDF report.'],
  ['1438-tour-ai-investigator', 'Research', 'An AI investigator that keeps digging', 'Sub-agents follow every lead for hours. Each finding is kept with its quote and source.'],
  ['1437-tour-registered-office-3d', 'Research', 'Any address in 3D', 'Buildings and heights from OpenStreetMap, aerial and street photos – right in the report.'],
  ['1439-tour-local-ai', 'Local AI', 'Nothing has to leave the house', 'A hardware scan shows which models fit. Ollama runs them on your Mac, PC or Pi – local mode for everything.'],
  ['1440-tour-fine-tuning-live', 'Fine-tuning', 'Train your own models', 'LoRA, DoRA or full training on a Mac (MLX) or an NVIDIA PC (CUDA), with live curves and before/after evaluation.'],
  ['1441-tour-inbox', 'E-mail', 'Your inbox, sorted', 'Mails from Apple Mail, Outlook or Thunderbird become invoices and tasks. Drafts in your style – sent only by you.'],
  ['1442-tour-skills-connectors', 'Skills', 'Skills and connectors', 'Gmail, calendars, GitHub, Slack, Notion and more. A skill editor – and a vault the AI can never open.'],
  ['1443-tour-terminal', 'Terminal', 'A real terminal, built in', 'Shell on the Pi, Mac or PC, every Ægis tool via run, saved SSH servers. Admins only, after the password.'],
  ['1444-tour-whatsapp', 'Personal', 'Stay in touch with the people who matter', 'From your own exported chats: who you have not heard from in a while – and a draft in your style if you want one.'],
  ['1445-tour-camera-wall', 'Tools', 'Public traffic cameras', 'Around an address or for a whole city – official sources only, as a camera wall or slideshow.'],
  ['1446-tour-costs', 'Costs', 'Know what your AI costs', 'Per provider, model and device, with a monthly budget and a one-click switch to local mode.'],
  ['1447-tour-ai-radar', 'AI radar', 'Hear about new models first', 'Provider model lists, Hugging Face, GitHub and blogs, checked every minute – with a push to your phone.'],
];

const files = new Map(SLIDES.map(([name]) => [`/${name}.png`, join(SHOTS, `${name}.png`)]));
files.set('/1434-readme-phone-team.png', join(SHOTS, '1434-readme-phone-team.png'));
files.set('/1433-readme-phone-start.png', join(SHOTS, '1433-readme-phone-start.png'));
const server = http.createServer((req, res) => {
  const file = files.get(req.url);
  if (!file) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'Content-Type': extname(file) === '.png' ? 'image/png' : 'application/octet-stream' });
  res.end(readFileSync(file));
}).listen(0, '127.0.0.1');
await new Promise((r) => server.once('listening', r));
const BASE = `http://127.0.0.1:${server.address().port}`;

const CSS = `
  .slide { position: absolute; inset: 0; opacity: 0; transition: opacity .7s ease; }
  .slide.on { opacity: 1; }
  .text { position: absolute; left: 70px; top: 0; bottom: 0; width: 330px; display: flex; flex-direction: column; justify-content: center; }
  .text h2 { font-size: 36px; margin-top: 12px; }
  .text p { font-size: 18px; line-height: 1.5; color: #c2cbea; margin-top: 16px; }
  .shot { position: absolute; left: 440px; right: -40px; top: 70px; bottom: 70px; overflow: hidden; border-radius: 18px 0 0 18px;
    border: 1px solid rgba(160,185,255,.25); border-right: 0; box-shadow: 0 30px 80px rgba(0,0,0,.6); background: #0a0d22; }
  .shot img { width: 100%; height: 100%; object-fit: cover; object-position: left top; transform-origin: 30% 30%; }
  .slide.on .shot img { animation: kb 6s ease-out forwards; }
  @keyframes kb { from { transform: scale(1.0); } to { transform: scale(1.07) translate(-1%, -1%); } }
  .slide .text > * { opacity: 0; transform: translateY(14px); transition: opacity .6s ease, transform .6s ease; }
  .slide.on .text > * { opacity: 1; transform: none; }
  .slide.on .text > :nth-child(2) { transition-delay: .12s; } .slide.on .text > :nth-child(3) { transition-delay: .24s; }
  .count { position: absolute; left: 70px; bottom: 44px; font-size: 13px; color: #7d88b0; letter-spacing: .12em; }
  .phones { position: absolute; right: 120px; top: 50%; transform: translateY(-50%); display: flex; gap: 30px; }
  .phones img { width: 250px; border-radius: 38px; border: 6px solid #1b2040; box-shadow: 0 30px 70px rgba(0,0,0,.6), 0 0 0 1px rgba(160,185,255,.25); }
  .phones img:last-child { margin-top: 70px; }
  .center { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
  .pills { display: flex; gap: 12px; margin-top: 30px; flex-wrap: wrap; justify-content: center; max-width: 980px; }
  .pill { padding: 10px 18px; border-radius: 999px; font-size: 17px; color: #dfe6ff; background: rgba(255,255,255,.07); border: 1px solid rgba(160,185,255,.22); }
`;

const slide = (inner, extra = '') => `<section class="slide ${extra}">${inner}</section>`;
const html = [
  slide(`<div class="center"><div class="in">${ORB}</div>
    <h1 class="in" style="margin-top:28px;animation-delay:.15s"><span class="grad">Ægis</span></h1>
    <p class="lead in" style="margin-top:16px;animation-delay:.3s;text-align:center">Your own AI agent – private, local-first, with a whole team.</p>
    <div class="pills in" style="animation-delay:.5s"><span class="pill">Mac</span><span class="pill">Windows</span><span class="pill">Raspberry Pi &amp; Linux</span><span class="pill">iPhone &amp; Android</span><span class="pill">Telegram</span></div></div>`, 'on'),
  ...SLIDES.map(([name, kicker, title, text], i) => slide(`<div class="text"><div class="kicker">${kicker}</div><h2>${title}</h2><p>${text}</p></div>
    <div class="shot"><img src="${BASE}/${name}.png"></div><div class="count">${String(i + 1).padStart(2, '0')} / ${SLIDES.length + 1}</div>`)),
  slide(`<div class="text"><div class="kicker">Everywhere</div><h2>Feels like a native app on your phone</h2>
    <p>Install it from the browser: full screen, tab bar, notifications. Or just write to Ægis on Telegram – same agent, same rights.</p></div>
    <div class="phones"><img src="${BASE}/1433-readme-phone-start.png"><img src="${BASE}/1434-readme-phone-team.png"></div>
    <div class="count">${SLIDES.length + 1} / ${SLIDES.length + 1}</div>`),
  slide(`<div class="center">${ORB}
    <h2 style="margin-top:26px">Encrypted by default</h2>
    <p class="lead" style="margin-top:14px;text-align:center">Every database AES-256 · passwords only as Argon2id hashes · API keys never shown again</p>
    <p style="margin-top:36px;font-size:19px;color:#8fdcff;font-family:'DejaVu Sans Mono',monospace">github.com/jamiefrenzel05-spec/Aegis</p></div>`),
].join('');

let browser;
try {
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: VIEW, deviceScaleFactor: SCALE, colorScheme: 'dark', locale: 'en-GB' });
  const page = await context.newPage();
  await page.goto(`${BASE}/none`);
  await page.setContent(cardHtml(html, CSS), { waitUntil: 'load' });
  await page.evaluate(() => Promise.all([...document.images].map((img) => img.decode().catch(() => {}))));
  const rec = await startRecording(page, join(work, 'frames'));
  const count = await page.locator('.slide').count();
  await sleep(3400);
  for (let i = 1; i < count; i += 1) {
    await page.evaluate((i) => {
      const slides = document.querySelectorAll('.slide');
      slides.forEach((s, k) => s.classList.toggle('on', k === i));
    }, i);
    await sleep(i === count - 1 ? 4200 : 4300);
  }
  const result = await rec.stop();
  await context.close();
  assemble(result, join(OUT, 'tour.mp4'), { crf: 25, gif: join(OUT, 'tour.gif'), gifWidth: 640, gifFps: 6, gifSeconds: 26, poster: join(OUT, 'tour-poster.jpg'), posterAt: 2.4 });
  await playPoster(browser, join(OUT, 'tour-poster.jpg'), videoLength(join(OUT, 'tour.mp4')));
  console.log(`Saved ${join(OUT, 'tour.mp4')} (${result.frames.length} frames)`);
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.close();
  rmSync(work, { recursive: true, force: true });
}
