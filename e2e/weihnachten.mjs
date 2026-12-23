// Browser test of the winter look (aegis/winter.py, js/winter.js): off before the period, on by itself at midnight in an open
// page, off again on 1 January, colours only, off, preview; knowledge net and phone.
//   node e2e/weihnachten.mjs   → screenshots 1620–1625
// The date is set in the browser, so the test runs all year round. No network needed.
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
const PORT = process.env.AEGIS_E2E_PORT || '9012';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = process.env.AEGIS_SHOTS || join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_netz.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-winter-')), 'data'), AEGIS_PORT: PORT,
    AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_WINTER: 'an' },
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
  const page = await context.newPage();
  const errors = [];
  const prepare = async (p, day) => {
    p.setDefaultTimeout(12000);
    p.on('pageerror', (error) => errors.push(error.message));
    p.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
    // the period of 2026, whatever year the test runs in
    await p.route('**/api/auth/status', async (route) => {
      const response = await route.fetch(); const body = await response.json();
      if (body.winter) Object.assign(body.winter, { from: '2026-12-24', until: '2026-12-31' });
      await route.fulfill({ response, json: body });
    });
    await p.clock.setFixedTime(new Date(day));
  };
  const look = (p = page) => p.evaluate(() => ({ winter: document.documentElement.dataset.winter || '', snow: document.querySelectorAll('.aurora > .schnee').length,
    accent: getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() }));
  const comesBack = (p = page) => p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  const flakes = (p = page, where = '.aurora > .schnee') => p.evaluate((sel) => {
    const c = document.querySelector(sel); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let sum = 0; let n = 0;
    for (let i = 3; i < d.length; i += 4) if (d[i] > 40) { n += 1; sum = (sum * 31 + i) % 1000003; }
    return { n, sum };
  }, where);
  const shot = async (name, p = page) => { await p.waitForTimeout(500); await p.screenshot({ path: join(SHOTS, `${name}.png`) }); };

  await step('23 December: nothing yet, the profile says when it comes', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    assert.ok((await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } })).ok());
    assert.ok((await context.request.post(`${BASE}/e2e/netz`)).ok());
    await prepare(page, '2026-12-23T23:59:30');
    await page.goto(`${BASE}/#/profil`);
    await page.locator('#winter', { hasText: '24. Dezember 2026' }).waitFor();
    assert.deepEqual(await look(), { winter: '', snow: 0, accent: '#6db3ff' });
  });

  await step('the preview shows it and ends', async () => {
    await page.getByRole('button', { name: '20 Sekunden ansehen' }).click();
    assert.equal((await look()).snow, 1);
    await page.getByRole('button', { name: 'Vorschau läuft' }).waitFor();
    await page.getByRole('button', { name: '20 Sekunden ansehen' }).waitFor({ timeout: 25000 });
    assert.equal((await look()).snow, 0);
  });

  await step('midnight: the open page turns to winter by itself, and the snow falls', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.sg-item').first().waitFor();
    await page.clock.setFixedTime(new Date('2026-12-24T00:00:05'));
    await comesBack();
    assert.deepEqual(await look(), { winter: 'an', snow: 1, accent: '#9fdcff' });
    await page.waitForTimeout(300);
    const before = await flakes();
    await page.waitForTimeout(500);
    const after = await flakes();
    assert.ok(before.n > 200 && before.sum !== after.sum, JSON.stringify([before, after]));
    const blurred = await page.evaluate(() => [...document.querySelectorAll('body *')].filter((el) => el.getClientRects().length && getComputedStyle(el).backdropFilter !== 'none').map((el) => el.className));
    assert.deepEqual(blurred, [], 'nothing blurs while something moves behind it');
    await shot('1620-winter-start-page');
  });

  await step('it snows in the knowledge net, and it can still be used', async () => {
    await page.goto(`${BASE}/#/netz`);
    await page.waitForFunction(() => document.querySelector('.nz-graph')?.graph?.state().resting, null, { timeout: 25000 });
    assert.ok((await flakes(page, '.nz-graph > .schnee')).n > 100);
    const at = await page.evaluate(async () => { const id = (await (await fetch('/api/netz')).json()).nodes.find((n) => n.name === 'Jonas Behrend').id; return document.querySelector('.nz-graph').graph.where(id); });
    await shot('1621-winter-knowledge-net');
    await page.mouse.click(at.x, at.y);
    await page.locator('.nz-side h2', { hasText: 'Jonas Behrend' }).waitFor();
  });

  await step('behind a window the snow stands still', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.sg-item').first().waitFor();
    await page.evaluate(async () => (await import('/static/js/farbwahl.js')).openFarbwelt());
    await page.locator('.modal').waitFor();
    await page.waitForTimeout(700);
    const before = await flakes(); await page.waitForTimeout(400);
    assert.deepEqual(await flakes(), before);
    await page.keyboard.press('Escape');
  });

  await step('light', async () => {
    await page.emulateMedia({ colorScheme: 'light' });
    assert.equal((await look()).accent, '#0d5c8f');
    await shot('1622-winter-light');
    await page.emulateMedia({ colorScheme: 'dark' });
  });

  await step('colours only, off, and back', async () => {
    await page.goto(`${BASE}/#/profil`);
    await page.locator('[data-winter-mode="ruhig"]').click();
    await page.locator('[data-winter-mode="ruhig"].active').waitFor();
    assert.deepEqual(await look(), { winter: 'ruhig', snow: 0, accent: '#9fdcff' });
    await page.locator('[data-winter-mode="aus"]').click();
    await page.locator('#winter', { hasText: 'ist aus' }).waitFor();
    assert.deepEqual(await look(), { winter: '', snow: 0, accent: '#6db3ff' });
    await page.reload();
    await page.locator('[data-winter-mode="aus"].active').waitFor();
    assert.equal((await look()).winter, '');
    await page.locator('[data-winter-mode="an"]').click();
    await page.waitForFunction(() => document.documentElement.dataset.schnee);
    await page.locator('#winter').scrollIntoViewIfNeeded();
    await shot('1623-winter-profile');
  });

  await step('phone, and one still picture with "reduce motion"', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await phone.newPage();
    await prepare(p, '2026-12-26T18:00:00');
    await p.goto(`${BASE}/#/start`);
    await p.locator('.sg-item').first().waitFor();
    assert.equal((await look(p)).snow, 1);
    await shot('1624-phone-winter', p);
    await p.emulateMedia({ reducedMotion: 'reduce' });
    await p.reload();
    await p.locator('.sg-item').first().waitFor();
    await p.waitForTimeout(500);
    const before = await flakes(p); await p.waitForTimeout(400);
    assert.ok(before.n > 100);
    assert.deepEqual(await flakes(p), before);
    await phone.close();
  });

  await step('1 January: gone by itself, sign-in page included', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.sg-item').first().waitFor();
    assert.equal((await look()).snow, 1);
    await page.clock.setFixedTime(new Date('2027-01-01T00:00:05'));
    await comesBack();
    assert.deepEqual(await look(), { winter: '', snow: 0, accent: '#6db3ff' });
    const guest = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    const p = await guest.newPage();
    await prepare(p, '2026-12-31T23:00:00');
    await p.goto(BASE);
    await p.locator('.auth-brand').waitFor();
    assert.equal((await look(p)).snow, 1);
    await shot('1625-winter-sign-in', p);
    await guest.close();
  });

  assert.deepEqual(errors, []);
  console.log(`Winter: ${passed} steps passed.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
