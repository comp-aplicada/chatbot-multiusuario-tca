import type { Summary } from '@/api/types.ts'
import { isActiveSummary } from '@/features/summaries/labels.ts'

export const pollIntervals = {
  fastMs: 2000,
  slowMs: 5000,
  slowAfterMs: 60_000,
}

export function summaryRefetchInterval(summary: Summary | undefined, now: number): number | false {
  if (!summary || !isActiveSummary(summary)) {
    return false
  }
  const elapsed = now - new Date(summary.created_at).getTime()
  return elapsed > pollIntervals.slowAfterMs ? pollIntervals.slowMs : pollIntervals.fastMs
}
