import { AiMagicIcon, ArrowLeft01Icon, Download01Icon, FileNotFoundIcon, LinkSquare01Icon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { ApiError, deleteDocument, documentFileUrl, getDocument } from '@/api/client.ts'
import { ConfirmDeleteButton } from '@/components/ConfirmDeleteButton.tsx'
import { PageHeader } from '@/components/PageHeader.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Badge } from '@/components/ui/badge.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty.tsx'
import { Skeleton } from '@/components/ui/skeleton.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { SummaryList } from '@/features/summaries/SummaryList.tsx'
import { useCreateSummary } from '@/features/summaries/useCreateSummary.ts'
import { formatBytes, formatDateTime, pluralize } from '@/lib/format.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { PATHS } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

function NotFound() {
  return (
    <Empty className="border">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <HugeiconsIcon icon={FileNotFoundIcon} strokeWidth={2} />
        </EmptyMedia>
        <EmptyTitle>Documento não encontrado</EmptyTitle>
        <EmptyDescription>Ele pode ter sido excluído ou o endereço está errado.</EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button asChild variant="outline">
          <Link to={PATHS.documents}>Voltar para documentos</Link>
        </Button>
      </EmptyContent>
    </Empty>
  )
}

export function DocumentPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const createSummary = useCreateSummary()
  const detail = useQuery({ queryKey: queryKeys.document(id), queryFn: () => getDocument(id) })

  const remove = useMutation({
    mutationFn: () => deleteDocument(id),
    onSuccess: () => {
      toast.success('Documento excluído.')
      void navigate(PATHS.documents, { replace: true })
      queryClient.removeQueries({ queryKey: queryKeys.document(id) })
      void queryClient.invalidateQueries({ queryKey: queryKeys.documents })
      void queryClient.invalidateQueries({ queryKey: queryKeys.summaries })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
    },
  })

  if (detail.isPending) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-8 w-2/3" />
        <Skeleton className="h-96 w-full" />
      </div>
    )
  }

  if (detail.isError) {
    if (detail.error instanceof ApiError && detail.error.status === 404) {
      return <NotFound />
    }
    return (
      <Alert variant="destructive">
        <AlertDescription>{detail.error.message}</AlertDescription>
      </Alert>
    )
  }

  const { document, summaries } = detail.data
  const fileUrl = documentFileUrl(document.id)
  const removeError = remove.error ? (remove.error instanceof ApiError ? remove.error.message : MESSAGES.networkError) : null

  return (
    <>
      <Button asChild variant="ghost" size="sm" className="w-fit">
        <Link to={PATHS.documents}>
          <HugeiconsIcon icon={ArrowLeft01Icon} strokeWidth={2} />
          Documentos
        </Link>
      </Button>
      <PageHeader
        title={document.name}
        description={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>{pluralize(document.page_count, 'página', 'páginas')}</span>
            <span>{formatBytes(document.size_bytes)}</span>
            <span>Enviado em {formatDateTime(document.created_at)}</span>
            {!document.has_text && <Badge variant="outline">Sem texto</Badge>}
          </span>
        }
        actions={
          <>
            <Button
              disabled={!document.has_text || createSummary.isPending}
              onClick={() => createSummary.mutate([document.id])}
            >
              {createSummary.isPending ? <Spinner /> : <HugeiconsIcon icon={AiMagicIcon} strokeWidth={2} />}
              Resumir
            </Button>
            <Button asChild variant="outline">
              <a href={documentFileUrl(document.id, true)} download={document.name}>
                <HugeiconsIcon icon={Download01Icon} strokeWidth={2} />
                Baixar
              </a>
            </Button>
            <ConfirmDeleteButton
              title="Excluir este documento?"
              description="O PDF é apagado. Os resumos que usam este documento continuam disponíveis."
              pending={remove.isPending}
              error={removeError}
              onConfirm={() => remove.mutate()}
              onOpenChange={() => remove.reset()}
            />
          </>
        }
      />

      {!document.has_text && (
        <Alert>
          <AlertDescription>Este PDF não tem texto extraível e não pode ser resumido.</AlertDescription>
        </Alert>
      )}

      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Visualização</h2>
          <Button asChild variant="link" size="sm">
            <a href={fileUrl} target="_blank" rel="noreferrer">
              <HugeiconsIcon icon={LinkSquare01Icon} strokeWidth={2} />
              Abrir em nova aba
            </a>
          </Button>
        </div>
        <iframe title={`Visualização de ${document.name}`} src={fileUrl} className="h-[75dvh] w-full rounded-xl border bg-muted" />
        <p className="text-xs text-muted-foreground">Se o PDF não aparecer no celular, use "Abrir em nova aba".</p>
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-semibold">Resumos deste documento</h2>
        {summaries.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nenhum resumo ainda. Use "Resumir" para gerar o primeiro.</p>
        ) : (
          <SummaryList summaries={summaries} />
        )}
      </section>
    </>
  )
}
