export const PATHS = {
  home: '/',
  login: '/login',
  signup: '/signup',
  documents: '/documents',
  summaries: '/summaries',
  profile: '/profile',
} as const

export function documentPath(id: string): string {
  return `${PATHS.documents}/${encodeURIComponent(id)}`
}

export function summaryPath(id: string): string {
  return `${PATHS.summaries}/${encodeURIComponent(id)}`
}

export function safeNext(value: string | null | undefined): string {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) {
    return PATHS.home
  }
  return value
}

export function loginPath(next?: string, expired = false): string {
  const params = new URLSearchParams()
  const target = safeNext(next)
  if (target !== PATHS.home && target !== PATHS.login) {
    params.set('next', target)
  }
  if (expired) {
    params.set('expired', '1')
  }
  const query = params.toString()
  return query ? `${PATHS.login}?${query}` : PATHS.login
}
