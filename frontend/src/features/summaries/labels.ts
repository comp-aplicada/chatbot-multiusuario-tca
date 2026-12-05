import type { Summary, SummaryStatus, SummaryStrategy } from '@/api/types.ts'

export const STATUS_LABELS: Record<SummaryStatus, string> = {
  pending: 'Na fila',
  processing: 'Gerando',
  done: 'Pronto',
  failed: 'Falhou',
}

export const STRATEGY_LABELS: Record<SummaryStrategy, string> = {
  direct: 'Direto',
  map_reduce: 'Por partes (map-reduce)',
  consolidated: 'Consolidado',
}

export function kindLabel(summary: Pick<Summary, 'kind'>): string {
  return summary.kind === 'multi' ? 'Consolidado' : 'Individual'
}

export function isActiveSummary(summary: Pick<Summary, 'status'>): boolean {
  return summary.status === 'pending' || summary.status === 'processing'
}

export const REMOVED_DOCUMENT_LABEL = '(documento removido)'

export const CHILD_SUMMARY_LABEL = 'Gerado para um resumo consolidado'
