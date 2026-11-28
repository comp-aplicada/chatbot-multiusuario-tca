import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { ApiError, deleteAvatar, uploadAvatar } from '@/api/client.ts'
import type { User } from '@/api/types.ts'
import { AvatarPicker } from '@/components/AvatarPicker.tsx'
import { initials } from '@/lib/format.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { queryKeys } from '@/lib/queryKeys.ts'
import { avatarProblem } from '@/lib/validation.ts'
import { useSetCurrentUser } from '@/session/currentUser.ts'

export function AvatarSection({ user }: { user: User }) {
  const queryClient = useQueryClient()
  const setCurrentUser = useSetCurrentUser()
  const [error, setError] = useState<string | null>(null)

  function handleError(cause: unknown) {
    setError(cause instanceof ApiError ? cause.message : MESSAGES.networkError)
  }

  const upload = useMutation({
    mutationFn: uploadAvatar,
    onSuccess: (updated) => {
      setCurrentUser(updated)
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      toast.success('Foto atualizada.')
    },
    onError: handleError,
  })

  const remove = useMutation({
    mutationFn: deleteAvatar,
    onSuccess: () => {
      setCurrentUser({ ...user, avatar_url: null })
      void queryClient.invalidateQueries({ queryKey: queryKeys.me })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      toast.success('Foto removida.')
    },
    onError: handleError,
  })

  function pick(file: File) {
    const problem = avatarProblem(file)
    setError(problem)
    if (!problem) {
      upload.mutate(file)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <AvatarPicker
        previewUrl={user.avatar_url}
        fallback={initials(user.full_name)}
        onPick={pick}
        onClear={() => remove.mutate()}
        disabled={upload.isPending || remove.isPending}
        label="Trocar foto"
      />
      <p className="text-xs text-muted-foreground">PNG, JPEG ou WebP de até 2 MB. A imagem é recortada para no máximo 512 por 512 pixels.</p>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  )
}
