<script>
  // Full-screen viewer modelled on iOS Photos: glass controls, a filmstrip
  // scrubber, swipe left/right to navigate, swipe down to close, swipe up for
  // the details sheet, pinch / double-tap / wheel to zoom, drag to pan, and
  // keyboard shortcuts on desktop. Live Photos play while LIVE is held and
  // loop when it is toggled on.
  import { onMount, untrack } from 'svelte';
  import { ext as appExt } from '@ext';
  import L from 'leaflet';
  import { ownerSource, copyText } from '../lib/api.js';
  import { formatBytes, formatDateTimeLine, formatDuration, formatRelativeDay, formatTime, highlight } from '../lib/format.js';
  import {
    compareCaret,
    extractText,
    fullSelection,
    hitTestLine,
    isAllSelected,
    isEmptySelection,
    layoutLines,
    nearestCaret,
    normalizeSelection,
    parseOcrBoxes,
    selectionGeometry,
    wordBoundsAt,
  } from '../lib/liveText.js';
  import { ui, session, closeViewer, showOnMap } from '../lib/state.svelte.js';
  import Icon from './Icon.svelte';
  import LiveTextOverlay from './LiveTextOverlay.svelte';

  // Originals the browser can render directly; non-web formats in RENDER_EXT
  // are transcoded to a cached full-resolution JPEG on demand (?web=true).
  const WEB_EXT = new Set(['jpg', 'jpeg', 'png', 'webp', 'gif', 'avif', 'bmp']);
  const RENDER_EXT = new Set(['heic', 'heif', 'tif', 'tiff']);
  // A press on LIVE shorter than this toggles looping; longer is a hold.
  const HOLD_MS = 250;
  // Hold a finger over detected text for this long to select it (iOS Live Text).
  const TEXT_HOLD_MS = 380;
  const ZOOM_STEP = 1.5;
  // Filmstrip geometry: thumb width / gap / height / margin around the current one.
  const TW = 22;
  const TG = 2;
  const TH = 40;
  const TM = 4;
  const TSTEP = TW + TG;
  // Share the file itself up to this size; larger originals are downloaded instead.
  const SHARE_MAX = 150 * 1024 * 1024;
  // Height of the details sheet on phones, as a fraction of the screen.
  const SHEET = 0.56;

  const items = ui.viewer.items;
  // Where details and files come from: the signed-in user's library, or a shared
  // link (/s/<token>: no folder, coordinates or OCR text; originals only if allowed).
  const source = ui.viewer.source || ownerSource;
  const thumbUrl = source.thumb;
  const originalUrl = source.original;
  const videoUrl = source.video;
  const query = ui.viewer.query || '';
  const canShare = typeof navigator.share === 'function' && source.canDownload;
  // iOS/iPadOS Home Screen web apps have no back button or download bar: navigating
  // to an attachment link traps the user on a full-screen download page.
  const isIOS =
    /iP(hone|ad|od)/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isStandalone =
    !!window.navigator.standalone || !!window.matchMedia?.('(display-mode: standalone)').matches;
  const isIOSStandalone = isIOS && isStandalone;

  let i = $state(Math.min(Math.max(ui.viewer.index, 0), items.length - 1));
  let detail = $state(null);
  let info = $state(false);
  let chrome = $state(true);
  let loadedId = $state(null);
  let nat = $state(null); // natural size of the displayed still
  let hires = $state(false); // original requested for deep zoom
  let hiresReady = $state(false);
  let fullEl = $state(null);
  let hiEl = $state(null);
  let canvasEl = $state(null);
  let canvasDrawn = $state(false);
  let canvasCtx = null;

  let scale = $state(1);
  let tx = $state(0);
  let ty = $state(0);
  let dragX = $state(0);
  let dragY = $state(0);
  let animating = $state(false);
  let animTimer;
  let grabbing = $state(false);
  let sw = $state(window.innerWidth);
  let sh = $state(window.innerHeight);
  let root;
  let stage = $state(null);

  // Live Text: hold over text on the image (or tap the Live Text button) to select & copy.
  let textMode = $state(false);
  let selAnchor = $state(null);
  let selFocus = $state(null);
  let handleDrag = $state(null);
  let textDragging = $state(false);
  let hoveringText = $state(false);
  let textHoldTimer;
  let lastTextTap = 0;
  let lastTextLine = -1;

  // Turned on once, Live Photos keep playing on every photo (remembered on this device).
  const LIVE_KEY = 'pa.liveLoop';
  let liveLoop = $state(readLiveLoop());
  function readLiveLoop() {
    try {
      return localStorage.getItem(LIVE_KEY) === '1';
    } catch {
      return false;
    }
  }
  $effect(() => {
    const on = liveLoop;
    try {
      localStorage.setItem(LIVE_KEY, on ? '1' : '0');
    } catch {
      /* storage unavailable */
    }
  });
  let liveHeld = $state(false);
  let liveShow = $state(false);
  let livePrime = $state(false);
  let liveEl = $state(null);
  let holdStart = 0;
  let holdTimer;

  let stripEl = $state(null);
  let stripX = $state(0);
  let stripUser = false; // the user is scrubbing (touch, wheel or momentum)
  let stripTouch = false;
  let stripReady = false;
  let stripIdle;

  // Videos use our own controls: the native ones sit at the element's edges,
  // under the viewer's bars.
  let videoEl = $state(null);
  let vPlaying = $state(false);
  let vTime = $state(0);
  let vDur = $state(0);
  let vMuted = $state(false); // kept while navigating
  let vWaiting = $state(false);
  let vScrub = $state(null); // { wasPlaying } while the scrubber is dragged
  let trackEl = $state(null);
  let hideTimer;

  let sheetDrag = $state(0);
  let sheetStart = null;

  let sharing = $state(false);
  let downloading = $state(false);
  let shareCache = null; // { id, file }
  let toast = $state('');
  let toastTimer;

  let fullscreen = $state(false);
  let fsExitAt = 0;
  const fsEnabled = !!document.fullscreenEnabled;

  const item = $derived(items[i]);
  const isVideo = $derived(item.kind === 'video');
  const isLive = $derived(!isVideo && !!(item.live || detail?.live));
  const liveWanted = $derived(isLive && (liveHeld || liveLoop));
  const takenAt = $derived(item.t ? new Date(`${item.t}Z`) : detail?.taken_at ? new Date(`${detail.taken_at}Z`) : null);
  const placeShort = $derived(detail?.place ? [detail.place.city || detail.place.name, detail.place.country].filter(Boolean).join(', ') : '');
  const ocrSegments = $derived(detail?.ocr_text ? highlight(detail.ocr_text, query) : []);
  const sheet = $derived(info && sw < 900); // details as a bottom sheet (phones) vs a side panel
  const draggingDown = $derived(dragY > 8 && !info);
  const backdrop = $derived(info ? 1 : Math.max(0, 1 - Math.max(0, dragY) / 500));
  const shrink = $derived(info ? 1 : 1 - Math.min(0.3, Math.max(0, dragY) / (sh * 1.6)));

  // Geometry of the photo when fitted (contained) in the stage.
  const aspect = $derived(nat ? nat.w / nat.h : item.w && item.h ? item.w / item.h : null);
  const fitW = $derived(aspect ? Math.min(sw, sh * aspect) : sw);
  const fitH = $derived(aspect ? Math.min(sh, sw / aspect) : sh);
  const origW = $derived(detail?.width || item.w || nat?.w || null); // stored dimensions are already EXIF-rotated
  const actualScale = $derived(origW ? origW / fitW : null); // scale at which 1 photo px = 1 CSS px
  const maxScale = $derived(Math.min(24, Math.max(6, (actualScale || 0) * 3)));
  const zoomed = $derived(scale > 1.01);
  const pct = $derived(actualScale ? Math.round((scale / actualScale) * 100) : Math.round(scale * 100));
  const ext = $derived((detail?.ext || '').toLowerCase());
  const isWebOrig = $derived(WEB_EXT.has(ext));
  const canHires = $derived(
    source.canDownload && !isVideo && !!detail && (isWebOrig || RENDER_EXT.has(ext)) && !!nat?.full && !!origW && origW > nat.w * 1.15,
  );
  // With the sheet open the photo slides up so its bottom edge meets the sheet.
  const infoShift = $derived(sheet ? Math.min(0, sh * (1 - SHEET) - (sh / 2 + fitH / 2)) + sheetDrag : 0);
  const frameTransform = $derived(
    dragX || dragY || tx || ty || scale !== 1 || shrink !== 1
      ? `translate3d(${dragX + tx}px, ${dragY + ty}px, 0) scale(${scale * shrink})`
      : null,
  );
  // WebKit rasterizes CSS-scaled <img> layers at their unscaled layout size and
  // stretches that bitmap when zoomed. Drawing the visible crop of the full
  // image onto a viewport-sized Retina canvas keeps deep zoom pixel-sharp.
  const wantCanvas = $derived(
    !isVideo && zoomed && !animating && !info && !(liveShow && liveWanted && !textMode) && (hiresReady || loadedId === item.id),
  );
  const canvasActive = $derived(wantCanvas && canvasDrawn);

  // Live Text layout: project normalised OCR quads into the stage's current pixel coordinates.
  const parsedOcr = $derived(!isVideo && !source.shared && detail?.ocr_boxes ? parseOcrBoxes(detail.ocr_boxes) : []);
  const hasText = $derived(parsedOcr.length > 0);
  const stageW = $derived((sw, stage?.clientWidth || sw));
  const stageH = $derived((sh, stage?.clientHeight || sh));
  const imgRect = $derived.by(() => {
    const w = stageW;
    const h = stageH;
    const fW = aspect ? Math.min(w, h * aspect) : w;
    const fH = aspect ? Math.min(h, w / aspect) : h;
    const drawW = fW * scale * shrink;
    const drawH = fH * scale * shrink;
    return {
      left: w / 2 + dragX + tx - drawW / 2,
      top: h / 2 + dragY + ty + infoShift - drawH / 2,
      width: drawW,
      height: drawH,
    };
  });
  const ocrLines = $derived(hasText ? layoutLines(parsedOcr, imgRect) : []);
  const textSel = $derived(textMode && selAnchor && selFocus ? normalizeSelection(selAnchor, selFocus) : null);
  const hasSelection = $derived(!isEmptySelection(textSel));
  const textGeom = $derived(textSel ? selectionGeometry(ocrLines, textSel) : null);
  const allTextSelected = $derived(textSel ? isAllSelected(ocrLines, textSel) : false);
  const showLiveText = $derived(textMode && hasText && !isVideo && !info && !draggingDown);

  // Filmstrip: fixed slots so the scroll position maps straight to an index;
  // the current thumb widens to its aspect ratio and pushes its neighbours aside.
  const stripPad = $derived(sw / 2 - TW / 2);
  const curW = $derived(Math.round(Math.min(72, Math.max(TW + 8, TH * (item.w && item.h ? item.w / item.h : 1)))));
  const stripRange = $derived.by(() => {
    const a = Math.max(0, Math.floor((stripX - stripPad) / TSTEP) - 8);
    const b = Math.min(items.length - 1, Math.ceil((stripX + sw - stripPad) / TSTEP) + 8);
    const out = [];
    for (let j = a; j <= b; j++) out.push(j);
    return out;
  });

  function thumbLeft(j) {
    const base = stripPad + j * TSTEP;
    const half = (curW - TW) / 2;
    if (j === i) return base - half;
    return j < i ? base - half - TM : base + half + TM;
  }

  $effect(() => {
    const id = item.id;
    untrack(() => {
      detail = null;
      nat = null;
      hires = false;
      hiresReady = false;
      liveShow = false;
      livePrime = false;
      vPlaying = false;
      vWaiting = false;
      vScrub = null;
      vTime = 0;
      vDur = items[i].dur || 0;
      exitTextMode();
      hoveringText = false;
      resetZoom(false);
      source
        .detail(id)
        .then((d) => {
          if (items[i]?.id === id) detail = d;
        })
        .catch(() => {});
      if (!stripUser) {
        for (const j of [i + 1, i - 1]) {
          const it = items[j];
          if (it && it.kind !== 'video') new Image().src = thumbUrl(it.id, 'xl');
        }
      }
    });
  });

  // Keep ui.viewer.index on the photo on screen: the address bar shows #/photo/<id>.
  $effect(() => {
    const idx = i;
    untrack(() => {
      if (ui.viewer && ui.viewer.items === items) ui.viewer.index = idx;
    });
  });

  // Load the full-resolution image immediately when zooming in, or at Fit zoom
  // once the screen shows more pixels than the XL thumbnail has (debounced for
  // server-side conversions so rapid swiping doesn't queue work).
  $effect(() => {
    if (!canHires || hires) return;
    if (zoomed) {
      hires = true;
      return;
    }
    if (scale * fitW * (window.devicePixelRatio || 1) <= nat.w * 1.1) return;
    if (isWebOrig) {
      hires = true;
      return;
    }
    const t = setTimeout(() => (hires = true), 350);
    return () => clearTimeout(t);
  });

  function getCanvasCtx(el) {
    if (canvasCtx && canvasCtx.canvas === el) return canvasCtx;
    let ctx = null;
    if (window.matchMedia?.('(color-gamut: p3)').matches) {
      try {
        ctx = el.getContext('2d', { colorSpace: 'display-p3' });
      } catch {
        /* fallback to default sRGB context */
      }
    }
    canvasCtx = ctx || el.getContext('2d');
    return canvasCtx;
  }

  $effect(() => {
    if (!wantCanvas || !canvasEl) {
      canvasDrawn = false;
      if (!canvasEl) canvasCtx = null;
      return;
    }
    const img = hiresReady && hiEl?.naturalWidth ? hiEl : fullEl?.naturalWidth ? fullEl : null;
    // Read sw/sh unconditionally so a resize or rotation while zoomed redraws at the
    // new size (`stage?.clientWidth || sw` would skip tracking sw when the stage is laid out).
    const vw = sw;
    const vh = sh;
    const curSw = stage?.clientWidth || vw;
    const curSh = stage?.clientHeight || vh;
    const curScale = scale;
    const curTx = tx;
    const curTy = ty;
    if (!img || !img.complete || !img.naturalWidth || !img.naturalHeight || !curSw || !curSh) {
      canvasDrawn = false;
      return;
    }
    const rawDpr = window.devicePixelRatio || 1;
    // Stay under WebKit's 16.7 MP canvas backing-store ceiling on huge displays.
    const dpr = Math.min(rawDpr, Math.sqrt(16_000_000 / Math.max(1, curSw * curSh)));
    const cw = Math.max(1, Math.round(curSw * dpr));
    const ch = Math.max(1, Math.round(curSh * dpr));
    if (canvasEl.width !== cw || canvasEl.height !== ch) {
      canvasEl.width = cw;
      canvasEl.height = ch;
    }
    const ctx = getCanvasCtx(canvasEl);
    if (!ctx) {
      canvasDrawn = false;
      return;
    }

    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    const imgAspect = nw / nh;
    const imgFitW = Math.min(curSw, curSh * imgAspect);
    const imgFitH = Math.min(curSh, curSw / imgAspect);
    const drawW = imgFitW * curScale;
    const drawH = imgFitH * curScale;
    const left = curSw / 2 + curTx - drawW / 2;
    const top = curSh / 2 + curTy - drawH / 2;

    const visL = Math.max(0, left);
    const visT = Math.max(0, top);
    const visR = Math.min(curSw, left + drawW);
    const visB = Math.min(curSh, top + drawH);

    ctx.clearRect(0, 0, cw, ch);
    if (visR > visL && visB > visT) {
      const sx = ((visL - left) / drawW) * nw;
      const sy = ((visT - top) / drawH) * nh;
      const sW = ((visR - visL) / drawW) * nw;
      const sH = ((visB - visT) / drawH) * nh;
      const rx = cw / curSw;
      const ry = ch / curSh;
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.drawImage(img, sx, sy, sW, sH, visL * rx, visT * ry, (visR - visL) * rx, (visB - visT) * ry);
    }
    canvasDrawn = true;
  });

  // Keep the pan inside the photo when the window changes size.
  $effect(() => {
    sw;
    sh;
    untrack(clampPan);
  });

  // Keep the filmstrip centred on the current photo unless the user is scrubbing it.
  $effect(() => {
    const el = stripEl;
    const j = i;
    sw;
    if (!el) return;
    untrack(() => {
      if (!stripUser) scrollStripTo(j, stripReady);
      stripReady = true;
    });
  });

  // Play a video as soon as it is shown; browsers that refuse sound without a
  // fresh tap get it muted, with the speaker pill to turn sound on.
  $effect(() => {
    const v = videoEl;
    if (!v) return;
    untrack(() => {
      v.muted = vMuted;
      v.play().catch((err) => {
        if (err?.name === 'NotAllowedError' && !v.muted && v === videoEl) {
          v.muted = true;
          v.play().catch(() => {});
        }
      });
    });
  });

  // Smooth progress while playing (timeupdate only fires a few times a second).
  $effect(() => {
    const v = videoEl;
    if (!vPlaying || !v) return;
    let raf;
    const tick = () => {
      if (!vScrub) vTime = v.currentTime;
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  });

  // Like iOS Photos, the controls get out of the way once a video plays.
  $effect(() => {
    if (chrome && vPlaying && !info) untrack(scheduleHide);
  });

  // Start / stop the Live Photo video. It always starts muted (no autoplay
  // restrictions); holding the button unmutes it after HOLD_MS.
  $effect(() => {
    const v = liveEl;
    const want = liveWanted;
    if (!v) return;
    untrack(() => {
      if (want) {
        if (v.paused) {
          v.muted = true;
          try {
            v.currentTime = 0;
          } catch {
            /* not seekable yet */
          }
          v.play().catch(() => {});
        }
      } else {
        liveShow = false;
        v.pause();
        v.muted = true;
      }
    });
  });

  function go(delta) {
    const j = i + delta;
    if (j >= 0 && j < items.length) i = j;
  }

  function toggleInfo(open = !info) {
    if (open) {
      exitTextMode();
      resetZoom();
    }
    sheetDrag = 0;
    info = open;
  }

  // --- Live Text (hold over text on the image to select & copy) ----------
  function stagePoint(e) {
    const r = stage.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  function exitTextMode() {
    clearTimeout(textHoldTimer);
    textMode = false;
    selAnchor = null;
    selFocus = null;
    handleDrag = null;
    textDragging = false;
  }

  function toggleTextMode() {
    if (!hasText || isVideo) return;
    if (textMode) {
      exitTextMode();
    } else {
      if (info) toggleInfo(false);
      textMode = true;
      selAnchor = null;
      selFocus = null;
    }
  }

  function selectWordAt(hit) {
    const ln = ocrLines[hit.lineIndex];
    if (!ln) return null;
    const { start, end } = wordBoundsAt(ln.text, hit.charIndex);
    const s = { line: ln.index, offset: start };
    const e = { line: ln.index, offset: end };
    selAnchor = s;
    selFocus = e;
    return { start: s, end: e };
  }

  function selectLineAt(lineIndex) {
    const ln = ocrLines[lineIndex];
    if (!ln) return;
    selAnchor = { line: ln.index, offset: 0 };
    selFocus = { line: ln.index, offset: ln.text.length };
  }

  function selectAllText() {
    const full = fullSelection(ocrLines);
    if (!full) return;
    textMode = true;
    selAnchor = full.start;
    selFocus = full.end;
  }

  async function copySelectedText() {
    const txt = extractText(ocrLines, textSel);
    if (!txt) return;
    const ok = await copyText(txt);
    if (ok) {
      exitTextMode();
      flash('Copied');
    } else {
      flash('Could not copy text.');
    }
  }

  async function copyAllText() {
    const txt = extractText(ocrLines, null);
    if (!txt) return;
    const ok = await copyText(txt);
    if (ok) {
      exitTextMode();
      flash('Copied all text');
    } else {
      flash('Could not copy text.');
    }
  }

  function onHandleDown(kind, e) {
    if (!textGeom) return;
    clearTimeout(textHoldTimer);
    const fixed =
      kind === 'start'
        ? { line: textGeom.endHandle.line, offset: textGeom.endHandle.offset }
        : { line: textGeom.startHandle.line, offset: textGeom.startHandle.offset };
    const moving = kind === 'start' ? textGeom.startHandle : textGeom.endHandle;
    const pt = stagePoint(e);
    selAnchor = fixed;
    selFocus = { line: moving.line, offset: moving.offset };
    handleDrag = {
      pointerId: e.pointerId,
      anchor: fixed,
      grabDx: moving.x - pt.x,
      grabDy: moving.y - pt.y,
    };
    textDragging = true;
  }

  function onHandleMove(e) {
    if (!handleDrag || e.pointerId !== handleDrag.pointerId) return;
    const pt = stagePoint(e);
    const caret = nearestCaret(ocrLines, pt.x + handleDrag.grabDx, pt.y + handleDrag.grabDy);
    if (!caret || compareCaret(caret, handleDrag.anchor) === 0) return;
    selAnchor = handleDrag.anchor;
    selFocus = caret;
  }

  function onHandleUp(e) {
    if (!handleDrag || e.pointerId !== handleDrag.pointerId) return;
    handleDrag = null;
    textDragging = false;
  }

  // --- video ------------------------------------------------------------
  function scheduleHide() {
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      if (vPlaying && !info && !vScrub) chrome = false;
    }, 2500);
  }

  function togglePlay() {
    const v = videoEl;
    if (!v) return;
    if (v.paused || v.ended) v.play().catch(() => {});
    else v.pause();
    scheduleHide();
  }

  function toggleMute() {
    if (!videoEl) return;
    videoEl.muted = !videoEl.muted;
    vMuted = videoEl.muted;
    scheduleHide();
  }

  // Ignore late events from the previous photo's element after navigating.
  const own = (e) => e.currentTarget === videoEl;

  function onVideoPlay(e) {
    if (!own(e)) return;
    vPlaying = true;
  }

  function onVideoPause(e) {
    if (!own(e)) return;
    vPlaying = false;
    if (!vScrub) chrome = true;
  }

  function scrubAt(e) {
    const r = trackEl.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    vTime = f * vDur;
    if (!videoEl || !vDur) return;
    if (videoEl.fastSeek) videoEl.fastSeek(vTime);
    else videoEl.currentTime = vTime;
  }

  function onScrubDown(e) {
    if (!videoEl || (e.pointerType === 'mouse' && e.button !== 0)) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    clearTimeout(hideTimer);
    vScrub = { wasPlaying: !videoEl.paused };
    videoEl.pause();
    scrubAt(e);
  }

  function onScrubMove(e) {
    if (vScrub) scrubAt(e);
  }

  function onScrubUp() {
    if (!vScrub) return;
    const resume = vScrub.wasPlaying;
    vScrub = null;
    if (videoEl) {
      videoEl.currentTime = vTime;
      if (resume) videoEl.play().catch(() => {});
    }
    scheduleHide();
  }

  function onScrubKey(e) {
    if (!videoEl || !vDur) return;
    const step = e.key === 'ArrowRight' ? 5 : e.key === 'ArrowLeft' ? -5 : 0;
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    videoEl.currentTime = vTime = Math.min(vDur, Math.max(0, videoEl.currentTime + step));
  }

  function flash(msg) {
    toast = msg;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toast = ''), 2200);
  }

  // --- zoom & pan -------------------------------------------------------
  function startAnim() {
    clearTimeout(animTimer);
    animating = true;
    animTimer = setTimeout(() => (animating = false), 260);
  }

  function stopAnim() {
    clearTimeout(animTimer);
    animating = false;
  }

  function resetZoom(animate = true) {
    const changed = scale !== 1 || tx !== 0 || ty !== 0;
    if (animate && changed) startAnim();
    else stopAnim();
    scale = 1;
    tx = 0;
    ty = 0;
  }

  function clampPan() {
    const mx = Math.max(0, (fitW * scale - sw) / 2);
    const my = Math.max(0, (fitH * scale - sh) / 2);
    const nx = Math.min(mx, Math.max(-mx, tx));
    const ny = Math.min(my, Math.max(-my, ty));
    const moved = Math.abs(nx - tx) > 0.5 || Math.abs(ny - ty) > 0.5;
    tx = nx;
    ty = ny;
    return moved;
  }

  function zoomAt(clientX, clientY, target, animate = true) {
    target = Math.min(maxScale, Math.max(1, target));
    const cx = clientX - sw / 2;
    const cy = clientY - sh / 2;
    const k = target / scale;
    const prevScale = scale;
    const prevTx = tx;
    const prevTy = ty;
    tx = cx - (cx - tx) * k;
    ty = cy - (cy - ty) * k;
    scale = target;
    if (scale <= 1.001) {
      resetZoom(animate);
      return;
    }
    clampPan();
    const changed = Math.abs(scale - prevScale) > 1e-4 || Math.abs(tx - prevTx) > 0.5 || Math.abs(ty - prevTy) > 0.5;
    if (animate && changed) startAnim();
    else stopAnim();
  }

  const zoomBy = (f) => zoomAt(sw / 2, sh / 2, scale * f);

  function toggleActual() {
    if (zoomed || !actualScale || actualScale <= 1.01) resetZoom();
    else zoomAt(sw / 2, sh / 2, actualScale);
  }

  function panBy(dx, dy) {
    const prevTx = tx;
    const prevTy = ty;
    tx += dx;
    ty += dy;
    clampPan();
    if (Math.abs(tx - prevTx) > 0.5 || Math.abs(ty - prevTy) > 0.5) startAnim();
  }

  // --- pointer gestures -------------------------------------------------
  const pointers = new Map();
  let gesture = null;
  let lastTap = 0;
  let lastTapPos = { x: 0, y: 0 };
  let tapTimer;

  function armTextHold(hit, clientX, clientY) {
    clearTimeout(textHoldTimer);
    textHoldTimer = setTimeout(() => {
      if (pointers.size !== 1 || !gesture) return;
      if (gesture.type !== 'swipe' && gesture.type !== 'pan' && gesture.type !== 'text-mouse') return;
      textMode = true;
      const word = selectWordAt(hit);
      if (!word) return;
      gesture = {
        type: 'text-hold',
        x: clientX,
        y: clientY,
        word,
        extended: false,
      };
      grabbing = false;
      dragX = 0;
      dragY = 0;
      textDragging = true;
      try {
        navigator.vibrate?.(10);
      } catch {
        /* haptics optional */
      }
    }, TEXT_HOLD_MS);
  }

  function onStageContextMenu(e) {
    if (textMode || pointers.size > 0) {
      e.preventDefault();
      return;
    }
    if (hasText && !window.matchMedia?.('(hover: hover) and (pointer: fine)').matches) {
      e.preventDefault();
    }
  }

  function onPointerDown(e) {
    if ((e.pointerType === 'mouse' && e.button !== 0) || e.target.closest('button, a, .lt-handle, .lt-menu, .lt-copy-all')) return;
    try {
      stage.setPointerCapture(e.pointerId);
    } catch {
      /* synthetic or already-released pointer */
    }
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY });
    stopAnim();
    clearTimeout(textHoldTimer);
    if (pointers.size === 2 && !info) {
      const [a, b] = [...pointers.values()];
      gesture = {
        type: 'pinch', dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, scale, tx, ty,
        cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2,
      };
      grabbing = false;
      textDragging = false;
      dragX = 0;
      dragY = 0;
    } else if (pointers.size === 1) {
      const pt = stagePoint(e);
      const slop = e.pointerType === 'mouse' ? 4 : 16;
      const hit = !isVideo && !info && hasText ? hitTestLine(ocrLines, pt.x, pt.y, slop) : null;

      if (hit && e.pointerType === 'mouse' && (textMode || !zoomed)) {
        gesture = {
          type: 'text-mouse', x: e.clientX, y: e.clientY, hit, active: false,
          wasTextMode: textMode, hadSelection: hasSelection,
        };
        grabbing = false;
      } else if (hit && textMode && !hasSelection) {
        gesture = { type: 'text-touch', x: e.clientX, y: e.clientY, hit, active: false };
        grabbing = false;
      } else {
        gesture = zoomed
          ? { type: 'pan', x: e.clientX, y: e.clientY, tx, ty, wasTextMode: textMode, hadSelection: hasSelection }
          : { type: 'swipe', x: e.clientX, y: e.clientY, axis: null, wasTextMode: textMode, hadSelection: hasSelection };
        grabbing = zoomed;
        if (hit) armTextHold(hit, e.clientX, e.clientY);
      }
    }
  }

  function onPointerMove(e) {
    const p = pointers.get(e.pointerId);
    if (!p || !gesture) {
      if (e.pointerType === 'mouse' && pointers.size === 0) {
        if (!isVideo && !info && hasText && (textMode || !zoomed) && stage) {
          const pt = stagePoint(e);
          hoveringText = !!hitTestLine(ocrLines, pt.x, pt.y, 4);
        } else {
          hoveringText = false;
        }
      }
      return;
    }
    p.x = e.clientX;
    p.y = e.clientY;
    if (gesture.type === 'pinch' && pointers.size >= 2) {
      const [a, b] = [...pointers.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      const ns = Math.min(maxScale, Math.max(1, (gesture.scale * d) / gesture.dist));
      const cx = gesture.cx - sw / 2;
      const cy = gesture.cy - sh / 2;
      const k = ns / gesture.scale;
      tx = cx - (cx - gesture.tx) * k + ((a.x + b.x) / 2 - gesture.cx);
      ty = cy - (cy - gesture.ty) * k + ((a.y + b.y) / 2 - gesture.cy);
      scale = ns;
    } else if (gesture.type === 'text-hold') {
      const moved = Math.hypot(e.clientX - gesture.x, e.clientY - gesture.y);
      if (!gesture.extended && moved > 10) gesture.extended = true;
      if (gesture.extended) {
        const pt = stagePoint(e);
        const caret = nearestCaret(ocrLines, pt.x, pt.y);
        if (caret) {
          if (compareCaret(caret, gesture.word.start) < 0) {
            selAnchor = gesture.word.end;
            selFocus = caret;
          } else if (compareCaret(caret, gesture.word.end) > 0) {
            selAnchor = gesture.word.start;
            selFocus = caret;
          } else {
            selAnchor = gesture.word.start;
            selFocus = gesture.word.end;
          }
        }
      }
    } else if (gesture.type === 'text-mouse' || gesture.type === 'text-touch') {
      const moved = Math.hypot(e.clientX - gesture.x, e.clientY - gesture.y);
      const threshold = gesture.type === 'text-mouse' ? 8 : 7;
      if (!gesture.active && moved > threshold) {
        clearTimeout(textHoldTimer);
        gesture.active = true;
        textMode = true;
        textDragging = true;
        selAnchor = { line: gesture.hit.lineIndex, offset: gesture.hit.caretOffset };
      }
      if (gesture.active) {
        const pt = stagePoint(e);
        const caret = nearestCaret(ocrLines, pt.x, pt.y);
        if (caret) selFocus = caret;
      }
    } else if (gesture.type === 'pan') {
      if (Math.hypot(e.clientX - gesture.x, e.clientY - gesture.y) > 10) clearTimeout(textHoldTimer);
      tx = gesture.tx + (e.clientX - gesture.x);
      ty = gesture.ty + (e.clientY - gesture.y);
    } else if (gesture.type === 'swipe') {
      const dx = e.clientX - gesture.x;
      const dy = e.clientY - gesture.y;
      if (Math.hypot(dx, dy) > 10) {
        clearTimeout(textHoldTimer);
        if (!gesture.axis) gesture.axis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
      }
      if (gesture.axis && textMode) exitTextMode();
      if (gesture.axis === 'x') dragX = (i === 0 && dx > 0) || (i === items.length - 1 && dx < 0) ? dx / 3 : dx;
      // Upward drags (towards the details) and drags with the sheet open are damped.
      else if (gesture.axis === 'y') dragY = dy < 0 || info ? dy / 2.5 : dy;
    }
  }

  function onPointerUp(e) {
    const p = pointers.get(e.pointerId);
    pointers.delete(e.pointerId);
    clearTimeout(textHoldTimer);
    if (!gesture || !p) return;
    const moved = Math.hypot(p.x - p.sx, p.y - p.sy);
    const tapSlop = e.pointerType === 'mouse' ? 8 : 16;
    if (gesture.type === 'pinch') {
      if (scale <= 1.03) resetZoom();
      else if (clampPan()) startAnim();
      const rest = [...pointers.values()][0];
      gesture = rest && zoomed ? { type: 'pan', x: rest.x, y: rest.y, tx, ty, wasTextMode: textMode, hadSelection: hasSelection } : null;
      return;
    }
    grabbing = false;
    if (gesture.type === 'text-hold') {
      textDragging = false;
      gesture = null;
      return;
    }
    if (gesture.type === 'text-mouse' || gesture.type === 'text-touch') {
      textDragging = false;
      if (gesture.active) {
        if (isEmptySelection(textSel)) selectWordAt(gesture.hit);
      } else if (gesture.hadSelection) {
        // Plain click/tap while text is selected always deselects & exits, like iOS.
        exitTextMode();
      } else if (textMode) {
        const now = performance.now();
        if (now - lastTextTap < 350 && lastTextLine === gesture.hit.lineIndex) {
          selectLineAt(gesture.hit.lineIndex);
          lastTextTap = 0;
        } else {
          selectWordAt(gesture.hit);
          lastTextTap = now;
          lastTextLine = gesture.hit.lineIndex;
        }
      } else if (moved < tapSlop) {
        tap(e);
      }
      gesture = null;
      return;
    }
    if (gesture.type === 'swipe') {
      const threshold = Math.min(90, window.innerWidth * 0.18);
      if (dragX || dragY) startAnim();
      if (gesture.axis === 'x' && Math.abs(dragX) > threshold) go(dragX < 0 ? 1 : -1);
      else if (gesture.axis === 'y' && info && dragY > 25) toggleInfo(false);
      else if (gesture.axis === 'y' && !info && dragY > 110) closeViewer();
      else if (gesture.axis === 'y' && !info && dragY < -30) toggleInfo(true);
      else if (!gesture.axis && moved < tapSlop) {
        if (gesture.wasTextMode || gesture.hadSelection) exitTextMode();
        else tap(e);
      }
      dragX = 0;
      dragY = 0;
    } else if (gesture.type === 'pan') {
      if (clampPan()) startAnim();
      if (moved < tapSlop) {
        if (gesture.wasTextMode || gesture.hadSelection) exitTextMode();
        else tap(e);
      }
    }
    gesture = null;
  }

  function onLostCapture(e) {
    if (pointers.has(e.pointerId)) onPointerUp(e);
  }

  function tap(e) {
    if (info) {
      toggleInfo(false);
      if (!sheet) chrome = false;
      return;
    }
    const now = performance.now();
    if (now - lastTap < 300 && Math.hypot(e.clientX - lastTapPos.x, e.clientY - lastTapPos.y) < 30) {
      clearTimeout(tapTimer);
      lastTap = 0;
      if (zoomed) resetZoom();
      else if (!isVideo) zoomAt(e.clientX, e.clientY, Math.max(2.5, Math.min(4, actualScale || 0)));
    } else {
      lastTap = now;
      lastTapPos = { x: e.clientX, y: e.clientY };
      tapTimer = setTimeout(() => (chrome = !chrome), 280);
    }
  }

  function onWheel(e) {
    if (isVideo || sheet) return;
    e.preventDefault();
    let dy = e.deltaY;
    if (e.deltaMode === 1) dy *= 33;
    else if (e.deltaMode === 2) dy *= sh;
    // Trackpad pinch arrives as ctrl+wheel with small deltas; mouse wheel notches are ~100.
    const target = scale * Math.exp(-dy / (e.ctrlKey ? 100 : 300));
    zoomAt(e.clientX, e.clientY, target, !e.ctrlKey && Math.abs(dy) >= 50);
  }

  // --- filmstrip ----------------------------------------------------------
  function scrollStripTo(j, smooth) {
    if (!stripEl) return;
    const left = j * TSTEP;
    if (Math.abs(stripEl.scrollLeft - left) < 1) return;
    stripEl.scrollTo({ left, behavior: smooth ? 'smooth' : 'auto' });
  }

  function onStripScroll() {
    stripX = stripEl.scrollLeft;
    if (!stripUser) return;
    const j = Math.min(items.length - 1, Math.max(0, Math.round(stripX / TSTEP)));
    if (j !== i) i = j;
    clearTimeout(stripIdle);
    stripIdle = setTimeout(settleStrip, 140);
  }

  // Scrolling has stopped: snap the strip onto the current photo.
  function settleStrip() {
    if (stripTouch) return;
    stripUser = false;
    scrollStripTo(i, true);
  }

  function onStripTouchStart() {
    stripUser = true;
    stripTouch = true;
    clearTimeout(stripIdle);
  }

  function onStripTouchEnd() {
    stripTouch = false;
    clearTimeout(stripIdle);
    stripIdle = setTimeout(settleStrip, 140);
  }

  function onStripWheel(e) {
    stripUser = true;
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      e.preventDefault();
      stripEl.scrollLeft += e.deltaY;
    }
  }

  // --- details sheet drag-to-close ---------------------------------------
  function onSheetTouchStart(e) {
    const el = e.currentTarget;
    sheetStart = el.scrollTop <= 0 ? e.touches[0].clientY : null;
  }

  function onSheetTouchMove(e) {
    if (sheetStart == null) return;
    const dy = e.touches[0].clientY - sheetStart;
    if (e.currentTarget.scrollTop > 0 || dy < 0) {
      sheetStart = null;
      sheetDrag = 0;
      return;
    }
    sheetDrag = dy;
  }

  function onSheetTouchEnd() {
    if (sheetStart != null && sheetDrag > 70) toggleInfo(false);
    sheetStart = null;
    sheetDrag = 0;
  }

  // --- Live Photo -------------------------------------------------------
  function liveDown() {
    if (liveHeld) return;
    holdStart = performance.now();
    livePrime = true;
    liveHeld = true;
    clearTimeout(holdTimer);
    holdTimer = setTimeout(() => {
      if (liveHeld && liveEl) liveEl.muted = false;
    }, HOLD_MS);
  }

  function liveUp(cancel = false) {
    if (!liveHeld) return;
    clearTimeout(holdTimer);
    liveHeld = false;
    if (!cancel && performance.now() - holdStart < HOLD_MS) liveLoop = !liveLoop;
    if (liveEl) liveEl.muted = true;
  }

  function onLivePointerDown(e) {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    liveDown();
  }

  function onLivePause() {
    // Some browsers pause a video that is unmuted without a fresh user gesture: carry on silently.
    if (liveWanted && liveEl && !liveEl.muted) {
      liveEl.muted = true;
      liveEl.play().catch(() => {});
    }
  }

  // --- share & iOS PWA download ------------------------------------------
  function headerFilename(res) {
    const cd = res.headers.get('content-disposition') || '';
    const star = /filename\*\s*=\s*UTF-8''([^;\s]+)/i.exec(cd);
    if (star) {
      try {
        return decodeURIComponent(star[1]);
      } catch {
        /* fall through */
      }
    }
    const plain = /filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)/i.exec(cd);
    return plain ? plain[1] || plain[2] : null;
  }

  async function shareFile(mode) {
    if (sharing || downloading) return;
    const isDl = mode === 'download';
    const id = item.id;
    const fallback = () => {
      if (isIOSStandalone) flash('Open PhotoAtlas in Safari to download this file.');
      else location.href = originalUrl(id, true);
    };
    if (!canShare || (detail?.size || 0) > SHARE_MAX) {
      fallback();
      return;
    }
    const setBusy = (v) => {
      if (isDl) downloading = v;
      else sharing = v;
    };
    try {
      let file = shareCache?.id === id ? shareCache.file : null;
      if (!file) {
        setBusy(true);
        const res = await fetch(originalUrl(id), { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const blob = await res.blob();
        const name = detail?.filename || headerFilename(res) || `photo-${id}`;
        file = new File([blob], name, { type: blob.type || 'application/octet-stream' });
        shareCache = { id, file };
        setBusy(false);
        if (items[i]?.id !== id) return;
      }
      if (navigator.canShare && !navigator.canShare({ files: [file] })) {
        fallback();
        return;
      }
      await navigator.share({ files: [file] });
    } catch (err) {
      // Fetching a large file can outlast the tap's permission to open the share sheet.
      if (err?.name === 'NotAllowedError' && shareCache?.id === id) {
        flash(isDl ? 'Ready. Tap Download again.' : 'Ready. Tap Share again.');
      } else if (err?.name !== 'AbortError') {
        flash(isDl ? 'Could not save this photo.' : 'Could not share this photo.');
      }
    } finally {
      setBusy(false);
    }
  }

  const share = () => shareFile('share');
  const download = () => shareFile('download');

  // --- mini map in the details --------------------------------------------
  function miniMap(node, pos) {
    const cfg = session.config || {};
    const m = L.map(node, {
      zoomControl: false, attributionControl: true, dragging: false, touchZoom: false, scrollWheelZoom: false,
      doubleClickZoom: false, boxZoom: false, keyboard: false, tap: false,
    }).setView(pos, 14);
    m.attributionControl.setPrefix(false);
    L.tileLayer(cfg.tile_url || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: cfg.tile_max_zoom || 19,
      attribution: cfg.tile_attribution || '&copy; OpenStreetMap contributors',
    }).addTo(m);
    const pin = L.circleMarker(pos, { radius: 7, color: '#fff', weight: 3, fillColor: '#0a84ff', fillOpacity: 1 }).addTo(m);
    return {
      update(p) {
        m.setView(p, 14);
        pin.setLatLng(p);
      },
      destroy() {
        m.remove();
      },
    };
  }

  // --- keyboard & fullscreen --------------------------------------------
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else root.requestFullscreen?.().catch(() => {});
  }

  function onKey(e) {
    if (!appExt.hasModalOpen?.() && textMode && (e.ctrlKey || e.metaKey) && !e.altKey) {
      if ((e.key === 'c' || e.key === 'C') && textSel && !window.getSelection?.()?.toString()) {
        e.preventDefault();
        copySelectedText();
        return;
      }
      if (e.key === 'a' || e.key === 'A') {
        e.preventDefault();
        selectAllText();
        return;
      }
    }
    if (appExt.hasModalOpen?.() || e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('input, textarea, select')) return;
    const step = Math.max(60, Math.min(sw, sh) * 0.15);
    switch (e.key) {
      case 'ArrowRight':
        zoomed ? panBy(-step, 0) : go(1);
        break;
      case 'ArrowLeft':
        zoomed ? panBy(step, 0) : go(-1);
        break;
      case 'ArrowUp':
        if (zoomed) panBy(0, step);
        break;
      case 'ArrowDown':
        if (zoomed) panBy(0, -step);
        break;
      case '+':
      case '=':
        if (!isVideo && !sheet) zoomBy(ZOOM_STEP);
        break;
      case '-':
      case '_':
        if (!isVideo) zoomBy(1 / ZOOM_STEP);
        break;
      case '0':
        resetZoom();
        break;
      case '1':
        if (!isVideo && !sheet && actualScale) zoomAt(sw / 2, sh / 2, actualScale);
        break;
      case 'f':
      case 'F':
        if (fsEnabled) toggleFullscreen();
        break;
      case 'l':
      case 'L':
        if (isLive) liveLoop = !liveLoop;
        break;
      case ' ':
        if (isLive) {
          e.preventDefault();
          if (!e.repeat) liveDown();
        } else if (isVideo) {
          e.preventDefault();
          if (!e.repeat) togglePlay();
        }
        break;
      case 'k':
        if (isVideo) togglePlay();
        break;
      case 'm':
        if (isVideo) toggleMute();
        break;
      case 'Escape':
        if (performance.now() - fsExitAt < 400) break; // that Esc just left full screen
        if (textMode) exitTextMode();
        else if (info) toggleInfo(false);
        else if (zoomed) resetZoom();
        else closeViewer();
        break;
      case 'i':
        toggleInfo();
        break;
      case 't':
      case 'T':
        if (hasText && !isVideo) toggleTextMode();
        break;
      default:
        return;
    }
  }

  function onKeyUp(e) {
    if (e.key === ' ' && liveHeld) {
      e.preventDefault();
      liveUp();
    }
  }

  onMount(() => {
    document.body.style.overflow = 'hidden';
    const onFs = () => {
      if (fullscreen && document.fullscreenElement !== root) fsExitAt = performance.now();
      fullscreen = document.fullscreenElement === root;
    };
    document.addEventListener('fullscreenchange', onFs);
    return () => {
      document.body.style.overflow = '';
      document.removeEventListener('fullscreenchange', onFs);
      if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
      clearTimeout(tapTimer);
      clearTimeout(holdTimer);
      clearTimeout(textHoldTimer);
      clearTimeout(stripIdle);
      clearTimeout(toastTimer);
      clearTimeout(hideTimer);
      clearTimeout(animTimer);
      if (canvasEl) {
        canvasEl.width = 0;
        canvasEl.height = 0;
      }
      canvasCtx = null;
    };
  });

  function onStill(e) {
    const img = e.currentTarget;
    const full = img.classList.contains('full');
    if (!nat || full) nat = { w: img.naturalWidth, h: img.naturalHeight, full };
  }

  function specs(d) {
    const parts = [];
    if (d.width && d.height) {
      const mp = (d.width * d.height) / 1e6;
      if (mp >= 1) parts.push(`${mp.toFixed(mp >= 10 ? 0 : 1).replace(/\.0$/, '')} MP`);
      parts.push(`${d.width} × ${d.height}`);
    }
    if (d.size) parts.push(formatBytes(d.size));
    if (d.duration) parts.push(formatDuration(d.duration));
    return parts.join(' • ');
  }

  function mapIt() {
    if (detail?.lat == null) return;
    showOnMap(detail.lat, detail.lon);
    closeViewer();
  }
