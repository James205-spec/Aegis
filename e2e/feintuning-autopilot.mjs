// Oberflächentest „Autopilot und Präferenztraining“ (0.55.0): Ægis trainiert von selbst – Daten prüfen, Testfragen
// beiseitelegen, Lernrate suchen, Haupttraining, Schwächen, Präferenztraining (DPO), bestes Modell bereitstellen.
//   node e2e/feintuning-autopilot.mjs
//
// Hardware, Ollama und mlx-lm sind nachgestellt (e2e/serve_finetune.py, e2e/fake_mlx.py). Der nachgestellte Worker
// lernt mit einer Lernrate nahe 2e-5 am besten und antwortet nach dem Präferenztraining ohne Aussetzer – so hat die
// Suche einen echten Gewinner. Dass der echte Worker DPO rechnet, prüfen tests/torch_smoke.py und test_real_mlx_dpo.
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
const PORT = process.env.AEGIS_E2E_PORT || '8882';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-autopilot-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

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
    console.error(serverLog.slice(-3000));
    await globalThis.debugShot?.();
    throw error;
  }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  globalThis.debugShot = () => page.screenshot({ path: join(work, 'fehler.png'), fullPage: true }).then(() => console.error(`Bildschirm: ${join(work, 'fehler.png')}`));
  const shot = async (name, opts = {}, target = page) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const until = async (fn, what, tries = 400, ms = 250) => {
    for (let i = 0; i < tries; i += 1) {
      const value = await fn();
      if (value) return value;
      await new Promise((r) => setTimeout(r, ms));
    }
    throw new Error(`Zeitüberschreitung: ${what}`);
  };

  console.log('Ægis Feintuning: Autopilot und Präferenztraining');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  const created = await call('POST', '/finetune/presets/it-sicherheit', { name: 'IT-Sicherheit Nordlicht' });
  const datasetId = created.id || created.dataset?.id;
  // Die Vorlage bringt eigene Testfragen mit – hier legt sie der Autopilot selbst beiseite (etwa 10 %)
  const tests = await call('GET', `/finetune/datasets/${datasetId}/examples?filter=test&limit=500`);
  if (tests.items.length) await call('POST', `/finetune/datasets/${datasetId}/bulk`, { ids: tests.items.map((e) => e.id), action: 'training' });
  await call('POST', '/finetune', { delay: '0.06', quality: 'lernrate' }, '/e2e');

  await step('Start-Seite: Ziel, Zeitlimit und wie der Autopilot vorgeht', async () => {
    await page.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    await page.locator('a.btn', { hasText: 'Autopilot' }).click();
    await page.locator('.ft-ap-plan', { hasText: 'So geht der Autopilot vor' }).waitFor({ timeout: 15000 });
    await page.locator('.segmented button', { hasText: 'Maximal' }).click();
    await page.locator('.field-help', { hasText: 'ideal über Nacht' }).waitFor();
    await page.locator('.segmented button', { hasText: 'Ausgewogen' }).click();
    const steps = await page.locator('.ft-ap-steps li').count();
    assert.equal(steps, 7);
    await shot('740-autopilot-start');
  });

  let runId;
  await step('Läuft: Daten geprüft, Testfragen beiseitegelegt, drei Probeläufe suchen die Lernrate', async () => {
    await page.locator('.ft-ap-plan button', { hasText: 'Autopilot starten' }).click();
    await page.waitForURL(/#\/feintuning\/autopilot\/[0-9a-f]+/);
    runId = page.url().split('/').pop();
    await until(async () => {
      const run = await call('GET', `/finetune/autopilot/${runId}`);
      return run.stage === 'suche' && run.jobs.filter((j) => j.status === 'laeuft' || j.status === 'fertig').length >= 1 && run.search.trials.length >= 1;
    }, 'Suche beginnt');
    await page.locator('.ft-ap-timeline li.aktiv', { hasText: 'Einstellungen suchen' }).waitFor({ timeout: 15000 });
    await page.locator('.ft-ap-log', { hasText: 'als Testfragen beiseitegelegt' }).waitFor();
    await call('POST', '/finetune', { delay: '0.01' }, '/e2e');
    await until(async () => (await call('GET', `/finetune/autopilot/${runId}`)).search.trials.filter((r) => r.status === 'fertig').length >= 4, 'vier Probeläufe', 400);
    await call('POST', '/finetune', { delay: '0.06' }, '/e2e');
    await page.locator('.hs-table tbody tr').nth(4).waitFor({ timeout: 15000 });
    await page.locator('.hs-plot .dot').nth(3).waitFor({ timeout: 15000 });
    await page.waitForTimeout(1800);
    await shot('741-autopilot-search');
  });

  await step('Präferenztraining live: eigene Fehler werden zu Gegenbeispielen', async () => {
    await call('POST', '/finetune', { delay: '0.03' }, '/e2e');
    const job = await until(async () => {
      const run = await call('GET', `/finetune/autopilot/${runId}`);
      return run.jobs.find((j) => j.stage === 'praeferenz' && j.status === 'laeuft');
    }, 'Präferenztraining startet', 1200);
    await call('POST', '/finetune', { delay: '0.12' }, '/e2e');
    await until(async () => {
      const state = await call('GET', `/finetune/jobs/${job.id}`);
      return state.phase === 'training' && (state.progress.train || []).length > 6;
    }, 'DPO trainiert', 400);
    await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
    await page.locator('.ft-dpo', { hasText: 'Präferenztraining (DPO)' }).waitFor({ timeout: 15000 });
    assert.match(await page.locator('.ft-dpo').innerText(), /eigene Fehler/);
    assert.match(await page.locator('.ft-live-facts').innerText(), /richtig vorgezogen/i);
    await page.locator('.ft-steps').scrollIntoViewIfNeeded();
    await shot('742-preference-live');
    await call('POST', '/finetune', { delay: '0.01' }, '/e2e');
  });

  await step('Fertig: bestes Modell bereitgestellt, jede Entscheidung begründet', async () => {
    const run = await until(async () => {
      const r = await call('GET', `/finetune/autopilot/${runId}`);
      return r.status !== 'laeuft' ? r : null;
    }, 'Autopilot fertig', 1200);
    assert.equal(run.status, 'fertig', run.error);
    const texts = run.log.map((e) => e.text).join('\n');
    assert.match(texts, /Gewinner: Lernrate /);
    assert.match(texts, /Bereitgestellt als/);
    assert.ok(run.jobs.find((j) => j.best)?.stage === 'praeferenz', JSON.stringify(run.jobs));
    await page.goto(`${BASE}/#/feintuning/autopilot/${runId}`);
    await page.locator('.ft-ap-log li.fertig').waitFor({ timeout: 15000 });
    await shot('743-autopilot-finished');
    // Settings search (roadmap T18): every trial as a dot, the winner marked, what each setting is worth
    const best = run.search.trials.find((r) => r.won);
    assert.ok(best.learning_rate > 1e-5 && best.learning_rate < 4e-5, JSON.stringify(run.search.trials.map((r) => [r.learning_rate, r.rank, r.repeats, r.score, r.loss, r.won])));
    assert.ok(run.search.influence.factor > run.search.influence.rank);
    assert.equal(await page.locator('.hs-plot .dot').count(), run.search.trials.filter((r) => r.status === 'fertig').length);
    await page.locator('.hs').evaluate((el) => { el.style.scrollMarginTop = '20px'; el.scrollIntoView({ block: 'start' }); });
    await page.locator('.hs-plot .dot.won').hover();
    await page.locator('.hs-tip', { hasText: 'Lernrate' }).waitFor();
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '1313-parameter-search.png'), animations: 'disabled' });
    await page.locator('.ft-ap-log').evaluate((el) => { el.style.scrollMarginTop = '90px'; el.scrollIntoView({ block: 'start' }); });
    await shot('744-autopilot-decisions');
  });

  await step('Ergebnis des Präferenztrainings: Paare nach Art, richtig vorgezogen', async () => {
    const run = await call('GET', `/finetune/autopilot/${runId}`);
    const best = run.jobs.find((j) => j.best);
    await page.goto(`${BASE}/#/feintuning/training/${best.id}`);
    await page.locator('.ft-dpo', { hasText: 'richtig vorgezogen' }).waitFor({ timeout: 15000 });
    const text = await page.locator('.ft-dpo').innerText();
    assert.match(text, /falsche Zahlen/);
    assert.match(text, /eigene Fehler/);
    await page.locator('.ft-dpo').scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollBy(0, -260));
    await shot('745-preference-result');
  });

  await step('Übersicht: Autopilot-Karte mit Stufen und Punkten', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-ap-card', { hasText: 'IT-Sicherheit Nordlicht' }).waitFor({ timeout: 15000 });
    assert.match(await page.locator('.ft-ap-card').first().innerText(), /Punkte/);
    await page.locator('.ft-ap-section').scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollBy(0, -80));
    await shot('746-autopilot-uebersicht');
  });

  await step('iPhone: Autopilot unterwegs verfolgen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.ok(login.ok());
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(error.message));
    await mobile.goto(`${BASE}/#/feintuning/autopilot/${runId}`);
    await mobile.locator('.ft-ap-timeline').waitFor({ timeout: 20000 });
    await mobile.locator('.ft-ap-timeline').scrollIntoViewIfNeeded();
    await mobile.waitForTimeout(400);
    const width = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(width <= 1, `waagrechtes Scrollen: ${width}px`);
    await mobile.screenshot({ path: join(SHOTS, '747-handy-autopilot.png'), animations: 'disabled' });
    await mobile.locator('.hs').evaluate((el) => { el.style.scrollMarginTop = '20px'; el.scrollIntoView({ block: 'start' }); });
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '1314-handy-parametersuche.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
  console.log(`${passed} Schritte bestanden.`);
} finally {
  await browser?.close();
  server.kill();
}
