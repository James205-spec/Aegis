// Oberflächentest „Lokale Modelle schneller und automatisch wählen“ (2026-11-27):
// umbenannte Exemplare unten im Chat wählbar, Modell-Routing nach Trainingsdaten, Modell bleibt im Speicher.
//   xvfb-run -a -s "-screen 0 1600x1100x24" node e2e/routing.mjs   → Screenshots 640–646
// (ohne xvfb-run fehlen nur die beiden Fotos mit offener Modellauswahl, 641 und 645)
//
// Ollama, Mac-Hardware und zwei feingetunte Modelle sind nachgestellt (e2e/serve_routing.py) – kein Netz nötig.
import { spawn, execFileSync } from 'node:child_process';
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
const PORT = process.env.AEGIS_E2E_PORT || '8871';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const HEADFUL = !!process.env.DISPLAY;
const work = mkdtempSync(join(tmpdir(), 'aegis-routing-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_routing.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
    AEGIS_BACKGROUND: '0', AEGIS_CHAT_DELAY: '0.3' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch({ headless: !HEADFUL });
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name, target = page) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
  const askChat = async (text) => {
    const count = await page.locator('.msg.assistant').count();
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
    await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant').length > n && !document.querySelector('.msg.assistant.live')
      && document.querySelectorAll('.msg.assistant .msg-meta').length > n, count, { timeout: 30000 });
    return page.locator('.msg.assistant').last();
  };
  // Offenes <select>-Menü: das zeichnet nur ein echtes Fenster (xvfb), nicht der Headless-Modus
  const openMenuShot = async (name, select) => {
    if (!HEADFUL) { console.log(`    (${name} übersprungen – ohne Bildschirm kein offenes Menü)`); return; }
    const own = await chromium.launch({ headless: false, args: ['--disable-features=Translate,TranslateUI', '--window-position=0,0', '--window-size=1600,1100', '--lang=de-DE', '--accept-lang=de-DE,de'], env: { ...process.env, LANGUAGE: 'de', LANG: 'de_DE.UTF-8' } });
    const plain = await own.newContext({ viewport: null, colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await plain.newPage();
    await p.goto(`${BASE}/#/chat`);
    await p.locator(select).waitFor();
    await p.locator('.warm-dot.ready').waitFor({ timeout: 10000 }).catch(() => {});
    await p.waitForTimeout(600);
    await p.locator(select).click();
    await p.waitForTimeout(1500);
    execFileSync('import', ['-window', 'root', join(SHOTS, `${name}.png`)]);
    await p.keyboard.press('Escape');
    await own.close();
  };

  console.log('Ægis Lokale Modelle: Auswahl, Routing, Tempo');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('POST', '/lokal/modus', { mode: 'lokal', model: 'kai-coder:8b' });

  await step('Chat: umbenannte Exemplare unten wählbar, Modell vorgeladen', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    const labels = await page.locator('.model-select option').allInnerTexts();
    for (const name of ['Kai-Coder', 'Mac & Windows-Profi', 'Vera', 'Qwen 3 8B']) assert.ok(labels.includes(name), `${name} fehlt: ${labels}`);
    assert.equal(await page.locator('.model-select option:checked').innerText(), 'Kai-Coder');
    await page.locator('.warm-dot.ready').waitFor({ timeout: 10000 });
    assert.match(await page.locator('.warm-dot').getAttribute('title'), /ist geladen/);
    await quiet();
    await shot('640-chat-exemplare-vorgeladen');
  });

  await openMenuShot('641-chat-modellauswahl-exemplare', '.model-select');

  await step('Routing: Code-Modell gewählt, Windows-Frage → Mac & Windows-Profi', async () => {
    const answer = await askChat('Wie mache ich unter Windows einen Screenshot und wo finde ich ihn danach im Explorer?');
    const line = answer.locator('.model-route');
    await line.waitFor();
    const text = await line.innerText();
    assert.match(text, /Mac & Windows-Profi/);
    assert.match(text, /statt Kai-Coder/);
    assert.match(text, /Mac & Windows bedienen/);
    assert.match(await answer.locator('.msg-meta').innerText(), /Mac & Windows-Profi/);
    await answer.locator('.load-badge').waitFor();
    await shot('642-routing-mac-windows-profi');
  });

  await step('Routing: Code-Frage bleibt beim Code-Modell, Modell im Speicher', async () => {
    const answer = await askChat('Schreibe eine Python-Funktion mit Unittest, die Rechnungen nach Datum sortiert.');
    assert.equal(await answer.locator('.model-route').count(), 0);
    const meta = await answer.locator('.msg-meta').innerText();
    assert.match(meta, /Kai-Coder/);
    assert.match(meta, /im Speicher/);
    await shot('643-routing-code-bleibt-im-speicher');
  });

  await step('Lokale KI: Tempo, Routing ausprobieren, Profile der Modelle', async () => {
    await page.goto(`${BASE}/#/lokal/einrichten`);
    const panel = page.locator('.lk-speed');
    await panel.waitFor();
    await panel.locator('.lk-route-card').first().waitFor();
    await panel.getByLabel('Frage zum Ausprobieren').fill('Wo finde ich im Finder den Papierkorb und wie leere ich ihn?');
    await panel.getByRole('button', { name: 'Prüfen' }).click();
    await panel.locator('.lk-route-rank li.win').waitFor();
    assert.match(await panel.locator('.lk-route-verdict').innerText(), /Mac & Windows-Profi/);
    assert.match(await panel.locator('.lk-route-card.trained', { hasText: 'Mac & Windows-Profi' }).innerText(), /Mac & Windows bedienen/);
    await quiet();
    await panel.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -16));
    await shot('644-lokale-ki-tempo-routing');
  });

  await step('API-Modus: lokale Modelle stehen unter den Cloud-Modellen', async () => {
    await call('POST', '/lokal/modus', { mode: 'standard' });
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    const groups = await page.locator('.model-select optgroup').evaluateAll((els) => els.map((e) => e.label));
    assert.deepEqual(groups, ['Demo-Modus', 'Lokal – eigener Rechner']);
    await page.locator('.model-select').selectOption({ label: 'Mac & Windows-Profi' });
    await page.locator('.warm-dot.ready').waitFor({ timeout: 10000 });
    const answer = await askChat('Wie öffne ich auf dem Mac die Systemeinstellungen?');
    assert.match(await answer.locator('.msg-meta').innerText(), /Mac & Windows-Profi/);
  });

  await openMenuShot('645-api-modus-lokale-modelle-in-auswahl', '.model-select');

  await step('Handy: Modellauswahl auch unten im Chat', async () => {
    await call('POST', '/lokal/modus', { mode: 'lokal', model: 'kai-coder:8b' });
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/chat`);
    await mobile.getByLabel('Nachricht').waitFor();
    assert.ok(await mobile.locator('.model-select').isVisible(), 'Modellauswahl am Handy unsichtbar');
    await mobile.locator('.warm-dot.ready').waitFor({ timeout: 10000 });
    await mobile.getByLabel('Nachricht').fill('Wie leere ich unter Windows den Papierkorb?');
    await mobile.locator('.send').click();  // am Handy macht Enter eine neue Zeile
    await mobile.locator('.msg.assistant .model-route').waitFor({ timeout: 30000 });
    await mobile.waitForFunction(() => !document.querySelector('.msg.assistant.live'), null, { timeout: 30000 });
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '646-handy-routing-modellauswahl.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join('\n')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
