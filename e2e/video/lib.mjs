// Shared helpers for the English videos on the GitHub page (setup video and feature tour).
//
// Frames come from Chromium's screencast (sharper than Playwright's recordVideo), ffmpeg turns them into an H.264 MP4
// and a GIF. A fake cursor, a curtain for soft transitions and an English caption bar are drawn into the page;
// the app itself is the real one, unchanged.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
export const ORB = readFileSync(join(ROOT, 'aegis/web/img/aegis-orb.svg'), 'utf8')
  .replace('<svg ', '<svg class="orb" ');
export const VIEW = { width: 1280, height: 720 };
export const SCALE = 1.5; // 1920 × 1080 frames

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// --- Recording ----------------------------------------------------------------------------------------------------
export async function startRecording(page, dir) {
  mkdirSync(dir, { recursive: true });
  const cdp = await page.context().newCDPSession(page);
  const frames = [];
  let n = 0;
  cdp.on('Page.screencastFrame', async ({ data, metadata, sessionId }) => {
    const file = join(dir, `f${String(n).padStart(6, '0')}.jpg`);
    n += 1;
    writeFileSync(file, Buffer.from(data, 'base64'));
    frames.push({ file, t: metadata.timestamp });
    cdp.send('Page.screencastFrameAck', { sessionId }).catch(() => {});
  });
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: 1920, maxHeight: 1080, everyNthFrame: 1 });
  return {
    async stop() {
      const end = Date.now() / 1000;
      await cdp.send('Page.stopScreencast').catch(() => {});
      await sleep(200);
      return { frames: frames.sort((a, b) => a.t - b.t), end };
    },
  };
}

// Frames → constant 30 fps MP4 (concat demuxer with each frame's real duration).
export function assemble({ frames, end }, mp4, { crf = 21, gif, gifWidth = 960, gifFps = 10, gifSpeed = 1, gifSeconds, poster, posterAt } = {}) {
  const list = [];
  for (let i = 0; i < frames.length; i += 1) {
    const next = i + 1 < frames.length ? frames[i + 1].t : end;
    const duration = Math.max(1 / 60, next - frames[i].t);
    list.push(`file '${frames[i].file}'`, `duration ${duration.toFixed(4)}`);
  }
  list.push(`file '${frames[frames.length - 1].file}'`);
  const listFile = `${mp4}.frames.txt`;
  writeFileSync(listFile, `${list.join('\n')}\n`);
  mkdirSync(dirname(mp4), { recursive: true });
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', listFile,
    '-vf', 'scale=1920:1080:flags=lanczos,fps=30,format=yuv420p', '-c:v', 'libx264', '-preset', 'slow', '-crf', String(crf),
    '-tune', 'stillimage', '-movflags', '+faststart', mp4]);
  execFileSync('rm', ['-f', listFile]);
  if (gif) {
    const speed = gifSpeed !== 1 ? `setpts=PTS/${gifSpeed},` : '';
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', ...(gifSeconds ? ['-t', String(gifSeconds)] : []), '-i', mp4, '-vf',
      `${speed}fps=${gifFps},scale=${gifWidth}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle`,
      gif]);
  }
  if (poster) {
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-ss', String(posterAt ?? 1), '-i', mp4, '-frames:v', '1',
      '-vf', 'scale=1280:-1:flags=lanczos', poster]);
  }
}

