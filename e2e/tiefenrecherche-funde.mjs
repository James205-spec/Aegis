// Oberflächentest „Tiefenrecherche hält ihre Funde fest“ (0.46.0): Das lokale Modell antwortet wie ein kleines Modell
// (Notizen mit Überschriften und Fettdruck, „NICHTS“ trotz passender Seite, Abschnitte greifen nur einen Fund auf,
// Rechner fällt beim Kurzfazit aus). Trotzdem stehen alle Funde live in der Recherche, als Zwischenstand im PDF und
// am Ende vollständig im Bericht („Weitere Funde“, wörtliche Auszüge).
//   node e2e/tiefenrecherche-funde.mjs        (Screenshots 226–229)
//
// OSINT-Quellen, lokales Modell und das Internet der Tiefenrecherche sind nachgestellt (e2e/serve_tiefenrecherche.py).
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8844';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-funde-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const TARGET = 'Polarstern Logistik GmbH';
const FOCUS = 'Gibt es Hinweise auf wirtschaftliche Schwierigkeiten oder Zahlungsprobleme?';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_tiefenrecherche.py')], {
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
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = null, offset = 70) => {
    if (target) {
      await target.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
      await page.evaluate((y) => window.scrollBy(0, -y), offset);
    }
    await page.mouse.move(5, 5);
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };

  console.log('Ægis Tiefenrecherche – Funde festhalten');
  let caseId = '';
  let deepId = '';
  await step('Konto, OSINT, lokales Modell wie ein kleines Modell, fertige Firmenprüfung', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    await call('POST', '/e2e/klein', { on: true, fail_summary: true });
    await call('POST', '/e2e/tempo', { chat_delay: 0.9, search_pause: 0.6 });
    const created = await call('POST', '/osint/cases?wait=1', { kind: 'company', target: TARGET, purpose: 'lieferantenpruefung', options: {} });
    caseId = created.id;
    const deep = await call('POST', `/osint/cases/${caseId}/tiefenrecherche`, { question: FOCUS, minutes: 60 });
    deepId = deep.id;
    await call('POST', '/e2e/recherche');
  });

  await step('Funde stehen live in der Recherche – jeder mit Quelle', async () => {
    await page.goto(`${BASE}/#/recherche/${caseId}`);
    const live = page.locator('.od-live');
    await live.waitFor({ timeout: 30000 });
    await page.waitForFunction(() => document.querySelectorAll('.od-live .od-finds > .od-find-list li').length >= 5
      && document.querySelector('.od-live .od-find-list li.quote'), null, { timeout: 90000 });
    const text = await live.innerText();
    assert.match(text, /Funde bisher \(\d+\)/);
    assert.match(text, /\d+ Funde/);
    assert.ok(await live.locator('.od-find-list a.od-src').count() >= 5);
    assert.ok(!/Hier sind die wichtigsten Fakten|Ergebnisse:/.test(text), 'Einleitungen und Überschriften des Modells sind keine Funde');
    await shot('226-deep-research-findings-live', live, 130);
  });

  await step('Zwischenstand steht schon im PDF der Recherche', async () => {
    const item = await call('GET', `/osint/tiefenrecherche/${deepId}`);
    assert.equal(item.status, 'laeuft');
    assert.ok(item.draft.includes('Zwischenstand') && item.notes.length >= 5);
    const file = await call('POST', `/osint/cases/${caseId}/report`);
    const pdf = await context.request.get(`${BASE}${file.url}`);
    const bytes = await pdf.body();
    assert.equal(bytes.subarray(0, 4).toString(), '%PDF');
    const path = join(work, 'zwischenstand.pdf');
    writeFileSync(path, bytes);
    let rendered = false;
    try {
      const pages = Number((execFileSync('pdfinfo', [path]).toString().match(/Pages:\s+(\d+)/) || [])[1] || 0);
      for (let p = 1; p <= pages && !rendered; p += 1) {
        const text = execFileSync('pdftotext', ['-f', String(p), '-l', String(p), path, '-']).toString();
        if (/Zwischenstand/.test(text) && /Tiefenrecherche mit lokaler KI/.test(text)) {
          execFileSync('pdftoppm', ['-f', String(p), '-l', String(p), '-png', '-r', '110', '-singlefile', path, join(SHOTS, '228-osint-pdf-zwischenstand')]);
          rendered = true;
        }
      }
      assert.ok(rendered, 'Zwischenstand der Tiefenrecherche im PDF nicht gefunden');
    } catch (error) {
      if (error.code === 'ENOENT') console.log('    (pdftoppm fehlt – PDF-Seite nicht gerendert)'); else throw error;
    }
  });

  await step('iPhone: Funde der laufenden Tiefenrecherche', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.equal(login.status(), 200);
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/recherche/${caseId}`);
    const finds = mobile.locator('.od-live .od-finds');
    await finds.waitFor({ timeout: 20000 });
    await finds.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await mobile.evaluate(() => window.scrollBy(0, -(document.querySelector('.jump-nav')?.offsetHeight || 0) - 120));
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '229-handy-tiefenrecherche-funde.png'), animations: 'disabled' });
    const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `Seite ist ${overflow}px zu breit`);
    await phone.close();
  });

  await step('Bericht: alle Funde drin – auch was das Modell nicht aufgegriffen hat', async () => {
    await call('POST', '/e2e/tempo', { chat_delay: 0.05, search_pause: 0.05 });
    const done = page.locator('.od-done');
    await done.waitFor({ timeout: 180000 });
    const item = await call('GET', `/osint/tiefenrecherche/${deepId}`);
    assert.equal(item.status, 'fertig', item.error);
    for (const note of item.notes) assert.ok(item.report.includes(note.text), `Fund fehlt im Bericht: ${note.text}`);
    const text = await done.innerText();
    assert.match(text, /Kurzfazit[\s\S]*belegte Funde[\s\S]*Weitere Funde/);
    assert.match(text, /Auszug: „/);
    await shot('227-deep-research-report-all-findings', done.locator('.od-report :is(h1,h2,h3,h4)').first(), 150);
  });

  await step('Keine Fehler in der Konsole', async () => {
    assert.deepEqual(errors, []);
  });
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
