/// <reference lib="webworker" />
import { type MockApi, type MockApiState, SESSION_HEADER, createMockApi } from './app.ts'

declare const self: ServiceWorkerGlobalScope

type StoredMeta = Omit<MockApiState, 'documents'> & { documentIds: string[] }
type StoredDocument = MockApiState['documents'][number]

const DB_NAME = 'tca-mock-api'
const DB_VERSION = 1
const META_STORE = 'meta'
const DOCUMENT_STORE = 'documents'
const STATE_KEY = 'state'
const SESSION_KEY = 'session'
const UNSAVED_PATHS = [/^\/api\/documents\/[^/]+\/file$/, /^\/api\/users\/me\/avatar$/]

function promised<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

function completed(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve()
    transaction.onerror = () => reject(transaction.error)
    transaction.onabort = () => reject(transaction.error)
  })
}

function openDatabase(): Promise<IDBDatabase> {
  const request = indexedDB.open(DB_NAME, DB_VERSION)
  request.onupgradeneeded = () => {
    request.result.createObjectStore(META_STORE)
    request.result.createObjectStore(DOCUMENT_STORE, { keyPath: 'id' })
  }
  return promised(request)
}

const database = openDatabase()
let sessionToken: string | null = null
let savedDocumentIds = new Set<string>()
let saving: Promise<void> = Promise.resolve()

async function loadState(): Promise<MockApiState | null> {
  const db = await database
  const transaction = db.transaction([META_STORE, DOCUMENT_STORE], 'readonly')
  const meta = transaction.objectStore(META_STORE)
  const [state, token, documents] = await Promise.all([
    promised<StoredMeta | undefined>(meta.get(STATE_KEY)),
    promised<string | undefined>(meta.get(SESSION_KEY)),
    promised<StoredDocument[]>(transaction.objectStore(DOCUMENT_STORE).getAll()),
  ])
  if (!state) {
    return null
  }
  sessionToken = token ?? null
  const kept = new Set(state.documentIds)
  const restored = documents.filter((document) => kept.has(document.id))
  savedDocumentIds = new Set(restored.map((document) => document.id))
  return {
    users: state.users,
    sessions: state.sessions,
    documents: restored,
    summaries: state.summaries,
    summaryRequests: state.summaryRequests,
    loginFailures: state.loginFailures,
  }
}

async function persist(api: MockApi): Promise<void> {
  const { documents, ...rest } = api.exportState()
  const db = await database
  const transaction = db.transaction([META_STORE, DOCUMENT_STORE], 'readwrite')
  const documentStore = transaction.objectStore(DOCUMENT_STORE)
  const currentIds = new Set(documents.map((document) => document.id))
  for (const document of documents) {
    if (!savedDocumentIds.has(document.id)) {
      documentStore.put(document)
    }
  }
  for (const id of savedDocumentIds) {
    if (!currentIds.has(id)) {
      documentStore.delete(id)
    }
  }
  const meta = transaction.objectStore(META_STORE)
  const stored: StoredMeta = { ...rest, documentIds: [...currentIds] }
  meta.put(stored, STATE_KEY)
  if (sessionToken) {
    meta.put(sessionToken, SESSION_KEY)
  } else {
    meta.delete(SESSION_KEY)
  }
  await completed(transaction)
  savedDocumentIds = currentIds
}

function queueSave(api: MockApi): Promise<void> {
  saving = saving.then(() => persist(api)).catch(() => undefined)
  return saving
}

async function startApi(): Promise<MockApi> {
  const state = await loadState().catch(() => null)
  const api = createMockApi({ seed: true, sessionTransport: 'header', initialState: state ?? undefined })
  if (!state) {
    await queueSave(api)
  }
  return api
}

const apiReady = startApi()

async function forward(request: Request): Promise<Response> {
  const api = await apiReady
  const headers = new Headers(request.headers)
  headers.delete(SESSION_HEADER)
  if (sessionToken) {
    headers.set(SESSION_HEADER, sessionToken)
  }
  const hasBody = request.method !== 'GET' && request.method !== 'HEAD'
  const response = await api.handle(
    new Request(request.url, { method: request.method, headers, body: hasBody ? await request.arrayBuffer() : undefined }),
  )
  const nextToken = response.headers.get(SESSION_HEADER)
  if (nextToken !== null) {
    sessionToken = nextToken || null
  }
  const responseHeaders = new Headers(response.headers)
  responseHeaders.delete(SESSION_HEADER)
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers: responseHeaders })
}

self.addEventListener('install', (event) => {
  event.waitUntil(self.skipWaiting())
})

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim())
})

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url)
  if (url.origin !== self.location.origin || !url.pathname.startsWith('/api/')) {
    return
  }
  const response = forward(event.request)
  event.respondWith(response)
  if (!UNSAVED_PATHS.some((pattern) => pattern.test(url.pathname))) {
    event.waitUntil(response.then(() => apiReady).then((api) => queueSave(api)).catch(() => undefined))
  }
})
