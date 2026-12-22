// UI test "Judge" (roadmap T12): a second local model grades the answers of a training before and after, blind, with
// controls; grades and reasons stand next to the evaluation without AI.
// Run:  node e2e/pruefer.mjs        (screenshots to docs/screenshots/1256-…1259-…)
import { run } from './lib-modelle.mjs';

await run({
  server: 'e2e/serve_modelle.py', port: 8977, env: { AEGIS_CHAT_DELAY: '0.8' },
  flows: async ({ step, page, api, json, shot, phone, english, BASE, assert }) => {
    const { id } = await (await api.post(`${BASE}/e2e/training`)).json();
    await step('Choose the judge: the trained model itself is not offered', async () => {
      await page.goto(`${BASE}/#/feintuning/training/${id}`);
      await page.locator('.jd-offer').getByRole('button', { name: 'Prüfen lassen' }).click();
      const sheet = page.locator('.ft-modal');
      await sheet.waitFor();
      const options = await sheet.locator('select option').allInnerTexts();
      assert.equal(options.length, 2, options.join(', '));
      assert.ok(!options.some((o) => o.includes('aegis')), options.join(', '));
      await shot('1256-pruefer-waehlen');
    });

    await step('It grades in the background and shows how far it is', async () => {
      await page.locator('.ft-modal').getByRole('button', { name: 'Prüfen lassen' }).click();
      await page.locator('.jd-run', { hasText: /Antwort [1-9]\d* von 12/ }).waitFor();
      await shot('1257-pruefer-laeuft', page.locator('.jd-run'), 'center');
      const status = await json('/leitstand').catch(() => null);
      if (status) assert.ok(JSON.stringify(status).includes('Prüfer'), 'control room shows the judge');
    });

    await step('Result next to the word score, reason under every answer', async () => {
      const panel = page.locator('.jd-panel');
      await panel.waitFor({ timeout: 60000 });
      const text = await panel.innerText();
      assert.ok(/3 besser, 1 schlechter/.test(text) && text.includes('Kontrolle bestanden'), text);
      assert.equal(await page.locator('.jd-note').count(), 8);
      await shot('1258-judge-result', panel, 'start');
      await english(async () => { await page.getByText('Rating by a second model').waitFor(); });
    });

    await step('iPhone, light', async () => {
      await phone('light', async (p) => {
        await p.goto(`${BASE}/#/feintuning/training/${id}`);
        await p.locator('.jd-panel').waitFor();
        await shot('1259-handy-pruefer', p.locator('.jd-panel'), 'start', p);
      });
    });

    await step('Automatic from now on, and in the comparison', async () => {
      await page.locator('.jd-again').click();
      await page.locator('.ft-modal .ft-check input').check();
      await page.locator('.ft-modal').getByRole('button', { name: 'Prüfen lassen' }).click();
      await page.locator('.jd-run').waitFor();
      assert.ok((await json(`/finetune/jobs/${id}/judge`)).auto);
      await page.locator('.jd-run').getByRole('button', { name: 'Abbrechen' }).click();
      await page.locator('.jd-panel').waitFor();
      await page.goto(`${BASE}/#/feintuning/vergleich?ids=${id}`);
      await page.locator('.ft-variant dt', { hasText: 'Prüfer' }).waitFor();
    });
  },
});
