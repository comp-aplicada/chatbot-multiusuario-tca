import type { ReactNode } from 'react'
import { Navigate, useLocation, useSearchParams } from 'react-router'
import { LoadingScreen } from '@/components/LoadingScreen.tsx'
import { AppLayout } from '@/components/layout/AppLayout.tsx'
import { PATHS, loginPath, safeNext } from '@/lib/paths.ts'
import { isSigningOut, useCurrentUserQuery } from '@/session/currentUser.ts'

export function ProtectedLayout() {
  const location = useLocation()
  const { data: user, isPending, error, refetch } = useCurrentUserQuery()

  if (isPending) {
    return <LoadingScreen />
  }
  if (error) {
    return <LoadingScreen error={error.message} onRetry={() => void refetch()} />
  }
  if (!user) {
    const target = isSigningOut() ? PATHS.login : loginPath(`${location.pathname}${location.search}`)
    return <Navigate to={target} replace />
  }
  return <AppLayout />
}

export function GuestOnly({ children }: { children: ReactNode }) {
  const [searchParams] = useSearchParams()
  const { data: user, isPending } = useCurrentUserQuery()

  if (isPending) {
    return <LoadingScreen />
  }
  if (user) {
    return <Navigate to={safeNext(searchParams.get('next'))} replace />
  }
  return children
}
