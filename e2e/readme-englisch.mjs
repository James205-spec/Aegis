// English demo world for the README and the tour video (V1): a fictional company (Northwind Ltd) with English
// documents, an English account and the AI team – shot with the English interface and English demo answers.
//
// Run:  node e2e/readme-englisch.mjs        (screenshots to docs/screenshots/1430-… to 1435-…)
import { execFileSync, spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8968';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-readme-en-'));
const docs = join(work, 'docs');
mkdirSync(SHOTS, { recursive: true });
execFileSync(PYTHON, [join(ROOT, 'e2e/make_docs_en.py'), docs]);
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
// German words that must not show up anywhere on these screens
const GERMAN = /\b(Guten|Abend|Morgen|Mitarbeiter|bereit|arbeitet|wartet|Wissen|Aufgaben|Einstellungen|Neuer Chat|Suchen|Läuft gerade|Rechner an|Startseite|Frag dein Team|Gefunden|Unterlagen|Seite \d|Quellen|Demo-Modus|Diese Antwort|Treffer|allgemeine|Stichwörtern|Datenbank)\b|„/;

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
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
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'en-GB' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = page) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(500);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const english = async (target = page) => {
    const text = await target.locator('body').innerText();
    const hit = text.match(GERMAN);
    assert.equal(hit?.[0], undefined, `German on the screen: ${hit?.[0]}`);
  };

  console.log('Ægis – English demo world for the README');
  await step('Company, account in English, AI team and knowledge base with English documents', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('PUT', '/sprache', { sprache: 'en' });
    await call('POST', '/e2e/team');
    await call('POST', '/team/agents', { name: 'Theo', preset: 'assistenz', runtime: 'api', personality: 'Friendly and brief, never forgets a meeting.',
      avatar: { mascot: 'tropfen', background: 'minze', badge: 'tasks' } });
    await call('POST', '/team/agents', { name: 'Nova', preset: 'radar', runtime: 'lokal', personality: 'Curious and quick to get excited.',
      avatar: { mascot: 'funke', background: 'neon' } });
    const kb = await call('POST', '/kb', { name: 'HR & policies', description: 'Handbook, travel expenses, IT security' });
    for (const [name, type] of [['Employee Handbook.pdf', 'application/pdf'], ['Travel Expense Policy.pdf', 'application/pdf'],
      ['IT Security Policy.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document']]) {
      const upload = await context.request.post(`${BASE}/api/kb/${kb.id}/documents`, {
        headers: { Origin: BASE }, multipart: { files: { name, mimeType: type, buffer: readFileSync(join(docs, name)) } },
      });
      assert.ok(upload.ok(), await upload.text());
    }
    for (let i = 0; i < 100; i += 1) {
      const { documents } = await call('GET', `/kb/${kb.id}/documents`);
      if (documents.length === 3 && documents.every((d) => d.status === 'indexiert')) break;
      await new Promise((r) => setTimeout(r, 200));
    }
  });

  await step('Start page: greeting, AI brain and team orbit in English', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.side-team .side-agent', { hasText: 'Vera' }).waitFor();
    await page.getByRole('heading', { name: /, Alex$/ }).waitFor();
    await page.waitForTimeout(1200);
    await english();
    await shot('1430-readme-start');
  });

  await step('Chat: English question, answer from the English handbook with page sources', async () => {
    await page.goto(`${BASE}/#/chat`);
    const composer = page.getByLabel('Message', { exact: true });
    await composer.fill('How many vacation days do I get and when does unused vacation expire?');
    await composer.press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    let answer = page.locator('.msg.assistant').last();
    assert.match(await answer.innerText(), /Here is what I found in the documents[\s\S]*30 days of vacation[\s\S]*March 31/);
    assert.match(await answer.locator('.source-card').first().innerText(), /Employee Handbook\.pdf[\s\S]*Page 2/);
    await composer.fill('And how much is the meal allowance on business trips?');
    await composer.press('Enter');
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor({ timeout: 20000 });
    answer = page.locator('.msg.assistant').last();
    assert.match(await answer.innerText(), /£28 per full travel day/);
    assert.match(await answer.innerText(), /Demo mode: the passages are quoted word for word/);
    await page.locator('.rail').getByText('Context window').waitFor();
    await english();
    await shot('1431-readme-chat-sources');
  });

  await step('Demo model understands English prompts: create a task and list the tasks', async () => {
    await page.goto(`${BASE}/#/chat`);
    const composer = page.getByLabel('Message', { exact: true });
    await composer.fill('Add a task: send the Q1 report to the board');
    await composer.press('Enter');
    await page.locator('.msg.assistant', { hasText: 'Done – I created the task' }).waitFor({ timeout: 20000 });
    await composer.fill('Show my open tasks');
    await composer.press('Enter');
    await page.locator('.msg.assistant').nth(1).locator('.msg-meta').waitFor({ timeout: 20000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Here are the tasks \(1\):\s+Send the Q1 report to the board – open/);
    await english();
  });

  await step('AI team: “Ask your team” with an English question', async () => {
    await page.goto(`${BASE}/#/team`);
    await page.locator('.team-card', { hasText: 'Vera' }).waitFor();
    const ask = page.locator('.ask-team input');
    await ask.fill('Vera, what do you already know about Polar Freight Ltd?');
    await page.waitForTimeout(300);
    await english();
    await shot('1432-readme-ask-your-team');
  });

  await step('Phone: start page, AI team and an answer with sources', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-GB' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(`Phone: ${error.message}`));
    await mobile.goto(`${BASE}/#/start`);
    await mobile.getByRole('heading', { name: /, Alex$/ }).waitFor();
    assert.deepEqual(await mobile.locator('.tabbar .tab').allInnerTexts(), ['Home', 'Chat', 'AI Team', 'Knowledge', 'More']);
    await mobile.waitForTimeout(800);
    await english(mobile);
    await mobile.screenshot({ path: join(SHOTS, '1433-readme-phone-start.png'), animations: 'disabled' });
    await mobile.goto(`${BASE}/#/team`);
    await mobile.locator('.team-card', { hasText: 'Vera' }).waitFor();
    await mobile.waitForTimeout(500);
    await english(mobile);
    await mobile.screenshot({ path: join(SHOTS, '1434-readme-phone-team.png'), animations: 'disabled' });
    await mobile.goto(`${BASE}/#/chat`);
    const composer = mobile.getByLabel('Message', { exact: true });
    await composer.fill('How many vacation days do I get and when does unused vacation expire?');
    await mobile.getByRole('button', { name: 'Send', exact: true }).tap();
    await mobile.locator('.msg.assistant .source-card').first().waitFor({ timeout: 20000 });
    await mobile.evaluate(() => document.activeElement.blur());
    await mobile.locator('.tabbar').waitFor();
    await mobile.locator('.msg.user').last().evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await mobile.waitForTimeout(500);
    await english(mobile);
    await mobile.screenshot({ path: join(SHOTS, '1435-readme-phone-answer.png'), animations: 'disabled' });
    await phone.close();
  });

  await step('No errors in the console', async () => {
    assert.deepEqual(errors, []);
  });
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error);
  console.error(log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
