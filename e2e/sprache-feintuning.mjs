// UI test "Fine-tuning in English" (nightly list L3h): the fine-tuning page – overview, a new dataset, the examples,
// setting up a training and a finished training – opened in English. Hardware, Ollama and mlx-lm are simulated
// (e2e/serve_finetune.py, e2e/fake_mlx.py) as in e2e/feintuning.mjs. Texts the server writes (model notes, phase names,
// generated examples) stay German until L4c; the check is that no German text of the page's own catalog shows up.
// Run:  node e2e/sprache-feintuning.mjs        (screenshots to docs/screenshots/1422-…)
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8967';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-ft-'));
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
const PREFIXES = ['ft', 'fttech', 'read', 'versions', 'search', 'night', 'merge', 'teacher', 'arena', 'tests', 'judge'];

const POLICY = `# IT security policy of Northwind Ltd

## Passwords
Passwords must be at least twelve characters long. Passwords must never be sent by email.
The password manager is mandatory for all staff. Passwords must be changed at once after a suspicion.

## Visitors
Visitors always sign in at the reception. Visitors may only enter server rooms when accompanied.

## Laptops and mobile devices
Laptops must be locked when leaving the desk. Lost devices must be reported to the IT hotline within one hour.
USB sticks from an unknown source are forbidden. Hard drives must be encrypted.

## Phishing
Suspicious emails are forwarded with the button "Report phishing". Links in such emails must never be opened.
`;

const EXAMPLES = [
  ['How long must a password be?', 'At least twelve characters – and use the password manager, it is mandatory. (Rule "Passwords")'],
  ['Can I send a colleague my password by email?', 'No. Passwords must never be sent by email. (Rule "Passwords")'],
  ['I think someone saw my password. What now?', 'Change it at once – after a suspicion that is mandatory. (Rule "Passwords")'],
  ['Do we have to use the password manager?', 'Yes, the password manager is mandatory for all staff. (Rule "Passwords")'],
  ['A visitor wants to see the server room. Is that okay?', 'Only when accompanied – and the visitor signs in at the reception first. (Rule "Visitors")'],
  ['Where do visitors sign in?', 'Always at the reception. (Rule "Visitors")'],
  ['I am going for lunch. Do I have to lock my laptop?', 'Yes, laptops must be locked when you leave the desk. (Rule "Laptops and mobile devices")'],
  ['I lost my phone on the train. Who do I tell?', 'Report it to the IT hotline within one hour. (Rule "Laptops and mobile devices")'],
  ['I found a USB stick in the car park. May I plug it in?', 'No! USB sticks from an unknown source are forbidden. Hand it to the IT hotline. (Rule "Laptops and mobile devices")'],
  ['Does my hard drive have to be encrypted?', 'Yes, hard drives must be encrypted. (Rule "Laptops and mobile devices")'],
  ['I got a strange email with a link. What do I do?', 'Do not open the link. Forward the email with the button "Report phishing". (Rule "Phishing")'],
  ['Can I open the link in a phishing email to check it?', 'No, links in such emails must never be opened. (Rule "Phishing")'],
].map(([prompt, response]) => ({ prompt, response }));

const DE = JSON.parse(readFileSync(join(ROOT, 'aegis/web/i18n/de.json'), 'utf8'));
const EN = JSON.parse(readFileSync(join(ROOT, 'aegis/web/i18n/en.json'), 'utf8'));
const germanOf = (...prefixes) => Object.entries(DE)
  .filter(([key, text]) => prefixes.some((p) => key.startsWith(`${p}.`)) && text.length >= 10 && !text.includes('{') && text !== EN[key])
  .map(([, text]) => text.trim());
const assertNoGerman = (text) => {
  const lines = new Set(text.split('\n').map((line) => line.trim()));
  const found = germanOf(...PREFIXES).filter((german) => lines.has(german));
  assert.deepEqual(found, [], `German texts on an English page: ${found.join(' | ')}`);
};

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_finetune.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01' },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

