import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderApp } from './support/renderApp.tsx'

describe('login and signup', () => {
  it('logs in with the demo user and goes back to the next path', async () => {
    const { router, user } = await renderApp('/login?next=%2Fdocuments')

    await user.type(await screen.findByLabelText('Usuário ou email'), 'demo')
    await user.type(screen.getByLabelText('Senha'), 'demo12345')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/documents'))
  })

  it('shows the API message on wrong credentials', async () => {
    const { user } = await renderApp('/login')

    await user.type(await screen.findByLabelText('Usuário ou email'), 'demo')
    await user.type(screen.getByLabelText('Senha'), 'senha-errada')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))

    expect(await screen.findByText('Usuário ou senha inválidos.')).toBeInTheDocument()
  })

  it('shows the 429 message after too many failures', async () => {
    const { user } = await renderApp('/login')
    const loginInput = await screen.findByLabelText('Usuário ou email')
    await user.type(loginInput, 'demo')

    for (let attempt = 0; attempt < 6; attempt += 1) {
      await user.clear(screen.getByLabelText('Senha'))
      await user.type(screen.getByLabelText('Senha'), `errada-${attempt}`)
      await user.click(screen.getByRole('button', { name: 'Entrar' }))
      await screen.findByRole('alert')
    }

    expect(await screen.findByText('Muitas tentativas. Tente de novo em alguns minutos.')).toBeInTheDocument()
  })

  async function fillSignup(user: Awaited<ReturnType<typeof renderApp>>['user'], values: Record<string, string>) {
    await user.type(await screen.findByLabelText('Nome completo'), values.fullName ?? 'Maria Teste')
    await user.type(screen.getByLabelText('Nome de usuário'), values.username ?? 'maria.teste')
    await user.type(screen.getByLabelText('Email'), values.email ?? 'maria@teste.com')
    await user.type(screen.getByLabelText('Senha'), values.password ?? 'senha-segura-1')
    await user.click(screen.getByRole('button', { name: 'Criar conta' }))
  }

  it('shows the 409 under the username field', async () => {
    const { user } = await renderApp('/signup')

    await fillSignup(user, { username: 'demo' })

    const field = (await screen.findByText('Este nome de usuário já está em uso.')).closest('[data-slot="field"]')
    expect(field).toContainElement(screen.getByLabelText('Nome de usuário'))
  })

  it('shows the 422 field error from the API under the right field', async () => {
    const { user } = await renderApp('/signup')

    await fillSignup(user, { username: 'maria.teste', password: 'maria.teste' })

    const message = await screen.findByText('A senha não pode ser igual ao nome de usuário nem ao email.')
    expect(message.closest('[data-slot="field"]')).toContainElement(screen.getByLabelText('Senha'))
  })

  it('creates the account and opens the dashboard', async () => {
    const { router, user } = await renderApp('/signup')

    await fillSignup(user, {})

    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
    expect(await screen.findByText('Maria Teste')).toBeInTheDocument()
  })

  it('refuses an avatar that is not an image before calling the API', async () => {
    const { user, mock } = await renderApp('/signup')
    const input = await screen.findByLabelText('Escolher foto')

    await user.upload(input, new File(['texto'], 'foto.gif', { type: 'image/gif' }))

    expect(await screen.findByText('Envie uma imagem PNG, JPEG ou WebP.')).toBeInTheDocument()
    expect(mock.calls.filter((call) => call.startsWith('POST'))).toHaveLength(0)
  })
})
