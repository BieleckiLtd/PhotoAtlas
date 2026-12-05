// iOS Live Text-style geometry, hit-testing, reading-order, and selection engine
// for OCR quads stored as [text, x1, y1, x2, y2, x3, y3, x4, y4] (normalized [0..1]).

let measureCtx = null;

function getMeasureCtx() {
  if (measureCtx !== null) return measureCtx;
  if (typeof document === 'undefined') {
    measureCtx = false;
    return false;
  }
  try {
    const c = document.createElement('canvas');
    const ctx = c.getContext('2d');
    if (ctx) {
      ctx.font = '100px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
      measureCtx = ctx;
      return ctx;
    }
  } catch {
    /* fallback to heuristic widths */
  }
  measureCtx = false;
  return false;
}

function charWeight(ch) {
  if (ch === ' ') return 0.42;
  if ("ilI1!|.,;:'`´".includes(ch)) return 0.45;
  if ('fjrt()-/\\[]{}'.includes(ch)) return 0.6;
  if ('MW@%#&'.includes(ch)) return 1.45;
  if ('mwGOQABCDHKNPRUVXYZ'.includes(ch)) return 1.15;
  return 1.0;
}

/**
 * Proportional cumulative character boundary fractions in [0..1] (length = text.length + 1).
 */
export function measureOffsets(text) {
  const n = text.length;
  const out = new Array(n + 1);
  out[0] = 0;
  if (n === 0) return out;

  const ctx = getMeasureCtx();
  if (ctx) {
    const total = ctx.measureText(text).width;
    if (total > 0) {
      let prev = 0;
      for (let k = 1; k < n; k++) {
        const w = ctx.measureText(text.slice(0, k)).width / total;
        const clamped = Math.min(1, Math.max(prev, w));
        out[k] = clamped;
        prev = clamped;
      }
      out[n] = 1;
      return out;
    }
  }

  let sum = 0;
  const cum = new Array(n + 1);
  cum[0] = 0;
  for (let k = 0; k < n; k++) {
    sum += charWeight(text[k]);
    cum[k + 1] = sum;
  }
  for (let k = 1; k < n; k++) out[k] = sum > 0 ? cum[k] / sum : k / n;
  out[n] = 1;
  return out;
}

/**
 * Parse raw backend ocr_boxes into reading-order lines with row grouping and character offsets.
 */
export function parseOcrBoxes(rawBoxes) {
  if (!Array.isArray(rawBoxes) || rawBoxes.length === 0) return [];
  const items = [];
  for (const entry of rawBoxes) {
    if (!Array.isArray(entry) || entry.length < 9) continue;
    const text = typeof entry[0] === 'string' ? entry[0].trim() : '';
    if (!text) continue;
    const coords = entry.slice(1, 9).map(Number);
    if (!coords.every(Number.isFinite)) continue;
    const [x1, y1, x2, y2, x3, y3, x4, y4] = coords;
    const nw = (Math.hypot(x2 - x1, y2 - y1) + Math.hypot(x3 - x4, y3 - y4)) / 2;
    const nh = (Math.hypot(x4 - x1, y4 - y1) + Math.hypot(x3 - x2, y3 - y2)) / 2;
    if (nw < 1e-4 || nh < 1e-4) continue;
    items.push({
      text,
      x1, y1, x2, y2, x3, y3, x4, y4,
      nx: (x1 + x2 + x3 + x4) / 4,
      ny: (y1 + y2 + y3 + y4) / 4,
      nw,
      nh,
      minX: Math.min(x1, x2, x3, x4),
      maxX: Math.max(x1, x2, x3, x4),
    });
  }
  if (items.length === 0) return [];

  // Group into visual rows: boxes at nearly the same vertical center that do not
  // overlap horizontally belong to the same row (e.g. "SIZE: 40.6X61" + "SKU CODE: 817310").
  items.sort((a, b) => a.ny - b.ny || a.nx - b.nx);
  const rows = [];
  for (const box of items) {
    let placed = false;
    for (let r = rows.length - 1; r >= 0; r--) {
      const row = rows[r];
      const tol = Math.max(row.avgH, box.nh) * 0.55;
      if (Math.abs(box.ny - row.avgY) > tol) continue;
      const overlapsHoriz = row.boxes.some((other) => {
        const overlap = Math.min(box.maxX, other.maxX) - Math.max(box.minX, other.minX);
        const minW = Math.min(box.maxX - box.minX, other.maxX - other.minX);
        return minW > 0 && overlap > minW * 0.25;
      });
      if (overlapsHoriz) continue;
      row.boxes.push(box);
      const n = row.boxes.length;
      row.avgY = (row.avgY * (n - 1) + box.ny) / n;
      row.avgH = (row.avgH * (n - 1) + box.nh) / n;
      placed = true;
      break;
    }
    if (!placed) rows.push({ avgY: box.ny, avgH: box.nh, boxes: [box] });
  }

  rows.sort((a, b) => a.avgY - b.avgY);
  const out = [];
  for (let rowIdx = 0; rowIdx < rows.length; rowIdx++) {
    rows[rowIdx].boxes.sort((a, b) => a.nx - b.nx);
    for (const box of rows[rowIdx].boxes) {
      out.push({
        index: out.length,
        row: rowIdx,
        text: box.text,
        x1: box.x1, y1: box.y1,
        x2: box.x2, y2: box.y2,
        x3: box.x3, y3: box.y3,
        x4: box.x4, y4: box.y4,
        offsets: measureOffsets(box.text),
      });
    }
  }
  return out;
}

