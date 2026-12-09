import { h, render } from 'preact';
import { useState, useEffect, useCallback } from 'preact/hooks';
import htm from 'htm';
import { api, fileUrl, tg, notify, confirmAsync } from './api.js';

const html = htm.bind(h);

const MODES = [
  ['inbox', 'Входящие'],
  ['all', 'Все'],
  ['star', '★'],
  ['archive', 'Архив'],
];
const KIND_ICON = {
  link: '🔗', note: '📝', photo: '🖼', document: '📎', video: '🎬',
  voice: '🎙', audio: '🎵', video_note: '⭕', animation: '🎞',
};
const PAGE = 20;

function ago(ts) {
  const d = Date.now() / 1000 - ts;
  if (d < 3600) return `${Math.max(1, Math.floor(d / 60))} мин`;
  if (d < 86400) return `${Math.floor(d / 3600)} ч`;
  return `${Math.floor(d / 86400)} дн`;
}

function useHash() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    addEventListener('hashchange', on);
    return () => removeEventListener('hashchange', on);
  }, []);
  return hash;
}

function useMeta() {
  const [meta, setMeta] = useState(null);
  const [error, setError] = useState('');
  const reload = useCallback(() => api('/api/meta').then(setMeta).catch(e => setError(e.message)), []);
  useEffect(() => { reload(); }, []);
  return { meta, error, reload };
}

function Thumb({ id }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '';
    fileUrl(id).then(u => { url = u; setSrc(u); }).catch(() => {});
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [id]);
  return src ? html`<img class="thumb" src=${src} alt="" />` : html`<div class="thumb"></div>`;
}

