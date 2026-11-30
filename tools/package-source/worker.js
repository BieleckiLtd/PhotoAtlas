// PhotoAtlas package source for Synology DSM Package Center (Settings → Package Sources).
//
// DSM sends a POST with form fields such as arch (the NAS platform, e.g. "geminilake"),
// build (the DSM build number), major and language, and expects {"packages": [...]}.
// The catalog comes from catalog.json on the newest GitHub release, written by
// tools/make_catalog.py. The .spk files stay on GitHub Releases and are streamed through
// /download/ so DSM gets a direct 200 response.

const DEFAULT_REPO = "BieleckiLtd/PhotoAtlas";
const CATALOG_TTL = 300; // seconds

// DSM platform names -> package arch. Unknown platforms are treated as x86_64 because
// every recent Synology platform outside the Realtek and Marvell ARM lines is x86_64.
// DSM itself still refuses a package whose arch does not match.
const ARMV8 = new Set(["armv8", "aarch64", "rtd1293", "rtd1296", "rtd1619", "rtd1619b", "armada37xx"]);
const UNSUPPORTED = new Set([
  // 32-bit platforms
  "evansport", "i686", "alpine", "alpine4k", "armada370", "armada375", "armada38x", "armadaxp",
  "comcerto2k", "monaco", "hi3535", "88f6281", "88f6282", "88f628x", "qoriq", "ppc853x", "ppc854x", "powerpc",
]);

export function packageArch(platform) {
  const p = String(platform || "").trim().toLowerCase();
  if (!p) return null;
  if (ARMV8.has(p)) return "armv8";
  if (UNSUPPORTED.has(p)) return null;
  return "x86_64";
}

async function readParams(request) {
  const params = new URLSearchParams(new URL(request.url).search);
  if (request.method === "POST") {
    const type = request.headers.get("content-type") || "";
    if (type.includes("multipart/form-data")) {
      for (const [k, v] of await request.formData()) if (typeof v === "string") params.set(k, v);
    } else {
      for (const [k, v] of new URLSearchParams(await request.text())) params.set(k, v);
    }
  }
  return params;
}

async function loadCatalog(repo) {
  const res = await fetch(`https://github.com/${repo}/releases/latest/download/catalog.json`, {
    cf: { cacheTtl: CATALOG_TTL, cacheEverything: true },
  });
  if (!res.ok) throw new Error(`catalog.json: HTTP ${res.status}`);
  return res.json();
}

function minBuild(osMinVer) {
  const m = /-(\d+)$/.exec(osMinVer || "");
  return m ? Number(m[1]) : 0;
}

export function catalogEntry(catalog, arch, origin, repo) {
  const build = catalog.builds && catalog.builds[arch];
  if (!build) return null;
  const raw = `https://raw.githubusercontent.com/${repo}/${catalog.tag}/spk`;
  const entry = {
    package: catalog.package,
    version: catalog.version,
    dname: catalog.displayname || catalog.package,
    desc: catalog.description || "",
    price: 0,
    download_count: 0,
    recent_download_count: 0,
    link: `${origin}/download/${catalog.tag}/${build.file}`,
    size: build.size,
    md5: build.md5,
    thumbnail: [`${raw}/PACKAGE_ICON.PNG`, `${raw}/PACKAGE_ICON_256.PNG`],
    thumbnail_retina: [`${raw}/PACKAGE_ICON_256.PNG`, `${raw}/PACKAGE_ICON_256.PNG`],
    snapshot: [],
    // The install wizard asks for the photo folders, so no quick install.
    qinst: false,
    qupgrade: true,
    qstart: false,
    deppkgs: null,
    conflictpkgs: null,
    start: true,
    maintainer: catalog.maintainer || "",
    maintainer_url: catalog.maintainer_url || `https://github.com/${repo}`,
    distributor: catalog.maintainer || "",
    distributor_url: catalog.maintainer_url || `https://github.com/${repo}`,
    support_url: catalog.support_url || `https://github.com/${repo}/issues`,
    changelog: catalog.changelog || "",
    thirdparty: true,
    beta: false,
    silent_install: false,
    silent_uninstall: false,
    silent_upgrade: true,
    category: 0,
    subcategory: 0,
    type: 0,
  };
  return entry;
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

async function handleCatalog(request, repo) {
  const params = await readParams(request);
  if (!params.has("arch")) {
    return new Response(
      "PhotoAtlas package source for Synology DSM 7.2+.\n" +
        "Add this address in Package Center → Settings → Package Sources.\n" +
        `More: https://github.com/${repo}\n`,
      { headers: { "content-type": "text/plain; charset=utf-8" } },
    );
  }
  let catalog;
  try {
    catalog = await loadCatalog(repo);
  } catch (err) {
    return json({ error: String(err.message || err) }, 502);
  }
  const arch = packageArch(params.get("arch"));
  const dsmBuild = Number(params.get("build") || 0);
  const major = Number(params.get("major") || 0);
  const tooOld = (major && major < 7) || (dsmBuild && dsmBuild < minBuild(catalog.os_min_ver));
  const entry = arch && !tooOld ? catalogEntry(catalog, arch, new URL(request.url).origin, repo) : null;
  return json({ packages: entry ? [entry] : [] });
}

const TAG = /^v\d+(\.\d+){1,3}$/;
const FILE = /^PhotoAtlas-(x86_64|aarch64)-\d+(\.\d+){1,3}-\d{4}\.spk$/;

async function handleDownload(request, repo, tag, file) {
  if (!TAG.test(tag) || !FILE.test(file)) return new Response("Not found\n", { status: 404 });
  const headers = {};
  const range = request.headers.get("range");
  if (range) headers.range = range;
  const upstream = await fetch(`https://github.com/${repo}/releases/download/${tag}/${file}`, {
    method: request.method === "HEAD" ? "HEAD" : "GET",
    headers,
    redirect: "follow",
  });
  if (!upstream.ok) return new Response("Not found\n", { status: upstream.status === 404 ? 404 : 502 });
  const out = new Headers();
  for (const h of ["content-length", "content-range", "accept-ranges", "etag", "last-modified"]) {
    const v = upstream.headers.get(h);
    if (v) out.set(h, v);
  }
  out.set("content-type", "application/octet-stream");
  out.set("content-disposition", `attachment; filename="${file}"`);
  return new Response(request.method === "HEAD" ? null : upstream.body, { status: upstream.status, headers: out });
}

export default {
  async fetch(request, env) {
    const repo = (env && env.REPO) || DEFAULT_REPO;
    const { pathname } = new URL(request.url);
    if (pathname === "/" && (request.method === "GET" || request.method === "POST")) {
      return handleCatalog(request, repo);
    }
    const dl = /^\/download\/([^/]+)\/([^/]+)$/.exec(pathname);
    if (dl && (request.method === "GET" || request.method === "HEAD")) {
      return handleDownload(request, repo, dl[1], dl[2]);
    }
    return new Response("Not found\n", { status: 404 });
  },
};
