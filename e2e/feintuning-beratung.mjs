// Oberflächentest Feintuning 0.45: Trainingsberatung mit Ein-Klick-Tipps, Werkzeug-Bewertung vorher/nachher,
// Probelauf nach dem Bereitstellen und Rückfall auf „verschmolzen“, wenn Ollama den Adapter ablehnt.
//   node e2e/feintuning-beratung.mjs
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
const PORT = process.env.AEGIS_E2E_PORT || '8855';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-beratung-'));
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
  const train = async (datasetId, name, curve, base = 'llama3.2-3b') => {
    await call('POST', '/finetune', { delay: '0.03', curve }, '/e2e');
    const job = await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: base, name, overrides: { iters: 240 } });
    for (let i = 0; i < 240; i += 1) {
      const state = await call('GET', `/finetune/jobs/${job.id}`);
      if (!['wartet', 'laeuft'].includes(state.status)) { assert.equal(state.status, 'fertig', state.error); return state; }
      await new Promise((r) => setTimeout(r, 250));
    }
    throw new Error(`Training ${name} wurde nicht fertig`);
  };

  console.log('Ægis Feintuning – Beratung, Werkzeug-Bewertung, Probelauf');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  const dataset = await call('POST', '/finetune/presets/deutsch-werkzeuge', {});
  let job;

  await step('Fertiges Training: Probelauf im Lokal-Modus und Trainingsberatung', async () => {
    job = await train(dataset.id, 'Deutsch und Werkzeuge', 'lernt_noch');
    assert.equal(job.result.probe.status, 'ok');
    assert.equal(job.result.probe.tools.status, 'ok');
    await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
    const deploy = page.locator('.ft-deploy.ok');
    await deploy.waitFor();
    assert.match(await deploy.innerText(), /Probelauf: antwortet[\s\S]*Werkzeuge erkannt/);
    const advice = page.locator('.ft-advice');
    await advice.waitFor();
    assert.match(await advice.innerText(), /Das Modell hätte noch weiter gelernt[\s\S]*Schritte weitertrainieren/);
    await top(deploy);
    await shot('390-training-advice');
  });

  await step('Werkzeuge vorher / nachher an Abläufen, die das Training nie gesehen hat', async () => {
    const tools = page.locator('.ft-section', { hasText: 'Werkzeuge vorher / nachher' });
    await tools.waitFor();
    assert.equal(job.result.tool_eval.count, 6);
    assert.ok(job.result.tool_eval.after > job.result.tool_eval.before, JSON.stringify(job.result.tool_eval));
    assert.match(await tools.innerText(), /Erwartet[\s\S]*Vorher[\s\S]*Nachher/i);
    assert.ok(await tools.locator('.ft-tool-calls > span.ok').count() >= 5);
    await top(tools);
    await shot('391-tools-before-after');
  });

  await step('Im Chat: „Wie lief das Training?“ mit Bewertung, Werkzeugen und Tipps', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    await input.fill('Wie lief das Training „Deutsch und Werkzeuge“?');
    await page.waitForTimeout(250);
    await input.press('Enter');
    const answer = page.locator('.msg.assistant').last().filter({ hasText: 'Meine Einschätzung' });
    await answer.waitFor({ timeout: 20000 });
    assert.match(await answer.innerText(), /Werkzeuge:[\s\S]*Probelauf/);
    await page.waitForTimeout(400);
    await shot('395-chat-training-advice');
  });

  await step('Auswendig gelernt: Tipp „weniger Schritte“ mit einem Klick umsetzen', async () => {
    const over = await train(dataset.id, 'Deutsch kompakt', 'auswendig');
    await page.goto(`${BASE}/#/feintuning/training/${over.id}`);
    const tip = page.locator('.ft-tip', { hasText: 'auswendig gelernt' });
    await tip.waitFor();
    await top(page.locator('.ft-live'), 110);
    await shot('392-advice-learned-by-heart');
    const button = tip.getByRole('button');
    const label = (await button.innerText()).trim();
    assert.match(label, /Mit \d+ Schritten neu trainieren/);
    await button.click();
    await page.locator('.overlay').getByRole('button', { name: 'Starten' }).click();
    await page.waitForURL((url) => !url.hash.endsWith(over.id) && /#\/feintuning\/training\/[a-f0-9]{12}$/.test(url.hash));
    const created = await call('GET', `/finetune/jobs/${page.url().split('/').pop()}`);
    assert.equal(created.params.iters, Number(label.match(/\d+/)[0]));
    await page.locator('.ft-live, .ft-wait').first().waitFor();
    await page.waitForTimeout(1500);
    await shot('393-tipp-umgesetzt-neues-training');
    for (let i = 0; i < 160; i += 1) {  // fertig werden lassen, damit der nächste Lauf frei ist
      const state = await call('GET', `/finetune/jobs/${created.id}`);
      if (!['wartet', 'laeuft'].includes(state.status)) break;
      await new Promise((r) => setTimeout(r, 250));
    }
  });

  await step('Ollama lehnt den Adapter ab: Ægis stellt verschmolzen bereit', async () => {
    await call('POST', '/finetune', { reject_adapter: true }, '/e2e');
    const fallback = await train(dataset.id, 'Deutsch Mac Mini', '');
    assert.equal(fallback.result.deploy_mode, 'fused');
    assert.match(fallback.result.deploy_fallback, /nicht angenommen.*verschmolzen/);
    await page.goto(`${BASE}/#/feintuning/training/${fallback.id}`);
    const deploy = page.locator('.ft-deploy.ok');
    await deploy.waitFor();
    assert.match(await deploy.innerText(), /eigenständiges Modell[\s\S]*nicht angenommen[\s\S]*Probelauf: antwortet/);
    await top(deploy, 260);
    await shot('394-adapter-refused-merged');
    await call('POST', '/finetune', { reject_adapter: false }, '/e2e');
  });

  await step('Handy: Beratung und Werkzeug-Bewertung ohne waagrechtes Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/training/${job.id}`);
    const advice = mobile.locator('.ft-advice');
    await advice.waitFor();
    await advice.evaluate((el) => { el.style.scrollMarginTop = '70px'; el.scrollIntoView({ block: 'start' }); });
    await mobile.waitForTimeout(350);
    await mobile.screenshot({ path: join(SHOTS, '396-phone-training-advice.png'), animations: 'disabled' });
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
