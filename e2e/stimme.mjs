// UI test "Local voice" (roadmap A2): load Piper and a voice in the settings, hear it, change the speed, have an answer in the
// chat read aloud on desktop and iPhone, remove it again.
// Run:  node e2e/stimme.mjs        (screenshots to docs/screenshots/1370-…1372-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8981';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-voice-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};
let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_stimme.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_DEMO_DELAY: '0' },
});
for (const stream of [server.stdout, server.stderr]) stream.on('data', (d) => { log += d; });

let browser;
try {
  console.log('Ægis local voice');
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(700);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };


  const panel = page.locator('#local-voice');
  const spoken = async (target) => {
    const [answer] = await Promise.all([target.waitForResponse((r) => r.url().endsWith('/api/voice/speak')), target.getByRole('button', { name: 'Vorlesen' }).first().click()]);
    assert.equal(answer.status(), 200);
    assert.match(answer.headers()['content-type'], /^audio\//);
    await target.waitForFunction(() => document.querySelector('.msg .playing'), null, { timeout: 8000 });
  };

  await step('Settings: one button loads the program and the voice', async () => {
    assert.equal((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await page.goto(`${BASE}/#/einstellungen?tab=sprache`);
    await panel.getByText('Noch nicht geladen').waitFor();
    await panel.getByRole('button', { name: 'Laden und verwenden' }).click();
    await panel.getByText('Das Sprachprogramm Piper wird geladen').waitFor();
    await panel.getByText('Die Stimme wird geladen').waitFor();
    await panel.getByText('Antworten liest jetzt diese Stimme vor.').waitFor({ timeout: 20000 });
    assert.equal(await page.locator('select', { has: page.locator('option[value="openai"]') }).last().inputValue(), 'lokal', 'the provider above follows');
    assert.ok(!(await panel.innerText()).match(/voiceLocal\.|undefined|\{\w+\}/), 'every text is filled in');
    await panel.scrollIntoViewIfNeeded();
    await shot(page, '1370-local-voice');
  });

  await step('Listen, and a faster speed that stays', async () => {
    const [answer] = await Promise.all([page.waitForResponse((r) => r.url().endsWith('/api/voice/speak')), panel.getByRole('button', { name: 'Anhören' }).click()]);
    assert.equal(answer.status(), 200);
    await panel.getByLabel('Tempo').selectOption('1.3');
    await page.waitForFunction(async () => (await (await fetch('/api/voice/lokal')).json()).tempo === 1.3);
  });

  await step('An answer in the chat is read aloud by the local voice', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Was kannst du?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    await spoken(page);
    await shot(page, '1371-local-voice-chat');
  });

  await step('iPhone: the same voice, the sound comes from the server', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], locale: 'de-DE', colorScheme: 'dark', storageState: await context.storageState() });
    const small = await phone.newPage();
    const { conversations } = await (async () => ({ conversations: await (await context.request.get(`${BASE}/api/conversations`)).json() }))();
    await small.goto(`${BASE}/#/chat/${conversations[0].id}`);
    await small.locator('.msg.assistant .msg-meta').waitFor();
    await spoken(small);
    await small.goto(`${BASE}/#/einstellungen?tab=sprache`);
    await small.locator('#local-voice').getByText('Antworten liest jetzt diese Stimme vor.').waitFor();
    await small.locator('#local-voice').scrollIntoViewIfNeeded();
    assert.ok(await small.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'no sideways scrolling');
    await shot(small, '1372-local-voice-phone');
    await phone.close();
  });

  await step('Removing it asks first and switches reading aloud off', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=sprache`);
    await panel.getByRole('button', { name: 'Entfernen' }).click();
    await page.locator('.modal').getByRole('button', { name: 'Entfernen' }).click();
    await panel.getByText('Noch nicht geladen').waitFor();
    assert.equal((await (await context.request.get(`${BASE}/api/voice/status`)).json()).tts, false);
  });

  assert.deepEqual(errors, [], `Browser errors: ${errors.join(' | ')}`);
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error, log.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
