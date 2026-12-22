// Interface test "click model for the desktop" (roadmap T16): data set from the template, target frames, model choice,
// training with pictures, clicks before and after, iPhone. Screenshots 1289–1293.
//   node e2e/feintuning-klicks.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: click model', port: 8987, rigPort: 11487, env: {},
  tests: async (t) => {
    const { page, assert, call } = t;
    let id, dataset;
    await t.step('template: every example shows its screen and the target', async () => {
      const made = await call('POST', '/finetune/presets/klickziele', { name: 'Klickziele', size: 'kompakt' });
      dataset = made.id || made.dataset.id;
      await page.goto(`${t.BASE}/#/feintuning/daten/${dataset}`);
      await page.locator('.ft-klick-screen .box').first().waitFor({ timeout: 20000 });
      await page.waitForFunction(() => [...document.querySelectorAll('.ft-klick-screen img')].slice(0, 2).every((i) => i.complete && i.naturalWidth), null, { timeout: 20000 });
      assert.match(await page.locator('.ft-kpis').innerText(), /Klickziele/i);
      await page.locator('.ft-klick-screen').first().scrollIntoViewIfNeeded();
      await t.shot('1289-click-targets-dataset');
    });
    await t.step('set up: only models that see, planned on the PC', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${dataset}&rechner=${encodeURIComponent(t.rig)}`);
      await page.locator('.ft-note-line', { hasText: 'fremden Bildschirmen' }).waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.ft-models.pick .ft-model').count(), 2);
      await t.shot('1290-klickmodell-einrichten');
    });
    await t.step('other data sets do not offer them', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${t.dataset}&rechner=${encodeURIComponent(t.rig)}`);
      await page.locator('.ft-models.pick .ft-model').first().waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.ft-models.pick .ft-model', { hasText: 'Qwen3-VL' }).count(), 0);
    });
    await t.step('result: hits before and after, clicks on the screens', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
      id = (await call('POST', '/finetune/jobs', { dataset_id: dataset, base_model: 'qwen3-vl-2b', name: 'Klickmodell', device: t.rig })).id;
      const job = await t.until(id, (j) => ['fertig', 'fehler'].includes(j.status), 600);
      assert.equal(job.status, 'fertig', job.error);
      assert.ok(job.result.deployed, job.result.deploy_error);
      assert.equal(job.result.klick_eval.count, 24);
      assert.ok(job.result.klick_eval.after > job.result.klick_eval.before);
      await page.goto(`${t.BASE}/#/feintuning/training/${id}`);
      const panel = page.locator('.ft-klickeval');
      await panel.waitFor({ timeout: 20000 });
      await panel.evaluate((el) => el.scrollIntoView({ block: 'start' }));
      await page.waitForFunction(() => [...document.querySelectorAll('.ft-klick-row img')].slice(0, 6).every((i) => i.complete && i.naturalWidth), null, { timeout: 20000 });
      await page.waitForTimeout(400);
      await t.shot('1291-clicks-before-after');
    });
    await t.step('a screen opens large', async () => {
      await page.locator('.ft-klick-open').first().click();
      await page.locator('.ft-klick-modal img').waitFor();
      await page.waitForTimeout(500);
      await t.shot('1292-klick-gross');
      await page.getByRole('button', { name: 'Schließen' }).last().click();
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1293-handy-klicks', async (m) => {
        const panel = m.locator('.ft-klick-row').nth(1);
        await panel.waitFor({ timeout: 20000 });
        await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
        await m.waitForTimeout(900);
      });
    });
  },
});
