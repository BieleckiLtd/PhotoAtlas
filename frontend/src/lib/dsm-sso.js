// DSM sign-in: the sign-in page tries it once per tab (config.dsm_sso_url), then shows the form.
const KEY = 'pa-dsm-sso-tried';

// Read at load, before the router rewrites the address bar.
export const ssoFailedOnLoad = typeof location !== 'undefined' && location.hash.includes('sso-failed');

export function ssoTried() {
  try {
    return sessionStorage.getItem(KEY) === '1';
  } catch {
    return true; // no storage: never redirect automatically (no loops)
  }
}

export function markSsoTried() {
  try {
    sessionStorage.setItem(KEY, '1');
  } catch {
    /* ignore */
  }
}

export function clearSsoTried() {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
}
