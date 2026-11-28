import { useSearchParams } from 'react-router'
import { AuthLayout } from '@/components/layout/AuthLayout.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { MESSAGES } from '@/lib/messages.ts'

export function LoginPage() {
  const [searchParams] = useSearchParams()
  const expired = searchParams.get('expired') === '1'

  return (
    <AuthLayout title="Entrar" description="Acesse seus documentos e resumos.">
      {expired && (
        <Alert>
          <AlertDescription>{MESSAGES.sessionExpired}</AlertDescription>
        </Alert>
      )}
    </AuthLayout>
  )
}
