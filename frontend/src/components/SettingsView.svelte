<script>
  import { untrack } from 'svelte';
  import { ext } from '@ext';
  import { api } from '../lib/api.js';
  import { session } from '../lib/state.svelte.js';
  import { appUpdate, applyUpdate, checkForUpdate } from '../lib/updater.svelte.js';
  import Icon from './Icon.svelte';

  let { active } = $props();
  let status = $state(null);
  let busy = $state(false);
  let note = $state('');
  let accountBusy = $state(false);
  let libNote = $state('');

  async function refresh() {
    try {
      status = await api.status();
      if (session.config && status?.semantic) session.config.semantic_ready = Boolean(status.semantic.ready);
    } catch {
      /* ignore */
    }
  }

  // Poll only while the page is on screen (scan, download and indexing progress).
  $effect(() => {
    if (!active) return;
    untrack(() => checkForUpdate());
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  });

  async function rescan() {
    accountBusy = true;
    try {
      await api.rescan();
      libNote = 'Rescan started.';
      setTimeout(refresh, 1000);
    } catch (e) {
      libNote = e.message;
    } finally {
      accountBusy = false;
    }
  }

  async function logout() {
    accountBusy = true;
    libNote = '';
    try {
      await api.logout();
    } catch (e) {
      if (e?.status !== 401) {
        libNote = e?.message || 'Sign-out failed. Please try again.';
        accountBusy = false;
        return;
      }
    }
    try {
      for (const key of await caches.keys()) await caches.delete(key);
    } catch {
      /* no Cache API */
    }
    try {
      localStorage.removeItem('pa.recent');
      localStorage.removeItem('pa.mapView');
      localStorage.removeItem('pa.sort');
      localStorage.removeItem('pa.liveLoop');
    } catch {
      /* storage unavailable */
    }
    session.user = null;
    location.hash = '#/map';
  }

  const lastScan = $derived(status?.last_scan ? new Date(status.last_scan * 1000).toLocaleString() : 'never');

  async function run(fn, done) {
    busy = true;
    note = '';
    try {
      const sem = await fn();
      if (status) status = { ...status, semantic: sem };
      if (!sem.ready && session.config) session.config.semantic_ready = false;
      note = done(sem);
    } catch (e) {
      note = e.message;
    } finally {
      busy = false;
    }
  }

  function enable() {
    if (
      !sem?.installed &&
      !confirm(
        'Turn on visual search?\n\nThis downloads about 520 MB to your NAS. Your photos never leave it.'
      )
    ) {
      return;
    }
    run(api.enableSemantic, () => '');
  }

  const disable = () => run(api.disableSemantic, () => '');
  const toggleSemantic = () => (sem.enabled ? disable() : enable());

  let ocrBusy = $state(false);
  async function toggleOcr() {
    ocrBusy = true;
    note = '';
    try {
      await (status.ocr_enabled ? api.disableOcr() : api.enableOcr());
      await refresh();
    } catch (e) {
      note = e.message;
    } finally {
      ocrBusy = false;
    }
  }

  // One decimal: on a NAS 1% of a big library can take hours.
  const pct1 = (a, b) => (b ? Math.floor((a / b) * 1000) / 10 : 100);
  const mb = (bytes) => `${(bytes / 1e6).toFixed(0)} MB`;
  // Both features word their progress the same way; the switch says whether they are on.
  const progress = (running, done, all, pending) =>
    pending ? `${running ? 'Working' : 'Waiting'} · ${pct1(done, all)}%` : 'Up to date';
  const sem = $derived(status?.semantic || null);
  const dl = $derived(sem?.download || null);
  const downloading = $derived(dl?.state === 'downloading');
  const dlPct = $derived(dl?.total ? Math.min(100, Math.round((dl.downloaded / dl.total) * 100)) : 0);
  const total = $derived(sem ? sem.done + sem.pending + sem.failed : 0);
  const statusText = $derived.by(() => {
    if (!sem) return '';
    if (downloading) return `Downloading · ${dlPct}%`;
    if (!sem.installed) return dl?.state === 'error' ? 'Download failed' : 'Not downloaded';
    return progress(sem.running, sem.done, total, sem.pending);
  });

  const ocrTotal = $derived(status ? status.ocr_done + status.ocr_pending + status.ocr_failed : 0);
  const ocrDone = $derived(status ? status.ocr_done + status.ocr_failed : 0);
  const ocrText = $derived(status ? progress(status.ocr_running, ocrDone, ocrTotal, status.ocr_pending) : '');
