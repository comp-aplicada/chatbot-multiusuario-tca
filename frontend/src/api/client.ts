import type { z } from 'zod'
import { MESSAGES } from '@/lib/messages.ts'
import {
  apiErrorBodySchema,
  dashboardSchema,
  documentDetailSchema,
  documentEnvelopeSchema,
  documentPageSchema,
  summaryEnvelopeSchema,
  summaryPageSchema,
  userEnvelopeSchema,
  type Dashboard,
  type DocumentDetail,
  type DocumentItem,
  type DocumentPage,
  type ListParams,
  type LoginInput,
  type PasswordChangeInput,
  type ProfileUpdateInput,
  type RegisterInput,
  type Summary,
  type SummaryPage,
  type User,
} from './types.ts'

export const NETWORK_ERROR = 'network_error'
export const UNAUTHENTICATED = 'unauthenticated'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly fields: Record<string, string>

  constructor(status: number, code: string, message: string, fields: Record<string, string> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.fields = fields
  }
}

interface RequestOptions {
  silentAuth?: boolean
}

let unauthenticatedHandler: (() => void) | null = null

export function setUnauthenticatedHandler(handler: (() => void) | null) {
  unauthenticatedHandler = handler
}

function networkError(status: number): ApiError {
  return new ApiError(status, NETWORK_ERROR, MESSAGES.networkError)
}

function toApiError(status: number, body: unknown, options: RequestOptions = {}): ApiError {
  const parsed = apiErrorBodySchema.safeParse(body)
  if (!parsed.success) {
    return networkError(status)
  }
  const { code, message, fields } = parsed.data.error
  if (status === 401 && code === UNAUTHENTICATED && !options.silentAuth) {
    unauthenticatedHandler?.()
  }
  return new ApiError(status, code, message, fields)
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init)
  } catch {
    throw networkError(0)
  }
}

async function readBody(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    throw networkError(response.status)
  }
}

async function send<T>(path: string, schema: z.ZodType<T>, init?: RequestInit, options?: RequestOptions): Promise<T> {
  const response = await request(path, init)
  const body = await readBody(response)
  if (response.ok) {
    const parsed = schema.safeParse(body)
    if (parsed.success) {
      return parsed.data
    }
    throw networkError(response.status)
  }
  throw toApiError(response.status, body, options)
}

async function sendEmpty(path: string, init: RequestInit, options?: RequestOptions): Promise<void> {
  const response = await request(path, init)
  if (response.ok) {
    return
  }
  throw toApiError(response.status, await readBody(response), options)
}

function jsonInit(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

function listQuery(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') {
      search.set(key, String(value))
    }
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

function resourcePath(base: string, id: string): string {
  return `${base}/${encodeURIComponent(id)}`
}

export async function getMe(): Promise<User> {
  return (await send('/api/users/me', userEnvelopeSchema, undefined, { silentAuth: true })).user
}

export async function login(input: LoginInput): Promise<User> {
  return (await send('/api/auth/login', userEnvelopeSchema, jsonInit('POST', input), { silentAuth: true })).user
}

export async function register(input: RegisterInput): Promise<User> {
  const form = new FormData()
  form.append('full_name', input.full_name)
  form.append('username', input.username)
  form.append('email', input.email)
  form.append('password', input.password)
  if (input.bio) {
    form.append('bio', input.bio)
  }
  if (input.avatar) {
    form.append('avatar', input.avatar)
  }
  return (await send('/api/auth/register', userEnvelopeSchema, { method: 'POST', body: form }, { silentAuth: true })).user
}

export async function logout(): Promise<void> {
  await sendEmpty('/api/auth/logout', { method: 'POST' }, { silentAuth: true })
}

export async function updateProfile(input: ProfileUpdateInput): Promise<User> {
  return (await send('/api/users/me', userEnvelopeSchema, jsonInit('PATCH', input))).user
}

export async function changePassword(input: PasswordChangeInput): Promise<void> {
  await sendEmpty('/api/users/me/password', jsonInit('PUT', input))
}

export async function uploadAvatar(file: File): Promise<User> {
  const form = new FormData()
  form.append('avatar', file)
  return (await send('/api/users/me/avatar', userEnvelopeSchema, { method: 'PUT', body: form })).user
}

export async function deleteAvatar(): Promise<void> {
  await sendEmpty('/api/users/me/avatar', { method: 'DELETE' })
}

export async function getDashboard(): Promise<Dashboard> {
  return send('/api/dashboard', dashboardSchema)
}

export async function listDocuments(params: ListParams & { q?: string } = {}): Promise<DocumentPage> {
  return send(`/api/documents${listQuery({ q: params.q?.trim(), limit: params.limit, offset: params.offset })}`, documentPageSchema)
}

export async function getDocument(id: string): Promise<DocumentDetail> {
  return send(resourcePath('/api/documents', id), documentDetailSchema)
}

export async function deleteDocument(id: string): Promise<void> {
  await sendEmpty(resourcePath('/api/documents', id), { method: 'DELETE' })
}

export function documentFileUrl(id: string, download = false): string {
  return `${resourcePath('/api/documents', id)}/file${download ? '?download=1' : ''}`
}

export function uploadDocument(file: File, onProgress: (fraction: number) => void): Promise<DocumentItem> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/documents')
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(event.loaded / event.total)
      }
    }
    xhr.onerror = () => reject(networkError(0))
    xhr.onload = () => {
      let body: unknown
      try {
        body = JSON.parse(xhr.responseText)
      } catch {
        reject(xhr.status === 413 ? new ApiError(413, 'file_too_large', MESSAGES.fileTooLarge) : networkError(xhr.status))
        return
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        const parsed = documentEnvelopeSchema.safeParse(body)
        if (parsed.success) {
          onProgress(1)
          resolve(parsed.data.document)
        } else {
          reject(networkError(xhr.status))
        }
        return
      }
      reject(toApiError(xhr.status, body))
    }
    const form = new FormData()
    form.append('file', file)
    xhr.send(form)
  })
}

export async function createSummary(documentIds: string[]): Promise<Summary> {
  return (await send('/api/summaries', summaryEnvelopeSchema, jsonInit('POST', { document_ids: documentIds }))).summary
}

export async function listSummaries(params: ListParams & { documentId?: string } = {}): Promise<SummaryPage> {
  return send(
    `/api/summaries${listQuery({ document_id: params.documentId, limit: params.limit, offset: params.offset })}`,
    summaryPageSchema,
  )
}

export async function getSummary(id: string): Promise<Summary> {
  return (await send(resourcePath('/api/summaries', id), summaryEnvelopeSchema)).summary
}

export async function deleteSummary(id: string): Promise<void> {
  await sendEmpty(resourcePath('/api/summaries', id), { method: 'DELETE' })
}
