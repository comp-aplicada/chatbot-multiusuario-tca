import type { SummaryStatus } from '@/api/types.ts'
import { Badge } from '@/components/ui/badge.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { STATUS_LABELS } from '@/features/summaries/labels.ts'
import { cn } from '@/lib/utils.ts'

const STATUS_CLASSES: Record<SummaryStatus, string> = {
  pending: 'border-transparent bg-muted text-muted-foreground',
  processing: 'border-transparent bg-sky-100 text-sky-800',
  done: 'border-transparent bg-emerald-100 text-emerald-800',
  failed: 'border-transparent bg-red-100 text-red-800',
}

export function SummaryStatusBadge({ status }: { status: SummaryStatus }) {
  return (
    <Badge variant="outline" className={cn('gap-1', STATUS_CLASSES[status])}>
      {(status === 'pending' || status === 'processing') && <Spinner className="size-3" />}
      {STATUS_LABELS[status]}
    </Badge>
  )
}
