import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The dev server proxies the API and the WebSocket to the FastAPI process, so
// the browser talks to one origin in development exactly as it does in
// production, where FastAPI serves these files itself.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
      '/healthz': { target: 'http://127.0.0.1:8000' },
    },
  },
  build: { outDir: 'dist', sourcemap: false },
});
