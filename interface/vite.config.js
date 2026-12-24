import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [react()],
  worker: { format: 'es' },
  build: {
    outDir: '../service/shipdet_service/interface',
    emptyOutDir: true,
    // The page runs only in current Edge and Chrome (ENV-7).
    target: 'chrome120',
    chunkSizeWarningLimit: 2000,
  },
});
