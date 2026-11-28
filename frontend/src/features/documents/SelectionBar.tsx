import { AiMagicIcon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import type { DocumentItem } from '@/api/types.ts'
import { Button } from '@/components/ui/button.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { getSummaryAction } from '@/features/documents/selection.ts'
import { useCreateSummary } from '@/features/summaries/useCreateSummary.ts'
import { pluralize } from '@/lib/format.ts'

interface SelectionBarProps {
  selected: DocumentItem[]
  onClear: () => void
}

export function SelectionBar({ selected, onClear }: SelectionBarProps) {
  const createSummary = useCreateSummary()
  const action = getSummaryAction(selected)

  if (selected.length === 0) {
    return null
  }

  return (
    <div className="sticky bottom-4 z-10 flex flex-col gap-2 rounded-xl border bg-background p-3 shadow-lg sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 flex-col gap-0.5">
        <p className="text-sm font-medium" aria-live="polite">
          {pluralize(selected.length, 'documento selecionado', 'documentos selecionados')}
        </p>
        {action.disabledReason && <p className="text-xs text-muted-foreground">{action.disabledReason}</p>}
      </div>
      <div className="flex shrink-0 gap-2">
        <Button variant="ghost" onClick={onClear}>
          Limpar seleção
        </Button>
        <Button
          disabled={Boolean(action.disabledReason) || createSummary.isPending}
          onClick={() => createSummary.mutate(selected.map((document) => document.id))}
        >
          {createSummary.isPending ? <Spinner /> : <HugeiconsIcon icon={AiMagicIcon} strokeWidth={2} />}
          {action.label}
        </Button>
      </div>
    </div>
  )
}
