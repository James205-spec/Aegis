// Oberflächentest Feintuning 0.48: Ein Klick auf „Training starten“ ist genau ein Training, und ein Abbruch auf einem
// anderen Gerät (iPhone über den Pi) stoppt das Training auf dem Mac wirklich.
//   node e2e/feintuning-einmal.mjs
//
// Hardware, Ollama und mlx-lm sind nachgestellt (e2e/serve_finetune.py, e2e/fake_mlx.py) – kein Mac, kein Download.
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
const PORT = process.env.AEGIS_E2E_PORT || '8857';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-einmal-'));
const ADMIN = { name: 'Alex Berger', email: 'alex@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_finetune.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 120; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) {
    console.error(`  ✗ ${name}`);
    if (process.env.AEGIS_E2E_DEBUG) await globalThis.debugShot?.();
    throw error;
  }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  globalThis.debugShot = () => page.screenshot({ path: join(work, 'fehler.png'), fullPage: true }).then(() => console.error(`Bildschirm: ${join(work, 'fehler.png')}`));
  const shot = (name, opts = {}, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const top = async (loc, offset = 70) => { await loc.evaluate((el, off) => { el.style.scrollMarginTop = `${off}px`; el.scrollIntoView({ block: 'start' }); }, offset); await page.waitForTimeout(350); };

  console.log('Ægis Feintuning – ein Training je Start, Abbrechen auf jedem Gerät');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('POST', '/finetune', { delay: '0.08' }, '/e2e');
  const dataset = await call('POST', '/finetune/presets/deutsch-werkzeuge', {});
  let jobId;

  await step('Doppelklick auf „Training starten“ legt genau ein Training an', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${dataset.id}`);
    const start = page.locator('.ft-summary .btn.primary');
    await start.waitFor();
    await page.locator('.ft-summary .ft-big').waitFor();
    // Zwei Klicks unmittelbar hintereinander (wie ein Doppelklick auf dem Trackpad)
    await start.evaluate((el) => { el.click(); el.click(); });
    await start.dblclick({ force: true }).catch(() => {});
    await page.waitForURL(/#\/feintuning\/training\/[a-f0-9]{12}$/);
    jobId = page.url().split('/').pop();
    const meta = await call('GET', '/finetune/meta');
    assert.equal(meta.jobs.length, 1, JSON.stringify(meta.jobs.map((j) => j.id)));
    for (let i = 0; i < 80; i += 1) {
      const job = await call('GET', `/finetune/jobs/${jobId}`);
      if (job.status === 'laeuft' && (job.progress.train || []).length > 3) break;
      await new Promise((r) => setTimeout(r, 250));
    }
    await page.goto(`${BASE}/#/feintuning`);
    const jobs = page.locator('.ft-jobs');
    await jobs.waitFor();
    assert.equal(await jobs.locator('> *').count(), 1);
    await top(page.locator('.section-title', { hasText: 'Trainings' }), 90);
    await shot('440-ein-training-je-start');
  });

  await step('Auf dem iPhone abgebrochen: der Mac hört auf, die Seite zeigt „Abgebrochen“', async () => {
    await page.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await page.locator('.ft-live').waitFor();
    await page.waitForTimeout(1200);
    await call('POST', '/finetune', { stop_from: { job: jobId } }, '/e2e');
    let job;
    for (let i = 0; i < 60; i += 1) {
      job = await call('GET', `/finetune/jobs/${jobId}`);
      if (job.status === 'abgebrochen' && !job.running_here) break;
      await new Promise((r) => setTimeout(r, 250));
    }
    assert.equal(job.status, 'abgebrochen');
    assert.equal(job.running_here, false, 'der Mac trainiert noch');
    const before = job.progress.iteration;
    await page.waitForTimeout(2500);
    assert.equal((await call('GET', `/finetune/jobs/${jobId}`)).progress.iteration, before, 'Training lief weiter');
    assert.ok(before < job.progress.iters, 'Training war schon fertig');
    await page.locator('.badge, .pill', { hasText: 'Abgebrochen' }).first().waitFor();
    await page.getByRole('button', { name: 'Fortsetzen' }).waitFor();
    await shot('441-abgebrochen-auf-anderem-geraet');
  });

  await step('Handy: abgebrochenes Training', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await mobile.locator('.ft-live').waitFor();
    await mobile.waitForTimeout(500);
    await mobile.screenshot({ path: join(SHOTS, '442-handy-abgebrochen.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'waagrecht scrollbar');
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
