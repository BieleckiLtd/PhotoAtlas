// DSM sign-in for PhotoAtlas (served by DSM at /webman/3rdparty/PhotoAtlas/).
// Gets this DSM session's SynoToken, asks sso.cgi for a one-time PhotoAtlas sign-in
// link, and opens PhotoAtlas. Without a DSM session, sso.cgi sends PhotoAtlas's own
// sign-in page instead.
(async () => {
  let token = '';
  try {
    const r = await fetch('/webman/login.cgi', { credentials: 'same-origin', cache: 'no-store' });
    const j = await r.json();
    if (j && j.success && j.SynoToken) token = j.SynoToken;
  } catch (e) { /* not signed in to DSM */ }
  try {
    const r = await fetch('sso.cgi', {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: token ? { 'X-SYNO-TOKEN': token } : {},
    });
    const j = await r.json();
    if (j && j.url) {
      location.replace(j.url);
      return;
    }
  } catch (e) { /* fall through */ }
  document.getElementById('msg').textContent =
    'PhotoAtlas could not be opened. Check that it is running in Package Center and try again.';
})();
