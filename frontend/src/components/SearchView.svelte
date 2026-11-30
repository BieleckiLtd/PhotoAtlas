<script>
  import { untrack } from 'svelte';
  import { ext } from '@ext';
  import { api } from '../lib/api.js';
  import { session, ui, selection, hasFilters, clearFilters, openViewer, beginSelection } from '../lib/state.svelte.js';
  import PhotoGrid from './PhotoGrid.svelte';
  import Icon from './Icon.svelte';

  let { active } = $props();

  const PAGE = 200;
  const RECENT_KEY = 'pa.recent';
  let q = $state(ui.filters.q);
  // Best match first unless the user picked another order (remembered on this device). Without
  // words to match "best" means nothing, so newest.
  const SORT_KEY = 'pa.sort';
  const SORTS = ['relevance', 'date_desc', 'date_asc'];
  let sort = $state(savedSort());
  function savedSort() {
    try {
      const v = localStorage.getItem(SORT_KEY);
      return SORTS.includes(v) ? v : 'relevance';
    } catch {
      return 'relevance';
    }
  }
  function pickSort(v) {
    sort = v;
    try {
      localStorage.setItem(SORT_KEY, v);
    } catch {
      /* storage unavailable */
    }
  }
  const effSort = $derived(ui.filters.q.trim() || sort !== 'relevance' ? sort : 'date_desc');
  let items = $state.raw([]);
  let total = $state(null);
  let more = $state(false);
  let loading = $state(false);
  // Keyword matches are on screen; photos that look like the words are still being found.
  let pending = $state(false);
  let error = $state('');
  let showFilters = $state(false);
  let input = $state();
  let recent = $state(readRecent());
  let seq = 0;
  let debounce;

  const hasBothSpaces = $derived(
    session.user?.spaces.some((s) => s.kind === 'personal') && session.user?.spaces.some((s) => s.kind === 'shared'),
  );
  const filterCount = $derived(
    (ui.filters.from ? 1 : 0) + (ui.filters.to ? 1 : 0) + (ui.filters.kind ? 1 : 0) + (ui.filters.space !== 'all' ? 1 : 0),
  );

  function readRecent() {
    try {
      return JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').slice(0, 8);
    } catch {
      return [];
    }
  }

  function remember(term) {
    term = term.trim();
    if (term.length < 2) return;
    recent = [term, ...recent.filter((r) => r.toLowerCase() !== term.toLowerCase())].slice(0, 8);
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      /* storage unavailable */
    }
  }

  // Keep the input in sync when filters change elsewhere (e.g. cleared on the map).
  $effect(() => {
    const fq = ui.filters.q;
    untrack(() => {
      if (fq !== q && document.activeElement !== input) q = fq;
    });
  });

  $effect(() => {
    if (active) {
      setTimeout(() => !hasFilters() && input?.focus(), 50);
      if (session.config?.semantic_ready) api.warmSearch().catch(() => {});
    }
  });

  function onInput() {
    clearTimeout(debounce);
    debounce = setTimeout(() => (ui.filters.q = q), 300);
  }

  function submit(e) {
    e.preventDefault();
    clearTimeout(debounce);
    ui.filters.q = q;
    remember(q);
    input?.blur();
  }

  function useTerm(term) {
    q = term;
    ui.filters.q = term;
  }

  // Run the search whenever filters or sort change.
  $effect(() => {
    const f = { ...ui.filters };
    const s = effSort;
    untrack(() => run(f, s));
  });

  async function run(f, s) {
    const mySeq = ++seq;
    more = false;
    loadingMore = false;
    pending = false;
    if (!hasFilters(f)) {
      items = [];
      total = null;
      loading = false;
      return;
    }
    loading = true;
    error = '';
    // Reading the words takes the NAS a few seconds; show keyword matches meanwhile.
    let done = false;
    if (f.q?.trim() && session.config?.semantic_ready) {
      api
        .photos(f, 0, PAGE, s, false)
        .then((r) => {
          if (mySeq !== seq || done || !r.visual_pending || !r.total) return;
          items = r.items;
          total = r.total;
          more = r.more;
          pending = true;
          loading = false;
        })
        .catch(() => {});
    }
    try {
      const r = await api.photos(f, 0, PAGE, s);
      done = true;
      if (mySeq !== seq) return;
      items = r.items;
      total = r.total;
      more = r.more;
    } catch (e) {
      if (mySeq === seq) {
        error = e.message;
        items = [];
        total = null;
        more = false;
      }
    } finally {
      if (mySeq === seq) {
        loading = false;
        pending = false;
      }
    }
  }

  let loadingMore = false;
  async function loadMore() {
    if (loading || pending || loadingMore || !more) return;
    loadingMore = true;
    const mySeq = seq;
    try {
      const r = await api.photos({ ...ui.filters }, items.length, PAGE, effSort);
      if (mySeq !== seq) return;
      items = [...items, ...r.items];
      more = r.more;
    } catch {
      if (mySeq === seq) more = false;
    } finally {
      if (mySeq === seq) loadingMore = false;
    }
  }

  function showMap() {
    remember(ui.filters.q);
    ui.tab = 'map';
  }
