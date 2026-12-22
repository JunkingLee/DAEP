import path from 'node:path';
import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vite';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const apiTarget = process.env.DAEP_API_URL || 'http://127.0.0.1:8000';

const requestedWebRevision = process.env.DAEP_WEB_BUILD_REVISION?.trim().toLowerCase() || '';
if (requestedWebRevision && !/^[0-9a-f]{40}$/.test(requestedWebRevision)) {
  throw new Error('DAEP_WEB_BUILD_REVISION must be a full Git SHA');
}

export default defineConfig({
  define: { __DAEP_WEB_REVISION__: JSON.stringify(requestedWebRevision || null) },
  root: __dirname,
  base: '/',
  plugins: [vue(), tailwindcss()],
  server: {
    host: '0.0.0.0',
    hmr: false,
    proxy: {
      '/api': { target: apiTarget, changeOrigin: true },
      '/health': { target: apiTarget, changeOrigin: true },
      '/readyz': { target: apiTarget, changeOrigin: true },
      '/ws': { target: apiTarget, changeOrigin: true, ws: true },
    },
  },
  build: {
    outDir: path.resolve(__dirname, 'dist'),
    emptyOutDir: true,
    manifest: true,
  },
});
