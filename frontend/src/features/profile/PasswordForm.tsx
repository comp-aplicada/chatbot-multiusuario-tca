import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'
import { changePassword } from '@/api/client.ts'
import { Alert, AlertDescription } from '@/components/ui/alert.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field.tsx'
import { Input } from '@/components/ui/input.tsx'
import { Spinner } from '@/components/ui/spinner.tsx'
import { applyServerErrors } from '@/lib/formErrors.ts'
import { FIELD_MESSAGES, passwordField } from '@/lib/validation.ts'

const passwordSchema = z
  .object({
    current_password: z.string().min(1, FIELD_MESSAGES.required),
    new_password: passwordField,
    confirm_password: z.string(),
  })
  .refine((values) => values.new_password === values.confirm_password, {
    path: ['confirm_password'],
    message: 'As senhas não conferem.',
  })

type PasswordValues = z.infer<typeof passwordSchema>

const FIELD_NAMES = ['current_password', 'new_password'] as const

export function PasswordForm() {
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<PasswordValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current_password: '', new_password: '', confirm_password: '' },
  })
  const { errors } = form.formState

  const save = useMutation({
    mutationFn: changePassword,
    onSuccess: () => {
      form.reset()
      toast.success('Senha alterada. As outras sessões foram encerradas.')
    },
    onError: (error) => setFormError(applyServerErrors(error, form.setError, FIELD_NAMES)),
  })

  const onSubmit = form.handleSubmit((values) => {
    setFormError(null)
    save.mutate({ current_password: values.current_password, new_password: values.new_password })
  })

  return (
    <form onSubmit={onSubmit} noValidate>
      <FieldGroup>
        {formError && (
          <Alert variant="destructive">
            <AlertDescription>{formError}</AlertDescription>
          </Alert>
        )}
        <Field data-invalid={Boolean(errors.current_password)}>
          <FieldLabel htmlFor="password-current">Senha atual</FieldLabel>
          <Input
            id="password-current"
            type="password"
            autoComplete="current-password"
            aria-invalid={Boolean(errors.current_password)}
            {...form.register('current_password')}
          />
          <FieldError errors={[errors.current_password]} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field data-invalid={Boolean(errors.new_password)}>
            <FieldLabel htmlFor="password-new">Nova senha</FieldLabel>
            <Input
              id="password-new"
              type="password"
              autoComplete="new-password"
              aria-invalid={Boolean(errors.new_password)}
              {...form.register('new_password')}
            />
            <FieldDescription>De 8 a 128 caracteres.</FieldDescription>
            <FieldError errors={[errors.new_password]} />
          </Field>
          <Field data-invalid={Boolean(errors.confirm_password)}>
            <FieldLabel htmlFor="password-confirm">Confirmar nova senha</FieldLabel>
            <Input
              id="password-confirm"
              type="password"
              autoComplete="new-password"
              aria-invalid={Boolean(errors.confirm_password)}
              {...form.register('confirm_password')}
            />
            <FieldError errors={[errors.confirm_password]} />
          </Field>
        </div>
        <div className="flex justify-end">
          <Button type="submit" disabled={save.isPending}>
            {save.isPending && <Spinner />}
            Trocar senha
          </Button>
        </div>
      </FieldGroup>
    </form>
  )
}