</script>

<div class="page">
  <form class="bar" onsubmit={submit} role="search">
    <div class="field">
      <Icon name="search" size={18} />
      <input
        bind:this={input}
        bind:value={q}
        oninput={onInput}
        type="search"
        enterkeyhint="search"
        placeholder={session.config?.semantic_ready ? 'Places, objects, text in photos, dates' : 'Places, text in photos, folders, dates'}
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        aria-label="Search photos"
      />
      {#if q}
        <button type="button" class="clear" aria-label="Clear" onclick={() => useTerm('')}><Icon name="close" size={16} /></button>
      {/if}
    </div>
    <button type="button" class="filters-btn" class:on={showFilters || filterCount} onclick={() => (showFilters = !showFilters)}>
      Filters{filterCount ? ` (${filterCount})` : ''}
    </button>
  </form>

  {#if showFilters}
    <div class="filters">
      <label>
        <span>From</span>
        <input type="month" bind:value={ui.filters.from} max={ui.filters.to || undefined} />
      </label>
      <label>
        <span>To</span>
        <input type="month" bind:value={ui.filters.to} min={ui.filters.from || undefined} />
      </label>
      <div class="seg" role="radiogroup" aria-label="Type">
        {#each [['', 'All'], ['image', 'Photos'], ['video', 'Videos']] as [v, label] (v)}
          <button type="button" class:on={ui.filters.kind === v} onclick={() => (ui.filters.kind = v)}>{label}</button>
        {/each}
      </div>
      {#if hasBothSpaces}
        <div class="seg" role="radiogroup" aria-label="Space">
          {#each [['all', 'All'], ['personal', 'Personal'], ['shared', 'Shared']] as [v, label] (v)}
            <button type="button" class:on={ui.filters.space === v} onclick={() => (ui.filters.space = v)}>{label}</button>
          {/each}
        </div>
      {/if}
      {#if hasFilters()}
        <button type="button" class="reset" onclick={() => { clearFilters(); q = ''; }}>Reset all</button>
      {/if}
    </div>
  {/if}

  {#if !hasFilters()}
    <div class="hints">
      {#if recent.length}
        <h3>Recent</h3>
        <div class="recent">
          {#each recent as r (r)}
            <button onclick={() => useTerm(r)}>{r}</button>
          {/each}
        </div>
      {/if}
      <h3>Search for</h3>
      <ul>
        <li><Icon name="pin" size={18} /><span><b>Places</b> — city, region or country, e.g. “wroclaw”, “chorwacja”</span></li>
        <li><Icon name="text" size={18} /><span><b>Text in photos</b> — signs, menus, documents, e.g. “apteka”</span></li>
        <li><Icon name="folder" size={18} /><span><b>Folders & files</b> — album folder names, “IMG_1234”</span></li>
        <li><Icon name="calendar" size={18} /><span><b>Dates</b> — “2023”, “2023-07”, “lipiec”, “july”</span></li>
        {#if session.config?.semantic_ready}
          <li><Icon name="camera" size={18} /><span><b>Objects & scenes</b> — “donkey”, “osioł”, “sunset”</span></li>
        {:else if session.user?.admin}
          <li>
            <Icon name="camera" size={18} />
            <span><b>Objects & scenes</b> — turn on visual search in <button class="link" onclick={() => (ui.tab = 'settings')}>Settings</button></span>
          </li>
        {/if}
      </ul>
      <p class="note">Accents don't matter: “lodz” finds “Łódź”.</p>
    </div>
  {:else}
    <div class="resbar">
      <span>
        {#if loading}Searching…{:else if error}<span class="err">{error}</span>{:else if total != null}{total.toLocaleString()} {total === 1 ? 'result' : 'results'}{#if pending} · still searching…{/if}{/if}
      </span>
      <div class="resactions">
        <select value={effSort} onchange={(e) => pickSort(e.currentTarget.value)} aria-label="Sort">
          <option value="date_desc">Newest</option>
          <option value="date_asc">Oldest</option>
          {#if ui.filters.q.trim()}<option value="relevance">Best match</option>{/if}
        </select>
        {#if ext.canSelect?.(session.config) && items.length && !selection.active}
          <button class="selbtn" onclick={() => beginSelection(() => items)}>Select</button>
        {/if}
        <button class="mapbtn" onclick={showMap} disabled={!total}><Icon name="map" size={16} /> Map</button>
      </div>
    </div>
    {#if !loading && !pending && total === 0}
      <p class="none">No photos match. Try fewer words or check the filters.</p>
    {/if}
    {#key `${JSON.stringify(ui.filters)}|${effSort}`}
      <PhotoGrid {items} selectable={ext.canSelect?.(session.config)} {more} onmore={loadMore} onopen={(i) => openViewer(items, i, ui.filters.q)} />
    {/key}
  {/if}
</div>

<style>
  .page {
    padding-top: env(safe-area-inset-top);
    padding-bottom: 16px;
    min-height: 100%;
  }
  .bar {
    position: sticky;
    top: 0;
    z-index: 5;
    display: flex;
    gap: 8px;
    align-items: center;
    padding: 12px 16px 10px;
    background: var(--bg);
  }
  .field {
    flex: 1;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 0 10px;
    border-radius: 12px;
    background: var(--fill);
    color: var(--text-secondary);
  }
  .field input {
    flex: 1;
    min-width: 0;
    border: 0;
    background: transparent;
    padding: 10px 0;
    font-size: 17px;
    color: var(--text);
    outline: none;
  }
  .field input::-webkit-search-cancel-button {
    display: none;
  }
  .clear {
    color: var(--text-secondary);
    display: grid;
  }
  .filters-btn {
    color: var(--accent);
    font-size: 15px;
    font-weight: 500;
    padding: 8px 2px;
  }
  .filters {
    display: flex;
    flex-wrap: wrap;
    gap: 10px 12px;
    align-items: flex-end;
    padding: 0 16px 12px;
  }
  .filters label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 12px;
    color: var(--text-secondary);
  }
  .filters input[type='month'] {
    font-size: 15px;
    padding: 7px 8px;
    border-radius: 10px;
    border: 1px solid var(--separator);
    background: var(--bg-elevated);
    color: var(--text);
  }
  .seg {
    display: inline-flex;
    padding: 2px;
    border-radius: 10px;
    background: var(--fill);
  }
  .seg button {
    padding: 6px 12px;
    border-radius: 8px;
    font-size: 14px;
  }
  .seg button.on {
    background: var(--bg-elevated);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.15);
    font-weight: 600;
  }
  .reset {
    color: var(--danger);
    font-size: 14px;
    padding: 6px 4px;
  }
  .hints {
    padding: 4px 20px;
  }
  .hints h3 {
    margin: 16px 0 8px;
    font-size: 13px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--text-secondary);
    font-weight: 600;
  }
  .recent {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .recent button {
    padding: 6px 12px;
    border-radius: 999px;
    background: var(--fill);
    font-size: 15px;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    display: flex;
    gap: 12px;
    align-items: flex-start;
    padding: 9px 0;
    border-bottom: 0.5px solid var(--separator);
    font-size: 15px;
    color: var(--text-secondary);
  }
  li :global(svg) {
    flex: none;
    color: var(--accent);
    margin-top: 1px;
  }
  li b {
    color: var(--text);
    font-weight: 600;
  }
  .note {
    font-size: 13px;
    color: var(--text-secondary);
  }
  .link {
    color: var(--accent);
    font-weight: 500;
  }
  .resbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 2px 16px 10px;
    font-size: 14px;
    color: var(--text-secondary);
  }
  .err {
    color: var(--danger);
  }
  .resactions {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  select {
    font-size: 14px;
    padding: 5px 6px;
    border-radius: 8px;
    border: 0;
    background: var(--fill);
    color: var(--text);
  }
  .mapbtn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 6px 12px;
    border-radius: 999px;
    background: var(--accent);
    color: #fff;
    font-weight: 600;
    font-size: 14px;
  }
  .selbtn {
    padding: 6px 12px;
    border-radius: 999px;
    background: var(--fill);
    color: var(--accent);
    font-weight: 600;
    font-size: 14px;
  }
  .mapbtn:disabled {
    opacity: 0.4;
  }
  .none {
    padding: 24px;
    text-align: center;
    color: var(--text-secondary);
  }
</style>
