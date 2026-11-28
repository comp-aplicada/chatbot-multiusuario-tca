import { Files01Icon, Search01Icon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useDeferredValue, useState } from 'react'
import { Link } from 'react-router'
import { listDocuments } from '@/api/client.ts'
import type { DocumentItem } from '@/api/types.ts'
import { PageHeader } from '@/components/PageHeader.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Badge } from '@/components/ui/badge.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Checkbox } from '@/components/ui/checkbox.tsx'
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty.tsx'
import { Input } from '@/components/ui/input.tsx'
import { Skeleton } from '@/components/ui/skeleton.tsx'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table.tsx'
import { SelectionBar } from '@/features/documents/SelectionBar.tsx'
import { UploadArea } from '@/features/documents/UploadArea.tsx'
import { useUploadQueue } from '@/features/documents/useUploadQueue.ts'
import { formatBytes, formatDateTime, formatInteger } from '@/lib/format.ts'
import { documentPath } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

const PAGE_SIZE = 10

export function DocumentsPage() {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<Map<string, DocumentItem>>(new Map())
  const deferredSearch = useDeferredValue(search.trim())
  const uploads = useUploadQueue()

  const documents = useQuery({
    queryKey: queryKeys.documentList(deferredSearch, page),
    queryFn: () => listDocuments({ q: deferredSearch, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
    placeholderData: keepPreviousData,
  })

  const items = documents.data?.items ?? []
  const total = documents.data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const allOnPageSelected = items.length > 0 && items.every((item) => selected.has(item.id))
  const someOnPageSelected = items.some((item) => selected.has(item.id))

  function toggle(document: DocumentItem, checked: boolean) {
    setSelected((current) => {
      const next = new Map(current)
      if (checked) {
        next.set(document.id, document)
      } else {
        next.delete(document.id)
      }
      return next
    })
  }

  function togglePage(checked: boolean) {
    setSelected((current) => {
      const next = new Map(current)
      for (const item of items) {
        if (checked) {
          next.set(item.id, item)
        } else {
          next.delete(item.id)
        }
      }
      return next
    })
  }

  return (
    <>
      <PageHeader title="Documentos" description="Envie PDFs, veja os seus arquivos e escolha quais resumir." />
      <UploadArea items={uploads.items} onFiles={uploads.enqueue} onClearFinished={uploads.clearFinished} />
      <section className="flex flex-col gap-3">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative w-full sm:max-w-xs">
            <HugeiconsIcon
              icon={Search01Icon}
              strokeWidth={2}
              className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              type="search"
              placeholder="Buscar pelo nome"
              aria-label="Buscar documentos pelo nome"
              className="pl-8"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value)
                setPage(0)
              }}
            />
          </div>
          <p className="text-sm text-muted-foreground">
            {formatInteger(total)} {total === 1 ? 'documento' : 'documentos'}
          </p>
        </div>

        {documents.isError && (
          <Alert variant="destructive">
            <AlertDescription>{documents.error.message}</AlertDescription>
          </Alert>
        )}

        {documents.isPending ? (
          <div className="flex flex-col gap-2">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : items.length === 0 ? (
          <Empty className="border">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <HugeiconsIcon icon={Files01Icon} strokeWidth={2} />
              </EmptyMedia>
              <EmptyTitle>{deferredSearch ? 'Nenhum documento encontrado' : 'Nenhum documento ainda'}</EmptyTitle>
              <EmptyDescription>
                {deferredSearch ? 'Tente buscar por outra parte do nome.' : 'Envie o primeiro PDF pela área acima.'}
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          <div className="overflow-hidden rounded-xl border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">
                    <Checkbox
                      aria-label="Selecionar os documentos desta página"
                      checked={allOnPageSelected ? true : someOnPageSelected ? 'indeterminate' : false}
                      onCheckedChange={(checked) => togglePage(checked === true)}
                    />
                  </TableHead>
                  <TableHead>Nome</TableHead>
                  <TableHead className="hidden sm:table-cell">Páginas</TableHead>
                  <TableHead className="hidden md:table-cell">Tamanho</TableHead>
                  <TableHead className="hidden md:table-cell">Enviado em</TableHead>
                  <TableHead className="hidden sm:table-cell">Resumos</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((document) => (
                  <TableRow key={document.id} data-state={selected.has(document.id) ? 'selected' : undefined}>
                    <TableCell>
                      <Checkbox
                        aria-label={`Selecionar ${document.name}`}
                        checked={selected.has(document.id)}
                        onCheckedChange={(checked) => toggle(document, checked === true)}
                      />
                    </TableCell>
                    <TableCell className="max-w-0 min-w-40">
                      <div className="flex flex-col gap-1">
                        <Link to={documentPath(document.id)} className="truncate font-medium hover:underline">
                          {document.name}
                        </Link>
                        {!document.has_text && (
                          <Badge variant="outline" className="w-fit">
                            Sem texto
                          </Badge>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="hidden sm:table-cell">{formatInteger(document.page_count)}</TableCell>
                    <TableCell className="hidden md:table-cell">{formatBytes(document.size_bytes)}</TableCell>
                    <TableCell className="hidden md:table-cell">{formatDateTime(document.created_at)}</TableCell>
                    <TableCell className="hidden sm:table-cell">{formatInteger(document.summary_count)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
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
              <Button
                variant="outline"
                size="sm"
                disabled={page + 1 >= pageCount}
                onClick={() => setPage((current) => current + 1)}
              >
                Próxima
              </Button>
            </div>
          </div>
        )}
      </section>
      <SelectionBar selected={[...selected.values()]} onClear={() => setSelected(new Map())} />
    </>
  )
}
