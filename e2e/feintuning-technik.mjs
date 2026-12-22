// Oberflächentest „Feintuning auf Profi-Niveau“ (0.54.0): Training auf dem PC mit der Technik von Unsloth, Axolotl
// und LLaMA-Factory – Plan mit „Technik“, Expertenmodus (Packing, NEFTune, LoRA+), Live-Stand und Ergebnis mit
// Auslastung, iPhone-Ansicht.
//   node e2e/feintuning-technik.mjs
//
// Der KI-Rechner läuft echt (aegis/rechner), PyTorch ist nachgestellt (e2e/fake_cuda.py). Dass der echte Worker
// dasselbe rechnet wie ohne Technik, prüft tests/torch_smoke.py mit echtem PyTorch.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8881';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ft-technik-'));
const INFO = join(work, 'rechner.json');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_rechner.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: {
    ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
    AEGIS_BACKGROUND: '1', AEGIS_RECHNER_INFO: INFO, AEGIS_RECHNER_PORT: process.env.AEGIS_RECHNER_PORT || '11437',
    AEGIS_FINETUNE_PYTHON: join(ROOT, 'e2e/fake_mlx.py'), AEGIS_FAKE_MLX_DELAY: '0.25', AEGIS_FAKE_CUDA_DELAY: '0.25',
    AEGIS_RECHNER_TRAIN_PYTHON: '',
  },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok && existsSync(INFO)) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); console.error(serverLog.slice(-3000)); throw error; }
};

let browser;
try {
  await waitForServer();
  const pc = JSON.parse(readFileSync(INFO, 'utf8'));
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name, target = page, full = false) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', fullPage: full });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const jobs = async () => (await call('GET', '/finetune/meta')).jobs;

  console.log('Ægis Feintuning: Profi-Technik');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  const paired = await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'KI-PC Büro' });
  const rig = paired.id || paired.node?.id || (await call('GET', '/lokal')).nodes.find((n) => n.name === 'KI-PC Büro').id;
  const dataset = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT-Sicherheit Nordlicht' });
  const datasetId = dataset.id || dataset.dataset?.id;

  await step('Plan für den PC: alle 7 Module, alle Schichten, Technik wie Unsloth', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-rig', { hasText: 'KI-PC Büro' }).waitFor({ timeout: 20000 });
    await call('POST', '/e2e/rechner', { train_tools: true });
    await page.reload();
    await page.locator('.ft-rig', { hasText: 'KI-PC Büro' }).locator('text=bereit – trainiert parallel').waitFor({ timeout: 20000 });
    const plan = await call('POST', '/finetune/plan', { dataset_id: datasetId, base_model: 'qwen3-8b', preset: 'ausgewogen', device: rig });
    assert.equal(plan.params.targets, 'alle');
    assert.equal(plan.params.num_layers, -1);
    assert.equal(plan.params.packing, true);
    assert.ok(plan.notes.some((n) => /Packing ohne Auffüllen/.test(n) && /Unsloth/.test(n)), plan.notes.join('\n'));
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${datasetId}&rechner=${encodeURIComponent(rig)}`);
    await page.locator('.ft-where-opt.active', { hasText: 'KI-PC Büro' }).waitFor({ timeout: 20000 });
    await page.locator('.ft-model', { hasText: 'Qwen3 8B' }).first().click();
    await page.locator('.ft-summary', { hasText: 'Technik' }).waitFor();
    const text = await page.locator('.ft-summary').innerText();
    assert.match(text, /Technik[\s\S]*Packing · Verlust in Stücken · Token-Mittel/);
    assert.match(text, /Alle 7 Module/);
    await page.locator('.ft-summary').scrollIntoViewIfNeeded();
    await shot('730-fine-tuning-technique-plan');
  });

  await step('Expertenmodus: Packing, NEFTune und LoRA+', async () => {
    await page.locator('details.ft-expert summary').click();
    await page.locator('.ft-expert-grid', { hasText: 'NEFTune' }).waitFor();
    const field = (label) => page.locator('.ft-expert-grid label.field', { hasText: label }).locator('input');
    await field('NEFTune').fill('5');
    await field('LoRA+').fill('16');
    await page.locator('.ft-summary', { hasText: 'NEFTune 5' }).waitFor({ timeout: 10000 });
    assert.match(await page.locator('.ft-summary').innerText(), /LoRA\+ ×16/);
    assert.match(await page.locator('.ft-expert-grid').innerText(), /Packing \(PC\)/);
    await page.locator('details.ft-expert').scrollIntoViewIfNeeded();
    await shot('731-fine-tuning-technique-expert');
  });

  let jobId;
  await step('Live vom PC: Packing und Verlust in Stücken, Auslastung', async () => {
    await call('POST', '/e2e/rechner', { train_delay: 0.6 });
    const job = await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'qwen3-8b', preset: 'ausgewogen', name: 'IT-Sicherheit Profi', device: rig, overrides: { neftune: 5, loraplus: 16 } });
    jobId = job.id;
    let live;
    for (let i = 0; i < 160; i += 1) {
      live = (await jobs()).find((j) => j.id === jobId);
      if (live.status === 'laeuft' && live.progress?.technik?.fill && (live.progress.train || []).length > 2) break;
      await page.waitForTimeout(300);
    }
    assert.ok(live.progress.technik.packing && live.progress.technik.chunked_loss, JSON.stringify(live.progress.technik));
    await page.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await page.locator('.ft-tech', { hasText: 'Trainingstechnik' }).waitFor({ timeout: 15000 });
    assert.match(await page.locator('.ft-tech').innerText(), /94 %[\s\S]*Packing[\s\S]*Verlust in Stücken[\s\S]*NEFTune 5[\s\S]*LoRA\+ ×16/);
    await page.waitForTimeout(1200);
    await shot('732-feintuning-technik-live');
  });

  await step('Fertig: Technik und Auslastung im Ergebnis', async () => {
    await call('POST', '/e2e/rechner', { train_delay: 0.01 });
    let job;
    for (let i = 0; i < 240; i += 1) {
      job = (await jobs()).find((j) => j.id === jobId);
      if (job.status !== 'laeuft' && job.status !== 'wartet') break;
      await page.waitForTimeout(500);
    }
    assert.equal(job.status, 'fertig', job.error);
    assert.equal(job.result.technik.fill_plain, 0.71);
    await page.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await page.locator('.ft-tech', { hasText: 'statt 71 % ohne Packing' }).waitFor({ timeout: 15000 });
    await page.locator('.ft-tech').scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollBy(0, -120));
    await shot('733-fine-tuning-technique-finished');
  });

  await step('iPhone: Trainingstechnik unterwegs', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.ok(login.ok());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/training/${jobId}`);
    const panel = mobile.locator('.ft-tech');
    await panel.waitFor({ timeout: 20000 });
    await panel.scrollIntoViewIfNeeded();
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '734-handy-technik.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
  console.log(`${passed} Schritte bestanden.`);
} finally {
  await browser?.close();
  server.kill();
}
