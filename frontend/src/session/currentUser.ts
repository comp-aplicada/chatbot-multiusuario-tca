import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, getMe } from '@/api/client.ts'
import type { User } from '@/api/types.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

let signingOut = false

export function markSigningOut() {
  signingOut = true
}

export function isSigningOut(): boolean {
  return signingOut
}

async function fetchCurrentUser(): Promise<User | null> {
  try {
    return await getMe()
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      return null
    }
    throw error
  }
}

export function useCurrentUserQuery() {
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: fetchCurrentUser,
    retry: false,
    staleTime: Number.POSITIVE_INFINITY,
  })
}

export function useCurrentUser(): User | null {
  return useCurrentUserQuery().data ?? null
}

export function useSetCurrentUser() {
  const queryClient = useQueryClient()
  return (user: User | null) => {
    if (user) {
      signingOut = false
    }
    queryClient.setQueryData(queryKeys.me, user)
  }
}
