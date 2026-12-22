// UI test "Guided first start" (roadmap S2): the link from the installer carries the setup code, then name and language, an
// AI (wrong key, right key, local model with download, demo) and the first question. English switch and phone layout.
// Run:  node e2e/einrichten.mjs        (screenshots to docs/screenshots/1365-…1369-…)
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const { chromium, devices } = createRequire(import.meta.url)('playwright');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8979';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-setup-'));
mkdirSync(SHOTS, { recursive: true });

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};
let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_einrichten.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_DEMO_DELAY: '0' },
});
for (const stream of [server.stdout, server.stderr]) stream.on('data', (d) => { log += d; });

let browser;
try {
  console.log('Ægis guided first start');
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(600);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const complete = async (target) => assert.ok(!(await target.locator('main').innerText()).match(/setup\.|undefined|\{\w+\}/), 'every text is filled in');
  const next = (name) => page.locator('.setup-foot').getByRole('button', { name });

  await step('A fresh Ægis only accepts whoever has the setup code', async () => {
    await page.goto(BASE);
    await page.getByLabel('Name').fill('Ada Lorenz');
    await page.getByLabel('E-Mail-Adresse').fill('ada@nordlicht.example');
    await page.getByLabel('Passwort').fill('Nordlicht-Admin-2026');
    await page.getByLabel('Einrichtungs-Code').fill('AAAA-BBBB-CCCC');
    await page.getByRole('button', { name: 'Administrator-Konto anlegen' }).click();
    await page.getByText('Der Einrichtungs-Code stimmt nicht.').waitFor();
    await page.goto('about:blank');
    await page.goto(`${BASE}/#/?code=KM4T-9XWE-RH2C`);
    assert.equal(await page.getByLabel('Einrichtungs-Code').inputValue(), 'KM4T-9XWE-RH2C', 'the link fills in the code');
    await page.getByLabel('Name').fill('Ada Lorenz');
    await page.getByLabel('E-Mail-Adresse').fill('ada@nordlicht.example');
    await page.getByLabel('Passwort').fill('Nordlicht-Admin-2026');
    await shot(page, '1365-setup-code');
    await page.getByRole('button', { name: 'Administrator-Konto anlegen' }).click();
    await page.getByRole('heading', { name: 'Ægis einrichten' }).waitFor();
  });

  await step('Name and language; switching the language stays on the step', async () => {
    await page.getByRole('radio', { name: 'English' }).click();
    await page.getByRole('heading', { name: 'Set up Ægis' }).waitFor();
    await complete(page);
    await page.getByRole('radio', { name: 'Deutsch' }).click();
    await page.getByRole('heading', { name: 'Ægis einrichten' }).waitFor();
    await page.getByLabel(/Name der Firma/).fill('Nordlicht GmbH');
    await next('Weiter').click();
    await page.getByRole('heading', { name: 'Welche KI soll antworten?' }).waitFor();
    await page.locator('.sidebar .brand', { hasText: 'Nordlicht GmbH' }).waitFor();
  });

  await step('A wrong key is explained, the right one leads on', async () => {
    await page.getByLabel('API-Schlüssel', { exact: false }).fill('wrong-key');
    await next('Prüfen und verwenden').click();
    await page.locator('.setup-step .form-error:not([hidden])').waitFor();
    await complete(page);
    await shot(page, '1366-setup-ai');
    await page.getByLabel('API-Schlüssel', { exact: false }).fill('demo-key-1234');
    await next('Prüfen und verwenden').click();
    await page.getByRole('heading', { name: 'Ægis ist startklar' }).waitFor();
    await page.getByText('Es antwortet ministral-14b-2512.').waitFor();
    await complete(page);
    await shot(page, '1367-setup-done');
  });

  await step('A local model: Ollama is found, the download runs, Ægis switches by itself', async () => {
    await next('Zurück').click();
    await page.locator('[data-choice="lokal"]').click();
    await page.getByText('Auf diesem Rechner antwortet kein Ollama.').waitFor();
    assert.equal((await context.request.post(`${BASE}/e2e/ollama`)).status(), 200);
    await page.getByRole('button', { name: 'Noch einmal suchen' }).click();
    const model = page.getByLabel('Modell', { exact: false }).last();
    await model.waitFor();
    assert.match(await model.locator('option').first().innerText(), /Vorschlag/);
    await next('Verwenden').click();
    await page.locator('.setup-detail progress').waitFor();
    await page.getByText(/ GB von /).waitFor();
    await complete(page);
    await shot(page, '1368-setup-download');
    await page.getByRole('heading', { name: 'Ægis ist startklar' }).waitFor({ timeout: 20000 });
    const status = await (await context.request.get(`${BASE}/api/einrichtung`)).json();
    assert.equal(status.ki.art, 'lokal');
  });

  await step('Keyboard only: the demo mode', async () => {
    await next('Zurück').focus();
    await page.keyboard.press('Enter');
    await page.locator('[data-choice="demo"]').focus();
    await page.keyboard.press('Space');
    await page.getByText(/ist kein Sprachmodell/).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.dataset.choice), 'demo', 'the focus stays on the choice');
    await next('Demo-Modus verwenden').focus();
    await page.keyboard.press('Enter');
    await page.getByRole('heading', { name: 'Ægis ist startklar' }).waitFor();
  });

  await step('Phone: nothing sticks out', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], locale: 'de-DE', colorScheme: 'dark', storageState: await context.storageState() });
    const small = await phone.newPage();
    await small.goto(`${BASE}/#/einrichten`);
    await small.locator('.setup-foot').getByRole('button', { name: 'Weiter' }).click();
    await small.locator('[data-choice="schluessel"]').click();
    assert.ok(await small.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'no sideways scrolling');
    await shot(small, '1369-setup-phone');
    await phone.close();
  });

  await step('The first question goes straight into the chat, and the guide is done', async () => {
    await page.locator('.setup-ask').first().click();
    await page.locator('.msg.user', { hasText: 'Was kannst du alles für mich tun?' }).waitFor();
    await page.locator('.msg.assistant .msg-meta').first().waitFor({ timeout: 20000 });
    assert.equal((await (await context.request.get(`${BASE}/api/einrichtung`)).json()).offen, false);
  });

  assert.deepEqual(errors, []);
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error);
  console.error(log.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
