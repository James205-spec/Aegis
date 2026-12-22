// Oberflächentest „Alle WhatsApp-Chats kommen auf den Pi“: zwei echte Ægis-Server – einer spielt die Mac-App, einer
// den Pi. Ein großer WhatsApp-Chat (9.000 Nachrichten = 23 Pakete) kommt vollständig an. Danach wird der alte Fehler
// nachgestellt (auf dem Pi fehlen die ältesten Nachrichten), und „Alles nachholen“ liefert sie nach – per Knopf und im Chat.
// Aufruf:  node e2e/nachholen.mjs        (Screenshots nach docs/screenshots/340-…345-…)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const MAC_PORT = process.env.AEGIS_E2E_PORT || '8861';
const PI_PORT = String(Number(MAC_PORT) + 1);
const MAC = `http://127.0.0.1:${MAC_PORT}`;
const PI = `http://127.0.0.1:${PI_PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-nachholen-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const BIG = 9000;

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

const py = (code, ...args) => execFileSync(PYTHON, ['-c', code, ...args], { cwd: ROOT }).toString();
// Beispiel-Exporte: Mama (iPhone-ZIP) und ein großer Chat mit Bernd
py(`import sys, datetime as dt
from pathlib import Path
from tests import social_fixtures as fx
from tests.test_sync_full import big_export
out = Path(sys.argv[1])
name, data = fx.EXPORTS['Mama'][0]()
(out / 'mama.zip').write_bytes(data)
name, data = big_export(int(sys.argv[2]), 'Bernd Kaiser')
(out / 'bernd.txt').write_bytes(data)`, work, String(BIG));
// So sah es nach dem alten Fehler aus: Der Pi hat die ältesten Nachrichten nie bekommen
const loseOnPi = (count) => py(`import sys
from pathlib import Path
from aegis.crypto import KeyRing
from aegis.db import Database
from aegis.sync import quiet
data = Path(sys.argv[1])
db = Database(data / 'aegis.db', KeyRing.load(data).derive('db:main'))
ids = [r['id'] for r in db.q("SELECT m.id FROM social_messages m JOIN social_chats c ON c.id = m.chat_id WHERE c.title LIKE '%Bernd%' ORDER BY m.ts LIMIT ?", (int(sys.argv[2]),))]
with quiet(db):
    for i in ids:
        db.x("DELETE FROM sync_rows WHERE tbl = 'social_messages' AND pk = ?", (str(i),))
        db.x("DELETE FROM social_messages WHERE id = ?", (i,))
db.close()
print(len(ids))`, join(work, 'pi'), String(count)).trim();

const logs = {};
function start(name, port, dataDir) {
  const proc = spawn(PYTHON, ['-m', 'aegis'], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, AEGIS_DATA_DIR: dataDir, AEGIS_PORT: port, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0' },
  });
  logs[name] = '';
  proc.stdout.on('data', (d) => { logs[name] += d; });
  proc.stderr.on('data', (d) => { logs[name] += d; });
  return proc;
}
async function waitFor(base, name) {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${base}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`${name} startet nicht:\n${logs[name]}`);
}
async function until(check, what, timeout = 90000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (await check()) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`Zeitüberschreitung: ${what}`);
}

const piData = join(work, 'pi');
const CODE = execFileSync(PYTHON, ['-m', 'aegis.migration', 'code'], { cwd: ROOT, env: { ...process.env, AEGIS_DATA_DIR: piData } }).toString().trim();
const mac = start('mac', MAC_PORT, join(work, 'mac'));
const pi = start('pi', PI_PORT, piData);

let browser;
try {
  await Promise.all([waitFor(MAC, 'mac'), waitFor(PI, 'pi')]);
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  await context.addInitScript(() => {
    window.aegisDesktop = { version: '0.39.0', server: '', setBadge() {}, checkForUpdates() {}, setServer: (url) => { window.__aegisServer = url; } };
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
  const phonePage = await phone.newPage();
  phonePage.on('pageerror', (error) => errors.push(error.message));
  const shot = async (target, name, element) => {
    if (element) await element.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await target.mouse.move(5, 5).catch(() => {});
    await target.waitForTimeout(700);  // Einblend-Animation abwarten
    await target.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const piCount = () => Number(py(`import sys
