// Oberflächentest „Windows-PC als Ægis, dasselbe Modell auf Mac und PC“ (0.34.0):
// - Mac trainiert, das fertige Modell kommt von selbst auf den PC; der PC trainiert genau dieses Modell weiter,
//   und das Ergebnis kommt von selbst zurück auf den Mac.
// - Ægis als Windows-App: der PC ist Ægis und KI-Rechner zugleich und erscheint einmal, als „Dieser PC“.
// - Der KI-Rechner ist in die App eingebaut (0.40.0): Einstellungen → KI-Rechner, nur in der Windows-App.
//   node e2e/windows-app.mjs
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
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const SHOTS = join(ROOT, 'docs/screenshots');
const PORT = Number(process.env.AEGIS_E2E_PORT || 8851);
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

function startServer({ port, rechnerPort, windows }) {
  const work = mkdtempSync(join(tmpdir(), 'aegis-windows-app-'));
  const info = join(work, 'rechner.json');
  const proc = spawn(PYTHON, [join(ROOT, 'e2e/serve_rechner.py')], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: String(port), AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
      AEGIS_BACKGROUND: '1', AEGIS_RECHNER_INFO: info, AEGIS_RECHNER_PORT: String(rechnerPort),
      AEGIS_FINETUNE_PYTHON: join(ROOT, 'e2e/fake_mlx.py'), AEGIS_FAKE_MLX_DELAY: '0.02', AEGIS_FAKE_CUDA_DELAY: '0.02',
      AEGIS_RECHNER_TRAIN_PYTHON: join(ROOT, 'e2e/fake_cuda.py'), AEGIS_E2E_WINDOWS: windows ? '1' : '',
    },
  });
  const server = { proc, log: '', base: `http://127.0.0.1:${port}`, info };
  proc.stdout.on('data', (d) => { server.log += d; });
  proc.stderr.on('data', (d) => { server.log += d; });
  server.ready = async () => {
    for (let i = 0; i < 150; i += 1) {
      try { if ((await fetch(`${server.base}/api/health`)).ok && existsSync(info)) return JSON.parse(readFileSync(info, 'utf8')); } catch { /* noch nicht bereit */ }
      await new Promise((r) => setTimeout(r, 150));
    }
    throw new Error(`Server startet nicht:\n${server.log}`);
  };
  return server;
}

let passed = 0;
let current;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); console.error(current?.log.slice(-3000)); throw error; }
};

async function session(browser, server) {
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name, full = false) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', fullPage: full });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${server.base}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: server.base } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const until = async (fn, what, tries = 240) => {
    for (let i = 0; i < tries; i += 1) {
      const value = await fn();
      if (value) return value;
      await page.waitForTimeout(250);
    }
    throw new Error(`Zeit abgelaufen: ${what}`);
  };
  return { context, page, errors, shot, call, until };
}

