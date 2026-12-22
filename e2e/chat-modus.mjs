// Oberflächentest „API ↔ Lokal im Chat umschalten“ (2026-11-22): Schalter oben im Chatfenster, Modellauswahl
// zieht nach, Mitarbeitende sehen nur die Plakette, Einstellungen → Sprache zeigt, dass Telegram-Sprachnachrichten
// auch im Lokal-Modus über die API (Voxtral von Mistral) abgehört werden.
//   node e2e/chat-modus.mjs   → Screenshots 560–564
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
const PORT = process.env.AEGIS_E2E_PORT || '8846';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-chatmodus-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const EMPLOYEE = { name: 'Mara Lind', email: 'mara@nordlicht.example', password: 'Nordlicht-Team-2026', role: 'mitarbeiter' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_lokal.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', AEGIS_BACKGROUND: '0', AEGIS_CHAT_DELAY: '0.2' },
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
    await target.mouse.move(5, 5);
    await target.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const call = async (method, path, data, ctx = context) => {
    const response = await ctx.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const ask = async (text, count) => {
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
    await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant').length >= n && !document.querySelector('.msg.assistant.live'), count, { timeout: 30000 });
  };
  const mode = () => page.locator('.mode-switch button.active').innerText();

  console.log('Ægis: API ↔ Lokal im Chat');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', mistral_api_key: 'sk-e2e-mistral' });
  await call('POST', '/users', EMPLOYEE);

  await step('Schalter oben im Chat: API ist aktiv', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await page.locator('.mode-switch').waitFor();
    assert.equal((await mode()).trim(), 'API');
    assert.equal(await page.locator('.mode-switch button[aria-checked="true"]').count(), 1);
    await ask('Welche Aufgaben habe ich heute?', 1);
    await shot('560-chat-schalter-api');
  });

  await step('Ein Klick auf „Lokal“: Lokal-Modus, Modellauswahl zeigt die lokalen Modelle', async () => {
    await page.locator('.mode-switch button', { hasText: 'Lokal' }).click();
    await page.locator('.mode-switch.is-lokal').waitFor({ timeout: 10000 });
    await page.locator('#toasts .toast', { hasText: 'Lokal-Modus aktiv mit' }).waitFor();
    assert.equal((await mode()).trim(), 'Lokal');
    const options = await page.locator('select.model-select option').allInnerTexts();
    assert.ok(options.includes('Llama 3.2 3B') && options.includes('Qwen 3 8B'), options.join(', '));  // Anzeigenamen statt Kennungen
    await page.locator('.nav-item .nav-local').waitFor(); // Punkt an „Lokale KI“ in der Navigation
    assert.equal((await call('GET', '/auth/status')).features.lokal, true);
    await ask('Und jetzt bitte lokal: Was steht diese Woche an?', 2);
    await page.locator('.msg.assistant').last().locator('.node-badge').waitFor({ timeout: 10000 });
    await shot('561-chat-schalter-lokal');
  });

  await step('Zurück auf „API“ – auch ohne Seite neu zu laden', async () => {
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await page.locator('.mode-switch button', { hasText: 'API' }).click();
    await page.waitForFunction(() => !document.querySelector('.mode-switch').classList.contains('is-lokal'), null, { timeout: 10000 });
    await page.locator('#toasts .toast', { hasText: 'API-Modus aktiv' }).waitFor();
    assert.equal((await call('GET', '/auth/status')).features.lokal, false);
    const options = await page.locator('select.model-select option').allInnerTexts();
    assert.ok(!options.includes('llama3.2:3b'), options.join(', '));
    await page.locator('.nav-item .nav-local').waitFor({ state: 'detached' });
  });

  await step('Einstellungen → Sprache: Telegram-Sprachnachrichten auch im Lokal-Modus über die API', async () => {
    await call('POST', '/lokal/modus', { mode: 'lokal', model: '' });
    await page.goto(`${BASE}/#/einstellungen?tab=sprache`);
    const row = page.locator('label, .field', { hasText: 'Telegram-Sprachnachrichten auch im Lokal-Modus' }).first();
    await row.waitFor();
    await page.locator('.ok-line', { hasText: 'Telegram-Sprachnachrichten: Voxtral schreibt sie auch im Lokal-Modus' }).waitFor({ timeout: 10000 });
    await page.locator('.panel', { hasText: 'Mit Ægis sprechen' }).evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -20));
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('562-sprache-telegram-im-lokal-modus');
  });

  await step('Mitarbeitende sehen nur, dass lokal gerechnet wird – umschalten dürfen Administratoren', async () => {
    const other = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    const login = await other.request.post(`${BASE}/api/auth/login`, { data: { email: EMPLOYEE.email, password: EMPLOYEE.password }, headers: { Origin: BASE } });
    assert.equal(login.status(), 200, await login.text());
    const employee = await other.newPage();
    await employee.goto(`${BASE}/#/chat`);
    await employee.getByLabel('Nachricht').waitFor();
    await employee.locator('.local-pill:visible').waitFor();
    assert.equal(await employee.locator('.mode-switch').count(), 0);
    await shot('563-chat-mitarbeiter-plakette', employee);
    await other.close();
  });

  await step('iPhone: Schalter passt in den Chatkopf', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.equal(login.status(), 200);
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/chat`);
    await mobile.locator('.mode-switch.is-lokal').waitFor();
    const box = await mobile.locator('.mode-switch').boundingBox();
    assert.ok(box && box.x + box.width <= 393, `Schalter ragt hinaus: ${JSON.stringify(box)}`);
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '564-handy-chat-schalter.png'), animations: 'disabled' });
    const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `Seite ist ${overflow}px zu breit`);
    await phone.close();
  });

  await step('Keine Fehler in der Konsole', async () => {
    assert.deepEqual(errors, []);
  });
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
