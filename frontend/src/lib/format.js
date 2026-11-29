// Formatting + diacritic-insensitive highlighting helpers.

// Timestamps are stored as local wall-clock time; we parse them as UTC and
// format in UTC so the displayed time is exactly what the camera recorded.
export function itemDate(it) {
  if (it.t) return new Date(`${it.t}Z`);
  if (it.ts) return new Date(it.ts * 1000);
  return null;
}

const fmtCache = new Map();
function fmt(opts) {
  const key = JSON.stringify(opts);
  if (!fmtCache.has(key)) fmtCache.set(key, new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', ...opts }));
  return fmtCache.get(key);
}

export const formatMonth = (d) => fmt({ month: 'long', year: 'numeric' }).format(d);
export const formatDay = (d) => fmt({ weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }).format(d);
export const formatShortDate = (d) => fmt({ day: 'numeric', month: 'short', year: 'numeric' }).format(d);
export const formatTime = (d) => fmt({ hour: '2-digit', minute: '2-digit' }).format(d);
export const formatWeekday = (d) => fmt({ weekday: 'long' }).format(d);
export const formatLongDate = (d) => fmt({ day: 'numeric', month: 'long', year: 'numeric' }).format(d);

// iOS Photos style day title: "Today", "Yesterday", a weekday within the last week, else the date.
export function formatRelativeDay(d) {
  const now = new Date();
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const day = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
  const diff = Math.round((today - day) / 86400000);
  if (diff === 0) return 'Today';
  if (diff === 1) return 'Yesterday';
  if (diff > 1 && diff < 7) return formatWeekday(d);
  return formatLongDate(d);
}

// "Thursday • 26 Nov 2026 • 17:12"
export const formatDateTimeLine = (d) => `${formatWeekday(d)} • ${formatShortDate(d)} • ${formatTime(d)}`;

export function formatIso(iso, style = 'short') {
  if (!iso) return '';
  const d = new Date(`${iso}Z`);
  return style === 'day' ? formatDay(d) : formatShortDate(d);
}

export function formatRange(from, to) {
  if (!from) return '';
  const a = formatIso(from);
  const b = formatIso(to);
  return a === b ? a : `${a} – ${b}`;
}

export function formatDuration(sec) {
  if (sec == null) return '';
  const s = Math.round(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`;
}

export function formatCount(n) {
  if (n < 1000) return String(n);
  if (n < 10000) return `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  return `${Math.round(n / 1000)}k`;
}

export function formatBytes(n) {
  if (n == null) return '';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}

const SPECIAL = { ł: 'l', Ł: 'l', ø: 'o', Ø: 'o', đ: 'd', Đ: 'd', ß: 'ss', æ: 'ae', Æ: 'ae', œ: 'oe', Œ: 'oe' };

function foldChar(c) {
  return (SPECIAL[c] ?? c.normalize('NFD').replace(/\p{M}/gu, '')).toLowerCase();
}

export function fold(s) {
  return [...(s || '')].map(foldChar).join('');
}

// Split text into [{t, hit}] segments, marking diacritic-insensitive matches of the query terms.
export function highlight(text, query) {
  if (!text) return [];
  const terms = fold(query || '')
    .split(/[^\p{L}\p{N}]+/u)
    .filter((t) => t.length >= 2);
  if (!terms.length) return [{ t: text, hit: false }];
  const chars = [...text];
  let folded = '';
  const map = [];
  chars.forEach((c, i) => {
    for (const fc of foldChar(c)) {
      folded += fc;
      map.push(i);
    }
  });
  const marks = new Array(chars.length).fill(false);
  for (const term of terms) {
    let at = folded.indexOf(term);
    while (at !== -1) {
      for (let k = map[at]; k <= map[at + term.length - 1]; k++) marks[k] = true;
      at = folded.indexOf(term, at + term.length);
    }
  }
  const out = [];
  chars.forEach((c, i) => {
    const last = out[out.length - 1];
    if (last && last.hit === marks[i]) last.t += c;
    else out.push({ t: c, hit: marks[i] });
  });
  return out;
}
