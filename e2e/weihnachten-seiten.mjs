// Browser test of the Christmas pages (aegis/weihnachten, js/views/weihnachten.js): advent calendar with missed and closed
// doors, gift ideas from the knowledge net, greetings over Telegram, sidebar, start page widget, phone and light look.
//   node e2e/weihnachten-seiten.mjs   → screenshots 1626–1633
// The date is pinned on the server and in the browser; a stand-in plays the Telegram bot. No network needed.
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
const PORT = process.env.AEGIS_E2E_PORT || '9014';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = process.env.AEGIS_SHOTS || join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_netz.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-xmas-')), 'data'), AEGIS_PORT: PORT,
    AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_WINTER: 'an', AEGIS_HEUTE: '2026-12-23' },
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
  const prepare = async (p) => {
    p.setDefaultTimeout(12000);
    p.on('pageerror', (error) => errors.push(error.message));
    p.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
    await p.clock.setFixedTime(new Date('2026-12-23T10:00:00'));
  };
  const page = await context.newPage();
  await prepare(page);
  const shot = async (name, p = page) => { await p.waitForTimeout(700); await p.screenshot({ path: join(SHOTS, `${name}.png`) }); };
  const fits = async (p) => assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'the page is wider than the screen');
  const door = (nr, p = page) => p.locator(`[data-door="${nr}"]`);
  const closeDialog = async (p = page) => { await p.keyboard.press('Escape'); await p.locator('.overlay').waitFor({ state: 'detached' }); };

  await step('in December it is in the sidebar and on the start page', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    assert.ok((await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } })).ok());
    assert.ok((await context.request.post(`${BASE}/e2e/netz`)).ok());
    assert.ok((await context.request.post(`${BASE}/e2e/bot`)).ok());
    await page.goto(`${BASE}/#/start`);
    const widget = page.locator('.xm-widget');
    await widget.waitFor();
    assert.equal((await widget.locator('.xm-widget-door').textContent()).trim(), '23');
    await widget.scrollIntoViewIfNeeded();
    await page.locator('.sidebar .nav-item[data-nav="weihnachten"]').click();
    await page.locator('.xm-grid').waitFor();
  });

  await step('missed doors open, tomorrow stays closed', async () => {
    assert.equal(await page.locator('.xm-door').count(), 24);
    assert.equal(await page.locator('.xm-door.locked').count(), 1);
    await door(24).click();
    await page.locator('.toast').first().waitFor();
    assert.equal(await page.locator('.overlay').count(), 0);
    for (const nr of [1, 4, 8, 12, 17, 20, 22]) assert.ok((await context.request.post(`${BASE}/api/weihnachten/kalender/${nr}`)).ok());
    await page.reload();
    await door(23).click();
    await page.locator('.modal .xm-tip').waitFor();
    await shot('1627-christmas-door');
    await closeDialog();
    assert.equal(await page.locator('.xm-door.opened').count(), 8);
    await page.locator('.toast').waitFor({ state: 'detached' }).catch(() => {});
    await shot('1628-christmas-calendar');
  });

  await step('"Try it" puts the question into the chat, unsent', async () => {
    await door(5).click();
    await page.locator('.modal .btn.primary').click();
    await page.waitForFunction(() => /Geschenkpapier|wrapping/.test(document.querySelector('.composer textarea, .chat textarea')?.value || ''));
    assert.equal(await page.locator('.msg.user').count(), 0);
    await page.goto(`${BASE}/#/weihnachten`);
    await door(5).waitFor();
  });

  await step('door 6: golden snow', async () => {
    await door(6).click();
    await page.locator('.modal .xm-tip').waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.ueberraschung), 'gold');
    assert.equal(await page.locator('.aurora > .schnee').count(), 1);
    await closeDialog();
    await page.evaluate(() => { delete document.documentElement.dataset.ueberraschung; });
  });

  await step('gift ideas from the net, bought, deleted', async () => {
    await page.goto(`${BASE}/#/netz`);
    await page.locator('.nz-graph canvas, .nz-canvas').first().waitFor();
    const id = await page.evaluate(async () => (await (await fetch('/api/weihnachten/geschenke')).json()).people.find((p) => p.name === 'Tilda Marquardt').id);
    await page.goto(`${BASE}/#/weihnachten/geschenke?k=k:${id}`);
    await page.locator('#xm-person').waitFor();
    assert.equal(await page.locator('#xm-person').inputValue(), id);
    await page.locator('.xm-form button[type="submit"]').click();
    await page.locator('.xm-idea').first().waitFor();
    const before = await page.locator('.xm-idea').count();
    assert.ok(before >= 2);
    await page.locator('.xm-idea .icon-btn').first().click();
    await page.locator('.action-row').first().click();
    await page.locator('.xm-idea.is-besorgt').waitFor();
    await page.locator('.xm-idea details').nth(1).locator('summary').click();
    await page.locator('.toast').waitFor({ state: 'detached' }).catch(() => {});
    await shot('1629-christmas-gift-ideas');
    await page.locator('.xm-idea .icon-btn').last().click();
    await page.locator('.action-row.danger').click();
    await page.locator('.modal .btn.danger').click();
    await page.waitForFunction((n) => document.querySelectorAll('.xm-idea').length === n - 1, before);
  });

  await step('greeting: draft, confirm, delivered with the sender\'s name', async () => {
    await page.locator('.xm-tabs a').nth(2).click();
    await page.locator('.xmas textarea').waitFor();
    const form = page.locator('form.form');
    await form.locator('input').first().fill('Mara Lindholm');
    await form.locator('button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('.xmas textarea').value.length > 20);
    assert.equal(await page.locator('.xmas select').last().locator('option:checked').textContent(), 'Mara Lindholm');
    await shot('1630-christmas-greeting');
    await page.locator('.xm-actions .btn.primary').last().click();
    await page.locator('.modal .xm-sure').waitFor();
    assert.equal((await (await context.request.get(`${BASE}/e2e/bot`)).json()).length, 0);
    await page.locator('.modal .btn.primary').click();
    await page.locator('.xm-sent.is-gesendet').waitFor();
    const sent = await (await context.request.get(`${BASE}/e2e/bot`)).json();
    assert.equal(sent.length, 1);
    assert.match(sent[0][1], /Robin Falk/);
  });

  await step('the widget counts along', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.xm-dots i.on').first().waitFor();
    assert.ok(await page.locator('.xm-dots i.on').count() >= 8);
    await shot('1626-christmas-widget');
  });

  await step('light look', async () => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(`${BASE}/#/weihnachten`);
    await door(1).waitFor();
    await shot('1631-christmas-light');
  });

  await step('phone: everything fits', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await phone.newPage();
    await prepare(p);
    await p.goto(`${BASE}/#/weihnachten`);
    await door(1, p).waitFor();
    await fits(p);
    await shot('1632-christmas-phone', p);
    for (const tab of ['geschenke', 'gruesse']) { await p.goto(`${BASE}/#/weihnachten/${tab}`); await p.locator('.xmas form').waitFor(); await fits(p); await shot(`1633-christmas-phone-${tab}`, p); }
    await phone.close();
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
