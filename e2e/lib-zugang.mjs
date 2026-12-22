// Checks for accessibility without a foreign library: names, states, headings (`problems`) and contrast measured on the
// picture itself, so glass, gradients and glows count as they are really seen (`contrastProblems`).

/** Runs in the page: what a screen reader could not name, or would read out wrongly. */
export const problems = (page) => page.evaluate(() => {
  const out = [];
  const shown = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden' && !el.closest('[aria-hidden="true"], [inert]');
  const text = (el) => {
    const clone = el.cloneNode(true);
    clone.querySelectorAll('[aria-hidden="true"], select, option').forEach((x) => x.remove());
    clone.querySelectorAll('[aria-label]').forEach((x) => x.append(x.getAttribute('aria-label')));
    clone.querySelectorAll('img[alt]').forEach((x) => x.replaceWith(x.alt));
    return clone.textContent.trim();
  };
  const byId = (ids) => (ids || '').split(/\s+/).map((id) => document.getElementById(id)?.textContent.trim() || '').join(' ').trim();
  const name = (el) => el.getAttribute('aria-label')?.trim() || byId(el.getAttribute('aria-labelledby')) || [...(el.labels || [])].map(text).join(' ').trim()
    || (['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName) ? '' : text(el)) || el.title?.trim() || el.placeholder?.trim() || '';
  const say = (what, el) => out.push(`${what}: ${el.outerHTML.replace(/\s+/g, ' ').slice(0, 130)}`);
  for (const el of document.querySelectorAll('a[href], button, input:not([type="hidden"]), select, textarea, summary, [role="button"], [role="tab"], [role="radio"], [role="option"], [role="dialog"], [role="img"], [tabindex="0"]:not(.table-wrap)')) {
    if (shown(el) && !name(el)) say('no name', el);
  }
  for (const el of document.querySelectorAll('img:not([alt])')) if (shown(el)) say('image without alt', el);
  for (const el of document.querySelectorAll('[role="tab"]:not([aria-selected]), [role="radio"]:not([aria-checked]), [role="option"]:not([aria-selected])')) if (shown(el)) say('no state', el);
  for (const el of document.querySelectorAll('[role="button"]:not([tabindex]):not(button)')) if (shown(el) && !el.parentElement.closest('button, a, [role="button"]')) say('not reachable by keyboard', el);
  for (const el of document.querySelectorAll('th')) if (shown(el) && !el.textContent.trim()) say('empty column title', el);
  const ids = new Map();
  for (const el of document.querySelectorAll('[aria-labelledby], [aria-describedby], [aria-controls]')) {
    for (const attr of ['aria-labelledby', 'aria-describedby', 'aria-controls']) for (const id of (el.getAttribute(attr) || '').split(/\s+/).filter(Boolean)) ids.set(id, el);
  }
  for (const [id, el] of ids) if (shown(el) && document.querySelectorAll(`[id="${CSS.escape(id)}"]`).length !== 1) say(`#${id} does not exist exactly once`, el);
  const main = document.getElementById('main');
  let before = 0;
  for (const el of main?.querySelectorAll('h1, h2, h3, h4, h5') || []) {
    if (!shown(el)) continue;
    const level = Number(el.getAttribute('aria-level') || el.tagName[1]);
    if (before && level > before + 1) say(`heading jumps from ${before} to ${level}`, el);
    before = level;
  }
  return out;
});

/** Texts with less contrast than WCAG AA asks for (4.5:1, large text 3:1). `decoder` is any other page, it reads the picture. */
export async function contrastProblems(page, decoder, factor = 1) {
  await page.bringToFront();
  // Measured is the finished page, not one that is still fading in
  const still = await page.addStyleTag({ content: '*, *::before, *::after { animation: none !important; transition: none !important }' });
  await page.waitForTimeout(80);
  const texts = await page.evaluate(() => {
    const list = [];
    const rgba = (css) => { const m = css.match(/[\d.]+/g)?.map(Number) || [0, 0, 0]; if (css.startsWith('color(srgb')) { m[0] *= 255; m[1] *= 255; m[2] *= 255; } return [m[0], m[1], m[2], m[3] ?? 1]; };
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      const el = node.parentElement;
      if (!/[\p{L}\p{N}]/u.test(node.data) || !el || el.closest('[aria-hidden="true"], [inert], :disabled, .disabled, [aria-disabled="true"], .sr-only, .skip-link, script, style, svg, select, canvas')) continue;
      const style = getComputedStyle(el);
      if (style.visibility === 'hidden' || style.webkitBackgroundClip === 'text' || style.backgroundClip === 'text') continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const line = range.getClientRects()[0];
      if (!line) continue;
      const r = { left: line.left, top: line.top, right: line.right, bottom: line.bottom };
      for (let up = el; up && up !== document.body; up = up.parentElement) {  // only the part that is not cut off
        if (getComputedStyle(up).overflow === 'visible') continue;
        const box = up.getBoundingClientRect();
        r.left = Math.max(r.left, box.left); r.top = Math.max(r.top, box.top); r.right = Math.min(r.right, box.right); r.bottom = Math.min(r.bottom, box.bottom);
      }
      r.width = r.right - r.left; r.height = r.bottom - r.top;
      if (r.width < 4 || r.height < 4 || r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) continue;
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      if (!top || !(el.contains(top) || top.contains(el))) continue;  // covered by something else
      let opacity = 1;
      let faded = false;
      for (let up = el; up; up = up.parentElement) { const s = getComputedStyle(up); opacity *= Number(s.opacity); faded ||= /gradient/.test(s.maskImage || s.webkitMaskImage || ''); }
      if (faded) continue;  // runs out softly at the edge of a scrolling list
      const size = parseFloat(style.fontSize);
      const [cr, cg, cb, ca] = rgba(style.color);
      list.push({ x: r.left, y: r.top, w: r.width, h: r.height, color: [cr, cg, cb], alpha: ca * opacity, large: size >= 24 || (size >= 18.6 && Number(style.fontWeight) >= 700), text: node.data.trim().slice(0, 40), where: `${el.tagName.toLowerCase()}.${String(el.className).trim().replace(/\s+/g, '.')}` });
    }
    return list;
  });
  const hide = await page.addStyleTag({ content: '*, *::before, *::after { color: transparent !important; -webkit-text-fill-color: transparent !important; text-shadow: none !important; transition: none !important } ::placeholder { color: transparent !important }' });
  const picture = (await page.screenshot({ scale: 'css' })).toString('base64');
  for (const style of [hide, still]) await style.evaluate((el) => el.remove());
  return decoder.evaluate(async ({ picture, texts, factor }) => {
    const image = new Image();
    image.src = `data:image/png;base64,${picture}`;
    await image.decode();
    const canvas = Object.assign(document.createElement('canvas'), { width: image.width, height: image.height });
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(image, 0, 0);
    const lum = ([r, g, b]) => [r, g, b].map((v) => { const c = v / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const found = [];
    for (const item of texts) {
      const px = ctx.getImageData(Math.round(item.x), Math.round(item.y), Math.max(1, Math.round(item.w)), Math.max(1, Math.round(item.h))).data;
      const ratios = [];
      for (let i = 0; i < px.length; i += 4 * 7) {
        const back = [px[i], px[i + 1], px[i + 2]];
        const a = lum(item.color.map((v, k) => v * item.alpha + back[k] * (1 - item.alpha)));
        const b = lum(back);
        ratios.push((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05));
      }
      ratios.sort((x, y) => x - y);
      const ratio = ratios[Math.floor(ratios.length * 0.15)];  // a badly placed letter counts, a single pixel at the edge does not
      if (ratio < (item.large ? 3 : 4.5) * factor) found.push(`${ratio.toFixed(2)} ${item.where} “${item.text}”`);
    }
    return found;
  }, { picture, texts, factor });
}
