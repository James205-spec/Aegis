// Aufgaben-Board (Kanban) für die Zusammenarbeit im Team.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { state } from '../app.js';
import { clear, confirmDialog, field, h, icon, initials, isoDateLabel, modal, relTime, toast } from '../ui.js';
import { lazy, t } from '../i18n.js';

const COLUMNS = lazy(() => [['offen', t('todos.offen')], ['in_arbeit', t('todos.inArbeit')], ['erledigt', t('todos.erledigt')]]);
const PRIORITY = lazy(() => ({ hoch: t('todos.hoch'), normal: t('todos.normal'), niedrig: t('todos.niedrig') }));

export async function renderTodos(main) {
  const lead = state.user.role !== 'mitarbeiter';
  let scope = 'sichtbar';
  let todos = [];
  const colleagues = await get('/colleagues');
  const board = h('div', { class: 'board' });
  const tabs = h('div', { class: 'segmented', role: 'tablist' });

  const load = async () => { todos = await get(`/todos?scope=${scope}`); draw(); };

  const today = new Date().toISOString().slice(0, 10);

  function card(todo) {
    const overdue = todo.due_date && todo.due_date < today && todo.status !== 'erledigt';
    return h('article', {
      class: `todo glass prio-${todo.priority}`, draggable: 'true', tabindex: '0',
      onDragstart: (event) => { event.dataTransfer.setData('text/plain', String(todo.id)); event.currentTarget.classList.add('dragging'); },
      onDragend: (event) => event.currentTarget.classList.remove('dragging'),
      onClick: () => edit(todo),
      onKeydown: (event) => { if (event.key === 'Enter') edit(todo); },
    },
    h('div', { class: 'todo-top' },
      todo.priority !== 'normal' ? h('span', { class: `badge prio ${todo.priority}` }, PRIORITY[todo.priority]) : null,
      h('span', { class: 'grow' }),
      todo.status !== 'erledigt' ? h('button', {
        class: 'icon-btn done-btn', type: 'button', title: t('todos.alsErledigtMarkieren'),
        onClick: async (event) => { event.stopPropagation(); await patch(`/todos/${todo.id}`, { status: 'erledigt' }); load(); },
      }, icon('check', 16)) : null),
    h('h3', {}, todo.title),
    todo.description ? h('p', { class: 'muted' }, todo.description.length > 110 ? `${todo.description.slice(0, 110)}…` : todo.description) : null,
    h('footer', {},
      h('span', { class: 'avatar small', title: t('todos.zustaendig', { v1: todo.assignee_name || '–' }) }, initials(todo.assignee_name)),
      h('span', { class: 'who' }, todo.assignee_name || t('todos.nichtZugewiesen')),
      h('span', { class: 'grow' }),
      todo.comment_count ? h('span', { class: 'meta' }, icon('chat', 13), todo.comment_count) : null,
      todo.due_date ? h('span', { class: `meta ${overdue ? 'overdue' : ''}`, title: overdue ? t('todos.ueberfaellig') : t('todos.faellig') }, icon('calendar', 13), isoDateLabel(todo.due_date)) : null));
  }

  function draw() {
    clear(tabs, [['sichtbar', lead ? t('todos.alleImUnternehmen') : t('todos.alleMeine')], ['meine', t('todos.mirZugewiesen')], ['erstellt', t('todos.vonMirErstellt')]].map(([id, label]) => h('button', {
      type: 'button', class: scope === id ? 'active' : '', role: 'tab', 'aria-selected': String(scope === id),
      onClick: () => { scope = id; load(); },
    }, label)));
    clear(board, COLUMNS.map(([status, label]) => {
      const items = todos.filter((todo) => todo.status === status);
      const column = h('section', {
        class: 'column',
        onDragover: (event) => { event.preventDefault(); column.classList.add('over'); },
        onDragleave: () => column.classList.remove('over'),
        onDrop: async (event) => {
          event.preventDefault();
          column.classList.remove('over');
          const id = Number(event.dataTransfer.getData('text/plain'));
          const todo = todos.find((todo) => todo.id === id);
          if (!todo || todo.status === status) return;
          try { await patch(`/todos/${id}`, { status }); } catch (error) { toast(error.message, 'error'); }
          load();
        },
      },
      h('header', {}, h('span', { class: `dot ${status}` }), h('h2', {}, label), h('span', { class: 'count' }, items.length)),
      items.length ? items.map(card) : h('p', { class: 'muted small column-empty' }, t('todos.keineAufgaben')));
      return column;
    }));
  }

  async function edit(todo) {
    const isNew = !todo;
    const title = h('input', { type: 'text', value: todo?.title || '', required: true, placeholder: t('todos.wasIstZuTun') });
    const description = h('textarea', { rows: 3, placeholder: t('todos.detailsOptional') }, todo?.description || '');
    const assignee = h('select', {}, colleagues.map((c) => h('option', { value: c.id, selected: c.id === (todo ? todo.assignee_id : state.user.id) }, `${c.name}${c.department ? ` · ${c.department}` : ''}`)));
    const due = h('input', { type: 'date', value: todo?.due_date || '' });
    const priority = h('select', {}, Object.entries(PRIORITY).map(([id, label]) => h('option', { value: id, selected: id === (todo?.priority || 'normal') }, label)));
    const status = h('select', {}, COLUMNS.map(([id, label]) => h('option', { value: id, selected: id === (todo?.status || 'offen') }, label)));
    const commentList = h('div', { class: 'comments' });
    const commentInput = h('input', { type: 'text', placeholder: t('todos.kommentarSchreiben') });
    const loadComments = async () => {
      const items = await get(`/todos/${todo.id}/comments`);
      clear(commentList, items.length ? items.map((c) => h('div', { class: 'comment' }, h('span', { class: 'avatar small' }, initials(c.user_name)),
        h('div', {}, h('strong', {}, c.user_name), h('time', {}, relTime(c.created_at)), h('p', {}, c.text)))) : h('p', { class: 'muted small' }, t('todos.nochKeineKommentare')));
    };
    if (!isNew) loadComments();
    const canDelete = !isNew && (todo.creator_id === state.user.id || lead);

    modal({
      title: isNew ? t('todos.neueAufgabe') : t('todos.aufgabeBearbeiten'),
      wide: !isNew,
      body: h('div', { class: 'form' },
        field(t('todos.titel'), title), field(t('todos.beschreibung'), description),
        h('div', { class: 'form-row' }, field(t('todos.zustaendig2'), assignee), field(t('todos.faelligAm'), due)),
        h('div', { class: 'form-row' }, field(t('todos.prioritaet'), priority), field(t('todos.status'), status)),
        isNew ? null : [h('p', { class: 'muted small' }, t('todos.erstelltVon', { creator_name: todo.creator_name, created_at: relTime(todo.created_at) })),
          h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('todos.kommentare')), commentList,
            h('form', {
              class: 'search-form',
              onSubmit: async (event) => {
                event.preventDefault();
                if (!commentInput.value.trim()) return;
                try { await post(`/todos/${todo.id}/comments`, { text: commentInput.value }); commentInput.value = ''; loadComments(); } catch (error) { toast(error.message, 'error'); }
              },
            }, commentInput, h('button', { class: 'btn', type: 'submit' }, t('todos.senden'))))]),
      onClose: load,
      actions: [
        canDelete ? {
          label: t('common.delete'), kind: 'danger',
          run: async () => { if (!await confirmDialog(t('todos.aufgabeLoeschen'), t('todos.wirdGeloescht', { title: todo.title }))) return false; await del(`/todos/${todo.id}`); toast(t('todos.aufgabeGeloescht')); return true; },
        } : null,
        { label: t('common.cancel') },
        {
          label: isNew ? t('todos.anlegen') : t('common.save'), kind: 'primary',
          run: async () => {
            const body = { title: title.value, description: description.value, assignee_id: Number(assignee.value), due_date: due.value, priority: priority.value, status: status.value };
            if (isNew) await post('/todos', { ...body, due_date: due.value || null });
            else await patch(`/todos/${todo.id}`, body);
            toast(isNew ? t('todos.aufgabeAngelegt') : t('todos.gespeichert'));
          },
        }].filter(Boolean),
    });
  }

  clear(main, h('div', { class: 'page wide' },
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('todos.aufgaben')), h('p', { class: 'muted' }, lead ? t('todos.mitIhrerRolleSehen') : t('todos.sieSehenAufgabenDie'))),
      h('div', { class: 'row' }, tabs, h('button', { class: 'btn primary', type: 'button', onClick: () => edit(null) }, icon('plus', 16), t('todos.neueAufgabe')))),
    board));
  await load();
}
