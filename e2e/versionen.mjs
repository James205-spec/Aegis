// UI test "Dataset versions" (roadmap T11): operations create versions, one can be viewed, restored and used for a training.
// Run:  node e2e/versionen.mjs        (screenshots to docs/screenshots/1253-…1256-…)
import { run } from './lib-modelle.mjs';

await run({
  server: 'e2e/serve_modelle.py', port: 8976,
  flows: async ({ step, page, json, shot, phone, english, BASE, assert }) => {
    let set;
    const examples = async () => (await json(`/finetune/datasets/${set.id}/examples?limit=200`)).items;
    await step('Import, edits and a clean-up each leave a version', async () => {
      set = await json('/finetune/presets/it-sicherheit', {});
      await json(`/finetune/datasets/${set.id}/import`, { filename: 'fragen-buero.csv', text: `Frage;Antwort\n${['Wer sperrt eine verlorene Zugangskarte?;Die Zentrale unter der 400.', 'Darf ich private Drucker anschließen?;Nein, nur Geräte der IT.', 'Wie melde ich einen Virenfund?;Netzwerkkabel ziehen und die IT-Hotline anrufen.', 'Wohin mit alten Festplatten?;In die verschlossene Tonne im Keller.', 'Wer hat [Name] eingeladen?;Das war Frau [Name] aus dem Einkauf.'].join('\n')}\n` });
      const all = await examples();
      await json(`/finetune/examples/${all[0].id}`, { response: 'Mindestens 14 Zeichen, am besten eine Passphrase aus mehreren Wörtern.' }, 'patch');
      await json(`/finetune/examples/${all[1].id}`, { approved: false }, 'patch');
      await json(`/finetune/datasets/${set.id}/quality/fix`, { kinds: ['format', 'doppelt'] });
      await page.goto(`${BASE}/#/feintuning/daten/${set.id}`);
      await page.getByRole('link', { name: 'Versionen' }).click();
      await page.locator('.vs-item').first().waitFor();
      const titles = await page.locator('.vs-title strong').allInnerTexts();
      assert.deepEqual(titles, ['Bereinigt', 'Einzelne Änderungen', 'Import', 'Vorlage']);
    });

    await step('View a change: old and new text side by side', async () => {
      const item = page.locator('.vs-item', { hasText: 'Einzelne Änderungen' });
      await item.getByRole('button', { name: 'Ansehen' }).click();
      await item.locator('.vs-ex ins', { hasText: 'Mindestens 14 Zeichen' }).waitFor();
      assert.ok((await item.innerText()).includes('Training → Gesperrt'));
      await shot('1253-versions');
      await item.getByRole('tab', { name: 'Seitdem geändert' }).click();
      await item.getByText('1 Beispiel anders eingeordnet').waitFor();
    });

    await step('Name a state and go back to an earlier one', async () => {
      await page.getByRole('button', { name: 'Stand merken' }).click();
      await page.locator('.sheet input, .modal input').last().fill('Vor dem großen Training');
      await page.keyboard.press('Enter');
      await page.locator('.vs-title strong', { hasText: 'Vor dem großen Training' }).waitFor();
      await page.locator('.vs-item', { hasText: 'Version 1 ·' }).getByRole('button', { name: 'Weitere Aktionen' }).click();
      await page.getByRole('button', { name: 'Zurück auf diesen Stand' }).click();
      await page.getByText('Der heutige Stand bleibt als eigene Version erhalten').waitFor();
      await page.locator('button.primary, button.danger', { hasText: 'Zurück auf diesen Stand' }).click();
      await page.locator('.vs-title strong', { hasText: 'Zurück auf Version 1' }).waitFor();
      assert.equal((await examples()).length, 30);
    });

    await step('Train on a fixed version', async () => {
      await page.locator('.vs-item', { hasText: 'Vor dem großen Training' }).getByRole('button', { name: 'Weitere Aktionen' }).click();
      await page.getByRole('button', { name: 'Mit diesem Stand trainieren' }).click();
      const field = page.locator('label.field', { hasText: 'Stand des Datensatzes' });
      await field.waitFor();
      await page.waitForFunction(() => /Version 4 · Vor dem großen Training/.test([...document.querySelectorAll('select')].map((s) => s.selectedOptions[0]?.textContent).join('|')));
      await page.locator('.ft-summary').getByText('Training ·').waitFor();
      assert.match(await page.locator('.ft-summary').innerText(), /26 Training|27 Training|2\d Training/);
      await shot('1254-training-mit-version', field, 'center');
      const [request] = await Promise.all([page.waitForRequest((r) => r.url().endsWith('/finetune/jobs') && r.method() === 'POST'), page.getByRole('button', { name: 'Training starten' }).click()]);
      assert.ok(request.postDataJSON().overrides.version_id);
      await page.getByText('Version 4').first().waitFor();
    });

    await step('English and iPhone, light', async () => {
      await page.goto(`${BASE}/#/feintuning/daten/${set.id}/versionen`);
      await english(async () => { await page.locator('.vs-title strong', { hasText: 'Back to version 1' }).waitFor(); });
      await phone('light', async (p) => {
        await p.goto(`${BASE}/#/feintuning/daten/${set.id}/versionen`);
        await p.locator('.vs-item', { hasText: 'Import' }).getByRole('button', { name: 'Ansehen' }).click();
        await p.locator('.vs-ex').first().waitFor();
        await shot('1255-handy-versionen', null, null, p);
      });
    });
  },
});
