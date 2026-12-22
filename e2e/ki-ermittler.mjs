// Oberflächentest „KI-Ermittler“: Die OSINT-Recherche plant selbst, verteilt die Suche auf Teil-Agenten und hält den
// Suchradius ein. Beamtin ohne Handelsregister-Eintrag (Kreisverwaltung, Organigramm als PDF, Stellenausschreibung,
// Ausschuss-Niederschrift, Verein), Live-Stand der Teil-Agenten, Stellenanzeigen einer Firma, Einstellungen, Handy.
// Aufruf:  node e2e/ki-ermittler.mjs        (Screenshots 750–757)
//
// Quellen und Sprachmodell sind nachgestellt (e2e/serve_osint.py, tests/osint_scoutfixtures.py).
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8857';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-scout-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const LOCATION = { lat: 54.512, lon: 9.481, radius_km: 25, label: 'Treenburg, Kreis Treeneland', name: 'Treenburg',
  county: 'Kreis Treeneland', state: 'Schleswig-Holstein', country: 'Deutschland' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_osint.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0' },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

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
  const api = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target, block = 'start') => {
    if (target) await target.evaluate((el, b) => el.scrollIntoView({ block: b, behavior: 'instant' }), block);
    await page.mouse.move(5, 5);
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const scoutPanel = () => page.locator('section.scout-panel');

  console.log('Ægis – KI-Ermittler');
  await step('Konto, Websuche, Sanktionslisten, KI über die Mistral-API für den KI-Ermittler', async () => {
    await api('POST', '/auth/setup', ADMIN);
    await api('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      search_provider: 'duckduckgo', mistral_api_key: 'sk-e2e-mistral', osint_scout_model: 'mistral:mistral-small-latest' });
    await api('POST', '/osint/sanctions/refresh?wait=1');
  });

  let personId = '';
  await step('Formular: neues Feld „Beruf oder Behörde“', async () => {
    await page.goto(`${BASE}/#/recherche?art=personcheck&name=${encodeURIComponent('Jorinde Haverkamp')}`);
    const role = page.getByPlaceholder('z. B. Beamtin im Landratsamt, Lehrer, Polizei');
    await role.waitFor({ timeout: 20000 });
    await role.fill('Oberregierungsrätin, Kreisverwaltung');
    await shot('767-personenpruefung-beruf-behoerde', role, 'center');
  });

  await step('Beamtin ohne Registereintrag: KI plant, Teil-Agenten finden sie bei der Kreisverwaltung', async () => {
    const created = await api('POST', '/osint/cases?wait=1', { kind: 'personcheck', target: 'Jorinde Haverkamp', purpose: 'geschaeftspartner',
      note: 'Bauvoranfrage Hofstelle, Termin im Fachdienst am 4.12.', options: { mode: 'tief', legitimate: true, location: LOCATION, role: 'Oberregierungsrätin, Kreisverwaltung' } });
    personId = created.id;
    const scout = created.result.sections.scout;
    assert.equal(scout.planned_by, 'ki');
    assert.ok(scout.facts.some((f) => f.host === 'kreis-treeneland.example' && f.relation === 'sicher'));
    assert.ok(!scout.facts.some((f) => f.host === 'muenchen-blatt.example'), 'Namensvetterin außerhalb des Radius');
    await page.goto(`${BASE}/#/recherche/${personId}`);
    await scoutPanel().waitFor({ timeout: 20000 });
    const empty = page.locator('.empty-person');
    assert.match(await empty.innerText(), /Kein Eintrag im Handelsregister[\s\S]*KI-Ermittler hat \d+ Fundstellen belegt/);
    await shot('760-ki-ermittler-beamtin-ohne-register', empty, 'center');
    const text = await scoutPanel().innerText();
    for (const part of ['KI-Ermittler – selbstständige Suche', 'Plan: KI', 'mistral-small-latest', 'KI-Zusammenfassung', 'Suchradius 25 km um Treenburg',
      'Kreisverwaltung Treeneland', 'Leitet den Fachdienst Bauaufsicht', '[Telefon entfernt]', 'Stellenausschreibung', 'Fachhochschule Treenburg'])
      assert.ok(text.includes(part), part);
    assert.ok(!text.includes('04621 87-301'), 'Telefonnummer entfernt');
    await shot('761-ki-ermittler-ergebnis', scoutPanel());
    await shot('762-ki-ermittler-funde', scoutPanel().locator('h4', { hasText: 'Belegte Funde' }));
    const agents = scoutPanel().locator('details.scout-agents-box');
    if (!(await agents.evaluate((el) => el.open))) await agents.locator('summary').click();
    assert.match(await agents.innerText(), /Ratsinformationssystem des Kreises[\s\S]*Runde 2/);
    await shot('763-ki-ermittler-teil-agenten', agents);
  });

  await step('Live-Stand: welche Teil-Agenten laufen und was sie gerade tun', async () => {
    await page.route(`**/api/osint/cases/${personId}`, async (route) => {
      const real = await (await route.fetch()).json();
      real.status = 'laeuft';
      delete real.result;
      real.progress = {
        steps: [{ id: 'register', label: 'Handelsregister: Personensuche', state: 'fertig' },
          { id: 'location', label: 'Wohnorte mit dem Standort abgleichen', state: 'fertig' },
          { id: 'public', label: 'Wikidata, Presse und Lokalzeitungen', state: 'fertig' },
          { id: 'websites', label: 'Impressum, Über uns und Team', state: 'fertig' },
          { id: 'scout', label: 'KI-Ermittler: 3 von 6 Teil-Agenten fertig · 5 Funde', state: 'läuft' },
          { id: 'images', label: 'Personenbilder und Rückwärtssuche', state: 'läuft' }],
        agents: [
          { id: 'A1', title: 'Kreisverwaltung und Finanzamt', kind: 'behoerden', state: 'fertig', found: 3, round: 1, doing: '' },
          { id: 'A2', title: 'Ausschreibungen mit ihr als Ansprechpartnerin', kind: 'stellen', state: 'fertig', found: 1, round: 1, doing: '' },
          { id: 'A3', title: 'Sitzungsniederschriften', kind: 'veroeffentlichungen', state: 'läuft', found: 0, round: 1, doing: 'liest: ratsinfo-treeneland.example' },
          { id: 'A4', title: 'Vereine in Treenburg', kind: 'vereine', state: 'läuft', found: 1, round: 1, doing: 'wertet aus (eigene Sitzung)' },
          { id: 'A5', title: 'Presse', kind: 'presse', state: 'fertig', found: 0, round: 1, doing: '' },
          { id: 'A6', title: 'Wissenschaftliche Veröffentlichungen', kind: 'wissenschaft', state: 'wartet', found: 0, round: 1, doing: '' }],
      };
      await route.fulfill({ json: real });
    });
    await page.goto(`${BASE}/#/recherche`);
    await page.goto(`${BASE}/#/recherche/${personId}`);
    const live = page.locator('.scout-live');
    await live.waitFor({ timeout: 20000 });
    assert.match(await live.innerText(), /liest: ratsinfo-treeneland\.example[\s\S]*wertet aus \(eigene Sitzung\)/);
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '764-ki-ermittler-laeuft.png'), animations: 'disabled' });
    await page.unroute(`**/api/osint/cases/${personId}`);
  });

  await step('Firmenprüfung: Stellenanzeigen der Bundesagentur, Gemeinde am Sitz', async () => {
    const created = await api('POST', '/osint/cases?wait=1', { kind: 'company', target: 'Nordlicht GmbH', purpose: 'lieferantenpruefung',
      note: 'Neuer Logistikpartner', options: { domain: 'nordlicht.example' } });
    assert.equal(created.result.sections.scout.jobs.total, 3);
    await page.goto(`${BASE}/#/recherche/${created.id}`);
    await scoutPanel().waitFor({ timeout: 20000 });
    const jobs = scoutPanel().locator('.scout-jobs');
    assert.match(await jobs.innerText(), /Stellenanzeigen \(3\)[\s\S]*Hamburg \(2\)[\s\S]*Leipzig \(1\)/i);
    await shot('765-ki-ermittler-firma-stellenanzeigen', jobs, 'center');
  });

  await step('Einstellungen: KI-Ermittler mit Modell, Teil-Agenten und Suchradius', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=osint`);
    const panel = page.locator('section.panel', { has: page.getByRole('heading', { name: 'KI-Ermittler (selbstständige Suche)' }) });
    await panel.waitFor({ timeout: 20000 });
    assert.match(await panel.innerText(), /Teil-Agenten gleichzeitig[\s\S]*Suchradius bei Firmen/);
    await shot('766-ki-ermittler-einstellungen', panel, 'center');
  });

  await step('Handy: KI-Ermittler ohne waagerechte Scrollleiste', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${BASE}/#/recherche/${personId}`);
    await scoutPanel().waitFor({ timeout: 20000 });
    await shot('768-handy-ki-ermittler', scoutPanel());
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= 392, `keine waagerechte Scrollleiste (${width}px)`);
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(log.split('\n').slice(-40).join('\n'));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
