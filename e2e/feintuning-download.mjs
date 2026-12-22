// Oberflächentest Feintuning 0.53: Der Download des Basismodells zeigt Größe, Tempo und Restzeit – insgesamt und je
// großer Datei –, sagt klar, dass das Basismodell lädt (nicht der Datensatz), und meldet Stillstand und Neuansetzen.
//   node e2e/feintuning-download.mjs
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
const PORT = process.env.AEGIS_E2E_PORT || '8879';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ftdl-'));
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
  const text = (sel) => page.locator(sel).innerText().catch(() => '');

  console.log('Ægis Feintuning – Download des Basismodells mit Größe und Tempo');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  // Jede Meldung steht für 25 s echten Download mit ~16,8 MB/s; nach fünf Meldungen bleibt er stehen und wird neu angesetzt
  await call('POST', '/finetune', { delay: '0.08', download: '1.1,haengt' }, '/e2e');
  const dataset = await call('POST', '/finetune/presets/deutsch-werkzeuge', {});
  let jobId;

  await step('Download: Größe, Tempo, Restzeit, große Dateien einzeln – und klar „Basismodell, nicht der Datensatz“', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${dataset.id}`);
    const start = page.locator('.ft-summary .btn.primary');
    await start.waitFor();
    await page.locator('.ft-summary .ft-big').waitFor();
    await start.click();
    await page.waitForURL(/#\/feintuning\/training\/[a-f0-9]{12}$/);
    jobId = page.url().split('/').pop();
    await page.locator('.ft-download').waitFor({ timeout: 20000 });
    await page.waitForFunction(() => /\d,\d \/ 8,1 GB[\s\S]*MB\/s/.test(document.querySelector('.ft-live-facts')?.innerText || '')
      && (document.querySelectorAll('.ft-dl-files li').length >= 2), null, { timeout: 20000 });
    const facts = await text('.ft-live-facts');
    assert.match(facts, /GELADEN[\s\S]*\d,\d \/ 8,1 GB/i, facts);
    assert.match(facts, /\d+,\d MB\/s/, facts);
    assert.match(await text('.ft-dl-what'), /Basismodell Qwen3-4B \(8,1 GB, einmalig\) – nicht den Datensatz/);
    assert.match(await text('.ft-dl-files'), /model-00001-of-00003\.safetensors[\s\S]*[MG]B \/ 4,0 GB · [\d,]+ MB\/s[\s\S]*model-00003-of-00003\.safetensors\s*wartet · 100 MB/);
    assert.match(await text('.ft-ring'), /Basismodell lädt/);
    const job = await call('GET', `/finetune/jobs/${jobId}`);
    assert.ok(job.progress.download.total_bytes > 8e9 && job.progress.download.speed > 0, JSON.stringify(job.progress.download));
    await shot('720-fine-tuning-download-size-speed');
  });

  await step('Übersicht: Karte zeigt Basismodell, GB und MB/s statt „Datei 7 von 10“', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const card = page.locator('.ft-job').first();
    await card.waitFor();
    await page.waitForFunction(() => /Basismodell Qwen3-4B: [\d,]+ GB \/ 8,1 GB · [\d,]+ MB\/s/.test(document.querySelector('.ft-job')?.innerText || ''), null, { timeout: 15000 });
    await card.evaluate((el) => { el.style.scrollMarginTop = '90px'; el.scrollIntoView({ block: 'start' }); });
    await page.waitForTimeout(300);
    await shot('721-feintuning-download-karte');
  });

  await step('Stillstand: „kommt nichts an“, danach neu angesetzt und weiter', async () => {
    await page.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await page.locator('.ft-download .callout.warn', { hasText: 'kommt nichts mehr an' }).waitFor({ timeout: 20000 });
    assert.match(await text('.ft-live-facts'), /TEMPO\s*–/i);
    await shot('722-fine-tuning-download-stalled');
    await page.locator('.ft-download .callout', { hasText: 'Neu angesetzt' }).waitFor({ timeout: 20000 });
    await page.waitForFunction(() => /\d,\d MB\/s/.test(document.querySelector('.ft-live-facts')?.innerText || ''), null, { timeout: 15000 });
    await shot('723-feintuning-download-neu-angesetzt');
  });

  await step('Handy: Download mit Größe und Tempo', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await mobile.locator('.ft-download').waitFor({ timeout: 15000 });
    await mobile.waitForTimeout(600);
    await mobile.screenshot({ path: join(SHOTS, '724-handy-download.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'waagrecht scrollbar');
    await phone.close();
  });

  await step('Nach dem Download geht das Training von selbst los', async () => {
    let job;
    for (let i = 0; i < 120; i += 1) {
      job = await call('GET', `/finetune/jobs/${jobId}`);
      if (job.phase === 'training' || job.status === 'fertig') break;
      await new Promise((r) => setTimeout(r, 500));
    }
    assert.ok(job.phase === 'training' || job.status === 'fertig', `Phase: ${job.phase} ${job.status}`);
    assert.equal(job.progress.download.bytes, job.progress.download.total_bytes);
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
