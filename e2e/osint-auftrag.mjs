// Oberflächentest „Auftrag geben“ mit Anhaltspunkten: großes Fenster, Ort mit Kartensuche, Websites (soziale
// Netzwerke markiert), Firma und Geburtsjahr bei Personen, weitere Hinweise – dazu das OSINT-Formular mit Websites.
//   node e2e/osint-auftrag.mjs        (Screenshots 480–484)
//
// OSINT-Quellen, Karte und lokales Modell sind nachgestellt (e2e/serve_team.py).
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
const work = mkdtempSync(join(tmpdir(), 'aegis-auftrag-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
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
  const context = await browser.newContext({ viewport: { width: 1480, height: 1080 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const settle = async () => { await page.mouse.move(5, 5); await page.waitForTimeout(450); };

  console.log('Ægis – Auftrag mit Anhaltspunkten');
  await step('Konto, OSINT, lokales Modell – Vera ist im Team', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    const overview = await call('GET', '/team');
    assert.ok(overview.agents.find((a) => a.name === 'Vera'), 'Vera ist vorkonfiguriert');
  });

  const posted = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/api\/team\/agents\/[^/]+\/tasks$/.test(request.url())) posted.push(request.postDataJSON());
  });

  await step('Person: großes Fenster, Ort auf der Karte, Websites, Firma, Geburtsjahr, weitere Hinweise', async () => {
    await page.goto(`${BASE}/#/team`);
    await page.locator('.team-card', { hasText: 'Vera' }).getByRole('button', { name: 'Auftrag geben' }).click();
    const dialog = page.getByRole('dialog', { name: 'Auftrag an Vera' });
    await dialog.waitFor();
    const width = await dialog.evaluate((el) => el.getBoundingClientRect().width);
    assert.ok(width >= 1000, `Das Fenster ist jetzt breit (${width} px)`);
    await dialog.getByRole('radio', { name: 'Person' }).click();
    await dialog.getByLabel('Person', { exact: true }).fill('Hanna Wendelmoor');
    await dialog.getByRole('radio', { name: '4 Std.' }).click();
    await dialog.getByLabel(/Anlass/).fill('Pachtvertrag Hofstelle, Verhandlung am 28.11.');
    const hints = dialog.locator('.mission-hints');
    assert.match(await hints.innerText(), /Anhaltspunkte[\s\S]*Wohn- oder Arbeitsort[\s\S]*Websites, auf denen die Person öffentlich zu finden ist[\s\S]*Firma der Person[\s\S]*Geburtsjahr[\s\S]*Weitere Anhaltspunkte/);
    await hints.getByLabel('Ort').fill('Dörpstedt');
    await hints.getByRole('button', { name: 'Auf der Karte suchen' }).click();
    await hints.locator('.hint-map img').waitFor();
    await hints.locator('.hint-map img').evaluate((img) => img.complete || new Promise((r) => { img.onload = r; img.onerror = r; }));
    assert.match(await hints.locator('.hint-map-label').innerText(), /Dörpstedt/);
    await hints.getByLabel('Website').fill('landfrauen-treene.example/vorstand linkedin.com/in/hanna-wendelmoor');
    await hints.getByLabel('Website').press('Enter');
    assert.equal(await hints.locator('.hint-site').count(), 2);
    assert.equal(await hints.locator('.hint-site.blocked').count(), 1, 'LinkedIn wird markiert, nicht gelesen');
    await hints.getByLabel('Firma der Person').fill('Wendelmoor Landtechnik GmbH');
    await hints.getByLabel('Geburtsjahr').fill('1979');
    await hints.getByLabel('Weitere Anhaltspunkte').fill('Kassenwartin im Landfrauenverein Treene, führt mit ihrem Bruder den Landtechnik-Betrieb.');
    await settle();
    await page.screenshot({ path: join(SHOTS, '480-auftrag-person-anhaltspunkte.png'), animations: 'disabled' });
    await dialog.getByRole('button', { name: 'Auftrag geben' }).click();
    await page.getByText(/Vera: Verstanden – Person Hanna Wendelmoor/).waitFor();
    const body = posted.at(-1);
    assert.equal(body.kind, 'person');
    assert.equal(body.hints.ort, 'Dörpstedt');
    assert.equal(body.hints.location.name, 'Dörpstedt');
    assert.ok(body.hints.location.radius_km >= 2);
    assert.deepEqual(body.hints.websites, ['landfrauen-treene.example/vorstand', 'linkedin.com/in/hanna-wendelmoor']);
    assert.equal(body.hints.firma, 'Wendelmoor Landtechnik GmbH');
    assert.equal(body.hints.geburtsjahr, '1979');
    assert.match(body.hints.weitere, /Landfrauenverein/);
  });

  await step('Firma: Sitz und Websites, keine Personenfelder', async () => {
    await page.waitForFunction(() => !document.querySelector('.overlay'));
    await page.locator('.team-card', { hasText: 'Vera' }).getByRole('button', { name: 'Auftrag geben' }).click();
    const dialog = page.getByRole('dialog', { name: 'Auftrag an Vera' });
    await dialog.getByRole('radio', { name: 'Firma' }).click();
    await dialog.getByLabel('Firma', { exact: true }).fill('Polarstern Logistik GmbH');
    await dialog.getByRole('radio', { name: '2 Std.', exact: true }).click();
    await dialog.getByLabel(/Anlass/).fill('Rahmenvertrag Lagerlogistik 2027');
    const hints = dialog.locator('.mission-hints');
    assert.match(await hints.innerText(), /Sitz oder Ort[\s\S]*Bekannte Websites/);
    assert.equal(await hints.getByLabel('Firma der Person').count(), 0);
    await hints.getByLabel('Ort').fill('Hamburg');
    await hints.getByLabel('Website').fill('polarstern-logistik.example');
    await hints.getByRole('button', { name: 'Hinzufügen' }).click();
    await hints.getByLabel('Weitere Anhaltspunkte').fill('Lager in Rostock, früher „Polarstern Spedition“.');
    await settle();
    await page.screenshot({ path: join(SHOTS, '481-auftrag-firma-anhaltspunkte.png'), animations: 'disabled' });
    await dialog.getByRole('radio', { name: 'IP' }).click();
    assert.match(await hints.innerText(), /Weitere Anhaltspunkte/);
    assert.equal(await hints.getByLabel('Website').count(), 0, 'Bei IP-Adressen gibt es keine Websites');
    await dialog.getByRole('radio', { name: 'Frei' }).click();
    assert.equal(await dialog.locator('.mission-hints').count(), 0, 'Freier Auftrag ohne Anhaltspunkte');
    await dialog.getByRole('button', { name: 'Abbrechen' }).click();
  });

  await step('OSINT-Formular der Personenprüfung fragt nach Websites', async () => {
    await page.goto(`${BASE}/#/recherche?art=personcheck&name=${encodeURIComponent('Hanna Wendelmoor')}`);
    const label = page.getByText('Websites, auf denen die Person öffentlich zu finden ist (optional)');
    await label.waitFor();
    await page.getByPlaceholder(/landfrauen-treene\.de\/vorstand/).fill('landfrauen-treene.example/vorstand');
    await label.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await settle();
    await page.screenshot({ path: join(SHOTS, '482-osint-person-websites.png'), animations: 'disabled' });
  });

  await step('Handy: Auftrag mit Anhaltspunkten untereinander', async () => {
    const mobileContext = await browser.newContext({ ...devices['iPhone 14'], colorScheme: 'dark', locale: 'de-DE' });
    await mobileContext.addCookies(await context.cookies());
    const mobile = await mobileContext.newPage();
    await mobile.goto(`${BASE}/#/team`);
    await mobile.locator('.team-card', { hasText: 'Vera' }).getByRole('button', { name: 'Auftrag geben' }).click();
    const dialog = mobile.getByRole('dialog', { name: 'Auftrag an Vera' });
    await dialog.getByRole('radio', { name: 'Person' }).click();
    await dialog.getByLabel('Person', { exact: true }).fill('Hanna Wendelmoor');
    await dialog.getByLabel(/Anlass/).fill('Pachtvertrag Hofstelle, Verhandlung am 28.11.');
    const hints = dialog.locator('.mission-hints');
    await hints.getByLabel('Ort').fill('Dörpstedt');
    await hints.getByRole('button', { name: 'Auf der Karte suchen' }).click();
    await hints.locator('.hint-map img').waitFor();
    await hints.getByLabel('Website').fill('landfrauen-treene.example/vorstand');
    await hints.getByLabel('Website').press('Enter');
    const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `kein seitliches Scrollen (${overflow})`);
    await hints.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await mobile.waitForTimeout(450);
    await mobile.screenshot({ path: join(SHOTS, '483-handy-auftrag-anhaltspunkte.png'), animations: 'disabled' });
    await mobileContext.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join('\n')}`);
  console.log(`${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
