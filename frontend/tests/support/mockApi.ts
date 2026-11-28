import { vi } from 'vitest'
import { createMockApi, type MockApiOptions } from '../../mock-api/app.ts'

export const TEST_ORIGIN = 'http://localhost:3000'

interface CallInit {
  method?: string
  headers?: HeadersInit
  body?: BodyInit | null
}

export interface MockApiOverrides extends MockApiOptions {
  uploadDelayMs?: number
}

async function toServerFormData(form: FormData): Promise<FormData> {
  const serverForm = await new Response(new URLSearchParams()).formData()
  for (const [name, value] of form.entries()) {
    if (typeof value === 'string') {
      serverForm.append(name, value)
    } else {
      const blob = await new Response(await value.arrayBuffer()).blob()
      serverForm.append(name, blob, value.name)
    }
  }
  return serverForm
}

function totalFormBytes(form: FormData): number {
  let total = 0
  for (const [, value] of form.entries()) {
    total += typeof value === 'string' ? value.length : value.size
  }
  return total
}

export function installMockApi(overrides: MockApiOverrides = {}) {
  const { uploadDelayMs = 0, ...options } = overrides
  const api = createMockApi({ seed: true, processingDelayMs: 10, completionDelayMs: 30, ...options })
  const cookies = new Map<string, string>()
  const calls: string[] = []

  async function call(path: string, init: CallInit = {}): Promise<Response> {
    const method = init.method ?? 'GET'
    calls.push(`${method} ${path}`)
    const headers = new Headers(init.headers)
    headers.set('Origin', TEST_ORIGIN)
    if (cookies.size > 0) {
      headers.set('Cookie', [...cookies].map(([name, value]) => `${name}=${value}`).join('; '))
    }
    const body = init.body instanceof FormData ? await toServerFormData(init.body) : (init.body ?? null)
    const response = await api.handle(new Request(new URL(path, TEST_ORIGIN), { method, headers, body }))
    for (const cookie of response.headers.getSetCookie()) {
      const [pair = ''] = cookie.split(';')
      const [name = '', ...rest] = pair.split('=')
      if (/max-age=0/i.test(cookie)) {
        cookies.delete(name)
      } else {
        cookies.set(name, rest.join('='))
      }
    }
    return response
  }

  class MockXMLHttpRequest {
    status = 0
    responseText = ''
    upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null }
    onload: (() => void) | null = null
    onerror: (() => void) | null = null
    private method = 'GET'
    private url = ''

    open(method: string, url: string) {
      this.method = method
      this.url = url
    }

    send(body: FormData) {
      const total = totalFormBytes(body)
      const run = async () => {
        this.upload.onprogress?.(new ProgressEvent('progress', { lengthComputable: true, loaded: Math.round(total / 2), total }))
        if (uploadDelayMs > 0) {
          await new Promise((resolve) => setTimeout(resolve, uploadDelayMs))
        }
        const response = await call(this.url, { method: this.method, body })
        this.upload.onprogress?.(new ProgressEvent('progress', { lengthComputable: true, loaded: total, total }))
        this.status = response.status
        this.responseText = await response.text()
        this.onload?.()
      }
      run().catch(() => this.onerror?.())
    }
  }

  const fetchMock = vi
    .spyOn(globalThis, 'fetch')
    .mockImplementation((input, init) => call(String(input), init ?? {}))
  vi.stubGlobal('XMLHttpRequest', MockXMLHttpRequest)

  return { api, calls, fetchMock, cookies }
}
