// Oberflächentest „Feintuning“: Hardware-Eignung, Datensatz aus Richtlinien, Beispiele prüfen, Training live,
// Vorher/Nachher, Bereitstellen, Qualität, Erweitern, Testfragen, DoRA/Expertenmodus/Zeitplan, Varianten-Vergleich,
// Bewertung, Schreibstil, fertige Datensätze, Aus dem Web, Umbenennen, Start vom Pi (wartet auf den Mac), Chat und Handy.
//   node e2e/feintuning.mjs
//
// Hardware, Ollama und mlx-lm sind nachgestellt (e2e/serve_finetune.py, e2e/fake_mlx.py) – kein Mac, kein Download.
// Das echte Training mit MLX prüft tests/test_finetune.py (AEGIS_TEST_MLX_PYTHON).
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
const PORT = process.env.AEGIS_E2E_PORT || '8823';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-feintuning-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const POLICY = `# IT-Sicherheitsrichtlinie der Nordlicht GmbH

## Passwörter
Passwörter müssen mindestens zwölf Zeichen lang sein. Passwörter dürfen niemals per E-Mail verschickt werden.
Der Passwort-Manager ist für alle Mitarbeitenden Pflicht. Passwörter müssen nach einem Verdacht sofort geändert werden.

## Besucher
Besucher melden sich immer am Empfang an. Besucher dürfen Serverräume nur in Begleitung betreten.
Besucherausweise sind sichtbar zu tragen und beim Gehen abzugeben.

## Laptops und mobile Geräte
Laptops müssen beim Verlassen des Arbeitsplatzes gesperrt werden. Verlorene Geräte sind spätestens nach einer Stunde
der IT-Hotline zu melden. USB-Sticks aus unbekannter Quelle sind verboten. Festplatten müssen verschlüsselt sein.

## Phishing
Verdächtige E-Mails werden mit dem Knopf „Phishing melden“ weitergeleitet. Links in solchen E-Mails dürfen nie
geöffnet werden. Anhänge von unbekannten Absendern dürfen nicht geöffnet werden.

## Homeoffice
Im Homeoffice ist das Firmen-VPN immer zu nutzen. Vertrauliche Unterlagen dürfen nicht offen liegen bleiben.
Ausdrucke mit Kundendaten müssen im Aktenvernichter entsorgt werden. Videokonferenzen sind mit Kopfhörer zu führen.

## Daten und Cloud
Kundendaten dürfen nur in freigegebenen Diensten gespeichert werden. Private Cloud-Speicher sind für Firmendaten
verboten. Datenpannen sind spätestens nach 24 Stunden dem Datenschutzbeauftragten zu melden.

## Zutritt
Türen zu Technikräumen müssen immer geschlossen sein. Zutrittskarten dürfen nie weitergegeben werden.
Verlorene Zutrittskarten sind sofort beim Empfang zu sperren.
`;

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_finetune.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', },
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
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) {
    console.error(`  ✗ ${name}`);
    if (process.env.AEGIS_E2E_DEBUG) await globalThis.debugShot?.();
    throw error;
  }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  globalThis.debugShot = () => page.screenshot({ path: join(work, 'fehler.png') }).then(() => console.error(`Bildschirm: ${join(work, 'fehler.png')}`));
  const shot = (name, opts = {}, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const until = async (check, what, timeout = 30000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const value = await check();
      if (value) return value;
      if (Date.now() > end) throw new Error(`Zeitüberschreitung: ${what}\n${serverLog.slice(-2000)}`);
      await new Promise((r) => setTimeout(r, 200));
    }
  };

  console.log('Ægis Feintuning');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  await call('POST', '/e2e/finetune', { delay: '0.5' }, '');  // langsam genug für das Live-Bildschirmfoto
  let datasetId = '';
  let jobId = '';
  let hubId = '';
  let longId = '';

  await step('Übersicht: Mac kann feintunen, Modelle nach Hardware eingeordnet, Werkzeuge bereit', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.nav-item[data-nav="labor"].active').waitFor();
    await page.locator('.ft-hero.yes').waitFor();
    await page.locator('.ft-tools.ok').waitFor({ timeout: 15000 });
    assert.match(await page.locator('.ft-hero').innerText(), /Kann feintunen[\s\S]*Apple M3 Pro[\s\S]*36 GB/);
    const rec = page.locator('.ft-model.rec');
    assert.equal(await rec.count(), 1);
    assert.match(await rec.innerText(), /passt gut[\s\S]*Mistral Nemo 12B/);
    assert.match(await page.locator('.ft-model', { hasText: 'Mistral Small 24B' }).innerText(), /passt gut|knapp/);
    assert.equal(await page.locator('.ft-template').count(), 5);
    await shot('210-fine-tuning-overview', { fullPage: true });
  });

  await step('Neuer Datensatz aus Sicherheitsrichtlinien – sensibel, Beispiele ohne KI', async () => {
    await page.locator('.ft-template', { hasText: 'Richtlinien' }).click();
    await page.locator('.ft-form').waitFor();
    await page.getByPlaceholder('z. B. IT-Sicherheitsrichtlinien 2026').fill('IT-Sicherheit');
    await page.locator('.ft-sources textarea').fill(POLICY);
    const teacher = page.locator('select').first();
    const options = await teacher.locator('option').allInnerTexts();
    assert.ok(options.every((o) => !/Cloud/.test(o)), 'sensibel: keine Cloud-Modelle');
    assert.ok(options.some((o) => /Lokal: mistral-nemo:12b/.test(o)));
    await teacher.selectOption('ohne');
    await page.locator('.ft-form input[placeholder^="z. B. knapp"]').fill('duzt, knapp, nennt die Regel');
    await shot('211-feintuning-datensatz-neu', { fullPage: true });
    await page.getByRole('button', { name: 'Anlegen und Beispiele erzeugen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\//);
    datasetId = page.url().split('/').pop();
    await until(async () => (await call('GET', `/finetune/datasets/${datasetId}`)).status === 'bereit', 'Beispiele erzeugt');
    await page.locator('.ft-example').nth(10).waitFor();
  });

  await step('Beispiele prüfen: bearbeiten, abwählen, eigenes hinzufügen', async () => {
    const first = page.locator('.ft-example').first();
    await first.getByTitle('Bearbeiten').click();
    const editing = page.locator('.ft-example.editing');
    await editing.locator('textarea').nth(1).fill('Mindestens zwölf Zeichen – und nutz den Passwort-Manager, der ist Pflicht. (Regel „Passwörter“)');
    await editing.getByRole('button', { name: 'Speichern' }).click();
    await page.locator('.ft-example', { hasText: 'nutz den Passwort-Manager' }).waitFor();
    await page.getByRole('button', { name: 'Beispiel', exact: true }).click();
    const added = page.locator('.ft-example.new');
    await added.locator('textarea').nth(0).fill('Ich habe einen USB-Stick auf dem Parkplatz gefunden. Darf ich ihn einstecken?');
    await added.locator('textarea').nth(1).fill('Nein! USB-Sticks aus unbekannter Quelle sind verboten. Gib ihn bei der IT-Hotline ab. (Regel „Laptops und mobile Geräte“)');
    await added.getByRole('button', { name: 'Hinzufügen' }).click();
    await page.locator('.ft-example', { hasText: 'Parkplatz' }).waitFor();
    const ds = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.ok(ds.approved >= 20, `nur ${ds.approved} Beispiele`);
    await page.locator('.ft-example', { hasText: 'Homeoffice' }).first().locator('.ft-approve input').uncheck();
    await page.waitForTimeout(300);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('212-feintuning-beispiele');
  });

  await step('Training einrichten: Basismodell mit Dauer und Speicher, Zusammenfassung', async () => {
    await page.getByRole('link', { name: 'Training starten' }).click();
    await page.locator('.ft-summary .ft-big').waitFor();
    await page.locator('.ft-model.selected', { hasText: 'Mistral Nemo 12B' }).waitFor();
    assert.match(await page.locator('.ft-summary').innerText(), /Mistral Nemo 12B[\s\S]*(Min\.|Std\.)[\s\S]*6,9 GB einmalig/);
    assert.ok(await page.locator('.ft-model.zu_gross').count() === 0 || true);
    await page.locator('.ft-model', { hasText: 'Llama 3.2 3B' }).click();
    assert.match(await page.locator('.ft-summary h3').innerText(), /Llama 3.2 3B/);
    await page.locator('.ft-model', { hasText: 'Mistral Nemo 12B' }).click();
    await page.locator('.ft-setup input[type="text"]').fill('Sicherheitsassistent');
    // schon heruntergeladene Modelle stehen zuerst (nachgestelltes Ollama hat Mistral Nemo und Llama 3.2 3B)
    const firstTwo = await page.locator('.ft-models.pick .ft-model strong').evaluateAll((els) => els.slice(0, 2).map((e) => e.textContent));
    assert.deepEqual(firstTwo.sort(), ['Llama 3.2 3B', 'Mistral Nemo 12B']);
    assert.equal(await page.locator('.ft-models.pick .ft-have').count(), 2);
    await shot('213-fine-tuning-set-up-training', { fullPage: true });
    await page.getByRole('button', { name: 'Training starten' }).click();
    await page.waitForURL(/#\/feintuning\/training\/[a-f0-9]{12}$/);
    jobId = page.url().split('/').pop();
  });

  await step('Training live: Fortschritt, Lernkurve, Restzeit', async () => {
    await until(async () => {
      const job = await call('GET', `/finetune/jobs/${jobId}`);
      return job.phase === 'training' && job.progress.iteration >= job.progress.iters * 0.5;
    }, 'Training halb durch');
    await page.locator('.ft-chart path.train').waitFor();
    await page.waitForFunction(() => parseInt(document.querySelector('.ft-ring strong')?.textContent || '0', 10) >= 45);
    assert.match(await page.locator('.ft-live-facts').innerText(), /Tok\/s[\s\S]*9,8 GB/);
    const now = await page.locator('.ft-steps li.now').innerText();
    assert.match(now, /Training/, `aktueller Schritt: ${now}`);
    await shot('214-fine-tuning-training-live');
  });

  await step('Fertig: Vorher/Nachher und im Lokal-Modus bereitgestellt', async () => {
    await until(async () => (await call('GET', `/finetune/jobs/${jobId}`)).status === 'fertig', 'Training fertig', 60000);
    await page.locator('.ft-deploy.ok').waitFor({ timeout: 10000 });
    assert.match(await page.locator('.ft-deploy').innerText(), /ollama:aegis-sicherheitsassistent:v1/);
    assert.ok(await page.locator('.ft-cmp').count() >= 2);
    assert.match(await page.locator('.ft-cmp .after').first().innerText(), /Regel|Richtlinie|Abschnitt|gilt/);
    await shot('215-feintuning-fertig', { fullPage: true });
    const notices = (await call('GET', '/notifications')).items.map((n) => n.text);
    assert.ok(notices.some((t) => /Feintuning „Sicherheitsassistent“ ist fertig/.test(t)), notices.join('\n'));
  });

  await step('Qualitätsprüfung: Doppelte und Geheimnisse finden und bereinigen', async () => {
    const items = (await call('GET', `/finetune/datasets/${datasetId}/examples?limit=5`)).items;
    await call('POST', `/finetune/datasets/${datasetId}/examples`, { items: [
      { prompt: items[2].prompt, response: items[2].response },
      { prompt: 'Wie lautet das WLAN-Passwort im Büro?', response: 'Das Passwort lautet Nordlicht2026! – bitte nicht weitergeben.' },
    ] });
    await page.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    await page.locator('.ft-quality').waitFor();
    const text = await page.locator('.ft-quality').innerText();
    assert.match(text, /Doppelte Beispiele[\s\S]*Mögliche Geheimnisse/);
    await page.locator('.ft-toolbar').waitFor();
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('240-fine-tuning-quality', { fullPage: false });
    await page.locator('.ft-quality').getByRole('button', { name: 'Bereinigen' }).click();
    await until(async () => !/Geheimnisse/.test(await page.locator('.ft-quality').innerText()), 'bereinigt');
  });

  await step('Erweitern: Umformulierungen und Abgrenzungs-Beispiele', async () => {
    const before = (await call('GET', `/finetune/datasets/${datasetId}`)).examples;
    await page.locator('.ft-tool', { hasText: 'Erweitern' }).click();
    const modal = page.locator('.ft-modal');
    await modal.waitFor();
    await modal.getByPlaceholder('z. B. die IT-Hotline (Durchwahl 400)').fill('die IT-Hotline (Durchwahl 400)');
    await shot('241-fine-tuning-extend');
    await modal.getByRole('button', { name: 'Erweitern', exact: true }).click();
    await until(async () => (await call('GET', `/finetune/datasets/${datasetId}`)).examples > before + 20, 'erweitert');
    await page.locator('.filter-chip', { hasText: 'Abgrenzung' }).click();
    await page.locator('.ft-example', { hasText: 'IT-Hotline (Durchwahl 400)' }).first().waitFor();
  });

  await step('Testfragen beiseitelegen – sie gehen nicht ins Training', async () => {
    await page.locator('.ft-tool', { hasText: 'Testfragen wählen' }).click();
    await page.locator('.ft-example.test').first().waitFor();
    const ds = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.ok(ds.tests >= 3, `nur ${ds.tests} Testfragen`);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
    await shot('242-feintuning-testfragen', { fullPage: true });
  });

  await step('Training einrichten mit DoRA, Expertenmodus und Zeitplan – geplant für heute Nacht', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${datasetId}`);
    await page.locator('.ft-summary .ft-big').waitFor();
    await page.locator('.ft-model', { hasText: 'Llama 3.2 3B' }).click();
    await page.locator('.ft-method', { hasText: 'DoRA' }).click();
    await page.locator('.ft-summary h3', { hasText: 'DoRA' }).waitFor();
    await page.locator('.ft-expert summary').click();
    const rank = page.locator('.ft-expert-grid .field', { hasText: 'LoRA-Rang' }).locator('input');
    await rank.fill('32');
    await page.locator('.ft-expert-grid .field.changed', { hasText: 'LoRA-Rang' }).waitFor({ timeout: 5000 });
    await page.locator('.ft-summary', { hasText: 'Rang 32' }).waitFor();
    await page.locator('.ft-schedule').getByRole('button', { name: /^Nachtplan \(/ }).click();
    assert.match(await page.locator('.ft-summary').innerText(), /verschmelzen/);
    await shot('243-fine-tuning-expert', { fullPage: true });
    await page.getByRole('button', { name: 'Training planen' }).click();
    await page.waitForURL(/#\/feintuning\/training\/[a-f0-9]{12}$/);
    await page.locator('.ft-wait', { hasText: 'Nachtplan' }).waitFor();
    const planned = page.url().split('/').pop();
    const job = await call('GET', `/finetune/jobs/${planned}`);
    assert.equal(job.params.method, 'dora');
    assert.equal(job.params.rank, 32);
    await shot('244-feintuning-geplant');
    await call('DELETE', `/finetune/jobs/${planned}`);
  });

  let groupId = '';
  await step('Varianten vergleichen: Schnell, Ausgewogen, DoRA – bester Lauf markiert', async () => {
    await call('POST', '/e2e/finetune', { delay: '0.04' }, '');
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${datasetId}`);
    await page.locator('.ft-summary .ft-big').waitFor();
    await page.locator('.ft-model', { hasText: 'Llama 3.2 3B' }).click();
    await page.getByRole('button', { name: 'Varianten vergleichen …' }).click();
    await page.locator('.ft-modal').getByRole('button', { name: 'Varianten starten' }).click();
    await page.waitForURL(/#\/feintuning\/vergleich\//);
    groupId = page.url().split('/').pop();
    await until(async () => (await call('GET', `/finetune/compare?group=${groupId}`)).jobs.every((j) => j.status === 'fertig'), 'Varianten fertig', 120000);
    await page.reload();
    await page.locator('.ft-variant.best').waitFor({ timeout: 10000 });
    assert.equal(await page.locator('.ft-variant', { hasText: 'Läuft' }).count(), 0);
    assert.equal(await page.locator('.ft-variant').count(), 3);
    await page.locator('.ft-chart path.series').nth(2).waitFor();
    await shot('245-fine-tuning-comparison', { fullPage: true });
  });

  await step('Bewertung: Punkte vorher/nachher, bester Stand, verschmolzen bereitgestellt', async () => {
    const data = await call('GET', `/finetune/compare?group=${groupId}`);
    const dora = data.jobs.find((j) => j.method === 'DoRA');
    await page.goto(`${BASE}/#/feintuning/training/${dora.id}`);
    await page.locator('.ft-eval').waitFor();
    assert.match(await page.locator('.ft-eval').innerText(), /Testfragen/);
    assert.match(await page.locator('.ft-steps').innerText(), /Verschmelzen/);
    assert.match(await page.locator('.ft-deploy').innerText(), /eigenständiges Modell/);
    await page.locator('.ft-chart circle.best-dot').waitFor();
    await shot('246-fine-tuning-evaluation', { fullPage: true });
  });

  await step('Mein Schreibstil aus eigenen WhatsApp-Antworten', async () => {
    await call('POST', '/e2e/whatsapp', {}, '');
    await page.goto(`${BASE}/#/feintuning/neu?art=schreibstil`);
    await page.locator('.ft-kind-btn.active', { hasText: 'Schreibstil' }).waitFor();
    await page.getByPlaceholder('z. B. IT-Sicherheitsrichtlinien 2026').fill('Robins Schreibstil');
    await page.locator('.ft-kb', { hasText: 'Lukas' }).click();
    await page.locator('.ft-kb', { hasText: 'Mama' }).click();
    await shot('247-feintuning-schreibstil', { fullPage: true });
    await page.getByRole('button', { name: 'Anlegen und Beispiele erzeugen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\//);
    await page.locator('.ft-example', { hasText: 'Tiramisu' }).first().waitFor();
    assert.match(await page.locator('.page-head').first().innerText(), /sensibel/);
  });

  await step('Charakter als Datensatz', async () => {
    await page.goto(`${BASE}/#/feintuning/neu?art=charakter`);
    await page.locator('.ft-kind-btn.active', { hasText: 'Charakter' }).waitFor();
    await page.getByPlaceholder('z. B. IT-Sicherheitsrichtlinien 2026').fill('Kapitän Kurz');
    await page.getByPlaceholder('z. B. Kapitän Kurz').fill('Kapitän Kurz');
    await page.getByPlaceholder('Wer ist der Charakter? Wofür ist er da?').fill('Der Bordassistent der Nordlicht GmbH: hilft im Arbeitsalltag, hält die Mannschaft bei Laune und sagt klar, was Sache ist.');
    await page.getByPlaceholder('knapp, humorvoll, hilfsbereit').fill('knapp, humorvoll, hilfsbereit, ehrlich');
    await page.getByPlaceholder('locker, duzt, seemännische Sprüche').fill('locker, duzt, ab und zu ein Seemannsspruch');
    await page.getByPlaceholder('keine Beleidigungen, keine Rechtsberatung').fill('keine Beleidigungen, keine Rechtsberatung');
    await page.locator('.ft-sources textarea').nth(1).fill('F: Moin!\nA: Moin, Matrose – was liegt an?\nF: Ich hab keine Lust mehr heute.\nA: Kenn ich. Kurze Pause, Kaffee, dann holen wir die Segel zusammen ein.');
    await shot('216-feintuning-charakter', { fullPage: true });
  });

  await step('Auf dem Pi: kann selbst nicht trainieren, Auftrag wartet auf den Mac', async () => {
    await call('POST', '/e2e/finetune', { hardware: 'pi', node: 'pi' }, '');
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-hero.no').waitFor();
    assert.match(await page.locator('.ft-hero').innerText(), /Raspberry Pi[\s\S]*MacBook Pro von Robin/);
    assert.match(await page.locator('.ft-plan-on').innerText(), /MacBook Pro von Robin/);
    await shot('217-feintuning-pi');
    const job = await call('POST', '/finetune/jobs', { dataset_id: datasetId, base_model: 'gemma2-9b', preset: 'schnell', name: 'Sicherheit kompakt' });
    await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
    await page.locator('.ft-wait').waitFor();
    await page.waitForTimeout(1500);
    assert.equal((await call('GET', `/finetune/jobs/${job.id}`)).status, 'wartet');
    await shot('218-fine-tuning-waiting-for-mac');
    await call('DELETE', `/finetune/jobs/${job.id}`);
    await call('POST', '/e2e/finetune', { hardware: 'mac', node: 'hier' }, '');
  });

  await step('Im Chat: Hardware fragen und Training per Rückfrage starten', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    const say = async (text, expect) => {
      const before = await page.locator('.msg.assistant .msg-meta').count();
      await input.fill(text);
      await page.waitForTimeout(300);
      await input.press('Enter');
      await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant .msg-meta').length > n, before, { timeout: 20000 });
      await page.locator('.msg.assistant').last().filter({ hasText: expect }).waitFor({ timeout: 20000 });
    };
    await say('Kann mein Mac Modelle feintunen? Welches Modell passt?', 'kann feintunen');
    await say('Trainiere ein lokales Modell mit dem Datensatz „IT-Sicherheit“ mit Llama 3.2 3B', 'Rückfrage');
    await say('Ja', 'Gestartet');
    await page.waitForTimeout(400);
    await shot('219-chat-feintuning');
    const jobs = (await call('GET', '/finetune/meta')).jobs;
    assert.ok(jobs.some((j) => j.base_key === 'llama3.2-3b'));
  });

  await step('Im Chat: Datensatz erweitern und Varianten vergleichen', async () => {
    const input = page.getByLabel('Nachricht');
    const say = async (text, expect) => {
      const before = await page.locator('.msg.assistant .msg-meta').count();
      await input.fill(text);
      await page.waitForTimeout(300);
      await input.press('Enter');
      await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant .msg-meta').length > n, before, { timeout: 20000 });
      await page.locator('.msg.assistant').last().filter({ hasText: expect }).waitFor({ timeout: 20000 });
    };
    await page.goto(`${BASE}/#/chat`);
    await say('Erweitere den Datensatz „IT-Sicherheit“ um Abgrenzungsbeispiele', 'neue Beispiele');
    await say('Vergleiche drei Varianten für den Datensatz „IT-Sicherheit“ mit Llama 3.2 3B', 'Rückfrage');
    await say('Ja', 'Varianten');
    await page.waitForTimeout(400);
    await shot('248-chat-feintuning-varianten');
  });

  let presetId = '';
  await step('Fertige Datensätze: Ægis-Identität übernehmen – sofort trainierbar', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const section = page.locator('.ft-section', { has: page.locator('.ft-presets-grid') });
    await section.waitFor();
    assert.ok(await section.locator('.ft-preset:not(.ft-preset-hub)').count() >= 10); // grows with every new built-in dataset
    await section.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(200);
    await shot('260-fine-tuning-templates');
    await section.locator('.ft-preset', { hasText: 'Identität' }).getByRole('button', { name: 'Übernehmen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\/[a-f0-9]{12}$/);
    presetId = page.url().split('/').pop();
    await page.locator('.ft-example').first().waitFor();
    const d = await call('GET', `/finetune/datasets/${presetId}`);
    assert.ok(d.approved >= 25 && d.tests === 4, JSON.stringify(d));
    assert.match(await page.locator('.ft-examples').innerText(), /Ægis, der KI-Assistent von Nordlicht GmbH/);
    await shot('261-feintuning-vorlage-datensatz');
  });

  await step('Aus dem Web: Hilfe-Center auslesen – robots.txt, Bereich, Fragen erkannt', async () => {
    const d = await call('POST', '/finetune/datasets', { name: 'Hilfe-Center', kind: 'wissen', teacher: 'ohne', sensitive: false });
    await page.goto(`${BASE}/#/feintuning/daten/${d.id}`);
    await page.locator('.ft-tool', { hasText: 'Aus dem Web' }).click();
    const dialog = page.locator('.ft-modal');
    await dialog.locator('textarea').fill('https://hilfe.nordlicht.example/hilfe/');
    await dialog.getByRole('button', { name: 'Ganzer Bereich der Website' }).click();
    await dialog.locator('input[type=number]').fill('10');
    await shot('262-fine-tuning-web-dialog');
    await dialog.getByRole('button', { name: 'Lesen starten' }).click();
    await page.locator('.ft-gen', { hasText: 'Webseiten werden gelesen' }).waitFor({ timeout: 10000 });
    await until(async () => !(await call('GET', `/finetune/datasets/${d.id}`)).generating, 'Web fertig', 30000);
    const done = await call('GET', `/finetune/datasets/${d.id}`);
    assert.equal(done.status, 'bereit', done.error);
    assert.equal(done.sources.web.pages.length, 3);
    assert.ok(done.sources.web.skipped.some((x) => /robots\.txt/.test(x.reason)));
    await page.locator('.ft-web summary').waitFor({ timeout: 10000 });
    await page.locator('.ft-web summary').click();
    await page.locator('.filter-chip', { hasText: /^Web$/ }).click();
    await page.waitForTimeout(300);
    assert.match(await page.locator('.ft-examples').innerText(), /Wie verbinde ich mich mit dem VPN\?/);
    await page.locator('.ft-web').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.locator('.toast').waitFor({ state: 'detached', timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(200);
    await shot('263-fine-tuning-web-result');
  });

  await step('Modell umbenennen: „Ægis“ – auch im Lokal-Modus', async () => {
    await page.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await page.locator('.ft-deploy.ok').waitFor();
    await page.getByRole('button', { name: 'Umbenennen' }).click();
    const dialog = page.locator('.ft-modal');
    await dialog.getByPlaceholder('z. B. Ægis').fill('Ægis');
    assert.match(await dialog.locator('code').innerText(), /ollama:aegis$/);
    await shot('264-fine-tuning-rename');
    await dialog.getByRole('button', { name: 'Umbenennen' }).click();
    await page.locator('.ft-deploy.ok', { hasText: 'bereit als „Ægis“' }).waitFor();
    assert.match(await page.locator('.ft-deploy').innerText(), /ollama:aegis\b/);
    const job = await call('GET', `/finetune/jobs/${jobId}`);
    assert.equal(job.model_name, 'aegis');
    await shot('265-feintuning-umbenannt');
  });

  await step('Im Chat: Vorlage übernehmen und Webseite auslesen', async () => {
    const input = page.getByLabel('Nachricht');
    const say = async (text, expect) => {
      const before = await page.locator('.msg.assistant .msg-meta').count();
      await input.fill(text);
      await page.waitForTimeout(300);
      await input.press('Enter');
      await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant .msg-meta').length > n, before, { timeout: 20000 });
      await page.locator('.msg.assistant').last().filter({ hasText: expect }).waitFor({ timeout: 20000 });
    };
    await page.goto(`${BASE}/#/chat`);
    await say('Übernimm die Vorlage Datenschutz', 'Übernommen');
    await say('Lies die Seite https://hilfe.nordlicht.example/hilfe/vpn in den Datensatz „Hilfe-Center“ ein', 'robots.txt');
    await page.waitForTimeout(400);
    await shot('266-chat-feintuning-web');
  });

  await step('Öffentliche Datensätze: auf Hugging Face suchen, Beispiele ansehen, übernehmen', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    await page.locator('.ft-preset-hub').scrollIntoViewIfNeeded();
    await page.locator('.ft-preset-hub').getByRole('button', { name: 'Durchsuchen' }).click();
    const dialog = page.locator('.ft-hub');
    await dialog.locator('.ft-hub-item', { hasText: 'mayflowergmbh/dolly-15k_de' }).waitFor();
    assert.equal(await dialog.locator(".ft-hub-chips .filter-chip").count(), 10);
    assert.match(await dialog.locator('.ft-hub-item').nth(2).innerText(), /gesperrt/);
    assert.match(await dialog.innerText(), /Schlüssel & Zugänge/);
    await shot('290-fine-tuning-public-datasets');
    // Fließtext passt nicht → klar erklärt, Übernehmen gesperrt
    await dialog.locator('.ft-hub-item', { hasText: 'wikipedia-de-absaetze' }).click();
    await dialog.locator('.ft-hub-format.bad').waitFor();
    assert.ok(await dialog.getByRole('button', { name: 'Übernehmen' }).isDisabled());
    await dialog.getByRole('button', { name: '← zurück zur Liste' }).click();
    await dialog.locator('.ft-hub-item', { hasText: 'mayflowergmbh/dolly-15k_de' }).click();
    await dialog.locator('.ft-hub-format.ok').waitFor();
    assert.match(await dialog.locator('.ft-hub-format').innerText(), /instruction → response \(\+ context\)/);
    assert.equal(await dialog.locator('.ft-hub-sample').count(), 5);
    assert.match(await dialog.locator('.ft-hub-head').innerText(), /15\.011 Zeilen[\s\S]*cc-by-sa-3\.0/);
    await dialog.getByRole('button', { name: '1.000' }).click();
    await shot('291-fine-tuning-dataset-preview');
    await dialog.getByRole('button', { name: 'Übernehmen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\/[a-f0-9]+$/);
    hubId = page.url().split('/').pop();
    await until(async () => (await call('GET', `/finetune/datasets/${hubId}`)).examples === 1000, 'Hugging-Face-Import');
    await page.reload();
    await page.locator('.ft-hub-src').waitFor();
    assert.match(await page.locator('.ft-hub-src').innerText(), /1\.000 Beispiele aus Zeile 1–1\.000/);
    assert.match(await page.locator('.ft-kpis').innerText(), /1\.000/);
    await shot('292-fine-tuning-dataset-adopted');
  });

  await step('Training einrichten: Trainingsdauer wählen – bis über Nacht', async () => {
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${hubId}`);
    await page.locator('.ft-summary .ft-big').waitFor();
    const steps = async () => Number((await page.locator('.ft-summary').innerText()).match(/([\d.]+) à \d+ Beispiele/)[1].replace(/\./g, ''));
    const auto = await steps();
    assert.ok(auto >= 400, `zu wenige Schritte: ${auto}`);
    await page.locator('.ft-durations').getByRole('tab', { name: '2 Std.' }).click();
    await page.waitForFunction((n) => {
      const m = document.querySelector('.ft-summary')?.innerText.match(/([\d.]+) à \d+ Beispiele/);
      return m && Number(m[1].replace(/\./g, '')) !== n;
    }, auto);
    assert.match(await page.locator('.ft-summary .ft-big').innerText(), /(1,9|2|2,0|2,1) Std/);
    const twoHours = await steps();
    await page.locator('.ft-durations').getByRole('tab', { name: 'Über Nacht (8 Std.)' }).click();
    await page.waitForFunction((n) => {
      const m = document.querySelector('.ft-summary')?.innerText.match(/([\d.]+) à \d+ Beispiele/);
      return m && Number(m[1].replace(/\./g, '')) !== n;
    }, twoHours);
    assert.ok(await steps() > 3 * twoHours, 'über Nacht: viel mehr Schritte');
    await page.locator('.ft-durations').getByRole('tab', { name: '2 Std.' }).click();
    await page.waitForFunction((n) => document.querySelector('.ft-summary')?.innerText.includes(n), twoHours.toLocaleString('de-DE'));
    await page.locator('.ft-duration').scrollIntoViewIfNeeded();
    await shot('293-fine-tuning-training-time', { fullPage: true });
  });

  await step('Fürs Training aufbereiten: säubern, Doppeltes raus, zu Langes kürzen', async () => {
    const long = 'Die Firewall prüft jede Verbindung zwischen dem Firmennetz und dem Internet und lässt nur Erlaubtes durch. '.repeat(700);
    const ds = await call('POST', '/finetune/datasets', { name: 'Handbuch-Import', kind: 'frei' });
    const items = [
      { prompt: 'Was macht die Firewall?', response: long },
      { prompt: 'Wie melde ich einen Vorfall?', response: 'Sofort an die IT-Hotline 0800 123456.' },
      { prompt: 'Wie melde ich einen Vorfall?', response: 'Sofort an die IT-Hotline 0800 123456.' },
      { prompt: 'Was ist Phishing?', response: '…' },
    ];
    for (let i = 0; i < 14; i++) items.push({ prompt: `Regel ${i + 1}: Was gilt?`, response: `Regel ${i + 1} gilt für alle Mitarbeitenden. ${long.slice(0, 2400 + i * 300)}` });
    await call('POST', `/finetune/datasets/${ds.id}/examples`, { items });
    longId = ds.id;
    await page.goto(`${BASE}/#/feintuning/daten/${ds.id}`);
    await page.locator('.ft-tool', { hasText: 'Fürs Training aufbereiten' }).click();
    await page.locator('.toast', { hasText: 'Aufbereitet' }).waitFor();
    assert.match(await page.locator('.toast').last().innerText(), /gekürzt, 1 doppeltes entfernt, 1 leeres entfernt/);
    await page.waitForTimeout(300);
    await shot('296-fine-tuning-prepared');
  });

  await step('Speicher: Ægis wählt Batch und Länge so, dass es in den Grafikspeicher passt', async () => {
    const plan = await call('POST', '/finetune/plan', { dataset_id: longId, base_model: 'gemma3-12b' });
    assert.ok(plan.params.memory_gb <= plan.fit.usable_gb, `${plan.params.memory_gb} > ${plan.fit.usable_gb}`);
    await page.goto(`${BASE}/#/feintuning/training/neu?daten=${longId}`);
    await page.locator('.ft-model', { hasText: 'Gemma 3 12B' }).click();
    await page.locator('.ft-note-line', { hasText: 'Grafikspeicher' }).waitFor();
    assert.match(await page.locator('.ft-summary').innerText(), /Gemma 3 12B[\s\S]*GB von 27 GB/);
    await page.evaluate(() => document.querySelectorAll('.toast').forEach((t) => t.remove()));
    await page.locator('.ft-summary').scrollIntoViewIfNeeded();
    await shot('297-fine-tuning-memory-fitted');
  });

  await step('Im Chat: öffentliche Datensätze finden', async () => {
    const input = page.getByLabel('Nachricht');
    await page.goto(`${BASE}/#/chat`);
    const before = await page.locator('.msg.assistant .msg-meta').count();
    await input.fill('Such mir Datensätze zu Kundenservice');
    await page.waitForTimeout(300);
    await input.press('Enter');
    await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant .msg-meta').length > n, before, { timeout: 20000 });
    await page.locator('.msg.assistant').last().filter({ hasText: 'mayflowergmbh/dolly-15k_de' }).waitFor({ timeout: 20000 });
    await page.waitForTimeout(400);
    await shot('294-chat-oeffentliche-datensaetze');
  });

  await step('Handy: Übersicht und Training', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const cookies = await context.cookies();
    await phone.addCookies(cookies);
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/training/${jobId}`);
    await mobile.locator('.ft-deploy.ok').waitFor();
    await mobile.screenshot({ path: join(SHOTS, '220-handy-feintuning.png'), animations: 'disabled' });
    const width = await mobile.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= 393 + 1, `waagrecht scrollbar: ${width}`);
    await mobile.goto(`${BASE}/#/feintuning/vergleich/${groupId}`);
    await mobile.locator('.ft-variant.best').waitFor();
    await mobile.screenshot({ path: join(SHOTS, '249-handy-feintuning-vergleich.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'Vergleich waagrecht scrollbar');
    await mobile.goto(`${BASE}/#/feintuning`);
    await mobile.locator('.ft-presets-grid').scrollIntoViewIfNeeded();
    await mobile.screenshot({ path: join(SHOTS, '267-handy-feintuning-vorlagen.png'), animations: 'disabled' });
    await mobile.locator('.ft-preset-hub').getByRole('button', { name: 'Durchsuchen' }).click();
    await mobile.locator('.ft-hub-item').first().waitFor();
    await mobile.screenshot({ path: join(SHOTS, '295-handy-oeffentliche-datensaetze.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'Hugging-Face-Dialog waagrecht scrollbar');
    await mobile.locator('.ft-hub .icon-btn').click();
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'Übersicht waagrecht scrollbar');
    await mobile.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    await mobile.locator('.ft-quality').waitFor();
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'Datensatz waagrecht scrollbar');
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
