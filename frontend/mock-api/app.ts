import { SCANNED_DOCUMENT_NAME, SEED_DOCUMENTS, consolidatedSummaryMarkdown, singleSummaryMarkdown } from './content.ts'
import {
  ERROR_MESSAGES,
  HttpError,
  SUMMARY_ERROR_MESSAGES,
  type SummaryErrorCode,
  apiError,
  errorResponse,
  invalidRequest,
  isoDate,
  json,
  noContent,
  readCookie,
  readFormBody,
  readJsonBody,
  validationError,
} from './http.ts'
import { buildPdf, countPdfPages, hasPdfSignature, isEncryptedPdf } from './pdf.ts'
import {
  FIELD_MESSAGES,
  detectImageType,
  isUuid,
  normalizeBio,
  normalizeEmail,
  normalizeFullName,
  normalizeUsername,
  passwordProblem,
} from './validation.ts'

const MODEL = 'Qwen/Qwen3.8-27B'
const MIB = 1024 * 1024
const COOKIE_NAME = 'tca_session'
const SESSION_TTL_MS = 12 * 60 * 60 * 1000
const UPLOAD_MAX_BYTES = 50 * MIB
const USER_QUOTA_BYTES = 500 * MIB
const AVATAR_MAX_BYTES = 2 * MIB
const MULTI_MAX_DOCS = 10
const MAX_ACTIVE_PER_USER = 3
const DAILY_LIMIT = 50
const LOGIN_MAX_FAILURES = 5
const LOGIN_LOCKOUT_MS = 15 * 60 * 1000
const DAY_MS = 24 * 60 * 60 * 1000
const CHARS_PER_PAGE = 1800
const MAP_REDUCE_MIN_PAGES = 40

export const DEMO_CREDENTIALS = { login: 'demo', password: 'demo12345' } as const

type SummaryKind = 'single' | 'multi'
type SummaryStatus = 'pending' | 'processing' | 'done' | 'failed'
type SummaryStrategy = 'direct' | 'map_reduce' | 'consolidated'

interface StoredUser {
  id: string
  fullName: string
  username: string
  email: string
  password: string
  bio: string | null
  avatar: { bytes: Uint8Array<ArrayBuffer>; type: string } | null
  createdAt: number
  updatedAt: number
}

interface StoredDocument {
  id: string
  userId: string
  name: string
  bytes: Uint8Array<ArrayBuffer>
  pageCount: number
  textChars: number
  hasText: boolean
  createdAt: number
}

interface StoredSource {
  documentId: string | null
  name: string
}

interface StoredSummary {
  id: string
  userId: string
  kind: SummaryKind
  status: SummaryStatus
  sources: StoredSource[]
  content: string | null
  errorCode: SummaryErrorCode | null
  strategy: SummaryStrategy | null
  llmCalls: number
  promptTokens: number
  completionTokens: number
  createdAt: number
  finishedAt: number | null
  isChild: boolean
}

interface LoginFailures {
  attempts: number[]
  lockedUntil: number
}

interface Context {
  request: Request
  url: URL
  params: string[]
}

type Handler = (context: Context) => Promise<Response> | Response

interface Route {
  method: string
  pattern: RegExp
  handler: Handler
}

export interface MockApiOptions {
  seed?: boolean
  processingDelayMs?: number
  completionDelayMs?: number
  now?: () => number
  demoUser?: { email?: string; password?: string }
  sessionTransport?: 'cookie' | 'header'
  initialState?: MockApiState
}

export const SESSION_HEADER = 'X-Mock-Session'

interface StoredSession {
  userId: string
  expiresAt: number
}

export interface MockApiState {
  users: StoredUser[]
  sessions: [string, StoredSession][]
  documents: StoredDocument[]
  summaries: StoredSummary[]
  summaryRequests: [string, number[]][]
  loginFailures: [string, LoginFailures][]
}

export interface MockApi {
  handle(request: Request): Promise<Response>
  exportState(): MockApiState
}

function sanitizeFileName(name: string): string {
  const base = name.split(/[\\/]/).pop() ?? ''
  const cleaned = Array.from(base)
    .filter((character) => {
      const code = character.charCodeAt(0)
      return code >= 32 && code !== 127
    })
    .join('')
    .trim()
  return (cleaned || 'documento.pdf').slice(0, 255)
}

