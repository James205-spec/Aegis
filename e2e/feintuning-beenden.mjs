// Oberflächentest Feintuning 0.64: vorzeitig beenden und trotzdem verschmelzen, Hänger überstehen (neu ansetzen ab dem
// Zwischenstand), alle Trainingsdaten eines Modells (auch OSINT beim Weitertrainieren) und die Ablage auf dem Rechner.
//   node e2e/feintuning-beenden.mjs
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
const PORT = process.env.AEGIS_E2E_PORT || '8891';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ftend-'));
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
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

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
  const text = (sel) => page.locator(sel).first().innerText().catch(() => '');
  const until = async (fn, ms = 30000) => {
    const deadline = Date.now() + ms;
    while (Date.now() < deadline) {
      const value = await fn();
      if (value) return value;
      await sleep(250);
    }
    throw new Error('Zeit abgelaufen');
  };
  const finished = (id, ms) => until(async () => { const j = await call('GET', `/finetune/jobs/${id}`); return ['fertig', 'fehler', 'abgebrochen', 'unterbrochen'].includes(j.status) ? j : null; }, ms);

  console.log('Ægis Feintuning – vorzeitig beenden, Hänger, Trainingsdaten, Ablage');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('POST', '/finetune', { delay: '0.01' }, '/e2e');
  const deutsch = await call('POST', '/finetune/presets/deutsch-werkzeuge', {});
  const osint = await call('POST', '/finetune/presets/osint-recherche', { size: 'kompakt' });
  let analyst;

  await step('Weitertrainiert mit OSINT: Trainingsdaten zeigen beide Datensätze', async () => {
    const first = await call('POST', '/finetune/jobs', { dataset_id: deutsch.id, base_model: 'qwen3-4b', preset: 'schnell', name: 'Analyst' });
    assert.equal((await finished(first.id, 60000)).status, 'fertig');
    analyst = await call('POST', '/finetune/jobs', { dataset_id: osint.id, base_model: 'qwen3-4b', preset: 'schnell', name: 'Analyst OSINT', parent_id: first.id });
    assert.equal((await finished(analyst.id, 90000)).status, 'fertig');
    await page.goto(`${BASE}/#/feintuning/training/${analyst.id}`);
    await page.locator('.ft-trained-with').waitFor();
    const line = await text('.ft-trained-with');
    assert.match(line, /Trainingsdaten im Modell[\s\S]*Deutsch[\s\S]*OSINT/i, line);
    assert.equal(await page.locator('.ft-trained-chip.osint.own').count(), 1);
    await page.waitForTimeout(300);
    await shot('870-fine-tuning-training-data-osint', { clip: { x: 0, y: 0, width: 1480, height: 620 } });
  });

  let running;
  await step('Läuft: „Jetzt beenden“ fragt nach und beendet nach dem laufenden Schritt', async () => {
    await call('POST', '/finetune', { delay: '0.25' }, '/e2e');
    running = await call('POST', '/finetune/jobs', { dataset_id: deutsch.id, base_model: 'qwen3-4b', preset: 'schnell', name: 'Kundendienst' });
    await page.goto(`${BASE}/#/feintuning/training/${running.id}`);
    await until(async () => (await call('GET', `/finetune/jobs/${running.id}`)).progress?.iteration >= 30, 60000);
    const finish = page.locator('.ft-finish-btn');
    await finish.waitFor();
    await page.waitForTimeout(400);
    await shot('871-fine-tuning-finish-now');
    await finish.click();
    const dialog = page.locator('.modal');
    await dialog.waitFor();
    assert.match(await dialog.innerText(), /Jetzt beenden und verschmelzen\?[\s\S]*besten geprüften Stand[\s\S]*verschmilzt/);
    await page.waitForTimeout(250);
    await shot('872-fine-tuning-finish-confirm');
    await dialog.locator('.btn.danger').click();
    await call('POST', '/finetune', { delay: '0.01' }, '/e2e');
    const done = await finished(running.id, 60000);
    assert.equal(done.status, 'fertig', done.error);
    assert.ok(done.result.finished_by_user && done.result.deployed && done.result.finished_at_iteration < done.result.iters, JSON.stringify(done.result));
    await page.reload();
    await page.locator('.ft-finished-early').waitFor();
    assert.match(await text('.ft-finished-early'), /Vorzeitig beendet bei Schritt \d+ von \d+ – verschmolzen/);
    await page.locator('.ft-finished-early').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(400);
    await shot('873-fine-tuning-finished-early');
  });

  await step('Hängt: Hinweis „keine Rückmeldung“, neu ansetzen ab dem Zwischenstand', async () => {
    await call('POST', '/finetune', { delay: '0.05', hang: '60' }, '/e2e');
    const stuck = await call('POST', '/finetune/jobs', { dataset_id: deutsch.id, base_model: 'qwen3-4b', preset: 'schnell', name: 'Vertrieb' });
    let last;
    await until(async () => { const j = await call('GET', `/finetune/jobs/${stuck.id}`); last = j; return j.checkpoint >= 50 && j.progress.iteration >= 50; }, 60000).catch((e) => { console.error(JSON.stringify({ status: last?.status, cp: last?.checkpoint, it: last?.progress?.iteration, iters: last?.progress?.iters, err: last?.error, phase: last?.progress?.phase })); throw e; });
    await sleep(1500);
    await call('POST', '/finetune', { beat_ago: { job: stuck.id, seconds: 420 } }, '/e2e');
    await page.goto(`${BASE}/#/feintuning/training/${stuck.id}`);
    const note = page.locator('.ft-watch.warn');
    await note.waitFor();
    assert.match(await note.innerText(), /Seit ca\. 7 Min\. keine Rückmeldung[\s\S]*Schritt 50/);
    await page.waitForTimeout(300);
    await shot('874-fine-tuning-stuck-restart');
    await note.locator('.btn').click();
    await page.locator('.modal .btn.danger').click();
    await call('POST', '/finetune', { delay: '0.01', hang: '' }, '/e2e');
    const done = await finished(stuck.id, 60000);
    assert.equal(done.status, 'fertig', done.error);
    assert.equal(done.progress.restarts.length, 1);
    assert.equal(done.progress.restarts[0].from, 50);
    await page.reload();
    await page.locator('.ft-restarts').waitFor();
    assert.match(await text('.ft-restarts'), /Einmal neu angesetzt[\s\S]*weiter ab Schritt 50/);
    await page.waitForTimeout(300);
    await shot('875-fine-tuning-restarted-finished', { clip: { x: 0, y: 0, width: 1480, height: 700 } });
  });

  await step('Ablage: wo das Modell auf dem Mac liegt, PEFT-Fassung und Zurückkopieren', async () => {
    await page.goto(`${BASE}/#/feintuning/training/${analyst.id}`);
    const panel = page.locator('.ft-storage');
    await panel.waitFor();
    await panel.locator('summary').click();
    await panel.locator('.ft-place').first().waitFor();
    assert.match(await panel.innerText(), /MacBook Pro von Robin · macOS[\s\S]*Adapter \(PEFT-Format\)[\s\S]*zum Austauschen[\s\S]*Adapter \(MLX-Format, Mac\)[\s\S]*Ollama-Modelle[\s\S]*Basismodell/);
    await panel.locator('.ft-place.exchange .btn').click();
    await page.waitForFunction(() => /adapter_model\.safetensors/.test(document.querySelector('.ft-place.exchange')?.innerText || ''));
    assert.match(await panel.innerText(), /Woanders weitertrainieren[\s\S]*Qwen\/Qwen3-4B[\s\S]*als JSONL/);
    await page.locator('.toast').first().waitFor({ state: 'detached', timeout: 10000 }).catch(() => {});
    await panel.evaluate((el) => { el.style.scrollMarginTop = '80px'; el.scrollIntoView({ block: 'start' }); });
    await page.waitForTimeout(400);
    await shot('876-fine-tuning-files-on-the-computer');
  });

  await step('Handy: Beenden-Knopf und Hinweise passen auf den Bildschirm', async () => {
    await call('POST', '/finetune', { delay: '0.3' }, '/e2e');
    const job = await call('POST', '/finetune/jobs', { dataset_id: osint.id, base_model: 'qwen3-4b', preset: 'schnell', name: 'Recherche' });
    await until(async () => (await call('GET', `/finetune/jobs/${job.id}`)).progress?.iteration >= 20, 60000);
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/training/${job.id}`);
    await mobile.locator('.ft-finish-btn').waitFor({ timeout: 15000 });
    await mobile.waitForTimeout(600);
    await mobile.screenshot({ path: join(SHOTS, '877-phone-finish-now.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'waagrecht scrollbar');
    await phone.close();
    await call('POST', `/finetune/jobs/${job.id}/cancel`);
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
