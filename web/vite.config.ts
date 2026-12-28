import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In development the Python server runs on :8000; vite proxies API + websocket to it.
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    proxy: {
      '/api': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
})
