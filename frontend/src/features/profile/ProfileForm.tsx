import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'
import { updateProfile } from '@/api/client.ts'
import type { User } from '@/api/types.ts'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field.tsx'
import { Input } from '@/components/ui/input.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { Textarea } from '@/components/ui/textarea.tsx'
import { formatLongDate } from '@/lib/format.ts'
import { applyServerErrors } from '@/lib/formErrors.ts'
import { queryKeys } from '@/lib/queryKeys.ts'
import { bioField, emailField, fullNameField } from '@/lib/validation.ts'
import { useSetCurrentUser } from '@/session/currentUser.ts'

const profileSchema = z.object({
  full_name: fullNameField,
  email: emailField,
  bio: bioField,
  current_password: z.string(),
})

type ProfileValues = z.input<typeof profileSchema>

const FIELD_NAMES = ['full_name', 'email', 'bio', 'current_password'] as const

export function ProfileForm({ user }: { user: User }) {
  const queryClient = useQueryClient()
  const setCurrentUser = useSetCurrentUser()
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<ProfileValues, unknown, z.output<typeof profileSchema>>({
    resolver: zodResolver(profileSchema),
    defaultValues: { full_name: user.full_name, email: user.email, bio: user.bio ?? '', current_password: '' },
  })
  const { errors, isDirty } = form.formState
  const email = useWatch({ control: form.control, name: 'email' })
  const emailChanged = email.trim().toLowerCase() !== user.email

  const save = useMutation({
    mutationFn: updateProfile,
    onSuccess: (updated) => {
      setCurrentUser(updated)
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      form.reset({ full_name: updated.full_name, email: updated.email, bio: updated.bio ?? '', current_password: '' })
      toast.success('Perfil atualizado.')
    },
    onError: (error) => setFormError(applyServerErrors(error, form.setError, FIELD_NAMES)),
  })

  const onSubmit = form.handleSubmit((values) => {
    setFormError(null)
    if (emailChanged && !values.current_password) {
      form.setError('current_password', { type: 'required', message: 'Informe a senha atual para trocar o email.' })
      return
    }
    save.mutate({
      full_name: values.full_name,
      email: values.email,
      bio: values.bio.trim() === '' ? null : values.bio,
      ...(emailChanged ? { current_password: values.current_password } : {}),
    })
  })

  return (
    <form onSubmit={onSubmit} noValidate>
      <FieldGroup>
        {formError && (
          <Alert variant="destructive">
            <AlertDescription>{formError}</AlertDescription>
          </Alert>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field>
            <FieldLabel htmlFor="profile-username">Nome de usuário</FieldLabel>
            <Input id="profile-username" value={`@${user.username}`} readOnly disabled />
            <FieldDescription>O nome de usuário não pode ser alterado.</FieldDescription>
          </Field>
          <Field>
            <FieldLabel htmlFor="profile-created">Conta criada em</FieldLabel>
            <Input id="profile-created" value={formatLongDate(user.created_at)} readOnly disabled />
          </Field>
        </div>
        <Field data-invalid={Boolean(errors.full_name)}>
          <FieldLabel htmlFor="profile-full-name">Nome completo</FieldLabel>
          <Input id="profile-full-name" aria-invalid={Boolean(errors.full_name)} {...form.register('full_name')} />
          <FieldError errors={[errors.full_name]} />
        </Field>
        <Field data-invalid={Boolean(errors.email)}>
          <FieldLabel htmlFor="profile-email">Email</FieldLabel>
          <Input id="profile-email" type="email" aria-invalid={Boolean(errors.email)} {...form.register('email')} />
          <FieldError errors={[errors.email]} />
        </Field>
        {emailChanged && (
          <Field data-invalid={Boolean(errors.current_password)}>
            <FieldLabel htmlFor="profile-current-password">Senha atual</FieldLabel>
            <Input
              id="profile-current-password"
              type="password"
              autoComplete="current-password"
              aria-invalid={Boolean(errors.current_password)}
              {...form.register('current_password')}
            />
            <FieldDescription>Necessária para trocar o email.</FieldDescription>
            <FieldError errors={[errors.current_password]} />
          </Field>
        )}
        <Field data-invalid={Boolean(errors.bio)}>
          <FieldLabel htmlFor="profile-bio">Descrição</FieldLabel>
          <Textarea id="profile-bio" rows={3} aria-invalid={Boolean(errors.bio)} {...form.register('bio')} />
          <FieldError errors={[errors.bio]} />
        </Field>
        <div className="flex justify-end">
          <Button type="submit" disabled={!isDirty || save.isPending}>
            {save.isPending && <Spinner />}
            Salvar alterações
          </Button>
        </div>
      </FieldGroup>
    </form>
  )
}
