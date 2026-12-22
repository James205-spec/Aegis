// English scenes for the tour video (V2b): every slide of e2e/record_tour_video.mjs shot again with the English
// interface, the English demo company (Northwind Ltd) and English answers of the test models.
//
// Run:  node e2e/tour-englisch.mjs              (all scenes, screenshots to docs/screenshots/1436-… onwards)
//       node e2e/tour-englisch.mjs research     (one or more scenes by name)
// AEGIS_TOUR_DUMP=<dir> also writes the text of every screen there, to look for German that slipped through.
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const FIRST_PORT = Number(process.env.AEGIS_E2E_PORT || '8970');
const SHOTS = join(ROOT, 'docs/screenshots');
const DUMP = process.env.AEGIS_TOUR_DUMP || '';
mkdirSync(SHOTS, { recursive: true });
if (DUMP) mkdirSync(DUMP, { recursive: true });
export const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
// German UI words that must not show up on these screens (names, addresses and quotes from German sources may)
const GERMAN = /\b(Dieser|gemeinsamer|Speicher|Kerne|Alle|Ungelesen|Anhang|Bitte|Bitten|Rechnung|fällig|Beispiele|bricht|Büro|Nordlicht|Treffer|Schritte|Runde|Bezug|Fundstellen|gelesen|weiterverfolgt|durchgerechnet|Geschäftsführerin|Behörde|Verwaltung|Einstellungen|Aufgaben|Mitarbeiter|Seite \d|Quellen|läuft|wartet|fertig|offen|erledigt|heute|gestern|Stunden|Minuten)\b|„/;

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
let port = FIRST_PORT;

/** The text a viewer can see in the screenshot: text nodes inside the viewport, one line per node. */
function visibleText() {
  const lines = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent.trim();
    if (!text || !node.parentElement?.checkVisibility()) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const box = range.getBoundingClientRect();
    if (box.width && box.bottom > 0 && box.top < innerHeight && box.right > 0 && box.left < innerWidth) lines.push(text);
  }
  return lines.join('\n');
}

/** Starts one of the e2e test servers with a fresh data folder, an English account and the demo company. */
async function withServer(script, env, settings, run) {
  const PORT = String(port++);
  const BASE = `http://127.0.0.1:${PORT}`;
  const work = mkdtempSync(join(tmpdir(), 'aegis-tour-en-'));
  let log = '';
  const server = spawn(PYTHON, [join(ROOT, 'e2e', script)], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1',
      AEGIS_DEMO_DELAY: '0', ...env },
  });
  server.stdout.on('data', (d) => { log += d; });
  server.stderr.on('data', (d) => { log += d; });
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'en-GB' });
  try {
    for (let i = 0; i < 200; i += 1) {
      try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
      await new Promise((r) => setTimeout(r, 150));
    }
    const page = await context.newPage();
    const errors = [];
    const responses = [];
    if (DUMP) page.on('response', async (response) => {
      if (!response.url().includes('/api/') || !(response.headers()['content-type'] || '').includes('json')) return;
      try { responses.push(`${new URL(response.url()).pathname}\t${await response.text()}`); } catch { /* gone */ }
    });
    page.on('pageerror', (error) => errors.push(error.message));
    const call = async (method, path, data) => {
      const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE, 'X-Aegis-Lang': 'en' }, timeout: 180000 });
      assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
      return response.json();
    };
    const shot = async (name, { allow } = {}) => {
      await page.mouse.move(5, 5);
      await page.waitForTimeout(500);
      const text = await page.evaluate(visibleText);
      if (DUMP) writeFileSync(join(DUMP, `${name}.txt`), text);
      if (DUMP) writeFileSync(join(DUMP, `${name}.api`), responses.join('\n'));
      const hit = (allow ? text.replace(allow, '') : text).match(GERMAN);
      assert.equal(hit?.[0], undefined, `German on ${name}: ${hit?.[0]}`);
      await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
    };
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', ...settings });
    await call('PUT', '/sprache', { sprache: 'en' });
    await run({ page, context, call, shot, BASE, work });
    assert.deepEqual(errors, [], 'no script errors on the page');
  } catch (error) {
    console.error(log.split('\n').slice(-40).join('\n'));
    throw error;
  } finally {
    await context.close();
    server.kill();
  }
}

const panelOf = (page, name) => page.locator('section.panel', { has: page.getByRole('heading', { name }) });
const top = (locator, offset = 90) => locator.evaluate((el, o) => { el.scrollIntoView({ block: 'start' }); document.scrollingElement.scrollBy(0, -o); window.scrollBy?.(0, 0); }, offset);

