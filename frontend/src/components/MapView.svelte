<script>
  // "Places" map: thumbnails clustered with Supercluster, re-clustered at every
  // zoom level (clusters split as you zoom in). Tap a cluster -> grid sheet,
  // tap a single photo -> viewer.
  import { onMount, untrack } from 'svelte';
  import { ext } from '@ext';
  import L from 'leaflet';
  import 'leaflet/dist/leaflet.css';
  import Supercluster from 'supercluster';
  import { api, thumbUrl } from '../lib/api.js';
  import { formatCount, formatRange } from '../lib/format.js';
  import { session, ui, selection, openViewer, hasFilters, clearFilters, beginSelection, endSelection } from '../lib/state.svelte.js';
  import PhotoGrid from './PhotoGrid.svelte';
  import Icon from './Icon.svelte';

  let { active } = $props();

  let el;
  let map;
  let index = null;
  let bounds = $state.raw(null);
  let markers = new Map();
  let loadSeq = 0;
  let hadSavedView = false;

  let count = $state(0);
  let loading = $state(false);
  let error = $state('');
  let sheet = $state.raw(null); // { items, bounds, summary, expanded }
  let sheetKey = $state(0);
  const sheetOpen = $derived(!!sheet);

  let wrapEl;
  let sheetEl = $state(null);
  let sheetDrag = $state(null); // { h, y } while dragging the bottom sheet on narrow screens
  let dragInfo = null;
  let suppressGrabClick = false;

  // Selecting belongs to one sheet: closing it or opening another ends it.
  $effect(() => {
    sheetKey;
    sheetOpen;
    untrack(() => {
      sheetDrag = null;
      dragInfo = null;
      endSelection();
    });
  });

  function onSheetPointerDown(e) {
    if (!sheet || !sheetEl || !wrapEl) return;
    if (window.innerWidth >= 900) return; // side panel on desktop, not a bottom sheet
    if ((e.pointerType === 'mouse' && e.button !== 0) || e.target.closest('.pill, .round')) return;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* synthetic or released pointer */
    }
    const wrapH = wrapEl.clientHeight || window.innerHeight;
    const startH = sheetEl.getBoundingClientRect().height;
    const topSafe = wrapEl.querySelector('.top')?.offsetTop || 12;
    dragInfo = {
      pointerId: e.pointerId,
      startY: e.clientY,
      lastY: e.clientY,
      lastT: performance.now(),
      vy: 0,
      startH,
      wrapH,
      maxH: Math.max(startH, wrapH - Math.max(12, topSafe)),
      wasExpanded: sheet.expanded,
      onGrab: !!e.target.closest('.grab'),
      moved: false,
    };
  }

  function onSheetPointerMove(e) {
    if (!dragInfo || e.pointerId !== dragInfo.pointerId) return;
    const dy = e.clientY - dragInfo.startY;
    if (!dragInfo.moved && Math.abs(dy) < 5) return;
    dragInfo.moved = true;
    const now = performance.now();
    const dt = now - dragInfo.lastT;
    if (dt > 0) {
      const inst = (e.clientY - dragInfo.lastY) / dt;
      dragInfo.vy = dragInfo.vy * 0.4 + inst * 0.6;
    }
    dragInfo.lastY = e.clientY;
    dragInfo.lastT = now;

    const rawH = dragInfo.startH - dy;
    const minH = 120;
    if (rawH > dragInfo.maxH) {
      sheetDrag = { h: dragInfo.maxH + (rawH - dragInfo.maxH) * 0.2, y: 0 };
    } else if (rawH >= minH) {
      sheetDrag = { h: rawH, y: 0 };
    } else {
      sheetDrag = { h: minH, y: minH - rawH };
    }
  }

  function onSheetPointerUp(e) {
    if (!dragInfo || e.pointerId !== dragInfo.pointerId) return;
    const info = dragInfo;
    dragInfo = null;
    if (!info.moved || !sheetDrag) {
      sheetDrag = null;
      if (info.onGrab && sheet && e.type === 'pointerup') {
        suppressGrabClick = true;
        setTimeout(() => (suppressGrabClick = false), 350);
        sheet = { ...sheet, expanded: !sheet.expanded };
      }
      return;
    }
    suppressGrabClick = true;
    setTimeout(() => (suppressGrabClick = false), 350);

    const effH = sheetDrag.h - sheetDrag.y;
    const halfH = info.wrapH * 0.56;
    const vy = info.vy;
    sheetDrag = null;

    if (!sheet) return;
    if (vy < -0.45) {
      sheet = { ...sheet, expanded: true };
    } else if (vy > 0.45) {
      if (info.wasExpanded && effH > halfH * 0.78) sheet = { ...sheet, expanded: false };
      else sheet = null;
    } else if (effH > (halfH + info.maxH) / 2) {
      sheet = { ...sheet, expanded: true };
    } else if (effH < halfH * 0.62) {
      sheet = null;
    } else {
      sheet = { ...sheet, expanded: false };
    }
  }

  function toggleSheetExpand() {
    if (suppressGrabClick || !sheet) return;
    sheet = { ...sheet, expanded: !sheet.expanded };
  }

  const VIEW_KEY = 'pa.mapView';

  function savedView() {
    try {
      const v = JSON.parse(localStorage.getItem(VIEW_KEY) || 'null');
      if (v && Number.isFinite(v.lat) && Number.isFinite(v.lng) && Number.isFinite(v.z)) return v;
    } catch {
      /* storage unavailable */
    }
    return null;
  }

  function saveView() {
    try {
      const c = map.getCenter();
      localStorage.setItem(VIEW_KEY, JSON.stringify({ lat: c.lat, lng: c.lng, z: map.getZoom() }));
    } catch {
      /* storage unavailable */
    }
  }

  onMount(() => {
    const cfg = session.config || {};
    const maxZoom = cfg.tile_max_zoom || 19;
    map = L.map(el, { zoomControl: false, worldCopyJump: true, minZoom: 2, maxZoom, attributionControl: true });
    map.attributionControl.setPrefix(false);
    L.tileLayer(cfg.tile_url || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom,
      attribution: cfg.tile_attribution || '&copy; OpenStreetMap contributors',
      crossOrigin: false,
    }).addTo(map);
    L.control.zoom({ position: 'bottomright' }).addTo(map);
    const v = savedView();
    hadSavedView = !!v;
    if (v) map.setView([v.lat, v.lng], v.z);
    else map.setView([52, 19], 5);
    map.on('moveend', () => {
      render();
      saveView();
    });
    return () => {
      map.remove();
      map = null;
    };
  });

  // Reload points whenever the shared filters change.
  $effect(() => {
    const f = { ...ui.filters };
    untrack(() => load(f));
  });

  // Leaflet needs a size recalculation after the tab becomes visible.
  $effect(() => {
    if (active) setTimeout(() => map?.invalidateSize(), 0);
  });

  // "Show on map" from the viewer.
  $effect(() => {
    const focus = ui.mapFocus;
    if (!focus) return;
    untrack(() => {
      setTimeout(() => {
        map?.invalidateSize();
        map?.setView([focus.lat, focus.lon], focus.zoom || 16);
        sheet = null;
        ui.mapFocus = null;
      }, 0);
    });
  });

  async function load(f) {
    const seq = ++loadSeq;
    loading = true;
    error = '';
    let data;
    try {
      data = await api.points(f);
    } catch (e) {
      if (seq === loadSeq) {
        loading = false;
        error = e.message;
      }
      return;
    }
    if (seq !== loadSeq || !map) return;
    const feats = data.points.map(([id, lat, lon, ts, v]) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [lon, lat] },
      properties: { id, ts, v },
    }));
    index = new Supercluster({
      radius: 68,
      maxZoom: map.getMaxZoom(),
      map: (p) => ({ best: p.id, ts: p.ts }),
      reduce: (acc, p) => {
        if (p.ts > acc.ts) {
          acc.ts = p.ts;
          acc.best = p.best;
        }
      },
    });
    index.load(feats);
    count = feats.length;
    bounds = feats.length ? L.latLngBounds(feats.map((x) => [x.geometry.coordinates[1], x.geometry.coordinates[0]])) : null;
    for (const m of markers.values()) m.remove();
    markers = new Map();
    sheet = null;
    loading = false;
    if (bounds && (hasFilters(f) || !hadSavedView)) {
      hadSavedView = true;
      fitAll(false);
    } else {
      render();
    }
  }

  function fitAll(animate = true) {
    if (!bounds || !map) return;
    map.fitBounds(bounds.pad(0.05), { animate, maxZoom: 15, padding: [24, 24] });
  }

  function iconFor(p) {
    const n = p.cluster ? p.point_count : 0;
    const id = n ? p.best : p.id;
    const size = n ? 62 : 52;
    const badge = n ? `<span class="pa-pin-badge">${formatCount(n)}</span>` : '';
    const vid = !n && p.v ? '<span class="pa-pin-video">▶</span>' : '';
    return L.divIcon({
      className: 'pa-pin',
      html: `<div class="pa-pin-frame"><img src="${thumbUrl(id, 'sm')}" alt="" draggable="false" decoding="async">${vid}</div>${badge}`,
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2],
    });
  }

  function render() {
    if (!index || !map) return;
    const b = map.getBounds();
    const z = Math.round(map.getZoom());
    const clusters = index.getClusters([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], z);
    const next = new Map();
    for (const c of clusters) {
      const p = c.properties;
      const key = p.cluster ? `c${p.cluster_id}` : `p${p.id}`;
      let m = markers.get(key);
      if (m) {
        markers.delete(key);
      } else {
        const [lon, lat] = c.geometry.coordinates;
        m = L.marker([lat, lon], { icon: iconFor(p), keyboard: false, riseOnHover: true });
        m.on('click', () => onMarker(c));
        m.addTo(map);
      }
      next.set(key, m);
    }
    for (const m of markers.values()) m.remove();
    markers = next;
  }

  function onMarker(c) {
    const p = c.properties;
    if (!p.cluster) {
      openViewer([{ id: p.id, kind: p.v ? 'video' : 'image', ts: p.ts }], 0, ui.filters.q);
      return;
    }
    const leaves = index.getLeaves(p.cluster_id, Infinity);
    const items = leaves
      .map((f) => ({ id: f.properties.id, kind: f.properties.v ? 'video' : 'image', ts: f.properties.ts }))
      .sort((a, b) => b.ts - a.ts);
    const lb = L.latLngBounds(leaves.map((f) => [f.geometry.coordinates[1], f.geometry.coordinates[0]]));
    sheetKey += 1;
    const s = { items, bounds: lb, summary: null, expanded: false };
    sheet = s;
    api
      .summary(items.map((i) => i.id))
      .then((summary) => {
        if (sheet && sheet.items === items) sheet = { ...sheet, summary };
      })
      .catch(() => {});
  }

  function zoomToSheet() {
    if (!sheet) return;
    map.flyToBounds(sheet.bounds, { padding: [48, 48], maxZoom: 18, duration: 0.6 });
    sheet = null;
  }

  function filterLabel() {
    const f = ui.filters;
    const parts = [];
    if (f.q.trim()) parts.push(`“${f.q.trim()}”`);
    if (f.from || f.to) parts.push([f.from, f.to].filter(Boolean).join(' – '));
    if (f.kind) parts.push(f.kind === 'video' ? 'Videos' : 'Photos');
    if (f.space !== 'all') parts.push(f.space === 'personal' ? 'Personal' : 'Shared');
    return parts.join(' · ');
  }
