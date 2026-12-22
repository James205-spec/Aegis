// Oberflächentest „Telegram-Anfragen unter Läuft gerade“: Eine Nachricht vom Handy an den Bot erscheint sofort im
// Leitstand (Knopf pulsiert, Text der Anfrage, was Ægis gerade tut), lässt sich im Web-Chat live mitlesen und
// verschwindet, sobald die Antwort raus ist. Dazu Einstellungen → Modelle mit Ministral 3 14B für Chat und Telegram.
//   node e2e/telegram-laeuft.mjs        (Screenshots 750–754)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8857';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-telegram-laeuft-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_telegram_laeuft.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = page, opts = {}) => {
    await target.waitForTimeout(400);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };

  console.log('Ægis Telegram-Anfragen unter „Läuft gerade“');
  await step('Konto anlegen, Startseite: alles ruhig', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await page.goto(`${BASE}/#/start`);
    await page.locator('.live-btn').waitFor();
    assert.equal(await page.locator('.live-btn.busy').count(), 0);
  });

  await step('Nachricht vom Handy an den Bot: Leitstand pulsiert und zeigt die Anfrage mit Stand', async () => {
    await call('POST', '/e2e/telegram');
    await page.locator('.live-btn.busy').waitFor({ timeout: 15000 }); // ohne Neuladen – der Leitstand fragt selbst nach
    assert.equal(await page.locator('.live-count').innerText(), '1');
    await page.locator('.live-btn').click();
    const panel = page.locator('.live-panel');
    await panel.getByText('Anfragen über Telegram').waitFor();
    const text = await panel.innerText();
    assert.ok(text.includes('Telegram: „Wie zuverlässig liefert Polarstern Logistik?“'), text);
    assert.match(text, /Ægis nutzt OSINT-Prüfung: Firma · 2 Schritte · ministral-14b-2512 · seit/);
    await shot('750-leitstand-telegram-anfrage');
  });

  await step('Sprung in den Chat: die Telegram-Antwort entsteht live im Web-Chat', async () => {
    await page.locator('.live-panel .live-item').first().click();
    await page.waitForFunction(() => location.hash.startsWith('#/chat/'));
    await page.getByText('Wie zuverlässig liefert Polarstern Logistik?').first().waitFor();
    await page.getByText('OSINT-Prüfung: Firma').first().waitFor();
    await call('POST', '/e2e/weiter'); // Werkzeug fertig, Ægis beginnt zu schreiben – live im Web-Chat
    await page.getByText('im Handelsregister Hamburg eingetragen').first().waitFor();
    await shot('751-chat-telegram-live');
  });

  await step('Antwort raus: Text vollständig, Leitstand wieder ruhig', async () => {
    await call('POST', '/e2e/weiter');
    await page.getByText('das Impressum passt zu den Registerdaten').first().waitFor({ timeout: 10000 });
    await page.locator('.live-btn:not(.busy)').waitFor({ timeout: 15000 });
    await shot('752-chat-telegram-fertig');
  });

  await step('Einstellungen → Modelle: Ministral 3 14B für Chat und Telegram, getrennt einstellbar', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=ki`);
    await page.getByText('Modell für Telegram').first().waitFor();
    const values = await page.locator('input').evaluateAll((els) => els.map((e) => e.value));
    assert.ok(values.filter((v) => v === 'ministral-14b-2512').length >= 2, `Werte: ${values.join(', ')}`);
    await shot('753-einstellungen-modell-telegram');
  });

  await step('Handy: Startseite zeigt die laufende Telegram-Anfrage unter „Läuft gerade“', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/`);
    await mobile.getByLabel('E-Mail').fill(ADMIN.email);
    await mobile.getByLabel('Passwort').fill(ADMIN.password);
    await mobile.getByRole('button', { name: 'Anmelden' }).click();
    await mobile.locator('.tabbar').waitFor();
    await call('POST', '/e2e/telegram');
    await mobile.waitForTimeout(800);
    await mobile.goto(`${BASE}/#/start`);
    const widget = mobile.locator('.wg-live');
    await widget.getByText('Telegram: „Wie zuverlässig liefert Polarstern Logistik?“').waitFor({ timeout: 15000 });
    await widget.getByText('Telegram:').first().evaluate((el) => el.closest('.wg-live').scrollIntoView({ block: 'center' }));
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'kein seitliches Scrollen');
    await shot('754-handy-telegram-laeuft', mobile);
    await call('POST', '/e2e/weiter');
    await call('POST', '/e2e/weiter');
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
