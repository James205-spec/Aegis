// Interface test "long context" (roadmap T20): examples with whole documents, the plan keeps them whole, a model that reads less, iPhone.
// Screenshots 1315–1317.
//   node e2e/feintuning-lang.mjs
import { run } from './training-helfer.mjs';

const RULES = ['Die Wartung der Anlage erfolgt nach Plan und wird im Protokoll der Schicht vermerkt.', 'Abweichungen meldet die Schichtleitung noch am selben Tag an die Technik.', 'Vor jedem Eingriff wird die Anlage gesichert und die Freigabe eingeholt.', 'Ersatzteile werden mit Nummer und Datum aus dem Lager gebucht.'];
const handbook = (i) => `Betriebshandbuch Halle ${i + 1}\n\n${Array.from({ length: 230 }, (_, k) => `${k + 1}. ${RULES[(i + k) % RULES.length]} Gültig für Abschnitt ${k + 1}.`).join('\n')}`;

await run({
  title: 'Ægis fine-tuning: long context', port: 8997, rigPort: 11497, env: { AEGIS_FAKE_CUDA_DELAY: '0.002' },
  tests: async (t) => {
    const { page, assert, call } = t;
    let set;
    const open = (model) => page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${set.id}&rechner=${encodeURIComponent(t.rig)}&modell=${model}`);
    await t.step('whole documents stay whole in the dataset', async () => {
      set = await call('POST', '/finetune/datasets', { name: 'Betriebshandbücher', kind: 'frei', system_prompt: 'Du beantwortest Fragen zu Dokumenten.' });
      const items = Array.from({ length: 60 }, (_, i) => (i % 4 ? { prompt: `Wer meldet Störung ${i}?`, response: `Störung ${i} meldet die Schichtleitung.` } : { prompt: `${handbook(i)}\n\nWer meldet Abweichungen in Halle ${i + 1}?`, response: 'Die Schichtleitung meldet sie noch am selben Tag an die Technik.' }));
      await call('POST', `/finetune/datasets/${set.id}/examples`, { items });
      const kept = (await call('GET', `/finetune/datasets/${set.id}/examples?limit=100`)).items.filter((e) => e.prompt.length > 8000);
      assert.equal(kept.length, 15);
      assert.ok(kept.every((e) => /Wer meldet Abweichungen in Halle \d+\?$/.test(e.prompt)));
      await page.goto(`${t.BASE}/#/feintuning/daten/${set.id}`);
      await page.getByText('Betriebshandbuch Halle').first().waitFor({ timeout: 20000 });
      const more = page.getByRole('button', { name: /Ganzen Text zeigen/ });
      const entry = page.locator('.ft-example', { has: page.locator('.ft-long') }).first();
      assert.match(await entry.innerText(), /Betriebshandbuch Halle[\s\S]*…[\s\S]*Wer meldet Abweichungen in Halle \d+\?/);
      assert.ok((await entry.boundingBox()).height < 500, 'a long example fills the list');
      await more.first().click();
      assert.ok((await entry.boundingBox()).height > 3000);
      await page.getByRole('button', { name: 'Text einklappen' }).click();
      assert.ok((await entry.boundingBox()).height < 500);
      await entry.scrollIntoViewIfNeeded();
      await t.shot('1316-lange-beispiele');
    });
    let id;
    await t.step('the plan takes the length of the examples', async () => {
      await open('llama3.2-3b');
      await page.locator('.ft-summary dd', { hasText: /bis [3-9]\.\d{3} Tokens je Beispiel/ }).waitFor({ timeout: 20000 });
      const note = page.getByText(/Langer Kontext: 15 Beispiele/);
      await note.first().scrollIntoViewIfNeeded();
      await t.shot('1315-long-context');
      await page.getByRole('button', { name: /Training (starten|planen)/ }).click();
      await page.waitForURL(/feintuning\/training\/[0-9a-f]+$/, { timeout: 15000 });
      id = page.url().split('/').pop();
      const job = await t.until(id, (j) => j.status === 'fertig', 300);
      assert.ok(job.params.max_seq_length > 2048 && job.params.prepared.shortened === 0, JSON.stringify(job.params.prepared));
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/daten/${set.id}`, '1317-handy-lange-beispiele', async (m) => {
        await m.getByRole('button', { name: /Ganzen Text zeigen/ }).first().waitFor({ timeout: 20000 });
        await m.locator('.ft-example', { has: m.locator('.ft-long') }).first().scrollIntoViewIfNeeded();
        assert.ok(await m.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      });
    });
  },
});
