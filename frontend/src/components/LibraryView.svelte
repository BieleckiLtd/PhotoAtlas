<script>
  import { onMount } from 'svelte';
  import { ext } from '@ext';
  import { api } from '../lib/api.js';
  import { accessHelp } from '../lib/access.js';
  import { formatCount } from '../lib/format.js';
  import { session, selection, openViewer, beginSelection } from '../lib/state.svelte.js';
  import PhotoGrid from './PhotoGrid.svelte';
  import Icon from './Icon.svelte';

  const PAGE = 300;
  let items = $state.raw([]);
  let more = $state(true);
  let total = $state(null);
  let years = $state.raw([]);
  let year = $state('');
  let space = $state('all');
  let error = $state('');
  let unreadable = $state.raw([]);
  let loading = false;
  let seq = 0;

  const filters = $derived({ from: year, to: year, space });
  const hasBothSpaces = $derived(
    session.user?.spaces.some((s) => s.kind === 'personal') && session.user?.spaces.some((s) => s.kind === 'shared'),
  );

  async function loadMore() {
    if (loading || !more) return;
    loading = true;
    const mySeq = seq;
    try {
      const r = await api.photos(filters, items.length, PAGE);
      if (mySeq !== seq) return;
      items = [...items, ...r.items];
      more = r.more;
      if (!more && items.length === 0 && !year && space === 'all') checkAccess();
      if (r.total != null) total = r.total;
      error = '';
    } catch (e) {
      if (mySeq === seq) {
        error = e.message;
        more = false;
      }
    } finally {
      if (mySeq === seq) loading = false;
    }
  }

  // An empty library is often a folder permission problem: say which folder and how to fix it.
  async function checkAccess() {
    try {
      unreadable = (await api.status()).unreadable || [];
    } catch {
      /* keep the generic message */
    }
  }

  function reset() {
    seq += 1;
    loading = false;
    items = [];
    more = true;
    total = null;
    loadMore();
  }

  function pickYear(y) {
    year = year === y ? '' : y;
    reset();
  }

  function pickSpace(s) {
    space = s;
    reset();
  }

  onMount(() => {
    loadMore();
    api.years().then((y) => (years = y)).catch(() => {});
  });
</script>

<div class="page">
  <header class="head">
    <div>
      <h1>Library</h1>
      {#if total != null}<p>{total.toLocaleString()} items</p>{/if}
    </div>
    <div class="headbtns">
      {#if ext.canSelect?.(session.config) && items.length && !selection.active}
        <button class="select" onclick={() => beginSelection(() => items)}>Select</button>
      {/if}
      <button class="menu" aria-label="Refresh" onclick={reset}>
        <Icon name="refresh" size={20} stroke={2.2} />
      </button>
    </div>
  </header>

  <div class="chips" role="toolbar" aria-label="Filter library">
    {#if hasBothSpaces}
      {#each [['all', 'All'], ['personal', 'Personal'], ['shared', 'Shared']] as [id, label] (id)}
        <button class="chip" class:on={space === id} onclick={() => pickSpace(id)}>{label}</button>
      {/each}
      <span class="sep"></span>
    {/if}
    {#each years as y (y.year)}
      <button class="chip" class:on={year === y.year} onclick={() => pickYear(y.year)}>
        {y.year} <span class="n">{formatCount(y.count)}</span>
      </button>
    {/each}
  </div>

  {#if error}<p class="empty">{error}</p>{/if}
  {#if !error && !more && items.length === 0}
    {#if unreadable.length}
      {#each unreadable as u (u.path)}
        <p class="empty"><b>PhotoAtlas can’t read {u.path}</b><br />{accessHelp(u, session.user?.admin)}</p>
      {/each}
    {:else}
      <p class="empty">No photos yet. The library is scanned in the background — check back in a few minutes.</p>
    {/if}
  {/if}

  {#key `${year}|${space}`}
    <PhotoGrid {items} grouped selectable={ext.canSelect?.(session.config)} {more} onmore={loadMore} onopen={(i) => openViewer(items, i)} />
  {/key}
</div>

<style>
  .page {
    padding-top: env(safe-area-inset-top);
    padding-bottom: 16px;
  }
  .head {
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    padding: 14px 16px 6px;
  }
  h1 {
    margin: 0;
    font-size: 32px;
    font-weight: 800;
    letter-spacing: -0.02em;
  }
  .head p {
    margin: 2px 0 0;
    color: var(--text-secondary);
    font-size: 14px;
  }
  .headbtns {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .select {
    height: 36px;
    padding: 0 14px;
    border-radius: 999px;
    background: var(--fill);
    color: var(--accent);
    font-size: 15px;
    font-weight: 600;
  }
  .menu {
    width: 36px;
    height: 36px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--fill);
    color: var(--accent);
  }
  .chips {
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding: 8px 16px 6px;
    scrollbar-width: none;
  }
  .chips::-webkit-scrollbar {
    display: none;
  }
  .chip {
    flex: none;
    padding: 6px 12px;
    border-radius: 999px;
    background: var(--fill);
    font-size: 14px;
    font-weight: 500;
  }
  .chip.on {
    background: var(--accent);
    color: #fff;
  }
  .chip .n {
    opacity: 0.6;
    font-size: 12px;
    margin-left: 2px;
  }
  .sep {
    flex: none;
    width: 1px;
    background: var(--separator);
    margin: 4px 2px;
  }
  .empty b {
    color: var(--text);
    word-break: break-all;
  }
  .empty {
    padding: 32px 24px;
    text-align: center;
    color: var(--text-secondary);
  }
</style>
