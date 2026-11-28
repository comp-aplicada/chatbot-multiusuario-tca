import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { ApiError, createSummary } from '@/api/client.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { summaryPath } from '@/lib/paths.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

export function useCreateSummary() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  return useMutation({
    mutationFn: createSummary,
    onSuccess: (summary) => {
      queryClient.setQueryData(queryKeys.summary(summary.id), summary)
      void queryClient.invalidateQueries({ queryKey: queryKeys.summaries })
      void queryClient.invalidateQueries({ queryKey: queryKeys.documents })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      void navigate(summaryPath(summary.id))
    },
    onError: (error) => {
      toast.error(error instanceof ApiError ? error.message : MESSAGES.networkError)
    },
  })
}
