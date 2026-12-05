import { Link } from 'react-router'
import type { Summary } from '@/api/types.ts'
import { SummaryStatusBadge } from '@/features/summaries/SummaryStatusBadge.tsx'
import { CHILD_SUMMARY_LABEL, REMOVED_DOCUMENT_LABEL, kindLabel } from '@/features/summaries/labels.ts'
import { formatDateTime, formatSeconds } from '@/lib/format.ts'
import { summaryPath } from '@/lib/paths.ts'

function sourceNames(summary: Summary): string {
  return summary.documents.map((document) => (document.id ? document.name : `${document.name} ${REMOVED_DOCUMENT_LABEL}`)).join(', ')
}

export function SummaryList({ summaries }: { summaries: Summary[] }) {
  return (
    <ul className="flex flex-col divide-y rounded-xl border">
      {summaries.map((summary) => (
        <li key={summary.id}>
          <Link
            to={summaryPath(summary.id)}
            className="flex flex-col gap-1.5 px-4 py-3 transition-colors hover:bg-muted/50 sm:flex-row sm:items-center sm:justify-between"
          >
            <div className="flex min-w-0 flex-col gap-0.5">
              <span className="text-sm font-medium">
                Resumo {kindLabel(summary).toLowerCase()}
                {summary.is_child && <span className="font-normal text-muted-foreground"> · {CHILD_SUMMARY_LABEL}</span>}
              </span>
              <span className="truncate text-sm text-muted-foreground">{sourceNames(summary)}</span>
            </div>
            <div className="flex shrink-0 items-center gap-3 text-xs text-muted-foreground">
              {summary.duration_ms !== null && summary.status === 'done' && <span>{formatSeconds(summary.duration_ms)}</span>}
              <span>{formatDateTime(summary.created_at)}</span>
              <SummaryStatusBadge status={summary.status} />
            </div>
          </Link>
        </li>
      ))}
    </ul>
  )
}
