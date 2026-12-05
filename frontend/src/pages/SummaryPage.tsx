import { AiMagicIcon, ArrowLeft01Icon, Copy01Icon, Download01Icon, FileNotFoundIcon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { ApiError, deleteSummary, getSummary } from '@/api/client.ts'
import type { Summary } from '@/api/types.ts'
import { ConfirmDeleteButton } from '@/components/ConfirmDeleteButton.tsx'
import { MarkdownContent } from '@/components/MarkdownContent.tsx'
import { PageHeader } from '@/components/PageHeader.tsx'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Card, CardContent } from '@/components/ui/card.tsx'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty.tsx'
import { Skeleton } from '@/components/ui/skeleton.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { SummaryStatusBadge } from '@/features/summaries/SummaryStatusBadge.tsx'
import { CHILD_SUMMARY_LABEL, REMOVED_DOCUMENT_LABEL, STRATEGY_LABELS, isActiveSummary, kindLabel } from '@/features/summaries/labels.ts'
import { summaryRefetchInterval } from '@/features/summaries/polling.ts'
import { useCreateSummary } from '@/features/summaries/useCreateSummary.ts'
import { useNow } from '@/hooks/useNow.ts'
import { formatDateTime, formatInteger, formatSeconds } from '@/lib/format.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { PATHS, documentPath } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

