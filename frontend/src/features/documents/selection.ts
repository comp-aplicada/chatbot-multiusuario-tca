import type { DocumentItem } from '@/api/types.ts'
import { MAX_SUMMARY_DOCUMENTS } from '@/lib/messages.ts'

export interface SummaryAction {
  label: string
  disabledReason: string | null
}

export function getSummaryAction(selected: DocumentItem[]): SummaryAction {
  const label = selected.length > 1 ? 'Gerar resumo consolidado' : 'Resumir'
  if (selected.length === 0) {
    return { label, disabledReason: 'Selecione pelo menos um documento.' }
  }
  if (selected.length > MAX_SUMMARY_DOCUMENTS) {
    return { label, disabledReason: `Selecione no máximo ${MAX_SUMMARY_DOCUMENTS} documentos para o resumo consolidado.` }
  }
  const withoutText = selected.find((document) => !document.has_text)
  if (withoutText) {
    return { label, disabledReason: `"${withoutText.name}" não tem texto extraível e não pode ser resumido.` }
  }
  return { label, disabledReason: null }
}
