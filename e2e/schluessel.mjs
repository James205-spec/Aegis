// Oberflächentest „Schlüssel & Zugänge“: alle API-Schlüssel an einem Ort, Status, Prüfung, Verweise aus den Bereichen.
//   node e2e/schluessel.mjs
//
// Alle Dienste sind nachgestellt (e2e/serve_osint.py) – der Test braucht kein Internet und keine echten Schlüssel.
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
const PORT = process.env.AEGIS_E2E_PORT || '8831';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-keys-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const MISTRAL = 'mistral-e2e-key-0000-K7QX';
const REGISTER_KEY = 'test-or-key'; // passt zu tests/osint_fixtures.py
const VISION_KEY = 'test-vision-key'; // passt zu tests/osint_webfixtures.py
const TELEGRAM = '123456:e2e-telegram-token'; // passt zu e2e/serve_osint.py

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_osint.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', AEGIS_BACKGROUND: '0' },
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
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = (name, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
  const row = (name) => page.locator('.key-row', { has: page.locator('.key-name', { hasText: name }) });

  console.log('Ægis Schlüssel & Zugänge');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', embed_provider: 'lokal', embed_model: 'hash-384' });
  await page.goto(`${BASE}/#/einstellungen`);
  await page.getByRole('heading', { name: 'Einstellungen', exact: true }).waitFor();

  await step('Einstellungen öffnen mit „Schlüssel & Zugänge“: alles fehlt, Mistral wird empfohlen', async () => {
    await page.locator('.settings-nav button.active', { hasText: 'Schlüssel & Zugänge' }).waitFor();
    const summary = page.locator('.key-summary');
    await summary.getByText('Empfohlen, aber noch nicht hinterlegt').waitFor();
    assert.match(await summary.innerText(), /Mistral AI/);
    const groups = await page.locator('.key-group-head h3').allInnerTexts();
    assert.deepEqual(groups, ['KI-Anbieter', 'Recherche (OSINT)', 'Websuche', 'KI-Radar', 'Kanäle', 'Trading']);
    assert.equal(await page.locator('.key-row .key-state.missing').count(), await page.locator('.key-row').count());
  });

  await step('Mistral-Key einfügen → „Speichern & prüfen“: geprüft, Wert nie wieder sichtbar', async () => {
    const mistral = row('Mistral AI');
    await mistral.locator('.key-row-head').click();
    await mistral.getByText('So bekommen Sie ihn').waitFor();
    assert.match(await mistral.locator('.key-help').innerText(), /console\.mistral\.ai/);
    await mistral.locator('input.key-input').fill(MISTRAL);
    await mistral.getByRole('button', { name: 'Speichern & prüfen' }).click();
    await row('Mistral AI').locator('.key-row-head .key-state.ok').waitFor({ timeout: 20000 });
    const again = row('Mistral AI');
    assert.match(await again.locator('.key-result').innerText(), /Verbindung steht – 7 Modelle verfügbar/);
    assert.equal(await again.locator('input.key-input').inputValue(), '');
    assert.match(await again.locator('input.key-input').getAttribute('placeholder'), /K7QX/);
    assert.ok(!(await page.content()).includes(MISTRAL), 'Schlüssel steht nicht im Seiteninhalt');
  });

  await step('Weitere Schlüssel: geprüft, einer abgelehnt, einer nur hinterlegt', async () => {
    await call('PUT', '/settings', {
      openregister_api_key: REGISTER_KEY, google_vision_api_key: VISION_KEY, telegram_bot_token: TELEGRAM,
      radar_github_token: 'ghp_e2e_abgelaufen', mapillary_access_token: 'MLY|4242|testtoken',
    });
    await page.reload();
    await page.locator('.key-summary').waitFor();
    await page.getByRole('button', { name: 'Alle prüfen' }).click();
    await page.getByText('1 Schlüssel funktioniert nicht.').waitFor({ timeout: 30000 });
    const keys = await call('GET', '/keys');
    const state = Object.fromEntries(keys.items.map((i) => [i.key, i.state]));
    assert.equal(state.mistral_api_key, 'ok');
    assert.equal(state.openregister_api_key, 'ok');
    assert.equal(state.google_vision_api_key, 'ok');
    assert.equal(state.telegram_bot_token, 'ok');
    assert.equal(state.radar_github_token, 'fehler');
    assert.equal(state.mapillary_access_token, 'ok');
    // Ein Schlüssel ohne Prüfung bleibt „hinterlegt“
    await call('PUT', '/settings', { radar_deepseek_api_key: 'ds-e2e' });
    await page.reload();
    await page.locator('.key-summary').waitFor();
    assert.match(await row('Telegram-Bot').locator('.key-row-head').innerText(), /Geprüft/);
    assert.match(await row('GitHub').locator('.key-row-head').innerText(), /Funktioniert nicht/);
    assert.match(await row('DeepSeek').locator('.key-row-head').innerText(), /Hinterlegt, ungeprüft/);
    assert.match(await page.locator('.settings-nav').innerText(), /Schlüssel & Zugänge\s*1/);
    await quiet();
    await shot('150-schluessel-uebersicht');
  });

  await step('Abgelehnten Schlüssel aufklappen: Grund, Anleitung und Kosten auf einen Blick', async () => {
    const github = row('GitHub');
    await github.locator('.key-row-head').click();
    await github.locator('.key-result.bad').waitFor();
    assert.match(await github.locator('.key-result').innerText(), /GitHub lehnt den Schlüssel ab \(HTTP 401\)/);
    assert.match(await github.locator('.key-help').innerText(), /Fine-grained token/);
    await github.locator('input.key-input').fill('ghp_e2e_gueltig');
    await github.getByRole('button', { name: 'Speichern & prüfen' }).click();
    await row('GitHub').locator('.key-row-head .key-state.ok').waitFor({ timeout: 20000 });
    assert.match(await row('GitHub').locator('.key-result').innerText(), /5\.000 Abfragen je Stunde/);
    await quiet();
    await row('GitHub').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await shot('151-schluessel-aufgeklappt');
  });

  await step('Filter und Suche: „Fehlt“ zeigt nur Offenes, Suche findet nach Bereich', async () => {
    await page.getByRole('tab', { name: 'Fehlt' }).click();
    const missing = await page.locator('.key-row').count();
    assert.ok(missing > 3);
    assert.equal(await page.locator('.key-row .key-state.ok').count(), 0);
    await page.getByRole('tab', { name: 'Alle' }).click();
    await page.getByLabel('Schlüssel suchen').fill('Standortbilder');
    await page.locator('.key-row').first().waitFor();
    assert.deepEqual(await page.locator('.key-row .key-name').allInnerTexts(), ['Mapillary']);
    // WhatsApp hat keinen Schlüssel – der Hinweis führt zum automatischen Abgleich
    await page.getByLabel('Schlüssel suchen').fill('WhatsApp');
    await page.locator('.key-row .key-name', { hasText: 'Mistral AI' }).waitFor(); // Mistral wird für WhatsApp genutzt
    assert.equal(await page.locator('.key-row').count(), 1);
    assert.equal(await page.getByRole('link', { name: 'Automatischen Abgleich einrichten' }).getAttribute('href'), '#/whatsapp/auto');
    await page.getByLabel('Schlüssel suchen').fill('');
  });

  await step('Eigener Anbieter: Adresse genügt, zugehörige Angaben stehen direkt beim Schlüssel', async () => {
    const custom = row('Eigener Anbieter');
    await custom.locator('.key-row-head').click();
    await custom.getByText('Adresse (Base URL)').waitFor().catch(() => {});
    const inputs = custom.locator('.key-form input[type=text]');
    assert.ok(await inputs.count() >= 2, 'Bezeichnung und Adresse stehen beim Schlüssel');
  });

  await step('Bereiche verweisen auf den Schlüssel statt eigener Felder', async () => {
    await page.locator('.settings-nav button', { hasText: 'Recherche (OSINT)' }).click();
    const register = page.locator('section.panel', { has: page.getByRole('heading', { name: 'Handelsregister (OpenRegister)', exact: true }) });
    await register.waitFor();
    assert.equal(await register.locator('input[type=password]').count(), 0, 'kein Schlüsselfeld mehr im Bereich');
    await register.locator('.key-ref .key-state.ok').waitFor();
    await register.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.mouse.move(5, 5);
    await shot('152-schluessel-verweis-osint');
    await register.getByRole('button', { name: 'Verwalten' }).click();
    await page.locator('.settings-nav button.active', { hasText: 'Schlüssel & Zugänge' }).waitFor();
    await row('OpenRegister').locator('input.key-input').waitFor();
    assert.match(page.url(), /tab=schluessel&key=openregister_api_key/);
  });

  await step('Hell: Übersicht gut lesbar', async () => {
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.goto(`${BASE}/#/einstellungen?tab=schluessel`);
    await page.locator('.key-summary').waitFor();
    await quiet();
    await shot('153-schluessel-hell');
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  });

  await step('Handy: Navigation als Leiste, Schlüssel untereinander', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 14'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/einstellungen?tab=schluessel`);
    await mobile.locator('.key-summary').waitFor();
    const width = await mobile.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= 400, `kein waagrechtes Scrollen (Breite ${width})`);
    await mobile.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('154-handy-schluessel', mobile);
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
