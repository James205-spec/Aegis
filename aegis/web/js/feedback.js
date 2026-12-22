// Thumbs up/down under every answer → training data (nightly list T1, 0.92.0, server: aegis/feedback.py).
// i18n: all texts from the catalog
//
// Up: question + answer become a training example. Down: a sheet asks for the better answer (optional); with one, the
// better answer becomes the example and the old one the rejected answer of a preference pair (DPO). Pressing the same
// thumb again takes the vote back.
import { post } from './api.js';
import { h, icon, modal, toast } from './ui.js';
import { t } from './i18n.js';

function ask(message) {
  return new Promise((resolve) => {
    let done = false;
    const plain = message.content.replace(/\*\*|__|`|^#+\s*/gm, '');  // the old answer without Markdown marks
    const input = h('textarea', { rows: 6, maxlength: 8000, placeholder: t('feedback.betterPlaceholder'), 'aria-label': t('feedback.betterTitle') });
    const finish = (value) => { done = true; resolve(value); };
    modal({
      title: t('feedback.betterTitle'),
      sheetClass: 'fb-sheet',
      body: h('div', { class: 'form fb-form' },
        h('p', { class: 'muted' }, t('feedback.betterIntro')),
        h('blockquote', { class: 'fb-old' }, plain.length > 400 ? `${plain.slice(0, 400)}…` : plain),
        input),
      onClose: () => { if (!done) resolve(null); },
      actions: [
        { label: t('feedback.withoutBetter'), run: () => finish('') },
        { label: t('feedback.saveBetter'), kind: 'primary', run: () => finish(input.value.trim()) },
      ],
    });
    setTimeout(() => input.focus(), 50);
  });
}

/** The two thumbs for one answer; `message.feedback` = { rating, better } from the server (or none yet). */
export function feedbackButtons(message) {
  if (typeof message.id !== 'number' || message.meta?.error) return null;
  const wrap = h('div', { class: 'fb' });  // not a span: the phone hides the footer's info spans
  const draw = () => {
    const rating = message.feedback?.rating || '';
    const button = (kind, iconName, label) => h('button', {
      class: `act fb-btn fb-${kind} ${rating === kind ? 'on' : ''}`, type: 'button', title: label, 'aria-label': label,
      'aria-pressed': String(rating === kind),
      onClick: (event) => { event.stopPropagation(); vote(kind); },
    }, icon(iconName, 13));
    wrap.replaceChildren(button('gut', 'thumbUp', t('feedback.good')), button('schlecht', 'thumbDown', t('feedback.bad')));
  };
  const vote = async (kind) => {
    const current = message.feedback?.rating || '';
    let better = '';
    if (current === kind) kind = '';  // the same thumb again: take the vote back
    else if (kind === 'schlecht') {
      better = await ask(message);
      if (better === null) return;
    }
    try {
      const result = await post(`/messages/${message.id}/feedback`, { rating: kind, better });
      message.feedback = result.rating ? { rating: result.rating, better: Boolean(result.better) } : null;
      draw();
      toast(!result.rating ? t('feedback.removed') : result.example
        ? t(result.rating === 'gut' ? 'feedback.savedExample' : 'feedback.savedPair', { dataset: result.dataset })
        : t('feedback.saved'));
    } catch (error) { toast(error.message, 'error'); }
  };
  draw();
  return wrap;
}
