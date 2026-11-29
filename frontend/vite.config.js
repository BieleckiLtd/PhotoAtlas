import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const extEntry = process.env.PHOTOATLAS_EXT
  ? path.resolve(process.env.PHOTOATLAS_EXT)
  : path.resolve(__dirname, 'src/lib/ext.stub.js');
const extDir = process.env.PHOTOATLAS_EXT ? path.dirname(extEntry) : null;

function computeUiBuild() {
  const hash = crypto.createHash('sha256');
  const walk = (p, base) => {
    if (!fs.existsSync(p)) return;
    const st = fs.statSync(p);
    if (st.isDirectory()) {
      for (const name of fs.readdirSync(p).sort()) walk(path.join(p, name), base);
    } else {
      hash.update(path.relative(base, p).replace(/\\/g, '/'));
      hash.update('\0');
      hash.update(fs.readFileSync(p));
      hash.update('\0');
    }
  };
  for (const entry of ['index.html', 'package.json', 'vite.config.js', 'src', 'public']) {
    walk(path.join(__dirname, entry), __dirname);
  }
  if (extDir) walk(extDir, extDir);
  return hash.digest('hex').slice(0, 12);
}

function stampBuildPlugin(uiBuild) {
  return {
    name: 'photoatlas-stamp-build',
    apply: 'build',
    writeBundle(options, bundle) {
      const outDir = options.dir || path.resolve(__dirname, '../backend/photoatlas/static');
      const assets = Object.keys(bundle)
        .filter((k) => k.startsWith('assets/'))
        .map((k) => '/' + k.replace(/\\/g, '/'))
        .sort();
      const swPath = path.join(outDir, 'sw.js');
      if (fs.existsSync(swPath)) {
        const raw = fs.readFileSync(swPath, 'utf8');
        const stamped = raw
          .replaceAll('__PA_BUILD__', uiBuild)
          .replace('[] /* __PA_ASSETS__ */', JSON.stringify(assets));
        fs.writeFileSync(swPath, stamped, 'utf8');
      }
      fs.writeFileSync(
        path.join(outDir, 'build.json'),
        JSON.stringify({ ui_build: uiBuild, ext: Boolean(extDir) }) + '\n',
        'utf8',
      );
      const notices = path.resolve(__dirname, '../THIRD_PARTY_NOTICES.txt');
      if (fs.existsSync(notices)) {
        fs.copyFileSync(notices, path.join(outDir, 'THIRD_PARTY_NOTICES.txt'));
      }
    },
  };
}

// The production build is written straight into the Python package so the
// FastAPI server (and the .spk) serve it as static files.
export default defineConfig(({ command }) => {
  const uiBuild = command === 'build' ? computeUiBuild() : null;
  return {
    plugins: [svelte(), ...(uiBuild ? [stampBuildPlugin(uiBuild)] : [])],
    resolve: {
      alias: {
        '@core': path.resolve(__dirname, 'src'),
        '@ext': extEntry,
      },
    },
    define: {
      __UI_BUILD__: JSON.stringify(uiBuild),
    },
    build: {
      outDir: '../backend/photoatlas/static',
      emptyOutDir: true,
      modulePreload: { polyfill: false },
      chunkSizeWarningLimit: 800,
    },
    server: {
      port: 5173,
      fs: { allow: [__dirname, ...(extDir ? [extDir] : [])] },
      proxy: { '/api': 'http://127.0.0.1:8771' },
    },
  };
});
