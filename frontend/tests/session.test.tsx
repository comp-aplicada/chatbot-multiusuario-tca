import { act, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { getDashboard } from '@/api/client.ts'
import { MESSAGES } from '@/lib/messages.ts'
import { loginPath, safeNext } from '@/lib/paths.ts'
import { renderApp } from './support/renderApp.tsx'

describe('session and protected routes', () => {
  it('redirects a protected route to login keeping the next path', async () => {
    const { router } = await renderApp('/documents?q=relatorio')

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent('/documents?q=relatorio')}`)
    expect(await screen.findByRole('button', { name: 'Entrar' })).toBeInTheDocument()
  })

  it('only accepts internal next paths', () => {
    expect(safeNext('/documents')).toBe('/documents')
    expect(safeNext('//evil.example.com')).toBe('/')
    expect(safeNext('https://evil.example.com')).toBe('/')
    expect(safeNext('/\\evil.example.com')).toBe('/')
    expect(safeNext(null)).toBe('/')
    expect(loginPath('https://evil.example.com')).toBe('/login')
  })

  it('sends a logged user away from login to an internal next only', async () => {
    const { router } = await renderApp('/login?next=//evil.example.com', { loggedIn: true })

    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
  })

  it('shows the protected layout for a logged user', async () => {
    await renderApp('/', { loggedIn: true })

    expect(await screen.findByRole('button', { name: 'Menu do usuário' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Documentos' })).toBeInTheDocument()
  })

  it('logs out to a clean login page', async () => {
    const { router, user } = await renderApp('/documents', { loggedIn: true })

    await user.click(await screen.findByRole('button', { name: 'Menu do usuário' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Sair' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(router.state.location.search).toBe('')
  })

  it('returns to login with the expired notice on a 401 in the middle of the session', async () => {
    let clock = Date.now()
    const { router } = await renderApp('/documents', { loggedIn: true, now: () => clock })
    await screen.findByRole('button', { name: 'Menu do usuário' })

    clock += 13 * 60 * 60 * 1000
    await act(async () => {
      await getDashboard().catch(() => undefined)
    })

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(router.state.location.search).toContain('expired=1')
    expect(router.state.location.search).toContain(`next=${encodeURIComponent('/documents')}`)
    expect(await screen.findByText(MESSAGES.sessionExpired)).toBeInTheDocument()
  })
})
