import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter } from 'react-router'
import { routes } from '@/app/routes.tsx'
import { AppRoot } from '@/app/AppRoot.tsx'
import { createAppQueryClient, registerSessionExpiry } from '@/app/queryClient.ts'
import { startStaticMock } from '@/app/staticMock.ts'
import { applyTheme } from '@/theme/theme.ts'
import './index.css'

const rootElement = document.getElementById('root')

if (!rootElement) {
  throw new Error('Root element #root not found in index.html')
}

applyTheme()
if (import.meta.env.VITE_STATIC_MOCK === 'true') {
  await startStaticMock()
}
const queryClient = createAppQueryClient()
const router = createBrowserRouter(routes)
registerSessionExpiry(router, queryClient)

createRoot(rootElement).render(
  <StrictMode>
    <AppRoot router={router} queryClient={queryClient} />
  </StrictMode>,
)
