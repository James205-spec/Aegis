// Oberflächentest „Lokale KI“: Hardware, passende Modelle mit Tempo, Download, Umschalten von Hand und im Chat,
// Befinden mit dem lokalen Modell. (Die Tiefenrecherche gehört zur OSINT-Recherche: e2e/tiefenrecherche.mjs.)
//   node e2e/lokal.mjs
//
// Ollama, die Mac-Hardware und das Internet sind nachgestellt (e2e/serve_lokal.py) – kein Netz, keine Schlüssel nötig.
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8841';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lokal-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_lokal.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', AEGIS_BACKGROUND: '0', AEGIS_LEAK_THINKING: 'orphan',
    AEGIS_PULL_DELAY: '0.4' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

// Beispieldaten fürs Befinden: 18 Wochen eigener Chat (wie e2e/befinden.mjs)
execFileSync(PYTHON, ['-c', `import os, sys
from tests import wellbeing_fixtures as wf
name, data = wf.export()
open(os.path.join(sys.argv[1], 'timo.txt'), 'wb').write(data)
from tests.conftest import HANDBOOK_PAGES, make_pdf
open(os.path.join(sys.argv[1], 'handbuch.pdf'), 'wb').write(make_pdf(HANDBOOK_PAGES))`, work], { cwd: ROOT });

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
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name, target = page, full = false) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', fullPage: full });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });

  console.log('Ægis Lokale KI');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  const kb = await call('POST', '/kb', { name: 'Handbuch', description: 'Regeln und Richtlinien der Nordlicht GmbH' });
  const upload = await context.request.post(`${BASE}/api/kb/${kb.id}/documents`, { headers: { Origin: BASE }, multipart: { files: { name: 'Mitarbeiterhandbuch.pdf', mimeType: 'application/pdf', buffer: readFileSync(join(work, 'handbuch.pdf')) } } });
  assert.equal(upload.status(), 200, await upload.text());

  await step('Übersicht: dieser Mac mit M3 Pro, installierte Modelle, Empfehlung', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.getByRole('heading', { name: 'Lokale KI', exact: true }).waitFor();
    const mac = page.locator('.lk-node', { hasText: 'Dieser Mac' });
    await mac.waitFor();
    assert.match(await mac.innerText(), /M3 Pro/);
    assert.match(await page.locator('.lk-installed:not(.embed-card)').innerText(), /llama3\.2:3b[\s\S]*qwen3:8b|qwen3:8b[\s\S]*llama3\.2:3b/);
    await page.locator('.lk-model.recommended .lk-ribbon').waitFor();
    assert.equal(await page.locator('.local-pill:visible').count(), 0);
    await shot('200-local-ai-overview');
  });

  await step('Katalog: Modelle passend zur Hardware mit geschätztem Tempo und Filtern', async () => {
    await page.locator('.lk-catalog').scrollIntoViewIfNeeded();
    const cards = page.locator('.lk-model');
    assert.ok(await cards.count() >= 10);
    assert.match(await page.locator('.lk-model.recommended').innerText(), /Wörter\/s/);
    await page.locator('.lk-catalog-head').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -12));
    await shot('201-lokale-ki-katalog');
    await page.locator('.filter-chip', { hasText: 'Mistral' }).click();
    assert.ok((await page.locator('.lk-model').allInnerTexts()).every((t) => /Mistral AI/.test(t)));
  });

  await step('Download direkt über Ægis mit Fortschritt', async () => {
    const card = page.locator('.lk-model', { has: page.locator('code.lk-tag', { hasText: /^mistral-small3\.2:24b$/ }) });
    await card.getByRole('button', { name: 'Herunterladen' }).click();
    await page.locator('.lk-downloads .lk-dl.laedt').waitFor({ timeout: 10000 });
  });

  await step('Ausklappmenü bleibt offen, während sich die Seite im Hintergrund auffrischt', async () => {
    // Während des Downloads frischt sich die Seite jede Sekunde auf. Ein geöffnetes Menü darf dabei nicht ersetzt werden.
    const progress = () => page.locator('.lk-downloads').innerText().catch(() => '');
    const select = page.locator('select.lk-select');
    await page.evaluate(() => window.scrollTo(0, 0));
    await select.click(); // öffnet das Menü (pointerdown)
    await select.evaluate((el) => { el.dataset.e2eMenu = 'offen'; });
    await page.waitForTimeout(300); // eine Abfrage, die beim Öffnen schon unterwegs war, zeichnet auch nicht mehr
    const before = await progress();
    assert.match(before, /\d+ %/, 'Download läuft noch');
    await page.waitForTimeout(3200);
    assert.equal(await page.locator('select[data-e2e-menu="offen"]').count(), 1, 'Menü wurde trotz offener Auswahl ersetzt');
    assert.equal(await progress(), before, 'bei offenem Menü wartet die Auffrischung');
    // Klick daneben schließt das Menü – danach geht die Auffrischung sofort weiter
    await page.keyboard.press('Escape');
    await page.mouse.click(8, 400);
    await page.waitForFunction(() => !document.querySelector('select[data-e2e-menu="offen"]'), null, { timeout: 5000 });
    assert.notEqual(await progress(), before);
  });

  await step('Download-Fortschritt und Abschluss', async () => {
    const card = page.locator('.lk-model', { has: page.locator('code.lk-tag', { hasText: /^mistral-small3\.2:24b$/ }) });
    await page.waitForFunction(() => /\d+ %/.test(document.querySelector('.lk-downloads')?.innerText || '') && Number((document.querySelector('.lk-downloads')?.innerText.match(/(\d+) %/) || [])[1]) >= 25, null, { timeout: 15000 });
    await page.locator('.lk-downloads').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -90));
    await shot('202-lokale-ki-download');
    await card.locator('.lk-have').waitFor({ timeout: 30000 });
    await page.locator('.lk-inst', { hasText: 'mistral-small3.2:24b' }).waitFor({ timeout: 20000 });
  });

  await step('Welches Modell passt zu welcher Hardware?', async () => {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.getByRole('tab', { name: 'Welches Modell passt?' }).click();
    await page.locator('table.lk-matrix').waitFor();
    assert.match(await page.locator('table.lk-matrix').innerText(), /Raspberry Pi 5/);
    await shot('203-local-ai-which-model-fits');
  });

  await step('Einrichten: Ollama, iPhone, Regeln im Lokal-Modus', async () => {
    await page.getByRole('tab', { name: 'Einrichten' }).click();
    await page.getByText('1 · Laufzeit Ollama').waitFor();
    await page.getByText('5 · Tiefenrecherche in der OSINT-Recherche').waitFor();
    await page.getByText('4 · Tempo und Modell-Routing').waitFor();
    assert.equal(await page.getByRole('tab', { name: 'Tiefenrecherche' }).count(), 0);
    await shot('204-lokale-ki-einrichten');
  });

  await step('Lokal-Modus von Hand einschalten', async () => {
    await page.getByRole('tab', { name: 'Rechner & Modelle' }).click();
    await page.locator('.lk-select').selectOption('qwen3:8b');
    await page.getByRole('button', { name: 'Lokal-Modus einschalten' }).click();
    await page.locator('.lk-hero.is-local').waitFor();
    assert.match(await page.locator('.lk-hero').innerText(), /Lokal-Modus aktiv[\s\S]*qwen3:8b/i);
    await page.locator('.nav-item .nav-local').waitFor();
    await quiet();
    await shot('205-lokal-modus-aktiv');
    await call('POST', '/lokal/modus', { mode: 'standard' });
  });

  await step('Im Chat wechseln: „Wechsle in den lokalen Modus“ – ohne Cloud-Anbieter', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await page.getByLabel('Nachricht').fill('Wechsle in den lokalen Modus mit qwen3:8b');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant', { hasText: 'Lokal-Modus' }).waitFor({ timeout: 20000 });
    await page.locator('.mode-switch.is-lokal').waitFor({ timeout: 10000 });
    await page.locator('.msg.assistant .msg-meta').first().waitFor({ timeout: 20000 });
    await page.waitForFunction(() => !document.querySelector('.msg.assistant.live'), null, { timeout: 20000 });
    await page.getByLabel('Nachricht').fill('Fasse mir bitte den Stand meiner Aufgaben zusammen.');
    await page.getByLabel('Nachricht').press('Enter');
    try {
      await page.waitForFunction(() => document.querySelectorAll('.msg.assistant .msg-meta').length >= 2 && !document.querySelector('.msg.assistant.live'), null, { timeout: 30000 });
    } catch (error) {
      await page.screenshot({ path: join(work, 'chat-fail.png') });
      console.error(await page.locator('.chat-log, .messages, main').first().innerText());
      throw error;
    }
    assert.match(await page.locator('.msg.assistant').last().innerText(), /lokal auf diesem Rechner \(qwen3:8b\)|qwen3:8b|Qwen 3 8B/);
    await shot('206-chat-switch-to-local');
  });

  const newChat = async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.locator('.lk-hero').waitFor();
    await page.locator('a.new-chat').click();
    await page.getByLabel('Nachricht').waitFor();
    assert.equal(await page.locator('.msg.assistant').count(), 0);
  };
  const send = async (text, count) => {
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
    await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant').length >= n && !document.querySelector('.msg.assistant.live'), count, { timeout: 30000 });
    await page.locator('.msg.assistant .msg-meta').nth(count - 1).waitFor({ timeout: 20000 });
    return page.locator('.msg.assistant').nth(count - 1);
  };
  const openCtx = async () => {
    const more = page.locator('.ctx-card .ctx-more');
    if (await more.count() && !(await more.evaluate((el) => el.open))) await more.locator('summary').click();
  };

  // Alles, was während des Schreibens in Antworten zu sehen ist, mitschreiben (Denkprozesse dürfen nie auftauchen)
  const watchThinking = () => page.evaluate(() => {
    window.__seen = [];
    const observer = new MutationObserver(() => document.querySelectorAll('.msg.assistant .bubble').forEach((el) => window.__seen.push(el.innerText)));
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
  });
  const assertNoThinking = async () => {
    const seen = await page.evaluate(() => window.__seen);
    assert.ok(seen.length > 0, 'nichts mitgeschrieben');
    const leaked = seen.find((text) => /the user|think|I should/i.test(text));
    assert.equal(leaked, undefined, `Denkprozess sichtbar: ${leaked}`);
  };

  await step('Schneller Lokal-Chat: „Hallo“ ohne Werkzeuge und ohne Nachdenken', async () => {
    await newChat();
    await watchThinking();
    const answer = await send('Hallo', 1);
    await assertNoThinking();
    assert.match(await answer.innerText(), /Hallo Robin!/);
    const badge = answer.locator('.lean-badge');
    assert.match(await badge.innerText(), /Schnellantwort/);
    assert.match(await badge.getAttribute('title'), /ohne Werkzeuge[\s\S]*ohne Nachdenken/);
    await answer.click({ position: { x: 60, y: 12 } });
    await openCtx();
    await shot('250-local-chat-hello-fast');
  });

  await step('Firmenwissen vorab: Routing wählt die Datenbank, Ægis sucht ohne Modellaufruf', async () => {
    await newChat();
    await watchThinking();
    const answer = await send('Wie viele Tage Urlaub gibt es pro Jahr?', 1);
    await assertNoThinking();
    assert.match(await answer.innerText(), /30 Tage Urlaub[\s\S]*Quellen[\s\S]*Mitarbeiterhandbuch\.pdf/i);
    await answer.locator('.steps-summary summary').click();
    assert.match(await answer.locator('.steps').innerText(), /Firmenwissen vorab durchsucht/);
    assert.match(await answer.locator('.lean-badge').innerText(), /\d+ von \d+ Werkzeugen/);
    await answer.click({ position: { x: 60, y: 12 } });
    await openCtx();
    assert.match(await page.locator('.ctx-card').innerText(), /Modellaufrufe\s*1/);
    await shot('251-local-chat-knowledge-first');
  });

  await step('Werkzeuge erst bei Bedarf: das Modell lädt „Büro“ nach und zeichnet', async () => {
    await newChat();
    const answer = await send('Mach mir eine Grafik zum Umsatz: Januar 120, Februar 150, März 170', 1);
    await answer.locator('.chart-card').waitFor({ timeout: 15000 });
    await answer.locator('.steps-summary summary').click();
    assert.match(await answer.locator('.steps').innerText(), /Werkzeuge laden[\s\S]*Geladen: Büro/);
    assert.match(await answer.locator('.lean-badge').getAttribute('title'), /nachgeladen: Büro/);
    await answer.click({ position: { x: 60, y: 12 } });
    await openCtx();
    await shot('252-local-chat-tools-on-demand');
  });

  await step('Einstellung „Nachdenken lokaler Modelle“', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.getByRole('tab', { name: 'Einrichten' }).click();
    const select = page.getByLabel('Nachdenken lokaler Modelle');
    await select.waitFor();
    assert.equal(await select.inputValue(), 'auto');
    // erst prüfen, wenn das Speichern beim Server angekommen ist (sonst Wettlauf auf langsamen CI-Rechnern)
    const saved = () => page.waitForResponse((res) => res.url().endsWith('/api/lokal/einstellungen') && res.request().method() === 'POST', { timeout: 10000 });
    await Promise.all([saved(), select.selectOption('aus')]);
    assert.equal((await call('GET', '/lokal')).settings.think, 'aus');
    await page.locator('#toasts .toast').first().waitFor({ timeout: 10000 });
    await quiet();
    await Promise.all([saved(), select.selectOption('auto')]);
    await page.locator('#toasts .toast').first().waitFor({ timeout: 10000 });
    await quiet();
    assert.equal((await call('GET', '/lokal')).settings.think, 'auto');
    const rules = page.locator('section.panel', { hasText: '3 · Was im Lokal-Modus gilt' });
    await rules.scrollIntoViewIfNeeded();
    await shot('253-local-ai-thinking', rules);
  });

  await step('Befinden: Einordnung vom lokalen Modell – nur Zahlen, keine Nachrichten', async () => {
    const preview = await (await context.request.post(`${BASE}/api/whatsapp/import`, { multipart: { file: { name: 'WhatsApp Chat mit Timo.txt', mimeType: 'text/plain', buffer: readFileSync(join(work, 'timo.txt')) } } })).json();
    assert.equal((await context.request.post(`${BASE}/api/whatsapp/import/${preview.token}`, { data: { me_name: 'Robin', relation: 'freunde' } })).status(), 200);
    await call('POST', '/whatsapp/befinden/zustimmung', { consent: true });
    await page.goto(`${BASE}/#/whatsapp/befinden`);
    const panel = page.locator('.bf-reflect');
    await panel.waitFor();
    await panel.getByRole('button', { name: 'Einordnung schreiben lassen' }).click();
    await panel.locator('.bf-reflect-text').waitFor({ timeout: 20000 });
    assert.match(await panel.innerText(), /keine Diagnose[\s\S]*Geschrieben von qwen3:8b/i);
    await panel.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.evaluate(() => window.scrollBy(0, -80));
    await shot('207-befinden-lokales-modell');
  });

  await step('iPhone: Lokale KI unterwegs', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const login = await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    assert.equal(login.status(), 200);
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/lokal`);
    await mobile.locator('.lk-hero').waitFor();
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '224-handy-lokale-ki.png'), animations: 'disabled' });
    const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `Seite ist ${overflow}px zu breit`);
    await phone.close();
  });

  await step('Keine Fehler in der Konsole', async () => {
    assert.deepEqual(errors, []);
  });
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
