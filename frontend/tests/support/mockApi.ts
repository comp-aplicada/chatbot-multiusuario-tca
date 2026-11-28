import { vi } from 'vitest'
import { createMockApi, type MockApiOptions } from '../../mock-api/app.ts'

export const TEST_ORIGIN = 'http://localhost:3000'

interface CallInit {
  method?: string
  headers?: HeadersInit
  body?: BodyInit | null
}

interface UploadProgress {
  lengthComputable: boolean
  loaded: number
  total: number
}

export interface MockApiOverrides extends MockApiOptions {
  uploadDelayMs?: number
}

async function toMultipart(form: FormData): Promise<{ body: Uint8Array<ArrayBuffer>; contentType: string }> {
  const boundary = `----mock-${crypto.randomUUID()}`
  const encoder = new TextEncoder()
  const chunks: Uint8Array[] = []
  for (const [name, value] of form.entries()) {
    if (typeof value === 'string') {
      chunks.push(encoder.encode(`--${boundary}\r\nContent-Disposition: form-data; name="${name}"\r\n\r\n${value}\r\n`))
    } else {
      const type = value.type || 'application/octet-stream'
      chunks.push(
        encoder.encode(
          `--${boundary}\r\nContent-Disposition: form-data; name="${name}"; filename="${value.name}"\r\nContent-Type: ${type}\r\n\r\n`,
        ),
      )
      chunks.push(new Uint8Array(await value.arrayBuffer()))
      chunks.push(encoder.encode('\r\n'))
    }
  }
  chunks.push(encoder.encode(`--${boundary}--\r\n`))
  const body = new Uint8Array(new ArrayBuffer(chunks.reduce((sum, chunk) => sum + chunk.byteLength, 0)))
  let offset = 0
  for (const chunk of chunks) {
    body.set(chunk, offset)
    offset += chunk.byteLength
  }
  return { body, contentType: `multipart/form-data; boundary=${boundary}` }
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
    let body: BodyInit | null = init.body ?? null
    if (init.body instanceof FormData) {
      const multipart = await toMultipart(init.body)
      body = multipart.body
      headers.set('Content-Type', multipart.contentType)
    }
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
    upload: { onprogress: ((event: UploadProgress) => void) | null } = { onprogress: null }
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
        this.upload.onprogress?.({ lengthComputable: true, loaded: Math.round(total / 2), total })
        if (uploadDelayMs > 0) {
          await new Promise((resolve) => setTimeout(resolve, uploadDelayMs))
        }
        const response = await call(this.url, { method: this.method, body })
        this.upload.onprogress?.({ lengthComputable: true, loaded: total, total })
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
