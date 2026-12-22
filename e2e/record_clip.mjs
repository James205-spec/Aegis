// Nimmt eine kurze Aufnahme der Schreib-Animation im Chat auf (Video + GIF für die Dokumentation).
// Aufruf:  node e2e/record_clip.mjs     (braucht ffmpeg im PATH)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import http from 'node:http';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = '8795';
const BASE = `http://127.0.0.1:${PORT}`;
const OUT = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-clip-'));
mkdirSync(OUT, { recursive: true });

const hits = [
  { title: 'Nachhaltige Verpackungen: Was 2027 wichtig wird', url: 'https://fachmagazin.example/verpackung-trends', content: 'Mehrwegsysteme und Monomaterialien setzen sich durch. Händler verlangen zunehmend Nachweise zur Recyclingfähigkeit.' },
  { title: 'Leitfaden: Recyclingfähige Versandkartons', url: 'https://verband.example/leitfaden-versandkartons', content: 'Der Leitfaden beschreibt Mindestanforderungen an Material, Klebstoffe und Kennzeichnung für den Versandhandel.' },
  { title: 'Praxisbericht: Umstellung auf Graspapier', url: 'https://mittelstand.example/praxis/graspapier', content: 'Ein Versandhändler berichtet über Kosten, Lieferzeiten und Kundenreaktionen nach der Umstellung.' },
];
const search = http.createServer((_, res) => { res.writeHead(200, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ results: hits })); }).listen(8796, '127.0.0.1');
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: 'ignore',
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.07' },
});

let browser;
try {
  for (let i = 0; i < 100; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* startet noch */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const setup = await browser.newContext();
  const call = (method, path, data) => setup.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
  await call('POST', '/auth/setup', { name: 'Ada Lorenz', email: 'ada@nordlicht.example', password: 'Nordlicht-Admin-2026' });
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', search_provider: 'searxng', search_base_url: 'http://127.0.0.1:8796' });
  const videoDir = join(work, 'video');
  const context = await browser.newContext({
    viewport: { width: 1280, height: 760 }, colorScheme: 'dark', locale: 'de-DE',
    storageState: await setup.storageState(), recordVideo: { dir: videoDir, size: { width: 1280, height: 760 } },
  });
  const page = await context.newPage();
  await page.goto(`${BASE}/#/chat`);
  await page.getByRole('heading', { name: /Ada\.$/ }).waitFor();
  await page.waitForTimeout(900);
  await page.getByLabel('Nachricht').pressSequentially('Suche im Web nach: Trends bei nachhaltigen Verpackungen', { delay: 28 });
  await page.waitForTimeout(300);
  await page.getByLabel('Nachricht').press('Enter');
  await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 30000 });
  await page.waitForTimeout(1600);
  await page.getByLabel('Nachricht').pressSequentially('Erstelle ein Diagramm: Umsatz nach Region in T€ – Nord 412, Süd 380, West 295, Ost 248', { delay: 22 });
  await page.getByLabel('Nachricht').press('Enter');
  await page.locator('.chart-card').waitFor({ timeout: 30000 });
  await page.waitForTimeout(700);
  await page.locator('.chart-card .mark').nth(0).hover();
  await page.waitForTimeout(1800);
  await context.close();
  const webm = join(videoDir, readdirSync(videoDir)[0]);
  const mp4 = join(OUT, 'chat-animation.mp4');
  const gif = join(OUT, 'chat-animation.gif');
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', webm, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '24', '-movflags', '+faststart', mp4]);
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', webm, '-vf',
    'fps=12,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer:bayer_scale=4', gif]);
  console.log(`Aufnahme gespeichert: ${mp4} und ${gif}`);
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  search.close();
  rmSync(work, { recursive: true, force: true });
}
