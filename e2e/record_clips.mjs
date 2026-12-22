// Short clips for the README (nightly list V3): 10–20 seconds each, recorded from the real app with the English
// interface and the demo company Northwind Ltd. Every clip is also a check: it fails when a step does not happen or
// when German shows up on the screen.
//
//   node e2e/record_clips.mjs                 → docs/media/clip-desktop.{mp4,gif}, clip-research.…, clip-finetune.…
//   node e2e/record_clips.mjs desktop         (one or more clips by name)
//
// Desktop: the Mac is simulated (AEGIS_ZUGRIFF_FAKE=mac); request, Allow button, live session and execution are real.
// Research: the public sources are simulated by e2e/serve_osint.py. Fine-tuning: a real paired AI computer with a
// simulated GPU (e2e/serve_rechner.py). Needs ffmpeg.
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { SCALE, VIEW, assemble, caption, glide, hideCaption, overlayScript, sleep, startRecording, type } from './video/lib.mjs';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const OUT = join(ROOT, 'docs/media');
const DUMP = process.env.AEGIS_CLIP_DUMP || '';  // writes the visible text of every checked moment there instead of checking it
const FIRST_PORT = Number(process.env.AEGIS_E2E_PORT || '8990');
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
// German UI words that must not show up in a clip (names and addresses from German registers may)
const GERMAN = /\b(Dieser|Erlauben|Ablehnen|Beenden|Bildschirmfoto|Programm|öffnen|tippen|Erledigt|Sitzung|Minuten|Rechner|Schritte|Quellen|läuft|wartet|fertig|offen|heute|gestern|Treffer|Recherche|Gesellschafter|Geschäftsführer|Risiko|Feintuning|Verlust|Trainingsdaten|Epoche|Lernrate)\b|„/;

let browser;
let port = FIRST_PORT;

function visibleText() {
  const lines = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent.trim();
    if (!text || !node.parentElement?.checkVisibility() || node.parentElement.closest('#vid-layer')) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const box = range.getBoundingClientRect();
    if (box.width && box.bottom > 0 && box.top < innerHeight && box.right > 0 && box.left < innerWidth) lines.push(text);
  }
  return lines.join('\n');
}

