// Handy-Bedienung (2026-12-08). Ursache: Die Fenster im Feintuning waren selbstgebaut – ohne X, ohne Wegtippen, ohne Wegziehen.
// Der Ablauf prüft auf dem iPhone (Home-Bildschirm-App, echte Finger-Gesten über das Protokoll des Browsers):
//   * Feintuning-Fenster als Blatt mit Griff und rundem X oben rechts; daneben tippen, X, nach unten ziehen schließen
//   * Doppeltipp auf X: der zweite Tipp löst nichts unter dem Fenster aus; Seitenwechsel schließt das Fenster
//   * die ganze App federt nicht (kein Gummiband, kein Doppeltipp-Zoom)
//   * Glocke: zweites Antippen oder daneben tippen schließt, ohne darunter etwas zu öffnen
//   * Chats im Verlauf nach links wischen → Umbenennen/Löschen; Meldungen wegwischen; Tastatur beim Scrollen weg
//   node e2e/handy-bedienung.mjs        (Prüfung + Screenshots 950–957)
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
const PORT = process.env.AEGIS_E2E_PORT || '8873';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-bedienung-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_finetune.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const shot = (page, file) => page.screenshot({ path: join(SHOTS, `${file}.png`), animations: 'disabled' });

let browser;
async function phone(theme = 'light') {
  const context = await browser.newContext({
    viewport: { width: 402, height: 874 }, screen: { width: 402, height: 874 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true,
    userAgent: devices['iPhone 15 Pro'].userAgent, colorScheme: theme, locale: 'de-DE',
  });
  await context.addInitScript(() => Object.defineProperty(navigator, 'standalone', { get: () => true }));
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Emulation.setSafeAreaInsetsOverride', { insets: { top: 62, bottom: 34 } });
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`${BASE}/`);
  await page.getByLabel('E-Mail').fill(ADMIN.email);
  await page.getByLabel('Passwort').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Anmelden' }).click();
  await page.locator('.tabbar').waitFor();
  const touch = async (points, pause = 16) => {
    const [first, ...rest] = points;
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: first[0], y: first[1] }] });
    for (const [x, y] of rest) {
      await page.waitForTimeout(pause);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
    }
    await page.waitForTimeout(pause);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  };
  const line = (from, to, n = 14) => Array.from({ length: n + 1 }, (_, i) => [from[0] + ((to[0] - from[0]) * i) / n, from[1] + ((to[1] - from[1]) * i) / n]);
  return { context, page, errors, touch, line };
}
const go = async (page, hash) => { await page.evaluate((h) => { location.hash = h; }, hash); };

