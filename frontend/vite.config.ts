import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, import.meta.dirname, ''), ...process.env }
  // 브라우저는 같은 주소의 /api만 부른다. 백엔드 주소는 여기에서만 정한다.
  const proxy = { '/api': { target: env.API_TARGET ?? 'http://127.0.0.1:8000', changeOrigin: true } }
  return {
    plugins: [react(), tailwindcss()],
    // 모의 서버 파일은 배포 빌드에 넣지 않는다.
    publicDir: mode === 'mock' ? 'src/mocks/public' : 'public',
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    server: { port: 5173, strictPort: true, proxy },
    preview: { port: 4173, strictPort: true, proxy },
    // 개발자의 .env에 있는 실제 키로 시험하지 않는다.
    test: { environment: 'jsdom', env: { VITE_KAKAO_MAP_KEY: '' }, include: ['src/**/*.test.{ts,tsx}'] },
  }
})
