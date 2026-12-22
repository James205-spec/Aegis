// UI test "Faster desktop access" (nightly list D8–D18, D13): the steps added after 0.96.0, inside one live session on a
// simulated Mac (AEGIS_ZUGRIFF_FAKE=mac). The demo model takes steps as JSON („Desktop-Schritte auf dem Mac: [...]“);
// request, button, session check, execution and result are real.
// Run:  node e2e/zugriff-tempo.mjs        (screenshots to docs/screenshots/1200-…)
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8964';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-tempo-'));
const HOME = join(work, 'home');
const DROP = join(HOME, 'Documents', 'Ægis');  // Ægis folder present = Ægis runs as the app on this computer
mkdirSync(SHOTS, { recursive: true });
mkdirSync(DROP, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

const KEY = join(work, 'taste');  // D15: the push-to-talk key is down while this file exists
let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_DROP_DIR: DROP, AEGIS_ZUGRIFF_FAKE: 'mac', AEGIS_ZUGRIFF_FAKE_SCHIRME: '2', AEGIS_ZUGRIFF_TASTE: KEY, AEGIS_ZUGRIFF_BROWSER: process.env.AEGIS_ZUGRIFF_BROWSER || chromium.executablePath() },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

// D11: a small shop on this computer, opened in the browser of Ægis
const SHOP = `<!doctype html><html lang=de><meta charset=utf-8><title>Bürobedarf Hansen – Bestellung</title>
<style>body{font:17px system-ui;margin:0;background:#f4f5f7;color:#1c2430}header{background:#1f4f8f;color:#fff;padding:18px 40px;font-size:22px}
main{max-width:720px;margin:30px auto;background:#fff;border-radius:14px;padding:28px 36px;box-shadow:0 4px 20px #0001}label{display:block;margin:14px 0 4px;color:#556}
input,select,textarea{font:inherit;width:100%;padding:9px;border:1px solid #c5cbd6;border-radius:8px;box-sizing:border-box}button{font:inherit;margin-top:20px;padding:11px 24px;border:0;border-radius:9px;background:#1f8f5f;color:#fff}
#ok{margin-top:18px;color:#1f8f5f;font-weight:600}</style><header>Bürobedarf Hansen</header><main><h1>Bestellung</h1>
<label for=a>Artikel</label><input id=a><label for=m>Menge</label><select id=m><option>1 Karton<option>5 Kartons<option>10 Kartons</select>
<label for=b>Bemerkung</label><textarea id=b rows=3></textarea><button onclick="ok.textContent='Vorgemerkt: '+m.value+' '+a.value">In den Warenkorb</button><div id=ok></div></main>`;
const shop = createServer((_, res) => { res.setHeader('Content-Type', 'text/html; charset=utf-8'); res.end(SHOP); });
await new Promise((done) => { shop.listen(0, '127.0.0.1', done); });
const SHOP_URL = `http://127.0.0.1:${shop.address().port}/`;

// D13: Ollama with a click model
const asked = [];
const ollama = createServer((req, res) => {
  let body = '';
  req.on('data', (d) => { body += d; });
  req.on('end', () => {
    res.setHeader('Content-Type', 'application/json');
    if (req.url === '/api/chat') asked.push(JSON.parse(body));
    res.end(JSON.stringify(req.url === '/api/tags' ? { models: [{ name: 'aegis-klickmodell:latest' }] } : { message: { role: 'assistant', content: '{"point_2d": [458, 411], "label": ""}' }, done: true }));
  });
});
await new Promise((done) => { ollama.listen(0, '127.0.0.1', done); });

