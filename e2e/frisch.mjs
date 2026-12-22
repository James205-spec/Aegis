// Oberflächentest „Neues Exemplar frisch ohne Training“ (2026-11-30): Von einem feingetunten Modell entsteht
// mit „Noch ein Exemplar“ standardmäßig ein frisches Exemplar aus dem Basismodell – ohne dessen Training. Mit Training
// kopieren geht nur, wenn man es ausdrücklich auswählt.
//   node e2e/frisch.mjs        → Screenshots 770–777
//
// Ollama und die Mac-Hardware sind nachgestellt (e2e/serve_frisch.py) – kein Netz, keine Schlüssel nötig.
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
const PORT = process.env.AEGIS_E2E_PORT || '8871';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-frisch-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_frisch.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
    AEGIS_BACKGROUND: '0', AEGIS_PULL_DELAY: '0.35', AEGIS_CHAT_DELAY: '0.05' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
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
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name, target = page) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
  const row = (text) => page.locator('.lk-inst', { has: page.locator('.lk-inst-name strong', { hasText: new RegExp(`^${text.replace(/[()]/g, '\\$&')}$`) }) });
  const toList = async () => {
    await page.locator('.lk-installed:not(.embed-card)').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -16));
  };

  console.log('Ægis Neues Exemplar frisch ohne Training');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });

  await step('Liste zeigt, in welchem Modell schon Training steckt', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.getByRole('heading', { name: 'Lokale KI', exact: true }).waitFor();
    await row('Vera (OSINT)').waitFor();
    assert.match(await row('Vera (OSINT)').innerText(), /trainiert · Vera – OSINT-Recherche/);
    await quiet();
    await toList();
    await shot('770-modell-trainiert-markiert');
  });

  await step('Noch ein Exemplar: frisch ohne Training ist vorausgewählt', async () => {
    await row('Vera (OSINT)').getByRole('button', { name: 'Noch ein Exemplar' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByLabel('Name').fill('Vera neu');
    const text = await dialog.innerText();
    assert.match(text, /steckt schon ein Training/);
    assert.match(text, /Frisch – ohne Training/);
    assert.ok(await dialog.getByRole('radio', { name: /Frisch – ohne Training/ }).isChecked());
    assert.ok(!await dialog.getByRole('radio', { name: /Mit Training kopieren/ }).isChecked());
    await shot('771-exemplar-frisch-oder-mit-training');
    await dialog.getByRole('button', { name: 'Exemplar anlegen' }).click();
    await row('Vera neu').waitFor();
    const fresh = await row('Vera neu').innerText();
    assert.match(fresh, /vera-neu:8b/);
    assert.match(fresh, /aus Qwen 3 8B/);
    assert.match(fresh, /frisch, ohne Training/);
    assert.doesNotMatch(fresh, /trainiert/);
    await quiet();
    await toList();
    await shot('772-frisches-exemplar-angelegt');
  });

  await step('Mit Training kopieren nur, wenn ausdrücklich gewählt', async () => {
    await row('Vera (OSINT)').getByRole('button', { name: 'Noch ein Exemplar' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByLabel('Name').fill('Vera Zwilling');
    await dialog.getByText('Mit Training kopieren').click();
    assert.ok(await dialog.getByRole('radio', { name: /Mit Training kopieren/ }).isChecked());
    await shot('773-exemplar-mit-training-gewaehlt');
    await dialog.getByRole('button', { name: 'Exemplar anlegen' }).click();
    await row('Vera Zwilling').waitFor();
    const twin = await row('Vera Zwilling').innerText();
    assert.match(twin, /Kopie von Vera \(OSINT\)/);
    assert.match(twin, /trainiert · Vera – OSINT-Recherche/);
    await quiet();
  });

  await step('Katalog: „Noch einmal (frisch)“ zeigt die Auswahl auch beim Basismodell', async () => {
    const qwen = page.locator('.lk-model', { has: page.locator('code.lk-tag', { hasText: /^qwen3:8b$/ }) });
    await qwen.scrollIntoViewIfNeeded();
    assert.match(await qwen.innerText(), /3 trainiert/);
    await qwen.getByRole('button', { name: 'Noch einmal (frisch)' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByLabel('Name').fill('Theo');
    assert.ok(await dialog.getByRole('radio', { name: /Frisch – ohne Training/ }).isChecked());
    assert.equal(await dialog.getByRole('radio', { name: /Mit Training von/ }).count(), 3);
    await shot('775-katalog-noch-einmal-frisch');
    await dialog.getByRole('button', { name: 'Exemplar anlegen' }).click();
    await row('Theo').waitFor();
    assert.match(await row('Theo').innerText(), /frisch, ohne Training/);
    await quiet();
  });

  await step('Exemplar trainieren: Training gehört nur „Vera neu“', async () => {
    await call('POST', '/finetune/presets/deutsch-werkzeuge', {});
    await page.goto(`${BASE}/#/lokal`);
    await row('Vera neu').waitFor();
    await row('Vera neu').getByRole('link', { name: 'Trainieren' }).click();
    const target = page.getByLabel('Was wird trainiert?');
    await target.waitFor();
    assert.equal(await target.inputValue(), 'vera-neu:8b');
    assert.ok(await page.locator('.ft-setup input[type=text]').first().isDisabled());
    assert.match(await page.locator('.ft-target').innerText(), /gehört nur zu „Vera neu“/);
    await page.locator('.ft-summary').getByText('Für Exemplar').waitFor({ timeout: 15000 });
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('776-exemplar-trainieren');
  });

  await step('Feintuning: eigene Exemplare und ihre Trainings', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const section = page.locator('.ft-section', { has: page.getByRole('heading', { name: /Eigene Exemplare/ }) });
    await section.waitFor();
    const lea = section.locator('.ft-exemplar', { hasText: 'Lea' });
    assert.match(await lea.innerText(), /trainiert · Leas Schreibstil/);
    assert.match(await lea.innerText(), /1 eigenes Training/);
    assert.match(await section.locator('.ft-exemplar', { hasText: 'Vera neu' }).innerText(), /frisch, ohne Training/);
    await section.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -16));
    await shot('777-feintuning-eigene-exemplare');
    const jobs = page.locator('.ft-jobs-section');
    await jobs.getByRole('button', { name: 'Lea', exact: true }).click();
    await page.locator('.ft-jobs-section .ft-job', { hasText: 'für Lea' }).waitFor();
    assert.equal(await page.locator('.ft-jobs-section .ft-job').count(), 1);
  });

  await step('Handy: frisch und trainiert auf einen Blick', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/lokal`);
    const list = mobile.locator('.lk-installed:not(.embed-card)');
    await list.waitFor();
    await mobile.locator('.lk-inst', { hasText: 'Vera neu' }).waitFor();
    await mobile.locator('.lk-inst', { hasText: 'Vera neu' }).evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '774-handy-frisch-und-trainiert.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden – Screenshots in docs/screenshots/770–777`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
