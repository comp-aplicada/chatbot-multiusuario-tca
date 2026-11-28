import { useSyncExternalStore } from 'react'

function subscribeEvery(intervalMs: number) {
  return (notify: () => void) => {
    const timer = setInterval(notify, intervalMs)
    return () => clearInterval(timer)
  }
}

const subscriptions = new Map<number, (notify: () => void) => () => void>()

function subscription(intervalMs: number) {
  const existing = subscriptions.get(intervalMs)
  if (existing) {
    return existing
  }
  const created = subscribeEvery(intervalMs)
  subscriptions.set(intervalMs, created)
  return created
}

function snapshot(intervalMs: number): number {
  return Math.floor(Date.now() / intervalMs) * intervalMs
}

export function useNow(intervalMs = 1000, enabled = true): number {
  return useSyncExternalStore(
    enabled ? subscription(intervalMs) : noopSubscription,
    () => snapshot(intervalMs),
    () => snapshot(intervalMs),
  )
}

function noopSubscription(): () => void {
  return () => undefined
}
