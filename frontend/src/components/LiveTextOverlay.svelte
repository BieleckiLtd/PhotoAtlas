<script>
  import Icon from './Icon.svelte';

  let {
    lines = [],
    imgRect = null,
    sw = 0,
    sh = 0,
    geom = null,
    allSelected = false,
    dragging = false,
    chrome = true,
    hasStrip = false,
    onHandleDown,
    onHandleMove,
    onHandleUp,
    onCopy,
    onSelectAll,
    onCopyAll,
  } = $props();

  const maskId = `lt-mask-${Math.random().toString(36).slice(2, 9)}`;
  let menuEl = $state(null);

  const RAD2DEG = 180 / Math.PI;

  function padFor(h) {
    return {
      x: Math.max(3, Math.min(8, h * 0.16)),
      y: Math.max(2, Math.min(5, h * 0.12)),
      r: Math.max(4, Math.min(8, h * 0.22)),
    };
  }

  // Smart placement for the floating Copy | Select All callout pill:
  // prefer above the selection (clearing the top lollipop dot), else below it.
  const menuPos = $derived.by(() => {
    if (!geom || dragging || !sw || !sh) return null;
    const { minX, minY, maxX, maxY } = geom.bounds;
    const mw = menuEl?.offsetWidth || (allSelected ? 88 : 196);
    const mh = 44;
    const pad = 16;
    const topSafe = chrome ? 72 : 20;
    const bottomSafe = chrome ? (hasStrip ? 124 : 84) : 74;

    const midX = (minX + maxX) / 2;
    const left = Math.min(sw - pad - mw / 2, Math.max(pad + mw / 2, midX));

    const above = minY - 22 - mh;
    const below = maxY + 22;
    let top;
    if (above >= topSafe) {
      top = above;
    } else if (below + mh <= sh - bottomSafe) {
      top = below;
    } else {
      top = Math.min(sh - bottomSafe - mh, Math.max(topSafe, above));
    }
    return { left, top };
  });

  function startHandlePointer(kind, e) {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    e.stopPropagation();
    e.preventDefault();
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* synthetic or already-released pointer */
    }
    onHandleDown?.(kind, e);
  }
</script>

