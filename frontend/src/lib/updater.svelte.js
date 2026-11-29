// Detects new PhotoAtlas deploys (via /api/config build fingerprints and Service Worker
// updates), prompts the user to update while active, and updates automatically when the
// app is unused (idle or backgrounded) while refreshing all cached UI files.

import { selection } from './state.svelte.js';
import { ext } from '@ext';

const UI_BUILD = typeof __UI_BUILD__ === 'string' ? __UI_BUILD__ : null;

const POLL_MS = 3 * 60 * 1000; // check every 3 minutes
const MIN_CHECK_GAP_MS = 30 * 1000; // debounce focus/visibility bursts
const IDLE_UPDATE_MS = 5 * 60 * 1000; // auto-update after 5 min idle while visible
const HIDDEN_UPDATE_MS = 60 * 1000; // auto-update after 1 min hidden in background
const RESUME_AUTO_UPDATE_MS = 5 * 60 * 1000; // auto-update on resume if away >= 5 min
const BOOT_STALE_WINDOW_MS = 15 * 1000; // immediate refresh if booted from stale cache
const AUTO_RELOAD_KEY = 'pa_auto_reload_target';

export const appUpdate = $state({
  available: false,
  dismissed: false,
  applying: false,
  version: null,
});

let initialized = false;
let swReg = null;
let initialBuild = null;
let latestBuild = null;
let latestUiBuild = null;
let lastCheckAt = 0;
let checkInFlight = null;
let lastActivityAt = Date.now();
let userInteracted = false;
let hiddenAt = typeof document !== 'undefined' && document.visibilityState === 'hidden' ? Date.now() : null;
let idleTimer = null;
let hiddenTimer = null;
let reloading = false;

function readAutoReload() {
  try {
    const raw = sessionStorage.getItem(AUTO_RELOAD_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function rememberAutoReload(target) {
  try {
    sessionStorage.setItem(AUTO_RELOAD_KEY, JSON.stringify({ target, at: Date.now() }));
  } catch {
    /* private mode / quota */
  }
}

function clearAutoReload() {
  try {
    sessionStorage.removeItem(AUTO_RELOAD_KEY);
  } catch {
    /* ignore */
  }
}

function alreadyAutoReloaded(target) {
  const prev = readAutoReload();
  return Boolean(prev && prev.target === target && Date.now() - prev.at < 30 * 60 * 1000);
}

function hasUnsavedState() {
  if (ext.hasModalOpen?.() || selection.active) return true;
  const ae = document.activeElement;
  if (ae && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA')) return true;
  for (const v of document.querySelectorAll('video')) {
    if (!v.paused && !v.ended) return true;
  }
  return false;
}

function currentTarget() {
  return latestBuild || latestUiBuild || 'sw-waiting';
}

function canAutoUpdate() {
  if (navigator.onLine === false) return false;
  if (hasUnsavedState()) return false;
  if (alreadyAutoReloaded(currentTarget())) return false;
  return true;
}

function ensureIdleWatcher() {
  if (idleTimer || !appUpdate.available) return;
  idleTimer = setInterval(() => {
    if (!appUpdate.available || appUpdate.applying) return;
    const now = Date.now();
    const isHiddenLongEnough = document.visibilityState === 'hidden' && hiddenAt && now - hiddenAt >= HIDDEN_UPDATE_MS;
    const isIdleLongEnough = document.visibilityState === 'visible' && now - lastActivityAt >= IDLE_UPDATE_MS;
    if (isHiddenLongEnough || isIdleLongEnough) {
      applyUpdate({ auto: true });
    }
  }, 30 * 1000);
}

function markAvailable({ build = null, uiBuild = null, version = null, autoNow = false } = {}) {
  const prevTarget = latestBuild || latestUiBuild;
  if (build) latestBuild = build;
  if (uiBuild) latestUiBuild = uiBuild;
  if (version) appUpdate.version = version;

  const newTarget = latestBuild || latestUiBuild;
  if (!appUpdate.available || (newTarget && prevTarget && newTarget !== prevTarget)) {
    appUpdate.available = true;
    appUpdate.dismissed = false;
  }
  ensureIdleWatcher();

  const isUnused =
    autoNow ||
    (document.visibilityState === 'hidden' && hiddenAt && Date.now() - hiddenAt >= HIDDEN_UPDATE_MS) ||
    (document.visibilityState === 'visible' && Date.now() - lastActivityAt >= IDLE_UPDATE_MS);

  if (isUnused) {
    applyUpdate({ auto: true });
  }
}

export function observeServerConfig(cfg, { autoOnResume = false } = {}) {
  if (!cfg || typeof cfg !== 'object') return;
  const uiMismatch = Boolean(UI_BUILD && cfg.ui_build && cfg.ui_build !== UI_BUILD);
  const buildChanged = Boolean(initialBuild && cfg.build && cfg.build !== initialBuild);

  if (!initialBuild && cfg.build) initialBuild = cfg.build;

  if (uiMismatch || buildChanged) {
    // Pull the new sw.js immediately so new UI files precache in the background.
    swReg?.update().catch(() => {});
    const staleOnBoot = uiMismatch && !userInteracted && performance.now() < BOOT_STALE_WINDOW_MS;
    markAvailable({
      build: cfg.build,
      uiBuild: cfg.ui_build,
      version: cfg.version,
      autoNow: autoOnResume || staleOnBoot,
    });
  } else if (!appUpdate.available) {
    clearAutoReload();
  }
}

export async function checkForUpdate({ force = false, autoOnResume = false } = {}) {
  if (navigator.onLine === false) return false;
  const now = Date.now();
  if (!force && now - lastCheckAt < MIN_CHECK_GAP_MS) return appUpdate.available;
  if (checkInFlight) return checkInFlight;

  lastCheckAt = now;
  checkInFlight = (async () => {
    swReg?.update().catch(() => {});
    try {
      const res = await fetch('/api/config', {
        method: 'GET',
        cache: 'no-store',
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'PhotoAtlas' },
      });
      if (res.ok) {
        const cfg = await res.json();
        observeServerConfig(cfg, { autoOnResume });
      }
    } catch {
      /* offline or server briefly restarting during deploy */
    }
    return appUpdate.available;
  })().finally(() => {
    checkInFlight = null;
  });
  return checkInFlight;
}

export function dismissUpdate() {
  appUpdate.dismissed = true;
}

async function clearShellCaches() {
  if (!('caches' in window)) return;
  try {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k.startsWith('pa-shell-')).map((k) => caches.delete(k)));
  } catch {
    /* ignore */
  }
}

function waitForInstalled(worker, timeoutMs) {
  if (!worker || worker.state === 'installed' || worker.state === 'activated' || worker.state === 'redundant') {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      worker.removeEventListener('statechange', onState);
      resolve();
    };
    const onState = () => {
      if (worker.state === 'installed' || worker.state === 'activated' || worker.state === 'redundant') done();
    };
    const timer = setTimeout(done, timeoutMs);
    worker.addEventListener('statechange', onState);
  });
}