from pathlib import Path
from aegis.crypto import KeyRing
from aegis.db import Database
data = Path(sys.argv[1])
db = Database(data / 'aegis.db', KeyRing.load(data).derive('db:main'))
print(db.val("SELECT count(*) FROM social_messages"))
db.close()`, piData).trim());
  const importChat = async (file, name, mime, relation) => {
    const preview = await (await api.post(`${MAC}/api/whatsapp/import`, { multipart: { file: { name, mimeType: mime, buffer: readFileSync(join(work, file)) } } })).json();
    const done = await api.post(`${MAC}/api/whatsapp/import/${preview.token}`, { data: { me_name: 'Robin', relation } });
    assert.equal(done.status(), 200, await done.text());
  };

  await step('„Mac“ einrichten und mit dem „Pi“ koppeln (Umzug mit Abgleich)', async () => {
    assert.equal((await api.post(`${MAC}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${MAC}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    assert.equal((await api.post(`${MAC}/api/migration/push`, { data: { address: PI, code: CODE, sync: true } })).status(), 200);
    await until(async () => (await (await api.get(`${MAC}/api/migration/push`)).json()).state === 'fertig', 'Umzug fertig');
  });

  let expected = 0;
  await step(`Großer WhatsApp-Chat (${BIG.toLocaleString('de-DE')} Nachrichten) kommt vollständig auf dem Pi an`, async () => {
    await importChat('mama.zip', 'WhatsApp Chat - Mama.zip', 'application/zip', 'familie');
    await importChat('bernd.txt', 'WhatsApp Chat mit Bernd Kaiser.txt', 'text/plain', 'kollegen');
    expected = Number(py(`import sys
from pathlib import Path
from aegis.crypto import KeyRing
from aegis.db import Database
data = Path(sys.argv[1])
db = Database(data / 'aegis.db', KeyRing.load(data).derive('db:main'))
print(db.val("SELECT count(*) FROM social_messages"))
db.close()`, join(work, 'mac')).trim());
    assert.ok(expected > BIG);
    // Ohne Knopfdruck: Der Mac gleicht im Hintergrund ab und prüft danach einmal alles
    await until(async () => piCount() === expected, `alle ${expected} Nachrichten auf dem Pi`, 120000);
    await until(async () => Boolean((await (await api.get(`${MAC}/api/sync`)).json()).full?.last_full), 'erster vollständiger Vergleich');
  });

  let lost = 0;
  await step('Alter Fehler nachgestellt: Auf dem iPhone (Pi) fehlen die ältesten Nachrichten', async () => {
    lost = Number(loseOnPi(3500));
    assert.equal(lost, 3500);
    await phonePage.goto(PI);
    await phonePage.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
    await phonePage.getByLabel('Passwort').fill(ADMIN.password);
    await phonePage.getByRole('button', { name: 'Anmelden' }).click();
    await phonePage.waitForTimeout(500);
    await phonePage.goto(`${PI}/#/whatsapp/ich`);
    await phonePage.getByText('Ihre Nachrichten').first().waitFor();
    await shot(phonePage, '340-phone-whatsapp-something-missing');
  });

  await step('Mac: „Alles nachholen“ liefert die fehlenden Nachrichten nach', async () => {
    await page.goto(`${MAC}/#/einstellungen?tab=server`);
    await page.getByRole('heading', { name: 'Abgleich mit Nordlicht GmbH' }).waitFor();
    await page.getByText('Vollständig geprüft').waitFor();
    await shot(page, '341-mac-abgleich-alles-nachholen', page.locator('.sync-panel').first());
    await page.getByRole('button', { name: 'Alles nachholen' }).click();
    await page.locator('.toast', { hasText: 'Nachgeholt:' }).waitFor({ timeout: 60000 });
    await page.getByText('An den Pi nachgeliefert: 3.500 WhatsApp-Nachrichten').waitFor();
    assert.equal(piCount(), expected);
    await shot(page, '342-mac-caught-up', page.locator('.sync-panel').first());
  });

  await step('iPhone (Pi): Der Chat ist wieder vollständig', async () => {
    await phonePage.reload();
    await phonePage.getByText('Ihre Nachrichten').first().waitFor();
    await shot(phonePage, '343-phone-whatsapp-complete');
  });

  await step('Im Chat: „Hol bitte alles nach, was auf dem Pi fehlt“', async () => {
    assert.equal(Number(loseOnPi(250)), 250);
    await page.goto(`${MAC}/#/chat`);
    await page.getByLabel('Nachricht').fill('Hol bitte alles nach, was auf dem Pi fehlt');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').first().waitFor({ timeout: 60000 });
    const answer = await page.locator('.msg.assistant').first().innerText();
    assert.match(answer, /An den Server nachgeliefert: 250/);
    assert.match(answer, /WhatsApp-Nachrichten: 250/);
    await page.mouse.move(700, 300);
    await shot(page, '344-chat-alles-nachholen');
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error('--- Mac ---\n', logs.mac.slice(-4000), '\n--- Pi ---\n', logs.pi.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  mac.kill();
  pi.kill();
  rmSync(work, { recursive: true, force: true });
}
