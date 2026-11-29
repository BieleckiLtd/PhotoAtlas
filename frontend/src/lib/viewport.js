// Keep the page from scrolling, the way a native app's screen never does.
//
// The app is a fixed shell whose panes scroll on their own, but iOS Safari
// still moves the page itself: when the keyboard opens it shrinks the visual
// viewport and lets the whole page be dragged around, taking the "fixed" tab
// bar with it, and a drag on a part that doesn't scroll pans the page.
//
//  - The page's scroll position is held at 0.
//  - While the keyboard is up, #app is sized to the area above it (--vv-h,
//    --vv-top) and <html> gets the "kb" class, which hides the tab bar.
//  - Touch drags are cancelled unless they land in a pane that can scroll that
//    way, so nothing but the panes can move. Two-finger pinch is left alone.

const SCROLLABLE = /(auto|scroll)/;
const TEXT_INPUT = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

const canScrollY = (el, s) => SCROLLABLE.test(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
const canScrollX = (el, s) => SCROLLABLE.test(s.overflowX) && el.scrollWidth > el.clientWidth + 1;

// Nearest ancestor that can scroll in either direction. Direction is not used
// to decide: the first move of a vertical swipe is often slightly sideways, and
// cancelling it would freeze the pane for the whole gesture.
function scrollerFor(el) {
  for (; el && el !== document.body && el !== document.documentElement; el = el.parentElement) {
    const s = getComputedStyle(el);
    if (canScrollY(el, s) || canScrollX(el, s)) return el;
  }
  return null;
}

export function lockViewport() {
  const root = document.documentElement;
  const vv = window.visualViewport;

  function sync() {
    if (window.scrollX || window.scrollY) window.scrollTo(0, 0);
    if (!vv) return;
    // A pinch-zoomed page also has a small visual viewport; only a keyboard counts.
    const keyboard = Math.abs(vv.scale - 1) < 0.01 && root.clientHeight - vv.height > 150;
    root.style.setProperty('--vv-h', keyboard ? `${vv.height}px` : '100%');
    root.style.setProperty('--vv-top', keyboard ? `${vv.offsetTop}px` : '0px');
    root.classList.toggle('kb', keyboard);
  }

  vv?.addEventListener('resize', sync);
  vv?.addEventListener('scroll', sync);
  window.addEventListener('scroll', sync, { passive: true });
  sync();

  let startX = 0;
  let startY = 0;
  document.addEventListener(
    'touchstart',
    (e) => {
      if (e.touches.length !== 1) return;
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
    },
    { passive: true },
  );
  document.addEventListener(
    'touchmove',
    (e) => {
      if (!e.cancelable || e.touches.length !== 1 || e.target.closest?.(TEXT_INPUT)) return;
      const el = scrollerFor(e.target);
      if (el) {
        const dx = e.touches[0].clientX - startX;
        const dy = e.touches[0].clientY - startY;
        const vertical = Math.abs(dy) > Math.abs(dx);
        if (!root.classList.contains('kb') || !vertical || el.scrollHeight <= el.clientHeight + 1) return;
        // With the keyboard up, a pane pulled past its end would drag the page instead.
        const canMove = dy > 0 ? el.scrollTop > 0 : el.scrollTop + el.clientHeight < el.scrollHeight - 1;
        if (canMove) return;
      }
      e.preventDefault();
    },
    { passive: false },
  );
}
