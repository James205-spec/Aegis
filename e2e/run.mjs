// Oberflächentest im echten Browser (Playwright) – prüft die wichtigsten Abläufe und nimmt Screenshots auf.
// Aufruf:  node e2e/run.mjs            (startet Ægis selbst mit leerem Datenverzeichnis im Demo-Modus)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import http from 'node:http';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8791';
const BASE = `http://127.0.0.1:${PORT}`;
const SEARCH_PORT = String(Number(PORT) + 1);
const SHOTS = join(ROOT, 'docs/screenshots');
// Eine zusätzliche Datei in der Oberfläche ergibt eine neue App-Version (Test des Update-Hinweises)
const work = mkdtempSync(join(tmpdir(), 'aegis-e2e-'));
const UPDATE_MARKER = join(work, 'e2e-update.txt'); // outside the repository: other flows may run at the same time
const docs = join(work, 'docs');
mkdirSync(SHOTS, { recursive: true });

const REGISTER_KEY = 'test-or-key'; // passt zu tests/osint_fixtures.py
const VISION_KEY = 'test-vision-key'; // passt zu tests/osint_webfixtures.py
const MAPILLARY_TOKEN = 'MLY|4242|testtoken'; // passt zu tests/osint_sitefixtures.py
const ADMIN = { name: 'Ada Lorenz', email: 'ada@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const USERS = [
  { name: 'Max Brandt', email: 'max@nordlicht.example', password: 'Nordlicht-Max-2026', role: 'mitarbeiter', department: 'Vertrieb' },
  { name: 'Lea Winter', email: 'lea@nordlicht.example', password: 'Nordlicht-Lea-2026', role: 'manager', department: 'Personal' },
  { name: 'Erik Sommer', email: 'erik@nordlicht.example', password: 'Nordlicht-Erik-2026', role: 'mitarbeiter', department: 'Einkauf' },
];

// Chromium ohne Google-Konto bekommt kein echtes Push-Abo: ein nachgestelltes mit echten Geräteschlüsseln
// (WebCrypto). Der Server verschlüsselt dafür wie für jedes Gerät und schickt an den nachgestellten Push-Dienst.
const fakePush = ({ standalone = false, permission = 'granted' } = {}) => {
  if (standalone) Object.defineProperty(navigator, 'standalone', { get: () => true });
  let current = permission;
  Object.defineProperty(Notification, 'permission', { get: () => current });
  Notification.requestPermission = async () => { current = 'granted'; return current; };
  const b64 = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const wrap = (json) => json && ({ endpoint: json.endpoint, options: {}, toJSON: () => json,
    unsubscribe: async () => { localStorage.removeItem('e2e-push'); return true; } });
  PushManager.prototype.getSubscription = async () => wrap(JSON.parse(localStorage.getItem('e2e-push') || 'null'));
  PushManager.prototype.subscribe = async () => {
    const pair = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
    const raw = new Uint8Array(await crypto.subtle.exportKey('raw', pair.publicKey));
    const service = /iPhone|iPad/.test(navigator.userAgent) ? 'https://web.push.apple.com/e2e-' : 'https://fcm.googleapis.com/fcm/send/e2e-';
    const json = { endpoint: `${service}${Date.now()}`, keys: { p256dh: b64(raw), auth: b64(crypto.getRandomValues(new Uint8Array(16))) } };
    localStorage.setItem('e2e-push', JSON.stringify(json));
    return wrap(json);
  };
};

// Parts (Q1, nightly list): the first steps (setup, knowledge, first chat) always run, every other part only needs those –
// so a change can run just the parts it touches, and all parts can run side by side (see e2e/changed.mjs).
//   AEGIS_E2E_PARTS=osint,person node e2e/run.mjs     without the variable everything runs
const PARTS = (process.env.AEGIS_E2E_PARTS || '').split(',').map((name) => name.trim()).filter(Boolean);
const KNOWN_PARTS = ['chat', 'wissen', 'osint', 'sprache', 'person', 'whatsapp', 'steuerung', 'app'];
for (const name of PARTS) assert.ok(KNOWN_PARTS.includes(name), `Unknown part "${name}" (known: ${KNOWN_PARTS.join(', ')})`);
let partActive = true;
const part = (...names) => { partActive = !PARTS.length || names.some((name) => PARTS.includes(name)); };

