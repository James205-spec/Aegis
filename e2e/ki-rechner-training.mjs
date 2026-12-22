// Oberflächentest „Training auf dem KI-Rechner“ (0.33.0): Werkzeuge auf dem PC, „Trainiert auf“, Mac und PC
// trainieren gleichzeitig, Live-Stand vom PC, Statusseite am PC, Ergebnis im Ollama des PCs, iPhone-Ansicht.
//   node e2e/ki-rechner-training.mjs
//
// Der KI-Rechner läuft echt (aegis/rechner), PyTorch und mlx-lm sind nachgestellt (e2e/fake_cuda.py, fake_mlx.py).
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
const PORT = process.env.AEGIS_E2E_PORT || '8848';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ki-training-'));
const INFO = join(work, 'rechner.json');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_rechner.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: {
    ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
    AEGIS_BACKGROUND: '1', AEGIS_RECHNER_INFO: INFO, AEGIS_RECHNER_PORT: process.env.AEGIS_RECHNER_PORT || '11436',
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
  const PC = `http://127.0.0.1:${pc.port}`;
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

  console.log('Ægis KI-Rechner: Training');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  const paired = await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'KI-PC Büro' });
  const rig = paired.id || paired.node?.id || (await call('GET', '/lokal')).nodes.find((n) => n.name === 'KI-PC Büro').id;
  const dataset = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT-Sicherheit Nordlicht' });
  const datasetId = dataset.id || dataset.dataset?.id;

  await step('Feintuning: KI-PC erscheint, Werkzeuge fehlen – „Einrichten“', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const row = page.locator('.ft-rig', { hasText: 'KI-PC Büro' });
    await row.waitFor({ timeout: 20000 });
    assert.match(await row.innerText(), /RTX 4090[\s\S]*Training noch nicht eingerichtet/);
    await row.getByRole('button', { name: 'Einrichten' }).waitFor();
    await shot('280-ai-computer-set-up-training');
  });

  await step('Werkzeuge bereit: PC trainiert parallel zum Mac', async () => {
    await call('POST', '/e2e/rechner', { train_tools: true });
    await page.reload();
    const row = page.locator('.ft-rig', { hasText: 'KI-PC Büro' });
    await row.locator('text=bereit – trainiert parallel zu den anderen Rechnern').waitFor({ timeout: 20000 });
    await shot('281-ki-rechner-training-bereit');
  });

  await step('„Trainiert auf“: KI-PC mit NVIDIA, Plan für die Grafikkarte', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${datasetId}&rechner=${encodeURIComponent(rig)}`);
    await page.locator('.ft-where-opt.active', { hasText: 'KI-PC Büro' }).waitFor({ timeout: 20000 });
    await page.locator('.ft-model', { hasText: 'Gemma 2 9B' }).first().click();
    await page.locator('.ft-summary', { hasText: 'NVIDIA' }).waitFor();
    assert.match(await page.locator('.ft-summary').innerText(), /Trainiert auf[\s\S]*KI-PC Büro · NVIDIA · QLoRA/);
    await shot('282-ai-computer-train-on');
  });

  await step('Zwei Trainings gleichzeitig: eins auf dem PC, eins auf dem Mac', async () => {
    await call('POST', '/e2e/rechner', { train_delay: 0.7 });
    await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'gemma2-9b', preset: 'gruendlich', name: 'IT-Sicherheit (PC)', device: rig });
    await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'llama3.2-3b', preset: 'schnell', name: 'IT-Sicherheit kompakt (Mac)', device: 'mac' });
    for (let i = 0; i < 120; i += 1) {
      const all = await jobs();
      if (all.every((j) => j.status === 'laeuft' && (j.progress?.train || []).length > 2)) break;
      await page.waitForTimeout(300);
    }
    const all = await jobs();
    assert.ok(all.every((j) => j.status === 'laeuft'), JSON.stringify(all.map((j) => [j.name, j.status, j.error, j.waiting])));
    assert.deepEqual(all.map((j) => j.remote).sort(), [false, true]);
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-job.laeuft').nth(1).waitFor();
    await page.locator('.ft-rig', { hasText: 'trainiert' }).waitFor();
    await page.locator('.ft-jobs').evaluate((el) => el.closest('.ft-section').scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -16));
    await shot('283-mac-and-pc-train-at-once');
  });

  await step('Live-Stand vom KI-PC', async () => {
    const job = (await jobs()).find((j) => j.remote);
    await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
    await page.locator('h1', { hasText: 'IT-Sicherheit (PC)' }).waitFor();
    await page.waitForTimeout(1500);
    await shot('284-training-live-from-ai-computer');
  });

  await step('Statusseite am PC: Training läuft dort, auch ohne Mac', async () => {
    const pcPage = await context.newPage();
    await pcPage.goto(`${PC}/`);
    await pcPage.locator('#training', { hasText: 'IT-Sicherheit (PC)' }).waitFor({ timeout: 15000 });
    await pcPage.waitForTimeout(800);
    await pcPage.mouse.move(5, 5);
    await pcPage.screenshot({ path: join(SHOTS, '285-ai-computer-status-page-training.png'), animations: 'disabled', fullPage: true });
    await pcPage.close();
  });

  await step('Fertig: Bewertung und Modell im Ollama des PCs', async () => {
    await call('POST', '/e2e/rechner', { train_delay: 0.01 });
    let job;
    for (let i = 0; i < 240; i += 1) {
      job = (await jobs()).find((j) => j.remote);
      if (job.status !== 'laeuft' && job.status !== 'wartet') break;
      await page.waitForTimeout(500);
    }
    assert.equal(job.status, 'fertig', job.error);
    assert.ok(job.result.deployed && job.result.device_name === 'KI-PC Büro');
    await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
    await page.locator('h1', { hasText: 'IT-Sicherheit (PC)' }).waitFor();
    await page.waitForTimeout(800);
    await shot('286-training-finished-on-ai-computer');
    const nodes = (await call('GET', '/lokal')).nodes;
    assert.ok(nodes.find((n) => n.name === 'KI-PC Büro').models.some((m) => m.name === job.model_name), 'Modell fehlt auf dem PC');
  });

  await step('iPhone: Trainingsrechner unterwegs', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.ok(login.ok());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning`);
    const row = mobile.locator('.ft-rig', { hasText: 'KI-PC Büro' });
    await row.waitFor({ timeout: 20000 });
    await row.scrollIntoViewIfNeeded();
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '287-handy-ki-rechner-training.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
  console.log(`${passed} Schritte bestanden.`);
} finally {
  await browser?.close();
  server.kill();
}
