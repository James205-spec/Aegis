// Interface test "reading before learning" (roadmap T15): choose knowledge bases, watch the reading, before/after, iPhone.
// Screenshots 1305–1308.
//   node e2e/feintuning-vorwissen.mjs
import { run } from './training-helfer.mjs';

const manual = (topic, n) => Array.from({ length: n }, (_, i) => `Kapitel ${i + 1}: ${topic}. Für Vorgang ${(i + 1) * 7} gilt die Regel WZ-${String(i + 1).padStart(3, '0')}. `
  + `Die Schichtleitung trägt den Vorgang in die Wochenliste ein, prüft Halle ${(i % 9) + 1} und meldet Abweichungen vor ${(i % 12) + 6} Uhr an die Arbeitsvorbereitung.`).join('\n\n');

await run({
  title: 'Ægis fine-tuning: reading before learning', port: 8994, rigPort: 11494, env: { AEGIS_FAKE_MLX_DELAY: '0.004' },
  tests: async (t) => {
    const { page, assert, call } = t;
    let set;
    let id;
    await t.step('two knowledge bases and a dataset', async () => {
      for (const [name, topic, n] of [['Werkshandbuch', 'Fertigung und Rüsten', 2400], ['Qualitätsregeln', 'Prüfen und Freigeben', 900]]) {
        const kb = await call('POST', '/kb', { name, description: topic });
        const answer = await page.context().request.post(`${t.BASE}/api/kb/${kb.id}/documents`, {
          headers: { Origin: t.BASE }, multipart: { files: { name: `${name}.txt`, mimeType: 'text/plain', buffer: Buffer.from(manual(topic, n)) } } });
        assert.ok(answer.ok() && (await answer.json()).results[0].ok);
      }
      set = await call('POST', '/finetune/datasets', { name: 'Werksassistent', kind: 'frei', system_prompt: 'Du hilfst in der Fertigung.' });
      await call('POST', `/finetune/datasets/${set.id}/examples`, { items: Array.from({ length: 40 }, (_, i) => ({ prompt: `Was gilt für Vorgang ${i + 1}?`, response: `Vorgang ${i + 1} trägt die Schichtleitung in die Wochenliste ein und prüft Halle ${(i % 9) + 1}.` })) });
      await call('POST', '/e2e/rechner', { train_delay: 0.12 });
    });
    await t.step('choose what the model reads first', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${set.id}&rechner=${encodeURIComponent(t.rig)}`);
      const box = page.locator('.rd-setup');
      await box.locator('.ft-kb', { hasText: 'Werkshandbuch' }).waitFor({ timeout: 20000 });
      assert.equal(await box.locator('.rd-passes').count(), 0);
      await box.locator('.ft-kb', { hasText: 'Werkshandbuch' }).click();
      await box.locator('.ft-kb', { hasText: 'Qualitätsregeln' }).click();
      await box.getByText(/Schritte lesen, jeder Text etwa 2/).waitFor({ timeout: 15000 });
      await box.getByRole('button', { name: '3×' }).click();
      await box.getByText(/jeder Text etwa 3/).waitFor({ timeout: 15000 });
      assert.match(await page.locator('.ft-summary').innerText(), /Liest zuerst[\s\S]*Werkshandbuch, Qualitätsregeln/);
      await box.scrollIntoViewIfNeeded();
      await t.shot('1305-prior-knowledge-choice');
    });
    await t.step('the training reads first', async () => {
      await page.getByRole('button', { name: 'Training starten' }).click();
      await page.waitForURL(/feintuning\/training\/[0-9a-f]+$/, { timeout: 15000 });
      id = page.url().split('/').pop();
      const steps = (await t.job(id)).params.texts.steps;
      await t.until(id, (j) => j.phase === 'lesen' && j.progress.iteration > steps * 0.6, 300);
      await page.locator('.rd-panel', { hasText: 'Das Modell liest' }).waitFor({ timeout: 15000 });
      await page.locator('.ft-chart .reading').waitFor({ state: 'attached', timeout: 15000 });
      await page.evaluate(() => document.getElementById('main').scrollTo(0, 0));
      await t.shot('1306-vorwissen-liest');
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
    });
    await t.step('the result shows what reading changed', async () => {
      const job = await t.until(id, (j) => j.status === 'fertig', 600);
      assert.ok(job.progress.vorwissen.start > job.progress.vorwissen.ergebnis);
      await page.locator('.rd-row.ergebnis').waitFor({ timeout: 20000 });
      await page.locator('.rd-panel', { hasText: 'Das Lesen hat gewirkt' }).waitFor({ timeout: 20000 });
      assert.equal(await page.locator('.rd-row').count(), 3);
      await page.evaluate(() => document.getElementById('main').scrollTo(0, 0));
      await t.shot('1307-vorwissen-ergebnis');
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1308-handy-vorwissen', async (m) => {
        await m.locator('.rd-verdict').waitFor({ timeout: 20000 });
        await m.locator('.rd-panel').scrollIntoViewIfNeeded();
      });
    });
  },
});