</script>

<div class="page">
  <header class="head">
    <h1>Settings</h1>
  </header>

  <h2>Account</h2>
  <section class="group">
    <div class="row">
      <span>{session.user.username}</span>
      <span class="muted">{session.user.spaces.map((s) => s.label).join(' · ')}</span>
    </div>
    <div class="actions">
      {#if ext.StatusActions}<ext.StatusActions />{/if}
      <button class="danger" onclick={logout} disabled={accountBusy}><Icon name="logout" size={18} /> Sign out</button>
    </div>
  </section>

  <h2>Library</h2>
  <section class="group">
    {#if !status}
      <p class="row muted">Loading…</p>
    {:else}
      <div class="row"><span>Photos</span><b>{status.images.toLocaleString()}</b></div>
      <div class="row"><span>Videos</span><b>{status.videos.toLocaleString()}</b></div>
      <div class="row"><span>With location</span><b>{status.with_location.toLocaleString()}</b></div>
      <div class="row"><span>Last scan</span><b>{status.scan.running ? 'Scanning now…' : lastScan}</b></div>
      {#if !status.geocoder}<div class="row"><span>Place names</span><b class="warn">Not installed</b></div>{/if}
      {#if session.user.admin}
        <div class="actions">
          <button onclick={rescan} disabled={accountBusy}><Icon name="refresh" size={18} /> Rescan library</button>
        </div>
      {/if}
    {/if}
  </section>
  {#if libNote}<p class="foot">{libNote}</p>{/if}

  {#if session.user.admin}
    <h2>Visual search</h2>
    <section class="group">
      <p class="desc">Find photos by what’s in them, like “donkey” or “sunset”.</p>
      {#if !sem}
        <p class="row muted">Loading…</p>
      {:else}
        <div class="row">
          <span>Visual search</span>
          <button
            class="switch"
            role="switch"
            aria-checked={sem.enabled}
            aria-label="Visual search"
            onclick={toggleSemantic}
            disabled={busy}
          ><span></span></button>
        </div>
        {#if sem.enabled}
          <div class="row">
            <span>Status</span>
            <b class:warn={dl?.state === 'error'}>{statusText}</b>
          </div>
        {/if}
        {#if downloading}
          <div class="row col" aria-label="Download progress">
            <div class="bar"><div class="fill" style="width: {dlPct}%"></div></div>
            <span class="muted small">
              {dl.total ? `${mb(dl.downloaded)} of ${mb(dl.total)}` : mb(dl.downloaded)}
            </span>
          </div>
        {:else if sem.enabled && sem.installed}
          <div class="row col">
            <div class="bar"><div class="fill" style="width: {pct1(sem.done, total)}%"></div></div>
            <span class="muted small">
              {sem.done.toLocaleString()} of {total.toLocaleString()} photos ready{sem.failed ? ` · ${sem.failed.toLocaleString()} skipped` : ''}
            </span>
          </div>
        {/if}
        {#if sem.enabled && dl?.state === 'error'}
          {#if dl.error}<p class="row warn small">Download failed: {dl.error}</p>{/if}
          <div class="actions">
            <button class="primary" onclick={enable} disabled={busy}>Try again</button>
          </div>
        {/if}
      {/if}
    </section>
    <p class="foot">
      {sem && !sem.installed && !downloading ? 'Turning it on downloads about 520 MB to your NAS. ' : ''}This runs slowly in
      the background, so a big library can take days. Photos show up in search as they’re ready.
    </p>
    {#if note}<p class="foot">{note}</p>{/if}
  {/if}

  <h2>Text recognition</h2>
  <section class="group">
    <p class="desc">Finds text in photos, like signs, menus and documents.</p>
    {#if !status}
      <p class="row muted">Loading…</p>
    {:else}
      {#if session.user.admin}
        <div class="row">
          <span>Text recognition</span>
          <button
            class="switch"
            role="switch"
            aria-checked={status.ocr_enabled}
            aria-label="Text recognition"
            onclick={toggleOcr}
            disabled={ocrBusy}
          ><span></span></button>
        </div>
      {/if}
      {#if status.ocr_enabled || !session.user.admin}
        <div class="row">
          <span>Status</span>
          <b>{status.ocr_enabled ? ocrText : 'Off'}</b>
        </div>
      {/if}
      {#if status.ocr_enabled}
        <div class="row col">
          <div class="bar"><div class="fill" style="width: {pct1(ocrDone, ocrTotal)}%"></div></div>
          <span class="muted small">
            {ocrDone.toLocaleString()} of {ocrTotal.toLocaleString()} photos done · {status.with_text.toLocaleString()} with text
          </span>
        </div>
      {/if}
    {/if}
  </section>
  {#if status && !status.ocr_enabled && status.with_text}
    <p class="foot">Text found so far stays searchable.</p>
  {/if}

  <h2>App</h2>
  <section class="group">
    <div class="row">
      <span>Version</span>
      <b>{status?.version ?? '…'}</b>
    </div>
    {#if appUpdate.available}
      <div class="actions">
        <button class="primary" onclick={() => applyUpdate()} disabled={appUpdate.applying}>
          <Icon name="refresh" size={18} />
          {appUpdate.applying ? 'Updating…' : 'Update app'}
        </button>
      </div>
    {/if}
  </section>
  <p class="foot"><a href="/THIRD_PARTY_NOTICES.txt" target="_blank" rel="noopener">Licenses</a></p>
</div>

<style>
  .page {
    padding-top: env(safe-area-inset-top);
    padding-bottom: 24px;
    max-width: 720px;
  }
  .head {
    padding: 14px 16px 6px;
  }
  h1 {
    margin: 0;
    font-size: 32px;
    font-weight: 800;
    letter-spacing: -0.02em;
  }
  h2 {
    margin: 22px 32px 8px;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--text-secondary);
  }
  .group {
    margin: 0 16px;
    border-radius: 14px;
    background: var(--bg-elevated);
    box-shadow: var(--shadow);
    overflow: hidden;
  }
  .desc {
    margin: 0;
    padding: 12px 16px;
    font-size: 14px;
    line-height: 1.4;
    color: var(--text-secondary);
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin: 0;
    padding: 11px 16px;
    border-top: 0.5px solid var(--separator);
  }
  .row.col {
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
  }
  .row b {
    font-weight: 600;
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  .bar {
    height: 6px;
    border-radius: 999px;
    background: var(--separator);
    overflow: hidden;
  }
  .fill {
    height: 100%;
    background: var(--accent);
    transition: width 0.25s ease;
  }
  .muted {
    color: var(--text-secondary);
  }
  .small {
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }
  .warn {
    color: var(--danger);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding: 12px 16px 14px;
    border-top: 0.5px solid var(--separator);
  }
  .actions button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 14px;
    border-radius: 10px;
    background: var(--fill);
    color: var(--accent);
    font-weight: 500;
  }
  .actions .primary {
    background: var(--accent);
    color: #fff;
  }
  .actions .danger {
    color: var(--danger);
  }
  .actions button:disabled {
    opacity: 0.6;
  }
  .switch {
    position: relative;
    flex: none;
    width: 51px;
    height: 31px;
    padding: 0;
    border-radius: 999px;
    background: rgba(120, 120, 128, 0.32);
    transition: background 0.2s ease;
  }
  .switch[aria-checked='true'] {
    background: #34c759;
  }
  .switch span {
    position: absolute;
    top: 2px;
    left: 2px;
    width: 27px;
    height: 27px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.25);
    transition: transform 0.2s ease;
  }
  .switch[aria-checked='true'] span {
    transform: translateX(20px);
  }
  .switch:disabled {
    opacity: 0.6;
  }
  .foot {
    margin: 8px 32px 0;
    font-size: 13px;
    line-height: 1.4;
    color: var(--text-secondary);
  }
  .foot a {
    color: inherit;
  }
</style>