function Card({ item }) {
  const badges = [
    item.starred && '★',
    item.read && '👁',
    item.archived && '🗄',
    item.category && `📂 ${item.category}${item.category_auto ? ' (авто)' : ''}`,
  ].filter(Boolean);
  return html`
    <a class="card ${item.read ? 'read' : ''}" href="#/item/${item.id}">
      ${item.kind === 'photo' ? html`<${Thumb} id=${item.id} />` : null}
      <div class="card-body">
        <div class="title">${KIND_ICON[item.kind] || '•'} ${item.title || '(без названия)'}</div>
        <div class="meta">${item.domain || item.kind} · ${item.added_by} · ${ago(item.created_at)} назад</div>
        ${item.snippet ? html`<div class="snip">${item.snippet}</div>` : null}
        <div class="chips">
          ${item.tags.map(t => html`<span class="tag">#${t}</span>`)}
          ${badges.map(b => html`<span class="badge">${b}</span>`)}
        </div>
      </div>
    </a>`;
}

function Feed({ meta, reload }) {
  const [view, setView] = useState({ mode: 'inbox', arg: '' });
  const [query, setQuery] = useState('');
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (v, offset) => {
    setBusy(true);
    try {
      const r = await api(`/api/items?mode=${v.mode}&arg=${encodeURIComponent(v.arg)}&offset=${offset}&limit=${PAGE}`);
      setTotal(r.total);
      setItems(prev => (offset ? [...prev, ...r.items] : r.items));
    } catch (e) {
      notify(e.message);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { load(view, 0); }, [view.mode, view.arg]);

  const search = e => {
    e.preventDefault();
    if (query.trim()) setView({ mode: 'search', arg: query.trim() });
  };

  return html`
    <header class="top">
      <form class="search" onSubmit=${search}>
        <input type="search" placeholder="Поиск" value=${query} onInput=${e => setQuery(e.target.value)} />
      </form>
      <nav class="tabs">
        ${MODES.map(([mode, label]) => html`
          <button class=${view.mode === mode ? 'on' : ''} onClick=${() => setView({ mode, arg: '' })}>${label}</button>`)}
      </nav>
      <nav class="chips-row">
        ${meta.categories.filter(c => c.n > 0).map(c => html`
          <button class=${view.mode === 'cat' && view.arg === c.name ? 'on' : ''}
            onClick=${() => setView({ mode: 'cat', arg: c.name })}>📂 ${c.name} ${c.n}</button>`)}
      </nav>
      <nav class="chips-row">
        ${meta.tags.slice(0, 12).map(t => html`
          <button class=${view.mode === 'tag' && view.arg === t.name ? 'on' : ''}
            onClick=${() => setView({ mode: 'tag', arg: t.name })}>#${t.name} ${t.n}</button>`)}
      </nav>
    </header>
    <main>
      ${items.length === 0 && !busy ? html`<div class="notice">Пусто</div>` : null}
      ${items.map(item => html`<${Card} item=${item} />`)}
      ${items.length < total ? html`
        <button class="more" disabled=${busy} onClick=${() => load(view, items.length)}>
          ${busy ? 'Загрузка…' : `Ещё (${total - items.length})`}
        </button>` : null}
    </main>`;
}

function Reader({ text }) {
  return html`<div class="reader">${text.split('\n').filter(Boolean).map(p => html`<p>${p}</p>`)}</div>`;
}

function FilePreview({ item }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '';
    fileUrl(item.id).then(u => { url = u; setSrc(u); }).catch(() => {});
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [item.id]);
  if (!src) return html`<div class="notice">Файл загружается…</div>`;
  if (item.kind === 'photo') return html`<img class="preview" src=${src} alt="" />`;
  if (['video', 'video_note', 'animation'].includes(item.kind)) {
    return html`<video class="preview" src=${src} controls playsinline />`;
  }
  if (['voice', 'audio'].includes(item.kind)) return html`<audio class="preview" src=${src} controls />`;
  return html`<a class="btn" href=${src} download=${item.file_name || 'file'}>📎 Скачать</a>`;
}

function ItemView({ id, meta, reload }) {
  const [item, setItem] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [tagDraft, setTagDraft] = useState('');

  useEffect(() => {
    const back = () => { location.hash = '#/'; };
    tg?.BackButton?.show();
    tg?.BackButton?.onClick(back);
    return () => { tg?.BackButton?.offClick(back); tg?.BackButton?.hide(); };
  }, []);

  useEffect(() => {
    api(`/api/items/${id}`).then(setItem).catch(e => setError(e.message));
  }, [id]);

  const patch = async body => {
    try {
      setItem(await api(`/api/items/${id}`, { method: 'PATCH', body }));
      reload();
    } catch (e) {
      notify(e.message);
    }
  };

  const remove = async () => {
    if (!(await confirmAsync('Удалить запись?'))) return;
    try {
      await api(`/api/items/${id}`, { method: 'DELETE' });
      reload();
      location.hash = '#/';
    } catch (e) {
      notify(e.message);
    }
  };

  if (error) return html`<div class="notice">${error}</div>`;
  if (!item) return html`<div class="notice">Загрузка…</div>`;

  const addTag = e => {
    e.preventDefault();
    const name = tagDraft.trim().replace(/^#/, '');
    if (name) patch({ tags_add: [name] });
    setTagDraft('');
  };

  return html`
    <main class="item">
      <h1>${KIND_ICON[item.kind] || '•'} ${item.title || '(без названия)'}</h1>
      <div class="meta">${item.domain || item.kind} · ${item.added_by} · ${ago(item.created_at)} назад</div>
      ${item.url ? html`<a class="btn" href=${item.url} target="_blank" rel="noopener">🔗 Открыть оригинал</a>` : null}

      <div class="actions">
        <button onClick=${() => patch({ starred: !item.starred })}>${item.starred ? '★ Снять' : '☆ Звезда'}</button>
        <button onClick=${() => patch({ read: !item.read })}>${item.read ? '↺ Не прочитано' : '✓ Прочитал'}</button>
        <button onClick=${() => patch({ archived: !item.archived })}>${item.archived ? '↩ Вернуть' : '🗄 В архив'}</button>
        <button onClick=${() => patch({ remind_in_days: item.remind_at ? null : 3 })}>${item.remind_at ? '⏰ Снять' : '⏰ 3д'}</button>
        ${item.can_delete ? html`<button class="danger" onClick=${remove}>🗑 Удалить</button>` : null}
      </div>

      <label class="field">Категория
        <select onChange=${e => patch({ category: e.target.value || null })}>
          <option value="" selected=${!item.category}>— без категории</option>
          ${meta.categories.map(c => html`
            <option value=${c.name} selected=${item.category === c.name}>${c.name}</option>`)}
        </select>
        ${item.category_auto ? html`<small>определено автоматически</small>` : null}
      </label>

      <div class="field">Теги
        <div class="chips">
          ${item.tags.map(t => html`
            <button class="tag tag-x" onClick=${() => patch({ tags_remove: [t] })}>#${t} ×</button>`)}
        </div>
        <form onSubmit=${addTag}>
          <input placeholder="новый тег" value=${tagDraft} onInput=${e => setTagDraft(e.target.value)} />
        </form>
      </div>

      ${item.description ? html`<p class="desc">${item.description}</p>` : null}

      ${item.has_file ? html`<${FilePreview} item=${item} />` : null}

      ${editing ? html`
        <div class="field">
          <textarea rows="6" value=${draft} onInput=${e => setDraft(e.target.value)}></textarea>
          <div class="actions">
            <button onClick=${() => { patch({ note: draft }); setEditing(false); }}>Сохранить</button>
            <button onClick=${() => setEditing(false)}>Отмена</button>
          </div>
        </div>` : html`
        <div class="actions">
          <button onClick=${() => { setDraft(item.note || item.title || ''); setEditing(true); }}>✏️ Изменить текст</button>
        </div>`}

      ${!editing && item.note && item.kind !== 'link' ? html`<div class="note">${item.note}</div>` : null}
      ${item.content ? html`<${Reader} text=${item.content} />` : null}
    </main>`;
}

function App() {
  const hash = useHash();
  const { meta, error, reload } = useMeta();

  useEffect(() => {
    if (!tg) return;
    tg.ready();
    tg.expand();
    for (const [key, value] of Object.entries(tg.themeParams || {})) {
      document.documentElement.style.setProperty(`--tg-${key.replace(/_/g, '-')}`, value);
    }
  }, []);

  if (error) return html`<div class="notice">${error}<br />Открой приложение из Telegram.</div>`;
  if (!meta) return html`<div class="notice">Загрузка…</div>`;

  const match = hash.match(/^#\/item\/(\d+)/);
  return match
    ? html`<${ItemView} id=${Number(match[1])} meta=${meta} reload=${reload} />`
    : html`<${Feed} meta=${meta} reload=${reload} />`;
}

render(html`<${App} />`, document.getElementById('app'));
