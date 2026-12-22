// Oberflächentest „KI-Radar“: Quellen im Takt prüfen, neues Modell finden, melden, Quellen verwalten.
//   node e2e/radar.mjs
//
// Alle Quellen sind nachgestellt (e2e/serve_radar.py, tests/radar_fixtures.py) – der Test braucht kein Internet.
// Modell- und Beitragsnamen sind erfunden („Demo“).
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8821';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-radar-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_radar.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 120; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = (name, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const world = (action) => call('POST', '/e2e/radar', { action }, '');
  // Wartet, bis ein Prüflauf durch ist und die Bedingung stimmt
  const until = async (check, what, timeout = 20000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const value = await check();
      if (value) return value;
      if (Date.now() > end) throw new Error(`Zeitüberschreitung: ${what}\n${serverLog.slice(-2000)}`);
      await new Promise((r) => setTimeout(r, 250));
    }
  };
  const pollNow = async () => {
    await call('POST', '/radar/poll', {});
    await until(async () => (await call('GET', '/radar/meta')).status.busy === 0, 'Prüflauf endet');
  };

  console.log('Ægis KI-Radar');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', {
    company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384',
    mistral_api_key: 'test-mistral', radar_ai_model: 'mistral:mistral-small-latest',
    radar_x_bearer_token: 'x-test-bearer', radar_instagram_token: 'ig-test-token', radar_instagram_user_id: '17841400000000001',
  });

  // Wer schon Mitteilungen hatte, bekommt seit 0.84.0 das Abend-PDF – dieser Ablauf zeigt erst die Sofort-Mitteilungen
  await call('PUT', '/radar/prefs', { delivery: 'sofort', digest_time: '23:59' });

  await step('Erster Durchlauf: Ausgangsstand ohne Mitteilungen, Quellen laufen', async () => {
    await pollNow();
    const meta = await call('GET', '/radar/meta');
    assert.ok(meta.status.active > 70, `nur ${meta.status.active} Quellen aktiv`);
    assert.equal(meta.new, 0);
    assert.equal((await call('GET', '/notifications')).items.length, 0);
    await page.goto(`${BASE}/#/radar`);
    await page.locator('.nav-item[data-nav="radar"].active').waitFor();
    await page.locator('.radar-model').first().waitFor();
    assert.match(await page.locator('.radar-status').innerText(), /Quellen aktiv/);
    assert.equal(await page.locator('.radar-new').count(), 0);
  });

  await step('Neues Modell erscheint in der Modell-Liste: Mitteilung nach dem nächsten Prüflauf', async () => {
    await world('launch');
    await pollNow();
    const notices = (await call('GET', '/notifications')).items;
    assert.equal(notices.length, 1);
    assert.match(notices[0].text, /Neues Modell: openai\/gpt-demo-7 – gesehen bei OpenRouter/);
    assert.match(notices[0].link, /^#\/radar\?eintrag=\d+$/);
  });

  await step('Kurz darauf ziehen Blog, X, Instagram, Hugging Face, GitHub und Changelogs nach', async () => {
    await world('echo');
    await pollNow();
    const texts = (await call('GET', '/notifications')).items.map((n) => n.text);
    assert.ok(texts.some((t) => /OpenAI News: Introducing GPT Demo 7 – OpenAI (stellt GPT Demo 7 vor|introduces GPT Demo 7)/.test(t)), texts.join('\n'));
    assert.ok(texts.some((t) => /Neues Modell: mistralai\/Devstral-Demo-2/.test(t)));
    assert.ok(texts.some((t) => /Anthropic News: Introducing Claude Demo 5/.test(t)));
    assert.ok(texts.some((t) => /@OpenAI: Introducing GPT Demo 7/.test(t)));
    assert.ok(texts.some((t) => /Gemini-API: Changelog/.test(t)));
    assert.ok(!texts.some((t) => /voice-agent-kit|v0\.100\.0/.test(t)), 'Repos und Releases sind nicht „wichtig“');
    await page.reload();
    await page.locator('.radar-item.new').first().waitFor();
    const top = page.locator('.radar-model', { hasText: 'GPT Demo 7' }).first();
    assert.match(await top.innerText(), /GPT Demo 7/);
    assert.match(await top.innerText(), /neu/i);
    assert.ok(await page.locator('.radar-item.hoch').count() >= 5);
    assert.match(await page.locator('.radar-item', { hasText: 'Introducing GPT Demo 7' }).first().innerText(), /OpenAI (stellt GPT Demo 7 vor|introduces GPT Demo 7)/);
    assert.match(await page.locator('.radar-feed').innerText(), /demo-labs\/voice-agent-kit/);
    await shot('130-ki-radar');
  });

  await step('Glocke zeigt die Mitteilungen, ein Klick führt zum Eintrag', async () => {
    await page.locator('.bell').click();
    const pop = page.locator('.popover.notifications');
    await pop.getByText(/Neues Modell: openai\/gpt-demo-7/).waitFor();
    await shot('131-ki-radar-mitteilungen');
    await pop.getByText(/Neues Modell: openai\/gpt-demo-7/).click();
    await page.locator('.radar-item.focus').waitFor();
    assert.match(await page.locator('.radar-item.focus').innerText(), /openai\/gpt-demo-7/);
  });

  await step('Filter, Suche und Merken', async () => {
    await page.getByRole('tab', { name: 'Modelle' }).click();
    await page.waitForFunction(() => [...document.querySelectorAll('.radar-item')].every((el) => el.querySelector('.radar-kind.modell')));
    assert.ok(await page.locator('.radar-item').count() >= 3);
    await page.getByRole('tab', { name: 'Alles' }).click();
    await page.getByLabel('KI-Radar durchsuchen').fill('claude demo 5');
    await page.waitForFunction(() => document.querySelectorAll('.radar-item').length === 1);
    await page.locator('.radar-star').first().click();
    await page.getByLabel('KI-Radar durchsuchen').fill('');
    await page.getByRole('tab', { name: 'Gemerkt' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.radar-item').length === 1);
    assert.match(await page.locator('.radar-item').innerText(), /Introducing Claude Demo 5/);
    await page.getByLabel('Welche Neuigkeiten sofort melden').selectOption('alle');
    await page.locator('.toast', { hasText: 'Gespeichert' }).waitFor();
    assert.equal((await call('GET', '/radar/meta')).notify, 'alle');
  });

  await step('Benachrichtigungen: Abend-PDF statt Dauer-Mitteilungen, alles aus oder beides', async () => {
    await page.goto(`${BASE}/#/radar`);
    const panel = page.locator('.radar-notify');
    await panel.waitFor();
    await panel.getByRole('radio', { name: 'Abend-PDF' }).click();
    await page.locator('.radar-notify[data-delivery="abend"]').waitFor();
    assert.match(await panel.innerText(), /PDF täglich um 23:59 Uhr/);
    assert.match(await panel.innerText(), /Vergleich mit Claude Opus 5\.5/);
    assert.equal(await panel.getByLabel('Welche Neuigkeiten sofort melden').count(), 0);
    await page.locator('.toast').first().waitFor({ state: 'detached', timeout: 8000 }).catch(() => {});
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('1130-ai-radar-notifications');
    await panel.getByRole('radio', { name: 'Aus' }).click();
    await page.locator('.radar-notify[data-delivery="aus"]').waitFor();
    assert.equal((await call('GET', '/radar/meta')).delivery, 'aus');
    await panel.getByRole('radio', { name: 'Abend-PDF' }).click();
    await page.locator('.radar-notify[data-delivery="abend"]').waitFor();
  });

  await step('Abendberichte: Uhrzeit, Vergleichsmodell, Bericht mit Bildern, Grafiken und Benchmarks', async () => {
    await page.locator('.radar-evening-link').click();
    await page.getByRole('heading', { name: 'Abendberichte' }).waitFor();
    await page.getByLabel('Uhrzeit des Abendberichts').fill('21:00');
    await page.getByLabel('Uhrzeit des Abendberichts').blur();
    await page.locator('.toast', { hasText: 'kommt um 21:00 Uhr' }).waitFor();
    await page.getByLabel('Vergleichsmodell').fill('GPT-6');
    await page.getByLabel('Vergleichsmodell').blur();
    await page.locator('.toast', { hasText: 'mit GPT-6 verglichen' }).waitFor();
    await page.getByRole('button', { name: 'Standard' }).click();
    await page.locator('.toast', { hasText: 'Standard wiederhergestellt' }).waitFor();
    assert.equal(await page.getByLabel('Vergleichsmodell').inputValue(), 'Claude Opus 5.5');
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Jetzt erstellen' }).click()]);
    const pdfPath = join(work, 'bericht.pdf');
    await download.saveAs(pdfPath);
    await page.locator('.radar-report').first().waitFor();
    const report = page.locator('.radar-report').first();
    assert.match(await report.innerText(), /Vorschau/);
    assert.match(await report.innerText(), /2 Bilder/);
    assert.match(await report.innerText(), /vs\. Claude Opus 5\.5/);
    const reports = (await call('GET', '/radar/berichte')).reports;
    assert.ok(reports[0].models >= 2 && reports[0].important >= 2, JSON.stringify(reports[0]));
    // Der geplante Abendbericht: Uhrzeit erreicht → Mitteilung mit Link auf den Bericht
    await call('PUT', '/radar/prefs', { digest_time: '00:00' });
    await until(async () => (await call('GET', '/notifications')).items.find((n) => /Abendbericht vom/.test(n.text)), 'Abendbericht kommt', 60000);
    await call('PUT', '/radar/prefs', { digest_time: '21:00' });
    await page.reload();
    await page.locator('.radar-report', { hasNotText: 'Vorschau' }).first().waitFor();
    await page.locator('.toast').first().waitFor({ state: 'detached', timeout: 8000 }).catch(() => {});
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('1131-ai-radar-evening-reports');
    // For the docs (only with AEGIS_E2E_ENGLISH=1): the same report for an English reader, page 1 as a picture
    if (process.env.AEGIS_E2E_ENGLISH) {
      await call('PUT', '/sprache', { sprache: 'en' });
      const made = await call('POST', '/radar/berichte');
      await call('PUT', '/sprache', { sprache: 'de' });
      const pdf = await context.request.get(`${BASE}/api/files/${made.file_id}`);
      assert.ok(pdf.ok(), `${pdf.status()} ${JSON.stringify(made)}`);
      const { execFileSync } = await import('node:child_process');
      const { mkdirSync, writeFileSync } = await import('node:fs');
      const target = process.env.AEGIS_E2E_SHOTS || join(ROOT, 'docs/examples');
      mkdirSync(target, { recursive: true });
      writeFileSync(join(target, 'ai-radar-evening-report.pdf'), await pdf.body());
      execFileSync('pdftoppm', ['-png', '-r', '110', '-f', '1', '-l', '1', '-singlefile', join(target, 'ai-radar-evening-report.pdf'),
        join(process.env.AEGIS_E2E_SHOTS || SHOTS, '1133-evening-report-pdf-page-1')]);
    }
  });

  await step('Quellen: Zustand je Quelle, eigene Quelle hinzufügen, Takt ändern, pausieren', async () => {
    await page.goto(`${BASE}/#/radar/quellen`);
    await page.locator('.radar-group').first().waitFor();
    assert.ok(await page.locator('.radar-source').count() > 80);
    const xai = page.locator('.radar-source', { hasText: 'xAI News' });
    assert.match(await xai.innerText(), /lehnt den Abruf ab \(403\)/);
    assert.match(await page.locator('.radar-source', { hasText: 'DeepSeek-API' }).innerText(), /Schlüssel fehlt/);
    await page.getByLabel('Neue Quelle').fill('@demo_lab');
    await page.getByRole('button', { name: 'Beobachten' }).click();
    await page.locator('.toast', { hasText: '„X: @demo_lab“ wird beobachtet' }).waitFor();
    const mine = page.locator('.radar-source', { hasText: '@demo_lab' });
    assert.match(await mine.innerText(), /eigene/);
    await page.getByLabel('Neue Quelle').fill('https://www.linkedin.com/company/demo');
    await page.getByRole('button', { name: 'Beobachten' }).click();
    await page.locator('.toast.error', { hasText: 'keinen erlaubten Weg' }).waitFor();
    await page.getByLabel('Neue Quelle').fill('');
    const openrouter = page.locator('.radar-source', { hasText: 'OpenRouter' });
    await openrouter.getByLabel('Takt für OpenRouter (alle Anbieter)').selectOption('60');
    await page.waitForFunction(() => /alle 1 min/.test(document.querySelector('.radar-source')?.innerText || ''));
    await page.locator('.toast').first().waitFor({ state: 'detached', timeout: 8000 }).catch(() => {});
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('132-ki-radar-quellen');
    const xGroup = page.locator('.radar-group', { hasText: 'X-Profile' });
    await xGroup.scrollIntoViewIfNeeded();
    assert.match(await xGroup.innerText(), /von 1000 Beiträgen in diesem Monat gelesen/);
    await page.locator('.radar-group', { hasText: 'Webseiten und Changelogs' }).evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('133-ki-radar-quellen-profile');
    const decoder = page.locator('.radar-source', { hasText: 'The Decoder' });
    await decoder.locator('.switch').click();
    await page.waitForFunction(() => [...document.querySelectorAll('.radar-source.off')].some((el) => el.innerText.includes('The Decoder')));
  });

  await step('Einstellungen: Schlüssel, Stichwörter, Grenzen von X und Instagram', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=radar`);
    await page.getByRole('heading', { name: 'X-Profile' }).waitFor();
    const text = await page.locator('.page').innerText();
    assert.match(text, /ausschließlich über die offizielle API/);
    assert.match(text, /robots\.txt/);
    assert.ok(!text.includes('x-test-bearer'), 'Schlüssel dürfen nie angezeigt werden');
    await shot('134-ki-radar-einstellungen');
    await page.getByRole('heading', { name: 'X-Profile' }).evaluate((el) => el.closest('section').scrollIntoView({ block: 'start' }));
    await shot('135-ki-radar-einstellungen-profile');
  });

  await step('Handy: KI-Radar unter „Mehr“, Liste lesbar', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 14'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/radar`);
    await mobile.locator('.radar-item').first().waitFor();
    const width = await mobile.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    assert.ok(width <= 1, `Seite ist ${width}px zu breit`);
    await mobile.screenshot({ path: join(SHOTS, '136-handy-ki-radar.png'), animations: 'disabled' });
    await mobile.goto(`${BASE}/#/radar/berichte`);
    await mobile.locator('.radar-report').first().waitFor();
    const wide = await mobile.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    assert.ok(wide <= 1, `Abendberichte sind ${wide}px zu breit`);
    await mobile.screenshot({ path: join(SHOTS, '1132-handy-abendberichte.png'), animations: 'disabled' });
    await phone.close();
  });

  await step('Mitarbeitende lesen mit, verwalten aber keine Quellen', async () => {
    await call('POST', '/users', { name: 'Max Brandt', email: 'max@nordlicht.example', password: 'Nordlicht-Max-2026', role: 'mitarbeiter' });
    const other = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: 'de-DE' });
    const login = await other.request.post(`${BASE}/api/auth/login`, { data: { email: 'max@nordlicht.example', password: 'Nordlicht-Max-2026' }, headers: { Origin: BASE } });
    assert.ok(login.ok());
    const view = await other.newPage();
    await view.goto(`${BASE}/#/radar/quellen`);
    await view.locator('.radar-source').first().waitFor();
    assert.equal(await view.locator('.radar-add').count(), 0);
    assert.equal(await view.locator('.radar-source .switch').count(), 0);
    await view.goto(`${BASE}/#/radar`);
    await view.locator('.radar-item').first().waitFor();
    assert.equal(await view.getByRole('button', { name: 'Jetzt prüfen' }).count(), 0);
    await other.close();
  });

  assert.deepEqual(errors, [], `Fehler in der Browser-Konsole:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden. Screenshots: docs/screenshots/130–136, 1130–1131`);
} finally {
  await browser?.close();
  server.kill();
}
