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
  let semanticBusy = $state(false);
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

  async function enableSemantic() {
    if (
      !status?.semantic?.installed &&
      !confirm(
        'Enable visual AI search?\n\n' +
          'This downloads the open-source EmbeddingGemma 2 model (~520 MB) from Hugging Face to your NAS so you can search photos by visual content (e.g. "sunset", "dog"). Everything runs locally on your NAS.'
      )
    ) {
      return;
    }
    semanticBusy = true;
    note = '';
    try {
      const sem = await api.enableSemantic();
      if (status) status = { ...status, semantic: sem };
      note = sem.installed ? 'Visual search enabled.' : 'Downloading visual search model…';
    } catch (e) {
      note = e.message;
    } finally {
      semanticBusy = false;
    }
  }

  async function disableSemantic() {
    semanticBusy = true;
    note = '';
    try {
      const sem = await api.disableSemantic();
      if (status) status = { ...status, semantic: sem };
      if (session.config) session.config.semantic_ready = false;
      note = 'Visual search disabled.';
    } catch (e) {
      note = e.message;
    } finally {
      semanticBusy = false;
    }
  }

  async function uninstallSemantic() {
    if (!confirm('Remove the downloaded visual search model (~520 MB) and its vectors from the NAS?')) return;
    semanticBusy = true;
    note = '';
    try {
      const sem = await api.uninstallSemantic();
      if (status) status = { ...status, semantic: sem };
      if (session.config) session.config.semantic_ready = false;
      note = 'Visual search model removed.';
    } catch (e) {
      note = e.message;
    } finally {
      semanticBusy = false;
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
  const mb = (bytes) => `${(bytes / 1e6).toFixed(0)} MB`;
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

    {#if sem && session.user.admin}
      <div class="semantic-box">
        <div class="semantic-head">
          <strong>Visual search (optional AI)</strong>
          <span>Search by photo contents (e.g. "sunset", "dog") locally on your NAS.</span>
        </div>
        {#if dl?.state === 'downloading'}
          <div class="progress-wrap" aria-label="Model download progress">
            <div class="progress-bar"><div class="progress-fill" style="width: {dlPct}%"></div></div>
            <span class="progress-text">
              {dl.total ? `${mb(dl.downloaded)} / ${mb(dl.total)} (${dlPct}%)` : mb(dl.downloaded)}{dl.file ? ` · ${dl.file}` : ''}
            </span>
          </div>
          <div class="semantic-actions">
            <button onclick={disableSemantic} disabled={semanticBusy}>Cancel download</button>
          </div>
        {:else}
          {#if dl?.state === 'error' && dl.error}
            <p class="warn-text">Download failed: {dl.error}</p>
          {/if}
          <div class="semantic-actions">
            {#if !sem.enabled || !sem.installed}
              <button class="primary" onclick={enableSemantic} disabled={semanticBusy}>
                {sem.installed ? 'Enable visual search' : dl?.state === 'error' ? 'Retry download (~520 MB)' : 'Install & enable (~520 MB)'}
              </button>
            {:else}
              <button onclick={disableSemantic} disabled={semanticBusy}>Disable</button>
            {/if}
            {#if sem.can_uninstall}
              <button class="danger" onclick={uninstallSemantic} disabled={semanticBusy}>Remove model</button>
            {/if}
          </div>
        {/if}
      </div>
    {/if}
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
  .semantic-box {
    margin-top: 12px;
    padding: 10px 12px;
    border-radius: 12px;
    background: var(--fill);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .semantic-head {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .semantic-head strong {
    font-size: 13px;
  }
  .semantic-head span {
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.35;
  }
  .progress-wrap {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .progress-bar {
    height: 6px;
    border-radius: 999px;
    background: var(--separator);
    overflow: hidden;
  }
  .progress-fill {
    height: 100%;
    background: var(--accent);
    transition: width 0.25s ease;
  }
  .progress-text {
    font-size: 12px;
    color: var(--text-secondary);
    font-variant-numeric: tabular-nums;
  }
  .warn-text {
    margin: 0;
    font-size: 12px;
    color: var(--danger);
  }
  .semantic-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .semantic-actions button {
    padding: 7px 11px;
    border-radius: 9px;
    background: var(--bg-elevated);
    color: var(--accent);
    font-size: 13px;
    font-weight: 500;
  }
  .semantic-actions .primary {
    background: var(--accent);
    color: #fff;
  }
  .semantic-actions .danger {
    color: var(--danger);
  }
  .semantic-actions button:disabled {
    opacity: 0.6;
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
