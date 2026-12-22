// Oberflächentest „Updates heilen sich selbst“ (0.70.0): Auf dem PC scheiterte der Bau des neuen Stands zweimal.
// Einstellungen → Updates zeigt, wann Ægis es von selbst noch einmal versucht, und ob Updates ohne Nachfrage
// (geplante Aufgabe des Installers) und bei geschlossener App eingerichtet sind. Pi und PC startet
// e2e/serve_geraete_update.py (AEGIS_E2E_SZENARIO=windows-selbstheilung).
// Aufruf:  node e2e/selbstheilung.mjs      (Screenshots nach docs/screenshots/900-…902-…)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8873';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-selbstheilung-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let serverLog = '';
let piUrl = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_geraete_update.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'pc'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_BACKGROUND: '0', AEGIS_E2E_SZENARIO: 'windows-selbstheilung' },
});
server.stdout.on('data', (d) => {
  serverLog += d;
  const match = String(d).match(/"pi": "([^"]+)"/);
  if (match) piUrl = match[1];
});
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 200; i += 1) {
    try { if (piUrl && (await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

async function login(page) {
  await page.goto(BASE);
  await page.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
  await page.getByLabel('Passwort').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Anmelden' }).click();
  await page.locator('.composer, textarea').first().waitFor();
}

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const errors = [];

  const context = await browser.newContext({ viewport: { width: 1480, height: 1100 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  page.on('pageerror', (error) => errors.push(error.message));
  await login(page);

  await step('PC: gescheiterter Stand – Ægis versucht es von selbst noch einmal', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=updates`);
    const panel = page.locator('.device-update');
    await panel.waitFor();
    await panel.getByText('Updates auf diesem PC').waitFor();
    await panel.locator('.form-error').getByText(/versucht es von selbst noch einmal, um \d\d:\d\d Uhr \(Versuch 3\)/).waitFor();
    await panel.getByRole('button', { name: 'Noch einmal versuchen' }).waitFor();
    await page.waitForTimeout(400);
    await panel.screenshot({ path: join(SHOTS, '900-pc-update-wiederholt-sich-selbst.png') });
  });

  await step('PC: Updates ohne Nachfrage und bei geschlossener App', async () => {
    const guards = page.locator('.device-update .update-guards');
    await guards.locator('li.ok').getByText(/Updates ohne Nachfrage: eingerichtet/).waitFor();
    await guards.locator('li.warn').getByText(/Auch bei geschlossener App: noch nicht eingerichtet/).waitFor();
    await guards.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, '901-pc-updates-ohne-nachfrage.png') });
  });

  await step('Handy: derselbe Bereich', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(error.message));
    await mobile.goto(BASE);
    await mobile.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
    await mobile.getByLabel('Passwort').fill(ADMIN.password);
    await mobile.getByRole('button', { name: 'Anmelden' }).click();
    await mobile.locator('.composer, textarea').first().waitFor();
    await mobile.goto(`${BASE}/#/einstellungen?tab=updates`);
    await mobile.locator('.device-update .update-guards').waitFor();
    await mobile.locator('.device-update .form-error').scrollIntoViewIfNeeded();
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '902-handy-update-selbstheilung.png') });
    await phone.close();
  });

  if (errors.length) throw new Error(`Fehler in der Seite: ${errors.join(' | ')}`);
  console.log(`\nSelbstheilung: ${passed} Abläufe bestanden`);
} finally {
  await browser?.close();
  server.kill();
}
