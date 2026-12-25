// Browser test of the recordings page (aegis/plaud, js/views/aufnahmen.js): connecting Plaud, list, kinds (own to-dos, calls, meetings),
// topics with a mind map, search, one recording with sound, tasks, disconnecting, phone and light look.
//   node e2e/aufnahmen.mjs   → screenshots 1640–1649, 1660–1664 and 1670–1677
// A stand-in plays Plaud (e2e/serve_plaud.py). No network needed.
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '9016';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = process.env.AEGIS_SHOTS || join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ENGLISH = Boolean(process.env.AEGIS_E2E_ENGLISH);
const ADMIN = { name: ENGLISH ? 'Alex Falk' : 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_plaud.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-plaud-')), 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_WINTER: 'aus' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });
async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server does not start:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 940 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const errors = [];
  const prepare = (p) => {
    p.setDefaultTimeout(12000);
    p.on('pageerror', (error) => errors.push(error.message));
    p.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  };
  // Plaud's own page: the user agrees, Plaud sends the browser back
  await context.route('https://mcp.plaud.ai/**', async (route) => {
    const answer = await context.request.post(`${BASE}/e2e/zustimmen`, { data: { url: route.request().url() } });
    await route.fulfill({ status: 302, headers: { Location: (await answer.json()).address } });
  });
  const page = await context.newPage();
  prepare(page);
  const calm = (p) => p.locator('.toast').first().waitFor({ state: 'detached' }).catch(() => {});
  const shot = async (name, p = page) => { await p.waitForTimeout(500); await p.screenshot({ path: join(SHOTS, `${name}.png`) }); };
  const fits = async (p) => assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && document.querySelector('.main').scrollWidth <= document.querySelector('.main').clientWidth + 1), 'the page is wider than the screen');
  const rows = (p = page) => p.locator('.rec-row');

  await step('not connected yet: one button', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    assert.ok((await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } })).ok());
    await page.goto(`${BASE}/#/aufnahmen`);
    await page.locator('.rec-empty').waitFor();
    assert.equal(await page.locator('.sidebar .nav-item.active').getAttribute('data-nav'), 'aufnahmen');
    await shot('1640-recordings-empty');
  });

  await step('connecting: agree at Plaud, the page notices by itself', async () => {
    await page.locator('.rec-empty .btn.primary').click();
    const go = page.locator('.rec-go:not([aria-disabled])');
    await go.waitFor();
    await shot('1641-recordings-connect');
    const [plaud] = await Promise.all([context.waitForEvent('page'), go.click()]);
    await plaud.waitForURL(/zurueck/);
    assert.match(await plaud.locator('h1').textContent(), /Plaud ist verbunden|Plaud is connected/);
    await plaud.close();
    await page.locator('.overlay').waitFor({ state: 'detached' });
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 9 && document.querySelectorAll('.rec-tasks .rec-task').length === 4);
    await calm(page);
    await shot('1642-recordings-list');
  });

  await step('a new recording arrives', async () => {
    assert.ok((await context.request.post(`${BASE}/e2e/neu`)).ok());
    await page.locator('.rec-strip .btn').click();
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 10);
  });

  await step('own to-dos are on the task board by themselves', async () => {
    const titles = (await (await context.request.get(`${BASE}/api/todos`)).json());
    assert.equal((titles.todos || titles.items || titles).length, 3);
    await rows().filter({ hasText: ENGLISH ? 'To do today' : 'Heute erledigen' }).click();
    await page.locator('.rec-kindchip.k-todo').waitFor();
    assert.equal(await page.locator('.rec-task.is-board').count(), 3);
    assert.equal(await page.locator('.rec-report').isVisible(), false);
    await calm(page);
    await shot('1660-recording-own-todos');
  });

  await step('filter by kind', async () => {
    await page.goto(`${BASE}/#/aufnahmen`);
    await page.locator('.rec-filter button[data-kind=anruf]').click();
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 2);
    assert.equal(await page.locator('.rec-filter button').count(), 5);
    assert.equal(await page.locator('.topic-list').isVisible(), false);
    await shot('1661-recordings-filter');
  });

  await step('a call becomes a call note, the kind can be corrected', async () => {
    await rows().first().click();
    await page.locator('.rec-points.p-absprachen li').nth(1).waitFor();
    assert.equal(await page.locator('.rec-points.p-offen li').count(), 1);
    assert.match(await page.locator('.rec-with').textContent(), /Emre/);
    await shot('1662-recording-call-note');
    await page.locator('.rec-report .rec-time').first().click();
    await page.waitForFunction(() => document.querySelector('.rec-player audio').currentTime >= 11);
    await page.evaluate(() => document.querySelector('.rec-player audio').pause());
    const pdf = await context.request.get(BASE + await page.locator('.rec-report a.btn').getAttribute('href'));
    assert.equal((await pdf.body()).subarray(0, 4).toString(), '%PDF');
    await page.locator('.rec-kindchip').click();
    await page.locator('.action-row').nth(3).waitFor();
    await shot('1663-recording-change-kind');
    await page.locator('.action-row').nth(2).click();
    await page.locator('.rec-kindchip.k-besprechung').waitFor();
    await page.locator('.rec-kindchip').click();
    await page.locator('.action-row').nth(1).click();
    await page.locator('.rec-kindchip.k-anruf').waitFor();
    await page.locator('.rec-points.p-absprachen').waitFor();
    await calm(page);
    await page.goto(`${BASE}/#/aufnahmen`);
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 10);
  });

  await step('recordings about the same thing are one topic, with a mind map', async () => {
    assert.equal(await page.locator('.topic-card').count(), 2);
    await page.locator('.topic-card').filter({ hasText: 'Café' }).click();
    await page.locator('.map-branch').nth(4).waitFor();
    assert.equal(await page.locator('.map-leaf').count(), 10);
    await page.waitForFunction(() => document.querySelectorAll('.map-lines path').length === 15);
    await shot('1670-topic-mind-map');
    // every line ends at its thought, also after the window has changed
    const loose = () => page.evaluate(() => {
      const map = document.querySelector('.map').getBoundingClientRect();
      const ends = [...document.querySelectorAll('.map-lines path')].map((path) => { const p = path.getPointAtLength(path.getTotalLength()); return [map.left + p.x, map.top + p.y]; });
      return [...document.querySelectorAll('.map-leaf')].filter((leaf) => { const r = leaf.getBoundingClientRect(); return !ends.some(([x, y]) => x > r.left - 3 && x < r.right + 3 && y > r.top && y < r.bottom); }).length;
    });
    assert.equal(await loose(), 0);
    await page.setViewportSize({ width: 1000, height: 940 });
    await page.waitForTimeout(300);
    assert.equal(await loose(), 0);
    await page.setViewportSize({ width: 1480, height: 940 });
    await page.waitForTimeout(300);
  });

  await step('the knowledge net reads the recordings and knows the topics', async () => {
    const topicUrl = page.url();
    assert.match(await page.locator('.rec-net').textContent(), /shortly|gleich noch/);
    assert.deepEqual(await (await context.request.post(`${BASE}/e2e/netz`)).json(), { wartet: '' });
    await page.reload();
    await page.locator('.rec-net-links a').nth(4).waitFor();
    assert.match(await page.locator('.rec-net').textContent(), /Behrens/);
    await page.locator('.rec-net').scrollIntoViewIfNeeded();
    await shot('1674-topic-knowledge-net');
    // the topic in the net: its recordings and everything learned from them hang on it, one tap leads back to the folder
    await page.locator('.rec-net h2 a').click();
    await page.locator('.nz-side .nz-links').first().waitFor();
    const panel = await page.locator('.nz-side').textContent();
    for (const [, name] of [[0, 'Behrens'], [1, ENGLISH ? 'Idea for the café' : 'Idee für das Café'], [2, ENGLISH ? 'Lindner’s bakery' : 'Bäckerei Lindner']]) assert.ok(panel.includes(name), name);
    await page.waitForFunction(() => document.querySelector('.nz-graph').graph.state().zoom > 0.9);
    await page.waitForTimeout(2500);
    // opened by a link, the topic stands in the middle of the free part of the picture and everything around it is in view
    const off = await page.evaluate(() => { const box = document.querySelector('.nz-graph').getBoundingClientRect(); const side = document.querySelector('.nz-side').offsetWidth; const g = document.querySelector('.nz-graph').graph; const p = g.where(g.state().selected); return Math.abs(p.x - (box.left + (box.width - side) / 2)) / box.width; });
    assert.ok(off < 0.15, `the topic is ${Math.round(off * 100)} % off the middle`);
    await shot('1675-knowledge-net-topic-with-recordings');
    await page.locator('.nz-side .nz-link', { hasText: 'Behrens' }).click();
    await page.locator('.nz-from-wa').first().waitFor();
    await page.waitForTimeout(1500);
    await shot('1676-knowledge-net-fact-from-recording');
    await page.locator('.nz-from-wa').first().click();
    await page.locator('.rec-turn p.hit').waitFor();
    await page.locator('.rec-net-links a').first().waitFor();
    await calm(page);
    await shot('1677-recording-knowledge-net');
    await page.goto(topicUrl);
    await page.locator('.map-branch').nth(4).waitFor();
  });

  await step('next steps go to the board, the topic can be renamed and gets another recording', async () => {
    const steps = page.locator('.rec-tasks').first();
    await steps.scrollIntoViewIfNeeded();
    await shot('1671-topic-next-steps');
    await steps.locator('.rec-task .btn.small').first().click();
    await steps.locator('.rec-task.is-board').waitFor();
    await page.locator('.rec-head .icon-btn').click();
    await page.locator('.action-row').first().click();
    await page.locator('.modal input').fill('Hafencafé');
    await page.locator('.modal .btn.primary').click();
    await page.waitForFunction(() => document.querySelector('h1').textContent === 'Hafencafé');
    const names = (await (await context.request.get(`${BASE}/api/netz`)).json()).nodes.filter((n) => n.kind === 'thema').map((n) => n.name);
    assert.ok(names.includes('Hafencafé') && names.length === 2, names.join());  // the net follows the new name
    await page.locator('.topic-recordings .btn').click();
    await page.locator('.topic-pick').filter({ hasText: ENGLISH ? 'weekly' : 'Jour fixe' }).click();
    await shot('1672-topic-choose-recordings');
    await page.locator('.modal .btn.primary').click();
    await page.waitForFunction(() => document.querySelectorAll('.topic-recordings .rec-row').length === 4);
    await page.locator('.topic-stand .btn').click();
    await page.locator('.topic-stand .btn').waitFor({ state: 'detached' });
    const pdf = await context.request.get(`${BASE}/api/aufnahmen/themen/${page.url().split('/').pop()}/pdf`);
    assert.equal((await pdf.body()).subarray(0, 4).toString(), '%PDF');
    await page.locator('.topic-recordings .rec-row').filter({ hasText: ENGLISH ? 'weekly' : 'Jour fixe' }).click();
    await page.locator('.topic-chip').click();
    await page.locator('.action-row.danger').click();
    await page.waitForFunction(() => /Kein Thema|No topic/.test(document.querySelector('.topic-chip').textContent));
    await calm(page);
    await page.goto(`${BASE}/#/aufnahmen`);
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 10);
  });

  await step('search', async () => {
    await page.locator('.rec-search input').fill(ENGLISH ? 'escape' : 'fluchtwegen');
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 2);
    assert.equal(await page.locator('.rec-tasks').isVisible(), false);
    await page.locator('.rec-search input').fill('');
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 10);
  });

  await step('one recording: the sound jumps to a line', async () => {
    await rows().filter({ hasText: ENGLISH ? 'conversion: planning' : 'Umbau Lagerhalle: Planung' }).click();
    await page.locator('.rec-turn').first().waitFor();
    assert.equal(await page.locator('.rec-points.p-beschluesse li').count(), 2);
    await shot('1643-recording');
    await page.locator('.rec-task .rec-time').first().click();
    await page.waitForFunction(() => { const a = document.querySelector('.rec-player audio'); return a.currentTime >= 35 && !a.paused; });
    await page.locator('.rec-turn p.now').waitFor();
    await page.evaluate(() => document.querySelector('.rec-player audio').pause());
    assert.equal(await page.locator('.rec-turn p.now').count(), 1);
    assert.equal(await page.locator('.rec-marks .chip').count(), 2);
  });

  await step('a task goes to the board, another one is done', async () => {
    await page.locator('.rec-task .btn.small').first().click();
    await page.locator('.rec-task a.btn').waitFor();
    await page.locator('.rec-task .rec-check').nth(1).click();
    await page.locator('.rec-task.is-erledigt').waitFor();
    assert.equal(await page.locator('.rec-task.is-board').count(), 1);
    const todos = await (await context.request.get(`${BASE}/api/todos`)).json();
    assert.equal((todos.todos || todos.items || todos).length, 5);
    await page.goto(`${BASE}/#/aufnahmen`);
    await page.waitForFunction(() => document.querySelectorAll('.rec-tasks .rec-task').length === 2);
  });

  await step('a recording without a transcript offers one', async () => {
    await rows().filter({ hasText: ENGLISH ? 'car park' : 'Parkplatz' }).click();
    await page.locator('.rec-text .btn.primary').waitFor();
    await shot('1644-recording-without-transcript');
  });

  await step('link from a task: shows the place', async () => {
    await page.goto(`${BASE}/#/aufnahmen`);
    await page.locator('.rec-task a').last().click();
    await page.locator('.rec-turn p.hit').waitFor();
  });

  await step('settings', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=aufnahmen`);
    await page.locator('.main h3', { hasText: 'Plaud' }).waitFor();
    await shot('1645-recordings-settings');
  });

  await step('light look', async () => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(`${BASE}/#/aufnahmen`);
    await rows().first().waitFor();
    await rows().filter({ hasText: ENGLISH ? 'conversion: planning' : 'Umbau Lagerhalle: Planung' }).click();
    await page.locator('.rec-turn').first().waitFor();
    await shot('1646-recording-light');
  });

  await step('phone: everything fits', async () => {
    for (const colorScheme of ['dark', 'light']) {
      const phone = await browser.newContext({ ...devices['iPhone 16 Pro'] || devices['iPhone 15 Pro'], viewport: { width: 402, height: 874 }, colorScheme, locale: 'de-DE', storageState: await context.storageState() });
      const p = await phone.newPage();
      prepare(p);
      await p.goto(`${BASE}/#/aufnahmen`);
      await rows(p).first().waitFor();
      await fits(p);
      await shot(`1647-recordings-phone-${colorScheme}`, p);
      await rows(p).filter({ hasText: ENGLISH ? 'conversion: planning' : 'Umbau Lagerhalle: Planung' }).click();
      await p.locator('.rec-turn').first().waitFor();
      await fits(p);
      await shot(`1648-recording-phone-${colorScheme}`, p);
      if (colorScheme === 'dark') {
        await p.locator('.rec-kindchip').click();
        await p.locator('.action-row').first().waitFor();
        await shot('1664-recording-phone-change-kind', p);
        await p.keyboard.press('Escape');
        await p.locator('.action-row').first().waitFor({ state: 'detached' });
      }
      await p.locator('.rec-marks .chip').nth(1).click();
      await p.locator('.appbar.show').waitFor();
      const bar = await p.locator('.appbar').boundingBox();
      const player = await p.locator('.rec-player').boundingBox();
      assert.ok(player.y >= bar.y + bar.height - 1 && player.width > 350, 'the player hides under the header bar');
      await p.evaluate(() => document.querySelector('.rec-player audio').pause());
      await shot(`1649-recording-phone-transcript-${colorScheme}`, p);
      await p.goto(`${BASE}/#/aufnahmen`);
      await p.locator('.topic-card').first().waitFor();
      await p.locator('.topic-card').filter({ hasText: 'Café' }).or(p.locator('.topic-card').filter({ hasText: 'Hafencafé' })).first().click();
      await p.locator('.map-leaf').first().waitFor();
      await fits(p);
      await p.locator('.map-core').evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 120));
      await shot(`1673-topic-phone-${colorScheme}`, p);
      await phone.close();
    }
  });

  await step('delete one, then disconnect and delete all', async () => {
    await page.goto(`${BASE}/#/aufnahmen`);
    await rows().first().click();
    await page.locator('.rec-head .icon-btn').click();
    await page.locator('.action-row.danger').click();
    await page.locator('.modal .btn.danger').click();
    await page.waitForFunction(() => document.querySelectorAll('.rec-row').length === 9);
    await page.locator('.rec-strip .icon-btn').click();
    await page.locator('.action-row.danger').click();
    await page.locator('.rec-switch .switch').click();
    await page.locator('.modal .btn.danger').click();
    await page.locator('.rec-empty').waitFor();
  });

  assert.deepEqual(errors, []);
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
