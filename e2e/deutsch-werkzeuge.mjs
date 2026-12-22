// Oberflächentest „Deutsch und Werkzeuge“: fertiger Datensatz für deutschen Satzbau und Tool Calling – übernehmen,
// Werkzeug-Abläufe ansehen, Training mit Llama (lernt Werkzeuge) und Gemma (überspringt sie), im Chat und am Handy.
//   node e2e/deutsch-werkzeuge.mjs
//
// Hardware, Ollama und mlx-lm sind nachgestellt (e2e/serve_finetune.py) – kein Mac, kein Download.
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
const PORT = process.env.AEGIS_E2E_PORT || '8851';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-deutsch-'));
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
  globalThis.debugShot = () => page.screenshot({ path: join(work, 'fehler.png') }).then(() => console.error(`Bildschirm: ${join(work, 'fehler.png')}`));
  const shot = (name, opts = {}, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };

  const centre = async (loc) => { await loc.evaluate((el) => el.scrollIntoView({ block: 'center' })); await page.waitForTimeout(350); };

  console.log('Ægis Feintuning – Deutsch und Werkzeuge');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  let datasetId = '';

  await step('Vorlage „Deutsch und Werkzeuge“ steht bei den fertigen Datensätzen', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const card = page.locator('.ft-preset', { hasText: 'Deutsch und Werkzeuge' });
    await card.waitFor();
    assert.match(await card.innerText(), /Werkzeug-Abläufe/);
    assert.match(await card.innerText(), /Satzbau/);
    await card.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(250);
    await shot('380-fine-tuning-template-german-tools');
    await card.getByRole('button', { name: 'Übernehmen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\/[a-f0-9]{12}$/);
    datasetId = page.url().split('/').pop();
    await page.locator('.ft-example').first().waitFor();
    const d = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.ok(d.flows >= 55 && d.approved >= 180, JSON.stringify({ flows: d.flows, approved: d.approved }));
    assert.doesNotMatch(await page.locator('.ft-quality').innerText(), /Geheimnisse/);
  });

  await step('Ein Werkzeug-Ablauf: Aufruf, Fehler, Nachschlagen, Rückfrage', async () => {
    const search = page.locator('.ft-search');
    await search.fill('Anna');
    await page.locator('.ft-example .ft-flow').first().waitFor();
    const flow = page.locator('.ft-example', { hasText: 'Messeunterlagen' }).first();
    assert.match(await flow.innerText(), /create_todo[\s\S]*nicht eindeutig[\s\S]*list_colleagues[\s\S]*Welche von beiden/);
    await search.fill('Messeunterlagen');
    await page.waitForTimeout(500);
    await centre(page.locator('.ft-example', { hasText: 'Messeunterlagen' }).first());
    await shot('381-dataset-tool-run');
    await search.fill('Frau Weber eine Mail');
    await page.locator('.ft-example', { hasText: 'send_email' }).first().waitFor();
    assert.match(await page.locator('.ft-example', { hasText: 'send_email' }).first().innerText(), /Soll ich die Mail so abschicken\?[\s\S]*Ja, schick ab/);
    await centre(page.locator('.ft-example', { hasText: 'send_email' }).first());
    await shot('382-datensatz-rueckfrage-und-freigabe');
    await search.fill('Satzklammer');
    await page.locator('.ft-example', { hasText: 'Was ist die Satzklammer?' }).waitFor();
    await centre(page.locator('.ft-example', { hasText: 'Was ist die Satzklammer?' }).first());
    await shot('383-datensatz-satzbau');
    await search.fill('');
  });

  await step('Training: Llama lernt die Werkzeuge, Gemma nur das Deutsch', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${datasetId}`);
    await page.locator('.ft-summary .ft-big').waitFor();
    await page.locator('.ft-model', { hasText: 'Llama 3.2 3B' }).click();
    await page.locator('.ft-summary h3', { hasText: 'Llama 3.2 3B' }).waitFor();
    await page.locator('.ft-note-line', { hasText: 'Werkzeug-Abläufe werden in der Schreibweise des Modells trainiert' }).waitFor();
    await page.locator('.ft-summary').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.waitForTimeout(300);
    await shot('384-training-llama-lernt-werkzeuge');
    await page.locator('.ft-model', { hasText: 'Gemma 2 2B' }).click();
    await page.locator('.ft-note-line', { hasText: 'kennt keine Werkzeugaufrufe' }).waitFor();
    await page.locator('.ft-summary').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.waitForTimeout(300);
    await shot('385-training-gemma-without-tools');
  });

  await step('Im Chat: Vorlage übernehmen', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    await input.fill('Übernimm die Vorlage „Deutsch und Werkzeuge“');
    await page.waitForTimeout(300);
    await input.press('Enter');
    await page.locator('.msg.assistant').last().filter({ hasText: 'Werkzeug-Abläufe' }).waitFor({ timeout: 20000 });
    await page.waitForTimeout(400);
    await shot('386-chat-vorlage-deutsch-werkzeuge');
  });

  await step('Handy: Werkzeug-Ablauf ohne waagrechtes Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    await mobile.locator('.ft-search').fill('Rechnung ist in 14 Tagen');
    const flow = mobile.locator('.ft-example .ft-flow').first();
    await flow.waitFor();
    await flow.evaluate((el) => el.closest('.ft-example').scrollIntoView({ block: 'center' }));
    await mobile.waitForTimeout(300);
    await mobile.screenshot({ path: join(SHOTS, '387-handy-werkzeug-ablauf.png'), animations: 'disabled' });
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
