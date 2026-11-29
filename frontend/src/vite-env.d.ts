/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_MOCK_API?: string
  readonly VITE_STATIC_MOCK?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
