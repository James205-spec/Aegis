// Oberflächentest „Kai mit schwachem Modell“: Ein absichtlich schlechtes lokales Modell behauptet Arbeit, ruft nie ein
// Werkzeug auf und liefert Code nur als Codeblock oder JSON im Text. Ægis speichert die Dateien selbst, fordert nach,
// lässt Kai in Runden verbessern (Bauen → Prüfen → Verbessern), führt die Tests selbst aus und schreibt einen ehrlichen
// Bericht. Die gebaute Seite erscheint als Vorschau in Chat, Akte und Akten-Übersicht.
//   node e2e/kai_schwach.mjs     (Screenshots 530–533)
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
const PORT = process.env.AEGIS_E2E_PORT || '8851';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-kai-schwach-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_E2E_SCHWACH: '1' },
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
  page.on('pageerror', (error) => { if (!/\/api\/team\/(live|code\/view)\//.test(error.stack || '')) errors.push(error.message); });
  // Fehler in den Apps selbst (abgeschotteter Rahmen) gehören der App, nicht Ægis
  const appFrame = (msg) => /\/api\/team\/(live|code\/view)\//.test(msg.location()?.url || '');
  page.on('console', (msg) => { if (msg.type() === 'error' && !appFrame(msg) && !/401|403|404|409|422/.test(msg.text())) errors.push(`${msg.text()} @ ${msg.location()?.url}`); });
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = null, offset = 70, p = page) => {
    if (target) {
      // Ægis scrollt im Hauptbereich, nicht im Fenster: den scrollenden Vorfahren um den Versatz zurückschieben
      await target.evaluate((el, y) => {
        el.scrollIntoView({ block: 'start', behavior: 'instant' });
        let box = el.parentElement;
        while (box && !(box.scrollHeight > box.clientHeight && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
        (box || document.scrollingElement).scrollBy(0, -y);
      }, offset);
    }
    await p.mouse.move(5, 5);
    await p.waitForTimeout(600);
    await p.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const until = async (fn, what, timeout = 120000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const value = await fn();
      if (value) return value;
      if (Date.now() > end) throw new Error(`Zeitüberschreitung: ${what}`);
      await new Promise((r) => setTimeout(r, 400));
    }
  };

  console.log('Ægis Kai mit schwachem Modell');
  await step('Einrichtung: Vera und Kai im Team', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', local_model: 'qwen3:8b' });
    await call('POST', '/e2e/team');
    await until(async () => (await call('GET', '/team')).agents.length >= 2, 'Vera und Kai');
    await page.goto(`${BASE}/#/start`);
    await page.locator('.start-member').first().waitFor();
  });

  await step('Chat: Modell behauptet nur – Ægis fordert nach, speichert den Codeblock, zeigt die Vorschau', async () => {
    const { conversation_id: conv } = await call('POST', '/e2e/chat-kai-schwach', { text: 'Kai, bau mir eine Startseite für das Café Möwe als HTML.' });
    await page.goto(`${BASE}/#/chat/${conv}`);
    await page.locator('.pv-card').waitFor();
    await page.frameLocator('.pv-frame').locator('h1').waitFor();
    const answer = page.locator('.msg.assistant, .message.assistant').last();
    assert.match(await page.locator('main').innerText(), /Ægis hat aus der Antwort im Projektordner gespeichert: index\.html/);
    void answer;
    await shot('530-chat-schwaches-modell');
  });

  let akteId;
  await step('Auftrag ohne Zeitlimit: Kai baut, Ægis prüft und führt die Tests selbst aus, Kai findet ein Ende', async () => {
    const task = await call('POST', '/team/agents/kai/tasks', { kind: 'code', target: '', instruction: 'Baue eine schöne Webseite für das Café Möwe in Kiel: Karte zum Auswählen mit Summe, Öffnungszeiten, Anfahrt. Gut auf dem Handy.' });
    const done = await until(async () => { const t = await call('GET', `/team/tasks/${task.id}`); return ['fertig', 'fehler'].includes(t.status) && t; }, 'Kai ist fertig', 240000);
    assert.equal(done.status, 'fertig', done.error);
    akteId = done.akte_id;
    const akte = await call('GET', `/team/akten/${akteId}`);
    const paths = akte.code.files.map((f) => f.path).sort();
    assert.deepEqual(paths, ['app.js', 'index.html', 'preise.js', 'style.css', 'tests/preise.test.js']);
    assert.match(akte.markdown, /## Von Ægis nachgeprüft/);
    assert.match(akte.markdown, /Tests \(von Ægis ausgeführt\): 3 bestanden, alle grün/);
    const files = akte.markdown.split('## Dateien')[1].split('\n## ')[0];
    assert.ok(!/server\.py|datenbank/.test(files), `erfundene Dateien im Bericht: ${files}`);
  });

  await step('Akte: Vorschau der gebauten Seite und was Ægis nachgeprüft hat', async () => {
    await page.goto(`${BASE}/#/akten/${akteId}`);
    const panel = page.locator('.code-panel');
    await panel.waitFor();
    await page.frameLocator('.code-frame').locator('.item').first().waitFor({ timeout: 20000 });
    assert.equal(await page.frameLocator('.code-frame').locator('.item').count(), 6);
    assert.match(await page.locator('.akte-kpis').innerText(), /Tests grün/i);
    assert.match(await page.locator('.akte-summary').innerText(), /Hinweis von Ægis.*keine Datei server\.py/s);
    await shot('531-akte-vorschau', page.locator('.akte-hero'), 20);
    const check = page.locator('.akte-doc h4', { hasText: 'Von Ægis nachgeprüft' });
    await check.waitFor();
    await shot('532-akte-nachgeprueft', check, 220);
  });

  await step('Akten-Übersicht: Karte mit Live-Vorschau', async () => {
    await page.goto(`${BASE}/#/akten`);
    const thumb = page.locator('.akte-card .akte-thumb').first();
    await thumb.waitFor();
    await page.frameLocator('.akte-thumb iframe').first().locator('h1').waitFor();
    await shot('533-akten-uebersicht-vorschau');
  });

  assert.deepEqual(errors, [], `Fehler in der Konsole: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden. Screenshots in docs/screenshots (530–533).`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
