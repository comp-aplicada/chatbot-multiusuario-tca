import type { FieldValues, Path, UseFormSetError } from 'react-hook-form'
import { ApiError } from '@/api/client.ts'
import { MESSAGES } from '@/lib/messages.ts'

const CONFLICT_FIELDS: Record<string, string> = {
  username_taken: 'username',
  email_taken: 'email',
  wrong_password: 'current_password',
}

export function applyServerErrors<T extends FieldValues>(
  error: unknown,
  setError: UseFormSetError<T>,
  fieldNames: readonly Path<T>[],
): string | null {
  if (!(error instanceof ApiError)) {
    return MESSAGES.networkError
  }
  const known = new Set<string>(fieldNames)
  let placed = false
  for (const [field, message] of Object.entries(error.fields)) {
    if (known.has(field)) {
      setError(field as Path<T>, { type: 'server', message })
      placed = true
    }
  }
  const conflictField = CONFLICT_FIELDS[error.code]
  if (conflictField && known.has(conflictField)) {
    setError(conflictField as Path<T>, { type: 'server', message: error.message })
    placed = true
  }
  return placed ? null : error.message
}
