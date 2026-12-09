import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

const backendTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  server: {
    // 局域网可访问
    host: '0.0.0.0',
    // 端口固定，被占用直接失败，避免地址对不上
    port: 5173,
    strictPort: true,
    proxy: {
      '/health': backendTarget,
      // 前端只写相对路径 /api，开发期由 Vite 转发到后端
      '/api': {
        target: backendTarget,
        ws: true,
        changeOrigin: true,
      },
    },
  },
})
