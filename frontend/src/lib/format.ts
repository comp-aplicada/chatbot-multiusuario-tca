const dateFormatter = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' })
const longDateFormatter = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'long' })
const decimalFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 })
const integerFormatter = new Intl.NumberFormat('pt-BR')

export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`
  }
  if (bytes < 1024 * 1024) {
    return `${decimalFormatter.format(bytes / 1024)} KB`
  }
  if (bytes < 1024 * 1024 * 1024) {
    return `${decimalFormatter.format(bytes / (1024 * 1024))} MB`
  }
  return `${decimalFormatter.format(bytes / (1024 * 1024 * 1024))} GB`
}

export function formatDateTime(iso: string): string {
  return dateFormatter.format(new Date(iso))
}

export function formatLongDate(iso: string): string {
  return longDateFormatter.format(new Date(iso))
}

export function formatSeconds(milliseconds: number): string {
  return `${decimalFormatter.format(milliseconds / 1000)} s`
}

export function formatInteger(value: number): string {
  return integerFormatter.format(value)
}

export function pluralize(count: number, singular: string, plural: string): string {
  return `${formatInteger(count)} ${count === 1 ? singular : plural}`
}

export function initials(fullName: string): string {
  const parts = fullName.trim().split(/\s+/).filter(Boolean)
  const first = parts[0]?.[0] ?? ''
  const last = parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? '') : ''
  return `${first}${last}`.toUpperCase()
}

export function firstName(fullName: string): string {
  return fullName.trim().split(/\s+/)[0] ?? fullName
}