</script>

<div class="wrap" bind:this={wrapEl}>
  <div class="map" bind:this={el}></div>

  <div class="top">
    {#if hasFilters()}
      <div class="chip">
        <button class="chip-label" onclick={() => (ui.tab = 'search')}>
          <Icon name="search" size={16} />
          <span>{filterLabel()}</span>
          <span class="muted">{count}</span>
        </button>
        <button class="chip-x" aria-label="Clear search" onclick={clearFilters}><Icon name="close" size={16} /></button>
      </div>
    {:else if !loading && count === 0 && !error}
      <div class="chip info">No photos with a location yet</div>
    {/if}
    {#if error}<div class="chip info err">{error}</div>{/if}
  </div>

  <button class="fab" aria-label="Show all photos" onclick={() => fitAll()} disabled={!bounds}>
    <Icon name="fit" size={20} />
  </button>

  {#if loading}<div class="loading" aria-label="Loading"></div>{/if}

  {#if sheet}
    <section
      class="sheet"
      class:expanded={sheet.expanded}
      class:dragging={!!sheetDrag}
      bind:this={sheetEl}
      style:height={sheetDrag ? `${sheetDrag.h}px` : null}
      style:transform={sheetDrag?.y ? `translate3d(0, ${sheetDrag.y}px, 0)` : null}
      aria-label="Photos at this place"
    >
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <header
        onpointerdown={onSheetPointerDown}
        onpointermove={onSheetPointerMove}
        onpointerup={onSheetPointerUp}
        onpointercancel={onSheetPointerUp}
        onlostpointercapture={onSheetPointerUp}
      >
        <button class="grab" aria-label={sheet.expanded ? 'Collapse' : 'Expand'} onclick={toggleSheetExpand}>
          <span></span>
        </button>
        <div class="title">
          <h2>{sheet.summary?.place || `${sheet.items.length} photos`}</h2>
          <p>
            {sheet.items.length} {sheet.items.length === 1 ? 'item' : 'items'}
            {#if sheet.summary?.from}· {formatRange(sheet.summary.from, sheet.summary.to)}{/if}
          </p>
        </div>
        {#if ext.canSelect?.(session.config) && !selection.active}
          <button class="pill" onclick={() => beginSelection(() => sheet.items)}>Select</button>
        {/if}
        <button class="round" aria-label="Zoom to these photos" onclick={zoomToSheet}><Icon name="pin" size={18} /></button>
        <button class="round" aria-label="Close" onclick={() => (sheet = null)}><Icon name="close" size={18} /></button>
      </header>
      <div class="sheet-body">
        {#key sheetKey}
          <PhotoGrid items={sheet.items} selectable={ext.canSelect?.(session.config)} onopen={(i) => openViewer(sheet.items, i, ui.filters.q)} />
        {/key}
      </div>
    </section>
  {/if}
</div>

<style>
  .wrap {
    position: absolute;
    inset: 0;
    overflow: hidden;
  }
  .map {
    position: absolute;
    inset: 0;
    /* Own stacking context: Leaflet's controls use z-index 1000, which would
       otherwise paint over the photo sheet (700) and our overlay buttons. */
    z-index: 0;
    background: var(--map-bg);
  }
  .top {
    position: absolute;
    top: max(12px, env(safe-area-inset-top));
    left: 12px;
    right: 64px;
    z-index: 500;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
    pointer-events: none;
  }
  .chip {
    pointer-events: auto;
    display: flex;
    align-items: center;
    max-width: 100%;
    background: var(--bar-bg);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border-radius: 999px;
    box-shadow: var(--shadow);
    font-size: 15px;
  }
  .chip.info {
    padding: 9px 14px;
    color: var(--text-secondary);
  }
  .chip.err {
    color: var(--danger);
  }
  .chip-label {
    display: flex;
    align-items: center;
    gap: 7px;
    padding: 9px 4px 9px 14px;
    min-width: 0;
  }
  .chip-label span:nth-child(2) {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 600;
  }
  .muted {
    color: var(--text-secondary);
    font-variant-numeric: tabular-nums;
  }
  .chip-x {
    padding: 9px 12px 9px 8px;
    color: var(--text-secondary);
  }
  .fab {
    position: absolute;
    right: 10px;
    bottom: 110px; /* above Leaflet's zoom buttons */
    z-index: 500;
    width: 44px;
    height: 44px;
    border-radius: 12px;
    display: grid;
    place-items: center;
    background: var(--bar-bg);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    box-shadow: var(--shadow);
    color: var(--accent);
  }
  .fab:disabled {
    opacity: 0.5;
  }
  @media (hover: none) {
    .fab {
      bottom: 28px; /* zoom buttons are hidden on touch devices */
    }
  }
  .loading {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 3px;
    z-index: 600;
    background: linear-gradient(90deg, transparent, var(--accent), transparent);
    background-size: 50% 100%;
    animation: slide 1s linear infinite;
  }
  @keyframes slide {
    from {
      background-position: -50% 0;
    }
    to {
      background-position: 150% 0;
    }
  }
  .sheet {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 56%;
    z-index: 700;
    display: flex;
    flex-direction: column;
    background: var(--bg);
    border-radius: 16px 16px 0 0;
    box-shadow: 0 -8px 30px rgba(0, 0, 0, 0.25);
    transition:
      height 0.25s cubic-bezier(0.2, 0.8, 0.2, 1),
      transform 0.25s cubic-bezier(0.2, 0.8, 0.2, 1);
    animation: up 0.25s ease;
  }
  .sheet.dragging {
    transition: none;
  }
  .sheet.expanded {
    height: calc(100% - max(12px, env(safe-area-inset-top)));
  }
  @keyframes up {
    from {
      transform: translateY(40%);
      opacity: 0;
    }
  }
  @media (min-width: 900px) {
    .sheet {
      left: auto;
      right: 12px;
      top: 12px;
      bottom: 12px;
      width: 420px;
      height: auto;
      border-radius: 16px;
    }
    .sheet.expanded {
      height: auto;
      width: min(760px, calc(100% - 24px));
    }
  }
  header {
    position: relative;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 18px 12px 10px 16px;
    touch-action: none;
    user-select: none;
    -webkit-user-select: none;
  }
  .grab {
    position: absolute;
    top: 0;
    left: 50%;
    transform: translateX(-50%);
    padding: 7px 24px;
  }
  .grab span {
    display: block;
    width: 38px;
    height: 5px;
    border-radius: 3px;
    background: var(--separator-strong);
  }
  .title {
    flex: 1;
    min-width: 0;
  }
  h2 {
    margin: 0;
    font-size: 19px;
    font-weight: 700;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .title p {
    margin: 2px 0 0;
    font-size: 13px;
    color: var(--text-secondary);
  }
  .pill {
    flex: none;
    height: 34px;
    padding: 0 12px;
    border-radius: 999px;
    background: var(--fill);
    color: var(--accent);
    font-size: 14px;
    font-weight: 600;
  }
  .round {
    flex: none;
    width: 34px;
    height: 34px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--fill);
    color: var(--text-secondary);
  }
  .sheet-body {
    flex: 1;
    overflow-y: auto;
    overscroll-behavior: contain;
    padding-bottom: 8px;
  }
</style>
