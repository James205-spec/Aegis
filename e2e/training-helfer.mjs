// Shared start-up for the interface tests of the training items (roadmap T3 …): Ægis on a simulated Mac, a real
// Ægis KI-Rechner next to it (aegis/rechner) with simulated PyTorch (e2e/fake_cuda.py), signed in as admin.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
export const { chromium, devices } = require('playwright');
export const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const SHOTS = join(ROOT, 'docs/screenshots');
export const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

export async function run({ title, port, rigPort, env = {}, tests }) {
  const BASE = `http://127.0.0.1:${process.env.AEGIS_E2E_PORT || port}`;
  const work = mkdtempSync(join(tmpdir(), 'aegis-training-'));
  const INFO = join(work, 'rechner.json');
  mkdirSync(SHOTS, { recursive: true });
  const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_rechner.py')], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: new URL(BASE).port, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
      AEGIS_BACKGROUND: '1', AEGIS_RECHNER_INFO: INFO, AEGIS_RECHNER_PORT: String(rigPort),
      AEGIS_FINETUNE_PYTHON: join(ROOT, 'e2e/fake_mlx.py'), AEGIS_FAKE_MLX_DELAY: '0.05', AEGIS_FAKE_CUDA_DELAY: '0.05',
      AEGIS_RECHNER_TRAIN_PYTHON: '', ...env,
    },
  });
  let log = '';
  server.stdout.on('data', (d) => { log += d; });
  server.stderr.on('data', (d) => { log += d; });
  let browser;
  let passed = 0;
  try {
    for (let i = 0; ; i += 1) {
      try { if ((await fetch(`${BASE}/api/health`)).ok && existsSync(INFO)) break; } catch { /* not ready yet */ }
      if (i > 200) throw new Error(`server does not start:\n${log}`);
      await new Promise((r) => setTimeout(r, 150));
    }
    const pc = JSON.parse(readFileSync(INFO, 'utf8'));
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
    const t = {
      BASE, page, call, pc, assert,
      shot: async (name, target = page) => {
        await page.mouse.move(5, 5);
        await page.waitForTimeout(350);
        await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
      },
      step: async (name, fn) => {
        try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); console.error(log.slice(-3000)); await page.screenshot({ path: join(work, 'failed.png') }).catch(() => {}); console.error(join(work, 'failed.png'), errors); throw error; }
      },
      job: async (id) => call('GET', `/finetune/jobs/${id}`),
      until: async (id, ready, tries = 200) => {
        let job;
        for (let i = 0; i < tries; i += 1) {
          job = await call('GET', `/finetune/jobs/${id}`);
          if (ready(job)) return job;
          if (['fehler', 'abgebrochen'].includes(job.status)) break;
          await page.waitForTimeout(250);
        }
        throw new Error(`training stays at ${JSON.stringify({ status: job.status, phase: job.phase, error: job.error, iteration: job.progress?.iteration })}`);
      },
      phone: async (path, name, prepare) => {
        const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
        const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
        assert.ok(login.ok());
        const mobile = await phone.newPage();
        mobile.on('pageerror', (error) => errors.push(error.message));
        await mobile.goto(`${BASE}/${path}`);
        await prepare(mobile);
        await mobile.waitForTimeout(400);
        await mobile.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
        await phone.close();
      },
    };
    console.log(title);
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    const paired = await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'KI-PC Büro' });
    t.rig = paired.id || paired.node?.id || (await call('GET', '/lokal')).nodes.find((n) => n.name === 'KI-PC Büro').id;
    await call('POST', '/e2e/rechner', { train_tools: true });
    for (let i = 0; i < 100; i += 1) {
      const rig = (await call('GET', '/finetune/meta')).devices.find((d) => d.id === t.rig);
      if (rig?.tools === 'bereit') break;
      await page.waitForTimeout(200);
    }
    const dataset = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT-Sicherheit Nordlicht' });
    t.dataset = dataset.id || dataset.dataset?.id;
    await tests(t);
    assert.deepEqual(errors, [], `errors in the page: ${errors.join('\n')}`);
    console.log(`${passed} steps passed.`);
  } finally {
    await browser?.close();
    server.kill();
  }
}
