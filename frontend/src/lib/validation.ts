import { z } from 'zod'
import { MAX_AVATAR_BYTES, MESSAGES } from '@/lib/messages.ts'

export const FIELD_MESSAGES = {
  fullName: 'Informe o nome completo, com 3 a 120 caracteres.',
  username: 'Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado.',
  email: 'Informe um email válido.',
  password: 'A senha precisa ter de 8 a 128 caracteres.',
  bio: 'A descrição pode ter até 500 caracteres.',
  required: 'Campo obrigatório.',
} as const

export const fullNameField = z
  .string()
  .trim()
  .min(3, FIELD_MESSAGES.fullName)
  .max(120, FIELD_MESSAGES.fullName)

export const usernameField = z
  .string()
  .trim()
  .toLowerCase()
  .min(3, FIELD_MESSAGES.username)
  .max(30, FIELD_MESSAGES.username)
  .regex(/^[a-z0-9_.]+$/, FIELD_MESSAGES.username)

export const emailField = z.string().trim().max(254, FIELD_MESSAGES.email).email(FIELD_MESSAGES.email)

export const passwordField = z.string().min(8, FIELD_MESSAGES.password).max(128, FIELD_MESSAGES.password)

export const bioField = z.string().max(500, FIELD_MESSAGES.bio)

const ACCEPTED_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp']

export const AVATAR_ACCEPT = ACCEPTED_IMAGE_TYPES.join(',')

export function avatarProblem(file: File): string | null {
  if (!ACCEPTED_IMAGE_TYPES.includes(file.type)) {
    return MESSAGES.unsupportedImage
  }
  if (file.size > MAX_AVATAR_BYTES) {
    return MESSAGES.avatarTooLarge
  }
  return null
}

export function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : '')
    reader.onerror = () => reject(reader.error ?? new Error('Could not read the file'))
    reader.readAsDataURL(file)
  })
}
