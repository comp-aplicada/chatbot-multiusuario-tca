import { useSyncExternalStore } from 'react'

export type ThemePreference = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

export const THEME_STORAGE_KEY = 'theme'
const THEME_ORDER: ThemePreference[] = ['light', 'dark', 'system']
const DARK_QUERY = '(prefers-color-scheme: dark)'

const listeners = new Set<() => void>()

function isPreference(value: string | null): value is ThemePreference {
  return value === 'light' || value === 'dark' || value === 'system'
}

export function readPreference(): ThemePreference {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY)
    return isPreference(stored) ? stored : 'system'
  } catch {
    return 'system'
  }
}

export function resolveTheme(preference: ThemePreference): ResolvedTheme {
  if (preference !== 'system') {
    return preference
  }
  return window.matchMedia(DARK_QUERY).matches ? 'dark' : 'light'
}

export function applyTheme(preference: ThemePreference = readPreference()) {
  const resolved = resolveTheme(preference)
  document.documentElement.classList.toggle('dark', resolved === 'dark')
  document.documentElement.style.colorScheme = resolved
}

function notify() {
  applyTheme()
  for (const listener of listeners) {
    listener()
  }
}

export function setThemePreference(preference: ThemePreference) {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, preference)
  } catch {
    return
  } finally {
    notify()
  }
}

export function nextPreference(preference: ThemePreference): ThemePreference {
  const index = THEME_ORDER.indexOf(preference)
  return THEME_ORDER[(index + 1) % THEME_ORDER.length] ?? 'light'
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  const media = window.matchMedia(DARK_QUERY)
  media.addEventListener('change', notify)
  window.addEventListener('storage', notify)
  return () => {
    listeners.delete(listener)
    media.removeEventListener('change', notify)
    window.removeEventListener('storage', notify)
  }
}

function snapshot(): string {
  const preference = readPreference()
  return `${preference}:${resolveTheme(preference)}`
}

export function useTheme(): { preference: ThemePreference; resolved: ResolvedTheme } {
  const value = useSyncExternalStore(subscribe, snapshot, () => 'system:light')
  const [preference = 'system', resolved = 'light'] = value.split(':')
  return {
    preference: isPreference(preference) ? preference : 'system',
    resolved: resolved === 'dark' ? 'dark' : 'light',
  }
}
