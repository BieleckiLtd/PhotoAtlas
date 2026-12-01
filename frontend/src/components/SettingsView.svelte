<script>
  import { untrack } from 'svelte';
  import { ext } from '@ext';
  import { api } from '../lib/api.js';
  import { accessHelp } from '../lib/access.js';
  import { ask } from '../lib/dialog.svelte.js';
  import { markSsoTried } from '../lib/dsm-sso.js';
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
    markSsoTried(); // show the sign-in form after signing out, not an instant DSM sign-in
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

  async function enable() {
    const ok =
      sem?.installed ||
      (await ask({
        title: 'Turn on visual search?',
        points: [
          { icon: 'download', text: 'Downloads an AI model (about 520 MB) to your NAS, once.' },
          { icon: 'lock', text: 'Runs on your NAS. Your photos never leave it.' },
          {
            icon: 'refresh',
            text: 'Your NAS then goes through every photo in the background. A large library can take days; photos become searchable as they’re done.',
          },
        ],
        cancel: 'Not now',
        confirm: 'Turn on',
      }));
    if (ok) run(api.enableSemantic, () => '');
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

  // One decimal: for a big library 1% can take hours.
  const pct1 = (a, b) => (b ? Math.floor((a / b) * 1000) / 10 : 100);
  const mb = (bytes) => `${(bytes / 1e6).toFixed(0)} MB`;
  const n = (x) => x.toLocaleString();
  const sem = $derived(status?.semantic || null);
  const dl = $derived(sem?.download || null);
  const downloading = $derived(dl?.state === 'downloading');

  // Search features: a switch each, photos done / all photos, and a bar while there is work to do.
  function counts(on, done, all, pending) {
    return all ? { line: `${n(done)}/${n(all)}`, bar: on && pending ? pct1(done, all) : null } : {};
  }
  const features = $derived.by(() => {
    if (!status) return [];
    const ocrAll = status.ocr_done + status.ocr_pending + status.ocr_failed;
    const ocrDone = status.ocr_done + status.ocr_failed;
    const list = [
      {
        key: 'ocr',
        title: 'Text recognition',
        desc: 'Find photos by the words in them, like signs, menus or documents.',
        on: status.ocr_enabled,
        busy: ocrBusy,
        toggle: toggleOcr,
        ...counts(status.ocr_enabled, ocrDone, ocrAll, status.ocr_pending),
      },
    ];
    if (sem) {
      const semAll = sem.done + sem.pending + sem.failed;
      let extra = {};
      if (downloading) {
        const p = dl.total ? Math.min(100, Math.round((dl.downloaded / dl.total) * 100)) : 0;
        extra = { line: `Downloading · ${p}%${dl.total ? ` · ${mb(dl.downloaded)} of ${mb(dl.total)}` : ''}`, bar: p };
      } else if (sem.enabled && !sem.installed && dl?.state === 'error') {
        extra = { line: 'Download failed', warn: true, retry: true };
      } else if (sem.enabled || sem.done) {
        extra = counts(sem.enabled && sem.installed, sem.done, semAll, sem.pending);
      }
      list.push({
        key: 'sem',
        title: 'Visual search',
        desc: 'Find photos by what’s in them, like “donkey” or “sunset”.',
        on: sem.enabled,
        busy,
        toggle: toggleSemantic,
        ...extra,
      });
    }
    return list;
  });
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
      {#each status.unreadable || [] as u (u.path)}
        <div class="row notice">
          <b class="warn">Can’t read {u.path}</b>
          <span class="fdesc">{accessHelp(u, session.user.admin)}</span>
        </div>
      {/each}
      {#if session.user.admin}
        <div class="actions">
          <button onclick={rescan} disabled={accountBusy}><Icon name="refresh" size={18} /> Rescan library</button>
        </div>
      {/if}
    {/if}
  </section>
  {#if libNote}<p class="foot">{libNote}</p>{/if}

  <h2>Search</h2>
  <section class="group">
    {#if !status}
      <p class="row muted">Loading…</p>
    {:else}
      {#each features as f (f.key)}
        <div class="feature">
          <div class="ftext">
            <span>{f.title}</span>
            <span class="fdesc">{f.desc}</span>
            {#if f.line}<span class="fline" class:warn={f.warn}>{f.line}</span>{/if}
            {#if f.bar != null}<div class="bar"><div class="fill" style="width: {f.bar}%"></div></div>{/if}
            {#if f.retry && session.user.admin}<button class="link" onclick={enable} disabled={busy}>Try again</button>{/if}
          </div>
          {#if session.user.admin}
            <button class="switch" role="switch" aria-checked={f.on} aria-label={f.title} onclick={f.toggle} disabled={f.busy}
              ><span></span></button
            >
          {:else}
            <span class="muted">{f.on ? 'On' : 'Off'}</span>
          {/if}
        </div>
      {/each}
    {/if}
  </section>
  <p class="foot">
    Going through a large library for the first time can take a long time, even days. Photos become searchable as
    they’re done.{status && !status.ocr_enabled && status.with_text ? ' Text found so far stays searchable.' : ''}
  </p>
  {#if note}<p class="foot warn">{note}</p>{/if}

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
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin: 0;
    padding: 11px 16px;
    border-top: 0.5px solid var(--separator);
  }
  .row.notice {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
  }
  .row.notice b {
    word-break: break-all;
  }
  .feature {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 11px 16px;
  }
  .feature + .feature {
    border-top: 0.5px solid var(--separator);
  }
  .ftext {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .fdesc,
  .fline {
    font-size: 13px;
    line-height: 1.35;
    color: var(--text-secondary);
  }
  .fline {
    margin-top: 2px;
    font-variant-numeric: tabular-nums;
  }
  .ftext .bar {
    margin-top: 4px;
  }
  .link {
    align-self: flex-start;
    padding: 0;
    margin-top: 2px;
    background: none;
    color: var(--accent);
    font-size: 13px;
    font-weight: 500;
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