/**
 * Project parsed OCR lines into stage CSS pixel coordinates for the current image rect.
 */
export function layoutLines(parsedLines, rect) {
  if (!parsedLines.length || !rect || rect.width <= 0 || rect.height <= 0) return [];
  const { left, top, width, height } = rect;
  return parsedLines.map((ln) => {
    const p1x = left + ln.x1 * width;
    const p1y = top + ln.y1 * height;
    const p2x = left + ln.x2 * width;
    const p2y = top + ln.y2 * height;
    const p3x = left + ln.x3 * width;
    const p3y = top + ln.y3 * height;
    const p4x = left + ln.x4 * width;
    const p4y = top + ln.y4 * height;

    const mlx = (p1x + p4x) / 2;
    const mly = (p1y + p4y) / 2;
    const mrx = (p2x + p3x) / 2;
    const mry = (p2y + p3y) / 2;

    const cx = (mlx + mrx) / 2;
    const cy = (mly + mry) / 2;
    const w = Math.max(1, Math.hypot(mrx - mlx, mry - mly));
    const h = Math.max(1, (Math.hypot(p4x - p1x, p4y - p1y) + Math.hypot(p3x - p2x, p3y - p2y)) / 2);
    const angle = Math.atan2(mry - mly, mrx - mlx);
    return {
      index: ln.index,
      row: ln.row,
      text: ln.text,
      offsets: ln.offsets,
      cx,
      cy,
      w,
      h,
      angle,
      cos: Math.cos(angle),
      sin: Math.sin(angle),
    };
  });
}

export function pointInLineLocal(line, px, py) {
  const dx = px - line.cx;
  const dy = py - line.cy;
  return {
    lx: dx * line.cos + dy * line.sin,
    ly: -dx * line.sin + dy * line.cos,
  };
}

export function localToStage(line, lx, ly) {
  return {
    x: line.cx + lx * line.cos - ly * line.sin,
    y: line.cy + lx * line.sin + ly * line.cos,
  };
}

