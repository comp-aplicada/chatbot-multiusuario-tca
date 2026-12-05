import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { DocumentItem } from '@/api/types.ts'
import { getSummaryAction } from '@/features/documents/selection.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { renderApp } from './support/renderApp.tsx'

function pdfFile(name: string, size?: number): File {
  const file = new File(['%PDF-1.4\n1 0 obj\n<< /Type /Pages /Count 2 >>\nendobj\n%%EOF'], name, { type: 'application/pdf' })
  if (size !== undefined) {
    Object.defineProperty(file, 'size', { value: size })
  }
  return file
}

function documentItem(overrides: Partial<DocumentItem>): DocumentItem {
  return {
    id: crypto.randomUUID(),
    name: 'doc.pdf',
    size_bytes: 1000,
    page_count: 1,
    has_text: true,
    created_at: '2026-11-28T12:00:00Z',
    summary_count: 0,
    ...overrides,
  }
}

describe('documents page', () => {
  it('refuses a non PDF and a file above 50 MB without calling the API', async () => {
    const { user, mock } = await renderApp('/documents', { loggedIn: true })
    const input = await screen.findByLabelText('Escolher PDFs')

    await user.upload(input, [new File(['oi'], 'notas.txt', { type: 'text/plain' }), pdfFile('enorme.pdf', 50 * 1024 * 1024 + 1)])

    const alerts = await screen.findAllByRole('alert')
    expect(alerts.map((alert) => alert.textContent)).toEqual(
      expect.arrayContaining([MESSAGES.unsupportedFile, MESSAGES.fileTooLarge]),
    )
    expect(mock.calls.filter((call) => call === 'POST /api/documents')).toHaveLength(0)
  })

  it('shows the upload progress and lists the new document', async () => {
    const { user } = await renderApp('/documents', { loggedIn: true, uploadDelayMs: 300 })
    const input = await screen.findByLabelText('Escolher PDFs')

    await user.upload(input, pdfFile('novo-relatorio.pdf'))

    expect(await screen.findByRole('progressbar', { name: 'Enviando novo-relatorio.pdf' })).toBeInTheDocument()
    expect(await screen.findByText(/^(5[01])%$/)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('progressbar')).not.toBeInTheDocument())
    expect(await screen.findByRole('checkbox', { name: 'Selecionar novo-relatorio.pdf' })).toBeInTheDocument()
  })

  it('keeps the selection through search and enables the consolidated summary', async () => {
    const { user } = await renderApp('/documents', { loggedIn: true })

    await user.click(await screen.findByRole('checkbox', { name: 'Selecionar relatorio-anual-2025.pdf' }))
    await user.click(screen.getByRole('checkbox', { name: 'Selecionar contrato-de-servicos.pdf' }))
    await user.type(screen.getByLabelText('Buscar documentos pelo nome'), 'artigo')

    await waitFor(() => expect(screen.queryByText('contrato-de-servicos.pdf')).not.toBeInTheDocument())
    expect(screen.getByText('2 documentos selecionados')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Gerar resumo consolidado' })).toBeEnabled()
  })

  it('marks the header checkbox as partial when only some documents are selected', async () => {
    const { user } = await renderApp('/documents', { loggedIn: true })
    const header = await screen.findByRole('checkbox', { name: 'Selecionar os documentos desta página' })

    await user.click(await screen.findByRole('checkbox', { name: 'Selecionar relatorio-anual-2025.pdf' }))

    expect(header).toHaveAttribute('aria-checked', 'mixed')
    expect(header).toHaveAttribute('data-state', 'indeterminate')

    await user.click(header)

    expect(header).toHaveAttribute('aria-checked', 'true')
  })

  it('disables the summary and explains why when a selected PDF has no text', async () => {
    const { user } = await renderApp('/documents', { loggedIn: true })

    await user.click(await screen.findByRole('checkbox', { name: 'Selecionar oficio-digitalizado-scan.pdf' }))

    expect(screen.getByRole('button', { name: 'Resumir' })).toBeDisabled()
    expect(screen.getByText('"oficio-digitalizado-scan.pdf" não tem texto extraível e não pode ser resumido.')).toBeInTheDocument()
  })

  it('asks for a summary and opens its page', async () => {
    const { user, router } = await renderApp('/documents', { loggedIn: true })
    const row = (await screen.findByText('relatorio-anual-2025.pdf')).closest('tr')

    await user.click(within(row as HTMLElement).getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Resumir' }))

    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/summaries\/[0-9a-f-]+$/))
  })

  it('limits the consolidated summary to 10 documents', () => {
    const eleven = Array.from({ length: 11 }, (_, index) => documentItem({ name: `doc-${index}.pdf` }))

    expect(getSummaryAction(eleven).disabledReason).toBe('Selecione no máximo 10 documentos para o resumo consolidado.')
    expect(getSummaryAction(eleven.slice(0, 1)).label).toBe('Resumir')
    expect(getSummaryAction(eleven.slice(0, 2))).toEqual({ label: 'Gerar resumo consolidado', disabledReason: null })
  })
})