</script>

<svelte:window onkeydown={onKey} onkeyup={onKeyUp} bind:innerWidth={sw} bind:innerHeight={sh} />

<div
  class="viewer"
  class:immersive={!chrome && !info}
  role="dialog"
  aria-modal="true"
  aria-label="Photo viewer"
  bind:this={root}
>
  <div class="backdrop" style:opacity={backdrop}></div>

  <div
    class="stage"
    class:zoomed
    class:grabbing
    class:text-mode={textMode}
    class:text-cursor={hoveringText && !grabbing}
    role="application"
    aria-label="Photo. Swipe or use arrow keys to navigate."
    bind:this={stage}
    onpointerdown={onPointerDown}
    onpointermove={onPointerMove}
    onpointerup={onPointerUp}
    onpointercancel={onPointerUp}
    onlostpointercapture={onLostCapture}
    onpointerleave={() => (hoveringText = false)}
    oncontextmenu={onStageContextMenu}
    ondragstart={(e) => e.preventDefault()}
    onwheel={onWheel}
  >
    <div class="shift" class:still={sheetDrag > 0} style:transform={infoShift ? `translate3d(0, ${infoShift}px, 0)` : null}>
      {#key item.id}
        <div
          class="frame"
          class:animating
          class:canvas-active={canvasActive}
          style:transform={frameTransform}
          ontransitionend={(e) => {
            if (e.target === e.currentTarget && e.propertyName === 'transform') stopAnim();
          }}
        >
          {#if isVideo}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video
              class="clip"
              bind:this={videoEl}
              src={videoUrl(item.id)}
              poster={thumbUrl(item.id, 'xl')}
              playsinline
              preload="auto"
              disablepictureinpicture
              onplay={onVideoPlay}
              onpause={onVideoPause}
              onended={onVideoPause}
              onplaying={(e) => own(e) && (vWaiting = false)}
              onwaiting={(e) => own(e) && (vWaiting = true)}
              ondurationchange={(e) => own(e) && isFinite(e.currentTarget.duration) && (vDur = e.currentTarget.duration)}
              ontimeupdate={(e) => own(e) && !vScrub && !vPlaying && (vTime = e.currentTarget.currentTime)}
              onvolumechange={(e) => own(e) && (vMuted = e.currentTarget.muted)}
            ></video>
          {:else}
            <img class="ph" class:gone={loadedId === item.id} src={thumbUrl(item.id, 'sm')} alt="" draggable="false" onload={onStill} />
            <img
              class="full"
              class:ready={loadedId === item.id}
              bind:this={fullEl}
              src={thumbUrl(item.id, 'xl')}
              alt={detail?.filename || ''}
              draggable="false"
              onload={(e) => {
                onStill(e);
                loadedId = item.id;
              }}
            />
            {#if hires}
              <img
                class="hi"
                class:ready={hiresReady}
                bind:this={hiEl}
                src={originalUrl(item.id, false, !isWebOrig)}
                alt={detail?.filename || ''}
                draggable="false"
                onload={(e) => {
                  const img = e.currentTarget;
                  const id = item.id;
                  (img.decode ? img.decode().catch(() => {}) : Promise.resolve()).then(() => {
                    if (items[i]?.id === id && img === hiEl) hiresReady = true;
                  });
                }}
              />
            {/if}
            {#if isLive}
              <!-- svelte-ignore a11y_media_has_caption -->
              <video
                class="live"
                class:show={liveShow && liveWanted && !textMode}
                bind:this={liveEl}
                src={videoUrl(item.id)}
                muted
                loop
                playsinline
                disablepictureinpicture
                preload={livePrime || liveLoop ? 'auto' : 'metadata'}
                onplaying={() => (liveShow = true)}
                onpause={onLivePause}
              ></video>
            {/if}
          {/if}
        </div>
      {/key}
    </div>
    {#if !isVideo}
      <canvas class="zcanvas" class:active={canvasActive} bind:this={canvasEl} aria-hidden="true"></canvas>
    {/if}
  </div>

  {#if showLiveText}
    <LiveTextOverlay
      lines={ocrLines}
      {imgRect}
      sw={stageW}
      sh={stageH}
      geom={textGeom}
      allSelected={allTextSelected}
      dragging={textDragging}
      {chrome}
      hasStrip={items.length > 1}
      {onHandleDown}
      {onHandleMove}
      {onHandleUp}
      onCopy={copySelectedText}
      onSelectAll={selectAllText}
      onCopyAll={copyAllText}
    />
  {/if}

  <header class="top" class:hidden={!chrome || sheet || draggingDown}>
    <button class="circle glass" aria-label="Back" title="Back (Esc)" onclick={closeViewer}><Icon name="left" size={22} stroke={2.2} /></button>
    <div class="title glass">
      {#if takenAt}
        <strong>{formatRelativeDay(takenAt)}</strong>
        <span>{formatTime(takenAt)}{placeShort ? ` · ${placeShort}` : ''}</span>
      {:else}
        <strong>{detail?.filename || ' '}</strong>
      {/if}
    </div>
    <div class="slot end">
      {#if appExt.ViewerTopAction}
        <appExt.ViewerTopAction {item} {source} />
      {/if}
      {#if fsEnabled}
        <button class="circle glass desk" aria-label={fullscreen ? 'Exit full screen' : 'Full screen'} title={`${fullscreen ? 'Exit full screen' : 'Full screen'} (F)`} onclick={toggleFullscreen}>
          <Icon name={fullscreen ? 'unfullscreen' : 'fit'} size={20} />
        </button>
      {/if}
    </div>
  </header>

  {#if isLive}
    <button
      class="livebtn glass"
      class:hidden={!chrome || sheet || draggingDown}
      class:on={liveLoop}
      class:held={liveHeld}
      aria-pressed={liveLoop}
      aria-label="Live Photo: hold to play, tap to loop"
      title="Hold to play · click to loop (Space / L)"
      onpointerenter={() => (livePrime = true)}
      onpointerdown={onLivePointerDown}
      onpointerup={() => liveUp()}
      onpointercancel={() => liveUp(true)}
      oncontextmenu={(e) => e.preventDefault()}
      onkeydown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          liveLoop = !liveLoop;
        }
      }}
    ><Icon name="live" size={16} /> LIVE</button>
  {/if}

  {#if isVideo}
    <button
      class="pill glass"
      class:hidden={!chrome || sheet || draggingDown}
      aria-label={vMuted ? 'Turn sound on' : 'Mute'}
      title={`${vMuted ? 'Turn sound on' : 'Mute'} (M)`}
      onclick={toggleMute}
    ><Icon name={vMuted ? 'mute' : 'speaker'} size={17} /></button>

    {#if !vPlaying && !vScrub}
      <button class="bigplay glass" class:hidden={!chrome || info || draggingDown} aria-label="Play" onclick={togglePlay}><Icon name="play" size={30} /></button>
    {:else if vWaiting}
      <div class="buffering" aria-hidden="true"><span class="spinner"></span></div>
    {/if}

    <div class="vbar" class:hidden={!chrome || info || draggingDown}>
      <button class="circle glass vplay" aria-label={vPlaying ? 'Pause' : 'Play'} title={`${vPlaying ? 'Pause' : 'Play'} (Space)`} onclick={togglePlay}>
        <Icon name={vPlaying || vScrub?.wasPlaying ? 'pause' : 'play'} size={18} />
      </button>
      <div class="vtrack glass">
        <span class="vtime">{formatDuration(vTime)}</span>
        <div
          class="track"
          class:active={!!vScrub}
          bind:this={trackEl}
          role="slider"
          tabindex="0"
          aria-label="Playback position"
          aria-valuemin="0"
          aria-valuemax={Math.round(vDur)}
          aria-valuenow={Math.round(vTime)}
          aria-valuetext={`${formatDuration(vTime)} of ${formatDuration(vDur)}`}
          onpointerdown={onScrubDown}
          onpointermove={onScrubMove}
          onpointerup={onScrubUp}
          onpointercancel={onScrubUp}
          onkeydown={onScrubKey}
        >
          <div class="rail"><div class="fill" style:width={`${vDur ? Math.min(100, (vTime / vDur) * 100) : 0}%`}></div></div>
          <div class="knob" style:left={`${vDur ? Math.min(100, (vTime / vDur) * 100) : 0}%`}></div>
        </div>
        <span class="vtime">-{formatDuration(Math.max(0, vDur - vTime))}</span>
      </div>
    </div>
  {/if}

  <button class="side prev circle glass desk" class:hidden={!chrome || info || i === 0} aria-label="Previous" onclick={() => go(-1)}><Icon name="left" /></button>
  <button class="side next circle glass desk" class:hidden={!chrome || info || i === items.length - 1} aria-label="Next" onclick={() => go(1)}><Icon name="right" /></button>

  {#if items.length > 1}
    <div
      class="strip"
      class:hidden={!chrome || info || draggingDown}
      bind:this={stripEl}
      onscroll={onStripScroll}
      ontouchstart={onStripTouchStart}
      ontouchend={onStripTouchEnd}
      ontouchcancel={onStripTouchEnd}
      onwheel={onStripWheel}
      role="toolbar"
      tabindex="-1"
      aria-label="Photos"
    >
      <div class="strip-track" style:width={`${sw + (items.length - 1) * TSTEP}px`}>
        {#each stripRange as j (items[j].id)}
          <button
            class="th"
            class:cur={j === i}
            style:left={`${thumbLeft(j)}px`}
            style:width={`${j === i ? curW : TW}px`}
            aria-label={`Photo ${j + 1} of ${items.length}`}
            aria-current={j === i}
            tabindex="-1"
            onclick={() => (i = j)}
          ><img src={thumbUrl(items[j].id, 'sm')} alt="" loading="lazy" draggable="false" /></button>
        {/each}
      </div>
    </div>
  {/if}

  <footer class="toolbar" class:hidden={(!chrome && !info) || draggingDown}>
    <div class="slot">
      {#if canShare}
        <button class="circle glass" aria-label="Share" title="Share" onclick={share} disabled={sharing || downloading}>
          {#if sharing}<span class="spinner"></span>{:else}<Icon name="share" />{/if}
        </button>
      {/if}
    </div>
    <div class="center">
      <div class="capsule glass">
        <button class="cbtn" class:active={info} aria-label="Info" aria-pressed={info} title="Info (I)" onclick={() => toggleInfo()}><Icon name="info" /></button>
        {#if !source.shared}
          <button class="cbtn" aria-label="Show on map" title="Show on map" disabled={detail?.lat == null} onclick={mapIt}><Icon name="pin" /></button>
        {/if}
        {#if hasText && !isVideo}
          <button
            class="cbtn"
            class:active={textMode}
            aria-label="Select text in photo"
            aria-pressed={textMode}
            title="Select text (T)"
            onclick={toggleTextMode}
          ><Icon name="livetext" size={21} /></button>
        {/if}
      </div>
      {#if !isVideo && !sheet}
        <div class="capsule glass zoom desk" role="group" aria-label="Zoom">
          <button class="cbtn" aria-label="Zoom out" title="Zoom out (−)" disabled={!zoomed} onclick={() => zoomBy(1 / ZOOM_STEP)}><Icon name="minus" size={20} /></button>
          <button
            class="pct"
            title={zoomed ? 'Fit to screen (0)' : 'Actual size (1)'}
            aria-label={zoomed ? 'Fit to screen' : 'Actual size'}
            onclick={toggleActual}
          >{zoomed ? `${pct}%` : 'Fit'}</button>
          <button class="cbtn" aria-label="Zoom in" title="Zoom in (+)" disabled={scale >= maxScale - 0.001} onclick={() => zoomBy(ZOOM_STEP)}><Icon name="plus" size={20} /></button>
        </div>
      {/if}
    </div>
    <div class="slot end">
      {#if source.canDownload}
        {#if isIOSStandalone}
          <button class="circle glass" aria-label="Save original" title="Save original" onclick={download} disabled={downloading || sharing}>
            {#if downloading}<span class="spinner"></span>{:else}<Icon name="download" />{/if}
          </button>
        {:else}
          <a class="circle glass" href={originalUrl(item.id, true)} download={detail?.filename || ''} aria-label="Download original" title="Download original"><Icon name="download" /></a>
        {/if}
      {/if}
    </div>
  </footer>

  {#if info}
    <aside
      class="info"
      class:dragging={sheetDrag > 0}
      style:transform={sheetDrag > 0 ? `translate3d(0, ${sheetDrag}px, 0)` : null}
      aria-label="Photo details"
      ontouchstart={onSheetTouchStart}
      ontouchmove={onSheetTouchMove}
      ontouchend={onSheetTouchEnd}
      ontouchcancel={onSheetTouchEnd}
    >
      <div class="info-head">
        <h2>Info</h2>
        <button class="close" aria-label="Close info" onclick={() => toggleInfo(false)}><Icon name="close" size={18} /></button>
      </div>
      {#if !detail}
        <p class="muted pad">Loading…</p>
      {:else}
        <div class="card">
          {#if takenAt}
            <div class="row"><strong>{formatDateTimeLine(takenAt)}</strong></div>
          {/if}
          <div class="sub break">{detail.filename}</div>
          {#if detail.space}<div class="sub break">{detail.space.label}{detail.folder ? ` / ${detail.folder}` : ''}</div>{/if}
          {#if detail.tz_offset || detail.date_source === 'mtime' || detail.date_source === 'filename'}
            <div class="sub">{[detail.tz_offset ? `UTC${detail.tz_offset}` : '', detail.date_source === 'mtime' || detail.date_source === 'filename' ? 'Date taken from the file' : ''].filter(Boolean).join(' · ')}</div>
          {/if}
        </div>

        <div class="card">
          <div class="row">
            <strong class:dim={!detail.camera}>{detail.camera || 'No camera information'}</strong>
            {#if detail.ext}<span class="badge">{detail.ext.toUpperCase()}</span>{/if}
          </div>
          <div class="divider"></div>
          <div class="sub">{specs(detail)}</div>
        </div>

        {#if detail.lat != null}
          <div class="card map" role="button" tabindex="0" onclick={mapIt} onkeydown={(e) => e.key === 'Enter' && mapIt()}>
            <div class="mini" use:miniMap={[detail.lat, detail.lon]}></div>
            <div class="row place">
              <div>
                <strong>{detail.place?.label || `${detail.lat.toFixed(5)}, ${detail.lon.toFixed(5)}`}</strong>
                {#if detail.place?.admin1}<div class="sub">{detail.place.admin1}</div>{/if}
              </div>
              <Icon name="chevron" size={18} />
            </div>
          </div>
        {:else if detail.place}
          <div class="card">
            <div class="row place">
              <div>
                <strong>{detail.place.label}</strong>
                {#if detail.place.admin1}<div class="sub">{detail.place.admin1}</div>{/if}
              </div>
            </div>
          </div>
        {/if}

        {#if detail.kind === 'image' && !source.shared}
          <div class="card">
            <h3><Icon name="text" size={16} /> Text in Photo</h3>
            {#if detail.ocr_text}
              <p class="ocr">{#each ocrSegments as s, k (k)}{#if s.hit}<mark>{s.t}</mark>{:else}{s.t}{/if}{/each}</p>
            {:else if detail.ocr_status === 0}
              <p class="muted">Text recognition is still pending for this photo.</p>
            {:else}
              <p class="muted">No text found.</p>
            {/if}
          </div>
        {/if}
      {/if}
    </aside>
  {/if}

  {#if toast}<div class="toast glass" role="status">{toast}</div>{/if}
</div>

<style>
  .viewer {
    --glass-bg: rgba(255, 255, 255, 0.72);
    --glass-fg: #111114;
    --glass-line: rgba(0, 0, 0, 0.08);
    --glass-active: #111114;
    --glass-active-fg: #fff;
    --stage-bg: var(--bg);
    --top-h: 52px;
    position: fixed;
    inset: 0;
    z-index: 2000;
    color: var(--text);
    overscroll-behavior: contain;
    animation: fade-in 0.2s ease;
  }
  @media (prefers-color-scheme: dark) {
    :global(:root:not([data-theme='light'])) .viewer {
      --glass-bg: rgba(44, 44, 46, 0.6);
      --glass-fg: #fff;
      --glass-line: rgba(255, 255, 255, 0.1);
      --glass-active: #fff;
      --glass-active-fg: #000;
    }
  }
  .viewer.immersive {
    --stage-bg: #000;
  }
  @keyframes fade-in {
    from {
      opacity: 0;
    }
  }
  .backdrop {
    position: absolute;
    inset: 0;
    background: var(--stage-bg);
    transition: background-color 0.25s;
  }
  .stage {
    position: absolute;
    inset: 0;
    overflow: hidden;
    touch-action: none;
    user-select: none;
    -webkit-user-select: none;
    -webkit-touch-callout: none;
  }
  .stage.zoomed {
    cursor: grab;
  }
  .stage.text-cursor {
    cursor: text;
  }
  .stage.grabbing {
    cursor: grabbing;
  }
  .shift {
    position: absolute;
    inset: 0;
    transition: transform 0.32s cubic-bezier(0.2, 0.8, 0.2, 1);
  }
  .shift.still {
    transition: none;
  }
  .frame {
    position: absolute;
    inset: 0;
    transform-origin: center center;
  }
  .frame.animating {
    transition: transform 0.22s cubic-bezier(0.2, 0.8, 0.2, 1);
  }
  .frame.canvas-active {
    opacity: 0;
  }
  .zcanvas {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    visibility: hidden;
    z-index: 1;
  }
  .zcanvas.active {
    visibility: visible;
  }
  /* Every layer is the stage's size and letterboxes its content, so stills,
     the hi-res original and the Live video line up and always fit. */
  .frame > * {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    -webkit-touch-callout: none;
  }
  .frame > img {
    -webkit-user-drag: none;
  }
  .frame > img.ph.gone,
  .frame > img.full:not(.ready),
  .frame > img.hi:not(.ready),
  .stage.text-mode .frame > img {
    pointer-events: none;
  }
  @media (hover: none), (pointer: coarse) {
    .frame > img {
      pointer-events: none;
    }
  }
  .ph {
    filter: blur(12px);
    transform: scale(1.02);
  }
  .ph.gone {
    visibility: hidden;
    transition: visibility 0s 0.2s;
  }
  .full,
  .hi {
    z-index: 1;
    opacity: 0;
    transition: opacity 0.18s;
  }
  .hi {
    z-index: 2;
  }
  .full.ready,
  .hi.ready {
    opacity: 1;
  }
  .live {
    z-index: 3;
    background: transparent;
    pointer-events: none;
    opacity: 0;
    transition: opacity 0.15s;
  }
  .live.show {
    opacity: 1;
  }
  .clip {
    background: transparent;
  }

  /* --- glass controls ----------------------------------------------------- */
  .glass {
    background: var(--glass-bg);
    color: var(--glass-fg);
    -webkit-backdrop-filter: blur(24px) saturate(180%);
    backdrop-filter: blur(24px) saturate(180%);
    box-shadow:
      inset 0 0 0 0.5px var(--glass-line),
      0 6px 20px rgba(0, 0, 0, 0.12);
  }
  .circle {
    width: 44px;
    height: 44px;
    flex: none;
    display: grid;
    place-items: center;
    border-radius: 50%;
  }
  .circle:disabled {
    opacity: 0.6;
  }
  .hidden {
    opacity: 0 !important;
    pointer-events: none !important;
  }
  .hidden :global(*) {
    pointer-events: none !important;
  }
  .top,
  .toolbar,
  .livebtn,
  .pill,
  .bigplay,
  .vbar,
  .side,
  .strip {
    transition: opacity 0.2s;
    z-index: 2;
  }
  .top {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: center;
    gap: 10px;
    padding: max(10px, env(safe-area-inset-top)) max(16px, env(safe-area-inset-right)) 0 max(16px, env(safe-area-inset-left));
    pointer-events: none;
  }
  .top > button,
  .top .title,
  .top .slot > :global(*) {
    pointer-events: auto;
  }
  .slot {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 44px;
  }
  .slot.end {
    justify-content: flex-end;
  }
  .title {
    min-width: 0;
    max-width: calc(100vw - 150px);
    min-height: 44px;
    padding: 5px 20px;
    border-radius: 999px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    line-height: 1.2;
  }
  .title strong,
  .title span {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .title strong {
    font-size: 15px;
    font-weight: 600;
  }
  .title span {
    font-size: 12px;
    opacity: 0.75;
  }
  .livebtn {
    position: absolute;
    top: calc(max(10px, env(safe-area-inset-top)) + 56px);
    left: max(16px, env(safe-area-inset-left));
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 28px;
    padding: 0 11px 0 9px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.04em;
    touch-action: none;
    user-select: none;
    -webkit-user-select: none;
    -webkit-touch-callout: none;
    transition:
      opacity 0.2s,
      transform 0.12s,
      background-color 0.15s;
  }
  .livebtn.held {
    transform: scale(0.94);
  }
  .livebtn.on {
    background: var(--glass-active);
    color: var(--glass-active-fg);
  }
  .pill {
    position: absolute;
    top: calc(max(10px, env(safe-area-inset-top)) + 56px);
    left: max(16px, env(safe-area-inset-left));
    width: 40px;
    height: 30px;
    display: grid;
    place-items: center;
    border-radius: 999px;
  }

  /* --- video controls --------------------------------------------------- */
  .bigplay {
    position: absolute;
    left: 50%;
    top: 50%;
    width: 72px;
    height: 72px;
    margin: -36px 0 0 -36px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    padding-left: 4px;
  }
  .buffering {
    position: absolute;
    left: 50%;
    top: 50%;
    margin: -10px 0 0 -10px;
    z-index: 2;
    color: #fff;
    pointer-events: none;
    filter: drop-shadow(0 1px 3px rgba(0, 0, 0, 0.5));
  }
  .vbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: calc(max(12px, env(safe-area-inset-bottom)) + 112px);
    max-width: 760px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 max(16px, env(safe-area-inset-right)) 0 max(16px, env(safe-area-inset-left));
    pointer-events: none;
  }
  .vbar > * {
    pointer-events: auto;
  }
  .vplay {
    padding-left: 2px;
  }
  .vtrack {
    flex: 1;
    min-width: 0;
    height: 44px;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 16px;
    border-radius: 999px;
  }
  .vtime {
    flex: none;
    min-width: 34px;
    font-size: 12px;
    font-weight: 500;
    font-variant-numeric: tabular-nums;
    text-align: center;
    opacity: 0.85;
  }
  .track {
    position: relative;
    flex: 1;
    height: 32px;
    display: flex;
    align-items: center;
    cursor: pointer;
    touch-action: none;
  }
  .track:focus-visible {
    outline: none;
  }
  .rail {
    width: 100%;
    height: 4px;
    border-radius: 3px;
    background: rgba(127, 127, 127, 0.35);
    overflow: hidden;
    transition: height 0.15s;
  }
  .fill {
    height: 100%;
    background: currentColor;
  }
  .knob {
    position: absolute;
    top: 50%;
    width: 14px;
    height: 14px;
    margin: -7px 0 0 -7px;
    border-radius: 50%;
    background: currentColor;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);
    transform: scale(0);
    transition: transform 0.15s;
  }
  .track.active .rail,
  .track:focus-visible .rail {
    height: 6px;
  }
  .track.active .knob,
  .track:focus-visible .knob {
    transform: scale(1);
  }
  @media (hover: hover) {
    .track:hover .knob {
      transform: scale(1);
    }
  }

  .side {
    position: absolute;
    top: 50%;
    margin-top: -22px;
  }
  .side.prev {
    left: max(16px, env(safe-area-inset-left));
  }
  .side.next {
    right: max(16px, env(safe-area-inset-right));
  }

  /* --- filmstrip -------------------------------------------------------- */
  .strip {
    position: absolute;
    left: 0;
    right: 0;
    bottom: calc(max(12px, env(safe-area-inset-bottom)) + 62px);
    height: 40px;
    overflow-x: auto;
    overflow-y: hidden;
    scrollbar-width: none;
    touch-action: pan-x;
    overscroll-behavior-x: contain;
  }
  .strip::-webkit-scrollbar {
    display: none;
  }
  .strip-track {
    position: relative;
    height: 100%;
  }
  .th {
    position: absolute;
    top: 0;
    height: 100%;
    padding: 0;
    overflow: hidden;
    background: var(--placeholder);
    transition:
      left 0.2s ease,
      width 0.2s ease;
  }
  .th img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
    pointer-events: none;
  }
  .th.cur {
    border-radius: 3px;
  }

  /* --- toolbar ---------------------------------------------------------- */
  .toolbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 0 max(16px, env(safe-area-inset-right)) max(12px, env(safe-area-inset-bottom)) max(16px, env(safe-area-inset-left));
    z-index: 4;
    pointer-events: none;
  }
  .toolbar .capsule,
  .toolbar .slot > :global(*) {
    pointer-events: auto;
  }
  .center {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .capsule {
    display: flex;
    align-items: center;
    height: 50px;
    padding: 0 6px;
    gap: 4px;
    border-radius: 999px;
  }
  .cbtn,
  .pct {
    height: 40px;
    display: grid;
    place-items: center;
    border-radius: 999px;
    color: inherit;
  }
  .cbtn {
    width: 44px;
  }
  .cbtn:disabled {
    opacity: 0.35;
    cursor: default;
  }
  .cbtn.active {
    background: var(--glass-active);
    color: var(--glass-active-fg);
  }
  .pct {
    min-width: 54px;
    padding: 0 6px;
    font-size: 13px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .zoom {
    height: 50px;
  }
  .desk {
    display: none !important;
  }
  @media (hover: hover) and (pointer: fine) {
    .circle.desk {
      display: grid !important;
    }
    .zoom.desk {
      display: flex !important;
    }
    .cbtn:not(:disabled):not(.active):hover,
    .pct:hover {
      background: rgba(127, 127, 127, 0.18);
    }
  }
  .spinner {
    width: 20px;
    height: 20px;
    border-radius: 50%;
    border: 2px solid currentColor;
    border-right-color: transparent;
    animation: spin 0.8s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
  .toast {
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    z-index: 7;
    padding: 10px 18px;
    border-radius: 999px;
    font-size: 14px;
    font-weight: 500;
    white-space: nowrap;
    animation: fade-in 0.15s ease;
  }

  /* --- details ---------------------------------------------------------- */
  .info {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 56%;
    overflow-y: auto;
    overscroll-behavior: contain;
    z-index: 3;
    padding: 14px max(16px, env(safe-area-inset-right)) calc(max(12px, env(safe-area-inset-bottom)) + 76px) max(16px, env(safe-area-inset-left));
    background: var(--bg-grouped);
    color: var(--text);
    animation: sheet-up 0.32s cubic-bezier(0.2, 0.8, 0.2, 1);
    transition: transform 0.25s cubic-bezier(0.2, 0.8, 0.2, 1);
  }
  .info.dragging {
    transition: none;
  }
  @keyframes sheet-up {
    from {
      transform: translateY(100%);
    }
  }
  .info-head {
    display: none;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;
  }
  .info-head h2 {
    margin: 0;
    font-size: 20px;
  }
  .close {
    width: 30px;
    height: 30px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    background: var(--fill);
    color: var(--text-secondary);
  }
  @media (min-width: 900px) {
    .info {
      left: auto;
      top: calc(max(10px, env(safe-area-inset-top)) + 54px);
      right: max(16px, env(safe-area-inset-right));
      bottom: calc(max(12px, env(safe-area-inset-bottom)) + 62px);
      width: 360px;
      height: auto;
      padding: 14px 14px 18px;
      border-radius: 18px;
      box-shadow: 0 10px 40px rgba(0, 0, 0, 0.35);
      animation: fade-in 0.2s ease;
    }
    .info-head {
      display: flex;
    }
  }
  .card {
    background: var(--bg-elevated);
    border-radius: 22px;
    padding: 14px 18px;
    margin-bottom: 12px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .row strong {
    font-size: 16px;
    font-weight: 500;
    min-width: 0;
  }
  .dim {
    color: var(--text-secondary);
  }
  .sub {
    font-size: 14px;
    color: var(--text-secondary);
  }
  .break {
    overflow-wrap: anywhere;
  }
  .badge {
    flex: none;
    padding: 3px 9px;
    border-radius: 999px;
    background: var(--fill);
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.03em;
  }
  .divider {
    height: 0.5px;
    margin: 9px -18px;
    background: var(--separator);
  }
  .card.map {
    padding: 0;
    overflow: hidden;
    cursor: pointer;
    gap: 0;
  }
  .mini {
    height: 150px;
    pointer-events: none;
    background: var(--map-bg);
  }
  .mini :global(.leaflet-control-attribution) {
    font-size: 9px;
  }
  .place {
    padding: 12px 14px 12px 18px;
  }
  .place :global(svg) {
    flex: none;
    color: var(--text-secondary);
  }
  h3 {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0 0 6px;
    font-size: 14px;
    color: var(--text-secondary);
    font-weight: 600;
  }
  .ocr {
    margin: 0;
    white-space: pre-wrap;
    font-size: 15px;
    line-height: 1.45;
  }
  mark {
    background: var(--highlight);
    color: inherit;
    border-radius: 3px;
    padding: 0 1px;
  }
  .muted {
    color: var(--text-secondary);
    font-size: 14px;
    margin: 0;
  }
  .pad {
    padding: 8px 4px;
  }
</style>
