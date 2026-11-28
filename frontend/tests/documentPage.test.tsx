import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderApp } from './support/renderApp.tsx'

async function openDocument(name: string, options: Parameters<typeof renderApp>[1] = {}) {
  const app = await renderApp('/documents', { loggedIn: true, ...options })
  await app.user.click(await screen.findByRole('link', { name }))
  await screen.findByRole('heading', { level: 1, name })
  return app
}

describe('document page', () => {
  it('shows the PDF viewer, the new tab link and the summaries of the document', async () => {
    await openDocument('relatorio-anual-2025.pdf')

    const viewer = screen.getByTitle('Visualização de relatorio-anual-2025.pdf')
    expect(viewer.getAttribute('src')).toMatch(/^\/api\/documents\/[0-9a-f-]+\/file$/)
    expect(screen.getByRole('link', { name: 'Abrir em nova aba' })).toHaveAttribute('target', '_blank')
    expect(screen.getByRole('link', { name: 'Baixar' }).getAttribute('href')).toMatch(/\/file\?download=1$/)
    const section = screen.getByRole('heading', { name: 'Resumos deste documento' }).parentElement as HTMLElement
    expect(within(section).getAllByRole('link')).toHaveLength(2)
  })

  it('shows the 409 message when the document is being summarized', async () => {
    const { user, router } = await openDocument('contrato-de-servicos.pdf', { processingDelayMs: 60_000 })

    await user.click(screen.getByRole('button', { name: 'Resumir' }))
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/summaries\//))
    await act(() => router.navigate(-1))
    await screen.findByRole('heading', { level: 1, name: 'contrato-de-servicos.pdf' })
    await user.click(await screen.findByRole('button', { name: 'Excluir' }))
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Excluir' }))

    expect(
      await screen.findByText('Este documento está sendo resumido. Tente de novo quando o resumo terminar.'),
    ).toBeInTheDocument()
  })

  it('deletes the document and goes back to the list', async () => {
    const { user, router } = await openDocument('artigo-computacao-em-nuvem.pdf')

    await user.click(screen.getByRole('button', { name: 'Excluir' }))
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Excluir' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/documents'))
    await waitFor(() => expect(screen.queryByRole('link', { name: 'artigo-computacao-em-nuvem.pdf' })).not.toBeInTheDocument())
  })

  it('disables the summary for a PDF without text', async () => {
    await openDocument('oficio-digitalizado-scan.pdf')

    expect(screen.getByRole('button', { name: 'Resumir' })).toBeDisabled()
    expect(screen.getByText('Este PDF não tem texto extraível e não pode ser resumido.')).toBeInTheDocument()
  })
})
