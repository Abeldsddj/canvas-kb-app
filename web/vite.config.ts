import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // changeOrigin 必须为 false：后端要求写请求的 Origin 与 Host 同源。
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: false },
    },
  },
  // 全部从本机读取，不必为网速拆包。
  build: { outDir: 'dist', emptyOutDir: true, chunkSizeWarningLimit: 800 },
})
