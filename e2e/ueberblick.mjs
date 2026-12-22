// Oberflächentest „Überblick“: Verbrauch & Kosten (Diagramm, Budget, Preise je Modell), Leitstand „Läuft gerade“
// oben in der Seitenleiste und die Überall-Suche in der Befehlspalette (Strg/⌘ K); hell und auf dem Handy.
//   node e2e/ueberblick.mjs        (Screenshots 570–578)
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
const PORT = process.env.AEGIS_E2E_PORT || '8853';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ueberblick-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_ueberblick.py')], {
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
  const shot = async (name, opts = {}) => {
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };

  console.log('Ægis Überblick');
  await step('Konto anlegen, einen Monat Verbrauch und laufende Vorgänge anlegen', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1' });
    await call('POST', '/e2e/ueberblick');
    await page.goto(`${BASE}/#/start`);
    await page.locator('.live-btn').waitFor();
  });

  await step('Leitstand: Knopf pulsiert mit Zahl, Übersicht mit Balken und Sprung dorthin', async () => {
    await page.locator('.live-btn.busy').waitFor();
    assert.equal(await page.locator('.live-count').innerText(), '3');
    await page.locator('.live-btn').click();
    const panel = page.locator('.live-panel');
    await panel.getByText('Training Ægis-Kundenservice').waitFor();
    assert.equal(await panel.locator('.live-item').count(), 3);
    assert.match(await panel.innerText(), /63 %/);
    await shot('570-leitstand-laeuft-gerade');
    await panel.getByText('Training Ægis-Kundenservice').click();
    await page.waitForFunction(() => location.hash.startsWith('#/feintuning') || location.hash.startsWith('#/start'));
    assert.equal(await page.locator('.live-panel').count(), 0, 'Übersicht schließt beim Sprung');
  });

  await step('Leitstand: alles ruhig', async () => {
    await call('POST', '/e2e/ruhe');
    await page.goto(`${BASE}/#/start`);
    await page.locator('.live-btn').click();
    await page.locator('.live-empty').waitFor();
    await page.waitForFunction(() => !document.querySelector('.live-btn').classList.contains('busy'));
    await shot('571-leitstand-alles-ruhig');
    await page.keyboard.press('Escape');
    await page.mouse.click(900, 600);
  });

  await step('Überall-Suche: Strg K findet Inhalte in Chats, Aufgaben, Notizen und Aufträgen', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.keyboard.press('Control+k');
    const input = page.locator('.palette-input input');
    await input.fill('polarstern');
    await page.locator('.palette-list h3', { hasText: 'Gefunden in Chats' }).waitFor();
    const text = await page.locator('.palette-list').textContent();
    for (const group of ['Gefunden in Aufgaben', 'Gefunden in Notizen', 'Gefunden in Aufträge']) assert.ok(text.includes(group), group);
    assert.ok(await page.locator('.palette-snippet mark').first().isVisible(), 'Fundstelle hervorgehoben');
    await shot('572-ueberall-suche');
    await input.fill('polarstern dienstags');
    await page.waitForFunction(() => document.querySelectorAll('.palette-list .palette-hit').length === 1);
    await page.keyboard.press('ArrowDown');
    const rows = page.locator('.palette-list .menu-row');
    const idx = await rows.evaluateAll((list) => list.findIndex((row) => row.querySelector('.palette-hit')));
    await rows.nth(idx).click();
    await page.waitForFunction(() => location.hash === '#/chat/e2e-c1');
    await page.getByText('nur dienstags und donnerstags').first().waitFor();
  });

  await step('Verbrauch & Kosten: Kennzahlen, Tagesverlauf, Anteile, Modelle', async () => {
    await page.goto(`${BASE}/#/verbrauch`);
    await page.getByRole('heading', { name: 'Verbrauch & Kosten' }).waitFor();
    await page.locator('.vb-bar').first().waitFor();
    assert.ok(await page.locator('.side-nav .nav-item[data-nav="verbrauch"]').isVisible(), 'in der Seitenleiste unter Verwaltung');
    assert.match(await page.locator('.vb-kpi.hero strong').innerText(), /€$/);
    assert.ok(await page.locator('.vb-ring').isVisible(), 'Budgetring');
    assert.ok((await page.locator('.vb-table tbody tr').count()) >= 7);
    assert.ok(await page.getByText('Mistral AI').first().isVisible());
    await shot('573-verbrauch-kosten', { fullPage: true });
  });

  await step('Tooltip je Tag und eigener Preis für ein Modell', async () => {
    const hits = page.locator('.vb-hit');
    await hits.nth((await hits.count()) - 3).hover();
    await page.locator('.vb-tip:not([hidden])').waitFor();
    await page.locator('.vb-chart-wrap').scrollIntoViewIfNeeded();
    await shot('574-verbrauch-tag-tooltip', { clip: await page.locator('.vb-grid-2').boundingBox().then((b) => ({ x: b.x - 10, y: b.y - 60, width: b.width + 20, height: b.height + 80 })) });
    const before = await page.locator('.vb-table tbody tr', { hasText: 'gpt-5-mini' }).locator('td').last().innerText();
    await page.locator('.vb-table tbody tr', { hasText: 'gpt-5-mini' }).locator('.vb-price').click();
    const dialog = page.locator('.modal');
    await dialog.locator('input').fill('0,50 / 4,00');
    await dialog.getByRole('button', { name: 'Speichern' }).click();
    await page.waitForFunction((old) => {
      const row = [...document.querySelectorAll('.vb-table tbody tr')].find((r) => r.innerText.includes('gpt-5-mini'));
      return row && row.querySelector('td:last-child').innerText !== old;
    }, before);
    const table = page.locator('.vb-table').locator('xpath=ancestor::section[1]');
    await table.scrollIntoViewIfNeeded();
    await shot('578-verbrauch-modelle', { clip: await table.boundingBox().then((b) => ({ x: b.x - 10, y: Math.max(0, b.y - 10), width: b.width + 20, height: Math.min(b.height + 20, 980) })) });
  });

  await step('Budget senken: Ring wird rot, Ægis meldet sich (Mitteilung)', async () => {
    const input = page.locator('.vb-budget-form input');
    await input.fill('15');
    await page.locator('.vb-budget-form select').selectOption('lokal');
    await page.locator('.vb-budget-form').getByRole('button', { name: 'Speichern' }).click();
    await page.locator('.vb-ring.over').waitFor();
    const data = await call('GET', '/verbrauch');
    assert.equal(data.budget_eur, 15);
    assert.equal(data.budget_action, 'lokal');
    const notes = await call('GET', '/notifications');
    assert.ok(notes.items.some((n) => n.text.includes('Monatsbudget') && n.link === '#/verbrauch'), 'Warnung als Mitteilung');
    await page.locator('.vb-budget').scrollIntoViewIfNeeded();
    await shot('575-verbrauch-budget-ueberschritten', { clip: await page.locator('.vb-budget').boundingBox().then((b) => ({ x: b.x - 10, y: b.y - 10, width: b.width + 20, height: b.height + 20 })) });
  });

  await step('Hell', async () => {
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.locator('main').evaluate((el) => el.scrollTo?.(0, 0));
    await shot('576-verbrauch-hell');
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  });

  await step('Handy: Verbrauch & Kosten ohne seitliches Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const tab = await phone.newPage();
    await tab.goto(`${BASE}/`);
    await tab.getByLabel('E-Mail').fill(ADMIN.email);
    await tab.getByLabel('Passwort').fill(ADMIN.password);
    await tab.getByRole('button', { name: 'Anmelden' }).click();
    await tab.locator('.tabbar').waitFor();
    await tab.goto(`${BASE}/#/verbrauch`);
    await tab.locator('.vb-bar').first().waitFor();
    assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'kein seitliches Scrollen');
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '577-handy-verbrauch.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite:\n${errors.join('\n')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
