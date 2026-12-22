// Oberflächentest „Eigene Exemplare lokaler Modelle“ (2026-11-27): dasselbe Modell mehrmals anlegen, umbenennen,
// der Name erscheint überall, und jeder KI-Mitarbeiter bekommt sein eigenes lokales Modell.
//   node e2e/exemplare.mjs        → Screenshots 590–597
//
// Ollama und die Mac-Hardware sind nachgestellt (e2e/serve_lokal.py) – kein Netz, keine Schlüssel nötig.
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
const PORT = process.env.AEGIS_E2E_PORT || '8862';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-exemplare-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_lokal.py')], {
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
  const card = (tag) => page.locator('.lk-model', { has: page.locator('code.lk-tag', { hasText: new RegExp(`^${tag.replace('.', '\\.')}$`) }) });
  const row = (text) => page.locator('.lk-inst', { hasText: text });

  console.log('Ægis Eigene Exemplare lokaler Modelle');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('GET', '/team'); // Vera und Kai einrichten
  await call('POST', '/lokal/modell', { model: 'qwen3:8b' });

  await step('Katalog: installiertes Modell „Noch einmal“ mit eigenem Namen', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.getByRole('heading', { name: 'Lokale KI', exact: true }).waitFor();
    const qwen = card('qwen3:8b');
    await qwen.scrollIntoViewIfNeeded();
    await qwen.getByRole('button', { name: 'Noch einmal' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByLabel('Name').fill('Vera-Qwen');
    assert.match(await dialog.innerText(), /teilt die Dateien mit dem Original/);
    await shot('590-modell-noch-einmal');
    await dialog.getByRole('button', { name: 'Exemplar anlegen' }).click();
    await row('Vera-Qwen').waitFor();
    await quiet();
  });

  await step('Zweites Exemplar desselben Modells, beide in der Liste', async () => {
    await row('Qwen 3 8B').first().getByRole('button', { name: 'Noch ein Exemplar' }).click();
    await page.locator('.modal').getByLabel('Name').fill('Kai-Qwen');
    await page.locator('.modal').getByRole('button', { name: 'Exemplar anlegen' }).click();
    await row('Kai-Qwen').waitFor();
    const vera = await row('Vera-Qwen').innerText();
    assert.match(vera, /vera-qwen:8b/);
    assert.match(vera, /Exemplar/);
    assert.match(vera, /aus Qwen 3 8B/);
    assert.match(await row('Kai-Qwen').innerText(), /kai-qwen:8b/);
    assert.match(await card('qwen3:8b').innerText(), /2 Exemplare/);
    await quiet();
    await page.locator('.lk-installed:not(.embed-card)').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -16));
    await shot('591-exemplare-installiert');
  });

  await step('Umbenennen: neuer Name erscheint überall', async () => {
    await row('Vera-Qwen').getByRole('button', { name: 'Umbenennen' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByLabel('Name').fill('Veras Recherche-Kopf');
    await shot('592-modell-umbenennen');
    await dialog.getByRole('button', { name: 'Umbenennen' }).click();
    await row('Veras Recherche-Kopf').waitFor();
    assert.equal(await page.locator('.lk-inst-name strong', { hasText: /^Vera-Qwen$/ }).count(), 0);
    await quiet();
  });

  await step('Download mit eigenem Namen: Fortschritt zeigt den Namen', async () => {
    const ministral = card('ministral-3:8b');
    await ministral.scrollIntoViewIfNeeded();
    await ministral.getByRole('button', { name: 'Mit eigenem Namen laden' }).click();
    await page.locator('.modal').getByLabel('Name').fill('Theo-Ministral');
    await page.locator('.modal').getByRole('button', { name: 'Herunterladen' }).click();
    await page.locator('.lk-downloads .lk-dl.laedt', { hasText: 'Theo-Ministral' }).waitFor({ timeout: 10000 });
    await page.waitForFunction(() => Number(((document.querySelector('.lk-downloads')?.innerText || '').match(/(\d+) %/) || [])[1]) >= 20, null, { timeout: 15000 });
    await quiet();
    await page.locator('.lk-downloads').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -90));
    await shot('593-download-mit-namen');
    await row('Theo-Ministral').waitFor({ timeout: 30000 });
    assert.match(await row('Theo-Ministral').innerText(), /theo-ministral:8b/);
  });

  const team = await call('GET', '/team');
  const vera = team.agents.find((a) => a.name === 'Vera');
  const kai = team.agents.find((a) => a.name === 'Kai');

  await step('KI-Mitarbeiter: eigenes lokales Modell auswählen', async () => {
    await page.goto(`${BASE}/#/team/${vera.id}/bearbeiten`);
    const select = page.getByLabel('Lokales Modell des Mitarbeiters');
    await select.waitFor();
    const options = await select.locator('option').allInnerTexts();
    assert.ok(options.some((o) => /^Wie Ægis \(gerade Qwen 3 8B\)/.test(o)), options.join(' | '));
    assert.ok(options.some((o) => /Veras Recherche-Kopf · vera-qwen:8b/.test(o)), options.join(' | '));
    assert.ok(options.some((o) => /Kai-Qwen/.test(o)) && options.some((o) => /Theo-Ministral/.test(o)));
    await select.selectOption('vera-qwen:8b');
    await select.evaluate((el) => el.closest('section').scrollIntoView({ block: 'center', behavior: 'instant' }));
    await shot('594-mitarbeiter-lokales-modell');
    await page.getByRole('button', { name: 'Speichern' }).click();
    await page.waitForURL(new RegExp(`#/team/${vera.id}$`));
    const chip = page.locator('.member-hero .tm-local-model');
    await chip.waitFor();
    assert.equal((await chip.innerText()).trim(), 'Veras Recherche-Kopf');
    await call('PUT', `/team/agents/${kai.id}`, { settings: { local_model: 'kai-qwen:8b' } });
  });

  await step('Team-Übersicht und Lokale KI zeigen, wer welches Exemplar nutzt', async () => {
    await page.goto(`${BASE}/#/team`);
    const veraCard = page.locator('.team-card', { hasText: 'Vera' });
    await veraCard.locator('.tm-local-model').waitFor();
    assert.match(await veraCard.innerText(), /Veras Recherche-Kopf/);
    assert.match(await page.locator('.team-card', { hasText: 'Kai' }).innerText(), /Kai-Qwen/);
    await page.goto(`${BASE}/#/lokal`);
    await row('Veras Recherche-Kopf').waitFor();
    assert.match(await row('Veras Recherche-Kopf').innerText(), /Vera/);
    await page.goto(`${BASE}/#/team`);
    await veraCard.locator('.tm-local-model').waitFor();
    await quiet();
    await shot('595-team-mit-eigenen-modellen');
  });

  await step('Chat mit Vera rechnet mit ihrem Exemplar, der Name steht an der Antwort', async () => {
    const { conversation_id: id } = await call('POST', `/team/agents/${vera.id}/chat`);
    await page.goto(`${BASE}/#/chat/${id}`);
    const input = page.locator('textarea').first();
    await input.waitFor();
    await input.fill('Hallo Vera, mit welchem Modell arbeitest du?');
    await input.press('Enter');
    const meta = page.locator('.msg-meta').last();
    await meta.waitFor({ timeout: 20000 });
    await page.waitForFunction(() => /Veras Recherche-Kopf/.test([...document.querySelectorAll('.msg-meta')].pop()?.innerText || ''), null, { timeout: 20000 });
    await quiet();
    await shot('596-chat-mit-exemplar');
  });

  await step('Handy: Exemplare in der Liste', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/lokal`);
    const list = mobile.locator('.lk-installed:not(.embed-card)');
    await list.waitFor();
    await list.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '597-handy-exemplare.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Oberfläche:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