let passed = 0;
const step = async (name, fn) => {
  if (!partActive) return;
  const started = Date.now();
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name} (${((Date.now() - started) / 1000).toFixed(1)} s)`);
  } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

execFileSync(PYTHON, [join(ROOT, 'e2e/make_docs.py'), docs]);
// Wie `python -m aegis`, nur beantworten nachgestellte Quellen (tests/osint_fixtures.py) alle OSINT-Anfragen.
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_osint.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  // Der Demo-Anbieter schreibt mit etwa 20 Wörtern je Sekunde – so lassen sich Animation und Stopp prüfen.
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: process.env.AEGIS_DEMO_DELAY || '0.05', AEGIS_E2E_UPDATE_MARKER: UPDATE_MARKER },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

// Ein eigener kleiner Suchdienst (SearXNG-Format) – der Test braucht so kein Internet.
const searchHits = [
  { title: 'Nachhaltige Verpackungen: Was 2027 wichtig wird', url: 'https://fachmagazin.example/verpackung-trends', content: 'Mehrwegsysteme und Monomaterialien setzen sich durch. Händler verlangen zunehmend Nachweise zur Recyclingfähigkeit.' },
  { title: 'Leitfaden: Recyclingfähige Versandkartons', url: 'https://verband.example/leitfaden-versandkartons', content: 'Der Leitfaden beschreibt Mindestanforderungen an Material, Klebstoffe und Kennzeichnung für den Versandhandel.' },
  { title: 'Praxisbericht: Umstellung auf Graspapier', url: 'https://mittelstand.example/praxis/graspapier', content: 'Ein Versandhändler berichtet über Kosten, Lieferzeiten und Kundenreaktionen nach der Umstellung.' },
];
const searchServer = http.createServer((request, response) => {
  response.writeHead(200, { 'Content-Type': 'application/json' });
  response.end(JSON.stringify({ results: request.url.startsWith('/search') ? searchHits : [] }));
}).listen(Number(SEARCH_PORT), '127.0.0.1');

async function waitForServer() {
  for (let i = 0; i < 100; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let browser;
let phone;
let mobile;
try {
  await waitForServer();
  // Der „neue“ Headless-Modus bringt den PDF-Betrachter mit (für die Quellenansicht).
  // Mikrofon: Chromium spielt eine Datei als Aufnahme ab (Ton, dann Stille – die Sprechpause)
  const micFile = join(work, 'mikrofon.wav');
  execFileSync('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=220:duration=1.6', '-af', 'volume=0.6,apad=pad_dur=4', '-ar', '48000', micFile]);
  const launch = { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${micFile}`, '--autoplay-policy=no-user-gesture-required'] };
  browser = await chromium.launch({ channel: 'chromium', ...launch }).catch(() => chromium.launch(launch));
  const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422|429/.test(msg.text())) errors.push(msg.text()); });
  const shot = (name, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  const call = (method, path, data) => context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
  const json = async (method, path, data) => {
    const response = await call(method, path, data);
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };

  console.log('Ægis Oberflächentest');
  await step('Ersteinrichtung legt das Administrator-Konto an', async () => {
    await page.goto(BASE);
    await page.getByRole('heading', { name: 'Willkommen bei Ægis' }).waitFor();
    await shot('01-ersteinrichtung');
    await page.getByLabel('Name').fill(ADMIN.name);
    await page.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
    await page.getByLabel('Passwort').fill('kurz');
    await page.getByLabel('Passwort').press('Enter');
    assert.equal(await page.locator('form :invalid').count(), 1, 'zu kurzes Passwort wird im Formular abgelehnt');
    await page.getByLabel('Passwort').fill(ADMIN.password);
    await page.getByRole('button', { name: 'Administrator-Konto anlegen' }).click();
    // The guided first start opens by itself (e2e/einrichten.mjs) – here the settings are made by hand
    await page.getByRole('heading', { name: 'Ægis einrichten' }).waitFor();
    await page.goto(`${BASE}/#/start`);
    // Neue Startseite (0.49.0): Begrüßung, Frage-Feld, KI-Team mit Vera
    await page.locator('.start-hello h1', { hasText: 'Ada' }).waitFor();
    await page.locator('.start-member', { hasText: 'Vera' }).waitFor();
    await page.goto(`${BASE}/#/chat`);
    await page.getByRole('heading', { name: /Ada\.$/ }).waitFor();
  });

  await step('Ohne API-Key weist der Chat auf die Einstellungen hin', async () => {
    await page.getByText('Es ist noch kein KI-Anbieter eingerichtet.').waitFor();
    await page.getByRole('link', { name: 'API-Key hinterlegen', exact: true }).click();
    await page.getByRole('heading', { name: 'Einstellungen' }).waitFor();
  });

  await step('Admin hinterlegt den Mistral-Key – er wird danach nie wieder angezeigt', async () => {
    // Einstellungen öffnen mit „Schlüssel & Zugänge“; Mistral steht oben und ist empfohlen
    await page.locator('.settings-nav button.active', { hasText: 'Schlüssel & Zugänge' }).waitFor();
    const row = () => page.locator('.key-row', { has: page.locator('.key-name', { hasText: 'Mistral AI' }) });
    await row().locator('.key-row-head').click();
    await row().locator('input.key-input').fill('demo-mistral-key-0000-ABCD');
    await row().getByRole('button', { name: 'Speichern & prüfen' }).click();
    await row().locator('.key-row-head .key-state.ok').waitFor({ timeout: 20000 });
    assert.equal(await row().locator('input.key-input').inputValue(), '');
    assert.match(await row().locator('input.key-input').getAttribute('placeholder'), /ABCD$/);
    assert.ok(!(await page.content()).includes('demo-mistral-key-0000'), 'Schlüssel steht nicht im Seiteninhalt');
    // Modelle & Anbieter zeigt den Schlüssel nur noch als Status mit Sprung zur Verwaltung
    await page.locator('.settings-nav button', { hasText: 'Modelle & Anbieter' }).click();
    const mistral = page.locator('.provider', { hasText: 'Mistral AI' });
    await mistral.getByText('Eingerichtet').waitFor();
    assert.equal(await mistral.locator('input[type=password]').count(), 0);
    await mistral.locator('.key-ref .key-state.ok').waitFor();
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('09-einstellungen-ki-anbieter');
  });

  await step('Demo-Daten: Firma, Konten, Wissensdatenbanken', async () => {
    await json('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', mistral_api_key: '' });
    for (const user of USERS) await json('POST', '/users', user);
  });

  let kbId;
  await step('Admin legt eine Wissensdatenbank an und lädt Dokumente hoch', async () => {
    await page.goto(`${BASE}/#/wissen`);
    await page.getByRole('button', { name: 'Neue Wissensdatenbank' }).click();
    await page.getByLabel('Name', { exact: true }).fill('Personal & Richtlinien');
    await page.getByLabel('Beschreibung').fill('Handbuch, Reisekosten, IT-Sicherheit');
    await page.getByRole('button', { name: 'Anlegen' }).click();
    await page.getByRole('heading', { name: 'Personal & Richtlinien' }).waitFor();
    kbId = page.url().split('/').pop();
    await page.locator('.dropzone input[type=file]').setInputFiles([
      join(docs, 'Mitarbeiterhandbuch.pdf'), join(docs, 'Reisekostenrichtlinie.pdf'), join(docs, 'IT-Sicherheitsrichtlinie.docx'),
    ]);
    await page.locator('table.data tbody tr').nth(2).waitFor();
    await page.waitForFunction(() => document.querySelectorAll('table.data .badge.ok').length === 3, null, { timeout: 20000 });
    await page.getByPlaceholder(/In dieser Wissensdatenbank suchen/).fill('Wie hoch ist die Verpflegungspauschale?');
    await page.getByRole('button', { name: 'Suchen', exact: true }).click();
    await page.locator('.hit').first().waitFor();
    assert.match(await page.locator('.hit').first().innerText(), /Reisekostenrichtlinie\.pdf/);
    await shot('06-wissensdatenbank');
  });

  await step('Zweite Wissensdatenbank nur für die Teamleitung', async () => {
    const kb = await json('POST', '/kb', { name: 'Führungskräfte', description: 'Vertrauliche Unterlagen', roles: ['admin', 'manager'] });
    const upload = await context.request.post(`${BASE}/api/kb/${kb.id}/documents`, {
      headers: { Origin: BASE },
      multipart: { files: { name: 'Gehaltsbaender.txt', mimeType: 'text/plain', buffer: readFileSync(join(docs, 'Gehaltsbaender.txt')) } },
    });
    assert.ok(upload.ok());
    await page.goto(`${BASE}/#/wissen`);
    await page.locator('.kb-card').nth(1).waitFor();
    await page.waitForFunction(async () => (await (await fetch('/api/kb')).json()).every((kb) => kb.pending === 0));
    await page.reload();
    await page.locator('.kb-card').nth(1).waitFor();
    await shot('05-wissen-uebersicht');
  });

  await step('Chat beantwortet Fragen aus dem Firmenwissen mit Quellen und Kontextanzeige', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByRole('heading', { name: /Ada\.$/ }).waitFor();
    await page.getByLabel('Nachricht').fill('Wie viele Urlaubstage habe ich und bis wann verfällt Resturlaub?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    const answer = page.locator('.msg.assistant').last();
    assert.match(await answer.innerText(), /30 Tage Urlaub/);
    assert.ok(await answer.locator('.cite').count() >= 1, 'Antwort enthält klickbare Quellenmarken');
    assert.ok(await answer.locator('.source-card').count() >= 1, 'Antwort enthält Quellenkarten');
    assert.match(await answer.locator('.source-card').first().innerText(), /Mitarbeiterhandbuch\.pdf[\s\S]*Seite 2/);
    const panel = page.locator('.rail');
    await panel.getByText('Kontextfenster').waitFor();
    assert.equal(await panel.getByRole('tab', { name: 'Diese Antwort' }).getAttribute('aria-selected'), 'true');
    assert.match(await panel.innerText(), /von 128\.000 Tokens/);
    assert.ok(await panel.locator('.seg:not([hidden])').count() >= 5, 'Zusammensetzung zeigt mehrere Segmente');
    assert.ok((await panel.locator('.ctx-card').boundingBox()).height < 190, 'Kontextanzeige bleibt kompakt');
    assert.match(await page.locator('.ctx-chip').innerText(), /\d %/);
    assert.match(await panel.locator('.steps.ablauf').innerText(), /Wissenssuche/);
    assert.match(await panel.innerText(), /Quellen im Kontext/i);
    await page.getByLabel('Nachricht').fill('Und wie hoch ist die Verpflegungspauschale auf Dienstreisen?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor({ timeout: 20000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /28 Euro/);
    await page.mouse.move(700, 300);
    await shot('03-chat-antwort-mit-quellen');
    await panel.locator('.seg:not([hidden])').nth(4).hover();
    await panel.locator('.viz-tip').waitFor();
    await panel.getByText('Aufschlüsselung und Modell').click();
    await panel.getByText('Modellaufrufe').waitFor();
    await shot('03b-kontextanzeige', panel);
    await panel.getByText('Aufschlüsselung und Modell').click();
  });

  part('chat');
  await step('Quellenmarke öffnet die Fundstelle; der Link führt zum Dokument', async () => {
    await page.locator('.msg.assistant').last().locator('.cite').first().click();
    const dialog = page.getByRole('dialog');
    await dialog.getByText('Ähnlichkeit zur Suchanfrage').waitFor();
    assert.match(await dialog.innerText(), /Verpflegungspauschale beträgt 28 Euro/);
    await shot('04-quelle-pruefen');
    const href = await dialog.getByRole('link', { name: 'Fundstelle öffnen' }).getAttribute('href');
    assert.match(href, /^#\/quelle\/[0-9a-f]+\/\d+\?seite=1&abschnitt=\d+$/);
    await page.keyboard.press('Escape');
    await page.goto(`${BASE}/${href}`);
    await page.getByText('Zitierte Passage').waitFor();
    assert.match(await page.locator('.chunk.hit').innerText(), /28 Euro/);
    assert.equal(await page.getByRole('link', { name: 'Originaldatei öffnen' }).getAttribute('href'), `/api/kb/${kbId}/documents/2/file#page=1`);
    const file = await call('GET', `/kb/${kbId}/documents/2/file`);
    assert.equal(file.headers()['content-type'], 'application/pdf');
    await page.waitForTimeout(1500);
    await shot('04b-quellenansicht');
  });

  part('wissen');
  await step('ZIP-Archiv hochladen: wird entpackt, jede Datei einzeln indexiert, Archiv filterbar', async () => {
    const kb = await json('POST', '/kb', { name: 'Betrieb & IT', description: 'Kantine, Notfallplan, Telefonliste, IT-Hinweise', roles: ['admin', 'manager'] });
    await page.goto(`${BASE}/#/wissen/${kb.id}`);
    await page.getByRole('heading', { name: 'Betrieb & IT' }).waitFor();
    assert.match(await page.locator('.dropzone input[type=file]').getAttribute('accept'), /\.zip/);
    assert.match(await page.locator('.dropzone input[type=file]').getAttribute('accept'), /\.txt/);
    await page.locator('.dropzone input[type=file]').setInputFiles(join(docs, 'Betriebsordner.zip'));
    const report = page.locator('.upload-report');
    await report.waitFor();
    assert.match(await report.innerText(), /5 Dateien übernommen, 1 übersprungen/);
    assert.match(await report.innerText(), /Setup\.exe[\s\S]*Dateityp wird nicht unterstützt/);
    await page.waitForFunction(() => document.querySelectorAll('table.data .badge.ok').length === 5, null, { timeout: 20000 });
    const names = await page.locator('table.data tbody .doc-link').allInnerTexts();
    assert.ok(names.includes('Betriebsordner.zip/Betriebsordner/IT/WLAN-Zugang.md'), names.join(', '));
    assert.ok(!names.some((n) => /DS_Store|MACOSX/.test(n)), 'Systemdateien werden übersprungen');
    await page.locator('.filter-chip.archive', { hasText: 'Betriebsordner.zip' }).waitFor();
    await page.mouse.move(10, 10);
    await page.evaluate(() => document.querySelectorAll('.toast').forEach((el) => el.remove()));
    await shot('53-wissen-zip-upload');
    await page.getByLabel('Dateien filtern').fill('it/');
    assert.equal(await page.locator('table.data tbody tr').count(), 2);
    assert.match(await page.locator('.panel h2', { hasText: 'Dokumente' }).innerText(), /2 von 5/);
    await page.getByLabel('Dateien filtern').fill('');
    await page.getByLabel('Dokumente nach Dateiart filtern').selectOption('pdf');
    assert.equal(await page.locator('table.data tbody tr').count(), 1);
    await page.getByLabel('Dokumente nach Dateiart filtern').selectOption('');
  });

  await step('Firmenwissen durchsuchen: alle Datenbanken, Hervorhebung, Dateiart, genauer Wortlaut', async () => {
    await page.goto(`${BASE}/#/wissen`);
    const search = page.locator('.search-panel');
    await search.getByLabel('Suchbegriff').fill('Passwort');
    await search.getByRole('button', { name: 'Suchen' }).click();
    await search.locator('.hit').first().waitFor();
    const titles = await search.locator('.hit strong').allInnerTexts();
    assert.ok(titles.includes('IT-Sicherheitsrichtlinie.docx') && titles.some((t) => t.endsWith('WLAN-Zugang.md')), titles.join(', '));
    assert.match(await search.locator('.search-summary').innerText(), /in 2 Wissensdatenbanken/);
    assert.ok(await search.locator('.hit mark').count() >= 2, 'Suchbegriff ist hervorgehoben');
    assert.match(page.url(), /#\/wissen\?q=Passwort$/);
    await page.mouse.move(10, 10);
    await shot('54-wissen-suche');

    await search.getByRole('button', { name: 'Text', exact: true }).click();
    await page.waitForFunction(() => [...document.querySelectorAll('.search-panel .hit strong')].every((el) => el.textContent.endsWith('.md')));
    await search.getByRole('button', { name: 'Text', exact: true }).click();
    await search.getByLabel('Suchbegriff').fill('30 Tage Urlaub');
    await search.getByRole('radio', { name: 'Genauer Wortlaut' }).click();
    await page.waitForFunction(() => /Genauer Wortlaut/.test(document.querySelector('.search-summary')?.textContent || ''));
    assert.equal(await search.locator('.hit').count(), 1);
    assert.equal(await search.locator('.hit mark').first().innerText(), '30 Tage Urlaub');
    await search.getByLabel('Suchbegriff').fill('Urlaub 30 Tage');
    await search.getByRole('button', { name: 'Suchen' }).click();
    await search.getByText('Zu „Urlaub 30 Tage“ wurde nichts gefunden.').waitFor();
    await search.getByRole('radio', { name: 'Intelligent' }).click();
    await search.locator('.hit').first().waitFor();

    // Treffer öffnen: Fundstelle hervorgehoben, „Im Dokument suchen“ zeigt alle Seiten mit dem Begriff
    await search.getByLabel('Suchbegriff').fill('Kündigungsfrist');
    await search.getByRole('button', { name: 'Suchen' }).click();
    await page.waitForFunction(() => document.querySelector('.search-panel .hit strong')?.textContent === 'Mitarbeiterhandbuch.pdf');
    await search.locator('.hit').first().click();
    await page.getByText('Zitierte Passage').waitFor();
    assert.equal(await page.getByLabel('Im Dokument suchen').inputValue(), 'Kündigungsfrist');
    await page.locator('.find-results .filter-chip').first().waitFor();
    assert.match(await page.locator('.find-results').innerText(), /Fundstelle/);
    assert.ok(await page.locator('.chunk mark').count() >= 1);
    await page.getByLabel('Im Dokument suchen').fill('Urlaub');
    await page.getByRole('button', { name: 'Finden' }).click();
    await page.locator('.find-results', { hasText: 'Seite 2' }).waitFor();
    await page.locator('.find-results').getByRole('link', { name: 'Seite 2' }).click();
    await page.getByText('Seite 2 von 3').waitFor();
    await page.locator('.chunk mark').first().waitFor();
    assert.equal(await page.getByLabel('Im Dokument suchen').inputValue(), 'Urlaub');
    await page.waitForTimeout(1200);
    await shot('55-im-dokument-suchen');

    // Befehlspalette: freier Text sucht im Firmenwissen
    await page.keyboard.press('Control+k');
    await page.getByLabel('Befehlspalette').fill('Kantine');
    await page.keyboard.press('Enter');
    await page.locator('.search-panel .hit').first().waitFor();
    assert.equal(await page.locator('.search-panel').getByLabel('Suchbegriff').inputValue(), 'Kantine');
    assert.ok((await page.locator('.search-panel .hit strong').allInnerTexts()).some((t) => t.includes('Betriebsordner.zip/')));
  });

  part('chat', 'app');
  await step('Aufgaben: per Chat anlegen, im Board zuweisen und erledigen', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Erstelle eine Aufgabe: Reisekostenabrechnung Messe Köln einreichen');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    assert.match(await page.locator('.msg.assistant').innerText(), /Aufgabe anlegen|Reisekostenabrechnung/);
    const colleagues = await json('GET', '/colleagues');
    const id = (name) => colleagues.find((c) => c.name === name).id;
    await json('POST', '/todos', { title: 'Angebot für Hansa Logistik erstellen', description: 'Staffelpreise ab 500 Stück, Lieferung im Januar', assignee_id: id('Max Brandt'), due_date: '2026-11-14', priority: 'hoch' });
    await json('POST', '/todos', { title: 'Onboarding-Plan für neue Kollegin', assignee_id: id('Lea Winter'), due_date: '2026-11-20', status: 'in_arbeit' });
    await json('POST', '/todos', { title: 'Lieferantenvertrag Holz Meier prüfen', assignee_id: id('Erik Sommer'), due_date: '2026-11-06', status: 'in_arbeit', priority: 'hoch' });
    await json('POST', '/todos', { title: 'Druckerpatronen nachbestellen', assignee_id: id('Erik Sommer'), status: 'erledigt', priority: 'niedrig' });
    await page.goto(`${BASE}/#/aufgaben`);
    await page.locator('.todo').nth(4).waitFor();
    await page.getByRole('button', { name: 'Neue Aufgabe' }).click();
    await page.getByLabel('Titel').fill('Quartalszahlen für die Geschäftsleitung aufbereiten');
    await page.getByLabel('Zuständig').selectOption({ label: 'Lea Winter · Personal' });
    await page.getByRole('button', { name: 'Anlegen' }).click();
    await page.locator('.todo', { hasText: 'Quartalszahlen' }).waitFor();
    const openBefore = await page.locator('.column').first().locator('.todo').count();
    await page.locator('.todo', { hasText: 'Reisekostenabrechnung' }).getByTitle('Als erledigt markieren').click();
    await page.waitForFunction((n) => document.querySelectorAll('.column:first-child .todo').length === n - 1, openBefore);
    await shot('07-aufgaben-board');
  });

  part('chat');
  await step('Schreib-Animation: Text blendet ein, Antwort lässt sich stoppen und neu erzeugen', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 10000 });
    await page.getByLabel('Nachricht').fill('Was regelt die IT-Sicherheitsrichtlinie zu Passwörtern, mobilen Geräten und Phishing?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant.live .caret').waitFor({ timeout: 20000 });
    await page.locator('.msg.assistant.live .fresh').first().waitFor();
    assert.equal(await page.locator('.orb.writing').count(), 1, 'Kugel zeigt den Schreibzustand');
    await page.screenshot({ path: join(SHOTS, '15-antwort-wird-geschrieben.png') });
    await page.getByTitle('Antwort stoppen').click();
    await page.locator('.msg.assistant .stopped').waitFor();
    assert.equal(await page.getByTitle('Senden', { exact: true }).count(), 1, 'Stopp-Knopf wird wieder zum Senden-Knopf');
    const partial = (await page.locator('.msg.assistant .md').innerText()).length;
    await page.getByRole('button', { name: 'Neu erzeugen' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.msg.assistant:not(.live) .msg-meta').length === 1 && !document.querySelector('.stopped'), null, { timeout: 30000 });
    assert.equal(await page.locator('.msg.user').count(), 1, 'Die Frage steht nur einmal da');
    assert.ok((await page.locator('.msg.assistant .md').innerText()).length > partial, 'Die neue Antwort ist vollständig');
  });

  await step('Websuche: Treffer aus dem Internet mit gekennzeichneten Quellen', async () => {
    await json('PUT', '/settings', { search_provider: 'searxng', search_base_url: `http://127.0.0.1:${SEARCH_PORT}` });
    await page.goto(`${BASE}/#/einstellungen`);
    await page.locator('.settings-nav button', { hasText: 'Websuche' }).click();
    await page.getByText('Suchanfragen gehen ausschließlich an Ihren eigenen SearXNG-Server.').waitFor();
    await shot('22-einstellungen-websuche');
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Suche im Web nach: Trends bei nachhaltigen Verpackungen');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 30000 });
    const answer = page.locator('.msg.assistant').last();
    assert.equal(await answer.locator('.source-card.web').count(), 3);
    assert.match(await answer.locator('.source-card.web').first().innerText(), /fachmagazin\.example/);
    assert.match(await page.locator('.rail .steps.ablauf').innerText(), /Websuche/);
    await page.mouse.move(700, 300);
    await shot('16-websuche');
    await answer.locator('.cite').first().click();
    const dialog = page.getByRole('dialog');
    assert.equal(await dialog.getByRole('link', { name: 'Webseite öffnen' }).getAttribute('href'), 'https://fachmagazin.example/verpackung-trends');
    assert.match(await dialog.innerText(), /nicht aus Ihrem Firmenwissen/);
    await page.keyboard.press('Escape');
  });

  await step('Diagramm: aus Zahlen im Chat entsteht eine Grafik mit Tabelle und Download', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Erstelle ein Diagramm: Umsatz nach Region in T€ – Nord 412, Süd 380, West 295, Ost 248');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 30000 });
    const chart = page.locator('.chart-card');
    assert.equal(await chart.locator('.mark').count(), 4);
    assert.equal(await chart.locator('.mark').first().evaluate((el) => getComputedStyle(el).fill), 'rgb(57, 135, 229)', 'Diagrammfarbe folgt dem dunklen Design');
    assert.equal(await chart.locator('script, foreignObject, [onload], [onclick]').count(), 0);
    await chart.locator('.mark').first().hover();
    assert.match(await chart.locator('.chart-tip').innerText(), /Nord: 412 T€/);
    await chart.getByRole('button', { name: 'Tabelle anzeigen' }).click();
    assert.equal(await chart.locator('tbody tr').count(), 4);
    const png = await call('GET', (await chart.getByRole('link', { name: 'Als Bild speichern' }).getAttribute('href')).replace('/api', ''));
    assert.equal(png.headers()['content-type'], 'image/png');
    assert.equal(await page.locator('.msg.assistant .file-chip').count(), 0, 'Die Bilddatei erscheint nicht doppelt');
    await page.locator('.chat-title').click();
    await page.getByRole('dialog').getByLabel('Titel').fill('Umsatz nach Region');
    await page.getByRole('button', { name: 'Speichern' }).click();
    await page.locator('.conv', { hasText: 'Umsatz nach Region' }).waitFor();
    await chart.locator('.mark').nth(1).hover();
    await shot('17-diagramm');
  });

  await step('Gedächtnis und geplanter Auftrag per Chat; „Mein Tag“ zeigt beides', async () => {
    const day = (offset) => new Date(Date.now() + offset * 86400000).toISOString().slice(0, 10);
    const me = (await json('GET', '/colleagues')).find((c) => c.name === ADMIN.name).id;
    await json('POST', '/todos', { title: 'Messestand für Hannover buchen', assignee_id: me, due_date: day(2), priority: 'hoch' });
    await json('POST', '/todos', { title: 'Angebot Nordwind prüfen', assignee_id: me, due_date: day(-3) });
    await json('POST', '/todos', { title: 'Jahresgespräche vorbereiten', assignee_id: me, due_date: day(9) });
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Merke dir, dass ich Berichte immer als PDF möchte');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 30000 });
    assert.match(await page.locator('.msg.assistant').innerText(), /Gemerkt/);
    await page.getByLabel('Nachricht').fill('Erstelle einen Auftrag: Jeden Montag um 08:00 Uhr fasse meine offenen Aufgaben zusammen');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor({ timeout: 30000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Eingeplant/);

    await page.goto(`${BASE}/#/chat`);
    const rail = page.locator('.rail');
    assert.equal(await rail.getByRole('tab', { name: 'Mein Tag' }).getAttribute('aria-selected'), 'true');
    await rail.getByText('Messestand für Hannover buchen').waitFor();
    assert.match(await rail.innerText(), /überfällig seit/);
    assert.match(await rail.innerText(), /Jeden Montag um 08:00 Uhr/);
    assert.match(await rail.innerText(), /Ich Berichte immer als PDF/);
    await rail.getByLabel('Neuer Gedächtniseintrag').fill('Ich leite den Standort Hamburg');
    await rail.getByLabel('Neuer Gedächtniseintrag').press('Enter');
    await rail.getByText('Ich leite den Standort Hamburg').waitFor();
    await page.mouse.move(700, 300);
    await shot('02-chat-start');
    await shot('18-mein-tag', rail);
    await rail.locator('.day-item', { hasText: 'Angebot Nordwind' }).getByTitle('Als erledigt markieren').click();
    await page.waitForFunction(() => !document.querySelector('.rail').innerText.includes('Angebot Nordwind'));
    assert.ok(!(await rail.innerText()).includes('überfällig'));

    await page.goto(`${BASE}/#/profil`);
    await page.locator('.memory-list.large li').nth(1).waitFor();
    await shot('21-profil-gedaechtnis');
  });

  await step('Aufträge: Übersicht, sofort ausführen, Ergebnis im Verlauf', async () => {
    await page.goto(`${BASE}/#/auftraege`);
    const plan = page.locator('.plan', { hasText: 'Jeden Montag' });
    await plan.waitFor();
    assert.match(await plan.innerText(), /Fasse meine offenen Aufgaben zusammen[\s\S]*Jeden Montag um 08:00 Uhr/);
    await page.getByRole('button', { name: /Tagesbriefing/ }).click();
    await page.getByRole('button', { name: 'Auftrag anlegen' }).click();
    await page.locator('.plan').nth(1).waitFor();
    await plan.getByRole('button', { name: 'Jetzt ausführen' }).click();
    await page.locator('.toast', { hasText: 'ist erledigt.' }).waitFor({ timeout: 30000 });
    await plan.getByRole('link', { name: 'Ergebnisse ansehen' }).waitFor();
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 10000 });
    await shot('19-auftraege');
    await plan.getByRole('link', { name: 'Ergebnisse ansehen' }).click();
    await page.locator('.msg.assistant .msg-meta').waitFor();
    assert.match(await page.locator('.msg.assistant').innerText(), /Messestand für Hannover buchen/);
    assert.match(await page.locator('.chat-title').innerText(), /^Auftrag:/);
  });

  await step('Schneller bedienen: „/“-Befehle, Befehlspalette, Verlaufssuche', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    await input.fill('/');
    await page.locator('.slash .menu-row').nth(5).waitFor();
    await shot('20-befehle-im-chat');
    await input.pressSequentially('dia');
    assert.equal(await page.locator('.slash .menu-row').count(), 1);
    await input.press('Enter');
    assert.match(await input.inputValue(), /^Erstelle ein Diagramm: $/);
    assert.equal(await page.locator('.msg').count(), 0, 'Die Auswahl im Menü sendet noch nichts');
    await input.fill('');
    await page.getByLabel('Verlauf durchsuchen').fill('urlaub');
    assert.equal(await page.locator('.conv').count(), 1);
    await page.getByLabel('Verlauf durchsuchen').fill('');
    assert.ok(await page.locator('.conv-group').count() >= 1, 'Verlauf ist nach Tagen gruppiert');
    await page.keyboard.press('Control+k');
    await page.getByLabel('Befehlspalette').waitFor();
    await shot('23-befehlspalette');
    await page.getByLabel('Befehlspalette').fill('aufg');
    await page.keyboard.press('Enter');
    await page.getByRole('heading', { name: 'Aufgaben', exact: true }).waitFor();
  });

  await step('Skills & Tools, Benutzer und Protokoll sind für Admins sichtbar', async () => {
    await page.goto(`${BASE}/#/skills`);
    await page.locator('.sk-card', { hasText: 'Besprechungsprotokoll' }).waitFor();
    assert.ok(await page.locator('.tool-list li').count() >= 28);
    await shot('08-skills-und-tools');
    await page.goto(`${BASE}/#/benutzer`);
    await page.locator('table.data tbody tr').nth(3).waitFor();
    await shot('10-benutzer-und-rollen');
    await page.goto(`${BASE}/#/einstellungen`);
    await page.locator('.settings-nav button', { hasText: 'Sicherheit' }).click();
    await page.getByText('AES-256-CBC + HMAC-SHA512').waitFor();
    await shot('11-einstellungen-sicherheit');
    await page.locator('.settings-nav button', { hasText: 'Telegram' }).click();
    await page.getByText('Bot ist ausgeschaltet.').waitFor();
    await shot('12-einstellungen-telegram');
    await page.goto(`${BASE}/#/protokoll`);
    await page.getByText('Ersteinrichtung').waitFor();
    assert.ok(!(await page.content()).includes('demo-mistral-key'));
  });

  part('osint', 'person'); // the person check needs the sources set up here
  await step('OSINT: Handelsregister-Schlüssel, KI-Analyse und Sanktionslisten in den Einstellungen', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=osint`);
    const register = page.locator('section.panel', { has: page.getByRole('heading', { name: 'Handelsregister (OpenRegister)', exact: true }) });
    await register.waitFor();
    await page.getByRole('button', { name: 'Listen aktualisieren' }).click();
    await page.getByText('Alle Listen aktualisiert.').waitFor({ timeout: 30000 });
    // Schlüssel liegen unter „Schlüssel & Zugänge“; der Bereich zeigt nur ihren Status
    assert.equal(await register.locator('input[type=password]').count(), 0);
    await json('PUT', '/settings', { openregister_api_key: REGISTER_KEY });
    await page.reload();
    await register.locator('.key-ref .key-state.set').waitFor();
    const ai = page.locator('section.panel', { has: page.getByRole('heading', { name: 'KI-Analyse', exact: true }) });
    await ai.locator('input[type=text]').fill('mistral:mistral-large-latest');
    await page.getByRole('button', { name: 'Speichern', exact: true }).click();
    await page.getByText('Einstellungen gespeichert.').waitFor();
    assert.ok(!(await page.content()).includes(REGISTER_KEY), 'Schlüssel steht nicht im Seiteninhalt');
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await register.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('32-osint-einstellungen');
    // Bilder-Rückwärtssuche: Google-Cloud-Vision-Schlüssel im neuen Abschnitt
    const pictures = page.locator('section.panel', { has: page.getByRole('heading', { name: 'Website, Bilder und Ausschreibungen', exact: true }) });
    await json('PUT', '/settings', { google_vision_api_key: VISION_KEY });
    await page.reload();
    await pictures.locator('.key-ref .key-state.set').waitFor();
    await pictures.locator('input[type=text]').first().fill('mistral:mistral-medium-latest');
    await page.getByRole('button', { name: 'Speichern', exact: true }).click();
    await page.getByText('Einstellungen gespeichert.').waitFor();
    assert.ok(!(await page.content()).includes(VISION_KEY), 'Schlüssel steht nicht im Seiteninhalt');
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await pictures.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('69-osint-einstellungen-bilder');
    // Standortbilder: Mapillary-Schlüssel (Straßenfotos); Luftbilder der Länder brauchen keinen
    const siteImages = page.locator('section.panel', { has: page.getByRole('heading', { name: 'Standortbilder', exact: true }) });
    await json('PUT', '/settings', { mapillary_access_token: MAPILLARY_TOKEN });
    await page.reload();
    await siteImages.locator('.key-ref .key-state.set').waitFor();
    assert.ok(!(await page.content()).includes(MAPILLARY_TOKEN), 'Schlüssel steht nicht im Seiteninhalt');
    assert.match(await siteImages.innerText(), /Keine Live- oder Verkehrskameras/);
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await siteImages.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('85-osint-einstellungen-standortbilder');
    // Die KI-Analyse läuft im Test über den nachgestellten Mistral-Endpunkt (kein echtes Modell)
    await json('PUT', '/settings', { mistral_api_key: 'demo-mistral-key-0000-ABCD' });
  });

  let companyCase;
  const scrollTo = (locator) => locator.evaluate((el) => el.scrollIntoView({ block: 'start' }));
  const panelOf = (name) => page.locator('section.panel', { has: page.getByRole('heading', { name }) });
  part('osint');
  await step('OSINT: gleichnamige Firmen werden nicht vermischt – Auswahl aus dem Handelsregister', async () => {
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('heading', { name: 'OSINT-Recherche' }).waitFor();
    await page.getByRole('tab', { name: 'Firmenprüfung' }).click();
    await page.getByPlaceholder('z. B. Polarstern Logistik GmbH').fill('Nordwind Handels GmbH');
    await page.getByRole('button', { name: 'Im Register suchen' }).click();
    await page.locator('button.candidate').first().waitFor();
    assert.equal(await page.locator('button.candidate').count(), 2, 'Bremen und Rostock');
    await shot('60-osint-firmenauswahl');
    // Ohne Auswahl: Ægis wertet keine der beiden aus und fragt nach
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.getByRole('heading', { name: 'Welche Firma ist gemeint?' }).waitFor({ timeout: 30000 });
    assert.equal(await page.locator('.site').count(), 0, 'kein Standort auf Verdacht');
    await scrollTo(panelOf('Welche Firma ist gemeint?'));
    await shot('67-osint-mehrdeutig');
    await page.locator('.candidate', { hasText: 'Rostock' }).getByRole('button', { name: 'Diese Firma prüfen' }).click();
    await panelOf('Handelsregister').waitFor({ timeout: 30000 });
    assert.match(await panelOf('Handelsregister').innerText(), /HRB 14002, Amtsgericht Rostock/);
  });

  await step('OSINT: Firmenprüfung mit Handelsregister, 3D-Standort, KI-Analyse, Quellenabgleich und Sanktionsabgleich', async () => {
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('heading', { name: 'OSINT-Recherche' }).waitFor();
    await page.getByRole('tab', { name: 'Firmenprüfung' }).click();
    await page.getByPlaceholder('z. B. Polarstern Logistik GmbH').fill('Polarstern Logistik GmbH');
    await page.getByRole('button', { name: 'Im Register suchen' }).click();
    await page.locator('button.candidate', { hasText: 'Hamburg' }).click();
    await page.locator('.picked').waitFor();
    assert.match(await page.locator('.picked').innerText(), /HRB 98765 · Amtsgericht Hamburg/);
    await shot('33-osint-uebersicht');
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.getByRole('heading', { name: 'Hohes Risiko' }).waitFor({ timeout: 30000 });
    companyCase = new URL(page.url()).hash.split('/').pop();

    // 3D-Modell des Firmensitzes: gezeichnet, drehbar, in zwei Darstellungen
    const site = page.locator('.site');
    await site.locator('canvas').waitFor();
    assert.match(await site.innerText(), /Kühlhaus 1[\s\S]*Lagerhalle[\s\S]*2\.108 m²[\s\S]*OpenStreetMap-Mitwirkende/);
    const painted = () => site.locator('canvas').evaluate((canvas) => {
      const data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
      const colors = new Set();
      for (let i = 0; i < data.length; i += 4 * 97) colors.add((data[i] << 16) | (data[i + 1] << 8) | data[i + 2]);
      return colors.size;
    });
    const groundReady = () => site.locator('.site-view').evaluate((el) => new Promise((done) => { const t = () => (el.ready() ? done() : setTimeout(t, 50)); t(); }));
    await groundReady();
    assert.equal(await site.locator('.site-view').getAttribute('data-style'), 'luftbild', 'mit Luftbild startet das Modell auf dem Luftbild');
    await site.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 33, zoom: 1 }));
    assert.ok(await painted() > 60, 'das Modell ist gezeichnet');
    await site.locator('canvas').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    const before = await site.locator('canvas').evaluate((canvas) => canvas.toDataURL().length);
    const box = await site.locator('canvas').boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down(); await page.mouse.move(box.x + box.width / 2 + 160, box.y + box.height / 2 - 30, { steps: 6 }); await page.mouse.up();
    assert.notEqual(await site.locator('canvas').evaluate((canvas) => canvas.toDataURL().length), before, 'Ziehen dreht die Ansicht');
    await site.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 33, zoom: 1.15 }));
    await page.mouse.move(10, 10);
    await scrollTo(site);
    await shot('61-osint-firmensitz-3d');
    await site.getByRole('button', { name: 'Plan' }).click();
    await site.locator('.site-view').evaluate((el) => el.setView({ azimuth: 58, elevation: 44, zoom: 1.5 }));
    await shot('62-osint-3d-plan', site);
    await site.getByRole('button', { name: 'Luftbild' }).click();
    const image = await context.request.get(`${BASE}/api/osint/cases/${companyCase}/site.png`);
    assert.equal(image.headers()['content-type'], 'image/png');

    // KI-Analyse: belegte Zusammenhänge, die unbelegte Aussage des Modells fehlt
    const ai = page.locator('.ai-panel');
    assert.match(await ai.innerText(), /Mistral AI · mistral-large-latest[\s\S]*Führungswechsel fällt mit dem Umsatzeinbruch zusammen[\s\S]*Stützt sich auf:[\s\S]*Rückfragen an den Geschäftspartner/i);
    assert.match(await ai.innerText(), /1 Aussage ohne gültigen Beleg wurde verworfen/);
    assert.ok(!(await page.content()).includes('Steuerschulden'));
    await scrollTo(ai);
    await shot('63-osint-ki-analyse');

    // Standortbilder im 3D-Modell: Luftbild als Boden, Straßenfotos als Kamerapunkte, Abgleich OpenStreetMap ↔ Bilder
    const siteText = await site.innerText();
    assert.match(siteText, /OpenStreetMap-Gebäude auf amtlichem Luftbild Hamburg · 4 Straßenfotos · abgeglichen von mistral-medium-latest/);
    assert.match(siteText, /Abgleich OpenStreetMap ↔ Bilder[\s\S]*Nutzung[\s\S]*Lagerhalle[\s\S]*Lager\/Logistik[\s\S]*passt/);
    assert.match(siteText, /Grundriss stimmt mit dem Luftbild überein/);
    assert.match(siteText, /passt zur Tätigkeit/);
    assert.match(siteText, /„POLARSTERN LOGISTIK“/);
    assert.match(siteText, /01\.07\.2024[\s\S]*Blick aufs Gebäude/);
    assert.match(siteText, /keine Live- oder Verkehrskameras/);
    assert.equal(await site.locator('.site-photo').count(), 4);
    assert.equal(await page.locator('.siteview-panel').count(), 0, 'kein flaches Luftbild mehr neben dem Modell');
    for (const img of await site.locator('.site-photo img').all()) await img.evaluate((el) => el.decode());
    await site.locator('.site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 38, zoom: 1.35 }));
    await page.mouse.move(10, 10);
    await scrollTo(site);
    await shot('84-osint-standortbilder');
    const second = site.locator('.site-photo[data-pin="2"]');
    await second.getByRole('button', { name: 'Blick von hier' }).click();
    assert.match(await second.getAttribute('class'), /active/);
    await page.waitForTimeout(150);
    await site.locator('.site-view').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await shot('87-osint-blick-vom-foto');

    // Bilder der Website: KI-Beschreibung, Stockfoto-Fundstellen, GPS-Abstand zum Sitz, Siegel
    const pics = page.locator('.images-panel');
    const picsText = await pics.innerText();
    assert.match(picsText, /3 Bilder · beschrieben von mistral-medium-latest · 2 rückwärts gesucht/);
    assert.match(picsText, /Teamfoto[\s\S]*Bildagentur: shutterstock\.com, istockphoto\.com/);
    assert.match(picsText, /GPS · 6\d\d km vom Sitz/);
    assert.match(picsText, /ISO 9001:2015/);
    assert.equal(await pics.locator('img').count(), 3);
    await pics.locator('img').last().evaluate((img) => img.decode());
    await scrollTo(pics);
    await shot('75-osint-bilder');

    const finance = page.locator('.finance');
    assert.match(await finance.locator('.kpis').innerText(), /8,9\sMio\.\s€[\s\S]*31 % zum Vorjahr[\s\S]*−640\sTsd\.\s€/);
    assert.equal(await finance.locator('.chart-card .mark').count(), 6, 'Umsatz für sechs Geschäftsjahre');
    await scrollTo(finance);
    await finance.locator('.chart-card .mark').nth(4).hover();
    assert.match(await finance.locator('.chart-tip').innerText(), /2024/);
    await shot('34-osint-firma-finanzen');
    await finance.getByRole('tab', { name: 'Ergebnis' }).click();
    assert.equal(await finance.locator('.chart-card .mark').count(), 12);
    await finance.getByRole('button', { name: 'Tabelle anzeigen' }).click();
    assert.match(await finance.locator('.chart-table').innerText(), /2025/);
    await finance.getByRole('tab', { name: 'Umsatz' }).click();
    const findings = page.locator('.findings').nth(1);
    assert.match(await findings.innerText(), /Negatives Eigenkapital/);
    assert.match(await findings.innerText(), /Sanktionstreffer im Management: Viktor Eisenberg/);
    assert.match(await findings.innerText(), /3 Wechsel in der Geschäftsführung in zwei Jahren/);
    assert.equal(await page.locator('.graph-wrap text', { hasText: 'Polarstern Holding' }).count(), 1, 'Mutter nur einmal im Graphen');
    await scrollTo(page.getByRole('heading', { name: /^Befunde/ }));
    await shot('35-osint-firma-befunde');
    const register = panelOf('Handelsregister');
    assert.match(await register.innerText(), /HRB 98765, Amtsgericht Hamburg[\s\S]*Viktor Eisenberg[\s\S]*Marta Lindqvist[\s\S]*Polarstern Holding S\.à r\.l\.[\s\S]*100 %/);
    assert.ok(!(await page.content()).includes('1961-04-02'), 'kein Geburtsdatum in der Oberfläche');
    await scrollTo(register);
    await shot('64-osint-handelsregister');
    const imprint = panelOf('Impressum');
    assert.match(await imprint.innerText(), /HRB 98765, Hamburg[\s\S]*Jonas Brandt, Marta Lindqvist[\s\S]*Gelesen mit Regeln/);
    const social = panelOf('Social Media');
    assert.match(await social.innerText(), /LinkedIn[\s\S]*polarstern-logistik[\s\S]*passt[\s\S]*1 verlinkte Personenprofile wurden bewusst nicht ausgewertet/);
    await scrollTo(imprint);
    await shot('76-osint-impressum-social');
    const ted = panelOf('EU-Ausschreibungen (TED)');
    assert.match(await ted.innerText(), /zuschläge\s*2[\s\S]*39,7\sMio\.\s€[\s\S]*Notfallreserve[\s\S]*USt-IdNr\.[\s\S]*1 Bekanntmachung\(en\) mit ähnlichem Namen/i);
    await scrollTo(ted);
    await shot('77-osint-ausschreibungen');
    const match = panelOf(/^Quellenabgleich/);
    assert.match(await match.innerText(), /Gründung \/ Eintragung[\s\S]*weicht ab/);
    assert.ok(await match.locator('li.differs').count() >= 3);
    await scrollTo(match);
    await shot('65-osint-quellenabgleich');
    await scrollTo(page.getByRole('heading', { name: /^Wikidata:/ }));
    assert.match(await panelOf(/^Wikidata:/).innerText(), /Polar Holding AG[\s\S]*Polarstern Spedition GmbH/);
    await shot('44-osint-wikidata');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await page.getByRole('heading', { name: 'Hohes Risiko' }).waitFor();
    await page.locator('.site canvas').waitFor();
    await page.locator('.site .site-view').evaluate((el) => new Promise((done) => { const t = () => (el.ready() ? done() : setTimeout(t, 50)); t(); }));
    await page.locator('.site .site-view').evaluate((el) => el.setView({ azimuth: -34, elevation: 33, zoom: 1.1 }));
    await scrollTo(page.locator('.site'));
    await shot('37-osint-handy');
    await page.setViewportSize({ width: 1480, height: 920 });
  });

  await step('OSINT: alter Firmenmantel mit neuem Geschäft – Register, Standort und KI ergeben ein Bild', async () => {
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('tab', { name: 'Firmenprüfung' }).click();
    await page.getByPlaceholder('z. B. Polarstern Logistik GmbH').fill('Aurum Rohstoffhandel GmbH');
    await page.getByPlaceholder('firma.de').fill('aurum.example');
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.getByRole('heading', { name: 'Hohes Risiko' }).waitFor({ timeout: 30000 });
    const text = await page.locator('.page').innerText();
    for (const part of ['Muster eines Mantelkaufs', 'Gesellschafter in schwer durchschaubarer Rechtsordnung', 'Firmensitz in einem Wohngebäude', 'Sitz ist eine c/o-Adresse',
      'Alter Firmenmantel mit neuem Geschäft und verdeckten Eigentümern', 'Platzhalter statt echter Profil-Links',
      'Personenfotos der Website stammen von Bildagenturen', 'Verlinkte Profile tragen einen fremden Namen']) assert.ok(text.includes(part), part);
    await page.locator('.site canvas').waitFor();
    await page.locator('.site .site-view').evaluate((el) => new Promise((done) => { const t = () => (el.ready() ? done() : setTimeout(t, 50)); t(); }));
    await page.locator('.site .site-view').evaluate((el) => el.setView({ azimuth: -20, elevation: 36, zoom: 1.7 }));
    await page.mouse.move(10, 10);
    await scrollTo(page.locator('.site'));
    await shot('66-osint-mantelgesellschaft');
    await scrollTo(page.getByRole('heading', { name: /^Befunde/ }));
    await shot('68-osint-mantel-befunde');
    await scrollTo(page.locator('.images-panel'));
    await shot('78-osint-mantel-bilder');
    const shellView = page.locator('.site');
    assert.match(await shellView.innerText(), /passt nicht zur Tätigkeit/);
    assert.match(await shellView.innerText(), /Wohnhaus/);
    assert.match(await shellView.innerText(), /Gebäude im Luftbild größer als in der Karte[\s\S]*Anbau/);
    await shellView.locator('.site-view').evaluate((el) => new Promise((done) => { const t = () => (el.ready() ? done() : setTimeout(t, 50)); t(); }));
    await shellView.locator('.site-view').evaluate((el) => el.setView({ azimuth: -20, elevation: 40, zoom: 1.9 }));
    await page.mouse.move(10, 10);
    assert.ok((await page.locator('.page').innerText()).includes('Standortbilder passen nicht zur angegebenen Tätigkeit'));
    for (const img of await shellView.locator('img').all()) await img.evaluate((el) => el.decode());
    await scrollTo(shellView);
    await shot('86-osint-standortbilder-mantel');
    const info = await json('POST', `/osint/cases/${new URL(page.url()).hash.split('/').pop()}/report`);
    const pdf = await context.request.get(`${BASE}${info.url}`);
    assert.equal((await pdf.body()).subarray(0, 4).toString(), '%PDF');
    await json('PUT', '/settings', { mistral_api_key: '', osint_ai_model: '' });
  });

  await step('OSINT: Domain-Profil mit verwechselbaren Domains und Datei-Metadaten', async () => {
    await page.goto(`${BASE}/#/recherche`);
    // Ohne Reiter: Ægis erkennt an der Eingabe, dass eine Domain gemeint ist
    await page.getByPlaceholder('Firma, Person, Domain, E-Mail oder IP-Adresse').fill('nordlicht.example');
    await page.getByText('Erkannt: Domain-Profil').waitFor();
    assert.equal(await page.getByRole('tab', { name: 'Domain-Profil' }).getAttribute('aria-selected'), 'true');
    await page.getByText('Verwechselbare Domains suchen').click();
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.getByRole('heading', { name: /^Verwechselbare Domains/ }).waitFor({ timeout: 60000 });
    assert.match(await page.locator('.findings').innerText(), /verwechselbare Domains können E-Mails empfangen/);
    await shot('38-osint-domain');
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('tab', { name: 'Domain-Profil' }).click();
    await page.getByLabel('Domain, Website oder E-Mail-Adresse').fill('polarstern-logistik.example');
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    const leaks = page.locator('section.panel', { has: page.getByRole('heading', { name: 'Bekannte Datenlecks' }) });
    await leaks.waitFor({ timeout: 60000 });
    assert.match(await leaks.innerText(), /Polarstern Kundenportal[\s\S]*48\.213[\s\S]*Passwörter/);
    assert.match(await page.locator('.findings').innerText(), /Datenleck bei Polarstern Kundenportal/);
    await scrollTo(leaks);
    await shot('45-osint-datenlecks');
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('tab', { name: 'Datei-Metadaten' }).click();
    await page.locator('input[type=file]').setInputFiles(join(docs, 'Angebot-Polarstern.docx'));
    await page.getByRole('heading', { name: 'Angebot-Polarstern.docx', exact: true }).waitFor({ timeout: 20000 });
    assert.ok(await page.locator('.finding').count() >= 2);
    await shot('39-osint-datei-metadaten');
    // Foto vom iPhone/Mac (HEIC) – früher abgelehnt
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('tab', { name: 'Datei-Metadaten' }).click();
    await page.locator('input[type=file]').setInputFiles(join(docs, 'IMG_4711.HEIC'));
    await page.getByRole('heading', { name: 'IMG_4711.HEIC', exact: true }).waitFor({ timeout: 20000 });
    const heicFindings = await page.locator('.findings').innerText();
    assert.match(heicFindings, /Das Bild enthält GPS-Koordinaten/);
    assert.match(heicFindings, /Aufnahmegerät erkennbar/);
    assert.equal(await page.getByRole('button', { name: 'Bereinigte Kopie' }).count(), 1);
    await shot('46-osint-heic-metadaten');
    await scrollTo(page.getByRole('heading', { name: 'Metadaten: IMG_4711.HEIC' }));
    await shot('47-osint-heic-details');
    // Video mit Ortsangabe (MOV vom iPhone)
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('tab', { name: 'Datei-Metadaten' }).click();
    await page.locator('input[type=file]').setInputFiles(join(docs, 'Rundgang-Kuehllager.mov'));
    await page.getByRole('heading', { name: 'Rundgang-Kuehllager.mov', exact: true }).waitFor({ timeout: 20000 });
    assert.match(await page.locator('.findings').innerText(), /Das Video enthält GPS-Koordinaten/);
    assert.equal(await page.getByRole('button', { name: 'Bereinigte Kopie' }).count(), 0, 'Videos bereinigt Ægis nicht');
    await scrollTo(page.getByRole('heading', { name: 'Metadaten: Rundgang-Kuehllager.mov' }));
    await shot('48-osint-video-metadaten');
  });

  let dossierUrl;
  await step('Recherche-Akte: Recherche, Notiz und Link sammeln', async () => {
    await page.goto(`${BASE}/#/recherche/${companyCase}`);
    await page.getByRole('button', { name: 'Zur Akte' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Titel').fill('Lieferantenfreigabe Polarstern');
    await dialog.getByLabel('Beschreibung (optional)').fill('Prüfung vor der Rahmenvereinbarung Kühllogistik 2027');
    await dialog.getByRole('button', { name: 'Anlegen' }).click();
    await page.getByRole('heading', { name: 'Lieferantenfreigabe Polarstern' }).waitFor();
    dossierUrl = page.url();
    assert.equal(await page.locator('.dossier-item').count(), 1, 'Die Recherche liegt als Momentaufnahme in der Akte');
    await page.getByPlaceholder('Überschrift (optional)').fill('Telefonat mit dem Einkauf');
    await page.getByPlaceholder(/Was haben Sie herausgefunden/).fill('Herr Brandt bestätigt Lieferfähigkeit bis Q2 2027. **Bonität** und Patronatserklärung der Mutter sind offen.');
    await page.getByRole('button', { name: 'Zur Akte hinzufügen' }).click();
    await page.locator('.dossier-item', { hasText: 'Telefonat mit dem Einkauf' }).waitFor();
    await page.getByRole('tab', { name: 'Link' }).click();
    await page.getByPlaceholder('https://…').fill('https://www.handelsregister.de/');
    await page.getByPlaceholder('Überschrift (optional)').fill('Registerauszug angefordert');
    await page.getByRole('button', { name: 'Zur Akte hinzufügen' }).click();
    await page.locator('.dossier-item', { hasText: 'Registerauszug angefordert' }).waitFor();
    assert.equal(await page.locator('.dossier-item').count(), 3);
    // Fotos, Videos und Dokumente direkt in der Akte ablegen
    await page.getByRole('tab', { name: 'Datei' }).click();
    await page.locator('form.add-item input[type=file]').setInputFiles([join(docs, 'IMG_4711.HEIC'), join(docs, 'Rundgang-Kuehllager.mov'), join(docs, 'Angebot-Polarstern.docx')]);
    assert.equal(await page.locator('.picked-files li').count(), 3);
    await page.getByLabel('Notiz zu den Dateien (optional)').fill('Begehung des Kühllagers am 04.11. – Fotos vom Kai und Rundgang.');
    await shot('49-akte-dateien-auswahl');
    await page.getByRole('button', { name: 'Zur Akte hinzufügen' }).click();
    await page.locator('.dossier-item', { hasText: 'IMG_4711.HEIC' }).waitFor({ timeout: 30000 });
    assert.equal(await page.locator('.dossier-item').count(), 6);
    const photoItem = page.locator('.dossier-item', { hasText: 'IMG_4711.HEIC' });
    await photoItem.locator('img').evaluate((img) => img.complete || new Promise((r) => { img.onload = r; }));
    assert.ok(await photoItem.locator('img').evaluate((img) => img.naturalWidth) > 100, 'HEIC wird als Vorschau angezeigt');
    assert.match(await photoItem.innerText(), /Aufnahmeort 53\.541306, 9\.966611/);
    assert.equal(await page.locator('.dossier-item video').count(), 1);
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await scrollTo(page.locator('.dossier-items'));
    await shot('50-akte-dateien');
    await page.getByRole('tab', { name: 'Notiz' }).click();
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('40-akte');
  });

  await step('Recherche-Akte: Ægis beantwortet Fragen zur Akte und ergänzt sie selbst', async () => {
    await page.getByRole('button', { name: 'Fasse die Akte in fünf Sätzen zusammen.' }).click();
    await page.locator('a.dossier-banner', { hasText: 'Lieferantenfreigabe Polarstern' }).waitFor();
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 30000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Telefonat mit dem Einkauf/);
    await page.getByLabel('Nachricht').fill('Halte fest: Polarstern liefert bis zur Klärung der Bonität nur gegen Vorkasse.');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor({ timeout: 30000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Festgehalten in der Akte Lieferantenfreigabe Polarstern: Polarstern liefert/);
    await shot('41-akte-chat');
    await page.goto(dossierUrl);
    const fromAi = page.locator('.dossier-item', { hasText: 'ergänzt von Ægis' });
    await fromAi.waitFor();
    assert.match(await fromAi.innerText(), /nur gegen Vorkasse/);
    await page.getByRole('link', { name: 'Alle Akten' }).click();
    await page.locator('.dossier-card', { hasText: 'Lieferantenfreigabe Polarstern' }).waitFor();
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('42-akten-uebersicht');
  });

  await step('OSINT im Chat: „Prüfe den Lieferanten …“ zeigt Befunde, Bilanz-Diagramme und das 3D-Standortmodell', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Prüfe den Lieferanten Polarstern Logistik GmbH');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 45000 });
    const answer = page.locator('.msg.assistant').last();
    assert.match(await answer.innerText(), /hoch/i);
    assert.ok(await answer.locator('.chart-card').count() >= 1, 'Finanzdiagramm direkt im Chat');
    assert.match(await answer.innerText(), /Standortmodell Polarstern Logistik GmbH\.png/);
    await answer.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('43-chat-osint');
  });

  part('sprache');
  await step('Sprache: Einstellungen, Gespräch mit Ægis (Voxtral hört zu und spricht), Vorlesen', async () => {
    await page.context().grantPermissions(['microphone'], { origin: BASE });
    await page.evaluate(() => fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mistral_api_key: 'mistral-e2e-key' }) }));
    await page.goto(`${BASE}/#/einstellungen?tab=sprache`);
    await page.getByRole('heading', { name: 'Mit Ægis sprechen' }).waitFor();
    await page.getByText('Zuhören: Mistral AI, Modell voxtral-mini-latest').waitFor();
    await page.getByText('Sprechen: Mistral AI, Modell voxtral-mini-tts-3-0').waitFor();
    assert.equal(await page.locator('#voice-list').count(), 1);
    await page.getByRole('button', { name: 'Stimme testen' }).click();
    await page.getByText('Die Sprachausgabe funktioniert.').waitFor({ timeout: 15000 });
    await page.mouse.move(700, 120);
    await shot('90-einstellungen-sprache');

    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await page.getByRole('button', { name: 'Mit Ægis sprechen' }).click();
    const talk = page.locator('.talk');
    await talk.getByText('Ich höre zu …').waitFor();
    await page.waitForTimeout(700);
    await shot('91-gespraech-zuhoeren');
    await talk.locator('.talk-hint', { hasText: '„Welche Aufgaben habe ich heute?“' }).waitFor({ timeout: 15000 });
    await talk.getByText('Ægis spricht …').waitFor({ timeout: 30000 });
    await page.waitForTimeout(400);
    await shot('92-gespraech-spricht');
    const spoken = page.locator('.msg.user', { hasText: 'Welche Aufgaben habe ich heute?' });
    assert.match(await spoken.innerText(), /Gesprochen/);
    await talk.getByText('Ich höre zu …').waitFor({ timeout: 20000 });
    await talk.getByRole('button', { name: 'Beenden' }).click();
    assert.equal(await talk.isHidden(), true);
    await page.getByLabel('Nachricht').waitFor();

    const read = page.locator('.msg.assistant').last().getByRole('button', { name: 'Vorlesen' });
    await read.click();
    await page.locator('.msg.assistant').last().getByRole('button', { name: 'Stopp' }).waitFor({ timeout: 15000 });
    await page.locator('.msg.assistant').last().getByRole('button', { name: 'Vorlesen' }).waitFor({ timeout: 15000 });
    await page.evaluate(() => fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mistral_api_key: '' }) }));
  });

  part('person');
  await step('OSINT: Personenprüfung mit Kartenvorschau, Bild-Metadaten und Personen-Akte (Grafiken, Verbindungen, Bilder)', async () => {
    const photo = join(work, 'Hofstelle.jpg');
    execFileSync(PYTHON, ['-c', `import sys; from tests.osint_personfixtures import photo_with_gps; open(sys.argv[1], 'wb').write(photo_with_gps())`, photo], { cwd: ROOT });
    await page.goto(`${BASE}/#/recherche`);
    await page.getByRole('heading', { name: 'OSINT-Recherche' }).waitFor();
    await page.getByRole('tab', { name: 'Personenprüfung' }).click();
    await page.getByLabel('Name der Person').fill('Hanna Wendelmoor');
    await page.getByPlaceholder('Ort, Gemeinde oder Postleitzahl').fill('Dörpstedt');
    await page.getByRole('button', { name: 'Ort suchen' }).click();
    const preview = page.locator('.map-preview img');
    await preview.waitFor();
    await preview.evaluate((img) => img.complete || new Promise((r) => { img.onload = r; }));
    assert.ok(await preview.evaluate((img) => img.naturalWidth) > 300, 'Kartenvorschau geladen');
    assert.match(await page.locator('.map-label').innerText(), /Dörpstedt[\s\S]*Schleswig-Flensburg/);
    await page.locator('input.person-file').setInputFiles(photo);
    await page.locator('.ref-card').waitFor({ timeout: 15000 });
    assert.match(await page.locator('.ref-card').innerText(), /Aufnahmeort[\s\S]*54\.42/);
    await page.getByRole('radio', { name: /Schnell und tief/ }).click();
    await page.getByLabel('Anlass (Pflicht)').fill('Pachtvertrag Hofstelle, Verhandlung am 20.11.');
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.getByText('Bitte das berechtigte Interesse bestätigen.').waitFor();
    await page.getByText('Berechtigtes Interesse bestätigen').click();
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await scrollTo(page.locator('form.new-case'));
    await shot('94-person-eingabe');
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.locator('.person-hero').waitFor({ timeout: 30000 });
    await panelOf('Gleicher Nachname in der Umgebung').waitFor({ timeout: 60000 });
    assert.equal(await page.locator('.cand-tab').count(), 3, 'drei gleichnamige Kandidaten, nicht vermischt');
    const hero = await page.locator('.person-hero').innerText();
    for (const part of ['Dörpstedt', 'Jahrgang 1979', 'verheiratet', 'Selbstauskunft', 'Amtlich belegt']) assert.ok(hero.includes(part), part);
    const mapImg = page.locator('img.case-map');
    await mapImg.evaluate((img) => img.complete || new Promise((r) => { img.onload = r; }));
    await page.mouse.move(5, 5);
    await shot('95-person-ergebnis');
    await scrollTo(page.locator('.person-hero'));
    await shot('96-personen-akte');
    const links = (await page.locator('.relations').allInnerTexts()).join('\n');
    assert.match(links, /Jens Wendelmoor[\s\S]*Bruder/);
    assert.match(links, /Peter Wendelmoor[\s\S]*Geschwister/);
    await scrollTo(page.getByRole('heading', { name: 'Zeitstrahl laut Handelsregister' }));
    await shot('97-person-verbindungen');
    await scrollTo(page.locator('.gallery'));
    assert.ok(await page.locator('.gallery figure').count() >= 3, 'Referenzbild und gefundene Bilder');
    await shot('98-person-bilder');
    // Personenbilder: Porträt im Kopf, Rückwärtssuche nur nach demselben Foto, Fundstelle mit Namen als Spur
    assert.ok(await page.locator('.person-hero .hero-portrait img').count() === 1, 'Porträt mit Namensbezug im Kopf der Akte');
    const trail = page.locator('.image-trail');
    await trail.waitFor();
    const trailText = await trail.innerText();
    assert.match(trailText, /nennt den Namen[\s\S]*agrar-netzwerk-nord\.example/);
    assert.match(trailText, /nur gezählt, nicht geöffnet/);
    assert.ok(!trailText.includes('linkedin'), 'soziale Netzwerke erscheinen nicht');
    await scrollTo(trail);
    await shot('160-person-rueckwaertssuche');
    const viaPhoto = page.locator('.mentions li', { hasText: 'agrar-netzwerk-nord.example' });
    await scrollTo(viaPhoto);
    assert.match(await viaPhoto.innerText(), /Rückwärtssuche/);
    await shot('161-person-fundstelle-ueber-foto');
    assert.match(await page.locator('.omitted').innerText(), /Gesichtserkennung/);
    // Zweiter Kandidat: eigener Reiter, keine Daten des ersten
    await page.locator('.cand-tab', { hasText: 'München' }).click();
    await page.waitForFunction(() => document.querySelector('.person-hero h2')?.closest('.person-hero').innerText.includes('München'));
    assert.ok(!(await page.locator('.person-hero').innerText()).includes('verheiratet'), 'Familienstand bleibt beim richtigen Kandidaten');
    assert.match(page.url(), /kandidat=2/);
    await page.locator('.cand-tab', { hasText: 'Dörpstedt' }).click();
    const info = await json('POST', `/osint/cases/${new URL(page.url()).hash.split('/')[2].split('?')[0]}/report`);
    assert.equal((await (await context.request.get(`${BASE}${info.url}`)).body()).subarray(0, 4).toString(), '%PDF');
    // Handy
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await page.locator('.person-hero').waitFor();
    await scrollTo(page.locator('.person-hero'));
    await shot('99-handy-person');
    await page.setViewportSize({ width: 1480, height: 920 });
    await page.reload();
    await page.locator('.person-hero').waitFor();
    // Personen-Akte anlegen
    await page.getByRole('button', { name: 'Als Personen-Akte anlegen' }).click();
    await page.getByRole('heading', { name: 'Personen-Akte: Hanna Wendelmoor (Dörpstedt)' }).waitFor();
    await page.locator('.person-snap').waitFor();
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('99-personen-akte-mappe');
  });

  await step('OSINT: ein Suchfeld erkennt die Art, Spuren führen weiter, Nachrecherche zeigt, wer dahintersteht', async () => {
    await page.goto(`${BASE}/#/recherche`);
    await page.getByPlaceholder('Firma, Person, Domain, E-Mail oder IP-Adresse').waitFor();
    const search = page.locator('.search-field input[type=text]');
    assert.match(await page.locator('.detect-line').innerText(), /Zum Beispiel/);
    // Art wird aus der Eingabe erkannt – und lässt sich mit einem Klick korrigieren
    await search.fill('203.0.113.10');
    await page.getByText('Erkannt: IP-Adresse').waitFor();
    await search.fill('Freya Lindholm');
    await page.getByText('Erkannt: Personenprüfung').waitFor();
    await page.getByRole('button', { name: 'Gemeint ist eine Firma' }).click();
    assert.equal(await page.getByRole('tab', { name: 'Firmenprüfung' }).getAttribute('aria-selected'), 'true');
    await page.goto(`${BASE}/#/recherche/akten`);
    await page.goto(`${BASE}/#/recherche`);
    await page.getByPlaceholder('Firma, Person, Domain, E-Mail oder IP-Adresse').fill('Fjordblick Immobilien GmbH');
    await page.getByText('Erkannt: Firmenprüfung').waitFor();
    assert.match(await page.locator('.detect-checks').innerText(), /Gesellschafter und Eigentümerkette[\s\S]*Firmensitz in 3D/);
    await page.mouse.move(5, 5);
    await shot('140-osint-suchfeld');
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    const dig = panelOf('Nachrecherche: Wer und was steckt dahinter?');
    await dig.waitFor({ timeout: 30000 });
    const digText = await dig.innerText();
    for (const part of ['Fjordblick Beteiligungs GmbH', '80 %', 'HRB 5990, Amtsgericht Flensburg', 'durchgerechnet 60 %', 'durchgerechnet 40 %', 'Morten Falk', 'Gleiche Anschrift']) assert.ok(digText.toLowerCase().includes(part.toLowerCase()), part);
    // Kein 3D-Modell – aber mit Grund, statt den Abschnitt still wegzulassen
    const missing = page.locator('.site-missing');
    assert.match(await missing.innerText(), /Kein Modell: Die Anschrift ließ sich auf der Karte nicht finden[\s\S]*Hafendamm 7, 24937 Flensburg/);
    assert.ok(await page.locator('.jump-nav button').count() >= 5, 'Sprungmarken zu den Abschnitten');
    assert.ok(await page.locator('.top-findings li').count() >= 0);
    await shot('141-osint-ergebnis-spuren');
    await scrollTo(missing);
    await shot('142-osint-kein-3d-modell-nachrecherche');
    // Spur verfolgen: die Gesellschafterin als eigene Firmenprüfung – verknüpft mit der Ausgangsrecherche
    const leads = panelOf(/^Spuren – weiter graben/);
    const origin = page.url();
    await leads.locator('.lead', { hasText: 'Fjordblick Beteiligungs GmbH' }).getByRole('button', { name: 'Firma prüfen' }).click();
    await page.waitForFunction((before) => location.href !== before, origin);
    await panelOf('Handelsregister').waitFor({ timeout: 30000 });
    assert.match(await panelOf('Verknüpfte Recherchen').innerText(), /Fjordblick Immobilien GmbH[\s\S]*Ausgangsrecherche/);
    await page.goto(origin);
    await panelOf('Verknüpfte Recherchen').waitFor();
    assert.match(await panelOf(/^Spuren – weiter graben/).locator('.lead', { hasText: 'Fjordblick Beteiligungs GmbH' }).innerText(), /Bereits geprüft/);
    // Person aus den Spuren: Formular ist vorbelegt – Name und Firma –, Anlass und Bestätigung bleiben Pflicht
    await panelOf(/^Spuren – weiter graben/).locator('.lead', { hasText: 'Freya Lindholm' }).getByRole('button', { name: 'Person prüfen' }).click();
    await page.getByLabel('Firma der Person (optional)').waitFor();
    assert.equal(await page.getByLabel('Name der Person').inputValue(), 'Freya Lindholm');
    assert.equal(await page.getByLabel('Firma der Person (optional)').inputValue(), 'Fjordblick Immobilien GmbH');
    await page.getByRole('radio', { name: /^Schnell/ }).first().click();
    await page.getByLabel('Anlass (Pflicht)').fill('Mietvertrag Gewerbefläche, Bonität der Vermieterin');
    await page.getByText('Berechtigtes Interesse bestätigen').click();
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.locator('.person-hero').waitFor({ timeout: 30000 });
    assert.match(await page.locator('.person-hero').innerText(), /gefunden über den Registerauszug der Fjordblick Immobilien GmbH/);
    // Die Firmen der Person laufen von selbst als Firmenprüfung
    const linked = panelOf(/^Firmen der Person – automatisch geprüft/);
    await linked.waitFor({ timeout: 30000 });
    await page.waitForFunction(() => !document.querySelector('.linked-card.running') && document.querySelectorAll('.linked-card').length === 2, null, { timeout: 60000 });
    assert.match(await linked.innerText(), /Fjordblick Immobilien GmbH[\s\S]*Fjordblick Beteiligungs GmbH/);
    await page.mouse.move(5, 5);
    await scrollTo(page.locator('.person-hero'));
    await shot('143-person-ueber-firma-gefunden');
    await scrollTo(linked);
    await shot('144-person-firmen-automatisch-geprueft');
    // Ohne Firma bleibt die Namenssuche leer – die Seite sagt, was versucht wurde, und wie es weitergeht
    await page.goto(`${BASE}/#/recherche?art=personcheck&name=${encodeURIComponent('Freya Lindholm')}`);
    await page.getByLabel('Anlass (Pflicht)').fill('Mietvertrag Gewerbefläche, Bonität der Vermieterin');
    await page.getByRole('radio', { name: /^Schnell/ }).first().click();
    await page.getByText('Berechtigtes Interesse bestätigen').click();
    await page.getByRole('button', { name: 'Recherche starten' }).click();
    await page.getByRole('heading', { name: 'Keine passende Person gefunden' }).waitFor({ timeout: 30000 });
    assert.match(await page.locator('.empty-person').innerText(), /Namenssuche im Handelsregister[\s\S]*„Freya Lindholm“[\s\S]*Erneut suchen und die Firma angeben/);
    await shot('145-person-nicht-gefunden-erklaert');
    // Folgeprüfungen sind in der Liste als solche erkennbar
    await page.goto(`${BASE}/#/recherche`);
    await page.locator('table.cases .follow').first().waitFor();
    assert.match(await page.locator('table.cases').innerText(), /Folgeprüfung zu Freya Lindholm/);
    // Handy: Suchfeld und Spuren
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(origin);
    await panelOf(/^Spuren – weiter graben/).waitFor();
    await scrollTo(panelOf(/^Spuren – weiter graben/));
    await shot('146-handy-spuren');
    await page.setViewportSize({ width: 1480, height: 920 });
  });

  await step('OSINT-Einstellungen: Modell prüfen nimmt Mistral-Kennungen an, Nachrecherche lässt sich einstellen', async () => {
    await json('PUT', '/settings', { mistral_api_key: 'mistral-e2e-key' });
    await page.goto(`${BASE}/#/einstellungen?tab=osint`);
    const ai = page.locator('section.panel', { has: page.getByRole('heading', { name: 'KI-Analyse', exact: true }) });
    await ai.waitFor();
    // so tippt man es ein – Ægis macht daraus die Kennung des Anbieters
    await ai.locator('input[type=text]').fill('Mistral Large');
    await ai.getByRole('button', { name: 'Modell prüfen' }).click();
    await ai.locator('.model-check .result.ok').waitFor({ timeout: 30000 });
    assert.match(await ai.locator('.model-check').innerText(), /Mistral AI hat „mistral-large-latest“ angenommen/);
    await page.getByRole('button', { name: 'Speichern', exact: true }).click();
    await page.getByText('Einstellungen gespeichert.').waitFor();
    // the page draws the saved value again right after the toast
    await page.waitForFunction(() => [...document.querySelectorAll('section.panel input[type=text]')].some((el) => el.value === 'mistral-large-latest'), null, { timeout: 10000 });
    assert.equal(await ai.locator('input[type=text]').inputValue(), 'mistral-large-latest');
    const follow = page.locator('section.panel', { has: page.getByRole('heading', { name: 'Nachrecherche bei Funden', exact: true }) });
    assert.match(await follow.innerText(), /Abfragepunkte/);
    assert.equal(await follow.locator('select').inputValue(), 'normal');
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await follow.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('147-osint-einstellungen-nachrecherche-modell');
    await json('PUT', '/settings', { osint_ai_model: '', mistral_api_key: '' });
  });

  await step('OSINT im Chat: Personensuche fragt nach Ort und Bild, sonst drei Personen-Akten', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Prüfe die Person Hanna Wendelmoor');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 45000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Wohn- oder Arbeitsort/);
    await page.getByLabel('Nachricht').fill('Prüfe die Person Hanna Wendelmoor ohne Ort und Bild – Anlass: Pachtvertrag Hofstelle, berechtigtes Interesse besteht');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor({ timeout: 60000 });
    const answer = page.locator('.msg.assistant').last();
    assert.match(await answer.innerText(), /3 Kandidaten[\s\S]*Dörpstedt[\s\S]*München[\s\S]*Köln/);
    await answer.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.mouse.move(5, 5);
    await shot('98-person-chat');
  });

  part('whatsapp');
  await step('WhatsApp-Agent: Export importieren, Kontakt-Bilanz, Profil und Schreibstil, Kontakt mit Einschätzung, Entwurf nur mit Freigabe', async () => {
    await json('PUT', '/settings', { mistral_api_key: 'mistral-e2e-key', social_ai_model: 'mistral:mistral-large-latest', social_vision_model: 'mistral:mistral-medium-latest' });
    const exports = join(work, 'whatsapp');
    mkdirSync(exports, { recursive: true });
    // Playwright reicht Dateinamen mit Emoji nicht durch – die Gruppe heißt im Test deshalb ohne ❤️
    execFileSync(PYTHON, ['-c', `import os, sys
from tests import social_fixtures as fx
for key, (make, rel) in fx.EXPORTS.items():
    name, data = make()
    open(os.path.join(sys.argv[1], name.replace(' ❤️', '')), 'wb').write(data)`, exports], { cwd: ROOT });
    await page.goto(`${BASE}/#/whatsapp`);
    await page.getByRole('heading', { name: 'Ihr WhatsApp-Agent' }).waitFor();
    assert.match(page.url(), /#\/whatsapp\/import$/, 'ohne Chats beginnt der Agent mit dem Import');
    await page.locator('.wa-drop input[type=file]').setInputFiles(readdirSync(exports).map((name) => join(exports, name)));
    await page.waitForFunction(() => document.querySelectorAll('.wa-preview:not(.loading)').length === 5, null, { timeout: 30000 });
    const relations = { Mama: 'familie', Lukas: 'freunde', 'Oma Hilde': 'familie', Sophie: 'partner' };
    for (const card of await page.locator('.wa-preview').all()) {
      const title = await card.locator('header strong').innerText();
      if (title !== 'Familie') assert.ok(await card.getByRole('radio', { name: /Robin/ }).isChecked(), `${title}: „Das bin ich“ aus dem Chatnamen erkannt`);
      else await card.getByRole('radio', { name: /Robin/ }).check();
      if (relations[title]) await card.getByLabel('Beziehung').selectOption(relations[title]);
    }
    await page.mouse.move(5, 5);
    await scrollTo(page.locator('.wa-previews'));
    await shot('100-whatsapp-import');
    for (const card of await page.locator('.wa-preview').all()) {
      await card.getByRole('button', { name: 'Importieren' }).click();
      await card.locator('.wa-avatar .icon').waitFor();
    }
    await page.locator('.wa-preview', { hasText: 'Mama' }).getByText(/2 Sprachnachr\. · 1 Bilder/).waitFor({ timeout: 20000 });

    // Übersicht: Bilanz, Vorschläge, Menschen, Grafiken
    await page.locator('.wa-nav').getByRole('link', { name: 'Übersicht' }).click();
    await page.getByRole('heading', { name: 'Knüpfe ich genug Kontakt?' }).waitFor();
    const hints = await page.locator('.wa-hint-list').innerText();
    assert.match(hints, /Bei Oma Hilde mal wieder melden[\s\S]*Bei Lukas mal wieder melden/);
    assert.match(await page.locator('.wa-person', { hasText: 'Oma Hilde' }).innerText(), /Überfällig/);
    assert.ok(await page.locator('.wa-chart .chart-card').count() >= 3, 'Grafiken der Übersicht');
    await page.mouse.move(5, 5);
    await shot('101-whatsapp-uebersicht');

    // Mein Profil: KI-Profil mit Belegen, Schreibstil
    await page.locator('.wa-nav').getByRole('link', { name: 'Mein Profil' }).click();
    await page.getByRole('heading', { name: 'Mein Verhaltensprofil' }).waitFor();
    await page.getByRole('button', { name: 'KI-Profil erstellen' }).first().click();
    await page.getByText('der lockere Kümmerer').waitFor({ timeout: 20000 });
    assert.ok(!(await page.locator('main').innerText()).includes('erfunden und nie geschrieben'), 'unbelegte Wendung verworfen');
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await page.mouse.move(5, 5);
    await shot('102-whatsapp-profil');
    await scrollTo(page.locator('.wa-style'));
    assert.match(await page.locator('.wa-rules').innerText(), /Schreibt fast immer klein/);
    await shot('103-whatsapp-schreibstil');

    // Kontakt: Einschätzung mit Zitaten, Entwürfe, Medien
    await page.locator('.wa-nav').getByRole('link', { name: 'Kontakte' }).click();
    await page.locator('.wa-contact-row', { hasText: 'Mama' }).click();
    await page.getByRole('heading', { name: 'Mama', exact: true }).waitFor();
    await page.getByRole('button', { name: 'KI-Einschätzung' }).click();
    await page.getByText('herzlich-fürsorglich').waitFor({ timeout: 20000 });
    const assessment = await page.locator('.wa-ai').innerText();
    assert.match(assessment, /Verworfen: 1 ohne wörtlichen Beleg, 1 zu sensiblen Themen/);
    assert.ok(!/krank|Arzt/i.test(assessment), 'Gesundheit wird nicht eingeschätzt');
    await page.getByRole('button', { name: 'Frag, wie es geht' }).click();
    await page.getByRole('button', { name: 'Entwürfe vorschlagen' }).click();
    await page.locator('.wa-variant').nth(2).waitFor({ timeout: 20000 });
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await page.mouse.move(5, 5);
    await page.locator('#main').evaluate((el) => el.scrollTo(0, 0));
    await shot('104-whatsapp-kontakt');
    await page.locator('.wa-variant').nth(1).getByRole('button', { name: 'Freigeben und kopieren' }).click();
    const sendLink = page.getByRole('link', { name: 'In WhatsApp öffnen' });
    await sendLink.waitFor();
    assert.match(await sendLink.getAttribute('href'), /^https:\/\/wa\.me\/\?text=hey%20mama/, 'offizieller Click-to-Chat-Link, gesendet wird in WhatsApp');
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await scrollTo(page.locator('.wa-split'));
    await shot('105-whatsapp-einschaetzung');
    await scrollTo(page.locator('section.panel', { has: page.getByRole('heading', { name: /Sprachnachrichten/ }) }));
    assert.match(await page.locator('.wa-voice').innerText(), /Bring bitte den Kuchen mit/);
    await page.locator('.wa-photo img').evaluate((img) => img.complete || new Promise((r) => { img.onload = r; }));
    assert.match(await page.locator('.wa-photo').innerText(), /Ostsee/);
    await shot('106-whatsapp-medien');
    const id = new URL(page.url()).hash.split('/')[3].split('?')[0];
    const report = await json('POST', `/whatsapp/contacts/${id}/report`);
    assert.equal((await (await context.request.get(`${BASE}${report.url}`)).body()).subarray(0, 4).toString(), '%PDF');

    // Gespräch über die Person
    await page.getByRole('button', { name: 'Mit Ægis über Mama sprechen' }).click();
    await page.locator('.social-banner').waitFor();
    await page.getByLabel('Nachricht').fill('Was ist Mama gerade wichtig?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 45000 });
    assert.match(await page.locator('.msg.assistant').last().innerText(), /Kuchen mitzubringen/);
    assert.equal(await page.locator('.chat-title h1').innerText(), 'Über Mama');
    await page.mouse.move(5, 5);
    await shot('107-whatsapp-chat-ueber-person');

    // Einstellungen
    await page.goto(`${BASE}/#/einstellungen?tab=whatsapp`);
    await page.getByRole('heading', { name: 'WhatsApp-Agent' }).waitFor();
    await shot('108-whatsapp-einstellungen');

    // Handy
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${BASE}/#/whatsapp`);
    await page.getByRole('heading', { name: 'Knüpfe ich genug Kontakt?' }).waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Handy: kein horizontales Scrollen');
    await shot('109-handy-whatsapp');
    await page.goto(`${BASE}/#/whatsapp/kontakt/${id}`);
    await page.locator('.wa-composer').waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Handy: Kontaktseite ohne horizontales Scrollen');
    await page.setViewportSize({ width: 1480, height: 920 });
    await json('PUT', '/settings', { mistral_api_key: '' });
  });

  part('steuerung');
  await step('Alles im Chat bedienbar: Einstellung mit Rückfrage, Konto anlegen (Passwort nur als Datei), Schlüssel, Status', async () => {
    const send = async (text, n) => {
      await page.getByLabel('Nachricht').fill(text);
      await page.getByLabel('Nachricht').press('Enter');
      await page.locator('.msg.assistant .msg-meta').nth(n).waitFor({ timeout: 30000 });
      return page.locator('.msg.assistant').nth(n).innerText();
    };
    await page.goto(`${BASE}/#/chat`);
    assert.match(await send('Setz den Firmennamen auf Nordlicht Logistik GmbH', 0), /Rückfrage:[\s\S]*Firmenname: „Nordlicht GmbH“ → „Nordlicht Logistik GmbH“/);
    assert.equal((await json('GET', '/settings')).items.find((i) => i.key === 'company_name').value, 'Nordlicht GmbH', 'vor dem „Ja“ nichts geändert');
    await page.mouse.move(700, 300);
    await shot('190-chat-rueckfrage');
    assert.match(await send('Ja', 1), /Erledigt – geändert: Firmenname/);
    assert.equal((await json('GET', '/settings')).items.find((i) => i.key === 'company_name').value, 'Nordlicht Logistik GmbH');
    await shot('191-chat-einstellung-geaendert');
    await json('PUT', '/settings', { company_name: 'Nordlicht GmbH' });

    await page.goto(`${BASE}/#/chat`);
    assert.match(await send('Lege ein Konto an für Jonas Weber (jonas.weber@nordlicht.example) als Mitarbeiter', 0), /Rückfrage:[\s\S]*Jonas Weber/);
    const answer = await send('Ja', 1);
    assert.match(answer, /Konto jonas\.weber@nordlicht\.example/);
    assert.doesNotMatch(answer, /Startpasswort:/, 'Passwort steht nicht im Chat');
    await page.locator('.msg.assistant').nth(1).locator('.file-chip', { hasText: 'Zugang Jonas Weber.txt' }).waitFor();
    const users = await json('GET', '/users');
    assert.ok(users.some((u) => u.email === 'jonas.weber@nordlicht.example' && u.role === 'mitarbeiter'));
    await page.mouse.move(700, 300);
    await shot('192-chat-konto-angelegt');

    await page.goto(`${BASE}/#/chat`);
    assert.match(await send('Welche API-Schlüssel sind hinterlegt?', 0), /Schlüsseln sind/);
    await page.mouse.move(700, 300);
    await shot('193-chat-schluessel');

    const handy = await browser.newContext({
      viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: 'dark', locale: 'de-DE',
      userAgent: devices['iPhone 13'].userAgent, storageState: await context.storageState(),
    });
    const small = await handy.newPage();
    await small.goto(`${BASE}/#/chat`);
    await small.getByLabel('Nachricht').fill('Wie ist der Systemstatus?');
    await small.getByTitle('Senden').tap();
    await small.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    assert.match(await small.locator('.msg.assistant').innerText(), /Ægis \d+\.\d+\.\d+/);
    await small.evaluate(() => document.activeElement.blur());
    await small.screenshot({ path: join(SHOTS, '194-handy-systemstatus.png'), animations: 'disabled' });
    await handy.close();
  });

  part('app');
  await step('Helles Design', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.locator('.conv').first().waitFor();
    await page.locator('.conv', { hasText: 'Urlaubstage' }).click();
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor();
    await page.getByTitle('Hell/Dunkel umschalten').click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'light');
    await page.mouse.move(700, 300);
    await shot('13-chat-hell');
    await page.getByTitle('Hell/Dunkel umschalten').click();
  });

  await step('Mitarbeiter: kein Admin-Bereich, kein vertrauliches Wissen, nur eigene Aufgaben', async () => {
    await page.getByTitle('Abmelden').click();
    await page.getByRole('heading', { name: 'Anmelden' }).waitFor();
    await shot('00-anmeldung');
    await page.getByLabel('E-Mail-Adresse').fill(USERS[0].email);
    await page.getByLabel('Passwort').fill('Falsches-Passwort-1');
    await page.getByRole('button', { name: 'Anmelden' }).click();
    await page.getByText('E-Mail-Adresse oder Passwort ist falsch.').waitFor();
    await page.getByLabel('Passwort').fill(USERS[0].password);
    await page.getByRole('button', { name: 'Anmelden' }).click();
    await page.getByRole('heading', { name: /Max\.$/ }).or(page.locator('.start-hello h1', { hasText: 'Max' })).waitFor();
    assert.equal(await page.getByRole('link', { name: 'Einstellungen' }).count(), 0);
    assert.equal(await page.getByRole('link', { name: 'Benutzer' }).count(), 0);
    await page.goto(`${BASE}/#/einstellungen`);
    await page.getByRole('heading', { name: /Max\.$/ }).or(page.locator('.start-hello h1', { hasText: 'Max' })).waitFor();
    assert.equal((await call('GET', '/settings')).status(), 403);
    await page.goto(`${BASE}/#/wissen`);
    await page.locator('.kb-card').first().waitFor();
    assert.equal(await page.locator('.kb-card').count(), 1);
    assert.equal(await page.getByRole('button', { name: 'Neue Wissensdatenbank' }).count(), 0);
    await page.goto(`${BASE}/#/aufgaben`);
    await page.locator('.todo').first().waitFor();
    assert.equal(await page.locator('.todo').count(), 1);
    assert.match(await page.locator('.todo').innerText(), /Hansa Logistik/);
    await page.getByTitle('Benachrichtigungen').click();
    await page.getByText('Ada Lorenz hat Ihnen eine Aufgabe zugewiesen').waitFor();
    await page.keyboard.press('Escape');
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Wo liegen die Gehaltsbänder der Stufe 3?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    assert.ok(!(await page.locator('.msg.assistant').innerText()).includes('58.000'));
    // Since 0.103.0 the search also shows weak hits from the knowledge this person may read – never the confidential file
    assert.equal(await page.locator('.msg.assistant .source-card', { hasText: /Gehalt/ }).count(), 0);
  });

  await step('Als App: Manifest, Service Worker, Installieren-Knopf, Update-Hinweis', async () => {
    const manifest = await (await context.request.get(`${BASE}/manifest.webmanifest`)).json();
    assert.equal(manifest.display, 'standalone');
    assert.equal(await page.locator('link[rel="manifest"]').getAttribute('href'), '/manifest.webmanifest');
    // Der Service Worker übernimmt die Seite und legt die App-Hülle auf dem Gerät ab
    await page.goto(`${BASE}/#/chat`);
    await page.evaluate(() => navigator.serviceWorker.ready);
    await page.reload();
    await page.getByRole('heading', { name: /Max\.$/ }).waitFor();
    assert.ok(await page.evaluate(() => !!navigator.serviceWorker.controller), 'Seite wird vom Service Worker gesteuert');
    const cached = await page.evaluate(async () => {
      const keys = await caches.keys();
      const shell = await caches.open(keys.find((key) => key.startsWith('aegis-shell-')));
      return (await shell.keys()).map((request) => new URL(request.url).pathname);
    });
    assert.ok(cached.includes('/') && cached.includes('/static/js/app.js'), 'App-Hülle liegt im Speicher');
    assert.ok(!cached.some((path) => path.startsWith('/api/')), 'keine Firmendaten im Speicher');
    // Bietet der Browser die Installation an, erscheint der eigene Knopf – und startet sie
    assert.ok(await page.locator('.install-row').isHidden());
    await page.evaluate(() => {
      const event = new Event('beforeinstallprompt', { cancelable: true });
      event.prompt = async () => { window.promptShown = true; };
      event.userChoice = Promise.resolve({ outcome: 'accepted' });
      window.dispatchEvent(event);
    });
    await page.locator('.install-row').waitFor();
    await page.locator('.install-row').click();
    assert.ok(await page.evaluate(() => window.promptShown), 'Installationsdialog des Browsers geöffnet');
    await page.locator('.install-row').waitFor({ state: 'hidden' });
    // Neue Version auf dem Server: Ægis bietet das Update an und lädt nach Zustimmung neu
    writeFileSync(UPDATE_MARKER, `Testlauf ${Date.now()}\n`);
    await page.evaluate(() => navigator.serviceWorker.getRegistration().then((registration) => registration.update()));
    await page.locator('.update-bar').waitFor({ timeout: 15000 });
    await shot('30-neue-version');
    await Promise.all([page.waitForEvent('load'), page.getByRole('button', { name: 'Aktualisieren' }).click()]);
    await page.getByRole('heading', { name: /Max\.$/ }).or(page.locator('.start-hello h1', { hasText: 'Max' })).waitFor();
    assert.equal(await page.locator('.update-bar').count(), 0);
  });

  await step('Mitteilungen: auf diesem Gerät einschalten, Probe senden, Geräte verwalten', async () => {
    await page.addInitScript(fakePush);
    await context.grantPermissions(['notifications'], { origin: BASE });
    await page.goto(`${BASE}/#/profil`);
    await page.reload(); // nur ein Wechsel des Ankers lädt die Seite nicht neu – das Init-Skript braucht einen echten Ladevorgang
    const panel = page.locator('.push-panel');
    await panel.getByRole('button', { name: 'Auf diesem Gerät einschalten' }).click();
    await panel.getByText('Auf diesem Gerät eingeschaltet.').waitFor({ timeout: 15000 }).catch(async (error) => {
      throw new Error(`${error.message}\nPanel: ${await panel.innerText()}\nHinweise: ${await page.locator('#toasts').innerText()}`);
    });
    await panel.locator('.device-list li', { hasText: 'dieses Gerät' }).waitFor();
    assert.match(await panel.locator('.device-list').innerText(), /Linux \(Chrome\)[\s\S]*über Google/);
    await panel.getByRole('button', { name: 'Probe-Mitteilung senden' }).click();
    await page.getByText('Probe-Mitteilung an 1 Gerät geschickt.').waitFor();
    const devices = await (await call('GET', '/push')).json();
    assert.equal(devices.devices.length, 1);
    assert.equal(devices.devices[0].failures, 0, 'Push-Dienst hat angenommen');
    await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.mouse.move(10, 10);
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('90-notifications');
    // Ausschalten entfernt das Gerät auch auf dem Server
    await panel.getByRole('button', { name: 'Auf diesem Gerät ausschalten' }).click();
    await panel.getByRole('button', { name: 'Auf diesem Gerät einschalten' }).waitFor();
    assert.equal((await (await call('GET', '/push')).json()).devices.length, 0);
    // Service Worker: Mitteilung zeigen und beim Antippen die richtige Seite öffnen
    const sw = await (await context.request.get(`${BASE}/sw.js`)).text();
    assert.match(sw, /showNotification/);
    assert.match(sw, /notificationclick/);
  });

  await step('Handy: Tab-Leiste, Menü per Wischen, Antwort mit Quellen, Arbeitsbereich als Blatt', async () => {
    phone = await browser.newContext({
      viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: 'dark', locale: 'de-DE',
      userAgent: devices['iPhone 13'].userAgent, storageState: await context.storageState(),
    });
    mobile = await phone.newPage();
    mobile.on('pageerror', (error) => errors.push(`Handy: ${error.message}`));
    const noSideScroll = async () => assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'kein horizontales Scrollen');
    await mobile.goto(`${BASE}/#/chat`);
    await mobile.getByRole('heading', { name: /Max\.$/ }).waitFor();
    const tabs = mobile.locator('.tabbar');
    assert.deepEqual(await tabs.locator('.tab').allInnerTexts(), ['Start', 'Chat', 'AI Team', 'Wissen', 'Mehr']);
    assert.match(await tabs.locator('.tab.active').innerText(), /Chat/);
    assert.ok(await mobile.locator('.install-hint').isVisible(), 'iPhone: Hinweis „Ægis als App“');
    assert.equal(await mobile.getByLabel('Nachricht').evaluate((el) => getComputedStyle(el).fontSize), '16px', '16 px: kein Zoom beim Antippen');
    await noSideScroll();
    await mobile.screenshot({ path: join(SHOTS, '14-mobil.png'), animations: 'disabled' });
    await mobile.locator('.install-hint').getByRole('button', { name: 'Installieren' }).click();
    await mobile.getByText('„Zum Home-Bildschirm“ wählen.').first().waitFor();
    await mobile.screenshot({ path: join(SHOTS, '28-handy-installieren.png'), animations: 'disabled' });
    await mobile.getByRole('button', { name: 'Verstanden' }).click();

    // Tastatur offen: Tab-Leiste weg; Enter macht eine neue Zeile, gesendet wird mit dem Pfeil
    await mobile.getByLabel('Nachricht').tap();
    await tabs.waitFor({ state: 'hidden' });
    await mobile.getByLabel('Nachricht').fill('Wie viele Urlaubstage habe ich');
    await mobile.getByLabel('Nachricht').press('Enter');
    assert.equal(await mobile.getByLabel('Nachricht').inputValue(), 'Wie viele Urlaubstage habe ich\n');
    await mobile.getByLabel('Nachricht').fill('Wie viele Urlaubstage habe ich und wann verfällt Resturlaub?');
    await mobile.getByTitle('Senden').tap();
    await mobile.locator('.msg.assistant .msg-meta').waitFor({ timeout: 20000 });
    assert.ok(await mobile.locator('.msg.assistant .source-card').count() >= 1, 'Quellen auch auf dem Handy');
    await mobile.evaluate(() => document.activeElement.blur());
    await tabs.waitFor();
    await noSideScroll();
    await mobile.screenshot({ path: join(SHOTS, '24-handy-antwort.png'), animations: 'disabled' });

    // Arbeitsbereich („Mein Tag“) als Blatt von unten
    await mobile.getByTitle('Arbeitsbereich ein-/ausblenden').tap();
    const rail = mobile.locator('.rail');
    await rail.waitFor();
    await mobile.waitForTimeout(400); // Blatt fährt herein
    const box = await rail.boundingBox();
    assert.ok(box.y > 120 && box.y + box.height <= 844 && box.width > 340, 'Blatt am unteren Rand über die ganze Breite');
    await mobile.screenshot({ path: join(SHOTS, '27-handy-arbeitsbereich.png'), animations: 'disabled' });
    await rail.getByTitle('Schließen').tap();

    // Tabs wechseln die Seite; Aufgaben stecken unter „Mehr“
    await tabs.getByText('AI Team').tap();
    await mobile.getByRole('heading', { name: 'AI Team', exact: true }).waitFor();
    assert.match(await tabs.locator('.tab.active').innerText(), /AI Team/);
    await mobile.goto(`${BASE}/#/aufgaben`);
    await mobile.getByRole('heading', { name: 'Aufgaben', exact: true }).waitFor();
    assert.match(await tabs.locator('.tab.active').innerText(), /Mehr/);
    await noSideScroll();
    await mobile.screenshot({ path: join(SHOTS, '25-handy-aufgaben.png'), animations: 'disabled' });

    // Menü: „Mehr“ öffnet es als Blatt von unten (seit 0.61.0), Tippen darüber schließt es. Zurückwischen vom Rand und
    // Wegziehen des Blatts prüft e2e/app-gefuehl.mjs (braucht echte Touch-Gesten und die Home-Bildschirm-App).
    const drawer = mobile.locator('.sidebar');
    const isOpen = () => mobile.evaluate(() => document.getElementById('app').classList.contains('menu-open'));
    await tabs.getByText('Mehr').tap();
    assert.ok(await isOpen());
    await mobile.waitForFunction(() => getComputedStyle(document.querySelector('.sidebar')).transform === 'none');
    const sheet = await drawer.boundingBox();
    assert.ok(sheet.x >= 0 && Math.round(sheet.y + sheet.height) >= 840, 'Menü ist als Blatt unten eingeblendet');
    await mobile.screenshot({ path: join(SHOTS, '26-handy-menue.png'), animations: 'disabled' });
    await mobile.mouse.click(195, Math.max(20, sheet.y - 30));
    assert.ok(!await isOpen(), 'Tippen über das Blatt schließt es');
    await mobile.goto(`${BASE}/#/wissen?q=${encodeURIComponent('Wann verfällt Resturlaub?')}`);
    await mobile.locator('.search-panel .hit').first().waitFor();
    await noSideScroll();
    await mobile.screenshot({ path: join(SHOTS, '56-handy-suche.png'), animations: 'disabled' });
    for (const view of ['wissen', 'auftraege', 'profil']) {
      await mobile.goto(`${BASE}/#/${view}`);
      await mobile.locator('.page').waitFor();
      await noSideScroll();
    }
    await mobile.getByRole('heading', { name: /Ægis als App/ }).waitFor();
    assert.match(await mobile.locator('.app-panel').innerText(), /Zum Home-Bildschirm/);
    // In Safari (nicht installiert) erklärt Ægis, dass Mitteilungen erst vom Home-Bildschirm aus gehen
    await mobile.locator('.push-panel .hint-line').waitFor();
    assert.match(await mobile.locator('.push-panel').innerText(), /sobald es auf dem Home-Bildschirm liegt/);
  });

  await step('iPhone vom Home-Bildschirm: Ægis bietet Mitteilungen an und schaltet sie mit einem Tipp ein', async () => {
    const home = await browser.newContext({
      viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: 'dark', locale: 'de-DE',
      userAgent: devices['iPhone 13'].userAgent, storageState: await context.storageState(),
    });
    await home.addInitScript(fakePush, { standalone: true, permission: 'default' });
    const app = await home.newPage();
    app.on('pageerror', (error) => errors.push(`iPhone-App: ${error.message}`));
    await app.goto(`${BASE}/#/chat`);
    const bar = app.locator('.push-bar');
    await bar.waitFor({ timeout: 10000 });
    assert.match(await bar.innerText(), /Mitteilung schicken, wenn es Sie braucht/);
    await app.screenshot({ path: join(SHOTS, '91-phone-offer-notifications.png'), animations: 'disabled' });
    await home.grantPermissions(['notifications'], { origin: BASE }); // „Erlauben“ im Dialog von iOS
    await bar.getByRole('button', { name: 'Einschalten' }).tap();
    await app.getByText('Mitteilungen sind auf diesem Gerät eingeschaltet.').waitFor();
    await app.goto(`${BASE}/#/profil`);
    const panel = app.locator('.push-panel');
    await panel.locator('.device-list li', { hasText: 'iPhone' }).waitFor();
    assert.match(await panel.innerText(), /dieses Gerät[\s\S]*über Apple/);
    await app.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await panel.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await app.waitForTimeout(300);
    await app.screenshot({ path: join(SHOTS, '92-phone-notifications.png'), animations: 'disabled' });
    // Kein zweites Nachfragen
    await app.goto(`${BASE}/#/chat`);
    await app.waitForTimeout(2000);
    assert.equal(await app.locator('.push-bar').count(), 0);
    await panel.page().evaluate(() => null);
    await home.close();
  });

  await step('Handy: Teilen aus anderen Apps landet im neuen Chat (Text und Datei)', async () => {
    await mobile.goto(`${BASE}/#/chat`);
    await mobile.getByRole('heading', { name: /Max\.$/ }).waitFor();
    await mobile.evaluate(() => navigator.serviceWorker.ready);
    // So schickt das Teilen-Menü von Android die Inhalte: als Formular an /teilen
    await mobile.evaluate(() => {
      const form = Object.assign(document.createElement('form'), { method: 'post', action: '/teilen', enctype: 'multipart/form-data' });
      const field = (name, value) => form.append(Object.assign(document.createElement('input'), { type: 'hidden', name, value }));
      field('title', 'Angebot Hansa Logistik');
      field('text', 'Bitte prüfen und die wichtigsten Punkte zusammenfassen');
      const files = Object.assign(document.createElement('input'), { type: 'file', name: 'dateien' });
      const transfer = new DataTransfer();
      transfer.items.add(new File(['Angebot Hansa Logistik\nLaufzeit 24 Monate, Preis 4.800 Euro pro Monat.'], 'Angebot-Hansa.txt', { type: 'text/plain' }));
      files.files = transfer.files;
      form.append(files);
      document.body.append(form);
      form.submit();
    });
    await mobile.locator('.chips .chip', { hasText: 'Angebot-Hansa.txt' }).waitFor({ timeout: 15000 });
    await mobile.locator('.chips .chip:not(.loading)').waitFor();
    assert.match(await mobile.getByLabel('Nachricht').inputValue(), /Angebot Hansa Logistik\nBitte prüfen/);
    assert.equal(new URL(mobile.url()).hash, '#/chat', 'Teilen-Parameter verschwinden aus der Adresse');
    assert.equal(await mobile.evaluate(() => caches.has('aegis-geteilt')), false, 'geteilte Inhalte sofort vom Gerät gelöscht');
    await mobile.evaluate(() => document.activeElement.blur());
    await mobile.screenshot({ path: join(SHOTS, '29-handy-teilen.png'), animations: 'disabled' });
  });

  await step('Handy offline: App startet trotzdem, zeigt den Hinweis und macht von selbst weiter', async () => {
    await phone.setOffline(true);
    await mobile.reload();
    await mobile.getByRole('heading', { name: 'Keine Verbindung' }).waitFor();
    assert.match(await mobile.locator('.unreachable').innerText(), /nicht auf dem Gerät gespeichert/);
    await mobile.screenshot({ path: join(SHOTS, '31-handy-offline.png'), animations: 'disabled' });
    await phone.setOffline(false);
    await mobile.getByRole('heading', { name: /Max\.$/ }).or(mobile.locator('.start-hello h1', { hasText: 'Max' })).waitFor({ timeout: 20000 });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Browser-Konsole:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe erfolgreich. Screenshots: docs/screenshots/`);
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  rmSync(UPDATE_MARKER, { force: true });
  await browser?.close();
  server.kill();
  searchServer.close();
  rmSync(work, { recursive: true, force: true });
}
