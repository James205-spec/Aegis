// Oberflächentest „Startseite zum Selbstgestalten“: Standard-Startseite mit 3D-KI-Gehirn (Training läuft), Bearbeiten-
// Modus (Katalog, hinzufügen, Größe, verschieben, entfernen), Vorlagen „Kommandozentrale“ und „Zahlen & Diagramme“,
// Speichern über Neuladen hinweg, Zurücksetzen; hell und auf dem Handy.
// Seit 2026-12-08 auch: Darstellung je Widget (Diagrammart, Farbe, Symbol), kleine Widgets ohne Überlappungen,
// Kennzahlen mit Verlauf, Farbwelten.
//   node e2e/startseite.mjs        (Screenshots 580–589, 960–967)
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
const PORT = process.env.AEGIS_E2E_PORT || '8857';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-startseite-'));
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
  const shot = async (name, opts = {}) => {
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };

  const layout = () => call('GET', '/start/layout');
  const until = async (check, what) => {
    for (let i = 0; i < 40; i += 1) { if (await check()) return; await page.waitForTimeout(150); }
    assert.fail(`nicht eingetreten: ${what}`);
  };
  const widgets = () => page.locator('.sg-item').evaluateAll((list) => list.map((el) => el.dataset.widget));

  console.log('Ægis Startseite');
  await step('Konto, KI-Team, Feintuning (Training läuft), Wissen, Kosten, Akten, Radar und Aufgaben anlegen', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1' });
    await call('POST', '/e2e/startseite');
    await page.goto(`${BASE}/#/start`);
    await page.locator('.start-hello h1').waitFor();
  });

  await step('Standard-Startseite: Begrüßung, KI-Gehirn in 3D mit Bereichen und Training, Team-Orbit, Läuft gerade', async () => {
    assert.deepEqual((await widgets()).slice(0, 5), ['begruessung', 'wissensnetz', 'ki_gehirn', 'team_orbit', 'leitstand']);
    const brain = page.locator('.sg-item[data-widget="ki_gehirn"]');
    await brain.locator('canvas.w3d-canvas').waitFor();
    const text = await brain.innerText();
    // Modell unter seinem Anzeigenamen (Katalog: „Qwen3 8B“), die Kennung steht im Tooltip
    assert.equal(await brain.locator('.w3d-stats strong').first().getAttribute('title'), 'qwen3:8b');
    for (const part of ['Neuronen', 'Code', 'Werkzeuge', 'Sprache & Charakter', 'Wissen', 'Regeln & Sicherheit', '63 %']) assert.ok(text.includes(part), part);
    await page.waitForTimeout(300); // erstes Bild: sobald der Canvas seine Größe kennt (nächster Frame)
    const lit = await brain.locator('canvas').evaluate((c) => {
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
      let n = 0; for (let i = 0; i < d.length; i += 16) if (d[i] + d[i + 1] + d[i + 2] > 240) n += 1; return n;
    });
    assert.ok(lit > 200, `Gehirn gezeichnet (${lit} helle Punkte)`);
    assert.equal(await page.locator('.sg-item[data-widget="leitstand"] .live-item').count(), 3);
    assert.ok(await page.locator('.sg-item[data-widget="team"] .start-member').count() >= 4, 'Team-Liste');
    await page.waitForTimeout(900);
    await shot('580-startseite-standard');
    await brain.scrollIntoViewIfNeeded();
    await brain.screenshot({ path: join(SHOTS, '581-ki-gehirn-3d.png') });
  });

  await step('Gestalten: Katalog nach Kategorien, Diagramm hinzufügen, Größe wechseln, verschieben, entfernen', async () => {
    await page.locator('.sg-edit').click();
    await page.locator('.start.editing .sg-tools').first().waitFor();
    await page.getByRole('button', { name: 'Widget hinzufügen' }).first().click();
    const dialog = page.locator('.modal');
    for (const cat of ['3D-Ansichten', 'Diagramme', 'Arbeiten']) await dialog.locator('.sg-cat h3', { hasText: cat }).waitFor();
    assert.ok(await dialog.locator('.sg-card[data-widget="netz_3d"]').isVisible(), 'Admin sieht Ægis-Netz');
    await shot('582-katalog');
    await dialog.locator('.sg-card[data-widget="aktivitaet"] button').click();
    await page.locator('.sg-item[data-widget="aktivitaet"] .wg-heat-cell').first().waitFor();
    await until(async () => (await layout()).items.some((i) => i.widget === 'aktivitaet'), 'hinzugefügt und gespeichert');
    const act = page.locator('.sg-item[data-widget="aktivitaet"]');
    await act.locator('.sg-size').click();
    assert.ok((await act.getAttribute('class')).includes('sg-w'), 'Größe Breit');
    await until(async () => (await layout()).items.find((i) => i.widget === 'aktivitaet').size === 'w', 'Größe gespeichert');
    // ganz nach vorn schieben (Pfeil) und per Ziehen am Griff vor das KI-Gehirn
    for (let i = 0; i < 12; i += 1) await act.getByRole('button', { name: 'Nach vorn' }).click();
    assert.equal((await widgets())[0], 'aktivitaet');
    const grip = page.locator('.sg-item[data-widget="aktivitaet"] .sg-grip');
    const target = await page.locator('.sg-item[data-widget="ki_gehirn"]').boundingBox();
    const from = await grip.boundingBox();
    await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
    await page.mouse.down();
    await page.mouse.move(target.x + target.width * 0.7, target.y + target.height / 2, { steps: 12 });
    await page.mouse.up();
    await page.waitForTimeout(700);
    const order = await widgets();
    assert.ok(order.indexOf('aktivitaet') > order.indexOf('begruessung'), `gezogen: ${order.join(',')}`);
    await until(async () => (await layout()).items.map((i) => i.widget).join() === order.join(), 'Reihenfolge gespeichert');
    await page.locator('.sg-item[data-widget="im_blick"]').getByRole('button', { name: /entfernen/ }).click();
    await until(async () => !(await layout()).items.some((i) => i.widget === 'im_blick'), 'entfernt');
    await page.locator('.sg-item[data-widget="aktivitaet"]').scrollIntoViewIfNeeded();
    await shot('583-gestalten');
    await page.locator('.sg-done').click();
    await page.reload();
    await page.locator('.sg-item[data-widget="aktivitaet"].sg-w .wg-heat-cell').first().waitFor();
    assert.equal(await page.locator('.sg-item[data-widget="im_blick"]').count(), 0);
  });

  await step('Vorlage „Kommandozentrale“: 3D-Ansichten vorn', async () => {
    await page.locator('.sg-edit').click();
    await page.getByRole('button', { name: 'Vorlagen' }).click();
    await page.locator('.sg-preset[data-preset="kommandozentrale"]').click();
    await page.locator('.sg-item[data-widget="netz_3d"] canvas').waitFor();
    for (const w of ['ki_gehirn', 'team_orbit', 'kosten_3d', 'netz_3d', 'wissen_galaxie']) assert.equal(await page.locator(`.sg-item[data-widget="${w}"] canvas.w3d-canvas`).count(), 1, w);
    await page.locator('.sg-done').click();
    assert.match(await page.locator('.sg-item[data-widget="wissen_galaxie"]').innerText(), /81 Dokumente/);
    await page.waitForTimeout(1200);
    await page.setViewportSize({ width: 1480, height: 2050 });
    await page.waitForTimeout(800);
    await shot('584-kommandozentrale');
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  await step('Vorlage „Zahlen & Diagramme“: Kosten, Ringe, Kalender, Säulen, Balken', async () => {
    await call('PUT', '/start/layout', { preset: 'zahlen' });
    await page.reload();
    await page.locator('.sg-item[data-widget="kosten_verlauf"] .wg-line').waitFor();
    await page.locator('.sg-item[data-widget="kennzahlen"] .wg-kpi-tile').first().waitFor();
    assert.ok(await page.locator('.sg-item[data-widget="kennzahlen"] .wg-kpi-tile').count() >= 3, 'Kennzahlen');
    await page.locator('.sg-item[data-widget="kosten_anbieter"] .wg-donut-seg').first().waitFor();
    assert.equal(await page.locator('.sg-item[data-widget="aufgaben_status"] .wg-donut-seg').count(), 3);
    assert.equal(await page.locator('.sg-item[data-widget="akten_verlauf"] path[fill]').count() > 4, true);
    assert.equal(await page.locator('.sg-item[data-widget="wissen_umfang"] .wg-hbar').count(), 3);
    assert.ok(await page.locator('.sg-item[data-widget="radar_trend"] path[fill]').count() > 10, 'Radar gestapelt');
    // Tooltip im Kostenverlauf
    const chart = page.locator('.sg-item[data-widget="kosten_verlauf"] .wg-svg');
    const box = await chart.boundingBox();
    await page.mouse.move(box.x + box.width * 0.8, box.y + box.height / 2);
    await page.locator('.sg-item[data-widget="kosten_verlauf"] .wg-tip:not([hidden])').waitFor();
    assert.match(await page.locator('.sg-item[data-widget="kosten_verlauf"] .wg-tip').innerText(), /€/);
    await page.setViewportSize({ width: 1480, height: 1500 });
    await page.mouse.move(box.x + box.width * 0.8, box.y + box.height / 2);
    await page.waitForTimeout(500);
    await shot('585-zahlen-diagramme');
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  // Überlappen sich zwei Beschriftungen einer Achse oder liegen die Werkzeuge über Titel/Symbol?
  const overlaps = () => page.evaluate(() => {
    const hit = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
    const out = [];
    document.querySelectorAll('.sg-item').forEach((item) => {
      const labels = [...item.querySelectorAll('text.wg-axis')].map((t) => t.getBoundingClientRect());
      labels.forEach((a, i) => labels.slice(i + 1).forEach((b) => { if (hit(a, b)) out.push(`${item.dataset.widget}: Achse`); }));
      const box = item.getBoundingClientRect();
      labels.forEach((a) => { if (a.right > box.right + 1 || a.left < box.left - 1) out.push(`${item.dataset.widget}: Beschriftung ragt heraus`); });
      const tools = item.querySelector('.sg-tools');
      const head = item.querySelector('.sg-head h2');
      if (tools && head && getComputedStyle(tools).display !== 'none' && hit(tools.getBoundingClientRect(), head.getBoundingClientRect())) out.push(`${item.dataset.widget}: Werkzeuge über dem Titel`);
    });
    return [...new Set(out)];
  });

  await step('Kleine Widgets (KI-Radar, Akten …): Beschriftungen und Werkzeuge stecken nicht ineinander', async () => {
    await call('PUT', '/start/layout', { items: ['radar_trend', 'akten_verlauf', 'kosten_anbieter', 'aufgaben_status', 'wissen_umfang', 'meine_aufgaben', 'kennzahlen', 'leitstand']
      .map((widget) => ({ widget, size: 's' })) });
    for (const width of [1920, 1366, 1180]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.reload();
      await page.locator('.sg-item[data-widget="radar_trend"] text.wg-axis').first().waitFor();
      await page.waitForTimeout(400);
      assert.deepEqual(await overlaps(), [], `ohne Gestalten bei ${width}px`);
      await page.locator('.sg-edit').click();
      await page.waitForTimeout(300);
      assert.deepEqual(await overlaps(), [], `beim Gestalten bei ${width}px`);
      if (width === 1366) await shot('960-kleine-widgets-gestalten');
      await page.locator('.sg-done').click();
    }
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  await step('Darstellung: Diagrammart, Farbe und Symbol je Widget, gespeichert und nach dem Neuladen da', async () => {
    await call('PUT', '/start/layout', { preset: 'zahlen' });
    await page.reload();
    await page.locator('.sg-item[data-widget="radar_trend"] .wg-svg').waitFor();
    await page.locator('.sg-edit').click();
    await page.locator('.sg-item[data-widget="radar_trend"] .sg-look').click();
    const dialog = page.locator('.modal');
    for (const name of ['Säulen', 'Fläche', 'Linie', 'Punkte', 'Radial']) await dialog.locator('.sg-look-variants button', { hasText: name }).waitFor();
    await dialog.locator('[data-variant="radial"]').click();
    await page.locator('.sg-item[data-widget="radar_trend"] .wg-radial').waitFor();
    await dialog.locator('[data-color="glut"]').click();
    await dialog.locator('[data-icon="rocket"]').click();
    await page.waitForTimeout(500);
    await shot('961-darstellung-dialog');
    await dialog.getByRole('button', { name: 'Fertig' }).click();
    await until(async () => {
      const hit = (await layout()).items.find((i) => i.widget === 'radar_trend');
      return hit.variant === 'radial' && hit.color === 'glut' && hit.icon === 'rocket';
    }, 'Darstellung gespeichert');
    await page.locator('.sg-done').click();
    await page.reload();
    const radar = page.locator('.sg-item[data-widget="radar_trend"]');
    await radar.locator('.wg-radial').waitFor();
    assert.equal(await radar.evaluate((el) => el.style.getPropertyValue('--series-1').trim()), '#f07a2e', 'eigene Farbe am Widget');
    assert.equal(await radar.getAttribute('data-variant'), 'radial');
  });

  await step('Alle neuen Diagrammarten zeichnen: Halbring, Kuchen, Balken, Kacheln, Fläche, Punkte, Aufsummiert, Kennzahlen', async () => {
    await call('PUT', '/start/layout', { items: [
      { widget: 'kennzahlen', size: 'w' },
      { widget: 'radar_trend', size: 's', variant: 'radial' }, { widget: 'kosten_anbieter', size: 's', variant: 'halbring', color: 'glut' },
      { widget: 'aufgaben_status', size: 's', variant: 'kuchen' }, { widget: 'wissen_umfang', size: 's', variant: 'kacheln', icon: 'rocket' },
      { widget: 'radar_trend', size: 'm', variant: 'flaeche', color: 'polar' }, { widget: 'kosten_verlauf', size: 'm', variant: 'kumuliert' },
      { widget: 'akten_verlauf', size: 'm', variant: 'punkte', color: 'amethyst' }, { widget: 'aktivitaet', size: 'm', variant: 'punkte' },
      { widget: 'aufgaben_status', size: 'm', variant: 'balken' }, { widget: 'kennzahlen', size: 'm', variant: 'linien', color: 'ozean' }] });
    await page.setViewportSize({ width: 1480, height: 2000 });
    await page.reload();
    await page.locator('.wg-gauge-seg').first().waitFor();
    for (const sel of ['.wg-radial', '.wg-pie-seg', '.wg-waffle i', '.wg-pbar i', '.wg-flaeche .wg-layer', '.wg-dot-mark', '.wg-heat-cell.dot', '.wg-kpis.linien .wg-spark']) {
      assert.ok(await page.locator(sel).count() > 0, sel);
    }
    assert.ok(await page.locator('.sg-item[data-widget="wissen_umfang"] .sg-head path').first().getAttribute('d').then((d) => d.startsWith('M5 15c')), 'Symbol Rakete');
    await page.waitForTimeout(700);
    assert.deepEqual(await overlaps(), []);
    await shot('962-diagrammarten');
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  await step('Farbwelt: „Farben“ beim Gestalten, gilt sofort, gespeichert für alle Geräte, Profil → Anzeige', async () => {
    const accent = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim());
    const before = await accent();
    await page.locator('.sg-edit').click();
    await page.locator('.sg-farben').click();
    await page.locator('.modal .farbwelt[data-farbwelt="smaragd"]').click();
    await until(async () => (await call('GET', '/farbwelt')).current === 'smaragd', 'Farbwelt gespeichert');
    assert.notEqual(await accent(), before);
    assert.equal(await accent(), '#4fe0a2');
    await page.locator('.modal').getByRole('button', { name: 'Fertig' }).click();
    await page.locator('.sg-done').click();
    // ein anderes Gerät ohne gespeicherte Wahl bekommt sie vom Server
    await page.evaluate(() => localStorage.removeItem('aegis-farbwelt'));
    await page.reload();
    await page.locator('.sg-item').first().waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.farbwelt), 'smaragd');
    await page.waitForTimeout(700);
    await shot('963-farbwelt-smaragd');
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.goto(`${BASE}/#/profil`);
    await page.locator('#farbwelt .farbwelt').first().waitFor();
    assert.equal(await accent(), '#03704f', 'Akzent hell');
    assert.equal(await page.locator('#farbwelt .farbwelt').count(), 9);
    await page.locator('#farbwelt').scrollIntoViewIfNeeded();
    await page.locator('#farbwelt .farbwelt[data-farbwelt="glut"]').click();
    await until(async () => (await call('GET', '/farbwelt')).current === 'glut', 'Glut gespeichert');
    await page.waitForTimeout(500);
    await shot('964-farbwelt-profil-hell');
    await call('PUT', '/farbwelt', { farbwelt: 'aegis' });
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; localStorage.setItem('aegis-farbwelt', 'aegis'); });
    await page.goto(`${BASE}/#/start`);
    await page.locator('.sg-item').first().waitFor();
  });

  await step('Hell: Diagramme in Hell, 3D bleibt auf dunklem Grund', async () => {
    await call('PUT', '/start/layout', { items: [
      { widget: 'begruessung', size: 'w' }, { widget: 'ki_gehirn', size: 'm' }, { widget: 'kosten_verlauf', size: 'm' },
      { widget: 'aufgaben_status', size: 'm' }, { widget: 'akten_verlauf', size: 'm' }] });
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.reload();
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.locator('.sg-item[data-widget="aufgaben_status"] .wg-donut-seg').first().waitFor();
    await page.waitForTimeout(900);
    await shot('586-startseite-hell');
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  });

  await step('Zurücksetzen bringt die Standard-Startseite zurück', async () => {
    await page.locator('.sg-edit').click();
    await page.getByRole('button', { name: 'Zurücksetzen' }).click();
    await page.locator('.modal .btn.danger').click();
    await page.waitForFunction(() => document.querySelectorAll('.sg-item').length === 11);
    assert.equal((await layout()).custom, false);
    await page.locator('.sg-done').click();
  });

  await step('Handy: eine Spalte, KI-Gehirn, Gestalten ohne seitliches Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const tab = await phone.newPage();
    await tab.goto(`${BASE}/`);
    await tab.getByLabel('E-Mail').fill(ADMIN.email);
    await tab.getByLabel('Passwort').fill(ADMIN.password);
    await tab.getByRole('button', { name: 'Anmelden' }).click();
    await tab.locator('.start-hello h1').waitFor();
    await tab.locator('.sg-item[data-widget="ki_gehirn"] canvas').waitFor();
    assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'kein seitliches Scrollen');
    await tab.locator('.sg-item[data-widget="ki_gehirn"]').scrollIntoViewIfNeeded();
    await tab.waitForTimeout(900);
    await tab.screenshot({ path: join(SHOTS, '587-handy-startseite.png'), animations: 'disabled' });
    await tab.locator('.sg-edit').click();
    await tab.locator('.sg-tools').first().waitFor();
    assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Gestalten ohne seitliches Scrollen');
    await tab.waitForTimeout(400);
    await tab.screenshot({ path: join(SHOTS, '588-handy-gestalten.png'), animations: 'disabled' });
    await tab.locator('.sg-item[data-widget="team_orbit"] .sg-look').click();
    await tab.locator('.modal .sg-look-icons button').first().waitFor();
    await tab.waitForTimeout(500);
    await tab.screenshot({ path: join(SHOTS, '965-handy-darstellung.png'), animations: 'disabled' });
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