function clamp01(v) {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

export function charIndexAt(line, t) {
  const u = clamp01(t);
  const n = line.text.length;
  if (n <= 1) return 0;
  for (let k = 0; k < n; k++) {
    if (u <= line.offsets[k + 1]) return k;
  }
  return n - 1;
}

export function caretOffsetAt(line, t) {
  const u = clamp01(t);
  const offsets = line.offsets;
  let best = 0;
  let bestDist = Infinity;
  for (let k = 0; k < offsets.length; k++) {
    const d = Math.abs(u - offsets[k]);
    if (d < bestDist) {
      bestDist = d;
      best = k;
    }
  }
  return best;
}

/**
 * Hit-test stage point (px, py) against laid-out OCR lines with generous slop (CSS px).
 */
export function hitTestLine(lines, px, py, slop = 14) {
  let best = null;
  for (const line of lines) {
    const { lx, ly } = pointInLineLocal(line, px, py);
    const ex = Math.max(0, Math.abs(lx) - line.w / 2);
    const ey = Math.max(0, Math.abs(ly) - line.h / 2);
    const dist = Math.hypot(ex, ey);
    if (dist > slop) continue;
    const area = line.w * line.h;
    if (
      !best ||
      dist < best.dist - 0.5 ||
      (Math.abs(dist - best.dist) <= 0.5 && area < best.area)
    ) {
      const t = clamp01((lx + line.w / 2) / line.w);
      best = {
        lineIndex: line.index,
        charIndex: charIndexAt(line, t),
        caretOffset: caretOffsetAt(line, t),
        dist,
        area,
      };
    }
  }
  return best;
}

/**
 * Map any stage point (px, py) to the nearest caret { line, offset }.
 * Prefers staying on the same vertical band when dragging left/right past line ends.
 */
export function nearestCaret(lines, px, py) {
  if (!lines.length) return null;
  let best = null;
  for (const line of lines) {
    const { lx, ly } = pointInLineLocal(line, px, py);
    const ex = Math.max(0, Math.abs(lx) - line.w / 2);
    const ey = Math.max(0, Math.abs(ly) - line.h * 0.6);
    const score = Math.hypot(ex, ey * 2.2);
    if (!best || score < best.score) {
      const t = clamp01((lx + line.w / 2) / line.w);
      best = {
        line: line.index,
        offset: caretOffsetAt(line, t),
        score,
      };
    }
  }
  return best ? { line: best.line, offset: best.offset } : null;
}

const LEAD_PUNCT = new Set(['(', '[', '{', '"', "'", '«', '„', '“', '‘', ',', ';', ':']);
const TRAIL_PUNCT = new Set([')', ']', '}', '"', "'", '»', '”', '’', ',', ';', ':', '!', '?', '.']);

/**
 * Find a smart word span { start, end } containing charIndex in text.
 * Keeps prices/codes like "£52.28", "40.6X61", "2024/03" intact while stripping
 * outer wrapper punctuation like trailing ":" or surrounding parentheses.
 */
export function wordBoundsAt(text, charIndex) {
  const n = text.length;
  if (n === 0) return { start: 0, end: 0 };
  let idx = Math.min(n - 1, Math.max(0, charIndex));

  // If landed on whitespace, snap to nearest non-whitespace character.
  if (/\s/.test(text[idx])) {
    let left = idx - 1;
    let right = idx + 1;
    while (left >= 0 || right < n) {
      if (right < n && !/\s/.test(text[right])) {
        idx = right;
        break;
      }
      if (left >= 0 && !/\s/.test(text[left])) {
        idx = left;
        break;
      }
      left--;
      right++;
    }
    if (/\s/.test(text[idx])) return { start: 0, end: n };
  }

  let start = idx;
  let end = idx + 1;
  while (start > 0 && !/\s/.test(text[start - 1])) start--;
  while (end < n && !/\s/.test(text[end])) end++;

  // Trim outer wrapper punctuation without collapsing the token to empty.
  let s = start;
  let e = end;
  while (s < e - 1 && LEAD_PUNCT.has(text[s])) s++;
  while (e > s + 1 && TRAIL_PUNCT.has(text[e - 1])) e--;
  return { start: s, end: e };
}

export function compareCaret(a, b) {
  if (a.line !== b.line) return a.line - b.line;
  return a.offset - b.offset;
}

export function normalizeSelection(anchor, focus) {
  if (!anchor || !focus) return null;
  if (compareCaret(anchor, focus) <= 0) {
    return { start: anchor, end: focus };
  }
  return { start: focus, end: anchor };
}

export function isEmptySelection(sel) {
  return !sel || compareCaret(sel.start, sel.end) === 0;
}

export function fullSelection(lines) {
  if (!lines.length) return null;
  const last = lines[lines.length - 1];
  return {
    start: { line: 0, offset: 0 },
    end: { line: last.index, offset: last.text.length },
  };
}

export function isAllSelected(lines, sel) {
  if (!lines.length || !sel) return false;
  const last = lines[lines.length - 1];
  return (
    sel.start.line === 0 &&
    sel.start.offset === 0 &&
    sel.end.line === last.index &&
    sel.end.offset === last.text.length
  );
}

/**
 * Extract selected text (or all text if sel is null) in reading order.
 * Boxes on the same visual row join with ' '; new rows join with '\n'.
 */
export function extractText(lines, sel = null) {
  if (!lines.length) return '';
  const range = sel || fullSelection(lines);
  if (!range || isEmptySelection(range)) return '';

  const chunks = [];
  let prevRow = null;
  for (let idx = range.start.line; idx <= range.end.line; idx++) {
    const ln = lines[idx];
    if (!ln) continue;
    const from = idx === range.start.line ? range.start.offset : 0;
    const to = idx === range.end.line ? range.end.offset : ln.text.length;
    const slice = ln.text.slice(from, to);
    if (!slice) continue;
    if (chunks.length > 0) {
      chunks.push(ln.row === prevRow ? ' ' : '\n');
    }
    chunks.push(slice);
    prevRow = ln.row;
  }
  return chunks.join('');
}

/**
 * Compute screen-space segments, start/end lollipop handle positions, and bounding box.
 */
export function selectionGeometry(lines, sel) {
  if (!lines.length || isEmptySelection(sel)) return null;

  const segments = [];
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  const includePoint = (pt) => {
    if (pt.x < minX) minX = pt.x;
    if (pt.y < minY) minY = pt.y;
    if (pt.x > maxX) maxX = pt.x;
    if (pt.y > maxY) maxY = pt.y;
  };

  let firstSeg = null;
  let lastSeg = null;

  for (let idx = sel.start.line; idx <= sel.end.line; idx++) {
    const ln = lines[idx];
    if (!ln) continue;
    const from = idx === sel.start.line ? sel.start.offset : 0;
    const to = idx === sel.end.line ? sel.end.offset : ln.text.length;
    if (to <= from) continue;
    const t0 = ln.offsets[from] ?? 0;
    const t1 = ln.offsets[to] ?? 1;
    if (t1 <= t0) continue;

    const lx0 = -ln.w / 2 + t0 * ln.w;
    const lx1 = -ln.w / 2 + t1 * ln.w;
    const halfH = ln.h / 2;
    const c1 = localToStage(ln, lx0, -halfH);
    const c2 = localToStage(ln, lx1, -halfH);
    const c3 = localToStage(ln, lx1, halfH);
    const c4 = localToStage(ln, lx0, halfH);
    includePoint(c1);
    includePoint(c2);
    includePoint(c3);
    includePoint(c4);

    if (!firstSeg) firstSeg = { ln, offset: from, lx: lx0 };
    lastSeg = { ln, offset: to, lx: lx1 };

    segments.push({
      lineIndex: idx,
      cx: (c1.x + c3.x) / 2,
      cy: (c1.y + c3.y) / 2,
      w: lx1 - lx0,
      h: ln.h,
      angle: ln.angle,
    });
  }

  if (!segments.length || !firstSeg || !lastSeg) return null;

  const startCenter = localToStage(firstSeg.ln, firstSeg.lx, 0);
  const endCenter = localToStage(lastSeg.ln, lastSeg.lx, 0);

  return {
    segments,
    startHandle: {
      x: startCenter.x,
      y: startCenter.y,
      h: firstSeg.ln.h,
      angle: firstSeg.ln.angle,
      line: firstSeg.ln.index,
      offset: firstSeg.offset,
    },
    endHandle: {
      x: endCenter.x,
      y: endCenter.y,
      h: lastSeg.ln.h,
      angle: lastSeg.ln.angle,
      line: lastSeg.ln.index,
      offset: lastSeg.offset,
    },
    bounds: { minX, minY, maxX, maxY },
  };
}
