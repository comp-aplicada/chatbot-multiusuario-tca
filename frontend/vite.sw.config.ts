import { defineConfig } from 'vite'

export default defineConfig({
  publicDir: false,
  build: {
    outDir: 'dist',
    emptyOutDir: false,
    lib: {
      entry: 'mock-api/serviceWorker.ts',
      formats: ['iife'],
      name: 'TcaMockApi',
      fileName: () => 'mock-sw.js',
    },
  },
})
