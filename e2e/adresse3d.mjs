// Oberflächentest „Adresse in 3D“ (2026-12-09): Das 3D-Widget der Startseite baut sein Modell aus einer beliebigen
// Adresse statt aus der letzten Firmenprüfung. Leeres Widget mit Adressfeld, Bauen (mit Ladeanzeige), Modell auf dem
// Luftbild, zweite Adresse, „Zuletzt gebaut“ als Aktionsblatt, unbekannte Adresse, Handy.
// Alle Quellen sind nachgestellt (e2e/serve_startseite.py → tests/osint_fixtures.py).
//   node e2e/adresse3d.mjs        (Screenshots 970–975)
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
const PORT = process.env.AEGIS_E2E_PORT || '8861';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-adresse3d-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_startseite.py')], {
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
  const widget = page.locator('.sg-item[data-widget="firmensitz_3d"]');
  const shot = async (name, target = page) => {
    await page.waitForTimeout(400);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const still = async () => { // Standbild: nicht drehen, Luftbild geladen
    await page.waitForFunction(() => document.querySelector('.sg-item[data-widget="firmensitz_3d"] .site-view')?.ready?.(), null, { timeout: 8000 });
    await widget.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 36, zoom: 1.05 }));
    await widget.locator('button[title="Automatisch drehen"]').evaluate((b) => { if (b.getAttribute('aria-pressed') === 'true') b.click(); });
  };

  console.log('Ægis Adresse in 3D');
  await step('Konto anlegen, Widget „Adresse in 3D“ breit an zweiter Stelle', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1' });
    await call('POST', '/e2e/startseite');
    const lay = await call('GET', '/start/layout');
    const items = lay.items.filter((i) => i.widget !== 'firmensitz_3d');
    items.splice(1, 0, { id: 'adr3d', widget: 'firmensitz_3d', size: 'w' });
    await call('PUT', '/start/layout', { items });
    await page.goto(`${BASE}/#/start`);
    await widget.waitFor();
  });

  await step('Ohne Modell: Adressfeld in der Mitte, kein Verweis auf Firmenprüfungen', async () => {
    await widget.locator('.wg-site-empty .wg-addr-input').waitFor();
    const text = await widget.innerText();
    assert.ok(text.includes('Adresse in 3D') && text.includes('Gib eine Adresse ein'), text);
    assert.equal((text.match(/Adresse in 3D/g) || []).length, 1, 'Titel nur einmal');
    assert.ok(!text.includes('Firmenprüfung'), 'kein Verweis mehr auf die Akte');
    await widget.scrollIntoViewIfNeeded();
    await shot('970-adresse-3d-leer');
  });

  await step('Adresse eingeben → Ladeanzeige → 3D-Modell auf dem Hamburger Luftbild', async () => {
    let release;
    const gate = new Promise((r) => { release = r; });
    await page.route('**/api/start/adresse3d', async (route) => { await gate; await route.continue(); });
    await widget.locator('.wg-addr-input').fill('Hafenstraße 1, 20457 Hamburg');
    await widget.locator('.wg-addr-input').press('Enter');
    await widget.locator('.wg-addr.busy .wg-addr-spin').waitFor();
    assert.ok((await widget.innerText()).includes('Baue 3D-Modell von „Hafenstraße 1, 20457 Hamburg“'));
    await shot('971-adresse-3d-wird-gebaut', widget);
    release();
    await widget.locator('.wg-site canvas.site-canvas').waitFor();
    await page.unroute('**/api/start/adresse3d');
    await still();
    const lit = await widget.locator('canvas.site-canvas').evaluate((c) => {
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
      let n = 0; for (let i = 0; i < d.length; i += 40) if (d[i] > 200 && d[i + 1] > 100 && d[i + 2] < 120) n += 1; return n;
    });
    assert.ok(lit > 50, `Gebäude an der Adresse hervorgehoben (${lit} orange Punkte)`);
    assert.equal(await widget.locator('.segmented button.active').innerText(), 'Luftbild');
    assert.equal(await widget.locator('.wg-addr-recent').count(), 0, 'noch keine früheren Adressen');
    await shot('972-adresse-3d-modell');
  });

  await step('Zweite Adresse bauen, „Zuletzt gebaut“ als Aktionsblatt, zurück zu Hamburg', async () => {
    await widget.locator('.wg-addr-input').fill('Werftweg 12, 24103 Kiel');
    await widget.locator('.wg-addr-go').click();
    await widget.locator('.wg-addr-recent').waitFor();
    await still();
    await widget.locator('.wg-addr-recent').click();
    const sheet = page.locator('.action-sheet');
    await sheet.waitFor();
    assert.ok((await sheet.innerText()).includes('Hafenstraße 1, 20457 Hamburg'));
    assert.ok((await sheet.innerText()).includes('„Werftweg 12, 24103 Kiel“ entfernen'));
    await shot('973-adresse-3d-zuletzt');
    await sheet.getByText('Hafenstraße 1, 20457 Hamburg').click();
    await page.waitForFunction(() => (document.querySelector('.sg-item[data-widget="firmensitz_3d"] canvas')?.getAttribute('aria-label') || '').includes('Hafenstraße'));
    const data = await call('GET', '/start/daten?w=firmensitz_3d');
    assert.equal(data.firmensitz_3d.current.address, 'Hafenstraße 1, 20457 Hamburg');
    assert.equal(data.firmensitz_3d.recent[0].address, 'Werftweg 12, 24103 Kiel');
  });

  await step('Unbekannte Adresse: verständlicher Hinweis, Modell bleibt stehen', async () => {
    await widget.locator('.wg-addr-input').fill('Nirgendwostraße 99, 99999 Atlantis');
    await widget.locator('.wg-addr-input').press('Enter');
    await widget.locator('.wg-addr-status.bad').waitFor();
    assert.ok((await widget.locator('.wg-addr-status').innerText()).includes('nicht finden'));
    assert.equal(await widget.locator('canvas.site-canvas').count(), 1);
    await still();
    await shot('974-adresse-3d-unbekannt', widget);
  });

  await step('Nichts liegt übereinander: Adressfeld unter den Ansichts-Knöpfen', async () => {
    const tools = await widget.locator('.site-tools').boundingBox();
    const form = await widget.locator('.wg-addr').boundingBox();
    const head = await widget.locator('.sg-head').boundingBox();
    assert.ok(head.y + head.height <= tools.y, 'Titel über den Ansichts-Knöpfen, nicht darauf');
    assert.ok(tools.y + tools.height < form.y, 'Knöpfe oben, Adressfeld unten');
  });

  await step('Handy: Modell und Adressfeld im Widget, 16 px im Feld (kein Zoom unter iOS)', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    const tab = await phone.newPage();
    tab.on('pageerror', (error) => errors.push(error.message));
    await tab.goto(`${BASE}/#/start`);
    const w = tab.locator('.sg-item[data-widget="firmensitz_3d"]');
    await w.locator('canvas.site-canvas').waitFor();
    await w.scrollIntoViewIfNeeded();
    await tab.waitForFunction(() => document.querySelector('.sg-item[data-widget="firmensitz_3d"] .site-view')?.ready?.());
    await w.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 36, zoom: 1.05 }));
    await w.locator('button[title="Automatisch drehen"]').evaluate((b) => { if (b.getAttribute('aria-pressed') === 'true') b.click(); });
    assert.equal(await w.locator('.wg-addr-input').evaluate((el) => getComputedStyle(el).fontSize), '16px');
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '975-handy-adresse-3d.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`${passed} Schritte bestanden`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
