<script>
  // Square thumbnail grid with optional month headers and progressive rendering:
  // only `shown` tiles are in the DOM; scrolling near the end reveals more and,
  // once everything loaded is shown, asks the parent for the next page.
  // `selectable` grids take part in multi-select: a long press (or the view's
  // Select button) starts it, then taps toggle photos instead of opening them.
  import { thumbUrl } from '../lib/api.js';
  import { formatDuration, formatMonth, itemDate } from '../lib/format.js';
  import { selection, selected, beginSelection, toggleSelected } from '../lib/state.svelte.js';
  import Icon from './Icon.svelte';

  let { items, onopen, grouped = false, more = false, onmore = null, thumb = thumbUrl, selectable = false } = $props();

  const selecting = $derived(selectable && selection.active);
  const LONG_PRESS_MS = 450;
  let pressFired = false;

  function tileClick(it, i) {
    if (pressFired) {
      pressFired = false; // the click that ends a long press
      return;
    }
    if (selecting) toggleSelected(it.id);
    else onopen(i);
  }

  // Long press on a tile starts selecting with that photo.
  function longpress(node, id) {
    let timer = null;
    let sx = 0;
    let sy = 0;
    const cancel = () => {
      clearTimeout(timer);
      timer = null;
    };
    const down = (e) => {
      if (!selectable || selection.active || (e.pointerType === 'mouse' && e.button !== 0)) return;
      pressFired = false;
      sx = e.clientX;
      sy = e.clientY;
      timer = setTimeout(() => {
        timer = null;
        pressFired = true;
        beginSelection(() => items, id);
        navigator.vibrate?.(8);
      }, LONG_PRESS_MS);
    };
    const move = (e) => {
      if (timer && Math.hypot(e.clientX - sx, e.clientY - sy) > 10) cancel();
    };
    const menu = (e) => {
      if (selectable && (timer || pressFired)) e.preventDefault();
    };
    node.addEventListener('pointerdown', down);
    node.addEventListener('pointermove', move);
    node.addEventListener('pointerup', cancel);
    node.addEventListener('pointercancel', cancel);
    node.addEventListener('pointerleave', cancel);
    node.addEventListener('contextmenu', menu);
    return {
      update: (v) => (id = v),
      destroy: () => {
        cancel();
        node.removeEventListener('pointerdown', down);
        node.removeEventListener('pointermove', move);
        node.removeEventListener('pointerup', cancel);
        node.removeEventListener('pointercancel', cancel);
        node.removeEventListener('pointerleave', cancel);
        node.removeEventListener('contextmenu', menu);
      },
    };
  }

  const step = 240;
  let shown = $state(step);
  const visible = $derived(items.slice(0, shown));

  const groups = $derived.by(() => {
    if (!grouped) return [{ key: 'all', label: null, entries: visible.map((it, i) => ({ it, i })) }];
    const out = [];
    let cur = null;
    visible.forEach((it, i) => {
      const d = itemDate(it);
      const key = d ? `${d.getUTCFullYear()}-${d.getUTCMonth()}` : 'unknown';
      if (!cur || cur.key !== key) {
        cur = { key, label: d ? formatMonth(d) : 'Unknown date', entries: [] };
        out.push(cur);
      }
      cur.entries.push({ it, i });
    });
    return out;
  });

  let sentinelVisible = false;

  function advance() {
    if (!sentinelVisible) return;
    if (shown < items.length) shown += step;
    else if (more && onmore) onmore();
  }

  // Keep revealing while the sentinel stays near the viewport (IntersectionObserver
  // only fires on changes, not while it remains visible).
  $effect(() => {
    items.length;
    shown;
    const raf = requestAnimationFrame(advance);
    return () => cancelAnimationFrame(raf);
  });

  function scrollParent(node) {
    for (let el = node.parentElement; el; el = el.parentElement) {
      const oy = getComputedStyle(el).overflowY;
      if (oy === 'auto' || oy === 'scroll') return el;
    }
    return null;
  }

  function sentinel(node) {
    const io = new IntersectionObserver(
      (entries) => {
        sentinelVisible = entries.some((e) => e.isIntersecting);
        advance();
      },
      { root: scrollParent(node), rootMargin: '1200px 0px' },
    );
    io.observe(node);
    return {
      destroy: () => {
        sentinelVisible = false;
        io.disconnect();
      },
    };
  }
</script>

{#each groups as g (g.key)}
  {#if g.label}<h3 class="month">{g.label}</h3>{/if}
  <div class="grid">
    {#each g.entries as { it, i } (it.id)}
      {@const on = selecting && selected.has(it.id)}
      <button
        class="tile"
        class:on
        onclick={() => tileClick(it, i)}
        use:longpress={it.id}
        aria-label={selecting ? 'Select photo' : 'Open photo'}
        aria-pressed={selecting ? on : undefined}
      >
        <img src={thumb(it.id, 'sm')} alt="" loading="lazy" decoding="async" draggable="false" />
        {#if it.kind === 'video'}
          <span class="badge">{it.dur != null ? formatDuration(it.dur) : '▶'}</span>
        {:else if it.live}
          <span class="badge live">LIVE</span>
        {/if}
        {#if selecting}
          <span class="check" class:on aria-hidden="true">{#if on}<Icon name="check" size={14} stroke={3} />{/if}</span>
        {/if}
      </button>
    {/each}
  </div>
{/each}
{#if shown < items.length || more}
  <div class="sentinel" use:sentinel></div>
{/if}

<style>
  .month {
    position: sticky;
    top: 0;
    z-index: 2;
    margin: 0;
    padding: 14px 16px 8px;
    font-size: 17px;
    font-weight: 700;
    background: linear-gradient(var(--bg) 70%, transparent);
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(var(--tile-min, 104px), 1fr));
    gap: 2px;
  }
  .tile {
    position: relative;
    aspect-ratio: 1;
    overflow: hidden;
    background: var(--placeholder);
    padding: 0;
    /* A long press selects: no iOS image callout or text selection. */
    -webkit-touch-callout: none;
    -webkit-user-select: none;
    user-select: none;
  }
  .tile img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
    transition: opacity 0.2s, transform 0.15s;
  }
  .tile:active img {
    opacity: 0.75;
  }
  .tile.on img {
    opacity: 0.7;
    transform: scale(0.92);
  }
  .check {
    position: absolute;
    right: 5px;
    top: 5px;
    width: 22px;
    height: 22px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    border: 1.5px solid #fff;
    background: rgba(0, 0, 0, 0.18);
    color: #fff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
  }
  .check.on {
    background: var(--accent);
  }
  .badge {
    position: absolute;
    right: 5px;
    bottom: 4px;
    color: #fff;
    font-size: 12px;
    font-weight: 600;
    text-shadow: 0 1px 3px rgba(0, 0, 0, 0.6);
  }
  .badge.live {
    left: 5px;
    top: 4px;
    right: auto;
    bottom: auto;
    font-size: 10px;
    letter-spacing: 0.05em;
  }
  .sentinel {
    height: 1px;
  }
</style>
