// Oberflächentest Glas 2.0, neue linke Spalte und lebendige KI-Mitarbeiter (0.82.0).
//   node e2e/glas-team.mjs        (Screenshots 1100–1112)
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
const PORT = process.env.AEGIS_E2E_PORT || '8881';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-glas-'));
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
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = page) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(450);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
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

  console.log('Ægis Glas 2.0 und KI-Team');
  let vera; let theo; let gmail;
  await step('Konto, Team, Konnektoren Gmail, Kalender und GitHub', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
      osint_enabled: '1', openregister_api_key: 'test-or-key', local_model: 'qwen3:8b', search_provider: 'duckduckgo' });
    await call('POST', '/osint/sanctions/refresh?wait=1');
    await call('POST', '/e2e/team');
    await call('POST', '/tresor/entsperren', { password: ADMIN.password });
    gmail = await call('POST', '/tresor/konnektoren', { type: 'gmail', name: 'Gmail', values: { email: 'robin@nordlicht.example', app_password: 'abcd efgh ijkl mnop' } });
    await call('POST', '/tresor/konnektoren', { type: 'kalender', name: 'Kalender', values: { ical: 'https://kalender.example/robin.ics' } });
    await call('POST', '/tresor/konnektoren', { type: 'github', name: 'GitHub', values: { token: 'ghp_nur_im_test' } });
    theo = await call('POST', '/team/agents', { name: 'Theo', preset: 'assistenz', runtime: 'api', personality: 'Freundlich, knapp, behält jeden Termin im Kopf.',
      avatar: { mascot: 'tropfen', background: 'minze', badge: 'tasks' } });
    await call('POST', '/team/agents', { name: 'Nova', preset: 'radar', runtime: 'lokal', personality: 'Neugierig, schnell begeistert.',
      avatar: { mascot: 'funke', background: 'neon' } });
    vera = (await call('GET', '/team')).agents.find((a) => a.name === 'Vera');
  });

  await step('Linke Spalte: Suchfeld, Farbkacheln, Team-Leiste, Fußzeile überlappt nichts', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.side-search').waitFor();
    await page.locator('.side-team .side-agent', { hasText: 'Vera' }).waitFor();
    assert.equal(await page.locator('.side-team .side-agent').count(), 4);
    // Farbkachel: Symbol der Bereiche hat eine eigene Farbe
    const tile = await page.locator('.nav-item[data-nav="team"] > .icon').evaluate((el) => getComputedStyle(el).backgroundImage);
    assert.match(tile, /gradient/);
    // Fußzeile steht unter dem scrollenden Teil, nicht darüber
    const [scroll, foot] = await Promise.all([page.locator('.side-scroll').boundingBox(), page.locator('.sidebar > footer').boundingBox()]);
    assert.ok(scroll.y + scroll.height <= foot.y + 1, 'Verlauf und Bereiche enden über der Fußzeile');
    await shot('1100-startseite-glas-spalte');
  });

  await step('Spalte einklappen: nur Symbole, bleibt nach dem Neuladen schmal', async () => {
    await page.locator('.rail-btn').click();
    await page.locator('.layout.schmal').waitFor();
    await page.waitForTimeout(400); // Spalte schiebt sich in 0,22 s zusammen
    assert.ok((await page.locator('.sidebar').boundingBox()).width < 90);
    await page.reload();
    await page.locator('.layout.schmal').waitFor();
    assert.equal(await page.locator('.nav-item[data-nav="team"]').getAttribute('title'), 'AI Team');
    await shot('1101-spalte-schmal');
    await page.locator('.rail-btn').click();
    await page.waitForFunction(() => !document.querySelector('.layout.schmal'));
  });

  await step('AI Team: Maskottchen statt Figuren, Konnektoren als Symbole', async () => {
    await call('PUT', `/team/agents/${theo.id}`, { settings: { connectors: [gmail.id] } });
    await page.goto(`${BASE}/#/team`);
    await page.locator('.team-card', { hasText: 'Vera' }).waitFor();
    assert.ok(await page.locator('.team-card', { hasText: 'Vera' }).locator('.mz-geist').count() === 1, 'Vera erscheint als Geist');
    assert.ok(await page.locator('.team-card', { hasText: 'Kai' }).locator('.mz-kiesel').count() === 1, 'Kai erscheint als Kiesel');
    assert.equal(await page.locator('.team-card', { hasText: 'Theo' }).locator('.tc-conn').count(), 1);
    assert.match(await page.locator('.team-card', { hasText: 'Vera' }).innerText(), /Rechercheagentin[\s\S]*Lokal[\s\S]*eigene Datenbank/);
    await page.locator('.ask-team').waitFor();
    await shot('1102-ai-team-maskottchen');
  });

  await step('Darstellung umschalten: Figuren wie bisher, dann zurück', async () => {
    await page.locator('.tm-look').click();
    await page.getByRole('button', { name: /Figuren – / }).click();
    await page.locator('.team-card', { hasText: 'Vera' }).locator('.avc-eyes').first().waitFor();
    await page.locator('.tm-look').click();
    await page.getByRole('button', { name: /Maskottchen – / }).click();
    await page.locator('.team-card', { hasText: 'Vera' }).locator('.mz-geist').waitFor();
  });

  await step('Vera arbeitet: tippt, Denkpunkte, grüne Pille – Team-Leiste zählt mit', async () => {
    const task = await call('POST', `/team/agents/${vera.id}/tasks`, { kind: 'firma', target: TARGET, minutes: 60, note: 'Rahmenvertrag Lagerlogistik 2027' });
    await until(async () => (await call('GET', `/team/tasks/${task.id}`)).status === 'laeuft', 'Vera legt los');
    await page.reload();
    const card = page.locator('.team-card.tc-arbeitet', { hasText: 'Vera' });
    await card.waitFor();
    assert.ok(await card.locator('.av-arbeitet .mz-think').isVisible());
    await page.locator('.side-team-busy', { hasText: '1 arbeitet' }).waitFor();
    await shot('1103-vera-arbeitet');
    await call('POST', `/team/tasks/${task.id}/stop`, { cancel: true });
  });

  await step('Frag dein Team: Ægis gibt an Vera ab, ihr Chat öffnet sich mit der Frage', async () => {
    await page.goto(`${BASE}/#/team`);
    const ask = page.locator('.ask-team input');
    await ask.fill('Vera, was weißt du schon über die Polarstern Logistik GmbH?');
    await page.waitForTimeout(200);
    await shot('1104-frag-dein-team');
    await ask.press('Enter');
    await page.getByText(/Vera übernimmt – Vera wurde direkt angesprochen/).waitFor();
    await page.waitForURL(/#\/chat\/[^/]+$/);
    await page.locator('.msg.user', { hasText: 'was weißt du schon über die Polarstern' }).first().waitFor();
    await page.locator('.msg.assistant').last().waitFor();
    await page.waitForTimeout(800);
    await shot('1105-chat-mit-vera');
  });

  await step('Karte: direkt fragen ohne Umweg', async () => {
    await page.goto(`${BASE}/#/team`);
    const input = page.locator('.team-card', { hasText: 'Theo' }).locator('.tc-ask input');
    await input.fill('Was steht heute an?');
    await input.press('Enter');
    await page.waitForURL(/#\/chat\/[^/]+$/);
    await page.locator('.msg.user', { hasText: 'Was steht heute an?' }).first().waitFor();
  });

  await step('Editor: Maskottchen wählen und Konnektoren zuteilen', async () => {
    await page.goto(`${BASE}/#/team/${theo.id}/bearbeiten?abschnitt=konnektoren`);
    const panel = page.locator('#konnektoren');
    await panel.waitFor();
    await panel.locator('.conn-opt', { hasText: 'Kalender' }).click();
    assert.equal(await panel.locator('.conn-opt.active').count(), 2);
    assert.ok(await panel.locator('.conn-opt.suggest', { hasText: 'Todoist' }).count() === 1, 'Todoist wird für die Assistenz empfohlen');
    await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await shot('1106-konnektoren-zuteilen');
    await page.locator('.studio').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.locator('.studio-mascot[data-mascot="wolke"]').click();
    await page.locator('.studio-preview .mz-wolke').waitFor();
    await shot('1107-studio-maskottchen');
    await page.getByRole('button', { name: 'Speichern' }).click();
    await page.waitForURL(new RegExp(`#/team/${theo.id}$`));
    const saved = await call('GET', `/team/agents/${theo.id}`);
    assert.equal(saved.avatar.mascot, 'wolke');
    assert.deepEqual(saved.connectors.map((c) => c.name).sort(), ['Gmail', 'Kalender']);
  });

  await step('Profil: Konnektoren und Eingabefeld', async () => {
    await page.locator('.member-conn', { hasText: 'Kalender' }).waitFor();
    await page.locator('.member-ask input').waitFor();
    await shot('1108-profil-theo');
  });

  await step('Hell: Glas mit Tiefe auch im hellen Modus', async () => {
    const light = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'light', locale: 'de-DE' });
    await light.addCookies(await context.cookies());
    const lp = await light.newPage();
    await lp.goto(`${BASE}/#/team`);
    await lp.locator('.team-card', { hasText: 'Vera' }).waitFor();
    await lp.waitForTimeout(600);
    await shot('1109-ai-team-hell', lp);
    await light.close();
  });

  await step('Handy: Team, „Mehr“-Blatt mit Team-Leiste', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(error.message));
    await mobile.goto(`${BASE}/#/team`);
    await mobile.locator('.team-card', { hasText: 'Vera' }).waitFor();
    const width = await mobile.evaluate(() => document.querySelector('.main').scrollWidth - document.querySelector('.main').clientWidth);
    assert.ok(width <= 1, 'nichts ragt seitlich heraus');
    await mobile.waitForTimeout(500);
    await mobile.screenshot({ path: join(SHOTS, '1110-handy-ai-team.png'), animations: 'disabled' });
    await mobile.locator('.tab.more').click();
    await mobile.locator('.menu-open .side-team .side-agent').first().waitFor();
    await mobile.waitForTimeout(500);
    await mobile.screenshot({ path: join(SHOTS, '1111-handy-mehr-team.png'), animations: 'disabled' });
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
