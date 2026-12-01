<script>
  // Shows the question from ask() (lib/dialog.svelte.js) as a modal card. Esc or a tap
  // outside the card means "no".
  import { dialog } from '../lib/dialog.svelte.js';
  import Icon from './Icon.svelte';

  let el = $state();
  const req = $derived(dialog.current);

  $effect(() => {
    if (!el) return;
    if (req && !el.open) {
      el.showModal();
      // Destructive questions start on Cancel, so Enter never deletes by accident.
      el.querySelector(req.danger ? '.cancel' : '.confirm')?.focus({ preventScroll: true });
    } else if (!req && el.open) {
      el.close();
    }
  });

  function cancel(e) {
    e?.preventDefault();
    req?.answer(false);
  }
</script>

<dialog
  bind:this={el}
  class:danger={req?.danger}
  aria-labelledby="pa-dialog-title"
  aria-describedby={req?.message ? 'pa-dialog-message' : undefined}
  oncancel={cancel}
  onkeydown={(e) => {
    // Answer Esc here, so sheets underneath with their own Esc handler stay open.
    if (e.key === 'Escape') {
      e.stopPropagation();
      cancel(e);
    }
  }}
  onclose={() => dialog.current?.answer(false)}
  onclick={(e) => e.target === el && cancel()}
>
  {#if req}
    <div class="card">
      <h2 id="pa-dialog-title">{req.title}</h2>
      {#if req.message}<p id="pa-dialog-message" class="message">{req.message}</p>{/if}
      {#if req.points?.length}
        <ul>
          {#each req.points as point (point.text)}
            <li>
              <span class="icon"><Icon name={point.icon} size={20} /></span>
              <span>{point.text}</span>
            </li>
          {/each}
        </ul>
      {/if}
      <div class="buttons">
        <button type="button" class="cancel" onclick={() => req.answer(false)}>{req.cancel}</button>
        <button type="button" class="confirm" onclick={() => req.answer(true)}>{req.confirm}</button>
      </div>
    </div>
  {/if}
</dialog>

<style>
  dialog {
    width: min(360px, calc(100vw - 32px));
    max-height: calc(100dvh - 32px);
    padding: 0;
    border: 0;
    border-radius: 18px;
    background: var(--bg-elevated);
    color: var(--text);
    box-shadow: 0 16px 48px rgba(0, 0, 0, 0.3);
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  dialog[open] {
    animation: dialog-in 0.18s ease-out;
  }
  dialog::backdrop {
    background: rgba(0, 0, 0, 0.4);
    backdrop-filter: blur(3px);
    -webkit-backdrop-filter: blur(3px);
  }
  dialog[open]::backdrop {
    animation: fade-in 0.18s ease-out;
  }
  .card {
    display: flex;
    flex-direction: column;
    gap: 16px;
    padding: 22px 20px 18px;
  }
  h2 {
    margin: 0;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -0.01em;
  }
  .message {
    margin: -8px 0 0;
    color: var(--text-secondary);
    font-size: 15px;
    line-height: 1.4;
  }
  ul {
    display: flex;
    flex-direction: column;
    gap: 14px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    gap: 12px;
    font-size: 15px;
    line-height: 1.35;
  }
  .icon {
    flex: none;
    display: grid;
    place-items: center;
    width: 36px;
    height: 36px;
    border-radius: 10px;
    background: color-mix(in srgb, var(--accent) 14%, transparent);
    color: var(--accent);
  }
  .buttons {
    display: flex;
    gap: 10px;
    margin-top: 4px;
  }
  .buttons button {
    flex: 1;
    padding: 12px;
    border-radius: 12px;
    font-size: 16px;
    font-weight: 600;
  }
  .cancel {
    background: var(--fill);
  }
  .confirm {
    background: var(--accent);
    color: #fff;
  }
  .danger .confirm {
    background: var(--danger);
  }
  @keyframes dialog-in {
    from {
      opacity: 0;
      transform: scale(0.96);
    }
  }
  @keyframes fade-in {
    from {
      opacity: 0;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    dialog[open],
    dialog[open]::backdrop {
      animation: none;
    }
  }
</style>
