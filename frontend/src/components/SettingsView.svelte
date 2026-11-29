<script>
  import { api } from '../lib/api.js';
  import { session, ui } from '../lib/state.svelte.js';
  import Icon from './Icon.svelte';

  let { active } = $props();
  let status = $state(null);
  let busy = $state(false);
  let note = $state('');

  async function refresh() {
    try {
      status = await api.status();
      if (session.config && status?.semantic) session.config.semantic_ready = Boolean(status.semantic.ready);
    } catch {
      /* ignore */
    }
  }

  // Poll only while the page is on screen (download and indexing progress).
  $effect(() => {
    if (!active || !session.user?.admin) return;
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  });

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
        'Enable visual AI search?\n\n' +
          'This downloads the open-source EmbeddingGemma 2 model (~520 MB) from Hugging Face to your NAS so you can search photos by visual content (e.g. "sunset", "dog"). Everything runs locally on your NAS.'
      )
    ) {
      return;
    }
    run(api.enableSemantic, (s) => (s.installed ? 'Visual search enabled.' : 'Downloading visual search model…'));
  }

  const disable = () => run(api.disableSemantic, () => 'Visual search disabled.');

  function uninstall() {
    if (!confirm('Remove the downloaded visual search model (~520 MB) and its vectors from the NAS?')) return;
    run(api.uninstallSemantic, () => 'Visual search model removed.');
  }

  const pct = (a, b) => (b ? Math.round((a / b) * 100) : 100);
  const mb = (bytes) => `${(bytes / 1e6).toFixed(0)} MB`;
  const sem = $derived(status?.semantic || null);
  const dl = $derived(sem?.download || null);
  const downloading = $derived(dl?.state === 'downloading');
  const dlPct = $derived(dl?.total ? Math.min(100, Math.round((dl.downloaded / dl.total) * 100)) : 0);
  const total = $derived(sem ? sem.done + sem.pending + sem.failed : 0);
  const statusText = $derived.by(() => {
    if (!sem) return '';
    if (downloading) return `Downloading model · ${dlPct}%`;
    if (!sem.enabled) return sem.installed ? 'Off (model installed)' : 'Off';
    if (!sem.installed) return dl?.state === 'error' ? 'Model download failed' : 'Model not installed';
    if (sem.pending) return `Indexing · ${pct(sem.done, total)}%${sem.running ? '' : ' (waiting)'}`;
    return 'On';
  });
</script>

<div class="page">
  <header class="head">
    <button class="back" onclick={() => (ui.tab = 'library')}><Icon name="left" size={20} stroke={2.4} /> Library</button>
    <h1>Settings</h1>
  </header>

  {#if !session.user.admin}
    <p class="empty">Only administrators can change settings.</p>
  {:else}
    <h2>Visual search (AI)</h2>
    <section class="group">
      <p class="desc">
        Find photos by what is in them — “donkey”, “osioł”, “sunset” — not only by places, dates and text. The
        open-source EmbeddingGemma 2 model runs entirely on your NAS.
      </p>
      {#if !sem}
        <p class="row muted">Loading…</p>
      {:else}
        <div class="row">
          <span>Status</span>
          <b class:warn={dl?.state === 'error'}>{statusText}</b>
        </div>
        {#if downloading}
          <div class="row col" aria-label="Model download progress">
            <div class="bar"><div class="fill" style="width: {dlPct}%"></div></div>
            <span class="muted small">
              {dl.total ? `${mb(dl.downloaded)} / ${mb(dl.total)}` : mb(dl.downloaded)}{dl.file ? ` · ${dl.file}` : ''}
            </span>
          </div>
        {:else if sem.enabled && sem.installed}
          <div class="row col">
            <div class="bar"><div class="fill" style="width: {pct(sem.done, total)}%"></div></div>
            <span class="muted small">
              {sem.done.toLocaleString()} of {total.toLocaleString()} photos indexed{sem.failed ? ` · ${sem.failed.toLocaleString()} failed` : ''}
            </span>
          </div>
        {/if}
        {#if dl?.state === 'error' && dl.error}
          <p class="row warn small">Download failed: {dl.error}</p>
        {/if}
        <div class="actions">
          {#if downloading}
            <button onclick={disable} disabled={busy}>Cancel download</button>
          {:else if !sem.enabled || !sem.installed}
            <button class="primary" onclick={enable} disabled={busy}>
              {sem.installed ? 'Enable visual search' : dl?.state === 'error' ? 'Retry download (~520 MB)' : 'Install & enable (~520 MB)'}
            </button>
          {:else}
            <button onclick={disable} disabled={busy}>Disable</button>
          {/if}
          {#if sem.can_uninstall && !downloading}
            <button class="danger" onclick={uninstall} disabled={busy}>Remove model</button>
          {/if}
        </div>
      {/if}
    </section>
    <p class="foot">
      Photos are indexed in the background at low priority, so a large library can take a long time on a NAS. Photos
      appear in search results as soon as they are indexed.
    </p>
    {#if note}<p class="foot">{note}</p>{/if}
  {/if}
</div>

<style>
  .page {
    padding-top: env(safe-area-inset-top);
    padding-bottom: 24px;
    max-width: 720px;
  }
  .head {
    padding: 8px 16px 6px;
  }
  .back {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    margin-left: -6px;
    padding: 6px 6px 6px 0;
    color: var(--accent);
    font-size: 16px;
  }
  h1 {
    margin: 4px 0 0;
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
  .foot {
    margin: 8px 32px 0;
    font-size: 13px;
    line-height: 1.4;
    color: var(--text-secondary);
  }
  .empty {
    padding: 32px 24px;
    text-align: center;
    color: var(--text-secondary);
  }
</style>
