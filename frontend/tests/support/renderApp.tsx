import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { DEMO_CREDENTIALS } from '../../mock-api/app.ts'
import { login } from '@/api/client.ts'
import { routes } from '@/app/routes.tsx'
import { AppRoot } from '@/app/AppRoot.tsx'
import { createAppQueryClient, registerSessionExpiry } from '@/app/queryClient.ts'
import { installMockApi, type MockApiOverrides } from './mockApi.ts'

interface RenderAppOptions extends MockApiOverrides {
  loggedIn?: boolean
}

export async function renderApp(path: string, options: RenderAppOptions = {}) {
  const { loggedIn = false, ...mockOptions } = options
  const mock = installMockApi(mockOptions)
  if (loggedIn) {
    await login({ login: DEMO_CREDENTIALS.login, password: DEMO_CREDENTIALS.password })
  }
  const queryClient = createAppQueryClient()
  queryClient.setDefaultOptions({ queries: { retry: false, refetchOnWindowFocus: false }, mutations: { retry: false } })
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  registerSessionExpiry(router, queryClient)
  const user = userEvent.setup({ applyAccept: false })
  const view = render(<AppRoot router={router} queryClient={queryClient} />)
  return { ...view, router, queryClient, mock, user }
}
