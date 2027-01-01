import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'
import { mockApi } from './mock-api/mockApi'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // 백엔드에 CORS 설정이 없으므로 개발 서버가 /api 를 백엔드로 넘긴다.
  // 로컬 백엔드(기본) 대신 dev 서버를 쓰려면 .env.local 에 VITE_API_PROXY_TARGET 을 둔다.
  const apiTarget = env.VITE_API_PROXY_TARGET || 'http://localhost:8080'
  // `npm run dev:mock`(--mode mock)은 백엔드 없이 mock-api/ 의 가짜 데이터로 응답한다
  const useMock = mode === 'mock'

  return {
    server: {
      host: true,
      proxy: useMock ? undefined : { '/api': { target: apiTarget, changeOrigin: true } },
    },
    preview: {
      proxy: {
        '/api': { target: apiTarget, changeOrigin: true },
      },
    },
    plugins: [
      react(),
      tailwindcss(),
      useMock && mockApi(),
      VitePWA({
        registerType: 'autoUpdate',
        includeAssets: ['favicon.svg', 'apple-touch-icon.png'],
        manifest: {
          name: 'scrolIT — 오늘의 테크 한 장',
          short_name: 'scrolIT',
          description: '오늘의 테크 한 장. 스와이프로 읽는 IT 뉴스, 쉬운 용어 해설과 내 직군 기준 영향 분석까지.',
          lang: 'ko',
          display: 'standalone',
          orientation: 'portrait',
          start_url: '/',
          theme_color: '#121212',
          background_color: '#121212',
          icons: [
            { src: 'pwa-192x192.png', sizes: '192x192', type: 'image/png' },
            { src: 'pwa-512x512.png', sizes: '512x512', type: 'image/png' },
            { src: 'pwa-maskable-512x512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
          ],
        },
        workbox: {
          globPatterns: ['**/*.{js,css,html,svg,png,woff2}'],
          // API 요청을 SPA 의 index.html 로 돌려보내지 않는다
          navigateFallbackDenylist: [/^\/api\//],
          runtimeCaching: [
            {
              urlPattern: /^https:\/\/(fastly\.)?picsum\.photos\/.*/i,
              handler: 'CacheFirst',
              options: {
                cacheName: 'news-images',
                expiration: { maxEntries: 120, maxAgeSeconds: 60 * 60 * 24 * 7 },
                cacheableResponse: { statuses: [0, 200] },
              },
            },
            {
              urlPattern: /^https:\/\/fonts\.(googleapis|gstatic)\.com\/.*/i,
              handler: 'CacheFirst',
              options: {
                cacheName: 'webfonts',
                expiration: { maxEntries: 60, maxAgeSeconds: 60 * 60 * 24 * 365 },
                cacheableResponse: { statuses: [0, 200] },
              },
            },
          ],
        },
      }),
    ],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
  }
})
