// Oberflächentest „Alle Geräte gleich“ (0.61.0, 2026-12-01): Lokale KI zeigt, was andere Geräte haben und hier
// fehlt, holt es auf Knopfdruck oder im Hintergrund; Verbrauch & Kosten rechnet der Pi für alle Geräte.
//   node e2e/angleichen.mjs        → Screenshots 830–835
//
// Pi, Mac und PC sind echte Ægis-Instanzen über HTTP, Ollama und Hardware nachgestellt (e2e/serve_angleichen.py).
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
const PORT = process.env.AEGIS_E2E_PORT || '8873';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-angleichen-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_angleichen.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
    AEGIS_BACKGROUND: '0', AEGIS_PULL_DELAY: '0.3' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 200; i += 1) {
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
    const response = await context.request.fetch(`${BASE}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
  const mirror = () => page.locator('.lk-mirror');
  const mirrorRow = (text) => mirror().locator('.lk-mirror-row', { has: page.locator('.lk-mirror-name strong', { hasText: new RegExp(`^${text}$`) }) });
  const toMirror = async () => {
    await mirror().evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -16));
  };

  console.log('Ægis Alle Geräte gleich');
  await call('POST', '/api/auth/setup', ADMIN);
  await call('PUT', '/api/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  // Mac meldet sich beim Pi, bis er den PC im Verbund sieht
  for (let i = 0; i < 60; i += 1) {
    const state = await call('GET', '/e2e/angleichen');
    if (state.mac_sees.includes('ROBINS PC')) break;
    await new Promise((r) => setTimeout(r, 300));
  }

  await step('Lokale KI zeigt, was der PC hat und hier fehlt', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await mirror().waitFor();
    await mirrorRow('Kai').waitFor();
    const text = await mirror().innerText();
    assert.match(text, /Auf allen Geräten gleich/);
    assert.match(await mirrorRow('Qwen 3 14B').innerText(), /auf ROBINS PC/);
    assert.match(await mirrorRow('Kai').innerText(), /Exemplar aus qwen3:14b/);
    assert.match(await mirrorRow('Vera').innerText(), /Trainiert mit Vera – OSINT-Recherche/);
    assert.match(await mirrorRow('Llama 3.3 70B').innerText(), /Passt nicht/);
    assert.equal(await mirrorRow('Llama 3.3 70B').getByRole('button').count(), 0);
    assert.ok(await mirror().getByRole('button', { name: 'Nur anbieten' }).evaluate((b) => b.classList.contains('active')));
    await quiet();
    await toMirror();
    await shot('830-lokal-angleichen-angebot');
  });

  await step('„Holen“: Exemplar Kai entsteht aus dem Basismodell', async () => {
    await mirrorRow('Kai').getByRole('button', { name: 'Holen' }).click();
    await page.locator('.lk-inst', { has: page.locator('.lk-inst-name strong', { hasText: /^Kai$/ }) }).waitFor({ timeout: 20000 });
    await page.waitForFunction(() => ![...document.querySelectorAll('.lk-mirror-name strong')].some((el) => el.textContent === 'Kai'), null, { timeout: 20000 });
    await quiet();
    await toMirror();
    await shot('831-lokal-angleichen-kai-geholt');
  });

  await step('Im Hintergrund: Qwen 3 14B kommt von selbst, 70B bleibt Angebot', async () => {
    await mirror().getByRole('button', { name: 'Im Hintergrund' }).click();
    await quiet();
    for (let i = 0; i < 60; i += 1) {
      const state = await call('GET', '/e2e/angleichen?tick=1');
      if (state.mac_models.includes('qwen3:14b')) break;
      await new Promise((r) => setTimeout(r, 300));
    }
    await page.goto(`${BASE}/#/lokal`);
    await mirror().waitFor();
    await page.waitForFunction(() => ![...document.querySelectorAll('.lk-mirror-name strong')].some((el) => el.textContent === 'Qwen 3 14B'), null, { timeout: 20000 });
    assert.match(await mirror().innerText(), /Ægis holt das nacheinander im Hintergrund/);
    assert.ok(await mirrorRow('Llama 3.3 70B').isVisible());
    await quiet();
    await toMirror();
    await shot('832-lokal-angleichen-hintergrund');
  });

  await step('Verbrauch & Kosten: vom Pi gerechnet, Mac-Zeilen mit drin', async () => {
    await call('GET', '/e2e/angleichen');
    await page.goto(`${BASE}/#/verbrauch`);
    await page.locator('.vb-source').waitFor();
    assert.match(await page.locator('.vb-source').innerText(), /Vom Pi gerechnet/);
    const data = await call('GET', '/api/verbrauch');
    assert.equal(data.source, 'pi');
    assert.equal(data.devices.length, 2);  // Pi (Telegram) und Mac (Chat, noch nicht abgeglichen)
    await page.waitForTimeout(600);
    await shot('833-verbrauch-vom-pi-gerechnet');
  });

  await step('Startseite: dieselben Kosten', async () => {
    const data = await call('GET', '/api/start/daten?w=kosten_verlauf');
    const page2 = await call('GET', '/api/verbrauch');
    assert.equal(Math.round(data.kosten_verlauf.total_eur * 100), Math.round(page2.total_eur * 100));
  });

  await step('Handy: was fehlt, auf einen Blick', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/lokal`);
    await mobile.locator('.lk-mirror').waitFor();
    await mobile.locator('.lk-mirror').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await mobile.evaluate(() => window.scrollBy(0, -12));
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '834-handy-angleichen.png'), animations: 'disabled' });
    await mobile.goto(`${BASE}/#/verbrauch`);
    await mobile.locator('.vb-source').waitFor();
    await mobile.waitForTimeout(500);
    await mobile.screenshot({ path: join(SHOTS, '835-handy-verbrauch-vom-pi.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden – Screenshots in docs/screenshots/830–835`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
