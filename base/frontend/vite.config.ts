import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Dev: `npm run dev` serves on 127.0.0.1:5173 and proxies /api -> the arena on 127.0.0.1:8000
// (strips the /api prefix, same as the nginx location in production). SSE passes through unbuffered.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ''),
      },
    },
  },
  build: { sourcemap: false, chunkSizeWarningLimit: 900 },
});
