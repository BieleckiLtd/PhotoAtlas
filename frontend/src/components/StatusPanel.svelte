<script>
  import { onMount } from 'svelte';
  import { ext } from '@ext';
  import { api } from '../lib/api.js';
  import { session } from '../lib/state.svelte.js';
  import { appUpdate, applyUpdate, checkForUpdate } from '../lib/updater.svelte.js';
  import Icon from './Icon.svelte';

  let { onclose, onrefresh } = $props();
  let status = $state(null);
  let busy = $state(false);
  let note = $state('');
  let timer;

  async function refresh() {
    try {
      status = await api.status();
      if (session.config && status?.semantic) {
        session.config.semantic_ready = Boolean(status.semantic.ready);
      }
    } catch {
      /* ignore */
    }
  }

  onMount(() => {
    refresh();
    checkForUpdate();
    timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  });

  async function rescan() {
    busy = true;
    try {
      await api.rescan();
      note = 'Rescan started.';
      setTimeout(refresh, 1000);
    } catch (e) {
      note = e.message;
    } finally {
      busy = false;
    }
  }

  async function logout() {
    busy = true;
    note = '';
    try {
      await api.logout();
    } catch (e) {
      if (e?.status !== 401) {
        note = e?.message || 'Sign-out failed. Please try again.';
        busy = false;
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
    } catch {
      /* storage unavailable */
    }
    session.user = null;
    location.hash = '#/map';
  }

  const pct = (a, b) => (b ? Math.round((a / b) * 100) : 100);
  const lastScan = $derived(status?.last_scan ? new Date(status.last_scan * 1000).toLocaleString() : 'never');
  const sem = $derived(status?.semantic || null);
  const dl = $derived(sem?.download || null);
  const dlPct = $derived(dl?.total ? Math.min(100, Math.round((dl.downloaded / dl.total) * 100)) : 0);
</script>

<div class="panel" role="dialog" aria-label="Account and index status">
  <div class="row user">
    <div>
      <strong>{session.user.username}</strong>
      <span>{session.user.spaces.map((s) => s.label).join(' · ')}</span>
    </div>
    <button class="icon" aria-label="Close" onclick={onclose}><Icon name="close" size={18} /></button>
  </div>
  {#if status}
    <dl>
      <div><dt>Photos</dt><dd>{status.images.toLocaleString()}</dd></div>
      <div><dt>Videos</dt><dd>{status.videos.toLocaleString()}</dd></div>
      <div><dt>With location</dt><dd>{status.with_location.toLocaleString()}</dd></div>
      <div>
        <dt>Text recognition</dt>
        <dd>
          {#if !status.ocr_enabled}off
          {:else}{pct(status.ocr_done, status.ocr_done + status.ocr_pending)}%{status.ocr_running ? ' · running' : ''}
          {/if}
        </dd>
      </div>
      <div><dt>Photos with text</dt><dd>{status.with_text.toLocaleString()}</dd></div>
      <div><dt>Last scan</dt><dd>{status.scan.running ? 'scanning now…' : lastScan}</dd></div>
      {#if sem}
        <div>
          <dt>Visual search (AI)</dt>
          <dd>
            {#if dl?.state === 'downloading'}
              downloading {dlPct}%
            {:else if !sem.enabled}
              {sem.installed ? 'off (installed)' : 'off (optional)'}
            {:else if !sem.installed}
              {dl?.state === 'error' ? 'download failed' : 'not installed'}
            {:else}
              {pct(sem.done, sem.done + sem.pending)}%{sem.running ? ' · indexing' : ''}
            {/if}
          </dd>
        </div>
      {/if}
      {#if !status.geocoder}<div><dt>Place names</dt><dd class="warn">not installed</dd></div>{/if}
    </dl>
  {/if}
  <div class="actions">
    {#if appUpdate.available}
      <button class="primary" onclick={() => applyUpdate()} disabled={appUpdate.applying}>
        <Icon name="refresh" size={18} />
        {appUpdate.applying ? 'Updating…' : 'Update app'}
      </button>
    {/if}
    <button onclick={onrefresh}><Icon name="refresh" size={18} /> Reload</button>
    {#if ext.StatusActions}
      <ext.StatusActions />
    {/if}
    {#if session.user.admin}
      <button onclick={rescan} disabled={busy}><Icon name="search" size={18} /> Rescan library</button>
    {/if}
    <button class="danger" onclick={logout} disabled={busy}><Icon name="logout" size={18} /> Sign out</button>
  </div>
  {#if note}<p class="note">{note}</p>{/if}
  {#if status}
    <p class="ver">
      PhotoAtlas {status.version}{#if appUpdate.available && appUpdate.version && appUpdate.version !== status.version} · {appUpdate.version} available{/if} · <a href="/THIRD_PARTY_NOTICES.txt" target="_blank" rel="noopener">Licenses</a>
    </p>
  {/if}
</div>

<style>
  .panel {
    margin: 6px 16px 10px;
    padding: 14px 16px;
    border-radius: 14px;
    background: var(--bg-elevated);
    box-shadow: var(--shadow);
  }
  .row {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
  }
  .user div {
    display: flex;
    flex-direction: column;
  }
  .user span {
    color: var(--text-secondary);
    font-size: 13px;
  }
  .icon {
    color: var(--text-secondary);
  }
  dl {
    margin: 12px 0 4px;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px 16px;
  }
  dl div {
    display: flex;
    flex-direction: column;
  }
  dt {
    font-size: 12px;
    color: var(--text-secondary);
  }
  dd {
    margin: 0;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .warn {
    color: var(--warning);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 12px;
  }
  .actions button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 12px;
    border-radius: 10px;
    background: var(--fill);
    color: var(--accent);
    font-weight: 500;
  }
  .actions .primary {
    background: var(--accent);
    color: #fff;
  }
  .actions .primary:disabled {
    opacity: 0.65;
  }
  .actions .danger {
    color: var(--danger);
  }
  .note,
  .ver {
    margin: 8px 0 0;
    font-size: 12px;
    color: var(--text-secondary);
  }
</style>