let browser;
let sessionChat = '';
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  // D15: the microphone plays a file
  const micFile = join(work, 'mikrofon.wav');
  spawnSync('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=220:duration=6', '-ar', '48000', micFile]);
  browser = await chromium.launch({ args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${micFile}`] });
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (name, target, block = 'center') => {
    if (target) await target.evaluate((el, b) => el.scrollIntoView({ block: b, behavior: 'instant' }), block);
    await page.mouse.move(5, 5);
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const say = async (text) => {
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
  };
  /** Send steps inside the running session and wait for the answer that carries the result. */
  const run = async (steps) => {
    const before = await page.locator('.msg.assistant .msg-meta').count();
    await say(`Desktop-Schritte auf dem Mac: ${JSON.stringify(steps)}`);
    await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
    const reply = page.locator('.msg.assistant').last();
    return { reply, text: await reply.innerText() };
  };

  await step('Account, Mac released, live session started', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    const res = await api.put(`${BASE}/api/zugriff/dieser-rechner`, { data: { aktiv: true, rechte: ['sehen', 'programme', 'bedienen'] } });
    assert.equal(res.status(), 200);
    await page.goto(`${BASE}/#/chat`);
    await say('Welche Programme laufen auf meinem Mac?');
    await page.locator('.zg-card').last().getByRole('button', { name: /Live-Sitzung/ }).click({ timeout: 20000 });
    await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 10000 });
    await page.locator('.msg.assistant', { hasText: 'Zugriff auf' }).last().waitFor({ timeout: 20000 });
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
  });

  await step('D8: picture of the front window only, clicks count in its points', async () => {
    const { reply, text } = await run([{ aktion: 'bildschirm', bereich: 'fenster' }, { aktion: 'klicken', x: 57, y: 17 }]);
    assert.match(text, /✓ Bildschirmfoto nur vom vorderen Fenster machen – Bildschirmfoto des vorderen Fensters 561 × 381/);
    assert.match(text, /✓ Klick bei x 57, y 17/);
    const image = page.locator('.zg-shots img, .file-image img').last();
    await image.waitFor({ timeout: 10000 });
    await page.waitForFunction((el) => el.complete && el.naturalWidth === 561, await image.elementHandle(), { timeout: 10000 });
    await shot('1200-foto-vorderes-fenster', reply);
  });

  // --- further steps of the nightly list go here ---

  await step('D9: Settings – moving the mouse stops Ægis (switch on this computer)', async () => {
    const settings = await context.newPage();
    settings.on('pageerror', (error) => errors.push(error.message));
    await settings.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const row = settings.locator('.switch-field', { hasText: 'Mausbewegung stoppt Ægis' });
    await row.waitFor({ timeout: 15000 });
    assert.equal(await row.locator('input').isChecked(), true);
    await row.scrollIntoViewIfNeeded();
    await settings.waitForTimeout(500);
    await settings.screenshot({ path: join(SHOTS, '1201-einstellung-mausbewegung-stoppt.png') });
    await row.locator('.switch i').click();
    await settings.locator('.toast', { hasText: 'Gespeichert' }).waitFor();
    const { dieser_rechner: here, sitzungen } = await (await api.get(`${BASE}/api/zugriff`)).json();
    assert.equal(here.maus_stopp, false);
    assert.equal(sitzungen[0].aktiv, true, 'the switch does not end the session');
    await settings.close();
  });

  await step('D10: scroll, drag, hover, paste and copy', async () => {
    const { reply, text } = await run([
      { aktion: 'scrollen', element: 'Eintrag 1', menge: 4 }, { aktion: 'ziehen', element: 'Eintrag 1', nach: 'Eintrag 3' },
      { aktion: 'zeigen', element: 'Vollbild' }, { aktion: 'einfuegen', text: 'Sehr geehrte Frau Lindner,\nanbei das Angebot.' },
      { aktion: 'kopieren' }]);
    assert.match(text, /✓ 4 Schritte nach unten scrollen über „Eintrag 1“/);
    assert.match(text, /✓ Von „Eintrag 1“ nach „Eintrag 3“ ziehen – Zeile „Eintrag 1“ → Zeile „Eintrag 3“/);
    assert.match(text, /✓ Text einfügen \(über die Zwischenablage\): „Sehr geehrte Frau Lindner, ⏎ anbei das Angebot.“/);
    assert.match(text, /✓ Den markierten Text kopieren und lesen/);
    assert.match(text, /Angebot 2026-118: 4\.870,00 €/);
    await shot('1203-neue-aktionen', reply);
  });

  await step('D14: live view – the model gets the newest picture, step „zusehen“, switch on the computer', async () => {
    const { reply, text } = await run([{ aktion: 'oeffnen', programm: 'Rechner' }, { aktion: 'zusehen', sekunden: 2 }]);
    assert.match(text, /✓ Zusehen, bis sich etwas geändert hat und Ruhe ist \(höchstens 2 Sekunden\) – (In|Nach) \d,\d s/);
    assert.match(text, /Ich sehe live zu: Bild von „MacBook-Pro“ – Bildschirm, vorne: Rechner, 1440 × 900 Punkte/);
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('aegis:zugriff-sitzung', { detail: { conversation_id: location.hash.split('/').pop() } })));
    await page.locator('.zg-live-band .zg-live', { hasText: 'schaut zu' }).waitFor({ timeout: 15000 });
    await shot('1206-live-bild', reply, 'end');
  });

  await step('D15: push-to-talk – hold the key, speak, let go; „Stopp“ ends the live session', async () => {
    const chat = page.url();
    // Only what the speech service would answer is given; key, recording, message, stop word and session are real
    let heard = 'Welche Programme laufen auf meinem Mac?';
    await page.route('**/api/voice/transcribe', (route) => route.fulfill({ json: { text: heard, language: 'de', seconds: 2, model: 'test' } }));
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const row = page.locator('.switch-field', { hasText: 'Sprechtaste' });
    await row.waitFor({ timeout: 15000 });
    await row.locator('input[type=checkbox]').evaluate((box) => box.click());
    await page.waitForFunction(async () => (await (await fetch('/api/zugriff')).json()).dieser_rechner.sprechtaste, null, { timeout: 10000 });
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('1207-sprechtaste-einstellung', row);
    await page.goto(chat);
    await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 15000 });
    const speak = async (text, picture) => {
      heard = text;
      writeFileSync(KEY, '');
      await page.locator('.talk-pill', { hasText: 'Ich höre zu' }).waitFor({ timeout: 10000 });
      await page.waitForTimeout(900);
      if (picture) await shot(picture);
      rmSync(KEY);
    };
    const before = await page.locator('.msg.assistant .msg-meta').count();
    await speak('Welche Programme laufen auf meinem Mac?', '1208-sprechtaste');
    await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
    assert.equal((await page.locator('.msg.user').last().innerText()).includes('Welche Programme laufen'), true);
    await speak('Ægis, stopp!');
    await page.locator('.toast', { hasText: 'Gestoppt' }).waitFor({ timeout: 10000 });
    await page.locator('.zg-live-band').waitFor({ state: 'hidden', timeout: 10000 });
    assert.equal(await page.locator('.msg.user', { hasText: 'stopp!' }).count(), 0);
    assert.equal((await (await api.get(`${BASE}/api/zugriff/sitzungen`)).json()).sitzungen.filter((s) => s.aktiv).length, 0);
    // start a new live session for the next flows
    await say('Welche Programme laufen auf meinem Mac?');
    await page.locator('.zg-card').last().getByRole('button', { name: /Live-Sitzung/ }).click({ timeout: 20000 });
    await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 10000 });
    await page.locator('.msg.assistant', { hasText: 'Zugriff auf' }).last().waitFor({ timeout: 20000 });
  });

  await step('D16: save what ran as a workflow, repeat it – again only after „Erlauben“', async () => {
    const { reply } = await run([{ aktion: 'oeffnen', programm: 'Notizen' }, { aktion: 'klicken', element: 'Vollbild' }, { aktion: 'tippen', text: 'Wochenbericht KW 52' }]);
    await reply.getByRole('button', { name: 'Als Ablauf speichern' }).click();
    const dialog = page.locator('.modal', { hasText: 'Als Ablauf speichern' });
    await dialog.getByLabel('Name des Ablaufs').fill('Wochenbericht beginnen');
    // The recording holds the whole live session; only the last three steps are wanted
    const boxes = dialog.locator('.zg-record input');
    const count = await boxes.count();
    for (let i = 0; i < count; i += 1) if (!await boxes.nth(i).isDisabled()) await boxes.nth(i).setChecked(i >= count - 3);
    await dialog.locator('.zg-record').evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await shot('1209-ablauf-speichern');
    await dialog.getByRole('button', { name: 'Speichern' }).click();
    await page.locator('.toast', { hasText: 'Ablauf „Wochenbericht beginnen“ gespeichert' }).waitFor({ timeout: 10000 });
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const panel = page.locator('.zg-flows');
    await panel.getByText('Wochenbericht beginnen').click({ timeout: 15000 });
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await panel.getByRole('button', { name: 'Wiederholen' }).click();
    const card = page.locator('.modal .zg-card');
    await card.getByRole('button', { name: 'Erlauben', exact: true }).waitFor({ timeout: 10000 });
    assert.match(await card.innerText(), /Gespeicherten Ablauf „Wochenbericht beginnen“ wiederholen/);
    await shot('1210-ablauf-wiederholen');
    await card.getByRole('button', { name: 'Erlauben', exact: true }).click();
    await card.locator('.zg-pill', { hasText: 'Erledigt' }).waitFor({ timeout: 20000 });
    await page.locator('.modal').getByRole('button', { name: 'Schließen' }).last().click();
    await panel.getByText(/zuletzt/).waitFor({ timeout: 10000 });
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('1211-ablaeufe', panel);
    await page.goBack();
    await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 15000 });
  });

  await step('D17: two monitors – the picture follows the front window, clicks land on the second one', async () => {
    const { reply, text } = await run([{ aktion: 'oeffnen', programm: 'Kalender' }, { aktion: 'bildschirm' }, { aktion: 'klicken', element: 'Vollbild' }, { aktion: 'bildschirm', bereich: 'alle' }]);
    assert.match(text, /Bildschirmfoto von Bildschirm 2 von 2 1600 × 900/);
    assert.match(text, /Bildschirmfoto aller Bildschirme 1600 × 514/);
    assert.match(text, /vorne: Kalender, 1600 × 900 Punkte/);  // the live picture shows the second monitor, too
    await page.locator('.zg-shots img, .file-image img').last().waitFor({ timeout: 10000 });
    await page.waitForTimeout(500);
    await shot('1212-zwei-bildschirme', reply, 'start');
    const settings = await (await api.get(`${BASE}/api/zugriff`)).json();
    assert.deepEqual(settings.dieser_rechner.bildschirme.map((s) => [s.nr, s.x, s.breite]), [[1, 0, 1440], [2, -1920, 1920]]);
  });

  await step('D18: watch from the phone – picture in the band, page to watch, stop button', async () => {
    const chat = page.url();
    await run([{ aktion: 'oeffnen', programm: 'Rechner' }, { aktion: 'klicken', element: 'Vollbild' }]);
    const thumb = page.locator('.zg-live-band .zg-thumb:not([hidden]) img');
    await thumb.waitFor({ timeout: 15000 });
    assert.equal(await thumb.evaluate((el) => el.naturalWidth <= 480 && el.naturalWidth > 200), true);
    const phone = await browser.newContext({ viewport: { width: 393, height: 852 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true, colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(error.message));
    await mobile.goto(chat);
    await mobile.locator('.zg-live-band .zg-thumb:not([hidden]) img').waitFor({ timeout: 15000 });
    await mobile.waitForTimeout(600);
    await mobile.screenshot({ path: join(SHOTS, '1213-handy-live-band.png') });
    await mobile.locator('.zg-live-band .zg-thumb').tap();
    const screen = mobile.locator('.live-screen img:not([hidden])');
    await screen.waitFor({ timeout: 15000 });
    assert.match(await mobile.locator('.page.live').innerText(), /Live auf „MacBook-Pro“[\s\S]*noch \d+ Min\. · Vorne: Rechner[\s\S]*Letzte Schritte/i);
    assert.equal(await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    const first = await screen.getAttribute('src');
    await mobile.waitForTimeout(500);
    await mobile.screenshot({ path: join(SHOTS, '1214-handy-live-zusehen.png') });
    await run([{ aktion: 'oeffnen', programm: 'Kalender' }]);  // the picture on the phone follows by itself
    await mobile.waitForFunction((old) => document.querySelector('.live-screen img').getAttribute('src') !== old, first, { timeout: 10000 });
    await mobile.locator('.live-line', { hasText: 'Kalender' }).waitFor({ timeout: 10000 });
    await screen.tap();
    assert.equal(await mobile.locator('.live-screen.big').evaluate((el) => el.scrollWidth > el.clientWidth), true);
    await screen.tap();
    await mobile.getByRole('button', { name: 'Stopp', exact: true }).tap();
    await mobile.locator('.live-screen', { hasText: 'Die Live-Sitzung ist beendet.' }).waitFor({ timeout: 10000 });
    await mobile.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await mobile.screenshot({ path: join(SHOTS, '1215-handy-live-beendet.png') });
    await phone.close();
    const { sitzungen } = await (await api.get(`${BASE}/api/zugriff/sitzungen`)).json();
    assert.equal(sitzungen.filter((s) => s.aktiv).length, 0);
    await page.goto(chat);  // the flows below go on in a new session
    await say('Welche Programme laufen auf meinem Mac?');
    await page.locator('.zg-card').last().getByRole('button', { name: /Live-Sitzung/ }).click({ timeout: 20000 });
    await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 10000 });
    await page.locator('.msg.assistant', { hasText: 'Zugriff auf' }).last().waitFor({ timeout: 20000 });
  });

  sessionChat = page.url();
  await step('D11: a web page through DevTools – fill in a form, read the page, picture of it', async () => {
    assert.ok(existsSync(process.env.AEGIS_ZUGRIFF_BROWSER || chromium.executablePath()));
    const { reply, text } = await run([
      { aktion: 'browser', ziel: SHOP_URL }, { aktion: 'klicken', element: 'Artikel' }, { aktion: 'tippen', text: 'Kopierpapier A4' },
      { aktion: 'auswaehlen', element: 'Menge', text: '5 Kartons' }, { aktion: 'klicken', element: 'Bemerkung' },
      { aktion: 'einfuegen', text: 'Bitte bis Freitag liefern.\nAnlieferung Hof.' }, { aktion: 'klicken', element: 'In den Warenkorb' },
      { aktion: 'bildschirm', bereich: 'fenster' }]);
    assert.match(text, /✓ Webseite „http:\/\/127\.0\.0\.1:\d+\/“ im Browser von Ægis öffnen .* – „Bürobedarf Hansen – Bestellung“ in Chrom/);
    assert.match(text, /Eintrag „5 Kartons“ wählen – „5 Kartons“ gewählt/);
    assert.match(text, /Knopf „In den Warenkorb“ bei x \d+, y \d+ geklickt/);
    await page.waitForTimeout(600);
    await shot('1204-webseite-bedienen', reply, 'end');
    const next = await run([{ aktion: 'seite' }]);  // the next request goes on with the same page
    assert.match(next.text, /Vorgemerkt: 5 Kartons Kopierpapier A4/);
  });

  await step('D12: Settings – typical duration per step, measured on this computer', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const panel = page.locator('.zg-tab .panel', { hasText: 'Typisch' });
    await panel.waitFor({ timeout: 15000 });
    await panel.getByRole('button', { name: 'Jetzt messen' }).click();
    await panel.getByText('Gemessen auf „MacBook-Pro“').waitFor({ timeout: 15000 });
    assert.match(await panel.innerText(), /Klicken · Webseite\s+\d+ ms/);
    await shot('1205-tempo', panel);
  });

  await step('D13: a button without a name – the click model on this computer finds it on the picture', async () => {
    // A trained click model as T16 leaves it, and an Ollama that answers like it; everything in between is real
    const seed = spawnSync(PYTHON, ['-c', `
import json, time
from aegis.config import Config
from aegis.core import Core
db = Core(Config.from_env()).db
t = time.time()
db.x("INSERT INTO ft_jobs(id, name, base_key, params, status, result, model_name, created_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?)",
     ("klick1", "Klickmodell", "qwen3-vl-2b", json.dumps({"bilder": 4000}), "fertig",
      json.dumps({"deployed": True, "klick_eval": {"count": 24, "before": 21, "after": 88, "traps": 6, "traps_clicked": 0}}), "aegis-klickmodell", t, t))
`], { cwd: ROOT, env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data') }, encoding: 'utf8' });
    assert.equal(seed.status, 0, seed.stderr);
    assert.equal((await api.post(`${BASE}/api/lokal/einstellungen`, { data: { ollama_url: `http://127.0.0.1:${ollama.address().port}` } })).status(), 200);
    await page.goto(`${BASE}/#/start`);
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const row = page.locator('.switch-field', { hasText: 'Klick-Modell' });
    await row.getByText('Bereit: „Klickmodell“, 88 % Treffer').waitFor({ timeout: 15000 });
    await shot('1216-klickmodell-einstellung', row);
    await page.goto(sessionChat);
    await page.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 15000 });
    const { reply, text } = await run([{ aktion: 'vordergrund', programm: 'Safari' }, { aktion: 'klicken', element: 'Stiftsymbol' }]);
    assert.match(text, /„Stiftsymbol“ bei x \d+, y \d+ geklickt – vom Klick-Modell „Klickmodell“ am Bild gefunden/);
    assert.equal(asked.length, 1);
    assert.equal(asked[0].messages[1].content, 'Klick auf „Stiftsymbol“');
    await shot('1217-klickmodell-im-chat', reply, 'start');
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} flows passed.`);
} catch (error) {
  console.error(error);
  console.error('--- Server ---\n', log.slice(-4000));
  process.exitCode = 1;
} finally {
  spawnSync('pkill', ['-f', `user-data-dir=${work}`]);  // the browser of Ægis outlives Ægis
  await browser?.close();
  shop.close();
  ollama.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
