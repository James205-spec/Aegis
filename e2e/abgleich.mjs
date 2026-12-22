// Oberflächentest „Mac rechnet selbst, Pi für das iPhone“: zwei echte Ægis-Server – einer spielt die Mac-App, einer
// den Pi. Umzug mit Kopplung, danach gleichen beide im Hintergrund ab (ohne Knopfdruck), auch API-Keys.
// Aufruf:  node e2e/abgleich.mjs        (Screenshots nach docs/screenshots/120-…125-…)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const MAC_PORT = process.env.AEGIS_E2E_PORT || '8797';
const PI_PORT = String(Number(MAC_PORT) + 1);
const MAC = `http://127.0.0.1:${MAC_PORT}`;
const PI = `http://127.0.0.1:${PI_PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-abgleich-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Ada Lorenz', email: 'ada@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

const logs = {};
function start(name, port, dataDir) {
  const proc = spawn(PYTHON, ['-m', 'aegis'], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, AEGIS_DATA_DIR: dataDir, AEGIS_PORT: port, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0' },
  });
  logs[name] = '';
  proc.stdout.on('data', (d) => { logs[name] += d; });
  proc.stderr.on('data', (d) => { logs[name] += d; });
  return proc;
}
async function waitFor(base, name) {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${base}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`${name} startet nicht:\n${logs[name]}`);
}
async function until(check, what, timeout = 40000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (await check()) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`Zeitüberschreitung: ${what}`);
}

const piData = join(work, 'pi');
const CODE = execFileSync(PYTHON, ['-m', 'aegis.migration', 'code'], { cwd: ROOT, env: { ...process.env, AEGIS_DATA_DIR: piData } }).toString().trim();
const mac = start('mac', MAC_PORT, join(work, 'mac'));
const pi = start('pi', PI_PORT, piData);

let browser;
try {
  await Promise.all([waitFor(MAC, 'mac'), waitFor(PI, 'pi')]);
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  await context.addInitScript(() => {
    window.aegisDesktop = { version: '0.15.0', server: '', setBadge() {}, checkForUpdates() {}, setServer: (url) => { window.__aegisServer = url; } };
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
  const phonePage = await phone.newPage();
  phonePage.on('pageerror', (error) => errors.push(error.message));

  await step('„Mac“ mit Konto, Einstellungen und Aufgaben vorbereiten', async () => {
    assert.equal((await api.post(`${MAC}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${MAC}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', mistral_api_key: 'sk-e2e-vom-mac' } });
    await api.post(`${MAC}/api/todos`, { data: { title: 'Angebot Müller schreiben', priority: 'hoch' } });
  });

  await step('Umzug mit „Danach weiter abgleichen“', async () => {
    await page.goto(`${MAC}/#/einstellungen?tab=server`);
    await page.getByRole('heading', { name: 'Auf den Raspberry Pi umziehen' }).waitFor();
    await page.getByLabel('Adresse des Servers').fill(PI);
    await page.getByLabel('Übernahme-Code').fill(CODE);
    assert.equal(await page.getByLabel('Danach weiter abgleichen').isChecked(), true);
    await page.locator('.check-row').scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, '120-move-with-sync.png') });
    await page.getByRole('button', { name: 'Daten übertragen' }).click();
    await page.getByText('Abgleich eingerichtet:').waitFor({ timeout: 30000 });
    await page.locator('.umzug-done').scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, '121-move-sync-set-up.png') });
  });

  await step('Mac zeigt den Abgleich-Status', async () => {
    await page.getByRole('button', { name: 'Abgleich ansehen' }).click();
    await page.getByRole('heading', { name: 'Abgleich mit Nordlicht GmbH' }).waitFor();
    await page.getByText('Diese Mac-App rechnet selbst').waitFor();
    await page.getByRole('button', { name: 'Jetzt abgleichen' }).click();
    await page.getByText('Alles abgeglichen').waitFor({ timeout: 20000 });
  });

  await step('iPhone schreibt auf dem Pi – der Mac holt es von selbst', async () => {
    await phonePage.goto(PI);
    await phonePage.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
    await phonePage.getByLabel('Passwort').fill(ADMIN.password);
    await phonePage.getByRole('button', { name: 'Anmelden' }).click();
    await phonePage.goto(`${PI}/#/aufgaben`);
    await phonePage.getByText('Angebot Müller schreiben').first().waitFor();
    const created = await phone.request.post(`${PI}/api/todos`, { data: { title: 'Pi im Serverschrank anschließen' } });
    assert.equal(created.status(), 200);
    await until(async () => (await (await api.get(`${MAC}/api/todos`)).json()).some((t) => t.title === 'Pi im Serverschrank anschließen'),
      'Aufgabe vom iPhone kommt auf dem Mac an');
    await page.goto(`${MAC}/#/aufgaben`);
    await page.getByText('Pi im Serverschrank anschließen').first().waitFor();
    await page.waitForTimeout(700);  // Einblend-Animation abwarten
    await page.screenshot({ path: join(SHOTS, '122-mac-task-from-iphone.png') });
  });

  await step('Mac schreibt lokal – das iPhone sieht es über den Pi', async () => {
    await api.post(`${MAC}/api/todos`, { data: { title: 'Rechnung Nordwind prüfen', priority: 'hoch' } });
    await until(async () => (await (await phone.request.get(`${PI}/api/todos`)).json()).some((t) => t.title === 'Rechnung Nordwind prüfen'),
      'Aufgabe vom Mac kommt auf dem Pi an');
    await phonePage.reload();
    await phonePage.getByText('Rechnung Nordwind prüfen').first().waitFor();
    await phonePage.waitForTimeout(700);  // Einblend-Animation abwarten
    await phonePage.screenshot({ path: join(SHOTS, '123-iphone-task-from-mac.png') });
  });

  await step('API-Key auf dem Pi geändert – gilt auch auf dem Mac', async () => {
    assert.equal((await phone.request.put(`${PI}/api/settings`, { data: { mistral_api_key: 'sk-e2e-vom-pi', temperature: '0.5' } })).status(), 200);
    await until(async () => {
      const settings = await (await api.get(`${MAC}/api/settings`)).json();
      const all = JSON.stringify(settings);
      return all.includes('0.5');
    }, 'Einstellung vom Pi kommt auf dem Mac an');
    await page.goto(`${MAC}/#/einstellungen?tab=server`);
    await page.getByRole('heading', { name: 'Abgleich mit Nordlicht GmbH' }).waitFor();
    await page.getByText('Alles abgeglichen').waitFor({ timeout: 20000 });
    await page.waitForTimeout(700);  // Einblend-Animation abwarten
    await page.screenshot({ path: join(SHOTS, '124-mac-sync-status.png') });
  });

  await step('Auf dem Pi: gekoppelte Mac-App in den Einstellungen', async () => {
    await phonePage.goto(`${PI}/#/einstellungen?tab=server`);
    await phonePage.getByRole('heading', { name: 'Gekoppelte Mac-Apps' }).waitFor();
    await phonePage.getByText('Zuletzt abgeglichen').first().waitFor();
    await phonePage.waitForTimeout(700);  // Einblend-Animation abwarten
    await phonePage.screenshot({ path: join(SHOTS, '125-pi-paired-devices.png') });
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error('--- Mac ---\n', logs.mac.slice(-4000), '\n--- Pi ---\n', logs.pi.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  mac.kill();
  pi.kill();
  rmSync(work, { recursive: true, force: true });
}
