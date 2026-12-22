// Oberflächentest „Terminal“ (2026-12-09/10): Knopf oben rechts auf der Startseite öffnet das Terminal als eigenes
// Fenster im Vollbild (verkleinern, verschieben, Größe ziehen, ablegen), Sperre mit Anmeldepasswort, echte Shell
// (bash im Pseudo-Terminal, WebGL), run-Befehle (OSINT, Adresse in 3D mit Vorschau), gespeicherte SSH-Server,
// Reiter, Ægis-Konsole für Mitarbeiter, Handy mit Tastenleiste, helles Thema – und Server-Skills: Server + Befehle
// unter Skills & Tools, Probelauf, Ægis führt sie im Chat aus, freier Terminal-Skill.
// Quellen der Recherche sind nachgestellt (e2e/serve_startseite.py → tests/osint_fixtures.py).
//   node e2e/terminal.mjs        (Screenshots 980–997; 985 und 994–996 nur mit AEGIS_E2E_SSH_PORT)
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
const PORT = process.env.AEGIS_E2E_PORT || '8863';
// Mit laufendem sshd (z. B. Port 2222, Nutzer pi) zeigt der Test auch echtes SSH samt Schlüsselübertragung
const SSH_PORT = process.env.AEGIS_E2E_SSH_PORT || '';
const SSH_PASSWORD = process.env.AEGIS_E2E_SSH_PASSWORD || 'Himbeere-2026';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-terminal-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const WORKER = { name: 'Max Mitarbeiter', email: 'max@nordlicht.example', password: 'Nordlicht-Max-2026', role: 'mitarbeiter' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_startseite.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0', SHELL: '/bin/bash', HOME: join(work, 'home') },
});
mkdirSync(join(work, 'home'), { recursive: true });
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
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422|423/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data, ctx = context) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await ctx.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, target = page) => {
    await page.waitForTimeout(450);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  // WebGL zeichnet keine Textzeilen ins DOM: der Bildschirminhalt kommt aus dem Puffer des Reiters (aegisText)
  const screenText = async (p = page) => (await p.locator('.term-screen-pane.active').evaluate((el) => el.aegisText())).replace(/\u00a0/g, ' ');
  const waitText = async (needle, p = page, timeout = 15000) => {
    try {
      await p.waitForFunction((n) => (document.querySelector('.term-screen-pane.active')?.aegisText?.() || '').replace(/\u00a0/g, ' ').includes(n), needle, { timeout });
    } catch (error) {
      console.error(await screenText(p).catch(() => '(kein Terminal)'));
      throw error;
    }
  };
  const typeLine = async (text, p = page) => {
    await p.locator('.term-screen-pane.active .xterm-helper-textarea').focus();
    await p.keyboard.type(text, { delay: 8 });
    await p.keyboard.press('Enter');
  };

  console.log('Ægis Terminal');
  await step('Konto anlegen, Startseite: Terminal-Knopf oben rechts neben „Startseite gestalten“', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1' });
    await call('POST', '/e2e/startseite');
    await page.goto(`${BASE}/#/start`);
    const button = page.locator('.sg-bar .term-launch');
    await button.waitFor();
    const box = await button.boundingBox();
    const edit = await page.locator('.sg-bar .sg-edit').boundingBox();
    assert.ok(box.x > 900 && box.y < 120, `oben rechts: ${JSON.stringify(box)}`);
    assert.ok(box.x + box.width <= edit.x + 1, 'links neben „Startseite gestalten“');
    await page.waitForTimeout(600);
    await page.screenshot({ path: join(SHOTS, '980-startseite-terminal-knopf.png'), clip: { x: 360, y: 0, width: 1120, height: 330 }, animations: 'disabled' });
  });

  await step('Terminal öffnen: eigenes Fenster im Vollbild, gesperrt, falsches Passwort rüttelt', async () => {
    await page.locator('.sg-bar .term-launch').click();
    await page.locator('.term-window[data-state="max"]').waitFor();
    await page.locator('.term-lock').waitFor();
    assert.equal(await page.locator('.term-window .term-titlebar h1').innerText(), 'Terminal');
    assert.equal(new URL(page.url()).hash, '#/start', 'die Seite dahinter bleibt, die Adresse springt zurück');
    const box = await page.locator('.term-window').boundingBox();
    assert.ok(box.x === 0 && box.y === 0 && box.width === 1480 && box.height === 960, `Vollbild: ${JSON.stringify(box)}`);
    await page.locator('.term-lock-input').fill('falsch');
    await page.locator('.term-lock button[type="submit"]').click();
    await page.locator('.term-lock-error', { hasText: 'stimmt nicht' }).waitFor();
    await page.locator('.term-lock-input').fill('');
    await page.locator('.term-lock-error').evaluate((el) => { el.textContent = ''; });
    await shot('981-terminal-gesperrt');
  });

  await step('Entsperren: Shell startet mit Ægis-Logo und eigener Eingabeaufforderung', async () => {
    await page.locator('.term-lock-input').fill(ADMIN.password);
    await page.locator('.term-lock button[type="submit"]').click();
    await page.locator('.term-lock').waitFor({ state: 'detached' });
    await waitText('run hilfe');
    await waitText('❯');
    await typeLine('echo "Hallo aus der $(basename $SHELL)" && uname -s');
    await waitText('Hallo aus der bash');
    await waitText('Linux');
    await typeLine('printf "\\e[38;2;74;222;128m✔ Farben\\e[0m  \\e[1mfett\\e[0m  \\e[4munterstrichen\\e[0m\\n"');
    await waitText('✔ Farben');
    await typeLine('run hilfe');
    await waitText('Strg+C bricht ab');
    // Mit Grafikkarte zeichnet WebGL, im Test-Browser (Software-Grafik) das DOM
    const renderer = await page.locator('.term-screen-pane.active').getAttribute('data-renderer');
    assert.ok(['webgl', 'dom'].includes(renderer), renderer);
    console.log(`    Zeichnen: ${renderer}`);
    // Tempo: Zeichen bis zur Anzeige (vorher 80–170 ms durch Dauer-Animationen und Glas-Effekte)
    const lat = [];
    for (const ch of 'qwertzuiop') {
      lat.push(await page.evaluate(async (c) => {
        const pane = document.querySelector('.term-screen-pane.active');
        const before = pane.aegisText().split(c).length;
        const t0 = performance.now();
        const ta = pane.querySelector('.xterm-helper-textarea');
        ta.value = c; ta.dispatchEvent(new InputEvent('input', { data: c, inputType: 'insertText', bubbles: true }));
        return new Promise((res) => { const f = () => (pane.aegisText().split(c).length > before ? requestAnimationFrame(() => res(performance.now() - t0)) : setTimeout(f, 1)); f(); });
      }, ch));
      await page.waitForTimeout(60);
    }
    lat.sort((a, b) => a - b);
    console.log(`    Echo: Median ${lat[5].toFixed(0)} ms`);
    assert.ok(lat[5] < 100, `Tippen zu träge: ${lat.map((v) => v.toFixed(0)).join(', ')} ms`);
    await page.keyboard.press('Control+U');
    await shot('982-terminal-shell-run-help');
  });

  await step('Server speichern: Name + IP, Kurzname für ssh, Erreichbarkeit', async () => {
    for (const [name, host, port, user, password] of [['Pi im Wohnzimmer', '127.0.0.1', Number(SSH_PORT || PORT), 'pi', SSH_PASSWORD], ['Webserver Hetzner', '10.255.255.1', 22, 'root', '']]) {
      await page.locator('.term-head-actions .term-server-btn').click();
      const form = page.locator('.modal .term-host-form');
      await form.locator('input[name="name"]').fill(name);
      await form.locator('input[name="host"]').fill(host);
      await form.locator('input[name="port"]').fill(String(port));
      await form.locator('input[name="username"]').fill(user);
      if (password) await form.locator('input[name="password"]').fill(password);
      await page.locator('.modal .modal-actions .btn.primary').click();
      await page.locator('.modal').waitFor({ state: 'detached' });
    }
    await page.locator('.term-host', { hasText: 'Pi im Wohnzimmer' }).waitFor();
    await page.locator('.term-host.online', { hasText: 'Pi im Wohnzimmer' }).waitFor({ timeout: 8000 });
    await page.locator('.term-host.offline', { hasText: 'Webserver Hetzner' }).waitFor({ timeout: 8000 });
    assert.ok((await page.locator('.term-host', { hasText: 'Pi im Wohnzimmer' }).innerText()).includes('ssh pi-im-wohnzimmer'));
    // Die Shell kennt den Kurznamen: ssh -G zeigt die aufgelöste Konfiguration
    await typeLine('clear; ssh -G pi-im-wohnzimmer | grep -E "^(hostname|user|port) " && run server');
    await waitText('hostname 127.0.0.1');
    await waitText(`port ${SSH_PORT || PORT}`);
    await waitText('user pi');
    await waitText('2 Server');
  });

  await step('run osint aus der Shell: Schritte live, Risiko, Befunde, Link zum Bericht', async () => {
    await typeLine('clear; run osint polarstern-logistik.example');
    await waitText('Recherche abgeschlossen', page, 30000);
    const text = await screenText();
    assert.ok(text.includes('BEFUNDE') && text.includes('Bericht'), text);
    // Kopf der Ausgabe zeigen (Schritte, Risiko): ein Stück hochscrollen
    const frame = await page.locator('.term-screen-pane.active').boundingBox();
    await page.mouse.move(frame.x + frame.width / 2, frame.y + frame.height / 2);
    await page.mouse.wheel(0, -380);
    await shot('983-terminal-run-osint');
    await page.mouse.wheel(0, 4000);
  });

  await step('run adresse3d: Modell wird gebaut, 3D-Vorschau neben dem Terminal', async () => {
    await typeLine('clear; run 3d Hafenstraße 1, 20457 Hamburg');
    await waitText('Auf der Startseite ansehen', page, 30000);
    await page.locator('.term-preview .site-view').waitFor();
    // Die Vorschau macht das Terminal schmaler – einmal neu zeichnen lassen, damit die Rahmen passen
    await page.waitForTimeout(500);
    await typeLine('clear; run 3d Hafenstraße 1, 20457 Hamburg');
    await waitText('Auf der Startseite ansehen', page, 30000);
    await page.waitForFunction(() => document.querySelector('.term-preview .site-view')?.ready?.(), null, { timeout: 8000 });
    await page.locator('.term-preview .site-view').evaluate((el) => el.setView?.({ azimuth: -34, elevation: 36, zoom: 1.1 }));
    await page.locator('.term-preview button[title="Automatisch drehen"]').evaluate((b) => { if (b.getAttribute('aria-pressed') === 'true') b.click(); }).catch(() => {});
    await shot('984-terminal-adresse-3d');
  });

  if (SSH_PORT) {
    await step('SSH: Ægis-Schlüssel einmal mit Passwort übertragen, dann per Tipp ohne Passwort verbinden', async () => {
      await page.locator('.term-host', { hasText: 'Pi im Wohnzimmer' }).locator('.term-host-more').click();
      await page.locator('.action-sheet button, .sheet button, .modal button', { hasText: 'Ægis-Schlüssel übertragen' }).first().click();
      await waitText('yes/no');
      await typeLine('yes');
      await waitText('password:');
      await typeLine(SSH_PASSWORD);
      await waitText('Ægis-Schlüssel ist eingetragen');
      await page.locator('.term-host', { hasText: 'Pi im Wohnzimmer' }).click();
      await waitText('pi@vm');
      await page.waitForTimeout(400);
      await typeLine('echo "Angemeldet als $(whoami) auf $(hostname) – ohne Passwort"; uptime');
      await waitText('Angemeldet als pi');
      assert.ok(!(await screenText()).includes('password:'), 'zweites Mal ohne Passwort');
      await shot('985-terminal-ssh-server');
      // SSH-Reiter wieder schließen, weiter in der Shell
      await page.locator('.term-tab.active .term-tab-x').click();
      await page.locator('.term-tab', { hasText: 'Schlüssel' }).locator('.term-tab-x').click();
    });
  }

  await step('Reiter: zweite Shell, Sitzung läuft beim Schließen weiter und steht beim Wiederöffnen da', async () => {
    await page.locator('.term-tab.add').click();
    await page.waitForFunction(() => document.querySelectorAll('.term-tab:not(.add)').length === 2);
    await waitText('Kern verbunden');
    await typeLine('for i in 1 2 3; do echo "Schritt $i"; sleep 0.3; done; echo FERTIG-$((6*7))');
    await page.locator('.term-ctl.close').click();
    await page.locator('.term-window[data-state="closed"]').waitFor({ state: 'attached' });
    await page.evaluate(() => { location.hash = '#/chat'; });
    await page.getByLabel('Nachricht').waitFor();
    await page.waitForTimeout(1500);
    await page.evaluate(() => { location.hash = '#/start'; });
    await page.locator('.sg-bar .term-launch').click();
    await page.locator('.term-window[data-state="max"]').waitFor();
    await waitText('FERTIG-42');
    assert.equal(await page.locator('.term-tab:not(.add)').count(), 2);
    await typeLine('clear; top -b -n 1 | head -12');
    await waitText('PID');
    await shot('986-terminal-reiter');
  });

  await step('Fenster: verkleinern, an der Titelleiste verschieben, Größe ziehen, ablegen, wieder Vollbild', async () => {
    await page.locator('.term-ctl.max').click();
    const win = page.locator('.term-window[data-state="float"]');
    await win.waitFor();
    const a = await win.boundingBox();
    assert.ok(a.width < 1400 && a.height < 900, `frei: ${JSON.stringify(a)}`);
    // an der Titelleiste ziehen
    const bar = await page.locator('.term-titlebar h1').boundingBox();
    await page.mouse.move(bar.x + 10, bar.y + 8);
    await page.mouse.down();
    await page.mouse.move(bar.x - 90, bar.y + 50, { steps: 8 });
    await page.mouse.up();
    const b = await win.boundingBox();
    assert.ok(Math.abs(b.x - (a.x - 100)) < 3 && Math.abs(b.y - (a.y + 42)) < 3, `verschoben: ${JSON.stringify(a)} → ${JSON.stringify(b)}`);
    // Größe an der Ecke ziehen
    const grip = await page.locator('.term-resize').boundingBox();
    await page.mouse.move(grip.x + 9, grip.y + 9);
    await page.mouse.down();
    await page.mouse.move(grip.x + 9 + 60, grip.y + 9 + 40, { steps: 6 });
    await page.mouse.up();
    const c = await win.boundingBox();
    assert.ok(Math.abs(c.width - (b.width + 60)) < 3 && Math.abs(c.height - (b.height + 40)) < 3, `größer: ${JSON.stringify(c)}`);
    // Lage bleibt gemerkt
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('aegis.terminal.fenster')));
    assert.ok(Math.abs(saved.w - c.width) < 3, JSON.stringify(saved));
    await typeLine('clear; run system');
    await waitText('Datenträger');
    await shot('990-terminal-window-free');
    // ablegen: Leiste unten rechts, Seite dahinter bedienbar
    await page.locator('.term-ctl.min').click();
    await page.locator('.term-dock.show').waitFor();
    assert.equal(await page.locator('.term-window').getAttribute('data-state'), 'min');
    assert.equal((await page.locator('.term-dock-count').innerText()).trim(), '2');
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '991-terminal-abgelegt.png'), clip: { x: 880, y: 640, width: 600, height: 320 }, animations: 'disabled' });
    await page.locator('.term-dock').click();
    await win.waitFor();
    // Doppelklick auf die Titelleiste: wieder Vollbild
    await page.locator('.term-titlebar h1').dblclick();
    await page.locator('.term-window[data-state="max"]').waitFor();
  });

  await step('Helles Thema: das Terminal-Fenster bleibt dunkel, die App dahinter hell', async () => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
    await page.locator('.term-ctl.max').click();
    await page.locator('.term-window[data-state="float"]').waitFor();
    await page.waitForTimeout(400);
    const bg = await page.locator('.term-frame').evaluate((el) => getComputedStyle(el).backgroundColor);
    assert.equal(bg, 'rgb(3, 8, 23)');
    await shot('987-terminal-hell');
    await page.evaluate(() => document.documentElement.removeAttribute('data-theme'));
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.locator('.term-ctl.max').click();
    await page.locator('.term-window[data-state="max"]').waitFor();
  });

  await step('Server-Skill anlegen: Server mit Passwort, Befehle, nur diese darf Ægis ausführen', async () => {
    await page.locator('.term-ctl.close').click();
    await page.evaluate(() => { location.hash = '#/skills'; });
    await page.locator('.page-head h1', { hasText: 'Skills' }).waitFor();
    await page.locator('.page-head .btn.primary', { hasText: 'Neuer Skill' }).click();
    await page.locator('.action-sheet .action-row', { hasText: 'Server-Befehle' }).waitFor();
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '992-skill-neu-art.png'), animations: 'disabled' });
    await page.locator('.action-sheet .action-row', { hasText: 'Server-Befehle' }).click();
    const form = page.locator('.modal .server-skill-form');
    await form.waitFor();
    await form.locator('input[name="name"]').fill('Pi Zustand');
    await form.locator('input[name="description"]').fill('Zustand des Pi im Wohnzimmer prüfen: Laufzeit, Speicher, ein Dienst');
    const option = await form.locator('select[name="host"] option', { hasText: 'Pi im Wohnzimmer' }).getAttribute('value');
    await form.locator('select[name="host"]').selectOption(option);
    await form.locator('textarea[name="commands"]').fill('uptime -p\ndf -h / | tail -1\nfree -m | head -2\necho "Dienst {dienst} geprüft"');
    await page.waitForTimeout(300);
    await page.locator('.modal').screenshot({ path: join(SHOTS, '993-server-skill-form.png'), animations: 'disabled' });
    await page.locator('.modal .modal-actions .btn.primary', { hasText: 'Speichern' }).click();
    await page.locator('.sk-card', { hasText: 'Pi Zustand' }).waitFor();
    assert.match(await page.locator('.sk-card', { hasText: 'Pi Zustand' }).innerText(), /Pi im Wohnzimmer · 4 Befehle/);
  });

  if (SSH_PORT) {
    await step('Server-Skill testen: Befehle laufen per SSH mit dem hinterlegten Passwort', async () => {
      await page.locator('.sk-card', { hasText: 'Pi Zustand' }).click();
      await page.locator('.modal .modal-actions .btn', { hasText: 'Jetzt testen' }).click();
      const test = page.locator('.modal', { hasText: 'Test: Pi Zustand' });
      await test.locator('input').fill('nginx');
      await test.locator('.modal-actions .btn.primary', { hasText: 'Starten' }).click();
      await test.locator('.skill-run-out.ok').waitFor({ timeout: 20000 });
      const out = await test.locator('.skill-run-out').innerText();
      assert.match(out, /Dienst nginx geprüft/);
      assert.match(out, /→ Exit 0/);
      await page.waitForTimeout(300);
      await test.screenshot({ path: join(SHOTS, '994-server-skill-test.png'), animations: 'disabled' });
      await test.locator('.modal-actions .btn', { hasText: 'Schließen' }).click();
      await page.locator('.modal').first().locator('.sheet-close').click().catch(() => {});
      await page.waitForFunction(() => !document.querySelector('.overlay'));
      await page.waitForTimeout(300);
      await page.screenshot({ path: join(SHOTS, '995-skills-server.png'), animations: 'disabled' });
    });

    await step('Chat: Ægis führt den Server-Skill aus – nur die hinterlegten Befehle', async () => {
      await page.evaluate(() => { location.hash = '#/chat'; });
      await page.getByLabel('Nachricht').fill('Führe den Skill pi-zustand aus mit dienst=nginx');
      await page.getByLabel('Nachricht').press('Enter');
      const answer = page.locator('.msg.assistant').last();
      await answer.locator('.msg-meta').waitFor({ timeout: 30000 });
      const text = await answer.innerText();
      assert.match(text, /Pi Zustand/);
      assert.match(text, /Dienst nginx geprüft/);
      await answer.evaluate((el) => el.scrollIntoView({ block: 'end' }));
      await page.mouse.move(5, 5);
      await page.waitForTimeout(400);
      await page.screenshot({ path: join(SHOTS, '996-chat-server-skill.png'), animations: 'disabled' });
    });
  }

  await step('Freier Terminal-Skill: kommt ausgeschaltet, nur Admins, Rückfrage vor jedem Befehl', async () => {
    await page.evaluate(() => { location.hash = '#/skills'; });
    const card = page.locator('.sk-card', { hasText: 'Terminal & Server (frei)' });
    await card.waitFor();
    assert.match(await card.innerText(), /\bAus\b/);
    await card.click();
    const dialog = page.locator('.modal', { hasText: 'beliebige Befehle' });
    await dialog.waitFor();
    await page.waitForTimeout(300);
    await dialog.screenshot({ path: join(SHOTS, '997-freier-terminal-skill.png'), animations: 'disabled' });
    await dialog.locator('.sheet-close').click();
  });

  await step('Mitarbeiter: Ægis-Konsole nur mit run-Befehlen, keine Shell', async () => {
    await call('POST', '/users', WORKER);
    const ctx = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    const p = await ctx.newPage();
    p.on('pageerror', (error) => errors.push(error.message));
    await p.goto(`${BASE}/`);
    await p.locator('input[type="email"]').fill(WORKER.email);
    await p.locator('input[type="password"]').fill(WORKER.password);
    await p.locator('button[type="submit"]').click();
    await p.locator('.sg-bar .term-launch').waitFor();
    await p.goto(`${BASE}/#/terminal`);
    await p.locator('.term-tab', { hasText: 'Ægis-Konsole' }).waitFor();
    assert.equal(await p.locator('.term-lock').count(), 0);
    assert.equal(await p.locator('.term-host').count(), 0);
    await waitText('konsole', p);
    await typeLine('ls -la', p);
    await waitText('Hier gehen nur Ægis-Befehle', p);
    await typeLine('run system', p);
    await waitText('ÆGIS // SYSTEM', p);
    const shell = await ctx.request.post(`${BASE}/api/terminal/sitzungen`, { data: { action: 'shell' }, headers: { Origin: BASE } });
    assert.equal(shell.status(), 403);
    await p.waitForTimeout(400);
    await p.screenshot({ path: join(SHOTS, '988-terminal-konsole-mitarbeiter.png'), animations: 'disabled' });
    await ctx.close();
  });

  await step('Handy: Terminal randlos, Tastenleiste mit Strg/Esc/Pfeilen, Strg+C bricht ab', async () => {
    const ctx = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const p = await ctx.newPage();
    p.on('pageerror', (error) => errors.push(error.message));
    await p.goto(`${BASE}/`);
    await p.locator('input[type="email"]').fill(ADMIN.email);
    await p.locator('input[type="password"]').fill(ADMIN.password);
    await p.locator('button[type="submit"]').click();
    await p.locator('.sg-bar .term-launch').waitFor();
    await p.locator('.sg-bar .term-launch').tap();
    await p.locator('.term-lock-input').fill(ADMIN.password);
    await p.locator('.term-lock button[type="submit"]').tap();
    await p.locator('.term-lock').waitFor({ state: 'detached' });
    await p.locator('.term-keys .term-key-btn', { hasText: 'Strg' }).waitFor();
    await waitText('❯', p);
    await typeLine('sleep 30', p);
    await p.waitForTimeout(400);
    await p.locator('.term-keys .term-key-btn', { hasText: 'Strg' }).tap();
    await p.locator('.term-screen-pane.active .xterm-helper-textarea').focus();
    await p.keyboard.type('c');
    await waitText('^C', p);
    await typeLine('clear; run system', p);
    await waitText('Datenträger', p);
    await p.waitForTimeout(500);
    await p.screenshot({ path: join(SHOTS, '989-handy-terminal.png'), animations: 'disabled' });
    await ctx.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Seite: ${errors.join('\n')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
