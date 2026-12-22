// Oberflächentest „Linke Spalte personalisieren“: Zahnrad → Shop im Mittelteil, Funktionen per Drag & Drop oder
// Klick in die Spalte holen, sortieren, herausnehmen; neue Werkzeuge landen im Shop (nicht ungefragt in der Spalte);
// die Spalte gilt auf jedem Gerät; kleines Fenster und Handy.
//   node e2e/seitenleiste.mjs        (Screenshots 500–506)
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
const PORT = process.env.AEGIS_E2E_PORT || '8847';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-nav-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_osint.py')], {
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
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = page) => {
    await page.waitForTimeout(400);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const sideOrder = () => page.locator('.side-nav nav .nav-item').evaluateAll((links) => links.map((link) => link.dataset.nav));
  const pinned = async () => (await call('GET', '/navigation')).pinned;
  // Echtes Ziehen mit der Maus (HTML5 Drag & Drop), mit Zwischenschritten wie ein Mensch
  const drag = async (from, to, { position = 'center', hold = null } = {}) => {
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(300);
    await from.scrollIntoViewIfNeeded();
    await to.scrollIntoViewIfNeeded();
    const a = await from.boundingBox();
    const b = await to.boundingBox();
    await page.mouse.move(a.x + a.width / 2, a.y + Math.min(30, a.height / 2));
    await page.mouse.down();
    const y = position === 'top' ? b.y + 4 : position === 'bottom' ? b.y + b.height - 4 : b.y + b.height / 2;
    await page.mouse.move(a.x + a.width / 2 - 20, a.y + 40, { steps: 4 });
    await page.mouse.move(b.x + b.width / 2, y, { steps: 12 });
    if (hold) await hold();
    await page.mouse.up();
    await page.waitForTimeout(250);
  };

  console.log('Ægis Seitenleiste');
  await step('Konto anlegen, Recherche und KI-Radar an – Standard-Spalte wie bisher', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', radar_enabled: '1', social_enabled: '0' });  // WhatsApp-Agent kommt später als „neues Werkzeug“
    await page.goto(`${BASE}/#/start`);
    await page.locator('.side-nav .nav-item[data-nav="start"].active').waitFor();
    assert.deepEqual((await sideOrder()).slice(0, 6), ['start', 'chat', 'team', 'wissen', 'netz', 'recherche']);
    assert.ok(await page.locator('.gear-btn').isVisible(), 'Zahnrad neben Neuer Chat und Suche');
  });

  await step('Zahnrad: der Mittelteil wird zum Shop, die Spalte lässt sich bearbeiten', async () => {
    await page.locator('.gear-btn').click();
    await page.getByRole('heading', { name: 'Seitenleiste anpassen' }).waitFor();
    assert.match(page.url(), /#\/seitenleiste$/);
    await page.locator('.side-nav.editing').waitFor();
    assert.ok(await page.locator('.gear-btn.active').isVisible());
    assert.ok(await page.locator('.navshop-card[data-id="tiefenrecherchen"]').getByRole('button', { name: 'Hinzufügen' }).isVisible());
    assert.ok(await page.locator('.navshop-card[data-id="wissen"]').locator('.navshop-in').isVisible(), 'Angeheftetes ist markiert');
    await shot('500-seitenleiste-shop');
  });

  await step('Drag & Drop aus dem Shop: Tiefenrecherchen direkt unter Recherche', async () => {
    const card = page.locator('.navshop-card[data-id="tiefenrecherchen"]');
    const target = page.locator('.side-nav .nav-item[data-nav="recherche"]');
    await drag(card, target, {
      position: 'bottom',
      hold: async () => {
        await page.locator('.nav-item.drop-after[data-nav="recherche"]').waitFor({ timeout: 5000 });
        await shot('501-seitenleiste-ziehen');
      },
    });
    await page.locator('.side-nav .nav-item[data-nav="tiefenrecherchen"]').waitFor();
    const order = await sideOrder();
    assert.equal(order[order.indexOf('recherche') + 1], 'tiefenrecherchen');
    await page.locator('.navshop-card[data-id="tiefenrecherchen"]').locator('.navshop-in').waitFor();
    await page.waitForTimeout(300);
    const saved = await pinned();
    assert.equal(saved[saved.indexOf('recherche') + 1], 'tiefenrecherchen', 'gespeichert');
  });

  await step('Per Klick hinzufügen, per × entfernen, zurück in den Shop ziehen, umsortieren', async () => {
    await page.locator('.navshop-card[data-id="profil"]').getByRole('button', { name: 'Hinzufügen' }).click();
    await page.locator('.side-nav .nav-item[data-nav="profil"]').waitFor();
    await page.locator('.side-nav .nav-item[data-nav="auftraege"]').hover();
    await page.locator('.side-nav .nav-item[data-nav="auftraege"] .nav-remove').click();
    await page.locator('.side-nav .nav-item[data-nav="auftraege"]').waitFor({ state: 'detached' });
    // Aus der Spalte zurück in den Shop ziehen = entfernen
    await drag(page.locator('.side-nav .nav-item[data-nav="skills"]'), page.locator('.navshop-head-drop, .navshop .page-head').first(), {
      hold: async () => { await page.locator('.navshop-dropzone').waitFor(); },
    });
    await page.locator('.side-nav .nav-item[data-nav="skills"]').waitFor({ state: 'detached' });
    // Wissen nach ganz oben
    await drag(page.locator('.side-nav .nav-item[data-nav="wissen"]'), page.locator('.side-nav .nav-item[data-nav="start"]'), { position: 'top' });
    await page.waitForFunction(() => document.querySelector('.side-nav nav .nav-item')?.dataset.nav === 'wissen');
    await page.waitForTimeout(300);
    const saved = await pinned();
    assert.equal(saved[0], 'wissen');
    assert.ok(saved.includes('profil') && !saved.includes('auftraege') && !saved.includes('skills'), JSON.stringify(saved));
  });

  await step('Fertig: zurück zur Startseite mit der eigenen Spalte', async () => {
    await page.getByRole('button', { name: 'Fertig' }).click();
    await page.locator('.start-hello h1').waitFor();
    assert.equal(await page.locator('.side-nav.editing').count(), 0);
    assert.deepEqual(await sideOrder(), await pinned());
    await page.goto(`${BASE}/#/recherche/tief`);
    await page.locator('.side-nav .nav-item[data-nav="tiefenrecherchen"].active').waitFor();
    assert.equal(await page.locator('.side-nav .nav-item.active').count(), 1, 'nur der genaueste Eintrag ist aktiv');
    await page.goto(`${BASE}/#/start`);
    await page.locator('.start-hello h1').waitFor();
    await shot('502-eigene-spalte');
  });

  await step('Neues Werkzeug kommt dazu: Spalte bleibt, Neues wartet im Shop (Punkt am Zahnrad)', async () => {
    const before = await sideOrder();
    await call('PUT', '/settings', { social_enabled: '1', social_roles: 'admin' });  // WhatsApp-Agent wird eingeschaltet
    await page.reload();
    await page.locator('.side-nav .nav-item').first().waitFor();
    assert.deepEqual(await sideOrder(), before, 'eigene Spalte unverändert');
    await page.locator('.gear-btn.has-new').waitFor();
    await page.locator('.gear-btn').click();
    await page.locator('.navshop-card.is-new[data-id="whatsapp"]').waitFor();
    await page.getByRole('tab', { name: /^Neu \(\d+\)$/ }).click();
    assert.ok(await page.locator('.navshop-card').count() >= 3, 'WhatsApp, Entwürfe, Befinden');
    await shot('503-neu-im-shop');
    await drag(page.locator('.navshop-card[data-id="whatsapp"]'), page.locator('.side-nav .nav-item[data-nav="chat"]'), { position: 'bottom' });
    await page.locator('.side-nav .nav-item[data-nav="whatsapp"]').waitFor();
    await page.getByRole('button', { name: 'Fertig' }).click();
    await page.locator('.start-hello h1').waitFor();
    await page.waitForFunction(() => !document.querySelector('.gear-btn.has-new'));
    assert.equal((await call('GET', '/navigation')).new_count, 0, 'nach dem Shop nicht mehr neu');
  });

  await step('Anderes Gerät, gleiche Spalte', async () => {
    const other = await browser.newContext({ viewport: { width: 1280, height: 900 }, colorScheme: 'dark', locale: 'de-DE' });
    const tab = await other.newPage();
    await tab.goto(BASE);
    await tab.getByLabel('E-Mail').fill(ADMIN.email);
    await tab.getByLabel('Passwort').fill(ADMIN.password);
    await tab.getByRole('button', { name: 'Anmelden' }).click();
    await tab.locator('.side-nav .nav-item').first().waitFor();
    assert.deepEqual(await tab.locator('.side-nav nav .nav-item').evaluateAll((l) => l.map((x) => x.dataset.nav)), await sideOrder());
    await other.close();
  });

  await step('Kleines Fenster im Bearbeiten-Modus: Profil und Abmelden bleiben im Fenster', async () => {
    for (const [width, height] of [[1280, 720], [1180, 640]]) {
      await page.setViewportSize({ width, height });
      await page.goto(`${BASE}/#/seitenleiste`);
      await page.locator('.side-nav.editing').waitFor();
      await page.waitForTimeout(250);
      const me = await page.locator('.sidebar .me').boundingBox();
      const logout = await page.getByTitle('Abmelden').boundingBox();
      assert.ok(me && me.y + me.height <= height + 0.5, `${width}×${height}: Profil unten im Fenster`);
      assert.ok(logout && logout.x + logout.width <= width && logout.y + logout.height <= height + 0.5, `${width}×${height}: Abmelden sichtbar`);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth
        && document.documentElement.scrollHeight <= window.innerHeight + 1), `${width}×${height}: Seite scrollt nicht als Ganzes`);
      if (width === 1280) await shot('504-kleines-fenster-bearbeiten');
    }
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  await step('Hell: Shop im hellen Design', async () => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(`${BASE}/#/seitenleiste`);
    await page.getByRole('heading', { name: 'Seitenleiste anpassen' }).waitFor();
    await shot('505-seitenleiste-hell');
    await page.emulateMedia({ colorScheme: 'dark' });
  });

  await step('Handy: Deine Spalte mit Pfeilen sortieren, im Menü sichtbar', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const tab = await phone.newPage();
    tab.on('pageerror', (error) => errors.push(error.message));
    await tab.goto(BASE);
    await tab.getByLabel('E-Mail').fill(ADMIN.email);
    await tab.getByLabel('Passwort').fill(ADMIN.password);
    await tab.getByRole('button', { name: 'Anmelden' }).click();
    await tab.locator('.tabbar').waitFor();
    await tab.goto(`${BASE}/#/seitenleiste`);
    const mine = tab.locator('.navshop-mine');
    await mine.waitFor();
    const first = await mine.locator('li').first().innerText();
    await mine.locator('li').nth(1).getByTitle('Nach oben').click();
    await tab.waitForFunction((text) => !document.querySelector('.navshop-mine li')?.innerText.includes(text), first);
    assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'kein seitliches Scrollen');
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '506-handy-seitenleiste.png'), animations: 'disabled' });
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
