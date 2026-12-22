// UI test "English pages, part 1" (nightly list L3a): with the language set to English the home page with its widgets,
// the widget catalog, the lab, tasks, jobs, usage & costs and the sidebar editor speak English – also on the phone.
// The server keeps sending German widget and navigation names; the client translates them by key and shows a name it
// doesn't know as sent. Texts written by the server itself (roles of the AI team members, for example) follow in L4.
// Run:  node e2e/sprache-seiten.mjs        (screenshots to docs/screenshots/1188-…1194-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8965';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-pages-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
// Typical German UI words that must not show up on an English page
const GERMAN_UI = /\b(Läuft gerade|Neueste Akten|Begrüßung|Aufgaben|Aufträge|Vorlagen|Speichern|Abbrechen|Hinzufügen|Öffnen|Einstellungen|Verbrauch|Kosten|Diagramme|bereit für|arbeitet|Mitarbeiter|heute|gestern)\b/;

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
  const main = page.locator('main');
  // Only what the page itself writes: names and roles of the AI team members come from the server (L4)
  const uiText = async (target = main) => (await target.innerText()).replace(/Rechercheagentin|Coding-Agent/g, '');

  await step('Account in English with the demo model', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
  });

  await step('Home page: greeting, widget titles and AI team in English', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.sg-title').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(800);
    const titles = (await page.locator('.sg-title').allTextContents()).map((s) => s.trim());
    for (const title of ['AI brain', 'Team orbit', 'Running now', 'Your AI team', 'Latest case files', 'Everything in Ægis']) {
      assert.ok(titles.includes(title), `${title} in ${titles.join(' | ')}`);
    }
    const text = await uiText();
    assert.match(text, /Good (morning|afternoon|evening|night), Alex/);
    assert.ok(text.includes('2 team members'), 'team count');
    assert.ok(text.includes('Vera, what did you find out most recently?'), 'example question');
    assert.doesNotMatch(text, GERMAN_UI);
    await shot(page, '1188-startseite-englisch');
  });

  await step('Widget catalog: categories, names, sizes and templates in English', async () => {
    await page.getByRole('button', { name: 'Design home page' }).click();
    await page.locator('.sg-bar').getByRole('button', { name: 'Add widget' }).click();
    const dialog = page.locator('.sg-catalog');
    await dialog.waitFor();
    const heads = (await dialog.locator('.sg-cat h3').allTextContents()).map((s) => s.trim());
    for (const head of ['3D views', 'Charts', 'Work', 'Templates']) assert.ok(heads.includes(head), `${head} in ${heads.join(' | ')}`);
    const text = await dialog.innerText();
    for (const part of ['Costs per day', 'Knowledge galaxy (3D)', 'Address in 3D', 'Key figures with trend', 'Command center', 'Numbers & charts']) {
      assert.ok(text.includes(part), part);
    }
    assert.match(text, /Small · Medium|Medium · Large|Wide/);
    assert.doesNotMatch(text, /Kosten je Tag|Wissens-Galaxie|Kommandozentrale|Klein|Mittel|Breit/);
    await shot(page, '1189-widget-katalog-englisch');
    await page.keyboard.press('Escape');
  });

  await step('Look of a chart widget: chart types and colors in English', async () => {
    await page.locator('.sg-bar').getByRole('button', { name: 'Add widget' }).click();
    await page.locator('.sg-card[data-widget="kosten_verlauf"]').getByRole('button').first().click();
    const frame = page.locator('.sg-item[data-widget="kosten_verlauf"], [data-widget="kosten_verlauf"].sg-item').first();
    await frame.waitFor({ timeout: 10000 });
    await frame.locator('.sg-look').click();
    const look = page.locator('.sg-look-dialog');
    await look.waitFor();
    const variants = (await look.locator('.sg-look-variants span').allTextContents()).map((s) => s.trim());
    assert.deepEqual(variants.slice(0, 4), ['Area', 'Line', 'Columns', 'Dots']);
    const text = await look.innerText();
    assert.match(text, /Chart type/i); assert.match(text, /\bColor\b/i);
    assert.ok(text.includes('Ocean') && text.includes('Rainbow'), 'color names');
    await page.keyboard.press('Escape');
  });

  await step('Lab, tasks and jobs in English', async () => {
    await page.goto(`${BASE}/#/labor`);
    await page.locator('.page-head h1').waitFor();
    assert.equal(await page.locator('.page-head h1').innerText(), 'Lab');
    let text = await uiText();
    for (const part of ['Local AI', 'Hardware check', 'Model folder', 'Fine-tuning', 'AI computers']) assert.ok(text.includes(part), part);
    assert.doesNotMatch(text, GERMAN_UI);

    await page.goto(`${BASE}/#/aufgaben`);
    await page.locator('.page-head h1').waitFor();
    assert.equal(await page.locator('.page-head h1').innerText(), 'Tasks');
    text = await uiText();
    for (const part of ['New task', 'Open', 'In progress', 'Done']) assert.ok(text.includes(part), part);
    assert.doesNotMatch(text, GERMAN_UI);

    await page.goto(`${BASE}/#/auftraege`);
    await page.locator('.page-head h1').waitFor();
    assert.equal(await page.locator('.page-head h1').innerText(), 'Jobs');
    text = await uiText();
    for (const part of ['New job', 'Start with a template', 'Daily briefing', 'Weekly review', 'Industry news']) assert.ok(text.includes(part), part);
    assert.doesNotMatch(text, GERMAN_UI);
    await page.evaluate(() => document.querySelectorAll('#toasts .toast').forEach((n) => n.remove()));  // leftover from adding a widget
    await shot(page, '1190-auftraege-englisch');
  });

  await step('Usage & costs: English texts and amounts typed the English way', async () => {
    await page.goto(`${BASE}/#/verbrauch`);
    await page.locator('.page-head h1').waitFor();
    assert.equal(await page.locator('.page-head h1').innerText(), 'Usage & costs');
    const input = main.locator('input[inputmode="decimal"]').first();
    assert.equal(await input.getAttribute('placeholder'), 'e.g. 25');
    await input.fill('1,250.50');
    await main.getByRole('button', { name: 'Save' }).first().click();
    await page.getByText('Monthly budget saved').first().waitFor({ timeout: 10000 }).catch(() => {});
    const data = await (await api.get(`${BASE}/api/verbrauch`)).json();
    assert.equal(data.budget_eur, 1250.5);
    await page.reload();
    await page.locator('.page-head h1').waitFor();
    await page.waitForTimeout(600);
    assert.equal(await main.locator('input[inputmode="decimal"]').first().inputValue(), '1250.5');
    const text = await uiText();
    for (const part of ['Costs this month', 'Monthly budget', 'By provider', 'By area', 'By device']) {
      assert.ok(text.toLowerCase().includes(part.toLowerCase()), part);
    }
    assert.doesNotMatch(text, /\d,\d\d €|Monatsbudget|Nach Anbieter/);
    await shot(page, '1191-verbrauch-englisch');
  });

  await step('Sidebar editor: features with English descriptions', async () => {
    await page.goto(`${BASE}/#/seitenleiste`);
    await page.locator('.page-head h1').waitFor();
    assert.equal(await page.locator('.page-head h1').innerText(), 'Customize the sidebar');
    const text = await uiText();
    for (const part of ["Your home page: what's coming up, what the AI team has done.", 'The task board for you and your team.',
      'All API keys in one place.', 'Who did what when.']) assert.ok(text.includes(part), part);
    assert.doesNotMatch(text, /Deine Startseite|Das Aufgaben-Board|Alle API-Schlüssel/);
    await shot(page, '1192-seitenleiste-englisch');
  });

  await step('Home page on the phone in English', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'en-GB' });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password } });
    await phonePage.goto(`${BASE}/#/start`);
    await phonePage.locator('.sg-title').first().waitFor({ timeout: 15000 });
    await phonePage.waitForTimeout(800);
    const text = (await phonePage.locator('main').innerText()).replace(/Rechercheagentin|Coding-Agent/g, '');
    assert.match(text, /Good (morning|afternoon|evening|night), Alex/);
    assert.doesNotMatch(text, GERMAN_UI);
    const tabs = (await phonePage.locator('.tab span').allTextContents()).map((s) => s.trim());
    assert.ok(tabs.includes('Home'), tabs.join(' | '));
    await shot(phonePage, '1193-handy-startseite-englisch');
    await phone.close();
  });

  await step('Back to German: the same widgets in German', async () => {
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'de' } });
    await page.goto(`${BASE}/#/start`);
    await page.reload();
    await page.locator('.sg-title').first().waitFor({ timeout: 15000 });
    const titles = (await page.locator('.sg-title').allTextContents()).map((s) => s.trim());
    for (const title of ['KI-Gehirn', 'Läuft gerade', 'Neueste Akten']) assert.ok(titles.includes(title), `${title} in ${titles.join(' | ')}`);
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
