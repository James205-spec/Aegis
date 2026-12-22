// Tempotest „Oberfläche schnell und sparsam“ (2026-11-28): Ein gekoppelter KI-Rechner ist aus (jede
// Anfrage an ihn hängt 6 Sekunden) und das Feintuning hat 12 000 Beispiele. Startseite, AI Team, „Neuer Mitarbeiter“
// und Labor sind trotzdem sofort da; die Startseite steht beim Zurückkehren schon, bevor die Daten frisch sind; 3D-Szenen
// zeichnen höchstens 30 Bilder je Sekunde; der Hintergrund steht; ohne Fokus halten Zierbewegungen an.
//   node e2e/tempo.mjs        (Screenshots 660–663)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8858';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-tempo-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const HANG = 6;

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_tempo.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', AEGIS_TEMPO_HANG: String(HANG) },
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
  // ohne Bildratenbremse von headless (sonst ~10 Bilder/s) – so zeigt sich, dass Ægis selbst auf 30 begrenzt
  browser = await chromium.launch({ args: ['--disable-gpu-vsync', '--disable-frame-rate-limit'] });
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
  const shot = async (name) => {
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const go = (hash) => page.evaluate((h) => { location.hash = h; }, hash);
  // Zeit, bis alle Widgets der Startseite gezeichnet sind (kein „Lädt …“ mehr)
  const startReady = async () => {
    const t0 = Date.now();
    await page.locator('.sg-item').first().waitFor();
    const shown = Date.now() - t0;
    await page.waitForFunction(() => document.querySelectorAll('.sg-item').length > 3 && !document.querySelector('.sg-item .wg-loading'), null, { timeout: 15000 });
    return { shown, ready: Date.now() - t0 };
  };

  console.log('Ægis Tempo');
  await step('Konto, KI-Team, 12 000 Trainingsbeispiele und ein ausgeschalteter KI-Rechner', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1' });
    await call('POST', '/e2e/tempo');
    await page.goto(`${BASE}/#/chat`);
    await page.locator('.composer textarea, textarea').first().waitFor();
  });

  await step('Erster Besuch der Startseite: alle Widgets da (der PC wird höchstens einmal kurz abgewartet)', async () => {
    await go('#/start');
    const t = await startReady();
    console.log(`      erstes Mal: sichtbar nach ${t.shown} ms, vollständig nach ${t.ready} ms`);
    assert.ok(t.ready < 4500, `erster Besuch ${t.ready} ms`);
  });

  await step('Zurück zur Startseite nach Ablauf des Rechner-Blicks: sofort da, kein Warten auf den PC', async () => {
    await go('#/chat');
    await page.locator('.composer textarea, textarea').first().waitFor();
    await call('POST', '/e2e/tempo/ablaufen');
    const before = (await call('GET', '/e2e/tempo/zaehler')).pc;
    await go('#/start');
    const t = await startReady();
    console.log(`      Rückkehr: sichtbar nach ${t.shown} ms, vollständig nach ${t.ready} ms`);
    assert.ok(t.shown < 400, `Startseite aus dem Zwischenstand: ${t.shown} ms`);
    assert.ok(t.ready < 1500, `Startseite vollständig: ${t.ready} ms (vorher wartete sie ${HANG} s auf den PC)`);
    await page.waitForTimeout(400);
    assert.ok((await call('GET', '/e2e/tempo/zaehler')).pc > before, 'der PC wird nebenher neu abgefragt');
    const brain = page.locator('.sg-item[data-widget="ki_gehirn"]');
    await brain.locator('canvas.w3d-canvas').waitFor();
    assert.ok((await brain.innerText()).includes('Werkzeuge'), 'KI-Gehirn mit Bereichen');
    await shot('660-tempo-startseite-sofort');
  });

  await step('3D-Szenen: höchstens 30 Bilder je Sekunde, ohne Fokus seltener; Hintergrund steht', async () => {
    const count = () => page.evaluate(() => new Promise((res) => {
      const proto = CanvasRenderingContext2D.prototype;
      const orig = proto.clearRect;
      let n = 0;
      proto.clearRect = function (...args) { if (this.canvas.classList.contains('w3d-canvas')) n += 1; return orig.apply(this, args); };
      setTimeout(() => { proto.clearRect = orig; res(n / document.querySelectorAll('canvas.w3d-canvas').length / 2); }, 2000);
    }));
    await page.evaluate(() => { document.hasFocus = () => true; });
    const fps = await count();
    console.log(`      3D mit Fokus: ${fps.toFixed(1)} Bilder/s je Szene`);
    assert.ok(fps > 3 && fps <= 33, `3D-Bildrate ${fps}`);
    await page.evaluate(() => { document.hasFocus = () => false; });
    const idle = await count();
    console.log(`      3D ohne Fokus: ${idle.toFixed(1)} Bilder/s je Szene`);
    assert.ok(idle <= 9.5, `3D ohne Fokus ${idle}`);
    await page.evaluate(() => { delete document.hasFocus; });
    const aurora = await page.evaluate(() => document.getAnimations().filter((a) => a.effect?.target?.closest?.('.aurora')).length);
    assert.equal(aurora, 0, 'Hintergrund ohne Dauer-Animation');
  });

  await step('Fenster ohne Fokus: Zierbewegungen halten an, mit Fokus laufen sie weiter', async () => {
    await page.evaluate(() => window.dispatchEvent(new Event('blur')));
    await page.waitForFunction(() => document.documentElement.classList.contains('ruhig'), null, { timeout: 4000 });
    const paused = await page.evaluate(() => {
      const av = document.querySelector('.av-arbeitet');
      return av ? getComputedStyle(av).animationPlayState : 'paused';
    });
    assert.equal(paused, 'paused');
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    assert.equal(await page.evaluate(() => document.documentElement.classList.contains('ruhig')), false);
  });

  await step('AI Team und „Neuer Mitarbeiter“: sofort da, obwohl der PC aus ist', async () => {
    await call('POST', '/e2e/tempo/ablaufen');
    let t0 = Date.now();
    await go('#/team');
    await page.locator('.team-card').first().waitFor();
    const teamMs = Date.now() - t0;
    await call('POST', '/e2e/tempo/ablaufen');
    t0 = Date.now();
    await go('#/team/neu');
    await page.locator('.studio .studio-char').first().waitFor();
    const newMs = Date.now() - t0;
    console.log(`      AI Team ${teamMs} ms, Neuer Mitarbeiter ${newMs} ms`);
    assert.ok(teamMs < 1500, `AI Team ${teamMs} ms`);
    assert.ok(newMs < 1500, `Neuer Mitarbeiter ${newMs} ms`);
    // Studio: Charakter wählen zeichnet die Charakter-Auswahl nicht neu
    const first = await page.locator('.studio .studio-char').nth(1).elementHandle();
    await page.locator('.studio .studio-char').nth(1).click();
    await page.locator('.studio .studio-char.active').nth(0).waitFor();
    assert.ok(await first.evaluate((el) => el.isConnected && el.classList.contains('active')), 'Charakter-Knopf bleibt derselbe');
    await page.locator('.studio .studio-char').nth(0).click();
    assert.ok(await page.locator('.studio .studio-group').count() > 3, 'Baukasten wieder da');
    await page.locator('.name-row button').first().click();
    await shot('661-tempo-neuer-mitarbeiter');
  });

  await step('Labor: Karten sofort, Rechnerstatus kommt nach', async () => {
    await call('POST', '/e2e/tempo/ablaufen');
    const t0 = Date.now();
    await go('#/labor');
    await page.locator('.labor-card').first().waitFor();
    const ms = Date.now() - t0;
    assert.ok(ms < 800, `Labor ${ms} ms`);
    await page.locator('.labor-card', { hasText: 'KI-Rechner' }).locator('.labor-foot', { hasText: 'erreichbar' }).waitFor();
    assert.match(await page.locator('.labor-card', { hasText: 'KI-Rechner' }).innerText(), /\d von 2 Rechnern erreichbar/);
    await shot('662-tempo-labor');
  });

  await step('Startseite auf dem Handy: gleich schnell', async () => {
    const phone = await browser.newContext({ viewport: { width: 393, height: 852 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true, colorScheme: 'dark', locale: 'de-DE' });
    const mobile = await phone.newPage();
    await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    await mobile.goto(`${BASE}/#/start`);
    await mobile.waitForFunction(() => document.querySelectorAll('.sg-item').length > 3 && !document.querySelector('.sg-item .wg-loading'), null, { timeout: 8000 });
    await mobile.waitForTimeout(500);
    await mobile.screenshot({ path: join(SHOTS, '663-handy-tempo-startseite.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
