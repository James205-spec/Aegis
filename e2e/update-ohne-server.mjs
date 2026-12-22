// UI flow "updates without a server": a Mac that was never paired sees a new version on GitHub, shows it under
// Settings → Updates without mentioning a Pi, and builds itself. Server: e2e/serve_geraete_update.py.
//   node e2e/update-ohne-server.mjs      (screenshots 1500–1502 in docs/screenshots)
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
const PORT = process.env.AEGIS_E2E_PORT || '8877';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-update-ohne-server-'));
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
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'mac'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_E2E_SZENARIO: 'ohne-server' },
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

async function login(page, base) {
  await page.goto(base);
  await page.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
  await page.getByLabel('Passwort').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Anmelden' }).click();
  await page.locator('.composer, textarea').first().waitFor();
}

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));

  await step('Banner: a new version on GitHub, no server involved', async () => {
    await login(page, BASE);
    const bar = page.locator('.device-update-bar');
    await bar.getByText(/Neuer Stand auf GitHub \(Stand 5e0c9a1\)/).waitFor({ timeout: 15000 });
    await bar.getByRole('link', { name: 'Details' }).click();
  });

  await step('Settings → Updates: GitHub instead of the Pi, everywhere', async () => {
    const panel = page.locator('.device-update');
    await panel.getByText('Neuer Stand auf GitHub', { exact: true }).waitFor();
    await panel.getByText('Stand auf GitHub', { exact: true }).waitFor();
    await panel.getByText(/braucht dafür keinen Server/).waitFor();
    const text = await page.locator('.update-panel, .update-flow').allInnerTexts();
    if (/\bPi\b/.test(text.join(' '))) throw new Error(`The page still talks about a Pi: ${text.join(' ')}`);
    if (await page.locator('.update-flow li').count() !== 2) throw new Error('The way of an update has two steps without a server');
    await panel.getByRole('button', { name: 'Jetzt nachsehen' }).click();
    await panel.getByRole('button', { name: 'Jetzt nachsehen' }).waitFor();
    await page.locator('.device-update-bar').evaluate((el) => el.remove()).catch(() => {});
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '1500-update-ohne-server.png') });
  });

  await step('"Update now" builds on the Mac itself', async () => {
    const panel = page.locator('.device-update');
    await panel.getByRole('button', { name: 'Jetzt aktualisieren' }).click();
    await panel.getByText('Baut gerade', { exact: true }).waitFor({ timeout: 15000 });
    await page.locator('.toast').first().waitFor({ state: 'detached', timeout: 9000 }).catch(() => {});
    await page.locator('.device-update-bar').evaluate((el) => el.remove()).catch(() => {});
    await page.screenshot({ path: join(SHOTS, '1501-update-ohne-server-baut.png') });
  });

  await step('Phone, English', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-US' });
    const small = await phone.newPage();
    await small.goto(BASE);
    await small.locator('input[type=email]').fill(ADMIN.email);
    await small.locator('input[type=password]').fill(ADMIN.password);
    await small.locator('button[type=submit]').click();
    await small.locator('.composer, textarea').first().waitFor();
    await small.goto(`${BASE}/#/einstellungen?tab=updates`);
    await small.locator('.device-update').getByText('Version on GitHub', { exact: true }).waitFor();
    const text = await small.locator('.device-update').innerText();
    if (/[äöüß]/.test(text)) throw new Error(`German left on the English page: ${text}`);
    await small.waitForTimeout(400);
    await small.screenshot({ path: join(SHOTS, '1502-handy-update-ohne-server.png') });
    await phone.close();
  });

  if (errors.length) throw new Error(`Fehler im Browser: ${errors.join('; ')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
