<script>
  import { session, ui } from '../lib/state.svelte.js';
  import Icon from './Icon.svelte';

  const tabs = $derived([
    { id: 'library', label: 'Library', icon: 'photos' },
    { id: 'map', label: 'Places', icon: 'map' },
    { id: 'search', label: 'Search', icon: 'search' },
    ...(session.user?.admin ? [{ id: 'settings', label: 'Settings', icon: 'settings' }] : []),
  ]);
</script>

<nav class="tabbar" aria-label="Sections">
  {#each tabs as t (t.id)}
    <button
      class:active={ui.tab === t.id}
      aria-current={ui.tab === t.id ? 'page' : undefined}
      onclick={() => (ui.tab = t.id)}
    >
      <Icon name={t.icon} size={24} />
      <span>{t.label}</span>
    </button>
  {/each}
</nav>

<style>
  .tabbar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    height: calc(var(--tabbar-h) + env(safe-area-inset-bottom));
    padding: 0 max(12px, env(safe-area-inset-left)) env(safe-area-inset-bottom) max(12px, env(safe-area-inset-right));
    display: flex;
    justify-content: center;
    gap: 8px;
    background: var(--bar-bg);
    backdrop-filter: saturate(180%) blur(20px);
    -webkit-backdrop-filter: saturate(180%) blur(20px);
    border-top: 0.5px solid var(--separator);
    z-index: 900;
  }
  /* Like a native tab bar, it stays behind the on-screen keyboard. */
  :global(html.kb) .tabbar {
    display: none;
  }
  button {
    flex: 0 1 120px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 2px;
    color: var(--text-secondary);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.01em;
  }
  button.active {
    color: var(--accent);
  }
</style>