/** An e2e server with a fresh data folder, the English account and the demo company; `run` records the clip. */
async function clip(name, { script, args = [], env = {}, settings = {}, prepare, wide = false }, run) {
  const PORT = String(port++);
  const BASE = `http://127.0.0.1:${PORT}`;
  const work = mkdtempSync(join(tmpdir(), `aegis-clip-${name}-`));
  let log = '';
  if (prepare) Object.assign(env, prepare(work));
  const server = spawn(PYTHON, script ? [join(ROOT, 'e2e', script)] : args, {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1',
      AEGIS_DEMO_DELAY: '0', ...env },
  });
  server.stdout.on('data', (d) => { log += d; });
  server.stderr.on('data', (d) => { log += d; });
  // `wide`: pages made for big screens get 1600 × 900 points – the video stays 1920 × 1080
  const context = await browser.newContext({ viewport: wide ? { width: 1600, height: 900 } : VIEW,
    deviceScaleFactor: wide ? 1.2 : SCALE, colorScheme: 'dark', locale: 'en-GB' });
  await context.addInitScript(overlayScript);
  try {
    for (let i = 0; i < 200; i += 1) {
      try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
      await sleep(150);
    }
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const call = async (method, path, data) => {
      const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`,
        { method, data, headers: { Origin: BASE, 'X-Aegis-Lang': 'en' }, timeout: 180000 });
      assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
      return response.json();
    };
    const english = async (moment, allow) => {
      const text = await page.evaluate(visibleText);
      if (DUMP) { writeFileSync(join(DUMP, `${name} – ${moment}.txt`), text); return; }
      const hit = (allow ? text.replace(allow, '') : text).match(GERMAN);
      assert.equal(hit?.[0], undefined, `German in the ${name} clip (${moment}): ${hit?.[0]}\n${text}`);
    };
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', ...settings });
    await call('PUT', '/sprache', { sprache: 'en' });
    let rec;
    const record = async () => { rec = await startRecording(page, join(work, 'frames')); };
    await run({ page, call, english, record, BASE, work });
    assert.ok(rec, 'the clip started recording');
    const result = await rec.stop();
    assert.deepEqual(errors, [], 'no script errors on the page');
    assemble(result, join(OUT, `clip-${name}.mp4`), { crf: 23, gif: join(OUT, `clip-${name}.gif`), gifWidth: 800, gifFps: 8 });
    const seconds = result.end - result.frames[0].t;
    assert.ok(seconds >= 9 && seconds <= 24, `clip length ${seconds.toFixed(1)} s`);
    console.log(`  ✓ ${name}: docs/media/clip-${name}.mp4 and .gif (${seconds.toFixed(1)} s)`);
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(log.split('\n').slice(-40).join('\n'));
    throw error;
  } finally {
    await context.close();
    server.kill();
    rmSync(work, { recursive: true, force: true });
  }
}

const say = async (page, text) => {
  const box = page.getByLabel('Message');
  await glide(page, box, { steps: 16 });
  await type(box, text, 24);
  await sleep(250);
  await box.press('Enter');
};

const CLIPS = {
  // Desktop access with a live session: one Allow, then the next steps run at once
  async desktop() {
    // The Ægis folder on this computer means Ægis runs as the app here – only then can access be switched on
    const prepare = (work) => { const drop = join(work, 'home', 'Documents', 'Ægis'); mkdirSync(drop, { recursive: true }); return { AEGIS_DROP_DIR: drop }; };
    await clip('desktop', { args: ['-m', 'aegis'], env: { AEGIS_ZUGRIFF_FAKE: 'mac' }, prepare }, async ({ page, call, english, record, BASE }) => {
      await call('PUT', '/zugriff/dieser-rechner', { aktiv: true, rechte: ['sehen', 'programme', 'bedienen'] });
      await page.goto(`${BASE}/#/chat`);
      await page.getByLabel('Message').waitFor();
      // The workspace panel shows the raw tool output the model read (German on purpose) – the clip is about the chat
      const toggle = page.locator('.chat-head').getByTitle('Show/hide the workspace');
      if (!(await page.locator('.chat.rail-hidden').count())) await toggle.click();
      await sleep(600);
      await record();
      await caption(page, 'Desktop access', 'Ægis can use your Mac or PC', 'Only after you press the button – never on its own.', { pos: 'top' });
      await say(page, 'Open Calculator on my Mac and type 12*7=');
      const card = page.locator('.zg-card').last();
      const live = card.getByRole('button', { name: /Live session/i });
      await live.waitFor({ timeout: 20000 });
      await sleep(600);
      await english('the request card');
      await caption(page, 'Desktop access', 'One tap starts a live session', 'For 15 minutes, the next steps from this chat run at once.', { pos: 'top' });
      await glide(page, live);
      const result = page.locator('.msg.assistant .file-image img').last();
      await result.waitFor({ timeout: 20000 });
      await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 10000 });
      await result.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'smooth' }));
      await sleep(1300);
      await english('the first result');
      const before = await page.locator('.msg.assistant .msg-meta').count();
      await say(page, 'Screenshot of my Mac, please');
      await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.msg.assistant').last().getByRole('button', { name: /^Allow$/ }).count(), 0, 'no new card');
      await caption(page, 'Desktop access', 'No new card, no waiting', 'End the session any time – the band above the input has a button for it.', { pos: 'top' });
      await page.locator('.msg.assistant').last().evaluate((el) => el.scrollIntoView({ block: 'end', behavior: 'smooth' }));
      await sleep(1800);
      await english('the second result');
      await hideCaption(page);
    });
  },

  // Company check: from the name to risk score, owners and leads
  async research() {
    await clip('research', { script: 'serve_osint.py', wide: true, settings: { search_provider: 'duckduckgo', openregister_api_key: 'test-or-key',
      google_vision_api_key: 'test-vision-key', mapillary_access_token: 'MLY|4242|testtoken' } }, async ({ page, call, english, record, BASE }) => {
      await call('POST', '/osint/sanctions/refresh?wait=1');
      await page.goto(`${BASE}/#/recherche`);
      const input = page.getByPlaceholder('Company, person, domain, email or IP address');
      await input.waitFor();
      await sleep(600);
      await record();
      await caption(page, 'Research', 'Due diligence on a business partner', 'Type a name – Ægis recognizes what it is.', { pos: 'top' });
      await glide(page, input, { steps: 14 });
      await type(input, 'Fjordblick Immobilien GmbH', 40);
      await page.getByText('Recognized: Company check').waitFor();
      await sleep(400);
      await glide(page, page.getByRole('button', { name: 'Start research' }), { steps: 14 });
      await caption(page, 'Research', 'Register, sanctions lists, website, press', 'All public sources at once – every statement with its source.', { pos: 'top' });
      await page.locator('.jump-nav').waitFor({ timeout: 60000 });
      await sleep(1800);
      await english('the result', /Amtsgericht \w+/g);
      await caption(page, 'Research', 'Risk score, owners and leads', 'Plus a designed PDF report for the files.', { pos: 'top' });
      const leads = page.locator('section, .panel, div').filter({ has: page.getByText(/^Leads – dig further/) }).last();
      await leads.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'smooth' }));
      await sleep(2600);
      await english('the leads', /Amtsgericht \w+/g);
      await hideCaption(page);
    });
  },

  // Fine-tuning on the office PC: the learning curve grows live
  async finetune() {
    const rig = mkdtempSync(join(tmpdir(), 'aegis-clip-rig-'));
    const info = join(rig, 'rechner.json');
    await clip('finetune', { script: 'serve_rechner.py', env: { AEGIS_BACKGROUND: '1', AEGIS_DEMO_DELAY: '0.01', AEGIS_RECHNER_INFO: info,
      AEGIS_RECHNER_PORT: String(FIRST_PORT + 40), AEGIS_FINETUNE_PYTHON: join(ROOT, 'e2e/fake_mlx.py'), AEGIS_FAKE_MLX_DELAY: '0.25',
      AEGIS_FAKE_CUDA_DELAY: '0.25', AEGIS_RECHNER_TRAIN_PYTHON: '' } }, async ({ page, call, english, record, BASE }) => {
      for (let i = 0; i < 100 && !existsSync(info); i += 1) await sleep(150);
      const pc = JSON.parse(readFileSync(info, 'utf8'));
      const paired = await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'AI PC office' });
      const device = paired.id || paired.node?.id || (await call('GET', '/lokal')).nodes.find((n) => n.name === 'AI PC office').id;
      const dataset = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT security Northwind' });
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ft-rig', { hasText: 'AI PC office' }).waitFor({ timeout: 20000 });
      await call('POST', '/e2e/rechner', { train_tools: true });
      await page.reload();
      await page.locator('.ft-rig', { hasText: 'AI PC office' }).locator('text=ready – trains in parallel').waitFor({ timeout: 20000 });
      await call('POST', '/e2e/rechner', { train_delay: 0.45 });
      const job = await call('POST', '/finetune/jobs', { dataset_id: dataset.id || dataset.dataset?.id, base_model: 'qwen3-8b', preset: 'ausgewogen',
        name: 'IT security pro', device, overrides: { neftune: 5, loraplus: 16 } });
      for (let i = 0; i < 160; i += 1) {
        const live = (await call('GET', '/finetune/meta')).jobs.find((j) => j.id === job.id);
        if (live.status === 'laeuft' && (live.progress?.train || []).length >= 1) break;
        await sleep(250);
      }
      await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
      await page.locator('.ft-tech').waitFor({ timeout: 15000 });
      await sleep(800);
      await record();
      await caption(page, 'Fine-tuning', 'Train your own model', 'On a Mac (MLX) or an NVIDIA PC (CUDA) – here on the office PC.', { pos: 'top' });
      await sleep(4200);
      await english('the live training');
      await caption(page, 'Fine-tuning', 'Watch it learn', 'Live loss curve, GPU load and packing – stop early and merge at any time.', { pos: 'top' });
      const tech = await page.locator('.ft-tech').boundingBox();  // the panel is drawn anew with every step: aim at a point
      await glide(page, { x: tech.x + tech.width * 0.55, y: tech.y + tech.height / 2 }, { click: false, steps: 18 });
      await sleep(5200);
      const live = (await call('GET', '/finetune/meta')).jobs.find((j) => j.id === job.id);
      assert.equal(live.status, 'laeuft', 'the training still runs at the end of the clip');
      await english('the technique');
      await hideCaption(page);
    });
  },
};

const wanted = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(CLIPS);
mkdirSync(OUT, { recursive: true });
if (DUMP) mkdirSync(DUMP, { recursive: true });
try {
  browser = await chromium.launch();
  for (const name of wanted) {
    assert.ok(CLIPS[name], `unknown clip ${name} (${Object.keys(CLIPS).join(', ')})`);
    await CLIPS[name]();
  }
  console.log(`${wanted.length} clips recorded.`);
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  await browser?.close();
}
