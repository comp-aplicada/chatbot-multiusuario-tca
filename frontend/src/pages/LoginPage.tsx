import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Link, useSearchParams } from 'react-router'
import { z } from 'zod'
import { login } from '@/api/client.ts'
import { AuthLayout } from '@/components/layout/AuthLayout.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Field, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field.tsx'
import { Input } from '@/components/ui/input.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { applyServerErrors } from '@/lib/formErrors.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { PATHS } from '@/lib/paths.ts'
import { FIELD_MESSAGES } from '@/lib/validation.ts'
import { useSetCurrentUser } from '@/session/currentUser.ts'

const loginSchema = z.object({
  login: z.string().trim().min(1, FIELD_MESSAGES.required),
  password: z.string().min(1, FIELD_MESSAGES.required),
})

type LoginValues = z.infer<typeof loginSchema>

const IS_MOCK_API = import.meta.env.VITE_MOCK_API === 'true'
const IS_STATIC_MOCK = import.meta.env.VITE_STATIC_MOCK === 'true'

export function LoginPage() {
  const [searchParams] = useSearchParams()
  const expired = searchParams.get('expired') === '1'
  const setCurrentUser = useSetCurrentUser()
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<LoginValues>({ resolver: zodResolver(loginSchema), defaultValues: { login: '', password: '' } })
  const { errors } = form.formState

  const signIn = useMutation({
    mutationFn: login,
    onSuccess: (user) => setCurrentUser(user),
    onError: (error) => setFormError(applyServerErrors(error, form.setError, ['login', 'password'])),
  })

  const onSubmit = form.handleSubmit((values) => {
    setFormError(null)
    signIn.mutate(values)
  })

  const signupLink = searchParams.get('next') ? `${PATHS.signup}?${new URLSearchParams({ next: searchParams.get('next') ?? '' })}` : PATHS.signup

  return (
    <AuthLayout title="Entrar" description="Acesse seus documentos e resumos.">
      <form onSubmit={onSubmit} noValidate>
        <FieldGroup>
          {expired && !formError && (
            <Alert>
              <AlertDescription>{MESSAGES.sessionExpired}</AlertDescription>
            </Alert>
          )}
          {IS_STATIC_MOCK && !expired && (
            <Alert>
              <AlertDescription>Demonstração com dados simulados no seu navegador: entre com demo e demo12345 ou crie uma conta.</AlertDescription>
            </Alert>
          )}
          {IS_MOCK_API && !IS_STATIC_MOCK && !expired && (
            <Alert>
              <AlertDescription>API simulada: entre com o usuário de teste definido em .env.mock.local (sem ele, demo e demo12345).</AlertDescription>
            </Alert>
          )}
          {formError && (
            <Alert variant="destructive">
              <AlertDescription>{formError}</AlertDescription>
            </Alert>
          )}
          <Field data-invalid={Boolean(errors.login)}>
            <FieldLabel htmlFor="login">Usuário ou email</FieldLabel>
            <Input id="login" autoComplete="username" aria-invalid={Boolean(errors.login)} {...form.register('login')} />
            <FieldError errors={[errors.login]} />
          </Field>
          <Field data-invalid={Boolean(errors.password)}>
            <FieldLabel htmlFor="password">Senha</FieldLabel>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              aria-invalid={Boolean(errors.password)}
              {...form.register('password')}
            />
            <FieldError errors={[errors.password]} />
          </Field>
          <Button type="submit" disabled={signIn.isPending}>
            {signIn.isPending && <Spinner />}
            Entrar
          </Button>
          <p className="text-center text-sm text-muted-foreground">
            Ainda não tem conta?{' '}
            <Link to={signupLink} className="font-medium text-foreground underline underline-offset-4">
              Criar conta
            </Link>
          </p>
        </FieldGroup>
      </form>
    </AuthLayout>
  )
}
