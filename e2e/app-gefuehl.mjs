// App-Gefühl auf dem Handy (2026-12-01): Ægis soll sich auf dem iPhone anfühlen wie WhatsApp oder Instagram, nicht wie
// eine Website – und Seiten sollen sofort wechseln, auch wenn der Pi langsam antwortet.
// Der Ablauf stellt einen langsamen Pi nach (jede API-Antwort 900 ms später) und prüft:
//   * Tab-Leiste mit eigenen Symbolen, aktiv gefüllt; erneutes Antippen scrollt nach oben
//   * erster Besuch: Platzhalter statt leerer Fläche; Rückkehr: Seite sofort da, frisch getauscht, Scrollstelle bleibt
//   * große Titel → Kopfleiste beim Scrollen, Zurück vom linken Rand wischen (vorige Seite liegt darunter)
//   * Ziehen zum Aktualisieren, „Mehr“ als Blatt (nach unten wegziehen), lange drücken → Aktionsblatt, Dialog als Blatt
//   * am Rechner bleibt alles wie bisher
//   node e2e/app-gefuehl.mjs        (Prüfung + Screenshots 840–851)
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
const PORT = process.env.AEGIS_E2E_PORT || '8863';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-app-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const PI_DELAY = 900; // so langsam antwortet hier der „Pi“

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
const shot = (page, file) => page.screenshot({ path: join(SHOTS, `${file}.png`), animations: 'disabled' });

