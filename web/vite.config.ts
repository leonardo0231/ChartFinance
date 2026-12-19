import { fileURLToPath } from 'node:url'
import { defineConfig, searchForWorkspaceRoot } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  worker: {
    rollupOptions: {
      output: { entryFileNames: chunk => chunk.name === 'PineWorker' ? 'assets/pine-worker-[hash].js' : 'assets/[name]-[hash].js' },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), fileURLToPath(new URL('../examples', import.meta.url))] },
    proxy: { '/api': { target: 'http://127.0.0.1:8766', ws: true } },
  },
})
