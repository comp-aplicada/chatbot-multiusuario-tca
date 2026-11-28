import { bytesToLatin1 } from './pdf.ts'

export interface UploadedFile {
  name: string
  type: string
  size: number
  bytes: Uint8Array<ArrayBuffer>
}

export type MultipartValue = string | UploadedFile

export class MultipartForm {
  private readonly values = new Map<string, MultipartValue>()

  set(name: string, value: MultipartValue) {
    if (!this.values.has(name)) {
      this.values.set(name, value)
    }
  }

  has(name: string): boolean {
    return this.values.has(name)
  }

  text(name: string): string {
    const value = this.values.get(name)
    return typeof value === 'string' ? value : ''
  }

  file(name: string): UploadedFile | null {
    const value = this.values.get(name)
    return value && typeof value !== 'string' && value.size > 0 ? value : null
  }
}

function headerParam(header: string, param: string): string | null {
  const match = new RegExp(`(?:^|;)\\s*${param}="([^"]*)"`, 'i').exec(header)
  return match?.[1] ?? null
}

export function parseMultipart(bytes: Uint8Array<ArrayBuffer>, contentType: string): MultipartForm | null {
  const boundaryMatch = /boundary=(?:"([^"]+)"|([^;]+))/i.exec(contentType)
  const boundary = boundaryMatch?.[1] ?? boundaryMatch?.[2]
  if (!contentType.toLowerCase().startsWith('multipart/form-data') || !boundary) {
    return null
  }
  const text = bytesToLatin1(bytes)
  const delimiter = `--${boundary}`
  const form = new MultipartForm()
  let cursor = text.indexOf(delimiter)
  if (cursor === -1) {
    return null
  }
  const decoder = new TextDecoder()
  while (cursor !== -1) {
    const partStart = cursor + delimiter.length
    if (text.startsWith('--', partStart)) {
      break
    }
    const next = text.indexOf(delimiter, partStart)
    if (next === -1) {
      break
    }
    const headerEnd = text.indexOf('\r\n\r\n', partStart)
    if (headerEnd !== -1 && headerEnd < next) {
      const headers = text.slice(partStart, headerEnd)
      const contentStart = headerEnd + 4
      const contentEnd = text.slice(next - 2, next) === '\r\n' ? next - 2 : next
      const content = bytes.slice(contentStart, contentEnd)
      const disposition = headers.split('\r\n').find((line) => line.toLowerCase().startsWith('content-disposition')) ?? ''
      const name = headerParam(disposition, 'name')
      const filename = headerParam(disposition, 'filename')
      if (name) {
        if (filename === null) {
          form.set(name, decoder.decode(content))
        } else {
          const typeLine = headers.split('\r\n').find((line) => line.toLowerCase().startsWith('content-type'))
          form.set(name, {
            name: decoder.decode(Uint8Array.from(filename, (character) => character.charCodeAt(0))),
            type: typeLine ? (typeLine.split(':')[1]?.trim() ?? '') : '',
            size: content.byteLength,
            bytes: content,
          })
        }
      }
    }
    cursor = next
  }
  return form
}
