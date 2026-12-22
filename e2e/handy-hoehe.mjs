// Handy ohne leere Flächen (2026-12-01): In der iPhone-App (Home-Bildschirm) meldet iOS seit Version 26 die Seitenhöhe
// um die Statusleiste zu kurz – iPhone 16 Pro: Bildschirm 874 Punkte, Seite 812. Unter der Tab-Leiste blieb ein leerer
// Streifen, und die Tab-Leiste hielt darüber noch einmal Platz für die Home-Leiste frei.
// Dieser Ablauf stellt genau das nach (Fenster 402×812 auf einem 402×874-Bildschirm, Ränder für Statusleiste und
// Home-Leiste wie auf dem iPhone) und prüft, dass die App es erkennt und die Fläche nutzt – und dass sich im Browser und
// auf iPhones ohne den Fehler nichts ändert.
//   node e2e/handy-hoehe.mjs        (Prüfung + Screenshots 790–794)
// 0.62.1: Den Streifen unter der Seite malt iOS selbst ÜBER alles (Screenshot mit 0.62.0: gestreckte Oberfläche,
// Tab-Symbole halb verdeckt). Die Oberfläche endet an der gemeldeten Kante, der Streifen wird Teil der Tab-Leiste.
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
const PORT = process.env.AEGIS_E2E_PORT || '8862';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-hoehe-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const UA = devices['iPhone 15 Pro'].userAgent;
const SCREEN = { width: 402, height: 874 }; // iPhone 16 Pro in Punkten
const INSETS = { top: 62, bottom: 34 };     // Statusleiste (Dynamic Island) und Home-Leiste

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
// Ein Telefon: height = Höhe, die iOS der Seite meldet; standalone = vom Home-Bildschirm
async function phone({ height, standalone = true, theme = 'light' }) {
  const context = await browser.newContext({
    viewport: { width: SCREEN.width, height }, screen: SCREEN, deviceScaleFactor: 3, isMobile: true, hasTouch: true,
    userAgent: UA, colorScheme: theme, locale: 'de-DE',
  });
  if (standalone) await context.addInitScript(() => Object.defineProperty(navigator, 'standalone', { get: () => true }));
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Emulation.setSafeAreaInsetsOverride', { insets: INSETS });
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`${BASE}/`);
  await page.getByLabel('E-Mail').fill(ADMIN.email);
  await page.getByLabel('Passwort').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Anmelden' }).click();
  await page.locator('.tabbar').waitFor();
  await page.evaluate(() => { location.hash = '#/start'; });
  await page.waitForTimeout(900);
  return { context, page, errors };
}

const measure = (page) => page.evaluate(() => {
  const root = document.documentElement;
  const bar = document.querySelector('.tabbar');
  const tab = bar.getBoundingClientRect();
  const icons = [...bar.querySelectorAll('.tab-icon, .tab .icon')].map((el) => el.getBoundingClientRect().bottom);
  return {
    kurz: root.classList.contains('ios-kurz'), h: innerHeight, tabBottom: Math.round(tab.bottom),
    iconBottom: Math.round(Math.max(...icons)), layoutBottom: Math.round(document.querySelector('.layout').getBoundingClientRect().bottom),
    tabPad: getComputedStyle(bar).paddingBottom, tabBg: getComputedStyle(bar).backgroundColor,
    theme: document.querySelector('meta[name="theme-color"]').getAttribute('content'),
    canvas: getComputedStyle(root).backgroundColor, body: getComputedStyle(document.body).backgroundColor,
  };
});

