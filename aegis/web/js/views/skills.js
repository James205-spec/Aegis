// Skills-Seite (2026-12-10): eigene Skills ganz oben, dann Konnektoren mit Marken-Symbolen, Geld (Wallets/Konto
// mit Geldsperre), mitgelieferte Skills und Werkzeuge. Unterseiten: #/skills/neu, #/skills/s/<id> (Editor),
// #/skills/konnektor/<typ> (verbinden), #/skills/k/<id>, #/skills/geld, #/skills/wallet/<id>, #/skills/tresor.
// i18n: all texts from the catalog
import { del, get, post, put } from '../api.js';
import { navigate, state } from '../app.js';
import { brandIcon } from '../brand-icons.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, confirmDialog, h, icon, relTime, toast } from '../ui.js';
import { importSkill, renderSkillEditor } from './skill-editor.js';
import { serverSkillForm, terminalSkillForm } from './skills-server.js';
import { NETWORK_ICON, newWallet, renderConnector, renderMoney, renderVault, renderWallet, walletCard } from './skills-tresor.js';
import { lazy, localTools, t } from '../i18n.js';

const FILTERS = lazy(() => [['alle', t('skills.alle')], ['eigene', t('skills.eigene')], ['konnektoren', t('skills.konnektoren')], ['geld', t('skills.geld')], ['mitgeliefert', t('skills.mitgeliefert')], ['werkzeuge', t('skills.werkzeuge')]]);


/** Kennzahl-Symbol: ein Logo groß, mehrere als 2×2-Raster wie ein App-Ordner – immer 40 × 40, nichts überlappt. */
function brandStack(keys, fallback) {
  const unique = [...new Set(keys)];
  if (!unique.length) return h('span', { class: 'sk-stat-icon' }, icon(fallback, 18));
  if (unique.length === 1) return h('span', { class: 'sk-stat-brands one' }, brandIcon(unique[0], 40));
  return h('span', { class: 'sk-stat-brands' }, unique.slice(0, 4).map((k) => brandIcon(k, 17)));
}

export async function renderSkills(main, parts = [], query = null) {
  const [sub, ref] = parts;
  if (state.user.role === 'admin') {
    if (sub === 'neu') return renderSkillEditor(main, null);
    if (sub === 's' && ref) return renderSkillEditor(main, ref);
    if (sub === 'konnektor' && ref) return renderConnector(main, ref, true);
    if (sub === 'k' && ref) return renderConnector(main, ref, false);
    if (sub === 'geld') return renderMoney(main);
    if (sub === 'wallet' && ref) return renderWallet(main, ref);
    if (sub === 'tresor') return renderVault(main);
  }
  return renderOverview(main, query);
}

