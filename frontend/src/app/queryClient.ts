import { QueryClient } from '@tanstack/react-query'
import type { createBrowserRouter } from 'react-router'
import { ApiError, setUnauthenticatedHandler } from '@/api/client.ts'
import { PATHS, loginPath } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

export type AppRouter = ReturnType<typeof createBrowserRouter>

function shouldRetry(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && error.status > 0 && error.status < 500) {
    return false
  }
  return failureCount < 1
}

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetry, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  })
}

export function registerSessionExpiry(router: Pick<AppRouter, 'navigate' | 'state'>, queryClient: QueryClient) {
  setUnauthenticatedHandler(() => {
    const { pathname, search } = router.state.location
    if (pathname !== PATHS.login) {
      void router.navigate(loginPath(`${pathname}${search}`, true), { replace: true })
    }
    queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== queryKeys.me[0] })
    queryClient.setQueryData(queryKeys.me, null)
  })
}
