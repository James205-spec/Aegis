// Oberflächentest „KI-Rechner“: Windows-PC als Ægis KI-Rechner koppeln, Statusseite am PC, Rechner wählen
// (fest, automatisch, verteilen), Ersatzrechner, Chat zeigt den Rechner, iPhone-Ansicht.
//   node e2e/ki-rechner.mjs
//
// Der KI-Rechner läuft echt (aegis/rechner), Ollama auf PC und Mac ist nachgestellt (e2e/serve_rechner.py).
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8847';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ki-rechner-'));
const INFO = join(work, 'rechner.json');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_rechner.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', AEGIS_BACKGROUND: '0', AEGIS_RECHNER_INFO: INFO, AEGIS_RECHNER_PORT: process.env.AEGIS_RECHNER_PORT || '11435' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok && existsSync(INFO)) return; } catch { /* noch nicht bereit */ }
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
  const pc = JSON.parse(readFileSync(INFO, 'utf8'));
  const PC = `http://127.0.0.1:${pc.port}`;
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name, target = page, full = false) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', fullPage: full });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });

  console.log('Ægis KI-Rechner');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });

  await step('Statusseite am PC: Kopplungscode, Adresse, Ollama, Hardware', async () => {
    const pcPage = await context.newPage();
    await pcPage.goto(`${PC}/`);
    await pcPage.locator('#code').waitFor();
    assert.equal(await pcPage.locator('#code').innerText(), pc.code);
    assert.match(await pcPage.locator('#hw').innerText(), /RTX 4090[\s\S]*24 GB/);
    assert.match(await pcPage.locator('#pill').innerText(), /Bereit für Ægis/);
    assert.match(await pcPage.locator('#models').innerText(), /qwen3:32b/);
    await pcPage.mouse.move(5, 5);
    await pcPage.screenshot({ path: join(SHOTS, '270-ai-computer-status-page.png'), animations: 'disabled' });
    // Aus dem Netz (fremder Host-Name) gibt es die Statusseite nicht
    const foreign = await context.request.get(`${PC}/status`, { headers: { Host: `ki-pc.local:${pc.port}` } });
    assert.equal(foreign.status(), 404);
    await pcPage.close();
  });

  await step('In Ægis: Rechner hinzufügen → Ægis KI-Rechner', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.locator('.lk-node', { hasText: 'Dieser Mac' }).waitFor();
    await page.locator('.lk-add').click();
    await page.locator('.lk-add-option.recommended').waitFor();
    await shot('271-ai-computer-add');
    await page.locator('.lk-add-option.recommended').click();
    await page.getByLabel('Adresse').fill(`127.0.0.1:${pc.port}`);
    await page.getByLabel('Kopplungscode').fill('AAAA-AAAA');
    await page.getByRole('button', { name: 'Koppeln' }).click();
    await page.locator('#toasts .toast', { hasText: 'stimmt nicht' }).waitFor();
    await quiet();
    await page.getByLabel('Kopplungscode').fill(pc.code.toLowerCase());
    await page.getByLabel('Name', { exact: true }).fill('KI-PC Büro');
    await shot('272-ai-computer-pair');
    await page.getByRole('button', { name: 'Koppeln' }).click();
    await page.locator('.lk-paired', { hasText: 'KI-PC Büro ist gekoppelt' }).waitFor({ timeout: 15000 });
    assert.match(await page.locator('.lk-paired').innerText(), /RTX 4090/);
    await shot('273-ai-computer-paired');
    await page.locator('.overlay .icon-btn').click();
  });

  await step('Rechner & Modelle: KI-PC mit Grafikkarte, Modelle beider Rechner, „Rechnet auf“', async () => {
    const card = page.locator('.lk-node', { hasText: 'KI-PC Büro' });
    await card.waitFor();
    assert.match(await card.innerText(), /Ægis KI-Rechner[\s\S]*RTX 4090/);
    await page.locator('.lk-run').waitFor();
    assert.match(await page.locator('.lk-run').innerText(), /Automatisch[\s\S]*Verteilen[\s\S]*Dieser Mac[\s\S]*KI-PC Büro/);
    assert.match(await page.locator('.lk-installed:not(.embed-card)').innerText(), /qwen3:32b/);
    await quiet();
    await shot('274-ki-rechner-rechner-und-modelle');
  });

  await step('Fest auf dem KI-PC rechnen: Modell vom PC wählen, Lokal-Modus', async () => {
    await page.locator('.lk-run-node', { hasText: 'KI-PC Büro' }).click();
    await page.locator('.lk-node.lk-node, .lk-node').filter({ hasText: 'KI-PC Büro' }).locator('.lk-node-chosen').waitFor();
    await quiet();
    await page.locator('.lk-select').selectOption('qwen3:32b');
    await page.getByRole('button', { name: 'Lokal-Modus einschalten' }).click();
    await page.locator('.lk-hero.is-local').waitFor();
    await page.waitForFunction(() => /läuft auf KI-PC Büro/.test(document.querySelector('.lk-hero')?.innerText || ''));
    await quiet();
    await shot('275-ai-computer-runs-on-pc');
  });

  await step('Chat: Antwort kommt vom KI-PC – sichtbar unter der Antwort', async () => {
    await call('POST', '/e2e/rechner', { pc_delay: 0.3 });
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await page.getByLabel('Nachricht').fill('Fasse mir bitte den Stand meiner Aufgaben zusammen.');
    await page.getByLabel('Nachricht').press('Enter');
    await page.waitForFunction(() => document.querySelectorAll('.msg.assistant').length >= 1 && !document.querySelector('.msg.assistant.live'), null, { timeout: 30000 });
    const badge = page.locator('.msg.assistant .node-badge').first();
    await badge.waitFor({ timeout: 15000 });
    assert.match(await badge.innerText(), /KI-PC Büro/);
    await shot('276-chat-answer-from-ai-computer');
  });

  await step('Verteilen: PC rechnet gerade – die nächste Anfrage geht an den Mac', async () => {
    await call('POST', '/lokal/modell', { model: 'qwen3:8b', node: 'verteilen' });
    await call('POST', '/e2e/rechner', { busy: 1 });
    await page.goto(`${BASE}/#/lokal`);
    await page.locator('.lk-run-pick button.active', { hasText: 'Verteilen' }).waitFor();
    await page.waitForFunction(() => /verteilt qwen3:8b auf/.test(document.querySelector('.lk-run')?.innerText || ''));
    await page.waitForFunction(() => /läuft auf Dieser Mac/.test(document.querySelector('.lk-hero')?.innerText || ''));
    await page.locator('.lk-node', { hasText: 'KI-PC Büro' }).locator('.lk-node-busy').waitFor();
    await quiet();
    await shot('277-ai-computer-distribute');
    await call('POST', '/e2e/rechner', { busy: 0 });
  });

  await step('iPhone: Rechner wählen auch unterwegs', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.ok(login.ok());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/lokal`);
    await mobile.locator('.lk-run').waitFor();
    await mobile.locator('.lk-run').scrollIntoViewIfNeeded();
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '278-handy-ki-rechner.png'), animations: 'disabled' });
    await phone.close();
  });

  await step('Statusseite am PC (hell): gekoppeltes Gerät, Code verbraucht', async () => {
    const light = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2, colorScheme: 'light', locale: 'de-DE' });
    const pcPage = await light.newPage();
    await pcPage.goto(`${PC}/`);
    await pcPage.locator('#clients', { hasText: 'Ægis (Mac)' }).waitFor();
    assert.match(await pcPage.locator('#pair').innerText(), /Kein Code aktiv/);
    await pcPage.screenshot({ path: join(SHOTS, '279-ai-computer-status-page-paired.png'), animations: 'disabled' });
    await light.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
  console.log(`${passed} Schritte bestanden.`);
} finally {
  await browser?.close();
  server.kill();
}
