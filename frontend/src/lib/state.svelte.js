// Global app state (Svelte 5 runes) + a tiny hash router.
//   #/map?q=wroclaw   #/library   #/search?q=apteka&from=2023-01   #/settings
//   #/photo/123   (the photo open in the viewer: every photo has its own link)

import { SvelteSet } from 'svelte/reactivity';
import { api } from './api.js';

export const session = $state({ user: null, config: null, ready: false });

export const EMPTY_FILTERS = { q: '', from: '', to: '', space: 'all', kind: '' };

export const ui = $state({
  tab: 'map',
  filters: { ...EMPTY_FILTERS },
  mapFocus: null, // { lat, lon, zoom } requested by the viewer
  viewer: null, // { items: [{id, kind, ...}], index, query, source? }
  pendingPhoto: null, // id from a #/photo/<id> link, opened once signed in
  notice: '', // short message shown at the bottom
});

// Multi-select in the photo grids. `scope` returns the grid's items, so a shared link
// keeps the grid's order rather than the order photos were tapped in.
export const selection = $state({ active: false, scope: null });
export const selected = new SvelteSet();

// 'settings' is a page of its own, opened from the Library header (not a tab bar button).
const TABS = ['map', 'library', 'search', 'settings'];

export function hasFilters(f = ui.filters) {
  return Boolean((f.q && f.q.trim()) || f.from || f.to || f.kind || (f.space && f.space !== 'all'));
}

export function clearFilters() {
  Object.assign(ui.filters, EMPTY_FILTERS);
}

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, query = ''] = raw.split('?');
  const photo = path.match(/^photo\/(\d+)$/);
  if (photo) return { photo: Number(photo[1]) };
  const tab = TABS.includes(path) ? path : 'map';
  const p = new URLSearchParams(query);
  return {
    tab,
    filters: {
      q: p.get('q') || '',
      from: p.get('from') || '',
      to: p.get('to') || '',
      space: p.get('space') || 'all',
      kind: p.get('kind') || '',
    },
  };
}

function buildHash() {
  if (ui.pendingPhoto) return `#/photo/${ui.pendingPhoto}`; // keep the link while signing in
  const v = ui.viewer;
  if (v && !v.source) {
    const it = v.items[v.index];
    if (it) return `#/photo/${it.id}`;
  }
  const p = new URLSearchParams();
  const f = ui.filters;
  if (ui.tab === 'map' || ui.tab === 'search') {
    if (f.q.trim()) p.set('q', f.q.trim());
    if (f.from) p.set('from', f.from);
    if (f.to) p.set('to', f.to);
    if (f.space && f.space !== 'all') p.set('space', f.space);
    if (f.kind) p.set('kind', f.kind);
  }
  const qs = p.toString();
  return `#/${ui.tab}${qs ? `?${qs}` : ''}`;
}

// Back closes the viewer (it pushed a history entry when it opened).
export function initHistory() {
  window.addEventListener('popstate', (e) => {
    if (ui.viewer && !e.state?.viewer) ui.viewer = null;
  });
}

export function initRouter() {
  const apply = () => {
    const s = parseHash();
    if (s.photo) {
      ui.pendingPhoto = s.photo;
      return;
    }
    ui.tab = s.tab;
    Object.assign(ui.filters, s.filters);
  };
  apply();
  window.addEventListener('hashchange', apply);
  initHistory();
  // Keep the address bar in sync without adding history entries per keystroke.
  $effect.root(() => {
    $effect(() => {
      const h = buildHash();
      if (location.hash !== h) history.replaceState(history.state, '', h);
    });
  });
}

export function openViewer(items, index, query = '', source = null) {
  ui.viewer = { items, index, query, source };
  history.pushState({ viewer: true }, '', location.hash);
}

export function closeViewer() {
  if (history.state?.viewer) history.back(); // popstate handler clears ui.viewer
  else ui.viewer = null;
}

// Open the photo behind a #/photo/<id> link on its own.
export async function openPhoto(id) {
  const cur = ui.viewer;
  if (cur && !cur.source && cur.items[cur.index]?.id === id) return;
  try {
    const d = await api.photo(id);
    ui.viewer = { items: [{ id: d.id, kind: d.kind, live: d.live, t: d.taken_at }], index: 0, query: '', source: null };
  } catch {
    notify("That photo isn't available.");
    history.replaceState(history.state, '', `#/${ui.tab}`);
  }
}

export function showOnMap(lat, lon, zoom = 16) {
  ui.mapFocus = { lat, lon, zoom };
  ui.tab = 'map';
}

export function beginSelection(scope, firstId = null) {
  selected.clear();
  selection.scope = scope;
  selection.active = true;
  if (firstId != null) selected.add(firstId);
}

export function endSelection() {
  selection.active = false;
  selection.scope = null;
  selected.clear();
}

export function toggleSelected(id) {
  if (selected.has(id)) selected.delete(id);
  else selected.add(id);
}

// Selected ids in the grid's order.
export function selectedIds() {
  const items = selection.scope?.() || [];
  const ordered = items.filter((it) => selected.has(it.id)).map((it) => it.id);
  return ordered.length === selected.size ? ordered : [...selected];
}

let noticeTimer;
export function notify(text, ms = 2600) {
  ui.notice = text;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (ui.notice = ''), ms);
}
