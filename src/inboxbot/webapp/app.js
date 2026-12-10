import { h, render } from 'preact';
import { useState, useEffect, useCallback } from 'preact/hooks';
import htm from 'htm';
import { api, fileUrl, uploadFile, tg, inTelegram, notify, confirmAsync } from './api.js';

const html = htm.bind(h);

const MODES = [
  ['inbox', 'Разобрать'],
  ['all', 'Все'],
  ['star', '★'],
  ['archive', 'Архив'],
];
const KIND_ICON = {
  link: '🔗', note: '📝', photo: '🖼', album: '🖼', document: '📎', video: '🎬',
  voice: '🎙', audio: '🎵', video_note: '⭕', animation: '🎞',
};
const SOURCE_LABEL = { rule: ' (авто)', model: ' (авто)', hashtag: ' (хэштег)' };
const PAGE = 20;
const MODE_NAMES = [...MODES.map(([mode]) => mode), 'cat', 'search'];
let lastListHash = '#/list/inbox/';

function listHash(view) {
  return `#/list/${view.mode}/${encodeURIComponent(view.arg || '')}`;
}

function parseListHash(hash) {
  const m = hash.match(/^#\/list\/([a-z]+)\/(.*)$/);
  if (!m || !MODE_NAMES.includes(m[1])) return null;
  return { mode: m[1], arg: decodeURIComponent(m[2]) };
}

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
  const reload = useCallback(() => api('/api/meta').then(setMeta).catch(setError), []);
  useEffect(() => { reload(); }, []);
  return { meta, error, reload };
}

function useBackButton(onBack) {
  useEffect(() => {
    tg?.BackButton?.show();
    tg?.BackButton?.onClick(onBack);
    return () => { tg?.BackButton?.offClick(onBack); tg?.BackButton?.hide(); };
  }, [onBack]);
}

function Thumb({ id, n = 0 }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '';
    fileUrl(id, n).then(u => { url = u; setSrc(u); }).catch(() => {});
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [id, n]);
  return src ? html`<img class="thumb" src=${src} alt="" />` : html`<div class="thumb"></div>`;
}

