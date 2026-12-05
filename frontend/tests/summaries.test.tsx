import { act, render, screen, waitFor, within } from '@testing-library/react'
import { listDocuments } from '@/api/client.ts'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { MarkdownContent } from '@/components/MarkdownContent.tsx'
import { pollIntervals, summaryRefetchInterval } from '@/features/summaries/polling.ts'
import type { Summary } from '@/api/types.ts'
import { renderApp } from './support/renderApp.tsx'

const DEFAULT_INTERVALS = { ...pollIntervals }

function summaryFixture(overrides: Partial<Summary>): Summary {
  return {
    id: 'a91f0000-0000-4000-8000-000000000000',
    kind: 'single',
    status: 'processing',
    documents: [{ id: null, name: 'doc.pdf' }],
    content: null,
    error: null,
    strategy: null,
    model: 'Qwen/Qwen3.8-27B',
    llm_calls: 0,
    prompt_tokens: 0,
    completion_tokens: 0,
    created_at: '2026-11-28T12:00:00Z',
    finished_at: null,
    duration_ms: null,
    is_child: false,
    ...overrides,
  }
}

describe('summaries', () => {
  beforeEach(() => {
    pollIntervals.fastMs = 20
    pollIntervals.slowMs = 40
  })

  afterEach(() => {
    Object.assign(pollIntervals, DEFAULT_INTERVALS)
  })

  it('polls every 2 s, then every 5 s after 60 s, and stops when it finishes', () => {
    Object.assign(pollIntervals, DEFAULT_INTERVALS)
    const createdAt = new Date('2026-11-28T12:00:00Z').getTime()

    expect(summaryRefetchInterval(summaryFixture({ status: 'pending' }), createdAt + 5_000)).toBe(2000)
    expect(summaryRefetchInterval(summaryFixture({ status: 'processing' }), createdAt + 61_000)).toBe(5000)
    expect(summaryRefetchInterval(summaryFixture({ status: 'done' }), createdAt + 5_000)).toBe(false)
    expect(summaryRefetchInterval(summaryFixture({ status: 'failed' }), createdAt + 5_000)).toBe(false)
  })

  it('opens the summary after the request and stops polling once it is done', async () => {
    const { user, router, mock } = await renderApp('/documents', { loggedIn: true })
    const row = (await screen.findByText('contrato-de-servicos.pdf')).closest('tr') as HTMLElement

    await user.click(within(row).getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Resumir' }))

    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/summaries\/[0-9a-f-]+$/))
    expect(await screen.findByRole('heading', { name: 'Visão geral' })).toBeInTheDocument()
    expect(screen.getByText('Pronto')).toBeInTheDocument()

    const summaryId = router.state.location.pathname.split('/').pop() ?? ''
    const countGets = () => mock.calls.filter((call) => call === `GET /api/summaries/${summaryId}`).length
    const afterDone = countGets()
    await new Promise((resolve) => setTimeout(resolve, 150))
    expect(countGets()).toBe(afterDone)
  })

  it('shows the failure message and lets the user generate it again', async () => {
    const { user, router } = await renderApp('/summaries', { loggedIn: true })

    await user.click(await screen.findByText('Falhou'))
    expect(await screen.findByText('O modelo demorou demais para responder. Tente gerar de novo.')).toBeInTheDocument()
    const failedPath = router.state.location.pathname

    await user.click(screen.getByRole('button', { name: 'Gerar de novo' }))

    await waitFor(() => expect(router.state.location.pathname).not.toBe(failedPath))
    expect(router.state.location.pathname).toMatch(/^\/summaries\//)
  })

  it('filters the list by document', async () => {
    const { router } = await renderApp('/summaries', { loggedIn: true })
    await screen.findByText('4 resumos')
    const contract = (await listDocuments({ q: 'contrato' })).items[0]

    await act(() => router.navigate(`/summaries?document=${contract?.id ?? ''}`))

    expect(await screen.findByText('1 resumo')).toBeInTheDocument()
    expect(screen.getByText('Falhou')).toBeInTheDocument()

    await act(() => router.navigate('/summaries?document=00000000-0000-4000-8000-000000000000'))

    expect(await screen.findByText('Nenhum resumo ainda')).toBeInTheDocument()
  })

  it('marks the individual summaries generated for a consolidated one', async () => {
    await renderApp('/summaries', { loggedIn: true })
    await screen.findByText('4 resumos')

    expect(screen.getAllByText(/Gerado para um resumo consolidado/)).toHaveLength(1)
  })

  it('renders the Markdown without HTML', () => {
    const { container } = render(<MarkdownContent content={'<script>alert(1)</script><b>negrito</b>\n\n**forte**'} />)

    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('strong')).toHaveTextContent('forte')
  })
})
