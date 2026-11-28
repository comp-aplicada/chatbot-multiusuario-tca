const PAGE_WIDTH = 595
const PAGE_HEIGHT = 842
const MARGIN = 64
const LINE_HEIGHT = 16
const MAX_LINE_CHARS = 82

function escapePdfText(text: string): string {
  return text.replace(/\\/g, '\\\\').replace(/\(/g, '\\(').replace(/\)/g, '\\)')
}

function wrapParagraph(paragraph: string): string[] {
  const lines: string[] = []
  let current = ''
  for (const word of paragraph.split(/\s+/)) {
    const candidate = current ? `${current} ${word}` : word
    if (candidate.length > MAX_LINE_CHARS && current) {
      lines.push(current)
      current = word
    } else {
      current = candidate
    }
  }
  if (current) {
    lines.push(current)
  }
  return lines
}

function pageStream(title: string, pageNumber: number, paragraphs: string[]): string {
  const commands = ['BT', `/F2 18 Tf ${MARGIN} ${PAGE_HEIGHT - MARGIN} Td`, `(${escapePdfText(title)}) Tj`]
  commands.push(`/F1 11 Tf 0 -${LINE_HEIGHT * 2} Td`)
  for (const paragraph of paragraphs) {
    for (const line of wrapParagraph(paragraph)) {
      commands.push(`(${escapePdfText(line)}) Tj`, `0 -${LINE_HEIGHT} Td`)
    }
    commands.push(`0 -${LINE_HEIGHT / 2} Td`)
  }
  commands.push('ET', 'BT', `/F1 9 Tf ${PAGE_WIDTH / 2 - 12} 32 Td`, `(${pageNumber}) Tj`, 'ET')
  return commands.join('\n')
}

function toLatin1Bytes(text: string): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(new ArrayBuffer(text.length))
  for (let index = 0; index < text.length; index += 1) {
    const code = text.charCodeAt(index)
    bytes[index] = code <= 255 ? code : 63
  }
  return bytes
}

export function buildPdf(title: string, pages: string[][]): Uint8Array<ArrayBuffer> {
  const objects: string[] = []
  const pageCount = pages.length
  const firstPageObject = 5
  const kids = pages.map((_, index) => `${firstPageObject + index * 2} 0 R`).join(' ')

  objects.push('<< /Type /Catalog /Pages 2 0 R >>')
  objects.push(`<< /Type /Pages /Kids [${kids}] /Count ${pageCount} >>`)
  objects.push('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>')
  objects.push('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>')

  pages.forEach((paragraphs, index) => {
    const contentObject = firstPageObject + index * 2 + 1
    objects.push(
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${PAGE_WIDTH} ${PAGE_HEIGHT}] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents ${contentObject} 0 R >>`,
    )
    const stream = pageStream(title, index + 1, paragraphs)
    objects.push(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`)
  })

  let output = '%PDF-1.4\n'
  const offsets: number[] = []
  objects.forEach((body, index) => {
    offsets.push(output.length)
    output += `${index + 1} 0 obj\n${body}\nendobj\n`
  })
  const xrefOffset = output.length
  output += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`
  for (const offset of offsets) {
    output += `${String(offset).padStart(10, '0')} 00000 n \n`
  }
  output += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`
  return toLatin1Bytes(output)
}

export function bytesToLatin1(bytes: Uint8Array): string {
  let text = ''
  const chunk = 8192
  for (let index = 0; index < bytes.length; index += chunk) {
    text += String.fromCharCode(...bytes.subarray(index, index + chunk))
  }
  return text
}

export function hasPdfSignature(bytes: Uint8Array): boolean {
  return bytesToLatin1(bytes.subarray(0, 5)) === '%PDF-'
}

export function countPdfPages(bytes: Uint8Array): number {
  const text = bytesToLatin1(bytes)
  const counts = [...text.matchAll(/\/Type\s*\/Pages\b[^>]*?\/Count\s+(\d+)|\/Count\s+(\d+)[^>]*?\/Type\s*\/Pages\b/g)].map(
    (match) => Number(match[1] ?? match[2]),
  )
  if (counts.length > 0) {
    return Math.max(...counts, 1)
  }
  const matches = text.match(/\/Type\s*\/Page(?![a-zA-Z])/g)
  return Math.max(matches?.length ?? 0, 1)
}

export function isEncryptedPdf(bytes: Uint8Array): boolean {
  return bytesToLatin1(bytes).includes('/Encrypt')
}
