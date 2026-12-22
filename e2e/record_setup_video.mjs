// Records the English setup video for the GitHub page (English interface, browser language en-GB): start with the app on your own computer, add a server only
// when you need one. Everything on screen is the real app (two real Ægis servers: "MacBook" and "Raspberry Pi");
// only the captions, title cards and the cursor are drawn on top.
//
//   node e2e/record_setup_video.mjs     → docs/media/setup.mp4 and docs/media/setup-poster.jpg
//
// Needs ffmpeg. No network or API key: Ollama, the hardware scan and web search are simulated (e2e/serve_video.py).
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import {
  ORB, SCALE, VIEW, assemble, playPoster, caption, card, curtain, glide, hideCaption, overlayScript, setCardOrigin, sleep,
  startRecording, terminal, type,
} from './video/lib.mjs';

const require = createRequire(import.meta.url);
const videoLength = (file) => { const s = Math.round(Number((execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file])).toString())); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const MAC_PORT = process.env.AEGIS_E2E_PORT || '8941';
const PI_PORT = String(Number(MAC_PORT) + 1);
const MAC = `http://127.0.0.1:${MAC_PORT}`;
const PI = `http://127.0.0.1:${PI_PORT}`;
const PI_NAME = 'aegis-pi.tail1234.ts.net';
const OUT = join(ROOT, 'docs/media');
const work = mkdtempSync(join(tmpdir(), 'aegis-setup-video-'));
mkdirSync(OUT, { recursive: true });
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
const REPO = 'https://github.com/jamiefrenzel05-spec/Aegis.git';

const logs = { mac: '', pi: '' };
function start(name, args, env) {
  const proc = spawn(PYTHON, args, { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, ...env } });
  proc.stdout.on('data', (d) => { logs[name] += d; });
  proc.stderr.on('data', (d) => { logs[name] += d; });
  return proc;
}
async function ready(base, name) {
  for (let i = 0; i < 200; i += 1) {
    try { if ((await fetch(`${base}/api/health`)).ok) return; } catch { /* starting */ }
    await sleep(150);
  }
  throw new Error(`${name} does not start:\n${logs[name]}`);
}

