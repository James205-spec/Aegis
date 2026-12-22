// UI test "English chat page" (0.95.0, nightly list L2b): with the language set to English the chat page speaks English –
// greeting and ideas, composer, command menu, answer footer with tool steps, the workspace ("My day", "This answer")
// and the context window. Tool names come from the catalog (tool.<name>); the answer text itself is the model's.
// Run:  node e2e/sprache-chat.mjs        (screenshots to docs/screenshots/1175-…1178-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8959';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-chat-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };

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
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'en-GB' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(500);
    await target.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const composer = page.getByLabel('Message', { exact: true });

  await step('Account in English with the demo model', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
  });

  await step('Empty chat: greeting, ideas, composer and the hint line in English', async () => {
    await page.goto(`${BASE}/#/chat`);
    await composer.waitFor({ timeout: 15000 });
    assert.match(await page.locator('.chat-empty h2, .empty-chat h2, h2').first().innerText(), /^(Good morning|Hello|Good evening), Alex\.$/);
    const text = await page.locator('main').innerText();
    for (const part of ["I'm Ægis. How can I help?", 'Look it up in company knowledge', 'My tasks', 'Create a chart', 'Ægis can be wrong', 'Ctrl K']) {
      assert.ok(text.includes(part), part);
    }
    assert.equal(await composer.getAttribute('placeholder'), 'Ask Ægis – or “/” for commands and skills');
    assert.deepEqual(await page.locator('.rail [role="tab"]').allInnerTexts(), ['My day', 'This answer']);
    assert.doesNotMatch(text, /Fragen Sie|Erste Schritte|Mein Tag|Diese Antwort/);
    await shot(page, '1175-chat-leer-englisch');
  });

  await step('Command menu after “/”: commands with English names and prompts', async () => {
    await composer.fill('/');
    await composer.dispatchEvent('input');
    const slash = page.locator('.slash');
    await slash.waitFor();
    assert.ok((await slash.locator('h3').allTextContents()).includes('Commands'));
    assert.match(await slash.innerText(), /Search the web/);
    await slash.locator('.menu-row', { hasText: 'Create a chart' }).click();
    assert.equal(await composer.inputValue(), 'Create a chart: ');
    await composer.fill('/');
    await composer.dispatchEvent('input');
    await slash.waitFor();
    await shot(page, '1176-befehle-englisch');
    await composer.fill('');
    await composer.dispatchEvent('input');
  });

  await step('Answer: tool step, footer actions, workspace and context window in English', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.locator('.idea', { hasText: 'Create a chart' }).click();
    assert.match(await composer.inputValue(), /^Create a chart: revenue by region/);
    await composer.press('Enter');
    const answer = page.locator('.msg.assistant .msg-meta').first();
    await answer.waitFor({ timeout: 30000 });
    const summary = page.locator('.msg.assistant .steps-summary summary').first();
    assert.match(await summary.innerText(), /1 step/);
    assert.match(await summary.innerText(), /Create chart/);
    const actions = await page.locator('.msg.assistant .act').allInnerTexts();
    assert.ok(actions.some((a) => a.includes('Copy')), actions.join(' | '));
    await page.locator('.rail [role="tab"]', { hasText: 'This answer' }).click();
    const rail = page.locator('.rail');
    await rail.locator('.ctx-card h3', { hasText: 'Context window' }).waitFor();
    assert.match(await rail.innerText(), /used/);
    const railText = await rail.evaluate((el) => el.textContent);
    assert.match(railText, /Steps/);
    assert.match(railText, /Database choice/);
    assert.doesNotMatch(railText, /Kontextfenster|Ablauf|belegt|Datenbank-Auswahl/);
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot(page, '1177-chat-antwort-englisch');
    await page.locator('.rail [role="tab"]', { hasText: 'My day' }).click();
    await rail.locator('h3', { hasText: 'Memory' }).waitFor();
    assert.match(await rail.evaluate((el) => el.textContent), /Scheduled jobs/);
  });

  await step('Phone: the chat in English', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-GB', storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/chat/${page.url().split('/chat/')[1] || ''}`);
    await phonePage.locator('.msg.assistant .msg-meta').first().waitFor({ timeout: 15000 });
    assert.equal(await phonePage.getByLabel('Message', { exact: true }).getAttribute('placeholder'), 'Message Ægis …');
    await shot(phonePage, '1178-handy-chat-englisch');
    await phone.close();
  });

  await step('Back to German: the same page in German', async () => {
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'de' } });
    await page.goto(`${BASE}/#/chat`);
    await page.reload();
    await page.getByLabel('Nachricht', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(await page.getByLabel('Nachricht', { exact: true }).getAttribute('placeholder'), 'Fragen Sie Ægis – oder „/“ für Befehle und Skills');
    assert.deepEqual(await page.locator('.rail [role="tab"]').allInnerTexts(), ['Mein Tag', 'Diese Antwort']);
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
