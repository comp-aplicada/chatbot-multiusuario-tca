const USERNAME_PATTERN = /^[a-z0-9_.]+$/
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export const FIELD_MESSAGES = {
  fullName: 'Informe o nome completo, com 3 a 120 caracteres.',
  username: 'Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado.',
  email: 'Informe um email válido.',
  password: 'A senha precisa ter de 8 a 128 caracteres.',
  passwordEqualsIdentity: 'A senha não pode ser igual ao nome de usuário nem ao email.',
  bio: 'A descrição pode ter até 500 caracteres.',
  required: 'Campo obrigatório.',
} as const

export function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value)
}

export function normalizeFullName(value: string): string | null {
  const trimmed = value.trim()
  return trimmed.length >= 3 && trimmed.length <= 120 ? trimmed : null
}

export function normalizeUsername(value: string): string | null {
  const lowered = value.trim().toLowerCase()
  return lowered.length >= 3 && lowered.length <= 30 && USERNAME_PATTERN.test(lowered) ? lowered : null
}

export function normalizeEmail(value: string): string | null {
  const lowered = value.trim().toLowerCase()
  return lowered.length <= 254 && EMAIL_PATTERN.test(lowered) ? lowered : null
}

export function passwordProblem(password: string, username: string, email: string): string | null {
  if (password.length < 8 || password.length > 128) {
    return FIELD_MESSAGES.password
  }
  const lowered = password.toLowerCase()
  if (lowered === username.toLowerCase() || lowered === email.toLowerCase()) {
    return FIELD_MESSAGES.passwordEqualsIdentity
  }
  return null
}

export function normalizeBio(value: string | null): string | null | undefined {
  if (value === null) {
    return null
  }
  const trimmed = value.trim()
  if (trimmed.length > 500) {
    return undefined
  }
  return trimmed === '' ? null : trimmed
}

export function detectImageType(bytes: Uint8Array): string | null {
  if (bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) {
    return 'image/png'
  }
  if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) {
    return 'image/jpeg'
  }
  const riff = String.fromCharCode(...bytes.subarray(0, 4))
  const webp = String.fromCharCode(...bytes.subarray(8, 12))
  if (riff === 'RIFF' && webp === 'WEBP') {
    return 'image/webp'
  }
  return null
}
