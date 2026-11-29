<script>
  import { appUpdate, applyUpdate, dismissUpdate } from '../lib/updater.svelte.js';
  import Icon from './Icon.svelte';

  let { hasTabBar = false } = $props();
</script>

{#if appUpdate.available && !appUpdate.dismissed}
  <div class="update-banner" class:above-tabs={hasTabBar} role="status" aria-live="polite">
    <span class="lead"><Icon name="refresh" size={16} /></span>
    <span class="msg">New version available</span>
    <button class="apply" onclick={() => applyUpdate()} disabled={appUpdate.applying}>
      {appUpdate.applying ? 'Updating…' : 'Update'}
    </button>
    {#if !appUpdate.applying}
      <button class="dismiss" aria-label="Dismiss update notice" onclick={dismissUpdate}>
        <Icon name="close" size={15} />
      </button>
    {/if}
  </div>
{/if}

<style>
  .update-banner {
    position: fixed;
    left: 50%;
    bottom: calc(env(safe-area-inset-bottom) + 16px);
    transform: translateX(-50%);
    z-index: 2900;
    max-width: calc(100vw - 24px);
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 8px 7px 14px;
    border-radius: 999px;
    background: var(--bar-bg);
    backdrop-filter: saturate(180%) blur(20px);
    -webkit-backdrop-filter: saturate(180%) blur(20px);
    border: 0.5px solid var(--separator-strong);
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.22);
    color: var(--text);
    font-size: 14px;
    animation: slide-up 0.2s ease;
  }
  .update-banner.above-tabs {
    bottom: calc(var(--tabbar-h) + env(safe-area-inset-bottom) + 14px);
  }
  :global(html.kb) .update-banner {
    display: none;
  }
  .lead {
    display: inline-flex;
    color: var(--accent);
    flex-shrink: 0;
  }
  .msg {
    font-weight: 500;
    white-space: nowrap;
  }
  .apply {
    padding: 6px 14px;
    border-radius: 999px;
    background: var(--accent);
    color: #fff;
    font-size: 13px;
    font-weight: 600;
    white-space: nowrap;
    flex-shrink: 0;
  }
  .apply:disabled {
    opacity: 0.65;
    cursor: default;
  }
  .dismiss {
    width: 28px;
    height: 28px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 50%;
    color: var(--text-secondary);
    flex-shrink: 0;
  }
  .dismiss:hover {
    background: var(--fill);
  }
  @keyframes slide-up {
    from {
      opacity: 0;
      transform: translate(-50%, 10px);
    }
  }
</style>