// So zeigt es das iPhone: Seite 0–812, darüber malt iOS den Streifen 812–874 in der Hintergrundfarbe der Seite.
// cover: Höhe, ab der iOS übermalt (bei einer bildschirmhohen Seite wie in 0.62.0 liegt der Streifen auf der Seite).
async function asOnIphone(page, color, file, cover = 812) {
  const png = await page.screenshot({ animations: 'disabled' });
  const frame = await browser.newPage({ viewport: SCREEN, deviceScaleFactor: 3 });
  await frame.setContent(`<body style="margin:0;background:${color};position:relative;height:${SCREEN.height}px;overflow:hidden">
    <img style="display:block;width:${SCREEN.width}px" src="data:image/png;base64,${png.toString('base64')}">
    <div style="position:absolute;left:0;right:0;top:${cover}px;bottom:0;background:${color}">
    <i style="position:absolute;left:50%;bottom:8px;width:140px;height:5px;margin-left:-70px;border-radius:3px;background:#888"></i></div></body>`);
  await frame.waitForTimeout(100);
  await frame.screenshot({ path: join(SHOTS, `${file}.png`) });
  await frame.close();
}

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

  console.log('Handy ohne leere Flächen');
  await step('Konto und Startdaten', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/e2e/startseite');
  });

  await step('Vorher (0.62.0): bildschirmhohe Oberfläche, iOS-Streifen verdeckt die Tab-Symbole', async () => {
    const { context, page } = await phone({ height: SCREEN.height, theme: 'dark', standalone: false });
    await asOnIphone(page, '#060914', '790-handy-vorher-balken-ueber-symbolen', 812);
    await context.close();
  });

  for (const [theme, surface, rgb] of [['dark', '#151a2b', 'rgb(21, 26, 43)'], ['light', '#f7f8fb', 'rgb(247, 248, 251)']]) {
    await step(`iPhone-App mit zu kurzer Seite (${theme === 'dark' ? 'dunkel' : 'hell'}): Tab-Leiste vollständig über dem Streifen, Streifen in ihrer Farbe`, async () => {
      const { context, page, errors } = await phone({ height: 812, theme });
      const m = await measure(page);
      assert.ok(m.kurz, 'html.ios-kurz gesetzt');
      assert.equal(m.layoutBottom, 812, 'Oberfläche endet an der Kante, die iOS meldet – darunter malt iOS');
      assert.equal(m.tabBottom, 812);
      assert.ok(m.iconBottom <= 812 - 8, `Tab-Symbole ganz sichtbar (unten bei ${m.iconBottom})`);
      assert.equal(m.tabPad, '2px', 'kein Home-Leisten-Abstand – die Home-Leiste liegt im Streifen');
      assert.equal(m.tabBg, rgb, 'Tab-Leiste deckend');
      assert.equal(m.canvas, rgb, 'Seitenhintergrund = Tab-Leiste → iOS malt den Streifen in ihrer Farbe');
      assert.equal(m.body, rgb);
      assert.equal(m.theme, surface);
      const shots = theme === 'dark'
        ? [['#/start', '791-handy-nachher-startseite-dunkel'], ['#/chat', '792-handy-nachher-chat-dunkel']]
        : [['#/chat', '793-handy-nachher-chat-hell']];
      for (const [hash, file] of shots) {
        await page.evaluate((h) => { location.hash = h; }, hash);
        await page.waitForTimeout(900);
        await asOnIphone(page, m.canvas, file);
      }
      if (theme === 'dark') {
        await page.locator('.tabbar .tab').last().click(); // „Mehr“ öffnet das Blatt
        await page.waitForTimeout(600);
        const sheet = await page.evaluate(() => Math.round(document.querySelector('.sidebar').getBoundingClientRect().bottom));
        assert.equal(sheet, 812, 'Blatt endet an der Kante, der Streifen setzt es in gleicher Farbe fort');
        await asOnIphone(page, m.canvas, '794-handy-nachher-mehr');
        await page.evaluate(() => { document.documentElement.classList.remove('menu-open'); location.hash = '#/profil'; });
        const line = page.locator('.phone-viewport');
        await line.waitFor();
        await page.waitForTimeout(300);
        assert.match(await line.innerText(), /Bildschirm 874 · Seite 812 Punkte – Streifen unten als Teil der Tab-Leiste · Ægis \d+\.\d+\.\d+/);
        const bar = await page.evaluate(() => document.querySelector('.offline-bar')?.getBoundingClientRect().bottom ?? -1);
        assert.ok(bar <= 0, `Offline-Meldung ragt ${bar} px ins Bild`);
      }
      assert.deepEqual(errors, []);
      await context.close();
    });
  }

  await step('iPhone ohne den Fehler (Seite = Bildschirm): alles wie bisher', async () => {
    const { context, page } = await phone({ height: SCREEN.height });
    const m = await measure(page);
    assert.equal(m.kurz, false);
    assert.equal(m.tabPad, '34px', 'Platz für die Home-Leiste bleibt');
    assert.equal(m.tabBottom, 874);
    assert.equal(m.theme, '#e9edf7');
    await context.close();
  });

  await step('Safari im Browser (nicht vom Home-Bildschirm): keine Änderung, auch wenn die Leisten Platz brauchen', async () => {
    const { context, page } = await phone({ height: 760, standalone: false });
    const m = await measure(page);
    assert.equal(m.kurz, false);
    assert.equal(m.tabPad, '34px');
    await context.close();
  });

  console.log(`\n${passed} Schritte bestanden`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