const LINK_SPLIT = /(https?:\/\/[^\s<>"']+)/g;

function Linkified({ text }) {
  const parts = String(text || '').split(LINK_SPLIT);
  return html`${parts.map((part, i) => part.startsWith('http')
    ? html`<a key=${i} href=${part} target="_blank" rel="noopener"
        onClick=${e => {
          if (inTelegram && tg?.openLink) {
            e.preventDefault();
            tg.openLink(part);
          }
        }}>${part}</a>`
    : part)}`;
}

function Card({ item, selecting, checked, onToggle }) {
  const badges = [
    item.starred && '★',
    item.read && '👁',
    item.archived && '🗄',
    item.category && `📂 ${item.category}${SOURCE_LABEL[item.category_source] || ''}`,
    item.remind_at && '⏰',
    item.locked && '🔐',
  ].filter(Boolean);
  const body = html`
    ${item.preview_kind === 'photo' ? html`<${Thumb} id=${item.id} />` : null}
    <div class="card-body">
      <div class="title">${selecting ? (checked ? '☑ ' : '☐ ') : ''}${KIND_ICON[item.kind] || '•'} ${item.title || '(без названия)'}</div>
      <div class="meta">${item.domain || item.kind} · ${item.added_by} · ${ago(item.created_at)} назад${item.kind === 'album' ? ` · ${item.files_count || ''}` : ''}</div>
      ${item.snippet ? html`<div class="snip">${item.snippet}</div>` : null}
      <div class="chips">${badges.map(b => html`<span class="badge">${b}</span>`)}</div>
    </div>`;
  if (selecting) {
    const dim = item.archived ? 'archived' : '';
    return html`<div class="card ${dim} ${checked ? 'checked' : ''}" onClick=${onToggle}>${body}</div>`;
  }
  return html`<a class="card ${item.archived ? 'archived' : ''}" href="#/item/${item.id}">${body}</a>`;
}

function Feed({ meta, reload, view, onView }) {
  const [query, setQuery] = useState('');
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [busy, setBusy] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState(new Set());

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

  useEffect(() => {
    lastListHash = listHash(view);
    load(view, 0);
    setSelected(new Set());
  }, [view.mode, view.arg]);

  const refreshAll = () => { reload(); load(view, 0); };

  const search = e => {
    e.preventDefault();
    if (query.trim()) onView({ mode: 'search', arg: query.trim() });
  };

  const toggle = id => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const bulk = async (action, category) => {
    if (selected.size === 0) return;
    try {
      const r = await api('/api/items/bulk', { method: 'POST', body: { ids: [...selected], action, category } });
      notify(`Готово: ${r.updated}`);
      setSelected(new Set());
      setSelecting(false);
      refreshAll();
    } catch (e) {
      notify(e.message);
    }
  };

  return html`
    <header class="top">
      <div class="row">
        <form class="search" onSubmit=${search}>
          <input type="search" placeholder="Поиск" value=${query} onInput=${e => setQuery(e.target.value)} />
        </form>
        <button onClick=${() => { location.hash = '#/new'; }}>＋</button>
        <button onClick=${() => { location.hash = '#/stats'; }}>📊</button>
        <button class=${selecting ? 'on' : ''} onClick=${() => { setSelecting(!selecting); setSelected(new Set()); }}>☑</button>
      </div>
      <nav class="tabs">
        ${MODES.map(([mode, label]) => html`
          <button class=${view.mode === mode ? 'on' : ''} onClick=${() => onView({ mode, arg: '' })}>${label}</button>`)}
      </nav>
      <nav class="chips-row">
        ${meta.categories.filter(c => c.n > 0).map(c => html`
          <button class=${view.mode === 'cat' && view.arg === c.name ? 'on' : ''}
            onClick=${() => onView({ mode: 'cat', arg: c.name })}>${c.icon || '📂'} ${c.name} ${c.n}</button>`)}
      </nav>
    </header>
    <main class=${selecting && selected.size ? 'has-bulk' : ''}>
      ${items.length === 0 && !busy ? html`<div class="notice">Пусто</div>` : null}
      ${items.map(item => html`<${Card} item=${item} selecting=${selecting}
        checked=${selected.has(item.id)} onToggle=${() => toggle(item.id)} />`)}
      ${items.length < total ? html`
        <button class="more" disabled=${busy} onClick=${() => load(view, items.length)}>
          ${busy ? 'Загрузка…' : `Ещё (${total - items.length})`}
        </button>` : null}
    </main>
    ${selecting ? html`
      <footer class="bulk">
        <span>Выбрано: ${selected.size}</span>
        <button onClick=${() => bulk('star')}>★</button>
        <button onClick=${() => bulk('read')}>✓</button>
        <button onClick=${() => bulk('archive')}>🗄</button>
        <select onChange=${e => { if (e.target.value) bulk('category', e.target.value); e.target.value = ''; }}>
          <option value="">📂…</option>
          ${meta.categories.map(c => html`<option value=${c.name}>${c.icon || ''} ${c.name}</option>`)}
        </select>
        <button onClick=${() => bulk('category', null)}>✕📂</button>
      </footer>` : null}`;
}

function NewItem() {
  const [text, setText] = useState('');
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const back = useCallback(() => { location.hash = lastListHash; }, []);
  useBackButton(back);

  const save = async () => {
    if ((!text.trim() && !file) || busy) return;
    setBusy(true);
    try {
      const item = file
        ? await uploadFile(file, text.trim())
        : await api('/api/items', { method: 'POST', body: { text } });
      location.hash = `#/item/${item.id}`;
    } catch (e) {
      notify(e.message);
    } finally {
      setBusy(false);
    }
  };

  return html`
    <main>
      <h1>Новая запись</h1>
      <textarea rows="6" placeholder="Ссылка или текст" value=${text} onInput=${e => setText(e.target.value)}></textarea>
      <label class="field">${file ? `📎 ${file.name}` : 'Прикрепить файл (до 20 МБ)'
        }<input type="file" onChange=${e => setFile(e.target.files?.[0] || null)} /></label>
      <div class="actions">
        <button class="btn" disabled=${busy || (!text.trim() && !file)} onClick=${save}>Сохранить</button>
      </div>
    </main>`;
}

function Bars({ data }) {
  const max = Math.max(1, ...data.map(d => d.n));
  return html`<div class="bars">
    ${data.map(d => html`<div class="bar" title=${`${d.day}: ${d.n}`}>
      <div class="fill" style=${`height:${Math.round((d.n / max) * 100)}%`}></div>
    </div>`)}
  </div>`;
}

function Stats() {
  const [s, setS] = useState(null);
  const [error, setError] = useState('');
  const back = useCallback(() => { location.hash = lastListHash; }, []);
  useBackButton(back);
  useEffect(() => { api('/api/stats').then(setS).catch(e => setError(e.message)); }, []);
  if (error) return html`<div class="notice">${error}</div>`;
  if (!s) return html`<div class="notice">Загрузка…</div>`;
  return html`
    <main>
      <h1>Статистика</h1>
      <div class="grid">
        <div class="stat"><b>${s.total}</b><span>всего</span></div>
        <div class="stat"><b>${s.inbox}</b><span>входящих</span></div>
        <div class="stat"><b>${s.archived}</b><span>в архиве</span></div>
        <div class="stat"><b>${s.starred}</b><span>★ избранное</span></div>
        <div class="stat"><b>${s.week}</b><span>за неделю</span></div>
        <div class="stat"><b>${s.reads_week}</b><span>прочитано за неделю</span></div>
        <div class="stat"><b>${s.unread_me}</b><span>непрочитано тобой</span></div>
        <div class="stat"><b>${s.users}</b><span>участников</span></div>
      </div>
      <h2>Сохранения за 30 дней</h2>
      <${Bars} data=${s.daily} />
      <h2>Категории</h2>
      ${s.categories.map(c => html`<div class="row-line"><span>${c.name}</span><b>${c.n}</b></div>`)}
      <h2>Топ доменов</h2>
      ${s.domains.length ? s.domains.map(d => html`<div class="row-line"><span>${d.domain}</span><b>${d.n}</b></div>`) : html`<div class="notice">Пока нет ссылок</div>`}
      ${s.oldest ? html`<h2>Самое старое непрочитанное</h2>
        <a class="card" href="#/item/${s.oldest.id}"><div class="card-body"><div class="title">${s.oldest.title}</div>
        <div class="meta">${ago(s.oldest.created_at)} назад</div></div></a>` : null}
    </main>`;
}

function MediaFile({ id, n, kind, name }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '';
    fileUrl(id, n).then(u => { url = u; setSrc(u); }).catch(() => {});
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [id, n]);
  if (!src) return html`<div class="notice">Файл загружается…</div>`;
  if (kind === 'photo') return html`<img class="preview" src=${src} alt="" />`;
  if (['video', 'video_note', 'animation'].includes(kind)) {
    return html`<video class="preview" src=${src} controls playsinline />`;
  }
  if (['voice', 'audio'].includes(kind)) return html`<audio class="preview" src=${src} controls />`;
  const send = async () => {
    try {
      await api(`/api/items/${id}/send?n=${n}`, { method: 'POST' });
      notify('Файл отправлен в чат с ботом');
    } catch (e) {
      notify(e.message);
    }
  };
  return html`<button class="btn" onClick=${send}>📎 Отправить в чат${name ? `: ${name}` : ''}</button>`;
}

function FilePreview({ item }) {
  if (item.kind === 'album') {
    return html`${item.files.map(f => html`<${MediaFile} id=${item.id} n=${f.index} kind=${f.kind} name=${f.file_name} />`)}`;
  }
  return html`<${MediaFile} id=${item.id} n=${0} kind=${item.kind} name=${item.file_name} />`;
}

function Reader({ text }) {
  return html`<div class="reader">${text.split('\n').filter(Boolean).map(p => html`<p><${Linkified} text=${p} /></p>`)}</div>`;
}

function ItemView({ id, meta, reload }) {
  const [item, setItem] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [remindOpen, setRemindOpen] = useState(false);
  const [lockOpen, setLockOpen] = useState(false);
  const [pin, setPin] = useState('');
  const back = useCallback(() => { location.hash = lastListHash; }, []);
  useBackButton(back);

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
      location.hash = lastListHash;
    } catch (e) {
      notify(e.message);
    }
  };

  if (error) return html`<div class="notice">${error}</div>`;
  if (!item) return html`<div class="notice">Загрузка…</div>`;

  const hidden = Boolean(item.locked && !item.unlocked);
  const noteText = item.note;
  const unlock = async () => {
    try {
      setItem(await api(`/api/items/${id}/unlock`, { method: 'POST', body: { pin } }));
      setPin('');
      setLockOpen(false);
      reload();
    } catch (e) {
      notify(e.message);
    }
  };
  const setPinCode = async () => {
    try {
      setItem(await api(`/api/items/${id}/lock`, { method: 'POST', body: { pin } }));
      setPin('');
      notify('PIN-код установлен');
      reload();
    } catch (e) {
      notify(e.message);
    }
  };
  const removePin = async () => {
    if (!(await confirmAsync('Снять PIN-код с записи?'))) return;
    try {
      setItem(await api(`/api/items/${id}/lock`, { method: 'DELETE' }));
      setPin('');
      notify('PIN-код снят');
    } catch (e) {
      notify(e.message);
    }
  };

  return html`
    <main class="item">
      <h1>${KIND_ICON[item.kind] || '•'} ${item.title || '(без названия)'}</h1>
      <div class="meta">${item.domain || item.kind} · ${item.added_by} · ${ago(item.created_at)} назад</div>
      ${!hidden && item.url
        ? html`<a class="btn" href=${item.url} target="_blank" rel="noopener">🔗 Открыть оригинал</a>`
        : null}

      <div class="actions icons">
        <button class=${item.starred ? 'on' : ''} title="Звезда" aria-label="Звезда"
          onClick=${() => patch({ starred: !item.starred })}>${item.starred ? '★' : '☆'}</button>
        <button class=${item.read ? 'on' : ''} title=${item.read ? 'Прочитано' : 'Не прочитано'} aria-label="Прочитано"
          onClick=${() => patch({ read: !item.read })}>${item.read ? '✓' : '👁'}</button>
        <button class=${item.remind_at ? 'on' : ''} title="Напоминание" aria-label="Напоминание"
          onClick=${() => setRemindOpen(v => !v)}>⏰</button>
        <button class=${item.locked ? 'on' : ''} title="PIN-код" aria-label="PIN-код"
          onClick=${() => setLockOpen(v => !v)}>🔑</button>
        <button title=${item.archived ? 'Вернуть из архива' : 'В архив'} aria-label="Архив"
          onClick=${() => patch({ archived: !item.archived })}>${item.archived ? '🗄↩' : '🗄'}</button>
        ${item.can_delete ? html`<button class="danger" title="Удалить" aria-label="Удалить" onClick=${remove}>🗑</button>` : null}
      </div>

      ${hidden ? html`
        <div class="field">🔐 Защищено PIN-кодом
          <input type="password" inputmode="numeric" maxlength="4" value=${pin}
            onInput=${e => setPin(e.target.value.replace(/\D/g, '').slice(0, 4))} />
          <button class="btn" disabled=${pin.length !== 4} onClick=${unlock}>Открыть</button>
        </div>` : null}

      ${lockOpen && !hidden ? html`
        <div class="field">${item.locked ? 'Сменить PIN-код' : 'Установить PIN-код'}
          <input type="password" inputmode="numeric" maxlength="4" value=${pin}
            onInput=${e => setPin(e.target.value.replace(/\D/g, '').slice(0, 4))} />
          <div class="actions">
            <button disabled=${pin.length !== 4} onClick=${setPinCode}>${item.locked ? 'Сменить' : 'Установить'}</button>
            ${item.locked ? html`<button class="danger" onClick=${removePin}>Снять</button>` : null}
          </div>
        </div>` : null}

      ${remindOpen ? html`
        <div class="field">Напоминание
          ${item.remind_at
            ? html`<small>${new Date(item.remind_at * 1000).toLocaleString()}${item.remind_src === 'text' ? ' · из текста' : ''}</small>`
            : null}
          <div class="actions">
            ${(meta.remind_presets || []).map(p => html`
              <button onClick=${() => { patch({ remind_at: p.at }); setRemindOpen(false); }}>${p.label}</button>`)}
          </div>
          <input type="datetime-local" onChange=${e => {
            if (!e.target.value) return;
            patch({ remind_at: new Date(e.target.value).toISOString() });
            setRemindOpen(false);
          }} />
          ${item.remind_at ? html`
            <button class="danger" onClick=${() => patch({ remind_at: null })}>Снять напоминание</button>` : null}
        </div>` : null}

      <label class="field">Категория
        <select onChange=${e => patch({ category: e.target.value || null })}>
          <option value="" selected=${!item.category}>— без категории</option>
          ${meta.categories.map(c => html`
            <option value=${c.name} selected=${item.category === c.name}>${c.icon || ''} ${c.name}</option>`)}
        </select>
        ${item.category_source && item.category_source !== 'manual'
          ? html`<small>определено автоматически: ${item.category_source === 'hashtag' ? 'по хэштегу' : 'по правилам'}</small>`
          : null}
      </label>

      ${!hidden && item.description
        ? html`<p class="desc"><${Linkified} text=${item.description} /></p>` : null}

      ${!hidden && item.has_file ? html`<${FilePreview} item=${item} />` : null}

      ${hidden ? null : editing ? html`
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

      ${!hidden && !editing && noteText
        ? html`<div class="note"><${Linkified} text=${noteText} /></div>` : null}
      ${!hidden && item.content ? html`<${Reader} text=${item.content} />` : null}
    </main>`;
}

function Login() {
  const [name, setName] = useState('');
  useEffect(() => {
    fetch('/api/info')
      .then(r => r.json())
      .then(d => setName(d.bot_username || ''))
      .catch(() => {});
  }, []);
  return html`
    <div class="notice login">
      <p><b>Нужен вход через Telegram</b></p>
      <p>Открой бота и отправь <code>/web</code> — он пришлёт ссылку для входа в браузере.</p>
      ${name ? html`<a class="btn" href=${`https://t.me/${name}?start=web`}>Открыть бота</a>` : null}
    </div>`;
}

function App() {
  const hash = useHash();
  const { meta, error, reload } = useMeta();

  useEffect(() => {
    if (!tg) return;
    const applyTheme = () => {
      document.documentElement.dataset.theme = tg.colorScheme || 'light';
      for (const [key, value] of Object.entries(tg.themeParams || {})) {
        document.documentElement.style.setProperty(`--tg-${key.replace(/_/g, '-')}`, value);
      }
    };
    tg.ready();
    tg.expand();
    applyTheme();
    tg.onEvent?.('themeChanged', applyTheme);
    return () => tg.offEvent?.('themeChanged', applyTheme);
  }, []);

  useEffect(() => {
    if (!meta) return;
    const hash = location.hash;
    if (hash.startsWith('#/item/') || hash === '#/new' || hash === '#/stats') return;
    const current = parseListHash(hash);
    if (current && current.mode !== 'inbox') return;
    // При запуске: нет непрочитанного — сразу «Все», даже если адрес сохранён со «Входящих».
    const mode = Number(meta.stats?.unread_me || 0) > 0 ? 'inbox' : 'all';
    const target = listHash({ mode, arg: '' });
    if (target === hash) return;
    history.replaceState(null, '', target);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  }, [meta]);

  if (error) {
    if (error.auth) return html`<${Login} />`;
    return html`<div class="notice">${error.message}<br />Попробуй перезагрузить страницу.</div>`;
  }
  if (!meta) return html`<div class="notice">Загрузка…</div>`;

  const match = hash.match(/^#\/item\/(\d+)/);
  const sub = Boolean(match) || hash === '#/new' || hash === '#/stats';
  let screen;
  if (match) screen = html`<${ItemView} id=${Number(match[1])} meta=${meta} reload=${reload} />`;
  else if (hash === '#/new') screen = html`<${NewItem} />`;
  else if (hash === '#/stats') screen = html`<${Stats} />`;
  else {
    const view = parseListHash(hash) || { mode: 'inbox', arg: '' };
    const onView = next => {
      const h = listHash(next);
      if (h !== location.hash) location.hash = h;
    };
    screen = html`<${Feed} meta=${meta} reload=${reload} view=${view} onView=${onView} />`;
  }
  // В браузере нет кнопки Telegram, поэтому возврат нужен свой.
  if (!inTelegram && sub) {
    return html`<div class="backbar">
      <button onClick=${() => { location.hash = lastListHash || '#/'; }}>← Назад</button>
    </div>${screen}`;
  }
  return screen;
}

render(html`<${App} />`, document.getElementById('app'));