let browser;
async function phone({ theme = 'light' } = {}) {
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
  // Echte Finger-Gesten über das Protokoll des Browsers (wie auf dem Gerät: mit Scrollen, Zielen, Ereignissen)
  const touch = async (points, { pause = 16 } = {}) => {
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
  const hold = async (x, y, ms) => {
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
    await page.waitForTimeout(ms);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  };
  return { context, page, errors, touch, line, hold };
}

// Langsamer Pi: jede Antwort der API kommt erst nach PI_DELAY an
async function slowPi(page) {
  let calls = 0;
  await page.route('**/api/**', async (route) => {
    calls += 1;
    await new Promise((r) => setTimeout(r, PI_DELAY));
    try { await route.continue(); } catch { /* Seite schon weiter */ }
  });
  return () => calls;
}

const go = (page, hash) => page.evaluate((h) => { location.hash = h; }, hash);
// Was gerade sichtbar ist: gemerktes Bild der Seite, frische Seite, Platzhalter – oder nichts
const visible = (page) => page.evaluate(() => {
  const snap = document.querySelector('.main-snapshot:not(.back-peek)');
  const main = document.getElementById('main');
  return {
    snapshot: Boolean(snap),
    snapshotText: snap?.querySelector('h1, h2')?.textContent || '',
    rendering: main.classList.contains('is-rendering'),
    skeleton: Boolean(main.querySelector('.skeleton-page')),
    empty: !main.firstElementChild,
    text: main.querySelector('.page-head h1, h1')?.textContent || '',
    scroll: Math.round(main.scrollTop),
  };
});

try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const api = await browser.newContext();
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await api.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };

  console.log('App-Gefühl auf dem Handy');
  await step('Konto und Startdaten', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/e2e/startseite');
  });

  const { context, page, errors, touch, line, hold } = await phone();
  const calls = await slowPi(page);

  await step('Tab-Leiste: fünf Reiter mit eigenen Symbolen, der aktive gefüllt in Akzentfarbe', async () => {
    await go(page, '#/start');
    await page.locator('.start .wg, .start .sg-item, .start .page-head, .start').first().waitFor();
    await page.waitForTimeout(PI_DELAY + 600);
    assert.deepEqual(await page.locator('.tabbar .tab').allInnerTexts(), ['Start', 'Chat', 'AI Team', 'Wissen', 'Mehr']);
    const icons = await page.evaluate(() => [...document.querySelectorAll('.tabbar .tab')].map((tab) => ({
      active: tab.classList.contains('active'),
      fill: getComputedStyle(tab.querySelector('.ti-fill')).opacity,
      line: getComputedStyle(tab.querySelector('.ti-line')).opacity,
      color: getComputedStyle(tab).color,
    })));
    assert.equal(icons[0].active, true);
    assert.equal(icons[0].fill, '1', 'aktiver Reiter: gefülltes Symbol');
    assert.equal(icons[0].line, '0');
    assert.equal(icons[1].fill, '0', 'andere Reiter: Umriss');
    assert.notEqual(icons[0].color, icons[1].color, 'aktiver Reiter in Akzentfarbe');
    await shot(page, '840-handy-tableiste-start');
  });

  await step('Erster Besuch bei langsamem Pi: Platzhalter statt leerer Fläche', async () => {
    await page.locator('.tabbar .tab', { hasText: 'Wissen' }).tap();
    await page.waitForTimeout(300);
    const v = await visible(page);
    assert.ok(v.skeleton, `Platzhalter sichtbar: ${JSON.stringify(v)}`);
    await shot(page, '841-handy-platzhalter-erster-besuch');
    await page.getByRole('heading', { name: 'Wissen', exact: true }).waitFor({ timeout: 8000 });
  });

  await step('Große Titel: Kopfleiste mit Titel erscheint erst beim Scrollen', async () => {
    await page.waitForTimeout(PI_DELAY * 2);
    assert.equal(await page.locator('.appbar').evaluate((el) => el.classList.contains('show')), false);
    const size = await page.locator('.page-head h1').evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
    assert.ok(size >= 30, `großer Titel (${size} px)`);
    await page.locator('#main').evaluate((el) => { el.scrollTop = 420; el.dispatchEvent(new Event('scroll')); });
    await page.waitForTimeout(350);
    assert.equal(await page.locator('.appbar').evaluate((el) => el.classList.contains('show')), true);
    assert.equal(await page.locator('.appbar-title').innerText(), 'Wissen');
    await shot(page, '842-handy-kopfleiste-beim-scrollen');
  });

  await step('Zurück zu einem besuchten Reiter: sofort da (gemerktes Bild), frisch getauscht, Scrollstelle bleibt', async () => {
    await page.locator('.tabbar .tab', { hasText: 'AI Team' }).tap();
    await page.getByRole('heading', { name: 'AI Team', exact: true }).waitFor({ timeout: 8000 });
    await page.waitForTimeout(PI_DELAY * 3);
    const before = calls();
    const t0 = Date.now();
    await page.locator('.tabbar .tab', { hasText: 'Wissen' }).tap();
    // sichtbar = die gemerkte Wissen-Seite steht da (oder schon die frische)
    await page.waitForFunction(() => location.hash === '#/wissen'
      && (document.querySelector('.main-snapshot h1')?.textContent === 'Wissen' || document.querySelector('#main:not(.is-rendering) .page-head h1')?.textContent === 'Wissen'), null, { timeout: PI_DELAY * 4 });
    const ms = Date.now() - t0;
    const v = await visible(page);
    assert.ok(v.snapshot, `gemerkte Seite sofort sichtbar: ${JSON.stringify(v)}`);
    assert.equal(v.snapshotText, 'Wissen');
    assert.ok(v.rendering, 'frische Seite baut sich unsichtbar dahinter auf');
    assert.ok(ms < PI_DELAY / 2, `sofort da (${ms} ms) statt ${PI_DELAY} ms auf den Pi zu warten`);
    const snapScroll = await page.evaluate(() => Math.round(document.querySelector('.main-snapshot').scrollTop));
    assert.ok(snapScroll > 300, `Scrollstelle bleibt (${snapScroll})`);
    await shot(page, '843-handy-sofort-zurueck-gemerkt');
    await page.waitForFunction(() => !document.querySelector('.main-snapshot:not(.back-peek)') && !document.getElementById('main').classList.contains('is-rendering'), null, { timeout: 8000 });
    const after = await visible(page);
    assert.equal(after.text, 'Wissen');
    assert.ok(after.scroll > 300, `frische Seite übernimmt die Scrollstelle (${after.scroll})`);
    assert.ok(calls() > before, 'Daten wurden trotzdem frisch geholt');
  });

  await step('Aktiven Reiter noch einmal antippen: nach oben scrollen', async () => {
    await page.locator('.tabbar .tab', { hasText: 'Wissen' }).tap();
    await page.waitForFunction(() => document.getElementById('main').scrollTop < 5, null, { timeout: 3000 });
  });

  let kbHref = '';
  await step('Unterseite schiebt von rechts herein, vom linken Rand zurückwischen – die Übersicht liegt darunter', async () => {
    kbHref = await page.locator('#main a[href^="#/wissen/"]').first().getAttribute('href');
    await go(page, kbHref);
    const kind = await page.evaluate(() => document.getElementById('main').className);
    assert.match(kind, /nav-push/);
    await page.locator('#main .back').waitFor({ timeout: 8000 });
    await page.waitForTimeout(PI_DELAY);
    // Halb wischen: Seite folgt dem Finger, die Übersicht schaut darunter hervor
    await cdpHalfSwipe();
    async function cdpHalfSwipe() {
      const cdp = await context.newCDPSession(page);
      const pts = line([4, 430], [190, 436], 10);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: pts[0][0], y: pts[0][1] }] });
      for (const [x, y] of pts.slice(1)) {
        await page.waitForTimeout(16);
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
      }
      await page.waitForTimeout(80);
      const mid = await page.evaluate(() => ({
        moved: document.getElementById('main').style.transform, peek: Boolean(document.querySelector('.back-peek')),
      }));
      assert.match(mid.moved, /translateX\(1[0-9]{2}/, 'Seite folgt dem Finger');
      assert.ok(mid.peek, 'Übersicht liegt darunter');
      await shot(page, '844-handy-zurueckwischen');
      // weiter und loslassen → zurück
      for (const [x, y] of line([190, 436], [300, 440], 5).slice(1)) {
        await page.waitForTimeout(16);
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
      }
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    }
    await page.waitForFunction(() => location.hash === '#/wissen', null, { timeout: 3000 });
    assert.equal((await visible(page)).snapshotText || (await visible(page)).text, 'Wissen', 'Übersicht sofort da');
  });

  await step('Ziehen zum Aktualisieren lädt die Seite frisch', async () => {
    await page.waitForFunction(() => !document.querySelector('.main-snapshot'), null, { timeout: 8000 });
    await page.locator('#main').evaluate((el) => { el.scrollTop = 0; });
    const before = calls();
    const cdp = await context.newCDPSession(page);
    const pts = line([200, 260], [200, 470], 14);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: pts[0][0], y: pts[0][1] }] });
    for (const [x, y] of pts.slice(1)) {
      await page.waitForTimeout(16);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
    }
    assert.equal(await page.locator('.ptr').evaluate((el) => el.classList.contains('ready')), true, 'Kreis zeigt „loslassen zum Aktualisieren“');
    await shot(page, '845-handy-ziehen-zum-aktualisieren');
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await page.waitForTimeout(150);
    assert.equal(await page.locator('.ptr').evaluate((el) => el.classList.contains('spinning')), true);
    await page.waitForFunction(() => !document.querySelector('.ptr.spinning'), null, { timeout: 8000 });
    assert.ok(calls() > before, 'frisch vom Server geholt');
  });

  await step('„Mehr“ öffnet ein Blatt von unten (Liste mit farbigen Symbolen), nach unten wegziehen schließt es', async () => {
    await page.locator('.tabbar .tab.more').tap();
    await page.waitForTimeout(500);
    const box = await page.locator('.sidebar').boundingBox();
    assert.equal(Math.round(box.y + box.height), 874, 'Blatt sitzt unten');
    assert.ok(box.x <= 0 && box.width >= 400, 'über die ganze Breite');
    const tile = await page.locator('.sidebar .nav-item[data-nav="recherche"] > .icon').evaluate((el) => getComputedStyle(el).backgroundColor);
    assert.notEqual(tile, 'rgba(0, 0, 0, 0)', 'farbiges Symbol wie in den iOS-Einstellungen');
    assert.equal(await page.locator('.sidebar .nav-item[data-nav="wissen"]').isVisible(), false, 'Wissen steht schon in der Tab-Leiste');
    await shot(page, '846-handy-mehr-als-blatt');
    await touch(line([200, box.y + 14], [200, box.y + 260], 10));
    await page.waitForTimeout(500);
    assert.equal(await page.evaluate(() => document.getElementById('app').classList.contains('menu-open')), false, 'weggezogen');
  });

  await step('Lange auf einen Chat drücken: Aktionsblatt; Löschen fragt in einem Blatt von unten nach', async () => {
    await page.locator('.tabbar .tab.more').tap();
    await page.waitForTimeout(500);
    const row = page.locator('.sidebar .conv').first();
    await row.scrollIntoViewIfNeeded();
    const rb = await row.boundingBox();
    await hold(rb.x + 60, rb.y + rb.height / 2, 650);
    await page.locator('.action-sheet').waitFor();
    assert.deepEqual(await page.locator('.action-sheet .action-row').allInnerTexts(), ['Öffnen', 'Umbenennen', 'Löschen']);
    await page.waitForTimeout(450);
    const sheet = await page.locator('.action-sheet').boundingBox();
    assert.equal(Math.round(sheet.y + sheet.height), 874, 'Aktionsblatt unten');
    assert.ok(sheet.width >= 400);
    await shot(page, '847-handy-lange-druecken-aktionen');
    await page.locator('.action-row', { hasText: 'Löschen' }).tap();
    await page.locator('.modal:not(.action-sheet)').waitFor();
    await page.waitForTimeout(450);
    const confirm = await page.locator('.modal').boundingBox();
    assert.equal(Math.round(confirm.y + confirm.height), 874, 'Rückfrage als Blatt unten');
    const buttons = await page.locator('.modal-actions .btn').evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().width)));
    assert.ok(buttons.every((w) => w > 340), 'große Knöpfe über die ganze Breite');
    await shot(page, '848-handy-rueckfrage-als-blatt');
    // nach unten wegziehen = Abbrechen
    await touch(line([200, confirm.y + 20], [200, confirm.y + 240], 8));
    await page.waitForTimeout(400);
    assert.equal(await page.locator('.overlay').count(), 0, 'weggezogen, nichts gelöscht');
  });

  await step('Benachrichtigungen als Blatt; keine Textauswahl auf Bedienelementen, Felder ohne Zoom', async () => {
    await page.locator('.sidebar .bell').tap();
    await page.locator('.popover').waitFor();
    await page.waitForTimeout(400);
    const pop = await page.locator('.popover').boundingBox();
    assert.equal(Math.round(pop.y + pop.height), 874);
    await shot(page, '849-handy-benachrichtigungen-blatt');
    await page.mouse.click(200, 120);
    const css = await page.evaluate(() => ({
      tab: getComputedStyle(document.querySelector('.tab')).userSelect,
      btn: getComputedStyle(document.querySelector('.btn')).webkitTouchCallout ?? 'none',
      viewport: document.querySelector('meta[name="viewport"]').content,
    }));
    assert.equal(css.tab, 'none');
    assert.match(css.viewport, /maximum-scale=1/);
  });

  await step('Dunkles Design', async () => {
    const dark = await phone({ theme: 'dark' });
    await go(dark.page, '#/team');
    await dark.page.getByRole('heading', { name: 'AI Team', exact: true }).waitFor();
    await dark.page.waitForTimeout(900);
    await shot(dark.page, '850-handy-dunkel-team');
    await dark.page.locator('.tabbar .tab.more').tap();
    await dark.page.waitForTimeout(500);
    await shot(dark.page, '851-handy-dunkel-mehr');
    assert.deepEqual(dark.errors, []);
    await dark.context.close();
  });

  await step('Am Rechner bleibt es beim Gewohnten: Seitenleiste, Dialog in der Mitte, keine Kopfleiste', async () => {
    const desk = await browser.newPage({ viewport: { width: 1440, height: 900 }, storageState: await context.storageState(), locale: 'de-DE' });
    await desk.goto(`${BASE}/#/wissen`);
    await desk.getByRole('heading', { name: 'Wissen', exact: true }).waitFor();
    assert.equal(await desk.locator('.appbar').isVisible(), false);
    assert.equal(await desk.locator('.tabbar').isVisible(), false);
    assert.ok((await desk.locator('.sidebar').boundingBox()).x < 40, 'Seitenleiste links');
    await desk.locator('.conv').first().hover();
    await desk.locator('.conv').first().getByTitle('Unterhaltung löschen').click();
    const m = await desk.locator('.modal').boundingBox();
    assert.ok(m.y > 100 && m.y + m.height < 800, 'Dialog in der Mitte');
    await desk.keyboard.press('Escape');
    await desk.close();
  });

  assert.deepEqual(errors, []);
  await context.close();
  console.log(`\n${passed} Schritte bestanden`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