// --- Overlays in the page -----------------------------------------------------------------------------------------
// Runs before every document: cursor that follows the (headless) mouse, a curtain for fades and the caption bar.
export function overlayScript() {
  const install = () => {
    if (document.getElementById('vid-layer')) return;
    const style = document.createElement('style');
    style.textContent = `
      #vid-layer { position: fixed; inset: 0; pointer-events: none; z-index: 2147483000; font-family: Inter, system-ui, sans-serif; }
      #vid-cursor { position: absolute; left: 0; top: 0; width: 22px; height: 22px; transform: translate(-100px, -100px);
        transition: opacity .2s; filter: drop-shadow(0 2px 4px rgba(0,0,0,.55)); }
      #vid-cursor svg { width: 22px; height: 22px; }
      #vid-ring { position: absolute; width: 34px; height: 34px; margin: -17px 0 0 -17px; border-radius: 50%;
        border: 2px solid rgba(120,200,255,.9); opacity: 0; transform: scale(.4); }
      #vid-ring.on { animation: vidring .45s ease-out; }
      @keyframes vidring { 0% { opacity: .95; transform: scale(.4); } 100% { opacity: 0; transform: scale(1.6); } }
      #vid-curtain { position: absolute; inset: 0; background: #060914; opacity: 0; transition: opacity .45s ease; }
      #vid-caption { position: absolute; left: 50%; bottom: 26px; transform: translate(-50%, 14px); opacity: 0;
        transition: opacity .35s ease, transform .35s ease; max-width: 920px; min-width: 520px;
        padding: 14px 22px 15px; border-radius: 18px; color: #f3f6ff;
        background: linear-gradient(180deg, rgba(22,28,58,.94), rgba(10,13,32,.95));
        border: 1px solid rgba(140,170,255,.28); box-shadow: 0 18px 50px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.08); }
      #vid-caption.on { opacity: 1; transform: translate(-50%, 0); }
      #vid-caption.top { top: 22px; bottom: auto; }
      #vid-caption.right { left: auto; right: 24px; min-width: 0; max-width: 390px; transform: translateY(14px); }
      #vid-caption.right.on { transform: none; }
      #vid-caption .k { font-size: 12px; letter-spacing: .14em; text-transform: uppercase; color: #7fd3ff; font-weight: 700; }
      #vid-caption .t { font-size: 21px; font-weight: 700; margin-top: 3px; letter-spacing: -.01em; }
      #vid-caption .d { font-size: 15px; color: #c3cbe6; margin-top: 4px; line-height: 1.45; }
    `;
    const layer = document.createElement('div');
    layer.id = 'vid-layer';
    layer.innerHTML = `<div id="vid-curtain"></div><div id="vid-caption"><div class="k"></div><div class="t"></div><div class="d"></div></div>
      <div id="vid-ring"></div><div id="vid-cursor"><svg viewBox="0 0 24 24"><path d="M4 2.5l15.5 9.2-6.6 1.4 3.7 7.3-2.9 1.4-3.6-7.3L5 19z"
      fill="#fff" stroke="#0b1020" stroke-width="1.4" stroke-linejoin="round"/></svg></div>`;
    document.documentElement.append(style, layer);
    const cursor = layer.querySelector('#vid-cursor');
    const ring = layer.querySelector('#vid-ring');
    const pos = window.__vidPos || { x: -100, y: -100 };
    cursor.style.transform = `translate(${pos.x - 4}px, ${pos.y - 2}px)`;
    window.addEventListener('mousemove', (e) => {
      window.__vidPos = { x: e.clientX, y: e.clientY };
      cursor.style.transform = `translate(${e.clientX - 4}px, ${e.clientY - 2}px)`;
    }, true);
    window.addEventListener('mousedown', (e) => {
      ring.style.left = `${e.clientX}px`; ring.style.top = `${e.clientY}px`;
      ring.classList.remove('on'); void ring.offsetWidth; ring.classList.add('on');
    }, true);
    let covered = false;
    try { covered = sessionStorage.getItem('vid-curtain') === '1'; } catch { /* about:blank */ }
    if (covered) {
      layer.querySelector('#vid-curtain').style.transition = 'none';
      layer.querySelector('#vid-curtain').style.opacity = '1';
    }
  };
  if (document.documentElement) install();
  document.addEventListener('DOMContentLoaded', install);
  new MutationObserver(() => { if (!document.getElementById('vid-layer') && document.documentElement) install(); })
    .observe(document, { childList: true, subtree: true });
}

export async function caption(page, kicker, title, text = '', { pos = 'bottom' } = {}) {
  await page.evaluate(({ kicker, title, text, pos }) => {
    const box = document.getElementById('vid-caption');
    if (!box) return;
    const fill = () => {
      box.querySelector('.k').textContent = kicker;
      box.querySelector('.t').textContent = title;
      box.querySelector('.d').textContent = text;
      box.querySelector('.d').style.display = text ? '' : 'none';
      box.classList.toggle('top', pos === 'top');
      box.classList.toggle('right', pos === 'right');
      box.classList.add('on');
    };
    if (box.classList.contains('on')) { box.classList.remove('on'); setTimeout(fill, 260); } else fill();
  }, { kicker, title, text, pos });
  await sleep(380);
}

export async function hideCaption(page) {
  await page.evaluate(() => document.getElementById('vid-caption')?.classList.remove('on'));
  await sleep(350);
}

export async function curtain(page, on) {
  await page.evaluate((on) => {
    sessionStorage.setItem('vid-curtain', on ? '1' : '0');
    const c = document.getElementById('vid-curtain');
    if (c) { c.style.transition = 'opacity .35s ease'; c.style.opacity = on ? '1' : '0'; }
  }, on);
  await sleep(370);
}