let browser;
const errors = [];
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'en-GB' });
  const page = await context.newPage();
  page.on('pageerror', (error) => errors.push(error.message));
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const until = async (check, what, timeout = 60000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const value = await check();
      if (value) return value;
      if (Date.now() > end) throw new Error(`Timeout: ${what}\n${log.slice(-2000)}`);
      await new Promise((r) => setTimeout(r, 250));
    }
  };
  const shot = async (name, opts = {}) => {
    await page.mouse.move(5, 5);
    await page.evaluate(() => document.querySelectorAll('#toasts .toast').forEach((n) => n.remove()));
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };
  const main = page.locator('main');
  const heading = async (text) => {
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    assert.equal((await page.locator('.page-head h1').first().innerText()).trim(), text);
  };

  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('POST', '/e2e/finetune', { delay: '0' }, '');
  let datasetId = '';

  await step('Overview: hardware, base models and templates in English', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-hero.yes').waitFor({ timeout: 15000 });
    await page.locator('.ft-tools.ok').waitFor({ timeout: 15000 });
    await heading('Fine-tuning');
    const text = await main.innerText();
    assert.match(text, /Can fine-tune/);
    assertNoGerman(text);
    await shot('1422-feintuning-englisch', { fullPage: true });
  });

  await step('New dataset: form for policies in English', async () => {
    await page.goto(`${BASE}/#/feintuning/neu?art=richtlinien`);
    await page.locator('.ft-form').waitFor();
    assertNoGerman(await main.innerText());
    await shot('1423-feintuning-datensatz-neu-englisch', { fullPage: true });
  });

  await step('Dataset: examples, quality and actions in English', async () => {
    const ds = await call('POST', '/finetune/datasets', {
      name: 'IT security', kind: 'richtlinien', teacher: 'ohne', sensitive: true, sources: { text: POLICY },
    });
    datasetId = ds.id;
    // The examples Ægis writes from rules without AI are German; English pairs are added by hand instead
    await call('POST', `/finetune/datasets/${datasetId}/examples`, { items: EXAMPLES });
    assert.ok((await call('GET', `/finetune/datasets/${datasetId}`)).approved >= 10);
    await page.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    await page.locator('.ft-example').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(800);
    assertNoGerman(await main.innerText());
    await shot('1424-feintuning-beispiele-englisch');
  });

  await step('Training setup: base models, plan and summary in English', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${datasetId}`);
    await page.locator('.ft-summary .ft-big').waitFor({ timeout: 15000 });
    await page.waitForTimeout(800);
    assertNoGerman(await main.innerText());
    await shot('1425-feintuning-training-einrichten-englisch', { fullPage: true });
  });

  await step('Finished training: before/after and deployment in English', async () => {
    const job = await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'mistral-nemo-12b', preset: 'schnell', name: 'Security assistant' });
    await until(async () => (await call('GET', `/finetune/jobs/${job.id}`)).status === 'fertig', 'training finished', 120000);
    await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
    await page.locator('.ft-deploy.ok').waitFor({ timeout: 15000 });
    await page.waitForTimeout(800);
    const text = await main.innerText();
    assert.match(text, /Ready in local mode/);
    assertNoGerman(text);
    await shot('1426-feintuning-fertig-englisch', { fullPage: true });
  });

  await step('Server messages of fine-tuning come back in English', async () => {
    const message = await page.evaluate(async () => {
      const { get } = await import('/static/js/api.js');
      try { await get('/finetune/datasets/does-not-exist'); return ''; } catch (error) { return error.message; }
    });
    assert.equal(message, 'Dataset not found.');
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} flows passed.`);
} catch (error) {
  console.error(error);
  if (errors.length) console.error('--- Page errors ---\n', errors.join('\n'));
  console.error('--- Server ---\n', log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
