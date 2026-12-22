// Oberflächentest „Datensätze und Modelle auf allen Rechnern“ (0.68.0, 2026-12-08): Das KI-Gehirn zeigt OSINT als
// eigenen Bereich (alle 9.000 Beispiele) und ob die trainierten Modelle auf diesem Rechner aktuell sind; Lokale KI sagt,
// welches Training gerade vom Pi kommt und welches dort bereitliegt.
//   node e2e/trainingspakete.mjs        → Screenshots 890–893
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
const PORT = process.env.AEGIS_E2E_PORT || '8893';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-trainingspakete-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_trainingspakete.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };

  console.log('Ægis Datensätze und Modelle auf allen Rechnern');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('POST', '/e2e/trainingspakete');

  await step('KI-Gehirn: OSINT mit allen 9.000 Beispielen und Stand dieses Rechners', async () => {
    const data = (await call('GET', '/start/daten?w=ki_gehirn')).ki_gehirn;
    const osint = data.areas.find((a) => a.key === 'osint');
    assert.equal(osint.label, 'OSINT & Recherche');
    assert.equal(osint.examples, 9000);
    assert.equal(data.devices.total, 2);
    await page.goto(`${BASE}/#/start`);
    const brain = page.locator('.sg-item[data-widget="ki_gehirn"]');
    await brain.locator('canvas.w3d-canvas').waitFor();
    await brain.locator('.w3d-sync').waitFor();
    assert.match(await brain.locator('.w3d-sync').innerText(), /0 von 2 Modellen hier aktuell · Vera OSINT kommt gerade \(42 %\)/);
    const keys = await brain.locator('.w3d-keys').innerText();
    assert.match(keys, /OSINT & Recherche/);
    assert.match(await brain.locator('.w3d-keys span', { hasText: 'OSINT' }).getAttribute('title'), /OSINT: Zusammenhänge erkennen \(9\.000\)/);
    await page.mouse.move(5, 5);
    await page.waitForTimeout(900);
    await page.screenshot({ path: join(SHOTS, '890-startseite-ki-gehirn-osint.png'), animations: 'disabled' });
    await brain.screenshot({ path: join(SHOTS, '891-ai-brain-osint-and-computers.png') });
  });

  await step('Lokale KI: Vera kommt gerade vom Pi, Kai liegt dort bereit', async () => {
    await page.goto(`${BASE}/#/lokal`);
    const mirror = page.locator('.lk-mirror');
    await mirror.waitFor();
    await page.waitForFunction(() => /liegt auf dem Pi bereit/.test(document.querySelector('.lk-mirror')?.innerText || ''), null, { timeout: 15000 });
    const text = await mirror.innerText();
    assert.match(text, /wird gerade übernommen … 42 % \(vom Pi\)/);
    assert.match(text, /liegt auf dem Pi bereit – kommt im Hintergrund hierher/);
    assert.doesNotMatch(text, /DoRA und Voll-Training bleiben/);
    await mirror.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -16));
    await page.mouse.move(5, 5);
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '892-local-trainings-from-pi.png'), animations: 'disabled' });
  });

  await step('Handy: KI-Gehirn mit OSINT', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const tab = await phone.newPage();
    await tab.goto(`${BASE}/#/start`);
    const brain = tab.locator('.sg-item[data-widget="ki_gehirn"]');
    await brain.locator('canvas').waitFor();
    await brain.scrollIntoViewIfNeeded();
    await tab.waitForTimeout(900);
    await tab.screenshot({ path: join(SHOTS, '893-handy-ki-gehirn-osint.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden – Screenshots in docs/screenshots/890–893`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
