// Oberflächentest „Projekte“: Kai baut im Chat eine HTML-Seite (Vorschau direkt in der Antwort), daraus wird ein
// Projekt; Kai bekommt eine Aufgabe, fragt Vera nach einer Wetter-API, baut App, Server und Tests, fragt den Auftraggeber per
// Telegram/Ægis; Localhost startet die App in Ægis; Auto-Modus macht eine Runde selbstständig; das Projekt hängt auf
// der Startseite; Akte mit Arbeitsbericht und PDF mit Team-Grafik und Profilbildern; Handy-Ansicht.
//   node e2e/projekte.mjs        (Screenshots 520–529)
//
// Kai und Vera arbeiten über Stellvertreter statt Sprachmodelle (e2e/kai_projekt_stub.py) – mit den echten Werkzeugen,
// Tests, dem echten Localhost-Server und dem echten PDF.
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, copyFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8849';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-projekte-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_E2E_PROJEKT: '1' },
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

  console.log('Ægis Projekte');
  await step('Einrichtung: Vera und Kai im Team, Profilbilder als PNG für die PDFs', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', local_model: 'qwen3:8b' });
    await call('POST', '/e2e/team');
    await until(async () => (await call('GET', '/team')).agents.length >= 2, 'Vera und Kai');
    await page.goto(`${BASE}/#/start`);
    await page.locator('.start-member').first().waitFor();
    const pngs = await until(async () => { const b = await call('GET', '/team/bilder'); return Object.keys(b).length >= 2 && b; }, 'Profilbilder als PNG');
    assert.ok(pngs.kai && pngs.vera);
  });

  let projectId;
  await step('Chat: Kai baut eine HTML-Seite – Vorschau direkt in der Antwort', async () => {
    const { conversation_id: conv } = await call('POST', '/e2e/chat-kai', { text: 'Kai, bau mir eine Countdown-Seite bis Silvester als HTML-Datei.' });
    await page.goto(`${BASE}/#/chat/${conv}`);
    const card = page.locator('.pv-card');
    await card.waitFor();
    const frame = page.frameLocator('.pv-frame');
    await frame.locator('.unit').first().waitFor();
    assert.match(await frame.locator('h1').innerText(), /Silvester/);
    assert.ok(await card.locator('text=Als Projekt speichern').count());
    await shot('520-chat-html-vorschau');
    await card.locator('button', { hasText: 'Groß öffnen' }).click();
    await page.locator('.modal .code-panel').waitFor();
    await page.locator('.modal .icon-btn[title="Schließen"]').click();
    await card.locator('button', { hasText: 'Als Projekt speichern' }).click();
    await page.locator('.modal input[type="text"]').fill('Countdown');
    await page.locator('.modal .btn.primary', { hasText: 'Speichern' }).click();
    await page.waitForURL(/#\/projekte\//);
    await page.locator('.pj-hero h1', { hasText: 'Countdown' }).waitFor();
  });

  await step('Neues Projekt „Wetter-App“ und Aufgabe an Kai', async () => {
    await page.goto(`${BASE}/#/projekte`);
    await page.locator('.pj-card', { hasText: 'Countdown' }).waitFor();
    await page.locator('.page-head .btn.primary', { hasText: 'Neues Projekt' }).click();
    await page.locator('.modal input[type="text"]').first().fill('Wetter-App');
    await page.locator('.modal textarea').first().fill('Wetter für Hamburg: aktuelle Lage, 7-Tage-Vorschau, Diagramm. Muss auf dem Handy gut aussehen.');
    await page.locator('.modal .btn.primary', { hasText: 'Anlegen' }).click();
    await page.waitForURL(/#\/projekte\//);
    projectId = page.url().split('/').pop();
    await page.locator('.pj-task textarea').fill('Baue eine Wetter-App mit 7-Tage-Vorschau und Temperaturdiagramm. Frag Vera, welche Wetter-API wir nehmen. Mit Server und Tests.');
    await page.locator('.pj-task .btn.primary').click();
    await page.locator('.pj-running').waitFor({ timeout: 30000 });
    const done = await until(async () => { const p = await call('GET', `/team/projekte/${projectId}`); return p.history.length && !p.running && p; }, 'Kai ist fertig', 180000);
    assert.ok(done.history[0].ok, JSON.stringify(done.history[0]));
    assert.equal(done.last_tests.fehlgeschlagen, 0);
    assert.ok(done.last_tests.bestanden >= 4);
    assert.ok(done.file_list.some((f) => f.path === 'server.py'));
    assert.equal(done.open_questions, 1);
    const kaiTask = await call('GET', `/team/tasks/${done.tasks[0].id}`);
    assert.equal(kaiTask.handoffs?.[0]?.status, 'fertig', `Vera angefunkt: ${JSON.stringify(kaiTask.handoffs)} ${JSON.stringify(kaiTask.steps)}`);
  });

  await step('Projektseite: Aufgabe erledigt, Tests grün, Frage von Kai, Verlauf', async () => {
    await page.goto(`${BASE}/#/projekte/${projectId}`);
    await page.locator('.pj-history li.ok').first().waitFor();
    await page.locator('.pj-q.open').waitFor();
    assert.match(await page.locator('.pj-test-sum').innerText(), /alle grün/);
    await shot('521-projekt-seite');
  });

  await step('Localhost: Kais Server läuft in Ægis, die App holt Daten über die eigene API', async () => {
    await page.locator('.pj-live .btn.primary', { hasText: 'Server starten' }).click();
    const frame = page.frameLocator('.pj-live-frame');
    await frame.locator('.day').first().waitFor({ timeout: 40000 });
    assert.equal(await frame.locator('.day').count(), 7);
    assert.match(await frame.locator('#temp').innerText(), /11°/);
    assert.match(await page.locator('.pj-live h3').innerText(), /läuft · Port/);
    await shot('522-localhost', page.locator('.pj-live'), 80);
  });

  await step('Frage von Kai beantworten (auch per Telegram möglich)', async () => {
    await page.locator('.pj-questions').scrollIntoViewIfNeeded();
    await shot('523-frage-von-kai', page.locator('.pj-side .pj-auto'), 90);
    await page.locator('.pj-q.open textarea').fill('Celsius, mit Umschalter auf Fahrenheit');
    await page.locator('.pj-q.open .btn.primary').click();
    await page.locator('.pj-q.done').waitFor();
  });

  let autoAkte;
  await step('Auto-Modus: Kai sucht sich ein Arbeitspaket und baut es mit Tests', async () => {
    await page.locator('.pj-auto textarea').fill('Die beste Wetter-App für Hamburg: Warnungen, Diagramme, schnell und schön.');
    await page.locator('.pj-auto .switch').click();
    await page.locator('.pj-auto.on').waitFor();
    await call('POST', '/e2e/auto-jetzt', { project_id: projectId });
    const p = await until(async () => { const x = await call('GET', `/team/projekte/${projectId}`); return x.history.some((h) => h.auto) && !x.running && x; }, 'Auto-Runde fertig', 180000);
    const round = p.history.find((h) => h.auto);
    assert.ok(round.ok && round.tests.bestanden >= 5, JSON.stringify(round));
    autoAkte = round.akte_id;
    // Antwort auf die Frage ist in die Runde eingeflossen und als benutzt markiert
    const task = await call('GET', `/team/tasks/${p.tasks.find((t) => t.auto).id}`);
    assert.match(task.instruction, /Celsius, mit Umschalter/);
    await page.goto(`${BASE}/#/projekte/${projectId}`);
    await page.locator('.pj-history .pj-badge.auto').first().waitFor();
    // Localhost läuft weiter und zeigt nach der Runde von selbst die neue Version (Server mit neuen Dateien neu gestartet)
    assert.match(await page.locator('.pj-live h3').innerText(), /läuft · Port/);
    await page.frameLocator('.pj-live-frame').locator('#warn:not([hidden])').waitFor({ timeout: 40000 });
    await shot('524-auto-modus', page.locator('.pj-layout'), 24);
    await call('PATCH', `/team/projekte/${projectId}`, { auto: false });
  });

  await step('Projekt auf der Startseite anheften', async () => {
    await call('PATCH', `/team/projekte/${projectId}`, { pinned: true });
    await page.goto(`${BASE}/#/start`);
    await page.locator('.start-projects .pj-card', { hasText: 'Wetter-App' }).waitFor();
    await page.waitForTimeout(1500);
    await shot('525-startseite-angeheftet', page.locator('.start-team'), 90);
  });

  let firstAkte;
  await step('Akte mit Arbeitsbericht: Auftraggeber, Vera angefunkt mit Auftrag und Ergebnis, Schritte, Tests', async () => {
    const p = await call('GET', `/team/projekte/${projectId}`);
    firstAkte = p.history.find((h) => !h.auto).akte_id;
    await page.goto(`${BASE}/#/akten/${firstAkte}`);
    const report = page.locator('.work-report');
    await report.waitFor();
    const text = await report.innerText();
    assert.match(text, /Vera/);
    assert.match(text, /Auftrag von Kai/i);
    assert.match(text, /Ergebnis von Vera/i);
    assert.match(text, /Open-Meteo/);
    assert.ok(await report.locator('.wr-steps li.bad').count() >= 1, 'erster Testlauf mit Fehler ist sichtbar');
    await shot('526-arbeitsbericht', report, 80);
  });

  await step('PDF: Deckblatt mit Profilbild, Team-Grafik, Kollegen-Karte, Schritte, Tests, Dateien', async () => {
    const response = await context.request.get(`${BASE}/api/team/akten/${firstAkte}/pdf`);
    assert.ok(response.ok());
    const pdfPath = join(work, 'akte.pdf');
    writeFileSync(pdfPath, await response.body());
    const out = join(work, 'seite');
    execFileSync('pdftoppm', ['-r', '110', '-png', pdfPath, out]);
    const text = execFileSync('pdftotext', [pdfPath, '-']).toString();
    for (const part of ['Team und Auftrag', 'Arbeitsschritte', 'Tests', 'Dateien', 'Vera', 'Open-Meteo', 'beauftragt']) assert.ok(text.includes(part), part);
    const pages = execFileSync('pdfinfo', [pdfPath]).toString().match(/Pages:\s+(\d+)/)[1];
    const name = (n) => `${out}-${String(n).padStart(String(pages).length, '0')}.png`;
    copyFileSync(name(1), join(SHOTS, '527-pdf-deckblatt.png'));
    // Seite mit „Team und Auftrag“ finden
    let teamPage = 3;
    for (let n = 2; n <= Number(pages); n += 1) {
      const pageText = execFileSync('pdftotext', ['-f', String(n), '-l', String(n), pdfPath, '-']).toString();
      if (pageText.includes('Team und Auftrag') && pageText.includes('beauftragt')) { teamPage = n; break; }
    }
    copyFileSync(name(teamPage), join(SHOTS, '528-pdf-team-und-auftrag.png'));
    assert.ok(existsSync(join(SHOTS, '528-pdf-team-und-auftrag.png')));
  });

  await step('Handy: Projektseite mit Localhost', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const cookies = await context.cookies();
    await phone.addCookies(cookies);
    const p = await phone.newPage();
    p.on('pageerror', (error) => { if (!/\/api\/team\/(live|code\/view)\//.test(error.stack || '')) errors.push(`Handy: ${error.message}`); });
    await p.goto(`${BASE}/#/projekte/${projectId}`);
    await p.locator('.pj-hero h1').waitFor();
    await p.locator('.pj-live').scrollIntoViewIfNeeded();
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `kein seitliches Scrollen (${overflow}px)`);
    await p.evaluate(() => window.scrollTo(0, 0));
    await shot('529-handy-projekt', null, 0, p);
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Konsole: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden. Screenshots in docs/screenshots (520–529).`);
  void autoAkte;
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
