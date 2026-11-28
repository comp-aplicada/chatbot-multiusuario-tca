import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'
import { mockApiPlugin } from './mock-api/vitePlugin.ts'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, import.meta.dirname, ['VITE_', 'MOCK_'])
  const useMockApi = process.env.VITE_MOCK_API === 'true' || env.VITE_MOCK_API === 'true'
  const demoUser = { email: env.MOCK_USER_EMAIL, password: env.MOCK_USER_PASSWORD }

  return {
    plugins: [react(), tailwindcss(), ...(useMockApi ? [mockApiPlugin(demoUser)] : [])],
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, './src'),
      },
    },
    server: {
      port: 5040,
      strictPort: true,
      proxy: useMockApi ? undefined : { '/api': 'http://localhost:8000' },
    },
    preview: {
      port: 5040,
    },
    test: {
      environment: 'jsdom',
      setupFiles: './tests/setup.ts',
      restoreMocks: true,
      unstubGlobals: true,
    },
  }
})
