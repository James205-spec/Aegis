// Oberflächentest „Verkehrskameras“ (2026-12-12): vom Widget „Adresse in 3D“ auf der Startseite zur Kamerasuche,
// Umkreis erweitern, ganze Stadt, Kamera öffnen (Livebild, vor/zurück), Video (London), frühere Suchen per langem
// Drücken, Dorf ohne Kameras, Handy. 0.80.0: München-Schnellwahl, Kamerawand, Diashow, Merkliste, Widget
// „Lieblingskameras“, Hamburger Standorte ohne Bild, Trafikverket (Stockholm). Alle Quellen sind nachgestellt
// (tests/kamera_fixtures.py).
//   node e2e/verkehrskameras.mjs        (Screenshots 1070–1078, 1080–1087)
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
const work = mkdtempSync(join(tmpdir(), 'aegis-kameras-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const HAFEN = 'Hafenstraße 1, 20457 Hamburg';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_verkehrskameras.py')], {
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
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422|502/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = page, tall = false) => { // tall: höheres Fenster, damit die ganze 3D-Ansicht draufpasst
    if (tall) await page.setViewportSize({ width: 1480, height: 1240 });
    await page.waitForTimeout(400);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
    if (tall) await page.setViewportSize({ width: 1480, height: 1000 });
  };
  const still = async (p = page, view = { azimuth: -24, elevation: 48 }) => { // Standbild, Karte geladen
    await p.waitForFunction(() => document.querySelector('.vk-viewer')?.ready?.(), null, { timeout: 8000 });
    if (view) await p.locator('.vk-viewer').evaluate((el, v) => el.setView(v), view);
    await p.locator('.vk-viewer button[title="Automatisch drehen"]').evaluate((b) => { if (b.getAttribute('aria-pressed') === 'true') b.click(); });
  };
  const summary = () => page.locator('.vk-summary h2').innerText();
  const tilesLoaded = async (p, n) => {
    try {
      await p.waitForFunction((count) => [...document.querySelectorAll('.vk-tile-img')].filter((i) => i.naturalWidth > 0).length >= Math.min(count, document.querySelectorAll('.vk-tile').length || count), n, { timeout: 20000 });
    } catch (error) {
      const info = await p.evaluate(() => ({ tiles: document.querySelectorAll('.vk-tile').length, loaded: [...document.querySelectorAll('.vk-tile-img')].filter((i) => i.naturalWidth > 0).length,
        bad: document.querySelectorAll('.vk-tile.bad').length, errs: [...document.querySelectorAll('.vk-tile-err')].map((e) => e.title) }));
      throw new Error(`${error.message} ${JSON.stringify(info)}`);
    }
  };

  console.log('Ægis Verkehrskameras');
  await step('Konto, Windy-Schlüssel, Widget „Adresse in 3D“ mit Hafenstraße – Knopf „Verkehrskameras“', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1',
      windy_webcams_api_key: 'windy-test-key', trafikverket_api_key: 'tv-test-key', tfnsw_api_key: 'nsw-test-key',
      verkehrskameras_schnellwahl: ['München', 'Großraum München | Marienplatz, München | 25 km', 'München und Umland | Marienplatz, München | 50 km',
        'Mittlerer Ring | Petuelring, München | 5 km', 'Flughafen München | Flughafen München | 5 km', 'Freising', 'Starnberg'].join('\n') });
    await call('POST', '/e2e/startseite');
    const lay = await call('GET', '/start/layout');
    const items = lay.items.filter((i) => i.widget !== 'firmensitz_3d');
    items.splice(1, 0, { id: 'adr3d', widget: 'firmensitz_3d', size: 'w' });
    await call('PUT', '/start/layout', { items });
    await call('POST', '/start/adresse3d', { address: HAFEN });
    await page.goto(`${BASE}/#/start`);
    const widget = page.locator('.sg-item[data-widget="firmensitz_3d"]');
    await widget.locator('canvas.site-canvas').waitFor();
    const button = widget.locator('a.wg-addr-cams');
    assert.equal(await button.getAttribute('title'), 'Verkehrskameras in der Nähe');
    await widget.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelector('.sg-item[data-widget="firmensitz_3d"] .site-view')?.ready?.());
    await widget.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 36, zoom: 1.05 }));
    await widget.locator('button[title="Automatisch drehen"]').evaluate((b) => { if (b.getAttribute('aria-pressed') === 'true') b.click(); });
    await button.hover();
    await shot('1070-widget-knopf-verkehrskameras', widget);
  });

  await step('Knopf öffnet die Kamerasuche um die Adresse (2 km), 3D-Ansicht mit Kamerapunkten und Liste', async () => {
    await page.locator('.sg-item[data-widget="firmensitz_3d"] a.wg-addr-cams').click();
    await page.locator('.vk-page h1').waitFor();
    assert.equal(await page.locator('.vk-page .page-head h1').innerText(), 'Verkehrskameras');
    assert.equal(await page.locator('.vk-page a.back').getAttribute('href'), '#/start');
    await page.locator('.vk-summary h2').waitFor();
    assert.match(await summary(), /^\d+ öffentliche Kameras im Umkreis von 2 km um Hafenstraße 1, 20457 Hamburg$/);
    assert.match(page.url(), /#\/verkehrskameras\?suche=[0-9a-f]+$/);
    const rows = await page.locator('.vk-row').count();
    assert.ok(rows >= 3, `${rows} Kameras`);
    assert.equal(await page.locator('.vk-viewer .segmented button.active').innerText(), 'Karte');
    const sources = await page.locator('.vk-sources').innerText();
    assert.ok(sources.includes('Windy Webcams') && sources.includes('Autobahn GmbH') && sources.includes('seit März 2022'), sources);
    await still();
    await shot('1071-verkehrskameras-umkreis', page, true);
  });

  await step('Umkreis erweitern (5 km) und ganze Stadt Hamburg', async () => {
    const before = await page.locator('.vk-row').count();
    await page.getByRole('button', { name: 'Umkreis auf 5 km erweitern' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('5 km'));
    const after = await page.locator('.vk-row').count();
    assert.ok(after > before, `${before} → ${after}`);
    assert.equal(await page.locator('.vk-radii .chip-btn.active').innerText(), '5 km');
    await page.getByRole('button', { name: 'Ganzen Ort Hamburg' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('im ganzen Ort Hamburg'));
    assert.equal(await page.locator('.vk-form .segmented button.active').innerText(), 'Ganzer Ort');
    assert.ok(await page.locator('.vk-radii').isHidden(), 'Umkreis-Auswahl nur bei „Umkreis“');
    await still(page);
    await shot('1072-verkehrskameras-ganze-stadt', page, true);
  });

  await step('Kamera öffnen: Livebild, Stand, vor/zurück, Link zum Anbieter', async () => {
    await page.locator('.vk-row').first().click();
    const sheet = page.locator('.modal.vk-sheet');
    await sheet.waitFor();
    await page.waitForFunction(() => document.querySelector('.vk-live-img')?.naturalWidth > 0, null, { timeout: 8000 });
    assert.match(await sheet.locator('header h2').innerText(), /^1\. /);
    assert.ok((await sheet.locator('.vk-live-stamp').innerText()).startsWith('Stand '));
    assert.equal(await sheet.getByRole('button', { name: 'Vorherige' }).isDisabled(), true);
    assert.ok(await sheet.getByRole('link', { name: 'Beim Anbieter' }).count());
    await shot('1073-kamera-offen');
    await sheet.getByRole('button', { name: 'Nächste' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-sheet header h2')?.textContent.startsWith('2. '));
    await page.waitForFunction(() => document.querySelector('.vk-live-img')?.naturalWidth > 0, null, { timeout: 8000 });
    await sheet.locator('.sheet-close').click();
    await sheet.waitFor({ state: 'detached' });
  });

  await step('London: TfL-Kamera mit Video', async () => {
    await page.locator('.vk-input').fill('London');
    await page.locator('.vk-input').press('Enter');
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('im ganzen Ort London'));
    await page.locator('.vk-row', { hasText: 'Trafalgar Sq' }).click();
    const sheet = page.locator('.modal.vk-sheet');
    await page.waitForFunction(() => document.querySelector('.vk-live-img')?.naturalWidth > 0, null, { timeout: 8000 });
    assert.ok((await sheet.innerText()).includes('TfL JamCams'));
    await sheet.getByRole('button', { name: 'Video' }).click();
    assert.match(await sheet.locator('video').getAttribute('src'), /\/video$/);
    await sheet.locator('.sheet-close').click();
  });

  await step('Frühere Suchen: lange drücken (Rechtsklick) → Aktionsblatt', async () => {
    const chip = page.locator('.vk-recent .chip-btn', { hasText: 'Hamburg' }).first();
    await chip.click({ button: 'right' });
    const sheet = page.locator('.action-sheet');
    await sheet.waitFor();
    const text = await sheet.innerText();
    assert.ok(text.includes('Öffnen') && text.includes('Neu suchen') && text.includes('Aus der Liste entfernen'), text);
    await shot('1074-fruehere-suchen');
    await sheet.getByText('Öffnen').click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('Hamburg'));
  });

  await step('Dorf ohne Kameras: verständlicher Hinweis mit Wegen weiter', async () => {
    await page.locator('.vk-form .segmented button', { hasText: 'Ganzer Ort' }).click();
    await page.locator('.vk-input').fill('Dörpstedt');
    await page.getByRole('button', { name: 'Kameras zeigen' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.startsWith('Keine'));
    assert.ok((await page.locator('.vk-empty').innerText()).includes('keine öffentlichen Kameras'));
    assert.ok(await page.getByRole('button', { name: 'Umgebung dazunehmen' }).count());
    await still();
    await shot('1075-dorf-ohne-kameras');
  });

  await step('Unbekannter Ort: Hinweis im Formular', async () => {
    await page.locator('.vk-input').fill('Atlantis');
    await page.locator('.vk-input').press('Enter');
    await page.locator('.vk-status.bad').waitFor();
    assert.ok((await page.locator('.vk-status').innerText()).includes('nicht finden'));
  });

  await step('Hamburg: Kameras der Verkehrsleitzentrale nur als Standort', async () => {
    await page.locator('.vk-form .segmented button', { hasText: 'Umkreis' }).click();
    await page.locator('.vk-radii .chip-btn', { hasText: /^2 km$/ }).click();
    await page.locator('.vk-input').fill(HAFEN);
    await page.locator('.vk-input').press('Enter');
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('Umkreis von 2 km um Hafenstraße'));
    const spot = page.locator('.vk-row', { hasText: 'Große Elbstraße / Fischmarkt' });
    assert.ok((await spot.innerText()).includes('nur Standort'));
    await spot.click();
    await page.locator('.vk-sheet .vk-live-none').waitFor();
    assert.ok((await page.locator('.vk-sheet').innerText()).includes('veröffentlicht für diese Kamera nur den Standort'));
    await page.locator('.vk-sheet .sheet-close').click();
    await page.locator('.vk-sheet').waitFor({ state: 'detached' });
  });

  await step('München per Schnellwahl, Kamerawand mit allen Livebildern', async () => {
    const quick = await page.locator('.vk-quick').innerText();
    assert.ok(['München', 'Großraum München', 'Mittlerer Ring', 'Flughafen München', 'Freising', 'Starnberg'].every((q) => quick.includes(q)), quick);
    await page.locator('.vk-quick .chip-btn', { hasText: /^München$/ }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('im ganzen Ort München'));
    await page.locator('.vk-views button', { hasText: 'Kamerawand' }).click();
    await page.locator('.vk-wall').waitFor();
    const rows = await call('GET', '/verkehrskameras');
    const withImage = rows.current.cameras.filter((c) => c.has_image).length;
    assert.ok(withImage >= 8, `${withImage} Kameras mit Bild`);
    assert.equal(await page.locator('.vk-wall .vk-tile').count(), Math.min(24, withImage));
    assert.ok((await page.locator('.vk-wall').innerText()).includes('Petueltunnel'));
    await page.setViewportSize({ width: 1480, height: 1240 });
    await page.locator('.vk-views').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await tilesLoaded(page, 8);
    await page.locator('.page-head').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('1080-kamerawand-muenchen', page, true);
  });

  await step('Diashow: Kamera-Fenster wechselt von selbst zur nächsten Kamera', async () => {
    await page.locator('.vk-wall-head').getByRole('button', { name: 'Diashow' }).click();
    const sheet = page.locator('.modal.vk-sheet');
    await sheet.waitFor();
    await page.waitForFunction(() => document.querySelector('.vk-live-img')?.naturalWidth > 0, null, { timeout: 8000 });
    assert.equal(await sheet.locator('.vk-slides').getAttribute('aria-pressed'), 'true');
    assert.match(await sheet.locator('.vk-live-stamp').innerText(), /^Diashow · Kamera 1 von \d+/);
    const first = await sheet.locator('header h2').innerText();
    await page.waitForFunction((t) => document.querySelector('.vk-sheet header h2')?.textContent !== t, first, { timeout: 12000 });
    await page.waitForFunction(() => document.querySelector('.vk-live-img')?.naturalWidth > 0, null, { timeout: 8000 });
    assert.match(await sheet.locator('.vk-live-stamp').innerText(), /^Diashow · Kamera 2 von/);
    await shot('1081-diashow');
    await sheet.getByRole('button', { name: 'Diashow anhalten' }).click();
    assert.equal(await sheet.locator('.vk-slides').getAttribute('aria-pressed'), 'false');
    await sheet.locator('.sheet-close').click();
    await sheet.waitFor({ state: 'detached' });
  });

  await step('Merken: Stern im Kamera-Fenster, Merkliste als eigene Kamerawand', async () => {
    for (const index of [0, 1, 2]) {
      await page.locator('.vk-wall .vk-tile').nth(index).click();
      const sheet = page.locator('.modal.vk-sheet');
      await sheet.waitFor();
      await sheet.getByRole('button', { name: 'Merken' }).click();
      await sheet.getByRole('button', { name: 'Gemerkt' }).waitFor();
      await sheet.locator('.sheet-close').click();
      await sheet.waitFor({ state: 'detached' });
    }
    assert.equal(await page.locator('.vk-views .vk-count').innerText(), '3');
    await page.locator('.vk-views button', { hasText: 'Merkliste' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent === '3 gemerkte Kameras');
    await tilesLoaded(page, 3);
    await shot('1082-merkliste');
    await page.locator('.vk-wall .vk-tile').first().click({ button: 'right' });
    const sheet = page.locator('.action-sheet');
    await sheet.waitFor();
    assert.ok((await sheet.innerText()).includes('Von der Merkliste nehmen'));
    await page.keyboard.press('Escape');
    await sheet.waitFor({ state: 'detached' });
  });

  await step('Großraum München (25 km) in 3D, „Auch andere Webcams“ und Trafikverket (Stockholm)', async () => {
    await page.locator('.vk-views button', { hasText: '3D-Karte' }).click();
    await page.locator('.vk-quick .chip-btn', { hasText: 'Großraum München' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('Umkreis von 25 km um Marienplatz, München'));
    const list = await page.locator('.vk-list').innerText();
    assert.ok(list.includes('A8 Kreuz München-Süd') && list.includes('A99 Kreuz München-Nord'), list);
    await still(page, { azimuth: -24, elevation: 52 });
    await shot('1083-grossraum-muenchen', page, true);
    // nur Verkehrskameras und wenige Treffer: Knopf für die übrigen öffentlichen Webcams
    await page.locator('.vk-check input').uncheck();
    await page.locator('.vk-quick .chip-btn', { hasText: 'Flughafen München' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('Flughafen München'));
    await page.getByRole('button', { name: 'Auch andere Webcams zeigen' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-list')?.textContent.includes('Vorfeld Terminal 2'));
    assert.ok(await page.locator('.vk-check input').isChecked());
    await page.locator('.vk-form .segmented button', { hasText: 'Ganzer Ort' }).click();
    await page.locator('.vk-input').fill('Stockholm');
    await page.locator('.vk-input').press('Enter');
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('im ganzen Ort Stockholm'));
    const sources = await page.locator('.vk-sources').innerText();
    assert.ok(sources.includes('Trafikverket') && sources.includes('3 Kameras'), sources);
  });

  await step('München und Umland (50 km) mit allen öffentlichen Webcams', async () => {
    await page.locator('.vk-check input').check();
    await page.locator('.vk-quick .chip-btn', { hasText: 'München und Umland' }).click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('Umkreis von 50 km um Marienplatz, München'));
    const list = await page.locator('.vk-list').innerText();
    assert.ok(list.includes('Starnberger See') && list.includes('Freising: Domberg') && list.includes('Flughafen München'), list);
    assert.ok(list.includes('Webcam') || (await page.locator('.vk-badge.web').count()) > 0);
    await still(page, { azimuth: -24, elevation: 60 });
    await shot('1087-muenchen-umland-alle-webcams', page, true);
  });

  await step('Startseiten-Widget „Lieblingskameras“ mit Livebildern', async () => {
    const lay = await call('GET', '/start/layout');
    const items = lay.items.filter((i) => i.widget !== 'lieblingskameras');
    items.splice(1, 0, { id: 'lkam', widget: 'lieblingskameras', size: 'w' });
    await call('PUT', '/start/layout', { items });
    await page.goto(`${BASE}/#/start`);
    const widget = page.locator('.sg-item[data-widget="lieblingskameras"]');
    await widget.locator('.wg-cams .vk-tile').first().waitFor();
    await widget.scrollIntoViewIfNeeded();
    assert.equal(await widget.locator('.vk-tile').count(), 3);
    await tilesLoaded(page, 3);
    await shot('1084-widget-lieblingskameras', widget);
    await widget.locator('.vk-tile').first().click();
    await page.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent === '3 gemerkte Kameras');
    assert.match(page.url(), /#\/verkehrskameras(\?suche=[0-9a-f]+)?$/);
  });

  await step('Hell: Seite mit Hamburg', async () => {
    const light = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'light', locale: 'de-DE' });
    await light.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    const tab = await light.newPage();
    tab.on('pageerror', (error) => errors.push(error.message));
    const recent = (await call('GET', '/verkehrskameras')).recent.find((r) => r.label === 'Hamburg' && r.mode === 'umkreis');
    await tab.goto(`${BASE}/#/verkehrskameras?suche=${recent.id}`);
    await tab.locator('.vk-summary h2').waitFor();
    await still(tab);
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '1076-verkehrskameras-hell.png'), animations: 'disabled' });
    await tab.locator('.vk-quick .chip-btn', { hasText: /^München$/ }).click();
    await tab.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('im ganzen Ort München'));
    await tab.locator('.vk-views button', { hasText: 'Kamerawand' }).click();
    await tilesLoaded(tab, 6);
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '1085-kamerawand-muenchen-hell.png'), animations: 'disabled' });
    await light.close();
  });

  await step('Handy: Suche, 3D, Liste, Kamera als Blatt von unten, 16 px im Feld', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    const tab = await phone.newPage();
    tab.on('pageerror', (error) => errors.push(error.message));
    await tab.goto(`${BASE}/#/verkehrskameras?ort=${encodeURIComponent(HAFEN)}`);
    await tab.locator('.vk-summary h2').waitFor();
    assert.equal(await tab.locator('.vk-input').evaluate((el) => getComputedStyle(el).fontSize), '16px');
    const width = await tab.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= 390 + 1, `nicht seitlich verschiebbar (${width})`);
    await still(tab);
    await tab.locator('.vk-viewer').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await tab.waitForTimeout(500);
    await tab.screenshot({ path: join(SHOTS, '1077-handy-verkehrskameras.png'), animations: 'disabled' });
    await tab.locator('.vk-row').first().tap();
    await tab.waitForFunction(() => document.querySelector('.vk-live-img')?.naturalWidth > 0, null, { timeout: 8000 });
    await tab.waitForTimeout(500);
    await tab.screenshot({ path: join(SHOTS, '1078-handy-kamera-offen.png'), animations: 'disabled' });
    await tab.locator('.vk-sheet .sheet-close').tap();
    await tab.locator('.vk-sheet').waitFor({ state: 'detached' });
    await tab.locator('.vk-quick .chip-btn', { hasText: /^München$/ }).tap();
    await tab.waitForFunction(() => document.querySelector('.vk-summary h2')?.textContent.includes('im ganzen Ort München'));
    await tab.locator('.vk-views button', { hasText: 'Kamerawand' }).tap();
    const phoneWidth = await tab.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(phoneWidth <= 390 + 1, `Kamerawand nicht seitlich verschiebbar (${phoneWidth})`);
    await tab.locator('.vk-views').evaluate((el) => { el.scrollIntoView({ block: 'start' }); el.closest('main, .main, body')?.scrollBy?.(0, -90); });
    await tilesLoaded(tab, 4);
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '1086-handy-kamerawand-muenchen.png'), animations: 'disabled' });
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
