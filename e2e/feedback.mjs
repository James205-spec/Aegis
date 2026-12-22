// UI test "Chat feedback" (0.92.0, nightly list T1): thumbs up/down under every answer. Up keeps question + answer as a
// training example; down asks for the better answer, which becomes the example with the old answer as the rejected one
// (preference training). Everything lands in the sensitive dataset „Aus meinem Feedback – <model>“.
// Run:  node e2e/feedback.mjs        (screenshots to docs/screenshots/1170-…1174-…)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8955';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-feedback-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0' },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (name, target, block = 'center') => {
    if (target) await target.evaluate((el, b) => el.scrollIntoView({ block: b, behavior: 'instant' }), block);
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const say = async (text) => {
    const before = await page.locator('.msg.assistant .msg-meta').count();
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
    return page.locator('.msg.assistant').last();
  };
  const examples = async () => {
    const overview = await (await api.get(`${BASE}/api/feedback`)).json();
    return overview.datensaetze;
  };

  await step('Account', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
  });

  let first;
  let chatUrl = '';
  await step('Thumbs up: the answer becomes a training example', async () => {
    await page.goto(`${BASE}/#/chat`);
    first = await say('Was ist Ægis?');
    const up = first.locator('.fb-gut');
    assert.equal(await up.getAttribute('title'), 'Gute Antwort – als Trainingsbeispiel merken');
    await up.click();
    await page.locator('.toast', { hasText: 'Als Trainingsbeispiel gespeichert' }).waitFor();
    assert.equal(await up.getAttribute('aria-pressed'), 'true');
    const sets = await examples();
    assert.equal(sets.length, 1);
    assert.match(sets[0].name, /^Aus meinem Feedback – /);
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('1170-feedback-thumbs-up', first);
  });

  await step('Thumbs down asks for the better answer (sheet)', async () => {
    const second = await say('Wie viele Urlaubstage habe ich?');
    await second.locator('.fb-schlecht').click();
    const sheet = page.locator('.modal.fb-sheet');
    await sheet.waitFor();
    assert.match(await sheet.innerText(), /Was wäre besser gewesen\?/);
    await sheet.locator('textarea').fill('Sie haben 30 Urlaubstage im Jahr, dazu Heiligabend und Silvester frei. Resturlaub verfällt am 31. März.');
    await shot('1171-feedback-better-answer');
    await sheet.getByRole('button', { name: 'Bessere Antwort speichern' }).click();
    await page.locator('.toast', { hasText: 'mit Gegenbeispiel' }).waitFor();
    assert.equal(await second.locator('.fb-schlecht').getAttribute('aria-pressed'), 'true');
    chatUrl = page.url();
  });

  await step('The dataset holds both, marked as chat feedback, sensitive', async () => {
    const [set] = await examples();
    await page.goto(`${BASE}/#/feintuning/daten/${set.id}`);
    await page.locator('.ft-example, .ft-ex').first().waitFor({ timeout: 15000 });
    const text = await page.locator('main').innerText();
    assert.match(text, /Chat-Feedback/);
    assert.match(text, /30 Urlaubstage/);
    const data = await (await api.get(`${BASE}/api/finetune/datasets/${set.id}`)).json();
    assert.equal(data.sensitive, true);
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await page.getByRole('tab', { name: 'Chat-Feedback', exact: true }).click();
    await page.waitForTimeout(600);
    await shot('1172-feedback-dataset', page.getByText('30 Urlaubstage').first());
  });

  await step('Reload: votes stay; same thumb again takes it back', async () => {
    await page.goto(chatUrl);
    const answer = page.locator('.msg.assistant').first();
    await answer.locator('.fb-gut[aria-pressed="true"]').waitFor({ timeout: 15000 });
    await answer.locator('.fb-gut').click();
    await page.locator('.toast', { hasText: 'Bewertung zurückgenommen' }).waitFor();
    assert.equal(await answer.locator('.fb-gut').getAttribute('aria-pressed'), 'false');
    const overview = await (await api.get(`${BASE}/api/feedback`)).json();
    assert.equal(overview.gut, 0);
    assert.equal(overview.schlecht, 1);
  });

  await step('In English: same buttons, texts from the catalog', async () => {
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
    await page.reload();
    const answer = page.locator('.msg.assistant').last();
    await answer.locator('.fb-schlecht').waitFor({ timeout: 15000 });
    assert.equal(await answer.locator('.fb-gut').getAttribute('title'), 'Good answer – keep as a training example');
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'de' } });
  });

  await step('iPhone: thumbs and the sheet from below', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(page.url());
    const answer = phonePage.locator('.msg.assistant').first();
    await answer.locator('.fb-schlecht').waitFor({ timeout: 15000 });
    await answer.locator('.fb-schlecht').click();
    await phonePage.locator('.modal.fb-sheet').waitFor();
    await phonePage.waitForTimeout(700);
    await phonePage.screenshot({ path: join(SHOTS, '1173-handy-feedback.png') });
    await phone.close();
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} flows passed.`);
} catch (error) {
  console.error(error);
  console.error('--- Server ---\n', log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
