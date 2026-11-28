import { NoteIcon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { listDocuments, listSummaries } from '@/api/client.ts'
import { PageHeader } from '@/components/PageHeader.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty.tsx'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select.tsx'
import { Skeleton } from '@/components/ui/skeleton.tsx'
import { SummaryList } from '@/features/summaries/SummaryList.tsx'
import { isActiveSummary } from '@/features/summaries/labels.ts'
import { pollIntervals } from '@/features/summaries/polling.ts'
import { formatInteger } from '@/lib/format.ts'
import { PATHS } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

const PAGE_SIZE = 10
const ALL_DOCUMENTS = 'all'

export function SummariesPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const documentId = searchParams.get('document')
  const [page, setPage] = useState(0)

  const summaries = useQuery({
    queryKey: queryKeys.summaryList(documentId, page),
    queryFn: () => listSummaries({ documentId: documentId ?? undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (query.state.data?.items.some(isActiveSummary) ? pollIntervals.fastMs : false),
  })
  const documents = useQuery({
    queryKey: queryKeys.documentList('', -1),
    queryFn: () => listDocuments({ limit: 100 }),
  })

  const items = summaries.data?.items ?? []
  const total = summaries.data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))

  function changeFilter(value: string) {
    setPage(0)
    setSearchParams(value === ALL_DOCUMENTS ? {} : { document: value })
  }

  return (
    <>
      <PageHeader title="Resumos" description="Acompanhe os resumos pedidos e abra os que já ficaram prontos." />
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <Select value={documentId ?? ALL_DOCUMENTS} onValueChange={changeFilter}>
          <SelectTrigger className="w-full sm:w-72" aria-label="Filtrar por documento">
            <SelectValue placeholder="Todos os documentos" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL_DOCUMENTS}>Todos os documentos</SelectItem>
            {(documents.data?.items ?? []).map((document) => (
              <SelectItem key={document.id} value={document.id}>
                {document.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-sm text-muted-foreground">
          {formatInteger(total)} {total === 1 ? 'resumo' : 'resumos'}
        </p>
      </div>

      {summaries.isError && (
        <Alert variant="destructive">
          <AlertDescription>{summaries.error.message}</AlertDescription>
        </Alert>
      )}

      {summaries.isPending ? (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-16 w-full" />
        </div>
      ) : items.length === 0 ? (
        <Empty className="border">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <HugeiconsIcon icon={NoteIcon} strokeWidth={2} />
            </EmptyMedia>
            <EmptyTitle>Nenhum resumo ainda</EmptyTitle>
            <EmptyDescription>Selecione um ou mais documentos e peça um resumo.</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button asChild>
              <Link to={PATHS.documents}>Ir para documentos</Link>
            </Button>
          </EmptyContent>
        </Empty>
      ) : (
        <SummaryList summaries={items} />
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between gap-2">
          <p className="text-sm text-muted-foreground">
            Página {page + 1} de {pageCount}
          </p>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage((current) => current - 1)}>
              Anterior
            </Button>
            <Button variant="outline" size="sm" disabled={page + 1 >= pageCount} onClick={() => setPage((current) => current + 1)}>
              Próxima
            </Button>
          </div>
        </div>
      )}
    </>
  )
}
