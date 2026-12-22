// Oberflächentest „Hugging Face: Werkzeug-Abläufe“ (0.58): Empfehlungen für Werkzeuge/Recherche/OSINT, Vorschau eines
// Datensatzes mit Werkzeug-Abläufen, fremde Werkzeuge den Ægis-Werkzeugen zuordnen, übernehmen, im Chat und am Handy.
//   node e2e/hf-werkzeuge.mjs
//
// Hugging Face ist nachgestellt (e2e/serve_finetune.py, Hermes-Format wie NousResearch/hermes-function-calling-v1).
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8853';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-hfwerkzeuge-'));
const ADMIN = { name: 'Alex Berger', email: 'alex@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_finetune.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 120; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) {
    console.error(`  ✗ ${name}`);
    if (process.env.AEGIS_E2E_DEBUG) await globalThis.debugShot?.();
    throw error;
  }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = (name, opts = {}, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const until = async (fn, what, tries = 200) => {
    for (let i = 0; i < tries; i += 1) { if (await fn()) return; await page.waitForTimeout(150); }
    throw new Error(`Zeitüberschreitung: ${what}`);
  };
  const centre = async (loc) => { await loc.evaluate((el) => el.scrollIntoView({ block: 'center' })); await page.waitForTimeout(350); };

  console.log('Ægis Feintuning – Hugging Face: Werkzeug-Abläufe');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  let datasetId = '';
  const dialog = page.locator('.ft-hub');

  await step('Empfehlungen für Werkzeuge, Recherche und OSINT im Dialog', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-preset-hub').scrollIntoViewIfNeeded();
    await page.locator('.ft-preset-hub').getByRole('button', { name: 'Durchsuchen' }).click();
    await dialog.locator('.ft-hub-tipbox').waitFor();
    await dialog.locator('.ft-hub-item').first().waitFor();
    const box = await dialog.locator('.ft-hub-tipbox').innerText();
    assert.match(box, /Hermes Function Calling[\s\S]*Toucan[\s\S]*TaskCraft/);
    assert.match(box, /Werkzeuge richtig aufrufen|Werkzeuge/);
    assert.equal(await dialog.locator('.ft-hub-chips .filter-chip').count(), 10);
    await shot('780-hf-recommendations-tools-research');
  });

  await step('Vorschau: Werkzeug-Abläufe erkannt, fremde Werkzeuge zugeordnet', async () => {
    await dialog.locator('.ft-hub-tip', { hasText: 'Hermes Function Calling' }).click();
    await dialog.locator('.ft-hub-format.ok').waitFor();
    assert.match(await dialog.locator('.ft-hub-format').innerText(), /Werkzeug-Abläufe/);
    assert.match(await dialog.locator('.ft-hub-head').innerText(), /1\.893 Zeilen[\s\S]*Apache-2\.0/);
    const steps = await dialog.locator('.ft-hub-steps').first().innerText();
    assert.match(steps, /→ web_search\(query=/);  // schon in der Vorschau mit Ægis-Namen
    assert.match(steps, /→ fetch_webpage\(url=/);
    const sel = (n) => dialog.getByLabel(`Ziel für ${n}`);
    assert.equal(await sel('search_web').inputValue(), 'web_search');
    assert.equal(await sel('crawl_page').inputValue(), 'fetch_webpage');
    assert.equal(await sel('whois_lookup').inputValue(), 'osint_domain');
    assert.equal(await sel('ip_geolocation').inputValue(), 'osint_ip');
    assert.equal(await sel('get_stock_price').inputValue(), '');
    await dialog.evaluate((el) => { el.scrollTop = 0; });
    await page.waitForTimeout(250);
    await shot('781-hf-preview-tool-runs');
    await dialog.locator('.ft-hub-map').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.waitForTimeout(300);
    await shot('782-hf-map-tools');
  });

  await step('Übernehmen: Abläufe rufen die echten Ægis-Werkzeuge auf', async () => {
    await dialog.getByRole('button', { name: '1.000' }).click();
    await dialog.getByRole('button', { name: 'Übernehmen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\/[a-f0-9]+$/);
    datasetId = page.url().split('/').pop();
    await until(async () => (await call('GET', `/finetune/datasets/${datasetId}`)).examples >= 900, 'Import', 400);
    const d = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.ok(d.flows >= 900, JSON.stringify({ flows: d.flows, examples: d.examples }));
    const items = (await call('GET', `/finetune/datasets/${datasetId}/examples?limit=6`)).items;
    const names = new Set(items.flatMap((i) => i.tools));
    for (const n of ['web_search', 'fetch_webpage', 'osint_domain', 'osint_ip', 'get_stock_price']) assert.ok(names.has(n), `${n} fehlt: ${[...names]}`);
    assert.ok(!names.has('search_web') && !names.has('crawl_page'));
    await page.reload();
    await page.locator('.ft-hub-src').waitFor();
    assert.match(await page.locator('.ft-hub-src').innerText(), /Werkzeug-Abläufe|Abläufe/);
    await page.locator('.ft-search').fill('nordlicht-energie.example');
    const flow = page.locator('.ft-example', { hasText: 'osint_domain' }).first();
    await flow.waitFor();
    assert.match(await flow.innerText(), /osint_domain[\s\S]*osint_ip/);
    await centre(flow);
    await shot('783-hf-adopted-osint-tools');
    await page.locator('.ft-search').fill('');
  });

  await step('Im Chat: Ægis nennt die geprüften Datensätze', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    await input.fill('Welche Hugging-Face-Datensätze empfiehlst du für Werkzeuge und OSINT-Recherche?');
    await page.waitForTimeout(300);
    await input.press('Enter');
    await page.locator('.msg.assistant').last().filter({ hasText: 'Vorlage „OSINT“' }).waitFor({ timeout: 20000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Hermes Function Calling[\s\S]*Apache-2\.0/);
    await page.waitForTimeout(400);
    await shot('784-chat-hf-recommendations');
  });

  await step('Handy: Vorschau und Zuordnung ohne waagrechtes Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning`);
    await mobile.locator('.ft-preset-hub').scrollIntoViewIfNeeded();
    await mobile.locator('.ft-preset-hub').getByRole('button', { name: 'Durchsuchen' }).click();
    await mobile.locator('.ft-hub-tip', { hasText: 'Hermes Function Calling' }).click();
    await mobile.locator('.ft-hub-map').waitFor();
    await mobile.locator('.ft-hub-map').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await mobile.waitForTimeout(300);
    await mobile.screenshot({ path: join(SHOTS, '785-handy-hf-werkzeuge-zuordnen.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'waagrecht scrollbar');
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
