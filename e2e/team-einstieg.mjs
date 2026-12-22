// Oberflächentest „Ein Einstieg ins KI-Team“: AI Team mit Reitern Team · Projekte · Akten, „Neues Projekt“ direkt im
// AI Team (gleich mit erster Aufgabe), Auftrag an Kai ohne Zeitlimit, laufende Arbeit „Jetzt abschließen“ oder
// „Abbrechen“ – beides greift sofort. Kai läuft über das absichtlich schwache Stellvertreter-Modell.
//   node e2e/team-einstieg.mjs   (Screenshots 534–538)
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
const PORT = process.env.AEGIS_E2E_PORT || '8853';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-team-einstieg-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_E2E_SCHWACH: '1', AEGIS_SCHWACH_DELAY: '2' },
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

  console.log('Ægis Ein Einstieg ins KI-Team');
  await step('Einrichtung', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', local_model: 'qwen3:8b' });
    await call('POST', '/e2e/team');
    await until(async () => (await call('GET', '/team')).agents.length >= 2, 'Vera und Kai');
  });

  await step('AI Team: ein Einstieg mit Reitern, „Neues Projekt“ direkt da, Akten/Projekte nicht mehr extra in der Leiste', async () => {
    await page.goto(`${BASE}/#/team`);
    await page.locator('.team-card').first().waitFor();
    const tabs = page.locator('.team-tabs a');
    assert.deepEqual((await tabs.allInnerTexts()).map((t) => t.trim()), ['Team', 'Projekte', 'Akten']);
    assert.match(await page.locator('.team-tabs a.active').innerText(), /Team/);
    assert.equal(await page.locator('.side-nav .nav-item[data-nav="akten"], .side-nav .nav-item[data-nav="projekte"]').count(), 0);
    const kai = page.locator('.team-card', { hasText: 'Kai' });
    assert.ok(await kai.locator('button', { hasText: 'Neues Projekt' }).count());
    assert.ok(await page.locator('.page-head button', { hasText: 'Neues Projekt' }).count());
    await shot('534-ai-team-ein-einstieg');
  });

  let taskId;
  await step('Auftrag an Kai: ohne Zeitlimit, wahlweise in einem Projekt', async () => {
    await page.locator('.team-card', { hasText: 'Kai' }).locator('button', { hasText: 'Auftrag geben' }).click();
    const dialog = page.locator('.modal');
    await dialog.waitFor();
    assert.equal(await dialog.locator('text=Wie lange?').count(), 0, 'kein Zeitbudget beim Programmieren');
    assert.ok(await dialog.locator('text=In welchem Projekt?').count());
    await dialog.locator('textarea').fill('Baue eine Webseite für das Café Möwe in Kiel: Karte zum Auswählen mit Summe, Öffnungszeiten, Anfahrt.');
    await shot('535-auftrag-an-kai-ohne-zeit');
    await dialog.locator('.btn.primary', { hasText: 'Auftrag geben' }).click();
    const task = await until(async () => (await call('GET', '/team/tasks')).find((t) => t.agent_id === 'kai' && t.status === 'laeuft'), 'Kai arbeitet');
    taskId = task.id;
    assert.equal(task.budget_minutes, 0);
  });

  await step('Läuft gerade: „Jetzt abschließen“ – Kai hört sofort auf und gibt ab, was da ist', async () => {
    await until(async () => (await call('GET', `/team/tasks/${taskId}`)).steps.some((s) => /^Gebaut/.test(s.text)), 'erste Fassung gebaut', 60000);
    await page.goto(`${BASE}/#/team`);
    const row = page.locator('.task-row', { hasText: 'Café Möwe' });
    await row.waitFor();
    assert.ok(await row.locator('button', { hasText: 'Abbrechen' }).count());
    assert.match(await row.innerText(), /seit .* dabei/);
    await shot('536-kai-arbeitet-abschliessen', page.locator('.task-list'), 120);
    await row.locator('button', { hasText: 'Jetzt abschließen' }).click();
    const done = await until(async () => { const t = await call('GET', `/team/tasks/${taskId}`); return t.status !== 'laeuft' && t; }, 'abgeschlossen', 20000);
    assert.equal(done.status, 'fertig', done.error);
    const akte = await call('GET', `/team/akten/${done.akte_id}`);
    assert.match(akte.markdown, /Auf Wunsch vorzeitig abgeschlossen/);
    assert.ok(akte.code.files.length >= 1 && akte.code.preview_url);
  });

  let projectId;
  await step('Neues Projekt direkt aus dem AI Team – gleich mit erster Aufgabe, dann abbrechen', async () => {
    await page.goto(`${BASE}/#/team`);
    await page.locator('.page-head button', { hasText: 'Neues Projekt' }).click();
    const dialog = page.locator('.modal');
    await dialog.locator('input[type="text"]').first().fill('Café-Seite');
    await dialog.locator('textarea').nth(0).fill('Webseite fürs Café Möwe');
    await dialog.locator('textarea').nth(1).fill('Baue die Startseite mit Karte und Öffnungszeiten');
    await dialog.locator('.btn.primary', { hasText: 'Anlegen' }).click();
    await page.waitForURL(/#\/projekte\//);
    projectId = page.url().split('/').pop();
    const banner = page.locator('.pj-running');
    await banner.waitFor({ timeout: 30000 });
    assert.ok(await banner.locator('button', { hasText: 'Jetzt abschließen' }).count());
    await shot('537-projekt-direkt-mit-aufgabe', page.locator('.pj-hero'), 20);
    await banner.locator('button', { hasText: 'Abbrechen' }).click();
    const p = await until(async () => { const x = await call('GET', `/team/projekte/${projectId}`); return !x.running && x; }, 'abgebrochen', 20000);
    const t = await call('GET', `/team/tasks/${p.tasks[0].id}`);
    assert.equal(t.status, 'abgebrochen');
  });

  await step('Reiter Projekte und Akten: alles unter „AI Team“', async () => {
    await page.goto(`${BASE}/#/projekte`);
    await page.locator('.pj-card', { hasText: 'Café-Seite' }).waitFor();
    assert.match(await page.locator('.team-tabs a.active').innerText(), /Projekte/);
    assert.match(await page.locator('.side-nav .nav-item.active').innerText(), /AI Team/);
    await shot('538-reiter-projekte');
    await page.goto(`${BASE}/#/akten`);
    await page.locator('.akte-card').first().waitFor();
    assert.match(await page.locator('.team-tabs a.active').innerText(), /Akten/);
  });

  assert.deepEqual(errors, [], `Fehler in der Konsole: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden. Screenshots in docs/screenshots (534–538).`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
