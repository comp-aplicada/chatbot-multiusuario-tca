import { Button } from '@/components/ui/button.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'

interface LoadingScreenProps {
  error?: string | null
  onRetry?: () => void
}

export function LoadingScreen({ error = null, onRetry }: LoadingScreenProps) {
  return (
    <main className="flex min-h-dvh items-center justify-center px-4">
      {error ? (
        <div className="flex max-w-sm flex-col items-center gap-4 text-center">
          <p role="alert" className="text-destructive">
            {error}
          </p>
          {onRetry && <Button onClick={onRetry}>Tentar de novo</Button>}
        </div>
      ) : (
        <div role="status" className="flex items-center gap-2 text-muted-foreground">
          <Spinner />
          <span>Carregando…</span>
        </div>
      )}
    </main>
  )
}