let browser;
try {
  browser = await chromium.launch();
  console.log('Dasselbe Modell auf Mac und PC');
  current = startServer({ port: PORT, rechnerPort: PORT + 1, windows: false });
  {
    const pc = await current.ready();
    const { page, errors, shot, call, until, context } = await session(browser, current);
    const BASE = current.base;
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'KI-PC Büro' });
    await call('POST', '/e2e/rechner', { train_tools: true });
    const dataset = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT-Sicherheit Nordlicht' });
    const datasetId = dataset.id || dataset.dataset?.id;
    const meta = await call('GET', '/finetune/meta');
    const rig = meta.devices.find((d) => d.remote).id;
    const job = async (id) => call('GET', `/finetune/jobs/${id}`);

    let macJob;
    await step('Mac trainiert – das Modell kommt von selbst auf den PC', async () => {
      macJob = await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'llama3.2-3b', preset: 'schnell', name: 'IT-Sicherheit', device: 'mac' });
      await until(async () => (await job(macJob.id)).status === 'fertig', 'Training auf dem Mac');
      const done = await until(async () => { const j = await job(macJob.id); return j.copies?.some((c) => c.status === 'ok') ? j : null; }, 'Kopie auf dem PC');
      assert.deepEqual(done.copies.map((c) => [c.name, c.status]), [['KI-PC Büro', 'ok']]);
      const nodes = (await call('GET', '/lokal?frisch=true')).nodes;
      assert.ok(nodes.find((n) => n.name === 'KI-PC Büro').models.some((m) => m.name.startsWith(done.model_name)), 'Modell fehlt auf dem PC');
      await page.goto(`${BASE}/#/feintuning/training/${macJob.id}`);
      await page.locator('.ft-copy.ok', { hasText: 'KI-PC Büro' }).waitFor({ timeout: 20000 });
      await shot('300-mac-model-also-on-pc');
    });

    await step('Weitertrainieren auf dem PC: Adapter vom Mac wird umgewandelt', async () => {
      await page.goto(`${BASE}/#/feintuning/training/neu?weiter=${macJob.id}&rechner=${encodeURIComponent(rig)}`);
      await page.locator('.ft-where-opt.active', { hasText: 'KI-PC Büro' }).waitFor({ timeout: 20000 });
      await page.locator('.ft-summary', { hasText: 'umgewandelt' }).waitFor({ timeout: 20000 });
      assert.match(await page.locator('.ft-summary').innerText(), /Trainiert auf[\s\S]*KI-PC Büro · NVIDIA/);
      await shot('301-train-on-the-pc');
    });

    await step('PC trainiert weiter – das Ergebnis kommt von selbst auf den Mac', async () => {
      const child = await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'llama3.2-3b', preset: 'schnell', name: 'IT-Sicherheit v2', device: rig, parent_id: macJob.id });
      const done = await until(async () => { const j = await job(child.id); return j.status === 'fertig' && j.copies?.some((c) => c.status === 'ok') ? j : (j.status === 'fehler' ? j : null); }, 'Training auf dem PC und Kopie auf dem Mac');
      assert.equal(done.status, 'fertig', done.error);
      assert.ok(done.remote && done.copies.some((c) => c.status === 'ok' && c.device !== rig), JSON.stringify(done.copies));
      await page.goto(`${BASE}/#/feintuning/training/${child.id}`);
      await page.locator('.ft-copy.ok').waitFor({ timeout: 20000 });
      await shot('302-pc-model-also-on-mac');
    });

    await step('Mac: kein Reiter „KI-Rechner“ in den Einstellungen (gibt es nur in der Windows-App)', async () => {
      await page.goto(`${BASE}/#/einstellungen?tab=kirechner`);
      await page.locator('.settings-nav button', { hasText: 'Modelle & Anbieter' }).waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.settings-nav button', { hasText: 'KI-Rechner' }).count(), 0);
      assert.deepEqual(await call('GET', '/lokal/dieser-pc'), { available: false });
    });

    await step('Feintuning: Schalter „Fertige Modelle auf allen Rechnern“', async () => {
      await page.goto(`${BASE}/#/feintuning`);
      const row = page.locator('.ft-spread');
      await row.waitFor({ timeout: 20000 });
      assert.ok(await row.locator('input').isChecked());
      await row.scrollIntoViewIfNeeded();
      await page.locator('.ft-rigs').evaluate((el) => el.scrollIntoView({ block: 'center' }));
      await shot('303-models-on-all-computers');
    });

    await step('0.42: ungültiger Verlustwert (NaN) – Feintuning öffnet trotzdem (vorher „500 Internal Server Error“)', async () => {
      await call('POST', '/e2e/rechner', { nan_job: macJob.id });
      const response = await context.request.get(`${BASE}/api/finetune/meta`);
      assert.equal(response.status(), 200, await response.text());
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ft-job', { hasText: 'IT-Sicherheit' }).first().waitFor({ timeout: 20000 });
      await shot('360-fine-tuning-opens-again', true);
      await page.goto(`${BASE}/#/feintuning/training/${macJob.id}`);
      await page.locator('.ft-copy.ok').waitFor({ timeout: 20000 });
      await shot('361-training-mit-ungueltigem-wert');
    });

    await step('0.42: derselbe PC dreimal bekannt (App, alte Installation, zweite Kopplung) – erscheint einmal', async () => {
      const again = await call('POST', '/e2e/rechner', { code: true, ghosts: true });
      await call('POST', '/lokal/rechner/koppeln', { url: `localhost:${again.port}`, code: again.code, name: 'KI-PC (Heimnetz)' });
      await call('POST', '/e2e/rechner', {});
      const meta2 = await until(async () => { const m = await call('GET', '/finetune/meta'); return m.devices.some((d) => (d.aliases || []).length >= 3) ? m : null; }, 'zusammengeführt');
      const pcs = meta2.devices.filter((d) => /KI-PC/.test(d.name));
      assert.equal(pcs.length, 1, JSON.stringify(meta2.devices));
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ft-rig').first().waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.ft-rig').count(), 1);
      assert.equal(await page.locator('.ft-device', { hasText: 'KI-PC' }).count(), 0);
      await page.locator('.ft-hero').evaluate((el) => el.scrollIntoView({ block: 'start' }));
      await shot('362-one-pc-instead-of-three');
      await page.goto(`${BASE}/#/feintuning/training/neu`);
      await page.locator('.ft-where-opt').first().waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.ft-where-opt', { hasText: 'KI-PC' }).count(), 1);
    });
    assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
    await context.close();
  }
  current.proc.kill();

  console.log('Ægis als Windows-App');
  current = startServer({ port: PORT + 2, rechnerPort: PORT + 3, windows: true });
  {
    const pc = await current.ready();
    const { page, errors, shot, call, until, context } = await session(browser, current);
    const BASE = current.base;
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/lokal/rechner/koppeln', { url: `127.0.0.1:${pc.port}`, code: pc.code, name: 'KI-PC Büro' });
    await call('POST', '/e2e/rechner', { train_tools: true });

    await step('Lokale KI: der PC ist einmal da – als „Dieser PC“ mit seiner Grafikkarte', async () => {
      const nodes = await until(async () => { const n = (await call('GET', '/lokal?frisch=true')).nodes; return n[0].twin ? n : null; }, 'Dieser PC');
      assert.equal(nodes[0].name, 'Dieser PC');
      assert.ok(!nodes.some((n) => n.kind === 'rechner'), 'KI-Rechner doppelt in der Liste');
      await page.goto(`${BASE}/#/lokal`);
      await page.locator('.lk-node', { hasText: 'Dieser PC' }).waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.lk-node', { hasText: 'KI-PC Büro' }).count(), 0);
      await shot('304-windows-app-this-pc');
    });

    await step('Feintuning auf dem PC: „Dieser PC“ trainiert selbst – kein KI-Rechner/KI-Server als zweites Gerät', async () => {
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ft-tools.ok', { hasText: 'PyTorch mit CUDA' }).waitFor({ timeout: 20000 });
      assert.match(await page.locator('.ft-hero').innerText(), /Dieser PC[\s\S]*Kann feintunen[\s\S]*RTX 4090 – trainiert direkt auf diesem PC/i);
      assert.equal(await page.locator('.ft-rig').count(), 0, 'PC doppelt (als KI-Rechner)');
      assert.doesNotMatch(await page.locator('.ft-hero').innerText(), /KI-Rechner|Kein Mac|KI-PC Büro/);
      await shot('305-windows-app-fine-tuning');
      await shot('363-windows-app-this-pc-trains');
    });

    await step('Training starten auf dem PC: „Dieser PC“ als Ziel', async () => {
      const ds = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT-Sicherheit Nordlicht' });
      await page.goto(`${BASE}/#/feintuning/training/neu?daten=${ds.id || ds.dataset?.id}`);
      await page.locator('.ft-where-opt', { hasText: 'Dieser PC' }).click({ timeout: 20000 });
      await page.locator('.ft-summary', { hasText: 'NVIDIA' }).waitFor({ timeout: 20000 });
      await shot('364-windows-app-training-on-this-pc', true);
    });

    await step('Werkzeuge fehlen: Ægis richtet das Training selbst ein (kein extra Programm, kein Pflicht-Klick)', async () => {
      await call('POST', '/e2e/rechner', { train_tools: false });
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ft-tools', { hasText: 'Training einmalig einrichten' }).waitFor({ timeout: 20000 });
      await shot('365-windows-app-set-up-training');
      await call('POST', '/e2e/rechner', { train_tools: true });
    });

    await step('Einstellungen → KI-Rechner: eingebaut, ein- und ausschaltbar, mit Kopplungscode', async () => {
      await page.goto(`${BASE}/#/einstellungen?tab=kirechner`);
      const panel = page.locator('.kr-panel', { hasText: 'KI-Rechner auf diesem PC' });
      await panel.waitFor({ timeout: 20000 });
      await page.locator('.facts', { hasText: 'RTX 4090' }).waitFor({ timeout: 20000 });
      assert.ok(await panel.locator('input[type=checkbox]').first().isChecked(), 'KI-Rechner nicht eingeschaltet');
      assert.match(await panel.innerText(), /gekoppelt[\s\S]*Dieser PC/);
      await page.getByRole('button', { name: 'Code anzeigen' }).click();
      await page.locator('.kr-code').waitFor({ timeout: 10000 });
      await shot('320-windows-app-ai-computer-settings', true);
      const status = await call('GET', '/lokal/dieser-pc');
      assert.ok(status.available && status.running && status.enabled, JSON.stringify(status));
    });
    assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
    await context.close();
  }
  console.log(`${passed} Schritte bestanden.`);
} finally {
  await browser?.close();
  current?.proc.kill();
}
