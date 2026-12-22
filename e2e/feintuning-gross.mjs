// Interface test "large models on a 16 GB card" (roadmap T3): plan for Qwen3 32B on an RTX 5080 with layers in main
// memory, live training, iPhone. Screenshots 1280–1282.
//   node e2e/feintuning-gross.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: 32B on a 16 GB card', port: 8970, rigPort: 11470, env: { AEGIS_E2E_PC: '5080' },
  tests: async (t) => {
    const { page, assert, call } = t;
    let id;
    await t.step('plan: Qwen3 32B fits, layers live in main memory', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${t.dataset}&rechner=${encodeURIComponent(t.rig)}`);
      await page.locator('.ft-model', { hasText: 'Qwen3 32B' }).first().click();
      const summary = page.locator('.ft-summary', { hasText: 'Ausgelagert' });
      await summary.waitFor({ timeout: 20000 });
      const text = await summary.innerText();
      assert.match(text, /Ausgelagert\s*\d+ von 64 Schichten im Arbeitsspeicher des PCs/);
      assert.match(text, /QLoRA \(4 Bit\)/);
      assert.match(text, /von 16 GB/);
      await page.locator('.ft-summary h3').scrollIntoViewIfNeeded();
      await t.shot('1280-qlora-32b-plan');
    });
    await t.step('live: training card names the swapped layers', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.4 });
      id = (await call('POST', '/finetune/jobs', { dataset_id: t.dataset, base_model: 'qwen3-32b', name: 'IT-Sicherheit 32B', device: t.rig })).id;
      await t.until(id, (j) => j.progress?.technik?.swap && (j.progress.train || []).length > 3);
      await page.goto(`${t.BASE}/#/feintuning/training/${id}`);
      await page.locator('.ft-tech-chip', { hasText: 'von 64 Schichten ausgelagert' }).waitFor({ timeout: 15000 });
      await page.waitForTimeout(800);
      await t.shot('1281-qlora-32b-live');
    });
    await t.step('iPhone: the same card', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1282-handy-qlora-32b', async (m) => {
        const chip = m.locator('.ft-tech-chip', { hasText: 'ausgelagert' });
        await chip.waitFor({ timeout: 20000 });
        await m.locator('.ft-tech').evaluate((el) => el.scrollIntoView({ block: 'center' }));
      });
    });
    await t.step('finished and deployed', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
      const job = await t.until(id, (j) => j.status === 'fertig', 400);
      assert.ok(job.result.deployed, job.result.deploy_error);
      assert.ok(job.result.technik.swap > 0);
    });
  },
});