async function renderOverview(main, query) {
  const admin = state.user.role === 'admin';
  const [skills, tools, tresor] = await Promise.all([get('/skills'), get('/tools').then(localTools), get('/tresor')]);
  const page = h('div', { class: 'page sk-page sk-overview' });
  let filter = query?.get?.('bereich') || 'alle';
  let term = '';
  const reload = () => renderOverview(main, new URLSearchParams(`bereich=${filter}`));

  const own = skills.filter((s) => !s.builtin).sort((a, b) => (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0));
  const builtin = skills.filter((s) => s.builtin);
  const connected = tresor.connectors;
  const wallets = tresor.wallets || [];
  const matches = (...texts) => !term || texts.join(' ').toLowerCase().includes(term);

  const openSkill = (skill) => {
    if (!admin) { navigate(`#/chat?text=${encodeURIComponent(`/${skill.slug} `)}`); return; }
    if (skill.kind === 'server') { serverSkillForm(skill, reload); return; }
    if (skill.kind === 'terminal') { terminalSkillForm(skill, reload); return; }
    navigate(`#/skills/s/${skill.id}`);
  };
  const newSkill = () => actionSheet({ title: t('skills.neuerSkill'), actions: [
    { label: t('skills.eigenerSkillAnleitungEingaben'), icon: 'spark', run: () => navigate('#/skills/neu') },
    { label: t('skills.serverBefehleGisFuehrt'), icon: 'server', run: () => serverSkillForm(null, reload) },
    { label: t('skills.importierenSKILLMdOder'), icon: 'upload', run: () => importSkill((m) => navigate(m.kind ? '#/skills' : `#/skills/s/${m.id}`)) },
  ] });
  const skillMenu = (skill) => actionSheet({ title: skill.name, actions: [
    { label: t('skills.bearbeiten'), icon: 'edit', run: () => openSkill(skill) },
    { label: t('skills.imChatVerwenden'), icon: 'chat', run: () => navigate(`#/chat?text=${encodeURIComponent(`/${skill.slug} `)}`) },
    skill.kind !== 'terminal' ? { label: t('skills.kopieAnlegen'), icon: 'copy', run: async () => { const c = await post(`/skills/${skill.id}/kopie`); navigate(c.kind ? '#/skills' : `#/skills/s/${c.id}`); } } : null,
    !skill.kind ? { label: t('skills.exportieren'), icon: 'download', run: () => { window.location.href = `/api/skills/${skill.id}/export`; } } : null,
    !skill.kind ? { label: skill.enabled ? t('skills.ausschalten') : t('skills.einschalten'), icon: skill.enabled ? 'pause' : 'play', run: async () => {
      await put(`/skills/${skill.id}`, { name: skill.name, description: skill.description, instructions: skill.instructions, icon: skill.icon, enabled: !skill.enabled });
      toast(skill.enabled ? t('skills.ausgeschaltet') : t('skills.eingeschaltet')); reload();
    } } : null,
    !skill.builtin ? { label: t('common.delete'), icon: 'trash', danger: true, run: async () => { if (await confirmDialog(t('skills.skillLoeschen'), t('skills.wirdGeloescht', { name: skill.name }))) { await del(`/skills/${skill.id}`); reload(); } } } : null,
  ].filter(Boolean) });

  const skillCard = (skill, big) => {
    const ex = skill.extra || {};
    const color = ex.color || (skill.kind ? '#14b8a6' : '#6db3ff');
    const conns = (ex.connectors || []).map((id) => connected.find((c) => c.id === id)).filter(Boolean);
    const card = h('div', { role: 'button', tabindex: '0', class: `sk-card ${big ? 'big' : ''} ${skill.enabled ? '' : 'off'}`, style: { '--sk': color }, onClick: () => openSkill(skill), onKeydown: (e) => { if (e.key === 'Enter' && e.target === e.currentTarget) openSkill(skill); } },
      h('div', { class: 'sk-card-top' }, h('span', { class: 'sk-card-icon' }, icon(skill.icon, big ? 22 : 18)),
        h('div', { class: 'sk-card-title' }, h('strong', {}, skill.name), h('small', {}, `/${skill.slug}${ex.category ? ` · ${ex.category}` : ''}`)),
        admin ? h('span', { class: 'sk-card-more', role: 'button', 'aria-label': t('skills.aktionen'), onClick: (e) => { e.stopPropagation(); skillMenu(skill); } }, icon('more', 16)) : null),
      h('p', { class: 'sk-card-desc' }, skill.description),
      h('div', { class: 'sk-card-tags' },
        conns.map((c) => h('span', { class: 'sk-mini-brand', title: c.name }, brandIcon(c.icon, 20))),
        (ex.wallets || []).length ? h('span', { class: 'sk-tag' }, icon('gem', 12), t('skills.geld')) : null,
        (ex.inputs || []).length ? h('span', { class: 'sk-tag' }, icon('list', 12), t('skills.eingaben', { inputsCount: ex.inputs.length })) : null,
        (ex.resources || []).length ? h('span', { class: 'sk-tag' }, icon('folder', 12), t('skills.ressourcen', { resourcesCount: ex.resources.length })) : null,
        skill.kind === 'server' ? h('span', { class: 'sk-tag' }, icon('server', 12), skill.server ? `${skill.server.name} · ${skill.steps} ${skill.steps === 1 ? t('skills.befehl') : t('skills.befehle')}` : t('skills.serverFehlt')) : null,
        skill.kind === 'terminal' ? h('span', { class: 'sk-tag warn' }, icon('terminal', 12), t('skills.freiNurAdmins')) : null,
        ex.access && ex.access.everyone === false ? h('span', { class: 'sk-tag' }, icon('lock', 12), t('skills.nurAdmins')) : null,
        skill.enabled ? null : h('span', { class: 'sk-tag mute' }, t('skills.aus')),
        big && skill.updated_at ? h('span', { class: 'sk-tag mute' }, t('skills.geaendert', { updated_at: relTime(skill.updated_at) })) : null));
    if (admin) onLongPress(card, () => skillMenu(skill));
    return card;
  };

  const connectorTile = (c) => h('a', { class: `sk-conn ${c.enabled ? '' : 'off'}`, href: `#/skills/k/${c.id}` }, brandIcon(c.icon, 46),
    h('span', { class: 'sk-conn-text' }, h('strong', {}, c.name), h('small', {}, c.type_name)),
    h('span', { class: `sk-dot ${c.status === 'ok' ? 'ok' : c.status === 'fehler' ? 'bad' : 'mid'}`, title: c.status_text || '' }));
  const catalogTile = (spec) => h('a', { class: 'sk-cat-tile', href: `#/skills/konnektor/${spec.type}`, title: spec.description }, brandIcon(spec.icon, 42),
    h('strong', {}, spec.name), h('small', {}, spec.description), h('span', { class: 'sk-cat-plus' }, icon('plus', 14), t('skills.verbinden')));

  const sections = h('div', { class: 'sk-sections' });
  const draw = () => {
    const show = (key) => filter === 'alle' || filter === key;
    const ownList = own.filter((s) => matches(s.name, s.description, s.slug, s.extra?.category || ''));
    const builtinList = builtin.filter((s) => matches(s.name, s.description, s.slug));
    const conList = connected.filter((c) => matches(c.name, c.type_name, c.category));
    const catList = tresor.catalog.filter((c) => matches(c.name, c.description, c.category));
    const walletList = wallets.filter((w) => matches(w.name, w.kind_label, w.network_name, w.address));
    const toolList = tools.filter((tool) => matches(tool.label, tool.name, tool.description, tool.category));
    clear(sections,
      show('eigene') ? h('section', { class: 'sk-section', id: 'eigene' },
        h('div', { class: 'sk-section-head' }, h('h2', {}, t('skills.deineSkills')), h('span', { class: 'sk-count' }, String(ownList.length)), h('span', { class: 'sk-grow' }),
          admin ? h('button', { class: 'btn small ghost', type: 'button', onClick: () => importSkill((m) => navigate(`#/skills/s/${m.id}`)) }, icon('upload', 14), t('skills.importieren')) : null),
        ownList.length || !admin ? h('div', { class: 'sk-grid big' }, ownList.map((s) => skillCard(s, true)),
          admin && !term ? h('div', { role: 'button', tabindex: '0', class: 'sk-card sk-card-new', onClick: newSkill, onKeydown: (e) => { if (e.key === 'Enter') newSkill(); } }, h('span', { class: 'sk-new-plus' }, icon('plus', 26)), h('strong', {}, t('skills.neuerSkill')), h('small', {}, t('skills.anleitungEingabenKonnektorenRessourcen'))) : null)
          : h('button', { type: 'button', class: 'sk-empty-cta glass', onClick: newSkill }, h('span', { class: 'sk-new-plus' }, icon('spark', 30)),
            h('div', {}, h('strong', {}, t('skills.bauDeinenErstenEigenen')), h('p', { class: 'muted' }, t('skills.bringGisBeiWie'))))) : null,
      show('konnektoren') && tresor.admin ? h('section', { class: 'sk-section', id: 'konnektoren' },
        h('div', { class: 'sk-section-head' }, h('h2', {}, t('skills.konnektoren')), h('span', { class: 'sk-count' }, t('skills.connectedCount', { n: connected.length }))),
        conList.length ? h('div', { class: 'sk-conn-grid' }, conList.map(connectorTile)) : null,
        tresor.categories.map((cat) => {
          const items = catList.filter((c) => c.category === cat);
          return items.length ? h('div', { class: 'sk-cat-group' }, h('h3', {}, cat), h('div', { class: 'sk-cat-grid' }, items.map(catalogTile))) : null;
        })) : null,
      show('konnektoren') && !tresor.admin && conList.length ? h('section', { class: 'sk-section' }, h('div', { class: 'sk-section-head' }, h('h2', {}, t('skills.konnektoren'))),
        h('div', { class: 'sk-conn-grid' }, conList.map((c) => h('div', { class: 'sk-conn' }, brandIcon(c.icon, 46), h('span', { class: 'sk-conn-text' }, h('strong', {}, c.name), h('small', {}, c.type_name)))))) : null,
      show('geld') && tresor.admin ? h('section', { class: 'sk-section', id: 'geld' },
        h('div', { class: 'sk-section-head' }, h('h2', {}, t('skills.geld')), tresor.notaus ? h('span', { class: 'sk-pill bad' }, icon('stop', 12), t('skills.notausAn')) : h('span', { class: 'sk-pill ok' }, h('i'), t('skills.geldsperreAktiv')),
          h('span', { class: 'sk-grow' }), h('a', { class: 'btn small ghost', href: '#/skills/geld' }, t('skills.allesZuGeld'), icon('chevron', 14))),
        h('div', { class: 'sk-wallet-grid' }, walletList.map((w) => walletCard(w)),
          !term ? h('button', { type: 'button', class: 'sk-wallet sk-wallet-new', onClick: () => newWallet(tresor, (w) => navigate(`#/skills/wallet/${w.id}`)) },
            h('span', { class: 'sk-new-plus' }, icon('plus', 24)), h('strong', {}, t('skills.walletOderKonto')), h('small', {}, t('skills.kryptoUSDCETHOder'))) : null)) : null,
      show('mitgeliefert') && builtinList.length ? h('section', { class: 'sk-section', id: 'mitgeliefert' },
        h('div', { class: 'sk-section-head' }, h('h2', {}, t('skills.mitgeliefert')), h('span', { class: 'sk-count' }, String(builtinList.length))),
        h('div', { class: 'sk-grid' }, builtinList.map((s) => skillCard(s, false)))) : null,
      show('werkzeuge') && toolList.length ? h('section', { class: 'sk-section', id: 'werkzeuge' },
        h('div', { class: 'sk-section-head' }, h('h2', {}, t('skills.werkzeuge')), h('span', { class: 'sk-count' }, t('skills.activeCount', { n: toolList.filter((tool) => tool.enabled).length }))),
        [...new Set(toolList.map((tool) => tool.category))].map((cat) => h('details', { class: 'panel glass sk-tools', open: filter === 'werkzeuge' || !!term },
          h('summary', {}, h('strong', {}, cat), h('span', { class: 'muted' }, ` · ${toolList.filter((tool) => tool.category === cat).length}`)),
          h('ul', { class: 'tool-list' }, toolList.filter((tool) => tool.category === cat).map((tool) => h('li', {},
            h('div', {}, h('strong', {}, tool.label), h('code', {}, tool.name), h('p', { class: 'muted' }, tool.description),
              tool.note ? h('p', { class: 'note' }, icon('alert', 14), tool.note) : null),
            admin ? h('label', { class: 'switch', title: tool.enabled ? t('skills.aktiv') : t('skills.deaktiviert') },
              h('input', { type: 'checkbox', checked: tool.enabled, 'aria-label': t('skills.enableName', { label: tool.label }), onChange: async (event) => {
                try { await put('/tools', { name: tool.name, enabled: event.target.checked }); tool.enabled = event.target.checked; toast(t(event.target.checked ? 'skills.toolOn' : 'skills.toolOff', { label: tool.label })); } catch (error) { toast(error.message, 'error'); event.target.checked = !event.target.checked; }
              } }), h('i')) : h('span', { class: `badge ${tool.enabled && !tool.note ? 'ok' : ''}` }, tool.enabled && !tool.note ? t('skills.aktiv') : t('skills.nichtVerfuegbar')))))))) : null);
    if (!sections.children.length) clear(sections, h('div', { class: 'empty glass' }, icon('search', 26), h('h2', {}, t('skills.nichtsGefunden')), h('p', { class: 'muted' }, t('skills.zuGibtEsHier', { term }))));
  };

  const seg = h('div', { class: 'sk-filter', role: 'tablist' }, FILTERS.filter(([k]) => admin || !['geld'].includes(k)).map(([k, l]) => h('button', {
    type: 'button', role: 'tab', class: `chip ${filter === k ? 'active' : ''}`, 'data-f': k,
    onClick: (e) => { filter = k; seg.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget)); history.replaceState(null, '', `#/skills${k === 'alle' ? '' : `?bereich=${k}`}`); draw(); },
  }, l)));
  const search = h('input', { type: 'search', class: 'sk-search', placeholder: t('skills.skillsKonnektorenWerkzeugeSuchen'), 'aria-label': t('skills.suchen'),
    onInput: (e) => { term = e.target.value.trim().toLowerCase(); draw(); } });
  const stats = tresor.admin ? h('div', { class: 'sk-stats' },
    h('a', { class: 'sk-stat', href: '#/skills?bereich=eigene', onClick: (e) => { e.preventDefault(); seg.querySelector('[data-f="eigene"]').click(); } }, h('span', { class: 'sk-stat-icon' }, icon('spark', 18)), h('strong', {}, String(own.length)), h('small', {}, t('skills.eigeneSkills'))),
    h('a', { class: 'sk-stat', href: '#/skills?bereich=konnektoren', onClick: (e) => { e.preventDefault(); seg.querySelector('[data-f="konnektoren"]').click(); } },
      brandStack(connected.map((c) => c.icon), 'network'), h('strong', {}, String(connected.length)), h('small', {}, t('skills.konnektoren'))),
    h('a', { class: `sk-stat ${tresor.notaus || wallets.some((w) => w.locked) ? 'alarm' : ''}`, href: '#/skills/geld' },
      brandStack(wallets.map((w) => NETWORK_ICON[w.network] || 'wallet'), 'gem'),
      h('strong', {}, String(wallets.length)), h('small', {}, tresor.notaus ? t('skills.notausAn') : wallets.some((w) => w.locked) ? t('skills.geldsperreAusgeloest') : t('skills.walletsSperreAktiv'))),
    h('a', { class: 'sk-stat vault', href: '#/skills/tresor' }, h('span', { class: 'sk-stat-icon' }, icon('lock', 18)), h('strong', {}, String(tresor.vault.count)), h('small', {}, t('skills.imTresorAES256')))) : null;

  clear(page,
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('skills.skills')), h('p', { class: 'muted' }, t('skills.wasGisKannDeine'))),
      admin ? h('button', { class: 'btn primary', type: 'button', onClick: newSkill }, icon('plus', 16), t('skills.neuerSkill')) : null),
    stats, h('div', { class: 'sk-toolbar-row' }, search, seg), sections);
  draw();
  clear(main, page);
}
