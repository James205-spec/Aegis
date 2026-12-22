// UI test "English settings page" (0.96.0, nightly list L2c1; L2c2 since 0.97.0): with the language set to English the
// settings page with all its tabs, the profile, the user list and the audit log speak English – navigation, section intros, provider cards, every setting label and
// help text (catalog keys setting.<key>), choices, the save bar and the account dialog. The server keeps sending German
// labels; a label the catalog doesn't know in exactly that wording is shown as sent.
// Run:  node e2e/sprache-einstellungen.mjs        (screenshots to docs/screenshots/1180-…1187-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8963';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-settings-'));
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
  const main = page.locator('main');

  await step('Account in English with the demo model and a colleague', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await api.post(`${BASE}/api/users`, { data: { name: 'Sam Rivera', email: 'sam@northwind.example', role: 'mitarbeiter', department: 'Sales', password: 'Northwind-Sam-2026' } });
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
  });

  await step('Models & providers: navigation, intro, labels, choices and provider cards in English', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=ki`);
    await page.locator('.settings-section-head h2').waitFor({ timeout: 15000 });
    assert.equal(await page.locator('.page-head h1').innerText(), 'Settings');
    assert.equal(await page.locator('.settings-section-head h2').innerText(), 'Models & providers');
    const groups = (await page.locator('.settings-nav-title').allTextContents()).map((s) => s.trim());
    assert.deepEqual(groups, ['Access', 'AI', 'Areas', 'Channels', 'System']);
    const text = await main.innerText();
    for (const part of ['Default for all employees', 'Default provider', 'Default model', 'Model for Telegram', 'Temperature',
      'Maximum agent steps per answer', 'Additional instructions for Ægis', 'Test connection', 'Models in the chat', 'Own provider']) {
      assert.ok(text.includes(part), part);
    }
    const options = await page.locator('.settings-content select').first().locator('option').allTextContents();
    assert.ok(options.includes('Demo mode (no language model)'), options.join(' | '));
    assert.doesNotMatch(text, /Standard für alle|Temperatur\b|Verbindung testen|Modelle im Chat/);
    await shot(page, '1180-einstellungen-ki-englisch');
  });

  await step('Research (OSINT): help texts, role choices and the save bar', async () => {
    await page.locator('.settings-nav button', { hasText: 'Research (OSINT)' }).click();
    await page.getByText('Who may research?').waitFor({ timeout: 10000 });
    const text = await main.innerText();
    for (const part of ['OSINT research on', 'Research in public sources via the "Research" page', 'Delete results after (days)',
      'Follow-up research on findings', 'AI investigator (independent search)', 'Sanctions lists']) {
      assert.ok(text.includes(part), part);
    }
    const roles = page.locator('.field', { hasText: 'Who may research?' }).locator('select');
    assert.deepEqual(await roles.locator('option').allTextContents(), ['Administrators only', 'Administrators and team leads', 'All employees']);
    await roles.selectOption('admin,manager');
    await page.locator('.save-bar').waitFor({ state: 'visible' });
    assert.match(await page.locator('.save-bar').innerText(), /Unsaved changes[\s\S]*Discard[\s\S]*Save/);
    await shot(page, '1181-einstellungen-recherche-englisch');
    await page.locator('.save-bar button', { hasText: 'Discard' }).click();
  });

  await step('A setting text the catalog does not know in that wording stays as the server sent it', async () => {
    const shown = await page.evaluate(async () => {
      const { settingSpec } = await import('/static/js/views/admin.js');
      return [settingSpec({ key: 'temperature', label: 'Temperatur', help: '' }), settingSpec({ key: 'temperature', label: 'Kreativität', help: 'Neu' })];
    });
    assert.deepEqual(shown.map((s) => [s.label, s.help]), [['Temperature', ''], ['Kreativität', 'Neu']]);
  });

  await step('Users: list, count and the account dialog in English', async () => {
    await page.goto(`${BASE}/#/benutzer`);
    await page.locator('table.data tbody tr').nth(1).waitFor({ timeout: 10000 });
    assert.equal(await page.locator('.page-head h1').innerText(), 'Users');
    assert.match(await page.locator('.page-head p').innerText(), /^2 active accounts\. The role decides/);
    assert.deepEqual((await page.locator('table.data th').allTextContents()).map((s) => s.trim()).filter(Boolean),
      ['Name', 'Role', 'Department', 'Telegram', 'Last sign-in', 'Actions']);
    assert.ok((await main.innerText()).includes('(you)'));
    await page.locator('.page-head button', { hasText: 'New account' }).click();
    const dialog = page.locator('.modal');
    await dialog.waitFor();
    const text = await dialog.innerText();
    for (const part of ['New account', 'Email address', 'Initial password', 'Stored only as an Argon2id hash.', 'Team lead:', 'Create account', 'Cancel']) {
      assert.ok(text.includes(part), part);
    }
    await shot(page, '1182-benutzer-englisch');
    await dialog.locator('button', { hasText: 'Cancel' }).click();
  });

  await step('Audit log in English, also on the phone', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-GB', storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/protokoll`);
    await phonePage.locator('table.data tbody tr').first().waitFor({ timeout: 15000 });
    assert.equal(await phonePage.locator('.page-head h1').innerText(), 'Audit log');
    const badges = await phonePage.locator('table.data tbody .badge').allTextContents();
    assert.ok(badges.includes('First setup'), badges.join(' | '));
    assert.ok(badges.includes('Settings changed'), badges.join(' | '));
    await shot(phonePage, '1183-handy-protokoll-englisch');
    await phone.close();
  });

  const tab = async (id, title) => {
    await page.goto(`${BASE}/#/einstellungen?tab=${id}`);
    await page.reload();
    await page.locator('.settings-nav button.active').waitFor({ timeout: 15000 });
    if (title) await page.getByText(title, { exact: false }).first().waitFor({ timeout: 15000 });
    return main.innerText();
  };

  await step('Keys & access: summary, filters and key cards in English', async () => {
    const text = await tab('schluessel', 'Check all');
    for (const part of ['Keys & access', 'All API keys in one place', 'Check all']) assert.ok(text.includes(part), part);
    assert.deepEqual((await page.locator('.key-toolbar .segmented button').allTextContents()).map((s) => s.trim()), ['All', 'Set up', 'Missing', 'Problems']);
    assert.equal(await page.locator('.key-search').getAttribute('placeholder'), 'Search keys or areas …');
    assert.doesNotMatch(text, /Alle prüfen|Eingerichtet|Schlüssel & Zugänge/);
    await shot(page, '1184-einstellungen-schluessel-englisch');
  });

  await step('Desktop access, system prompt, updates and security tabs in English', async () => {
    let text = await tab('zugriff', 'Log');
    assert.ok(text.includes('Ægis runs as a server here') || text.includes('Allow desktop access'), 'desktop access intro');
    assert.ok(text.includes('Every request – allowed, denied or expired'), 'access log');
    text = await tab('systemprompt', 'Base instruction');
    for (const part of ['Base instruction', 'Reset to default', 'View the full request']) assert.ok(text.includes(part), part);
    await shot(page, '1185-einstellungen-systemprompt-englisch');
    text = await tab('updates', 'How updates arrive');
    for (const part of ['How updates arrive', 'GitHub, branch main', 'Changes collect here.']) assert.ok(text.includes(part), part);
    text = await tab('server', 'Transfer data');
    assert.ok(text.includes('Move to the Raspberry Pi') || text.includes('Transfer data to another server'), 'server tab');
    text = await tab('sicherheit', 'Safety override');
    for (const part of ['Encryption', 'Safety override', 'Set password']) assert.ok(text.includes(part), part);
    assert.doesNotMatch(text, /Admin-Passwort festlegen|Verschlüsselung/);
  });

  await step('Profile: details, memory, notifications and display in English', async () => {
    await page.goto(`${BASE}/#/profil`);
    await page.getByText('Change password').first().waitFor({ timeout: 15000 });
    const text = await main.innerText();
    for (const part of ['Details', 'Department', 'Change password', 'Current password', 'Memory', 'Remember', 'Display', 'Color scheme']) {
      assert.ok(text.includes(part), part);
    }
    assert.doesNotMatch(text, /Passwort ändern|Gedächtnis|Größe der Oberfläche/);
    await shot(page, '1186-profil-englisch');
  });

  await step('Profile on the phone in English', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-GB', storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/profil`);
    await phonePage.getByText('Memory').first().waitFor({ timeout: 15000 });
    await shot(phonePage, '1187-handy-profil-englisch');
    await phone.close();
  });

  await step('Back to German: the same settings in German', async () => {
    await api.put(`${BASE}/api/sprache`, { data: { sprache: 'de' } });
    await page.goto(`${BASE}/#/einstellungen?tab=ki`);
    await page.reload();
    await page.locator('.settings-section-head h2').waitFor({ timeout: 15000 });
    assert.equal(await page.locator('.settings-section-head h2').innerText(), 'Modelle & Anbieter');
    const text = await main.innerText();
    for (const part of ['Standard für alle Mitarbeitenden', 'Temperatur', 'Verbindung testen']) assert.ok(text.includes(part), part);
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
