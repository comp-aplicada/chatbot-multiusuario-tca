export const MESSAGES = {
  networkError: 'Não foi possível falar com o servidor. Tente novamente.',
  sessionExpired: 'Sua sessão expirou. Entre de novo para continuar.',
  fileTooLarge: 'O arquivo passa do tamanho máximo de 50 MB.',
  unsupportedFile: 'Envie um arquivo PDF.',
  avatarTooLarge: 'O arquivo passa do tamanho máximo de 2 MB.',
  unsupportedImage: 'Envie uma imagem PNG, JPEG ou WebP.',
} as const

export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024
export const MAX_AVATAR_BYTES = 2 * 1024 * 1024
export const MAX_SUMMARY_DOCUMENTS = 10