function waitForControllerChange(timeoutMs) {
  if (!('serviceWorker' in navigator)) return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      navigator.serviceWorker.removeEventListener('controllerchange', done);
      resolve();
    };
    const timer = setTimeout(done, timeoutMs);
    navigator.serviceWorker.addEventListener('controllerchange', done);
  });
}

function triggerReload() {
  if (reloading) return;
  reloading = true;
  location.reload();
}

export async function applyUpdate({ auto = false } = {}) {
  if (appUpdate.applying || reloading) return;
  if (navigator.onLine === false) return;
  if (auto && !canAutoUpdate()) return;

  const target = currentTarget();
  const retryAfterAuto = !auto && alreadyAutoReloaded(target);
  if (auto) rememberAutoReload(target);
  appUpdate.applying = true;

  try {
    let reg = swReg;
    if (!reg && 'serviceWorker' in navigator) {
      reg = await navigator.serviceWorker.getRegistration().catch(() => null);
    }

    if (reg) {
      if (!reg.waiting && !reg.installing) {
        await reg.update().catch(() => {});
      }
      if (reg.installing) {
        await waitForInstalled(reg.installing, 8000);
      }
      if (reg.waiting) {
        const controlled = waitForControllerChange(3000);
        reg.waiting.postMessage({ type: 'SKIP_WAITING' });
        await controlled;
      } else {
        await clearShellCaches();
        if (retryAfterAuto && UI_BUILD && latestUiBuild && latestUiBuild !== UI_BUILD) {
          await reg.unregister().catch(() => {});
        }
      }
    } else {
      await clearShellCaches();
    }
  } catch {
    await clearShellCaches();
  }

  if (navigator.onLine === false) {
    appUpdate.applying = false;
    return;
  }
  triggerReload();
}

function trackInstalling(worker) {
  if (!worker) return;
  worker.addEventListener('statechange', () => {
    if (worker.state === 'installed' && navigator.serviceWorker.controller) {
      markAvailable();
    }
  });
}

function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) return;
  if (location.protocol !== 'https:' && location.hostname !== 'localhost') return;

  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (reloading) return;
    if (appUpdate.applying) {
      triggerReload();
    } else if (document.visibilityState === 'hidden' && !hasUnsavedState()) {
      triggerReload();
    }
  });

  const start = async () => {
    try {
      const reg = await navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' });
      swReg = reg;
      if (reg.waiting && navigator.serviceWorker.controller) {
        markAvailable();
      }
      if (reg.installing) trackInstalling(reg.installing);
      reg.addEventListener('updatefound', () => trackInstalling(reg.installing));
    } catch {
      /* SW unavailable */
    }
  };

  if (document.readyState === 'complete') start();
  else window.addEventListener('load', start, { once: true });
}

export function initUpdater() {
  if (initialized) return;
  initialized = true;

  registerServiceWorker();

  const onActivity = () => {
    const now = Date.now();
    userInteracted = true;
    if (now - lastActivityAt > 1000) lastActivityAt = now;
  };
  for (const ev of ['pointerdown', 'keydown', 'wheel', 'touchstart', 'input']) {
    window.addEventListener(ev, onActivity, { passive: true, capture: true });
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      hiddenAt = Date.now();
      clearTimeout(hiddenTimer);
      if (appUpdate.available) {
        hiddenTimer = setTimeout(() => {
          if (document.visibilityState === 'hidden' && appUpdate.available) {
            applyUpdate({ auto: true });
          }
        }, HIDDEN_UPDATE_MS);
      }
    } else {
      clearTimeout(hiddenTimer);
      const awayMs = hiddenAt ? Date.now() - hiddenAt : 0;
      hiddenAt = null;
      if (appUpdate.available && awayMs >= RESUME_AUTO_UPDATE_MS) {
        applyUpdate({ auto: true });
      } else {
        checkForUpdate({ autoOnResume: awayMs >= RESUME_AUTO_UPDATE_MS });
      }
    }
  });

  window.addEventListener('focus', () => {
    checkForUpdate();
  });

  window.addEventListener('online', () => {
    checkForUpdate({ force: true });
  });

  window.addEventListener('pageshow', (e) => {
    if (e.persisted) checkForUpdate({ force: true, autoOnResume: true });
  });

  setInterval(() => {
    checkForUpdate();
  }, POLL_MS);
}
