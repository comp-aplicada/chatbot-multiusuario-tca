import { type MultipartForm, parseMultipart } from './multipart.ts'

export const ERROR_MESSAGES = {
  unauthenticated: 'Faça login para continuar.',
  invalid_credentials: 'Usuário ou senha inválidos.',
  forbidden_origin: 'Origem da requisição não permitida.',
  document_not_found: 'Documento não encontrado.',
  summary_not_found: 'Resumo não encontrado.',
  avatar_not_found: 'Foto de perfil não encontrada.',
  username_taken: 'Este nome de usuário já está em uso.',
  email_taken: 'Este email já está cadastrado.',
  quota_exceeded: 'Seu espaço de 500 MB está cheio. Exclua documentos para enviar outros.',
  document_in_use: 'Este documento está sendo resumido. Tente de novo quando o resumo terminar.',
  summary_in_progress: 'Aguarde o resumo terminar para excluí-lo.',
  file_too_large: 'O arquivo passa do tamanho máximo de 50 MB.',
  avatar_too_large: 'O arquivo passa do tamanho máximo de 2 MB.',
  unsupported_file: 'Envie um arquivo PDF.',
  unsupported_image: 'Envie uma imagem PNG, JPEG ou WebP.',
  wrong_password: 'Senha atual incorreta.',
  pdf_invalid: 'Não foi possível ler este PDF.',
  pdf_encrypted: 'PDFs protegidos por senha não são aceitos.',
  too_many_attempts: 'Muitas tentativas. Tente de novo em alguns minutos.',
  too_many_jobs: 'Você já tem 3 resumos em andamento. Aguarde um terminar.',
  daily_limit_reached: 'Você atingiu o limite de 50 resumos por dia.',
  internal_error: 'Erro interno do servidor.',
} as const

export const SUMMARY_ERROR_MESSAGES = {
  llm_timeout: 'O modelo demorou demais para responder. Tente gerar de novo.',
  llm_unavailable: 'O modelo está indisponível no momento. Tente gerar de novo.',
  interrupted: 'A geração foi interrompida. Tente gerar de novo.',
  internal_error: 'Erro interno ao gerar o resumo.',
} as const

export type SummaryErrorCode = keyof typeof SUMMARY_ERROR_MESSAGES

export class HttpError extends Error {
  readonly status: number
  readonly code: string
  readonly fields: Record<string, string> | undefined
  readonly headers: Record<string, string>

  constructor(status: number, code: string, message: string, fields?: Record<string, string>, headers: Record<string, string> = {}) {
    super(message)
    this.status = status
    this.code = code
    this.fields = fields
    this.headers = headers
  }
}

export function apiError(status: number, code: keyof typeof ERROR_MESSAGES, headers: Record<string, string> = {}): HttpError {
  const responseCode = code === 'avatar_too_large' ? 'file_too_large' : code
  return new HttpError(status, responseCode, ERROR_MESSAGES[code], undefined, headers)
}

export function validationError(fields: Record<string, string>): HttpError {
  const first = Object.values(fields)[0] ?? 'dados inválidos.'
  return new HttpError(422, 'invalid_request', `Requisição inválida: ${first}`, fields)
}

export function invalidRequest(detail: string): HttpError {
  return new HttpError(422, 'invalid_request', `Requisição inválida: ${detail}`)
}

export function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', ...headers },
  })
}

export function noContent(headers: Record<string, string> = {}): Response {
  return new Response(null, { status: 204, headers })
}

export function errorResponse(error: HttpError): Response {
  const body = {
    error: {
      code: error.code,
      message: error.message,
      ...(error.fields ? { fields: error.fields } : {}),
    },
  }
  return json(error.status, body, error.headers)
}

export function isoDate(milliseconds: number): string {
  return new Date(milliseconds).toISOString().replace(/\.\d{3}Z$/, 'Z')
}

export function readCookie(request: Request, name: string): string | null {
  const header = request.headers.get('Cookie')
  if (!header) {
    return null
  }
  for (const part of header.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) {
      return rest.join('=')
    }
  }
  return null
}

export async function readJsonBody(request: Request): Promise<Record<string, unknown>> {
  try {
    const body: unknown = await request.json()
    if (body && typeof body === 'object' && !Array.isArray(body)) {
      return body as Record<string, unknown>
    }
  } catch {
    throw invalidRequest('corpo JSON malformado.')
  }
  throw invalidRequest('o corpo precisa ser um objeto JSON.')
}

export async function readFormBody(request: Request): Promise<MultipartForm> {
  const bytes = new Uint8Array(await request.arrayBuffer())
  const form = parseMultipart(bytes, request.headers.get('Content-Type') ?? '')
  if (!form) {
    throw invalidRequest('envie os dados como multipart/form-data.')
  }
  return form
}
