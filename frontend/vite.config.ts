// Сборка интерфейса: результат кладётся в Python-пакет (static/v/app/) и отдаётся сервером
// по адресу /v/app/ без node и без интернета. В dev-режиме /api и /runs проксируются на сервер.

import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

/** Адрес Python-сервера для npm run dev: `uv run --locked python -m cncplan.web`. */
const BACKEND = process.env.CNCPLAN_BACKEND ?? 'http://127.0.0.1:8765';

/** Прокси на сервер: Origin убираем, иначе сервер отклонит POST со страницы dev-сервера (чужой адрес). */
const proxy = {
  target: BACKEND,
  changeOrigin: true,
  configure: (server: { on: (event: 'proxyReq', handler: (req: { removeHeader: (name: string) => void }) => void) => void }) => {
    server.on('proxyReq', (req) => req.removeHeader('origin'));
  },
};

export default defineConfig({
  base: '/v/app/',
  plugins: [react()],
  build: {
    outDir: fileURLToPath(new URL('../src/cncplan/web/static/v/app', import.meta.url)),
    emptyOutDir: true,
  },
  server: {
    proxy: { '/api': proxy, '/runs': proxy },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
