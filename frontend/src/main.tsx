import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter } from 'react-router'
import { routes } from '@/app/routes.tsx'
import { AppRoot } from '@/app/AppRoot.tsx'
import { createAppQueryClient, registerSessionExpiry } from '@/app/queryClient.ts'
import { applyTheme } from '@/theme/theme.ts'
import './index.css'

const rootElement = document.getElementById('root')

if (!rootElement) {
  throw new Error('Root element #root not found in index.html')
}

applyTheme()
window.addEventListener('pageshow', (event) => {
  if (event.persisted) {
    window.location.reload()
  }
})
const queryClient = createAppQueryClient()
const router = createBrowserRouter(routes)
registerSessionExpiry(router, queryClient)

createRoot(rootElement).render(
  <StrictMode>
    <AppRoot router={router} queryClient={queryClient} />
  </StrictMode>,
)