function downloadMarkdown(summary: Summary) {
  const blob = new Blob([summary.content ?? ''], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `resumo-${summary.id.slice(0, 8)}.md`
  anchor.click()
  URL.revokeObjectURL(url)
}

function ElapsedTime({ since }: { since: string }) {
  const now = useNow(1000)
  const elapsed = Math.max(0, now - new Date(since).getTime())
  return <span className="tabular-nums">{formatSeconds(Math.floor(elapsed / 1000) * 1000)}</span>
}

function NotFound() {
  return (
    <Empty className="border">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <HugeiconsIcon icon={FileNotFoundIcon} strokeWidth={2} />
        </EmptyMedia>
        <EmptyTitle>Resumo não encontrado</EmptyTitle>
        <EmptyDescription>Ele pode ter sido excluído ou o endereço está errado.</EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button asChild variant="outline">
          <Link to={PATHS.summaries}>Voltar para resumos</Link>
        </Button>
      </EmptyContent>
    </Empty>
  )
}

function Metadata({ summary }: { summary: Summary }) {
  const rows: [string, string][] = [
    ['Tipo', summary.is_child ? `${kindLabel(summary)}, ${CHILD_SUMMARY_LABEL.toLowerCase()}` : kindLabel(summary)],
    ['Pedido em', formatDateTime(summary.created_at)],
    ['Modelo', summary.model],
  ]
  if (summary.duration_ms !== null) {
    rows.push(['Tempo de geração', formatSeconds(summary.duration_ms)])
  }
  if (summary.strategy) {
    rows.push(['Estratégia', STRATEGY_LABELS[summary.strategy]])
  }
  if (summary.status === 'done') {
    rows.push(['Chamadas ao modelo', formatInteger(summary.llm_calls)])
    rows.push(['Tokens', `${formatInteger(summary.prompt_tokens)} de entrada, ${formatInteger(summary.completion_tokens)} de saída`])
  }
  return (
    <dl className="grid gap-3 text-sm">
      {rows.map(([label, value]) => (
        <div key={label} className="flex flex-col gap-0.5">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="font-medium">{value}</dd>
        </div>
      ))}
      <div className="flex flex-col gap-0.5">
        <dt className="text-muted-foreground">Documentos</dt>
        <dd>
          <ul className="flex flex-col gap-1">
            {summary.documents.map((document, index) => (
              <li key={`${document.id ?? 'removed'}-${index}`} className="wrap-break-word">
                {document.id ? (
                  <Link to={documentPath(document.id)} className="font-medium hover:underline">
                    {document.name}
                  </Link>
                ) : (
                  <span className="text-muted-foreground">
                    {document.name} {REMOVED_DOCUMENT_LABEL}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </dd>
      </div>
    </dl>
  )
}

export function SummaryPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const regenerate = useCreateSummary()

  const summaryQuery = useQuery({
    queryKey: queryKeys.summary(id),
    queryFn: async () => {
      const summary = await getSummary(id)
      if (!isActiveSummary(summary)) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.summaries, refetchType: 'none' })
        void queryClient.invalidateQueries({ queryKey: queryKeys.documents, refetchType: 'none' })
        void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard, refetchType: 'none' })
      }
      return summary
    },
    refetchInterval: (query) => summaryRefetchInterval(query.state.data, Date.now()),
  })

  const remove = useMutation({
    mutationFn: () => deleteSummary(id),
    onSuccess: () => {
      toast.success('Resumo excluído.')
      void navigate(PATHS.summaries, { replace: true })
      queryClient.removeQueries({ queryKey: queryKeys.summary(id) })
      void queryClient.invalidateQueries({ queryKey: queryKeys.summaries })
      void queryClient.invalidateQueries({ queryKey: queryKeys.documents })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
    },
  })

  if (summaryQuery.isPending) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-8 w-1/2" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }

  if (summaryQuery.isError) {
    if (summaryQuery.error instanceof ApiError && summaryQuery.error.status === 404) {
      return <NotFound />
    }
    return (
      <Alert variant="destructive">
        <AlertDescription>{summaryQuery.error.message}</AlertDescription>
      </Alert>
    )
  }

  const summary = summaryQuery.data
  const active = isActiveSummary(summary)
  const sourceIds = summary.documents.flatMap((document) => (document.id ? [document.id] : []))
  const canRegenerate = sourceIds.length === summary.documents.length
  const removeError = remove.error ? (remove.error instanceof ApiError ? remove.error.message : MESSAGES.networkError) : null

  async function copyContent() {
    try {
      await navigator.clipboard.writeText(summary.content ?? '')
      toast.success('Resumo copiado.')
    } catch {
      toast.error('Não foi possível copiar. Selecione o texto e copie manualmente.')
    }
  }

  const regenerateButton = (
    <Button
      variant={summary.status === 'failed' ? 'default' : 'outline'}
      disabled={!canRegenerate || regenerate.isPending}
      onClick={() => regenerate.mutate(sourceIds)}
    >
      {regenerate.isPending ? <Spinner /> : <HugeiconsIcon icon={AiMagicIcon} strokeWidth={2} />}
      Gerar de novo
    </Button>
  )

  return (
    <>
      <Button asChild variant="ghost" size="sm" className="w-fit">
        <Link to={PATHS.summaries}>
          <HugeiconsIcon icon={ArrowLeft01Icon} strokeWidth={2} />
          Resumos
        </Link>
      </Button>
      <PageHeader
        title={`Resumo ${kindLabel(summary).toLowerCase()}`}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <SummaryStatusBadge status={summary.status} />
            {active && (
              <span>
                Gerando há <ElapsedTime since={summary.created_at} />
              </span>
            )}
            {summary.status === 'done' && summary.duration_ms !== null && (
              <span>Gerado em {formatSeconds(summary.duration_ms)}</span>
            )}
          </span>
        }
        actions={
          <>
            {summary.status === 'done' && (
              <>
                <Button variant="outline" onClick={() => void copyContent()}>
                  <HugeiconsIcon icon={Copy01Icon} strokeWidth={2} />
                  Copiar
                </Button>
                <Button variant="outline" onClick={() => downloadMarkdown(summary)}>
                  <HugeiconsIcon icon={Download01Icon} strokeWidth={2} />
                  Baixar .md
                </Button>
              </>
            )}
            {!active && regenerateButton}
            <ConfirmDeleteButton
              title="Excluir este resumo?"
              description="O resumo é apagado. Os documentos de origem continuam disponíveis."
              pending={remove.isPending}
              error={removeError}
              onConfirm={() => remove.mutate()}
              onOpenChange={() => remove.reset()}
            />
          </>
        }
      />

      {!canRegenerate && !active && (
        <p className="text-sm text-muted-foreground">
          Algum documento de origem foi removido, então este resumo não pode ser gerado de novo.
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-4 lg:col-span-2">
          {active && (
            <Card>
              <CardContent className="flex flex-col gap-3">
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Spinner />
                  {summary.status === 'pending' ? 'Na fila para o modelo…' : 'O modelo está escrevendo o resumo…'}
                </div>
                <Skeleton className="h-4 w-full" />
                <Skeleton className="h-4 w-5/6" />
                <Skeleton className="h-4 w-4/6" />
              </CardContent>
            </Card>
          )}
          {summary.status === 'failed' && (
            <Alert variant="destructive">
              <AlertTitle>Não foi possível gerar o resumo</AlertTitle>
              <AlertDescription>{summary.error?.message ?? 'Erro interno ao gerar o resumo.'}</AlertDescription>
            </Alert>
          )}
          {summary.status === 'done' && (
            <Card>
              <CardContent>
                <MarkdownContent content={summary.content ?? ''} />
              </CardContent>
            </Card>
          )}
        </div>
        <Card className="h-fit">
          <CardContent>
            <Metadata summary={summary} />
          </CardContent>
        </Card>
      </div>
    </>
  )
}