{#if imgRect && sw > 0 && sh > 0}
  <svg class="lt-svg" viewBox={`0 0 ${sw} ${sh}`} width={sw} height={sh} aria-hidden="true">
    <defs>
      <mask id={maskId}>
        <rect x={imgRect.left} y={imgRect.top} width={imgRect.width} height={imgRect.height} fill="white" />
        {#each lines as ln (ln.index)}
          {@const p = padFor(ln.h)}
          <rect
            x={-ln.w / 2 - p.x}
            y={-ln.h / 2 - p.y}
            width={ln.w + p.x * 2}
            height={ln.h + p.y * 2}
            rx={p.r}
            fill="black"
            transform={`translate(${ln.cx} ${ln.cy}) rotate(${ln.angle * RAD2DEG})`}
          />
        {/each}
      </mask>
    </defs>

    <!-- Soft scrim dims the photo outside detected text so selectable lines pop like iOS Live Text. -->
    <rect
      x={imgRect.left}
      y={imgRect.top}
      width={imgRect.width}
      height={imgRect.height}
      fill="rgba(0, 0, 0, 0.28)"
      mask={`url(#${maskId})`}
    />

    <!-- Subtle highlight on each detected text box so lines remain visible on dark photos too. -->
    {#each lines as ln (ln.index)}
      {@const p = padFor(ln.h)}
      <rect
        x={-ln.w / 2 - p.x}
        y={-ln.h / 2 - p.y}
        width={ln.w + p.x * 2}
        height={ln.h + p.y * 2}
        rx={p.r}
        fill="rgba(255, 255, 255, 0.12)"
        stroke="rgba(255, 255, 255, 0.24)"
        stroke-width="1"
        transform={`translate(${ln.cx} ${ln.cy}) rotate(${ln.angle * RAD2DEG})`}
      />
    {/each}

    <!-- Selected character highlight strips -->
    {#if geom}
      {#each geom.segments as seg (seg.lineIndex)}
        <rect
          x={-seg.w / 2}
          y={-seg.h / 2 - 1}
          width={seg.w}
          height={seg.h + 2}
          rx={Math.min(4, Math.max(2, seg.h * 0.15))}
          fill="rgba(10, 132, 255, 0.36)"
          transform={`translate(${seg.cx} ${seg.cy}) rotate(${seg.angle * RAD2DEG})`}
        />
      {/each}
    {/if}
  </svg>
{/if}

{#if geom}
  <!-- Start handle: blue vertical caret with circular dot at the top -->
  <div
    class="lt-handle start"
    role="slider"
    tabindex="-1"
    aria-label="Selection start"
    aria-valuenow={geom.startHandle.offset}
    style={`--h:${Math.max(14, geom.startHandle.h)}px;transform:translate3d(${geom.startHandle.x}px, ${geom.startHandle.y}px, 0) rotate(${geom.startHandle.angle}rad)`}
    onpointerdown={(e) => startHandlePointer('start', e)}
    onpointermove={(e) => onHandleMove?.(e)}
    onpointerup={(e) => onHandleUp?.(e)}
    onpointercancel={(e) => onHandleUp?.(e)}
    onlostpointercapture={(e) => onHandleUp?.(e)}
    oncontextmenu={(e) => e.preventDefault()}
  >
    <span class="bar"></span>
    <span class="dot"></span>
  </div>

  <!-- End handle: blue vertical caret with circular dot at the bottom -->
  <div
    class="lt-handle end"
    role="slider"
    tabindex="-1"
    aria-label="Selection end"
    aria-valuenow={geom.endHandle.offset}
    style={`--h:${Math.max(14, geom.endHandle.h)}px;transform:translate3d(${geom.endHandle.x}px, ${geom.endHandle.y}px, 0) rotate(${geom.endHandle.angle}rad)`}
    onpointerdown={(e) => startHandlePointer('end', e)}
    onpointermove={(e) => onHandleMove?.(e)}
    onpointerup={(e) => onHandleUp?.(e)}
    onpointercancel={(e) => onHandleUp?.(e)}
    onlostpointercapture={(e) => onHandleUp?.(e)}
    oncontextmenu={(e) => e.preventDefault()}
  >
    <span class="bar"></span>
    <span class="dot"></span>
  </div>
{/if}

{#if menuPos}
  <div
    class="lt-menu lt-glass"
    role="toolbar"
    tabindex="-1"
    aria-label="Text selection actions"
    bind:this={menuEl}
    style:left={`${menuPos.left}px`}
    style:top={`${menuPos.top}px`}
    onpointerdown={(e) => e.stopPropagation()}
  >
    <button type="button" class="lt-mbtn" onclick={onCopy}>Copy</button>
    {#if !allSelected}
      <span class="lt-sep" aria-hidden="true"></span>
      <button type="button" class="lt-mbtn" onclick={onSelectAll}>Select All</button>
    {/if}
  </div>
{/if}

<button
  type="button"
  class="lt-copy-all lt-glass"
  class:chrome
  class:strip={chrome && hasStrip}
  aria-label="Copy all text in photo"
  onpointerdown={(e) => e.stopPropagation()}
  onclick={onCopyAll}
>
  <Icon name="copy" size={16} />
  <span>Copy All</span>
</button>

<style>
  .lt-svg {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    z-index: 1;
    animation: lt-fade 0.16s ease-out;
  }
  @keyframes lt-fade {
    from {
      opacity: 0;
    }
  }

  .lt-handle {
    position: absolute;
    left: 0;
    top: 0;
    width: 36px;
    height: calc(var(--h) + 40px);
    margin-top: calc((var(--h) + 40px) / -2);
    transform-origin: var(--bar-x) 50%;
    z-index: 5;
    pointer-events: auto;
    touch-action: none;
    user-select: none;
    -webkit-user-select: none;
    -webkit-touch-callout: none;
    cursor: ew-resize;
  }
  /* Bias hit targets outward so start & end handles never overlap on short words. */
  .lt-handle.start {
    margin-left: -26px;
    --bar-x: 26px;
  }
  .lt-handle.end {
    margin-left: -10px;
    --bar-x: 10px;
  }
  .lt-handle .bar {
    position: absolute;
    left: var(--bar-x);
    top: 50%;
    width: 2.5px;
    height: calc(var(--h) + 4px);
    margin-left: -1.25px;
    margin-top: calc((var(--h) + 4px) / -2);
    border-radius: 2px;
    background: var(--accent, #0a84ff);
    box-shadow: 0 0 2px rgba(0, 0, 0, 0.35);
    pointer-events: none;
  }
  .lt-handle .dot {
    position: absolute;
    left: var(--bar-x);
    width: 12px;
    height: 12px;
    margin-left: -6px;
    border-radius: 50%;
    background: var(--accent, #0a84ff);
    box-shadow:
      0 0 0 1.5px rgba(255, 255, 255, 0.85),
      0 1px 4px rgba(0, 0, 0, 0.4);
    pointer-events: none;
  }
  .lt-handle.start .dot {
    top: calc(50% - var(--h) / 2 - 11px);
  }
  .lt-handle.end .dot {
    top: calc(50% + var(--h) / 2 - 1px);
  }

  .lt-glass {
    background: rgba(246, 246, 248, 0.9);
    color: #111114;
    -webkit-backdrop-filter: blur(24px) saturate(180%);
    backdrop-filter: blur(24px) saturate(180%);
    box-shadow:
      inset 0 0 0 0.5px rgba(0, 0, 0, 0.08),
      0 8px 28px rgba(0, 0, 0, 0.24);
  }
  @media (prefers-color-scheme: dark) {
    :global(:root:not([data-theme='light'])) .lt-glass {
      background: rgba(48, 48, 52, 0.88);
      color: #fff;
      box-shadow:
        inset 0 0 0 0.5px rgba(255, 255, 255, 0.14),
        0 8px 28px rgba(0, 0, 0, 0.45);
    }
  }

  .lt-menu {
    position: absolute;
    z-index: 6;
    transform: translateX(-50%);
    height: 44px;
    padding: 0 6px;
    border-radius: 999px;
    display: inline-flex;
    align-items: center;
    pointer-events: auto;
    user-select: none;
    -webkit-user-select: none;
    animation: lt-pop 0.14s cubic-bezier(0.2, 0.8, 0.2, 1);
  }
  @keyframes lt-pop {
    from {
      opacity: 0;
      transform: translateX(-50%) scale(0.92);
    }
  }
  .lt-mbtn {
    height: 36px;
    padding: 0 16px;
    border-radius: 999px;
    font-size: 15px;
    font-weight: 500;
    white-space: nowrap;
    color: inherit;
  }
  .lt-mbtn:active {
    background: rgba(127, 127, 127, 0.22);
  }
  @media (hover: hover) {
    .lt-mbtn:hover {
      background: rgba(127, 127, 127, 0.14);
    }
  }
  .lt-sep {
    width: 1px;
    height: 20px;
    background: rgba(127, 127, 127, 0.3);
    flex: none;
  }

  .lt-copy-all {
    position: absolute;
    left: max(16px, env(safe-area-inset-left));
    bottom: calc(max(16px, env(safe-area-inset-bottom)) + 6px);
    z-index: 5;
    height: 40px;
    padding: 0 15px;
    border-radius: 999px;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-size: 14px;
    font-weight: 500;
    pointer-events: auto;
    user-select: none;
    -webkit-user-select: none;
    transition: bottom 0.2s ease;
    animation: lt-fade 0.16s ease-out;
  }
  .lt-copy-all.chrome {
    bottom: calc(max(12px, env(safe-area-inset-bottom)) + 72px);
  }
  .lt-copy-all.strip {
    bottom: calc(max(12px, env(safe-area-inset-bottom)) + 114px);
  }
  .lt-copy-all:active {
    transform: scale(0.96);
  }
</style>
