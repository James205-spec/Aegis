// Oberflächentest „Querverbindungen“: Firmenprüfung ohne bekannte Website – Ægis findet die Website selbst, liest das
// versteckte Impressum, baut das 3D-Modell aus den strukturierten Daten und verfolgt Telefonnummer, Anschrift,
// E-Mail-Domain und Website-Fotos quer über die Werkzeuge. Dazu das Lade-Rädchen der tiefen Personenprüfung.
// Aufruf:  node e2e/trails.mjs        (Screenshots nach docs/screenshots/170-…176-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8817';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-trails-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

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
  const api = (method, path, data) => context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
  const shot = async (name, target) => {
    if (target) await target.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.mouse.move(5, 5);
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const panelOf = (name) => page.locator('section.panel', { has: page.getByRole('heading', { name }) });

  await step('Konto, Handelsregister-Schlüssel, Rückwärtssuche und Sanktionslisten', async () => {
    assert.equal((await api('POST', '/auth/setup', ADMIN)).status(), 200);
    const saved = await api('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      openregister_api_key: 'test-or-key', google_vision_api_key: 'test-vision-key', search_provider: 'duckduckgo' });
    assert.equal(saved.status(), 200, await saved.text());
    assert.equal((await api('POST', '/osint/sanctions/refresh?wait=1')).status(), 200);
  });

  await step('Firmenprüfung ohne Website: Ægis findet sie über die Websuche und das Impressum', async () => {
    await page.goto(`${BASE}/#/recherche`);
    await page.getByPlaceholder('Firma, Person, Domain, E-Mail oder IP-Adresse').fill('Kranich Kühltransporte GmbH');
    await page.getByText('Erkannt: Firmenprüfung').waitFor();
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    const trails = panelOf('Querverbindungen – die Werkzeuge ergänzen sich');
    await trails.waitFor({ timeout: 60000 });
    const text = await trails.innerText();
    for (const part of ['Website gefunden: kranich-kuehltransporte.example', 'Kranich Holding GmbH', 'Eisvogel Transporte GmbH',
      'Möwe Express UG', 'dieselbe Firma', 'verbundene Firma', 'andere Firma']) assert.ok(text.includes(part), part);
    assert.match(await panelOf(/^Spuren – weiter graben/).innerText(), /Kranich Holding GmbH HRB 40100[\s\S]*Eisvogel Transporte GmbH/);
    await shot('170-osint-website-selbst-gefunden');
    await shot('171-osint-querverbindungen', trails);
    const sites = trails.locator('h4', { hasText: 'Websites und ihre Impressen' });
    await shot('172-osint-querverbindungen-websites', sites);
  });

  await step('Impressum ohne Anschrift: Standort und 3D-Modell aus den strukturierten Daten der Website', async () => {
    const imprint = panelOf('Impressum');
    assert.match(await imprint.innerText(), /Hafenkante 7[\s\S]*Das Impressum nennt keine Anschrift – sie stammt aus: Strukturierte Daten der Website/);
    await shot('173-osint-impressum-anschrift-aus-website', imprint);
    const canvas = page.locator('.site-panel canvas, .scene canvas, canvas').first();
    await canvas.waitFor({ timeout: 20000 });
    await page.waitForTimeout(1500);
    await shot('174-osint-3d-aus-website-anschrift', canvas);
  });

  await step('Handy: Querverbindungen', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    const trails = panelOf('Querverbindungen – die Werkzeuge ergänzen sich');
    await trails.waitFor({ timeout: 20000 });
    await shot('175-handy-querverbindungen', trails);
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= 392, `keine waagerechte Scrollleiste (${width}px)`);
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  await step('Personenprüfung „schnell und tief“: das Lade-Rädchen bleibt klein', async () => {
    const response = await api('POST', '/osint/cases?wait=1', { kind: 'personcheck', target: 'Hanna Wendelmoor', purpose: 'geschaeftspartner',
      note: 'Pachtvertrag Hofstelle', options: { mode: 'beides', legitimate: true } });
    assert.equal(response.status(), 200, await response.text());
    const done = await response.json();
    // Zustand „schnelles Ergebnis da, tiefe Recherche läuft“ nachstellen – so sieht man das Rädchen in Ruhe
    await page.route(`**/api/osint/cases/${done.id}`, async (route) => {
      const real = await (await route.fetch()).json();
      real.status = 'laeuft';
      if (real.result) real.result.phase = 'schnell';
      if (real.result?.sections?.person) real.result.sections.person.phase = 'schnell';
      real.progress = { steps: [{ id: 'register', label: 'Handelsregister: Personensuche', state: 'fertig' },
        { id: 'companies', label: 'Firmen der Person im Detail', state: 'läuft' }, { id: 'websearch', label: 'Erwähnungen im Netz und Zeitungsarchiv', state: 'läuft' }] };
      await route.fulfill({ json: real });
    });
    await page.goto(`${BASE}/#/recherche/${done.id}`);
    const callout = page.locator('.deep-running');
    await callout.waitFor({ timeout: 20000 });
    const box = await callout.locator('.spinner').boundingBox();
    assert.ok(box && box.width <= 18 && box.height <= 18, `Rädchen ${JSON.stringify(box)}`);
    await callout.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '176-tiefe-suche-raedchen.png'), animations: 'disabled',
      clip: await callout.evaluate((el) => { const r = el.getBoundingClientRect(); return { x: Math.max(0, r.x - 24), y: Math.max(0, r.y - 60), width: Math.min(r.width + 48, 1480), height: r.height + 220 }; }) });
    await page.unroute(`**/api/osint/cases/${done.id}`);
  });

  assert.deepEqual(errors, [], `Fehler in der Browser-Konsole:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden. Screenshots: docs/screenshots/170-…176-…`);
} catch (error) {
  console.error(error);
  console.error(log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
