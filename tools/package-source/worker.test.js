// node --test tools/package-source
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import worker, { packageArch } from "./worker.js";

const CATALOG = {
  tag: "v1.0.1",
  package: "PhotoAtlas",
  version: "1.0.1-0001",
  displayname: "PhotoAtlas",
  description: "Photos on a map.",
  maintainer: "Maintainer",
  maintainer_url: "https://github.com/BieleckiLtd/PhotoAtlas",
  support_url: "https://github.com/BieleckiLtd/PhotoAtlas/issues",
  os_min_ver: "7.2-64551",
  changelog: "• Settings tab",
  builds: {
    x86_64: { file: "PhotoAtlas-x86_64-1.0.1-0001.spk", size: 189102080, md5: "a".repeat(32), sha256: "b".repeat(64) },
    armv8: { file: "PhotoAtlas-aarch64-1.0.1-0001.spk", size: 156518400, md5: "c".repeat(32), sha256: "d".repeat(64) },
  },
};

const ORIGIN = "https://photoatlas.example.workers.dev";
const realFetch = globalThis.fetch;
let calls;

beforeEach(() => {
  calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), init });
    if (String(url).endsWith("/releases/latest/download/catalog.json")) return Response.json(CATALOG);
    if (String(url).includes("/releases/download/v1.0.1/PhotoAtlas-x86_64-1.0.1-0001.spk")) {
      return new Response("SPKDATA", { status: 200, headers: { "content-length": "7", "content-type": "text/html" } });
    }
    return new Response("nope", { status: 404 });
  };
});
afterEach(() => {
  globalThis.fetch = realFetch;
});

function dsmPost(fields) {
  return new Request(`${ORIGIN}/`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(fields).toString(),
  });
}

const DSM72 = { language: "enu", timezone: "London", major: "7", minor: "2", build: "72806", package_update_channel: "stable" };

test("maps DSM platforms to package arches", () => {
  assert.equal(packageArch("geminilake"), "x86_64");
  assert.equal(packageArch("apollolake"), "x86_64");
  assert.equal(packageArch("r1000"), "x86_64");
  assert.equal(packageArch("someFutureIntelPlatform"), "x86_64");
  assert.equal(packageArch("rtd1619b"), "armv8");
  assert.equal(packageArch("rtd1296"), "armv8");
  assert.equal(packageArch("armada37xx"), "armv8");
  assert.equal(packageArch("evansport"), null);
  assert.equal(packageArch("armada38x"), null);
  assert.equal(packageArch(""), null);
});

test("POST from an Intel NAS gets the x86_64 package", async () => {
  const res = await worker.fetch(dsmPost({ ...DSM72, arch: "geminilake", unique: "synology_geminilake_220+" }), {});
  assert.equal(res.status, 200);
  assert.match(res.headers.get("content-type"), /application\/json/);
  const body = await res.json();
  assert.equal(body.packages.length, 1);
  const p = body.packages[0];
  assert.equal(p.package, "PhotoAtlas");
  assert.equal(p.version, "1.0.1-0001");
  assert.equal(p.link, `${ORIGIN}/download/v1.0.1/PhotoAtlas-x86_64-1.0.1-0001.spk`);
  assert.equal(p.md5, "a".repeat(32));
  assert.equal(p.size, 189102080);
  assert.equal(p.qinst, false);
  assert.equal(p.thumbnail[1], "https://raw.githubusercontent.com/BieleckiLtd/PhotoAtlas/v1.0.1/spk/PACKAGE_ICON_256.PNG");
  assert.equal(p.changelog, "• Settings tab");
});

test("GET with query parameters works too", async () => {
  const qs = new URLSearchParams({ ...DSM72, arch: "rtd1619b" });
  const res = await worker.fetch(new Request(`${ORIGIN}/?${qs}`), {});
  const body = await res.json();
  assert.equal(body.packages[0].link, `${ORIGIN}/download/v1.0.1/PhotoAtlas-aarch64-1.0.1-0001.spk`);
});

test("multipart form data is read", async () => {
  const fd = new FormData();
  for (const [k, v] of Object.entries({ ...DSM72, arch: "apollolake" })) fd.set(k, v);
  const res = await worker.fetch(new Request(`${ORIGIN}/`, { method: "POST", body: fd }), {});
  assert.equal((await res.json()).packages.length, 1);
});

test("unsupported platforms and old DSM get an empty list", async () => {
  for (const fields of [
    { ...DSM72, arch: "evansport" },
    { ...DSM72, arch: "geminilake", build: "64000" },
    { ...DSM72, arch: "geminilake", major: "6", build: "25556" },
  ]) {
    const body = await (await worker.fetch(dsmPost(fields), {})).json();
    assert.deepEqual(body, { packages: [] });
  }
});

test("REPO variable changes the GitHub repository", async () => {
  await worker.fetch(dsmPost({ ...DSM72, arch: "geminilake" }), { REPO: "someone/fork" });
  assert.equal(calls[0].url, "https://github.com/someone/fork/releases/latest/download/catalog.json");
});

test("catalog fetch failure is a 502, not an empty list", async () => {
  globalThis.fetch = async () => new Response("down", { status: 500 });
  const res = await worker.fetch(dsmPost({ ...DSM72, arch: "geminilake" }), {});
  assert.equal(res.status, 502);
});

test("browser visit without parameters shows a short help text", async () => {
  const res = await worker.fetch(new Request(`${ORIGIN}/`), {});
  assert.equal(res.status, 200);
  assert.match(await res.text(), /Package Sources/);
  assert.equal(calls.length, 0);
});

test("downloads are streamed from GitHub Releases", async () => {
  const res = await worker.fetch(new Request(`${ORIGIN}/download/v1.0.1/PhotoAtlas-x86_64-1.0.1-0001.spk`), {});
  assert.equal(res.status, 200);
  assert.equal(await res.text(), "SPKDATA");
  assert.equal(res.headers.get("content-type"), "application/octet-stream");
  assert.equal(res.headers.get("content-length"), "7");
  assert.equal(calls[0].url, "https://github.com/BieleckiLtd/PhotoAtlas/releases/download/v1.0.1/PhotoAtlas-x86_64-1.0.1-0001.spk");
});

test("download proxy only serves PhotoAtlas release files", async () => {
  for (const path of [
    "/download/v1.0.1/other.spk",
    "/download/main/PhotoAtlas-x86_64-1.0.1-0001.spk",
    "/download/v1.0.1/..%2Fsecret",
    "/download/v1.0.1/PhotoAtlas-x86_64-1.0.1-0001.spk/extra",
  ]) {
    const res = await worker.fetch(new Request(`${ORIGIN}${path}`), {});
    assert.equal(res.status, 404, path);
  }
  assert.equal(calls.length, 0);
});

test("missing release file is a 404", async () => {
  const res = await worker.fetch(new Request(`${ORIGIN}/download/v9.9.9/PhotoAtlas-x86_64-9.9.9-0001.spk`), {});
  assert.equal(res.status, 404);
});
