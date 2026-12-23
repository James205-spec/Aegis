// Oberflächentest „Pi aktualisiert sich selbst“: Einstellungen → Server & Abgleich zeigt den Stand der automatischen
// Updates, „Jetzt nach Updates suchen“ fordert eine Prüfung an (das Update selbst spielt hier ein kleines Skript, das
// wie deploy/selbst_update.py den Status schreibt), ein zurückgenommenes Update, der Chat und die gekoppelte Mac-App,
// die den Stand des Pi zeigt. Den echten Ablauf mit systemd prüft deploy/test-selbst-update.sh.
// Aufruf:  node e2e/selbst-update.mjs      (Screenshots nach docs/screenshots/310-…315-…)
import { spawn, execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, rmSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PI_PORT = process.env.AEGIS_E2E_PORT || '8811';
const MAC_PORT = String(Number(PI_PORT) + 1);
const PI = `http://127.0.0.1:${PI_PORT}`;
const MAC = `http://127.0.0.1:${MAC_PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-selbst-update-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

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
async function until(check, what, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (await check()) return;
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Zeitüberschreitung: ${what}`);
}

// --- Das „Update“: schreibt den Status so, wie deploy/selbst_update.py es tut --------------------------------------
const piData = join(work, 'pi');
const folder = join(piData, 'selbst-update');
mkdirSync(folder, { recursive: true });
const now = () => Date.now() / 1000;
const MIN = 60;
const history = [
  { am: now() - 26 * 3600, art: 'aktualisiert', text: '0.33.0 → 0.33.1' },
  { am: now() - 3 * 24 * 3600, art: 'zurueckgerollt', text: '0.32.1 gescheitert (Ægis antwortet nach dem Neustart nicht.) – zurück auf 0.32.0' },
  { am: now() - 3 * 24 * 3600 - 7200, art: 'aktualisiert', text: '0.31.0 → 0.32.0' },
];
function writeStatus(fields) {
  const status = {
    aktiv: true, zustand: 'aktuell', meldung: 'Ægis 0.36.0 ist auf dem neuesten Stand.', geprueft_am: now() - 4 * MIN,
    zweig: 'main', installiert: { commit: '8c41f2e', version: '0.36.0' },
    verfuegbar: { commit: '8c41f2e', version: '0.36.0', zeit: now() - 2 * 3600 },
    letztes_update: { am: now() - 2 * 3600 + 900, von: '0.35.0', auf: '0.36.0', commit: '8c41f2e' },
    fehlgeschlagen: null, wartet_seit: null, intervall_min: 15, naechste_pruefung: now() + 11 * MIN,
    verlauf: [{ am: now() - 2 * 3600 + 900, art: 'aktualisiert', text: '0.35.0 → 0.36.0' }, ...history],
    ...fields,
  };
  writeFileSync(join(folder, 'status.json'), JSON.stringify(status));
}
writeStatus({});

const CODE = execFileSync(PYTHON, ['-m', 'aegis.migration', 'code'], { cwd: ROOT, env: { ...process.env, AEGIS_DATA_DIR: piData } }).toString().trim();
const pi = start('pi', PI_PORT, piData);
const mac = start('mac', MAC_PORT, join(work, 'mac'));