const SCENES = {
  async research() {
    // German register companies on purpose: the company check reads the German commercial register
    await withServer('serve_osint.py', {}, { search_provider: 'duckduckgo', openregister_api_key: 'test-or-key',
      google_vision_api_key: 'test-vision-key', mapillary_access_token: 'MLY|4242|testtoken' }, async ({ page, call, shot, BASE }) => {
      await call('POST', '/osint/sanctions/refresh?wait=1');

      await step('Company check: owners, people behind the company and leads – in English', async () => {
        await page.goto(`${BASE}/#/recherche`);
        await page.getByPlaceholder('Company, person, domain, email or IP address').fill('Fjordblick Immobilien GmbH');
        await page.getByText('Recognized: Company check').waitFor();
        await page.getByRole('button', { name: 'Start research' }).click();
        await page.locator('.jump-nav').waitFor({ timeout: 60000 });
        const head = await page.locator('main').innerText();
        for (const part of ['Low risk', 'Shareholders', 'People behind the company', 'managing director']) assert.ok(head.includes(part), part);
        await shot('1436-tour-company-check', { allow: /Amtsgericht \w+/g });
      });

      await step('Company seat in 3D from OpenStreetMap, aerial and street photos', async () => {
        await page.goto(`${BASE}/#/recherche`);
        await page.getByPlaceholder('Company, person, domain, email or IP address').fill('Polarstern Logistik GmbH');
        await page.getByText('Recognized: Company check').waitFor();
        await page.getByRole('button', { name: 'Start research' }).click();
        const site = page.locator('.site');
        await site.locator('canvas').waitFor({ timeout: 60000 });
        await site.locator('.site-view').evaluate((el) => new Promise((done) => { const t = () => (el.ready() ? done() : setTimeout(t, 50)); t(); }));
        await site.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 33, zoom: 1.15 }));
        assert.match(await site.innerText(), /Building at the seat[\s\S]*Floors/i);
        await top(site);
        await shot('1437-tour-registered-office-3d', { allow: /OpenStreetMap-Mitwirkende|Freie und Hansestadt Hamburg, LGV|Datenlizenz Deutschland – Namensnennung 2\.0|Kühlhaus \d/g });
      });

      await step('AI investigator: sub-agents, backed findings and an English summary', async () => {
        await call('PUT', '/settings', { mistral_api_key: 'sk-e2e-mistral', osint_scout_model: 'mistral:mistral-small-latest' });
        const location = { lat: 54.512, lon: 9.481, radius_km: 25, label: 'Treenburg, Kreis Treeneland', name: 'Treenburg',
          county: 'Kreis Treeneland', state: 'Schleswig-Holstein', country: 'Deutschland' };
        const created = await call('POST', '/osint/cases?wait=1', { kind: 'personcheck', target: 'Jorinde Haverkamp', purpose: 'geschaeftspartner',
          note: 'Planning application for the farm, meeting with the building control department on 4 December.',
          options: { mode: 'tief', legitimate: true, location, role: 'Senior civil servant, district administration' } });
        await page.goto(`${BASE}/#/recherche/${created.id}`);
        const panel = page.locator('section.scout-panel');
        await panel.waitFor({ timeout: 20000 });
        assert.match(await panel.innerText(), /AI summary[\s\S]*heads the building control department/);
        await top(panel, 70);
        // quotes come from the German pages the agents read – they stay as they were found
        await shot('1438-tour-ai-investigator', { allow: /“[^”]*”|"[^"]*"|Stellenausschreibung[^\n]*|Fachdienste[^\n]*/g });
      });
    });
  },

  async local() {
    await withServer('serve_lokal.py', { AEGIS_BACKGROUND: '0', AEGIS_PULL_DELAY: '0.4', AEGIS_DEMO_DELAY: '0.01' }, {}, async ({ page, shot, BASE }) => {
      await step('Local AI: this Mac, installed models and a recommendation', async () => {
        await page.goto(`${BASE}/#/lokal`);
        await page.getByRole('heading', { name: 'Local AI', exact: true }).waitFor();
        await page.locator('.lk-node', { hasText: 'This Mac' }).waitFor();
        await page.locator('.lk-model.recommended .lk-ribbon').waitFor();
        await shot('1439-tour-local-ai');
      });
    });
  },

  async finetune() {
    const work = mkdtempSync(join(tmpdir(), 'aegis-tour-rig-'));
    const info = join(work, 'rechner.json');
    await withServer('serve_rechner.py', { AEGIS_BACKGROUND: '1', AEGIS_DEMO_DELAY: '0.01', AEGIS_RECHNER_INFO: info,
      AEGIS_RECHNER_PORT: String(FIRST_PORT + 40), AEGIS_FINETUNE_PYTHON: join(ROOT, 'e2e/fake_mlx.py'), AEGIS_FAKE_MLX_DELAY: '0.25',
      AEGIS_FAKE_CUDA_DELAY: '0.25', AEGIS_RECHNER_TRAIN_PYTHON: '' }, {}, async ({ page, call, shot, BASE }) => {
      await step('Fine-tuning live on the office PC: loss curves, packing, GPU load', async () => {
        for (let i = 0; i < 100 && !existsSync(info); i += 1) await page.waitForTimeout(150);
        const pc = JSON.parse(readFileSync(info, 'utf8'));
        const paired = await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'AI PC office' });
        const rig = paired.id || paired.node?.id || (await call('GET', '/lokal')).nodes.find((n) => n.name === 'AI PC office').id;
        const dataset = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT security Northwind' });
        await page.goto(`${BASE}/#/feintuning`);
        await page.locator('.ft-rig', { hasText: 'AI PC office' }).waitFor({ timeout: 20000 });
        await call('POST', '/e2e/rechner', { train_tools: true });
        await page.reload();
        await page.locator('.ft-rig', { hasText: 'AI PC office' }).locator('text=ready – trains in parallel').waitFor({ timeout: 20000 });
        await call('POST', '/e2e/rechner', { train_delay: 0.6 });
        const job = await call('POST', '/finetune/jobs', { dataset_id: dataset.id || dataset.dataset?.id, base_model: 'qwen3-8b', preset: 'ausgewogen',
          name: 'IT security pro', device: rig, overrides: { neftune: 5, loraplus: 16 } });
        for (let i = 0; i < 160; i += 1) {
          const live = (await call('GET', '/finetune/meta')).jobs.find((j) => j.id === job.id);
          if (live.status === 'laeuft' && live.progress?.technik?.fill && (live.progress.train || []).length > 2) break;
          await page.waitForTimeout(300);
        }
        await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
        await page.locator('.ft-tech').waitFor({ timeout: 15000 });
        await page.waitForTimeout(1200);
        await shot('1440-tour-fine-tuning-live');
      });
    });
  },

  async mail() {
    const work = mkdtempSync(join(tmpdir(), 'aegis-tour-mail-'));
    const home = join(work, 'home');
    execFileSync(PYTHON, [join(ROOT, 'e2e/make_mails_en.py'), home, join(work, 'drop', 'E-Mail-Eingang')], { cwd: ROOT });
    await withServer('serve_mails.py', { HOME: home, AEGIS_DROP_DIR: join(work, 'drop') }, { llm_provider: 'mistral', mistral_api_key: 'test-key',
      mail_ai_enabled: false }, async ({ page, call, shot, BASE }) => {
      await step('Inbox: mails from Thunderbird and the inbox folder, sorted into invoices and tasks', async () => {
        await call('PUT', '/mails/einstellungen', { unterschrift: 'Alex Morgan\nNorthwind Ltd · Bristol', ton: '' });
        for (const kind of ['thunderbird', 'ordner']) {
          const source = await call('POST', '/mails/quellen', { kind, path: '' });
          await call('POST', `/mails/quellen/${source.id}/abrufen?warten=true`);
        }
        await page.goto(`${BASE}/#/mails/posteingang`);
        await page.locator('.mi-row').first().waitFor();
        await page.locator('.mi-row', { hasText: 'Question about the contract' }).click();
        await page.locator('.mi-reader .mi-title', { hasText: 'Question about the contract' }).waitFor();
        await page.waitForTimeout(800);
        await shot('1441-tour-inbox');
      });
    });
  },

  async skills() {
    await withServer('serve_skills.py', { AEGIS_BACKGROUND: '0', AEGIS_E2E_ENGLISH: '1' }, {}, async ({ page, call, shot, BASE }) => {
      await step('Skills and connectors with brand icons', async () => {
        await call('POST', '/e2e/skills');
        await page.goto(`${BASE}/#/skills`);
        await page.locator('.sk-section#eigene .sk-card.big').first().waitFor();
        await page.evaluate(() => document.querySelector('#konnektoren').scrollIntoView({ block: 'start' }));
        await shot('1442-tour-skills-connectors');
      });
    });
  },

  async terminal() {
    const work = mkdtempSync(join(tmpdir(), 'aegis-tour-term-'));
    mkdirSync(join(work, 'home'), { recursive: true });
    await withServer('serve_startseite.py', { AEGIS_BACKGROUND: '0', SHELL: '/bin/bash', HOME: join(work, 'home') }, {}, async ({ page, call, shot, BASE }) => {
      await step('Terminal: unlocked with the password, shell and run help', async () => {
        await call('POST', '/e2e/startseite');
        await page.goto(`${BASE}/#/start`);
        await page.locator('.sg-bar .term-launch').click();
        await page.locator('.term-lock-input').fill(ADMIN.password);
        await page.locator('.term-lock button[type="submit"]').click();
        await page.locator('.term-lock').waitFor({ state: 'detached' });
        const pane = page.locator('.term-screen-pane.active');
        const waitText = (text) => page.waitForFunction((t) => document.querySelector('.term-screen-pane.active')?.aegisText().includes(t), text, { timeout: 20000 });
        const typeLine = async (text) => {
          await pane.locator('.xterm-helper-textarea').focus();
          await page.keyboard.type(text, { delay: 8 });
          await page.keyboard.press('Enter');
        };
        await waitText('❯');
        await typeLine('echo "Hello from $(basename $SHELL)" && uname -s');
        await waitText('Hello from bash');
        await typeLine('printf "\\e[38;2;74;222;128m✔ colours\\e[0m  \\e[1mbold\\e[0m  \\e[4munderlined\\e[0m\\n"');
        await waitText('✔ colours');
        await typeLine('run help');
        await page.waitForTimeout(1500);
        await shot('1443-tour-terminal');
      });

      await step('Terminal on the phone: edge to edge, key bar, run system', async () => {
        const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-GB' });
        try {
          const p = await phone.newPage();
          await p.goto(`${BASE}/`);
          await p.locator('input[type="email"]').fill(ADMIN.email);
          await p.locator('input[type="password"]').fill(ADMIN.password);
          await p.locator('button[type="submit"]').click();
          await p.locator('.sg-bar .term-launch').tap();
          await p.locator('.term-lock-input').fill(ADMIN.password);
          await p.locator('.term-lock button[type="submit"]').tap();
          await p.locator('.term-lock').waitFor({ state: 'detached' });
          await p.waitForFunction(() => document.querySelector('.term-screen-pane.active')?.aegisText().includes('❯'), null, { timeout: 20000 });
          await p.locator('.term-screen-pane.active .xterm-helper-textarea').focus();
          await p.keyboard.type('clear; run system', { delay: 8 });
          await p.keyboard.press('Enter');
          await p.waitForFunction(() => document.querySelector('.term-screen-pane.active')?.aegisText().includes('Disk'), null, { timeout: 20000 });
          await p.waitForTimeout(500);
          const text = await p.evaluate(() => document.querySelector('.term-screen-pane.active').aegisText());
          assert.doesNotMatch(text, /Speicher|Datenträger|Läuft|grünen/, 'run system in English');
          await p.screenshot({ path: join(SHOTS, '1449-tour-phone-terminal.png'), animations: 'disabled' });
        } finally {
          await phone.close();
        }
      });
    });
  },

  async trading() {
    await withServer('serve_trading.py', { AEGIS_BACKGROUND: '0' }, {}, async ({ page, call, shot, BASE }) => {
      await step('Trading: key figures, account value, limits and candidates – paper trading by default', async () => {
        await call('POST', '/e2e/trading');
        await page.goto(`${BASE}/#/trading`);
        await page.locator('.tr-kpis').waitFor();
        await page.waitForTimeout(800);
        await shot('1448-tour-trading');
      });
    });
  },

  async whatsapp() {
    const work = mkdtempSync(join(tmpdir(), 'aegis-tour-wa-'));
    const exports = join(work, 'exports');
    execFileSync(PYTHON, [join(ROOT, 'e2e/make_whatsapp_en.py'), exports], { cwd: ROOT });
    const relations = { Mum: 'familie', Leo: 'freunde', 'Grandma Rose': 'familie', Emma: 'partner' };
    await withServer('serve_osint.py', {}, { mistral_api_key: 'mistral-e2e-key', social_ai_model: 'mistral:mistral-large-latest',
      social_vision_model: 'mistral:mistral-medium-latest' }, async ({ page, shot, BASE }) => {
      await step('WhatsApp: four English chats imported, contact balance with hints and charts', async () => {
        await page.goto(`${BASE}/#/whatsapp/import`);
        await page.locator('.wa-drop input[type=file]').setInputFiles(readdirSync(exports).map((name) => join(exports, name)));
        await page.waitForFunction(() => document.querySelectorAll('.wa-preview:not(.loading)').length === 4, null, { timeout: 30000 });
        for (const card of await page.locator('.wa-preview').all()) {
          const title = await card.locator('header strong').innerText();
          await card.getByRole('radio', { name: /Alex/ }).check();
          if (relations[title]) await card.getByLabel('Relationship').selectOption(relations[title]);
          await card.getByRole('button', { name: 'Import' }).click();
          await card.locator('.wa-avatar .icon').waitFor();
        }
        await page.goto(`${BASE}/#/whatsapp`);
        await page.locator('.wa-hint-list').waitFor({ timeout: 20000 });
        await page.locator('.wa-chart .chart-card').nth(2).waitFor();
        assert.match(await page.locator('.wa-hint-list').innerText(), /Grandma Rose/);
        await shot('1444-tour-whatsapp');
      });
    });
  },

  async cameras() {
    await withServer('serve_verkehrskameras.py', { AEGIS_BACKGROUND: '0' }, { osint_enabled: '1', windy_webcams_api_key: 'windy-test-key',
      trafikverket_api_key: 'tv-test-key', tfnsw_api_key: 'nsw-test-key' }, async ({ page, shot, BASE }) => {
      await step('Traffic cameras: Munich quick pick, camera wall with live images', async () => {
        await page.goto(`${BASE}/#/verkehrskameras`);
        await page.locator('.vk-quick .chip-btn', { hasText: /^München$/ }).click();
        await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('München'));
        await page.locator('.vk-views button').filter({ hasText: /wall/i }).click();
        await page.locator('.vk-wall').waitFor();
        await page.locator('.vk-views').evaluate((el) => el.scrollIntoView({ block: 'start' }));
        await page.waitForFunction(() => [...document.querySelectorAll('.vk-tile-img')].filter((i) => i.naturalWidth > 0).length
          >= Math.min(8, document.querySelectorAll('.vk-tile').length || 8), null, { timeout: 20000 });
        await page.locator('.page-head').evaluate((el) => el.scrollIntoView({ block: 'start' }));
        await shot('1445-tour-camera-wall', { allow: /[^\n]*(straße|Straße|platz|ring|Ring|München|Brücke|tunnel|Tunnel)[^\n]*/g });
      });
    });
  },

  async costs() {
    await withServer('serve_ueberblick.py', { AEGIS_BACKGROUND: '0' }, { osint_enabled: '1' }, async ({ page, call, shot, BASE }) => {
      await step('Usage and costs: key figures, daily trend, shares and models', async () => {
        await call('POST', '/e2e/ueberblick');
        await page.goto(`${BASE}/#/verbrauch`);
        await page.locator('.vb-bar').first().waitFor();
        await page.waitForTimeout(800);
        await shot('1446-tour-costs');
      });
    });
  },

  async radar() {
    await withServer('serve_radar.py', { AEGIS_DEMO_DELAY: '0.01' }, { mistral_api_key: 'test-mistral', radar_ai_model: 'mistral:mistral-small-latest',
      radar_x_bearer_token: 'x-test-bearer', radar_instagram_token: 'ig-test-token', radar_instagram_user_id: '17841400000000001' },
    async ({ page, call, shot, BASE }) => {
      await step('AI radar: a new model shows up first, with news from blogs, X, Hugging Face and GitHub', async () => {
        await call('PUT', '/radar/prefs', { delivery: 'sofort', digest_time: '23:59' });
        const pollNow = async () => {
          await call('POST', '/radar/poll', {});
          for (let i = 0; i < 130; i += 1) {
            if ((await call('GET', '/radar/meta')).status.busy === 0) return;
            await page.waitForTimeout(150);
          }
        };
        await pollNow();
        await call('POST', '/e2e/radar', { action: 'launch' });
        await pollNow();
        await call('POST', '/e2e/radar', { action: 'echo' });
        await pollNow();
        await page.goto(`${BASE}/#/radar`);
        await page.locator('.radar-item.new').first().waitFor();
        await page.waitForTimeout(800);
        await shot('1447-tour-ai-radar');
      });
    });
  },
};

const wanted = process.argv.slice(2);
console.log('Ægis – English scenes for the tour video');
try {
  browser = await chromium.launch();
  for (const [name, scene] of Object.entries(SCENES)) {
    if (wanted.length && !wanted.includes(name)) continue;
    console.log(`– ${name}`);
    await scene();
  }
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  await browser?.close();
}
