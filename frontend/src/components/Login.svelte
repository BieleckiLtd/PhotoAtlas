<script>
  import { tick } from 'svelte';
  import { ext } from '@ext';
  import { api } from '../lib/api.js';
  import { session } from '../lib/state.svelte.js';
  import { markSsoTried, ssoFailedOnLoad, ssoTried } from '../lib/dsm-sso.js';

  // DSM sign-in: when this browser reaches PhotoAtlas directly on the NAS, try the DSM
  // session first (once per tab) so nobody has to type a password.
  const ssoUrl = session.config?.dsm_sso_url || '';
  let redirecting = $state(false);
  if (ssoUrl && !ssoFailedOnLoad && !ssoTried() && !ext.isCustomLogin?.(session.config)) {
    markSsoTried();
    redirecting = true;
    location.replace(ssoUrl);
  }

  function dsmSignIn() {
    markSsoTried();
    redirecting = true;
    location.assign(ssoUrl);
  }

  let username = $state('');
  let password = $state('');
  let otp = $state('');
  let step = $state('credentials'); // 'credentials' | 'otp'
  let error = $state('');
  let busy = $state(false);
  let otpInput = $state();

  async function submit(e) {
    e.preventDefault();
    if (busy) return;
    busy = true;
    error = '';
    try {
      session.user = await api.login(username.trim(), password, step === 'otp' ? otp.trim() : null);
    } catch (err) {
      if (err.code === 'otp_required') {
        step = 'otp';
        await tick();
        otpInput?.focus();
      } else {
        if (err.code === 'otp_invalid') otp = '';
        error = err.status === 429 ? 'Too many failed attempts. Please wait a few minutes.' : err.message;
      }
    } finally {
      busy = false;
    }
  }

  function back() {
    step = 'credentials';
    otp = '';
    error = '';
  }
</script>

<div class="login">
  {#if ext.isCustomLogin?.(session.config) && ext.LoginOverride}
    <ext.LoginOverride />
  {:else if redirecting}
    <div class="card" aria-busy="true">
      <img class="logo" src="/icons/icon-192.png" alt="" width="72" height="72" />
      <h1>PhotoAtlas</h1>
      <p class="sub">Signing in with DSM…</p>
    </div>
  {:else}
  <form class="card" onsubmit={submit}>
    <img class="logo" src="/icons/icon-192.png" alt="" width="72" height="72" />
    <h1>PhotoAtlas</h1>
    {#if step === 'credentials'}
      <p class="sub">Sign in with your Synology account</p>
      {#if ssoFailedOnLoad}
        <p class="note">DSM sign-in didn’t work in this browser. Use your DSM account below instead.</p>
      {/if}
      <label>
        <span>Username</span>
        <input
          bind:value={username}
          name="username"
          autocomplete="username"
          autocapitalize="none"
          autocorrect="off"
          spellcheck="false"
          required
        />
      </label>
      <label>
        <span>Password</span>
        <input bind:value={password} name="password" type="password" autocomplete="current-password" required />
      </label>
    {:else}
      <p class="sub">Enter the 6-digit code from your authenticator app</p>
      <label>
        <span>Verification code</span>
        <input
          bind:this={otpInput}
          bind:value={otp}
          name="otp"
          inputmode="numeric"
          pattern="[0-9]*"
          maxlength="8"
          autocomplete="one-time-code"
          class="otp"
          required
        />
      </label>
    {/if}
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <button class="primary" type="submit" disabled={busy}>
      {busy ? 'Signing in…' : step === 'otp' ? 'Verify' : 'Sign in'}
    </button>
    {#if step === 'otp'}
      <button type="button" class="link" onclick={back}>Use a different account</button>
    {:else if ssoUrl}
      <button type="button" class="link" onclick={dsmSignIn}>Sign in with my DSM session</button>
    {/if}
    {#if session.config?.auth_mode === 'dev'}
      <p class="dev">Development mode — DSM is not used for sign-in.</p>
    {/if}
  </form>
  {/if}
</div>

<style>
  /* Its own scroll pane: the page itself never scrolls. */
  .login {
    position: absolute;
    inset: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    display: grid;
    place-items: center;
    place-items: safe center; /* tall forms start at the top instead of being cut off */
    padding: max(24px, env(safe-area-inset-top)) 16px max(24px, env(safe-area-inset-bottom));
    background: var(--bg-grouped);
  }
  .card {
    width: min(100%, 360px);
    display: flex;
    flex-direction: column;
    gap: 14px;
    text-align: center;
  }
  .logo {
    align-self: center;
    border-radius: 18px;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.18);
  }
  h1 {
    margin: 4px 0 0;
    font-size: 28px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }
  .sub {
    margin: -6px 0 6px;
    color: var(--text-secondary);
    font-size: 15px;
  }
  label {
    display: flex;
    flex-direction: column;
    gap: 6px;
    text-align: left;
    font-size: 13px;
    color: var(--text-secondary);
  }
  input {
    font-size: 17px;
    padding: 12px 14px;
    border-radius: 12px;
    border: 1px solid var(--separator);
    background: var(--bg-elevated);
    color: var(--text);
  }
  input:focus {
    outline: 2px solid var(--accent);
    outline-offset: -1px;
    border-color: transparent;
  }
  .otp {
    letter-spacing: 0.4em;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }
  .primary {
    display: block;
    text-decoration: none;
    margin-top: 6px;
    padding: 13px;
    border-radius: 12px;
    background: var(--accent);
    color: #fff;
    font-size: 17px;
    font-weight: 600;
  }
  .primary:disabled {
    opacity: 0.6;
  }
  .link {
    color: var(--accent);
    font-size: 15px;
  }
  .note {
    margin: -4px 0 0;
    color: var(--text-secondary);
    font-size: 14px;
  }
  .error {
    margin: 0;
    color: var(--danger);
    font-size: 14px;
  }
  .dev {
    margin: 8px 0 0;
    font-size: 12px;
    color: var(--warning);
  }
</style>
