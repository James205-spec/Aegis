// Oberflächentest „AI Team, Ausbau“: Vera (Hacker-Avatar) und Kai (Coding-Agent), Vera gibt ihre Funde an Kai ab,
// Kai baut eine interaktive HTML-Übersicht, die Akte zeigt sie live; Notizbuch je Mitarbeiter, Avatar-Studio mit
// Charakteren, Handy-Ansicht.
//   node e2e/team-plus.mjs        (Screenshots 510–517)
//
// OSINT-Quellen, lokales Modell und das Internet der Tiefenrecherche sind nachgestellt (e2e/serve_team.py); Kai baut
// über einen Stellvertreter statt eines Sprachmodells (e2e/kai_stub.py) – der Rest läuft wie im Betrieb.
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
const PORT = process.env.AEGIS_E2E_PORT || '8847';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-team-plus-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const TARGET = 'Polarstern Logistik GmbH';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_E2E_KAI: '1' },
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
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = null, offset = 70, p = page) => {
    if (target) {
      await target.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
      await p.evaluate((y) => window.scrollBy(0, -y), offset);
    }
    await p.mouse.move(5, 5);
    await p.waitForTimeout(500);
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

  console.log('Ægis AI Team – Ausbau');
  let vera; let kai;
  await step('Vera (Hacker) und Kai (Coding-Agent) sind von Anfang an im Team', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    await call('POST', '/e2e/team');
    const overview = await until(async () => { const o = await call('GET', '/team'); return o.agents.length >= 2 && o; }, 'Vera und Kai');
    vera = overview.agents.find((a) => a.name === 'Vera');
    kai = overview.agents.find((a) => a.name === 'Kai');
    assert.equal(vera.avatar.character, 'hacker');
    assert.equal(kai.avatar.character, 'coder');
    assert.ok(kai.tools.includes('code_ausfuehren') && kai.kb, 'Kai hat Code-Werkzeuge und eine eigene Datenbank');
    for (const [name, preset, character, personality] of [
      ['Mira', 'analyse', 'analystin', 'Zahlen zuerst, dann die Geschichte dahinter.'],
      ['Theo', 'assistenz', 'assistenz', 'Freundlich, knapp, behält jeden Termin im Kopf.'],
      ['Nova', 'radar', 'scout', 'Neugierig, schnell begeistert, ordnet trotzdem nüchtern ein.'],
      ['Rune', 'analyse', 'waechter', 'Misstrauisch aus Prinzip – prüft jede Quelle zweimal.'],
    ]) {
      await call('POST', '/team/agents', { name, preset, runtime: 'api', personality, avatar: { character, background: { analystin: 'ozean', assistenz: 'minze', scout: 'neon', waechter: 'glut' }[character] } });
    }
  });

  await step('AI Team: neue Charakter-Avatare', async () => {
    // Seit 0.82.0 zeigt das Team standardmäßig Maskottchen – die Charaktere gibt es unter Darstellung „Figuren“
    await page.goto(`${BASE}/#/team`);
    await page.evaluate(() => localStorage.setItem('aegis.team.look', 'figuren'));
    await page.reload();
    await page.locator('.team-card', { hasText: 'Kai' }).waitFor();
    assert.match(await page.locator('.team-card', { hasText: 'Kai' }).innerText(), /Coding-Agent/);
    assert.ok(await page.locator('.team-card', { hasText: 'Vera' }).locator('.avc-eyes').count() > 0, 'Vera hat den Hacker-Avatar');
    await shot('510-ki-team-charaktere');
  });

  let taskId;
  await step('Auftrag an Vera – Tiefenrecherche, dann Übergabe an Kai', async () => {
    const task = await call('POST', `/team/agents/${vera.id}/tasks`, { kind: 'firma', target: TARGET, minutes: 60, note: 'Rahmenvertrag Lagerlogistik 2027' });
    taskId = task.id;
    assert.equal(task.quick, false);
    await until(async () => (await call('GET', `/team/tasks/${taskId}`)).phase === 'uebergabe' || (await call('GET', `/team/tasks/${taskId}`)).status === 'fertig', 'Übergabe an Kai', 240000);
  });

  let akte;
  await step('Akte mit Kais interaktiver HTML-Übersicht als Live-Vorschau', async () => {
    const done = await until(async () => { const t = await call('GET', `/team/tasks/${taskId}`); return t.status === 'fertig' && t; }, 'Akte fertig', 240000);
    assert.equal(done.handoffs[0].agent, 'Kai');
    assert.equal(done.handoffs[0].status, 'fertig');
    akte = await call('GET', `/team/akten/${done.akte_id}`);
    assert.equal(akte.code.by, 'Kai');
    assert.deepEqual(akte.code.files.map((f) => f.path).sort(), ['README.md', 'index.html']);
    assert.match(akte.markdown, /## Interaktive Übersicht/);
    assert.match(akte.markdown, /## Zusammenarbeit/);
    await page.goto(`${BASE}/#/akten/${akte.id}`);
    await page.locator('.akte-hero h1', { hasText: TARGET }).waitFor();
    const frame = page.frameLocator('.code-frame');
    await frame.locator('h1', { hasText: TARGET }).waitFor();
    await frame.locator('.kpi').first().waitFor();
    await frame.locator('.bar').first().waitFor();
    await shot('511-akte-html-uebersicht', page.locator('.code-panel'), 90);
  });

  await step('Die Übersicht ist bedienbar (Filter und Suche im abgeschotteten Rahmen)', async () => {
    const frame = page.frameLocator('.code-frame');
    const all = await frame.locator('#list li').count();
    assert.ok(all > 3, `Funde in der Übersicht: ${all}`);
    await frame.locator('#q').fill('Polarstern');
    await page.waitForTimeout(200);
    assert.ok(await frame.locator('#list li').count() <= all);
    await frame.locator('#q').fill('');
    const sandbox = await page.locator('.code-frame').getAttribute('sandbox');
    assert.ok(!sandbox.includes('allow-same-origin'), 'kein Zugriff auf Ægis aus der Vorschau');
  });

  await step('Zusammenarbeit und gesammelter Bericht in der Akte', async () => {
    // seit den Projekten steht die Zusammenarbeit im Arbeitsbericht (Kollegen-Karte), sonst im alten Kasten
    const col = page.locator('.wr-colleague, .collab li', { hasText: 'Kai' }).first();
    await col.waitFor();
    assert.match(await col.innerText(), /geliefert/);
    await page.locator('.akte-doc .md h4', { hasText: 'Zusammenarbeit' }).waitFor();
    await shot('512-akte-zusammenarbeit', page.locator('.akte-layout'), 90);
  });

  await step('Dateien des Projekts ansehen, als ZIP laden', async () => {
    await page.locator('.code-files button', { hasText: 'README.md' }).click();
    await page.locator('.code-view', { hasText: 'Eigenständige Seite' }).waitFor();
    const zip = await context.request.get(`${BASE}/api/team/code/${encodeURIComponent(akte.code.workspace)}/zip?name=Polarstern`);
    assert.ok(zip.ok());
    assert.equal((await zip.body()).subarray(0, 2).toString(), 'PK');
    await shot('513-projekt-dateien', page.locator('.code-panel'), 90);
    await page.locator('.code-files button', { hasText: 'index.html' }).click();
  });

  await step('Notizbuch: Mitschrift nach dem Auftrag, eigenes Wissen, Akte – in Veras eigener Datenbank', async () => {
    await call('POST', `/team/agents/${vera.id}/notes`, { kind: 'wissen', title: 'Handelsregister: Abruf', text: 'Registerauszüge über **handelsregister.de** – Abruf kostenlos, Az. immer mit Gericht notieren.' });
    await call('POST', `/team/agents/${vera.id}/notes`, { kind: 'gedanke', title: 'Polarstern: zweite Spur', text: 'Unter derselben Adresse sitzt eine zweite Gesellschaft – bei der nächsten Runde prüfen.' });
    await page.goto(`${BASE}/#/team/${vera.id}`);
    const book = page.locator('.notebook');
    await book.locator('.nb-note', { hasText: 'Mitschrift' }).first().waitFor();
    await book.locator('.nb-note', { hasText: 'Handelsregister' }).waitFor();
    await book.locator('.nb-note', { hasText: 'Mitschrift' }).first().locator('summary').click();
    await book.locator('.nb-note[open] .md').waitFor();
    await shot('514-vera-notizbuch', book, 90);
    await book.getByRole('tab', { name: /Gedanken/ }).click();
    await book.locator('.nb-tabs button.active', { hasText: 'Gedanken' }).waitFor();
    await until(async () => (await book.locator('.nb-note').count()) === 1, 'nur Gedanken', 10000);
    assert.match(await book.locator('.nb-note').innerText(), /zweite Spur/);
  });

  await step('Kais Profil: Programmierauftrag als Akte', async () => {
    await page.goto(`${BASE}/#/team/${kai.id}`);
    await page.locator('.member-hero h1', { hasText: 'Kai' }).waitFor();
    await page.locator('.akte-card').first().waitFor();
    await page.locator('.notebook .nb-note', { hasText: 'Mitschrift' }).first().waitFor();
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('515-kai-profil');
  });

  await step('Avatar-Studio: Charaktere wählen', async () => {
    await page.goto(`${BASE}/#/team/neu`);
    await page.getByRole('heading', { name: 'Neuer KI-Mitarbeiter' }).waitFor();
    await page.locator('.studio-char', { hasText: 'Phantom' }).click();
    await page.locator('.studio-preview .avc-eyes').waitFor();
    await page.locator('.name-row button').first().click();
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('516-avatar-studio-charaktere');
    await page.locator('.studio-char', { hasText: 'Baukasten' }).click();
    await page.locator('.studio-opt[title="Locken"]').waitFor();
  });

  await step('Handy: Akte mit Vorschau', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(error.message));
    await mobile.goto(`${BASE}/#/akten/${akte.id}`);
    await mobile.locator('.code-frame').scrollIntoViewIfNeeded(); // the preview loads lazily, only once it is near the screen
    await mobile.frameLocator('.code-frame').locator('.kpi').first().waitFor();
    const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 1, `kein seitliches Scrollen (${overflow}px)`);
    await shot('517-handy-akte-vorschau', mobile.locator('.code-panel'), 60, mobile);
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