// Moves the fake cursor smoothly to an element (or a point) and clicks it.
export async function glide(page, target, { click = true, steps = 28, dx = 0, dy = 0 } = {}) {
  let x; let y;
  if (typeof target.x === 'number') ({ x, y } = target);
  else {
    await target.scrollIntoViewIfNeeded();
    const box = await target.boundingBox();
    x = box.x + box.width / 2 + dx;
    y = box.y + box.height / 2 + dy;
  }
  await page.mouse.move(x, y, { steps });
  await sleep(120);
  if (click) {
    await page.mouse.down();
    await sleep(70);
    await page.mouse.up();
    await sleep(160);
  }
}

export async function type(locator, text, delay = 42) {
  await locator.pressSequentially(text, { delay });
}

// --- Title cards --------------------------------------------------------------------------------------------------
const CARD_CSS = `
  * { box-sizing: border-box; margin: 0; }
  html, body { width: 100%; height: 100%; overflow: hidden; }
  body { font-family: Inter, system-ui, sans-serif; color: #eef2ff; -webkit-font-smoothing: antialiased;
    background: radial-gradient(900px 600px at 82% 12%, rgba(124,77,255,.34), transparent 60%),
      radial-gradient(800px 560px at 8% 92%, rgba(46,170,255,.26), transparent 60%),
      linear-gradient(160deg, #070a1c 0%, #0b1030 55%, #0a0a22 100%); }
  .wrap { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: center; padding: 0 92px; }
  .orb { width: 92px; height: 92px; filter: drop-shadow(0 10px 30px rgba(80,140,255,.45)); }
  .kicker { font-size: 15px; letter-spacing: .2em; text-transform: uppercase; color: #7fd3ff; font-weight: 700; }
  h1 { font-size: 62px; line-height: 1.05; letter-spacing: -.03em; font-weight: 800; }
  h2 { font-size: 44px; line-height: 1.1; letter-spacing: -.025em; font-weight: 800; }
  p.lead { font-size: 23px; line-height: 1.45; color: #c2cbea; max-width: 900px; }
  .grad { background: linear-gradient(90deg, #8fdcff, #a68bff 60%, #f29cff); -webkit-background-clip: text; color: transparent; }
  .in { opacity: 0; transform: translateY(16px); animation: in .7s cubic-bezier(.2,.7,.2,1) forwards; }
  @keyframes in { to { opacity: 1; transform: none; } }
  .glass { background: linear-gradient(180deg, rgba(255,255,255,.08), rgba(255,255,255,.03)); border: 1px solid rgba(160,185,255,.22);
    border-radius: 22px; box-shadow: 0 24px 60px rgba(0,0,0,.45), inset 0 1px 0 rgba(255,255,255,.08); }
  .steps { display: grid; grid-template-columns: repeat(4, 1fr); gap: 18px; margin-top: 40px; }
  .step { padding: 22px 22px 24px; min-height: 172px; }
  .step .n { width: 38px; height: 38px; border-radius: 12px; display: grid; place-items: center; font-weight: 800; font-size: 18px;
    background: linear-gradient(135deg, #4fb6ff, #7a5cff); box-shadow: 0 8px 20px rgba(90,120,255,.4); }
  .step.opt .n { background: rgba(255,255,255,.1); border: 1px dashed rgba(200,210,255,.5); box-shadow: none; }
  .step h3 { font-size: 21px; margin-top: 16px; letter-spacing: -.01em; }
  .step p { font-size: 15.5px; color: #b6bfdf; margin-top: 7px; line-height: 1.45; }
  .tag { display: inline-block; font-size: 12px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; padding: 4px 9px;
    border-radius: 999px; background: rgba(255,255,255,.08); color: #cfd7f5; margin-top: 12px; }
  .term { margin-top: 30px; padding: 0; overflow: hidden; max-width: 1096px; }
  .term .bar { display: flex; gap: 8px; padding: 13px 16px; background: rgba(255,255,255,.05); border-bottom: 1px solid rgba(255,255,255,.07); }
  .term .bar i { width: 12px; height: 12px; border-radius: 50%; background: #ff5f57; } .term .bar i:nth-child(2) { background: #febc2e; }
  .term .bar i:nth-child(3) { background: #28c840; } .term .bar span { margin-left: 10px; font-size: 13px; color: #9aa4c6; }
  .term pre { font-family: 'DejaVu Sans Mono', ui-monospace, monospace; font-size: 17px; line-height: 1.62; padding: 18px 24px 22px;
    color: #e6ebff; white-space: pre-wrap; min-height: 120px; }
  .term .c { color: #7f8bb3; } .term .p { color: #6ee7b7; } .term .h { color: #7fd3ff; font-weight: 700; }
  .caret { display: inline-block; width: 9px; height: 19px; background: #cfe3ff; vertical-align: -3px; animation: blink 1s steps(1) infinite; }
  @keyframes blink { 50% { opacity: 0; } }
  .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 22px; margin-top: 38px; }
  .col { padding: 28px 30px; }
  .col h3 { font-size: 24px; letter-spacing: -.01em; display: flex; align-items: center; gap: 12px; }
  .col ul { list-style: none; padding: 0; margin-top: 16px; }
  .col li { font-size: 18px; color: #c9d1ef; padding: 9px 0 9px 32px; position: relative; line-height: 1.4; }
  .col li::before { content: ''; position: absolute; left: 4px; top: 16px; width: 12px; height: 12px; border-radius: 4px;
    background: linear-gradient(135deg, #4fb6ff, #7a5cff); }
  .dot { width: 14px; height: 14px; border-radius: 50%; background: #34d399; box-shadow: 0 0 14px #34d399; }
  .dot.b { background: #8b9cff; box-shadow: 0 0 14px #8b9cff; }
`;