let browser;
try {
  await Promise.all([waitFor(PI, 'pi'), waitFor(MAC, 'mac')]);
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));

  await step('„Mac“ mit Konto, Umzug auf den „Pi“ mit Abgleich', async () => {
    const api = context.request;
    assert.equal((await api.post(`${MAC}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${MAC}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    assert.equal((await api.post(`${MAC}/api/migration/push`, { data: { address: PI, code: CODE, sync: true } })).status(), 200);
    await until(async () => (await (await api.get(`${MAC}/api/migration/push`)).json()).state === 'fertig', 'Umzug fertig');
  });

  await page.goto(PI);
  await page.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
  await page.getByLabel('Passwort').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Anmelden' }).click();
  await page.locator('.composer, textarea').first().waitFor();

  await step('Pi: Einstellungen zeigen die automatischen Updates', async () => {
    await page.goto(`${PI}/#/einstellungen?tab=updates`);
    const panel = page.locator('.update-panel');
    await panel.getByRole('heading', { name: /Automatische Updates/ }).waitFor();
    await panel.getByText('Auf dem neuesten Stand', { exact: true }).waitFor();
    await panel.getByText('0.35.0 → 0.36.0').first().waitFor();
    await panel.getByText(/0\.32\.1 gescheitert/).waitFor();
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, '310-pi-automatische-updates.png') });
  });

  await step('„Jetzt nach Updates suchen“ – das Update installiert eine neue Version', async () => {
    const panel = page.locator('.update-panel');
    await panel.getByRole('button', { name: 'Jetzt nach Updates suchen' }).click();
    await until(() => existsSync(join(folder, 'anfordern')), 'Anforderung liegt für aegis-update.path bereit');
    unlinkSync(join(folder, 'anfordern'));  // wie selbst_update.py
    writeStatus({ zustand: 'laeuft', meldung: 'Ægis wird auf 0.36.1 aktualisiert …', geprueft_am: now(), naechste_pruefung: null,
      verfuegbar: { commit: 'f07a9b3', version: '0.36.1', zeit: now() - 40 * MIN } });
    await panel.getByText('Ægis wird auf 0.36.1 aktualisiert …').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '311-pi-update-laeuft.png') });
    writeStatus({ zustand: 'aktualisiert', meldung: 'Ægis wurde auf 0.36.1 aktualisiert.', geprueft_am: now(),
      installiert: { commit: 'f07a9b3', version: '0.36.1' }, verfuegbar: { commit: 'f07a9b3', version: '0.36.1', zeit: now() - 40 * MIN },
      letztes_update: { am: now(), von: '0.36.0', auf: '0.36.1', commit: 'f07a9b3' },
      verlauf: [{ am: now(), art: 'aktualisiert', text: '0.36.0 → 0.36.1' }, { am: now() - 2 * 3600 + 900, art: 'aktualisiert', text: '0.35.0 → 0.36.0' }, ...history] });
    await panel.getByText('Aktualisiert', { exact: true }).waitFor({ timeout: 20000 });
  });

  await step('Ein Update, das nicht startet, wird zurückgenommen', async () => {
    writeStatus({ zustand: 'zurueckgerollt', geprueft_am: now() - 2 * MIN,
      meldung: 'Update auf 0.36.2 gescheitert: Ægis antwortet nach dem Neustart nicht. Ægis läuft wieder mit 0.36.1.',
      installiert: { commit: 'f07a9b3', version: '0.36.1' }, verfuegbar: { commit: '2d6e0c4', version: '0.36.2', zeit: now() - 30 * MIN },
      letztes_update: { am: now() - 3 * 3600, von: '0.36.0', auf: '0.36.1', commit: 'f07a9b3' },
      fehlgeschlagen: { commit: '2d6e0c4', version: '0.36.2', am: now() - 2 * MIN, fehler: 'Ægis antwortet nach dem Neustart nicht.' },
      verlauf: [{ am: now() - 2 * MIN, art: 'zurueckgerollt', text: '0.36.2 gescheitert (Ægis antwortet nach dem Neustart nicht.) – zurück auf 0.36.1' },
        { am: now() - 3 * 3600, art: 'aktualisiert', text: '0.36.0 → 0.36.1' }, ...history] });
    await page.reload();
    const panel = page.locator('.update-panel');
    await panel.getByText('Update zurückgenommen', { exact: true }).waitFor();
    await panel.getByText(/wird übersprungen, bis eine neuere erscheint/).waitFor();
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '312-pi-update-zurueckgenommen.png') });
  });

  await step('Mitteilung an die Administratoren', async () => {
    await until(async () => (await (await context.request.get(`${PI}/api/notifications`)).json()).items?.some?.((n) => n.text.includes('0.36.2 ist gescheitert'))
      || JSON.stringify(await (await context.request.get(`${PI}/api/notifications`)).json()).includes('0.36.2 ist gescheitert'), 'Mitteilung', 40000);
  });

  await step('Im Chat: „Ist der Pi auf dem neuesten Stand?“', async () => {
    writeStatus({ zustand: 'aktuell', meldung: 'Ægis 0.36.1 ist auf dem neuesten Stand.', installiert: { commit: 'f07a9b3', version: '0.36.1' },
      verfuegbar: { commit: 'f07a9b3', version: '0.36.1', zeit: now() - 5 * 3600 },
      letztes_update: { am: now() - 3 * 3600, von: '0.36.0', auf: '0.36.1', commit: 'f07a9b3' },
      verlauf: [{ am: now() - 3 * 3600, art: 'aktualisiert', text: '0.36.0 → 0.36.1' }, ...history] });
    await page.goto(`${PI}/#/chat`);
    const input = page.locator('textarea').first();
    await input.fill('Ist der Pi auf dem neuesten Stand? Zeig mir die Updates.');
    await input.press('Enter');
    await page.getByText('Verlauf:').last().waitFor({ timeout: 20000 });
    await page.waitForTimeout(600);
    await page.screenshot({ path: join(SHOTS, '313-chat-pi-updates.png') });
  });

  await step('Mac-App zeigt den Stand des Pi', async () => {
    await page.goto(MAC);
    await page.locator('input[type=password], textarea').first().waitFor();  // isVisible() below does not wait
    if (await page.getByLabel('E-Mail-Adresse').isVisible().catch(() => false)) {
      await page.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
      await page.getByLabel('Passwort').fill(ADMIN.password);
      await page.getByRole('button', { name: 'Anmelden' }).click();
      await page.locator('.composer, textarea').first().waitFor();
    }
    await page.goto(`${MAC}/#/einstellungen?tab=server`);
    await page.getByRole('heading', { name: /Abgleich mit/ }).waitFor();
    await page.goto(`${MAC}/#/einstellungen?tab=updates`);  // Updates stehen im eigenen Bereich „Updates“
    const panel = page.locator('.update-panel');
    await panel.getByRole('heading', { name: /Automatische Updates von/ }).waitFor();
    await panel.getByText('0.36.1').first().waitFor();
    await panel.scrollIntoViewIfNeeded();
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '314-mac-zeigt-updates-des-pi.png') });
    await panel.getByRole('button', { name: 'Pausieren' }).click();
    await until(() => existsSync(join(folder, 'pausiert')), 'Pause kommt auf dem Pi an');
    await panel.getByRole('button', { name: 'Fortsetzen' }).waitFor();
    await panel.getByRole('button', { name: 'Fortsetzen' }).click();
    await until(() => !existsSync(join(folder, 'pausiert')), 'Fortsetzen kommt auf dem Pi an');
  });

  await step('Handy', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(PI);
    await phonePage.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
    await phonePage.getByLabel('Passwort').fill(ADMIN.password);
    await phonePage.getByRole('button', { name: 'Anmelden' }).click();
    await phonePage.locator('textarea').first().waitFor();
    await phonePage.goto(`${PI}/#/einstellungen?tab=updates`);
    const panel = phonePage.locator('.update-panel');
    await panel.getByText('Auf dem neuesten Stand', { exact: true }).waitFor();
    await panel.scrollIntoViewIfNeeded();
    await phonePage.waitForTimeout(500);
    await phonePage.screenshot({ path: join(SHOTS, '315-handy-pi-updates.png') });
    const overflow = await phonePage.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `seitlich scrollbar (${overflow}px)`);
  });

  assert.deepEqual(errors, []);
  console.log(`${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error('--- Pi ---\n' + logs.pi.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  pi.kill();
  mac.kill();
  rmSync(work, { recursive: true, force: true });
}
