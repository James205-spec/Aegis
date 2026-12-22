// Oberflächentest „OSINT-Tiefenrecherche mit lokaler KI“: Firmenprüfung anlegen mit „Danach Tiefenrecherche“,
// die Tiefenrecherche startet nach der Prüfung von selbst, läuft live in der Recherche (Teilfragen, Suchen, Verlauf),
// endet mit Bericht und Quellen – in der Recherche, im PDF, als Markdown und in der Wissensdatenbank.
//   node e2e/tiefenrecherche.mjs        (Screenshots 208, 209, 221–223, 225)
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
const PORT = process.env.AEGIS_E2E_PORT || '8843';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-tief-'));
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
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });

  console.log('Ægis OSINT-Tiefenrecherche');
  await step('Konto, OSINT, Handelsregister, lokales Modell und Sanktionslisten', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    await call('POST', '/e2e/recherche');
    const meta = await call('GET', '/osint/meta');
    assert.equal(meta.deep.ready, true, JSON.stringify(meta.deep));
  });

  let caseId = '';
  await step('Neue Recherche: Firma prüfen und danach tief recherchieren', async () => {
    await page.goto(`${BASE}/#/recherche`);
    const form = page.locator('form.new-case');
    await form.locator('.search-field input').fill(TARGET);
    await form.getByText('Erkannt: Firmenprüfung').waitFor();
    const option = form.locator('.od-option');
    await option.getByText('Danach Tiefenrecherche mit lokaler KI').click();
    await option.getByRole('button', { name: '1 Std.', exact: true }).click();
    await option.locator('input[type=text]').fill(FOCUS);
    assert.match(await option.innerText(), /qwen3:8b/);
    await shot('208-osint-new-research-deep-research', form, 90);
    await form.getByRole('button', { name: 'Recherche starten' }).click();
    await page.waitForURL(/#\/recherche\/[\w-]+$/);
    caseId = page.url().split('/').pop();
    assert.ok(caseId);
  });

  await step('Prüfung fertig, Tiefenrecherche startet von selbst und läuft live', async () => {
    await page.locator('section.summary').waitFor({ timeout: 60000 });
    const live = page.locator('.od-live');
    await live.waitFor({ timeout: 20000 });
    assert.match(await live.innerText(), new RegExp(FOCUS.slice(0, 30)));
    await page.waitForFunction(() => {
      const text = document.querySelector('.od-live')?.innerText || '';
      const pages = Number((text.match(/(\d+) Seiten gelesen/) || [])[1] || 0);
      return pages >= 4 && document.querySelectorAll('.od-plan li.fertig').length >= 1 && document.querySelector('.od-plan li.laeuft');
    }, null, { timeout: 60000 });
    assert.match(await live.innerText(), /Läuft[\s\S]*Teilfragen[\s\S]*Verlauf/i);
    await shot('209-osint-deep-research-running', live, 150);
  });

  await step('Bericht mit Kurzfazit, Quellenmarken und Quellen – in der Recherche', async () => {
    await call('POST', '/e2e/tempo', { chat_delay: 0.05, search_pause: 0.05 });
    const done = page.locator('.od-done');
    await done.waitFor({ timeout: 120000 });
    const text = await done.innerText();
    assert.match(text, /Fertig[\s\S]*Kurzfazit[\s\S]*Polarstern Logistik GmbH wächst[\s\S]*Offene Punkte/);
    assert.ok(await done.locator('.cite').count() >= 2);
    const notes = await call('GET', '/notifications');
    assert.ok(JSON.stringify(notes).includes('Tiefenrecherche fertig'));
    const log = await call('GET', `/osint/cases/${caseId}/requests`);
    assert.ok(log.some((row) => row.source === 'tiefenrecherche'));
    assert.ok(!log.some((row) => /linkedin/.test(row.url)));
    await shot('221-osint-deep-research-report', done, 150);
  });

  await step('PDF-Bericht der Recherche enthält die Tiefenrecherche', async () => {
    const file = await call('POST', `/osint/cases/${caseId}/report`);
    const pdf = await context.request.get(`${BASE}${file.url}`);
    assert.equal(pdf.status(), 200);
    const bytes = await pdf.body();
    assert.equal(bytes.subarray(0, 4).toString(), '%PDF');
    const path = join(work, 'bericht.pdf');
    writeFileSync(path, bytes);
    let rendered = false;
    try {
      const pages = Number((execFileSync('pdfinfo', [path]).toString().match(/Pages:\s+(\d+)/) || [])[1] || 0);
      for (let p = 1; p <= pages && !rendered; p += 1) {
        const text = execFileSync('pdftotext', ['-f', String(p), '-l', String(p), path, '-']).toString();
        if (/Tiefenrecherche mit lokaler KI/.test(text) && /KURZFAZIT/.test(text)) {
          execFileSync('pdftoppm', ['-f', String(p), '-l', String(p), '-png', '-r', '110', '-singlefile', path, join(SHOTS, '225-osint-pdf-tiefenrecherche')]);
          rendered = true;
        }
      }
      assert.ok(rendered, 'Abschnitt „Tiefenrecherche mit lokaler KI“ im PDF nicht gefunden');
    } catch (error) {
      if (error.code === 'ENOENT') console.log('    (pdftoppm fehlt – PDF-Seite nicht gerendert)'); else throw error;
    }
  });

  await step('Bericht in die Wissensdatenbank, Übersicht „Tiefenrecherchen“', async () => {
    await call('POST', '/kb', { name: 'Lieferanten', description: 'Prüfberichte' });
    await page.locator('.od-done').getByRole('button', { name: 'In Wissensdatenbank' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Ablegen' }).click();
    await page.getByText('Abgelegt in „Lieferanten“').waitFor();
    await quiet();
    // eine zweite Recherche mit laufender Tiefenrecherche für die Übersicht
    await call('POST', '/e2e/tempo', { chat_delay: 1.2, search_pause: 1 });
    const other = await call('POST', '/osint/cases?wait=1', { kind: 'domain', target: 'polarstern-logistik.example', purpose: 'lieferantenpruefung', options: {} });
    const second = await call('POST', `/osint/cases/${other.id}/tiefenrecherche`, { question: 'Wer betreibt die Website polarstern-logistik.example und seit wann?', minutes: 120 });
    await page.goto(`${BASE}/#/recherche/tief`);
    const list = page.locator('.od-list');
    await list.locator('.od-list-link').nth(1).waitFor();
    await page.waitForFunction(() => document.querySelector('.od-list')?.innerText.includes('Läuft'), null, { timeout: 15000 });
    await page.waitForTimeout(2600);
    assert.match(await list.innerText(), /Polarstern Logistik GmbH[\s\S]*polarstern-logistik\.example|polarstern-logistik\.example[\s\S]*Polarstern Logistik GmbH/);
    await shot('222-osint-tiefenrecherchen-liste', page.locator('.list-tabs'), 20);
    await call('POST', `/osint/tiefenrecherche/${second.id}/stopp`, { cancel: true });
  });

  await step('iPhone: Bericht der Tiefenrecherche in der Recherche', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.equal(login.status(), 200);
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/recherche/${caseId}`);
    const done = mobile.locator('.od-done');
    await done.waitFor({ timeout: 20000 });
    await done.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await mobile.evaluate(() => window.scrollBy(0, -(document.querySelector('.jump-nav')?.offsetHeight || 0) - 24));
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '223-handy-osint-tiefenrecherche.png'), animations: 'disabled' });
    const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `Seite ist ${overflow}px zu breit`);
    await phone.close();
  });

  await step('Recherche löschen nimmt die Tiefenrecherche mit', async () => {
    const before = await call('GET', '/osint/tiefenrecherche');
    assert.ok(before.items.some((item) => item.case_id === caseId));
    await call('DELETE', `/osint/cases/${caseId}`);
    const after = await call('GET', '/osint/tiefenrecherche');
    assert.ok(!after.items.some((item) => item.case_id === caseId));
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
