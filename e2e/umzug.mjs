// Oberflächentest „Auf den Raspberry Pi umziehen“: zwei echte Ægis-Server – einer spielt die Mac-App, einer den
// frisch installierten Pi mit Übernahme-Code. Der Umzug läuft komplett über die Oberfläche und HTTP.
// Aufruf:  node e2e/umzug.mjs        (Screenshots nach docs/screenshots/80-…83-…)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const MAC_PORT = process.env.AEGIS_E2E_PORT || '8795';
const PI_PORT = String(Number(MAC_PORT) + 1);
const MAC = `http://127.0.0.1:${MAC_PORT}`;
const PI = `http://127.0.0.1:${PI_PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-umzug-'));
const docs = join(work, 'docs');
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

execFileSync(PYTHON, [join(ROOT, 'e2e/make_docs.py'), docs]);
const piData = join(work, 'pi');
// Wie der Installer am Ende: Übernahme-Code anlegen (python -m aegis.migration code)
const CODE = execFileSync(PYTHON, ['-m', 'aegis.migration', 'code'], { cwd: ROOT, env: { ...process.env, AEGIS_DATA_DIR: piData } }).toString().trim();
assert.match(CODE, /^[A-Z2-9]{4}(-[A-Z2-9]{4}){4}$/);
const mac = start('mac', MAC_PORT, join(work, 'mac'));
const pi = start('pi', PI_PORT, piData);

let browser;
try {
  await Promise.all([waitFor(MAC, 'mac'), waitFor(PI, 'pi')]);
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  // Die Mac-App stellt ihrer Seite diese Brücke bereit (desktop/macos, „Mit Ægis-Server verbinden“)
  await context.addInitScript(() => {
    window.aegisDesktop = { version: '0.4.0', server: '', setBadge() {}, checkForUpdates() {}, setServer: (url) => { window.__aegisServer = url; } };
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));

  await step('„Mac“ mit Konto, Wissen und Einstellungen vorbereiten', async () => {
    const api = context.request;
    assert.equal((await api.post(`${MAC}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${MAC}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', mistral_api_key: 'sk-e2e-umzug' } });
    for (const user of [
      { name: 'Max Brandt', email: 'max@nordlicht.example', password: 'Nordlicht-Max-2026', role: 'mitarbeiter' },
      { name: 'Lea Winter', email: 'lea@nordlicht.example', password: 'Nordlicht-Lea-2026', role: 'manager' },
    ]) assert.equal((await api.post(`${MAC}/api/users`, { data: user })).status(), 200);
    const kb = await (await api.post(`${MAC}/api/kb`, { data: { name: 'Personal & Richtlinien', description: 'Handbuch und Reisekosten' } })).json();
    const upload = await api.post(`${MAC}/api/kb/${kb.id}/documents`, {
      multipart: {
        files: { name: 'Mitarbeiterhandbuch.pdf', mimeType: 'application/pdf', buffer: readFileSync(join(docs, 'Mitarbeiterhandbuch.pdf')) },
      },
    });
    assert.equal(upload.status(), 200, await upload.text());
    for (let i = 0; i < 100; i += 1) {
      const list = await (await api.get(`${MAC}/api/kb`)).json();
      if (list.every((k) => k.pending === 0)) break;
      await new Promise((r) => setTimeout(r, 150));
    }
    await api.post(`${MAC}/api/todos`, { data: { title: 'Pi im Serverschrank anschließen', priority: 'hoch' } });
  });

  await step('Einstellungen → Server zeigt, was umzieht', async () => {
    await page.goto(`${MAC}/#/einstellungen?tab=server`);
    await page.getByRole('heading', { name: 'Auf den Raspberry Pi umziehen' }).waitFor();
    const facts = page.locator('.umzug-facts');
    await assert.doesNotReject(facts.getByText('Wissensdatenbanken').waitFor());
    assert.equal(await facts.locator('dd').nth(0).textContent(), '3');
    assert.equal(await facts.locator('dd').nth(1).textContent(), '1');
  });

  await step('Falscher Code wird verständlich abgelehnt', async () => {
    await page.getByLabel('Adresse des Servers').fill(PI);
    await page.getByLabel('Übernahme-Code').fill('ABCD-EFGH-JKLM-NPQR-STUV');
    await page.getByRole('button', { name: 'Daten übertragen' }).click();
    await page.locator('.umzug-status .form-error').getByText('passt nicht').waitFor({ timeout: 20000 });
  });

  await step('Umzug mit dem Code vom Installer (ohne Abgleich – den zeigt e2e/abgleich.mjs)', async () => {
    await page.getByLabel('Übernahme-Code').fill(CODE.toLowerCase());
    await page.getByLabel('Danach weiter abgleichen').uncheck();
    await page.screenshot({ path: join(SHOTS, '80-server-umzug.png') });
    await page.getByRole('button', { name: 'Daten übertragen' }).click();
    await page.locator('.umzug-done').waitFor({ timeout: 30000 });
    await page.getByText('Alle Daten sind auf Nordlicht GmbH.').waitFor();
    await page.locator('.umzug-done').scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, '81-server-umzug-fertig.png') });
  });

  await step('Mac-App lässt sich direkt mit dem Pi verbinden', async () => {
    await page.getByRole('button', { name: 'Mac-App jetzt mit dem Server verbinden' }).click();
    assert.equal(await page.evaluate(() => window.__aegisServer), PI);
  });

  await step('Auf dem Pi: Anmelden mit dem bisherigen Passwort, alles ist da', async () => {
    const info = await (await fetch(`${PI}/api/server-info`)).json();
    assert.equal(info.setup_required, false);
    assert.equal(info.uebernahme_bereit, false);
    const piContext = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    const piPage = await piContext.newPage();
    piPage.on('pageerror', (error) => errors.push(error.message));
    await piPage.goto(PI);
    await piPage.getByLabel('E-Mail-Adresse').fill('max@nordlicht.example');
    await piPage.getByLabel('Passwort').fill('Nordlicht-Max-2026');
    await piPage.getByRole('button', { name: 'Anmelden' }).click();
    await piPage.goto(`${PI}/#/wissen`);
    await piPage.getByText('Personal & Richtlinien').first().waitFor();
    await piPage.screenshot({ path: join(SHOTS, '82-pi-nach-umzug.png') });
    await piContext.close();
  });

  await step('Auf dem iPhone: dieselben Daten vom Pi', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const phonePage = await phone.newPage();
    await phonePage.goto(PI);
    await phonePage.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
    await phonePage.getByLabel('Passwort').fill(ADMIN.password);
    await phonePage.getByRole('button', { name: 'Anmelden' }).click();
    await phonePage.goto(`${PI}/#/aufgaben`);
    await phonePage.getByText('Pi im Serverschrank anschließen').first().waitFor();
    await phonePage.screenshot({ path: join(SHOTS, '83-phone-pi.png') });
    await phone.close();
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error('--- Mac ---\n', logs.mac.slice(-3000), '\n--- Pi ---\n', logs.pi.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  mac.kill();
  pi.kill();
  rmSync(work, { recursive: true, force: true });
}
