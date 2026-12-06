<script>
  import { onMount, untrack } from 'svelte';
  import { ext } from '@ext';
  import { api, setUnauthorizedHandler } from './lib/api.js';
  import { clearSsoTried } from './lib/dsm-sso.js';
  import { session, ui, selection, initRouter, openPhoto, endSelection } from './lib/state.svelte.js';
  import { observeServerConfig } from './lib/updater.svelte.js';
  import Login from './components/Login.svelte';
  import MapView from './components/MapView.svelte';
  import LibraryView from './components/LibraryView.svelte';
  import SearchView from './components/SearchView.svelte';
  import SettingsView from './components/SettingsView.svelte';
  import Viewer from './components/Viewer.svelte';
  import TabBar from './components/TabBar.svelte';
  import UpdateBanner from './components/UpdateBanner.svelte';
  import ConfirmDialog from './components/ConfirmDialog.svelte';

  let visited = $state({ map: false, library: false, search: false, settings: false });

  $effect(() => {
    visited[ui.tab] = true;
  });

  // Selecting belongs to one grid: switching tabs ends it.
  $effect(() => {
    ui.tab;
    untrack(endSelection);
  });

  // A #/photo/<id> link opens that photo once we know who is signed in.
  $effect(() => {
    const id = ui.pendingPhoto;
    if (id && session.user) {
      ui.pendingPhoto = null;
      untrack(() => openPhoto(id));
    }
  });

  setUnauthorizedHandler(() => {
    session.user = null;
  });

  onMount(async () => {
    initRouter();
    try {
      session.config = await api.config();
      observeServerConfig(session.config);
    } catch {
      session.config = null;
    }
    try {
      session.user = await api.me();
      clearSsoTried(); // signed in: a later sign-out/expiry may try DSM sign-in again
    } catch {
      session.user = null;
    }
    session.ready = true;
  });
</script>

{#if !session.ready}
  <div class="splash" aria-busy="true"></div>
{:else if !session.user}
  <Login />
{:else}
  <main class="shell">
    <section class="view" class:inactive={ui.tab !== 'map'} aria-hidden={ui.tab !== 'map'}>
      <MapView active={ui.tab === 'map'} />
    </section>
    <section class="view scroll" class:inactive={ui.tab !== 'library'} aria-hidden={ui.tab !== 'library'}>
      {#if visited.library}<LibraryView />{/if}
    </section>
    <section class="view scroll" class:inactive={ui.tab !== 'search'} aria-hidden={ui.tab !== 'search'}>
      {#if visited.search}<SearchView active={ui.tab === 'search'} />{/if}
    </section>
    <section class="view scroll" class:inactive={ui.tab !== 'settings'} aria-hidden={ui.tab !== 'settings'}>
      {#if visited.settings}<SettingsView active={ui.tab === 'settings'} />{/if}
    </section>
  </main>
  {#if selection.active && ext.SelectionBar}
    <ext.SelectionBar />
  {:else}
    <TabBar />
  {/if}
  {#if ui.viewer}
    {#key ui.viewer.items}<Viewer />{/key}
  {/if}
  {#if ext.Overlays}
    <ext.Overlays />
  {/if}
{/if}
{#if !ui.viewer}<UpdateBanner hasTabBar={Boolean(session.ready && session.user)} />{/if}
{#if ui.notice}<div class="notice" role="status">{ui.notice}</div>{/if}
<ConfirmDialog />

<style>
  .splash {
    position: fixed;
    inset: 0;
    background: var(--bg);
  }
  .shell {
    position: fixed;
    inset: 0;
    bottom: calc(var(--tabbar-h) + env(safe-area-inset-bottom));
  }
  :global(html.kb) .shell {
    bottom: 0;
  }
  .view {
    position: absolute;
    inset: 0;
  }
  .view.scroll {
    overflow-y: auto;
    -webkit-overflow-scrolling: touch;
    overscroll-behavior: contain;
  }
  .view.inactive {
    visibility: hidden;
    pointer-events: none;
  }
  .notice {
    position: fixed;
    left: 50%;
    bottom: calc(var(--tabbar-h) + env(safe-area-inset-bottom) + 14px);
    transform: translateX(-50%);
    z-index: 3000;
    max-width: calc(100vw - 32px);
    padding: 10px 16px;
    border-radius: 999px;
    background: rgba(30, 30, 32, 0.92);
    color: #fff;
    font-size: 14px;
    font-weight: 500;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25);
    pointer-events: none;
    animation: pop 0.18s ease;
  }
  @keyframes pop {
    from {
      opacity: 0;
      transform: translate(-50%, 8px);
    }
  }
</style>
