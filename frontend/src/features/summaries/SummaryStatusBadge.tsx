import type { SummaryStatus } from '@/api/types.ts'
import { Badge } from '@/components/ui/badge.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { STATUS_LABELS } from '@/features/summaries/labels.ts'
import { cn } from '@/lib/utils.ts'

const STATUS_CLASSES: Record<SummaryStatus, string> = {
  pending: 'border-transparent bg-muted text-muted-foreground',
  processing: 'border-transparent bg-info-soft text-info-text',
  done: 'border-transparent bg-success-soft text-success-text',
  failed: 'border-transparent bg-danger-soft text-danger-text',
}

export function SummaryStatusBadge({ status }: { status: SummaryStatus }) {
  return (
    <Badge variant="outline" className={cn('gap-1', STATUS_CLASSES[status])}>
      {(status === 'pending' || status === 'processing') && <Spinner className="size-3" />}
      {STATUS_LABELS[status]}
    </Badge>
  )
}
