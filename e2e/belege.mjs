// Browser test of the citation check: marks below an answer, "Genau prüfen", setting, phone in English.
//   node e2e/belege.mjs   → screenshots 1324–1327
// The Mistral API is simulated (e2e/serve_belege.py), no network needed.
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
const PORT = process.env.AEGIS_E2E_PORT || '8989';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_belege.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-belege-')), 'data'), AEGIS_PORT: PORT,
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
  const ask = async (text, p = page) => {
    const before = await p.locator('.msg.assistant').count();
    await p.locator('.composer textarea').fill(text);
    await p.locator('.composer .send').click();
    await p.waitForFunction((n) => document.querySelectorAll('.msg.assistant[data-id]').length > n, before);
    return p.locator('.msg.assistant').last();
  };

  await step('knowledge base with four contracts', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    assert.ok((await context.request.post(`${BASE}/test/daten`)).ok());
  });

  await step('rules: an invented amount is marked red, unclear sentences dashed', async () => {
    await page.goto(`${BASE}/#/chat`);
    const answer = await ask('Was kostet das Büro in der Hafenstraße?');
    await answer.locator('.cite-check.fehlt').waitFor();
    assert.deepEqual(await answer.locator('.md .cite').evaluateAll((all) => all.map((el) => [...el.classList].find((c) => c.startsWith('cite-')))),
      ['cite-belegt', 'cite-offen', 'cite-fehlt', 'cite-offen']);
    assert.match(await answer.locator('.cite-check summary').innerText(), /1 von 4 Sätzen mit Quelle belegt · 1 steht so nicht in der Quelle · 2 nicht entschieden/);
    await answer.locator('.cite-check summary').click();
    assert.match(await answer.locator('.cite-check li').first().innerText(), /24\.000 kommt in der Quelle nicht vor/);
    await shot('1324-chat-quellen-geprueft');
  });

  await step('"Genau prüfen": the model reads the unclear sentences again', async () => {
    const answer = page.locator('.msg.assistant').last();
    await answer.getByRole('button', { name: 'Genau prüfen' }).click();
    await answer.getByText('Zur Untervermietung steht dort nichts').waitFor();
    assert.deepEqual(await answer.locator('.md .cite').evaluateAll((all) => all.map((el) => [...el.classList].find((c) => c.startsWith('cite-')))),
      ['cite-belegt', 'cite-belegt', 'cite-fehlt', 'cite-fehlt']);
    assert.equal(await answer.getByRole('button', { name: 'Genau prüfen' }).count(), 0);
    await shot('1325-chat-genau-geprueft');
    await page.reload();
    await page.locator('.cite-check.fehlt').waitFor();  // the result is stored with the answer
  });

  await step('setting: how sources are checked', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=wissen`);
    const select = page.locator('.field', { hasText: 'Quellen prüfen' }).locator('select');
    await select.waitFor();
    assert.deepEqual(await select.locator('option').allInnerTexts(),
      ['Automatisch (API-Modelle lesen Unklares nach)', 'Nur feste Regeln (ohne KI)', 'Genau (Modell liest jeden Satz nach)', 'Aus']);
    await select.selectOption('auto');
    await select.scrollIntoViewIfNeeded();
    await shot('1326-einstellung-quellen-pruefen');
    await page.getByRole('button', { name: 'Speichern' }).last().click();
    await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).items.find((i) => i.key === 'citation_check').value === 'auto');
  });

  await step('phone, English: checked at once, details fit the screen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-US', storageState: await context.storageState() });
    const p = await phone.newPage();
    watch(p);
    await p.request.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
    await p.goto(`${BASE}/#/chat`);
    const answer = await ask('Was kostet die Hafenstraße?', p);
    await answer.locator('.cite-check summary').click();
    await answer.getByText('24.000 does not occur in the source').waitFor();
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
    await answer.locator('.cite-check').scrollIntoViewIfNeeded();
    await p.waitForTimeout(500);
    await p.screenshot({ path: join(SHOTS, '1327-handy-quellen-geprueft.png'), animations: 'disabled' });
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