// The "Pi": freshly installed, waiting for the data with a takeover code – exactly what deploy/install.sh leaves behind.
const piData = join(work, 'pi');
const CODE = execFileSync(PYTHON, ['-m', 'aegis.migration', 'code'], { cwd: ROOT, env: { ...process.env, AEGIS_DATA_DIR: piData } }).toString().trim();
const pi = start('pi', ['-m', 'aegis'], { AEGIS_DATA_DIR: piData, AEGIS_PORT: PI_PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' });
// The "MacBook": a fresh install. Requests to the Pi's Tailscale name are routed to the local Pi server.
const mac = start('mac', [join(ROOT, 'e2e/serve_video.py')], {
  AEGIS_DATA_DIR: join(work, 'mac'), AEGIS_PORT: MAC_PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.06', AEGIS_BACKGROUND: '0',
  AEGIS_VIDEO_ROUTE: `${PI_NAME}=${PI}`, NO_PROXY: `${process.env.NO_PROXY || ''},127.0.0.1,localhost,${PI_NAME}`, no_proxy: `${process.env.no_proxy || ''},127.0.0.1,localhost,${PI_NAME}`,
});

let browser;
try {
  await Promise.all([ready(MAC, 'mac'), ready(PI, 'pi')]);
  browser = await chromium.launch();

  // Phone screenshots for the last card: the Pi on an iPhone, after the move.
  const context = await browser.newContext({ viewport: VIEW, deviceScaleFactor: SCALE, colorScheme: 'dark', locale: 'en-GB' });
  await context.addInitScript(overlayScript);
  // Bridge of the Mac app (desktop/macos): the page knows it runs inside Ægis.app.
  await context.addInitScript(() => {
    window.aegisDesktop = { version: '0.83.0', server: '', setBadge() {}, checkForUpdates() {}, setServer: (url) => { window.__aegisServer = url; } };
  });
  const page = await context.newPage();
  setCardOrigin(`${MAC}/api/health`);
  await page.goto(`${MAC}/api/health`);
  await page.evaluate(() => sessionStorage.setItem('vid-curtain', '1'));
  const rec = await startRecording(page, join(work, 'frames'));

  // 1 ─ Title
  await card(page, `<div class="wrap">
      <div class="in" style="animation-delay:.05s">${ORB}</div>
      <div class="kicker in" style="margin-top:34px;animation-delay:.2s">Setup guide</div>
      <h1 class="in" style="margin-top:12px;animation-delay:.3s">Set up <span class="grad">Ægis</span> in a few minutes</h1>
      <p class="lead in" style="margin-top:22px;animation-delay:.5s">Start on your own Mac or PC. You only need a server later –
        when you want Ægis on your phone, for your team or around the clock.</p></div>`, 3600);

  // 2 ─ Overview
  await card(page, `<div class="wrap">
      <div class="kicker in">Four steps – the last one is optional</div>
      <h2 class="in" style="margin-top:12px;animation-delay:.1s">From download to first answer</h2>
      <div class="steps">
        <div class="step glass in" style="animation-delay:.25s"><div class="n">1</div><h3>Install the app</h3><p>On your Mac or Windows PC – or run it with Python on any computer.</p></div>
        <div class="step glass in" style="animation-delay:.45s"><div class="n">2</div><h3>Create your account</h3><p>The first account is the administrator. Data stays encrypted on this computer.</p></div>
        <div class="step glass in" style="animation-delay:.65s"><div class="n">3</div><h3>Connect an AI</h3><p>An API key, a local model with Ollama – or the demo mode to look around.</p></div>
        <div class="step glass opt in" style="animation-delay:.85s"><div class="n">4</div><h3>Add a server</h3><p>Only when you need it: phone, team, 24/7. Your data moves over with one code.</p><span class="tag">Optional</span></div>
      </div></div>`, 5200);

  // 3 ─ Step 1: install
  await card(page, `<div class="wrap">
      <div class="kicker in">Step 1 · Install the app</div>
      <h2 class="in" style="margin-top:12px;animation-delay:.1s">One command on your own computer</h2>
      <div class="term glass in" style="animation-delay:.25s"><div class="bar"><i></i><i></i><i></i><span>Terminal</span></div><pre></pre></div></div>`, 1800, {
    script: (p) => terminal(p, [
      { text: `git clone ${REPO} && cd Aegis`, prompt: true, pause: 450 },
      { text: '# macOS – builds Ægis.app (own Python inside) and copies it to /Applications', cls: 'c', instant: true, pause: 120 },
      { text: 'desktop/macos/build.sh --install', prompt: true, pause: 450 },
      { text: '# Windows – builds the installer Aegis-Setup-<version>.exe (needs Inno Setup 6)', cls: 'c', instant: true, pause: 120 },
      { text: 'pwsh desktop/windows/build-app.ps1 -Version 0.154.0', prompt: true, pause: 450 },
      { text: '# Any computer with Python 3.11+ – then open http://127.0.0.1:8000', cls: 'c', instant: true, pause: 120 },
      { text: 'pip install -r requirements.txt && python -m aegis', prompt: true, pause: 300 },
    ], { charDelay: 22 }),
  });

  // 4 ─ Step 2: first start, administrator account (real app)
  await page.goto(MAC);
  await page.locator('input[name=name]').waitFor();
  await sleep(300);
  await curtain(page, false);
  await caption(page, 'Step 2 · First start', 'Create the administrator account',
    'Only an Argon2id hash of the password is stored. Every database is AES-256 encrypted on this computer.', { pos: 'right' });
  await sleep(500);
  await glide(page, page.locator('input[name=name]'));
  await type(page.locator('input[name=name]'), ADMIN.name, 38);
  await glide(page, page.locator('input[name=email]'));
  await type(page.locator('input[name=email]'), ADMIN.email, 22);
  await glide(page, page.locator('input[name=password]'));
  await type(page.locator('input[name=password]'), ADMIN.password, 20);
  await sleep(300);
  await glide(page, page.getByRole('button', { name: 'Create administrator account' }));
  const next = (name) => page.locator('.setup-foot').getByRole('button', { name });
  await page.getByRole('heading', { name: 'Set up Ægis' }).waitFor();
  await caption(page, 'Step 2 · A short guide', 'Name and language',
    'German or English, per account – the interface, the AI’s answers and reports follow it. No port is open to the network.', { pos: 'right' });
  await sleep(600);
  const company = page.getByLabel(/Name of your company/);
  await glide(page, company);
  await type(company, 'Northwind Ltd', 40);
  await sleep(300);
  await glide(page, page.getByRole('radio', { name: 'English' }));
  await sleep(900);
  await glide(page, next('Next'));
  await page.getByRole('heading', { name: 'Which AI should answer?' }).waitFor();

  // 5 ─ Step 3: connect an AI (the guide's three choices)
  await caption(page, 'Step 3 · Connect an AI', 'Paste an API key …',
    'Mistral is the default. OpenAI, Anthropic and any OpenAI-compatible endpoint work too. Keys are stored AES-256-GCM encrypted.', { pos: 'right' });
  await sleep(500);
  await glide(page, page.locator('[data-choice="schluessel"]'));
  const keyInput = page.getByLabel('API key', { exact: false });
  await keyInput.waitFor();
  await sleep(500);
  await glide(page, keyInput);
  await type(keyInput, 'q7Hc2mP9xLr4TzW8vNa6KbYe3', 22);
  await sleep(1300);

  await caption(page, 'Step 3 · Or stay offline', '… or use a local model with Ollama',
    'Ægis checks your hardware, suggests a model that fits and downloads it. In local mode no text leaves the house.', { pos: 'right' });
  await glide(page, page.locator('[data-choice="lokal"]'));
  await sleep(3000);

  await caption(page, 'Step 3 · No key yet?', 'Try everything with the demo mode',
    'The demo mode is not a language model: it answers from your documents and the web search, offline and free.', { pos: 'right' });
  await glide(page, page.locator('[data-choice="demo"]'));
  await sleep(2600);
  await hideCaption(page);  // the caption would cover the button
  await glide(page, next('Use the demo mode'));
  await page.getByRole('heading', { name: 'Ægis is ready' }).waitFor();
  await sleep(1800);
  await page.request.put(`${MAC}/api/settings`, { data: { search_provider: 'searxng', search_base_url: 'https://searx.example' }, headers: { Origin: MAC } });

  // 6 ─ Ready: first chat
  await caption(page, 'Ready', 'Ask anything',
    'Chat, knowledge bases with sources, web search, research, the AI team – all of it works now, without a server.', { pos: 'top' });
  await glide(page, page.locator('.sidebar').getByText('Chat', { exact: true }));
  const box = page.getByLabel('Message', { exact: true });
  await box.waitFor();
  await sleep(500);
  await glide(page, box);
  await type(box, 'Search online for trends in sustainable packaging', 34);
  await sleep(250);
  await box.press('Enter');
  await page.locator('.msg.assistant .msg-meta').waitFor({ timeout: 30000 });
  await caption(page, 'Ready', 'Answers come with their sources',
    'Here a web search: every result links to its page.');
  await sleep(3200);
  await hideCaption(page);
  await curtain(page, true);

  // 7 ─ Do you need a server?
  await card(page, `<div class="wrap">
      <div class="kicker in">Do I need a server?</div>
      <h2 class="in" style="margin-top:12px;animation-delay:.1s">Not to get started.</h2>
      <div class="cols">
        <div class="col glass in" style="animation-delay:.3s"><h3><span class="dot"></span>Without a server</h3><ul>
          <li>Ægis runs on your Mac or PC while the app is open</li><li>Your data stays on this computer, encrypted</li>
          <li>Local models, fine-tuning and research run right here</li></ul></div>
        <div class="col glass in" style="animation-delay:.55s"><h3><span class="dot b"></span>Add one when you want …</h3><ul>
          <li>Ægis on your phone, also on the go</li><li>Accounts for colleagues and family</li>
          <li>Scheduled jobs, Telegram and the AI radar 24/7 – even when your computer is off</li></ul></div>
      </div></div>`, 5600);

  // 8 ─ Step 4: install the server
  await card(page, `<div class="wrap">
      <div class="kicker in">Step 4 · Optional · Raspberry Pi 4/5 or any Linux server</div>
      <h2 class="in" style="margin-top:12px;animation-delay:.1s">One script installs the server</h2>
      <div class="term glass in" style="animation-delay:.25s"><div class="bar"><i></i><i></i><i></i><span>pi@aegis-pi</span></div><pre></pre></div></div>`, 2200, {
    script: (p) => terminal(p, [
      { text: `git clone ${REPO} && cd Aegis`, prompt: true, pause: 400 },
      { text: 'sudo ./deploy/install.sh --tailscale', prompt: true, pause: 500 },
      { text: '# service, master key, HTTPS, Tailscale and automatic updates – at the end:', cls: 'c', instant: true, pause: 500 },
      { text: `    Address:          https://${PI_NAME}`, instant: true, pause: 150 },
      { text: `    Transfer code:    ${CODE}   (valid for 24 hours, can be used once)`, cls: 'h', instant: true, pause: 300 },
    ], { charDelay: 24 }),
  });

  // 9 ─ Move the data (real migration between the two servers)
  await page.goto(`${MAC}/#/einstellungen?tab=server`);
  await page.getByRole('heading', { name: 'Move to the Raspberry Pi' }).waitFor();
  await sleep(400);
  await curtain(page, false);
  await caption(page, 'Step 4 · Move your data', 'Enter the address and the code',
    'Settings → Server & Sync. Everything travels end-to-end encrypted with the one-time code.', { pos: 'top' });
  await sleep(800);
  await glide(page, page.getByLabel('Server address'));
  await type(page.getByLabel('Server address'), PI_NAME, 26);
  await glide(page, page.getByLabel('Transfer code'));
  await type(page.getByLabel('Transfer code'), CODE, 26);
  await sleep(600);
  await glide(page, page.getByRole('button', { name: 'Transfer data' }));
  await page.locator('.umzug-done').waitFor({ timeout: 60000 }).catch(async (e) => { await page.screenshot({ path: join(ROOT, 'video-fehler.png') }); throw e; });
  await page.locator('.umzug-done').scrollIntoViewIfNeeded();
  // Phone screenshots (separate context – the Pi as seen on an iPhone), taken while the caption is on screen
  const phoneShots = (async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-GB' });
    const phonePage = await phone.newPage();
    await phonePage.goto(PI);
    await phonePage.getByLabel('Email address').fill(ADMIN.email);
    await phonePage.getByLabel('Password').fill(ADMIN.password);
    await phonePage.getByRole('button', { name: 'Sign in' }).click();
    await phonePage.locator('.tabbar, .sidebar, nav').first().waitFor();
    await sleep(1800);
    const home = (await phonePage.screenshot()).toString('base64');
    await phonePage.goto(`${PI}/#/chat`);
    await sleep(1500);
    const chat = (await phonePage.screenshot()).toString('base64');
    await phone.close();
    return [home, chat];
  })();
  await caption(page, 'Step 4 · Done', 'The server now holds everything',
    'This computer keeps working on its own and syncs in the background – API keys and settings included.');
  await sleep(4200);
  const [homeShot, chatShot] = await phoneShots;
  await hideCaption(page);
  await curtain(page, true);

  // 10 ─ Phone
  await card(page, `<div class="wrap" style="flex-direction:row;align-items:center;gap:70px">
      <div style="flex:1">
        <div class="kicker in">On your phone</div>
        <h2 class="in" style="margin-top:12px;animation-delay:.1s">Open the server address, add Ægis to the Home Screen</h2>
        <p class="lead in" style="margin-top:20px;animation-delay:.3s;font-size:21px">Full screen like a native app, with notifications on iPhone and Android.
          Your phone uses the server; your Mac or PC keeps computing locally.</p></div>
      <div class="phones in" style="animation-delay:.45s"><img src="data:image/png;base64,${homeShot}"><img src="data:image/png;base64,${chatShot}"></div></div>`, 5200, {
    extraCss: `.phones { display: flex; gap: 26px; } .phones img { width: 236px; border-radius: 36px; border: 6px solid #1b2040;
      box-shadow: 0 30px 70px rgba(0,0,0,.6), 0 0 0 1px rgba(160,185,255,.25); } .phones img:last-child { margin-top: 60px; }`,
  });

  // 11 ─ Outro
  await card(page, `<div class="wrap" style="align-items:center;text-align:center">
      <div class="in">${ORB}</div>
      <h1 class="in" style="margin-top:30px;animation-delay:.15s">That's it.</h1>
      <p class="lead in" style="margin-top:18px;animation-delay:.3s">Your own AI agent – on your computer first, on a server when you need it.</p>
      <p class="in" style="margin-top:34px;animation-delay:.5s;font-size:19px;color:#8fdcff;font-family:'DejaVu Sans Mono',monospace">github.com/jamiefrenzel05-spec/Aegis</p></div>`, 3800);

  const result = await rec.stop();
  await context.close();
  console.log(`${result.frames.length} frames`);
  assemble(result, join(OUT, 'setup.mp4'), { crf: 23, poster: join(OUT, 'setup-poster.jpg'), posterAt: 2.6 });
  await playPoster(browser, join(OUT, 'setup-poster.jpg'), videoLength(join(OUT, 'setup.mp4')));
  console.log(`Saved ${join(OUT, 'setup.mp4')}`);
} catch (error) {
  console.error(error);
  console.error('--- mac ---\n', logs.mac.slice(-3000), '\n--- pi ---\n', logs.pi.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  mac.kill();
  pi.kill();
  rmSync(work, { recursive: true, force: true });
}
