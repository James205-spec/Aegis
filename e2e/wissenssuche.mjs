// Browser test of the knowledge search: German word forms, IDs, sorting hits again with a local model.
//   node e2e/wissenssuche.mjs   → screenshots 1320–1323
// Documents and Ollama are simulated (e2e/serve_wissenssuche.py), no network needed.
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
const PORT = process.env.AEGIS_E2E_PORT || '8971';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_wissenssuche.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-suche-')), 'data'), AEGIS_PORT: PORT,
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
  const search = async (text, p = page) => {
    await p.locator('.search-form input').fill(text);
    await p.locator('.search-form input').press('Enter');
    await p.waitForFunction((q) => decodeURIComponent(location.hash.replaceAll('+', ' ')).includes(q), text);
    await p.locator('.search-results .hit, .search-results .empty-search').first().waitFor();
    return p.locator('.hit strong').first().innerText();
  };

  await step('three knowledge bases with the documents of the test set', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    const ids = await (await context.request.post(`${BASE}/test/daten`)).json();
    assert.equal(Object.keys(ids).length, 3);
  });

  await step('compounds, typing errors and IDs lead to the right document', async () => {
    await page.goto(`${BASE}/#/wissen`);
    await page.locator('.search-form input').waitFor();
    assert.equal(await search('Kündigungsfirst Lindenalee'), 'Mietvertrag Lindenallee.md');
    assert.equal(await search('MV-2021-017'), 'Mietvertrag Hafenstraße.md');
    assert.equal(await search('Mahngebühr'), 'Zahlungsbedingungen.md');
    assert.ok((await page.locator('.hit').first().locator('mark').allInnerTexts()).includes('Mahnung'));
    await shot('1320-wissenssuche-wortteile');
  });

  await step('local AI: download the reranker and use it', async () => {
    await page.goto(`${BASE}/#/lokal`);
    const part = page.locator('.rerank-part');
    await part.scrollIntoViewIfNeeded();
    await part.getByRole('button', { name: 'Herunterladen' }).click();
    const confirm = page.locator('.modal .btn.primary');
    if (await confirm.isVisible().catch(() => false)) await confirm.click();
    await part.getByRole('button', { name: 'Verwenden' }).click({ timeout: 20000 });
    await part.getByText('aktiv').waitFor();
    await part.scrollIntoViewIfNeeded();
    await shot('1321-lokale-ki-nachsortieren');
  });

  await step('the search shows that its hits were sorted again', async () => {
    await context.request.get(`${BASE}/test/ollama?mag=${encodeURIComponent('Bonuszahlung')}`);
    await page.goto(`${BASE}/#/wissen`);
    await page.locator('.search-form input').waitFor();
    assert.equal(await search('Gibt es dieses Jahr eine Bonuszahlung?'), 'Protokoll Geschäftsführung.md');
    await page.locator('.search-summary', { hasText: 'nachsortiert' }).waitFor();
    assert.ok((await (await context.request.get(`${BASE}/test/ollama`)).json()).reranks > 1);
    await shot('1322-wissenssuche-nachsortiert');
  });

  await step('phone: same search', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await phone.newPage();
    watch(p);
    await p.goto(`${BASE}/#/wissen`);
    await p.locator('.search-form input').waitFor();
    assert.equal(await search('Urlaubstage München', p), 'Urlaubsregelung München.md');
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
    await p.locator('.search-panel').scrollIntoViewIfNeeded();
    await p.waitForTimeout(400);
    await p.screenshot({ path: join(SHOTS, '1323-handy-wissenssuche.png'), animations: 'disabled' });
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
