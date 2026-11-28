import { describe, expect, it, vi } from 'vitest'
import { ApiError, NETWORK_ERROR, getMe, listDocuments, uploadDocument } from '@/api/client.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { installMockApi } from './support/mockApi.ts'

class HtmlErrorXhr {
  status = 413
  responseText = '<html><body>413 Request Entity Too Large</body></html>'
  upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  open() {}
  send() {
    queueMicrotask(() => this.onload?.())
  }
}

async function captureError(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    if (error instanceof ApiError) {
      return error
    }
    throw error
  }
  throw new Error('The promise should have failed')
}

describe('api client', () => {
  it('turns a 413 without JSON from the proxy into file_too_large', async () => {
    vi.stubGlobal('XMLHttpRequest', HtmlErrorXhr)
    const file = new File(['%PDF-1.4'], 'grande.pdf', { type: 'application/pdf' })

    const error = await captureError(uploadDocument(file, () => undefined))

    expect(error.status).toBe(413)
    expect(error.code).toBe('file_too_large')
    expect(error.message).toBe(MESSAGES.fileTooLarge)
  })

  it('keeps the API error code and message', async () => {
    installMockApi()

    const error = await captureError(listDocuments())

    expect(error.status).toBe(401)
    expect(error.code).toBe('unauthenticated')
    expect(error.message).toBe('Faça login para continuar.')
  })

  it('reports a network failure with the generic message', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))

    const error = await captureError(getMe())

    expect(error.code).toBe(NETWORK_ERROR)
    expect(error.message).toBe(MESSAGES.networkError)
  })

  it('sends relative URLs so the session cookie goes along', async () => {
    const { fetchMock } = installMockApi()

    await listDocuments({ q: 'relatorio', limit: 10 }).catch(() => undefined)

    expect(fetchMock).toHaveBeenCalledWith('/api/documents?q=relatorio&limit=10', undefined)
  })
})
