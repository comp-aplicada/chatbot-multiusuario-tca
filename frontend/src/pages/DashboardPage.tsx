import { CloudUploadIcon, Files01Icon, HardDriveIcon, NoteIcon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon, type IconSvgElement } from '@hugeicons/react'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { getDashboard } from '@/api/client.ts'
import type { DocumentItem } from '@/api/types.ts'
import { UserAvatar } from '@/components/UserAvatar.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Badge } from '@/components/ui/badge.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card.tsx'
import { Progress } from '@/components/ui/progress.tsx'
import { Skeleton } from '@/components/ui/skeleton.tsx'
import { SummaryList } from '@/features/summaries/SummaryList.tsx'
import { isActiveSummary } from '@/features/summaries/labels.ts'
import { pollIntervals } from '@/features/summaries/polling.ts'
import { firstName, formatBytes, formatDateTime, formatInteger, pluralize } from '@/lib/format.ts'
import { PATHS, documentPath } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

interface StatCardProps {
  icon: IconSvgElement
  label: string
  value: string
  children?: ReactNode
}

function StatCard({ icon, label, value, children }: StatCardProps) {
  return (
    <Card>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          {label}
          <HugeiconsIcon icon={icon} strokeWidth={2} className="size-4" />
        </div>
        <p className="text-2xl font-semibold tracking-tight">{value}</p>
        {children}
      </CardContent>
    </Card>
  )
}

function RecentDocuments({ documents }: { documents: DocumentItem[] }) {
  if (documents.length === 0) {
    return <p className="text-sm text-muted-foreground">Nenhum documento enviado ainda.</p>
  }
  return (
    <ul className="flex flex-col divide-y rounded-xl border">
      {documents.map((document) => (
        <li key={document.id}>
          <Link
            to={documentPath(document.id)}
            className="flex items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-muted/50"
          >
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="truncate text-sm font-medium">{document.name}</span>
              <span className="text-xs text-muted-foreground">
                {pluralize(document.page_count, 'página', 'páginas')} · {formatBytes(document.size_bytes)}
              </span>
            </span>
            <span className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
              {!document.has_text && <Badge variant="outline">Sem texto</Badge>}
              <span className="hidden sm:inline">{formatDateTime(document.created_at)}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

export function DashboardPage() {
  const dashboard = useQuery({
    queryKey: queryKeys.dashboard,
    queryFn: getDashboard,
    refetchInterval: (query) => (query.state.data?.recent_summaries.some(isActiveSummary) ? pollIntervals.fastMs : false),
  })

  if (dashboard.isPending) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-12 w-1/2" />
        <div className="grid gap-4 sm:grid-cols-3">
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
        </div>
      </div>
    )
  }

  if (dashboard.isError) {
    return (
      <Alert variant="destructive">
        <AlertDescription>{dashboard.error.message}</AlertDescription>
      </Alert>
    )
  }

  const { user, stats, recent_documents: recentDocuments, recent_summaries: recentSummaries } = dashboard.data
  const usedPercent = stats.storage_quota_bytes > 0 ? Math.min(100, (stats.storage_used_bytes / stats.storage_quota_bytes) * 100) : 0

  return (
    <>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <UserAvatar fullName={user.full_name} avatarUrl={user.avatar_url} className="size-12" />
          <div className="flex flex-col">
            <h1 className="text-2xl font-semibold tracking-tight">Olá, {firstName(user.full_name)}</h1>
            <p className="text-sm text-muted-foreground">@{user.username}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button asChild>
            <Link to={PATHS.documents}>
              <HugeiconsIcon icon={CloudUploadIcon} strokeWidth={2} />
              Enviar PDF
            </Link>
          </Button>
          <Button asChild variant="outline">
            <Link to={PATHS.documents}>
              <HugeiconsIcon icon={Files01Icon} strokeWidth={2} />
              Meus documentos
            </Link>
          </Button>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard icon={Files01Icon} label="Documentos" value={formatInteger(stats.documents)} />
        <StatCard icon={NoteIcon} label="Resumos prontos" value={formatInteger(stats.summaries_done)} />
        <StatCard icon={HardDriveIcon} label="Espaço usado" value={formatBytes(stats.storage_used_bytes)}>
          <Progress value={usedPercent} aria-label="Uso da cota de armazenamento" />
          <p className="text-xs text-muted-foreground">de {formatBytes(stats.storage_quota_bytes)}</p>
        </StatCard>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Documentos recentes</CardTitle>
            <CardDescription>Os 5 últimos PDFs enviados.</CardDescription>
          </CardHeader>
          <CardContent>
            <RecentDocuments documents={recentDocuments} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Resumos recentes</CardTitle>
            <CardDescription>Os 5 últimos resumos pedidos.</CardDescription>
          </CardHeader>
          <CardContent>
            {recentSummaries.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nenhum resumo pedido ainda.</p>
            ) : (
              <SummaryList summaries={recentSummaries} />
            )}
          </CardContent>
        </Card>
      </div>
    </>
  )
}
