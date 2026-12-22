// Oberflächentest 0.65.0: KI-Agenten zuverlässig beenden. „Abbrechen“ hält den Auftrag samt Tiefenrecherche sofort
// an (nichts rechnet im Hintergrund weiter), „Jetzt abschließen“ hört auf und gibt die Akte mit dem bisherigen Stand ab.
//   node e2e/abbrechen.mjs
//
// OSINT-Quellen, lokales Modell und Internet sind nachgestellt (e2e/serve_team.py).
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8893';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-abbruch-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const TARGET = 'Polarstern Logistik GmbH';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  // langsames Modell: die Tiefenrecherche läuft lange genug, um sie mitten im Modellaufruf abzubrechen
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_BACKGROUND: '0', AEGIS_CHAT_DELAY: '0.6' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await sleep(150);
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
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(400);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const until = async (fn, what, timeout = 120000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const value = await fn();
      if (value) return value;
      if (Date.now() > end) throw new Error(`Zeitüberschreitung: ${what}`);
      await sleep(300);
    }
  };

  console.log('Ægis: KI-Agenten zuverlässig beenden');
  let vera;
  await step('Konto, OSINT, lokales Modell, Takt des KI-Teams', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    await call('POST', '/e2e/team');
    vera = (await call('GET', '/team')).agents.find((a) => a.name === 'Vera');
    assert.ok(vera);
  });

  const give = async (target) => {
    const task = await call('POST', `/team/agents/${vera.id}/tasks`, { kind: 'firma', target, hours: 1, note: 'Rahmenvertrag Lagerlogistik 2027' });
    await until(async () => (await call('GET', `/team/tasks/${task.id}`)).phase === 'tief', 'Tiefenrecherche läuft');
    return task.id;
  };

  let taskId; let researchId;
  await step('Vera arbeitet: Standardprüfung fertig, Tiefenrecherche läuft', async () => {
    taskId = await give(TARGET);
    researchId = (await call('GET', `/team/tasks/${taskId}`)).research_id;
    assert.ok(researchId);
    await until(async () => (await call('GET', `/osint/tiefenrecherche/${researchId}`)).status === 'laeuft', 'Recherche rechnet');
    await page.goto(`${BASE}/#/team`);
    const row = page.locator('.task-row', { hasText: TARGET });
    await row.waitFor();
    await row.getByRole('button', { name: 'Abbrechen' }).waitFor();
    await shot(page, '880-vera-arbeitet-abbrechen');
  });

  await step('Abbrechen: Auftrag und Tiefenrecherche halten sofort an', async () => {
    const row = page.locator('.task-row', { hasText: TARGET });
    const clicked = Date.now();
    await row.getByRole('button', { name: 'Abbrechen' }).click();
    await page.getByText('Auftrag abgebrochen – alle Arbeiten daran sind gestoppt.').waitFor();
    await shot(page, '881-abgebrochen-alles-gestoppt');
    const task = await call('GET', `/team/tasks/${taskId}`);
    assert.equal(task.status, 'abgebrochen');
    const deep = await until(async () => { const r = await call('GET', `/osint/tiefenrecherche/${researchId}`); return r.status === 'abgebrochen' && r; }, 'Recherche abgebrochen', 5000);
    assert.ok(Date.now() - clicked < 5000, 'endet sofort, nicht erst nach dem laufenden Modellaufruf');
    const before = deep.counts;
    await sleep(3000);
    const after = await call('GET', `/osint/tiefenrecherche/${researchId}`);
    assert.deepEqual(after.counts, before, 'im Hintergrund läuft nichts weiter');
    const again = await call('GET', `/team/tasks/${taskId}`);
    assert.equal(again.status, 'abgebrochen', 'bleibt abgebrochen');
    assert.ok(!again.akte_id, 'keine Akte');
    assert.match(again.steps.map((s) => s.text).join(' '), /Abgebrochen – Ægis hat alle Arbeiten/);
  });

  let second;
  await step('Jetzt abschließen: Vera hört auf und gibt die Akte mit dem bisherigen Stand ab', async () => {
    second = await give('Nordwind Spedition AG');
    await page.goto(`${BASE}/#/team`);
    const row = page.locator('.task-row', { hasText: 'Nordwind Spedition AG' });
    await row.getByRole('button', { name: 'Jetzt abschließen' }).click();
    await page.getByText('Vera schließt jetzt ab und gibt ab, was da ist.').waitFor();
    await page.reload();
    const stopping = page.locator('.task-row', { hasText: 'Nordwind Spedition AG' });
    if (await stopping.count()) {
      await stopping.getByText('schließt gerade ab …').waitFor({ timeout: 3000 }).catch(() => {});
      await shot(page, '882-schliesst-gerade-ab');
    }
    const done = await until(async () => { const t = await call('GET', `/team/tasks/${second}`); return t.status === 'fertig' && t; }, 'Akte fertig', 120000);
    assert.ok(done.akte_id);
    await page.goto(`${BASE}/#/akten/${done.akte_id}`);
    await page.getByText(/Kurzfazit/).first().waitFor();
    await shot(page, '883-akte-nach-abschliessen');
  });

  await step('Handy: Abbrechen in der Auftragszeile', async () => {
    const third = await give('Möwe Reederei KG');
    const mobile = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await mobile.addCookies((await context.cookies()).map((c) => ({ ...c })));
    const phone = await mobile.newPage();
    await phone.goto(`${BASE}/#/team`);
    const row = phone.locator('.task-row', { hasText: 'Möwe Reederei KG' });
    await row.waitFor();
    await row.getByRole('button', { name: 'Abbrechen' }).click();
    await phone.getByText('Auftrag abgebrochen – alle Arbeiten daran sind gestoppt.').waitFor();
    await shot(phone, '884-handy-abgebrochen');
    assert.equal((await call('GET', `/team/tasks/${third}`)).status, 'abgebrochen');
    await mobile.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join('\n')}`);
  console.log(`\n${passed} Schritte bestanden – Screenshots 880–884 in docs/screenshots/ (882 nur, wenn das Abschließen sichtbar dauert)`);
} catch (error) {
  console.error(error);
  console.error(serverLog.split('\n').slice(-40).join('\n'));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
