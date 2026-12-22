// Oberflächentest „AI Team“ (0.49.0): neue Startseite, Labor, KI-Mitarbeiter mit Avatar-Studio, Auftrag an Vera
// mit Zeitbudget, Akte mit PDF, „Im Blick behalten“ mit Folgerunde und Neuem, Akten-Übersicht, Chat mit Vera.
//   node e2e/team.mjs        (Screenshots 450–461)
//
// OSINT-Quellen, lokales Modell und das Internet der Tiefenrecherche sind nachgestellt (e2e/serve_team.py).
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
const PORT = process.env.AEGIS_E2E_PORT || '8846';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-team-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const TARGET = 'Polarstern Logistik GmbH';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_team.py')], {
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
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = null, offset = 70) => {
    if (target) {
      await target.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
      await page.evaluate((y) => window.scrollBy(0, -y), offset);
    }
    await page.mouse.move(5, 5);
    await page.waitForTimeout(450);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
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
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });

  console.log('Ægis AI Team');
  let vera;
  await step('Konto, OSINT, lokales Modell – Vera ist schon im Team', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    await call('POST', '/e2e/team');
    const overview = await call('GET', '/team');
    vera = overview.agents.find((a) => a.name === 'Vera');
    assert.ok(vera && vera.settings.missions && vera.kb, 'Vera ist vorkonfiguriert, mit eigener Datenbank');
    await call('POST', '/team/agents', { name: 'Theo', preset: 'assistenz', runtime: 'api', personality: 'Freundlich, knapp, behält jeden Termin im Kopf.',
      avatar: { hair: 'seite', hair_color: '#6b4430', skin: '#d9a077', accessory: 'headset', expression: 'laecheln', background: 'ozean', shirt: '#e4e7ef', badge: 'tasks' },
      routine: 'Fasse meine offenen Aufgaben und Termine für heute zusammen.', routine_rhythm: 'werktags' });
    await call('POST', '/team/agents', { name: 'Nova', preset: 'radar', runtime: 'lokal', personality: 'Neugierig, schnell begeistert, ordnet trotzdem nüchtern ein.',
      avatar: { hair: 'dutt', hair_color: '#b4472c', skin: '#f6d7bf', accessory: 'kopfhoerer', expression: 'zwinkern', background: 'violett', shirt: '#2b2b33', badge: 'pulse' } });
  });

  await step('AI Team: Mitarbeiter mit Avatar, Laufzeit, Werkzeugen und Status', async () => {
    await page.goto(`${BASE}/#/team`);
    await page.getByRole('heading', { name: 'AI Team', exact: true }).waitFor();
    await page.locator('.team-card', { hasText: 'Vera' }).waitFor();
    assert.equal(await page.locator('.team-card:not(.new)').count(), 4); // Vera, Kai, Theo, Nova
    assert.match(await page.locator('.team-card', { hasText: 'Vera' }).innerText(), /Rechercheagentin[\s\S]*Lokal[\s\S]*eigene Datenbank/);
    await page.locator('.nav-item[data-nav="team"].active').waitFor();
    assert.equal(await page.locator('.nav-item[data-nav="lokal"]').count(), 0, 'Lokale KI steht nicht mehr in der Navigation');
    await shot('450-ai-team');
  });

  let taskId;
  await step('Auftrag an Vera: Firma, eine Stunde, Anlass – sie legt sofort los', async () => {
    await page.locator('.team-card', { hasText: 'Vera' }).getByRole('button', { name: 'Auftrag geben' }).click();
    const dialog = page.getByRole('dialog', { name: 'Auftrag an Vera' });
    await dialog.waitFor();
    await dialog.getByRole('radio', { name: 'Firma' }).click();
    await dialog.getByLabel('Firma').fill(TARGET);
    await dialog.getByRole('radio', { name: '1 Std.' }).click();
    await dialog.getByLabel(/Anlass/).fill('Rahmenvertrag Lagerlogistik 2027');
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '451-auftrag-an-vera.png'), animations: 'disabled' });
    await dialog.getByRole('button', { name: 'Auftrag geben' }).click();
    await page.getByText(/Vera: Verstanden – Firma Polarstern Logistik GmbH, 1 Std\./).waitFor();
    const tasks = await call('GET', '/team/tasks?aktiv=true');
    taskId = tasks[0].id;
    assert.equal(tasks[0].budget_minutes, 60);
  });

  await step('Läuft gerade: Fortschritt, Phase und letzter Schritt live', async () => {
    await until(async () => (await call('GET', `/team/tasks/${taskId}`)).phase === 'tief', 'Tiefenrecherche startet');
    await page.reload();
    const row = page.locator('.task-row', { hasText: TARGET });
    await row.waitFor();
    await row.getByText('Tiefenrecherche').first().waitFor();
    assert.match(await page.locator('.team-card', { hasText: 'Vera' }).innerText(), /Polarstern Logistik GmbH – Tiefenrecherche/);
    await shot('452-vera-arbeitet');
  });

  let akteId;
  await step('Akte: Kurzfazit, Kennzahlen, Bericht und PDF', async () => {
    const done = await until(async () => { const t = await call('GET', `/team/tasks/${taskId}`); return t.status === 'fertig' && t; }, 'Akte fertig', 180000);
    akteId = done.akte_id;
    assert.ok(akteId);
    await page.goto(`${BASE}/#/akten/${akteId}`);
    await page.locator('.akte-hero h1', { hasText: TARGET }).waitFor();
    assert.match(await page.locator('.akte-summary').innerText(), /Polarstern/);
    assert.ok(await page.locator('.akte-kpis div').count() >= 4);
    await page.locator('.akte-doc .md h4', { hasText: 'Wichtigste Funde' }).waitFor();
    await page.getByRole('link', { name: 'PDF öffnen' }).waitFor();
    await shot('453-akte');
    const pdf = await context.request.get(`${BASE}/api/team/akten/${akteId}/pdf?download=true`);
    assert.ok(pdf.ok());
    const body = await pdf.body();
    assert.equal(body.subarray(0, 4).toString(), '%PDF');
  });

  await step('Im Blick behalten: Folgerunde mit neuem Ansatz findet Neues', async () => {
    await page.getByRole('button', { name: 'Im Blick behalten' }).click();
    await page.getByText(/Vera behält Polarstern Logistik GmbH im Blick/).waitFor();
    await quiet();
    const watch = (await call('GET', '/team/watches'))[0];
    assert.equal(watch.rounds, 1);
    await call('POST', '/e2e/vergessen', { watch_id: watch.id });
    await call('PATCH', `/team/watches/${watch.id}`, { run_now: true });
    const round = await until(async () => {
      const tasks = await call('GET', '/team/tasks');
      return tasks.find((t) => t.round === 2 && t.status === 'fertig');
    }, 'Runde 2 fertig', 180000);
    await page.goto(`${BASE}/#/akten/${round.akte_id}`);
    await page.locator('.akte-kpis .new').waitFor();
    assert.ok(Number(await page.locator('.akte-kpis .new b').innerText()) > 0, 'Runde 2 findet Neues');
    await page.locator('.timeline li').nth(1).waitFor();
    await page.locator('.akte-doc .md h4', { hasText: 'Neu seit der letzten Runde' }).waitFor();
    await shot('454-akte-runde-2-neu');
  });

  await step('Akten: Karten mit Filtern, Suche und „neu“', async () => {
    await page.goto(`${BASE}/#/akten`);
    await page.locator('.akte-card').nth(1).waitFor();
    await page.getByPlaceholder(/In Akten suchen/).fill('Polarstern');
    await page.waitForTimeout(500);
    assert.equal(await page.locator('.akte-card').count(), 2);
    await page.getByPlaceholder(/In Akten suchen/).fill('');
    await page.waitForTimeout(500);
    await shot('455-akten');
  });

  await step('Neuer Mitarbeiter: Vorlage, Avatar-Studio, Persönlichkeit, Werkzeuge', async () => {
    await page.goto(`${BASE}/#/team/neu`);
    await page.getByRole('heading', { name: 'Neuer KI-Mitarbeiter' }).waitFor();
    await page.locator('.role-opt', { hasText: 'Analyse' }).click();
    await page.locator('.name-row button', { hasText: 'Nora' }).click();
    await page.locator('.studio-char', { hasText: 'Baukasten' }).click();  // seit 0.82.0 startet ein Neuer als Maskottchen
    await page.locator('.studio-opt[title="Locken"]').click();
    await page.locator('.studio-opt[title="Brille"]').click();
    await page.locator('.studio-opt[title="Strahlend"]').click();
    await page.locator('.studio-opt[title="Sonne"]').click();
    for (const trait of ['strukturiert', 'skeptisch', 'humorvoll']) await page.locator('.trait-row button', { hasText: trait }).click();
    assert.match(await page.locator('.studio-preview strong').innerText(), /Nora/);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('456-mitarbeiter-anlegen');
    await page.getByRole('button', { name: 'Nora anlegen' }).click();
    await page.locator('.member-hero h1', { hasText: 'Nora' }).waitFor();
  });

  await step('Profil: Vera mit Akten, Beobachtung, Werkzeugen und Verlauf', async () => {
    await page.goto(`${BASE}/#/team/${vera.id}`);
    await page.locator('.member-hero h1', { hasText: 'Vera' }).waitFor();
    await page.locator('.akte-card').first().waitFor();
    await page.locator('.watch-card', { hasText: TARGET }).waitFor();
    await shot('457-vera-profil');
  });

  await step('Neue Startseite: Frage-Feld, Team bei der Arbeit, neue Akten, Im Blick, alle Bereiche', async () => {
    await call('POST', '/e2e/rechner', { on: false });
    await call('POST', `/team/agents/${vera.id}/tasks`, { kind: 'domain', target: 'polarstern-logistik.example', minutes: 120 });
    await page.goto(`${BASE}/#/start`);
    await page.locator('.start-hello h1', { hasText: 'Robin' }).waitFor();
    await page.locator('.start-member', { hasText: 'Vera' }).waitFor();
    await page.locator('.start-akte').first().waitFor();
    await page.locator('.start-watch', { hasText: TARGET }).waitFor();
    await page.locator('.start-module', { hasText: 'Labor' }).waitFor();
    await page.locator('.start-member', { hasText: /wartet auf den Rechner/ }).waitFor({ timeout: 30000 });
    await page.locator('.nav-item[data-nav="start"].active').waitFor();
    await shot('458-startseite');
  });

  await step('Labor: Lokale KI, Feintuning und KI-Rechner an einem Ort', async () => {
    await page.locator('.nav-item[data-nav="labor"]').click();
    await page.getByRole('heading', { name: 'Labor', exact: true }).waitFor();
    await page.locator('.labor-card', { hasText: 'Lokale KI' }).waitFor();
    await shot('459-labor');
    await page.locator('.labor-card', { hasText: 'Lokale KI' }).click();
    await page.getByRole('heading', { name: 'Lokale KI', exact: true }).waitFor();
    await page.locator('.nav-item[data-nav="labor"].active').waitFor();
    await call('POST', '/e2e/rechner', { on: true });
  });

  await step('Chat mit Vera: eigenes Gespräch mit Banner und Persönlichkeit', async () => {
    await page.goto(`${BASE}/#/team/${vera.id}`);
    await page.getByRole('button', { name: 'Mit Vera chatten' }).click();
    await page.locator('.agent-banner', { hasText: 'Vera' }).waitFor();
    await page.getByLabel('Nachricht').fill('Was hast du über die Polarstern Logistik herausgefunden?');
    await page.getByTitle('Senden').click();
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 60000 });
    await shot('461-chat-mit-vera');
  });

  await step('Handy: Startseite mit Tab-Leiste', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE', storageState: { cookies: await context.cookies(), origins: [] } }); // only the sign-in: with the browser storage Ægis would reopen the last chat
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(`Handy: ${error.message}`));
    await mobile.goto(`${BASE}/#/start`);
    await mobile.locator('.start-member', { hasText: 'Vera' }).waitFor();
    assert.deepEqual(await mobile.locator('.tabbar .tab').allInnerTexts(), ['Start', 'Chat', 'AI Team', 'Wissen', 'Mehr']);
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'kein horizontales Scrollen');
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '460-handy-startseite.png'), animations: 'disabled' });
    await phone.close();
  });

  await step('Kleines Fenster: Name, Mitteilungen und Abmelden bleiben sichtbar, nichts ragt heraus', async () => {
    for (const [width, height] of [[1280, 720], [1180, 640], [1440, 820], [900, 600]]) {
      await page.setViewportSize({ width, height });
      await page.goto(`${BASE}/#/start`);
      await page.locator('.start-member', { hasText: 'Vera' }).waitFor();
      await page.waitForTimeout(250);
      const box = await page.locator('.sidebar .me').boundingBox();
      const logout = await page.getByTitle('Abmelden').boundingBox();
      assert.ok(box && box.y + box.height <= height + 0.5, `${width}×${height}: Profil unten im Fenster (${JSON.stringify(box)})`);
      assert.ok(logout && logout.y + logout.height <= height + 0.5 && logout.x + logout.width <= width, `${width}×${height}: Abmelden sichtbar`);
      const scroll = await page.locator('.sidebar > .side-scroll').boundingBox();
      const foot = await page.locator('.sidebar > footer').boundingBox();
      // Since 0.82.0 menu, team and history scroll together above the profile
      assert.ok(scroll && scroll.height >= 55 && scroll.y + scroll.height <= foot.y + 1, `${width}×${height}: Verlauf endet über dem Profil (${JSON.stringify({ scroll, foot })})`);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth
        && document.documentElement.scrollHeight <= window.innerHeight + 1), `${width}×${height}: Seite scrollt nicht als Ganzes`);
      if (width === 1280) await shot('462-kleines-fenster');
    }
    await page.setViewportSize({ width: 1480, height: 1000 });
  });

  assert.deepEqual(errors, [], `Fehler in der Seite:\n${errors.join('\n')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
