// Große Monitore (2026-11-28): Auf 27- und 32-Zoll-Bildschirmen (2560×1440, 3840×2160, Windows-Skalierung 100–150 %,
// Mac Retina) wirkte die Oberfläche winzig und verloren – schmale Spalte mitten im Bild, kleine Schrift, leere Flächen.
// Dieser Ablauf besucht jede Seite in mehreren Bildschirmgrößen, prüft, dass nichts waagerecht überläuft und die
// Oberfläche auf großen Bildschirmen mitwächst (auf normalen und auf dem Handy aber gleich bleibt), und macht Screenshots.
//   node e2e/grosse-monitore.mjs              (Prüfung + Screenshots 670–678)
//   AEGIS_SHOTS_ALL=/pfad node e2e/grosse-monitore.mjs   (zusätzlich jede Seite in jeder Größe nach /pfad)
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
const PORT = process.env.AEGIS_E2E_PORT || '8861';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const ALL = process.env.AEGIS_SHOTS_ALL || '';
const ONLY = (process.env.AEGIS_SIZES || '').split(',').filter(Boolean);
const work = mkdtempSync(join(tmpdir(), 'aegis-gross-'));
mkdirSync(SHOTS, { recursive: true });
if (ALL) mkdirSync(ALL, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

// Fenstergrößen in CSS-Pixeln, wie der Browser sie sieht
// expect: erwartete automatische Vergrößerung, breit: Seiten bekommen mehr Platz
const SIZES = [
  { id: '1440p', label: '27 Zoll 2560×1440 (100 %)', width: 2560, height: 1440, scale: 1, expect: 1.3, breit: true },
  { id: '4k', label: '32 Zoll 3840×2160 (100 %)', width: 3840, height: 2160, scale: 1, expect: 2, breit: true },
  { id: '4k150', label: '4K mit 150 % / Mac Retina 27 Zoll', width: 2560, height: 1440, scale: 2, expect: 1.3, breit: true },
  { id: '1440p125', label: '27 Zoll 1440p mit 125 %', width: 2048, height: 1152, scale: 1.25, expect: 1.05, breit: true },
  { id: 'browser', label: '27 Zoll im Browser mit Leisten (2560×1300)', width: 2560, height: 1300, screen: { width: 2560, height: 1440 }, scale: 1, expect: 1.3, breit: true },
  { id: 'halb', label: 'halbes Fenster auf 4K (1920×2100)', width: 1920, height: 2100, screen: { width: 3840, height: 2160 }, scale: 1, expect: 1.5, breit: false },
  { id: 'fhd', label: 'Full HD 1920×1080', width: 1920, height: 1080, scale: 1, expect: 1, breit: true },
  { id: 'laptop', label: 'Laptop 1480×920', width: 1480, height: 920, scale: 2, expect: 1, breit: false },
  { id: 'klein', label: 'kleines Fenster 1100×760', width: 1100, height: 760, scale: 1, expect: 1, breit: false },
  { id: 'handy', label: 'iPhone 390×844', width: 390, height: 844, scale: 3, mobile: true, expect: 1, breit: false },
].filter((s) => !ONLY.length || ONLY.includes(s.id));

const PAGES = [
  ['start', '#/start'], ['chat', '#/chat'], ['chat-verlauf', 'CHAT'], ['team', '#/team'], ['team-neu', '#/team/neu'],
  ['akten', '#/akten'], ['projekte', '#/projekte'], ['labor', '#/labor'], ['wissen', '#/wissen'], ['recherche', '#/recherche'],
  ['recherche-akten', '#/recherche/akten'], ['whatsapp', '#/whatsapp'], ['mails', '#/mails'], ['radar', '#/radar'],
  ['feintuning', '#/feintuning'], ['lokal', '#/lokal'], ['aufgaben', '#/aufgaben'], ['auftraege', '#/auftraege'],
  ['skills', '#/skills'], ['benutzer', '#/benutzer'], ['einstellungen', '#/einstellungen'],
  ['einstellungen-schluessel', '#/einstellungen?tab=schluessel'], ['einstellungen-updates', '#/einstellungen?tab=updates'],
  ['protokoll', '#/protokoll'], ['verbrauch', '#/verbrauch'], ['profil', '#/profil'], ['seitenleiste', '#/seitenleiste'],
];

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_startseite.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

// Screenshots für docs/screenshots je Größe
const SHOTS_FOR = {
  '1440p': [['#/start', '670-gross-27-zoll-startseite'], ['CHAT', '671-gross-27-zoll-chat'], ['#/team', '672-gross-27-zoll-ai-team'], ['#/einstellungen', '673-gross-27-zoll-einstellungen']],
  '4k': [['#/start', '675-gross-4k-startseite'], ['#/labor', '676-gross-4k-labor']],
  'laptop': [['#/start', '677-laptop-unveraendert']],
  'handy': [['#/start', '678-handy-unveraendert']],
};
const shot = async (page, name) => { await page.waitForTimeout(300); await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' }); };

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
  const api = await browser.newContext();
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await api.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  let chatHash = '#/chat';

  console.log('Ægis auf großen Monitoren');
  await step('Konto, KI-Team, Wissen, Feintuning und ein Chat mit Antwort', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1', mail_enabled: '1' });
    await call('POST', '/e2e/startseite');
  });

  const metrics = {};
  for (const size of SIZES) {
    const context = await browser.newContext({
      viewport: { width: size.width, height: size.height }, screen: size.screen || { width: size.width, height: size.height }, deviceScaleFactor: size.scale, isMobile: !!size.mobile, hasTouch: !!size.mobile,
      colorScheme: 'dark', locale: 'de-DE',
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${BASE}/`);
    await page.getByLabel('E-Mail').fill(ADMIN.email);
    await page.getByLabel('Passwort').fill(ADMIN.password);
    await page.getByRole('button', { name: 'Anmelden' }).click();
    await page.locator('.main, .tabbar').first().waitFor();
    if (chatHash === '#/chat') {
      await page.evaluate(() => { location.hash = '#/chat'; });
      const box = page.locator('.composer textarea');
      await box.waitFor();
      await box.fill('Fasse die Urlaubsregelung kurz zusammen und zeig mir die Zahlen als Tabelle.');
      await box.press('Enter');
      await page.locator('.msg.assistant .md').first().waitFor({ timeout: 20000 });
      await page.waitForFunction(() => !document.querySelector('.thinking'), null, { timeout: 20000 }).catch(() => {});
      chatHash = await page.evaluate(() => location.hash);
    }
    metrics[size.id] = {};
    await step(`${size.label}: Maßstab ${size.expect}, Oberfläche füllt genau das Fenster`, async () => {
      await page.evaluate(() => { location.hash = '#/start'; });
      await page.locator('.sg-item').first().waitFor();
      const m = await page.evaluate(() => {
        const layout = document.querySelector('.layout') || document.querySelector('#app');
        const r = layout.getBoundingClientRect();
        return { s: window.aegisScale?.scale, breit: document.documentElement.classList.contains('breit'),
          bottom: Math.round(r.bottom), right: Math.round(r.right), w: innerWidth, h: innerHeight,
          fs: parseFloat(getComputedStyle(document.body).fontSize), shown: document.querySelector('.md, .sg-item')?.getBoundingClientRect().height || 0 };
      });
      assert.equal(m.s, size.expect, `Maßstab ${m.s}`);
      assert.equal(m.breit, size.breit, 'html.breit');
      assert.ok(Math.abs(m.bottom - m.h) <= 2 && Math.abs(m.right - m.w) <= 2, `Oberfläche ${m.right}×${m.bottom} statt ${m.w}×${m.h}`);
      if (size.expect > 1) {
        // Schrift auf dem Bildschirm (sichtbare Pixel) wächst mit: 15 px × Maßstab
        const visible = await page.evaluate(() => { const r = document.querySelector('.nav-item').getBoundingClientRect(); return r.height; });
        assert.ok(visible > 30 * size.expect * 0.9, `Menüzeile ${visible} px hoch`);
      }
    });
    if (size.expect > 1) {
      await step(`${size.label}: Menüs sitzen am Knopf, 3D-Szenen bleiben scharf`, async () => {
        const live = page.locator('.live-btn').first();
        if (await live.count()) {
          await live.click();
          const pos = await page.evaluate(() => {
            const b = document.querySelector('.live-btn').getBoundingClientRect();
            const p = document.querySelector('.live-panel').getBoundingClientRect();
            return { dy: p.top - b.bottom, dx: p.left - b.left, right: p.right, w: innerWidth };
          });
          assert.ok(pos.dy >= 0 && pos.dy < 30 * size.expect, `Leitstand ${pos.dy} px unter dem Knopf`);
          assert.ok(Math.abs(pos.dx) < 30 * size.expect && pos.right <= pos.w, `Leitstand ${pos.dx} px versetzt`);
          await live.click(); // wieder zu
        }
        const canvas = page.locator('canvas.w3d-canvas').first();
        await canvas.waitFor();
        await page.waitForTimeout(300);
        const sharp = await canvas.evaluate((c) => c.width / c.getBoundingClientRect().width);
        const want = Math.min(size.scale, 2 / size.expect);
        assert.ok(sharp >= want * 0.95, `3D-Leinwand ${sharp.toFixed(2)} Pixel je Bildpunkt (soll ${want.toFixed(2)})`);
      });
    }
    await step(`${size.label}: alle ${PAGES.length} Seiten ohne waagerechten Überlauf`, async () => {
      for (const [name, target] of PAGES) {
        const hash = target === 'CHAT' ? chatHash : target;
        await page.evaluate((h) => { location.hash = h; }, hash);
        await page.waitForTimeout(700);
        await page.waitForFunction(() => !document.querySelector('.wg-loading, .loading-page'), null, { timeout: 8000 }).catch(() => {});
        const m = await page.evaluate(() => {
          const root = document.documentElement;
          const scale = parseFloat(getComputedStyle(root).getPropertyValue('--ui-scale')) || 1;
          const main = document.querySelector('.main');
          const pg = document.querySelector('.main .page, .main .chat-main, .main > *');
          const over = main ? main.scrollWidth - main.clientWidth : 0;
          return { scale, over, pageWidth: pg ? Math.round(pg.getBoundingClientRect().width) : 0, docOver: root.scrollWidth - root.clientWidth };
        });
        metrics[size.id][name] = m;
        assert.ok(m.over <= 2 && m.docOver <= 2, `${name}: ${m.over}/${m.docOver} px waagerechter Überlauf`);
        if (ALL) await page.screenshot({ path: join(ALL, `${size.id}-${name}.png`), animations: 'disabled' });
      }
      assert.deepEqual(errors, [], 'keine Skriptfehler');
    });
    if (size.id === '1440p') {
      await step('Profil → Anzeige: von Hand 150 %, bleibt nach dem Neuladen, zurück auf Automatisch', async () => {
        await page.evaluate(() => { location.hash = '#/profil'; });
        const panel = page.locator('.scale-panel');
        await panel.waitFor();
        await panel.scrollIntoViewIfNeeded();
        assert.match(await panel.innerText(), /Gerade 130 %/);
        await shot(page, '674-anzeige-profil');
        await panel.getByRole('radio', { name: '150 %' }).click();
        assert.equal(await page.evaluate(() => window.aegisScale.scale), 1.5);
        await page.reload();
        await page.locator('.scale-panel').waitFor();
        assert.equal(await page.evaluate(() => window.aegisScale.scale), 1.5);
        assert.match(await page.locator('.scale-panel').innerText(), /Fest auf 150 %\. Automatisch wären es hier 130 %/);
        await page.locator('.scale-panel .scale-choice').getByRole('radio', { name: 'Automatisch' }).click();
        assert.equal(await page.evaluate(() => window.aegisScale.scale), 1.3);
        assert.equal(await page.evaluate(() => localStorage.getItem('aegis.anzeige')), null);
      });
    }
    for (const [name, file] of SHOTS_FOR[size.id] || []) {
      const hash = name === 'CHAT' ? chatHash : name;
      await page.evaluate((h) => { location.hash = h; }, hash);
      await page.waitForTimeout(900);
      await shot(page, file);
    }
    await context.close();
  }
  console.log(JSON.stringify(Object.fromEntries(Object.entries(metrics).map(([k, v]) => [k, { scale: v.start?.scale, start: v.start?.pageWidth, chat: v['chat-verlauf']?.pageWidth }]))));
  console.log(`\n${passed} Schritte bestanden`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
