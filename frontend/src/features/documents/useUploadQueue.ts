import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { ApiError, uploadDocument } from '@/api/client.ts'
import type { DocumentItem } from '@/api/types.ts'
import { MAX_UPLOAD_BYTES, MESSAGES } from '@/lib/messages.ts'
import { queryKeys } from '@/lib/queryKeys.ts'

export type UploadStatus = 'queued' | 'uploading' | 'done' | 'error'

export interface UploadItem {
  id: string
  name: string
  size: number
  progress: number
  status: UploadStatus
  error: string | null
  document: DocumentItem | null
}

export function localUploadProblem(file: File): string | null {
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    return MESSAGES.unsupportedFile
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return MESSAGES.fileTooLarge
  }
  return null
}

export function useUploadQueue() {
  const queryClient = useQueryClient()
  const [items, setItems] = useState<UploadItem[]>([])
  const chain = useRef<Promise<void>>(Promise.resolve())

  function update(id: string, patch: Partial<UploadItem>) {
    setItems((current) => current.map((item) => (item.id === id ? { ...item, ...patch } : item)))
  }

  async function uploadOne(id: string, file: File) {
    update(id, { status: 'uploading', progress: 0 })
    try {
      const document = await uploadDocument(file, (fraction) => update(id, { progress: Math.round(fraction * 100) }))
      update(id, { status: 'done', progress: 100, document })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.documents }),
        queryClient.invalidateQueries({ queryKey: queryKeys.dashboard }),
      ])
    } catch (error) {
      update(id, { status: 'error', error: error instanceof ApiError ? error.message : MESSAGES.networkError })
    }
  }

  function enqueue(files: File[]) {
    const created = files.map((file) => {
      const problem = localUploadProblem(file)
      const item: UploadItem = {
        id: crypto.randomUUID(),
        name: file.name,
        size: file.size,
        progress: 0,
        status: problem ? 'error' : 'queued',
        error: problem,
        document: null,
      }
      return { item, file }
    })
    setItems((current) => [...created.map(({ item }) => item), ...current])
    for (const { item, file } of created) {
      if (item.status === 'queued') {
        chain.current = chain.current.then(() => uploadOne(item.id, file))
      }
    }
  }

  function clearFinished() {
    setItems((current) => current.filter((item) => item.status === 'queued' || item.status === 'uploading'))
  }

  return { items, enqueue, clearFinished }
}
