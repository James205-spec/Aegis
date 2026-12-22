// Interface test "merging trainings" (roadmap T13): choose trainings and recipe, merged on the KI-Rechner, result, comparison, iPhone.
// Screenshots 1301–1304.
//   node e2e/feintuning-mischen.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: merging', port: 8992, rigPort: 11492, env: { AEGIS_FAKE_MLX_DELAY: '0.004' },
  tests: async (t) => {
    const { page, assert, call } = t;
    const ids = [];
    let merged;
    await t.step('two finished trainings on different subjects', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
      const sets = [['Kundenservice', (i) => [`Wo ist Lieferung ${i}?`, `Lieferung ${i} ist unterwegs und kommt in ${2 + (i % 3)} Tagen an.`]],
        ['Reiserichtlinie', (i) => [`Was gilt für Reise ${i}?`, `Für Reise ${i} buchen wir die Bahn, 2. Klasse, und ein Hotel bis ${90 + i} Euro.`]]];
      for (const [name, make] of sets) {
        const set = await call('POST', '/finetune/datasets', { name, kind: 'frei', system_prompt: `Du hilfst beim Thema ${name}.` });
        await call('POST', `/finetune/datasets/${set.id}/examples`, { items: Array.from({ length: 30 }, (_, i) => { const [prompt, response] = make(i + 1); return { prompt, response }; }) });
        ids.push((await call('POST', '/finetune/jobs', { dataset_id: set.id, base_model: 'qwen3-4b', preset: 'schnell', name, device: t.rig })).id);
      }
      for (const id of ids) await t.until(id, (j) => j.status === 'fertig', 400);
    });
    await t.step('choose trainings, shares and recipe', async () => {
      await page.goto(`${t.BASE}/#/feintuning`);
      await page.getByRole('link', { name: 'Zusammenführen' }).first().click();
      await page.getByRole('heading', { level: 1, name: 'Trainings zusammenführen' }).waitFor({ timeout: 15000 });
      assert.match(await page.locator('.mg').innerText(), /mindestens zwei/);
      for (const name of ['Kundenservice', 'Reiserichtlinie']) await page.locator('.mg-pick', { hasText: name }).click();
      await page.locator('.mg-kind.on', { hasText: 'TIES' }).waitFor({ timeout: 10000 });
      assert.match(await page.locator('.mg').innerText(), /verschiedene Themen[\s\S]*Empfohlen/i);
      const share = page.getByRole('slider', { name: 'Anteil von Kundenservice' });
      await share.fill('75');
      assert.match(await page.locator('.mg-item', { hasText: 'Kundenservice' }).innerText(), /60 %/);
      await page.locator('.mg input[type="text"]').fill('Büro komplett');
      await t.shot('1301-zusammenfuehren-auswahl');
      await page.locator('.mg-kind', { hasText: 'SLERP' }).click();
      await page.getByText('2 Verfahren: Ægis baut je ein Modell').waitFor();
      await page.locator('.mg-kind', { hasText: 'SLERP' }).click();
    });
    await t.step('merged and checked on the questions of both datasets', async () => {
      await page.getByRole('button', { name: 'Zusammenführen und prüfen' }).click();
      await page.getByRole('heading', { level: 1, name: 'Büro komplett' }).waitFor({ timeout: 15000 });
      merged = page.url().split('/').pop();
      const job = await t.until(merged, (j) => j.status === 'fertig', 200);
      assert.equal(job.result.merge.sources.length, 2);
      assert.ok(job.result.merge.sources.every((s) => s.merged_score != null));
      await page.locator('.mg-result').waitFor({ timeout: 20000 });
      assert.match(await page.locator('.mg-result').innerText(), /Aus 2 Trainings zusammengeführt \(TIES\)[\s\S]*Kundenservice[\s\S]*60 %[\s\S]*Ähnlichkeit/);
      assert.equal(await page.locator('.ft-live-ring').count(), 0);
      await page.evaluate(() => document.getElementById('main').scrollTo(0, 0));
      await t.shot('1302-zusammenfuehren-ergebnis');
    });
    await t.step('next to the original models', async () => {
      await page.getByRole('link', { name: 'Mit den Ausgangsmodellen vergleichen' }).click();
      await page.locator('.ft-variant', { hasText: 'Büro komplett' }).waitFor({ timeout: 15000 });
      assert.equal(await page.locator('.ft-variant').count(), 3);
      await t.shot('1303-zusammenfuehren-vergleich');
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/mischen?ids=${ids.join(',')}`, '1304-handy-zusammenfuehren', async (m) => {
        await m.locator('.mg-kind.on').waitFor({ timeout: 20000 });
      });
    });
  },
});
