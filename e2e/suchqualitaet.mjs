// Browser test of the page "Suchqualität": own question, questions by the model, measurement, training, phone in English.
//   node e2e/suchqualitaet.mjs   → screenshots 1328–1331
// The Mistral API is simulated (e2e/serve_suchqualitaet.py), no network needed.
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
const PORT = process.env.AEGIS_E2E_PORT || '8991';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_suchqualitaet.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-suchqualitaet-')), 'data'), AEGIS_PORT: PORT,
    AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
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
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  const watch = (p) => {
    p.on('pageerror', (error) => errors.push(error.message));
    p.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  };
  watch(page);
  const shot = async (name, target = page) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  let kb = '';
  const place1 = async (p = page) => Number.parseInt(await p.locator('.sq-top .panel').first().locator('.sq-value b').first().innerText(), 10);

  await step('knowledge base with forty documents, page opens from its own page', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    kb = (await (await context.request.post(`${BASE}/test/daten`)).json()).kb;
    await page.goto(`${BASE}/#/wissen/${kb}`);
    await page.getByRole('link', { name: 'Suchqualität' }).click();
    await page.getByRole('heading', { level: 1, name: 'Suchqualität' }).waitFor();
    await page.getByText('Noch nicht gemessen').waitFor();
    assert.ok(await page.getByRole('button', { name: 'Suche trainieren' }).isDisabled());
  });

  await step('own question: search, tap the right passage', async () => {
    await page.getByLabel('Eigene Frage').fill('Wie viele Urlaubstage gibt es in Hamburg?');
    await page.getByRole('button', { name: 'Suchen', exact: true }).click();
    await page.locator('.sq-hits li', { hasText: 'Urlaubsregelung Hamburg' }).first().waitFor();
    await shot('1328-suchqualitaet-eigene-frage');
    await page.locator('.sq-hits li button', { hasText: 'Urlaubsregelung Hamburg' }).first().click();
    await page.locator('.sq-list li', { hasText: 'Wie viele Urlaubstage gibt es in Hamburg?' }).getByText('eigene').waitFor();
  });

  await step('the model writes questions, the search is measured', async () => {
    await page.getByLabel('Anzahl').selectOption('200');
    await page.getByRole('button', { name: 'Fragen schreiben' }).click();
    await page.getByText(/\d+ neue Testfragen/).waitFor({ timeout: 30000 });
    assert.match(await page.locator('.sq-questions h2 small').innerText(), /\d{2} zum Üben, \d{2} zur Kontrolle/);
    await page.getByRole('button', { name: 'Suche messen' }).click();
    await page.locator('.sq-top .sq-value').first().waitFor({ timeout: 30000 });
    assert.ok(await page.locator('.sq-missed').count() > 0);
  });

  await step('training improves the control questions and is switched on', async () => {
    const before = await place1();
    await page.getByRole('button', { name: 'Suche trainieren' }).click();
    await page.locator('.sq-job').waitFor();
    await page.locator('.sq-good').waitFor({ timeout: 90000 });
    assert.ok(await page.getByLabel('Gelerntes verwenden').isChecked());
    // the grey bar is as long as its number says
    const [drawn, number] = await page.locator('.sq-result .sq-bar-row').first().evaluate((el) => [
      (100 * el.querySelector('.old > i').offsetWidth) / el.querySelector('.old').offsetWidth, Number.parseInt(el.querySelector('.sq-value small').textContent, 10)]);
    assert.ok(Math.abs(drawn - number) < 2, `${drawn} ≠ ${number}`);
    await page.getByRole('button', { name: 'Suche messen' }).click();
    await page.locator('.sq-job').waitFor();
    await page.locator('.sq-job').waitFor({ state: 'detached', timeout: 30000 });
    assert.ok(await place1() > before, `${await place1()} > ${before}`);
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('1329-suchqualitaet-nach-dem-training');
  });

  await step('switching off brings the old search back', async () => {
    await page.locator('.sq-result .switch').click();
    await page.getByText('Gelerntes ist ausgeschaltet.').waitFor();
    const state = await (await context.request.get(`${BASE}/api/kb/${kb}/quality`)).json();
    assert.equal(state.tuning.active, 0);
    await page.locator('.sq-result .switch').click();
    await page.getByText('Gelerntes ist eingeschaltet.').waitFor();
  });

  await step('phone, English: everything fits, long press opens the actions', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-US', storageState: await context.storageState() });
    const p = await phone.newPage();
    watch(p);
    await p.request.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
    await p.goto(`${BASE}/#/wissen/${kb}/suchqualitaet`);
    await p.getByRole('heading', { level: 1, name: 'Search quality' }).waitFor();
    await p.locator('.sq-list li').first().waitFor();
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
    await p.waitForTimeout(500);
    await p.screenshot({ path: join(SHOTS, '1330-handy-suchqualitaet.png'), animations: 'disabled' });
    const row = p.locator('.sq-list li').first();
    await row.scrollIntoViewIfNeeded();
    const total = (await (await phone.request.get(`${BASE}/api/kb/${kb}/quality`)).json()).counts.total;
    await row.evaluate((el) => {
      const box = el.getBoundingClientRect();
      const touch = new Touch({ identifier: 1, target: el, clientX: box.x + 40, clientY: box.y + 20 });
      el.dispatchEvent(new TouchEvent('touchstart', { touches: [touch], targetTouches: [touch], changedTouches: [touch], bubbles: true, cancelable: true }));
    });
    await p.locator('.action-sheet').waitFor();
    await p.waitForTimeout(400);
    await p.screenshot({ path: join(SHOTS, '1331-handy-testfrage-aktionen.png'), animations: 'disabled' });
    await p.locator('.action-row', { hasText: 'Delete' }).click();
    await p.waitForFunction(async ([id, n]) => (await (await fetch(`/api/kb/${id}/quality`)).json()).counts.total === n - 1, [kb, total]);
    await phone.close();
  });

  assert.deepEqual(errors, []);
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error);
  if (serverLog.trim()) console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
