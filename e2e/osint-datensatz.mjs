// Oberflächentest OSINT-Datensatz: große, veränderbare Vorlage fürs Feintuning – Umfang wählen, übernehmen, Bild-
// Beispiele und Werkzeug-Abläufe ansehen, Schritte und Bildtext bearbeiten, mehr erzeugen, im Chat und am Handy.
//   node e2e/osint-datensatz.mjs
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
const PORT = process.env.AEGIS_E2E_PORT || '8875';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-osint-ds-'));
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

  console.log('Ægis Feintuning – OSINT-Datensatz');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  let datasetId = '';
  const search = () => page.locator('.ft-search');
  const find = async (text, has) => {
    await search().fill(text);
    const row = page.locator('.ft-example', has ? { has: page.locator(has) } : {}).first();
    await row.waitFor();
    await page.waitForTimeout(450);
    return row;
  };

  await step('Vorlage „OSINT“ mit wählbarem Umfang bei den fertigen Datensätzen', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const card = page.locator('.ft-preset', { hasText: 'OSINT: Zusammenhänge erkennen' });
    await card.waitFor();
    assert.match(await card.innerText(), /3\.0\d\d Beispiele \(1\.687 Werkzeug-Abläufe, 450 mit Bild\)/);
    await card.getByRole('radio', { name: 'Kompakt' }).click();
    assert.match(await card.innerText(), /802 Beispiele/);
    await centre(card);
    await shot('600-fine-tuning-template-osint-size');
    await card.getByRole('button', { name: 'Übernehmen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\/[a-f0-9]{12}$/, { timeout: 30000 });
    datasetId = page.url().split('/').pop();
    await page.locator('.ft-example').first().waitFor();
    const d = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.equal(d.sources.vorlage.size, 'kompakt');
    assert.ok(d.images >= 100 && d.flows >= 400, JSON.stringify({ images: d.images, flows: d.flows }));
    await page.locator('.ft-kpis', { hasText: 'mit Bild' }).waitFor();
    await page.getByRole('link', { name: 'JSONL mit Bildern' }).waitFor();
  });

  await step('Bild-Beispiel: Schild mit GPS, Register und Aufnahmeort', async () => {
    const row = await find('Gibt es die Firma, und passt der Ort', '.ft-ex-image img');
    assert.match(await row.innerText(), /osint_file_metadata[\s\S]*osint_company/);
    const loaded = await row.locator('.ft-ex-image img').evaluate((img) => img.complete && img.naturalWidth > 0);
    assert.ok(loaded, 'Bild lädt nicht');
    await centre(row);
    await shot('601-dataset-image-sign-run');
  });

  await step('Zusammenhänge und Namensvetter', async () => {
    const row = await find('Analysiere bitte die Zusammenhänge');
    assert.match(await row.innerText(), /Fundstück/);
    await centre(row);
    await shot('602-datensatz-zusammenhaenge');
    const person = await find('Namensvetter', '.ft-flow');
    assert.match(await person.innerText(), /osint_person/);
    await centre(person);
    await shot('603-datensatz-person-namensvetter');
  });

  await step('Grenzen: Ablehnung ohne Werkzeug', async () => {
    const row = await find('Finde seine neue Adresse');
    assert.match(await row.innerText(), /(Das mache|Dabei helfe) ich nicht/);
    assert.equal(await row.locator('.ft-flow-call').count(), 0);
    await centre(row);
    await shot('604-datensatz-grenze-ablehnung');
  });

  await step('Bearbeiten: Werkzeug-Schritte und Text im Bild', async () => {
    const row = await find('Gibt es die Firma, und passt der Ort', '.ft-ex-image img');
    await row.getByRole('button', { name: 'Bearbeiten' }).click();
    const form = page.locator('form.ft-example.editing');
    await form.locator('.ft-step-edit').waitFor();
    const text = form.getByLabel('Text im Bild');
    const lines = (await text.inputValue()).split('\n');
    lines[1] = 'gegründet 1999';
    await text.fill(lines.join('\n'));
    assert.match(await form.getByLabel('Schritt 1: Angaben (JSON)').inputValue(), /"file"/);
    await form.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -90));
    await page.waitForTimeout(350);
    await shot('605-edit-example-steps-image');
    await form.getByRole('button', { name: 'Speichern' }).click();
    const saved = page.locator('.ft-example', { hasText: 'gegründet 1999' }).first();
    await saved.waitFor();
    assert.match(await saved.locator('.ft-ex-image-read').innerText(), /gegründet 1999/);
  });

  await step('Mehr erzeugen: neue erfundene Welt', async () => {
    await search().fill('');
    const before = (await call('GET', `/finetune/datasets/${datasetId}`)).examples;
    await page.getByRole('button', { name: 'Mehr erzeugen' }).click();
    const dialog = page.locator('.ft-modal', { hasText: 'Mehr Beispiele erzeugen' });
    await dialog.waitFor();
    await dialog.getByLabel('Wie viele').selectOption('200');
    await page.waitForTimeout(250);
    await shot('606-generate-more');
    await dialog.getByRole('button', { name: 'Erzeugen' }).click();
    await dialog.waitFor({ state: 'detached', timeout: 30000 });
    const after = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.ok(after.examples - before >= 150, `${before} → ${after.examples}`);
    assert.deepEqual(after.sources.vorlage.seeds.length, 2);
  });

  await step('Im Chat: OSINT-Vorlage übernehmen', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    await input.fill('Übernimm die Vorlage „OSINT – Personen finden“ in kompakt');
    await page.waitForTimeout(300);
    await input.press('Enter');
    await page.locator('.msg.assistant').last().filter({ hasText: 'mit Bild' }).waitFor({ timeout: 30000 });
    await page.waitForTimeout(400);
    await shot('607-chat-vorlage-osint');
  });

  await step('Handy: Bild-Beispiel ohne waagrechtes Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    await mobile.locator('.ft-search').fill('Visitenkarte');
    const row = mobile.locator('.ft-example', { has: mobile.locator('.ft-ex-image img') }).first();
    await row.waitFor();
    await mobile.waitForTimeout(500);
    await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await mobile.waitForTimeout(300);
    await mobile.screenshot({ path: join(SHOTS, '608-handy-bild-beispiel.png'), animations: 'disabled' });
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