async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export function createMockApi(options: MockApiOptions = {}): MockApi {
  const now = options.now ?? (() => Date.now())
  const processingDelayMs = options.processingDelayMs ?? 1200
  const completionDelayMs = options.completionDelayMs ?? 5000
  const headerTransport = options.sessionTransport === 'header'

  const users = new Map<string, StoredUser>()
  const sessions = new Map<string, StoredSession>()
  const documents = new Map<string, StoredDocument>()
  const summaries = new Map<string, StoredSummary>()
  const summaryRequests = new Map<string, number[]>()
  const loginFailures = new Map<string, LoginFailures>()

  function userJson(user: StoredUser) {
    return {
      id: user.id,
      full_name: user.fullName,
      username: user.username,
      email: user.email,
      bio: user.bio,
      avatar_url: user.avatar ? `/api/users/me/avatar?v=${Math.floor(user.updatedAt / 1000)}` : null,
      created_at: isoDate(user.createdAt),
    }
  }

  function summariesUsing(documentId: string): StoredSummary[] {
    return [...summaries.values()].filter((summary) => summary.sources.some((source) => source.documentId === documentId))
  }

  function documentJson(document: StoredDocument) {
    return {
      id: document.id,
      name: document.name,
      size_bytes: document.bytes.byteLength,
      page_count: document.pageCount,
      has_text: document.hasText,
      created_at: isoDate(document.createdAt),
      summary_count: summariesUsing(document.id).length,
    }
  }

  function summaryJson(summary: StoredSummary, withContent: boolean) {
    const base = {
      id: summary.id,
      kind: summary.kind,
      status: summary.status,
      documents: summary.sources.map((source) => ({ id: source.documentId, name: source.name })),
      error: summary.errorCode ? { code: summary.errorCode, message: SUMMARY_ERROR_MESSAGES[summary.errorCode] } : null,
      strategy: summary.strategy,
      model: MODEL,
      llm_calls: summary.llmCalls,
      prompt_tokens: summary.promptTokens,
      completion_tokens: summary.completionTokens,
      created_at: isoDate(summary.createdAt),
      finished_at: summary.finishedAt === null ? null : isoDate(summary.finishedAt),
      duration_ms: summary.finishedAt === null ? null : summary.finishedAt - summary.createdAt,
    }
    return withContent ? { ...base, content: summary.status === 'done' ? summary.content : null } : base
  }

  function sessionHeaders(token: string): Record<string, string> {
    if (headerTransport) {
      return { [SESSION_HEADER]: token }
    }
    return { 'Set-Cookie': `${COOKIE_NAME}=${token}; HttpOnly; SameSite=Lax; Path=/api; Max-Age=${SESSION_TTL_MS / 1000}` }
  }

  function clearedSessionHeaders(): Record<string, string> {
    if (headerTransport) {
      return { [SESSION_HEADER]: '' }
    }
    return { 'Set-Cookie': `${COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/api; Max-Age=0` }
  }

  async function openSession(userId: string): Promise<string> {
    const token = crypto.randomUUID().replaceAll('-', '') + crypto.randomUUID().replaceAll('-', '')
    sessions.set(await sha256Hex(token), { userId, expiresAt: now() + SESSION_TTL_MS })
    return token
  }

  async function currentSessionHash(request: Request): Promise<string | null> {
    const token = headerTransport ? request.headers.get(SESSION_HEADER) : readCookie(request, COOKIE_NAME)
    return token ? sha256Hex(token) : null
  }

  async function requireUser(request: Request): Promise<StoredUser> {
    const hash = await currentSessionHash(request)
    const session = hash ? sessions.get(hash) : undefined
    if (!hash || !session || session.expiresAt <= now()) {
      if (hash) {
        sessions.delete(hash)
      }
      throw apiError(401, 'unauthenticated')
    }
    const user = users.get(session.userId)
    if (!user) {
      throw apiError(401, 'unauthenticated')
    }
    return user
  }

  function findUserByLogin(login: string): StoredUser | undefined {
    const lowered = login.trim().toLowerCase()
    return [...users.values()].find((user) => user.username === lowered || user.email === lowered)
  }

  function usernameTaken(username: string, exceptId?: string): boolean {
    return [...users.values()].some((user) => user.username === username && user.id !== exceptId)
  }

  function emailTaken(email: string, exceptId?: string): boolean {
    return [...users.values()].some((user) => user.email === email && user.id !== exceptId)
  }

  function ownedDocument(user: StoredUser, id: string): StoredDocument {
    const document = isUuid(id) ? documents.get(id) : undefined
    if (!document || document.userId !== user.id) {
      throw apiError(404, 'document_not_found')
    }
    return document
  }

  function ownedSummary(user: StoredUser, id: string): StoredSummary {
    const summary = isUuid(id) ? summaries.get(id) : undefined
    if (!summary || summary.userId !== user.id) {
      throw apiError(404, 'summary_not_found')
    }
    return summary
  }

  function isActive(summary: StoredSummary): boolean {
    return summary.status === 'pending' || summary.status === 'processing'
  }

  function storageUsed(userId: string): number {
    let total = 0
    for (const document of documents.values()) {
      if (document.userId === userId) {
        total += document.bytes.byteLength
      }
    }
    return total
  }

  function newestFirst<T extends { createdAt: number }>(items: T[]): T[] {
    return [...items].sort((left, right) => right.createdAt - left.createdAt)
  }

  function paging(url: URL): { limit: number; offset: number } {
    const limitText = url.searchParams.get('limit')
    const offsetText = url.searchParams.get('offset')
    const limit = limitText === null ? 50 : Number(limitText)
    const offset = offsetText === null ? 0 : Number(offsetText)
    if (!Number.isInteger(limit) || limit < 1 || limit > 100) {
      throw invalidRequest('limit deve estar entre 1 e 100.')
    }
    if (!Number.isInteger(offset) || offset < 0) {
      throw invalidRequest('offset deve ser maior ou igual a 0.')
    }
    return { limit, offset }
  }

  function singleStrategy(document: StoredDocument | undefined): { strategy: SummaryStrategy; calls: number } {
    const pages = document?.pageCount ?? 1
    if (pages >= MAP_REDUCE_MIN_PAGES) {
      return { strategy: 'map_reduce', calls: Math.ceil(pages / 20) + 1 }
    }
    return { strategy: 'direct', calls: 1 }
  }

  function shouldFail(summary: StoredSummary): boolean {
    return summary.sources.some((source) => source.name.toLowerCase().includes('erro'))
  }

  function finishSingle(summary: StoredSummary) {
    if (summary.status !== 'processing') {
      return
    }
    const source = summary.sources[0]
    const document = source?.documentId ? documents.get(source.documentId) : undefined
    summary.finishedAt = now()
    if (shouldFail(summary)) {
      summary.status = 'failed'
      summary.errorCode = 'llm_unavailable'
      summary.llmCalls = 1
      return
    }
    const { strategy, calls } = singleStrategy(document)
    summary.status = 'done'
    summary.strategy = strategy
    summary.llmCalls = calls
    summary.promptTokens = Math.ceil((document?.textChars ?? CHARS_PER_PAGE) / 3)
    summary.completionTokens = 550 + (calls - 1) * 200
    summary.content = singleSummaryMarkdown(source?.name ?? 'documento', document?.pageCount ?? 1)
  }

  function startSingle(summary: StoredSummary) {
    setTimeout(() => {
      if (summary.status !== 'pending') {
        return
      }
      summary.status = 'processing'
      setTimeout(() => finishSingle(summary), completionDelayMs)
    }, processingDelayMs)
  }

  function reusableSingle(documentId: string): StoredSummary | undefined {
    return newestFirst([...summaries.values()]).find(
      (summary) =>
        summary.kind === 'single' &&
        summary.status === 'done' &&
        summary.sources[0]?.documentId === documentId,
    )
  }

  function createSummaryRecord(userId: string, kind: SummaryKind, sources: StoredSource[], isChild: boolean): StoredSummary {
    const summary: StoredSummary = {
      id: crypto.randomUUID(),
      userId,
      kind,
      status: isChild ? 'processing' : 'pending',
      sources,
      content: null,
      errorCode: null,
      strategy: null,
      llmCalls: 0,
      promptTokens: 0,
      completionTokens: 0,
      createdAt: now(),
      finishedAt: null,
      isChild,
    }
    summaries.set(summary.id, summary)
    return summary
  }

  function finishMulti(multi: StoredSummary, children: StoredSummary[]) {
    if (multi.status !== 'processing') {
      return
    }
    const failedChild = children.find((child) => child.status === 'failed')
    if (failedChild) {
      multi.status = 'failed'
      multi.errorCode = failedChild.errorCode
      multi.finishedAt = now()
      return
    }
    setTimeout(() => {
      if (multi.status !== 'processing') {
        return
      }
      multi.status = 'done'
      multi.strategy = 'consolidated'
      multi.llmCalls = 1
      multi.promptTokens = 700 * multi.sources.length
      multi.completionTokens = 750
      multi.finishedAt = now()
      multi.content = consolidatedSummaryMarkdown(multi.sources.map((source) => source.name))
    }, Math.round(completionDelayMs / 2))
  }

  function startMulti(multi: StoredSummary) {
    setTimeout(() => {
      if (multi.status !== 'pending') {
        return
      }
      multi.status = 'processing'
      const children: StoredSummary[] = []
      for (const source of multi.sources) {
        if (source.documentId && !reusableSingle(source.documentId)) {
          children.push(createSummaryRecord(multi.userId, 'single', [{ ...source }], true))
        }
      }
      if (children.length === 0) {
        finishMulti(multi, [])
        return
      }
      setTimeout(() => {
        for (const child of children) {
          finishSingle(child)
        }
        finishMulti(multi, children)
      }, completionDelayMs)
    }, processingDelayMs)
  }

  function checkOrigin(request: Request, url: URL) {
    const origin = request.headers.get('Origin')
    const referer = request.headers.get('Referer')
    let source: string | null = origin
    if (!source && referer) {
      try {
        source = new URL(referer).origin
      } catch {
        source = null
      }
    }
    if (source !== url.origin) {
      throw apiError(403, 'forbidden_origin')
    }
  }

  function loginKey(request: Request, login: string): string {
    const ip = request.headers.get('X-Real-IP') ?? 'local'
    return `${ip}|${login.trim().toLowerCase()}`
  }

  function lockedSeconds(key: string): number {
    const state = loginFailures.get(key)
    if (!state || state.lockedUntil <= now()) {
      return 0
    }
    return Math.ceil((state.lockedUntil - now()) / 1000)
  }

  function registerFailure(key: string) {
    const current = now()
    const state = loginFailures.get(key) ?? { attempts: [], lockedUntil: 0 }
    state.attempts = state.attempts.filter((time) => current - time < LOGIN_LOCKOUT_MS)
    state.attempts.push(current)
    if (state.attempts.length >= LOGIN_MAX_FAILURES) {
      state.lockedUntil = current + LOGIN_LOCKOUT_MS
    }
    loginFailures.set(key, state)
  }

  function imageFrom(bytes: Uint8Array<ArrayBuffer>): { bytes: Uint8Array<ArrayBuffer>; type: string } {
    if (bytes.byteLength > AVATAR_MAX_BYTES) {
      throw apiError(413, 'avatar_too_large')
    }
    const type = detectImageType(bytes)
    if (!type) {
      throw apiError(415, 'unsupported_image')
    }
    return { bytes, type }
  }

  async function register({ request }: Context): Promise<Response> {
    const form = await readFormBody(request)
    const fields: Record<string, string> = {}
    const fullName = normalizeFullName(form.text('full_name'))
    const username = normalizeUsername(form.text('username'))
    const email = normalizeEmail(form.text('email'))
    const password = form.text('password')
    const bio = normalizeBio(form.has('bio') ? form.text('bio') : null)
    if (!fullName) fields.full_name = FIELD_MESSAGES.fullName
    if (!username) fields.username = FIELD_MESSAGES.username
    if (!email) fields.email = FIELD_MESSAGES.email
    const problem = passwordProblem(password, username ?? '', email ?? '')
    if (problem) fields.password = problem
    if (bio === undefined) fields.bio = FIELD_MESSAGES.bio
    if (Object.keys(fields).length > 0 || !fullName || !username || !email || bio === undefined) {
      throw validationError(fields)
    }
    if (usernameTaken(username)) {
      throw apiError(409, 'username_taken')
    }
    if (emailTaken(email)) {
      throw apiError(409, 'email_taken')
    }
    const avatarFile = form.file('avatar')
    const avatar = avatarFile ? imageFrom(avatarFile.bytes) : null
    const createdAt = now()
    const user: StoredUser = {
      id: crypto.randomUUID(),
      fullName,
      username,
      email,
      password,
      bio,
      avatar,
      createdAt,
      updatedAt: createdAt,
    }
    users.set(user.id, user)
    const token = await openSession(user.id)
    return json(201, { user: userJson(user) }, sessionHeaders(token))
  }

  async function login({ request }: Context): Promise<Response> {
    const body = await readJsonBody(request)
    const loginValue = typeof body.login === 'string' ? body.login : ''
    const password = typeof body.password === 'string' ? body.password : ''
    const fields: Record<string, string> = {}
    if (!loginValue.trim()) fields.login = FIELD_MESSAGES.required
    if (!password) fields.password = FIELD_MESSAGES.required
    if (Object.keys(fields).length > 0) {
      throw validationError(fields)
    }
    const key = loginKey(request, loginValue)
    const waitSeconds = lockedSeconds(key)
    if (waitSeconds > 0) {
      throw apiError(429, 'too_many_attempts', { 'Retry-After': String(waitSeconds) })
    }
    const user = findUserByLogin(loginValue)
    if (!user || user.password !== password) {
      registerFailure(key)
      throw apiError(401, 'invalid_credentials')
    }
    loginFailures.delete(key)
    const token = await openSession(user.id)
    return json(200, { user: userJson(user) }, sessionHeaders(token))
  }

  async function logout({ request }: Context): Promise<Response> {
    const hash = await currentSessionHash(request)
    if (hash) {
      sessions.delete(hash)
    }
    return noContent(clearedSessionHeaders())
  }

  async function getMe({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    return json(200, { user: userJson(user) })
  }

  async function updateMe({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    const body = await readJsonBody(request)
    const fields: Record<string, string> = {}
    let fullName = user.fullName
    let email = user.email
    let bio = user.bio
    if ('full_name' in body) {
      const value = typeof body.full_name === 'string' ? normalizeFullName(body.full_name) : null
      if (value) fullName = value
      else fields.full_name = FIELD_MESSAGES.fullName
    }
    if ('email' in body) {
      const value = typeof body.email === 'string' ? normalizeEmail(body.email) : null
      if (value) email = value
      else fields.email = FIELD_MESSAGES.email
    }
    if ('bio' in body) {
      const value = body.bio === null || typeof body.bio === 'string' ? normalizeBio(body.bio) : undefined
      if (value === undefined) fields.bio = FIELD_MESSAGES.bio
      else bio = value
    }
    if (Object.keys(fields).length > 0) {
      throw validationError(fields)
    }
    if (email !== user.email) {
      if (body.current_password !== user.password) {
        throw apiError(422, 'wrong_password')
      }
      if (emailTaken(email, user.id)) {
        throw apiError(409, 'email_taken')
      }
    }
    user.fullName = fullName
    user.email = email
    user.bio = bio
    user.updatedAt = now()
    return json(200, { user: userJson(user) })
  }

  async function changePassword({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    const body = await readJsonBody(request)
    if (body.current_password !== user.password) {
      throw apiError(422, 'wrong_password')
    }
    const next = typeof body.new_password === 'string' ? body.new_password : ''
    const problem = passwordProblem(next, user.username, user.email)
    if (problem) {
      throw validationError({ new_password: problem })
    }
    user.password = next
    user.updatedAt = now()
    const currentHash = await currentSessionHash(request)
    for (const [hash, session] of sessions) {
      if (session.userId === user.id && hash !== currentHash) {
        sessions.delete(hash)
      }
    }
    return noContent()
  }

  async function putAvatar({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    const form = await readFormBody(request)
    const entry = form.file('avatar')
    if (!entry) {
      throw validationError({ avatar: 'Escolha uma imagem.' })
    }
    user.avatar = imageFrom(entry.bytes)
    user.updatedAt = now()
    return json(200, { user: userJson(user) })
  }

  async function getAvatar({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    if (!user.avatar) {
      throw apiError(404, 'avatar_not_found')
    }
    return new Response(user.avatar.bytes, {
      status: 200,
      headers: {
        'Content-Type': user.avatar.type,
        'Cache-Control': 'private, no-cache',
        ETag: `"${user.id}-${user.updatedAt}"`,
      },
    })
  }

  async function deleteAvatar({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    user.avatar = null
    user.updatedAt = now()
    return noContent()
  }

  async function dashboard({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    const ownDocuments = newestFirst([...documents.values()].filter((document) => document.userId === user.id))
    const ownSummaries = newestFirst([...summaries.values()].filter((summary) => summary.userId === user.id))
    return json(200, {
      user: { full_name: user.fullName, username: user.username, avatar_url: userJson(user).avatar_url },
      stats: {
        documents: ownDocuments.length,
        summaries_done: ownSummaries.filter((summary) => summary.status === 'done').length,
        storage_used_bytes: storageUsed(user.id),
        storage_quota_bytes: USER_QUOTA_BYTES,
      },
      recent_documents: ownDocuments.slice(0, 5).map(documentJson),
      recent_summaries: ownSummaries.slice(0, 5).map((summary) => summaryJson(summary, false)),
    })
  }

  async function uploadDocument({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    const form = await readFormBody(request)
    const entry = form.file('file')
    if (!entry) {
      throw validationError({ file: 'Escolha um arquivo PDF.' })
    }
    if (entry.size > UPLOAD_MAX_BYTES) {
      throw apiError(413, 'file_too_large')
    }
    if (storageUsed(user.id) + entry.size > USER_QUOTA_BYTES) {
      throw apiError(409, 'quota_exceeded')
    }
    const name = sanitizeFileName(entry.name)
    const bytes = entry.bytes
    if (!name.toLowerCase().endsWith('.pdf') || !hasPdfSignature(bytes)) {
      throw apiError(415, 'unsupported_file')
    }
    if (isEncryptedPdf(bytes)) {
      throw apiError(422, 'pdf_encrypted')
    }
    const pageCount = countPdfPages(bytes)
    const hasText = !name.toLowerCase().includes('scan')
    const document: StoredDocument = {
      id: crypto.randomUUID(),
      userId: user.id,
      name,
      bytes,
      pageCount,
      textChars: hasText ? pageCount * CHARS_PER_PAGE : 0,
      hasText,
      createdAt: now(),
    }
    documents.set(document.id, document)
    return json(201, { document: documentJson(document) })
  }

  async function listDocuments({ request, url }: Context): Promise<Response> {
    const user = await requireUser(request)
    const { limit, offset } = paging(url)
    const query = (url.searchParams.get('q') ?? '').trim().toLowerCase()
    const matching = newestFirst(
      [...documents.values()].filter(
        (document) => document.userId === user.id && (!query || document.name.toLowerCase().includes(query)),
      ),
    )
    return json(200, { items: matching.slice(offset, offset + limit).map(documentJson), total: matching.length })
  }

  async function getDocument({ request, params }: Context): Promise<Response> {
    const user = await requireUser(request)
    const document = ownedDocument(user, params[0] ?? '')
    const related = newestFirst(summariesUsing(document.id)).map((summary) => summaryJson(summary, false))
    return json(200, { document: documentJson(document), summaries: related })
  }

  async function getDocumentFile({ request, url, params }: Context): Promise<Response> {
    const user = await requireUser(request)
    const document = ownedDocument(user, params[0] ?? '')
    const disposition = url.searchParams.get('download') === '1' ? 'attachment' : 'inline'
    return new Response(document.bytes, {
      status: 200,
      headers: {
        'Content-Type': 'application/pdf',
        'Content-Disposition': `${disposition}; filename*=UTF-8''${encodeURIComponent(document.name)}`,
        'X-Content-Type-Options': 'nosniff',
      },
    })
  }

  async function deleteDocument({ request, params }: Context): Promise<Response> {
    const user = await requireUser(request)
    const document = ownedDocument(user, params[0] ?? '')
    if (summariesUsing(document.id).some(isActive)) {
      throw apiError(409, 'document_in_use')
    }
    documents.delete(document.id)
    for (const summary of summaries.values()) {
      for (const source of summary.sources) {
        if (source.documentId === document.id) {
          source.documentId = null
        }
      }
    }
    return noContent()
  }

  async function createSummary({ request }: Context): Promise<Response> {
    const user = await requireUser(request)
    const body = await readJsonBody(request)
    const ids = body.document_ids
    if (!Array.isArray(ids) || ids.length < 1 || ids.length > MULTI_MAX_DOCS) {
      throw invalidRequest(`envie de 1 a ${MULTI_MAX_DOCS} documentos em document_ids.`)
    }
    const stringIds = ids.filter((id): id is string => typeof id === 'string')
    if (stringIds.length !== ids.length || stringIds.some((id) => !isUuid(id)) || new Set(stringIds).size !== stringIds.length) {
      throw invalidRequest('document_ids precisa ter IDs válidos e sem repetição.')
    }
    const selected = stringIds.map((id) => ownedDocument(user, id))
    const withoutText = selected.find((document) => !document.hasText)
    if (withoutText) {
      throw new HttpError(
        422,
        'document_without_text',
        `O documento "${withoutText.name}" não tem texto extraível para resumir.`,
      )
    }
    const active = [...summaries.values()].filter(
      (summary) => summary.userId === user.id && !summary.isChild && isActive(summary),
    )
    if (active.length >= MAX_ACTIVE_PER_USER) {
      throw apiError(429, 'too_many_jobs')
    }
    const recent = (summaryRequests.get(user.id) ?? []).filter((time) => now() - time < DAY_MS)
    if (recent.length >= DAILY_LIMIT) {
      throw apiError(429, 'daily_limit_reached')
    }
    summaryRequests.set(user.id, [...recent, now()])
    const sources = selected.map((document) => ({ documentId: document.id, name: document.name }))
    const kind: SummaryKind = sources.length === 1 ? 'single' : 'multi'
    const summary = createSummaryRecord(user.id, kind, sources, false)
    if (kind === 'single') {
      startSingle(summary)
    } else {
      startMulti(summary)
    }
    return json(202, { summary: summaryJson(summary, true) })
  }

  async function listSummaries({ request, url }: Context): Promise<Response> {
    const user = await requireUser(request)
    const { limit, offset } = paging(url)
    const documentId = url.searchParams.get('document_id')
    if (documentId !== null && !isUuid(documentId)) {
      throw invalidRequest('document_id inválido.')
    }
    const matching = newestFirst(
      [...summaries.values()].filter(
        (summary) =>
          summary.userId === user.id &&
          (documentId === null || summary.sources.some((source) => source.documentId === documentId)),
      ),
    )
    return json(200, {
      items: matching.slice(offset, offset + limit).map((summary) => summaryJson(summary, false)),
      total: matching.length,
    })
  }

  async function getSummary({ request, params }: Context): Promise<Response> {
    const user = await requireUser(request)
    return json(200, { summary: summaryJson(ownedSummary(user, params[0] ?? ''), true) })
  }

  async function deleteSummary({ request, params }: Context): Promise<Response> {
    const user = await requireUser(request)
    const summary = ownedSummary(user, params[0] ?? '')
    if (isActive(summary)) {
      throw apiError(409, 'summary_in_progress')
    }
    summaries.delete(summary.id)
    return noContent()
  }

  const routes: Route[] = [
    { method: 'GET', pattern: /^\/api\/health$/, handler: () => json(200, { status: 'ok', database: 'ok', model: MODEL }) },
    { method: 'POST', pattern: /^\/api\/auth\/register$/, handler: register },
    { method: 'POST', pattern: /^\/api\/auth\/login$/, handler: login },
    { method: 'POST', pattern: /^\/api\/auth\/logout$/, handler: logout },
    { method: 'GET', pattern: /^\/api\/users\/me$/, handler: getMe },
    { method: 'PATCH', pattern: /^\/api\/users\/me$/, handler: updateMe },
    { method: 'PUT', pattern: /^\/api\/users\/me\/password$/, handler: changePassword },
    { method: 'PUT', pattern: /^\/api\/users\/me\/avatar$/, handler: putAvatar },
    { method: 'GET', pattern: /^\/api\/users\/me\/avatar$/, handler: getAvatar },
    { method: 'DELETE', pattern: /^\/api\/users\/me\/avatar$/, handler: deleteAvatar },
    { method: 'GET', pattern: /^\/api\/dashboard$/, handler: dashboard },
    { method: 'POST', pattern: /^\/api\/documents$/, handler: uploadDocument },
    { method: 'GET', pattern: /^\/api\/documents$/, handler: listDocuments },
    { method: 'GET', pattern: /^\/api\/documents\/([^/]+)$/, handler: getDocument },
    { method: 'GET', pattern: /^\/api\/documents\/([^/]+)\/file$/, handler: getDocumentFile },
    { method: 'DELETE', pattern: /^\/api\/documents\/([^/]+)$/, handler: deleteDocument },
    { method: 'POST', pattern: /^\/api\/summaries$/, handler: createSummary },
    { method: 'GET', pattern: /^\/api\/summaries$/, handler: listSummaries },
    { method: 'GET', pattern: /^\/api\/summaries\/([^/]+)$/, handler: getSummary },
    { method: 'DELETE', pattern: /^\/api\/summaries\/([^/]+)$/, handler: deleteSummary },
  ]

  function seed() {
    const createdAt = now() - 20 * DAY_MS
    const demo: StoredUser = {
      id: crypto.randomUUID(),
      fullName: 'Usuária de Demonstração',
      username: DEMO_CREDENTIALS.login,
      email: options.demoUser?.email?.trim().toLowerCase() || 'demo@tca.local',
      password: options.demoUser?.password || DEMO_CREDENTIALS.password,
      bio: 'Conta de teste da API simulada.',
      avatar: null,
      createdAt,
      updatedAt: createdAt,
    }
    users.set(demo.id, demo)
    const seeded = SEED_DOCUMENTS.map((seedDocument, index) => {
      const bytes = buildPdf(seedDocument.title, seedDocument.pages)
      const document: StoredDocument = {
        id: crypto.randomUUID(),
        userId: demo.id,
        name: seedDocument.name,
        bytes,
        pageCount: seedDocument.pages.length,
        textChars: seedDocument.pages.flat().join(' ').length,
        hasText: true,
        createdAt: now() - (10 - index * 2) * DAY_MS,
      }
      documents.set(document.id, document)
      return document
    })
    const scanned: StoredDocument = {
      id: crypto.randomUUID(),
      userId: demo.id,
      name: SCANNED_DOCUMENT_NAME,
      bytes: buildPdf('Ofício digitalizado', [['']]),
      pageCount: 1,
      textChars: 0,
      hasText: false,
      createdAt: now() - 3 * DAY_MS,
    }
    documents.set(scanned.id, scanned)
    const [report, contract, article] = seeded
    if (!report || !contract || !article) {
      return
    }
    const doneSingle = (document: StoredDocument, daysAgo: number, isChild: boolean) => {
      const summary = createSummaryRecord(demo.id, 'single', [{ documentId: document.id, name: document.name }], isChild)
      summary.createdAt = now() - daysAgo * DAY_MS
      summary.finishedAt = summary.createdAt + 11_400 + document.pageCount * 400
      summary.status = 'done'
      summary.strategy = 'direct'
      summary.llmCalls = 1
      summary.promptTokens = Math.ceil(document.textChars / 3)
      summary.completionTokens = 540
      summary.content = singleSummaryMarkdown(document.name, document.pageCount)
      return summary
    }
    doneSingle(report, 6, false)
    doneSingle(article, 4.2, true)
    const failed = createSummaryRecord(demo.id, 'single', [{ documentId: contract.id, name: contract.name }], false)
    failed.createdAt = now() - 5 * DAY_MS
    failed.finishedAt = failed.createdAt + 60_000
    failed.status = 'failed'
    failed.errorCode = 'llm_timeout'
    failed.llmCalls = 1
    const multi = createSummaryRecord(
      demo.id,
      'multi',
      [
        { documentId: report.id, name: report.name },
        { documentId: article.id, name: article.name },
      ],
      false,
    )
    multi.createdAt = now() - 4.2 * DAY_MS
    multi.finishedAt = multi.createdAt + 24_800
    multi.status = 'done'
    multi.strategy = 'consolidated'
    multi.llmCalls = 1
    multi.promptTokens = 1400
    multi.completionTokens = 760
    multi.content = consolidatedSummaryMarkdown([report.name, article.name])
  }

  function restore(state: MockApiState) {
    for (const user of state.users) {
      users.set(user.id, user)
    }
    for (const [hash, session] of state.sessions) {
      sessions.set(hash, session)
    }
    for (const document of state.documents) {
      documents.set(document.id, document)
    }
    for (const summary of state.summaries) {
      summaries.set(summary.id, summary)
    }
    for (const [userId, times] of state.summaryRequests) {
      summaryRequests.set(userId, times)
    }
    for (const [key, failures] of state.loginFailures) {
      loginFailures.set(key, failures)
    }
    for (const summary of summaries.values()) {
      if (summary.status !== 'pending' && summary.status !== 'processing') {
        continue
      }
      summary.status = 'pending'
      if (summary.kind === 'multi') {
        startMulti(summary)
      } else {
        startSingle(summary)
      }
    }
  }

  if (options.initialState) {
    restore(options.initialState)
  } else if (options.seed) {
    seed()
  }

  return {
    exportState(): MockApiState {
      return {
        users: [...users.values()],
        sessions: [...sessions.entries()],
        documents: [...documents.values()],
        summaries: [...summaries.values()],
        summaryRequests: [...summaryRequests.entries()],
        loginFailures: [...loginFailures.entries()],
      }
    },
    async handle(request: Request): Promise<Response> {
      const url = new URL(request.url)
      try {
        if (!headerTransport && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(request.method)) {
          checkOrigin(request, url)
        }
        const candidates = routes.filter((route) => route.pattern.test(url.pathname))
        const route = candidates.find((candidate) => candidate.method === request.method)
        if (!route) {
          return candidates.length > 0
            ? json(405, { error: { code: 'invalid_request', message: 'Requisição inválida: método não permitido.' } })
            : json(404, { error: { code: 'not_found', message: 'Rota não encontrada.' } })
        }
        const params = route.pattern.exec(url.pathname)?.slice(1).map(decodeURIComponent) ?? []
        return await route.handler({ request, url, params })
      } catch (error) {
        if (error instanceof HttpError) {
          return errorResponse(error)
        }
        return json(500, { error: { code: 'internal_error', message: ERROR_MESSAGES.internal_error } })
      }
    },
  }
}
