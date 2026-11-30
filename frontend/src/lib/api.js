// Thin client for the PhotoAtlas HTTP API.

const CSRF = { 'X-Requested-With': 'PhotoAtlas' };

export class ApiError extends Error {
  constructor(status, body) {
    super(body?.message || body?.detail || `HTTP ${status}`);
    this.status = status;
    this.code = body?.error || null;
    this.body = body && typeof body === 'object' ? body : null;
  }
}

let onUnauthorized = () => {};
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

export async function request(method, url, body, extra = {}) {
  const opts = { method, credentials: 'same-origin', headers: { ...CSRF }, ...extra };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  if (!res.ok) {
    let data = null;
    try {
      data = await res.json();
    } catch {
      /* not JSON */
    }
    if (res.status === 401 && !/^\/api\/(auth|s|guest)\//.test(url)) onUnauthorized();
    throw new ApiError(res.status, data);
  }
  return res.status === 204 ? null : res.json();
}

export function filterParams(f = {}) {
  const p = new URLSearchParams();
  if (f.q && f.q.trim()) p.set('q', f.q.trim());
  if (f.from) p.set('from', f.from);
  if (f.to) p.set('to', f.to);
  if (f.space && f.space !== 'all') p.set('space', f.space);
  if (f.kind) p.set('kind', f.kind);
  return p;
}

export const api = {
  config: () => request('GET', '/api/config', undefined, { cache: 'no-store' }),
  me: () => request('GET', '/api/auth/me'),
  login: (username, password, otp) => request('POST', '/api/auth/login', { username, password, otp: otp || null }),
  logout: () => request('POST', '/api/auth/logout', {}),
  warmSearch: () => request('POST', '/api/search/warm', {}),
  points: (f) => request('GET', `/api/map/points?${filterParams(f)}`),
  // visual=false: keyword matches only, right away (visual_pending says more may come).
  photos: (f, offset = 0, limit = 200, sort = 'date_desc', visual = true) => {
    const p = filterParams(f);
    p.set('offset', offset);
    p.set('limit', limit);
    p.set('sort', sort);
    if (!visual) p.set('visual', '0');
    return request('GET', `/api/photos?${p}`);
  },
  photo: (id) => request('GET', `/api/photos/${id}`),
  summary: (ids) => request('POST', '/api/photos/summary', { ids }),
  years: () => request('GET', '/api/years'),
  status: () => request('GET', '/api/status'),
  rescan: () => request('POST', '/api/admin/rescan', {}),
  enableSemantic: () => request('POST', '/api/admin/semantic/enable', {}),
  disableSemantic: () => request('POST', '/api/admin/semantic/disable', {}),
  enableOcr: () => request('POST', '/api/admin/ocr/enable', {}),
  disableOcr: () => request('POST', '/api/admin/ocr/disable', {}),
};

export const thumbUrl = (id, size = 'sm') => `/api/photos/${id}/thumb?size=${size}`;
export const originalUrl = (id, download = false, web = false) =>
  `/api/photos/${id}/original${download ? '?download=true' : web ? '?web=true' : ''}`;
export const videoUrl = (id) => `/api/photos/${id}/video`;

export const ownerSource = {
  shared: false,
  canDownload: true,
  detail: (id) => api.photo(id),
  thumb: thumbUrl,
  original: originalUrl,
  video: videoUrl,
};

export const photoLink = (id) => `${location.origin}/#/photo/${id}`;

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Older Safari / plain-HTTP LAN: fall back to a temporary text field.
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch {
      /* not supported */
    }
    ta.remove();
    return ok;
  }
}