export function cardHtml(body, extraCss = '') {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><style id="vid-card-css">${CARD_CSS}</style><style id="vid-card-extra">${extraCss}</style></head><body>${body}</body></html>`;
}

let cardOrigin = 'about:blank';
export function setCardOrigin(url) { cardOrigin = url; }

export async function card(page, body, ms, { extraCss = '', script } = {}) {
  const onCard = await page.evaluate(() => !!document.getElementById('vid-card-css')).catch(() => false);
  if (onCard) {
    // Already on a card: swap the content in place (no reload, no dark gap)
    await page.evaluate(({ body, extraCss }) => {
      document.getElementById('vid-card-extra').textContent = extraCss;
      const layer = document.getElementById('vid-layer');
      document.body.innerHTML = body;
      if (layer) document.documentElement.append(layer);
    }, { body, extraCss });
  } else {
    await page.goto(cardOrigin, { waitUntil: 'commit' });
    await page.setContent(cardHtml(body, extraCss), { waitUntil: 'load' });
    await page.evaluate(overlayScript);
  }
  await page.evaluate(() => document.fonts?.ready);
  await curtain(page, false);
  if (script) await script(page);
  await sleep(ms);
  await curtain(page, true);
}

// Types lines into a terminal card: [{ text, cls, prompt, pause }]
export async function terminal(page, lines, { charDelay = 26 } = {}) {
  for (const line of lines) {
    await page.evaluate(({ line }) => {
      const pre = document.querySelector('.term pre');
      pre.querySelector('.caret')?.remove();
      const row = document.createElement('span');
      if (line.cls) row.className = line.cls;
      pre.append(row);
      if (line.prompt) { const p = document.createElement('span'); p.className = 'p'; p.textContent = '$ '; row.append(p); }
      const text = document.createElement('span'); text.className = 'tx'; row.append(text);
      const caret = document.createElement('span'); caret.className = 'caret'; pre.append(caret);
    }, { line });
    if (line.instant) {
      await page.evaluate((t) => { const all = document.querySelectorAll('.term pre .tx'); all[all.length - 1].textContent = t; }, line.text);
    } else {
      for (const ch of line.text) {
        await page.evaluate((c) => { const all = document.querySelectorAll('.term pre .tx'); all[all.length - 1].textContent += c; }, ch);
        await sleep(charDelay);
      }
    }
    await page.evaluate(() => { const pre = document.querySelector('.term pre'); pre.insertBefore(document.createTextNode('\n'), pre.querySelector('.caret')); });
    await sleep(line.pause ?? 260);
  }
}

// Poster for a README link: a frame of the video with a play button and the running time.
export async function playPoster(browser, jpg, label) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
  const src = `data:image/jpeg;base64,${readFileSync(jpg).toString('base64')}`;
  await page.setContent(`<html><body style="margin:0;background:#000"><div style="position:relative;width:1280px;height:720px;font-family:Inter,sans-serif">
    <img src="${src}" style="width:1280px;height:720px;display:block;filter:brightness(.82)">
    <div style="position:absolute;left:82%;top:50%;width:132px;height:132px;margin:-66px 0 0 -66px;border-radius:50%;
      background:linear-gradient(135deg,#4fb6ff,#7a5cff);box-shadow:0 20px 60px rgba(60,100,255,.55),0 0 0 10px rgba(255,255,255,.12);display:grid;place-items:center">
      <svg width="54" height="54" viewBox="0 0 24 24" style="margin-left:8px"><path d="M6 4l14 8-14 8z" fill="#fff"/></svg></div>
    <div style="position:absolute;right:28px;bottom:24px;padding:8px 14px;border-radius:10px;background:rgba(0,0,0,.65);color:#fff;font-size:20px;font-weight:600">${label}</div>
  </div></body></html>`);
  await page.screenshot({ path: jpg, type: 'jpeg', quality: 88 });
  await page.close();
}
