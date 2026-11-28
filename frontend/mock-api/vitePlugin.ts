import type { IncomingMessage, ServerResponse } from 'node:http'
import { Readable } from 'node:stream'
import type { Plugin } from 'vite'
import { type MockApiOptions, createMockApi } from './app.ts'

function toRequest(req: IncomingMessage): Request {
  const host = req.headers.host ?? 'localhost'
  const url = new URL(req.url ?? '/', `http://${host}`)
  const headers = new Headers()
  for (const [key, value] of Object.entries(req.headers)) {
    if (Array.isArray(value)) {
      for (const item of value) {
        headers.append(key, item)
      }
    } else if (value !== undefined) {
      headers.set(key, value)
    }
  }
  const hasBody = req.method !== 'GET' && req.method !== 'HEAD'
  const init: RequestInit & { duplex?: 'half' } = { method: req.method, headers }
  if (hasBody) {
    init.body = Readable.toWeb(req) as ReadableStream<Uint8Array>
    init.duplex = 'half'
  }
  return new Request(url, init)
}

async function sendResponse(response: Response, res: ServerResponse) {
  res.statusCode = response.status
  for (const [key, value] of response.headers) {
    if (key.toLowerCase() !== 'set-cookie') {
      res.setHeader(key, value)
    }
  }
  const cookies = response.headers.getSetCookie()
  if (cookies.length > 0) {
    res.setHeader('Set-Cookie', cookies)
  }
  res.end(Buffer.from(await response.arrayBuffer()))
}

export function mockApiPlugin(demoUser: MockApiOptions['demoUser'] = {}): Plugin {
  return {
    name: 'tca-mock-api',
    apply: 'serve',
    configureServer(server) {
      const api = createMockApi({ seed: true, demoUser })
      server.middlewares.use((req, res, next) => {
        if (!req.url?.startsWith('/api/')) {
          next()
          return
        }
        api
          .handle(toRequest(req))
          .then((response) => sendResponse(response, res))
          .catch(next)
      })
    },
  }
}