try {
  await waitForServer();
  browser = await chromium.launch();
  const api = await browser.newContext();
  const call = async (method, path, data, prefix = '/api') => {
    const response = await api.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  let dataset;

  console.log('Handy-Bedienung: Fenster, Doppeltipp, Wischen');
  await step('Konto, Feintuning-Werkzeuge und ein paar Chats', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/finetune', { delay: '0.01' }, '/e2e');
    dataset = await call('POST', '/finetune/presets/deutsch-werkzeuge', {});
    for (const title of ['Angebot Hafenamt', 'Urlaubsplanung Team', 'VPN-Probleme Lager']) {
      const conv = await call('POST', '/conversations');
      await call('PATCH', `/conversations/${conv.id}`, { title });
    }
  });

  const { context, page, errors, touch, line } = await phone();

  await step('KI-Training: „Verwalten“ öffnet ein Blatt mit Griff und rundem X oben rechts', async () => {
    await go(page, '#/feintuning');
    const manage = page.getByRole('button', { name: 'Verwalten' });
    await manage.waitFor();
    await manage.tap();
    const sheet = page.locator('.overlay .modal');
    await sheet.waitFor();
    await page.waitForTimeout(450);
    const box = await sheet.boundingBox();
    assert.equal(Math.round(box.x), 0, 'Blatt randlos');
    assert.equal(Math.round(box.width), 402);
    assert.equal(Math.round(box.y + box.height), 874, 'Blatt sitzt unten');
    assert.ok(await sheet.locator('.sheet-grabber').isVisible(), 'Griff');
    const x = await sheet.locator('.sheet-close').boundingBox();
    const title = await sheet.locator('header h2').boundingBox();
    assert.ok(x.x + x.width > 402 - 24 && x.x > title.x + title.width - 4, `X oben rechts (${JSON.stringify(x)})`);
    assert.ok(Math.abs((x.y + x.height / 2) - (title.y + title.height / 2)) < 8, 'X auf Höhe des Titels');
    const hit = await sheet.locator('.sheet-close').evaluate((el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el, '::before'); return { w: r.width - 2 * parseFloat(s.left), h: r.height - 2 * parseFloat(s.top) }; });
    assert.ok(hit.w >= 44 && hit.h >= 44, `Trefferfläche ${JSON.stringify(hit)}`);
    await shot(page, '950-handy-feintuning-fenster-als-blatt');
  });

  await step('Daneben tippen schließt das Fenster', async () => {
    await page.touchscreen.tap(200, 120);
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.overlay').count(), 0);
  });

  await step('Doppeltipp auf X: zu – der zweite Tipp löst unter dem Fenster nichts aus', async () => {
    await page.getByRole('button', { name: 'Verwalten' }).tap();
    await page.locator('.overlay .sheet-close').waitFor();
    await page.waitForTimeout(450);
    const x = await page.locator('.overlay .sheet-close').boundingBox();
    await page.evaluate(() => { window.unterTipps = 0; document.getElementById('main').addEventListener('click', () => { window.unterTipps += 1; }); });
    await page.touchscreen.tap(x.x + x.width / 2, x.y + x.height / 2);
    await page.waitForTimeout(260);  // Fenster ist weg, der zweite Tipp landet auf der Seite darunter
    await page.touchscreen.tap(x.x + x.width / 2, x.y + x.height / 2);
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.overlay').count(), 0);
    assert.equal(await page.evaluate(() => window.unterTipps), 0, 'zweiter Tipp verschluckt');
    await page.waitForTimeout(300);
    await page.touchscreen.tap(x.x + x.width / 2, x.y + x.height / 2);
    assert.equal(await page.evaluate(() => window.unterTipps), 1, 'danach wieder normal antippbar');
  });

  await step('Nach unten ziehen schließt; ziehen neben dem Blatt bewegt die App nicht', async () => {
    await page.getByRole('button', { name: 'Verwalten' }).tap();
    await page.locator('.overlay .modal').waitFor();
    await page.waitForTimeout(450);
    const box = await page.locator('.overlay .modal').boundingBox();
    const prevented = page.evaluate(() => new Promise((done) => {
      document.querySelector('.overlay').addEventListener('touchmove', (event) => setTimeout(() => done(event.defaultPrevented)), { once: true });
    }));
    await touch(line([200, 140], [200, 320]));
    assert.equal(await prevented, true, 'Ziehen daneben: kein Gummiband der ganzen App');
    const css = await page.evaluate(() => ({ o: getComputedStyle(document.documentElement).overscrollBehaviorY, t: getComputedStyle(document.documentElement).touchAction }));
    assert.deepEqual(css, { o: 'none', t: 'manipulation' });
    await touch(line([200, box.y + 14], [200, box.y + 260]));
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.overlay').count(), 0, 'weggezogen');
  });

  await step('Öffentliche Datensätze: Blatt mit X statt eigenem Fenster; Seitenwechsel schließt es', async () => {
    await go(page, `#/feintuning/daten/${dataset.id}`);
    const open = page.locator('button', { hasText: 'Öffentliche Datensätze' }).first();
    await open.waitFor();
    await open.tap();
    const sheet = page.locator('.overlay .modal.ft-hub');
    await sheet.waitFor();
    await sheet.locator('.ft-hub-item, .ft-hub-tip').first().waitFor();
    await page.waitForTimeout(450);
    const box = await sheet.boundingBox();
    assert.ok(box.y >= 62 + 10, `unter der Statusleiste (${Math.round(box.y)})`);
    assert.equal(await sheet.locator('.sheet-close').count(), 1);
    await shot(page, '951-handy-datensaetze-blatt');
    await go(page, '#/feintuning');
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.overlay').count(), 0, 'Fenster bleibt nicht über der neuen Seite stehen');
  });

  await step('Glocke: zweites Antippen schließt; daneben tippen schließt, ohne darunter etwas zu öffnen', async () => {
    await page.locator('.tabbar .tab.more').tap();
    await page.waitForTimeout(500);
    const bell = page.locator('.sidebar .bell');
    await bell.tap();
    await page.locator('.popover .sheet-grabber').waitFor();
    await page.waitForTimeout(400);
    await shot(page, '952-handy-benachrichtigungen-griff');
    await page.evaluate(() => document.querySelector('.popover').remove());
    await bell.tap();
    await page.locator('.popover').waitFor();
    // Bell liegt am Handy unter dem Blatt – am Rechner und am Tablet nicht: dort zweimal auf die Glocke
    await page.evaluate(() => document.querySelector('.sidebar .bell').click());
    await page.waitForTimeout(200);
    assert.equal(await page.locator('.popover').count(), 0, 'Glocke noch einmal: zu, nicht wieder auf');
    await page.waitForTimeout(300);  // kurz nach dem Schließen verschluckt Ægis Tipps (Doppeltipp)
    await bell.tap();
    await page.locator('.popover').waitFor();
    const hash = await page.evaluate(() => location.hash);
    const row = await page.locator('.sidebar nav .nav-item:visible').first().boundingBox();
    await page.touchscreen.tap(row.x + 60, row.y + row.height / 2);
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.popover').count(), 0);
    assert.equal(await page.evaluate(() => location.hash), hash, 'nichts darunter geöffnet');
  });

  await step('Chat nach links wischen: Umbenennen und Löschen; Löschen fragt nach', async () => {
    const conv = page.locator('.swipe-row').first();
    await conv.scrollIntoViewIfNeeded();
    const box = await conv.boundingBox();
    await touch(line([box.x + box.width - 30, box.y + box.height / 2], [box.x + box.width - 230, box.y + box.height / 2 + 4], 12));
    await page.waitForTimeout(350);
    assert.ok(await conv.evaluate((el) => el.classList.contains('open')), 'Zeile steht offen');
    const shift = await conv.locator('.conv').evaluate((el) => new DOMMatrix(getComputedStyle(el).transform).m41);
    assert.equal(Math.round(shift), -152, 'zwei Knöpfe frei');
    assert.ok(await conv.locator('.swipe-btn.danger').isVisible());
    assert.ok(await page.evaluate(() => document.querySelector('.sidebar').style.transform === ''), 'Blatt bleibt beim Wischen stehen');
    await shot(page, '953-handy-chat-wischen-aktionen');
    // Offene Zeile antippen klappt nur zu (öffnet den Chat nicht)
    const hash = await page.evaluate(() => location.hash);
    await page.touchscreen.tap(box.x + 40, box.y + box.height / 2);
    await page.waitForTimeout(350);
    assert.equal(await page.evaluate(() => location.hash), hash);
    assert.equal(await conv.evaluate((el) => el.classList.contains('open')), false);
    await touch(line([box.x + box.width - 30, box.y + box.height / 2], [box.x + box.width - 230, box.y + box.height / 2], 12));
    await page.waitForTimeout(350);
    await conv.locator('.swipe-btn.danger').tap();
    const dialog = page.locator('.overlay .modal');
    await dialog.waitFor();
    assert.match(await dialog.innerText(), /Unterhaltung löschen\?/);
    await page.waitForTimeout(400);
    await shot(page, '954-handy-chat-loeschen-rueckfrage');
    await dialog.getByRole('button', { name: 'Abbrechen' }).tap();
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.swipe-row').count(), 3, 'nichts gelöscht');
  });

  await step('Meldung oben: nach oben wischen blendet sie aus', async () => {
    await page.touchscreen.tap(200, 80);  // über dem Blatt tippen: zu
    await page.waitForTimeout(500);
    assert.equal(await page.evaluate(() => document.querySelector('.menu-open')), null);
    await page.evaluate(() => import('/static/js/ui.js').then((m) => m.toast('Trainingsgewichte gelöscht.')));
    const toast = page.locator('#toasts .toast');
    await toast.waitFor();
    await page.waitForTimeout(300);
    await shot(page, '955-handy-meldung-oben');
    const box = await toast.boundingBox();
    await touch(line([box.x + box.width / 2, box.y + box.height / 2], [box.x + box.width / 2, box.y - 40], 6));
    await page.waitForTimeout(500);
    assert.equal(await page.locator('#toasts .toast').count(), 0);
  });

  await step('Tastatur geht beim Scrollen weg (wie in WhatsApp), Ziehen im Feld lässt sie offen', async () => {
    await go(page, '#/feintuning/neu');
    const name = page.getByPlaceholder('z. B. IT-Sicherheitsrichtlinien 2026');
    await name.waitFor();
    await name.tap();
    await name.focus();
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'INPUT');
    const field = await name.boundingBox();
    await touch(line([field.x + 40, field.y + field.height / 2], [field.x + 40, field.y + field.height / 2 - 40], 6));
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'INPUT', 'im Feld selbst: bleibt offen');
    await touch(line([200, 600], [200, 420], 10));
    await page.waitForTimeout(150);
    assert.notEqual(await page.evaluate(() => document.activeElement?.tagName), 'INPUT', 'Seite gezogen: Tastatur weg');
  });

  await step('Dunkles Design: Feintuning-Fenster', async () => {
    const dark = await phone('dark');
    await go(dark.page, '#/feintuning');
    await dark.page.getByRole('button', { name: 'Verwalten' }).tap();
    await dark.page.locator('.overlay .modal').waitFor();
    await dark.page.waitForTimeout(500);
    await shot(dark.page, '956-handy-dunkel-feintuning-fenster');
    assert.deepEqual(dark.errors, []);
    await dark.context.close();
  });

  await step('Am Rechner: Fenster in der Mitte, Chats ohne Wischen, Glocke wie gewohnt', async () => {
    const desk = await browser.newPage({ viewport: { width: 1440, height: 900 }, storageState: await context.storageState(), locale: 'de-DE' });
    await desk.goto(`${BASE}/#/feintuning`);
    await desk.getByRole('button', { name: 'Verwalten' }).click();
    const m = await desk.locator('.overlay .modal').boundingBox();
    assert.ok(m.y > 100 && m.y + m.height < 800 && m.x > 300, 'Dialog in der Mitte');
    await desk.screenshot({ path: join(SHOTS, '957-rechner-feintuning-fenster.png'), animations: 'disabled' });
    await desk.mouse.click(60, 450);
    await desk.waitForTimeout(150);
    assert.equal(await desk.locator('.overlay').count(), 0, 'daneben klicken schließt');
    assert.equal(await desk.locator('.swipe-row').count(), 0, 'kein Wischen am Rechner');
    await desk.close();
  });

  assert.deepEqual(errors, []);
  await context.close();
  console.log(`\n${passed} Prüfungen bestanden. Screenshots: docs/screenshots/950–957`);
} catch (error) {
  console.error(error);
  console.error(serverLog.split('\n').slice(-30).join('\n'));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
