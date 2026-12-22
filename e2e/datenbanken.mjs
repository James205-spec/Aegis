// Oberflächentest „Datenbank-Routing“: Ægis nimmt nur die Wissensdatenbank, die zur Person im Chat passt,
// Kontakte lassen sich an Datenbanken knüpfen, erstellte Dokumente landen in der passenden Datenbank.
//   node e2e/datenbanken.mjs        (Screenshots 180–187)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8836';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-routing-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.005', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

// WhatsApp-Exporte von Mama und Lukas (dieselben Testdaten wie tests/social_fixtures.py)
execFileSync(PYTHON, ['-c', `
import os, sys
sys.path.insert(0, os.getcwd())
from tests import social_fixtures as fx
for key, make in (('mama', fx.mama_export), ('lukas', fx.lukas_export)):
    name, data = make()
    open(os.path.join(sys.argv[1], key + '.txt'), 'wb').write(data)`, work], { cwd: ROOT });

const MAMA_NOTES = 'Notizen zu Mama\n\nMama mag Rosen, Kreuzworträtsel und Lasagne. Mama hat am 3. Mai Geburtstag. '
  + 'Zum Geburtstag wünscht sich Mama einen Ausflug an den Bodensee. Ihre Lieblingsfarbe ist Blau.';
const HANDBOOK = 'Mitarbeiterhandbuch\n\nAlle Mitarbeitenden haben Anspruch auf 30 Tage Urlaub pro Kalenderjahr. '
  + 'Urlaubsanträge müssen zwei Wochen vorher eingereicht werden.';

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
  const context = await browser.newContext({ viewport: { width: 1480, height: 940 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const api = context.request;
  const shot = async (name, target = page) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(400);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const call = async (method, path, data) => {
    const response = await api.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const upload = async (kbId, name, text) => {
    const response = await api.post(`${BASE}/api/kb/${kbId}/documents`, { headers: { Origin: BASE }, multipart: { files: { name, mimeType: 'text/plain', buffer: Buffer.from(text) } } });
    assert.equal(response.status(), 200, await response.text());
  };
  const indexed = async (kbId) => {
    for (let i = 0; i < 100; i += 1) {
      const { documents } = await call('GET', `/kb/${kbId}/documents`);
      if (documents.length && documents.every((d) => d.status === 'indexiert')) return documents;
      await page.waitForTimeout(100);
    }
    throw new Error('Indexierung dauert zu lange');
  };
  const importChat = async (file, title, relation) => {
    const preview = await (await api.post(`${BASE}/api/whatsapp/import`, { headers: { Origin: BASE }, multipart: { file: { name: title, mimeType: 'text/plain', buffer: readFileSync(join(work, file)) } } })).json();
    const done = await api.post(`${BASE}/api/whatsapp/import/${preview.token}`, { headers: { Origin: BASE }, data: { me_name: 'Robin', relation } });
    assert.equal(done.status(), 200, await done.text());
  };
  const flat = async (loc) => (await loc.innerText()).replace(/\s+/g, ' ');
  const askInChat = async (text) => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.locator('textarea').first();
    await input.waitFor();
    await input.fill(text);
    await input.press('Enter');
    await page.locator('.msg.assistant .msg-meta').last().waitFor({ timeout: 20000 });
    await page.waitForTimeout(300);
  };

  console.log('Ægis Datenbank-Routing');
  let mamaKb = '';
  let handbook = '';
  let contacts = [];

  await step('Konto, WhatsApp-Chats von Mama und Lukas, allgemeines Handbuch', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await importChat('mama.txt', 'WhatsApp Chat mit Mama.txt', 'familie');
    await importChat('lukas.txt', 'WhatsApp Chat mit Lukas.txt', 'freunde');
    contacts = await call('GET', '/whatsapp/contacts');
    assert.ok(contacts.some((c) => c.name === 'Mama') && contacts.some((c) => c.name === 'Lukas'));
    handbook = (await call('POST', '/kb', { name: 'Handbuch', description: 'Regeln und Richtlinien der Nordlicht GmbH' })).id;
    await upload(handbook, 'Mitarbeiterhandbuch.txt', HANDBOOK);
    await indexed(handbook);
  });

  await step('Neue Datenbank „über eine Person“ anlegen und WhatsApp-Kontakt Mama verknüpfen', async () => {
    await page.goto(`${BASE}/#/wissen`);
    await page.getByRole('button', { name: 'Neue Wissensdatenbank' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByPlaceholder('z. B. Personalhandbuch oder Mama').fill('Mama');
    await dialog.getByPlaceholder('Wofür ist diese Wissensdatenbank?').fill('Chats, Fotos und Notizen rund um Mama');
    await dialog.getByRole('radio', { name: 'Über eine Person' }).click();
    assert.equal(await dialog.getByPlaceholder('z. B. Mama, Petra Falk').inputValue(), 'Mama');
    await dialog.locator('.pick-chip', { hasText: 'Mama' }).click();
    await dialog.getByPlaceholder('z. B. Geburtstag, Garten, Urlaub').fill('Geburtstag, Bodensee');
    await dialog.locator('.pick-chip.on', { hasText: 'Mama' }).waitFor();
    await shot('180-datenbank-ueber-person', dialog);
    await dialog.getByRole('button', { name: 'Anlegen' }).click();
    await page.getByRole('heading', { name: 'Mama', exact: true }).waitFor();
    mamaKb = page.url().split('#/wissen/')[1].split('?')[0];
    await upload(mamaKb, 'Notizen Mama.txt', MAMA_NOTES);
    await indexed(mamaKb);
    const kb = (await call('GET', `/kb/${mamaKb}/documents`)).kb;
    assert.deepEqual(kb.persons, ['Mama']);
    assert.equal(kb.contacts[0].name, 'Mama');
  });

  await step('Probe auf der Wissen-Seite: Frage nach Lukas lässt „Mama“ außen vor', async () => {
    await page.goto(`${BASE}/#/wissen`);
    const panel = page.locator('.route-panel');
    await panel.locator('input').fill('Was hat Lukas mir zum Umzug geschrieben?');
    await panel.locator('.route-list.off li', { hasText: 'Mama' }).waitFor();
    assert.match(await panel.innerText(), /Erkannt:\s*Lukas/);
    assert.match(await panel.locator('.route-list.off').innerText(), /gehört zu Mama/);
    await shot('181-wissen-welche-datenbank');
  });

  await step('Chat: Frage nach Lukas – Ægis nimmt die Mama-Datenbank nicht', async () => {
    await askInChat('Was mag Lukas gern?');
    const answer = page.locator('.msg.assistant').last();
    const line = answer.locator('.route-line');
    await line.waitFor();
    assert.match(await flat(line), /erkannt: Lukas/);
    assert.match(await flat(line), /WhatsApp-Akte: Lukas/);
    assert.match(await line.innerText(), /Mama nicht verwendet/);
    assert.doesNotMatch(await answer.innerText(), /Rosen|Lasagne/);
    await page.locator('.ctx-section', { hasText: 'Datenbank-Auswahl' }).waitFor();
    await shot('182-chat-lukas-ohne-mama');
  });

  await step('Chat: Frage nach Mama – jetzt kommt ihre Datenbank dran, die Folgefrage bleibt bei ihr', async () => {
    await askInChat('Was mag Mama gern?');
    let answer = page.locator('.msg.assistant').last();
    assert.match(await flat(answer.locator('.route-line')), /Gesucht in Handbuch, Mama · erkannt: Mama /);
    assert.match(await answer.innerText(), /Rosen/);
    const input = page.locator('textarea').first();
    await input.fill('Und was wünscht sie sich zum Geburtstag?');
    await input.press('Enter');
    await page.locator('.msg.assistant').nth(1).locator('.msg-meta').waitFor({ timeout: 20000 });
    answer = page.locator('.msg.assistant').last();
    assert.match(await flat(answer.locator('.route-line')), /weiter zu: Mama/);
    assert.match(await answer.innerText(), /Bodensee/);
    await shot('183-chat-mama-folgefrage');
  });

  await step('Erstellter Brief landet automatisch in der Mama-Datenbank', async () => {
    await askInChat('Erstelle einen Brief für Mama zum Geburtstag');
    const answer = page.locator('.msg.assistant').last();
    await answer.locator('.filed-note').waitFor();
    assert.match(await answer.innerText(), /in „Mama“ abgelegt/);
    await shot('184-chat-brief-abgelegt');
  });

  await step('In der Datenbank: Filter „Von Ægis erstellt“ mit Herkunft aus dem Chat', async () => {
    await indexed(mamaKb);
    await page.locator('.msg.assistant').last().locator('.filed-note').click();
    await page.locator('.aegis-chip.on').waitFor();
    const rows = page.locator('table.data tbody tr');
    assert.equal(await rows.count(), 1);
    assert.match(await rows.first().innerText(), /Von Ægis\/Brief/);
    assert.match(await rows.first().innerText(), /aus dem Chat/);
    await shot('185-datenbank-von-aegis');
  });

  await step('WhatsApp-Kontaktseite: Lukas an eine Datenbank knüpfen', async () => {
    const friends = (await call('POST', '/kb', { name: 'Freunde', description: 'Pläne und Erinnerungen mit Freunden' })).id;
    await upload(friends, 'Umzug Lukas.txt', 'Lukas zieht im Dezember nach Hamburg. Wir helfen beim Umzug am 14.12.');
    await indexed(friends);
    const lukas = contacts.find((c) => c.name === 'Lukas');
    await page.goto(`${BASE}/#/whatsapp/kontakt/${lukas.id}`);
    const panel = page.locator('.kb-links-panel');
    await panel.locator('.kb-link-row', { hasText: 'Freunde' }).locator('input').check();
    await panel.locator('.kb-link-row.on', { hasText: 'Freunde' }).waitFor();
    const preview = await call('POST', '/kb/route', { text: 'Wann zieht Lukas um?' });
    assert.ok(preview.used.some((u) => u.name === 'Freunde' && u.why === 'gehört zu Lukas'));
    assert.ok(preview.excluded.some((e) => e.name === 'Mama'));
    const general = await call('POST', '/kb/route', { text: 'Wie viele Urlaubstage habe ich?' });
    assert.deepEqual(general.used.map((u) => u.name), ['Handbuch']);
    await panel.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await shot('186-kontakt-datenbank-verknuepfen');
  });

  await step('Handy: Antwort mit Datenbank-Auswahl', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies((await context.cookies()).map((c) => ({ ...c })));
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/chat`);
    const input = mobile.locator('textarea').first();
    await input.fill('Wann zieht Lukas um?');
    await mobile.locator('button.send').click();
    await mobile.locator('.msg.assistant .msg-meta').last().waitFor({ timeout: 20000 });
    const line = mobile.locator('.msg.assistant .route-line').last();
    assert.match(await line.innerText(), /Freunde/);
    assert.match(await mobile.locator('.msg.assistant').last().innerText(), /Hamburg/);
    await mobile.waitForTimeout(400);
    await mobile.screenshot({ path: join(SHOTS, '187-handy-datenbank-routing.png') });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join('\n')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
