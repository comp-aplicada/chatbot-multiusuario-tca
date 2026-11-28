import { Alert02Icon, CheckmarkCircle02Icon, CloudUploadIcon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { useRef, useState } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button.tsx'
import { Input } from '@/components/ui/input.tsx'
import { Progress } from '@/components/ui/progress.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import type { UploadItem } from '@/features/documents/useUploadQueue.ts'
import { formatBytes } from '@/lib/format.ts'
import { documentPath } from '@/lib/paths.ts'
import { cn } from '@/lib/utils.ts'

interface UploadAreaProps {
  items: UploadItem[]
  onFiles: (files: File[]) => void
  onClearFinished: () => void
}

function UploadRow({ item }: { item: UploadItem }) {
  return (
    <li className="flex flex-col gap-2 rounded-lg border bg-background p-3">
      <div className="flex items-center gap-2 text-sm">
        {item.status === 'done' && <HugeiconsIcon icon={CheckmarkCircle02Icon} strokeWidth={2} className="size-4 text-success-text" />}
        {item.status === 'error' && <HugeiconsIcon icon={Alert02Icon} strokeWidth={2} className="size-4 text-destructive" />}
        {(item.status === 'uploading' || item.status === 'queued') && <Spinner className="text-muted-foreground" />}
        {item.document ? (
          <Link to={documentPath(item.document.id)} className="min-w-0 flex-1 truncate font-medium hover:underline">
            {item.name}
          </Link>
        ) : (
          <span className="min-w-0 flex-1 truncate font-medium">{item.name}</span>
        )}
        <span className="shrink-0 text-xs text-muted-foreground">
          {item.status === 'uploading' ? `${item.progress}%` : formatBytes(item.size)}
        </span>
      </div>
      {item.status === 'uploading' && <Progress value={item.progress} aria-label={`Enviando ${item.name}`} />}
      {item.status === 'queued' && <p className="text-xs text-muted-foreground">Na fila</p>}
      {item.status === 'error' && (
        <p role="alert" className="text-xs text-destructive">
          {item.error}
        </p>
      )}
      {item.document && !item.document.has_text && (
        <p className="text-xs text-warning-text">Este PDF não tem texto extraível e não pode ser resumido.</p>
      )}
    </li>
  )
}

export function UploadArea({ items, onFiles, onClearFinished }: UploadAreaProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const hasFinished = items.some((item) => item.status === 'done' || item.status === 'error')

  return (
    <section className="flex flex-col gap-3">
      <div
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault()
          setDragging(false)
          onFiles(Array.from(event.dataTransfer.files))
        }}
        className={cn(
          'flex flex-col items-center gap-3 rounded-xl border border-dashed bg-muted/30 px-4 py-8 text-center transition-colors',
          dragging && 'border-primary bg-muted',
        )}
      >
        <HugeiconsIcon icon={CloudUploadIcon} strokeWidth={1.5} className="size-8 text-muted-foreground" />
        <div className="flex flex-col gap-1">
          <p className="font-medium">Arraste PDFs para cá</p>
          <p className="text-sm text-muted-foreground">Até 50 MB por arquivo. Vários arquivos são enviados um de cada vez.</p>
        </div>
        <Button type="button" onClick={() => inputRef.current?.click()}>
          Escolher PDFs
        </Button>
        <div className="sr-only">
          <Input
            ref={inputRef}
            tabIndex={-1}
            aria-hidden
            type="file"
            accept="application/pdf,.pdf"
            multiple
            aria-label="Escolher PDFs"
            onChange={(event) => {
              const files = Array.from(event.target.files ?? [])
              event.target.value = ''
              if (files.length > 0) {
                onFiles(files)
              }
            }}
          />
        </div>
      </div>
      {items.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium">Envios</h2>
            {hasFinished && (
              <Button variant="ghost" size="sm" onClick={onClearFinished}>
                Limpar concluídos
              </Button>
            )}
          </div>
          <ul className="flex flex-col gap-2">
            {items.map((item) => (
              <UploadRow key={item.id} item={item} />
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
