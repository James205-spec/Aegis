// Interface test "model files with an importance matrix" (roadmap T14): choice before the training, live phase, result
// on the job page, another compression afterwards, iPhone. Screenshots 1285–1288.
//   node e2e/feintuning-komprimieren.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: compression', port: 8985, rigPort: 11485, env: { AEGIS_FAKE_LLAMA_DELAY: '3', AEGIS_FAKE_LLAMA_MB: '90' },
  tests: async (t) => {
    const { page, assert, call } = t;
    let id;
    await t.step('plan: choose the compression in expert mode', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${t.dataset}&rechner=${encodeURIComponent(t.rig)}`);
      await page.locator('.ft-model', { hasText: 'Qwen3 8B' }).first().click();
      await page.locator('.ft-note-line', { hasText: 'komprimiert' }).waitFor({ timeout: 20000 });
      const expert = page.locator('details', { hasText: 'Expertenmodus' }).first();
      await expert.locator('summary').first().click();
      const select = page.locator('label.field', { hasText: 'Komprimierung' }).locator('select');
      await select.selectOption('q5_K_M');
      await page.locator('.ft-note-line', { hasText: 'Q5_K_M' }).waitFor({ timeout: 10000 });
      await page.waitForTimeout(700);  // the plan redraws the fields once more
      await page.locator('label.field', { hasText: 'Komprimierung' }).scrollIntoViewIfNeeded();
      await t.shot('1285-compression-choice');
    });
    await t.step('live: the phase "Komprimieren" is one of the steps', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
      id = (await call('POST', '/finetune/jobs', { dataset_id: t.dataset, base_model: 'qwen3-8b', name: 'IT-Sicherheit Q5', device: t.rig, overrides: { quant: 'q5_K_M' } })).id;
      await t.until(id, (j) => ['umwandeln', 'wichtigkeit', 'komprimieren'].includes(j.phase), 400);
      await page.goto(`${t.BASE}/#/feintuning/training/${id}`);
      await page.locator('.ft-steps li.now', { hasText: 'Komprimieren' }).waitFor({ timeout: 8000 });
    });
    await t.step('result: size and importance matrix on the job page', async () => {
      const job = await t.until(id, (j) => j.status === 'fertig', 400);
      assert.ok(job.result.deployed, job.result.deploy_error);
      assert.equal(job.result.gguf.quant, 'q5_K_M');
      assert.ok(job.result.gguf.imatrix, job.result.gguf.imatrix_note);
      const panel = page.locator('.ft-deploy.ok');
      await panel.waitFor({ timeout: 15000 });
      assert.match(await panel.innerText(), /Q5_K_M mit Wichtigkeitsmatrix/);
      await panel.scrollIntoViewIfNeeded();
      await t.shot('1286-compression-result');
    });
    await t.step('compress again: choice, progress, new file', async () => {
      await page.getByRole('button', { name: 'Neu komprimieren' }).click();
      await page.locator('.action-row', { hasText: 'aktuell' }).waitFor();
      await page.waitForTimeout(300);
      await t.shot('1287-compress-again');
      await page.locator('.action-row', { hasText: 'Q8_0' }).click();
      await page.locator('.ft-rebuild').waitFor({ timeout: 8000 });
      const job = await t.until(id, (j) => !j.rebuilding, 200);
      assert.equal(job.result.rebuild_error, undefined);
      assert.equal(job.result.gguf.quant, 'q8_0');
      await page.locator('.ft-deploy.ok', { hasText: 'Q8_0' }).waitFor({ timeout: 15000 });
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1288-handy-komprimierung', async (m) => {
        const panel = m.locator('.ft-deploy.ok');
        await panel.waitFor({ timeout: 20000 });
        await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
      });
    });
  },
});
