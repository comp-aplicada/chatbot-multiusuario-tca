import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { Link, useSearchParams } from 'react-router'
import { z } from 'zod'
import { ApiError, register as registerUser } from '@/api/client.ts'
import { AvatarPicker } from '@/components/AvatarPicker.tsx'
import { AuthLayout } from '@/components/layout/AuthLayout.tsx'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field.tsx'
import { Input } from '@/components/ui/input.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { Textarea } from '@/components/ui/textarea.tsx'
import { initials } from '@/lib/format.ts'
import { applyServerErrors } from '@/lib/formErrors.ts'
import { PATHS } from '@/lib/paths.ts'
import { avatarProblem, bioField, emailField, fullNameField, passwordField, readAsDataUrl, usernameField } from '@/lib/validation.ts'
import { useSetCurrentUser } from '@/session/currentUser.ts'

const signupSchema = z.object({
  full_name: fullNameField,
  username: usernameField,
  email: emailField,
  password: passwordField,
  bio: bioField,
})

type SignupValues = z.input<typeof signupSchema>

const FIELD_NAMES = ['full_name', 'username', 'email', 'password', 'bio'] as const

const AVATAR_ERROR_CODES = new Set(['unsupported_image', 'file_too_large'])

export function SignupPage() {
  const [searchParams] = useSearchParams()
  const setCurrentUser = useSetCurrentUser()
  const [formError, setFormError] = useState<string | null>(null)
  const [avatar, setAvatar] = useState<File | null>(null)
  const [avatarPreview, setAvatarPreview] = useState<string | null>(null)
  const [avatarError, setAvatarError] = useState<string | null>(null)
  const form = useForm<SignupValues, unknown, z.output<typeof signupSchema>>({
    resolver: zodResolver(signupSchema),
    defaultValues: { full_name: '', username: '', email: '', password: '', bio: '' },
  })
  const { errors } = form.formState
  const fullName = useWatch({ control: form.control, name: 'full_name' })

  const signUp = useMutation({
    mutationFn: registerUser,
    onSuccess: (user) => setCurrentUser(user),
    onError: (error) => {
      if (error instanceof ApiError && AVATAR_ERROR_CODES.has(error.code)) {
        setAvatarError(error.message)
        return
      }
      setFormError(applyServerErrors(error, form.setError, FIELD_NAMES))
    },
  })

  const onSubmit = form.handleSubmit((values) => {
    setFormError(null)
    signUp.mutate({ ...values, bio: values.bio || undefined, avatar })
  })

  async function pickAvatar(file: File) {
    const problem = avatarProblem(file)
    setAvatarError(problem)
    if (problem) {
      return
    }
    setAvatar(file)
    setAvatarPreview(await readAsDataUrl(file))
  }

  function clearAvatar() {
    setAvatar(null)
    setAvatarPreview(null)
    setAvatarError(null)
  }

  const next = searchParams.get('next')
  const loginLink = next ? `${PATHS.login}?${new URLSearchParams({ next })}` : PATHS.login

  return (
    <AuthLayout title="Criar conta" description="Cadastre-se para enviar e resumir PDFs.">
      <form onSubmit={onSubmit} noValidate>
        <FieldGroup>
          {formError && (
            <Alert variant="destructive">
              <AlertDescription>{formError}</AlertDescription>
            </Alert>
          )}
          <Field data-invalid={Boolean(avatarError)}>
            <FieldLabel>Foto de perfil (opcional)</FieldLabel>
            <AvatarPicker
              previewUrl={avatarPreview}
              fallback={initials(fullName)}
              onPick={(file) => void pickAvatar(file)}
              onClear={clearAvatar}
              disabled={signUp.isPending}
            />
            <FieldDescription>PNG, JPEG ou WebP de até 2 MB.</FieldDescription>
            {avatarError && <FieldError>{avatarError}</FieldError>}
          </Field>
          <Field data-invalid={Boolean(errors.full_name)}>
            <FieldLabel htmlFor="full_name">Nome completo</FieldLabel>
            <Input id="full_name" autoComplete="name" aria-invalid={Boolean(errors.full_name)} {...form.register('full_name')} />
            <FieldError errors={[errors.full_name]} />
          </Field>
          <Field data-invalid={Boolean(errors.username)}>
            <FieldLabel htmlFor="username">Nome de usuário</FieldLabel>
            <Input id="username" autoComplete="username" aria-invalid={Boolean(errors.username)} {...form.register('username')} />
            <FieldError errors={[errors.username]} />
          </Field>
          <Field data-invalid={Boolean(errors.email)}>
            <FieldLabel htmlFor="email">Email</FieldLabel>
            <Input id="email" type="email" autoComplete="email" aria-invalid={Boolean(errors.email)} {...form.register('email')} />
            <FieldError errors={[errors.email]} />
          </Field>
          <Field data-invalid={Boolean(errors.password)}>
            <FieldLabel htmlFor="password">Senha</FieldLabel>
            <Input
              id="password"
              type="password"
              autoComplete="new-password"
              aria-invalid={Boolean(errors.password)}
              {...form.register('password')}
            />
            <FieldDescription>De 8 a 128 caracteres, diferente do nome de usuário e do email.</FieldDescription>
            <FieldError errors={[errors.password]} />
          </Field>
          <Field data-invalid={Boolean(errors.bio)}>
            <FieldLabel htmlFor="bio">Descrição (opcional)</FieldLabel>
            <Textarea id="bio" rows={3} aria-invalid={Boolean(errors.bio)} {...form.register('bio')} />
            <FieldError errors={[errors.bio]} />
          </Field>
          <Button type="submit" disabled={signUp.isPending}>
            {signUp.isPending && <Spinner />}
            Criar conta
          </Button>
          <p className="text-center text-sm text-muted-foreground">
            Já tem conta?{' '}
            <Link to={loginLink} className="font-medium text-foreground underline underline-offset-4">
              Entrar
            </Link>
          </p>
        </FieldGroup>
      </form>
    </AuthLayout>
  )
}
