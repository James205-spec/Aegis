// Oberflächentest „Rechner-Verbund“ (seit 0.43.0): Pi, Mac und Windows-PC.
// Der Mac sieht den PC über den Pi, wählt ihn fest – und der ganze Chat läuft auf dem PC, zurück kommt die Antwort.
//   node e2e/verbund.mjs
//
// Pi und PC laufen als eigene Ægis (e2e/serve_verbund.py), Ollama ist nachgestellt.
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8849';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-verbund-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_verbund.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', AEGIS_BACKGROUND: '0' },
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
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); console.error(serverLog.slice(-3000)); throw error; }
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
  const shot = async (name) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });

  console.log('Ægis Rechner-Verbund');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  let info;
  for (let i = 0; i < 80; i += 1) {
    info = await call('GET', '/e2e/verbund');
    if (info.mac_sees.includes('ROBINS PC')) break;
    await new Promise((r) => setTimeout(r, 250));
  }

  await step('Der Mac sieht den PC über den Pi – mit Grafikkarte und Modellen', async () => {
    assert.ok(info.mac_sees.includes('ROBINS PC'), JSON.stringify(info));
    await page.goto(`${BASE}/#/lokal`);
    const card = page.locator('.lk-node', { hasText: 'ROBINS PC' });
    await card.waitFor({ timeout: 20000 });
    assert.match(await card.innerText(), /über den Pi verbunden[\s\S]*RTX 4090/);
    assert.match(await page.locator('.lk-run').innerText(), /Dieser Mac[\s\S]*ROBINS PC/);
  });

  await step('PC fest wählen: der ganze Chat läuft dort', async () => {
    await page.locator('.lk-run-node', { hasText: 'ROBINS PC' }).click();
    const card = page.locator('.lk-node', { hasText: 'ROBINS PC' });
    await card.locator('.lk-node-chosen', { hasText: 'Ganzer Chat' }).waitFor();
    await quiet();
    await page.locator('.lk-select').selectOption('qwen3:14b');
    await page.getByRole('button', { name: 'Lokal-Modus einschalten' }).click();
    await page.locator('.lk-hero.is-local').waitFor();
    await quiet();
    await shot('321-group-mac-sees-pc');
  });

  await step('Chat am Mac: „Rechnet auf ROBINS PC“, Antwort mit „auf ROBINS PC“', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await page.getByLabel('Nachricht').fill('Fasse mir bitte die wichtigsten Punkte aus dem Handbuch zusammen.');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.thinking', { hasText: 'Rechnet auf ROBINS PC' }).waitFor({ timeout: 15000 });
    await shot('322-group-chat-runs-on-pc');
    await page.waitForFunction(() => document.querySelectorAll('.msg.assistant').length >= 1 && !document.querySelector('.msg.assistant.live'), null, { timeout: 30000 });
    const badge = page.locator('.msg.assistant .node-badge').first();
    await badge.waitFor({ timeout: 15000 });
    assert.match(await badge.innerText(), /auf ROBINS PC/);
    await shot('323-group-answer-from-pc');
    const after = await call('GET', '/e2e/verbund');
    assert.ok(after.pc_chats >= 1 && after.mac_chats === 0, JSON.stringify(after));  // gerechnet hat nur der PC
    assert.equal(after.pc_messages, 0);  // gespeichert wird am Mac
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
  console.log(`${passed} Schritte bestanden.`);
} finally {
  await browser?.close();
  server.kill();
}
